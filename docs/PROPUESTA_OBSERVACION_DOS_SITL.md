# Propuesta: observación pasiva de SITL vivos hacia `observation.json`

**Estado: propuesta para revisar. No se ha aplicado ningún cambio al arranque ni se ha ejecutado nada.** Todo lo
que necesita un SITL nuevo queda pendiente de la autorización operativa, que sigue deshabilitada.

**Objetivo:** que el observador de solo lectura (`live_observation listen`) reciba en vivo la telemetría de los dos
drones (y, si se quiere, del rover) y publique `observation.json` con la clase `LIVE`, sin tocar los enlaces del
ejecutor y sin enviar nada a los autopilotos.

## 1. Dónde está el cambio

- **`tools/simulation_profiles.py` no lanza este SITL.** Describe los perfiles de Gazebo/ROS (`two_drones`,
  `two_drones_rover`, …): paquete, launch, mundo y puertos esperados. La ejecución de tres vehículos
  `EXE-240672bc97e8` usó el SITL nativo aislado de `tools/multivehicle_sitl/start_sitl.sh`: un contenedor con
  `--network none`, tres procesos `arducopter`/`ardurover` con `-I0/-I1/-I2`, y el ejecutor en otro contenedor que
  comparte su espacio de red (`run_mission.sh`).
- **Propuesta:** el cambio va en `tools/multivehicle_sitl/start_sitl.sh` (§3), más un script nuevo para lanzar el
  observador (§5). `simulation_profiles.py` no cambia en esta fase. Si más adelante se quiere lo mismo con Gazebo,
  se añadiría allí un campo declarativo con el puerto de observación, como dato y sin lanzar nada (segunda fase,
  con su propia revisión).

## 2. Puertos por vehículo

Todo vive en el loopback del contenedor aislado: nada sale del equipo.

| Vehículo | Instancia | SYSID | Ejecutor (sin cambios) | SERIAL1 hoy (sin uso) | SERIAL1 propuesto | Observador |
|---|---|---|---|---|---|---|
| `drone_01` | `-I0` | 1 | TCP 5760 (canal 0) | TCP 5762, escucha | `udpclient:127.0.0.1:14561` | UDP 14561 |
| `drone_02` | `-I1` | 2 | TCP 5770 (canal 0) | TCP 5772, escucha | `udpclient:127.0.0.1:14561` | UDP 14561 |
| `rover_01` (opcional) | `-I2` | 3 | TCP 5780 (canal 0) | TCP 5782, escucha | `udpclient:127.0.0.1:14561` | UDP 14561 |

- **Un solo puerto de observación, separado por SYSID.** El observador ya separa vehículos por SYSID y componente
  (probado), y `listen` acepta varias asociaciones `--bind`. Puertos distintos por vehículo exigirían varios
  receptores escribiendo el mismo `observation.json`, así que se descarta.
- Los valores por defecto de SITL salen de `libraries/AP_HAL_SITL/SITL_State.h` en el árbol instalado: SERIAL0
  `tcp:0:wait`, SERIAL1 `tcp:2`, base 5760 + 10·instancia. `SERIAL1_PROTOCOL` vale MAVLink2 por defecto
  (`AP_SerialManager.cpp`).

## 3. Cambio propuesto en `start_sitl.sh` (no aplicado)

Por instancia, dentro de `LAUNCH`:

```bash
# id.parm de cada instancia: solo canal 1 (MAV2_*); el canal 0 del ejecutor no se toca
printf "MAV2_RAW_SENS 0\nMAV2_EXT_STAT 2\nMAV2_RC_CHAN 0\nMAV2_RAW_CTRL 0\nMAV2_POSITION 4\nMAV2_EXTRA1 4\nMAV2_EXTRA2 2\nMAV2_EXTRA3 1\nMAV2_PARAMS 0\nMAV2_ADSB 0\n" >> /sitl/i$i/id.parm
# intervalos por fichero del canal 1, en el directorio de trabajo de la instancia: EXTENDED_SYS_STATE (245) a 2 Hz
printf "245 500\n" > /sitl/i$i/message-intervals-chan1.txt
# y en la línea de cada autopiloto, además de lo que ya tiene:
#   --serial1 udpclient:127.0.0.1:14561
```

