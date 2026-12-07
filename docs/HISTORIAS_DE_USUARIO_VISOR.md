# Historias de usuario del visor de misiones

Versión 1 · 7/12/2026 · alcance: `src/mission_control/interfaces/web` (visor de solo lectura).
La estética está pendiente de revisión con Joel; las historias describen **qué** necesita cada usuario, no el aspecto.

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
- Cada misión es una ficha con tipo, nombre, fecha UTC, vehículos y estado en español.
- Los filtros «Ejecuciones», «Planificadas» y «Rover» muestran cuántos registros hay de cada tipo.

### HU-02 · Distinguir la evidencia real de la simulada — M · Hecha
**Como** evaluador **quiero** ver en cada ficha de qué tipo es la evidencia **para** no confundir una simulación,
una reproducción o una validación con un vuelo.
- Cada ficha y cada detalle llevan una etiqueta: «SITL · ArduPilot real», «Adaptadores simulados»,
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

### HU-06 · Comprobar cada vehículo — M · Hecha
**Como** operador **quiero** una tarjeta por vehículo con recorrido, duración, altura máxima, puntos alcanzados
y velocidad máxima frente al límite del plan **para** detectar a cuál le pasó algo.
- La barra de velocidad se pone roja si se supera el límite del plan.
- Si el vehículo falló, la tarjeta muestra el motivo registrado.

### HU-07 · Entender quién decidió cada cosa — M · Hecha
**Como** evaluador **quiero** una cronología con las decisiones del coordinador en lenguaje claro **para** saber
cuándo se aprobó, cuándo arrancó y cuándo terminó cada vehículo.
- Las decisiones (`RUN_START`, `APPROVAL_ACCEPTED`, `EXECUTE`, `RESULT`, `RUN_END`…) aparecen traducidas,
  con hora UTC y vehículo.
- Las dependencias entre vehículos se explican (p. ej. «el rover espera al dron 2 por proximidad aire-tierra»).

### HU-08 · Descargar el plan validado — M · Hecha
**Como** piloto de pruebas **quiero** descargar el `.plan` de cada vehículo con su SHA-256 **para** cargar en
SafeFlight o QGroundControl exactamente el plan que se validó y aprobó.
- La sección «Ficheros y verificación» enlaza cada `.plan` y muestra el inicio de su hash.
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
- Página «De la petición al vuelo»: petición, agentes, mensajes, trazabilidad por vehículo y trayectorias.
- Pendiente: revisar los textos técnicos en inglés y las etiquetas que aún se solapan en su mapa.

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

## Pendiente

Rediseño estético (7/12/2026): el contenido está aceptado, el aspecto se rehará cuando Joel elija un estilo.

## Trazabilidad

| Historia | Dónde está | Comprobación |
|---|---|---|
| HU-01, HU-02 | `static/app.js` `renderList` | captura `after_home.png`, `tests/test_webapp_viewer.py` |
| HU-03, HU-06, HU-07 | `stepper`, `vehicles`, `timeline` | ejecución EXE-56f75ae9a6e9 (7/12) |
| HU-04, HU-05 | `drawMap`, `render`, `data.py _tracks` (tiempos y alturas) | captura `after_run.png`, enlace con `t=60` |
| HU-08, HU-09 | `files` | enlaces `/api/missions/<id>/plan/…` |
| HU-10 | `runsOf` | misión SUP-20261127T190007Z-6ce40de7ee (14 ejecuciones) |
