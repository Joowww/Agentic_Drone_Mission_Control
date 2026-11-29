# Auditoría funcional y procedimiento de demo integral (12/11/2026)

Auditoría **offline y de solo lectura**:
- rama `dev/simulation-recovery-week1`, después de J4;
- otras ramas y *worktrees* comparados con `git diff` y `git rev-list`, sin *checkout*;
- ninguna simulación ni movimiento.

Esto **no** es una validación nueva de las capacidades históricas.

## Estados usados

- **ACTUAL:** implementado y verificado en ejecución actual, en este arranque del host (11–12/11).
- **OFFLINE:** implementado y validado solo offline, con la suite actual.
- **HISTÓRICO:** demostrado en el pasado, con la evidencia indicada. No se ha repetido sobre el árbol actual.
- **NO INTEGRADO:** implementado pero no integrado.
- **PROTOTIPO**, **PENDIENTE**, **DESCONOCIDO**.

## B. Matriz de capacidades

| Id | Capacidad | Archivos y funciones reales | Estado | Última evidencia verificable | Qué falta para la demo | Aceptación |
| --- | --- | --- | --- | --- | --- | --- |
| A | Entrada en lenguaje natural | Hermes con las herramientas MCP de planificación (`update_mission_draft`, `generate_draft_route`, `finalize_mission_draft`) en `tools/hermes_mcp_server.py`; `planning/deterministic_plan_parser.py`, `planning/mission_plan_service.py`; heredado: `agents/mission_parser.py`, `sessions/structured_mission_session.py`, `main.py` (menú interactivo) | HISTÓRICO + OFFLINE | `evaluation/observability/hermes_planning_pilot_*_2026_10_31` (Nous); `hermes_ollama_local_pilot_2026_11_08_r02` | **DESCONOCIDO:** la configuración real de Hermes vigente (proveedor y credenciales). Ollama/Qwen queda como histórico. Hay que confirmarla antes de la etapa 3 | Un texto en español produce un borrador finalizado y validado `APPROVED`, con su procedencia |
| B | Generación de misiones con Hermes | Igual que A, más `validate_mission` y `validate_and_export_qgc` (MCP); `deploy/planner` (contenedor) | HISTÓRICO + OFFLINE | `planning_container_real_2026_10_28_r2`; `hermes_finalized_package_two_drones_2026_10_30` | Lo mismo que A | Una misión `FEASIBLE`/`APPROVED` con artefacto y hash |
| C | Importación de `.plan` | `inputs/qgroundcontrol_adapter.load_qgroundcontrol_plan`; `main.py:552` | HISTÓRICO + OFFLINE | `qgc_first_import_2026_10_27`, `qgc_import_hermes_two_drones_2026_10_30` | Ninguna herramienta MCP la expone; entra por `main.py` o por scripts. Decidir la entrada de la demo | Un `.plan` real se importa a una `MissionDefinition` que valida `APPROVED` |
| D | Exportación y validación de `.plan` | `inputs/qgc_plan_export.build_plan`/`verify_plan` (estricto: rechaza si falta la altitud AMSL de la casa); `inputs/qgroundcontrol_exporter.py` delega en él; `tools/qgc_plan_compare.py`; `tools/scenario_package.py`; MCP `validate_and_export_qgc` | HISTÓRICO + OFFLINE | `agri_export_semantics_2026_10_27`, `qgc_plan_comparison_offline_2026_10_27` | Sin AMSL de la casa, `ExportRefused` es lo correcto, no un fallo | El `.plan` exportado se relee igual (`verify_plan`) |
| E | Planificación y replanificación con LangGraph | `graph/virtual_preflight_graph.py` (el que ejecuta); `graph/mission_graph.py`, `waypoint_mission_graph.py`, `agri_scenario_graph.py`; `replanning/*`; MCP `propose_mission_revision`/`build_mission_revision` | Prevuelo: HISTÓRICO + OFFLINE. Replanificación: OFFLINE | `virtual_preflight_2026_10_17`, `agri_demo_h2_2026_10_24` | Demostrar una revisión aceptada y otra rechazada | Una propuesta de revisión no se aplica sin construirla y validarla de nuevo |
| F | Prevuelo: batería, viento, distancia y restricciones | `safety/battery_guard.py`, `wind_guard.py`, `altitude_guard.py`, `mission_safety_analysis.py`, `mission_validator.py`; `tools/mission_energy_analysis.py`; `planning/verified_preflight.py`; todo vía `validate_mission_file` | OFFLINE (determinista) | Suite actual | Ningún cambio de código. Preparar casos de demo (batería al 150 %, viento alto) | `NOT FEASIBLE` o `BLOCKED` con motivos concretos |
| G | Puertas de autorización de ejecución | `tools/mission_execution_gate.py` (con J4), `tools/active_simulation.py`, `tools/vehicle_execution_lock.py`, `multiagent/human_authorization.py` | OFFLINE (J4 nuevo); la puerta anterior es HISTÓRICA (24/10) | Suite actual: 56 pruebas de J4 | Primera vinculación en vivo con el próximo START | Una misión de un vehículo fuera del perfil se bloquea; `READY`+`BOUND` no vuela solo |
| H | Arranque y cierre del simulador | `tools/simulation_lifecycle.py` (`start`/`stop`), `simulation_profiles.py`, `start_sim_backend.sh`, `sim_processes.py` | **ACTUAL** | 11–12/11: 5 START y 5 STOP `SUCCESS` con S8 (`recovery-evidence-2026-11-1*`) | — | START `SUCCESS`, STOP `SUCCESS` con `remaining: []`, precheck `SATISFIED` |
| I | Vuelo del primer dron | `tools/virtual_preflight_jobs.start_virtual_preflight` → grafo → `tools/simulation_mission_executor.execute_approved_mission` → `tools/ros2_flight_control.py` (AP_DDS) | HISTÓRICO | `virtual_preflight_2026_10_17`, `sequential_preflight_diagnostic_2026_10_18`, `agri_demo_h2_2026_10_24` | Autorización (AUT-4) y J4 en vivo. RTF actual 0,41 con un dron | Informe `PASSED`; llega al waypoint (≤ 1 m, ≤ 0,75 m de altitud); aterriza; desarmado |
| J | Vuelo del segundo dron | Igual, con `drone_02→v2` (`simulated_vehicle.py`) | HISTÓRICO | `simulated_vehicle_v2_2026_10_18`, `agri_demo_h2_2026_10_24` | Perfil de dos drones (RTF 0,26) o uno detrás de otro | Igual que I con `v2` |
| K | Misiones con varios waypoints | `missions/examples/simulation_navigation_3waypoint.json`; ejecutor (`navigate`) | HISTÓRICO | `hermes_three_waypoint_test.md`, agri H2 | Tiempo: 180 s **reales** por tramo; a RTF 0,4 son ~72 s simulados | Todos los waypoints `REACHED` |
| L | Retorno a casa y aterrizaje | Ejecutor (`return_to_home`, `LAND_TIMEOUT_SECONDS`) | HISTÓRICO | agri H2 (`return_home`, `landing`) | — | Aterriza en la casa, desarmado, `flying=false` |
| M | Telemetría y métricas | `tools/rover_sim_metrics.py` (RTF, frecuencias, frescura, acreditación); `tools/route_flight_analysis.py`; `reporting/virtual_preflight_analysis.py` | Métricas en reposo: **ACTUAL** (12/11, `MEASURED`). Análisis de vuelo: HISTÓRICO | `recovery-evidence-2026-11-12-onedrone-run` | Métricas durante el vuelo | Muestras `MEASURED` ligadas al owner |
| N | Ejecución del rover | `tools/rover_ground_executor.py` (`OPERATIONAL_ROVER_ENABLED = False`), `rover_control.py`, `rover_ros2_adapter.py` | OFFLINE; operación **bloqueada** por política y NO_GO | `rover_sitl_first_motion_2026_11_03` (NO_GO) | Requisitos uno a uno (GUID_TIMEOUT, GUIDED+ARM, deriva, localización) y la revisión del paquete del rover (20/27) | Sin movimiento hasta el GO |
| O | Navegación del rover a un punto | `tools/rover_first_navigation.py` (`MIN_RTF = 0.3`), `missions/examples/rover_first_navigation_sitl.json` | **PENDIENTE** (nunca ejecutada) | — | Lo mismo que N, más RTF ≥ 0,3 con el perfil del rover | Llega al objetivo dentro de la tolerancia, con odometría independiente |
| P | Objetivo del dron al rover | `multiagent/camera_observation.py`, `rover_handoff.py`, `rover_goal_contract.py`, `rover_mission_payload_bridge.py`, `execution_handoff.py` | OFFLINE | `multiagent/benchmark/results/rover_handoff_offline_2026-11-07_*` | Cámara real (hoy retirada por rendimiento) y rover operativo | Una detección se convierte en objetivo del rover sin movimiento automático |
| Q | Arquitectura multiagente | `multiagent/mission_coordinator.py`, `orchestrator.py`, `llm_agents.py`, `drone_agent.py`, `rover_agent.py`, `supervisor_policy.py`, `drone_execution_bridge.py`; `python -m multiagent.demo` | HISTÓRICO (con ejecución simulada) + OFFLINE | `m4c_r1_integrated_v1_2026-11-07_*` (Qwen en 3 roles, sin SITL) | El LLM vigente (Qwen es histórico). Conectar `drone_execution_bridge` con el ejecutor real | El supervisor asigna y el dron ejecuta por la puerta real |
| R | Evaluación local y trazabilidad | `multiagent/evaluation.py`, `tracing.py`, `benchmark/*`; `observability/*` | HISTÓRICO + OFFLINE | `multiagent/benchmark/results/*` (04–07/11) | — | Métricas reproducibles por ejecución |
| S | Opik | `multiagent/opik_*.py`, `observability/opik_export.py` | HISTÓRICO | `opik_*_2026_10_2*`; E07 del 04/11 | Credenciales (las gestiona Joel). No integrar repositorios nuevos | Trazas visibles en Opik con el ID de la ejecución |
| T | Evidencias | `SHA256SUMS` (238 versionados); `tools/suite_local_inputs.py`; directorios `recovery-evidence-*` | **ACTUAL** (integridad comprobada hoy) | Hoy | — | `sha256sum -c` correcto en todas |
| U | Recuperación ante estados inciertos | `tools/simulation_lifecycle.py` (STOP protegido, `inspect-start-close`), `rover_xrce_trace/historical_disposition.py` (sucesores), reconciliación | **ACTUAL** | 12/11: recuperación tras el reinicio del host (AUT-1/AUT-2) | — | Ningún estado `UNCONFIRMED` se declara cerrado |
| V | Pruebas automáticas | `tests/` (~5.450 sin LLM) | OFFLINE | Hoy | Dos intermitencias pendientes (más abajo) | Suite en verde, con las intermitencias documentadas |

