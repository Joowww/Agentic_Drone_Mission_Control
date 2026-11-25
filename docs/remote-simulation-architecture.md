# Simulación en una máquina remota (Gazebo + ArduPilot SITL)

Estado: **estudio y preparación offline**. No se ha accedido a ninguna máquina de Roberto, no se conocen sus
especificaciones y no se ha enviado nada. AIDA (servicio de modelos) y la máquina de simulación se tratan como
recursos distintos.

## 1. Separación propuesta

| Ordenador local (portátil) | Máquina de simulación (Linux remota) |
|---|---|
| VS Code, Hermes, MCP, supervisor LangGraph | Docker con las imágenes de simulación del proyecto |
| Proveedor LLM: ollama-local / eetac / aida | ArduPilot SITL (2 × ArduCopter + 1 × ArduRover, ampliable) |
| SafeFlight Desktop / Android, web de misiones | Gazebo Harmonic en modo servidor (`gz sim -s`, sin GUI) |
| Verificación de resultados y reproducción | ROS 2 Humble, bridge ros_gz, agente XRCE, observadores |
| | Controlador protegido (reservas, autorizaciones, cierre) y generación de evidencias |

El controlador protegido (`tools/simulation_lifecycle.py`, `tools/rover_demo_*`) **se ejecuta en la máquina
de simulación**, junto al Docker que controla: las comprobaciones de identidad (`docker inspect`, `/proc`,
boot id, namespaces, sockets) son locales a ese host y no deben atravesar la red.

## 2. Qué ya funciona sin interfaz gráfica

- Rover: `gz sim -s` (servidor) en el contenedor aislado `tfg-rover-demo-20261124`, sin display ni GUI;
  primer metro COMPLETED y ruta de tres waypoints recorrida así.
- Drones: perfiles sin cámaras y bridge reducido (`simulation/ros2_gazebo/launch`), medidos en noviembre.
- Telemetría: odometría, Status y RPC por DDS dentro del contenedor (dominio 87, solo loopback); trazas
  `trace.jsonl`, `launch.log`, journals; ningún puerto se publica fuera del contenedor.

## 3. Rendimiento medido en el portátil (referencia)

Portátil: i9-10980HK (16 hilos), 19,5 GB RAM, RTX 3070 Laptop 8 GB, WSL2.

| Configuración | RTF medido | Fecha |
|---|---|---|
| 2 drones + rover, cámaras de gimbal | 0,045 | 11/11 |
| 2 drones + rover, sin cámaras | 0,237 | 11/11 |
| Ídem con bridge reducido | 0,258 | 12/11 |
| Un dron | 0,413 | 12/11 |
| Solo rover (demo aislada) | 0,66–0,67 | 25/11 |

El cuello de botella medido es el hilo principal de Gazebo (física + sensores), no el bridge (A/B 12/11). Una
máquina con más núcleos ayuda poco a una sola instancia de Gazebo; ayuda más **un núcleo rápido por instancia**,
GPU para sensores de cámara y **varias instancias en paralelo** cuando los vehículos no comparten mundo.

## 4. Requisitos de la máquina de simulación

| Recurso | Mínimo (2 drones + rover, sin cámaras) | Recomendado (cámaras / más vehículos) |
|---|---|---|
| CPU | 8 núcleos físicos, alta frecuencia por núcleo | 16+ núcleos; ~2 núcleos por vehículo + 2–4 por Gazebo |
| RAM | 16 GB | 32–64 GB |
| GPU | No necesaria sin cámaras (render en CPU) | NVIDIA con runtime Docker (`nvidia-container-toolkit`) |
| Disco | 40 GB libres (imágenes 4–6 GB cada una + evidencias) | 100 GB |
| Software | Linux x86_64, Docker ≥ 24 + compose, cgroup v2 | Igual + controlador NVIDIA |
| Red | SSH hacia la máquina; ningún puerto DDS/MAVLink expuesto a Internet | VPN institucional si sale de la UPC |

ROS 2 y Gazebo **no** se instalan en el host: van en las imágenes del proyecto.

## 5. Red, DDS, MAVLink y tiempo

- DDS: dentro de cada contenedor, solo loopback (`fastdds-loopback.xml`, `ROS_LOCALHOST_ONLY=1`). **No** se
  extiende DDS por la red WAN: la latencia y el multicast romperían el descubrimiento y la atribución.
