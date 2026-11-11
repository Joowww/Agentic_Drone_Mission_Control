# Recuperación del lifecycle y primera ejecución de `two_drones` (11/11/2026)

Procedimiento **preparado y no ejecutado**. Nada de este documento autoriza operaciones: cada paso marcado
`AUT-n` necesita una autorización nueva y explícita de Joel en ese momento. Las autorizaciones del 03/11 no valen.

## 1. Diagnóstico del bloqueo

`diagnostic-precheck` (11/11, solo lectura): `BLOCKED`, «Current environment is STOPPED; no complete recovery
inventory» (`tools/rover_xrce_trace/present_recovery.py:39`, llamado desde `tools/simulation_lifecycle.py`, admisión de
`start`/`restart` de cualquier perfil distinto de `rover_only` mientras exista la sesión diagnóstica `891dab60`).

**No es un defecto del lifecycle.** Es el caso previsto por `HOST_BOOT_RECOVERY_SUCCESSOR_V1`: el contenedor
`0274e4fd…` se detuvo con código 255 el 07/11 a las 08:35 UTC (apagado de WSL) y el host arrancó de nuevo
(`eb037bb3…`). La revisión del presente necesita el contenedor ACTIVO para inventariarlo, y la cadena de disposición
está ligada al arranque del host y a la ejecución del contenedor anteriores.

Comprobado offline el 11/11, sin escribir nada:

| Comprobación | Resultado |
| --- | --- |
| Cadena `891dab60` | `92f270fe` → `8815a1f4` (arranque) → `ba52eb7e` (pines) → `0100eb54` (lector de recursos), `DISPOSED_DIAGNOSTICALLY_INCOMPLETE`, verificada por `ProjectDisposition.query()` |
| 10 pines de lectura de la punta `0100eb54` | Idénticos byte a byte al código de esta rama |
| Identidad persistente (motor Docker, contenedor, imagen, nombre, creación) | Idéntica a la registrada |
| `host_time_namespace` | `time:[4026531834]`, igual que en la cadena |
| `resource_scope` y los 7 archivos de configuración del SDK (montados desde `~/TFG/ardupilot_ros2_ws`) | Idénticos; el *launch* instalado coincide con `simulation/ros2_gazebo/launch/tfg_demo.launch.py` |
| Estado retenido en el contenedor (`docker cp`, solo lectura) | Solo el puntero `/tmp/tfg_demo.diagnostic.json`; sin `tfg_demo.processes.json` ni `tfg_demo.pid`. Puntero, `selection.json`, `launch.json` y `capture/monitor.json` iguales a los registros |
| Último lifecycle | STOP de `rover_only` `bcdf3cdd…` `FINISHED` el 04/11: el simulador estaba parado al caer WSL |
| `protected_session_state()` | Sin sesiones pasivas; diagnóstica `CLOSED`; sin restricciones ni reservas |
| `_successor_link(punta, candidato)` con solo `BOOT_FIELDS` cambiados | Aceptado como `HOST_BOOT_RECOVERY_SUCCESSOR_V1`; un cambio de `host_time_namespace` o `resource_scope` se rechaza |
| Entrada del contenedor | `Tty=true`, `OpenStdin=true`, `/ros_entrypoint.sh bash`, sin política de reinicio: `docker start` solo deja `bash` |

Lo que solo se puede comprobar con el contenedor en marcha: que dentro no haya procesos propios, ambiguos ni agentes,
que los 10 puertos protegidos estén libres en su espacio de red y que la lectura quepa en la ventana de 3 s.

## 2. Secuencia exacta

Todo desde `/home/joelm/TFG/Agentic_Drone_Mission_Control` (nunca desde un *worktree*: los *locks* dependen del
*checkout*), sin envoltorios (`timeout`, `env`, `nohup`) y sin cambiar de commit entre pasos: los pines incluyen el
código. Cada salida se guarda en un directorio de evidencia nuevo.

**R0. Estado previo (solo lectura).**
```bash
git rev-parse HEAD; git status --short
docker inspect 0274e4fd856ab21e888a1820ea3867f2e2ec8641e0cb39c4658d8f01f9fcd30f --format '{{.State.Status}} {{.State.StartedAt}}'
.venv/bin/python -m tools.rover_xrce_trace.historical_disposition diagnostic-precheck
```
Esperado: `exited`, y `BLOCKED` con el motivo del §1. Sin procesos de rol en el host (`pgrep -af "tools\.(simulation_lifecycle|virtual_preflight_worker|preflight_sequence_worker|simulation_mission_executor|rover_ground_executor|rover_identity_worker)"` vacío).

