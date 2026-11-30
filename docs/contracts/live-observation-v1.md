# Observación MAVLink de solo lectura (`tfg.link-observation/1`) y vista para SafeFlight (`tfg.safeflight-observation/1`)

**Estado:** implementado en `feature/live-mavlink-observation`. Probado con:
- el replay sellado del vuelo REAL_SITL `EXE-240672bc97e8`;
- tramas sintéticas;
- un socket UDP local (loopback) que recibe tramas en el momento.

**No se ha probado con SITL vivo:** no se ha arrancado ningún simulador ni se ha conectado hardware.

| | |
|---|---|
| Código | `multiagent/supervisor/live_observation.py` |
| Replay multivehículo a ritmo (§10) | `multiagent/supervisor/observation_replay.py` |
| Tests | `tests/test_live_observation.py`, `tests/test_observation_replay.py` |
| Procedimiento Windows/WSL | `docs/PROCEDIMIENTO_SAFEFLIGHT_WINDOWS.md` |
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
- `timestamp`: la recepción más reciente. En un replay a ritmo (§10) es el instante de publicación de esa recepción.

El `timestamp` de la vista es la recepción más reciente o, en el replay a ritmo, el instante observado; nunca es
anterior a los datos que lleva.

**Extensión `observation`:**

| Campo | Valor |
|---|---|
| `source_class` | `LIVE`, `REPLAY` o `SYNTHETIC`; `UNKNOWN` nunca se publica |
| `live` | solo para `LIVE` |
| `is_execution_record` | `false` |
| `authority` | `"NONE"` |
| `commands_sent`, `execution_authorized` | 0 y `false` |
| `vehicles[]` | SYSID, componente, procedencia, `event_id` de los registros, clase de cada campo, las tres altitudes por separado (`agl_m` es `null` sin fuente), actitud, rumbo (`heading_deg`), batería (`battery_percent`), estado de aterrizaje (`landed_state`) y contadores del enlace; cada valor es `null` si su campo no es `OBSERVED` |
| `replay_clock` | **solo** en un replay a ritmo (§10): los instantes originales de cada dato y cómo se calculó cada instante de publicación |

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
- un AGL que no sea `OBSERVED`;
- un `replay_clock` en una vista que no sea `REPLAY`, o cuyos instantes no se puedan recalcular (§10.2).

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
2. **Tasas de mensajes en ese puerto.** Configurarlas en los parámetros de SITL. En el ArduPilot instalado, las del
   canal 1 son `MAV2_*` (antes `SR1_*`), y `EXTENDED_SYS_STATE` se pide con `message-intervals-chan1.txt`. Propuesta
   detallada: [`PROPUESTA_OBSERVACION_DOS_SITL.md`](../PROPUESTA_OBSERVACION_DOS_SITL.md).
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

## 10. Replay multivehículo a ritmo (`observation_replay`)

**Qué hace:** relee el vuelo sellado de tres vehículos `EXE-240672bc97e8` (`drone_01` SYSID 1, `drone_02` SYSID 2,
`rover_01` SYSID 3) y publica su observación en `observation.json` cada intervalo, a la velocidad elegida, para
verla evolucionar en SafeFlight sin arrancar ninguna simulación.

**No es otro observador:** cada vehículo tiene su `LinkObserver` y su `TlogReplay`; el estado de la tarea sale de
`task_observer` por `observe`; la vista y el fichero son los de §6. Un test comprueba que, en los mismos instantes,
da campos idénticos a `replay_execution` (el replay de un instante).

### 10.1 Verificación previa (`verify_recording`)

Antes de reproducir una sola trama se comprueba todo; si falla algo, se rechaza el replay completo y no se publica
nada:
- `run.json` sellado en el `SHA256SUMS` de la evidencia, `REAL_SITL`, con su misión, y con `RUN_START`/`RUN_END`;
- los vehículos del `run.json` son exactamente los del manifiesto, con SYSID distintos;
- el hash del plan de cada vehículo coincide con el del manifiesto;
- cada `tlog` está sellado **y** coincide con el hash que el propio `run.json` registró;
- los informes de finalización están sellados y coinciden con el `run.json`;
- ninguna trama con CRC incorrecto;
- ningún latido de autopiloto de otro SYSID, y el `MAV_TYPE` encaja con la clase (multicóptero o rover);
- ninguna grabación fuera de la ventana del run (±5 s), ni ficheros de vehículos que no están en el run.

Resultado sobre el vuelo real: 36 comprobaciones, todas correctas.

