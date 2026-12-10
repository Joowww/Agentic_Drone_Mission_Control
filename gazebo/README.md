# ros2_gazebo

Backend de simulación con ROS 2 Humble, ArduPilot SITL y Gazebo Harmonic. Es un paquete
Python propio (`ros2_gazebo`), separado del sistema de agentes de `src/mission_control`.
Los vuelos SITL de la memoria usan el SITL nativo de `tools/multivehicle_sitl/`, no este backend.

## Contenido

| Ruta | Contenido |
|---|---|
| `ros2_gazebo/simulation_lifecycle.py` | arranque, parada y comprobación previa del simulador (`python -m ros2_gazebo.simulation_lifecycle`) |
| `ros2_gazebo/simulation_profiles.py` | perfiles (`two_drones`, `two_drones_rover`, `rover_only`, `one_drone_no_camera`, …) |
| `ros2_gazebo/vehicle_execution_lock.py` | cerrojos de ejecución por vehículo |
| `ros2_gazebo/preflight_graph/` | prevuelo virtual |
| `ros2_gazebo/rover_*`, `rover_xrce_trace/` | control del rover, trazas XRCE y su cadena de evidencias |
| `ros2_gazebo/sim/` | mundo, lanzadores, scripts (`scripts/start_sim.sh`, `stop_sim.sh`, `check_sim.sh`), contenedor de la demo del rover y resultados |

## Importación

`pip install -e .` instala `ros2_gazebo` junto con `mission_control` (`pyproject.toml` incluye `src` y `gazebo`).
Los scripts de `sim/scripts/` ponen `PYTHONPATH` con la raíz, `src` y `gazebo`.

## Hashes y evidencia histórica

La comprobación previa fija el sha256 de varios ficheros. Tras el traslado de
`tools/` y `simulation/ros2_gazebo/` a este paquete, los hashes se han vuelto a fijar con
los ficheros nuevos. Las claves que aparecen en la evidencia sellada mantienen la ruta
histórica (`tools/…`, `simulation/ros2_gazebo/…`); `ros2_gazebo/pin_names.py` las traduce a la
ruta actual y `src/mission_control/resources/relocations.json` recoge todas las rutas trasladadas.

La cadena de estado del simulador (`missions/generated`) queda como historia. El próximo
arranque en vivo necesita una autorización nueva, igual que antes, porque el contenedor
`tfg-ardupilot-gazebo` está parado desde el reinicio del equipo.
