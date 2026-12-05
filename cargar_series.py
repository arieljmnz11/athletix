"""Carga inicial del GAP y los mejores esfuerzos de las carreras, desde la consola.

Pide a Strava el detalle y las series de cada carrera desde config.INICIO_SERIES que aún no
esté en estado_series. Es el único sitio que espera al límite de Strava, porque la app nunca
lo hace. Si se corta, al ejecutarlo otra vez sigue donde quedó, y si no hay nada pendiente
termina sin hacer ni un pedido a Strava. Se ejecuta a mano desde la raíz del proyecto.
"""

import datetime as dt
import logging
import os
import time

import config
import data_loader
import series_strava

CLAVES = ["SUPABASE_URL", "SUPABASE_KEY", "STRAVA_CLIENT_ID",
          "STRAVA_CLIENT_SECRET", "STRAVA_REFRESH_TOKEN"]

# Segundos de más tras el cambio de bloque o de día, por si el reloj de la laptop va un poco
# adelantado respecto al de Strava.
HOLGURA_S = 20

# Dos rechazos por exceso seguidos sin avanzar indican que algo más está gastando el cupo,
# y seguir esperando no lo arregla.
EXCESOS_SEGUIDOS_MAXIMOS = 2

COMO_QUEDO = {"ok": "lista", "sin_series": "sin series", "fallida": "queda pendiente"}
MOTIVOS = {
    "no_cuadra": "sus series no cuadran con sus mejores esfuerzos",
    "no_existe": "Strava no la encuentra, quizá la borraste allá y falta sincronizar",
}
PARADAS = {
    "exceso": "Strava rechazó los pedidos por exceso",
    "strava": "Strava falló",
    "supabase": "Supabase falló",
    "corte": "la carga se cortó antes de llegar a ella",
}
FINALES = {
    None: "Carga terminada.",
    "exceso": "Strava rechazó los pedidos dos veces seguidas aunque se esperó al siguiente "
              "bloque. Vuelve a ejecutarlo en un rato y seguirá donde quedó.",
    "strava": "Strava falló. Vuelve a ejecutarlo en un rato y seguirá donde quedó.",
    "supabase": "Supabase falló. Vuelve a ejecutarlo en un rato y seguirá donde quedó.",
    "corte": "Se cortó con Ctrl+C. Al ejecutarlo otra vez sigue donde quedó.",
}


def ahora_utc():
    """Devuelve el momento actual en UTC, la hora con que Strava cuenta sus bloques."""
    return dt.datetime.now(dt.timezone.utc)


