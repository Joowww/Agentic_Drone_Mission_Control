# Coste por paso de `two_drones_no_camera` y viabilidad de un paso físico de 2,5 ms

Análisis offline del 12/11, **sin ejecutar Gazebo**. Fuentes:
- las evidencias de AUT-3 (`/home/joelm/TFG/recovery-evidence-2026-11-11/`) y de AUT-B1 (`…-nocam/`);
- el código instalado en el contenedor, leído con `docker cp` con el contenedor parado: `ardupilot_gazebo` `cc0290d` (05/04/2026), ArduPilot `755258dbb4` (4.6.0-beta1-8901), `ardupilot_gz` `8df4dc1`.

**Conclusión: no se implementa la variante de 2,5 ms.** Con las ganancias instaladas, el control de velocidad de los
rotores se vuelve numéricamente inestable por encima de ~1,64 ms (§3). Este análisis no sustituye a un ensayo de
estabilidad en SITL.

## 1. Qué se repite en cada paso (lockstep, `lock_step=1`)

Paso físico de 1 ms (`runway.sdf`: `max_step_size 0.001`, `real_time_factor 1.0`). En cada iteración, cada instancia de
`ArduPilotPlugin` trabaja en el **hilo principal** de Gazebo:

1. **`PreUpdate`:** espera en bucle `ReceiveServoPacket()`, con `recv` de hasta 10 ms, hasta recibir el paquete de servos de su SITL (`ArduPilotPlugin.cc:1206`). Después aplica el PID de velocidad de cada rotor como `JointForceCmd` (`ApplyMotorForces`, l. 1303).
2. **Física y sistemas:** DART más los sistemas del mundo (sensores de presión, velocidad del aire, altímetro, IMU, magnetómetro y navsat, `scene-broadcaster`, `user-commands`) y de cada modelo: 8 `LiftDrag`, 4 `ApplyJointForce`, `LinearBattery`, 3 `JointPositionController` del gimbal, `JointStatePublisher` y `OdometryPublisher`.
3. **`PostUpdate`:** construye el estado en JSON y lo envía a su SITL (`CreateStateJSON` y `SendState`, l. 1235).

Con dos drones, el hilo espera **en serie** a los dos SITL en cada paso. ArduPilot (`SIM_JSON.cpp`) avanza su tiempo con
la marca de tiempo física (`deltat = timestamp − last`, l. 505–516). Como el plugin envía `no_time_sync`, ArduPilot
fuerza `use_time_sync=0` (l. 407–411), así que no se sincroniza con el reloj de pared: va exactamente al ritmo de
Gazebo.

**Lo que se publica en cada paso, por dron:**

| Mensaje | Frecuencia | Bridge a ROS |
| --- | --- | --- |
| `joint_state` | Cada paso: `JointStatePublisher` sin `update_rate` | Sí, `/droneN/joint_states` |
| IMU | `update_rate 1000` = cada paso | Sí, `/droneN/imu`; también lo usa `ArduPilotPlugin` |
| Odometría | 50 Hz simulados (medidos) | Sí |
| Presión, velocidad del aire, altímetro, magnetómetro, navsat | 30 Hz | Sí (navsat dos veces: `navsat` y `gpsfix`) |
| `/clock` | Cada paso | Sí, `/droneN/clock`, una vez por bridge |

Con dos drones son ≥ 6000 mensajes por segundo simulado hacia los bridges. Ningún código de `tools/` ni de
`multiagent/` consume `joint_states`, `imu` ni `camera` de los drones. El muestreo de métricas usa `/droneN/clock`,
`/droneN/odometry` y `/ap/vN/*` (AP_DDS).

## 2. Lo que dicen las evidencias (sin perfilado)

| | AUT-3 (con cámara) | AUT-B1 (sin cámara) |
| --- | --- | --- |
| RTF (Gazebo y ArduPilot) | 0,045 | 0,237 |
| Hilo principal de `gz sim` | 41 % | **82 %**, el resto en `futex` |
| Hilo de render | ~91 % | No existe (no se inicializa el render) |
| Cada `arducopter` (hilo principal) | ~58 % (~1 %) | ~58 % (~4 %) |
| Cada `parameter_bridge` / `robot_state_publisher` | ~9 % / ~3 % | ~18 % / ~8 % |
| «Drained n packets» | ~48 por minuto | 0 |

- **Tiempo por paso:** con RTF 0,237, cada paso de 1 ms tarda ~4,2 ms reales, y el hilo principal consume ~3,4 ms de CPU por paso. El resto es espera, sobre todo en `recv` del lockstep.
- **Los SITL no limitan:** su hilo principal va al ~4 %.
- **Los bridges:** sus procesos crecen con el RTF (0,045 → 0,237: de ~9 a ~18 % cada uno). Corren en otros núcleos. Lo que cuestan **dentro** del hilo de Gazebo (serializar para suscriptores remotos) **no se puede medir con las evidencias actuales**: es una hipótesis.
- **Sin atribuir:** sin perfilado no se puede repartir el ~3,4 ms entre DART con sus contactos, `LiftDrag`, sensores, la publicación y el plugin.

