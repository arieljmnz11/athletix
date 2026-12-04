"""
Cálculos sobre el detalle y las series de una carrera de Strava.

Reciben lo que devuelve la API y calculan el GAP de la actividad y los datos de cada
mejor esfuerzo, sin leer ni escribir nada.
"""

import numpy as np

# Ancho en metros de la media móvil que suaviza la altitud antes de sumar subidas. Se
# calibró el 04/12/2026 contra Strava, 105,2 frente a 104,5 m y 380,0 frente a 380 m.
VENTANA_ALTITUD_M = 80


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
