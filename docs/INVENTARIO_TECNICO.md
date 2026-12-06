# Inventario técnico del repositorio
> **Nota (2.0):** las rutas de esta tabla son las anteriores a la reorganización en `src/mission_control/`. La correspondencia está en `src/mission_control/resources/relocations.json`.

**Alcance.** El inventario cubre todo el código fuente propio: 475 módulos Python. Tiene dos partes:
1. una descripción razonada por áreas y de los componentes principales;
2. un apéndice exhaustivo, módulo por módulo, generado con `python -m tools.repo_inventory --markdown`, que analiza el
   código con `ast` sin importarlo ni ejecutarlo.

Para regenerarlo tras un cambio, se sustituye el apéndice por la salida del comando.

**Exclusiones justificadas:**

| Excluido | Motivo |
|---|---|
| `.venv/`, `__pycache__/`, `.pytest_cache/` | entorno y cachés |
| `evaluation/`, `simulation/ros2_gazebo/results/`, `multiagent/benchmark/results/`, `experiments/agent_sandbox/results/` | evidencias selladas: contienen 87 scripts congelados con su evidencia y no forman parte del código en uso |
| `tests/` (364 ficheros) | se describen por áreas en el §5 |
| `docs/*.md` | se describen en el `README` y en `docs/INDEX.md` |

**Estados del apéndice.** Son reglas explícitas de `tools/repo_inventory.py`, no juicios manuales:

| Estado | Regla |
|---|---|
| `FUNCIONAL (probado)` | lo importa algún test y lo usa otro módulo o tiene CLI |
| `FUNCIONAL (probado, sin consumidor interno)` | tiene tests, pero ningún otro módulo lo importa |
| `FUNCIONAL (sin test directo)` | se usa o tiene CLI, pero ningún test lo importa directamente; puede estar cubierto indirectamente |
| `EXPERIMENTAL` | está en `experiments/` |
| `EXPERIMENTAL (Gazebo NO-GO)` | ruta de Gazebo |
| `PARCIAL (simulador ROS 2)` | simulador ROS 2 |
| `HISTÓRICO/OBSOLETO` | su documentación declara que está sustituido |
| `PAQUETE` | `__init__.py` vacío |
| `SIN USO DETECTADO` | ni importado ni probado ni con CLI; candidato a revisión |

## 1. Áreas del repositorio

| Ruta | Responsabilidad | Estado |
|---|---|---|
| `multiagent/supervisor/` | núcleo actual: Supervisor y agentes, inferencia, validación, planes, autorización, retención, coordinador multivehículo, adaptador MAVLink, SITL, observación, adaptación, visor de historias, SafeFlight | funcional |
| `multiagent/` (resto) | prototipo multiagente anterior: orquestador, demo con tarjetas y cámara sintética, benchmark de modelos, adaptadores de modelos (`models.py`), trazas (`tracing.py`), traspaso al rover | funcional; parte histórica del 07–08/11 |
| `operator_console/` | revisión y firma de autorizaciones de operador; fuera del paquete de los agentes | funcional; firmante experimental |
| `inputs/` | importación y exportación de QGroundControl (`.plan`) y JSON de misión | funcional |
| `models/`, `planning/`, `graph/`, `agents/`, `editing/`, `replanning/`, `sessions/`, `safety/`, `reporting/` | línea inicial: modelo `MissionDefinition`, planificador LangGraph de una misión, edición conversacional, informes, menú `main.py` | funcional; base del proyecto |
| `tools/` | escenario agrícola y paquetes `.plan`, servidor MCP de Hermes, ciclo de vida protegido del simulador ROS 2 y Gazebo, subsistema rover (ROS 2/XRCE), arnés SafeFlight y SITL, scripts SITL multivehículo, inventario | funcional, con partes históricas del rover |
| `observability/` | captura de sesiones de Hermes, contrato `tfg.obs.event/1`, OpenTelemetry, Opik (dry-run), PlotJuggler, métricas de trayectoria | funcional offline; exportaciones opcionales |
| `webapp/` | visor web de solo lectura (`server.py`, `data.py`, `static/`) | funcional |
| `experiments/` | evaluaciones reproducibles (estrategias, arquitectura, ejecutor, adaptación, sandbox de agentes, retención, autorización) | experimental |
| `simulation/ros2_gazebo/` | contenedor y lanzadores ROS 2 Humble con Gazebo Harmonic, y resultados sellados | parcial; Gazebo NO-GO |
| `deploy/` | Compose e imágenes (`app`, `planner` de Hermes, `qgc`), entrega para estudiantes | funcional para la entrega parcial |
| `schemas/`, `missions/` | esquemas JSON y misiones de ejemplo | datos |
| `evaluation/` | evidencias selladas (`SHA256SUMS`), una carpeta por experimento | histórico, inmutable |

## 2. Componentes principales del flujo actual

| Ruta | Responsabilidad | Entradas → salidas | Interfaces públicas | La llama | Llama a | Ejecución | Estado |
|---|---|---|---|---|---|---|---|
| `multiagent/supervisor/__main__.py` | CLI del Supervisor: `plan`, `approve`, `execute`, `ingest`, `run-sim` | texto y escenario → directorio de misión | CLI | operador | `graph.Supervisor`, `approval`, `multi_vehicle` | `python -m multiagent.supervisor plan …` | funcional |
| `multiagent/supervisor/graph.py` | Supervisor LangGraph: intención, sectores, delegación, dependencias, `.plan`, validación, manifiesto | texto, escenario y proveedor opcional → misión `PLANNED`, `NEEDS_CLARIFICATION` o `INFEASIBLE` | `Supervisor.plan()`, `review_agent_result()` | CLI, MCP, `agents_sitl`, `mission_adaptation`, experimentos | `agents`, `validation`, `plans`, `registry`, `planning_inference`, `agent_exchange` | vía CLI | funcional |
| `multiagent/supervisor/agents.py` | `DroneAgent`, `RoverAgent` y descomposición en sectores | sector o ruta y límites → propuesta y `.plan` | `propose`, `check_dependencies` | `graph`, `mission_adaptation` | `plans`, exportadores QGC | — | funcional |
| `multiagent/supervisor/agent_exchange.py` | conversación `tfg.agent-message/1` encadenada | mensajes → `messages.jsonl` | `verify_messages`, `CoordinationConfig` | `graph`, `agents`, visor | — | — | funcional |
| `multiagent/supervisor/planning_inference.py`, `planning_runtime.py` | inferencia estructurada opcional con presupuestos y registro | prompt acotado → respuesta validada o bloqueo | `PlanningInference`, `supervisor_options` | `graph` | `providers` | `TFG_PLANNING_INFERENCE=1` | funcional |
| `multiagent/supervisor/providers.py`, `multiagent/models.py` | proveedores Ollama, EETAC y AIDA (HTTP compatible con OpenAI), credenciales por fichero | petición → respuesta y métricas | `ProviderClient`, `specs`, `OpenAICompatibleChatAdapter` | `planning_inference`, `mcp_server`, Hermes | HTTP | — | funcional |
| `multiagent/supervisor/mcp_server.py` | MCP de solo planificación y consulta para Hermes | herramientas MCP → misión | `supervisor_plan_mission`, `supervisor_get_manifest`… | Hermes | `graph` | `python -m multiagent.supervisor.mcp_server` | funcional |
| `multiagent/supervisor/validation.py`, `plan_dispatch.py` | validación global y despacho por etapas | misión → informe de validación y etapas | `validate_global`, `dispatch_mission` | `graph`, `multi_vehicle` | `plans`, `registry` | — | funcional |
| `inputs/qgc_plan_export.py`, `qgc_rover_plan_export.py` | exportadores `.plan` estrictos con verificador | `MissionDefinition` → bytes `.plan` | `build_plan`, `plan_bytes`, `verify_plan` | `agents`, `tools.scenario_package` | — | — | funcional |
| `multiagent/supervisor/approval.py` | registro de aprobación `plan-approval/1` (modo OFFLINE_TEST; OPERATIONAL histórico) | manifiesto → registro | `record`, `check` | `multi_vehicle` | `plans` | `python -m multiagent.supervisor approve` | funcional; el modo OPERATIONAL ya no autoriza |
| `multiagent/supervisor/operator_auth.py` | verificación Ed25519 de `tfg.operator-authorization/1`, almacén de confianza y estado de habilitación | sobre firmado → errores | `verify`, `check_start`, `deployment_status`, `HoldAuthenticator` | `multi_vehicle.check_approval`, `plan_hold` | `cryptography` | `python -m multiagent.supervisor.operator_auth status` | funcional; habilitación DESHABILITADA |
| `multiagent/supervisor/plan_hold.py` | retención persistente por manifiesto y ejecución | solicitudes y retenciones firmadas → estado | `state`, `request_hold`, `create_hold`, `release_hold` | `multi_vehicle` | `operator_auth` | — | funcional; creación y retirada deshabilitadas |
| `multiagent/supervisor/multi_vehicle.py` | coordinador: admisión, dependencias, una vez por aprobación, sustitución, `check_approval`, `run_mission` | misión, adaptador y aprobaciones → `run.json` | `run_mission`, `check_approval`, `supersede`, `DeterministicSimAdapter` | `sitl_run`, `agents_sitl`, experimentos | `plan_dispatch`, `plan_hold`, `operator_auth`, `completion` | — | funcional (contrato revisado en el commit `EXECUTOR_CONTRACT_COMMIT`; ya sin fijación por bytes) |
| `multiagent/supervisor/sitl_mavlink_adapter.py`, `admission.py`, `sitl_run.py` | adaptador REAL_SITL sobre pymavlink, admisión en vivo y ejecución dentro del contenedor | misión → MAVLink en loopback → `tlog`, eventos y resultado | `MavlinkSitlAdapter`, `admission.check` | `sitl_run` (en el contenedor) | pymavlink | `tools/multivehicle_sitl/*.sh` | funcional; bloqueado por la autorización |
| `multiagent/supervisor/completion.py`, `sitl_verify.py` | contrato de finalización y reverificación desde ficheros | `run.json`, `tlog` e informe → veredicto | `assess_copter_execution`, CLI | `multi_vehicle`, `task_observer` | — | `python -m multiagent.supervisor.sitl_verify` | funcional |
| `multiagent/supervisor/mission_observation.py`, `observation_adapter.py`, `observation_scenarios.py` | contrato de observación, adaptador de solo lectura y escenarios | ejecuciones registradas → línea temporal | `make`, `validate`, `recorded_run`, `plan_versions` | visor, puente | `mission_story` | CLI de escenarios | funcional |
| `multiagent/supervisor/task_observer.py` | observador de tareas acreditado (replay sellado, fixture, vivo) | `tlog` y vehículo → instantánea clasificada | `recorded`, `live`, `fixture`, `observe_and_adapt` | experimentos, tests | `completion`, `admission`, `adaptation_bridge` | CLI de ejemplos | funcional; el vivo no está conectado |
| `multiagent/supervisor/adaptation_bridge.py`, `adaptation_scenarios.py`, `mission_adaptation.py` | puente observación → motor y motor de adaptación con diario SQLite | evento → acción, versión nueva o rechazo | `to_execution_event`, `run_cycle`, `MissionAdaptation` | `task_observer`, escenarios | `graph`, `agents`, `multi_vehicle.supersede` | CLI de escenarios | funcional offline |
| `multiagent/supervisor/plan_continuity.py` | continuidad de V1 (casos A, B y C) y propuesta `plan-hold/0` | evento → evaluación | `assess_v1` | tests, visor | `mission_adaptation.classify` | — | funcional |
| `multiagent/supervisor/agents_sitl.py` | flujo integrado en cuatro modos (OFFLINE_VALIDATION, SIMULATED_ADAPTERS, REPLAY, REAL_SITL) | escenario → informe integrado | CLI | operador | `graph`, `executor_preparation`, `multi_vehicle`, `sitl_verify` | `python -m multiagent.supervisor.agents_sitl` | funcional |
| `multiagent/supervisor/results.py`, `fleet_exchange.py`, `fleet_replay.py`, `safeflight_view.py`, `mission_transfer.py` | resultados SafeFlight, flujo de flota v2, proyección `supervisor-view/2` y transferencia firmada | misión y ejecución → ficheros de intercambio | ver [INTEGRACION_SAFEFLIGHT.md](INTEGRACION_SAFEFLIGHT.md) | operador, visor | — | — | funcional offline |
| `multiagent/supervisor/mission_story.py`, `webapp/` | historias correlacionadas y visor | evidencia → JSON → HTML | `/api/stories`, `story.html` | navegador | lectores del Supervisor | `python -m webapp.server` | funcional |
| `tools/simulation_lifecycle.py` | ciclo de vida protegido del simulador ROS 2 y Gazebo (START/STOP con autorización por paso, `PASSIVE_SCOPE_POLICY_ENABLED = False`) | autorización → transición | CLI | operador, herramientas del rover | Docker | ver `docs/simulation-*.md` | funcional; no debe ejecutarse sin autorización |
| `tools/multivehicle_sitl/*.sh` | contenedor SITL sin red, misión conjunta, observación | misión firmada → ejecución | scripts | operador | `sitl_run`, `sitl_verify` | `demo.sh` | funcional; bloqueado hasta habilitar la autorización |
| `tools/repo_inventory.py` | este inventario | árbol Git → tabla | CLI | documentación | `ast`, `git` | `python -m tools.repo_inventory` | funcional |

## 3. Scripts del repositorio

| Script | Qué hace | Clase |
|---|---|---|
| `tools/multivehicle_sitl/start_sitl.sh` | arranca el contenedor `tfg-multivehicle-sitl` (sin red, 3 autopilotos) | simulación |
| `tools/multivehicle_sitl/run_mission.sh` | ejecuta `sitl_run` dentro del contenedor con las aprobaciones de la copia de trabajo | simulación |
| `tools/multivehicle_sitl/demo.sh` | demo completa; comprueba primero `operator_auth status` y los sobres firmados, y no arranca nada si falta algo | simulación (bloqueada) |
| `tools/multivehicle_sitl/observe.sh`, `freeze_vehicle.sh` | observación pasiva y congelación de un vehículo para ensayos de fallo | simulación |
| `tools/safeflight_sitl/run_demo.sh` | arnés SafeFlight contra ArduCopter SITL | simulación |
| `deploy/app/student_walkthrough.sh`, `deploy/planner/planning_checks.sh` | recorridos con dobles en contenedor | solo lectura (dobles) |
| `documentation/COMMANDS_CHEATSHEET.md`, `DEMO_GUIDE.md` | histórico; **no ejecutar** | — |

## 4. Interfaces versionadas (contratos)

