# Observación MAVLink de solo lectura (`tfg.link-observation/1`) y vista para SafeFlight (`tfg.safeflight-observation/1`)

**Estado:** implementado en `feature/live-mavlink-observation`. Probado con:
- el replay sellado del vuelo REAL_SITL `EXE-240672bc97e8`;
- tramas sintéticas;
- un socket UDP local (loopback) que recibe tramas en el momento.

**No se ha probado con SITL vivo:** no se ha arrancado ningún simulador ni se ha conectado hardware.

| | |
|---|---|
| Código | `multiagent/supervisor/live_observation.py` |
| Tests | `tests/test_live_observation.py` |
| Fixtures para SafeFlight | `tests/contract_fixtures/safeflight_observation_v1/` |
| Constructor de las fixtures | `experiments/safeflight_observation_fixtures/build.py` |

## 1. Qué reutiliza y qué añade

**No es un segundo observador.** El estado de la tarea lo calcula el observador acreditado existente
(`task_observer.read_frames` y `task_observer.snapshot`, perfil `task-snapshot/1` de `tfg.mission-observation/1`), con
sus reglas sin cambios:
- antigüedad máxima de 3 s;
- identidad del SYSID;
- en tierra solo con `EXTENDED_SYS_STATE`;
- finalización solo con `completion.assess_copter_execution`.

**Lo comprueba un test:** sobre el vuelo sellado, en tres instantes, los campos clasificados que produce este módulo
son idénticos a los de `task_observer.recorded_execution`.

**Lo que añade:**
1. **Fuentes**, cuya clase fija el código (§2).
2. **Una capa de enlace** por SYSID y componente (§3).
3. **Un registro `VEHICLE_STATE` con el perfil `vehicle-telemetry/1`**, con la telemetría del vehículo (§4). Lleva el
   mismo contrato, las mismas clases de campo (`OBSERVED`, `DERIVED`, `UNKNOWN`) y la misma regla de antigüedad.
4. **Una vista opcional para SafeFlight**, en un fichero distinto del histórico (§6).

## 2. Clases de fuente

| Clase | Fuente | Procedencia del registro | Condición |
|---|---|---|---|
| `LIVE` | `UdpListener`: tramas recibidas **ahora** en un puerto UDP que este proceso abre (solo recepción) | `LIVE_MAVLINK` | el reloj del propio vehículo no contradice un enlace vivo (abajo) |
| `REPLAY` | `TlogReplay`: un `tlog` de pymavlink | `REPLAY_RECORDED_SITL` | el fichero figura con su hash en un `SHA256SUMS` de la evidencia (`task_observer.sealed_entry`) |
| `SYNTHETIC` | `SyntheticFeed`: tramas construidas por tests y ejemplos (`encode`) | `SYNTHETIC` | siempre, digan lo que digan las tramas |
| `UNKNOWN` | un `tlog` sin sellar o alterado (`NOT_SEALED`, `SEAL_MISMATCH`), o un vehículo `LIVE` rebajado | **ningún registro**: solo el estado con los motivos | — |

**Quien llama no elige la clase.** La fija el tipo de fuente.

**Un vehículo de una fuente `LIVE` pasa a `UNKNOWN` cuando:**
- `SYSTEM_TIME` indica que arrancó hace más de 24 h, o que su reloj va por delante de la recepción. Sería contenido
  antiguo reenviado al socket, es decir, un posible replay.
- la antigüedad del último latido no coincide entre el reloj de pared y el monotónico de recepción, con el margen de
  `task_observer` (0,5 s + 5 %).

**Por qué la comprobación usa el instante de arranque:**
- `SYSTEM_TIME.time_unix_usec` vale 0 hasta que el GPS fija la hora. Entonces la comprobación queda como
  `NOT_AVAILABLE` y no se concluye nada.
- En el vuelo sellado, la hora simulada va unos 30 s por detrás de la de recepción (RTF < 1), pero el instante de
  arranque derivado (`time_unix_usec − time_boot_ms`) es **constante**.
- Por eso se compara ese instante de arranque y no la hora simulada.

**Límite:** `LIVE` acredita la **recepción**, no la identidad del emisor. Quién puede enviar a ese puerto lo decide el
operador (`127.0.0.1`, un puerto dedicado). La vinculación de SYSID y tipo de vehículo sigue siendo la del manifiesto
y del ejecutor.

## 3. Capa de enlace

Cada par (SYSID, componente) de una fuente tiene su propio contador.

**Qué describe al vehículo:** solo las tramas del SYSID vinculado y de su componente autopiloto (1). Nada más.