**R1 — `AUT-1`: arrancar el contenedor exacto** (solo el contenedor; ni Gazebo, ni SITL, ni lifecycle).
```bash
docker start 0274e4fd856ab21e888a1820ea3867f2e2ec8641e0cb39c4658d8f01f9fcd30f
docker top 0274e4fd856ab21e888a1820ea3867f2e2ec8641e0cb39c4658d8f01f9fcd30f
```
Esperado: `running` con un `StartedAt` nuevo y solo `bash`. Si hay cualquier otro proceso: parar y revisar, sin
seguir.

**R2. Revisión en seco del sucesor (solo lectura).**
```bash
.venv/bin/python -m tools.rover_xrce_trace.historical_disposition dry-run-successor --owner 891dab60-75f4-4008-b63d-2623ca5221a4
```
Esperado: `DRY_RUN_ELIGIBLE`; `scope.consumer_revision.protocol` = `HOST_BOOT_RECOVERY_SUCCESSOR_V1`; `boot_transition`
de `fd538729…`/`2026-11-03T09:44:02.9887145Z` a `eb037bb3…` y el `StartedAt` nuevo; todas las condiciones `true`.
Anotar `scope_sha256` (= `S`). Si sale `BLOCKED`:
- «Successor review expired» (ventana de 3 s, típico en el primer `docker exec`): repetir R2;
- `RELEVANT_LOCAL_ENDPOINT_OCCUPIED`: esperar 60 s (TIME_WAIT) y repetir;
- cualquier otro motivo: parar e informar.

**R3 — `AUT-2`: aplicar el sucesor.** Joel envía en su propio mensaje el texto exacto
`AUTHORIZE_DIAGNOSTIC_DISPOSITION 891dab60-75f4-4008-b63d-2623ca5221a4 <S>` y se ejecuta una sola vez:
```bash
.venv/bin/python -m tools.rover_xrce_trace.historical_disposition apply-successor-reviewed --owner 891dab60-75f4-4008-b63d-2623ca5221a4 --scope-sha256 <S> --authorization "AUTHORIZE_DIAGNOSTIC_DISPOSITION 891dab60-75f4-4008-b63d-2623ca5221a4 <S>"
```
Solo escribe `missions/generated/historical_dispositions/891dab60…/revisions/<S>/`; el resto de la cadena no cambia
(registrar sus sha256 antes y después). Si cambia algo entre R2 y R3, el apply falla sin escribir: volver a R2 y
pedir una autorización nueva para el `S` nuevo.

**R4. Comprobación (solo lectura).**
```bash
.venv/bin/python -m tools.rover_xrce_trace.historical_disposition diagnostic-precheck
.venv/bin/python -m tools.rover_xrce_trace.historical_disposition query --owner 891dab60-75f4-4008-b63d-2623ca5221a4
```
Esperado: `SATISFIED`, `disposition_consumed: true`, `scope_changed_fields: []`, y la cadena terminada en `<S>`.

**Validez:** solo para esta ejecución del contenedor y este arranque del host. `docker stop`, `wsl --shutdown` o un
reinicio de Windows exigen repetir R1–R4 con autorizaciones nuevas.

## 3. Primera ejecución de `two_drones`