## B2. Trabajo entre ramas (comparación sin *checkout*)

| Rama | Ancestro de HEAD | Diferencia de contenido con HEAD (sin evidencias) | Conclusión |
| --- | --- | --- | --- |
| `main` (`3cd8c9038`) | Sí | — | Base actual (17 commits por detrás de HEAD) |
| `feature/hermes-integration` | No | Solo `.coverage` exclusivo; 62 archivos distintos, casi todo líneas que tiene HEAD y la rama no. Único código propio: el exportador QGC antiguo (+187 líneas) | **Sustituida.** El exportador antiguo se reemplazó a propósito el 27/10 por el estricto (`inputs/qgroundcontrol_exporter.py` lo documenta). No integrar |
| `feature/natural-language-qgc-plan` | No | Igual (exportador antiguo y versiones previas de la sesión) | Sustituida |
| `feature/ardupilot-ros2` | No | `start_sim.sh` y `stop_sim.sh` antiguos (+187/+115), sustituidos por el lifecycle protegido | Sustituida. **No reintroducir:** se saltarían las protecciones |
| `feature/multiagent-opik-evaluation` (*worktree* `…_multiagent`) | No | Solo `AGENTS.md`/`CLAUDE.md` exclusivos; 126 archivos distintos. Hay líneas propias en `multiagent/rover_handoff.py` (+85), `tools/rover_motion_binding.py` (+56), `multiagent/demo.py` (+38) | **Revisar archivo por archivo** antes de integrar nada. Pueden ser versiones anteriores a la consolidación del 09–10/11 |
| `integration/tfg-unified-2026-11` (*worktree*) | No | 15 archivos, versiones anteriores de `rover_sim_metrics`/lifecycle | Anterior a `main`; no aporta nada |
| `feature/rover-sitl-first-motion` | No | Versiones anteriores del rover | Anterior; no aporta nada |
| `codex/tfg-integration-candidate` y `fix/offline-regressions-2026-11-03` | — | *Worktrees* en `/tmp` marcados como `prunable` | No tocados |