| Situación | Tratamiento |
|---|---|
| CRC incorrecto en un mensaje que se decodifica | descartado; `crc_errors` |
| Mensaje que este módulo no decodifica | contado (`unknown_messages`), nunca usado |
| Trama idéntica ya recibida (datagrama duplicado, dos salidas) | descartada; `duplicates` |
| Hueco en la secuencia | `lost_estimate` |
| Secuencia hasta 16 por detrás de la última | trama tardía, descartada; `out_of_order` |
| Secuencia muy por detrás | el emisor reinició su secuencia; `sequence_restarts` |
| `time_boot_ms` retrocede ≤ 2 s en el mismo mensaje | mensaje retrasado, descartado; `delayed_dropped` |
| `time_boot_ms` retrocede > 2 s | **reinicio** del vehículo: se borran los valores anteriores. Se conserva el historial de armado, así que una tarea que ya armó nunca vuelve a `NOT_STARTED` |
| Latido separado del anterior más de 3 s | `heartbeat_losses`, `max_heartbeat_gap_s`; con la antigüedad actual, `link: DISCONNECTED` en la tarea |
| Posición que implica más de 60 m/s | `POSITION_JUMP`: la posición queda en `UNKNOWN` hasta un par coherente |
| Latitud o longitud fuera de rango | descartada |
| Latido de algo que no es un autopiloto (`autopilot ≠ 3`) en el componente 1 | no es el vehículo; se anota |
| Cambio de `MAV_TYPE` | anotado; la tarea compara con la clase vinculada |
| Otro componente del SYSID vinculado (cámara 100, gimbal…) | contado en `other_components`; nunca se mezcla |
| SYSID no vinculado | contado en `unbound_sysids`; si es un autopiloto, la identidad de la tarea queda en `UNKNOWN` (`FOREIGN_AUTOPILOT_SYSIDS`) |
| Dos vehículos vinculados al mismo SYSID | rechazado al construir el observador |

## 4. Datos que acredita

Cada campo es `OBSERVED` solo si llega de un mensaje del SYSID vinculado con antigüedad ≤ 3 s. Si no, es `UNKNOWN`
con su motivo (`STALE`, `NOT_RECEIVED`, `POSITION_JUMP`…). Nunca se usa el último valor conocido.

| Campo | Mensaje | Nota |
|---|---|---|
| `mode`, `armed`, `system_status` | `HEARTBEAT` | nombre de modo de Copter o Rover según la clase vinculada |
| `position` | `GLOBAL_POSITION_INT` (lat, lon) | `UNKNOWN` sin fijación (lat y lon a 0) o tras un salto |
| `altitude_msl_m` | `GLOBAL_POSITION_INT.alt` | estimación AMSL del autopiloto |
| `altitude_relative_home_m` | `GLOBAL_POSITION_INT.relative_alt` | sobre el *home* del autopiloto, **no sobre el suelo** |
| `altitude_agl_m` | `TERRAIN_REPORT.current_height` con datos cargados (`spacing`, `loaded` > 0, `pending` = 0), o `DISTANCE_SENSOR` orientado hacia abajo (25) y dentro de su rango | **en cualquier otro caso, `UNKNOWN`:** una altitud relativa o GPS nunca se convierte en AGL. En el vuelo sellado el `TERRAIN_REPORT` llega vacío, así que no hay AGL |
| `velocity_mps` | `GLOBAL_POSITION_INT.vx/vy/vz` | norte, este y arriba; también la horizontal |
| `heading_deg` | `GLOBAL_POSITION_INT.hdg` | `UNKNOWN` si es 65535 |
| `attitude_deg` | `ATTITUDE` | alabeo, cabeceo y guiñada |
| `gps` | `GPS_RAW_INT` | tipo de fijación y satélites |
| `landed_state` | `EXTENDED_SYS_STATE` | ArduRover informa `UNDEFINED` |
| `battery_percent` | `SYS_STATUS.battery_remaining` | −1 cuenta como desconocido |

**Del registro de tarea de `task_observer`:**
- `task_state`, `link`, `available`;
- `at_declared_start`, `waypoint_error_m` (solo con el objetivo declarado por el ejecutor);
- `autopilot_failsafe`, `completion`.

**Lo que no acredita:**
- el waypoint activo, porque el enlace no lo dice;
- la altura sobre el suelo sin terreno ni telémetro;
- la velocidad aerodinámica;
- la finalización por aterrizar, desarmar o llegar a la última coordenada.

**Ejemplo del vuelo sellado:** entre el desarme de `drone_01` en tierra y la decisión `RESULT` del coordinador, la
tarea es `UNKNOWN`. Hay un test que lo comprueba.

**Instante del registro:** `clock.utc` es la recepción **más antigua** entre los valores observados que se usan (reloj
de pared, `TLOG_RECEIPT`). El reloj monotónico solo mide antigüedades.

## 5. Diferencias entre LIVE y REPLAY