| Contrato | Documento |
|---|---|
| `tfg.agent-message/1` | `docs/contracts/agent-messages-v1.md` |
| `tfg.multiagent.mission-manifest/1`, `plan-approval/1` | `multiagent/supervisor/plans.py`, `approval.py` |
| `tfg.operator-authorization/1`, `tfg.operator-trust/1` | `docs/contracts/operator-authorization-v1.md` |
| `tfg.plan-hold/1` | `docs/contracts/plan-hold-v1.md` |
| `tfg.supervisor-qgc-input/1` | `docs/contracts/supervisor-qgc-input-v1.md` |
| `tfg.safeflight-mission/1`, `tfg.safeflight-exchange/1` | `docs/contracts/safeflight-mission-v1.md` |
| `tfg.link-observation/1`, `tfg.safeflight-observation/1`, `tfg.replay-clock/1` | `docs/contracts/live-observation-v1.md` |
| `tfg.mission-observation/1` | `docs/contracts/mission-observation-v1.md` |
| `tfg.observation-bridge/1` | `docs/contracts/observation-adaptation-interface-v1.md` |
| `tfg.task-observation/1`, `tfg.v1-continuity/1` | `docs/contracts/task-observer-v1.md` |
| `tfg.fleet.exchange/1` y `/2` | `docs/contracts/fleet-exchange-v1.md`, `fleet-exchange-v2.md` |
| `tfg.safeflight-projection/1` | `docs/contracts/safeflight-projection-v1.md` |
| `tfg.obs.event/1` | `docs/observability-obs.md` |

## 5. Pruebas

`tests/` contiene 364 ficheros. Se agrupan así:

| Grupo | Ficheros |
|---|---|
| Supervisor y agentes | `test_supervisor_*`, `test_agent_*`, `test_planning_*`, `test_agent_hierarchy.py` |
| Ejecutor y SITL | `test_supervisor_multi_vehicle.py`, `test_agents_executor_safety_contracts.py`, `test_supervisor_sitl_native_mission.py`, `test_llm_plans_sitl_compat.py`, `test_executor_preparation.py` |
| Observación, adaptación y seguridad | `test_mission_observation.py`, `test_mission_adaptation.py`, `test_observation_adaptation.py`, `test_task_observer.py`, `test_plan_hold.py`, `test_operator_auth.py` |
| Visor | `test_mission_story*.py`, `test_webapp_*` |
| Exportación y escenario | `test_qgroundcontrol_exporter.py`, `test_scenario_package.py`, `test_agri_*` |
| Rover y ciclo de vida | `test_rover_*`, `test_stop_*`, `test_simulation_*`; algunos necesitan artefactos locales ignorados por Git y se saltan en un clon limpio |
| Observabilidad y Hermes | `test_hermes_*`, `test_obs_*`, `test_opik_*` |

## 6. Módulos sin uso detectado

Las filas `SIN USO DETECTADO` que no son paquetes vacíos merecen revisión antes de una publicación:

| Módulo | Situación |
|---|---|
| `graph/mission_graph.py` | grafo de la línea inicial, sin importadores |
| `observability/obs/evidence.py` | utilidad de evidencia no conectada |
| `tools/rover_xrce_trace/*` | herramientas de diagnóstico XRCE del rover, históricas |
| `docs/borradores_memoria/05_calculos/verificar_05.py`, `docs/reviews/…/test_repro_socket_inventory.py` | cálculos y reproducciones de documentos |

Se conservan: ninguno participa en el flujo actual y eliminarlos no forma parte de esta consolidación.

## Apéndice A. Inventario completo por módulo


### `agents/`

| Módulo | Líneas | Responsabilidad (docstring) | Importa | Importado por | Tests | CLI | Estado |
|---|---:|---|---:|---:|---:|---|---|
| `agents/__init__.py` | 1 | — | 0 | 0 | 0 | — | PAQUETE |
| `agents/mission_editor.py` | 217 | — | 4 | 1 | 0 | — | FUNCIONAL (sin test directo) |
| `agents/mission_parser.py` | 291 | — | 0 | 1 | 0 | — | FUNCIONAL (sin test directo) |
| `agents/mission_planner.py` | 236 | — | 2 | 1 | 0 | — | FUNCIONAL (sin test directo) |

### `deploy/`

| Módulo | Líneas | Responsabilidad (docstring) | Importa | Importado por | Tests | CLI | Estado |
|---|---:|---|---:|---:|---:|---|---|
| `deploy/app/entry.py` | 38 | Entry of the offline application image (deploy/app/Dockerfile ENTRYPOINT). | 0 | 0 | 0 | sí | FUNCIONAL (sin test directo) |
| `deploy/planner/doubles/fake_provider.py` | 175 | TEST DOUBLE of an OpenAI-compatible chat-completions provider for the planning profile checks. | 0 | 0 | 0 | sí | FUNCIONAL (sin test directo) |
| `deploy/planner/hermes_home.py` | 227 | Planning profile launcher (deploy/planner): prepares and checks a Hermes home, then runs Hermes. | 1 | 0 | 0 | sí | FUNCIONAL (sin test directo) |
| `deploy/planner/hermes_source.py` | 145 | Frozen, verifiable Hermes source for the planning image: exactly NousResearch/hermes-agent at COMMIT. | 0 | 0 | 0 | sí | FUNCIONAL (sin test directo) |

### `docs/`

| Módulo | Líneas | Responsabilidad (docstring) | Importa | Importado por | Tests | CLI | Estado |
|---|---:|---|---:|---:|---:|---|---|
| `docs/borradores_memoria/05_calculos/verificar_05.py` | 190 | Cálculos auxiliares del borrador 05_fundamentos_matematicos.md. | 8 | 0 | 0 | — | SIN USO DETECTADO |
| `docs/reviews/rover_pid_sockets_2026-11-25/test_repro_socket_inventory.py` | 191 | Independent reproductions for the rover PID/socket review of 2026-11-25. Fake /proc trees only. | 0 | 0 | 0 | — | SIN USO DETECTADO |

### `editing/`

| Módulo | Líneas | Responsabilidad (docstring) | Importa | Importado por | Tests | CLI | Estado |
|---|---:|---|---:|---:|---:|---|---|
| `editing/__init__.py` | 1 | — | 0 | 0 | 0 | — | PAQUETE |
| `editing/deterministic_update_parser.py` | 521 | — | 2 | 1 | 2 | — | FUNCIONAL (probado) |
| `editing/mission_update_guard.py` | 252 | — | 1 | 1 | 1 | — | FUNCIONAL (probado) |
| `editing/mission_update_service.py` | 410 | — | 2 | 2 | 2 | — | FUNCIONAL (probado) |

### `experiments/`

| Módulo | Líneas | Responsabilidad (docstring) | Importa | Importado por | Tests | CLI | Estado |
|---|---:|---|---:|---:|---:|---|---|
| `experiments/agent_architecture/__init__.py` | 2 | Offline architectural ablations with explicit reference labels and no vehicle execution. | 0 | 0 | 0 | — | EXPERIMENTAL |
| `experiments/agent_architecture/evaluate.py` | 221 | Matched offline comparison. Labels are fixed in cases.json, never generated by a validator. | 9 | 0 | 1 | sí | EXPERIMENTAL |
| `experiments/agent_architecture/figures.py` | 48 | Render reviewed figures from preserved measurements; never rerun or relabel an experiment. | 0 | 0 | 0 | sí | EXPERIMENTAL |
| `experiments/agent_architecture/review_decisions.py` | 48 | Posthoc macro-action review using only recorded statuses and supervisor decisions. | 0 | 0 | 0 | sí | EXPERIMENTAL |
| `experiments/agent_executor/__init__.py` | 2 | Offline agent-to-executor demonstrations and read-only presentation checks. | 0 | 0 | 0 | — | EXPERIMENTAL |
| `experiments/agent_executor/capture_viewer.py` | 102 | Capture the real read-only viewer with a supplied headless Chrome binary and a private profile. | 5 | 0 | 0 | sí | EXPERIMENTAL |
| `experiments/agent_sandbox/consolidation/demo.py` | 84 | One offline command: independent reference -> coordination -> evidence lineage -> scientific outputs. | 4 | 1 | 1 | sí | EXPERIMENTAL |
| `experiments/agent_sandbox/consolidation/lineage.py` | 180 | Evidence dossiers with checked references and explicit gaps. Never synthesize historical events. | 0 | 2 | 4 | sí | EXPERIMENTAL |
| `experiments/agent_sandbox/consolidation/reference_eval.py` | 173 | Frozen independent labels vs the confined executor; no shared oracle, builder or dataset generator. | 3 | 2 | 4 | sí | EXPERIMENTAL |
| `experiments/agent_sandbox/consolidation/resolution.py` | 132 | Evaluate the corrected algorithms with frozen labels and explicit scope, preserving all prior evidence. | 4 | 0 | 1 | sí | EXPERIMENTAL |
| `experiments/agent_sandbox/consolidation/runtime_prepare.py` | 125 | Render isolated-VM deployment requirements and smoke entrypoint. Never starts infrastructure. | 2 | 1 | 1 | sí | EXPERIMENTAL |
| `experiments/agent_sandbox/consolidation/science.py` | 147 | Reproduce publication figures and tables from immutable measured evidence; no new flight or model run. | 0 | 2 | 1 | sí | EXPERIMENTAL |
| `experiments/agent_sandbox/gazebo/perf_probe.py` | 74 | Read-only Linux /proc CPU/RSS sampling; offline Gazebo RTF from recorded JSONL stats. | 0 | 0 | 1 | sí | EXPERIMENTAL |
| `experiments/agent_sandbox/gazebo/preflight.py` | 39 | Offline identity/port experiment matrix. No sockets, daemons or launch operations. | 1 | 0 | 1 | sí | EXPERIMENTAL |
| `experiments/agent_sandbox/pilot/__init__.py` | 2 | Experimental, non-operational plan analysis. No production imports or vehicle transport. | 0 | 0 | 0 | — | EXPERIMENTAL |
| `experiments/agent_sandbox/pilot/benchmark.py` | 62 | Repeated measurements; runtime unavailable stays missing, never substituted by mocks. | 4 | 3 | 0 | — | EXPERIMENTAL |
| `experiments/agent_sandbox/pilot/cli.py` | 52 | CLI for the experimental tool. All writes stay beneath this module's results/runs. | 8 | 0 | 0 | sí | EXPERIMENTAL |
| `experiments/agent_sandbox/pilot/confinement.py` | 64 | Linux-only restrictions applied BEFORE reading input; fail closed, no root required. | 0 | 0 | 0 | — | EXPERIMENTAL |
| `experiments/agent_sandbox/pilot/contract.py` | 11 | Immutable byte input and bounded request envelope; no vehicle authorization. | 1 | 13 | 2 | — | EXPERIMENTAL |
| `experiments/agent_sandbox/pilot/decision_trace.py` | 29 | Record actual experimental tool decisions and measured wall latency, never invent LLM steps. | 1 | 3 | 0 | — | EXPERIMENTAL |
| `experiments/agent_sandbox/pilot/demo.py` | 42 | Reproduce local experiments and exports without Docker, vehicles or remote trace submission. | 6 | 0 | 0 | sí | EXPERIMENTAL |
| `experiments/agent_sandbox/pilot/flight_metrics.py` | 163 | Offline authentic/simulated telemetry -> original-rate CSV + web-readable metrics. | 2 | 1 | 1 | sí | EXPERIMENTAL |
| `experiments/agent_sandbox/pilot/integration_demo.py` | 56 | Actual stdio MCP -> main supervisor -> isolated plan worker -> local Opik/evidence, no vehicle transport. | 1 | 0 | 1 | sí | EXPERIMENTAL |
| `experiments/agent_sandbox/pilot/integration_eval.py` | 182 | Reproducible supervisor A/B, adversarial paired validation C, existing-adapter coordination D. | 10 | 1 | 1 | sí | EXPERIMENTAL |
| `experiments/agent_sandbox/pilot/janitor.py` | 27 | Recover only owned, journaled experiment directories whose original owner is gone. | 0 | 3 | 0 | — | EXPERIMENTAL |
| `experiments/agent_sandbox/pilot/local.py` | 115 | Controlled local executor with immutable staging, wait4 metrics and per-job cleanup. | 2 | 13 | 1 | — | EXPERIMENTAL |
| `experiments/agent_sandbox/pilot/mcp_demo.py` | 28 | One narrow MCP tool, no generic shell, file, runtime creation, approval or flight tool. | 3 | 1 | 0 | — | EXPERIMENTAL |
| `experiments/agent_sandbox/pilot/observability.py` | 108 | Local-only recorded decision export. No SDK import, credentials or network access. | 1 | 4 | 0 | — | EXPERIMENTAL |
| `experiments/agent_sandbox/pilot/opensandbox_executor.py` | 122 | Real SDK adapter; disabled until a dedicated deployment has been independently verified. | 1 | 5 | 1 | — | EXPERIMENTAL |
| `experiments/agent_sandbox/pilot/telemetry_csv.py` | 155 | One numeric CSV per vehicle/signal, preserving each observation and clock; no interpolation. | 2 | 3 | 1 | — | EXPERIMENTAL |
| `experiments/agent_sandbox/pilot/validator.py` | 218 | Bounded QGC SimpleItem analysis, stdlib only, shared by both executors. | 0 | 15 | 2 | — | EXPERIMENTAL |
| `experiments/agent_sandbox/pilot/verify_integration.py` | 48 | Verify emitted analysis copies/responses, current event chains and manifest-owned plans offline. | 3 | 0 | 1 | sí | EXPERIMENTAL |
| `experiments/agent_sandbox/pilot/worker.py` | 60 | Trusted worker entrypoint. Probe modes are selected by tests, never request data. | 0 | 0 | 0 | — | EXPERIMENTAL |
| `experiments/agent_sandbox/tests/test_analysis.py` | 80 | — | 3 | 0 | 0 | — | EXPERIMENTAL |
| `experiments/agent_sandbox/tests/test_exports.py` | 92 | — | 5 | 0 | 0 | — | EXPERIMENTAL |
| `experiments/agent_sandbox/tests/test_isolation.py` | 94 | — | 4 | 0 | 0 | — | EXPERIMENTAL |
| `experiments/agent_sandbox/tests/test_mcp_stdio.py` | 28 | — | 1 | 0 | 0 | — | EXPERIMENTAL |
| `experiments/agent_sandbox/tests/test_opensandbox.py` | 73 | — | 3 | 0 | 0 | — | EXPERIMENTAL |
| `experiments/agent_strategy/__init__.py` | 2 | Independent experimental comparison of heuristic, generative and optional selective planning. | 0 | 0 | 1 | — | EXPERIMENTAL |
| `experiments/agent_strategy/analyze.py` | 221 | Read-only historical review and stratified scientific tables; never requests inference. | 3 | 0 | 1 | sí | EXPERIMENTAL |
| `experiments/agent_strategy/evaluate.py` | 325 | Bounded offline strategy experiment; live inference requires an explicit provider. | 8 | 2 | 1 | sí | EXPERIMENTAL |
| `experiments/agent_strategy/fault_controls.py` | 51 | Supplementary preregistered partial-rover fault, separate from quality experiments. | 5 | 0 | 1 | sí | EXPERIMENTAL |
| `experiments/fleet_evaluation/evaluate.py` | 166 | Separate scientific metrics for plan constraints, mission contracts, execution evidence and transports. | 5 | 2 | 1 | sí | EXPERIMENTAL |
| `experiments/fleet_evaluation/replay_study.py` | 116 | Reproducible evidence coverage and replay measurements; no new flight or model call. | 2 | 0 | 0 | sí | EXPERIMENTAL |
| `experiments/generative_planning/__init__.py` | 2 | Matched offline planning evaluation with explicitly identified real and synthetic responses. | 0 | 0 | 0 | — | EXPERIMENTAL |
| `experiments/generative_planning/evaluate.py` | 108 | Matched A/B/C/D planning ablations. Real responses remain separate from synthetic fault controls. | 5 | 1 | 1 | sí | EXPERIMENTAL |
| `experiments/generative_planning/figures.py` | 33 | Publication figures derived exclusively from preserved measurements and summaries. | 2 | 0 | 0 | sí | EXPERIMENTAL |
| `experiments/generative_planning/revocation_demo.py` | 65 | Reuse the baseline supersession ledger for new offline model plans; never authorize a live backend. | 5 | 0 | 1 | sí | EXPERIMENTAL |
| `experiments/mission_adaptation/__init__.py` | 2 | Offline, event-driven mission adaptation experiments. | 0 | 0 | 0 | — | EXPERIMENTAL |
| `experiments/mission_adaptation/analyze.py` | 91 | Read-only, cohort-separated analysis of new adaptation trials and provider controls. | 3 | 0 | 0 | sí | EXPERIMENTAL |
| `experiments/mission_adaptation/demo.py` | 161 | New offline execution events -> existing agents -> validated residual mission versions. | 9 | 2 | 1 | sí | EXPERIMENTAL |
| `experiments/mission_adaptation/provider_followup.py` | 51 | One separated, bounded infrastructure follow-up; original timeout results stay intact. | 6 | 0 | 0 | sí | EXPERIMENTAL |
| `experiments/operator_auth_demo/__init__.py` | 1 | — | 0 | 0 | 0 | — | PAQUETE |
| `experiments/operator_auth_demo/build.py` | 83 | Example of the operator flow with an EPHEMERAL TEST key (generated in memory, never written; discarded on exit): | 5 | 0 | 0 | sí | EXPERIMENTAL |
| `experiments/plan_hold_demo/__init__.py` | 1 | — | 0 | 0 | 0 | — | PAQUETE |
| `experiments/plan_hold_demo/build.py` | 199 | Recorded cases of tfg.plan-hold/1 for the viewer (offline, deterministic adapter, no MAVLink, no SITL): | 5 | 0 | 0 | sí | EXPERIMENTAL |
| `experiments/safeflight_mission_fixtures/__init__.py` | 1 | — | 0 | 0 | 0 | — | PAQUETE |
| `experiments/safeflight_mission_fixtures/build.py` | 120 | Build the tfg.safeflight-mission/1 fixtures for the SafeFlight side (tests/contract_fixtures/safeflight_mission_v1). | 5 | 0 | 0 | sí | EXPERIMENTAL |
| `experiments/safeflight_observation_fixtures/__init__.py` | 1 | — | 0 | 0 | 0 | — | PAQUETE |
| `experiments/safeflight_observation_fixtures/build.py` | 133 | Build the observation-view fixtures for the SafeFlight side (tests/contract_fixtures/safeflight_observation_v1). | 6 | 0 | 1 | sí | EXPERIMENTAL |

