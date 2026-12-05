"""
GAP y mejores esfuerzos de cada carrera, sacados del detalle y las series de Strava.

La primera parte son cálculos puros sobre lo que devuelve la API. La segunda decide qué
carreras faltan, las pide a Strava sin pasarse del límite y guarda el resultado en
estado_series y mejores_esfuerzos. Importa data_loader y nunca al revés, para no crear
un import circular.
"""

import datetime as dt
import logging

import numpy as np
import requests

import config
import data_loader

logger = logging.getLogger(__name__)

# Ancho en metros de la media móvil que suaviza la altitud antes de sumar subidas. Se
# calibró el 04/12/2026 contra Strava, 105,2 frente a 104,5 m y 380,0 frente a 380 m.
VENTANA_ALTITUD_M = 80

# Subirlo hace que todas las carreras ya procesadas se vuelvan a pedir a Strava.
VERSION_CALCULO = 1

TABLA_ESTADO = "estado_series"
TABLA_ESFUERZOS = "mejores_esfuerzos"
URL_ACTIVIDAD = "https://www.strava.com/api/v3/activities/{}"
URL_SERIES = "https://www.strava.com/api/v3/activities/{}/streams"
CLAVES_SERIES = "time,distance,altitude,heartrate,moving"
TIPO_CARRERA = "Carrera"
PEDIDOS_POR_CARRERA = 2

# Pedidos que se dejan sin usar. Las series no traen el contador de Strava y se cuentan a
# mano, y una sincronización desde la app gasta unos 8 pedidos en la lista de resúmenes.
MARGEN_BLOQUE = 10
MARGEN_DIA = 50

# La misma carrera se vuelve a procesar solo si cambia más que esto, para que una
# diferencia de redondeo al pasar por la base de datos no la repita en cada sincronización.
TOLERANCIA_DISTANCIA_M = 1
TOLERANCIA_TIEMPO_S = 1

# El resumen de la carga lista las carreras cuya subida calculada se aleja de la de Strava
# más que las dos cosas a la vez, para revisar cómo se porta el suavizado de 80 m.
DESVIO_SUBIDA_PROPORCION = 0.10
DESVIO_SUBIDA_M = 10


def gap_actividad(splits):
    """Calcula el GAP de la actividad entera a partir del GAP de cada km.

    Cada km aporta lo que tardaría a su GAP, así que el último pesa según su distancia
    real aunque no sea un km completo.

    Args:
        splits (list[dict]): El splits_metric del detalle de la actividad.
    Returns:
        float | None: GAP en minutos por km, o None si algún km no trae GAP.
    """
    distancia = segundos = 0.0
    for km in splits or []:
        velocidad = km.get("average_grade_adjusted_speed")
        if not velocidad or velocidad <= 0:
            return None
        distancia += km["distance"]
        segundos += km["distance"] / velocidad
    if distancia <= 0:
        return None
    return segundos / distancia * 1000 / 60


def series_completas(series, esfuerzos):
    """Comprueba que las series llegaron enteras y que los esfuerzos caben en ellas.

    Args:
        series (dict): Las series pedidas con key_by_type.
        esfuerzos (list[dict]): El best_efforts del detalle de la actividad.
    Returns:
        bool: True si se pueden usar los índices de los esfuerzos sobre las series.
    """
    if not all(nombre in series for nombre in ("time", "distance", "moving")):
        return False
    largo = len(series["time"]["data"])
    # Los índices de Strava solo valen sobre la serie completa. Si llegara reducida, la
    # subida y el pulso de cada esfuerzo saldrían de otro tramo de la salida.
    for serie in series.values():
        if len(serie["data"]) != largo or serie.get("original_size", largo) != largo:
            return False
    return all(0 <= e["start_index"] < e["end_index"] < largo for e in esfuerzos)


