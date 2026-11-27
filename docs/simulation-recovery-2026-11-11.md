# Recuperación del lifecycle y primera ejecución de `two_drones` (11/11/2026)

Procedimiento **preparado y no ejecutado**. Nada de este documento autoriza operaciones: cada paso marcado
`AUT-n` necesita una autorización nueva y explícita de Joel en ese momento. Las autorizaciones del 03/11 no valen.
Corregido el 11/11 tras la revisión independiente: §2.1, R0, R1 y R3.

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

Todo desde `/home/joelm/TFG/Agentic_Drone_Mission_Control`, nunca desde un *worktree*: los *locks* dependen del
*checkout*. Sin envoltorios (`timeout`, `env`, `nohup`). Sin cambiar de commit entre R0 y R4, porque los pines
incluyen el código. Cada salida se guarda en un directorio de evidencia nuevo.

### 2.1 Qué invalida la recuperación y qué no

| Hecho | Efecto |
| --- | --- |
| Pausar entre pasos sin ejecutar nada (también suspender el portátil) | Ninguno: el arranque del host y el `StartedAt` del contenedor no cambian |
| Apagado de WSL (`wsl --shutdown`, reinicio de Windows) | Arranque de host nuevo: hace falta otro sucesor de arranque, con R0–R4 y una AUT-1 y una AUT-2 nuevas |
| `docker stop`/`start`, salir de Docker Desktop o reiniciarlo, o cualquier parada del contenedor **dentro del mismo arranque del host** | `StartedAt` cambia y `host_boot_id` no. Comprobado con `_successor_link`: el protocolo lo rechaza con «Successor changes scope beyond the permitted reader pin». **No basta con repetir R1–R4.** Después de R3 el precheck queda `BLOCKED` sin una vía revisada: hace falta un protocolo nuevo, revisado y autorizado, o un arranque de host nuevo, que a su vez exige un sucesor nuevo. Entre R1 y R4, y después, no se para el contenedor ni Docker Desktop |
| Cambiar alguno de los 10 lectores fijados o la configuración del SDK | El sucesor de arranque se rechaza. Hace falta una revisión de pines aparte |

### 2.2 Pasos

**R0. Comprobación justo antes de AUT-1 (solo lectura).** Cada valor debe coincidir; si alguno no coincide, no se pide
AUT-1.

```bash
cd /home/joelm/TFG/Agentic_Drone_Mission_Control
git rev-parse --show-toplevel HEAD; git status --short   # el checkout principal, el commit revisado y sin cambios
cat /proc/sys/kernel/random/boot_id                       # anotar; distinto de fd538729-f4ea-4193-a6a3-f5f000fdd14b
docker info --format '{{json .ID}}'                       # "2c4ad774-b7c7-4d26-ba0e-690fb9d0ff99"
docker inspect 0274e4fd856ab21e888a1820ea3867f2e2ec8641e0cb39c4658d8f01f9fcd30f --format '{{.Name}} {{.Image}} {{.Created}} {{.State.Status}} {{.State.StartedAt}}'
.venv/bin/python -m tools.rover_xrce_trace.historical_disposition diagnostic-precheck
.venv/bin/python -m tools.rover_xrce_trace.historical_disposition query --owner 891dab60-75f4-4008-b63d-2623ca5221a4
.venv/bin/python -c "from tools import simulation_lifecycle as l, vehicle_execution_lock as k; s=l.protected_session_state(); print(s['passive_open'], s['diagnostic']['state'], k.restriction())"
ls missions/generated/vehicle_locks
pgrep -af "tools\.(simulation_lifecycle|virtual_preflight_worker|preflight_sequence_worker|simulation_mission_executor|rover_ground_executor|rover_identity_worker)"
```

| Dato | Valor esperado |
| --- | --- |
| Contenedor | `/tfg-ardupilot-gazebo`, imagen `sha256:5d5de3c69e2a…3d66`, creado `2026-10-02T07:28:34.87176229Z`, `exited`, último `StartedAt` `2026-11-03T09:44:02.9887145Z` |
| Precheck | `BLOCKED`, «Current environment is STOPPED; no complete recovery inventory» |
| Cadena | `DISPOSED_DIAGNOSTICALLY_INCOMPLETE`, punta `0100eb54…` |
| Sesiones protegidas | `[] CLOSED None`: sin sesión pasiva, diagnóstica cerrada y sin restricción |
| `vehicle_locks` | Solo `history`, `registry.lock` y `v1.execution.lock`; sin `lifecycle.json` ni reservas |
| Procesos de rol en el host | Ninguno (`pgrep` vacío) |
| Pines | Los 10 de `present_recovery.reader_hashes()` iguales a los de la punta (§1) |