**Por qué `MAV2_*` y no `SR1_*`:** en el ArduPilot instalado, las tasas por canal están en el grupo `MAV` con un
subgrupo por canal: `MAV1_*` es el canal 0 y `MAV2_*` el canal 1 (`GCS.cpp`, `AP_SUBGROUPVARPTR(_chan[1], "2", …)`).
Lo que antes era `SR1_POSITION` aquí es `MAV2_POSITION`. Hay que confirmar el nombre en la lista de parámetros del
binario antes de aplicar (§6).

**Qué trae cada flujo** (`GCS_MAVLink_Parameters.cpp`) y qué campo del observador alimenta:

| Parámetro | Hz | Mensajes que usa el observador |
|---|---|---|
| `MAV2_POSITION` | 4 | `GLOBAL_POSITION_INT`: posición, MSL, relativa, velocidad, rumbo |
| `MAV2_EXTRA1` | 4 | `ATTITUDE` |
| `MAV2_EXT_STAT` | 2 | `SYS_STATUS` (batería), `GPS_RAW_INT` |
| `MAV2_EXTRA2` | 2 | `VFR_HUD` (no se decodifica; poco coste) |
| `MAV2_EXTRA3` | 1 | `SYSTEM_TIME` (comprobación de reloj), `TERRAIN_REPORT` y `DISTANCE_SENSOR` (únicas fuentes de AGL), `BATTERY_STATUS` |
| `message-intervals-chan1.txt` | 2 | `EXTENDED_SYS_STATE` (estado de aterrizaje): no pertenece a ningún flujo, y el observador no puede pedirlo |
| — | 1 | `HEARTBEAT`, siempre |

Con las antigüedades del observador (3 s por campo), 1 Hz basta para `SYSTEM_TIME` y 2–4 Hz para el resto. Todo
va por loopback: unos pocos KB/s por vehículo.

## 4. Sin colisiones ni interferencias con los enlaces existentes

- **El canal del ejecutor no cambia:** el TCP 5760/5770/5780 (canal 0, `MAV1_*`) queda igual, y el ejecutor sigue
  pidiendo sus flujos con `REQUEST_DATA_STREAM`. Esas peticiones solo cambian las tasas del canal 0; `MAV2_*` y el
  fichero `…-chan1.txt` solo afectan al canal 1.
- **Lo que se libera:** SERIAL1 deja de escuchar en TCP 5762/5772/5782. Ningún componente actual usa esos puertos
  (el ejecutor y `sitl_observe` usan 5760/5770/5780).
- **UDP 14561 dentro del contenedor:** no choca con 14550 (convención de GCS), ni con 14560/14561 de
  `tools/safeflight_sitl` (otro contenedor y otro espacio de red, y `--network none` aquí).
- **Desaconsejado: el observador TCP antiguo (`observe.sh` / `sitl_observe`).** Se conecta al mismo TCP 5760/5770
  que usa el ejecutor. La propuesta no lo usa: el observador nuevo solo recibe en su propio puerto UDP.
- **Failsafe de GCS (`FS_GCS_ENABLE 1`):** ArduPilot lo dispara si deja de recibir latidos del GCS
  (`MAV_GCS_SYSID`) en cualquier canal. Un observador que enviara latidos podría **ocultar** la pérdida del
  ejecutor. El observador no envía ninguno, y esa es una razón de seguridad, no solo de estilo, para exigir que sea
  estrictamente pasivo (§5).
- **Encaminamiento MAVLink:** ArduPilot reenvía a otros canales mensajes que ha visto en uno. El canal 1 puede
  recibir copias de mensajes del ejecutor (SYSID 255 o el del adaptador). El observador los cuenta como componentes
  ajenos y nunca los mezcla con el vehículo (probado). Como el observador no envía nada, ArduPilot no aprende
  ninguna ruta hacia el canal 1.

## 5. Cómo comprobar que el observador es estrictamente pasivo

**Ya comprobado offline** (`tests/test_live_observation.py`, `tests/test_observation_replay.py`):
- el módulo no tiene ninguna llamada a `send`, `sendto`, `sendall` ni `sendmsg`;
- no usa `mavutil` ni conexiones pymavlink, y `UdpListener` no tiene método de envío;
- no importa nada de aprobaciones, retenciones ni del ejecutor;
- todos los registros llevan `commands_sent: 0` y `authority: NONE`.

