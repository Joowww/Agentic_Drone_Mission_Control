# ros2_gazebo

Backend de simulación con ROS 2 Humble, ArduPilot SITL y Gazebo Harmonic. Es un paquete
Python propio (`ros2_gazebo`), separado del sistema de agentes de `src/mission_control`.
Los vuelos SITL de la memoria usan el SITL nativo de `tools/multivehicle_sitl/`, no este backend.

## Contenido

| Ruta | Contenido |
|---|---|
| `ros2_gazebo/simulation_lifecycle.py` | arranque, parada y comprobación previa del simulador (`python -m ros2_gazebo.simulation_lifecycle`) |
| `ros2_gazebo/simulation_profiles.py` | perfiles: `fleet_<N>d_<M>r` (N drones y M rovers) y los perfiles con nombre (`two_drones`, `rover_only`, …) |
| `ros2_gazebo/vehicle_execution_lock.py` | cerrojos de ejecución por vehículo |
| `ros2_gazebo/preflight_graph/` | prevuelo virtual |
| `ros2_gazebo/rover_*`, `rover_xrce_trace/` | control del rover, trazas XRCE y su cadena de evidencias |
| `ros2_gazebo/sim/` | mundo, lanzadores, scripts (`scripts/start_sim.sh`, `stop_sim.sh`, `check_sim.sh`), contenedor de la demo del rover y resultados |

## Flotas de N drones y M rovers

```bash
.venv/bin/python -m ros2_gazebo.simulation_lifecycle start --headless --profile fleet_2d_1r
.venv/bin/python -m ros2_gazebo.simulation_lifecycle stop
```

`fleet_<N>d_<M>r` lanza N drones sin cámara y M rovers sin lidar en el mundo `runway`
(N ≥ 1, N + M ≤ 63). La identidad es la misma que en el SITL nativo: primero los drones,
luego los rovers; la instancia i tiene SYSID i+1, interfaz `/ap/v<i+1>` y puerto 5760+10·i.
Los drones se colocan en fila en y=0 desde x=-2 y los rovers en y=-3 desde x=0, cada 4 m.

Con más vehículos la simulación va más lenta (2 drones + 1 rover ≈ 0,14 del tiempo real;
4 + 2 ≈ 0,08 en este equipo) y las interfaces DDS tardan más en aparecer.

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