**R1 — `AUT-1`: arrancar el contenedor exacto.** Solo el contenedor: ni Gazebo, ni SITL, ni lifecycle.
```bash
docker start 0274e4fd856ab21e888a1820ea3867f2e2ec8641e0cb39c4658d8f01f9fcd30f
docker inspect 0274e4fd856ab21e888a1820ea3867f2e2ec8641e0cb39c4658d8f01f9fcd30f --format '{{.State.Status}} {{.State.StartedAt}} {{.State.Pid}}'
docker top 0274e4fd856ab21e888a1820ea3867f2e2ec8641e0cb39c4658d8f01f9fcd30f -eo pid,ppid,comm,args
```
Esperado: `running` con un `StartedAt` nuevo y **exactamente un proceso**, `bash`, que es el `exec bash` de
`/ros_entrypoint.sh`.

Espera acotada (aclaración de la revisión técnica asistida del 11/11, `R1_ACCEPTABLE_WITH_DOCUMENTED_EXCEPTION`): justo después de
`docker start`, el entrypoint puede seguir cargando ROS Humble. Se repite `docker top` cada 0,5 s durante un máximo de
15 s **solo mientras** los procesos sean exactamente `/bin/bash /ros_entrypoint.sh bash` en el PID principal y, como
hijo suyo, `/usr/bin/python3 /opt/ros/humble/_local_setup_util.py sh bash`. R1 se cumple cuando queda un único `bash`
en el PID principal, con el mismo `StartedAt` y `RestartCount=0`. Un proceso distinto, o agotar los 15 s, bloquea igual
que antes. Cualquier otro proceso (`gz`, `arducopter`, `ardurover`, `micro_ros_agent`, `ros2`, `python3`,
`parameter_bridge`…) o más de uno: **no se continúa**. No se ejecuta R2, no se intenta pararlo ni repararlo, y se
informa con la salida de `docker top`. Parar el contenedor en ese punto también exigiría su propia autorización y
no recupera nada (§2.1).

**R2. Revisión en seco del sucesor (solo lectura).**
```bash
.venv/bin/python -m tools.rover_xrce_trace.historical_disposition dry-run-successor --owner 891dab60-75f4-4008-b63d-2623ca5221a4
```
Esperado:
- `DRY_RUN_ELIGIBLE`;
- `scope.consumer_revision.protocol` = `HOST_BOOT_RECOVERY_SUCCESSOR_V1`;
- `boot_transition` de `fd538729…`/`2026-11-03T09:44:02.9887145Z` al arranque actual y al `StartedAt` de R1;
- todas las condiciones `true`.

Anotar `scope_sha256` (= `S`). Si sale `BLOCKED`, la revisión no escribe nada:
- «Successor review expired» (ventana de 3 s, típico en el primer `docker exec`): repetir R2;
- `RELEVANT_LOCAL_ENDPOINT_OCCUPIED`: esperar 60 s (TIME_WAIT) y repetir;
- cualquier otro motivo: parar e informar, sin AUT-2.

