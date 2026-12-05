# Athletix

Sistema de información para el análisis de carga de entrenamiento a partir del historial
deportivo de Strava. Calcula indicadores de fatiga, estima el rendimiento en competición
mediante un modelo de regresión y expone un agente conversacional que interpreta esos
resultados sobre datos reales.

Es un proyecto personal. Con el tiempo se extendió con persistencia en la nube, carga
manual de frecuencia cardíaca, métricas derivadas de series de pulso y ajustes personales.

## Qué problema resuelve

Strava registra actividades pero no responde la pregunta que importa al entrenar, si la
carga acumulada de los últimos días es segura o si conduce a una lesión. Athletix parte
del historial exportado, reconstruye una serie diaria de carga y calcula el ratio entre
la carga aguda y la crónica, que es el indicador que la literatura asocia al riesgo de
lesión. Sobre esa base añade una estimación de rendimiento y un asistente que razona con
los indicadores en lugar de con impresiones.

## Arquitectura

El sistema se organiza en ocho módulos con responsabilidades separadas. La capa de
presentación no calcula nada y la capa de cálculo no conoce Streamlit, de modo que el
análisis se puede ejecutar y probar sin levantar la interfaz.

| Módulo | Responsabilidad |
|---|---|
| `app.py` | Interfaz en Streamlit. Siete pestañas, entre ellas Ajustes y el chat del agente. |
| `backend.py` | Limpieza, normalización, cálculo de carga, ACWR, agregaciones y formateadores. |
| `modelo.py` | Componente predictivo. Regresión simple por mesociclos, validación Leave One Out, Riegel y verificador de viabilidad. |
| `agente.py` | Construcción del contexto del LLM, detección de cambios entre mensajes y persistencia de la conversación. |
| `data_loader.py` | Adquisición desde la API de Strava, persistencia en Supabase, pulso manual y lectura y escritura de ajustes. |
| `metricas_fc.py` | Funciones puras de análisis de series de frecuencia cardíaca y zonas por porcentaje o Karvonen. |
| `ajustes.py` | Lectura, escritura y valores derivados de los ajustes personales, como la FC máxima efectiva y las zonas. |
| `config.py` | Configuración compartida. FC máxima de respaldo, zona horaria y utilidades de fecha. |

Además hay dos scripts de consola que no forman parte de la aplicación.
`comparar_modelos.py` recalcula con el historial del momento las comparaciones que llevaron
a elegir el modelo de predicción, y `recargar_historial.py` vuelve a descargar todo el
histórico de Strava como tarea de mantenimiento puntual.

```mermaid
graph TD
    app[app.py] --> backend[backend.py]
    app --> modelo[modelo.py]
    app --> agente[agente.py]
    app --> loader[data_loader.py]
    app --> metricas[metricas_fc.py]
    app --> ajustes[ajustes.py]
    app --> config[config.py]
    backend --> loader
    backend --> metricas
    backend --> config
    modelo --> config
    agente --> config
    ajustes --> loader
    ajustes --> metricas
    ajustes --> config
    loader --> metricas
    loader --> config
```

`metricas_fc.py` existe como módulo aparte por una razón concreta. Las funciones de
análisis de series de pulso las necesitan tanto la capa de adquisición como la de
procesamiento, y alojarlas en cualquiera de las dos habría creado una dependencia
circular entre ambas. Al ser funciones puras, sin lectura ni escritura de datos, pueden
importarse desde las dos sin ciclo.

## Fuentes de datos

El sistema combina tres orígenes.

**Sincronización con la API de Strava.** Se autentica por OAuth 2.0 con un refresh token
y en cada pasada pide la lista completa de resúmenes de actividades, de 200 en 200, sin
pedir el detalle de ninguna. La compara con la tabla y escribe solo lo que cambió. Las
actividades nuevas o editadas en Strava entran con `upsert` sobre `strava_id`, que es la
clave única, y las que ya no existen en Strava se borran después. El orden protege la
resubida de un mismo archivo, que entra con un id nuevo antes de borrar el viejo. El
borrado solo ocurre si la descarga llegó hasta la última página y si lo que sobra no pasa
del 5 % de la tabla, para que un fallo de Strava nunca pueda vaciarla. La tabla cubre el
histórico completo desde octubre de 2020.

**Export histórico de Strava.** Archivo `actividades_strava.csv` con el volcado completo
de la cuenta. Contiene datos deportivos personales reales. Desde que la sincronización
cubre todo el historial, este archivo solo aporta las actividades anteriores al primer
registro descargado por la API. En la práctica aporta cero filas y se conserva como copia
de seguridad.

