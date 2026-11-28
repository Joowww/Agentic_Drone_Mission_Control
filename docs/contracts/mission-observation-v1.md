# Contrato `tfg.mission-observation/1`: observación, correlación y versiones de plan durante la ejecución

**Estado:** implementado en `feature/mission-observation-feedback`, desde `0ba44ba5e`. Código:
- `multiagent/supervisor/mission_observation.py`: contrato y validador;
- `observation_adapter.py`: adaptador de solo lectura;
- `observation_scenarios.py`: escenarios;
- `mission_story.observation_story`: el visor.

**Qué hace y qué no:** describe hechos y decisiones registrados. No decide, no autoriza y no envía comandos
(`commands_sent: 0`, `execution_authorized: false`). No sustituye a `tfg.agent-message/1` ni a `run.json`: los lee.

## 1. Registro

| Campo | Significado |
|---|---|
| `schema` | `tfg.mission-observation/1` |
| `event_id` | SHA-256 canónico del resto de campos. Detecta modificaciones, pero no es una firma |
| `sequence` | orden estricto dentro de un `timeline.jsonl` |
| `kind` | `MISSION_STATE`, `VEHICLE_STATE`, `VEHICLE_AVAILABILITY`, `EXECUTION_PROBLEM`, `DELIVERY`, `REVISION_PROPOSAL`, `REVISION_DECISION`, `PLAN_VERSION`, `OUTCOME` |
| `provenance` / `data_domain` | `LIVE_MAVLINK`→`SITL_LIVE`, `REPLAY_RECORDED_SITL`→`SITL_RECORDED`, `REPLAY_RECORDED_SIMULATED`→`OFFLINE_REAL_CODE`, `OFFLINE_REAL_CODE`, `SYNTHETIC`→`SYNTHETIC_FIXTURE` (mismos dominios que `tfg.obs.event/1`) |
| `clock` | un solo dominio. `HOST_UTC` lleva `utc` con zona horaria; `HOST_MONOTONIC` lleva `t_s` y nunca `utc`. `source`: `TLOG_RECEIPT`, `COORDINATOR_DECISION`, `AGENT_MESSAGE`, `APPROVAL_RECORD`, `SUPERVISION_RECORD`, `HOST_CLOCK_AT_READ`, `DECLARED_SCENARIO` o `ADAPTER_MONOTONIC` |
| `mission_id`, `execution_id`, `vehicle_id`, `task_id` | identidades; no se derivan unas de otras |
| `plan_version`, `manifest_sha256`, `plan_sha256` | versión del plan a la que se refiere el hecho |
| `recipient` | agente que recibe una entrega (`DELIVERY`) |
| `caused_by` | `event_id` del registro que lo provocó |
| `authorization_required` | `true` en toda versión o revisión nueva: las aprobaciones no se heredan |
| `payload` | el hecho o la decisión registrados |
| `source` | ruta y SHA-256 del archivo del que procede |

El validador rechaza:
- un tipo o una procedencia desconocidos;
- relojes mezclados, o UTC sin zona horaria;
- un registro `LIVE_MAVLINK` sin reloj de pared;
- cualquier registro con autoridad (comandos o autorización);
- un `SYNTHETIC` que afirme `completion_confirmed`;
- un `PLAN_VERSION` sin versión o sin manifiesto;
- un `event_id` alterado.

`write_timeline` escribe una sola vez, exige un orden estricto y deja `timeline-summary.json` con el hash.

## 2. Procedencias: cuándo se usa cada una

- **`LIVE_MAVLINK`:** lectura ahora de un vehículo del adaptador acreditado (`observation_adapter.live_vehicle`). Solo lee atributos; el visor la marca como REAL_SITL.
- **`REPLAY_RECORDED_SITL`:** relectura de la evidencia REAL_SITL sellada (`recorded_run` con `tlog`).
- **`REPLAY_RECORDED_SIMULATED`:** relectura de una ejecución del adaptador determinista. **No es SITL.**
- **`OFFLINE_REAL_CODE`:** salida actual del código real de planificación, sin vehículos.
- **`SYNTHETIC`:** eventos declarados por un escenario. Nunca son telemetría ni confirman una finalización.

## 3. Correlación temporal (WSL2)

**Hallazgo:**
- El adaptador escribe cada evento de `events.jsonl` con `time.monotonic()`; pymavlink escribe en el `tlog` la hora de pared (`time.time()`) al recibir cada mensaje, en el mismo hilo y en el mismo instante.
- En reposo, los dos relojes coinciden (ratio 1,00000 en 20 s).
- Bajo carga en WSL2 (`hyperv_clocksource_tsc_page`), divergen. En `EXE-240672bc97e8`, emparejando la misma transición de modo en ambos registros, el adaptador avanza más rápido:

| Vehículo | Ratio | Divergencia |
|---|---|---|
| `drone_01` | 1,043 | 3,65 s |
| `drone_02` | 1,041 | 3,65 s |
| `rover_01` | 1,047 | 6,07 s |

La prueba aislada de Gazebo midió también 1,039 en el host, sin el adaptador de por medio.