**Plan de integración futuro** (no ejecutado): solo `feature/multiagent-opik-evaluation` merece revisión. Para cada uno
de los archivos con líneas propias, comparar fecha y contenido con la versión de HEAD y portar a mano lo que falte, con
pruebas. Nunca un *merge* de la rama entera, porque revertiría más de 4.800 líneas posteriores.

## C. Procedimiento de demo por etapas

**Comandos verificados:** los he usado en este arranque o he leído su firma en el código. **Pendiente:** no hay una
entrada real confirmada.

**Reglas generales:**
- cada START y cada STOP con su autorización;
- comandos de lifecycle sin envoltorios;
- evidencias nuevas con `SHA256SUMS`;
- el contenedor nunca se para;
- el primer precheck tras un rato inactivo puede dar `fresh_observation`, y una segunda lectura lo resuelve.

### Etapa 1: simulación y primer vuelo de `v1` (perfil `one_drone_no_camera`)

1. **Prerrequisitos:**
   - J4 en el árbol (hecho);
   - precheck `SATISFIED`;
   - decisión de Joel sobre volar a RTF ≈ 0,4 (§D.2).
2. **START** (AUT-B1, verificado):
   ```bash
   .venv/bin/python -m tools.simulation_lifecycle start --headless --profile one_drone_no_camera
   ```
   Procesos esperados: `gz sim`, 1 `arducopter` (`--sysid 1`), 1 `mavproxy`, 1 bridge en `/drone1` y 1 `micro_ros_agent`.
