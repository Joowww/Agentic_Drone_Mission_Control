# Integración: Supervisor + DroneAgent ×2 + RoverAgent → ejecutor multivehículo SITL (28/11/2026)

Rama `integration/agents-multivehicle-sitl` (worktree `Agentic_Drone_Mission_Control_agents_sitl`). Parte del ejecutor
`integration/multivehicle-staging-candidate` (`835702e64`, política pasiva en `False`). Integra
`feature/agent-executor-preparation` (`c4c1332be`), que contiene `feature/hierarchical-agent-replanning`
(`86b8cb6ae`), mediante merges normales que conservan los 19 commits originales. También incorpora el commit
`4c49f0f6c` de `integration/agent-contracts-offline`. Las ramas originales no se han modificado. No se ha hecho push ni
merge a `main` ni a staging.

## Flujo

```mermaid
flowchart LR
  U[Petición] --> S[SupervisorAgent]
  S -->|TASK_DELEGATED| D1[DroneAgent drone_01]
  S -->|TASK_DELEGATED| D2[DroneAgent drone_02]
  S -->|TASK_DELEGATED| R[RoverAgent rover_01]
  D1 & D2 & R -->|PLAN_PROPOSAL / REPLAN_PROPOSAL| S
  S --> V[Revalidación offline + plan_dispatch SITL_NATIVE]
  V --> A{Aprobación por vehículo<br/>modo según backend}
  A --> C[Coordinador multi_vehicle]
  C --> X[Adaptador: determinista · REAL_SITL MAVLink]
  X --> O[Resultados + telemetría]
  O -->|EXECUTION_RESULT| S
  S -->|review_agent_result| D1 & D2 & R
  S -->|fallo| P[Replanificación → supersession persistente]
```

Los agentes no envían MAVLink: solo el coordinador, a través del `Router` ligado al SYSID de cada vehículo, y del
adaptador acreditado.

## Una CLI, cuatro modos

```bash
.venv/bin/python -m multiagent.supervisor.agents_sitl --out <dir nuevo> --mode <MODO> [--scenario nominal|route-fault|execution-fault]
```

| Modo | Qué ocurre | Estado final esperado (`nominal`) |
|---|---|---|
| `OFFLINE_VALIDATION` | planificación, revalidación y contrato del ejecutor; sin aprobación ni coordinador | `VALIDATED_NOT_AUTHORIZED` |
| `SIMULATED_ADAPTERS` | aprobaciones `TEST_FIXTURE` y coordinador real sobre el adaptador determinista (cinemático, no SITL); resultados a cada especialista | `COMPLETED_SIMULATED_ADAPTERS` |
| `REPLAY` | ejecución REAL_SITL registrada `EXE-d068372b60b9`, ligada por hash de plan (byte a byte idéntico), reverificada con `sitl_verify` (29/29) y entregada como `RECORDED_SITL` | `REPLAYED_RECORDED_REAL_SITL` (`new_execution: false`) |
| `REAL_SITL` | copia de trabajo, comandos exactos de aprobación de operador y requisitos de admisión; no arranca nada | `NOT_ADMITTED_NO_LIVE_OBSERVATIONS` |

Escenarios:

| Escenario | Qué ocurre | Estado final |
|---|---|---|
| `route-fault` | se aprueba la misión inicial; llega un cambio declarado del orden terrestre; el RoverAgent detecta un tramo de 7,07 m (> 6 m) y propone `MIN_MAX_LEG`; el Supervisor emite `REVISION_REQUEST`; la misión nueva sustituye a la anterior | ejecutar la misión antigua con sus aprobaciones da `MANIFEST_SUPERSEDED`, y esas aprobaciones no valen para la nueva (`MANIFEST_SHA256_MISMATCH`) |
| `execution-fault` (solo `SIMULATED_ADAPTERS`) | falla `drone_02` en el paso 2 y el rover queda en `BLOCKED_DEPENDENCY`; el especialista recomienda `BLOCK_DEPENDENTS`; el Supervisor replanifica sin `drone_02` (sectores sobre `drone_01`, rover tras él) y la misión anterior queda sustituida | `REPLANNED_PENDING_NEW_AUTHORIZATION` |

