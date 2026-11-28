# Ejemplos del observador de tareas (`tfg.task-observation/1`)

Generado con `python -m multiagent.supervisor.task_observer_examples --out DIR`. Es offline: no se ha enviado MAVLink,
no ha corrido SITL y no se ha autorizado nada. Las sesiones del motor se crean aquí, sobre copias de las misiones; la
evidencia original no se toca.

| Carpeta | Procedencia | Contenido |
|---|---|---|
| `replay/` | `REPLAY_RECORDED_SITL` | instantáneas de los tres vehículos del vuelo sellado `EXE-240672bc97e8`, en cuatro instantes |
| `fault/` | `REPLAY_RECORDED_SITL` | el fallo controlado sellado `EXE-f94c6caa37fc` (ver abajo): antes, durante y después |
| `fixtures/` | `SYNTHETIC` | instantáneas a partir de tramas MAVLink construidas a mano: completa, incompleta, enlace caducado, SYSID ajeno |
| `v1/` | — | continuidad de V1 (`tfg.v1-continuity/1`) en cada instante |

## Vuelo sellado `EXE-240672bc97e8`

Las tres primeras respuestas son del motor `MissionAdaptation` real, en una única sesión (`replay/engine-session`). La
cuarta la da el filtro de entrada del observador, sin llamar al motor.

| Instante | Estados de tarea | Respuesta | V1 |
|---|---|---|---|
| `1-idle` 14:43:30 | todos `NOT_STARTED` | `CONTINUE_MONITORING` | A |
| `2-flying` 14:44:20 | drones `RUNNING`, rover `NOT_STARTED` | `WAIT_FOR_DEPENDENCY` | A |
| `3-drone_01-result` 14:44:36 | drone_01 `COMPLETED` (informe de confianza) | `INTERVENTION_REQUIRED` (`COMPLETION_REQUIRES_TRUSTED_EVIDENCE_READER`) | A |
| `4-rover-result` | rover `UNKNOWN` (desarmado, sin contrato de finalización) | `INTERVENTION_REQUIRED` sin llamar al motor | C |

## Fallo controlado `EXE-f94c6caa37fc`

Fue una ejecución en ArduPilot SITL real el 27/11, con el fallo previsto en `sitl_run --fault-gcs-silence drone_01:2`:
- se silenció el latido GCS hacia drone_01;
- el autopiloto declaró «GCS Failsafe» y pasó a RTL;
- el ejecutor marcó la tarea como FAILED y el rover no se liberó.

| Instante | drone_01 | Respuesta | V1 |
|---|---|---|---|
| `1-before` 19:25:00 | `RUNNING`, disponible | — | C: el rover no tiene telemetría |
| `2-failsafe` 19:25:10 | `RUNNING` en RTL; failsafe observado (STATUSTEXT); `available` = false (derivado) | `INTERVENTION_REQUIRED` (`ACTIVE_TASK_SAFETY_EVENT`), REPLAY/REAL_SITL | **B** |
| `3-landed` 19:25:53 | desarmado, `UNKNOWN`: no se interpreta como completado | — | B |

Las instantáneas en vivo (`LIVE_MAVLINK`) solo se producen en los tests, con un vehículo de prueba, porque necesitan
un enlace activo. No se guardan como evidencia.
