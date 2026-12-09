# Historias de usuario del visor de misiones

Versión 2 · 9/12/2026 · alcance: `src/mission_control/interfaces/web` (visor de solo lectura).
Las historias describen **qué** necesita cada usuario. El aspecto elegido (9/12) es el de una estación de tierra con fichas de vuelo por vehículo.

## Tecnología

| Parte | Lenguaje y herramientas |
|---|---|
| Servidor | Python 3.14, solo biblioteca estándar (`http.server.ThreadingHTTPServer`) en `server.py`; escucha en 127.0.0.1. |
| API | JSON por `GET` (`/api/missions`, `/api/stories`, `/api/experiments`…); `data.py` lee las carpetas de evidencias. Un `POST` devuelve 405. |
| Páginas | HTML, CSS y JavaScript sin frameworks ni dependencias externas (nada se descarga de internet). Mapas en SVG dibujados por el propio script. |
| Idioma y tema | `ui.js` (selector y tema) e `i18n.js` (textos en catalán e inglés; el castellano es el idioma de origen). |

## Usuarios

| Rol | Quién es | Qué espera del visor |
|---|---|---|
| **Operador** | Persona que aprueba y lanza las misiones desde la CLI (`mission-control supervisor approve`, `demo.sh`). | Ver rápido si una ejecución acabó bien y por qué no, sin leer JSON. |
| **Evaluador** | Director del TFG o miembro del tribunal; no conoce el código. | Entender en pocos minutos qué hace el sistema y qué evidencia es real y cuál no. |
| **Investigador** | Joel cuando analiza resultados para la memoria. | Comparar ejecuciones, sacar cifras y comprobar la integridad de los datos. |
| **Piloto de pruebas** | Quien llevará un `.plan` a SafeFlight o QGroundControl para un vuelo real. | Descargar exactamente el plan validado y comprobar su hash. |

Restricción común: el visor **nunca** aprueba, arranca ni envía órdenes a un vehículo (solo `GET` en 127.0.0.1).

## Historias

Estado: **Hecha** = implementada y comprobada con capturas o tests · **Parcial** · **Pendiente**.
Prioridad MoSCoW: M (imprescindible), S (debería), C (podría), W (no en este TFG).

### HU-01 · Ver todas las misiones de un vistazo — M · Hecha
**Como** evaluador **quiero** una portada con todas las misiones y ejecuciones y unas cifras globales **para**
saber en segundos cuánto se ha probado y con qué resultado.
- Dado que hay registros, cuando abro `/`, entonces veo el número de ejecuciones en SITL (completadas y no
  completadas), misiones planificadas, sesiones del rover y la fecha de la última ejecución.
- Las misiones forman un registro en tabla, ordenado de la más reciente a la más antigua: fecha UTC, tipo,
  vehículos, estado, origen de los datos y revisión.
- Los filtros «Todas», «Ejecuciones», «Planificadas» y «Rover» muestran cuántos registros hay de cada tipo.

### HU-02 · Distinguir la evidencia real de la simulada — M · Hecha
**Como** evaluador **quiero** ver en cada ficha de qué tipo es la evidencia **para** no confundir una simulación,
una reproducción o una validación con un vuelo.
- Cada fila del registro y cada detalle llevan una etiqueta: «SITL · ArduPilot real», «Adaptadores simulados»,
  «Reproducción grabada» o «Solo validación», con colores distintos.
- El pie de página recuerda que SITL es una simulación con autopilotos reales, no un vuelo físico.
- Las ejecuciones marcadas como experimento (fallo inyectado) o no válidas llevan su propia etiqueta.

### HU-03 · Seguir el camino de una misión de principio a fin — M · Hecha
**Como** evaluador **quiero** ver los pasos Planificada → Validada → Aprobada → Ejecutada → Registrada **para**
entender que entre el modelo de lenguaje y el vehículo hay validación determinista y una aprobación humana.
- Cada paso indica quién lo hizo (agentes, validador, operador, vehículos, cadena de eventos).
- Un paso que falla se marca en rojo; uno que no ha ocurrido queda pendiente, nunca se da por hecho.
- «Aprobada» cuenta las aprobaciones aceptadas frente al número de vehículos (p. ej. 3/3).