Cada ejecución escribe `integrated-result.json`, con todas las etapas y el `sha256` de cada archivo generado.

Un `COMPLETED` del adaptador llega al especialista como observación, y este responde `REQUIRE_COMPLETION_EVIDENCE`.
La finalización solo la decide el contrato de evidencias del coordinador (`completion.assess_copter_execution` con
REAL_SITL) y `sitl_verify`.

## Las tres incompatibilidades resueltas

1. **Autorización según el backend.**
   - El modo lo fija el backend acreditado, no el registro: `multi_vehicle.check_approval` usa `APPROVAL_MODE_BY_BACKEND`, con `SIMULATED_ADAPTER → OFFLINE_TEST` y `REAL_SITL → OPERATIONAL`.
   - Con REAL_SITL se rechazan los `TEST_FIXTURE` (`FIXTURE_APPROVAL_NOT_ACCEPTED_IN_OPERATIONAL_MODE`) y las aprobaciones heredadas `OFFLINE_FIXTURE_ONLY`.
   - Cualquier otra etiqueta de backend, también `REPLAY` y `OFFLINE_VALIDATION`, no se admite.
   - Reetiquetar una fixture como `OPERATOR_CLI` rompe su digest (`TAMPERED`).
   - `sitl_run.py` ya no crea aprobaciones: lee `approval.OPERATIONAL` de `<misión>/approvals`, ligadas a un `--execution-id` elegido antes de aprobar.
   - La prueba de la rama de preparación que reproducía este hueco ahora prueba que está cerrado.
2. **Revocación persistente.**
   - `multi_vehicle.supersede()` escribe una sola vez `<runs>/.superseded-manifests/<manifest_sha256>.json`.
   - Toda ejecución posterior sobre esa raíz, en cualquier proceso, rechaza las aprobaciones de ese manifiesto.
   - Un registro dañado bloquea en vez de dejar pasar, y la misión antigua no se toca (se comprueba por hash).
   - Los cambios de plan, manifiesto, dependencias o identidad ya invalidaban la aprobación, porque esta va ligada a esos hashes.
3. **Admisión basada en observaciones** (`admission.py`). El adaptador REAL_SITL solo admite un vehículo con una
   observación viva del enlace que cumpla todo esto:
   - **identidad:** SYSID del heartbeat y parámetro, `MAV_TYPE` y autopiloto 3;
   - **procedencia SITL:** identificadores de placa a cero y `SIM_SPEEDUP` presente;
   - **estado:** desarmado, pre-arm, GPS 3D, home y EKF;
   - **failsafe:** `FS_GCS_ENABLE` leído, sin cambiarlo;
   - **vigencia:** heartbeat de menos de 3 s y misma ejecución.

   Las líneas `ADMITTED` reales de `EXE-d068372b60b9` se rechazan (`NOT_A_LIVE_OBSERVATION`, `STALE…`). Sin
   observación, la respuesta es `NO_ADMISSION_OBSERVATION`.

## Reutilización y duplicación eliminada

| Componente | Origen | Estado |
|---|---|---|
| Supervisor, DroneAgent, RoverAgent, `agent_exchange`, replanificación por especialista | hierarchical | sin cambios |
| `executor_preparation` (revalidación) y `executor_preparation_demo` | agent-executor-preparation | sin cambios, salvo el parámetro `session` de `planning_bundle` y el uso del dispatcher real |
| Copias fijadas `executor_contract/plan_dispatch.py` y `tests/contract_fixtures/multivehicle_candidate.py` | agent-executor-preparation | eliminadas: eran idénticas byte a byte al código real. La fijación por hash comprueba ahora el código real en su sitio |
| Coordinador, adaptadores, `sitl_verify` y `sitl_recover` | candidata | ampliados en el punto 1–3 |
| `Supervisor.review_agent_result` | hierarchical | canal de retroalimentación usado sin cambios |

## Pruebas