### `graph/`

| Módulo | Líneas | Responsabilidad (docstring) | Importa | Importado por | Tests | CLI | Estado |
|---|---:|---|---:|---:|---:|---|---|
| `graph/__init__.py` | 1 | — | 0 | 0 | 0 | — | PAQUETE |
| `graph/agri_scenario_graph.py` | 252 | Bounded scenario flow for agri_demo_001. | 5 | 1 | 1 | — | FUNCIONAL (probado) |
| `graph/mission_graph.py` | 123 | — | 3 | 0 | 0 | — | SIN USO DETECTADO |
| `graph/nodes.py` | 192 | — | 8 | 1 | 0 | — | FUNCIONAL (sin test directo) |
| `graph/routes.py` | 47 | — | 1 | 1 | 0 | — | FUNCIONAL (sin test directo) |
| `graph/state.py` | 43 | — | 0 | 3 | 0 | — | FUNCIONAL (sin test directo) |
| `graph/virtual_preflight_graph.py` | 271 | One rehearsal, no automatic mutation/retry and no dependency from the gate. | 10 | 1 | 11 | — | FUNCIONAL (probado) |
| `graph/virtual_preflight_state.py` | 37 | State shared by the bounded virtual-preflight workflow. | 1 | 1 | 0 | — | FUNCIONAL (sin test directo) |
| `graph/waypoint_mission_graph.py` | 66 | — | 3 | 3 | 1 | — | FUNCIONAL (probado) |
| `graph/waypoint_nodes.py` | 91 | — | 4 | 1 | 0 | — | FUNCIONAL (sin test directo) |
| `graph/waypoint_routes.py` | 30 | — | 1 | 1 | 0 | — | FUNCIONAL (sin test directo) |
| `graph/waypoint_state.py` | 26 | — | 1 | 3 | 0 | — | FUNCIONAL (sin test directo) |

### `inputs/`

| Módulo | Líneas | Responsabilidad (docstring) | Importa | Importado por | Tests | CLI | Estado |
|---|---:|---|---:|---:|---:|---|---|
| `inputs/__init__.py` | 1 | — | 0 | 2 | 1 | — | PAQUETE |
| `inputs/json_loader.py` | 57 | — | 1 | 6 | 11 | — | FUNCIONAL (probado) |
| `inputs/json_saver.py` | 46 | — | 1 | 1 | 1 | — | FUNCIONAL (probado) |
| `inputs/qgc_plan_export.py` | 333 | Strict QGroundControl ``.plan`` export for ONE ArduCopter mission, with an independent verifier. | 3 | 10 | 6 | — | FUNCIONAL (probado) |
| `inputs/qgc_rover_plan_export.py` | 152 | Strict QGroundControl ``.plan`` export for ONE ArduRover ground mission, with an independent verifier. | 0 | 2 | 1 | — | FUNCIONAL (probado) |
| `inputs/qgroundcontrol_adapter.py` | 851 | — | 2 | 8 | 8 | — | FUNCIONAL (probado) |
| `inputs/qgroundcontrol_exporter.py` | 65 | Interactive-session / Hermes entry to the ``.plan`` export: delegates to the strict exporter. | 2 | 3 | 4 | — | FUNCIONAL (probado) |

### Raíz

| Módulo | Líneas | Responsabilidad (docstring) | Importa | Importado por | Tests | CLI | Estado |
|---|---:|---|---:|---:|---:|---|---|
| `main.py` | 691 | — | 8 | 0 | 1 | sí | FUNCIONAL (probado) |

### `models/`

| Módulo | Líneas | Responsabilidad (docstring) | Importa | Importado por | Tests | CLI | Estado |
|---|---:|---|---:|---:|---:|---|---|
| `models/__init__.py` | 1 | — | 0 | 1 | 0 | — | PAQUETE |
| `models/fleet.py` | 76 | Logical fleet description (``fleet.json``): which vehicles a scenario may assign and how each one can be exported. | 0 | 10 | 7 | — | FUNCIONAL (probado) |
| `models/mission_definition.py` | 225 | — | 0 | 40 | 7 | — | FUNCIONAL (probado) |
| `models/mission_plan_draft.py` | 144 | — | 1 | 8 | 7 | — | FUNCIONAL (probado) |
| `models/mission_update.py` | 123 | — | 0 | 5 | 1 | — | FUNCIONAL (probado) |
| `models/qgc_import.py` | 61 | — | 1 | 10 | 5 | — | FUNCIONAL (probado) |
| `models/scenario_template.py` | 76 | Scenario template: the tasks, separated from where they happen. | 1 | 4 | 1 | — | FUNCIONAL (probado) |
| `models/site.py` | 151 | Versioned site description (``site.json``): a DroneLab, a plot or an orchard. | 0 | 16 | 7 | — | FUNCIONAL (probado) |

### `multiagent/`