**Carga manual de frecuencia cardíaca.** El reloj utilizado no exporta el pulso a Strava
en todas las actividades, por lo que la interfaz permite pegar la serie de tiempo y
pulsaciones transcrita desde la aplicación del dispositivo. Se guarda en una tabla propia
y rellena únicamente los huecos, sin sobrescribir el pulso que sí provee Strava.

## Modelo de datos

La persistencia usa PostgreSQL a través de Supabase. El sistema de archivos de Streamlit
Community Cloud es efímero, así que ningún estado se guarda en disco.

```sql
create table actividades_sincronizadas (
  id bigint generated always as identity primary key,
  fecha_actividad text not null,
  tipo_actividad text,
  distancia_m double precision,
  tiempo_movimiento_s double precision,
  tiempo_transcurrido_s double precision,
  desnivel_positivo_m double precision,
  fc_promedio double precision,
  velocidad_promedio double precision,
  fc_maxima double precision,
  strava_id bigint not null unique
);

create table fc_manual (
  id bigint generated always as identity primary key,
  fecha_actividad text not null,
  tiempo_s integer not null,
  fc_ppm integer not null,
  unique (fecha_actividad, tiempo_s)
);

create table historial_chat (
  id bigint generated always as identity primary key,
  rol text not null,
  contenido text not null,
  creado_en timestamptz not null default now()
);

create table diario_estado (
  fecha date primary key,
  estado text not null,
  nota text default ''
);

create table ajustes (
  id smallint primary key default 1 check (id = 1),
  fecha_nacimiento date,
  fc_maxima_medida smallint,
  fc_reposo smallint,
  modelo_zonas text not null default 'fcmax',
  deporte_defecto text not null default 'Carrera',
  periodo_defecto text not null default 'Todo el histórico',
  actividades_agente smallint not null default 20,
  retencion_diario smallint not null default 30,
  mostrar_pulso_manual boolean not null default false,
  actualizado_en timestamptz not null default now()
);

insert into ajustes (id) values (1);
```

Varias decisiones del esquema conviene justificarlas.

La frecuencia cardíaca manual vive en una tabla separada y no como columnas de
`actividades_sincronizadas`. La razón es que `upsert` reemplaza la fila completa, así que
una sincronización posterior borraría en silencio el pulso introducido a mano. Al
separarlas, `actividades_sincronizadas` se comporta como un espejo de Strava que se puede
sobrescribir sin riesgo, y ambas se combinan al leer.

La tabla `fc_manual` guarda una fila por muestra en lugar de la serie completa en un campo
`jsonb`. El modelo normalizado representa la relación uno a muchos entre una actividad y
sus muestras, y permite consultar y agregar el pulso con SQL. El costo son entre 200 y 500
filas por actividad, irrelevante frente a los 500 MB del plan gratuito.

La misma tabla no declara llave foránea hacia las actividades. Los registros están
repartidos entre el CSV del repositorio y Supabase, de modo que una restricción de
integridad rechazaría cualquier serie asociada a una actividad histórica. Se sacrifica
integridad referencial a cambio de cobertura, y el precio es que una clave mal escrita
produce muestras huérfanas en vez de un error. La ausencia de llave foránea es además lo
que garantiza que borrar una actividad en Strava nunca borre su pulso manual, que es la
única copia que existe.

El pulso manual se enlaza por la hora de inicio y no por `strava_id` a propósito. Al
borrar y volver a subir el mismo archivo, Strava le asigna un id nuevo pero conserva la
hora de inicio, así que la serie sigue enlazada sin hacer nada. Cuando la serie sí se
suelta, la pestaña de Pulso manual la lista y propone la actividad del mismo día con la
duración más parecida. Las muestras solo se mueven, en una única actualización, cuando
se confirma con un clic.

La tabla `ajustes` tiene una sola fila, forzada por `check (id = 1)`, porque solo hay un
atleta. La aplicación la guarda con `upsert` sobre `id`, así que si la fila todavía no
existe la crea al guardar los ajustes por primera vez. El `insert` del final del bloque no
es imprescindible, pero deja los valores por defecto disponibles desde el principio.

## Indicadores implementados

**Carga de entrenamiento.** Se calcula como TRIMP simplificado, el producto de la duración
en movimiento por la frecuencia cardíaca media dividido entre 100. El 60 % del historial
no tiene pulso registrado, y rellenarlo con la media global falsearía la mayor parte del
conjunto. En esas sesiones la carga se estima a partir de la duración escalada por el
factor mediano de carga por minuto observado en el mismo deporte. La duración empleada es
siempre la de movimiento, porque el tiempo detenido no genera fatiga.