def _numeros(series, nombre):
    """Devuelve una serie como arreglo de números, o None si no vino o tiene huecos."""
    datos = series.get(nombre, {}).get("data")
    if not datos or any(valor is None for valor in datos):
        return None
    return np.array(datos, dtype=float)


def _suavizar(altitudes, distancias):
    """Promedia la altitud de cada punto con la de los puntos a menos de media ventana."""
    # La ventana va en metros y no en puntos porque unos relojes graban cada segundo y
    # otros cada varios segundos.
    izquierda = np.searchsorted(distancias, distancias - VENTANA_ALTITUD_M / 2, side="left")
    derecha = np.searchsorted(distancias, distancias + VENTANA_ALTITUD_M / 2, side="right")
    acumulada = np.concatenate([[0.0], np.cumsum(altitudes)])
    return (acumulada[derecha] - acumulada[izquierda]) / (derecha - izquierda)


def _subida_y_bajada(altitudes):
    """Suma por separado lo que sube y lo que baja una serie de altitudes."""
    cambios = np.diff(altitudes)
    return float(cambios[cambios > 0].sum()), float(-cambios[cambios < 0].sum())


def subida_total(series):
    """Devuelve la subida de la actividad entera con el mismo suavizado de los esfuerzos."""
    altitudes, distancias = _numeros(series, "altitude"), _numeros(series, "distance")
    if altitudes is None or distancias is None:
        return None
    return _subida_y_bajada(_suavizar(altitudes, distancias))[0]


def datos_de_esfuerzos(esfuerzos, series):
    """Calcula los datos de cada mejor esfuerzo a partir de las series de la actividad.

    Args:
        esfuerzos (list[dict]): El best_efforts del detalle de la actividad.
        series (dict): Las series pedidas con key_by_type, ya revisadas con series_completas.
    Returns:
        list[dict]: Una fila por esfuerzo con las columnas de mejores_esfuerzos, sin strava_id.
    """
    tiempos = _numeros(series, "time")
    distancias = _numeros(series, "distance")
    en_movimiento = np.array(series["moving"]["data"], dtype=bool)
    altitudes = _numeros(series, "altitude")
    if altitudes is not None:
        altitudes = _suavizar(altitudes, distancias)
    pulsos = _numeros(series, "heartrate")

    filas = []
    for esfuerzo in esfuerzos:
        inicio, fin = esfuerzo["start_index"], esfuerzo["end_index"]
        duraciones = np.diff(tiempos[inicio:fin + 1])
        # Un tramo entre dos puntos cuenta como movimiento si Strava marca en movimiento el
        # punto donde termina. Así una pausa del reloj no suma tiempo ni un pulso inventado.
        moviendose = en_movimiento[inicio + 1:fin + 1]
        segundos_moviendose = float(duraciones[moviendose].sum())

        subida = bajada = fc_media = None
        if altitudes is not None:
            subida, bajada = _subida_y_bajada(altitudes[inicio:fin + 1])
        if pulsos is not None and segundos_moviendose > 0:
            medios = (pulsos[inicio:fin] + pulsos[inicio + 1:fin + 1]) / 2
            fc_media = float((medios * duraciones)[moviendose].sum() / segundos_moviendose)

        filas.append({
            "nombre": esfuerzo["name"],
            "distancia_m": float(esfuerzo["distance"]),
            "tiempo_transcurrido_s": int(esfuerzo["elapsed_time"]),
            "tiempo_movimiento_s": int(round(segundos_moviendose)),
            "indice_inicio": int(inicio),
            "indice_fin": int(fin),
            "inicio_m": round(float(distancias[inicio]), 1),
            "fin_m": round(float(distancias[fin]), 1),
            "subida_m": None if subida is None else round(subida, 1),
            "bajada_m": None if bajada is None else round(bajada, 1),
            "fc_media": None if fc_media is None else round(fc_media, 1),
        })
    return filas