| Módulo | Líneas | Responsabilidad (docstring) | Importa | Importado por | Tests | CLI | Estado |
|---|---:|---|---:|---:|---:|---|---|
| `multiagent/__init__.py` | 17 | Offline prototype of a three-agent architecture: Mission Orchestrator, Drone/Swarm Agent and Rover Agent. | 0 | 46 | 55 | — | FUNCIONAL (probado) |
| `multiagent/agent_prompts.py` | 132 | Versioned prompts of the specialist agents' tool loops (agent_drone/1, agent_rover/1). Separate from prompts.py, which eval_v3 is frozen against. Written from the tool contracts; no evaluation case is quoted. | 0 | 1 | 1 | — | FUNCIONAL (probado) |
| `multiagent/agent_tools.py` | 289 | Typed planning/validation tools the agents may call. Read-only: no tool writes a file, reserves a vehicle, contacts a simulator or commands anything. Each wraps an EXISTING function (no validator is duplicated): site poi | 5 | 7 | 5 | — | FUNCIONAL (probado) |
| `multiagent/availability.py` | 71 | Vehicle availability across three levels (declared text -> inventory -> operational), deterministic. | 0 | 1 | 1 | — | FUNCIONAL (probado) |
| `multiagent/benchmark/__init__.py` | 2 | Benchmark of interpreters/models over the multi-agent pipeline (cases_v1.json, metrics and runner in run.py). | 0 | 9 | 23 | — | FUNCIONAL (probado) |
| `multiagent/benchmark/agents_pilot.py` | 794 | First real-LLM pilot of the three agent roles (M1 supervisor, M2 drone/swarm agent, M3 rover agent), each against M0 under the same delegation. Registered in pilots/agents_m1_m3_v1.json BEFORE any call. | 19 | 1 | 6 | sí | FUNCIONAL (probado) |
| `multiagent/benchmark/detector_cmp.py` | 201 | Fair comparison of the pure-Python card detector with an OpenCV port of the SAME algorithm (same thresholds, same filters, same images, same metric). SYNTHETIC_TEST scenes only; nothing here is a real photograph. | 4 | 0 | 1 | sí | FUNCIONAL (probado) |
| `multiagent/benchmark/detector_cmp_opencv.py` | 91 | OpenCV port of multiagent.card_detector (same algorithm, same thresholds read from detector_config.json). Runs ONLY in the isolated comparison environment (detector_cmp_requirements.txt); it imports nothing from the proj | 0 | 0 | 0 | sí | FUNCIONAL (sin test directo) |
| `multiagent/benchmark/experiments.py` | 147 | Experiment plan (experiments/plan_v1.json): list, validate and turn a local experiment into a runnable manifest. Nothing here calls a model. | 6 | 0 | 2 | sí | FUNCIONAL (probado) |
| `multiagent/benchmark/failures.py` | 82 | Failure taxonomy of a benchmark row. Descriptive only: it never changes case_pass or any criterion. | 0 | 2 | 1 | — | FUNCIONAL (probado) |
| `multiagent/benchmark/integration_v2_evidence.py` | 191 | Sealed evidence of the Rover Agent <-> rover executor integration (v2 contract), generated into a NEW directory. | 13 | 1 | 1 | sí | FUNCIONAL (probado) |
| `multiagent/benchmark/m4_pilot.py` | 224 | M4 / M4b: one integrated mission with the local qwen3:4b in the three roles (pilots/m4_integrated_v1.json, sealed; pilots/m4b_integrated_v1.json, the new experiment after the M4 false refusal). | 8 | 0 | 2 | sí | FUNCIONAL (probado) |
| `multiagent/benchmark/milestone.py` | 264 | Milestone record of a sealed integrated pilot (M4c-r1): verified, read-only, written apart from the evidence. | 8 | 1 | 2 | sí | FUNCIONAL (probado) |
| `multiagent/benchmark/pilot.py` | 634 | Limited pilot of a REAL local model (qwen3:4b through an already running Ollama) against the rules baseline. | 13 | 2 | 5 | sí | FUNCIONAL (probado) |
| `multiagent/benchmark/rover_adapter_evidence.py` | 219 | Sealed evidence of the ROVER_ADAPTER integration round (07/11/2026, afternoon), in a NEW directory. | 13 | 0 | 1 | sí | FUNCIONAL (probado) |
| `multiagent/benchmark/run.py` | 502 | Run the benchmark: every case through the full orchestrator with one candidate interpreter, N runs each. | 11 | 7 | 16 | sí | FUNCIONAL (probado) |
| `multiagent/benchmark/two_drone_eval.py` | 188 | Offline evaluation of the multi-agent -> Hermes -> two-drone (H2) integration, sealed in a NEW directory. | 11 | 0 | 1 | sí | FUNCIONAL (probado) |
| `multiagent/brief_provenance.py` | 402 | Supervisor prompt interpret_brief/4 and the PROVENANCE contract of a brief (after pilot M4b). | 8 | 3 | 2 | — | FUNCIONAL (probado) |
| `multiagent/camera_observation.py` | 140 | Camera input adapter: Image + CameraInfo + Pose + timestamp -> card detector -> observation -> coordinator event. | 4 | 2 | 1 | — | FUNCIONAL (probado) |
| `multiagent/capabilities.py` | 294 | Capability policy per agent role, enforced at the real invocation point (not in the prompt). | 2 | 4 | 2 | — | FUNCIONAL (probado) |
| `multiagent/card_detector.py` | 224 | Red / yellow card detector by COLOUR THRESHOLDS (no learning, no neural network), standard library only. | 1 | 3 | 1 | — | FUNCIONAL (probado) |
| `multiagent/contracts.py` | 194 | Messages between the three agents. Strict models: an unknown field or a non-finite number is refused. | 0 | 17 | 11 | — | FUNCIONAL (probado) |
| `multiagent/deconfliction.py` | 174 | Deterministic spatio-temporal separation check between individual drone plans (planning time, offline). | 1 | 5 | 1 | — | FUNCIONAL (probado) |
| `multiagent/demo.py` | 324 | Reproducible OFFLINE demo of the three agents (no model, no vehicle, no network, no simulator). | 18 | 0 | 8 | sí | FUNCIONAL (probado) |
| `multiagent/drone_agent.py` | 188 | Drone / Swarm Agent: aerial objectives -> one validated individual mission (and .plan) per drone. | 7 | 3 | 1 | — | FUNCIONAL (probado) |
| `multiagent/drone_execution_bridge.py` | 40 | Drone missions (hermes_mission_adapter) -> an execution REQUEST for the historical H2 two-drone path, prepared by the boundary tools/multiagent_drone_sequence.py in a SEPARATE process (this package never imports executor | 1 | 3 | 1 | — | FUNCIONAL (probado) |
| `multiagent/drone_schedule.py` | 304 | Temporal coordination of the planned drone missions: a state machine driven by an injected clock and by ACCREDITED events, re-checking separation with the same model as the planning deconfliction (multiagent.deconflictio | 2 | 2 | 2 | — | FUNCIONAL (probado) |
| `multiagent/evaluation.py` | 206 | Common contract for comparable results across models, and the task x model compatibility matrix. | 0 | 2 | 2 | — | FUNCIONAL (probado) |
| `multiagent/execution_handoff.py` | 65 | Controlled hand-off from a PENDING_AUTHORIZATION proposal to future vehicle adapters (CubePilot/ArduPilot drone, JetRacer rover). DRY RUN ONLY: every adapter here describes what it would receive and refuses to execute. | 0 | 1 | 1 | — | FUNCIONAL (probado) |
| `multiagent/frames2d.py` | 269 | Planar rigid frames for the ground target: site -> rover map/odom -> rover base_link. Pure geometry with provenance; no vehicle, no default frame, no zero filled in for something unknown. | 0 | 4 | 6 | — | FUNCIONAL (probado) |
| `multiagent/geometry.py` | 192 | From a pixel detection to an observation in the site frame (tfg.multiagent.observation/1), with every frame, unit, transform and hypothesis explicit. multiagent.perception stays the source of truth: this module only BUIL | 2 | 4 | 2 | — | FUNCIONAL (probado) |
| `multiagent/handoff.py` | 79 | Hand-off of an ADMITTED observation (multiagent.observation_contract) to a rover: rover selection, ground-route check, navigation PROPOSAL and an authorization REQUEST. Planning only: nothing here grants authority or mov | 2 | 1 | 1 | — | FUNCIONAL (probado) |
| `multiagent/hermes_mission_adapter.py` | 246 | Multi-agent drone plan -> the project's own mission contract (MissionDefinition, the one Hermes builds, validates, exports and the H2 executor runs). No parallel planner: every mission is REBUILT with the code that produ | 6 | 8 | 4 | — | FUNCIONAL (probado) |
| `multiagent/historical_identifiers.py` | 81 | Current identifiers and optional access to immutable archival compatibility data. | 0 | 3 | 7 | — | FUNCIONAL (probado) |
| `multiagent/human_authorization.py` | 88 | A human authorization is a RECORD bound to one exact plan, never a boolean (tfg.multiagent.human-authorization/1). | 2 | 8 | 5 | — | FUNCIONAL (probado) |
| `multiagent/integrated_mission.py` | 279 | First integrated multi-agent mission, OFFLINE: supervisor -> drone/swarm agent -> observation -> rover agent -> dependencies and validators -> one proposal PENDING AUTHORIZATION. No ROS, Gazebo, hardware or command. | 12 | 13 | 20 | sí | FUNCIONAL (probado) |
| `multiagent/integration_battery.py` | 188 | Offline integration battery: each mission runs the REAL modules end to end and is judged on what they return. | 9 | 4 | 5 | sí | FUNCIONAL (probado) |
| `multiagent/integration_smoke.py` | 131 | Smoke tests for the unified TFG: run after any merge or rebase to check that nothing of Hermes, the .plan inputs, the graph, the agents, perception, coordination, Opik (offline), the simulator mapping, the rover bridge,  | 0 | 0 | 0 | sí | FUNCIONAL (sin test directo) |
| `multiagent/interpreters.py` | 210 | Natural language -> MissionBrief. Two interchangeable interpreters with the same output contract. | 1 | 13 | 5 | — | FUNCIONAL (probado) |
| `multiagent/isolation.py` | 99 | Isolation backends for capability-gated tools that read untrusted input (e.g. ``import_plan``). | 0 | 0 | 1 | — | FUNCIONAL (probado, sin consumidor interno) |
| `multiagent/isolation_worker.py` | 89 | Fixed worker executed INSIDE the namespace sandbox with /usr/bin/python3 -I -S (stdlib only, no TFG import). | 0 | 0 | 0 | sí | FUNCIONAL (sin test directo) |
| `multiagent/llm_agents.py` | 670 | LLM mode of the three agents: per-role model configuration, a bounded tool loop and deterministic gates. | 15 | 7 | 4 | — | FUNCIONAL (probado) |
| `multiagent/mcp_planning_server.py` | 159 | Planning-only MCP facade over the agents' tools, for a FUTURE Hermes integration (not wired into any Hermes home; tools/hermes_mcp_server.py is not modified). Same functions as multiagent.agent_tools, same ToolRunner che | 9 | 1 | 3 | sí | FUNCIONAL (probado) |
| `multiagent/mission_coordinator.py` | 426 | Offline event-driven coordinator of an integrated proposal: the mission's global state and the ground task that waits for an observation, with explicit transitions, blocking on lost/stale information, and no execution. | 3 | 3 | 4 | — | FUNCIONAL (probado) |
| `multiagent/mission_inputs.py` | 195 | Mission inputs -> ONE common contract (brief /2 + provenance) that the supervisor, the Drone and Rover Agents, the validators, the QGC generator and the executor bridge already use. Existing project code is reused, not r | 5 | 5 | 3 | — | FUNCIONAL (probado) |
| `multiagent/model_allocator.py` | 42 | Interface for a MODEL-generated allocation, always scored against the deterministic reference. | 1 | 0 | 1 | — | FUNCIONAL (probado, sin consumidor interno) |
| `multiagent/model_interpretation.py` | 86 | Model interpreter v2: same prompt and brief contract as interpreters.ModelInterpreter (interpret_brief/1), with explicit failure classes. Lives in its own module because interpreters.py is the file eval_v2 is frozen agai | 5 | 6 | 2 | — | FUNCIONAL (probado) |
| `multiagent/models.py` | 305 | Adapters for the models to compare. OFFLINE BY DEFAULT: no adapter opens a connection unless it was built with ``enabled=True`` and the caller passes the network check of ``require_enabled``; tests inject a transport. | 0 | 12 | 17 | — | FUNCIONAL (probado) |
| `multiagent/observation_contract.py` | 245 | Observation contract ``tfg.observation/2``: what a drone camera (Gazebo today, a physical camera later) must deliver before the supervisor may act on a red/yellow card, and the admission that refuses everything else. | 1 | 1 | 1 | — | FUNCIONAL (probado) |
| `multiagent/offline_execution.py` | 194 | Execution fixture for existing validated proposals; no controller, network or process access. | 8 | 1 | 1 | — | FUNCIONAL (probado) |
| `multiagent/opik_bridge.py` | 603 | Bridge between sealed multi-agent results and Opik Cloud (workspace joowww, project tfg-multiagent-benchmarks). | 4 | 8 | 4 | sí | FUNCIONAL (probado) |
| `multiagent/opik_contract.py` | 231 | Opik REST/dashboard contract facts, PINNED to the public sources read on 04/11/2026, and offline validators. | 0 | 5 | 1 | — | FUNCIONAL (probado) |
| `multiagent/opik_dashboard.py` | 371 | Dashboard "TFG — Multiagent & LLM Evaluation": widget specification and Opik dashboard configs (offline). | 3 | 1 | 1 | — | FUNCIONAL (probado) |
| `multiagent/opik_datasets.py` | 142 | Opik DATASETS and EXPERIMENTS for the benchmark: structure and dry-run payloads only. Nothing is uploaded here. | 7 | 2 | 2 | — | FUNCIONAL (probado) |
| `multiagent/opik_metrics.py` | 249 | Metric dictionary of the TFG and the conversion of OBSERVED evidence into Opik feedback scores. | 0 | 3 | 1 | — | FUNCIONAL (probado) |
| `multiagent/opik_op1.py` | 374 | OP-1: the ONE authorized historical import of the 10 pending qwen3:4b pilot traces (E07 excluded). | 5 | 0 | 1 | sí | FUNCIONAL (probado) |
| `multiagent/opik_phase2.py` | 442 | Opik phase 2: every remote operation PREPARED as an exact, validated, sealed dry run. Nothing is sent. | 11 | 1 | 1 | sí | FUNCIONAL (probado) |
| `multiagent/opik_pilots.py` | 115 | DRY-RUN Opik plans for the sealed integrated pilots M4 and M4b (one trace per pilot, one LLM span per real call). Nothing here sends, reads a credential or creates a client: there is no send path in this module. Publishi | 4 | 0 | 1 | sí | FUNCIONAL (probado) |
| `multiagent/orchestrator.py` | 462 | Mission Orchestrator Agent (LangGraph): request -> brief -> tasks -> specialised agents -> global proposal. | 16 | 10 | 11 | — | FUNCIONAL (probado) |
| `multiagent/perception.py` | 278 | Drone -> rover observation contract (tfg.multiagent.observation/1) and the deterministic gate that turns ONE observation into a ground target the Rover Agent may plan to, or refuses it with reasons. | 2 | 9 | 8 | — | FUNCIONAL (probado) |
| `multiagent/plan_semantics.py` | 159 | What a QGroundControl .plan can and cannot carry for this project's missions, and a semantics manifest for the rest. | 4 | 2 | 1 | — | FUNCIONAL (probado) |
| `multiagent/precision_demo.py` | 428 | Integrated precision-agriculture demo, OFFLINE: natural-language mission -> supervisor -> Drone Agent -> RGB card detection on a SYNTHETIC_TEST image -> site-frame position -> coordinator -> Rover Agent -> versioned exec | 12 | 6 | 8 | — | FUNCIONAL (probado) |
| `multiagent/prompts.py` | 66 | Versioned interpretation prompts. An id is never reused; a result names the id it was produced with. | 1 | 5 | 3 | — | FUNCIONAL (probado) |
| `multiagent/references.py` | 47 | Typed references to aerial objectives and site points (tfg.multiagent.reference/1). | 1 | 1 | 1 | — | FUNCIONAL (probado) |
| `multiagent/replay.py` | 130 | REPLAY of a sealed integrated pilot: shows what was RECORDED, in order, without calling any model and without recomputing anything. Three modes never mix: | 2 | 1 | 2 | — | FUNCIONAL (probado) |
| `multiagent/risk_signals.py` | 120 | Deterministic risk signals of the safety policy safety/2 (used by the v2 pipeline only; v1 stays reproducible). | 1 | 3 | 1 | — | FUNCIONAL (probado) |
| `multiagent/rover_agent.py` | 95 | Rover Agent: ground objectives -> ground task proposals pending authorization. No ROS 2, no command. | 3 | 2 | 2 | — | FUNCIONAL (probado) |
| `multiagent/rover_contract_local.py` | 142 | In-process access to this repository's rover contract, adapter, offline authorization ledger and executor admission. | 6 | 2 | 1 | — | FUNCIONAL (probado) |
| `multiagent/rover_executor_bridge.py` | 168 | Bridge proposal between the Rover Agent's validated ground task and the rover's rover executor contract (tools/rover_vehicle_contract.py, commit 218697f40 on the rover's branch: NavigationPlan, ExecutionAuthorization, Ex | 2 | 9 | 7 | — | FUNCIONAL (probado) |
| `multiagent/rover_gate.py` | 181 | Deterministic check of a Rover Agent proposal (before the comparison with the deterministic rover agent). | 0 | 1 | 2 | — | FUNCIONAL (probado) |
| `multiagent/rover_goal_contract.py` | 124 | The ground goal as it is handed to the protected executor: ONE conversion site -> rover frame, by ONE owner. | 0 | 2 | 1 | — | FUNCIONAL (probado) |
| `multiagent/rover_handoff.py` | 562 | Rover Agent plan -> our bridge -> the rover's v2 contract -> the rover's protected executor (admission only), exercising REAL code on both sides. The rover's code runs from an immutable snapshot of a pinned commit (git a | 9 | 6 | 11 | sí | FUNCIONAL (probado) |
| `multiagent/rover_handoff_fixtures.py` | 136 | Fixtures of the rover hand-off (TEST_FIXTURE, OFFLINE_TEST mode only): a synthetic rover, pose, declared frame, a transform accredited ONLY inside the fixture, explicit limits, a fixture authorization and a fixture recei | 6 | 4 | 4 | — | FUNCIONAL (probado) |
| `multiagent/rover_mission_payload_bridge.py` | 214 | Our rover-execution-request/1 -> the rover's agent-to-rover mission proposal tfg.rover.mission-execution/1 (schemas/rover-mission-execution-v1.schema.json and tools/rover_mission_payload.py at rover contract commit f2fd7 | 3 | 0 | 3 | — | FUNCIONAL (probado, sin consumidor interno) |
| `multiagent/rover_sitl_interfaces.py` | 108 | Interfaces between the multi-agent planner and the rover's PROTECTED ArduRover executor (SITL first). Types and pure functions only: no control loop, no command, no second executor. the rover's executor implements RoverE | 0 | 1 | 4 | — | FUNCIONAL (probado) |
| `multiagent/rover_snapshot_runner.py` | 78 | Runs the rover's REAL contract and executor code from an immutable snapshot (git archive of a pinned commit), in its own process, and answers JSON-line requests. Standalone: imports nothing from this project, so it runs  | 5 | 0 | 0 | sí | FUNCIONAL (sin test directo) |
| `multiagent/rover_v2_bridge.py` | 79 | Offline, versioned adapter to the rover's plan-bound contract tfg.rover.mission-execution/2 and to its adapter of our requests (tools/rover_agent_adapter.py), both at rover contract commit 1514053da. The rover's code is  | 2 | 1 | 1 | — | FUNCIONAL (probado) |
| `multiagent/scenarios.py` | 190 | Synthetic swarm scenarios with 1, 2, 3 and 5 drones, and their comparison (offline, planning only). | 6 | 1 | 5 | sí | FUNCIONAL (probado) |
| `multiagent/simulated_llm.py` | 224 | SIMULATED model replies for the offline multi-agent demo and tests. NOT a model and NOT reasoning: each responder is a fixed script that reads the prompt's TASK/HISTORY/FEEDBACK data and returns the next step. They exist | 0 | 5 | 6 | — | FUNCIONAL (probado) |
| `multiagent/site_points.py` | 44 | Resolve an objective to a DECLARED site point. The site is the only authority for coordinates. | 1 | 3 | 0 | — | FUNCIONAL (sin test directo) |
| `multiagent/sitl_events.py` | 364 | Input adapter: typed vehicle/camera events (future Gazebo / ArduPilot / ROS 2 ingestion) -> coordinator events. No connection is opened here; ROS 2, MAVLink and Gazebo are not imported. Five separate parts: | 0 | 1 | 2 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/__init__.py` | 1 | — | 0 | 54 | 46 | — | PAQUETE |
| `multiagent/supervisor/__main__.py` | 183 | Single command for the multi-vehicle supervisor. | 11 | 0 | 1 | sí | FUNCIONAL (probado) |
| `multiagent/supervisor/academic_demo.py` | 48 | One-command academic demonstration: actual planning conversations, bounded MCP and separate native replay. | 3 | 0 | 1 | sí | FUNCIONAL (probado) |
| `multiagent/supervisor/adaptation_bridge.py` | 256 | Bridge between the observation contract and the adaptation engine, in both directions. No second engine. | 6 | 3 | 3 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/adaptation_scenarios.py` | 89 | End-to-end adaptation scenarios: observation contract -> bridge -> MissionAdaptation (real engine) -> timeline. | 5 | 0 | 0 | sí | FUNCIONAL (sin test directo) |
| `multiagent/supervisor/admission.py` | 82 | Observation-based admission of one vehicle to an operational (REAL_SITL) execution. | 0 | 3 | 2 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/agent_analysis.py` | 67 | Bounded actual MCP stdio analysis of an already generated immutable mission; read-only tools only. | 1 | 2 | 1 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/agent_demo.py` | 81 | Academic three-role planning demo. Uses the existing supervisor; never approves or executes vehicles. | 4 | 2 | 1 | sí | FUNCIONAL (probado) |
| `multiagent/supervisor/agent_exchange.py` | 182 | Versioned in-process planning conversation; records are decisions, never execution authority. | 0 | 13 | 4 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/agents.py` | 214 | Specialised agents the supervisor delegates to, and the sector decomposition. | 5 | 6 | 3 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/agents_sitl.py` | 335 | One integrated flow: request -> Supervisor -> DroneAgent x2 / RoverAgent -> validation -> authorization -> executor -> observed results -> Supervisor -> specialists -> (replanning) -> report. | 7 | 0 | 1 | sí | FUNCIONAL (probado) |
| `multiagent/supervisor/approval.py` | 100 | Per-vehicle plan approval (tfg.multiagent.plan-approval/1): a RECORD bound to one exact plan, never a boolean. | 1 | 6 | 9 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/completion.py` | 104 | Copter completion contract checks. Validation and authorization never constitute flight evidence. | 0 | 5 | 2 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/events.py` | 71 | Correlated local event journal derived from live spans, compatible with the existing trace exporter. | 1 | 7 | 3 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/evidence_bundle.py` | 32 | Bounded, read-only access to checksum-indexed evidence. Checksums do not authenticate an author. | 0 | 8 | 5 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/executor_preparation.py` | 376 | Offline preparation of hierarchical proposals for the pinned multivehicle contract. | 22 | 4 | 2 | sí | FUNCIONAL (probado) |
| `multiagent/supervisor/executor_preparation_demo.py` | 116 | Reproducible hierarchical delegation -> revalidation -> fixture gate -> offline preparation. | 7 | 8 | 7 | sí | FUNCIONAL (probado) |
| `multiagent/supervisor/executors.py` | 211 | Executor adapters of the supervisor. The supervisor never arms, uploads or moves anything: it hands an approved, gated plan to an adapter, and an adapter either PREPARES a request for an existing protected entry or (offl | 6 | 3 | 3 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/fleet_exchange.py` | 242 | Versioned, read-only fleet interchange. No transport or flight command encoder exists here. | 0 | 5 | 3 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/fleet_replay.py` | 158 | Version 2 read-only fleet replay from existing evidence. Never connects to a vehicle. | 2 | 3 | 2 | sí | FUNCIONAL (probado) |
| `multiagent/supervisor/generative_demo.py` | 116 | Optional authentic inference -> existing hierarchical planner -> validated offline plans; no execution. | 10 | 1 | 1 | sí | FUNCIONAL (probado) |
| `multiagent/supervisor/graph.py` | 1128 | Hermes Supervisor orchestrated with LangGraph: natural-language mission -> agents -> .plan files -> validation -> approval -> authorized execution through existing executors -> observed results. | 23 | 11 | 16 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/hermes_profile.py` | 470 | Hermes profile wired to the supervisor's MCP server, and recorded Hermes sessions with proof of the tool calls. | 4 | 0 | 2 | sí | FUNCIONAL (probado) |
| `multiagent/supervisor/live_observation.py` | 994 | Read-only MAVLink observation of SITL vehicles: link layer, provenance and vehicle telemetry for the EXISTING accredited observer (task_observer, ``tfg.task-observation/1``) and contract (``tfg.mission-observation/1``). | 6 | 2 | 2 | sí | FUNCIONAL (probado) |
| `multiagent/supervisor/mcp_server.py` | 355 | Hermes-facing MCP server of the supervisor (stdio). Hermes is the conversational interface: it reads the operator's natural-language mission, may produce a structured intent, and calls ``supervisor_plan_mission``; the La | 10 | 1 | 6 | sí | FUNCIONAL (probado) |
| `multiagent/supervisor/mission_adaptation.py` | 484 | Offline event-driven adaptation over the existing supervisor and specialist contracts. | 8 | 5 | 3 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/mission_observation.py` | 134 | Versioned contract ``tfg.mission-observation/1``: what was observed or decided while a mission runs, and where it came from. A record DESCRIBES; it never decides, authorizes or commands (commands_sent 0, execution_author | 0 | 6 | 3 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/mission_report.py` | 220 | Automatic mission report: stable JSON (tfg.multiagent.mission-report/1) + readable Markdown. Offline, read-only. | 3 | 2 | 1 | sí | FUNCIONAL (probado) |
| `multiagent/supervisor/mission_story.py` | 775 | Read-only, correlated story of a recorded mission: request -> Supervisor -> specialists -> validation -> authorization -> coordinator -> MAVLink -> telemetry -> completion. Plus metrics and CSV/JSON exports. | 3 | 3 | 8 | sí | FUNCIONAL (probado) |
| `multiagent/supervisor/mission_transfer.py` | 154 | Mission transfer between the supervisor (local) and a simulation host (local or remote). Offline, no network. | 2 | 0 | 1 | — | FUNCIONAL (probado, sin consumidor interno) |
| `multiagent/supervisor/multi_vehicle.py` | 607 | Multi-vehicle execution of a supervisor mission: 2 ArduCopter + 1 ArduRover under one supervision. | 10 | 20 | 22 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/native_evidence.py` | 197 | Read-only, hash-pinned import of a recorded three-vehicle native SITL run. Never starts an executor. | 5 | 1 | 1 | sí | FUNCIONAL (probado) |
| `multiagent/supervisor/observability.py` | 48 | Supervisor trace export through the existing Opik exporter, local unless explicitly sent. | 3 | 0 | 1 | sí | FUNCIONAL (probado) |
| `multiagent/supervisor/observation_adapter.py` | 226 | Read-only adapter: recorded runs, live MAVLink vehicle state and declared scenarios -> tfg.mission-observation/1, and delivery of an observation to the EXISTING supervisor channel (Supervisor.review_agent_result). | 4 | 7 | 3 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/observation_replay.py` | 488 | Paced replay of a sealed multi-vehicle REAL_SITL execution into SafeFlight's ``observation.json``. | 6 | 1 | 1 | sí | FUNCIONAL (probado) |
| `multiagent/supervisor/observation_scenarios.py` | 187 | Offline scenarios rendered as tfg.mission-observation/1 timelines. No SITL, no MAVLink, no model calls. | 4 | 0 | 0 | sí | FUNCIONAL (sin test directo) |
| `multiagent/supervisor/operator_auth.py` | 311 | Verifiable operator authorization (``tfg.operator-authorization/1``): Ed25519 signatures checked by the CONSUMER. | 0 | 5 | 3 | sí | FUNCIONAL (probado) |
| `multiagent/supervisor/pipeline_demo.py` | 308 | Fresh-checkout end-to-end demo using the actual MCP supervisor and isolated workers. | 10 | 6 | 4 | sí | FUNCIONAL (probado) |
| `multiagent/supervisor/plan_continuity.py` | 169 | Can the ORIGINAL plan (V1) continue? A read-only assessment of observations, kept apart from the question "is the new proposal viable?". It changes no authorization and grants nothing. | 3 | 2 | 2 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/plan_dispatch.py` | 235 | Per-vehicle dispatch of the supervisor's QGroundControl ``.plan`` files. Offline: never uploads, arms or moves. | 3 | 7 | 6 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/plan_hold.py` | 286 | Plan holds (``tfg.plan-hold/1``): a persistent, logical block on NEW starts of one manifest in one execution. | 1 | 4 | 3 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/planning_inference.py` | 198 | Optional structured planning inference over the existing provider adapters; never execution authority. | 5 | 8 | 5 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/planning_runtime.py` | 16 | Explicit opt-in wiring for the existing CLI and MCP entrypoints; no default model dependency. | 2 | 2 | 1 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/plans.py` | 125 | Per-vehicle ``.plan`` files and the global mission manifest (tfg.multiagent.mission-manifest/1). | 0 | 28 | 10 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/provider_eval.py` | 173 | Provider capability probe and reproducible comparison: ollama-local \| eetac \| aida (aida-qwen). | 2 | 0 | 1 | sí | FUNCIONAL (probado) |
| `multiagent/supervisor/provider_inventory.py` | 61 | Read-only inventory: configured provider, connection, model listing and optional authenticated response are distinct. | 3 | 0 | 0 | sí | FUNCIONAL (sin test directo) |
| `multiagent/supervisor/providers.py` | 456 | Model providers for the supervisor and for Hermes: local Ollama, UPC EETAC (eetac-llm), AIDA HPC Qwen, AIDA Clef. | 3 | 6 | 3 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/qgc_input.py` | 322 | QGroundControl ``.plan`` files as a mission input of the Supervisor (``tfg.supervisor-qgc-input/1``). | 9 | 1 | 1 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/registry.py` | 145 | Shared vehicle registry: which vehicles exist, their class, actions, constraints, availability and executor. | 0 | 3 | 0 | — | FUNCIONAL (sin test directo) |
| `multiagent/supervisor/results.py` | 201 | Results: one per vehicle and one global, compatible with SafeFlight Desktop's contracts. | 1 | 3 | 4 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/rover_contract.py` | 136 | Supervisor side of ``tfg.rover.plan-mission-execution/1``, the rover controller's prepared contract for executing a whole ArduRover ``.plan`` (defined in docs/rover-demo-supervisor-contract.md of the rover controller wor | 2 | 3 | 2 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/rover_plan_execution.py` | 416 | Supervisor-side connection to the future ground executor of ``tfg.rover.plan-mission-execution/1``. | 4 | 3 | 1 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/rover_route.py` | 142 | RoverAgent route planning: a multi-point ground route for ONE ArduRover, validated leg by leg. No ROS, no command. | 3 | 3 | 0 | — | FUNCIONAL (sin test directo) |
| `multiagent/supervisor/safeflight_exchange.py` | 240 | Local file exchange of mission snapshots with SafeFlight (``tfg.safeflight-exchange/1``). | 2 | 4 | 3 | sí | FUNCIONAL (probado) |
| `multiagent/supervisor/safeflight_mission.py` | 420 | Read-only mission snapshot for SafeFlight Desktop (extension ``tfg.safeflight-mission/1``). | 6 | 4 | 3 | sí | FUNCIONAL (probado) |
| `multiagent/supervisor/safeflight_view.py` | 77 | Versioned projection from the validated fleet v2 mirror to SafeFlight's actual snapshot API. | 1 | 1 | 2 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/sandbox_analysis.py` | 124 | Opt-in advisory analysis of immutable plans. Never grants execution authority. | 5 | 5 | 2 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/scenario.py` | 207 | Supervisor scenario (declared world for one exercise) and the global mission intent. | 1 | 7 | 0 | — | FUNCIONAL (sin test directo) |
| `multiagent/supervisor/sitl_mavlink_adapter.py` | 578 | REAL_SITL adapter: executes a supervisor .plan on an ArduPilot SITL autopilot over MAVLink (pymavlink). | 4 | 1 | 1 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/sitl_observe.py` | 71 | Passive observer of one SITL autopilot (isolated container only). It sends NO heartbeat and NO command: only the read-only telemetry stream request. Used to record what the autopilot does by itself, e.g. its GCS failsafe | 0 | 0 | 0 | sí | FUNCIONAL (sin test directo) |
| `multiagent/supervisor/sitl_recover.py` | 124 | Rebuild the record of a multi-vehicle run whose supervisor died (run.partial.json without run.json). | 0 | 0 | 2 | sí | FUNCIONAL (probado) |
| `multiagent/supervisor/sitl_run.py` | 94 | Run a supervisor mission on the isolated multi-vehicle SITL (REAL_SITL adapter). Executed INSIDE the SITL container. | 3 | 0 | 1 | sí | FUNCIONAL (probado) |
| `multiagent/supervisor/sitl_verify.py` | 98 | Re-verify a recorded multi-vehicle run from its files (read-only; nothing is executed or rewritten). | 1 | 2 | 1 | sí | FUNCIONAL (probado) |
| `multiagent/supervisor/task_observer.py` | 457 | Accredited task observer: what the MAVLink link of ONE bound vehicle shows about ONE task, as a ``tfg.mission-observation/1`` VEHICLE_STATE record with the ``task-snapshot/1`` profile that the adaptation bridge already c | 7 | 4 | 2 | — | FUNCIONAL (probado) |
| `multiagent/supervisor/task_observer_examples.py` | 130 | Example observer output, reproducible offline: | 5 | 0 | 0 | sí | FUNCIONAL (sin test directo) |
| `multiagent/supervisor/validation.py` | 124 | Global validation of the supervisor's plan: coverage, duplicates, separation, air-ground conflicts, dependencies, registry and file-level checks of each ``.plan``. Individual checks stay with their owners (drone agent +  | 3 | 2 | 0 | — | FUNCIONAL (sin test directo) |
| `multiagent/supervisor_policy.py` | 88 | safety/3: the supervisor's deterministic classification of what an interpreter flagged (opt-in; safety/2 stays the default and risk_signals.py, frozen for eval_v3, is not modified). | 0 | 1 | 2 | — | FUNCIONAL (probado) |
| `multiagent/supervisor_prompts.py` | 34 | Supervisor interpretation prompt interpret_brief/3 (dev iteration after pilot M4). prompts.py, which eval_v3 is frozen against, is NOT edited: this module registers the new template in its PROMPTS table at import (the fr | 2 | 4 | 2 | — | FUNCIONAL (probado) |
| `multiagent/swarm.py` | 416 | Deterministic reference allocation of aerial objectives among several drones (offline, planning only). | 11 | 8 | 5 | — | FUNCIONAL (probado) |
| `multiagent/synthetic_scenes.py` | 67 | SYNTHETIC_TEST images for the card detector: a nadir view rendered from a declared virtual camera. Not a photo, not a Gazebo frame, not a flight: every scene carries data_kind SYNTHETIC_TEST and its full parameters. | 1 | 4 | 3 | — | FUNCIONAL (probado) |
| `multiagent/tracing.py` | 229 | Local structured trace of a multi-agent run, and its dry-run Opik payload. | 5 | 19 | 18 | — | FUNCIONAL (probado) |
| `multiagent/two_drone_demo.py` | 238 | End-to-end OFFLINE demo: a two-drone mission planned by the multi-agent system, validated by Hermes, prepared for the historical ArduPilot SITL path, observed by a synthetic camera, and handed to the Rover Agent and to t | 13 | 2 | 1 | — | FUNCIONAL (probado) |
| `multiagent/vision_image.py` | 92 | Minimal RGB image type with PNG/PPM read-write, standard library only (zlib). Used by the card detector and the synthetic test scenes; no OpenCV/numpy/PIL is installed in this environment, and none is required. | 0 | 4 | 2 | — | FUNCIONAL (probado) |

### `observability/`

| Módulo | Líneas | Responsabilidad (docstring) | Importa | Importado por | Tests | CLI | Estado |
|---|---:|---|---:|---:|---:|---|---|
| `observability/__init__.py` | 1 | — | 0 | 17 | 14 | — | PAQUETE |
| `observability/capture_summary.py` | 199 | Local summary of Hermes capture JSONL (tfg.hermes.capture/3) to compare models. Offline only. | 4 | 2 | 1 | sí | FUNCIONAL (probado) |
| `observability/hermes_capture/__init__.py` | 9 | Optional Hermes plugin: metadata-only LLM/tool capture to local JSONL. | 0 | 4 | 7 | — | FUNCIONAL (probado) |
| `observability/hermes_capture/capture.py` | 535 | Metadata-only capture of Hermes LLM and tool hook events into local JSONL. | 0 | 4 | 7 | — | FUNCIONAL (probado) |
| `observability/hermes_capture_run.py` | 1613 | Reproducible real Hermes capture with the TFG plugin, review and Opik dry-run. Offline by default. | 7 | 4 | 9 | sí | FUNCIONAL (probado) |
| `observability/langsmith_export.py` | 585 | Export local Hermes capture JSONL (tfg.hermes.capture/3) to LangSmith runs. Dry-run by default. | 2 | 5 | 5 | sí | FUNCIONAL (probado) |
| `observability/local_planning_demo.py` | 682 | Local Hermes + Ollama planning demo: isolated profile, recorded turns, review and a static local view. | 6 | 0 | 1 | sí | FUNCIONAL (probado) |
| `observability/mission_query_cases.py` | 251 | Small catalog of REAL historical preflight records and a deterministic evaluator for Hermes' structured answers about them. Offline only; never writes or alters a record. | 0 | 5 | 2 | — | FUNCIONAL (probado) |
| `observability/mission_report_acceptance.py` | 84 | Acceptance gate for a mission report produced by Hermes from get_mission_state. Pure, offline. | 2 | 3 | 1 | — | FUNCIONAL (probado) |
| `observability/obs/__init__.py` | 3 | tfg.obs.event/1: common observability contract (experimental, offline). See docs/observability-obs.md. | 0 | 12 | 15 | — | FUNCIONAL (probado) |
| `observability/obs/contract.py` | 220 | P1. Common observability contract ``tfg.obs.event/1``. | 0 | 15 | 7 | — | FUNCIONAL (probado) |
| `observability/obs/evidence.py` | 29 | Evidence references whose hash is recomputed from the bytes (the only way an Evidence gets verified=True). | 1 | 0 | 0 | — | SIN USO DETECTADO |
| `observability/obs/explain.py` | 51 | Answers over one attempt's events (the questions of the brief), computed only from the contract fields. | 1 | 1 | 0 | — | FUNCIONAL (sin test directo) |
| `observability/obs/hermes_adapter.py` | 61 | Hermes capture (tfg.hermes.capture/3) -> tfg.obs events. Same timing rules as observability/opik_export.py: | 1 | 0 | 2 | — | FUNCIONAL (probado, sin consumidor interno) |
| `observability/obs/langgraph_adapter.py` | 82 | LangGraph instrumentation without changing the graph: run any compiled graph with ``stream(stream_mode="updates")`` and emit one tfg.obs DECISION per executed node, with its measured duration (perf_counter of this proces | 1 | 1 | 2 | — | FUNCIONAL (probado) |
| `observability/obs/ledger.py` | 105 | Event collector for one or more mission attempts: correlation, duplicates, late events, incompatible identities. | 1 | 2 | 1 | — | FUNCIONAL (probado) |
| `observability/obs/lineage.py` | 37 | Mission lineage across attempts: one mission can span several traces (Hermes planning, offline revalidation, SITL execution). They are joined ONLY by recorded facts: the same mission_id AND the same plan hash, where each | 3 | 0 | 1 | — | FUNCIONAL (probado, sin consumidor interno) |
| `observability/obs/mission_demo.py` | 527 | Offline end-to-end mission demo instrumented with tfg.obs.event/1 -> OTLP/JSON + Opik evaluation (local only). | 25 | 2 | 4 | sí | FUNCIONAL (probado) |
| `observability/obs/openmct_contract.py` | 36 | Data contract compatible with a FUTURE OpenMCT dashboard, from the same normalized telemetry PlotJuggler uses. | 0 | 1 | 1 | — | FUNCIONAL (probado) |
| `observability/obs/opik_emitter.py` | 196 | Experimental Opik emitter for the offline demo evaluations. DRY-RUN ONLY: real sending is DISABLED in code. | 0 | 0 | 1 | sí | FUNCIONAL (probado) |
| `observability/obs/opik_evaluation.py` | 96 | Offline Opik evaluation for tfg.obs attempts: scores per case + local dataset/experiment artifacts. Never sends. | 6 | 1 | 0 | — | FUNCIONAL (sin test directo) |
| `observability/obs/opik_projection.py` | 161 | P2. Opik projection of tfg.obs events, built with the TFG exporter's own primitives. DRY RUN: never sends. | 5 | 1 | 1 | — | FUNCIONAL (probado) |
| `observability/obs/opik_sdk_validate.py` | 61 | Validate local Opik evaluation bodies against the OFFICIAL SDK REST models. Run ONLY with the isolated SDK venv: | 0 | 0 | 0 | sí | FUNCIONAL (sin test directo) |
| `observability/obs/otel.py` | 148 | P2. OpenTelemetry projection of tfg.obs events: OTLP/JSON file export (no collector, no network). | 1 | 3 | 2 | — | FUNCIONAL (probado) |
| `observability/obs/outcome_report.py` | 190 | Consolidated OTel/Opik outcome report over offline demo runs (local files only; nothing is sent). | 0 | 0 | 3 | sí | FUNCIONAL (probado) |
| `observability/obs/perception_chain.py` | 279 | Offline multi-agent chain, card -> rover, instrumented with tfg.obs.event/1 -> OTLP/JSON + Opik evaluation (local). | 7 | 0 | 5 | sí | FUNCIONAL (probado) |
| `observability/obs/pj_lab.py` | 107 | PlotJuggler test kit: everything needed to check the exports in a REAL PlotJuggler installed in isolation (Windows-native or a sandboxed AppImage), without touching the operational Docker or installing anything here. | 6 | 0 | 1 | sí | FUNCIONAL (probado) |
| `observability/obs/pj_validate.py` | 109 | Automated validation of a PlotJuggler export (CSV + manifest + layout) against its schema AND its source dataset. | 2 | 1 | 1 | sí | FUNCIONAL (probado) |
| `observability/obs/plotjuggler.py` | 45 | PlotJuggler 4.1 layout for the exported CSVs (structure mirrored from the upstream release-4.1 fixture pj_app/tests/fixtures/layouts/release-4.1/generic.pj4.xml, PlotJuggler 1b8fb491, MPL-2.0). | 0 | 1 | 1 | — | FUNCIONAL (probado) |
| `observability/obs/sequence_demo.py` | 288 | Offline supervisor sequence, closest to the final TFG architecture (Hermes + LangGraph + Supervisor + agents). | 15 | 0 | 2 | sí | FUNCIONAL (probado) |
| `observability/obs/telemetry.py` | 212 | P3. Mission evidence -> normalization -> time series -> CSV for PlotJuggler (and the same rows for metrics). | 2 | 8 | 2 | — | FUNCIONAL (probado) |
| `observability/obs/toni_view.py` | 199 | Self-contained HTML view for the supervisor (no external script, no network): the REAL recorded H2 SITL flight (trajectory, altitude, tracking error, waypoints) next to the offline multi-agent chain (agent events, decisi | 3 | 1 | 2 | sí | FUNCIONAL (probado) |
| `observability/obs/toni_view_v2.py` | 214 | Interactive, self-contained mission view for the supervisor meeting (v2; v1 ``toni_view`` is kept unchanged). | 4 | 0 | 1 | sí | FUNCIONAL (probado) |
| `observability/obs/tool_contract.py` | 211 | Restricted-tools contract, compared across the tool mechanisms the TFG has (offline; no model, no vehicle). | 5 | 0 | 1 | sí | FUNCIONAL (probado) |
| `observability/obs/tracer_adapter.py` | 79 | Adapter: TFG multi-agent Tracer records (tfg.multiagent.trace/1) -> tfg.obs events. Reuses the existing tracer. | 2 | 3 | 2 | — | FUNCIONAL (probado) |
| `observability/obs/trajectory_batch.py` | 105 | Consolidated UAVbook-method metrics over EVERY recorded run of the sealed telemetry dataset (no new flight). | 4 | 1 | 2 | sí | FUNCIONAL (probado) |
| `observability/obs/trajectory_report.py` | 103 | Reproducible trajectory report of a recorded SITL run (UAVbook method, Beard & McLain), from the sealed dataset. | 3 | 3 | 2 | sí | FUNCIONAL (probado) |
| `observability/obs/uav_metrics.py` | 126 | P6. Trajectory metrics grounded on Beard & McLain, *Small Unmanned Aircraft* (UAVbook), used as a METHOD, not code. | 1 | 3 | 0 | — | FUNCIONAL (sin test directo) |
| `observability/opik_export.py` | 723 | Opik payload builder for local Hermes capture JSONL (tfg.hermes.capture/3). Dry-run by default. | 4 | 12 | 5 | sí | FUNCIONAL (probado) |

### `operator_console/`

| Módulo | Líneas | Responsabilidad (docstring) | Importa | Importado por | Tests | CLI | Estado |
|---|---:|---|---:|---:|---:|---|---|
| `operator_console/__init__.py` | 4 | Operator console: review and sign tfg.operator-authorization/1 (Ed25519). Kept OUTSIDE the ``multiagent`` package: agents, MCP tools, the executor and the viewer never import it (checked by tests). It is only as separate | 0 | 1 | 3 | — | FUNCIONAL (probado) |
| `operator_console/__main__.py` | 3 | — | 1 | 0 | 0 | sí | FUNCIONAL (sin test directo) |
| `operator_console/console.py` | 230 | Operator review and signing flow for tfg.operator-authorization/1. | 3 | 2 | 3 | sí | FUNCIONAL (probado) |

### `planning/`

| Módulo | Líneas | Responsabilidad (docstring) | Importa | Importado por | Tests | CLI | Estado |
|---|---:|---|---:|---:|---:|---|---|
| `planning/__init__.py` | 1 | — | 0 | 3 | 0 | — | PAQUETE |
| `planning/artifact_store.py` | 98 | Small artifact helpers; files next to the mission remain the source of truth. | 1 | 25 | 14 | — | FUNCIONAL (probado) |
| `planning/deterministic_plan_parser.py` | 221 | — | 1 | 2 | 1 | — | FUNCIONAL (probado) |
| `planning/draft_provenance.py` | 125 | Attribution records are agent statements, never authentication of a dialogue. | 2 | 3 | 1 | — | FUNCIONAL (probado) |
| `planning/mission_artifacts.py` | 116 | Verify sidecars next to missions. No validation pipeline, registry or flight calls. | 5 | 6 | 1 | — | FUNCIONAL (probado) |
| `planning/mission_plan_service.py` | 383 | — | 3 | 4 | 2 | — | FUNCIONAL (probado) |
| `planning/mission_revisions.py` | 184 | Persistent proposals and explicit revisions; no infrastructure/flight operations. | 7 | 3 | 4 | — | FUNCIONAL (probado) |
| `planning/relative_routes.py` | 155 | Deterministic local routes, not agricultural coverage or obstacle avoidance. | 1 | 6 | 4 | — | FUNCIONAL (probado) |
| `planning/scenario_instance.py` | 611 | Instantiate a scenario template over an explicit site and fleet, re-express the historical H2 missions, or associate finalized Hermes missions with an explicitly selected site, fleet and takeoff points. | 11 | 9 | 2 | — | FUNCIONAL (probado) |
| `planning/site_geometry.py` | 191 | Planar geometry and the single local-frame <-> WGS84 conversion used by sites and scenario instances. | 3 | 13 | 5 | — | FUNCIONAL (probado) |
| `planning/site_validation.py` | 284 | Deterministic checks of a site and of planned lines over it. | 4 | 9 | 1 | — | FUNCIONAL (probado) |
| `planning/verified_preflight.py` | 81 | Read final evidence and its exact snapshot without trusting embedded paths. | 6 | 2 | 1 | — | FUNCIONAL (probado) |

### `replanning/`

| Módulo | Líneas | Responsabilidad (docstring) | Importa | Importado por | Tests | CLI | Estado |
|---|---:|---|---:|---:|---:|---|---|
| `replanning/__init__.py` | 1 | — | 0 | 0 | 0 | — | PAQUETE |
| `replanning/mission_replanner.py` | 170 | — | 0 | 1 | 0 | — | FUNCIONAL (sin test directo) |
| `replanning/waypoint_mission_replanner.py` | 208 | — | 1 | 1 | 0 | — | FUNCIONAL (sin test directo) |

### `reporting/`

| Módulo | Líneas | Responsabilidad (docstring) | Importa | Importado por | Tests | CLI | Estado |
|---|---:|---|---:|---:|---:|---|---|
| `reporting/__init__.py` | 1 | — | 0 | 6 | 8 | — | PAQUETE |
| `reporting/agri_experiment_comparison.py` | 457 | Experimental comparison of the agri_demo_001 line, generated ONLY from conserved evidence (no inference, no re-evaluation). It reuses the existing analyses as recorded: - per Hermes turn: run.json, capture_summary.json ( | 2 | 0 | 1 | sí | FUNCIONAL (probado) |
| `reporting/agri_scenario_summary.py` | 2119 | Read-only summary of the agri_demo_001 scenario over an existing two-drone preflight sequence. | 17 | 7 | 6 | sí | FUNCIONAL (probado) |
| `reporting/hermes_planning_pilot.py` | 571 | Planning evaluation pilot v1: offline checks and per-turn acceptance. No inference, no provider call. | 6 | 0 | 1 | sí | FUNCIONAL (probado) |
| `reporting/mission_report.py` | 264 | — | 0 | 1 | 0 | — | FUNCIONAL (sin test directo) |
| `reporting/rover_identity_facts.py` | 144 | Facts of a closed rover identity session (the rover's evidence, read-only), for the R1 preparation and reports. | 0 | 2 | 1 | — | FUNCIONAL (probado) |
| `reporting/virtual_preflight_analysis.py` | 174 | Conservative analysis of the existing executor's returned event evidence. | 4 | 2 | 3 | — | FUNCIONAL (probado) |
| `reporting/waypoint_mission_report.py` | 225 | — | 1 | 1 | 0 | — | FUNCIONAL (sin test directo) |

### `safety/`

| Módulo | Líneas | Responsabilidad (docstring) | Importa | Importado por | Tests | CLI | Estado |
|---|---:|---|---:|---:|---:|---|---|
| `safety/__init__.py` | 1 | — | 0 | 0 | 0 | — | PAQUETE |
| `safety/altitude_guard.py` | 62 | — | 0 | 1 | 0 | — | FUNCIONAL (sin test directo) |
| `safety/battery_guard.py` | 80 | — | 0 | 2 | 0 | — | FUNCIONAL (sin test directo) |
| `safety/mission_safety_analysis.py` | 204 | — | 4 | 2 | 2 | — | FUNCIONAL (probado) |
| `safety/mission_validator.py` | 119 | — | 0 | 1 | 0 | — | FUNCIONAL (sin test directo) |
| `safety/wind_guard.py` | 40 | — | 0 | 2 | 0 | — | FUNCIONAL (sin test directo) |

### `sessions/`

| Módulo | Líneas | Responsabilidad (docstring) | Importa | Importado por | Tests | CLI | Estado |
|---|---:|---|---:|---:|---:|---|---|
| `sessions/__init__.py` | 1 | — | 0 | 0 | 0 | — | PAQUETE |
| `sessions/structured_mission_session.py` | 477 | — | 7 | 2 | 1 | — | FUNCIONAL (probado) |

### `simulation/`

| Módulo | Líneas | Responsabilidad (docstring) | Importa | Importado por | Tests | CLI | Estado |
|---|---:|---|---:|---:|---:|---|---|
| `simulation/ros2_gazebo/demo_20261124/check_runtime.py` | 21 | Actual write probes with the effective UID, before any ROS/Gazebo launch. | 0 | 0 | 0 | sí | EXPERIMENTAL (Gazebo NO-GO) |
| `simulation/ros2_gazebo/demo_20261124/diagnostic_capture.py` | 72 | Bounded passive capture only. Never creates ARM/mode/velocity clients. | 0 | 0 | 0 | sí | EXPERIMENTAL (Gazebo NO-GO) |
| `simulation/ros2_gazebo/demo_20261124/diagnostic_helpers/analyze.py` | 122 | Offline validation of opt-in native diagnostics; never an identity gate. | 0 | 1 | 0 | — | EXPERIMENTAL (Gazebo NO-GO) |
| `simulation/ros2_gazebo/demo_20261124/diagnostic_helpers/budget.py` | 85 | One reviewed socket-diagnostic budget. No environment or runtime overrides. | 0 | 2 | 0 | — | EXPERIMENTAL (Gazebo NO-GO) |
| `simulation/ros2_gazebo/demo_20261124/diagnostic_helpers/monitor.py` | 742 | Passive, bounded log drain and process/library observation. Never starts an agent. | 4 | 0 | 0 | sí | EXPERIMENTAL (Gazebo NO-GO) |
| `simulation/ros2_gazebo/demo_20261124/diagnostic_helpers/selection.py` | 323 | Explicit diagnostic artifact selection. No agent launcher or control API. | 0 | 1 | 0 | sí | EXPERIMENTAL (Gazebo NO-GO) |
| `simulation/ros2_gazebo/demo_20261124/diagnostic_helpers/socket_inventory.py` | 836 | Bounded passive /proc UDP metadata, for the existing diagnostic monitor only. | 2 | 0 | 0 | sí | EXPERIMENTAL (Gazebo NO-GO) |
| `simulation/ros2_gazebo/demo_20261124/diagnostic_runtime.py` | 52 | Container-side bootstrap, invoked only by a new authorized diagnostic START. | 0 | 0 | 0 | sí | EXPERIMENTAL (Gazebo NO-GO) |
| `simulation/ros2_gazebo/demo_20261124/image/build.py` | 28 | Build only; never creates or starts the operational demo container. | 0 | 0 | 0 | — | EXPERIMENTAL (Gazebo NO-GO) |
| `simulation/ros2_gazebo/demo_20261124/image/verify_runtime.py` | 34 | One build-time load check; never starts ROS nodes, simulator or vehicle. | 0 | 0 | 0 | — | EXPERIMENTAL (Gazebo NO-GO) |
| `simulation/ros2_gazebo/demo_20261124/measure.py` | 31 | Offline metrics only. A passing measurement never grants an execution permission. | 0 | 0 | 0 | sí | EXPERIMENTAL (Gazebo NO-GO) |
| `simulation/ros2_gazebo/demo_20261124/observe.py` | 59 | Read-only acquisition inside the demo container; never sends MAVLink or ROS commands. | 0 | 0 | 0 | sí | EXPERIMENTAL (Gazebo NO-GO) |
| `simulation/ros2_gazebo/demo_20261124/rover_demo.launch.py` | 147 | ISOLATED DEMO DRAFT, not an authorized execution route. Launch a single ArduRover (rover1) in the runway world, without the lidar. | 0 | 0 | 0 | — | EXPERIMENTAL (Gazebo NO-GO) |
| `simulation/ros2_gazebo/launch/tfg_demo.launch.py` | 204 | Launch multiple vehicles in Gazebo and Rviz. | 0 | 0 | 0 | — | EXPERIMENTAL (Gazebo NO-GO) |
| `simulation/ros2_gazebo/launch/tfg_demo_2drones.launch.py` | 423 | Launch multiple vehicles in Gazebo and Rviz. | 0 | 0 | 0 | — | EXPERIMENTAL (Gazebo NO-GO) |
| `simulation/ros2_gazebo/launch/tfg_rover_only.launch.py` | 137 | Launch a single ArduRover (rover1) in the runway world, without the lidar. | 0 | 0 | 0 | — | EXPERIMENTAL (Gazebo NO-GO) |
| `simulation/ros2_gazebo/scripts/sim_processes.py` | 985 | Container-side ownership and bounded shutdown of this project's launch tree. | 4 | 2 | 17 | sí | EXPERIMENTAL (Gazebo NO-GO) |

### `simulator/`

| Módulo | Líneas | Responsabilidad (docstring) | Importa | Importado por | Tests | CLI | Estado |
|---|---:|---|---:|---:|---:|---|---|
| `simulator/__init__.py` | 1 | — | 0 | 0 | 0 | — | PAQUETE |

### `telemetry/`

| Módulo | Líneas | Responsabilidad (docstring) | Importa | Importado por | Tests | CLI | Estado |
|---|---:|---|---:|---:|---:|---|---|
| `telemetry/__init__.py` | 1 | — | 0 | 0 | 0 | — | PAQUETE |

### `tools/`

| Módulo | Líneas | Responsabilidad (docstring) | Importa | Importado por | Tests | CLI | Estado |
|---|---:|---|---:|---:|---:|---|---|
| `tools/__init__.py` | 1 | — | 0 | 45 | 116 | — | PAQUETE |
| `tools/active_simulation.py` | 388 | Read-only binding to the simulation the lifecycle actually started (J4). | 5 | 8 | 5 | — | FUNCIONAL (probado) |
| `tools/agri_ground_coordinator.py` | 559 | R1 coordination after a verified aerial sequence: dependency -> candidate -> eligibility -> authorization -> admission (through an explicit executor interface) -> tracking -> acceptance -> scenario result. | 7 | 5 | 4 | — | FUNCIONAL (probado) |
| `tools/agri_ground_demo.py` | 197 | Offline R1 demonstration: the REAL coordinator stages with the ground executor replaced by a labelled TEST_DOUBLE. Nothing here is execution evidence: samples are generated from the candidate's synthetic target, origin i | 4 | 2 | 3 | sí | FUNCIONAL (probado) |
| `tools/agri_observation_task.py` | 415 | Drone observation -> VALIDATED ground-task proposal for the rover, offline; never a permission to move. | 11 | 1 | 1 | sí | FUNCIONAL (probado) |
| `tools/agri_scenario_distribution.py` | 367 | Minimal distributable set of the agri_demo_001 scenario flow: what a clone needs, beyond the files Git already tracks at HEAD, for the historical query, the synthetic demo, the integrity checks and the report. | 0 | 0 | 1 | sí | FUNCIONAL (probado) |
| `tools/agri_scenario_flow.py` | 616 | Entry for the agri_demo_001 scenario flow (graph.agri_scenario_graph): query, offline demo, interactive menu. | 11 | 2 | 3 | sí | FUNCIONAL (probado) |
| `tools/ardurover_contract_adapter.py` | 61 | Read-only mapping from the existing protected ArduRover adapter contract. | 1 | 0 | 1 | — | FUNCIONAL (probado, sin consumidor interno) |
| `tools/classify_publication.py` | 57 | Classify a frozen private review ledger without rescanning or altering historical evidence. | 0 | 0 | 1 | sí | FUNCIONAL (probado) |
| `tools/demo_toni_offline.py` | 286 | One-command OFFLINE demo of the TFG over the project's real code; no Gazebo, Docker, ROS 2 or LLM. | 8 | 0 | 1 | sí | FUNCIONAL (probado) |
| `tools/execution_diagnostics.py` | 123 | Bounded execution evidence. UTC/monotonic durations are host wall time, not SITL time. | 1 | 5 | 1 | — | FUNCIONAL (probado) |
| `tools/execution_reconciliation.py` | 680 | Explicit inspect/apply, never a force unlock or an execution/resume endpoint. | 6 | 2 | 7 | — | FUNCIONAL (probado) |
| `tools/flight_dynamics.py` | 121 | — | 0 | 2 | 1 | — | FUNCIONAL (probado) |
| `tools/guarded_demo.py` | 28 | Legacy parallel demo is disabled under the single-flight project policy. | 0 | 0 | 1 | sí | HISTÓRICO/OBSOLETO |
| `tools/hermes_demo_planning_server.py` | 127 | Planning-only MCP server for the local Hermes demo (tfg-demo-planning). | 3 | 1 | 1 | sí | FUNCIONAL (probado) |
| `tools/hermes_mcp_server.py` | 540 | — | 18 | 0 | 11 | sí | FUNCIONAL (probado) |
| `tools/hermes_mission_planning.py` | 262 | Versioned planning boundary; Hermes interprets, services preserve explicit input. | 6 | 6 | 9 | — | FUNCIONAL (probado) |
| `tools/hermes_mission_validation.py` | 236 | Hermes-facing deterministic mission validation wrapper. | 3 | 15 | 5 | sí | FUNCIONAL (probado) |
| `tools/hermes_supervisor_probe.py` | 95 | Verify a real Hermes MCP client against the planning supervisor over stdio. | 0 | 0 | 0 | sí | FUNCIONAL (sin test directo) |
| `tools/jetracer_dry_run_adapter.py` | 38 | JetRacer interface stub. It is intentionally incapable of physical actuation. | 1 | 0 | 2 | — | FUNCIONAL (probado, sin consumidor interno) |
| `tools/legacy_administrative_retirement.py` | 521 | One pinned local legacy case, never a generic unlock or a verified reconciliation. | 6 | 1 | 2 | — | HISTÓRICO/OBSOLETO |
| `tools/mission_energy_analysis.py` | 61 | — | 3 | 1 | 1 | — | FUNCIONAL (probado) |
| `tools/mission_execution_gate.py` | 136 | — | 5 | 2 | 5 | — | FUNCIONAL (probado) |
| `tools/mission_external_view.py` | 166 | Reduced, allow-listed projection of get_mission_state for external LLM providers. | 0 | 1 | 1 | — | FUNCIONAL (probado) |
| `tools/mission_report_query.py` | 248 | Application acceptance of a Hermes mission report, from the REAL data of that turn. | 4 | 2 | 2 | sí | FUNCIONAL (probado) |
| `tools/mission_response_views.py` | 196 | Pure projections of already-checked results. Never load files or invoke a workflow. | 0 | 2 | 1 | — | FUNCIONAL (probado) |
| `tools/mission_state.py` | 206 | Read-only explanation from artifact sidecars and explicit identity/hash links. | 9 | 1 | 4 | — | FUNCIONAL (probado) |
| `tools/multiagent_drone_sequence.py` | 148 | Boundary: multi-agent drone missions -> the historical H2 two-drone SITL path, prepared WITHOUT any effect. | 6 | 0 | 1 | sí | FUNCIONAL (probado) |
| `tools/operating_area.py` | 158 | Operating-area decision (spatial validation contract tfg.operating-area-decision/2), offline and not wired into Hermes or J4. | 5 | 1 | 1 | sí | FUNCIONAL (probado) |
| `tools/operating_area_registry.py` | 110 | Registry of AUTHORIZED operating areas: the only way an area becomes ACCREDITED for tools/operating_area.py. | 1 | 1 | 1 | sí | FUNCIONAL (probado) |
| `tools/prearm_diagnostics.py` | 151 | Internal read-only Trigger client diagnostics. No operations on import. | 0 | 1 | 1 | sí | FUNCIONAL (probado) |
| `tools/preflight_sequence_worker.py` | 152 | Detached one-shot coordinator; existing child workers execute inline, never concurrently. | 9 | 0 | 3 | sí | FUNCIONAL (probado) |
| `tools/preflight_sequences.py` | 261 | Persistent, ordered two-mission admissions. Queries never launch or resume work. | 7 | 7 | 8 | — | FUNCIONAL (probado) |
| `tools/publication_review.py` | 129 | Read-only publication gate. Policies and full findings stay outside the checkout. | 0 | 1 | 1 | sí | FUNCIONAL (probado) |
| `tools/publication_source.py` | 70 | Prepare a neutral source snapshot; keep original history and evidence unmodified. | 1 | 0 | 0 | sí | FUNCIONAL (sin test directo) |
| `tools/qgc_plan_compare.py` | 371 | Offline semantic comparison of a .plan we exported with the copy QGroundControl saved after importing it. | 0 | 1 | 1 | sí | FUNCIONAL (probado) |
| `tools/reconciliation_environment.py` | 248 | Bounded Docker *metadata* reads. No exec, starts, controls or configuration reads. | 2 | 15 | 14 | — | FUNCIONAL (probado) |
| `tools/reconciliation_observer.py` | 57 | Explicit read-only inspection collector. Never imported by a flight workflow. | 1 | 1 | 0 | — | FUNCIONAL (sin test directo) |
| `tools/recovery_environment.py` | 464 | One protected idle-container preparation, separate from simulator START. | 3 | 3 | 4 | sí | FUNCIONAL (probado) |
| `tools/repo_inventory.py` | 140 | Inventory of the repository's own Python source (read-only): one row per module. | 0 | 0 | 0 | sí | FUNCIONAL (sin test directo) |
| `tools/ros2_flight_control.py` | 437 | — | 4 | 4 | 7 | — | FUNCIONAL (probado) |
| `tools/route_flight_analysis.py` | 160 | — | 3 | 2 | 1 | — | FUNCIONAL (probado) |
| `tools/route_geometry.py` | 259 | — | 1 | 2 | 1 | — | FUNCIONAL (probado) |
| `tools/rover_agent_adapter.py` | 114 | Offline adapter from the multi-agent neutral rover request to the rover plan-bound v2 contract. | 2 | 2 | 3 | — | FUNCIONAL (probado) |
| `tools/rover_autopilot_failsafe.py` | 262 | Independent ArduRover stop layer for the first SITL navigation: facts, required value and envelope. | 2 | 4 | 4 | — | FUNCIONAL (probado) |
| `tools/rover_control.py` | 897 | Internal offline-tested Rover core. No CLI/MCP; operational use remains disabled by executor policy. | 1 | 16 | 39 | — | FUNCIONAL (probado) |
| `tools/rover_demo_control.py` | 414 | Narrow demo extension of the existing rover core/pipe; no effects on import. | 12 | 8 | 6 | — | FUNCIONAL (probado) |
| `tools/rover_demo_inputs.py` | 427 | Live inputs for the demo GUID_TIMEOUT transaction (tools.rover_guid_timeout.run). Read-only. | 10 | 2 | 2 | — | FUNCIONAL (probado) |
| `tools/rover_demo_session.py` | 157 | Operator entry for the demo GUID_TIMEOUT START (prepare / run). Added 25/11/2026. | 6 | 0 | 0 | sí | FUNCIONAL (sin test directo) |
| `tools/rover_demo_target.py` | 575 | Single isolated demo target adapter for the existing protected lifecycle. No controls on import. Creation, passive START and STOP use the existing global mutexes and lifecycle reservation. Movement is never accepted by t | 9 | 6 | 14 | — | FUNCIONAL (probado) |
| `tools/rover_environment_identity.py` | 352 | Pure identity assessment. No ROS/Docker, flight authority or automatic recovery. | 5 | 4 | 2 | — | FUNCIONAL (probado) |
| `tools/rover_failsafe_metrics.py` | 111 | Offline metrics for a future, separately authorized rover stop trace. | 0 | 0 | 1 | — | FUNCIONAL (probado, sin consumidor interno) |
| `tools/rover_first_meter_evaluator.py` | 60 | Offline evidence evaluator for a proposed first one-metre rover trial. | 0 | 0 | 1 | — | FUNCIONAL (probado, sin consumidor interno) |
| `tools/rover_first_navigation.py` | 300 | Builder and dry run for the first short SITL rover navigation (about 1 m ahead); no execution. | 10 | 3 | 12 | — | FUNCIONAL (probado) |
| `tools/rover_ground_executor.py` | 880 | Internal, one-shot bounded ground trial; NOT a mission/MCP/CLI execution entry. | 18 | 13 | 25 | — | FUNCIONAL (probado) |
| `tools/rover_guid_timeout.py` | 313 | Demo-only parameter transaction. No effects on import; no ARM/control API. | 7 | 4 | 5 | — | FUNCIONAL (probado) |
| `tools/rover_identity_inventory.py` | 681 | Read-only inventory orchestration; no CLI, ROS import, shell or control API. | 4 | 1 | 4 | — | FUNCIONAL (probado) |
| `tools/rover_identity_worker.py` | 141 | Passive ROS identity worker, supervised with the launch. NO control endpoints. | 1 | 4 | 1 | sí | FUNCIONAL (probado) |
| `tools/rover_local_authorization.py` | 266 | Offline reference backend for a future separately-owned rover approval helper. | 0 | 2 | 1 | — | FUNCIONAL (probado) |
| `tools/rover_mavlink_parameters.py` | 307 | Bounded read-only MAVLink parameter capture over an injected connection. | 0 | 0 | 1 | — | FUNCIONAL (probado, sin consumidor interno) |
| `tools/rover_mission_payload.py` | 262 | Offline validator for the versioned agent-to-rover mission proposal contract. | 0 | 4 | 3 | — | FUNCIONAL (probado) |
| `tools/rover_motion_binding.py` | 457 | Session-bound MotionBinding producer for /rover1/odometry; read-only, no controls. | 7 | 7 | 7 | — | FUNCIONAL (probado) |
| `tools/rover_observation_stream.py` | 582 | Bounded local C++ observation pipe, consumed by the existing ROS adapter. | 2 | 3 | 6 | — | FUNCIONAL (probado) |
| `tools/rover_parameter_correlation.py` | 54 | Offline cross-source parameter attribution; never contacts ROS, MAVLink or a vehicle. | 0 | 1 | 3 | — | FUNCIONAL (probado) |
| `tools/rover_passive_journal.py` | 590 | Read-only, ROS-free analysis of passive collector JSONL. Never credits identity. | 1 | 3 | 7 | sí | FUNCIONAL (probado) |
| `tools/rover_passive_parameters.py` | 161 | Prepared GetParameters-only reader for rover_01/v3. No execution on import. | 1 | 0 | 1 | sí | FUNCIONAL (probado) |
| `tools/rover_passive_phases.py` | 101 | Offline verifier for a single owner-bound passive session phase journal. | 0 | 1 | 2 | — | FUNCIONAL (probado) |
| `tools/rover_passive_report.py` | 14 | Produce a passive stationarity report from an already saved capture (offline only). | 1 | 0 | 1 | — | FUNCIONAL (probado, sin consumidor interno) |
| `tools/rover_passive_scope.py` | 341 | Versioned, fail-closed contract for one passive rover_only lifecycle session. | 2 | 1 | 4 | sí | FUNCIONAL (probado) |
| `tools/rover_passive_stop_recovery.py` | 375 | Explicit recovery of a passive STOP rejected by its missing deployment context. | 5 | 2 | 2 | sí | FUNCIONAL (probado) |
| `tools/rover_passive_validation.py` | 687 | Offline evidence joins and preparation for ONE explicitly authorized passive session. | 5 | 3 | 7 | sí | FUNCIONAL (probado) |
| `tools/rover_payload_executor_adapter.py` | 165 | Offline v2 to bounded executor-request adapter. | 3 | 1 | 2 | — | FUNCIONAL (probado) |
| `tools/rover_pipe_latency.py` | 158 | Pipe/ROS latency of a PASSIVE rover session: measurement runner and offline analysis. Sends no commands. | 2 | 0 | 1 | — | FUNCIONAL (probado, sin consumidor interno) |
| `tools/rover_pipe_session.py` | 529 | Host side of the private host-container rover channel; the authority stays on the host. | 12 | 4 | 11 | — | FUNCIONAL (probado) |
| `tools/rover_pipe_worker.py` | 724 | Container-side rclpy worker for ONE supervised rover_01/v3 session; JSON Lines on stdin/stdout. | 0 | 1 | 10 | sí | FUNCIONAL (probado) |
| `tools/rover_plan_route.py` | 182 | QGroundControl .plan -> local Gazebo route for the demo rover. Pure, no I/O except reading the plan bytes. | 1 | 1 | 1 | — | FUNCIONAL (probado) |
| `tools/rover_post_reboot_close.py` | 266 | Administrative closure after a host reboot: metadata/proc reads only, never Docker exec. A completed historical STOP, exact stopped container and changed host generation are all required. Preparation never modifies the r | 7 | 0 | 1 | sí | FUNCIONAL (probado) |
| `tools/rover_residual_reconciliation.py` | 282 | Archive exactly two obsolete rover records; never launch or signal processes. | 3 | 0 | 1 | sí | HISTÓRICO/OBSOLETO |
| `tools/rover_ros2_adapter.py` | 604 | Lazy native ROS 2 adapter; no ROS imports, node or control on module import. | 8 | 2 | 25 | — | FUNCIONAL (probado) |
| `tools/rover_sim_metrics.py` | 341 | Read-only performance and readiness metrics for one declared simulated vehicle (rover by default). | 5 | 2 | 6 | sí | FUNCIONAL (probado) |
| `tools/rover_sitl_readiness.py` | 113 | Read-only inventory of rover SITL blockers. Never starts containers or grants authority. | 5 | 0 | 1 | sí | FUNCIONAL (probado) |
| `tools/rover_sitl_trial_policy.py` | 86 | SITL-only trial policy for one rover navigation; INACTIVE, checked by the executor. | 3 | 6 | 8 | — | FUNCIONAL (probado) |
| `tools/rover_stationarity.py` | 145 | Offline verifier for passive rover stationarity captures; grants no movement authority. | 0 | 2 | 2 | — | FUNCIONAL (probado) |
| `tools/rover_target_frame.py` | 105 | Explicit SE(2) construction of rover goals in the accredited odom frame; pure, no I/O. | 2 | 3 | 4 | — | FUNCIONAL (probado) |
| `tools/rover_vehicle_contract.py` | 135 | — | 0 | 2 | 2 | — | FUNCIONAL (probado) |
| `tools/rover_xrce_trace/analyze.py` | 122 | Offline validation of opt-in native diagnostics; never an identity gate. | 0 | 5 | 3 | — | FUNCIONAL (probado) |
| `tools/rover_xrce_trace/budget.py` | 85 | One reviewed socket-diagnostic budget. No environment or runtime overrides. | 0 | 9 | 6 | — | FUNCIONAL (probado) |
| `tools/rover_xrce_trace/historical_disposition.py` | 1179 | Historical diagnostic disposition with explicit, metadata-only project integration. | 5 | 3 | 24 | sí | FUNCIONAL (probado) |
| `tools/rover_xrce_trace/monitor.py` | 742 | Passive, bounded log drain and process/library observation. Never starts an agent. | 4 | 1 | 13 | sí | FUNCIONAL (probado) |
| `tools/rover_xrce_trace/passive_trial.py` | 466 | Single-attempt passive driver protocol. No CLI, control publisher or consent grant. | 5 | 0 | 10 | sí | FUNCIONAL (probado) |
| `tools/rover_xrce_trace/peer-build-2026-10-24/verify.py` | 38 | — | 0 | 0 | 0 | — | SIN USO DETECTADO |
| `tools/rover_xrce_trace/prelaunch_recovery.py` | 390 | Case-pinned pre-launch recovery. Never runs on import; no flight/stop commands. | 3 | 0 | 1 | sí | FUNCIONAL (probado) |
| `tools/rover_xrce_trace/prepare.py` | 143 | Copy and patch pinned local sources into a NEW directory. Never patches in place. | 0 | 3 | 2 | sí | FUNCIONAL (probado) |
| `tools/rover_xrce_trace/prepare_identity.py` | 86 | Diagnostic source copies only. Never installs or runs an agent/bridge. | 1 | 0 | 0 | sí | FUNCIONAL (sin test directo) |
| `tools/rover_xrce_trace/prepare_model.py` | 74 | Prepare an isolated ArduPilot Gazebo source-point diagnostic. Never installs/runs. | 0 | 0 | 1 | sí | FUNCIONAL (probado) |
| `tools/rover_xrce_trace/prepare_status.py` | 142 | Frozen-source Status hooks. File copies only; no build/install/SDK access. | 1 | 0 | 1 | — | FUNCIONAL (probado, sin consumidor interno) |
| `tools/rover_xrce_trace/prepare_timing.py` | 87 | Pinned source instrumentation only. No simulator/SDK launch or deployment. | 1 | 0 | 1 | — | FUNCIONAL (probado, sin consumidor interno) |
| `tools/rover_xrce_trace/present_recovery.py` | 134 | Present-resource basis for the existing disposition audit, not historical repair. | 5 | 2 | 10 | — | FUNCIONAL (probado) |
| `tools/rover_xrce_trace/present_resources.py` | 261 | Bounded pre-session resource reads. No binds, signals, ROS or native peer claims. | 3 | 7 | 4 | — | FUNCIONAL (probado) |
| `tools/rover_xrce_trace/reader_compat/present_recovery_window_v1.py` | 121 | Present-resource basis for the existing disposition audit, not historical repair. | 2 | 0 | 0 | — | SIN USO DETECTADO |
| `tools/rover_xrce_trace/reader_compat/present_resources_v1.py` | 225 | Bounded pre-session resource reads. No binds, signals, ROS or native peer claims. | 1 | 0 | 0 | — | SIN USO DETECTADO |
| `tools/rover_xrce_trace/reader_compat/process_readers_r1/sim_processes.py` | 811 | Container-side ownership and bounded shutdown of this project's launch tree. | 4 | 0 | 0 | sí | FUNCIONAL (sin test directo) |
| `tools/rover_xrce_trace/reader_compat/process_readers_v1/sim_processes.py` | 531 | Container-side ownership and bounded shutdown of this project's launch tree. | 4 | 0 | 0 | sí | FUNCIONAL (sin test directo) |
| `tools/rover_xrce_trace/reader_compat/process_readers_v2/sim_processes.py` | 885 | Container-side ownership and bounded shutdown of this project's launch tree. | 4 | 0 | 0 | sí | FUNCIONAL (sin test directo) |
| `tools/rover_xrce_trace/reader_pin_successor_design.py` | 65 | Offline-only proposal for a future present-resource reader successor. | 0 | 0 | 1 | — | FUNCIONAL (probado, sin consumidor interno) |
| `tools/rover_xrce_trace/selection.py` | 315 | Explicit diagnostic artifact selection. No agent launcher or control API. | 0 | 8 | 20 | sí | FUNCIONAL (probado) |
| `tools/rover_xrce_trace/session_precheck.py` | 873 | Pure read-only classification of the retained last-session pointer. | 4 | 4 | 12 | — | FUNCIONAL (probado) |
| `tools/rover_xrce_trace/socket_inventory.py` | 798 | Bounded passive /proc UDP metadata, for the existing diagnostic monitor only. | 2 | 5 | 7 | sí | FUNCIONAL (probado) |
| `tools/safeflight_sitl/foreign_heartbeat.py` | 30 | Send ONE MAVLink v1 GCS HEARTBEAT (sysid 250, MAV_TYPE_GCS, autopilot INVALID) to host:port. Test traffic only: it is not an autopilot and carries no command. Used to prove that a non-local sender revokes a SITL session. | 0 | 0 | 0 | sí | FUNCIONAL (sin test directo) |
| `tools/safeflight_sitl/harness.py` | 383 | Drive SafeFlight Desktop 0.3.0 (SafeFlightDesktop-GitHub, read-only) against ArduCopter SITL, without its GUI. | 1 | 0 | 0 | sí | FUNCIONAL (sin test directo) |
| `tools/scenario_package.py` | 460 | Scenario package: one ``.plan`` per compatible drone, a common manifest and an export report. | 6 | 1 | 1 | sí | FUNCIONAL (probado) |
| `tools/signed_policy_authorization.py` | 112 | Prototype: attributable, verifiable authorization for a future policy promotion (NOT wired into any route). | 0 | 0 | 1 | sí | FUNCIONAL (probado) |
| `tools/simulated_vehicle.py` | 89 | Explicit logical-to-SITL binding. No file writes, ROS calls or flight consent. | 0 | 14 | 4 | — | FUNCIONAL (probado) |
| `tools/simulation_control.py` | 128 | — | 1 | 1 | 1 | — | FUNCIONAL (probado) |
| `tools/simulation_lifecycle.py` | 1597 | One atomic simulator lifecycle transaction, shared with all flight admissions. | 18 | 11 | 41 | sí | FUNCIONAL (probado) |
| `tools/simulation_mission_executor.py` | 1078 | — | 9 | 8 | 12 | — | FUNCIONAL (probado) |
| `tools/simulation_mission_mapper.py` | 129 | — | 1 | 8 | 3 | — | FUNCIONAL (probado) |
| `tools/simulation_profiles.py` | 194 | Trusted infrastructure settings consumed by lifecycle, backend and readiness. | 0 | 12 | 8 | sí | FUNCIONAL (probado) |
| `tools/simulation_status.py` | 202 | — | 3 | 4 | 7 | — | FUNCIONAL (probado) |
| `tools/suite_local_inputs.py` | 86 | Inventory of the local inputs the offline suite reads that Git does not carry (ignored evidence and state). | 0 | 0 | 1 | sí | FUNCIONAL (probado) |
| `tools/vehicle_execution_lock.py` | 543 | Per-vehicle durable reservations with ONE project-wide flight authority. | 2 | 31 | 53 | — | FUNCIONAL (probado) |
| `tools/virtual_preflight.py` | 50 | MCP-facing entry point for an explicitly requested simulated rehearsal. | 2 | 2 | 6 | — | FUNCIONAL (probado) |
| `tools/virtual_preflight_jobs.py` | 285 | Persistent asynchronous admission and read-only lookup. Never flies on lookup. | 4 | 12 | 14 | — | FUNCIONAL (probado) |
| `tools/virtual_preflight_worker.py` | 86 | Detached one-shot worker; never serves MCP and never resumes an old run. | 5 | 1 | 5 | sí | FUNCIONAL (probado) |

### `webapp/`

| Módulo | Líneas | Responsabilidad (docstring) | Importa | Importado por | Tests | CLI | Estado |
|---|---:|---|---:|---:|---:|---|---|
| `webapp/__init__.py` | 1 | — | 0 | 2 | 9 | — | PAQUETE |
| `webapp/data.py` | 469 | Read-only data layer of the mission web viewer. Reuses the supervisor readers; never executes anything. | 6 | 2 | 7 | — | FUNCIONAL (probado) |
| `webapp/server.py` | 89 | Mission viewer: http://127.0.0.1:8765 . Read-only GET API + static files. Never executes or authorizes anything. | 5 | 1 | 5 | sí | FUNCIONAL (probado) |