**ACWR.** Cociente entre la carga media de los últimos 7 días y la de los últimos 28. Se
calcula sobre una serie diaria continua, con ceros en los días de descanso, porque el
indicador se define sobre ventanas de días y no sobre las últimas N actividades. Los
umbrales de referencia son 0.8, 1.3 y 1.5, según Gabbett (2016). El diagnóstico se
calcula siempre con todos los deportes juntos, ya que el organismo acumula una sola
fatiga y separar la carga por disciplina produciría diagnósticos contradictorios.

**Predicción de rendimiento.** Regresión simple entrenada sobre bloques de 28 días, donde
el mejor ritmo del bloque anterior predice el del bloque actual. En pantalla se aplica al
mejor ritmo de los últimos 28 días para estimar los 28 siguientes. Se usan mesociclos y no
semanas porque el descanso previo a una competición sesgaría el modelo hacia tiempos más
lentos. La validación es Leave One Out contra dos referencias ingenuas, repetir el ritmo
medio histórico y repetir la marca del bloque anterior sin ajuste, porque un modelo que no
supere la segunda no aporta nada. Un modelo anterior con tres variables, entre ellas el
ritmo medio del propio bloque, quedó descartado por predecir el mínimo de un conjunto a
partir del promedio de ese mismo conjunto. Ejecutar `python comparar_modelos.py` reproduce
la comparación completa con el historial del momento, incluido el intento de calibrar un
factor de desnivel para las carreras de montaña, que de momento no superó la prueba de
consistencia entre métodos.

**Verificador de viabilidad.** Compara una meta contra la mejor marca real del atleta en el
tramo de distancia que le corresponde, medida con tiempo total porque es el que cuenta como
marca de carrera. Dice si la meta ya se hizo y cuándo, si sería una mejor marca y por
cuánto, o si está por encima de cualquier cosa corrida. Las carreras con mucha subida por
kilómetro no cuentan como marca, porque sin el Grade Adjusted Pace su ritmo no se puede
comparar con el llano. Si un tramo no tiene marcas, la referencia se proyecta con la
fórmula de Riegel desde el tramo con marcas más parecido, y la interfaz lo dice. Antes
comparaba contra la mejora típica entre bloques, pero `comparar_modelos.py` muestra que esa
progresión no se distingue del ruido de un mes al siguiente. Tampoco proyecta un volumen de
entrenamiento, porque el historial no sostiene esa relación.

**Zonas de intensidad y TRIMP de Edwards.** Sobre las series de pulso cargadas a mano se
reparte la duración en cinco zonas, calculadas por porcentaje de la frecuencia cardíaca
máxima o por el método de Karvonen sobre la reserva cardíaca, según lo que se elija en
Ajustes. El TRIMP de Edwards (1993) pondera los minutos de cada zona por un multiplicador
de 1 a 5 y se calcula siempre sobre porcentaje de la frecuencia máxima, porque sus
multiplicadores están definidos sobre esas fronteras.

**Media ponderada por tiempo.** El trazado manual produce muestras a intervalos
irregulares, así que un promedio aritmético sobrepondera los tramos con más muestras. La
media se obtiene integrando el pulso respecto al tiempo por regla del trapecio y
dividiendo entre la duración total.

**Deriva cardíaca.** Compara el pulso medio de la segunda mitad de la sesión con el de la
primera. Se acompaña de la variabilidad relativa del pulso, y por encima del 8 % la
interfaz advierte que el esfuerzo no fue continuo y que el valor no es interpretable.

## Agente conversacional

El agente usa la API de Anthropic con el modelo `claude-sonnet-5`. No opera como un
chatbot aislado, recibe un contexto construido con la salida real de los módulos
analíticos, que incluye el ACWR y su interpretación, el volumen de 7 y 28 días de todos
los deportes juntos, en horas y con los kilómetros separados por deporte, la cobertura de
pulsómetro, el detalle de las últimas actividades con desnivel, tiempo total, pulso y zona
media, la proyección del modelo para los próximos 28 días con su margen como rango de
ritmos y el diario de estado físico. Cuántas actividades recibe se fija en Ajustes, veinte
por defecto. No recibe las métricas internas del modelo, porque solo lo llevaban a
explicar estadística en vez de entrenamiento.

Entre un mensaje y el siguiente el sistema compara el pulso de esas actividades. Si cambió,
por ejemplo porque se cargó una serie a mano, se lo avisa al agente de forma explícita,
porque un modelo de lenguaje tiende a sostener lo que ya dijo aunque el contexto nuevo
diga otra cosa.

El prompt le prohíbe inventar datos que no aparezcan en ese contexto y le indica priorizar
el estado declarado por el deportista sobre los indicadores numéricos. La fecha actual se
inyecta de forma explícita, porque un modelo de lenguaje no tiene reloj y la deduciría mal.
La conversación se persiste en Supabase y sobrevive al cierre de la aplicación.