## 3. Por qué no 2,5 ms

**Control de los rotores, verificado en el código y en el SDF instalado.** Cada rotor es una articulación revoluta con
`Izz = 1,676·10⁻⁴ kg·m²` y amortiguamiento `0,004`. El plugin aplica en cada paso un par
`τ = −P·(ω − ω_ref)` con `P = 0,20` (`type VELOCITY`, `useForce 1`, saturado a ±2,5 N·m). Ese par se mantiene constante
durante el paso siguiente; DART usa Euler semiimplícito. El error de velocidad evoluciona aproximadamente como
`e[k+1] = (1 − (P+b)·Δt / I)·e[k]`.

| Δt | (P+b)·Δt/I | Factor por paso | Resultado |
| --- | --- | --- | --- |
| 1,0 ms (actual) | 1,22 | −0,22 | Estable, converge en pocos pasos |
| 1,25 ms | 1,52 | −0,52 | Estable, más oscilatorio |
| 1,64 ms | 2,0 | −1,0 | Límite |
| 2,0 ms | 2,43 | −1,43 | **Inestable** |
| 2,5 ms | 3,04 | −2,04 | **Inestable**: oscilación limitada solo por la saturación de ±2,5 N·m |

La sustentación de los `LiftDrag` añade amortiguamiento aerodinámico, que en tiempo discreto aumenta la ganancia
efectiva y empeora el margen. Para que 2,5 ms fuera viable habría que cambiar `p_gain`, la inercia o el amortiguamiento
del modelo. Eso falsea la planta y queda fuera de alcance.

**Otros riesgos, confirmados en la documentación y en foros:**
- **Aliasing:** a 838 rad/s y Δt = 2,5 ms la pala gira ~2,1 rad por paso. La excitación de dos palas (~267 Hz) queda por encima del Nyquist de 200 Hz.
- **IMU:** pasaría a muestras repetidas cada 2,5 ms.
- **Práctica oficial:** los mundos oficiales de ArduPilot y Gazebo usan `max_step_size 0.001` ([guía de ArduPilot](https://ardupilot.org/dev/docs/sitl-with-gazebo.html), [ardupilot_gazebo](https://www.github.com/ArduPilot/ardupilot_gazebo)). En el foro de ArduPilot hay usuarios con modelos inestables o *jitter* al subir el paso ([1](https://discuss.ardupilot.org/t/low-rtf-in-gazebo-harmonic-simulation/141525), [2](https://discuss.ardupilot.org/t/multi-vehicle-faster-than-real-time-sitl-with-gazebo-harmonic/141068)).
- **El bucle de ArduCopter** (400 Hz por defecto, sin `SCHED_LOOP_RATE` en los `.parm` instalados) **no garantiza** que un paso de 2,5 ms sea equivalente: la inestabilidad está en la planta de Gazebo, no en el controlador.

## 4. Alternativa segura (misma física, menos trabajo por paso)

1. **Medir antes de cambiar nada.** En un START autorizado, sin movimiento, tomar 5–10 muestras de la pila del hilo principal de `gz sim` con el `gdb` que ya hay en el contenedor, sin instalar nada. Atribuiría el ~3,4 ms por paso. Cada muestra pausa Gazebo unos milisegundos; en reposo y en *lockstep* no tiene efecto físico. También existe `libgz-common5-profiler`, pero para usarlo hacen falta variables de entorno y un visor.
2. **Variante de bridge reducido** (hipótesis principal si `gdb` apunta a la publicación). El launch de la variante ya pasa `bridge_config_file` explícitamente, así que se podría generar en tiempo de lanzamiento un YAML sin `joint_states`, `imu`, `camera/*` ni `gpsfix`, manteniendo `clock`, `odometry`, `tf`, `navsat`, `battery` y los sensores de 30 Hz. No cambia la física ni ArduPilot. Se haría como opción del launch, con el YAML original por defecto, y necesitaría un perfil nuevo.
3. **Medir el coste por vehículo.** Comparar con una ejecución de un solo dron, sin perfil nuevo, para saber si el coste escala con los vehículos (lockstep en serie) o es fijo (mundo y contactos).

Ninguna se ejecuta sin autorización. Todos los arranques necesitan antes el sucesor de arranque (§5).

## 5. Estado del entorno el 12/11

- El host arrancó de nuevo: boot `906c6588-2e95-46f8-b23c-f05e3a1ba946`.
- El contenedor salió con 255 el 2026-11-12T08:32:22Z, sin reinicios.
- El precheck vuelve a estar `BLOCKED`, «Current environment is STOPPED».

Cualquier START necesita antes R0–R4 del [procedimiento](simulation-recovery-2026-11-11.md) con un
`HOST_BOOT_RECOVERY_SUCCESSOR_V1` nuevo, es decir, una AUT-1 y una AUT-2 nuevas.

Comprobado offline con `_successor_link`: ese sucesor de arranque puede incluir en la misma revisión un cambio del pin de
`tools/simulation_profiles.py` (`reader_revision`). Un perfil experimental futuro no necesitaría una revisión aparte.