3. **Vinculación y readiness** (J4, solo lectura, firmas verificadas):
   ```bash
   .venv/bin/python -c "import json;from tools.active_simulation import resolve_active_simulation as r;print(json.dumps(r()))"
   .venv/bin/python -c "import json;from tools.simulation_status import check_simulation_ready as c;print(json.dumps(c()))"
   ```
   Se acepta con `BOUND` (owner = el del START y perfil `one_drone_no_camera`), `ready: true` y `v1` «Armable».
4. **Métricas en reposo:** `measure.sh`, como en el experimento de un dron.
5. **Vuelo** (AUT-4, autorización expresa de movimiento):
   ```bash
   .venv/bin/python -c "import json;from tools.virtual_preflight_jobs import start_virtual_preflight as s;print(json.dumps(s('missions/examples/simulation_navigation_smoke.json','demo-v1-r01')))"
   .venv/bin/python -c "import json;from tools.virtual_preflight_jobs import get_virtual_preflight as g;print(json.dumps(g(request_key='demo-v1-r01')))"
   ```
   La misión despega a 5 m, recorre ~3 m a 10 km/h, vuelve a casa y aterriza. El trabajo:
   - reserva `v1` y la franja de vuelo global;
   - recorre el grafo (validación, readiness vinculada, compatibilidad, nueva vinculación y ejecución con la puerta interna dentro del ámbito);
   - termina en un informe con su análisis.

   La consulta con `get_virtual_preflight` se repite hasta el estado final, sin volver a lanzar el vuelo.
6. **Se acepta con:**
   - informe `PASSED` con `simulation_binding.owner_id` igual al owner del START;
   - waypoint `REACHED`, retorno y aterrizaje;
   - `armed=false` y `flying=false` al final;
   - reservas liberadas.
7. **Fallo:** cualquier `BLOCKED`, `ERROR` o reserva `UNCONFIRMED` detiene la demo. Se usa solo el STOP protegido y nunca se repite el vuelo.
8. **Cierre** (AUT-B2, verificado):
   ```bash
   .venv/bin/python -m tools.simulation_lifecycle stop --profile one_drone_no_camera
   ```
   Después, S8 y precheck `SATISFIED` a los ≥ 60 s.

### Etapa 2: misión de Hermes con varios waypoints

