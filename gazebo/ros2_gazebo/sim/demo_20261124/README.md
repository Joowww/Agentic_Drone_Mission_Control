# Demo aislada tfg-rover-demo-20261124 — preparación offline

Estado: archivos preparados. Ninguna red o contenedor creado. Ningún START,
ARM, movimiento o promoción de política ejecutado. No constituye una ejecución
ni un resultado real de Gazebo.

## Configuración propuesta

`compose.yaml` fija la imagen ya revisada por ID; nunca hace build ni pull.
Reutiliza `/home/joelm/TFG/ardupilot_ros2_ws` montado read-only en `/root/ardu_ws`.
Esto es necesario: los componentes compilados están en ese workspace, no solo
en la imagen. No se modifica el contenedor original ni su workspace compartido.
Los archivos locales de demo se montan read-only en `/demo/config`.

Una red bridge nueva `tfg-rover-demo-20261124`, internal=true; sin network/IPC/PID
host, sin puertos publicados, sin acceso a Docker socket, USB, serie o display.
Capacidades eliminadas, no-new-privileges, filesystem raíz read-only, sin restart.
HOME y /tmp usan tmpfs; /evidence persiste exclusivamente en
`/home/joelm/TFG/rover_demo_evidence/20261124`. Ese directorio aún no se ha creado.
Los logs, BIN, tlog, parámetros del SITL y eeprom quedan bajo /evidence/runtime.
El arranque autorizado debe exigir un directorio nuevo, sin eeprom anterior.

ROS_DOMAIN_ID=87 para todos los procesos ROS 2; DDS_DOMAIN_ID=87 en el cliente
ArduPilot mediante demo.parm al final de defaults. El código local AP_DDS_Client
expone ese parámetro. La confirmación del binario efectivo queda para lectura
pasiva de parámetros al arrancar; no se declarará coherencia solo por el archivo.
Agent XRCE y cliente comparten UDP 2019 dentro del contenedor. ROS_LOCALHOST_ONLY=1,
GZ_PARTITION=tfg-rover-demo-20261124 y GZ_IP=127.0.0.1. Sin GUI/display host.

Puertos solo internos, conservando instancia=2 / sysid=3 / namespace /ap/v3:
TCP 5780 (SITL), UDP 5521 (RC SITL), UDP 9022 (FDM), UDP 2019 (XRCE),
UDP 14570 y 14551 (salidas loopback MAVProxy). Ninguno se publica en Windows/WSL.
DDS y Gazebo usan además puertos internos dinámicos dentro del namespace propio.
El observador MAVLink solo escucha 127.0.0.1:14570 dentro del nuevo contenedor;
no envía heartbeats, ARM ni setpoints. No se acepta un master serial/remoto.

## Consumidor protegido y permisos independientes

`gazebo/ros2_gazebo/simulation_lifecycle.run_lifecycle` conserva el destino original por defecto
y admite adicionalmente SOLO `target_container="tfg-rover-demo-20261124"`.
La adaptación específica está en `gazebo/ros2_gazebo/rover_demo_target.py`; no existe un
lanzador independiente que evite la admisión. Otros destinos y permisos mezclados
se rechazan antes de efectos. Usa los mutexes y la reserva global existentes.
Comprueba archivos, imagen, red, mounts, dominio, labels, estado, engine ID e
identidad/generación antes de actuar. Las políticas deben seguir True/False/False.

Preparar permiso (solo lectura): `rover_demo_target.prepare("create")`.
Consumirlo únicamente tras aprobación mediante run_lifecycle("create", gui=False,
profile="rover_only", target_container=NAME, demo_scope=scope,
demo_authorization=declaracion). `AUTHORIZE_ROVER_DEMO_CREATE joelm <scope-sha>`
solo permite crear la red interna, el directorio nuevo de evidencias y el
contenedor parado. No hace build, pull ni start. Los permisos caducan en una hora
según CLOCK_MONOTONIC y UTC y vinculan los hashes del consumidor y configuración.