def siguiente_bloque(ahora):
    """Devuelve cuándo empieza el siguiente bloque de 15 minutos de Strava."""
    inicio = ahora.replace(minute=ahora.minute // 15 * 15, second=0, microsecond=0)
    return inicio + dt.timedelta(minutes=15)


def siguiente_dia(ahora):
    """Devuelve la siguiente medianoche UTC, que aquí son las 19:00."""
    return (ahora + dt.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


def hora_local(momento):
    """Formatea un momento en la hora de Ecuador."""
    return momento.astimezone(config.ZONA_HORARIA).strftime("%H:%M:%S")


def esperar_hasta(momento, reloj, dormir):
    """Espera hasta un momento dado."""
    # Duerme a tramos cortos y vuelve a mirar el reloj, para que una suspensión de la
    # laptop no alargue la espera más de la cuenta.
    while (falta := (momento - reloj()).total_seconds()) > 0:
        dormir(min(falta, 30))


def cargar(resumen, contador, total, reloj=None, dormir=None):
    """Procesa todas las carreras pendientes, esperando al límite de Strava cuando hace falta.

    Args:
        resumen (dict): Resumen vacío que se va llenando, para no perder lo hecho si se corta.
        contador (series_strava.ContadorStrava): Lleva la cuenta de los pedidos.
        total (int): Carreras pendientes al empezar, solo para mostrar el avance.
        reloj (callable | None): Devuelve el momento actual en UTC.
        dormir (callable | None): Espera los segundos que recibe.
    """
    reloj, dormir = reloj or ahora_utc, dormir or time.sleep
    intentos = [0]

    def avisar(actividad, como):
        intentos[0] += 1
        fecha = config.fecha_hora_corta(actividad["fecha_actividad"])
        print(f"  {intentos[0]:>3}/{total}  {fecha}  {COMO_QUEDO[como]}")

    fallidas, excesos = set(), 0
    while True:
        intentos_antes = intentos[0]
        series_strava.procesar_pendientes(contador=contador, omitir=fallidas,
                                          resumen=resumen, progreso=avisar)
        # Una carrera que falló no se vuelve a pedir en esta ejecución, porque gastaría
        # dos pedidos cada vez para dar lo mismo.
        fallidas.update(f["strava_id"] for f in resumen["fallidas"])
        parada = resumen["parada"]
        if parada is None:
            return
        if parada == "exceso":
            excesos = 1 if intentos[0] > intentos_antes else excesos + 1
            if excesos >= EXCESOS_SEGUIDOS_MAXIMOS:
                return
            # La respuesta del rechazo trae el contador, así que dice cuál de los dos se llenó.
            parada = contador.falta_cupo(series_strava.PEDIDOS_POR_CARRERA) or "bloque"
        else:
            excesos = 0
        if parada not in ("bloque", "dia"):
            return

        if parada == "bloque":
            hasta = siguiente_bloque(reloj()) + dt.timedelta(seconds=HOLGURA_S)
            print(f"\nSe usaron los pedidos de este bloque de 15 minutos. Sigo a las {hora_local(hasta)}.\n")
        else:
            hasta = siguiente_dia(reloj()) + dt.timedelta(seconds=HOLGURA_S)
            print(f"\nSe usaron los pedidos de hoy. Sigo a las {hora_local(hasta)}, cuando Strava "
                  "reinicia el cupo diario. Si prefieres, córtalo con Ctrl+C y vuelve a "
                  "ejecutarlo después de esa hora.\n")
        esperar_hasta(hasta, reloj, dormir)


def _linea(carrera, texto):
    """Arma una línea del resumen con la fecha, el enlace a Strava y un texto."""
    # Las filas del resumen traen 'fecha' y las de actividades_sincronizadas 'fecha_actividad'.
    fecha = config.fecha_hora_corta(carrera.get("fecha", carrera.get("fecha_actividad")))
    return f"  {fecha}  strava.com/activities/{carrera['strava_id']}  {texto}"


def _metros(valor):
    """Formatea metros con un decimal y coma."""
    return f"{valor:.1f}".replace(".", ",") + " m"


def imprimir_resumen(resumen, contador, pendientes):
    """Muestra lo que hizo la carga y lo que hay que revisar.

    Args:
        resumen (dict): Resumen acumulado de la carga.
        contador (series_strava.ContadorStrava): Con los pedidos hechos.
        pendientes (list[dict] | None): Lo que sigue pendiente al terminar, o None si no se
            pudo leer.
    """
    print("\nResumen de la carga")
    print(f"  Carreras con series guardadas  {resumen['procesadas']}")
    print(f"  Carreras sin series  {resumen['sin_series']}")
    if resumen["quitadas"]:
        print(f"  Actividades que dejaron de ser carreras y se limpiaron  {resumen['quitadas']}")
    print(f"  Pedidos a Strava  {contador.pedidos}")
    if contador.libres_bloque is not None:
        print(f"  Quedan libres {contador.libres_bloque} en este bloque y {contador.libres_dia} en el día")

    print("\nCarreras sin series, no se vuelven a pedir")
    for carrera in resumen["carreras_sin_series"]:
        print(_linea(carrera, "cargada a mano" if carrera["manual"] else "Strava no tiene sus series"))
    if not resumen["carreras_sin_series"]:
        print("  ninguna")

    print("\nCarreras con algún km sin GAP, su GAP quedó vacío")
    for carrera in resumen["km_sin_gap"]:
        print(_linea(carrera, "km " + ", ".join(str(km) for km in carrera["km"])))
    if not resumen["km_sin_gap"]:
        print("  ninguna")

    print(f"\nCarreras cuya subida calculada se aleja de la de Strava más de "
          f"{series_strava.DESVIO_SUBIDA_PROPORCION * 100:.0f} % y más de {series_strava.DESVIO_SUBIDA_M} m")
    for carrera in resumen["subida_distinta"]:
        print(_linea(carrera, f"calculada {_metros(carrera['calculada_m'])}, Strava {_metros(carrera['strava_m'])}"))
    if not resumen["subida_distinta"]:
        print("  ninguna")

    print("\nCarreras que siguen pendientes")
    if pendientes is None:
        print("  No se pudo leer Supabase para saberlo. Vuelve a ejecutar el script en un rato.")
        return
    motivos = {f["strava_id"]: MOTIVOS[f["motivo"]] for f in resumen["fallidas"]}
    por_parada = PARADAS.get(resumen["parada"], "no se llegó a pedir")
    for actividad in pendientes:
        print(_linea(actividad, motivos.get(int(actividad["strava_id"]), por_parada)))
    if not pendientes:
        print("  ninguna")


def main():
    """Revisa las credenciales, hace la carga y muestra el resumen."""
    faltan = [clave for clave in CLAVES if not os.getenv(clave)]
    if faltan:
        print("Faltan estas credenciales en tu archivo .env local:")
        for clave in faltan:
            print(f"   - {clave}")
        print("Cópialas de los Secrets de Streamlit Cloud y vuelve a ejecutar.")
        return

    logging.basicConfig(level=logging.WARNING, format="Detalle técnico, %(name)s, %(message)s")
    try:
        antes = series_strava.leer_pendientes()
    except Exception:
        logging.exception("No se pudo leer Supabase")
        print("No se pudo leer Supabase. Vuelve a intentarlo en un rato.")
        return
    total = len(antes["procesar"])
    if total == 0 and not antes["quitar"]:
        print("No hay carreras pendientes. No se hizo ningún pedido a Strava.")
        return

    print(f"Hay {total} carreras pendientes desde el {config.INICIO_SERIES:%d/%m/%Y}. Cada una "
          f"gasta {series_strava.PEDIDOS_POR_CARRERA} pedidos a Strava, y cuando se acaba el cupo "
          "de 15 minutos el script espera solo. Puedes cortarlo con Ctrl+C cuando quieras y "
          "seguirá donde quedó.\n")
    resumen, contador = series_strava.resumen_vacio(), series_strava.ContadorStrava(ahora_utc)
    try:
        cargar(resumen, contador, total)
    except KeyboardInterrupt:
        resumen["parada"] = "corte"
    print("\n" + FINALES[resumen["parada"]])

    try:
        pendientes = series_strava.leer_pendientes()["procesar"]
    except Exception:
        logging.exception("No se pudo leer lo pendiente al terminar")
        pendientes = None
    imprimir_resumen(resumen, contador, pendientes)


if __name__ == "__main__":
    main()
