# Interfaz observación → adaptación (`tfg.observation-bridge/1`)

**Estado:** implementado en `integration/observation-adaptation`. Esta rama une:
- `feature/mission-observation-feedback` (`bafca8b30`);
- `feature/mission-event-adaptation` (`ec9b717d5`);
- la base `integration/llm-agents-strategy-eval` (`0ba44ba5e`).

**Código:**
- `multiagent/supervisor/adaptation_bridge.py`: el puente y la línea temporal;
- `adaptation_scenarios.py`: los escenarios nominal, A y B;
- `mission_story.py` y `webapp/static/story.js`: el visor.

**Tests:** `tests/test_observation_adaptation.py`.

No hay un segundo motor. El puente traduce `tfg.mission-observation/1` a la entrada que ya acepta `MissionAdaptation`
(`tfg.execution-observation/1`). Después llama al motor real y vuelve a expresar su diario como `tfg.mission-observation/1`.
No envía comandos, no autoriza y no cambia la política pasiva, que sigue en `False`. Tampoco cambia los failsafes ni los
contratos de aprobación.

## 1. Flujo

```
VEHICLE_STATE (perfil task-snapshot/1), uno o varios por vehículo
   └─ to_execution_event ─► ExecutionEvent (tfg.execution-observation/1)  + bridge.json (procedencia por campo)
        └─ MissionAdaptation.process ─► diario SQLite + decisions.json + versions/v000N + candidates/…/messages.jsonl
             └─ cycle_timeline ─► timeline.jsonl (tfg.mission-observation/1) ─► story.html
```

Cada ciclo deja en `cycle/` los siguientes ficheros:

| Fichero | Contenido |
|---|---|
| `input-observations.jsonl` | los registros de observación de entrada, validados |
| `engine-event.json` | el evento exacto que recibió el motor |
| `bridge.json` | la correspondencia, la procedencia de cada campo y `replay_at` |
| `session/` | la sesión del motor, sin tocar |
| `engine-result.json` | la respuesta del motor |
| `timeline.jsonl` y `timeline-summary.json` | la línea temporal y su resumen con hash |

## 2. Entrada: `VEHICLE_STATE` con `payload.profile = "task-snapshot/1"`

**Campos del payload:** los mismos que `Observation` del motor, salvo las identidades:
- `task_state`, `available`, `link`, `battery_percent`;
- `on_ground`, `armed`, `at_declared_start`;
- `waypoint_error_m`, `waypoint_tolerance_m`;
- `completion_result`.

Un registro puede llevar solo una parte de estos campos. El puente une los registros del mismo vehículo. Si dos
registros dan valores distintos para el mismo campo, rechaza la entrada.

**Identidades:** se exigen en todos los registros y han de coincidir con el manifiesto vigente:
- `mission_id`, `execution_id` y `manifest_sha256`;
- `vehicle_id`, `task_id` y `plan_sha256`.

**`completion_result`:** en una ejecución registrada procede de `events.jsonl` (eventos `STEP`) y de `final_armed`. El
motor solo confirma la finalización con `completion.assess_copter_execution`, que debe dar `CONFIRMED_SIMULATED`.

## 3. Reglas de correspondencia

Las reglas se aplican en este orden. La procedencia más débil gana, y nunca se asciende.

| Entradas | `source_kind` / `origin_kind` del motor |
|---|---|
| alguna `SYNTHETIC` | `SYNTHETIC` / `SYNTHETIC` |
| todas `REPLAY_RECORDED_SIMULATED` | `REPLAY` / `SIMULATED_ADAPTER`, con `replay_at` = el último UTC registrado |
| todas `REPLAY_RECORDED_SITL` | `REPLAY` / `REAL_SITL`, con `replay_at` |
| todas `LIVE_MAVLINK` | `REAL` / `REAL_SITL`. El motor responde hoy `INTERVENTION_REQUIRED` (§7) |