Después de CREATED se preparará por separado prepare("start"). El scope START
lleva el ID y configuración que Docker asignó realmente; no se puede emitir antes
de crear. `AUTHORIZE_ROVER_DEMO_START joelm <scope-sha>` permite una única sesión
pasiva, inicia solo el contenedor exacto y Gazebo + rover, conserva la reserva y
cierra el mismo ID/generación automáticamente. El launch tiene además un timeout
interno de 240 s más 10 s de escalado. El supervisor reserva margen para STOP y
verifica la duración total <=300 s. Un fallo retiene UNCONFIRMED sin reintentar.
No se permitirá tomar el tiempo de arranque como prueba de Ready ni de movimiento.

El permiso de movimiento sigue siendo independiente y bloqueado por las políticas
False. Esta adaptación NO añade ejecución de movimiento ni habilita políticas;
no se aceptan ARM, setpoints ni misiones por esta ruta. Después del primer START
pasivo se preparará la autorización SITL y el ensayo con el núcleo existente,
con identidad y binding reales. No se reutilizará el permiso pasivo para mover.

## Secuencia funcional tras los permisos

El consumidor deberá configurar el entorno existente de /opt/ros/humble y
/root/ardu_ws/install; incluir en PATH /root/ardu_ws/src/ardupilot/build/sitl/bin.
Payload previsto: launch `/demo/config/rover_demo.launch.py`, gui=false y rviz=false.
No ejecutar este payload manualmente fuera del consumidor protegido.
El launch es copia del rover_only probado: un WildThumper sin lidar, runway,
instance 2, sysid 3, defaults existentes más demo.parm. Sin cambios en los archivos
instalados. Arrancar el observador de solo lectura observe.py dentro del mismo
contenedor y conservar stdout/stderr de launch, tlogs y logs BIN.

Confirmar por observación real: proceso Gazebo y un rover (nombre ejecutable
ardurover), STATUSTEXT ArduPilot Ready, HEARTBEAT con SYSID 3, topics /ap/v3,
odometría /rover1/odometry y posición /model/rover1/pose en Gazebo. La posición
inicial y orientación deben medirse, no asumirse del spawn (0,-3).

Después del permiso independiente de movimiento: objetivo 1 m según orientación
inicial, velocidad máxima propuesta 0.2 m/s, timeout 15 s, error final <=0.15 m,
velocidad <0.05 m/s durante al menos 1 s. El núcleo existente debe imponer límites,
watchdog de telemetría, detención y abortos. Registrar boundaries del ensayo y
correlacionar ROS, pose Gazebo y MAVLink, no solo ACK.

`measure.py trace.jsonl` calcula posición inicial/final, longitud acumulada,
desplazamiento neto, error respecto al objetivo y velocidad final; rechaza frames
cambiantes o gaps >0.25 s. measurement_pass no equivale a permiso ni veredicto
SITL del contrato: aún hacen falta logs y contexto auténticos del ensayo.
Los cuatro tests usan exclusivamente trazas sintéticas y no generan evidencias.

## Parada y limpieza propuestas (solo tras autorización)

Detener primero el movimiento con el núcleo protegido y verificar parada; cerrar
observadores y launch del contenedor identificado. En el límite de 300 s o aborto,
el consumidor debe detener SOLO tfg-rover-demo-20261124 por ID y labels verificados.
Docker stop envía SIGTERM al init de ese contenedor y, si no termina, SIGKILL solo
a ese namespace; son efectos que deben quedar incluidos explícitamente en el permiso.
No pkill global, ni stop del contenedor original. Conservar /evidence y sus hashes.
Eliminar SOLO ese contenedor y la red demo después de comprobar que no quedan
endpoints ajenos; nunca prune ni eliminación de volúmenes/evidencias.

## Corrección de rutas tras el primer intento

