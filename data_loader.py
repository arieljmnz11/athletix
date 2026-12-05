"""
Módulo de Adquisición de Datos del SII Athletix.
Implementa la capa de entrada del sistema con una estrategia híbrida:
1. Carga inicial (backfill) desde el CSV histórico exportado de Strava.
2. Sincronización vía API REST de Strava (OAuth 2.0), que revisa el historial
   completo en cada pasada: añade lo nuevo, actualiza lo que cambió y borra lo
   que ya no existe en Strava.
El resultado se persiste en Supabase (antes en un CSV local), actuando como
capa de almacenamiento que sobrevive a los reinicios del entorno en la nube.
"""
import os                                     # Acceso a variables de entorno
import logging
import pandas as pd                           # Manejo de datos tabulares
import re
import numpy as np
import requests                               # Cliente HTTP para la API de Strava
import metricas_fc
import datetime as dt
import config
from dotenv import load_dotenv                # Carga del archivo .env local
from supabase import create_client, Client    # Cliente de la base de datos en la nube

load_dotenv()  # Lee el .env local; en la nube no hace nada (las llaves ya están en Secrets)

# El detalle técnico de cada fallo va a la terminal y a la pantalla solo llega qué hacer.
logger = logging.getLogger(__name__)

RUTA_CSV = "actividades_strava.csv"  # CSV histórico exportado de Strava (se queda en el repo)
MAX_PAGINAS_STRAVA = 50              # Tope de seguridad, unas 10 000 actividades de 200 en 200
TAMANO_LOTE_BORRADO = 100            # Los id a borrar viajan en la dirección de la petición
# Si de golpe sobra más que esta fracción de la tabla no se borra nada, porque es más
# probable un fallo de Strava que tantos borrados reales. El mínimo evita que en una tabla
# pequeña el tope impida borrar incluso una sola actividad.
PROPORCION_MAXIMA_BORRADO = 0.05
MINIMO_BORRADO_PERMITIDO = 10
URL_TOKEN = "https://www.strava.com/oauth/token"
URL_ACTIVIDADES = "https://www.strava.com/api/v3/athlete/activities"
TABLA_FC = "fc_manual"
TAMANO_PAGINA = 1000
TAMANO_LOTE_UPSERT = 500

TABLA_SYNC = "actividades_sincronizadas"  # Tabla de Supabase que reemplaza al CSV incremental

TABLA_AJUSTES = "ajustes"

# Traduce entre el nombre de columna que usa el DataFrame interno y el de la tabla en Supabase
MAPA_COLUMNAS_SYNC = {
    "Fecha de la actividad": "fecha_actividad",
    "Tipo de actividad": "tipo_actividad",
    "Distancia.1": "distancia_m",
    "Tiempo en movimiento": "tiempo_movimiento_s",
    "Tiempo transcurrido": "tiempo_transcurrido_s",
    "Desnivel positivo": "desnivel_positivo_m",
    "Ritmo cardiaco promedio": "fc_promedio",
    "Ritmo cardiaco máximo": "fc_maxima",
    "Id de Strava": "strava_id",
    "Velocidad promedio": "velocidad_promedio",
}
# Traducción de los tipos de deporte que devuelve la API (inglés) al formato del CSV (español)
TIPOS_API_A_CSV = {
    "Run": "Carrera", "TrailRun": "Carrera", "VirtualRun": "Carrera",
    "Ride": "Bicicleta", "VirtualRide": "Bicicleta", "MountainBikeRide": "Bicicleta",
    "GravelRide": "Bicicleta", "EBikeRide": "Bicicleta",
    "Walk": "Caminata", "Hike": "Senderismo", "Swim": "Natación",
    "Workout": "Entrenamiento", "WeightTraining": "Entrenamiento con pesas",
    "Rowing": "Remo",
}

_supabase: Client | None = None  # Cliente cacheado; se crea una sola vez por sesión