**R3 — `AUT-2`: aplicar el sucesor.** Joel envía en su propio mensaje el texto exacto
`AUTHORIZE_DIAGNOSTIC_DISPOSITION 891dab60-75f4-4008-b63d-2623ca5221a4 <S>`. Se ejecuta **una sola vez**:
```bash
sha256sum missions/generated/historical_dispositions/891dab60-75f4-4008-b63d-2623ca5221a4/intent.json missions/generated/historical_dispositions/891dab60-75f4-4008-b63d-2623ca5221a4/originals.json missions/generated/historical_dispositions/891dab60-75f4-4008-b63d-2623ca5221a4/revisions/*/*.json
.venv/bin/python -m tools.rover_xrce_trace.historical_disposition apply-successor-reviewed --owner 891dab60-75f4-4008-b63d-2623ca5221a4 --scope-sha256 <S> --authorization "AUTHORIZE_DIAGNOSTIC_DISPOSITION 891dab60-75f4-4008-b63d-2623ca5221a4 <S>"
```
El apply revalida dos veces bajo los *locks* y solo escribe `revisions/<S>/`. Resultados posibles:
- **Error antes de escribir** (por ejemplo, «Successor scope changed or current observation invalid»): no hay efectos. Se vuelve a R2; un `S` distinto necesita una AUT-2 nueva, porque la anterior no sirve.
- **Resultado perdido** (terminal cerrado, salida cortada): no se repite el apply. Se ejecuta el `query` de R4. Si la cadena termina en `<S>`, está aplicado; un segundo apply con el mismo `S` solo consultaría, pero no hace falta.
- **Persistencia incierta** (`persistence_failed`, «Successor persistence uncertain», `revisions/<S>/` sin `intent.json` final): `query` devuelve `APPLYING_UNCONFIRMED` para toda la cadena y el precheck queda `BLOCKED`. Comprobado sobre una copia en `/tmp`. **No se reintenta, ni se borra ni se edita `revisions/<S>/`**: el código no tiene vía de reparación y el apply se niega a repetir («no replay»). Se conservan los bytes y los hashes anteriores y posteriores, y la resolución necesita una revisión aparte.

**R4. Comprobación (solo lectura).**
```bash
.venv/bin/python -m tools.rover_xrce_trace.historical_disposition diagnostic-precheck
.venv/bin/python -m tools.rover_xrce_trace.historical_disposition query --owner 891dab60-75f4-4008-b63d-2623ca5221a4
sha256sum missions/generated/historical_dispositions/891dab60-75f4-4008-b63d-2623ca5221a4/intent.json missions/generated/historical_dispositions/891dab60-75f4-4008-b63d-2623ca5221a4/originals.json missions/generated/historical_dispositions/891dab60-75f4-4008-b63d-2623ca5221a4/revisions/*/*.json
```
Esperado:
- `SATISFIED`, `disposition_consumed: true`, `scope_changed_fields: []`;
- la cadena termina en `<S>`;
- los hashes de los registros anteriores no cambian.

**Estados inciertos en general.** Ante un `UNCONFIRMED`, un `UNKNOWN` o un `lifecycle.json` que queda tras un START o un
STOP: no se repite el comando, no se usa `docker stop` y no se borra ningún registro. Se ejecuta solo la inspección
de solo lectura que corresponda (`simulation_lifecycle inspect-start-close`, `inspect_execution_reconciliation`), y
su aplicación necesita una autorización nueva.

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
| Acreditación de cada muestra | `rover_sim_metrics --vehicle drone_01\|drone_02` (esquema `/3`) | `accreditation: MEASURED`: topics, publicadores (`ap_vN` en `/`, `ros_gz_bridge` en `/droneN`) y `vehicle_type 2` del dron declarado, ligado al perfil del START. Un `NOT_ACCREDITED` no cuenta como medida |
| RTF | Reloj de Gazebo del vehículo (`/droneN/clock`) frente al reloj del host | Registrado en reposo y durante el vuelo. Un retroceso o reinicio del reloj lo invalida. Por debajo de 0,5 se anota como limitación |
| Edad de la telemetría | `status`, `navsat` y `odometry` | Recepción ≤ 1 s de reloj del host y origen ≤ 1 s simulado frente a un reloj fresco del mismo dominio; sellos válidos y sin retrocesos |
| CPU y memoria | `docker stats` en la misma muestra (`container_load`) | Registradas como carga de **todo el contenedor** (Gazebo, los dos SITL y los agentes), nunca por dron |
| Cierre | Operación de STOP y `docker top` | `remaining: []`, sin reservas ni lease |

## 4.1 Ejecución del 11/11

R0–R4 se ejecutaron el 11/11 con el commit `b9de6a352`. Las salidas y sus hashes están fuera del repositorio, en
`/home/joelm/TFG/recovery-evidence-2026-11-11/` (`SHA256SUMS`).