### HU-04 · Ver en un mapa lo planificado y lo ejecutado — M · Hecha
**Como** operador **quiero** un mapa con la ruta planificada y la recorrida por cada vehículo **para** ver si
siguieron el plan.
- Ruta planificada en línea discontinua y recorrido registrado en línea continua, con un color por vehículo.
- El punto de despegue se marca con «H» y los puntos de paso se numeran en orden.
- El mapa tiene escala en metros y flecha de norte; las etiquetas no se solapan.

### HU-05 · Reproducir la ejecución — S · Hecha
**Como** evaluador **quiero** reproducir el movimiento de los vehículos **para** ver el orden real (los drones
primero, el rover después).
- ▶ reproduce las posiciones registradas de todos los vehículos sobre un reloj común; la barra permite saltar
  a cualquier instante y hay velocidades 1×, 4×, 10× y 30×.
- Solo se dibujan posiciones registradas; no se interpola más allá de los datos.
- Un enlace `?mission=<id>&t=<s>&rate=<x>&play=1` abre el mismo instante en otro navegador.

### HU-06 · Comprobar cada vehículo con su ficha de vuelo — M · Hecha
**Como** operador **quiero** una ficha de vuelo por vehículo con su secuencia de pasos, recorrido, tiempo y
velocidad máxima frente al límite del plan **para** detectar a cuál le pasó algo y en qué paso.
- La secuencia muestra despegue (altura alcanzada), cada punto de paso y la aproximación (distancia mínima al
  punto) y el aterrizaje (distancia al punto del plan); un paso fallido se marca en rojo y uno no alcanzado
  queda «Sin terminar».
- La velocidad máxima se pone en rojo si supera el límite del plan.
- Si el vehículo esperó a otro, la ficha lo dice (p. ej. «sale cuando Dron 2 termina, aire y tierra a 4,11 m,
  menos de 8,5 m»).
- Si el vehículo falló, la ficha muestra el motivo registrado.

### HU-07 · Entender quién decidió cada cosa — M · Hecha
**Como** evaluador **quiero** una cronología con las decisiones del coordinador en lenguaje claro **para** saber
cuándo se aprobó, cuándo arrancó y cuándo terminó cada vehículo.
- Las decisiones (`RUN_START`, `APPROVAL_ACCEPTED`, `EXECUTE`, `RESULT`, `RUN_END`…) aparecen traducidas,
  con hora UTC y vehículo.
- Las dependencias entre vehículos se explican (p. ej. «el rover espera al dron 2 por proximidad aire-tierra»).

### HU-08 · Descargar el plan validado — M · Hecha
**Como** piloto de pruebas **quiero** descargar el `.plan` de cada vehículo con su SHA-256 **para** cargar en
SafeFlight o QGroundControl exactamente el plan que se validó y aprobó.
- La sección «Ficheros» enlaza cada `.plan` y muestra el inicio de su hash.
- Hay enlaces al informe en Markdown y en JSON.

### HU-09 · Verificar la integridad — S · Hecha
**Como** investigador **quiero** ver los hashes de plan y de traza, el SYSID, el puerto, el aislamiento de red
y la cabeza de la cadena de eventos **para** poder comprobar que los datos no se han tocado.
- Están en «Detalles técnicos», plegados por defecto para no molestar al evaluador.

### HU-10 · Relacionar una misión con sus ejecuciones — S · Hecha
**Como** investigador **quiero** que una misión planificada enlace todas sus ejecuciones **para** no buscarlas
a mano.
- El detalle de la misión lista sus ejecuciones con fecha y estado; cada ficha de ejecución dice de qué misión es.
- Si el informe de planificación no coincide con lo ejecutado (límites revisados después), se avisa.