### 10.2 Tiempo de reproducción frente al tiempo del evento

**Tiempo del evento:** la hora de recepción de cada trama durante el vuelo original (28/11/2026, ~14:43:09–14:45:20
UTC), tal como quedó en el `tlog`. Es la base de todas las reglas: antigüedad de cada campo (3 s), latidos,
finalización desde la decisión `RESULT` del coordinador.

**Tiempo de publicación:** cuándo este proceso publica la observación de ese instante. Con `--clock replay` (por
defecto):

```
publicación = replay_origin + (evento − event_origin) / speed
```

- `event_origin`: el primer instante en el que todos los vehículos tienen tramas, más `--from`;
- `replay_origin`: la hora de inicio del proceso;
- todos los `timestamp` de la vista son instantes de publicación, y el bloque `observation.replay_clock` guarda:
  `event_origin_utc`, `replay_origin_utc`, `speed`, `event_utc` (el instante observado) y `vehicles_event_utc` (la
  recepción original de cada vehículo).

**Por qué:** el consumidor de SafeFlight calcula la antigüedad con su propio reloj (más de 5 s es `stale`). Con las
horas originales, los tres vehículos le aparecerían caducados desde el primer instante. Con el reloj de
reproducción ve los datos frescos mientras se reproducen, y la vista sigue diciendo `REPLAY`, `live: false` y
`REPLAY_OBSERVATION`.

**El lector lo comprueba** (`check_replay_clock`, dentro de `read_view`): solo en `REPLAY`; la velocidad en
(0, 100]; cada `timestamp` debe ser exactamente el instante de publicación de su `*_event_utc`; los vehículos del
bloque son los de la vista. Una vista con un `timestamp` desplazado se rechaza aunque se vuelva a sellar.

Con `--clock event` la vista conserva las horas originales (sin `replay_clock`). Sirve para comprobaciones y
archivo; SafeFlight la mostraría como caducada.

**Las antigüedades se miden en tiempo del evento:** `age_s` y `heartbeat_age_s` dicen cuánto tiempo había pasado en
el vuelo original, no en la reproducción. A velocidad 0,5, un dato de 1 s de antigüedad tarda 2 s de reloj en
envejecer.

### 10.3 Ritmo, carga y parada

- `--speed`: segundos de evento por segundo de reloj (0,5 = mitad de velocidad; máximo 100). `--speed 0` solo con
  `--clock event`: sin esperas, para pruebas.
- `--interval`: segundos de reloj entre publicaciones, entre 0,2 y 4 (por debajo de los 5 s del consumidor). Por
  defecto 1 s: una publicación por segundo, de unos 9 KB.
- Cada tick avanza `interval × speed` segundos de evento. La secuencia de vistas depende solo de la grabación, la
  ventana, el paso y el origen; no de lo que tarde cada tick.
- Entre ticks el proceso espera en un `Event` (sin bucle activo). Las tramas se leen una vez al principio (unas
  43.000, ~2 MB) y cada tick solo avanza el cursor de cada vehículo.
- Ctrl+C o `SIGTERM`: termina tras la publicación en curso, con estado `STOPPED`. Cada publicación es un reemplazo
  atómico (§6), así que nunca queda un fichero a medias ni un temporal.
- Una vista anterior a la publicada no la sustituye: el replay se para con `REFUSED_OLDER_THAN_PUBLISHED` y el
  fichero queda como estaba. Un `observation.json` corrupto se sustituye por una vista válida.

### 10.4 Qué se ve en el vuelo real

Transiciones medidas con un tick cada 0,2 s de evento (`tests/test_observation_replay.py`):

| Hora del evento | `drone_01` | `drone_02` | `rover_01` |
|---|---|---|---|
| 14:43:09,6 | `UNKNOWN` | `UNKNOWN` | `UNKNOWN` |
| 14:43:18,4 | `NOT_STARTED` | `NOT_STARTED` | `NOT_STARTED` |
| 14:43:51,2 | `RUNNING` (armado) | `RUNNING` (armado) | `NOT_STARTED` |
| 14:44:35,0 | `UNKNOWN`: aterrizado, desarmado, sin `RESULT` todavía | `RUNNING` | `NOT_STARTED` |
| 14:44:36,0 | `COMPLETED` (tras `RESULT` 14:44:35,93) | `RUNNING` | `NOT_STARTED` |
| 14:44:39,0 | `COMPLETED` | `UNKNOWN`: aterrizado, sin `RESULT` | `NOT_STARTED` |
| 14:44:40,0 | `COMPLETED` | `COMPLETED` (tras `RESULT` 14:44:39,94) | `NOT_STARTED` |
| 14:44:42,0 | `COMPLETED` | `COMPLETED` | `RUNNING` |
| 14:45:20,6 | `COMPLETED` | `COMPLETED` | `UNKNOWN`: acaba su grabación y el run no registró un informe de finalización de confianza del rover, así que **nunca** es `COMPLETED` |

