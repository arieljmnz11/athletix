# Athletix

Aplicación de Streamlit que analiza el historial deportivo de Strava de Ariel, running y
ciclismo. Calcula carga de entrenamiento y ACWR, estima rendimiento con una regresión por
mesociclos, y expone un agente conversacional que interpreta esos indicadores.

## Cómo trabajar conmigo

Soy Ariel, estudiante de Ciencia de Datos e IA en la UNACH. Athletix es un pasatiempo y
soy aprendiz de Python. No leo las líneas de código ni conozco el flujo completo del
programa, así que:

- Un punto a la vez, en orden de dependencias, sin saltar etapas.
- Explica en lenguaje llano qué significa cada término técnico antes de usarlo.
- Dime exactamente qué debo probar y qué debería ver en pantalla si funcionó.
- Avísame cuándo algo es solo para probar y cuándo es versión final.
- Si me dices Ctrl+C, aclara que eso solo aplica si el proceso ya está corriendo.
- Lee el código real antes de proponer un cambio, no asumas cómo está.
- Si detectas bugs que no te señalé, dímelos.
- Ten cuidado al tocar partes que ya funcionaban.
- Al terminar cada cambio, dame un Summary y una Description cortos para el commit.
- Escribo en español informal.

Cuando algo no se pueda medir con los datos disponibles, dímelo en vez de forzar un
número. Prefiero un resultado honesto a uno vistoso.

## Estilo de código

**Comentarios internos.** Explican el porqué, no el qué. El código debe ser
autodocumentado y los comentarios solo aclaran decisiones de diseño, lógica no trivial o
restricciones. Tercera persona. Máximo una o dos líneas, inmediatamente arriba del bloque
relevante. Sin separadores decorativos.

**Docstrings.** Funciones simples, una línea en imperativo. Funciones con parámetros,
resumen directo seguido de `Args:` y `Returns:`.

**Textos de la interfaz.** Evita los dos puntos y los paréntesis. Yo ajusto el tono de
varios mensajes por mi cuenta, así que si reemplazas un bloque que ya tiene texto mío,
respeta mi redacción y no la reviertas.

**Nada de desplegables explicativos en la interfaz.** Las explicaciones largas van en el
tooltip de ayuda de un control, en `comparar_modelos.py` o en el README. Si algo deja de
mostrarse, se comenta con `#` en vez de borrarlo.

## Arquitectura

| Módulo | Responsabilidad |
|---|---|
| `app.py` | Interfaz Streamlit, siete pestañas incluidas Ajustes y Coach AI. Pulso manual solo sale si se activa en Ajustes |
| `series_strava.py` | GAP y mejores esfuerzos de cada carrera, con su propio contador del límite de Strava |
| `backend.py` | Limpieza, carga de entrenamiento, ACWR, agregaciones, formateadores |
| `modelo.py` | Regresión por mesociclos, validación LOO, Riegel, verificador de viabilidad |
| `agente.py` | Contexto del LLM, detección de cambios entre mensajes, persistencia |
| `data_loader.py` | API de Strava, Supabase, pulso manual, lectura y escritura de ajustes |
| `metricas_fc.py` | Funciones puras de series de pulso, zonas por porcentaje o Karvonen |
| `ajustes.py` | Lectura, escritura y valores derivados de los ajustes personales |
| `config.py` | Zona horaria y utilidades de fecha |
| `comparar_modelos.py` | Script de consola, documenta y recalcula por qué se eligió el modelo |
| `recargar_historial.py` | Hace lo mismo que el botón de sincronizar, pero desde la consola |
| `cargar_series.py` | Carga inicial del GAP y los mejores esfuerzos, el único que espera al límite de Strava |

`metricas_fc.py` existe aparte porque lo necesitan `data_loader` y `backend`, y alojarlo
en cualquiera de los dos crearía un import circular.

## Persistencia

PostgreSQL en Supabase. El disco de Streamlit Community Cloud es efímero, nada se guarda
en archivos. Siete tablas:

- `actividades_sincronizadas`, espejo de Strava con el histórico completo desde el 09/10/2020.
  Clave única `strava_id`. `fecha_actividad` es texto y no es única, porque dos actividades
  pueden empezar en el mismo instante y al resubir un archivo la nueva convive un momento
  con la vieja. Incluye `fc_maxima`.
- `fc_manual`, una fila por muestra de pulso, única por `fecha_actividad` y `tiempo_s`. No
  tiene llave foránea hacia las actividades. Siempre se lee ordenada por tiempo dentro de
  cada actividad, nunca por id de inserción.