- R1 (AUT-1, 15:19:48Z): nuevo `StartedAt` `2026-11-11T15:19:48.814402903Z`, PID 74613. La primera captura mostró el
  entrypoint cargando ROS; la segunda, a +9 s, un único `bash`. La revisión técnica asistida lo recogió como excepción documentada, que se
  convirtió en la espera acotada de R1.
- R2 (15:34:42Z): `DRY_RUN_ELIGIBLE`, protocolo `HOST_BOOT_RECOVERY_SUCCESSOR_V1`, 16 condiciones `true`,
  `S = b8ac91768520115f6438d6b1db60af3a59f08473f5f50246e573188c8bf74fa4`.
- R3 (AUT-2, 15:38:08Z): aplicado una vez, rc 0, sin errores.
- R4: precheck `SATISFIED` («separate start authorization required»), `disposition_consumed: true`,
  `scope_changed_fields: []`. La cadena acaba en `b8ac9176`, los registros anteriores conservan sus hashes y solo se
  añadió `revisions/b8ac9176…/`. El contenedor sigue `running` con un único `bash`.

Desde aquí, el contenedor no debe pararse dentro de este arranque del host (§2.1).

## 5. Pendiente después

- Vuelo simultáneo de los dos drones (el camino H2 los ejecuta uno detrás de otro).
- `two_drones_rover`, cuando el rover cumpla sus requisitos ([rover-package-review-2026-11-09.md](rover-package-review-2026-11-09.md) §6).

## 6. Rendimiento de `two_drones`: variante sin cámara

### 6.1 AUT-3 y AUT-6 (11/11)

- **S1 (AUT-3, 15:46Z):** `SUCCESS`, owner `23cf91d0-c3d0-4dbb-9d03-f5f3f5475244`, en 43 s.
  - Gazebo `runway` con `drone1` y `drone2`.
  - Dos `arducopter`: instancias 0 y 1, sysid 1 y 2.
  - `/ap/v1` y `/ap/v2`, sin `/ap/v3`.
- **Readiness:** `ERROR` por tiempo agotado a los 180 s. `v2` pasó a «Armable» en el intento 14; `v1` nunca.
- **RTF ≈ 0,045**, el mismo con el reloj de Gazebo y con el de ArduPilot. Las muestras salen `NOT_ACCREDITED` por flujos no frescos.
- **Diagnóstico pasivo:**
  - `gz sim` usa ~165 % de CPU, con un hilo al ~91 %. El hilo principal de `arducopter` usa ~1 %: espera a Gazebo (`lock_step=1`).
  - Render OGRE2/GL3Plus sobre Mesa `D3D12 (Intel(R) UHD Graphics)`. Existe `/dev/dxg`, `/dev/dri` no, y no aparece `llvmpipe`.
  - Cada Iris lleva una cámara de 640×480 a 10 Hz, `always_on`, con `GstCameraPlugin` (UDP 5600) y `CameraZoomPlugin`.
  - El log de Gazebo registra «Drained n packets» de los dos drones cada ~2,5 s reales, unos 0,1 s simulados: el periodo de la cámara.
- **S7 (AUT-6, 16:03Z):** `SUCCESS`, `remaining: []`, el contenedor sigue `running` con el mismo `StartedAt`.
- **S8:** a los 86 s, precheck `SATISFIED`.
- **Evidencias:** `/home/joelm/TFG/recovery-evidence-2026-11-11/` y `/home/joelm/TFG/recovery-evidence-2026-11-11-aut6/`.

### 6.2 Variante y forma de seleccionarla

`tfg_demo_2drones.launch.py` acepta `iris_variant:=iris_with_gimbal|iris_no_camera`. El valor por defecto mantiene el
camino original. La variante:
- solo quita el sensor de cámara del gimbal, con sus dos plugins;
- no modifica ningún archivo instalado;
- es válida para `gz sdf -k` dentro del contenedor y conserva el resto de sensores, 10 *links* y 9 *joints*.

El lifecycle solo llega al launch a través del perfil: `fixed_launch_arguments` de `tools/simulation_profiles.py`.
Ese archivo es un lector fijado, pero de los revisables en el mismo arranque (`REVISABLE_PINS`). Comprobado con
`_successor_link`: un cambio de ese pin da `EXACT_CONSUMER_SUCCESSOR_V1`, mientras que uno de `sim_processes.py` se
rechaza.

