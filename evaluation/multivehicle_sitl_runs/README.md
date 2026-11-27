# Ejecuciones multivehículo en ArduPilot SITL real (26–27/11/2026)

Dos ArduCopter y un ArduRover reales (binarios SITL de ArduPilot 4.8.0-dev, física nativa de ArduPilot, **sin
Gazebo**) supervisados por el coordinador `multiagent.supervisor.multi_vehicle` con el adaptador
`sitl_mavlink_adapter` (REAL_SITL). Todo en el contenedor `tfg-multivehicle-sitl` con `--network none` (solo `lo`);
el coordinador comparte ese espacio de red y no alcanza nada más.

`run.json` no se edita nunca. La validez de cada ejecución se califica aparte en `ANNOTATIONS.json` (el visor la
muestra al lado). `SHA256SUMS` fija todos los archivos de esta carpeta.

| Carpeta | Contenido |
|---|---|
| `runs/<misión>__<EXE>/` | `run.json` (decisiones, estado por vehículo, pasos, latencias, aislamiento, fallos inyectados) y `<vehículo>.trace.jsonl` (posiciones del autopiloto) |
| `telemetry/<EXE>/` | `<vehículo>.tlog` (MAVLink crudo, legible con pymavlink/MAVExplorer) y `<vehículo>.events.jsonl` (comandos, ACK, modos, STATUSTEXT, fallos) |
| `observe/<nombre>/` | observador pasivo (sin heartbeat ni comandos) tras un fallo: qué hizo el autopiloto por sí solo |
| `viewer/` | capturas del visor |

## Ejecuciones que cuentan

| Ejecución | Qué demuestra | Resultado |
|---|---|---|
| `EXE-0c16b23d00c1` | **C + D**: 2 drones en paralelo + rover liberado solo tras ambos COMPLETED | COMPLETED (3/3), límites de velocidad respetados, aterrizaje a 0,03 / 0,06 m del punto del plan |
| `EXE-c1b508836e62` | **E**: autopiloto de drone_02 congelado en vuelo | drone_02 FAILED `LINK_LOST`, drone_01 COMPLETED, rover BLOCKED; al reanudar, failsafe GCS → RTL → aterriza a 0,03 m de casa |
| `EXE-f94c6caa37fc` | Failsafe GCS con enlace vivo (sin heartbeat del supervisor) | RTL 5,2 s después; el supervisor no lo anula; drone_02 COMPLETED, rover BLOCKED |
| `EXE-0bf9c9952ed7` | Caída del supervisor (contenedor coordinador matado) | sin `run.json`; ambos drones RTL → aterrizan y desarman en casa; rover nunca armado |

El resto (rechazos de admisión, fallos por configuración, el error del adaptador y las ejecuciones previas al control
de velocidad o de punto de aterrizaje) están en `ANNOTATIONS.json` con su motivo. Las ejecuciones A y B del 26/11
(`EXE-f7122b7f12b0`, `EXE-8bb3ddea2c5f`) prueban identidad, rutas y paralelismo, pero **no** el cumplimiento de la
velocidad ni del punto de aterrizaje: quedan sustituidas por `EXE-0c16b23d00c1`.

## Reproducir

Ver `docs/multivehicle-sitl-validation-2026-11-27.md` (sección «Reproducir»).