| | LIVE | REPLAY |
|---|---|---|
| Origen | socket UDP abierto por este proceso, ahora | `tlog` sellado en una evidencia |
| Hora de cada trama | la de recepción, tomada a la llegada (pared y monotónica) | la de recepción grabada por pymavlink |
| Instante de la observación | la hora actual del host | el corte pedido (`--at`) |
| `live_check` | antigüedad del latido en los dos relojes e instante de arranque del vehículo | `null` |
| Fin de los datos | latido > 3 s → `DISCONNECTED` | después de la última trama → `RECORDING_ENDED`, nunca una pérdida |
| Finalización de la tarea | solo con un informe de finalización de confianza; en vivo no hay ninguno conectado, así que nunca `COMPLETED` | el informe del ejecutor, desde su decisión `RESULT` |
| Evidencia | `--out/recording.tlog`, escrito a la llegada. Al sellarlo con un `SHA256SUMS`, se puede releer como REPLAY | ya sellada |

**Lo comprueba un test:** las mismas tramas, recibidas por el socket y después releídas de la grabación sellada, dan
los mismos valores. Solo cambian la clase, la procedencia y `live_check`.

## 6. Vista para SafeFlight: `<dir>/observation.json`

**Formato:** un snapshot `safeflight.supervisor-view/2`, que la copia fijada de `SupervisorFleetAdapter` acepta. Lleva
la extensión `observation` (`tfg.safeflight-observation/1`) y **nunca** una extensión `mission`.

**Vehículos de la vista** (`vehicles[]`):
- `state`: el `task_state` del observador: `NOT_STARTED`, `RUNNING`, `COMPLETED` o `UNKNOWN`;
- `position` `{lat, lon}`, sin altitud;
- `relative_altitude_m` (relativa al *home*);
- `horizontal_speed_mps`, `vertical_up_mps`;
- `mode`: los modos que el consumidor no admite, como HOLD o MANUAL del rover, salen como `UNKNOWN`;
- `armed`;
- `errors`: los campos `UNKNOWN` con su motivo;
- `timestamp`: la recepción más reciente.

**Extensión `observation`:**

| Campo | Valor |
|---|---|
| `source_class` | `LIVE`, `REPLAY` o `SYNTHETIC`; `UNKNOWN` nunca se publica |
| `live` | solo para `LIVE` |
| `is_execution_record` | `false` |
| `authority` | `"NONE"` |
| `commands_sent`, `execution_authorized` | 0 y `false` |
| `vehicles[]` | SYSID, componente, procedencia, `event_id` de los registros, clase de cada campo, las tres altitudes por separado (`agl_m` es `null` sin fuente), actitud y contadores del enlace |

**Bloque `exchange`:** `tfg.safeflight-observation-exchange/1`, con:
- el mismo hash canónico que `current.json`;
- `content`: `LIVE_OBSERVATION`, `REPLAY_OBSERVATION` o `SYNTHETIC_OBSERVATION`;
- `live_telemetry: true` solo en LIVE;
- `authority: "NONE"`.

**Publicación:** con el mismo reemplazo atómico y los mismos permisos que `current.json` (`0600` por defecto,
`--file-access`; `safeflight-mission-v1.md` §8.1). Se rechaza una vista anterior a la publicada.

**Los dos ficheros no se pueden confundir:**
- el lector de `current.json` rechaza `observation.json` (`EXCHANGE_SCHEMA_NOT_SUPPORTED`);
- `parse_view` rechaza `current.json` (`OBSERVATION_EXCHANGE_SCHEMA`);
- publicar una observación no toca `current.json`.

**El lector de la vista (`read_view`) rechaza:**
- una extensión `mission`;
- `source_class` desconocida o `UNKNOWN`;
- un `live` incoherente con la clase;
- cualquier autoridad;
- un `run_id` que no empiece por `OBS-`;
- estados fuera de los cuatro de la tarea;
- un `COMPLETED` sintético o sin el registro de la tarea;
- un AGL que no sea `OBSERVED`.

**Qué tiene que hacer SafeFlight para mostrarla:**
1. Leer `observation.json` con el mismo procedimiento que `current.json` (`safeflight-mission-v1.md` §8.4), con el
   esquema de intercambio de la observación.
2. Usar **otra instancia** del adaptador, o un panel aparte. Así no se mezcla con el histórico, y su regla de
   «snapshot posterior» no compara instantes de los dos ficheros.
3. Mostrar `source_class` y `live` de forma destacada:
   - `REPLAY` y `SYNTHETIC` nunca se presentan como vivos;
   - `authenticated_live_telemetry` sigue siendo `false` en el consumidor actual, y es correcto: la recepción no
     autentica al emisor.
4. Conservar la extensión. Hoy el consumidor la ignora, así que se pierden:
   - las tres altitudes;
   - la clase de cada campo;
   - los contadores del enlace;
   - el SYSID.