- `historial_chat`, memoria del agente. Solo se le añaden mensajes, nunca se reescribe
  entera.
- `diario_estado`, estado físico diario, `fecha` como clave primaria.
- `ajustes`, fila única con `check (id = 1)`.
- `estado_series`, una fila por carrera procesada en la etapa 1, con `strava_id` como clave
  primaria. Guarda el estado, `ok` o `sin_series`, el GAP en min/km, la distancia y el
  tiempo transcurrido con que se procesó, la versión del cálculo y la fecha del proceso.
  Un fallo pasajero de Strava no deja fila.
- `mejores_esfuerzos`, una fila por esfuerzo, única por `strava_id` y `nombre`.

Las dos últimas se crearon el 04/12/2026. Solo las escribe `series_strava.py`, y hasta la
carga inicial del paso 3 de la etapa 1 siguen vacías. Tienen llave
foránea hacia `actividades_sincronizadas(strava_id)` con `on delete cascade`, así que nunca
hay que vaciar ni borrar en bloque `actividades_sincronizadas`, ni con un `truncate` desde
el editor, porque se llevaría todos los esfuerzos.

Las siete tablas tienen RLS activado y ninguna política, comprobado el 04/12/2026. La app
se conecta con la clave secreta de Supabase, `sb_secret_`, tanto en el `.env` como en los
Secrets de Streamlit Cloud. Esa clave se salta el RLS, y la clave publicable no ve nada.
Si algún día la app usara otra clave, todas las tablas se leerían vacías.

La sincronización pide en cada pasada la lista completa de resúmenes de Strava, nunca el
detalle de cada actividad, así que también llega lo que subo tarde con fecha vieja.
Deduplica el lote por `strava_id`, escribe primero lo nuevo y lo editado con upsert por
`strava_id`, y después borra lo que ya no está en Strava. Dos protecciones impiden que un
fallo de Strava vacíe la tabla: no se borra nada si la descarga no llegó hasta la última
página, ni si de golpe sobra más del 5 % de la tabla, con un mínimo de 10. Al terminar se
limpia la caché y la barra lateral dice cuántas actividades entraron, se actualizaron y se
borraron.

El `.env` local tiene las credenciales, así que cualquier script que ejecutes en esta
carpeta lee y escribe en el Supabase real. Ten cuidado con lo que escribes.

Los cambios de esquema los hago yo a mano en el editor de Supabase. Si hace falta uno,
dame el SQL y lo corro, no intentes aplicarlo desde aquí.

## Cosas que ya decidí, no hace falta rediscutirlas

- El CSV del repositorio aporta cero filas mientras Supabase esté vivo, porque la API
  cubre todo el historial y una regla de corte por `Origen` le deja al CSV solo lo
  anterior a su primer registro. El CSV se mantiene como copia de seguridad.
- El pulso manual se enlaza por la hora de inicio y no por `strava_id`, porque al resubir
  un archivo Strava le da un id nuevo pero conserva la hora. Nunca se borra solo, ni por
  código ni por una regla en cadena de la base de datos, porque es la única copia que
  existe. Si una serie se queda sin actividad, la pestaña Pulso manual la lista y solo se
  mueve o se borra con confirmación. Desde el 05/12/2026 esa pestaña está oculta salvo que
  la active en Ajustes, porque casi no la uso. Oculta o no, las series guardadas siguen
  contando en la carga.
- Las tres carreras de 100 m del 26/10/2023 son reales, de un intercolegial, y se quedan.
- El TRIMP de Edwards no alimenta la columna `Carga`, para no mezclar escalas en el ACWR,
  y se calcula siempre sobre porcentaje de FC máxima, nunca sobre Karvonen.
- La carga usa tiempo de movimiento. El tiempo transcurrido se guarda aparte porque es el
  que cuenta como marca oficial en competición.
- La media del pulso manual es por regla del trapecio, no aritmética, porque el muestreo
  es irregular.
- La fecha se ancla a `America/Guayaquil` porque el servidor de Streamlit corre en UTC.
  Usa `config.hoy()`, nunca la fecha del sistema.
- Mi FC máxima medida es 199 ppm y mi FC en reposo es 50. El modelo de zonas activo es
  Karvonen desde el 08/10/2026, elegido tras comparar mis zonas con las de Strava y con mis
  sensaciones.