**Regla:** la posición en UTC solo procede de fuentes de reloj de pared: recepción del `tlog`, decisiones del
coordinador, mensajes de agentes, registros de aprobación o la lectura viva del reloj del host. El `t` del adaptador
se conserva como `HOST_MONOTONIC` y nunca se convierte.

**Comprobado** en `tests/test_mission_observation.py`:
- anclar el reloj del adaptador una sola vez coloca el desarme del rover **después** del `RESULT` del coordinador, lo que es imposible;
- con la regla, el orden causal se conserva en los tres vehículos.

`observation_adapter.clock_report` lo calcula para cualquier ejecución registrada. Los registros históricos no se corrigen.

## 4. Adaptador (solo lectura)

| Función | Entrada | Salida |
|---|---|---|
| `recorded_run(run_dir, telemetry=…)` | `run.json` (+ `tlog`) | `MISSION_STATE`/`EXECUTION_PROBLEM` (decisiones) y `VEHICLE_STATE` (modo, armado, landed) |
| `live_vehicle(vid, binding, vehicle, …)` | vehículo vivo del adaptador MAVLink | `VEHICLE_STATE`; si el enlace está obsoleto o el SYSID no coincide, también `VEHICLE_AVAILABILITY` |
| `plan_versions([(manifest, utc), …], runs_root=…)` | manifiestos sucesivos + registro de supersession | `PLAN_VERSION` v1…vn, con la sustitución y `previous_approvals_valid: false` |
| `deliver(supervisor, obs, task_id=…)` | `EXECUTION_PROBLEM`/`VEHICLE_AVAILABILITY` | lo entrega por `Supervisor.review_agent_result` y registra la respuesta del especialista como `DELIVERY` |
| `clock_report(telemetry, run)` | `tlog` + `events.jsonl` | divergencia de relojes por vehículo |

Correspondencia de procedencias en `deliver`:
- `REPLAY_RECORDED_SITL` → `RECORDED_SITL`;
- `REPLAY_RECORDED_SIMULATED` → `SIMULATED_ADAPTER`;
- `SYNTHETIC` → `DECLARED`;
- `LIVE_MAVLINK` → **rechazado** hoy (§5).

## 5. Punto de integración para la replanificación dinámica

La lógica de replanificación pertenece al Supervisor y a sus especialistas; este incremento no la implementa. Para
conectarla sin cambiar formatos:

1. **Entrada:** `EXECUTION_PROBLEM` y `VEHICLE_AVAILABILITY` (`tfg.mission-observation/1`). Ya llegan al especialista por `review_agent_result` y su respuesta queda como `DELIVERY`.
2. **Salida esperada**, que emite la lógica nueva con `mission_observation.make`:
   - `REVISION_PROPOSAL`: `proposed_by`, `affected`, `reason`, `change`, `decision_kind`, con `caused_by` apuntando a la observación;
   - `REVISION_DECISION`: `accepted`, `status`, `validators`, con `caused_by` apuntando a la propuesta y `authorization_required: true`;
   - `PLAN_VERSION`: generado con `plan_versions` sobre el manifiesto nuevo, más `multi_vehicle.supersede(…)` del anterior;
   - `OUTCOME`.
3. **Directo:** para aceptar `LIVE_MAVLINK` en `deliver`, `review_agent_result` debe admitir un `source_data_kind` vivo. Es una decisión del Supervisor: se deja como un único cambio explícito, no como un alias.
4. **Visor:** cualquier carpeta con `timeline.jsonl` y `timeline-summary.json`, listada en `TFG_OBSERVATION_TIMELINES` (separadas por `:`), aparece en el grupo «Observación y replanificación» sin tocar el visor.

El escenario `synthetic-availability` termina exactamente en ese punto: `OUTCOME` con `AWAITING_REPLANNING_LOGIC`.

## 6. Escenarios offline (`python -m multiagent.supervisor.observation_scenarios --out DIR`)

| Escenario | Fuentes | Contenido |
|---|---|---|
| `replay-real-sitl` | `first_agent_sitl_flight_20261128` (REAL_SITL sellado) | 40 registros: decisiones, modos, armado y landed desde el `tlog`; v1; sin revisión; `OUTCOME` `COMPLETED` respaldado por `sitl_verify` 22/22; informe de reloj |
| `replay-execution-fault` | `agents_sitl_integration_20261128/SIMULATED_ADAPTERS-execution-fault` | 22 registros: fallo de `drone_02` → rover no liberado → respuestas registradas de los especialistas → propuesta del Supervisor → decisión aceptada → v2 → v1 sustituida → reintento rechazado (`MANIFEST_SUPERSEDED`) → `REPLANNED_PENDING_NEW_AUTHORIZATION` |
| `synthetic-availability` | Supervisor real ejecutado ahora, offline | pérdida declarada de `drone_02` → entrega real → `BLOCK_DEPENDENTS` → punto de integración |

Evidencia generada: `evaluation/mission_observation_20261128/`, sellada. Capturas: `evaluation/mission_observation_visual_20261128/captures/`.
