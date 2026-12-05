# Estado del trabajo

Actualizado el 05/12/2026, en la laptop nueva. Complementa a CLAUDE.md y al README,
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
  - Ningún fallo de Supabase pasa ya en silencio. Las lecturas que fallan dan un aviso
    amarillo y los guardados que fallan uno rojo. Los mensajes no adivinan la causa y
    dicen "Vuelve a intentarlo en un rato". En la sincronización, los fallos salen en
    rojo, las dos protecciones contra borrados en amarillo y "Sin cambios" en azul.
  - Tres riesgos de perder datos, cerrados:
    - Si no se leen los ajustes, Guardar ajustes se desactiva para no pisarlos con el
      respaldo.
    - Si no se lee la memoria del Coach, esa sesión no guarda nada.
    - La memoria ya no se borra y reescribe entera, solo se le añade cada intercambio con
      `agente.agregar_al_historial`.
  - El pulso manual se lee una sola vez por recarga en `app.py` y llega al cálculo por
    `cargar_y_procesar_datos(resumen_pulso)`. Los scripts siguen llamándola sin argumento
    y obtienen lo mismo. Una lectura fallida ya no se queda diez minutos en la caché, ni
    del pulso ni de los ajustes.
  - `sincronizar_con_strava` devuelve un diccionario con un texto por color, `exito`,
    `info`, `aviso` y `error`, más el número de `cambios`.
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

1. **Etapa 1, Series de Strava.** El diseño ya está en CLAUDE.md, decidido el 04/12/2026
   y corregido el mismo día con seis ajustes de Ariel. El SQL de las dos tablas ya está
   corrido, y la clave de los Secrets de Streamlit Cloud empieza por `sb_secret_`. Ariel
   aprobó el plan de cinco pasos y pidió esperar su sí al terminar cada uno.
   - Paso 1 aprobado el 05/12/2026. Ariel comparó el GAP por km con el RAP de la app de
     Strava y cuadra. Las pausas quedaron como dice CLAUDE.md.
   - Paso 2 aprobado y commiteado el 05/12/2026. `series_strava.py` ya tiene el contador
     del límite, la lista de pendientes, el proceso de cada carrera y el lote, que nunca
     espera. `config.INICIO_SERIES` guarda el 01/02/2026.
   - Paso 3 escrito el 05/12/2026, sin commit y sin ejecutar. `cargar_series.py` espera al
     siguiente bloque o a las 19:00, no repite en la misma ejecución una carrera que
     falló, y conserva el resumen si se corta con Ctrl+C. `procesar_pendientes` ganó
     `omitir`, `resumen` y `progreso`, y cada fallida trae su motivo. Pasó 28 pruebas con
     Strava, Supabase y reloj falsos, y las 44 del paso 2 siguen bien. En la base real hay
     121 carreras pendientes y las tablas nuevas siguen vacías. Falta que Ariel lo ejecute
     y revisar juntos el resumen, sobre todo las carreras que no cuadren.
   - Su mejor 10 km es del 04/08/2024, antes del 01/02/2026, así que las marcas viejas
     quedan fuera mientras no se mueva la fecha de inicio.
   Resultado de la medición, con 4 pedidos a la API más el canje del token:
   - Cada km de `splits_metric` trae `average_grade_adjusted_speed`, tanto en la carrera
     del 31/05/2026 como en el trail run del 12/09/2026. El detalle no trae un GAP de la
     actividad entera, así que hay que calcularlo a partir de los km.
   - Los mejores esfuerzos van de 400 m hasta la distancia de la salida, y todos traen
     `start_index` y `end_index`.
   - Desde el 01/02/2026 hay 120 carreras, 90 Run y 30 TrailRun. Nueve son manuales y son
     las únicas sin mapa. Ninguna es en cinta.

2. **Aviso de series de pulso sin actividad.** La pestaña Pulso manual quedó oculta salvo
   que se active en Ajustes, commiteado el 05/12/2026, con la columna
   `mostrar_pulso_manual` ya creada en Supabase. Mientras esté oculta, una serie que se
   quede sin actividad no se ve en ningún lado. Ariel aprobó un aviso amarillo que salga
   solo si hay alguna, después de sincronizar, y pidió ver el texto antes de programarlo.

## 3. Decisiones que no están en CLAUDE.md

- En la sección **Qué probar** de cada cambio va solo la acción concreta en pantalla y lo
  que debería verse. Nada de pasos de reinicio, Ctrl+C ni explicaciones ahí. Ejemplo de
  Ariel: "Repite la pregunta ¿Qué ritmo me estimas para un 10 km?. La respuesta debería
  llevar el tiempo, el ritmo y el margen dentro de la frase, sin paréntesis."
- Ariel hace los commits. Claude solo da el Summary y la Description.
- Ariel casi siempre usa la app publicada, así que cada paso de **Qué probar** tiene que
  funcionar ahí, o decir que es solo en local. Apagar el Wi-Fi en la app publicada corta el
  navegador del servidor y no prueba nada de la app.
- Excepciones a la regla de dos puntos y paréntesis, aprobadas el 04/12/2026:
  - los tiempos y ritmos como 5:09 min/km o 01:05:30;
  - los recuadros de los gráficos al pasar el ratón, del tipo "FC: 150 ppm";
  - los encabezados de tabla con unidades, como "Ritmo (min/km)". El código usa esos
    nombres como claves de columna en unos 20 sitios de `backend.py` y `modelo.py`, así
    que se revisan en la etapa 4 de limpieza.
- La ayuda del TRIMP ya no explica que no alimenta la columna Carga. Ariel quitó esa frase.
- Los mensajes de fallo no adivinan la causa, porque puede fallar Supabase y no la conexión.
  Dicen qué falló y "Vuelve a intentarlo en un rato". La excepción son los códigos de
  Strava y de Anthropic que sí indican la causa, como credenciales o exceso de peticiones.
- Colores de los avisos:
  - rojo para un guardado que falla, o cuando no se puede mostrar nada;
  - amarillo para una lectura que falla y cambia lo que se ve o lo que responde el Coach,
    y para las protecciones que evitan borrar;
  - azul para lo informativo, como "Sin cambios";
  - verde para el éxito.
  En todos los casos el detalle técnico va a la terminal, o a los registros de Manage app.

## 4. Problemas conocidos sin resolver

- **Coach sin saldo.** Si se acaba el saldo de la cuenta de Anthropic, el Coach dice "El
  Coach no pudo responder. Vuelve a preguntar en un rato.", que no da la causa. Se podría
  detectar ese caso y dar un mensaje propio. Ariel aún no lo ha decidido.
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
