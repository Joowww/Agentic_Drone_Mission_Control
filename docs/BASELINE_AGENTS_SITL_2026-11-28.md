# Baseline: primer sistema multiagente con ejecución en ArduPilot SITL (28/11/2026)

**Referencia:** etiqueta local `baseline/agents-sitl-first-flight-2026-11-28`, objeto `2b711e91a34619acafc6abeb1c303fdca4c956f3`, que apunta al commit `76ef12f99fbc46d19fb826e08739af8a4189c1b5` de la rama `integration/agents-multivehicle-sitl`. La etiqueta no está publicada, y ninguna rama original se ha modificado.

**Hito:** `EXE-240672bc97e8`, misión `SUP-20261128T143626Z-cfd65e71bf`, planificada por Supervisor → DroneAgent ×2 / RoverAgent. Terminó `COMPLETED` con REAL_SITL y `sitl_verify` 22/22.

| Evidencia | Contenido |
|---|---|
| `evaluation/first_agent_sitl_review_20261128/` (91 hashes) | propuestas, delegación, misión revisada |
| `evaluation/first_agent_sitl_flight_20261128/` (23 hashes) | `run.json`, telemetría, aprobaciones, verificación, `REPORT.md` |

**Cadena comprobada (28/11):**
- la misión, el manifiesto (`497b8ba0…`) y el `sha256` de cada `.plan` coinciden entre la fuente de los agentes (`proposal/plan-1`), la misión revisada, las tres aprobaciones y el `run.json` ejecutado;
- las aprobaciones están ligadas a `EXE-240672bc97e8`.

## Qué es cada parte

| Clase | Componentes | Qué decide |
|---|---|---|
| **Agentes heurísticos** (sin LLM) | `graph.Supervisor` (SupervisorAgent), `agents.DroneAgent`, `agents.RoverAgent`, `agent_exchange` (delegación, propuestas, revisiones, memoria por tarea) | división en sectores, asignación a drones, orden de la ruta terrestre (`MIN_MAX_LEG`), coordinación temporal aire-tierra, peticiones de revisión y replanificación ante fallos (`availability_overrides`) |
| **Validadores deterministas** (sin modelo) | `scenario.reconcile`, verificadores QGC y `validate_global`, `rover_export.verify_rover_plan`, `plan_dispatch` (perfil `SITL_NATIVE`), `executor_preparation` (reconstrucción byte a byte), `approval.check` y `multi_vehicle.check_approval` (modo según el backend), `supersede`, `admission.check`, `completion.assess_copter_execution`, `sitl_verify` | si un plan es válido, si una aprobación vale para este plan, backend y ejecución, si un vehículo puede admitirse con observaciones vivas, y si una ejecución se considera completada |
| **Ejecución MAVLink** | `multi_vehicle.run_mission` (coordinador, dependencias, `Router` por SYSID), `sitl_mavlink_adapter` (heartbeat, GUIDED, ARM, despegue, waypoints, `DO_CHANGE_SPEED`, LAND, desarme; solo lee parámetros), `sitl_run`, `tools/multivehicle_sitl/*.sh`, ArduPilot SITL (física, failsafes) | los comandos a los autopilotos. Los agentes nunca envían MAVLink |

## Reproducir la demo

Se ejecuta desde el worktree de la rama, con el `.venv` del proyecto.

**Sin SITL**, en una carpeta nueva por ejecución:

```bash
.venv/bin/python -m multiagent.supervisor.agents_sitl --out /tmp/demo-a --mode SIMULATED_ADAPTERS --scenario nominal
```

Otras variantes:
- `--scenario route-fault` y `--scenario execution-fault`;
- `--mode OFFLINE_VALIDATION`;
- `--mode REPLAY`.

**En SITL nativo**, que solo debe ejecutarse con una revisión y unas aprobaciones nuevas:

1. Prepara la misión: `.venv/bin/python -m multiagent.supervisor.agents_sitl --out /tmp/demo-r --mode REAL_SITL`. Esta orden indica el `execution_id`.
2. Con `export OUT=$HOME/tfg-multivehicle-demo-runs EXECUTION_ID=<id>`, ejecuta `bash tools/multivehicle_sitl/demo.sh /tmp/demo-r/real-sitl-mission <operador>`. Imprime los tres comandos `approve --mode OPERATIONAL` y no arranca nada.
3. El operador ejecuta esos tres comandos.
4. Repite el mismo `demo.sh`. Arranca SITL aislado, vuela una vez, lo para y verifica.