Igual que la etapa 1, con una misión generada o finalizada por Hermes (B) en lugar del ejemplo:
- comprobar que su `vehicle_id` es `drone_01` cuando el perfil es de un dron (J4 bloquea `drone_02`);
- `missions/examples/simulation_navigation_3waypoint.json` es la alternativa versionada.

**Pendiente:** la configuración de Hermes vigente.

### Etapa 3: misión desde lenguaje natural

Se hace con Hermes y sus herramientas MCP (`update_mission_draft` → `generate_draft_route` → `finalize_mission_draft` →
`validate_mission`), y después la etapa 2 con el artefacto finalizado.

**Pendiente:** el comando real para lanzar Hermes con el perfil vigente. No se usa Ollama/Qwen, que es histórico.

### Etapa 4: misión importada desde `.plan`

`load_qgroundcontrol_plan(path, context)` (`inputs/qgroundcontrol_adapter.py`), después validación y la etapa 2.

**Pendiente:** elegir la entrada de la demo, porque no hay herramienta MCP de importación (§B, C).

### Etapa 5: segundo dron

Dos opciones:
- **(a)** perfil `two_drones_no_camera` (RTF 0,26) y `simulation_navigation_drone02.json` (`drone_02→v2`);
- **(b)** H2 secuencial con `start_preflight_sequence([...], key, authorization_statement)` (`tools/preflight_sequences.py`). La segunda misión queda ligada a la simulación de la primera (J4).

Es **validación secuencial**, no coordinación simultánea.

### Etapa 6: rover

**Bloqueada.** `OPERATIONAL_ROVER_ENABLED = False` y NO_GO. Necesita resolver los requisitos uno a uno (§B, N/O) antes de
cualquier movimiento. No hay comando de demo autorizable hoy.

### Etapa 7: supervisor multiagente

Hoy: `python -m multiagent.demo --scenario …` (firma verificada en `multiagent/demo.py`). Funciona offline y con
ejecución **simulada**.

**Pendiente:** conectar la ejecución real (`drone_execution_bridge` → puerta y ejecutor) y el LLM vigente.

### Etapa 8: evaluación, métricas y evidencias

`measure.sh`/`rover_sim_metrics` para las métricas, `SHA256SUMS` para la integridad y Opik para las trazas (pendiente
de credenciales).

### Etapa 9: fallo y recuperación segura

Demostrable sin movimiento. Por ejemplo, J4 en vivo:
- `one_drone_no_camera` activo más una misión de `drone_02` debe dar `VEHICLE_NOT_IN_ACTIVE_PROFILE`;
- un STOP entre la readiness y la ejecución debe dar `BLOCKED` sin ejecutar.

### Etapa 10: ejecución integral final

Solo después de las etapas 1–5 y 7, con los requisitos del rover resueltos.

### Orden recomendado por dependencias

1. Etapa 1.
2. Etapas 9 (J4 en vivo, sin movimiento) y 2.
3. Etapas 4 y 3.
4. Etapa 5.
5. Etapa 7.
6. Etapa 8, que se recoge en todas.
7. Etapa 6 cuando el rover tenga el GO.
8. Etapa 10.

## D. Próximos pasos

1. **Tres acciones técnicas prioritarias:**
   - **(1)** Revisión independiente de J4. Después, START de `one_drone_no_camera` con la vinculación en vivo y la etapa 9 sin movimiento.
   - **(2)** Decidir sobre el primer vuelo de `v1` a RTF ≈ 0,4 (abajo) y ejecutar la etapa 1.
   - **(3)** Confirmar la configuración real de Hermes (proveedor y credenciales) para las etapas 2–3.
