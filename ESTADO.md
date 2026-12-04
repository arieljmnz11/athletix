# Estado del trabajo

Actualizado el 04/12/2026, al migrar a otra laptop. Complementa a CLAUDE.md y al README,
no los repite.

## 1. Qué se hizo en la última sesión, todo terminado y commiteado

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

1. **Decidir la contradicción en la etapa 1 de CLAUDE.md.** Dice que solo se traen series
   de carreras recientes, pero también que de las series sale la potencia en ciclismo,
   que necesitaría series de bici. Ariel no ha decidido si quitar la parte de ciclismo.
2. **Decidir si se arreglan los tres mensajes de error de Pulso manual**, ver el punto 4.
3. **Etapa 1, Series de Strava.** Ariel decide el diseño aparte, no empezarla sin él. Al
   diseñarla, tener en cuenta que si los mejores esfuerzos también se traen solo de las
   carreras recientes, el verificador no los tendrá para las marcas viejas. Hoy su mejor
   marca en 10 km es del 04/08/2024.

## 3. Decisiones que no están en CLAUDE.md

- En la sección **Qué probar** de cada cambio va solo la acción concreta en pantalla y lo
  que debería verse. Nada de pasos de reinicio, Ctrl+C ni explicaciones ahí. Ejemplo de
  Ariel: "Repite la pregunta ¿Qué ritmo me estimas para un 10 km?. La respuesta debería
  llevar el tiempo, el ritmo y el margen dentro de la frase, sin paréntesis."
- Ariel hace los commits. Claude solo da el Summary y la Description.

## 4. Problemas conocidos sin resolver

- **Errores con texto técnico en Pulso manual.** "No se pudo guardar la serie", "borrar" y
  "mover" pegan después de dos puntos el error crudo de Supabase. Están en
  `guardar_fc_manual`, `borrar_fc_manual` y `reasignar_fc_manual` de `data_loader.py`.
- **Textos que rompen la regla de la interfaz**, sin dos puntos ni paréntesis:
  - En Pulso manual:
    - el aviso "No se reconoció ninguna muestra" lleva "(HH:MM:SS o MM:SS)";
    - el pie del gráfico dice "Serie guardada: 52min cubiertos";
    - las ayudas de FC media y TRIMP usan dos puntos.
  - En la sincronización, el mensaje de error de Strava lleva el código entre paréntesis.
- **`fc_maxima` con picos imposibles.** Cuatro actividades traen de Strava una FC máxima
  de 200 a 204, por encima de los 199 medidos, probablemente del sensor. Las fechas son
  22/02, 31/03 y 30/04/2026 y 01/06/2023. Athletix no usa esa columna para las zonas, así
  que se dejaron.
- **`requirements.txt` fija todas las versiones** del entorno local con Python 3.14 desde
  el 22/11 y empieza con un carácter BOM invisible. pip lo tolera, pero no se comprobó si
  el instalador de Streamlit Cloud también lo hace. Si la app desplegada funciona desde
  esa fecha, no hay problema.

## 5. Para levantar y probar en la laptop nueva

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