- Zona horaria y peso corporal quedan fuera de Ajustes a propósito.
- Los umbrales del ACWR, 0.8, 1.3 y 1.5, quedan fijos porque vienen de literatura.
- El modelo de predicción se redujo a una sola variable, el mejor ritmo del mesociclo
  anterior, tras comparar seis variantes con validación Leave-One-Out contra dos
  referencias ingenuas. En pantalla toma el mejor ritmo de los últimos 28 días para
  estimar los 28 que vienen. Un factor de desnivel para incluir la montaña se descartó por
  inconsistente entre cuatro métodos. Todo esto se recalcula con `comparar_modelos.py`.
- El verificador de viabilidad compara la meta contra mis mejores marcas reales por tramo
  de distancia, en llano y con tiempo total. Si un tramo no tiene marcas, proyecta con
  Riegel desde el tramo más parecido. El umbral de montaña, 20 m de subida por km, es un
  juicio y vive en una constante de `modelo.py`.
- La progresión mes a mes no se puede medir con este historial. El ruido entre un bloque
  y el siguiente es mucho mayor que cualquier mejora típica, que queda por debajo de su
  propio error, así que no hay que volver a proponer un verificador basado en ella. El
  planificador que despejaba volumen semanal tampoco vuelve, porque el historial no tiene
  variación suficiente de volumen entre bloques.

## Al tocar el código

- Si un cambio toca un módulo distinto de `app.py`, hay que usar Reboot app en el panel de
  Streamlit. El proceso reutiliza los módulos ya importados.
- En local, para que un cambio fuera de `app.py` surta efecto, hay que detener la app con
  Ctrl+C en su terminal y volver a lanzarla con `streamlit run app.py`.
- `comparar_modelos.py` se puede ejecutar cuando haga falta, no forma parte de la app.
- Al cambiar el modelo o los filtros de actividades, ejecútalo y compara los números con
  la ejecución anterior.

## Qué viene después

El trabajo grande está repartido en etapas, una por vez:

1. **Series de Strava.** Hoy el modelo y las marcas solo ven el ritmo medio de la
   actividad entera y se quedan cortos: en octubre de 2026 Athletix predecía 6:03 en 10 km,
   Strava 4:57, y mi mejor marca real era 5:29. Hasta tener el GAP, el verificador no
   sirve para metas de trail, porque compararía una meta de montaña contra marcas en llano.
   Diseño decidido el 04/12/2026:
   - **Origen.** API de Strava, solo carreras y trail runs desde el 01/02/2026. Esa fecha
     es un valor en `config.py`, y la carga solo pide lo que falta, así que si la muevo
     hacia atrás solo se trae lo más viejo.
   - **Mejores esfuerzos.** Se guardan los de cada carrera, con su tiempo transcurrido, su
     tiempo en movimiento y dónde empiezan y terminan dentro de la salida, en índices de
     la serie y en metros. Para cada esfuerzo se guarda también cuánto sube, cuánto baja
     y la FC media del tramo, sacados de las series durante la carga. Sin pulsómetro, la
     FC queda vacía, y el pulso manual no se usa para esto. Hace falta porque las bajadas
     se cuelan: en mi trail run del 16/02/2025 Strava marca un 1 km a 4:10 que es el
     primer km y baja 25 m, y en el del 12/09/2026 el mejor 1 km también es el primero.
   - **Pausas dentro de un esfuerzo.** `tiempo_movimiento_s` de `mejores_esfuerzos` sale
     de las series y no de Strava, porque Strava copia ahí el tiempo transcurrido aunque
     el esfuerzo tenga una pausa. La FC media tampoco cuenta los tramos parados, así que
     no rellena con una recta los minutos en que el reloj no grabó. Los dos usan la marca
     de movimiento de Strava. Decidido el 04/12/2026 con el 10 km del trail del 12/09/2026,
     que tiene una pausa de 7 minutos: 4204 s en movimiento frente a 4736 transcurridos, y
     173,4 ppm frente a 169,0 si se contara la pausa.
   - **Suavizado de la altitud.** Media móvil de 80 m antes de sumar subidas y bajadas,
     ajustada con dos salidas. El resumen de la carga inicial lista las carreras donde la
     subida calculada se aleja del desnivel de Strava más de un 10 % y más de 10 m.
   - **GAP.** Sale del GAP por km de `splits_metric`. La medición del 04/12/2026 confirmó
     que cada km lo trae y coincide con la app de Strava. El GAP de la actividad es la
     distancia total dividida para la suma de lo que tardaría cada km a su GAP, así que el
     último km pesa según su distancia real. Si algún km no trae GAP, el de la actividad
     queda vacío en vez de inventarlo. Se guarda un solo número por actividad.
   - **Series.** No se guardan. Los gráficos punto por punto se piden a Strava al abrirlos
     y la app los recuerda unas horas.
   - **Llano y mejor marca.** Qué esfuerzo cuenta como llano y cuál es el mejor se decide
     al leer lo guardado, no al guardar. Ese límite lo decido después.
   - **Tablas.** `mejores_esfuerzos`, con una fila por esfuerzo, y `estado_series`, con
     una fila por carrera procesada. Se describen en Persistencia.
   - **Detectar cambios.** La distancia y el tiempo transcurrido de `estado_series` se
     copian de la fila de `actividades_sincronizadas`, la misma fuente con la que después
     se comparan, y se comparan con una tolerancia de 1 m y 1 s. Si no, una diferencia
     mínima haría reprocesar las mismas carreras en cada sincronización.
   - **Reprocesar.** Por un recorte, un cambio de versión o un reintento. Primero se piden
     los datos a Strava, después se borran todos los esfuerzos y la fila de estado de esa
     carrera, y al final se escriben de nuevo, con la fila de estado al último. Actualizar
     sin borrar dejaría esfuerzos viejos, como un 10 km que ya no existe tras un recorte.
     Si algo falla a mitad, la carrera queda sin fila de estado y se reintenta.
   - **Borrado en cadena.** Si la sincronización borra una actividad, sus esfuerzos y su
     fila de estado se borran solos. Es al revés que `fc_manual`, porque esto es una copia
     de Strava que se puede volver a pedir.
   - **Límite de Strava.** 100 pedidos cada 15 minutos y 1000 al día. Los bloques de 15
     minutos empiezan a las :00, :15, :30 y :45, y el diario se reinicia a medianoche UTC,
     que aquí son las 19:00. El contador se lee de las cabeceras de las respuestas de
     Strava. Las de las series no las traen, comprobado el 04/12/2026, así que cada
     pedido de series se suma a mano a lo último que dijo Strava.
   - **Carga inicial.** En un script aparte, `cargar_series.py`, como `recargar_historial.py`.
     Es el único sitio que espera: antes del límite de 15 minutos espera al siguiente
     bloque, y antes del diario se detiene hasta después de las 19:00. Si se corta, sigue
     donde quedó. Si no hay nada pendiente, termina sin hacer ni un pedido a Strava. Una
     carrera que falla no se vuelve a pedir en la misma ejecución. El resumen lista las
     carreras sin series, las de algún km sin GAP, las de subida distinta y las que siguen
     pendientes con su motivo. Si alguna no cuadra nunca con sus esfuerzos, Ariel decide
     qué hacer con ella, porque cada sincronización la volvería a pedir con 2 pedidos.
   - **Mantenimiento.** Al final de cada sincronización se procesan las carreras sin fila
     de estado, unas 20 como mucho por vez. La app nunca espera: si se acerca al límite,
     se detiene, deja lo demás para la próxima sincronización y lo dice en la barra
     lateral. Si una carrera cambió de distancia o de tiempo, se vuelve a procesar. Si
     cambió a otro deporte, se borran sus esfuerzos y su fila de estado. Si Strava falla
     un momento, se reintenta en la siguiente sincronización. Si no tiene series, se marca
     y no se vuelve a pedir. Si falla una escritura en Supabase, el lote se detiene para no
     gastar más pedidos.
   - **Coach AI.** No recibe nada nuevo en esta etapa.
2. **Objetivos.** Tabla de objetivos de carrera con fecha, distancia, desnivel y tiempo
   meta. Disciplina principal, fuerza y disponibilidad en Ajustes. Que el agente y el
   predictor usen el objetivo activo.
3. **Planificador con calendario.** La IA propone una semana, el código la valida contra
   el ACWR y la regla del 10 % antes de mostrarla.
4. **Limpieza.** Modularizar `app.py` en una carpeta `vistas/` con un archivo por pestaña,
   y migrar los comentarios de todos los módulos al estilo de arriba. Las dos cosas tocan
   todos los archivos, así que se hacen juntas.

## Aparcado

- **Potencia estimada en ciclismo.** Decidido el 16/11/2026. Mi meta es de trail y en MTB
  sin potenciómetro la estimación es poco fiable. Si se retoma, el peso se lee de mi perfil
  de Strava.

Ver ESTADO.md para el trabajo pendiente.