| Paso | Autorización | Comando / acción | Aceptación |
| --- | --- | --- | --- |
| S1 | `AUT-3`: una apertura `two_drones` sin GUI | `.venv/bin/python -m tools.simulation_lifecycle start --headless --profile two_drones` | `SUCCESS`, operación `FINISHED`, sin lease restante |
| S2 | — (lectura) | `.venv/bin/python -c "import json;from tools.simulation_status import check_simulation_ready as c;print(json.dumps(c()))"`; `docker top`; `ros2 topic list` dentro del contenedor | `READY`; `gz sim`, 2 `arducopter`, 1 `micro_ros_agent udp4 2019`, *bridges* de `drone1`/`drone2`; `/ap/v1` y `/ap/v2` sin `/ap/v3`; `armed=false` |
| S3 | — (lectura) | `.venv/bin/python -m tools.rover_sim_metrics 0274e4fd856ab21e888a1820ea3867f2e2ec8641e0cb39c4658d8f01f9fcd30f --lifecycle-id <owner de S1> --vehicle drone_01 --window-s 20` y lo mismo con `drone_02` | Métricas del §4 en reposo |
| S4 | `AUT-4`: una misión de `drone_01` | `start_virtual_preflight("missions/examples/simulation_navigation_smoke.json", "w1-two-drones-v1-r01")` de `tools.virtual_preflight_jobs`, y consultar con `get_virtual_preflight` hasta el final | Informe `PASSED` del grafo (validación, readiness, compatibilidad, ejecución, análisis) |
| S5 | `AUT-5`: una misión de `drone_02`, solo si S4 pasó | `start_virtual_preflight("missions/examples/simulation_navigation_drone02.json", "w1-two-drones-v2-r01")` | Igual que S4 |
| S6 | — (lectura) | `status` y `geopose` de ambos | `armed=false`, `flying=false`, pose a ≤1 m del punto de despegue |
| S7 | `AUT-6`: cierre protegido | `.venv/bin/python -m tools.simulation_lifecycle stop --profile two_drones` | `SUCCESS`, `remaining: []`; `v1`/`v2`/`v3` libres |
| S8 | — (lectura) | `docker top`; esperar 60 s y `diagnostic-precheck` | Sin procesos de simulación (el `ros2-daemon` desacoplado es residual conocido); precheck `SATISFIED` |

`AUT-3` a `AUT-6` pueden darse en un único mensaje con el alcance exacto de la tabla, sin reintentos. Un resultado
`UNCONFIRMED`, `ERROR` o desconocido detiene la secuencia; nunca se repara reintentando ni con `docker stop`.

**Antes de S1 (decisión de Joel, fuera del proyecto):** en el host corren `kind-control-plane` (~14 % CPU, 2 GiB),
`elasticsearch`, `odoo18`, `postgres` y `mongodb1`. No comparten red con el contenedor, pero compiten por CPU. Con tres
vehículos sin GUI se midió un RTF de 0,017 el 03/11. Conviene pararlos antes de medir.

Esto es una validación **secuencial** de cada dron y no demuestra coordinación conjunta. El vuelo simultáneo queda para
la semana 2.

## 4. Métricas de aceptación

Una misión no se acepta por un ACK ni por una publicación ROS 2. El ejecutor
(`tools/simulation_mission_executor.py`) solo da un punto por alcanzado con una pose `geopose/filtered` nueva dentro de
la tolerancia, y el aterrizaje con `armed=false` y `flying=false` más la pose.

| Métrica | Fuente | Criterio |
| --- | --- | --- |
| Despegue | `report.json` del prevuelo | Error de altura ≤ 0,75 m respecto a la objetivo |
| Cada waypoint | Muestras del ejecutor | Horizontal ≤ 1,0 m y altura ≤ 0,75 m, con la pose del momento |
| Desplazamiento | Pose inicial frente a pose en cada waypoint | Distancia medida coherente con la planificada (WP1 a ~3 m al norte del despegue) |
| Regreso y aterrizaje | Muestras finales | ≤ 1,0 m del despegue, `landed=true`, `armed=false` |
| Duración por misión | Marcas del informe | Registrada; H2 tardó unos 4 min por dron con GUI |
| RTF | `rover_sim_metrics` (reloj de Gazebo y de ArduPilot frente al reloj del host) | Registrado en reposo y durante el vuelo; < 0,5 se anota como limitación |
| Edad y frecuencia de la telemetría | Ídem (`status`, `navsat`, `odometry`) | Flujos frescos, marcas estrictamente crecientes |
| CPU y memoria | `docker stats` en la misma muestra | Registradas |
| Cierre | Operación de STOP y `docker top` | `remaining: []`, sin reservas ni lease |

## 5. Pendiente después

- Vuelo simultáneo de los dos drones (el camino H2 los ejecuta uno detrás de otro).
- `two_drones_rover`, cuando el rover cumpla sus requisitos ([rover-package-review-2026-11-09.md](rover-package-review-2026-11-09.md) §6).
