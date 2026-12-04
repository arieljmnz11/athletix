# Estado del trabajo

Actualizado el 04/12/2026, ya en la laptop nueva. Complementa a CLAUDE.md y al README,
no los repite.

## 1. Qué se hizo, todo terminado y commiteado

- 04/12/2026, primera sesión en la laptop nueva:
  - La potencia estimada en ciclismo salió de la etapa 1 y pasó a Aparcado en CLAUDE.md.
  - Los errores de Pulso manual, de la sincronización y del Coach AI ya no muestran el
    error técnico. En pantalla dicen qué falló y qué hacer, y el detalle completo va a la
    terminal con `logging`, o a los registros de Manage app en la nube. La sincronización
    distingue credenciales, exceso de peticiones y Strava caído.
  - Los textos de la interfaz quedaron sin dos puntos ni paréntesis, salvo las excepciones
    del punto 3. El script que baja la vista al chat ahora busca la caja por "Por ejemplo,
    ¿qué entreno", porque antes la buscaba por "Ej:".
- Tanda de arreglos de octubre: verificador por marcas reales, gráfico de progresión,
  contexto del agente con volumen por deporte y margen como rango, `guardar_ajustes`
  con upsert.
- Sincronización completa con Strava, clave única en `strava_id` y borrado protegido. El
  SQL ya está aplicado en Supabase. Ariel la probó en la app desplegada con un trote de
  prueba que entró y desapareció al borrarlo en Strava.
- Lista de series de pulso sin actividad en la pestaña Pulso manual, con reasignación y
  borrado por confirmación.
- Fecha legible, 16/11/2026 16:00, en el mensaje al descartar una serie. El formato vive
  en `config.fecha_hora_corta` y lo usan también el selector y las tablas de esa pestaña.
- Último conteo de `fc_manual`, del 16/11/2026: 2273 muestras en 11 series, ninguna sin
  actividad. Sirve para comparar si algo toca el pulso manual.

## 2. Pendiente, en orden de prioridad

1. **Decidir los tres fallos silenciosos del punto 4.** Ariel los está consultando en el
   chat de decisiones.
2. **Etapa 1, Series de Strava.** Ariel decide el diseño aparte, no empezarla sin él. Al
   diseñarla, tener en cuenta que si los mejores esfuerzos también se traen solo de las
   carreras recientes, el verificador no los tendrá para las marcas viejas. Hoy su mejor
   marca en 10 km es del 04/08/2024.

## 3. Decisiones que no están en CLAUDE.md

- En la sección **Qué probar** de cada cambio va solo la acción concreta en pantalla y lo
  que debería verse. Nada de pasos de reinicio, Ctrl+C ni explicaciones ahí. Ejemplo de
  Ariel: "Repite la pregunta ¿Qué ritmo me estimas para un 10 km?. La respuesta debería
  llevar el tiempo, el ritmo y el margen dentro de la frase, sin paréntesis."
- Ariel hace los commits. Claude solo da el Summary y la Description.
- Excepciones a la regla de dos puntos y paréntesis, aprobadas el 04/12/2026:
  - los tiempos y ritmos como 5:09 min/km o 01:05:30;
  - los recuadros de los gráficos al pasar el ratón, del tipo "FC: 150 ppm";
  - los encabezados de tabla con unidades, como "Ritmo (min/km)". El código usa esos
    nombres como claves de columna en unos 20 sitios de `backend.py` y `modelo.py`, así
    que se revisan en la etapa 4 de limpieza.
- La ayuda del TRIMP ya no explica que no alimenta la columna Carga. Ariel quitó esa frase.

## 4. Problemas conocidos sin resolver

- **Tres fallos silenciosos, pendientes de decisión:**
  - El diario de estado dice "Estado registrado." aunque la escritura falle, porque
    `agente.registrar_estado` descarta el error. La propuesta es avisar del fallo y mandar
    el detalle a la terminal.
  - `guardar_historial`, `borrar_historial`, `guardar_ajustes`, `leer_ajustes` y
    `leer_fc_manual` descartan el error sin dejar rastro. Si falla la lectura del pulso
    manual, la carga se calcula sin él y nadie se entera. La propuesta es dejar el
    detalle en la terminal sin cambiar la pantalla.
  - Los fallos de la sincronización salen en azul con `st.info`, igual que "Sin cambios".
    La propuesta es mostrarlos en rojo.
- **`fc_maxima` con picos imposibles.** Cuatro actividades traen de Strava una FC máxima
  de 200 a 204, por encima de los 199 medidos, probablemente del sensor. Las fechas son
  22/02, 31/03 y 30/04/2026 y 01/06/2023. Athletix no usa esa columna para las zonas, así
  que se dejaron.
- **`requirements.txt` fija todas las versiones** del entorno local con Python 3.14 desde
  el 22/11 y empieza con un carácter BOM invisible. pip lo tolera, pero no se comprobó si
  el instalador de Streamlit Cloud también lo hace. Si la app desplegada funciona desde
  esa fecha, no hay problema.

## 5. Para levantar y probar en la laptop nueva

- El 04/12/2026 la app arrancó bien en la laptop nueva con Python 3.14.10 del `.venv`, y
  las siete pestañas cargaron sin errores.
- La instalación y el `.env` están en el README. El `.env` no va en git y hay que
  copiarlo a mano. Conviene usar Python 3.14, la versión con la que se fijaron las
  dependencias.
- Hay que usar el Python del `.venv`. El Python del sistema no tiene `supabase` y los
  scripts fallan al importar `data_loader`.
- `actividades_sincronizadas.csv` y los `.json` sueltos de la raíz no hace falta copiarlos.
  Son restos de antes de Supabase y ningún módulo los lee.
- Para probar sin escribir en el Supabase real, la app se corre sin navegador con
  `streamlit.testing.v1.AppTest`:
  - Antes se reemplazan por versiones falsas las funciones de `data_loader` que escriben,
    o el cliente `data_loader._supabase`.
  - La variable `ANTHROPIC_BASE_URL=http://127.0.0.1:9` impide que el agente llame a la
    API.