Cada START usa /evidence/runtime/<owner_id>/ con launch.log, observer.log,
trace.jsonl, ROS_LOG_DIR, ROS_HOME, HOME, TMPDIR, MPLCONFIGDIR y XDG_CACHE_HOME.
El consumidor sobreescribe esas variables antes de source/launch: el antiguo
ROS_LOG_DIR del contenedor inactivo no se utiliza por ROS. Compose no cambia.
check_runtime.py crea el subdirectorio nuevo y prueba escritura/fsync/unlink con
el UID efectivo antes de lanzar ROS, sin chmod ni chown. Cada intento conserva
sus salidas, sin truncar las de otro owner. Un reintento sobre exited requiere
el recibo FINISHED/CLOSED_INCOMPLETE del mismo ID, configuración y generación;
el nuevo scope vincula también los bytes exactos de ese recibo.

## Bloqueo de imagen identificado offline

La imagen base fijada no contiene /usr/bin/gz ni gz-harmonic, gz-tools2 o libgz-sim8.
El contenedor original sí los tiene en su capa modificable; no se trasladaron al
crear el demo desde el digest base. En la dependencia instalada gz_sim.launch.py,
get_executable_path línea 83 intenta path.lower() con shutil.which("gz") == None.
El launch de demo valida gz explícitamente antes de crear acciones; exige la
versión mayor 8. El consumidor usa ros2 launch --debug y conserva stdout/stderr.
No basta cambiar PATH ni simular un ejecutable. Falta preparar y autorizar una
imagen derivada con Gazebo Harmonic, fijar su digest y recrear SOLO el demo,
conservando las evidencias y el contenedor original. Ninguna de esas operaciones
está autorizada o ejecutada. No emitir START contra la imagen base incompleta.

## Imagen Harmonic construida y recreación pendiente

La receta image/Dockerfile, image/packages.lock y image/build.py reconstruyen
únicamente las dependencias Gazebo sobre el ID base existente. El alias de base
se valida contra su ID inmutable; no sustituye la imagen original. La clave OSRF
copiada es pública y el índice seleccionado coincide por SHA-256 con Release.
Gazebo Sim 8.15.0, gz-harmonic 1.0.0 y gz-tools2 2.0.4 se conservan; el repositorio
publica revisiones posteriores de algunas dependencias auxiliares, fijadas en
packages.lock y documentadas en repository-selection.json. No se recompilan ROS,
ArduPilot ni el SDK; la comprobación de build monta el SDK read-only y verifica
los modelos/worlds y las importaciones ROS. gz sim --versions solo consulta versión.

Compose referencia el RepoDigest de la imagen verificada. El contenedor existente
permanece parado en la imagen vieja: no se ha recreado. prepare("recreate") del
consumidor prepara AUTHORIZE_ROVER_DEMO_RECREATE, vinculado al ID anterior,
configuración detenida e imagen nueva. Su aplicación (solo tras autorización)
elimina únicamente el contenedor por ID, sin force ni -v, y crea el mismo servicio
parado con la imagen nueva. Conserva la red interna, imágenes previas y todas las
evidencias. Si aparece otra identidad o actividad, bloquea y retiene incertidumbre.
El START posterior requiere una autorización distinta con el ID que se cree.

## Runtime dependencies (2026-11-24)

The derived recipe in `image/` reuses the immutable Harmonic image and the existing
SDK as a read-only build context; it does not rebuild ROS 2 or ArduPilot.
`topic_tools` is required by launch; `micro_ros_msgs` by micro_ros_agent;
`actuator_msgs`, `gps_msgs` and `vision_msgs` by the compiled ros_gz_bridge;
libgflags2.2 (2.2.2-2, SONAME libgflags.so.2.2) by ros_gz_sim/create.
These are binary packages under /opt/ros/humble and /usr/lib, not missing overlay builds.
The original September ROS Debian revisions are no longer available in the active
repository. `image/runtime-package-selection.json` records their original and selected
November revisions with identical upstream versions; `packages.lock` pins the selection.
MAVProxy 1.8.75 runs explicitly as `/usr/bin/python3 /usr/local/bin/mavproxy.py`
with pymavlink 2.4.50, matching the original container.
`image/verify_runtime.py` must pass during build: ROS package resolution,
RTLD_NOW loading, ldd -r checks on the agent/bridge/create/ardurover, ABI SONAME,
MAVProxy --help, SDK resources and gz version. It never launches a simulator or node.
The build result is recorded in evaluation/rover_demo_runtime_deps_build_20261124/.
Image construction is separate from protected recreation and passive START.