## Instalación

Requiere Python 3.11 o superior, una cuenta de Strava con aplicación registrada, un
proyecto de Supabase y una clave de la API de Anthropic.

```bash
git clone https://github.com/arieljmnz11/athletix.git
cd athletix
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

Se crea un archivo `.env` en la raíz con las seis credenciales:

```
ANTHROPIC_API_KEY=
STRAVA_CLIENT_ID=
STRAVA_CLIENT_SECRET=
STRAVA_REFRESH_TOKEN=
SUPABASE_URL=
SUPABASE_KEY=
```

`SUPABASE_KEY` debe ser la clave secreta de servicio, no la publicable. Las tablas se
crean ejecutando el bloque SQL de la sección de modelo de datos en el editor de Supabase.
La aplicación se levanta con `streamlit run app.py`.

## Despliegue

La aplicación está desplegada en Streamlit Community Cloud, conectada a la rama `main` del
repositorio. Las seis credenciales se cargan en la sección Secrets del panel, sin agrupar
bajo ninguna cabecera, de forma que Streamlit las exponga como variables de entorno y
`os.getenv` siga funcionando igual que en local.

Un detalle operativo que conviene tener presente. Cuando un push modifica un módulo
distinto de `app.py`, Streamlit vuelve a ejecutar el guion pero reutiliza los módulos ya
importados en `sys.modules`, de modo que los cambios no se aplican. En ese caso hay que
usar la opción Reboot app del panel para forzar la reimportación.

## Limitaciones conocidas

Se documentan de forma explícita porque condicionan la interpretación de los resultados.

**Origen del pulso manual.** Las series no provienen de un archivo exportado por el
dispositivo, sino de transcribir el gráfico de la aplicación del reloj. El muestreo es
irregular, con tramos de pocos segundos entre muestras y huecos de varios minutos que se
interpolan de forma lineal. En la serie del 20/08/2026 hay un vacío de casi tres minutos
donde el pulso real se desconoce.

**Frecuencia cardíaca máxima de referencia.** Las zonas y el TRIMP de Edwards dependen por
completo de este valor. Se decide en este orden. Primero el máximo medido que el atleta
haya guardado en Ajustes. Si no hay, la estimación de Tanaka por edad, que necesita la
fecha de nacimiento. Si tampoco hay fecha, una constante de respaldo en `config.py`. La
fórmula de Tanaka se desvía varios latidos de una persona a otra, por eso un valor medido
siempre manda sobre ella.

**El TRIMP de Edwards no alimenta el ACWR.** El ratio agudo crónico solo tiene sentido si
numerador y denominador comparten escala. Como únicamente unas pocas sesiones tienen serie
completa de pulso, aplicar Edwards a ellas mezclaría dos escalas en el mismo histórico. Se
muestra por sesión como métrica complementaria y la columna de carga permanece sin cambios.

**Ritmo en terreno de montaña.** El ritmo se calcula sobre distancia horizontal, así que en
salidas con desnivel alto no refleja el esfuerzo real. Por eso el contexto del agente
incluye el desnivel positivo y el tiempo transcurrido, y le indica interpretar esas
sesiones sin apoyarse solo en el ritmo.

**Husos horarios de las dos fuentes.** El export de Strava fecha las actividades en UTC y
la API las entrega en hora local, de modo que una misma actividad no coincide entre ambas
y se contabilizaba dos veces. La sincronización cubre ya todo el historial, así que la API
se toma como fuente autoritativa y el CSV solo aporta lo anterior a su primer registro.

**Series de pulso sin actividad.** Si una actividad se borra en Strava, o se vuelve a
subir con otra hora de inicio, su serie de pulso manual se queda en `fc_manual` sin
ninguna actividad que la use. No se pierde, pero deja de aplicarse hasta reasignarla desde
la pestaña de Pulso manual. La propuesta de destino solo puede usar el día y la duración,
porque la serie no guarda el deporte y ese dato desaparece junto con la actividad. Dos actividades que empiecen en el mismo instante se guardan las dos, y una serie
cargada para esa hora se aplicaría a ambas.

**Suspensión por inactividad.** Tanto el proyecto de Supabase como la aplicación de
Streamlit Community Cloud se suspenden tras varios días sin uso. No hay pérdida de datos,
pero la primera visita después de un periodo largo requiere reactivarlos.

## Referencias

Edwards, S. (1993). *The Heart Rate Monitor Book*. Polar Electro Oy.

Gabbett, T. J. (2016). The training injury prevention paradox: should athletes be training
smarter and harder? *British Journal of Sports Medicine*, 50(5), 273-280.

Riegel, P. S. (1981). Athletic records and human endurance. *American Scientist*, 69(3),
285-290.