def _leer_cabeceras(cabeceras):
    """Lee cuántos pedidos le quedan a la app según Strava, o None si la respuesta no lo dice.

    Strava manda dos contadores, el de lectura y el general, y vale el más apretado.

    Returns:
        tuple | None: Libres en el bloque, libres en el día, cupo del bloque y cupo del día.
    """
    libres, cupos = [], []
    for prefijo in ("X-ReadRateLimit", "X-RateLimit"):
        try:
            limite_bloque, limite_dia = (int(x) for x in cabeceras[f"{prefijo}-Limit"].split(","))
            uso_bloque, uso_dia = (int(x) for x in cabeceras[f"{prefijo}-Usage"].split(","))
        except (KeyError, ValueError):
            continue
        libres.append((limite_bloque - uso_bloque, limite_dia - uso_dia))
        cupos.append((limite_bloque, limite_dia))
    if not libres:
        return None
    return (min(l[0] for l in libres), min(l[1] for l in libres),
            min(c[0] for c in cupos), min(c[1] for c in cupos))


class ContadorStrava:
    """Lleva la cuenta de los pedidos que quedan en el bloque de 15 minutos y en el día."""

    def __init__(self, reloj=None):
        self._reloj = reloj or (lambda: dt.datetime.now(dt.timezone.utc))
        self.pedidos = 0
        self.libres_bloque = self.libres_dia = None
        self._cupo_bloque = self._cupo_dia = None
        self._bloque = None

    def _bloque_actual(self):
        """Devuelve el día UTC y el bloque de 15 minutos en que cae este momento."""
        ahora = self._reloj()
        return ahora.date(), ahora.hour, ahora.minute // 15

    def _renovar(self):
        """Devuelve el cupo entero si empezó otro bloque u otro día desde la última lectura."""
        actual = self._bloque_actual()
        if self._bloque is None or actual == self._bloque:
            return
        if actual[0] != self._bloque[0]:
            self.libres_dia = self._cupo_dia
        self.libres_bloque = self._cupo_bloque
        self._bloque = actual

    def anotar(self, respuesta):
        """Cuenta un pedido, y si la respuesta trae el contador de Strava se queda con ese.

        Args:
            respuesta (requests.Response | None): None si el pedido no llegó a responder,
                que igual se cuenta porque pudo llegar a Strava.
        """
        self.pedidos += 1
        self._renovar()
        lectura = _leer_cabeceras(respuesta.headers) if respuesta is not None else None
        if lectura:
            self.libres_bloque, self.libres_dia, self._cupo_bloque, self._cupo_dia = lectura
            self._bloque = self._bloque_actual()
        elif self.libres_bloque is not None:
            self.libres_bloque -= 1
            self.libres_dia -= 1

    def falta_cupo(self, pedidos):
        """Dice qué límite se pasaría con estos pedidos sin dejar el margen.

        Antes de la primera respuesta no se sabe nada y se deja pasar, porque ese primer
        pedido es el que trae el contador.

        Args:
            pedidos (int): Pedidos que se van a hacer.
        Returns:
            str | None: 'dia', 'bloque', o None si caben.
        """
        self._renovar()
        if self.libres_dia is not None and self.libres_dia - pedidos < MARGEN_DIA:
            return "dia"
        if self.libres_bloque is not None and self.libres_bloque - pedidos < MARGEN_BLOQUE:
            return "bloque"
        return None


class SeriesIncompletas(Exception):
    """Strava devolvió unas series que no cuadran con los índices de los esfuerzos."""


def _pedir(url, token, contador, **parametros):
    """Hace un pedido a Strava y lo cuenta antes de revisar si falló."""
    try:
        respuesta = requests.get(url, headers={"Authorization": f"Bearer {token}"},
                                 params=parametros, timeout=30)
    except requests.RequestException:
        contador.anotar(None)
        raise
    contador.anotar(respuesta)
    respuesta.raise_for_status()
    return respuesta.json()