5. Aceptar los modos HOLD y MANUAL del rover, o seguir mostrándolos como `UNKNOWN`.
6. Mantener su regla de antigüedad: más de 5 s es `stale`.

## 7. Frontera de mando

Todo lo siguiente está comprobado en los tests:
- **sin envío:** el módulo no llama a `send`, `sendto`, `sendall` ni `sendmsg`; no usa `mavutil` ni una conexión
  pymavlink; `UdpListener` no tiene ningún método de envío. `encode` solo construye tramas para fixtures y tests.
- **sin permisos sobre la misión:** no importa `multi_vehicle`, `plan_hold`, `operator_auth`, `approval`,
  `operator_console` ni `sitl_mavlink_adapter`. No crea aprobaciones, no libera retenciones, no activa misiones y no
  llama al ejecutor.
- **sin autoridad en los registros:** todos llevan `commands_sent: 0` y `execution_authorized: false`, que el
  validador de `tfg.mission-observation/1` exige.
- **solo las tareas llegan al motor:** el puente de adaptación solo acepta los registros de tarea. Un registro
  `vehicle-telemetry/1` se rechaza.
- **sin entrega viva al Supervisor:** `observation_adapter.deliver` sigue rechazando `LIVE_MAVLINK` hacia el
  Supervisor (`mission-observation-v1.md` §5).
- **sin autoridad en la vista:** declara `authority: "NONE"`. Un `APPROVED` en ella se rechaza.
- **grabaciones sin sobrescribir:** la grabación se abre en modo de creación exclusiva; nunca sobrescribe otra.

## 8. Uso

**Replay del vuelo sellado,** con publicación opcional:

```bash
mkdir -p /tmp/sf-exchange
.venv/bin/python -m multiagent.supervisor.live_observation replay \
  --mission evaluation/first_agent_sitl_review_20261128/proposal/real-sitl-mission \
  --run evaluation/first_agent_sitl_flight_20261128/runs/SUP-20261128T143626Z-cfd65e71bf__EXE-240672bc97e8 \
  --telemetry evaluation/first_agent_sitl_flight_20261128/telemetry \
  --at 2026-11-28T14:44:10+00:00 --out /tmp/obs-replay --exchange-dir /tmp/sf-exchange
```

**Resultado:**
- 6 registros: telemetría y tarea de los tres vehículos, todos `REPLAY_RECORDED_SITL`;
- `/tmp/obs-replay/timeline.jsonl` y `status.json`;
- `/tmp/sf-exchange/observation.json` (`REPLAY_OBSERVATION`).

**Escucha en vivo, solo recepción.** Preparado, pero no se ha ejecutado contra SITL:

```bash
.venv/bin/python -m multiagent.supervisor.live_observation listen --udp 127.0.0.1:14561 \
  --bind drone_01=1:ArduCopter --bind drone_02=2:ArduCopter \
  --mission <misión> --execution <EXE-…> --duration 60 --interval 1 --out <directorio nuevo> \
  [--exchange-dir <dir>]
```

Escribe:
- `recording.tlog`;
- `timeline.jsonl`;
- `status.json`, con la clase y los contadores de cada vehículo;
- si se indica `--exchange-dir`, `observation.json` una vez por segundo.

## 9. Qué falta para probarlo con dos SITL

1. **Una salida MAVLink pasiva por instancia hacia el puerto del observador.** Por ejemplo, una salida UDP adicional
   en SITL (`--serial1 udpclient:127.0.0.1:14561`) o una salida `--out` de MAVProxy.
   - El ejecutor sigue con su TCP 5760/5770 sin cambios.
   - Es una modificación del perfil de arranque (`tools/simulation_profiles.py`). Necesita su propia revisión y
     autorización.
2. **Tasas de mensajes en ese puerto.** Configurarlas en los parámetros de SITL (`SR1_*`).
   - El observador no las puede pedir, porque no envía nada (no manda `REQUEST_DATA_STREAM`).
   - Sin ellas solo llega el latido.
3. **Comprobar en vivo:**
   - que `SYSTEM_TIME` da un instante de arranque reciente tras la fijación GPS;
   - el retraso y las pérdidas reales del enlace con dos vehículos;
   - que el contenido de `recording.tlog` coincide con el `tlog` del ejecutor.
4. **Sellar la grabación** en la evidencia (`SHA256SUMS`) para releerla como REPLAY.
5. **Conectar un informe de finalización de confianza al observador vivo.** Sin él, la tarea viva nunca es
   `COMPLETED`, y es intencionado.
6. **Lo que depende de la autorización operativa:** sigue deshabilitada, y sin ella no hay ejecuciones SITL nuevas
   (`ESTADO_FINAL_Y_PENDIENTES.md`, P1).