def _cliente_supabase():
    """Crea (o reutiliza) el cliente de Supabase a partir de las credenciales del entorno."""
    global _supabase
    if _supabase is None:
        _supabase = create_client(os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_KEY"))
    return _supabase

def credenciales_strava_disponibles():
    """Indica si las tres credenciales de Strava están presentes en el .env."""
    claves = ["STRAVA_CLIENT_ID", "STRAVA_CLIENT_SECRET", "STRAVA_REFRESH_TOKEN"]
    return all(os.getenv(k) for k in claves)

def _obtener_access_token():
    """Canjea el refresh token por un access token temporal (válido ~6 horas)."""
    payload = {
        "client_id": os.getenv("STRAVA_CLIENT_ID"),
        "client_secret": os.getenv("STRAVA_CLIENT_SECRET"),
        "refresh_token": os.getenv("STRAVA_REFRESH_TOKEN"),
        "grant_type": "refresh_token",
    }
    respuesta = requests.post(URL_TOKEN, data=payload, timeout=30)
    respuesta.raise_for_status()
    return respuesta.json().get("access_token")

def _descargar_actividades(access_token, max_paginas=MAX_PAGINAS_STRAVA):
    """Descarga el resumen de todas las actividades, de 200 en 200, sin pedir su detalle.

    Args:
        access_token (str): Token temporal de la API.
        max_paginas (int): Tope de seguridad de páginas.
    Returns:
        tuple[list, bool]: Las actividades y si la descarga llegó hasta la última página.
    """
    cabecera = {"Authorization": f"Bearer {access_token}"}
    acumulado = []
    for pagina in range(1, max_paginas + 1):
        parametros = {"per_page": 200, "page": pagina}
        respuesta = requests.get(URL_ACTIVIDADES, headers=cabecera, params=parametros, timeout=30)
        respuesta.raise_for_status()
        lote = respuesta.json()
        if not lote:
            return acumulado, True
        acumulado.extend(lote)
    return acumulado, False

def _json_a_formato_csv(actividades):
    """Convierte el JSON de la API al mismo esquema de columnas que usaba el CSV."""
    if not actividades:
        return pd.DataFrame()
    df = pd.json_normalize(actividades)
    tipo_origen = "sport_type" if "sport_type" in df.columns else "type"
    salida = pd.DataFrame()
    salida["Fecha de la actividad"] = df.get("start_date_local")
    salida["Tipo de actividad"] = df[tipo_origen].map(TIPOS_API_A_CSV).fillna(df[tipo_origen])
    salida["Distancia.1"] = df.get("distance")
    salida["Tiempo en movimiento"] = df.get("moving_time")
    # El tiempo transcurrido incluye las paradas; es el tiempo oficial de una competición,
    # mientras que el de movimiento es el que refleja la carga real de entrenamiento.
    salida["Tiempo transcurrido"] = df.get("elapsed_time")
    salida["Desnivel positivo"] = df.get("total_elevation_gain")
    salida["Ritmo cardiaco promedio"] = df.get("average_heartrate")
    # El máximo por actividad es un suelo observado de la FC máxima real del atleta,
    # más informado que una estimación por edad.
    salida["Ritmo cardiaco máximo"] = df.get("max_heartrate")
    # Es la clave única de la tabla: dos actividades pueden empezar en el mismo instante,
    # pero nunca comparten id.
    salida["Id de Strava"] = df.get("id")
    salida["Velocidad promedio"] = df.get("average_speed")
    return salida

def _df_a_registros_sync(df):
    """Traduce el DataFrame homologado a una lista de diccionarios lista para Supabase."""
    tabla = df.rename(columns=MAPA_COLUMNAS_SYNC)[list(MAPA_COLUMNAS_SYNC.values())]
    registros = tabla.to_dict(orient="records")
    # to_dict() conserva los NaN como float('nan'); hay que limpiarlos aquí, ya como
    # objetos Python sueltos, porque dentro de una columna float64 el .where(..., None)
    # no funciona: pandas no puede guardar None en una columna numérica y lo revierte a NaN.
    return [
        {clave: (None if isinstance(valor, float) and pd.isna(valor) else valor)
         for clave, valor in registro.items()}
        for registro in registros
    ]

def _leer_tabla_paginada(tabla, columnas, columna_filtro=None, valor_filtro=None, orden="id"):
    """Descarga una tabla completa sorteando el tope de 1000 filas por petición de la API.

    Args:
        tabla (str): Nombre de la tabla en Supabase.
        columnas (str): Lista de columnas en formato de la API.
        columna_filtro (str | None): Columna sobre la que filtrar, si aplica.
        valor_filtro: Valor exacto que debe tomar esa columna.
        orden (str): Columna única que fija el orden de las páginas, para las tablas sin id.
    Returns:
        list[dict]: Todas las filas encontradas.
    """
    filas = []
    desde = 0
    while True:
        consulta = _cliente_supabase().table(tabla).select(columnas)
        if columna_filtro is not None:
            consulta = consulta.eq(columna_filtro, valor_filtro)
        lote = consulta.order(orden).range(desde, desde + TAMANO_PAGINA - 1).execute().data
        if not lote:
            break
        filas.extend(lote)
        if len(lote) < TAMANO_PAGINA:
            break
        desde += TAMANO_PAGINA
    return filas

def _leer_sync_supabase():
    """Descarga lo sincronizado hasta ahora y lo devuelve con los nombres de columna originales."""
    filas = _leer_tabla_paginada(TABLA_SYNC, "*")
    if not filas:
        return pd.DataFrame()
    tabla = pd.DataFrame(filas)
    mapa_inverso = {v: k for k, v in MAPA_COLUMNAS_SYNC.items()}
    tabla = tabla.rename(columns=mapa_inverso)
    return tabla[[c for c in MAPA_COLUMNAS_SYNC.keys() if c in tabla.columns]]

def _hhmmss_a_segundos(valor):
    """Convierte 'HH:MM:SS' o 'MM:SS' a segundos, o None si el texto no es un tiempo."""
    partes = valor.split(":")
    if not 2 <= len(partes) <= 3:
        return None
    try:
        numeros = [int(p) for p in partes]
    except ValueError:
        return None
    while len(numeros) < 3:
        numeros.insert(0, 0)
    return numeros[0] * 3600 + numeros[1] * 60 + numeros[2]

def parsear_serie_fc(texto):
    """Convierte el texto copiado del reloj en una serie ordenada de tiempo y pulso.

    Args:
        texto (str): Filas con tiempo y pulso separados por tabulador, coma o espacios.
    Returns:
        pd.DataFrame: Columnas 'tiempo_s' y 'fc_ppm', ordenadas y sin tiempos repetidos.
    """
    filas = []
    for linea in texto.splitlines():
        # Las líneas de cabecera y los separadores se descartan solos al fallar el parseo.
        partes = [p for p in re.split(r"[\t,;]|\s+", linea.strip()) if p]
        if len(partes) < 2:
            continue
        segundos = _hhmmss_a_segundos(partes[0])
        if segundos is None:
            continue
        try:
            pulso = int(round(float(partes[1].replace(",", "."))))
        except ValueError:
            continue
        filas.append({"tiempo_s": segundos, "fc_ppm": pulso})
    if not filas:
        return pd.DataFrame(columns=["tiempo_s", "fc_ppm"])
    serie = pd.DataFrame(filas).drop_duplicates(subset="tiempo_s", keep="last")
    return serie.sort_values("tiempo_s").reset_index(drop=True)

def guardar_fc_manual(fecha_actividad, serie):
    """Persiste la serie de pulso de una actividad reemplazando las muestras repetidas.

    Args:
        fecha_actividad (str): Clave de la actividad, idéntica a la que guarda Strava.
        serie (pd.DataFrame): Salida de parsear_serie_fc.
    Returns:
        tuple[int, str]: Muestras guardadas y mensaje de estado.
    """
    if serie.empty:
        return 0, "No se reconoció ninguna muestra en el texto pegado."
    registros = [
        {"fecha_actividad": fecha_actividad, "tiempo_s": int(f.tiempo_s), "fc_ppm": int(f.fc_ppm)}
        for f in serie.itertuples()
    ]
    try:
        _cliente_supabase().table(TABLA_FC).upsert(
            registros, on_conflict="fecha_actividad,tiempo_s"
        ).execute()
        return len(registros), f"Se guardaron {len(registros)} muestras de pulso."
    except Exception:
        logger.exception("No se pudo guardar la serie de pulso de %s", fecha_actividad)
        return 0, "No se pudo guardar la serie. Vuelve a intentarlo en un rato, el texto pegado sigue en el cuadro."

def leer_fc_manual(fecha_actividad=None):
    """Recupera las muestras de pulso cargadas a mano, de una actividad o de todas.

    Si la tabla no responde deja pasar el error, para que quien llama avise de que los
    números se calcularon sin el pulso manual en vez de darlo por vacío.

    Args:
        fecha_actividad (str | None): Clave de la actividad, o None para leerlas todas.
    Returns:
        pd.DataFrame: Columnas 'fecha_actividad', 'tiempo_s' y 'fc_ppm', ordenadas
            cronológicamente dentro de cada actividad.
    """
    columnas_vacias = ["fecha_actividad", "tiempo_s", "fc_ppm"]
    filtro = "fecha_actividad" if fecha_actividad is not None else None
    filas = _leer_tabla_paginada(TABLA_FC, "id, fecha_actividad, tiempo_s, fc_ppm",
                                 filtro, fecha_actividad)
    if not filas:
        return pd.DataFrame(columns=columnas_vacias)

    # La lectura paginada ordena por id, que es el orden de inserción: al reescribir una
    # serie las muestras nuevas quedan al final y np.diff daría duraciones negativas.
    tabla = pd.DataFrame(filas)[columnas_vacias]
    return tabla.sort_values(["fecha_actividad", "tiempo_s"]).reset_index(drop=True)

def borrar_fc_manual(fecha_actividad):
    """Elimina todas las muestras de pulso cargadas para una actividad.

    Args:
        fecha_actividad (str): Clave de la actividad cuya serie se descarta.
    Returns:
        tuple[int, str]: Muestras eliminadas y mensaje de estado.
    """
    try:
        respuesta = _cliente_supabase().table(TABLA_FC).delete().eq(
            "fecha_actividad", fecha_actividad
        ).execute()
        borradas = len(respuesta.data or [])
        return borradas, f"Se eliminaron {borradas} muestras de {config.fecha_hora_corta(fecha_actividad)}."
    except Exception:
        logger.exception("No se pudo borrar la serie de pulso de %s", fecha_actividad)
        return 0, "No se pudo borrar la serie y sigue guardada. Vuelve a intentarlo en un rato."

def resumen_fc_manual(muestras=None):
    """Resume por actividad la FC media ponderada, la FC máxima, las muestras y la duración.

    Args:
        muestras (pd.DataFrame | None): Salida de leer_fc_manual, o None para leerla aquí.
    Returns:
        pd.DataFrame: Una fila por actividad con serie cargada.
    """
    columnas_vacias = ["fecha_actividad", "fc_media_manual", "fc_maxima_manual",
                       "muestras", "duracion_s"]
    if muestras is None:
        muestras = leer_fc_manual()
    if muestras.empty:
        return pd.DataFrame(columns=columnas_vacias)
    filas = []
    for clave, grupo in muestras.groupby("fecha_actividad"):
        grupo = grupo.sort_values("tiempo_s")
        tiempos = grupo["tiempo_s"].to_numpy(dtype=float)
        pulsos = grupo["fc_ppm"].to_numpy(dtype=float)
        filas.append({
            "fecha_actividad": clave,
            "fc_media_manual": metricas_fc.media_ponderada_por_tiempo(tiempos, pulsos),
            "fc_maxima_manual": float(pulsos.max()),
            "muestras": len(tiempos),
            # Se cuenta desde la hora de inicio, igual que el tiempo de la actividad en
            # Strava, para poder comparar una serie con las actividades de su día.
            "duracion_s": float(tiempos[-1]),
        })
    return pd.DataFrame(filas)

def leer_actividades_sincronizadas():
    """Devuelve la tabla sincronizada con los nombres de columna originales."""
    return _leer_sync_supabase()

def buscar_series_sin_actividad(resumen, actividades):
    """Encuentra las series de pulso cuya hora de inicio ya no tiene actividad y propone destino.

    Args:
        resumen (pd.DataFrame): Salida de resumen_fc_manual.
        actividades (pd.DataFrame): Salida de leer_actividades_sincronizadas.
    Returns:
        list[dict]: Una entrada por serie sin actividad, con su clave, muestras, duración y
            las actividades candidatas del mismo día, de la más probable a la menos.
    """
    # Con la tabla vacía todas las series parecerían huérfanas, y lo más probable es que
    # la lectura haya fallado, así que no se señala ninguna.
    if resumen.empty or actividades.empty:
        return []

    claves = set(actividades["Fecha de la actividad"].astype(str))
    con_serie = set(resumen["fecha_actividad"])
    # Solo pueden recibir la serie las actividades a las que el pulso manual completaría,
    # sin pulso propio de Strava y sin otra serie que se mezcle con esta.
    libres = actividades[actividades["Ritmo cardiaco promedio"].isna()
                         & ~actividades["Fecha de la actividad"].astype(str).isin(con_serie)]

    huerfanas = []
    for serie in resumen.to_dict("records"):
        clave = serie["fecha_actividad"]
        if clave in claves:
            continue
        inicio = pd.to_datetime(clave, utc=True, errors="coerce")
        candidatas = []
        for actividad in libres.to_dict("records"):
            clave_actividad = str(actividad["Fecha de la actividad"])
            if clave_actividad[:10] != clave[:10]:
                continue
            # La serie a veces cubre el tiempo en movimiento y a veces el transcurrido,
            # según cómo el reloj trate las pausas, así que vale el más cercano de los dos.
            tiempos = [t for t in (actividad["Tiempo en movimiento"], actividad["Tiempo transcurrido"])
                       if pd.notna(t)]
            if not tiempos:
                continue
            distancia = actividad.get("Distancia.1")
            candidatas.append({
                "clave": clave_actividad,
                "tipo": actividad["Tipo de actividad"],
                "distancia_km": float(distancia) / 1000 if pd.notna(distancia) else None,
                "duracion_s": float(actividad["Tiempo en movimiento"]),
                "diferencia_s": min(abs(serie["duracion_s"] - float(t)) for t in tiempos),
                "separacion_s": abs((pd.to_datetime(clave_actividad, utc=True) - inicio).total_seconds()),
            })
        candidatas.sort(key=lambda c: (c["diferencia_s"], c["separacion_s"]))
        huerfanas.append({"clave": clave, "muestras": int(serie["muestras"]),
                          "duracion_s": serie["duracion_s"], "candidatas": candidatas})
    return huerfanas

def reasignar_fc_manual(clave_vieja, clave_nueva):
    """Mueve todas las muestras de una serie de pulso a otra actividad.

    Args:
        clave_vieja (str): Hora de inicio con la que está guardada la serie.
        clave_nueva (str): Hora de inicio de la actividad que la recibe.
    Returns:
        tuple[int, str]: Muestras movidas y mensaje de estado.
    """
    try:
        # Si el destino ya tuviera pulso, las dos series se mezclarían o chocarían por tiempo_s.
        ocupada = _cliente_supabase().table(TABLA_FC).select("id").eq(
            "fecha_actividad", clave_nueva
        ).limit(1).execute().data
        if ocupada:
            return 0, "Esa actividad ya tiene una serie de pulso, así que no se movió nada."
        # Es una sola actualización, así que se mueven todas las muestras o ninguna.
        respuesta = _cliente_supabase().table(TABLA_FC).update(
            {"fecha_actividad": clave_nueva}
        ).eq("fecha_actividad", clave_vieja).execute()
        movidas = len(respuesta.data or [])
        if not movidas:
            return 0, "No se encontró la serie, puede que ya se haya movido o borrado."
        return movidas, f"Se movieron {movidas} muestras de pulso a la actividad elegida."
    except Exception:
        logger.exception("No se pudo mover la serie de pulso de %s a %s", clave_vieja, clave_nueva)
        return 0, "No se pudo mover la serie y sigue donde estaba. Vuelve a intentarlo en un rato."

def listar_actividades_sin_fc(datos=None):
    """Lista las actividades sincronizadas sin pulso, para saber dónde cargar la serie.

    Args:
        datos (pd.DataFrame | None): Tabla ya leída con leer_actividades_sincronizadas,
            o None para leerla aquí.
    Returns:
        pd.DataFrame: Fecha y tipo de las actividades sin pulso, de la más reciente a la más antigua.
    """
    if datos is None:
        datos = _leer_sync_supabase()
    if datos.empty or "Ritmo cardiaco promedio" not in datos.columns:
        return pd.DataFrame(columns=["Fecha de la actividad", "Tipo de actividad"])
    sin_fc = datos[datos["Ritmo cardiaco promedio"].isna()]
    return sin_fc[["Fecha de la actividad", "Tipo de actividad"]].sort_values(
        "Fecha de la actividad", ascending=False
    )

def leer_ajustes():
    """Lee la fila única de ajustes personales.

    Si la tabla no responde deja pasar el error, porque un fallo no es lo mismo que una
    tabla vacía y la aplicación tiene que avisar de que está usando el respaldo.

    Returns:
        dict | None: Los ajustes guardados, o None si la tabla está vacía.
    """
    respuesta = (_cliente_supabase()
                 .table(TABLA_AJUSTES)
                 .select("*")
                 .eq("id", 1)
                 .execute())
    return respuesta.data[0] if respuesta.data else None

def guardar_ajustes(valores):
    """Guarda la fila única de ajustes, creándola si todavía no existe.

    Args:
        valores (dict): Campos a modificar, con los nombres de columna de la tabla.
    Returns:
        bool: True si la escritura llegó a la base de datos.
    """
    # El id va dentro de los datos para que el upsert cree la fila en una instalación
    # nueva. Con update, si la fila no existía no se guardaba nada y aun así se avisaba de éxito.
    datos = {**valores, "id": 1}
    # La marca de tiempo se escribe desde Python porque el valor por defecto de la
    # columna solo se aplica al insertar, nunca al modificar una fila que ya existe.
    datos["actualizado_en"] = dt.datetime.now(config.ZONA_HORARIA).isoformat()
    try:
        _cliente_supabase().table(TABLA_AJUSTES).upsert(datos, on_conflict="id").execute()
        return True
    except Exception:
        logger.exception("No se pudieron guardar los ajustes")
        return False
    
def _mismo_registro(nuevo, guardado):
    """Indica si un registro de Strava coincide, columna por columna, con la fila guardada."""
    for columna, valor in nuevo.items():
        actual = guardado.get(columna)
        # Los decimales se comparan con tolerancia porque pasan por la base de datos.
        if isinstance(valor, float) and isinstance(actual, (int, float)):
            if abs(valor - actual) > 1e-6:
                return False
        elif valor != actual:
            return False
    return True

def _planificar_sincronizacion(registros, guardadas):
    """Compara lo que hay en Strava con lo guardado y decide qué escribir y qué borrar.

    Args:
        registros (list[dict]): Actividades de Strava ya traducidas a columnas de la tabla.
        guardadas (list[dict]): Filas actuales de la tabla, con esas mismas columnas.
    Returns:
        dict: 'altas' y 'cambios', registros que hay que escribir, y 'bajas', los
            strava_id guardados que ya no existen en Strava.
    """
    por_id = {int(fila["strava_id"]): fila for fila in guardadas}
    en_strava = {int(registro["strava_id"]) for registro in registros}
    altas = [r for r in registros if int(r["strava_id"]) not in por_id]
    cambios = [r for r in registros if int(r["strava_id"]) in por_id
               and not _mismo_registro(r, por_id[int(r["strava_id"])])]
    bajas = [strava_id for strava_id in por_id if strava_id not in en_strava]
    return {"altas": altas, "cambios": cambios, "bajas": bajas}

MENSAJE_FALLO_SINCRONIZACION = "No se pudo terminar la sincronización. Vuelve a intentarlo en un rato."

def _mensaje_error_strava(codigo):
    """Traduce el código de error de Strava en un mensaje que diga qué hacer."""
    # El 400 llega del canje del token cuando el refresh token o el secreto no valen.
    if codigo in (400, 401, 403):
        return ("Strava no aceptó tus credenciales. Revisa las llaves de Strava en el .env o en "
                "los Secrets de Streamlit Cloud.")
    if codigo == 429:
        return ("Strava pausó la sincronización por exceso de peticiones. Espera unos 15 minutos "
                "y vuelve a intentarlo.")
    if codigo >= 500:
        return "Strava no está respondiendo bien ahora mismo. Vuelve a intentarlo más tarde."
    return MENSAJE_FALLO_SINCRONIZACION

def _contar(cantidad, singular, plural):
    """Escribe una cantidad con la palabra en singular o plural según corresponda."""
    return f"{cantidad} {singular if cantidad == 1 else plural}"

def _resultado(cambios=0, exito="", info="", aviso="", error=""):
    """Agrupa el resultado de una sincronización con un texto por cada color de aviso."""
    return {"cambios": cambios, "exito": exito, "info": info, "aviso": aviso, "error": error}

def sincronizar_con_strava():
    """
    Revisa el historial completo de Strava y deja la tabla igual que allí: añade lo
    nuevo, actualiza lo que cambió y borra lo que ya no existe. Solo pide la lista de
    resúmenes, un pedido por cada 200 actividades, nunca el detalle de cada una. El
    pulso manual vive en otra tabla sin llave foránea y no se toca nunca.
    Devuelve un diccionario con el número de cambios y un texto por color de aviso,
    vacío si no aplica. Las protecciones que impiden borrar van en 'aviso' y no en
    'error', porque no son un fallo.
    """
    if not credenciales_strava_disponibles():
        return _resultado(error="Faltan credenciales de Strava en el archivo .env.")
    try:
        token = _obtener_access_token()
        crudas, completa = _descargar_actividades(token)
        nuevas = _json_a_formato_csv(crudas)
        if nuevas.empty:
            return _resultado(aviso="Strava no devolvió ninguna actividad, así que no se cambió nada.")

        # Una actividad subida durante la descarga desplaza las páginas y puede llegar dos
        # veces, y Postgres rechaza un lote que repita la clave del upsert.
        nuevas = nuevas.drop_duplicates(subset="Id de Strava", keep="last")
        guardadas = _leer_tabla_paginada(TABLA_SYNC, ", ".join(MAPA_COLUMNAS_SYNC.values()))
        plan = _planificar_sincronizacion(_df_a_registros_sync(nuevas), guardadas)

        # Las altas van antes que las bajas: al resubir un archivo la actividad nueva entra
        # antes de borrar la vieja, y si la escritura falla no se llega a borrar nada.
        escribir = plan["altas"] + plan["cambios"]
        for inicio in range(0, len(escribir), TAMANO_LOTE_UPSERT):
            _cliente_supabase().table(TABLA_SYNC).upsert(
                escribir[inicio:inicio + TAMANO_LOTE_UPSERT], on_conflict="strava_id"
            ).execute()

        # Un fallo de Strava que devolviera una lista corta no debe poder vaciar la tabla.
        bajas, aviso = plan["bajas"], ""
        if bajas and not completa:
            aviso = "No se borró nada porque la descarga no llegó hasta la última página."
            bajas = []
        elif len(bajas) > max(PROPORCION_MAXIMA_BORRADO * len(guardadas), MINIMO_BORRADO_PERMITIDO):
            aviso = (f"Hay {len(bajas)} actividades guardadas que ya no aparecen en Strava, "
                     "demasiadas de golpe para borrarlas solas. Revisa tu cuenta de Strava.")
            bajas = []
        for inicio in range(0, len(bajas), TAMANO_LOTE_BORRADO):
            _cliente_supabase().table(TABLA_SYNC).delete().in_(
                "strava_id", bajas[inicio:inicio + TAMANO_LOTE_BORRADO]
            ).execute()

        cambios = len(escribir) + len(bajas)
        if not cambios:
            if aviso:
                return _resultado(aviso="No se cambió nada. " + aviso)
            return _resultado(info="Sin cambios. Ya estás al día.")
        return _resultado(
            cambios,
            exito=(f"Sincronizado con Strava. {_contar(len(plan['altas']), 'nueva', 'nuevas')}, "
                   f"{_contar(len(plan['cambios']), 'actualizada', 'actualizadas')} y "
                   f"{_contar(len(bajas), 'borrada', 'borradas')}."),
            aviso=aviso,
        )
    except requests.exceptions.HTTPError as error:
        codigo = error.response.status_code
        logger.exception("Strava respondió %s al sincronizar: %s", codigo, error.response.text)
        return _resultado(error=_mensaje_error_strava(codigo))
    except Exception:
        logger.exception("No se pudo terminar la sincronización con Strava")
        return _resultado(error=MENSAJE_FALLO_SINCRONIZACION)

def leer_fuentes_crudas(resumen_pulso=None):
    """
    Une el CSV histórico (local, en el repo) con las actividades sincronizadas
    (Supabase). Devuelve un único DataFrame crudo, o None si no hay ninguna fuente.
    'resumen_pulso' es la salida de resumen_fc_manual ya leída por la aplicación; si
    no llega, se lee aquí y un fallo solo deja el pulso manual fuera del cálculo.
    """
    # El export histórico trae 103 columnas y la sincronización solo 8. Recortando
    # ambas fuentes al mismo esquema se evita generar columnas vacías al unirlas.
    # El tiempo transcurrido aparece duplicado en el export igual que la distancia,
    # por eso se admiten las dos variantes y el backend elige la numérica.
    columnas_utiles = [
        "Fecha de la actividad", "Tipo de actividad", "Distancia", "Distancia.1",
        "Tiempo en movimiento", "Tiempo transcurrido", "Tiempo transcurrido.1",
        "Desnivel positivo", "Ritmo cardiaco promedio", "Velocidad promedio",
        "Id de Strava",
    ]
    fuentes = []

    if os.path.exists(RUTA_CSV):
        datos = pd.read_csv(RUTA_CSV, low_memory=False)
        presentes = [c for c in columnas_utiles if c in datos.columns]
        datos = datos[presentes].dropna(axis=1, how="all")
        if not datos.empty:
            # La procedencia se conserva porque el solape entre fuentes no se puede
            # detectar comparando fechas: cada una las guarda en un huso distinto.
            fuentes.append(datos.assign(Origen="csv"))

    datos_sync = _leer_sync_supabase()
    if not datos_sync.empty:
        presentes = [c for c in columnas_utiles if c in datos_sync.columns]
        datos_sync = datos_sync[presentes].dropna(axis=1, how="all")
        if not datos_sync.empty:
            fuentes.append(datos_sync.assign(Origen="api"))

    if not fuentes:
        return None
    unido = pd.concat(fuentes, ignore_index=True)
    for columna in columnas_utiles:
        if columna not in unido.columns:
            unido[columna] = pd.NA

    # Los scripts de consola no pasan el resumen, y para ellos basta con dejar el fallo en la
    # terminal y seguir sin el pulso manual, como antes.
    resumen = resumen_pulso
    if resumen is None:
        try:
            resumen = resumen_fc_manual()
        except Exception:
            logger.exception("No se pudo leer el pulso cargado a mano, se calcula sin él")
            resumen = pd.DataFrame()

    # La FC manual solo rellena huecos: si Strava trajo pulso propio, ese dato manda.
    if not resumen.empty:
        mapa_media = dict(zip(resumen["fecha_actividad"], resumen["fc_media_manual"]))
        aporte = unido["Fecha de la actividad"].astype(str).map(mapa_media)
        unido["Ritmo cardiaco promedio"] = unido["Ritmo cardiaco promedio"].fillna(aporte)

    return unido