def _numero(valor):
    """Convierte a número una columna que puede venir vacía de la base de datos."""
    return float(valor or 0)


def _hay_que_procesar(actividad, estado):
    """Decide si una carrera se pide a Strava, comparándola con su fila de estado.

    Args:
        actividad (dict): Fila de actividades_sincronizadas.
        estado (dict | None): Su fila de estado_series, o None si nunca se procesó.
    Returns:
        bool: True si no tiene fila, si cambió de distancia o de tiempo, o si se procesó
            con una versión vieja del cálculo.
    """
    if estado is None:
        return True
    if abs(_numero(actividad["distancia_m"]) - _numero(estado["distancia_m"])) > TOLERANCIA_DISTANCIA_M:
        return True
    if abs(_numero(actividad["tiempo_transcurrido_s"]) - _numero(estado["tiempo_transcurrido_s"])) > TOLERANCIA_TIEMPO_S:
        return True
    # Una carrera sin series no cambia con otra versión del cálculo, así que no se repite.
    return estado["estado"] == "ok" and estado["version_calculo"] < VERSION_CALCULO


def leer_pendientes():
    """Compara las carreras guardadas con estado_series y decide qué falta.

    Returns:
        dict: 'procesar', las filas de actividades_sincronizadas que hay que pedir, de la
            más nueva a la más vieja, y 'quitar', los strava_id con fila de estado que ya
            no son carreras.
    """
    actividades = data_loader._leer_tabla_paginada(
        data_loader.TABLA_SYNC, "strava_id, fecha_actividad, tipo_actividad, distancia_m, tiempo_transcurrido_s")
    estados = {int(e["strava_id"]): e for e in data_loader._leer_tabla_paginada(
        TABLA_ESTADO, "strava_id, estado, distancia_m, tiempo_transcurrido_s, version_calculo",
        orden="strava_id")}

    desde = config.INICIO_SERIES.isoformat()
    carreras = [a for a in actividades
                if a["tipo_actividad"] == TIPO_CARRERA and str(a["fecha_actividad"])[:10] >= desde]
    procesar = [a for a in carreras if _hay_que_procesar(a, estados.get(int(a["strava_id"])))]
    procesar.sort(key=lambda a: str(a["fecha_actividad"]), reverse=True)

    tipos = {int(a["strava_id"]): a["tipo_actividad"] for a in actividades}
    quitar = [strava_id for strava_id in estados if tipos.get(strava_id) != TIPO_CARRERA]
    return {"procesar": procesar, "quitar": quitar}


def _descargar(strava_id, token, contador):
    """Pide a Strava el detalle y las series de una carrera.

    Returns:
        tuple[dict, dict | None]: El detalle y las series, o None en lugar de las series
            si la carrera no tiene, como las que se cargan a mano.
    """
    detalle = _pedir(URL_ACTIVIDAD.format(strava_id), token, contador)
    if detalle.get("manual"):
        return detalle, None
    try:
        series = _pedir(URL_SERIES.format(strava_id), token, contador,
                        keys=CLAVES_SERIES, key_by_type="true")
    except requests.HTTPError as error:
        if error.response is not None and error.response.status_code == 404:
            return detalle, None
        raise
    if not isinstance(series, dict) or not all(n in series for n in ("time", "distance", "moving")):
        return detalle, None
    if not series_completas(series, detalle.get("best_efforts") or []):
        raise SeriesIncompletas(f"Las series de {strava_id} no cuadran con sus esfuerzos")
    return detalle, series


