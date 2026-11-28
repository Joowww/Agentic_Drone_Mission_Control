# Recuperar Gazebo Harmonic sin perjudicar el baseline SITL nativo (28/11/2026)

**Inspección de solo lectura.** No he arrancado ningún contenedor ni simulación. La conclusión: **es viable en
principio, pero no hay ninguna mejora pequeña y verificable que se pueda aplicar hoy sin ejecutar simulaciones**, así
que esta vez no se ha tocado código.

## Estado del entorno

| Elemento | Estado |
|---|---|
| Contenedor `tfg-ardupilot-gazebo` | ROS 2 Humble, Gazebo Harmonic y ArduPilot (`ardupilot/ardupilot-dev-ros:tfg`); parado (`Exited (255)`). Red **`bridge`** y dispositivo **`/dev/dxg`** (GPU de WSL) |
| Imágenes de la demo del rover | `tfg-rover-demo-harmonic*` (20261124): red `internal`, sin dispositivos, `cap_drop ALL` |
| Lanzadores | `simulation/ros2_gazebo/launch/tfg_demo_2drones.launch.py`, `tfg_rover_only.launch.py`, `tfg_demo.launch.py` |
| Baseline integrado | ArduPilot SITL **nativo** (`tfg/safeflight-sitl-base`) con `--network none`, sin Gazebo |

## Rendimiento medido (documentado, no se ha vuelto a medir)

| Configuración | RTF | Fuente |
|---|---|---|
| 2 drones con cámaras de gimbal | 0,045 | `docs/simulation-recovery-2026-11-11.md` |
| 2 drones sin cámara / puente reducido | 0,237–0,258 | A/B del 12/11: el puente ROS no es el cuello de botella |
| 1 dron sin cámara | 0,413 | `docs/simulation-one-drone-experiment-2026-11-12.md` |

**Cuello de botella:** el cálculo por paso del hilo principal de Gazebo, con *lockstep* de ArduPilot por vehículo. El
coste escala con el número de vehículos, y las cámaras lo multiplican.

## ¿Sirven los adaptadores actuales?

- **MAVLink: sí.** Con `--model JSON`, ArduPilot SITL sigue exponiendo los mismos endpoints TCP (5760 + 10·i) y la
  misma identidad (SYSID, `SIM_SPEEDUP`, identificadores de placa a cero). `MavlinkSitlAdapter`, `admission.check` y el
  contrato de finalización no dependen del motor de física.
- **Acreditación: no tal como está.** `_accredit` exige `{"backend": "ARDUPILOT_SITL", "network_interfaces": ["lo"]}`,
  y el contenedor actual de Gazebo tiene `bridge` y `/dev/dxg`. **No se debe relajar esa comprobación**: hace falta un
  contenedor de Gazebo aislado igual que el SITL nativo.
- **Tiempos:** con RTF de unos 0,25, cada fase dura alrededor de 4 veces más en tiempo de reloj. El vuelo de un dron,
  de 47 s, pasaría a unos 190 s, y el del rover, de 40 s, a unos 160 s. Caben en los topes actuales (`execute_s` 600,
  máximo 900), pero la admisión (240 s para GPS, home y EKF) quedaría justa.

## Plan de transición acotado

Se haría en una rama experimental. El baseline, la política y la acreditación no cambian.

1. **Contenedor de Gazebo aislado:** servidor *headless*, sin GUI ni cámaras, `--network none`, sin `/dev/dxg` (render
   por CPU desactivado) y `GZ_IP=127.0.0.1`. Se lanzan los mismos tres vehículos con `--model JSON`.
   **Criterio:** dentro del contenedor solo existe `lo`, y los tres heartbeats con el SYSID correcto.
2. **Medir el RTF de 2+1 en ese contenedor**, con el reloj de Gazebo frente al del host, en reposo y en vuelo.
   **GO si RTF ≥ 0,5; NO-GO si es menor de 0,25.**
3. **Acreditación propia del backend:** `ARDUPILOT_SITL_GAZEBO_ISOLATED`, con la misma prueba de `lo` y además el
   proceso `gz sim -s` observado. No es un alias del backend nativo.
4. **Tiempos escalados:** presupuestos según el RTF medido y registrado en `run.json`, sin superar los topes actuales.
5. **La misma misión:** los planes de los agentes, con los mismos hashes; un vuelo bajo revisión GO / NO-GO y aprobaciones de operador nuevas.
6. **Visualización:** el visor de la demo ya muestra trayectorias y eventos desde el `tlog`, y no necesita la GUI de Gazebo.

**Bloqueos:**
- los pasos 1, 2 y 5 requieren arrancar simulaciones, que necesitan tu autorización;
- si el RTF con 2+1 no llega a 0,25, conviene demostrar Gazebo con un solo vehículo (RTF 0,41) y mantener el baseline nativo para la misión conjunta.

**No requiere** cambiar autorizaciones protegidas, la política pasiva ni los failsafes.