**Rechazos:** el puente rechaza la entrada antes de crear ninguna sesión. Cada rechazo tiene su código de error:

| Código | Caso |
|---|---|
| `NO_OBSERVATIONS` | no hay registros |
| `INVALID_OBSERVATION` | el validador de `tfg.mission-observation/1` lo rechaza, incluido un `event_id` alterado |
| `NO_UTC_FROM_MONOTONIC` | un reloj `HOST_MONOTONIC` |
| `NOT_ENGINE_INPUT` | un tipo distinto de `VEHICLE_STATE` |
| `PLANNING_OUTPUT_IS_NOT_AN_OBSERVATION` | un registro `OFFLINE_REAL_CODE` |
| `MIXED_OR_MISSING_IDENTITIES` | misiones, ejecuciones o manifiestos mezclados |
| `VEHICLE_TASK_MISMATCH` | una tarea que no corresponde al vehículo |
| `CONFLICTING_FIELD` | dos valores distintos para el mismo campo |
| `LIVE_MIXED_WITH_NON_LIVE` | `LIVE_MAVLINK` mezclado con otras procedencias |
| `MIXED_REPLAY_ORIGINS` | relecturas de SITL y del adaptador mezcladas |

Si la entrada pasa el puente, el motor aplica después sus propias comprobaciones:
- la vinculación de misión, ejecución, versión y orden;
- la identidad, la tarea y el plan de cada vehículo;
- la antigüedad de la observación, entre 0 y 30 s respecto a `now` o a `replay_at`.

## 4. Salida: diario del motor → `tfg.mission-observation/1`

Todos los registros de salida tienen la procedencia `OFFLINE_REAL_CODE`. Las horas son las UTC del propio diario
(`SUPERVISION_RECORD`) o de los mensajes de los agentes (`AGENT_MESSAGE`).

| Diario o artefacto del motor | Registro |
|---|---|
| `OBSERVATION_RECEIVED` | `DELIVERY` → `SupervisorAgent` |
| `EVENT_CLASSIFIED` | `MISSION_STATE` (`labels`, `pending_tasks`) |
| nota de un especialista | `DELIVERY` → ese agente (p. ej. `RoverAgent_rover_01`: `WAITING_FOR_EXECUTION_DEPENDENCIES`) |
| `PENDING_TASKS_DELEGATED` | `REVISION_PROPOSAL` del Supervisor |
| `PLAN_PROPOSAL` / `REPLAN_PROPOSAL` / `MODEL_PROPOSAL` en `candidates/…/messages.jsonl` | `REVISION_PROPOSAL` (`message_type`, estado, puntos, motivos) |
| `VALIDATION_RESPONSE` / `SUPERVISOR_DECISION` | `REVISION_DECISION` de la validación |
| acción final (`NEW_VERSION_PENDING_REVIEW`, `REJECT_*`, `INTERVENTION_REQUIRED`, …) | `REVISION_DECISION`. `accepted` solo vale `true` si hay versión nueva. `authorization_required: true` |
| v1 y vN | `PLAN_VERSION`, con tareas, puntos, hashes y `superseded_by` leídos del registro persistente |
| cierre | `OUTCOME`: resultado, `completed_tasks_preserved`, `previous_approvals` y `commands_sent: 0` |

**Causalidad:** el campo `caused_by` enlaza cada registro con el que lo provocó. El test comprueba que la causa siempre
precede al efecto.

## 5. Identidades, versiones y hashes

- **`mission_id`:** cambia con cada versión (`SUP-…`), porque la versión nueva es otra misión del Supervisor.
- **`execution_id`:** se conserva a lo largo de la versión nueva.
- **`plan_version`:** v1, v2…, en `session/versions/v000N/`.
- **`lineage.json`:** cada versión nueva incluye:
  - `previous_manifest_sha256`;
  - `completed_tasks`, que no se repiten.