def _filas(actividad, detalle, series):
    """Arma la fila de estado y las de esfuerzos que se guardan de una carrera.

    Args:
        actividad (dict): Fila de actividades_sincronizadas.
        detalle (dict): Detalle de la actividad en Strava.
        series (dict | None): Sus series, o None si no tiene.
    Returns:
        tuple[dict, list[dict]]: La fila de estado_series y las de mejores_esfuerzos.
    """
    strava_id = int(actividad["strava_id"])
    # La distancia y el tiempo se copian de la tabla de actividades y no del detalle,
    # porque luego se comparan con ella para saber si la carrera cambió.
    estado = {
        "strava_id": strava_id,
        "estado": "ok" if series else "sin_series",
        "gap_min_km": gap_actividad(detalle.get("splits_metric")) if series else None,
        "distancia_m": _numero(actividad["distancia_m"]),
        "tiempo_transcurrido_s": _numero(actividad["tiempo_transcurrido_s"]),
        "version_calculo": VERSION_CALCULO,
    }
    esfuerzos = []
    if series:
        esfuerzos = [{"strava_id": strava_id, **fila}
                     for fila in datos_de_esfuerzos(detalle.get("best_efforts") or [], series)]
    return estado, esfuerzos


def _escribir(strava_id, estado, esfuerzos):
    """Reemplaza lo guardado de una carrera, con la fila de estado al final."""
    cliente = data_loader._cliente_supabase()
    # La fila de estado se borra primero y se escribe al último. Si algo falla en medio,
    # la carrera queda sin fila y se reintenta entera, nunca con esfuerzos a medias.
    cliente.table(TABLA_ESTADO).delete().eq("strava_id", strava_id).execute()
    cliente.table(TABLA_ESFUERZOS).delete().eq("strava_id", strava_id).execute()
    if esfuerzos:
        cliente.table(TABLA_ESFUERZOS).insert(esfuerzos).execute()
    cliente.table(TABLA_ESTADO).insert(estado).execute()


def _quitar(strava_id):
    """Borra los esfuerzos y la fila de estado de una actividad que dejó de ser carrera."""
    cliente = data_loader._cliente_supabase()
    # Aquí la fila de estado va al último, porque es la que marca que falta limpiar.
    cliente.table(TABLA_ESFUERZOS).delete().eq("strava_id", strava_id).execute()
    cliente.table(TABLA_ESTADO).delete().eq("strava_id", strava_id).execute()


def _revisar(actividad, detalle, series, resumen):
    """Anota en el resumen los km sin GAP y la subida que se aleja de la de Strava."""
    fecha, strava_id = str(actividad["fecha_actividad"]), int(actividad["strava_id"])
    sin_gap = [km.get("split") for km in detalle.get("splits_metric") or []
               if not km.get("average_grade_adjusted_speed")]
    if sin_gap:
        resumen["km_sin_gap"].append({"fecha": fecha, "strava_id": strava_id, "km": sin_gap})

    propia, de_strava = subida_total(series), detalle.get("total_elevation_gain")
    if propia is None or de_strava is None:
        return
    desvio = abs(propia - de_strava)
    if desvio > DESVIO_SUBIDA_M and desvio > DESVIO_SUBIDA_PROPORCION * de_strava:
        resumen["subida_distinta"].append({"fecha": fecha, "strava_id": strava_id,
                                           "calculada_m": round(propia, 1), "strava_m": de_strava})


def resumen_vacio():
    """Devuelve el resumen de un lote antes de procesar ninguna carrera."""
    return {"procesadas": 0, "sin_series": 0, "quitadas": 0, "pendientes": 0, "pedidos": 0,
            "parada": None, "km_sin_gap": [], "subida_distinta": [], "fallidas": [],
            "carreras_sin_series": []}