**Propuesto para la ejecución en vivo** (pequeño, revisable):
1. **Guardia en tiempo de ejecución con audit hooks de CPython.** Antes de abrir el socket, el proceso del
   observador instala `sys.addaudithook`, que aborta ante `socket.connect`, `socket.sendto` y `socket.sendmsg`.
   Comprobado en este Python 3.12: esos eventos se emiten, y `send` sobre un UDP no conectado falla sin `connect`.
   Así, cualquier intento de envío termina el proceso en vez de llegar al vehículo.
2. **Contenedor del observador:** `docker run --network container:tfg-multivehicle-sitl --cap-drop ALL
   --read-only`, con el repositorio en solo lectura y solo dos montajes escribibles: el directorio de salida nuevo y
   el directorio de intercambio. Sin `docker.sock` y sin acceso a `approvals/` ni a `runs/`.
3. **Comprobación cruzada:** el `tlog` del ejecutor (canal 0) y el `recording.tlog` del observador (canal 1) deben
   dar la misma secuencia de modos, armados y posiciones del mismo SYSID. Las diferencias solo pueden ser de tasa.
   Además, el informe del ejecutor no debe mostrar ningún `COMMAND_ACK`, `STATUSTEXT` ni cambio de modo atribuible
   al canal 1.
4. **Prueba de failsafe:** con el observador en marcha, la parada del ejecutor debe seguir disparando el failsafe
   de GCS en el tiempo configurado. Demuestra que el observador no lo enmascara.

## 6. Qué se puede validar offline, sin SITL

| Validación | Cómo |
|---|---|
| Nombres de parámetros y del fichero de intervalos | sobre el árbol ArduPilot instalado (sin ejecutar): `MAV2_*` en `GCS_MAVLink_Parameters.cpp` + `GCS.cpp`, formato `msgid intervalo_ms` en `get_intervals_from_filepath` (`GCS_Common.cpp`). Hecho para esta propuesta; falta un test que lo fije |
| Que el `LAUNCH` generado contiene exactamente los argumentos y ficheros esperados | test que construye la cadena `LAUNCH` sin ejecutar Docker |
| Tres SYSID por un solo puerto | test de loopback: un emisor **de test** reenvía tramas de los tres `tlog` sellados a `127.0.0.1:<puerto efímero>` y `listen` publica `LIVE` con los tres vehículos (hoy hay un test de loopback con tramas sintéticas) |
| Guardia de audit hooks | test que intenta `sendto` y `connect` con la guardia instalada y comprueba que se aborta |
| Ausencia de colisiones de puertos | test que reúne los puertos declarados (5760/5770/5780, 14561) y los compara con los de `tools/safeflight_sitl` y del observador antiguo |
| Contrato, vista, relación con `current.json` y SafeFlight | ya cubierto por las fixtures y los 49 tests del replay |

## 7. Qué requiere un SITL nuevo y la autorización operativa

- arrancar el contenedor con el lanzador modificado;
- confirmar que llegan los mensajes del §3 con esas tasas, que `SYSTEM_TIME` da un arranque reciente tras la
  fijación GPS (clase `LIVE` sin degradarse) y que los relojes coinciden;
- medir el retraso y las pérdidas reales con dos o tres vehículos;
- ejecutar una misión con el ejecutor mientras se observa (comprobaciones 3 y 4 del §5);
- sellar el `recording.tlog` del observador en la evidencia, para poder releerlo después como REPLAY;
- conectar un informe de finalización de confianza al observador vivo; sin él, una tarea viva nunca es
  `COMPLETED`, y es intencionado.

Las misiones nuevas necesitan la autorización operativa firmada, deshabilitada en este equipo
(`ESTADO_FINAL_Y_PENDIENTES.md`, P1 4). Arrancar solo el SITL sin misión, para comprobar los flujos, es también una
ejecución nueva y necesita su propia autorización explícita.

## 8. Orden propuesto

1. Revisión de esta propuesta.
2. Incremento offline: el cambio de `start_sitl.sh` detrás de una opción explícita (p. ej.
   `OBSERVER_PORT=14561`; sin ella, el lanzador queda exactamente como hoy), la guardia de audit hooks, el script
   del observador y los tests del §6. Sin ejecutar nada.
3. Con autorización: un arranque sin misión para comprobar los flujos del §3 y la pasividad.
4. Con la autorización operativa: una misión observada en vivo y su comparación con el `tlog` del ejecutor.

**Nota aparte:** `start_sitl.sh` y `observe.sh` tienen rutas de un usuario como valores por defecto (`ARDU_WS`,
`DEPS`). Conviene convertirlas en variables obligatorias en el incremento del paso 2.