El procedimiento completo, con los criterios GO / NO-GO, está en `evaluation/first_agent_sitl_review_20261128/REVIEW.md`.

## Ver el replay sin arrancar SITL

**Visor de la ejecución registrada.** Es de solo lectura. El visor busca la misión planificada en `TFG_SUPERVISOR_OUT/<mission_id>`:

```bash
mkdir -p /tmp/viewer-missions && cp -r evaluation/first_agent_sitl_review_20261128/proposal/real-sitl-mission /tmp/viewer-missions/SUP-20261128T143626Z-cfd65e71bf
```

```bash
TFG_SUPERVISOR_OUT=/tmp/viewer-missions TFG_MULTI_VEHICLE_RUNS=evaluation/first_agent_sitl_flight_20261128/runs PYTHONPATH=. .venv/bin/python -m webapp.server --port 8765
```

Abre `http://127.0.0.1:8765/` y selecciona `SUP-20261128T143626Z-cfd65e71bf__EXE-240672bc97e8`. Muestra las rutas planificadas, las trayectorias ejecutadas, el detalle por vehículo, el aislamiento y el informe. Lo he comprobado el 28/11 vía `/api/missions/<id>`.

**Retroalimentación a los agentes desde evidencia registrada.** `--mode REPLAY` liga por hash de plan la ejecución registrada `EXE-d068372b60b9`, que tiene planes idénticos, la verifica y la entrega a los especialistas como `RECORDED_SITL`. Nunca la presenta como una ejecución nueva.

## Baseline de pruebas (en `76ef12f99`)

| Batería | Resultado |
|---|---|
| Focalizada en la etiqueta: agentes, preparación, contratos, seguridad, extremo a extremo, supervisor, coordinador, adaptadores, verificación, visor, política (35 archivos) | **548 pasan, 4 omitidas** (inferencia remota sin credenciales), 0 fallos, 2 min 29 s. Salida: `/home/joelm/TFG/test_runs/baseline_agents_sitl_76ef12f99.txt` |
| Regresión proporcional en `454df0ce2` (129 archivos) | 2493 pasan, 34 omitidas, 0 fallos. Desde entonces solo cambiaron `run_mission.sh`, `demo.sh` y las órdenes de aprobación de `agents_sitl` (cubiertas arriba) |
| Batería completa en un clon limpio del ejecutor (`835702e64`, ensayo de la democión) | 6178 pasan, 812 omitidas, 0 fallos |

Políticas: `PASSIVE_SCOPE_POLICY_ENABLED = False` (`af8d7214…`), y `SITL_TRIAL_POLICY_ENABLED` y `OPERATIONAL_ROVER_ENABLED` en `False`.

## Limitaciones conocidas

- **Sin inferencia LLM.** Los agentes son deterministas y heurísticos. La interfaz `providers.model_intent` → `Supervisor.plan(model_intent=…)` existe, pero no está conectada a este flujo.
- **Sin geometría nueva.** El vuelo usó la misma geometría que `EXE-d068372b60b9`, con planes idénticos byte a byte: valida la cadena de agentes, autorización y admisión.
- **Solo SITL.** Física de ArduPilot SITL, sin Gazebo ni hardware.
- **Aprobaciones no autenticadas.** El sistema confía en el usuario local y en el grupo `docker`. La firma (`tools/signed_policy_authorization.py`) es experimental y no está conectada.
- **Preparación offline limitada a 2+1.** Solo admite flotas de 2 drones y 1 rover: la misión replanificada tras perder un dron se valida con el dispatcher y queda pendiente de una nueva autorización.
- **Dependencia más estricta que el manifiesto.** El coordinador libera el rover tras **ambos** drones, aunque el manifiesto solo exige `drone_02`.
- **El visor necesita la misión en `TFG_SUPERVISOR_OUT`.**
- **Sellos históricos.** Ocho sellos de `evaluation/` no verifican desde antes de este trabajo (artefactos no versionados y una hoja de revisión del 24/10). Se conservan sin cambios.

## Cierre

Esta fase queda cerrada en la referencia anterior. El siguiente desarrollo es integrar inferencia LLM real con los agentes y evaluarla científicamente.