Un aterrizaje o un desarme nunca da `COMPLETED`: solo la decisión `RESULT` del coordinador con el informe de
finalización de confianza. Después de su grabación, los campos de los drones pasan a `STALE` y su estado se mantiene.

El documento de misión (`current.json`, con `--with-mission`) sí da los tres `COMPLETED`: es el registro histórico
reverificado (`HISTORICAL_RECORD`), un documento distinto.

**AGL:** desconocida en toda la grabación. `TERRAIN_REPORT` llega vacío y no hay telémetro hacia abajo; la altitud
relativa y la MSL se publican por separado y nunca se convierten en AGL.

**En el primer instante** solo el rover tiene una trama decodificable; los drones aparecen en la vista desde el
segundo tick.

### 10.5 Uso

```bash
mkdir -p /tmp/sf-exchange && chmod 700 /tmp/sf-exchange
.venv/bin/python -m multiagent.supervisor.observation_replay verify \
  --flight evaluation/first_agent_sitl_flight_20261128 --execution EXE-240672bc97e8 \
  --mission evaluation/first_agent_sitl_review_20261128/proposal/real-sitl-mission
.venv/bin/python -m multiagent.supervisor.observation_replay play \
  --flight evaluation/first_agent_sitl_flight_20261128 --execution EXE-240672bc97e8 \
  --mission evaluation/first_agent_sitl_review_20261128/proposal/real-sitl-mission \
  --exchange-dir /tmp/sf-exchange --speed 0.5 --interval 1 --from 35 --with-mission
.venv/bin/python -m multiagent.supervisor.observation_replay inspect --exchange-dir /tmp/sf-exchange
```

- `play` imprime una línea por publicación con el instante del evento y los tres estados.
- `--from`/`--to`: ventana en segundos de evento (`--from 35` empieza poco antes del despegue).
- `--report <fichero nuevo>`: informe final, escrito de forma atómica; nunca sobrescribe otro.
- Código de salida: 0 terminado o parado; 2 rechazado antes de empezar; 3 vista anterior a la publicada.

### 10.6 Relación con `current.json`

Los dos documentos responden a preguntas distintas y pueden no coincidir sin contradecirse:
- `current.json` (registro histórico reverificado) da los tres vehículos `COMPLETED`; el rover, por el registro del
  run (`ROVER_COMPLETION_FROM_RUN_RECORD`);
- la observación solo acredita `COMPLETED` con la decisión `RESULT` y un informe de finalización de confianza, que
  el rover no tiene: el rover queda `UNKNOWN`.

`observation_replay.relate` (esquema `tfg.safeflight-document-relation/1`) es la relación de referencia. Une los
documentos por misión y ejecución, y cada vehículo por id de origen, SYSID, `view_id` y SHA-256 del plan. Clasifica
cada vehículo en `AGREE`, `RECORD_ONLY`, `NO_COMPLETION_CLAIM`, `NOT_OBSERVED`, `CONTRADICTION` o
`IDENTITY_MISMATCH`; las dos últimas hacen el conjunto `INCONSISTENT`, y otra ejecución lo hace `UNRELATED`.
`inspect` la incluye cuando los dos ficheros son válidos. Las fixtures `paired/in_flight` y `paired/end_of_replay`
traen los dos documentos y la relación esperada. Referencia completa para el consumidor:
[`REFERENCIA_SAFEFLIGHT_OBSERVACION.md`](../REFERENCIA_SAFEFLIGHT_OBSERVACION.md).

### 10.7 Límites de procedencia

- Es una **simulación** ArduPilot SITL grabada, no un vuelo físico: `data_domain` y `provenance` lo dicen en cada
  registro (`REPLAY_RECORDED_SITL`).
- `LIVE` describe el canal de recepción (recibido ahora en un puerto propio), no un origen autenticado. Un replay
  nunca es `LIVE`: la clase la fija el código según la fuente, no un parámetro.
- El sello `SHA256SUMS` y el hash del `run.json` dan integridad frente a ediciones accidentales o parciales, no
  autenticidad: quien controle la carpeta de evidencias podría volver a sellarla de forma coherente.