## One-metre control extension (offline; not enabled)

`gazebo/ros2_gazebo/rover_demo_control.py` reuses RoverControlCore, Ros2RoverAdapter and the
private pipe worker. The original admission/transport path remains unchanged.
The demo keeps its lifecycle lease and global mutexes for the complete trial.
Only its owning process and exact current container/image/start/boot/configuration
may borrow that lease. Old, finished, conflicting or replaced identities fail closed.
A passive scope cannot be promoted; prepare a NEW scope with
`rover_demo_target.prepare('start', 'joelm', control_trial=True)`.

The fixed contract is 1 m forward from the measured settled pose, max 0.10 m/s,
longitudinal tolerance +/-0.15 m, lateral abort 0.15 m and absolute abort 1.50 m.
The existing position controller has an arrival circle of 0.15 m (stricter than
the independent longitudinal/lateral tolerances), not an autopilot waypoint radius.
GUIDED and ARM use the existing typed services, acknowledged AND observed.
No forced arming, disabled prearm check, speed escalation or waypoint upload is used.
Stop is zero velocity then HOLD, <=0.02 m/s for >=3 s covered by progressing fresh
samples, followed by acknowledged/observed DISARM. A failed/uncertain disarm is
not replayed. Failure never produces functional SUCCESS.

### Independent declarations and order

`required_authorization` from prepare is the START declaration.
`rover_demo_control.declarations(request['scope'])` returns four separate exact
declarations over that SAME complete START scope, with distinct role digests:
1. `AUTHORIZE_ROVER_DEMO_SITL_POLICY joelm <policy digest>`
2. `AUTHORIZE_ROVER_DEMO_START joelm <START digest>` (from prepare)
3. `AUTHORIZE_ROVER_SITL_TRIAL joelm <motion digest>`
4. `AUTHORIZE_ROVER_DEMO_STOP_DISARM joelm <stop digest>`
5. `AUTHORIZE_ROVER_DEMO_RESTORE_POLICY joelm <restore digest>`
All five must be explicitly supplied before a control-capable START. They bind
the exact stopped container, image, new session, source hashes, fixed relative
trajectory rule and expiration. The START is not executed by preparing them.
Policy, motion, cleanup and restore declarations are never inferred from START.
The runtime generation is sealed into the live lease after this exact new START.
The target accepts `trial={'declarations': ..., 'prepare_inputs': ...}` only for
such a scope. `prepare_inputs(scope, runtime_identity)` is READ-ONLY and must
produce binding_evidence, sealed metrics and autopilot_failsafe for THIS start.
The existing binding and metrics collectors now recognize only this live demo
lease; their original-container branches retain their previous checks.

### Policy lifetime and required real observations

The global constants remain True / False / False, including on disk. The existing
SITL policy module exposes a context-local exact-scope demo grant, NOT a global
policy promotion. It is consumed once (exclusive motion-intent.json), confined to
the exact private session, revoked in finally on success, exception or interruption,
and disappears on process exit. It cannot enable the original consumer, another
thread/session, another container or physical controls. Operational policy stays False.
The existing original-policy evaluator remains unchanged.

The producer must obtain fresh accredited binding, real cadence/RTF and a valid
independent autopilot failsafe fact before opening any control worker or arming.
The existing passive-parameters reader explicitly returns
READ_DIAGNOSTIC_SERVER_INSTANCE_UNVERIFIED / eligible_for_motion_admission=False;
its output MUST NOT be relabeled as an accredited autopilot fact. If that is the
only available parameter evidence, the trial remains blocked before ARM.
No historical passive report or synthetic fixture supplies these current facts.

Input acquisition has a 110 s synchronous deadline; control has 120 s; the target
reserves protected closure and retains the overall 300 s maximum. If collection
is too late or measured control timing is not viable, abort rather than extend.
Evidence includes typed command intents/replies, odometry trajectory, path/net
distance, stop/disarm result and hashes of launch/observer/trace/runtime-check.
The final control report is persisted as control-result-<session>.json under
/home/joelm/TFG/rover_demo_evidence/20261124 only after protected closure.
A control result before closure is explicitly pending that closure.
No GUI/camera recording is started by this extension.