Cambio propuesto, todavía **no aplicado**:

```python
TWO_DRONES_NO_CAMERA = SimulationProfile(
    name="two_drones_no_camera",
    launch_package=TWO_DRONES.launch_package,
    launch_file=TWO_DRONES.launch_file,
    fixed_launch_arguments=(*TWO_DRONES.fixed_launch_arguments, "iris_variant:=iris_no_camera"),
    world=TWO_DRONES.world,
    vehicles=TWO_DRONES.vehicles,
    sitl_ports_awaited_before_start=TWO_DRONES.sitl_ports_awaited_before_start,
    expected_process_counts=TWO_DRONES.expected_process_counts,
    unverified_offline=(*TWO_DRONES.unverified_offline,
        "model: gimbal camera sensor and its video plugins removed at launch time"),
)
PROFILES = {p.name: p for p in (TWO_DRONES, TWO_DRONES_ROVER, ROVER_ONLY, TWO_DRONES_NO_CAMERA)}
```

`ACTIVE_PROFILE` sigue siendo `TWO_DRONES`.

Al hacer el commit del cambio, el precheck pasa a `BLOCKED (reader_version)` y ningún START se acepta. Se recupera con:
1. P1: el commit del perfil y sus pruebas.
2. P2: `dry-run-successor`, que debe dar `EXACT_CONSUMER_SUCCESSOR_V1` y un hash `S'`.
3. P3: Joel envía `AUTHORIZE_DIAGNOSTIC_DISPOSITION 891dab60-75f4-4008-b63d-2623ca5221a4 <S'>` y se ejecuta `apply-successor-reviewed` una sola vez.
4. P4: R4, con el precheck `SATISFIED`.

Los comandos son los de R2–R4.

### 6.3 Experimento comparativo (solo infraestructura, sin armar)

- **A (base, ya medido):** `two_drones` con cámara, RTF ≈ 0,045.
- **B:** el mismo host, mundo, física y SITL, con el perfil `two_drones_no_camera`.

```bash
.venv/bin/python -m tools.simulation_lifecycle start --headless --profile two_drones_no_camera
.venv/bin/python -m tools.rover_sim_metrics 0274e4fd856ab21e888a1820ea3867f2e2ec8641e0cb39c4658d8f01f9fcd30f --lifecycle-id <owner de B> --vehicle drone_01 --window-s 20
.venv/bin/python -m tools.rover_sim_metrics 0274e4fd856ab21e888a1820ea3867f2e2ec8641e0cb39c4658d8f01f9fcd30f --lifecycle-id <owner de B> --vehicle drone_02 --window-s 20
.venv/bin/python -c "import json;from tools.simulation_status import check_simulation_ready as c;print(json.dumps(c('two_drones_no_camera')))"
docker top 0274e4fd856ab21e888a1820ea3867f2e2ec8641e0cb39c4658d8f01f9fcd30f -eo pid,pcpu,etime,comm
.venv/bin/python -m tools.simulation_lifecycle stop --profile two_drones_no_camera
```

Además, en solo lectura:
- contar los «Drained n packets» de `server_console.log` durante la ventana;
- `gz model --list`.

**Aceptación de B:**

| Criterio | Umbral |
| --- | --- |
| Hipótesis de la cámara confirmada | RTF de B ≥ 5 × A (≥ 0,23) y sin «Drained» periódicos |
| RTF suficiente para volar | ≥ 0,5 en `drone_01` y en `drone_02`, con el reloj de Gazebo y el de ArduPilot, sin retrocesos |
| Telemetría | `accreditation: MEASURED` en los dos drones |
| Readiness | `READY` antes de 180 s, con `/ap/v1` y `/ap/v2` «Armable» |
| Identidad | `drone1→v1` (sysid 1, 5760) y `drone2→v2` (sysid 2, 5770); un solo `micro_ros_agent` en 2019; ningún sensor de cámara |
| Cierre | STOP `SUCCESS`, `remaining: []`; precheck `SATISFIED` a los 60 s |

**Si B mejora pero no llega a 0,5:** el siguiente experimento es seleccionar el adaptador NVIDIA en D3D12 para
Gazebo. Eso exige su propia revisión, porque cambia el entorno de lanzamiento.