### HU-11 · Ver la conversación entre agentes — S · Parcial
**Como** evaluador **quiero** ver qué propuso cada agente (supervisor, dron, rover) y qué hizo el validador
**para** entender el papel del modelo de lenguaje.
- Página «De la petición al vuelo»: petición, agentes, mensajes, trazabilidad por vehículo y trayectorias,
  con el mismo estilo que el resto del visor (9/12).
- Pendiente: las etiquetas que aún se solapan en su mapa.

### HU-12 · Comparar ejecuciones — C · Pendiente
**Como** investigador **quiero** seleccionar varias ejecuciones y ver una tabla con duración, error de llegada y
velocidad máxima **para** el capítulo de resultados (repeticiones, tarea 7).

### HU-13 · Exportar figuras para la memoria — C · Pendiente
**Como** investigador **quiero** descargar el mapa y los indicadores como imagen SVG/PNG **para** usarlos en la
memoria sin capturas de pantalla.

### HU-14 · Ver una ejecución en directo — W · Fuera de alcance
**Como** operador **quiero** ver la posición en tiempo real durante la ejecución. Queda fuera: el visor lee
registros cerrados y no abre conexiones con los vehículos (decisión de seguridad).

### HU-15 · Aprobar o lanzar desde la web — W · Fuera de alcance
No se implementa a propósito: la aprobación es un acto humano por la CLI, ligado a la sesión y a los hashes
(D7-4a). Un botón web sería un camino nuevo hacia el vehículo.

### HU-16 · Usar el visor en castellano, catalán o inglés — S · Hecha
**Como** evaluador **quiero** elegir el idioma de la interfaz **para** enseñar el sistema al tribunal en catalán
o a un lector que no habla castellano.
- Un selector en la barra superior ofrece castellano, catalán e inglés; la elección se recuerda en el navegador
  y también se puede fijar con `?lang=ca|en|es`.
- Se traducen todas las etiquetas del visor y las fechas y números siguen el formato de cada idioma.
- El contenido registrado (resúmenes de los informes, notas de revisión, mensajes de los agentes, títulos de las
  historias y códigos como `COMPLETED`) se muestra tal como se grabó: traducirlo sería reescribir evidencias.

### HU-17 · Elegir tema claro u oscuro — C · Hecha
**Como** operador **quiero** cambiar entre tema claro y oscuro **para** leer el visor cómodo en una sala con
proyector o con poca luz.
- Un botón en la barra superior cambia el tema de las tres páginas, mapas incluidos; se recuerda en el navegador
  y se puede fijar con `?theme=dark|light`. Sin elección previa se sigue la preferencia del sistema.

### HU-18 · Reconocer cada registro sin leer identificadores — S · Hecha
**Como** evaluador **quiero** que cada ejecución se llame por su fecha **para** no tener que leer códigos como
`EXE-56f75ae9a6e9`.
- El título es del tipo «Ejecución en SITL del 07/12/2026 14:03»; en el registro, debajo, se indica de qué plan
  viene.
- El identificador interno queda como «ref.» en la esquina del detalle y en «Detalles técnicos».

## Trazabilidad

| Historia | Dónde está | Comprobación |
|---|---|---|
| HU-01, HU-02 | `static/app.js` `renderList` | captura `after_home.png`, `tests/test_webapp_viewer.py` |
| HU-03, HU-06, HU-07 | `stepper`, `vehicles` (fichas), `stepCells`, `waits`, `timeline` | ejecución EXE-56f75ae9a6e9 (7/12) |
| HU-04, HU-05 | `drawMap`, `render`, `data.py _tracks` (tiempos y alturas) | captura `after_run.png`, enlace con `t=60` |
| HU-08, HU-09 | `files` | enlaces `/api/missions/<id>/plan/…` |
| HU-10 | `runsOf` | misión SUP-20261127T190007Z-6ce40de7ee (14 ejecuciones) |
| HU-16, HU-17 | `static/ui.js`, `static/i18n.js` | capturas en catalán y en inglés, con tema claro y oscuro (9/12); comprobación de que ningún texto de la interfaz queda sin traducir |
| HU-18 | `title`, `planOf` en `static/app.js` | registro y detalle de EXE-56f75ae9a6e9 |