2. **Lo primero que se puede probar:** la etapa 1 y la etapa 9 (J4 en vivo).
   - **Sobre RTF 0,4:** en el código no hay ningún umbral de RTF para drones. 0,5 era un objetivo provisional de los documentos de experimentos. El único mínimo es `MIN_RTF = 0.3` del rover.
   - Los controles del ejecutor son tiempos reales de 180 s por fase y tolerancias de 1 m y 0,75 m. Con la misión de humo (5 m de altura y unos 3 m de recorrido) cada fase dura pocos segundos simulados, muy por debajo del límite. A RTF 0,4, 180 s reales son unos 72 s simulados.
   - Las métricas a RTF 0,4 salieron `MEASURED` y frescas.
   - **Sin cambiar ningún control, un vuelo corto a RTF 0,4 debería pasarlos.** Los riesgos se detectan así:

     | Riesgo | Cómo se detecta |
     | --- | --- |
     | Tramos largos que superen 180 s reales | `WAYPOINT_TIMEOUT` en el informe |
     | `status` a ~0,9 Hz reales al borde de la frescura de 1 s | Métrica `NOT_ACCREDITED`; no bloquea el vuelo |
     | Inestabilidad | Retrocesos del reloj y «Drained» |
     | Readiness lenta (EKF) | Tiempo agotado a los 180 s |
3. **Necesita cambios de código:**
   - entrada MCP de importación `.plan`, si se quiere en la demo;
   - puente multiagente → ejecutor real;
   - rover, con sus requisitos.
4. **Exige autorización:** todos los START y STOP, la readiness en vivo y cualquier vuelo (AUT-4/5), además de cualquier cambio en `simulation_profiles.py`.
5. **Innecesario o duplicado:**
   - integrar las ramas `feature/hermes-integration`, `natural-language-qgc-plan`, `ardupilot-ros2`, `integration/*` y `rover-sitl-first-motion`, que están sustituidas;
   - seguir recortando el bridge, que no mejoró;
   - el paso de 2,5 ms, rechazado por inestable.

**Rendimiento del host (solo lectura, 12/11):**
- **Verificado:**
  - CPU i9-10980HK, 8 núcleos y 16 hilos;
  - WSL2 y Docker Desktop ven los 16 hilos, el contenedor no tiene límites y no existe `.wslconfig`;
  - 32 GB físicos, ~15,5 GiB en WSL;
  - plan de energía «Equilibrado», con corriente pero la **batería al 14 %**.
- **No verificable desde WSL:** la frecuencia real de la CPU (no hay `cpufreq`; WMI da 2,4 GHz fijos).
- **Hipótesis sin demostrar:** que el plan «Equilibrado» o la batería baja limiten la frecuencia de un solo núcleo, que es lo que limita el hilo de Gazebo.

## Intermitencias pendientes

| Prueba | Fallo observado | Causa probable (sin demostrar) | Estado |
| --- | --- | --- | --- |
| `test_agri_ground_joint::test_lost_admission_reply_is_recovered…` | Aceptación `FAILED` en lugar de `VERIFIED`, una vez en una suite completa | El arnés usa cinemática sintética, pero el ejecutor del rover tiene límites en tiempo real (finalización de 5 s y vigilancia del *worker*), sensibles a la carga | Pendiente. Pasa sola 5 de 5 veces |
| `test_rover_pulse_integration::…[hold_reject]` | `assert 0 == 1` (no se encontró la entrada esperada) una vez en una suite completa | Mismo tipo: actor con tiempo real bajo carga | Pendiente. Pasa sola 5 de 5 veces (8 de 8 parámetros) |

**Reproducción offline del 12/11** (`/home/joelm/TFG/recovery-evidence-2026-11-12-j4/intermittents-under-load*.txt`):
- **Con la CPU saturada** (14 bucles de CPU en 16 hilos), las dos pruebas juntas fallaron en 5 de 10 repeticiones, y después en 2 de 6.
- **En reposo:** 5 de 5 aprobadas.
- **La aserción que falla en `test_rover_pulse_integration`** (parámetros `None`, `identity` y `hold_reject`) espera exactamente **un** comando de velocidad hacia delante. Bajo carga hubo **0**: el actor del rover no tuvo margen de tiempo real y no emitió el pulso. El producto falla **del lado seguro** (sin movimiento). Es la prueba la que depende del tiempo.
- **En la suite completa** sobre el árbol de J4 (`full-suite-2`): 5.495 aprobadas, sin ninguna de las dos intermitencias.

Ninguna toca J4, los perfiles ni el launch. Siguen sin resolver y no se deben considerar arreglados porque pasen
aisladas. La corrección propuesta, sin aplicar: hacer deterministas sus relojes o tiempos límite en el arnés, sin
relajar las aserciones del producto.
