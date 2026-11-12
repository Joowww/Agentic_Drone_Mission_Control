# Experimento `two_drones_nocam_lean_bridge` (B) frente a `two_drones_no_camera` (A)

Plan del 12/11, **no ejecutado**. Mismo procedimiento y mismas reglas que
[simulation-no-camera-experiment-2026-11-11.md](simulation-no-camera-experiment-2026-11-11.md) (B–H):
- todo desde el checkout principal;
- los comandos de lifecycle sin envoltorios y una sola vez cada uno;
- evidencias en un directorio nuevo con `SHA256SUMS`;
- el contenedor nunca se para en este arranque del host (`906c6588…`, `StartedAt` `2026-11-12T10:12:55.752265398Z`).

## Qué cambia entre A y B

Lo único que cambia es la copia temporal de `iris_bridge.yaml` que usa el bridge ROS–Gazebo de cada dron. Según el
[análisis del coste por paso](simulation-step-analysis-2026-11-12.md), se retiran:

| Topic de ROS (por dron) | Motivo | ¿Sigue existiendo en Gazebo? |
| --- | --- | --- |
| `joint_states` | `JointStatePublisher` publica en cada paso (1 kHz). Solo lo usa `robot_state_publisher` para el TF de rotores y gimbal (RViz está desactivado) | Sí |
| `imu` | 1 kHz. `ArduPilotPlugin` lo lee dentro de Gazebo, no por ROS | Sí, el sensor no cambia |
| `camera/image`, `camera/camera_info` | Sin publicador en la variante sin cámara | No existe sensor |
| `gpsfix` | Duplica `navsat`; nadie lo consume | Sí (`navsat`) |

Se conservan sin cambios `clock`, `odometry`, `gz/tf`, `gz/tf_static`, `air_pressure`, `magnetometer`, `navsat` y
`battery`.

Tampoco cambian:
- el mundo, el paso de 1 ms, los modelos, los sensores, `ArduPilotPlugin` y los parámetros de ArduPilot;
- AP_DDS y `micro_ros_agent`;
- los SYSID, puertos y namespaces.

## Requisito previo

El perfil está registrado en `tools/simulation_profiles.py`, que es un lector fijado. Antes de cualquier START hay que
aplicar el sucesor `EXACT_CONSUMER_SUCCESSOR_V1` revisado:
1. P3: autorización de Joel con el S del dry-run y `apply-successor-reviewed` una sola vez.
2. P4: `diagnostic-precheck` debe dar `SATISFIED` y la cadena terminar en S.

## Secuencia (cada START y cada STOP con autorización propia)

Las dos ejecuciones van una detrás de otra, con el mismo host y los contenedores ajenos activos, como en AUT-3 y
AUT-B1:

```bash
.venv/bin/python -m tools.simulation_lifecycle start --headless --profile two_drones_no_camera
.venv/bin/python -m tools.rover_sim_metrics 0274e4fd856ab21e888a1820ea3867f2e2ec8641e0cb39c4658d8f01f9fcd30f --lifecycle-id <owner A> --vehicle drone_01 --window-s 20
.venv/bin/python -m tools.rover_sim_metrics 0274e4fd856ab21e888a1820ea3867f2e2ec8641e0cb39c4658d8f01f9fcd30f --lifecycle-id <owner A> --vehicle drone_02 --window-s 20
.venv/bin/python -m tools.simulation_lifecycle stop --profile two_drones_no_camera
.venv/bin/python -m tools.simulation_lifecycle start --headless --profile two_drones_nocam_lean_bridge
.venv/bin/python -m tools.rover_sim_metrics 0274e4fd856ab21e888a1820ea3867f2e2ec8641e0cb39c4658d8f01f9fcd30f --lifecycle-id <owner B> --vehicle drone_01 --window-s 20
.venv/bin/python -m tools.rover_sim_metrics 0274e4fd856ab21e888a1820ea3867f2e2ec8641e0cb39c4658d8f01f9fcd30f --lifecycle-id <owner B> --vehicle drone_02 --window-s 20
.venv/bin/python -m tools.simulation_lifecycle stop --profile two_drones_nocam_lean_bridge
```

- **Métricas:** dos ventanas de 20 s por dron y ejecución.
- **Repetir A:** el 0,237 se midió con otro arranque del host. A se repite para comparar las dos en las mismas condiciones.
- **Entre ejecuciones:** S8 tras cada STOP, con precheck `SATISFIED` a los ≥ 60 s.

## Observaciones en cada ejecución (solo lectura)

- **Lifecycle:** `binding.lifecycle_id` = owner y `binding.profile` = perfil arrancado, en cada muestra.
- **Proceso de lanzamiento:** `docker top <contenedor> -eo pid,ppid,pcpu,args`. El `ros2 launch` de B debe incluir `bridge_variant:=reduced`.
- **Bridge efectivo** (B):
  - `ros2 topic list` **no** debe contener `/droneN/joint_states`, `/droneN/imu`, `/droneN/camera/*` ni `/droneN/gpsfix`;
  - **sí** debe contener `/droneN/clock`, `/droneN/odometry`, `/droneN/navsat` y `/droneN/battery`;
  - `/ap/vN/*` no cambia.
- **CPU del hilo principal de `gz sim` y de cada proceso:** muestreo de `/proc/<pid>/task/*/stat` (5 s) dentro del contenedor. No usa `ptrace` ni detiene hilos.
- **Log de Gazebo:** «Drained n packets» y errores en el `server_console.log` más reciente.
- **Publicadores:** `rover_sim_metrics` comprueba `ros_gz_bridge` en `/droneN` y `ap_vN` en `/`.

## Comparación y criterios

| Medida | A | B |
| --- | --- | --- |
| RTF (Gazebo y ArduPilot, `drone_01` y `drone_02`) | | |
| Acreditación de cada ventana | | |
| Hilo principal de `gz sim` (%) | | |
| Cada `parameter_bridge` / `robot_state_publisher` (%) | | |
| Cada `arducopter` / `mavproxy` (%) | | |
| `odometry`, `status` y `navsat`: Hz reales y simulados, edades | | |
| Avance del reloj y retrocesos | | |
| «Drained» y errores | | |

- **Hay mejora atribuible al bridge** si el RTF de B supera al de A en todas las ventanas y la diferencia se mantiene entre la primera y la segunda ventana. Sin pérdida de acreditación, con 0 retrocesos y 0 «Drained».
- **No hay mejora** si la diferencia queda dentro de la variación entre ventanas. En ese caso el coste está en otra parte, y el siguiente paso es el perfilado con autorización propia (§4 del análisis).
- **Readiness:** solo si B alcanza RTF ≥ 0,5. Una sola comprobación con `check_simulation_ready('two_drones_nocam_lean_bridge')`, que debe dar «Armable» para `v1` y `v2` por separado.
- **Sin vuelos en este experimento.** Antes del primer vuelo sigue pendiente ligar `mission_execution_gate` al perfil del START (J4).