- MAVLink/SITL: puertos internos del contenedor. Si hace falta una estación de tierra remota, un único túnel
  SSH a un puerto UDP/TCP de solo lectura (no se diseña control remoto directo).
- Tiempo: la simulación usa su reloj; las evidencias registran reloj de host y monotónico del mismo kernel. El
  supervisor no necesita sincronía fina con la simulación: recibe resultados cerrados y firmados.
- Latencia LLM ↔ supervisor ↔ simulación: irrelevante para la seguridad (la simulación nunca espera al LLM
  durante un control); solo afecta a la duración total.

## 6. Transferencia de misiones (implementada offline)

`multiagent/supervisor/mission_transfer.py` (worktree del supervisor), probado en
`tests/test_supervisor_mission_transfer.py`:

1. El supervisor construye un paquete: `transfer-manifest.json` (`tfg.multiagent.mission-transfer/1`:
   `mission_id`, vehículos, archivo `.plan`, SHA-256, clase de vehículo, validación en origen, estrategia,
   versiones de contrato) + los `.plan` exactos + firma HMAC-SHA256.
2. Transporte: el canal que se autorice (scp/rsync por SSH, volumen compartido). No forma parte del contrato.
3. En destino `verify_bundle`: firma, esquema, conjunto de archivos, hashes y **revalidación** de cada plan con
   las mismas reglas. Resultado: `VERIFIED_NOT_AUTHORIZED`. Recibir un `.plan` **nunca** autoriza ejecutarlo:
   la ejecución exige la sesión protegida del host y las autorizaciones independientes del operador.
4. Vuelta: `build_result` / `verify_result`, ficheros de resultado por vehículo firmados y ligados al hash del
   paquete; después cada resultado lo interpreta su lector (`rover_plan_execution`, `results`).

La clave de transferencia es distinta de cualquier credencial de modelos y se guarda fuera de Git (chmod 600).

## 7. Despliegue reproducible (cuando haya acceso)

1. `deploy/remote_sim/host_check.sh` en la máquina (solo lectura) → JSON de capacidades.
2. Copiar las imágenes por `docker save | ssh ... docker load` o reconstruirlas desde los Dockerfiles del
   proyecto (`simulation/ros2_gazebo/demo_20261124/image`), verificando sus `sha256` de imagen.
3. Clonar el repositorio en la rama acordada; crear el directorio de evidencias propiedad del usuario.
4. Repetir allí la misma secuencia protegida (CREATE → START → …) con autorizaciones nuevas: las de este
   portátil están ligadas a su boot id, motor Docker y contenedor, y no son transferibles.

Escalado: un mundo con N vehículos (como el baseline 2 + 1) o varios mundos independientes, uno por grupo de
vehículos, cada uno con su dominio ROS (`ROS_DOMAIN_ID` distinto) e instancia SITL (`--instance`, `--sysid`).

## 8. Métricas de comparación portátil ↔ servidor

| Métrica | Fuente existente |
|---|---|
| RTF por sesión | `tools/rover_sim_metrics` (cadencia de clock/Status) |
| CPU y memoria del contenedor | `docker stats` (ya en el resumen de métricas) |
| Frecuencia y huecos de Status/odometría | `rover_sim_metrics` (`rate_per_wall_s`, `max_gap_wall_s`) |
| Pérdidas/edad de telemetría | edades de observación del controlador (`observation_max_age_s`) |
| Tiempo START → listo, control, cierre | marcas de `operation.json` y diagnósticos del controlador |
| Latencia de RPC/servicios | stderr del worker (`service call` / `service reply`) |

Criterio práctico: la ruta de tres waypoints exige RTF ≥ 0,5 (presupuesto derivado de la ruta).

## 9. Visualización remota

- Recomendado: reproducir la simulación en la web de misiones a partir de la telemetría grabada
  (`trace.jsonl`, resultados), sin streaming de vídeo.
- Opcional: cliente `gz sim -g` en el portátil contra el servidor remoto mediante túnel (requiere transporte gz
  por red y misma partición; no probado), o VNC/noVNC en el host remoto con GUI (consumo extra de GPU).

## Pendiente

Especificaciones reales y acceso a la máquina, prueba de `host_check.sh`, transferencia de imágenes y una primera
sesión protegida allí con autorizaciones nuevas.