def procesar_pendientes(maximo=None, contador=None, omitir=(), resumen=None, progreso=None):
    """Procesa las carreras pendientes hasta acabar, llegar al máximo o acercarse al límite.

    Nunca espera. Si se acerca al límite de Strava, se detiene y deja el resto para la
    próxima vez. Si no hay nada que pedir, no pide ni el token.

    Args:
        maximo (int | None): Carreras que se piden como mucho, o None para todas.
        contador (ContadorStrava | None): Para seguir la cuenta de un lote anterior.
        omitir (set[int]): strava_id que no se piden esta vez, como los que ya fallaron.
        resumen (dict | None): Resumen de un lote anterior para seguir sumando en él. Así
            un script que se corta a mitad conserva lo que alcanzó a hacer.
        progreso (callable | None): Se llama con la fila de cada carrera intentada y cómo
            quedó, 'ok', 'sin_series' o 'fallida'.
    Returns:
        dict: Cuántas quedaron 'procesadas', 'sin_series', 'quitadas' y 'pendientes',
            'pedidos' a Strava, 'parada' con el motivo si se detuvo antes de acabar,
            que puede ser 'bloque', 'dia', 'exceso', 'strava' o 'supabase', y las listas
            'km_sin_gap', 'subida_distinta', 'fallidas' y 'carreras_sin_series' para
            revisar. Cada fallida trae su 'motivo', 'no_cuadra' o 'no_existe'.
    """
    contador = contador or ContadorStrava()
    pedidos_antes = contador.pedidos
    resumen = resumen if resumen is not None else resumen_vacio()
    resumen["parada"] = None
    try:
        pendientes = leer_pendientes()
        for strava_id in pendientes["quitar"]:
            _quitar(strava_id)
            resumen["quitadas"] += 1
    except Exception:
        logger.exception("No se pudo leer o limpiar lo guardado de las series")
        resumen["parada"] = "supabase"
        return resumen

    cola, token, hechas, intentadas = pendientes["procesar"], None, 0, 0
    for actividad in cola:
        strava_id = int(actividad["strava_id"])
        if strava_id in omitir:
            continue
        if maximo is not None and intentadas >= maximo:
            break
        resumen["parada"] = contador.falta_cupo(PEDIDOS_POR_CARRERA)
        if resumen["parada"]:
            break

        carrera = {"fecha": str(actividad["fecha_actividad"]), "strava_id": strava_id}
        try:
            token = token or data_loader._obtener_access_token()
            intentadas += 1
            detalle, series = _descargar(strava_id, token, contador)
        except SeriesIncompletas:
            logger.exception("Se deja pendiente la carrera %s", strava_id)
            resumen["fallidas"].append({**carrera, "motivo": "no_cuadra"})
            if progreso:
                progreso(actividad, "fallida")
            continue
        except requests.HTTPError as error:
            codigo = error.response.status_code if error.response is not None else None
            logger.exception("Strava respondió %s con la carrera %s", codigo, strava_id)
            # Una actividad borrada en Strava da 404 hasta que la sincronización la quite,
            # así que se salta sin detener a las demás.
            if codigo == 404:
                resumen["fallidas"].append({**carrera, "motivo": "no_existe"})
                if progreso:
                    progreso(actividad, "fallida")
                continue
            # Un exceso de pedidos nunca marca la carrera como sin series, queda pendiente.
            resumen["parada"] = "exceso" if codigo == 429 else "strava"
            break
        except Exception:
            logger.exception("No se pudo pedir a Strava la carrera %s", strava_id)
            resumen["parada"] = "strava"
            break

        estado, esfuerzos = _filas(actividad, detalle, series)
        try:
            _escribir(strava_id, estado, esfuerzos)
        except Exception:
            # Si Supabase no guarda, seguir solo gastaría pedidos que habría que repetir.
            logger.exception("No se pudo guardar la carrera %s", strava_id)
            resumen["parada"] = "supabase"
            break

        hechas += 1
        resumen["procesadas" if series else "sin_series"] += 1
        if series:
            _revisar(actividad, detalle, series, resumen)
        else:
            resumen["carreras_sin_series"].append({**carrera, "manual": bool(detalle.get("manual"))})
        if progreso:
            progreso(actividad, "ok" if series else "sin_series")

    resumen["pendientes"] = len(cola) - hechas
    resumen["pedidos"] += contador.pedidos - pedidos_antes
    return resumen