## Prepared diagnostic START (not executed)

The approved receiver and checksum-verified existing agent/bridge/model diagnostic
artifacts are staged under native/ through the existing read-only /demo/config
mount. No container/image recreation or SDK binary replacement was performed.
diagnostic-selection.json binds this demo's engine/container/image and all bytes.
Runtime private copies, overlay, monitor and reader context are created only
inside a NEW independently authorized START. Original diagnostic helpers are
reused as frozen copies; the original container and consumer are untouched.

Prepare `rover_demo_target.prepare('start', diagnostic=True)` for passive diagnosis.
This scope has no control contract and cannot be promoted after approval. It
captures native RPC and process/Status context but sends no mode, ARM or velocity
requests. Capture completion is INCOMPLETE until real provenance is correlated.
All runtime logs and copied captures remain under /evidence/runtime/<session>/.

A later newly prepared control_trial=True scope may also select diagnostic
instrumentation to acquire a fresh failsafe reading before ARM. This is a
DIFFERENT scope requiring all policy/motion/stop/restore declarations; the passive
START approval cannot authorize it. No existing approval is reused.

The diagnostic overlay and six ELF objects passed offline selection and ldd -r
checks. The actual bootstrap was tested with monitor/capture process creation
and final exec replaced by doubles: no ROS node, agent, Gazebo or rover started.
This validates preparation, not live server identity or real parameter values.

Supervisor interface status and plan-execution limits are documented separately
in docs/rover-demo-supervisor-contract.md. The first guided metre and authentic
.plan route execution are both NOT_EXECUTED pending their independent permissions.

### Runtime failure 2880037a: diagnostic tmpfs execution

The authorized diagnostic START closed protected in under 6 seconds. ROS
ExecutableInPackage rejected the agent in /tmp/tfg_diagnostic_agents before RPC.
Docker prepends noexec to tmpfs mounts unless exec is explicit. The offline
image-build filesystem did not reproduce this runtime mount property.

The prepared correction adds only /tmp/tfg_diagnostic_agents as a private
64 MiB tmpfs with rw,exec,nosuid,nodev,mode=0700. Broad /tmp remains unchanged;
no capabilities, devices, ports or physical authority are added. Applying this
mount requires a separately authorized recreation of the stopped DEMO container,
with the SAME image. It has not been applied to the operative container.
A real statvfs ST_NOEXEC + os.access(X_OK) precheck is recorded before launch.
After recreation the diagnostic selection must bind the NEW container identity
before preparing a NEW START. The consumed START is never reused.

### Diagnostic attempt d5e8c1f4: strict namespace and preparation order

The executable overlay passed its real mount/UID check and ArduPilot reached READY.
The demo monitor copy still expected /drone1, but the real agent argv had exactly
/rover1 on UDP 2019. The original consumer is unchanged; only this frozen demo
copy now requires /rover1, still rejecting other/duplicate namespaces and altered
transport, incarnation or library mappings.

Actual model configuration arrived 13.190241193 s after the monitor was opened,
which made its unchanged eight-second startup check fail persistently. The
bootstrap now starts the passive capture coordinator first; the coordinator
waits for READY and the configured-model trace of THIS session before opening
the existing monitor. It retains the original eight-second monitor check, the
75-second total diagnostic preparation budget and the 300-second session limit.
No timestamps are rewritten; retained startup traces are read from the beginning.

The attempt closed protected in 263.54906662 s, container stopped/PID 0 and no
reservation. No native RPC request was issued; failsafe provenance is NOT_VERIFIED.
The authorized selection/monitor bytes, live process/maps and traceback were
retained under evaluation/rover_demo_diagnostic_start_20261124T173355Z and the
persistent evidence session directory. These offline corrections do not authorize
a retry; a new independent START scope is required. No recreation is needed.