| Batería | Resultado |
|---|---|
| `test_agents_sitl_integrated` (extremo a extremo, 6 ejecuciones) | 8 pasan |
| `test_agents_executor_safety_contracts` (incluye revocación en un proceso nuevo) | 21 pasan |
| Focalizada (33 archivos: agentes, preparación, contratos, coordinador, adaptadores, verificación, visor, política) | 512 pasan, 4 omitidas (inferencia remota sin credenciales) |

| Regresión proporcional (129 archivos: multiagente, supervisor, agentes, visor, misiones, planes, aprobaciones, Hermes, QGC, política) | **2493 pasan, 34 omitidas, 0 fallos** |

No se ha repetido la batería completa (> 6000 pruebas): los cambios se limitan al coordinador, al adaptador REAL_SITL,
`sitl_run`, la preparación y módulos nuevos, todos cubiertos por la regresión anterior. `PASSIVE_SCOPE_POLICY_ENABLED`
sigue en `False` (`af8d7214…`), y los ocho sellos históricos que no verifican siguen sin cambios.

Evidencia de la demo: `evaluation/agents_sitl_integration_20261128/` (seis ejecuciones, `SHA256SUMS`).

## Siguiente SITL (preparado, NO ejecutado)

```bash
.venv/bin/python -m multiagent.supervisor.agents_sitl --out /tmp/agents-sitl-real-1 --mode REAL_SITL
```

Esa orden imprime la misión, el `execution_id`, los 3 comandos `approve --mode OPERATIONAL` y el comando
`EXECUTION_ID=… tools/multivehicle_sitl/demo.sh <copia> <operador>`. `demo.sh` no arranca nada sin las tres
aprobaciones.

- **Identidades:** `drone_01` (SYSID 1, `tcp:5760`), `drone_02` (2, `5770`), `rover_01` (3, `5780`).
- **Planes:** los de la misión `sitl_joint_native_v1`. Son idénticos por hash a los volados en `EXE-d068372b60b9`: `44210be1…`, `5c605392…` y `89415a0e…`.
- **Restricciones:**
  - el contenedor SITL sin red (`--network none`);
  - el coordinador en su espacio de red;
  - consignas de velocidad al 90 % del límite;
  - rover a 0,5 m/s, con tramos de 6 m como máximo, y solo después de los dos drones.
- **Riesgos:** la admisión puede agotar el tiempo de espera si SITL tarda en tener GPS o EKF.
- **Criterios de éxito:** `global` `COMPLETED` con REAL_SITL, los copter en `CONFIRMED_OBSERVATIONS`, `sitl_verify` verificado y `speed_compliance` `WITHIN_LIMIT`.
- **Recuperación:**
  - `sitl_recover` si muere el supervisor;
  - los failsafes de ArduPilot no se modifican;
  - `docker stop tfg-multivehicle-sitl`.

## Inferencia LLM (siguiente incremento)

- **Interfaz existente:** `providers.model_intent(client, text)` → `Supervisor.plan(text, model_intent=…, intent_provenance=…)`. El modelo solo propone la intención, y `scenario.reconcile` la valida de forma determinista.
- **Toma de decisiones:**
  - los agentes deciden de forma determinista (validadores) o heurística (sectores, orden `MIN_MAX_LEG`);
  - las validaciones y la aprobación son independientes del modelo.
- **Disponibilidad:**
  - EETAC: sin `EETAC_API_KEY` en este entorno;
  - Ollama local en `:11434` (`qwen3-4b-instruct-64k`): disponible, pero no conectado a este flujo.
- **Pendiente:** añadir `--intent-provider` a `agents_sitl` y registrar la procedencia de la inferencia en el informe. Ninguna salida actual se presenta como inferencia LLM.

## Limitaciones

- **La preparación offline exige la flota 2+1.** La misión replanificada sin `drone_02` se valida con el dispatcher del ejecutor y queda pendiente de una nueva autorización. No pasa por esa preparación.
- **En `route-fault`, la ruta reparada tiene los mismos bytes que la nominal (N1, N2, N3).** Cambian el manifiesto y la misión, no los `.plan`.
- **Las declaraciones de aprobación no están autenticadas** (`docs/passive-policy-trust-boundary-review-2026-11-28.md`).
- **La replanificación tras un fallo** se hace marcando la disponibilidad del vehículo (`availability_overrides`), no con un modelo.
