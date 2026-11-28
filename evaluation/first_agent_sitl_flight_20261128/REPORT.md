# Primera misión planificada por Supervisor → DroneAgent / RoverAgent, ejecutada en ArduPilot SITL nativo (28/11/2026)

**Resultado: `COMPLETED` (REAL_SITL).** Se cumplen los siete criterios de éxito acordados. Ha sido una única ejecución,
sin reintentos.

| Dato | Valor |
|---|---|
| Misión | `SUP-20261128T143626Z-cfd65e71bf` (manifiesto `497b8ba09deaa4993b9377675d1fd2c772073ad37aedbfefe3c609593b15a240`) |
| Ejecución | `EXE-240672bc97e8` (14:43:09Z → 14:45:20Z) |
| Código | rama `integration/agents-multivehicle-sitl`, `811183fb86731380f7d21af7db46f344833237ec`, worktree limpio |
| Revisión previa | `evaluation/first_agent_sitl_review_20261128/`: propuestas y delegación de los agentes en `proposal/`, hechos en `facts.json` |
| Backend | `ARDUPILOT_SITL_NATIVE_ISOLATED`, acreditación `{"backend": "ARDUPILOT_SITL", "network_interfaces": ["lo"]}` |

## GO / NO-GO (14:42Z)

Las cinco condiciones se cumplieron:

1. No había un contenedor SITL previo y Docker 29.9.3 respondía.
2. Worktree limpio, `PASSIVE_SCOPE_POLICY_ENABLED = False`, sello del paquete verificado y copia de trabajo idéntica a
   la misión revisada (salvo `approvals/`).
3. Las tres aprobaciones `OPERATOR_CLI` las registró Joel desde su terminal, y sus `approval_id` coinciden con los que
   comunicó. Pasaron `check_approval(backend="REAL_SITL")` sin errores; eran válidas hasta las 15:10:59Z, con sesión
   `EXE-240672bc97e8`.
4. Al arrancar: `network: none; interfaces: lo`. No había dispositivos serie ni `--device`.
5. Recursos: 16 CPU, 14 GB libres y carga 0,5. `FS_GCS_ENABLE 1` en los tres vehículos, sin escrituras de parámetros.

## Criterios de éxito

| Criterio | Resultado |
|---|---|
| `run.json` `COMPLETED` y backend REAL_SITL | `global` `COMPLETED`, `data_kind` `REAL_SITL`, modo de aprobación `OPERATIONAL`, 206 comandos entregados y 0 rechazados |
| Admisiones válidas | `ADMISSION_OBSERVATION` en vivo (`LIVE_MAVLINK_BOUND_LINK`) con `problems: []` en los tres. SYSID 1/2/3, desarmados, GPS fix 6 y `FS_GCS_ENABLE` 1. El rover reutilizó su pre-admisión de solo lectura (`ADMISSION_REUSED`) |
| Drones completan y quedan desarmados | ambos `COMPLETED` y `CONFIRMED_OBSERVATIONS`, con la secuencia GUIDED → armado → LAND → desarmado («SIM Hit ground at 0,50 m/s», «Disarming motors») |
| Rover después de ambos | `RESULT` de `drone_02` a las 14:44:39.938Z; `APPROVAL_ACCEPTED`/`EXECUTE` del rover a las 14:44:39.940Z. Secuencia GUIDED → armado → HOLD → desarmado |
| Ninguna velocidad supera su límite | `speed_compliance` `WITHIN_LIMIT` en los tres (abajo) |
| `sitl_verify` | 22/22 en el momento de la ejecución, y 22/22 de nuevo desde la copia del repositorio |
| Planes ejecutados = aprobados | `44210be1876e…`, `5c605392f294…` y `89415a0e1cac…`, iguales en `run.json`, en las aprobaciones y en el manifiesto revisado |

Además:
- Las tres aprobaciones se consumieron una sola vez: están en `.approval-claims`.
- No hubo modo RTL ni ningún texto de failsafe.
- Los mensajes «DDS: No ping response» son del cliente ROS 2 de ArduPilot, que esta ruta no usa.

## Velocidad y trayectoria

Velocidad máxima por tramo (EKF), frente al límite del plan, con consigna al 90 %:

| Vehículo | Límite | Consigna | Máxima por tramo | Distancia más cercana a cada waypoint (alcanzados) |
|---|---|---|---|---|
| `drone_01` | 3,333 m/s | 3,0 | 3,02 / 2,97 / 3,11 | 0,88 / 0,72 m; LAND 0,66 m |
| `drone_02` | 2,778 m/s | 2,5 | 2,50 / 2,55 / 2,55 | 0,74 / 0,81 m; LAND 0,76 m |
| `rover_01` | 0,5 m/s | 0,45 | 0,44 / 0,44 / 0,44 | 0,59 / 0,58 / 0,60 m |

Las trayectorias planificadas y ejecutadas (muestras en `runs/…/<v>.trace.jsonl` y `telemetry/…/<v>.tlog`) se ven con el
visor:

```bash
TFG_MULTI_VEHICLE_RUNS=evaluation/first_agent_sitl_flight_20261128/runs .venv/bin/python -m webapp.server --port 8765
```

## Evidencias

- **Decisiones:** `runs/…/run.json`, con decisiones, aprobaciones aceptadas, dependencias, resultados y `evidence_sha256` por vehículo.
- **Trazas:** `runs/…/*.trace.jsonl` y `observability/`.
- **Telemetría:** `telemetry/EXE-240672bc97e8/`, con el `tlog` MAVLink, `events.jsonl` (observaciones en vivo, modos, `LANDED_STATE`, waypoints) y el informe de finalización de cada dron.
- **Aprobaciones:** `approvals/`, las tres de Joel.
- **Registros de la ejecución:** `demo.log`, `verify-at-run-time.json` y `verify-from-repository-copy.json`.
- **Sello:** `SHA256SUMS` cubre todo lo anterior.

## Qué aporta al TFG

**Es la primera vez que la cadena completa funciona de extremo a extremo sobre autopilotos ArduPilot reales en SITL:**
petición → SupervisorAgent → DroneAgent ×2 / RoverAgent (delegación y propuestas registradas) → revalidación →
aprobación de operador por vehículo, ligada al plan y a la ejecución → admisión con observaciones vivas → coordinador
con dependencias → MAVLink → evidencias verificables.

Hasta ahora, los planes de los agentes solo se habían ejecutado con el adaptador determinista o comparado contra un
vuelo anterior. Aquí la autorización operativa y la admisión en vivo se ejercen de verdad, y el resultado se demuestra
con evidencia de ejecución, no con la corrección del plan.

**Límites:**
- La geometría es la misma que la de `EXE-d068372b60b9` (planes idénticos byte a byte). El vuelo valida la cadena de agentes, autorización y admisión, no una geometría nueva.
- Es simulación: física de ArduPilot SITL, sin Gazebo ni hardware.
- Las aprobaciones no están autenticadas; el sistema confía en el usuario local y en Docker.
- La planificación es determinista y heurística, sin inferencia LLM.