- **`manifest_sha256`:** identifica cada versión. El `plan_sha256` de cada vehículo va dentro del manifiesto.

Escenario A:
- v1: `e39cfbdd631a…`;
- v2: `93dfab488a5f…`.

## 6. Autorización y persistencia

- Toda versión nueva queda en `NEW_VERSION_PENDING_REVIEW`, con `execution_authorized: false`. Necesita su propia
  revisión y una aprobación independiente. Las aprobaciones no se heredan.
- La sustitución usa `multi_vehicle.supersede` y se guarda en `session/offline-runs/.superseded-manifests`.
  - `check_approval` rechaza con `MANIFEST_SUPERSEDED` las aprobaciones de v1, tanto `OFFLINE_TEST` como `OPERATIONAL`.
  - El rechazo se mantiene en un proceso nuevo: el test lo comprueba con un subproceso.
- `MissionAdaptation.recover()` sobre una sesión cerrada no repite nada (`results: []`) y deja `state.json` intacto.
- **Limitación del escenario B:** no se crea ninguna versión, así que v1 no queda sustituida y sus aprobaciones
  `OFFLINE_TEST` siguen siendo válidas. El motor devuelve `REJECT_INFEASIBLE`, que exige la intervención de una persona.
  Sustituir v1 sin un sucesor sería una decisión de autorización nueva, y no se ha añadido.

## 7. Procedencia y relojes

- **Evidencia de esta rama:** `evaluation/observation_adaptation_20261128/`.
  - `drone_01` ha ejecutado de verdad su tarea con el adaptador determinista: cinemática simulada, **no SITL**. El
    resultado se relee como `REPLAY_RECORDED_SIMULATED`.
  - Lo que nadie observó se declara como `SYNTHETIC`: disponibilidad, batería, enlace y la posición de los vehículos
    que no se movieron.
  - Por eso el evento del motor es `SYNTHETIC`, y el visor lo marca así.
- **Relojes:**
  - Solo se usa UTC de pared: `COORDINATOR_DECISION`, `DECLARED_SCENARIO`, `SUPERVISION_RECORD` y `AGENT_MESSAGE`.
  - Un reloj monotónico nunca se convierte. En WSL2 el reloj del adaptador diverge un 4–5 % bajo carga
    (`mission-observation-v1.md` §3).
- **Relecturas:** una relectura nunca se convierte en `LIVE`. Si se relabela un registro sin recalcular el hash, el
  validador lo rechaza. Si se relabela recalculando el hash, el puente rechaza la mezcla con registros no vivos.

## 8. Qué falta para adaptar con observaciones vivas de ArduPilot SITL

1. **Un observador acreditado que emita `task-snapshot/1` con `LIVE_MAVLINK`.** Hoy `observation_adapter.live_vehicle`
   solo emite modo, armado y landed. Faltan:
   - `task_state`;
   - `at_declared_start`;
   - `waypoint_error_m`;
   - `completion_result`, leído por el lector de evidencia de confianza.
2. **La ruta `REAL` del motor.** Hoy responde `INTERVENTION_REQUIRED` (`LIVE_OBSERVER_NOT_ACCREDITED_IN_OFFLINE_MODULE`).
   Hay que acreditar el observador y añadir un único cambio explícito en el motor.
3. **El vínculo con el `runs_root` operativo.** La sustitución de esta rama vive en `session/offline-runs`. Con SITL
   tendría que registrarse en el directorio de ejecuciones que consulta el ejecutor real.
4. **Una aprobación `OPERATIONAL` nueva para cada versión**, firmada por la persona responsable. Este código no las
   genera.
5. **Un traspaso seguro con vehículos en movimiento.** No está habilitado. Hoy solo se adaptan tareas pendientes de
   vehículos en tierra y desarmados.
6. **Una ejecución SITL con un fallo inyectado:** ArduPilot y MAVLink vivos, sin Gazebo (en NO-GO), con los relojes de
   pared del `tlog`.
