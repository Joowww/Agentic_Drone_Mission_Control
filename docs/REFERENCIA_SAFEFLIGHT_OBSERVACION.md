# Referencia para el consumidor SafeFlight: `observation.json` junto a `current.json`

**Para quién:** quien implemente en SafeFlight (Windows) la lectura de `observation.json` y la representación de los
tres vehículos, manteniendo `current.json` aparte. Todo lo que aquí se dice está comprobado por tests de este
repositorio. Este documento no cambia ningún contrato: los resume y los concreta.

| | |
|---|---|
| Contrato de la observación | `docs/contracts/live-observation-v1.md` (§6 vista, §10 replay a ritmo) |
| Contrato del documento de misión | `docs/contracts/safeflight-mission-v1.md` (§8 intercambio) |
| Procedimiento Windows/WSL | `docs/PROCEDIMIENTO_SAFEFLIGHT_WINDOWS.md` |
| Fixtures | `tests/contract_fixtures/safeflight_observation_v1/` (índice en `index.json`, hashes en `SHA256SUMS`) |
| Lector de referencia (Python) | `multiagent/supervisor/live_observation.py`: `parse_view` / `read_view` / `check_replay_clock` |
| Relación de referencia | `multiagent/supervisor/observation_replay.py`: `relate` |
| Consumidor fijado con el que se prueba | `tests/contract_fixtures/safeflight_supervisor_adapter_v2.py` |

## 1. Contrato y versiones

| Nivel | Valor en `observation.json` | Valor en `current.json` |
|---|---|---|
| Vista | `schema: "safeflight.supervisor-view/2"` | igual |
| Extensión | `observation.schema: "tfg.safeflight-observation/1"` | `mission.schema: "tfg.safeflight-mission/1"` |
| Bloque de intercambio | `exchange.schema: "tfg.safeflight-observation-exchange/1"` | `exchange.schema: "tfg.safeflight-exchange/1"` |
| Reloj de reproducción (opcional) | `observation.replay_clock.schema: "tfg.replay-clock/1"`, **solo** en `REPLAY` a ritmo | no existe |

`replay_clock` es un bloque opcional añadido en `5821eba4f` sin cambiar la versión. El consumidor fijado de
SafeFlight ignora las extensiones y acepta la vista igual. El lector estricto de referencia lo admite y lo valida
desde `5821eba4f`; la versión anterior (`0df9012fb`) rechazaba cualquier campo de extensión desconocido, así que un
lector de SafeFlight debe partir del lector actual.

## 2. Fixtures

**Aceptables** (`reader: ACCEPT` en `index.json`):

| Fichero | Contenido |
|---|---|
| `replay_paced_three_vehicles/observation.json` | **el caso de la integración visual**: replay a ritmo, tres vehículos, drones `COMPLETED` y rover `RUNNING`, con `replay_clock` y origen fijo 2027-01-15T09:00:00Z |
| `replay_real_sitl/observation.json` | replay de un instante (14:44:10), con las horas originales y sin `replay_clock` |
| `synthetic_two_drones/observation.json` | `SYNTHETIC`: dos drones fabricados para tests |

**Rechazables** (`reader: REJECT`, con el motivo esperado):

| Fichero | Motivo |
|---|---|
| `rejected/claims_mission_record.json` | `CARRIES_A_MISSION_RECORD`: una observación nunca lleva la extensión `mission` |
| `rejected/edited_without_new_hash.json` | `CONTENT_HASH_MISMATCH` |
| `rejected/historical_current_json.json` | `OBSERVATION_EXCHANGE_SCHEMA`: un `current.json` leído como observación |
| `rejected/replay_clock_inconsistent.json` | `REPLAY_CLOCK`: un `timestamp` que no se deduce de su instante original, aunque esté resellado |
| `rejected/state_approved.json` | `STATE`: `APPROVED` no es un estado de tarea |

**Parejas para mostrar los dos documentos a la vez** (`pairs` en `index.json`): cada carpeta tiene `current.json`,
`observation.json` y `relation.json` (la salida esperada de `relate`).

| Carpeta | Instante del vuelo | Relación |
|---|---|---|
| `paired/in_flight/` | 14:44:09,6: drones en vuelo, rover parado | los tres `RECORD_ONLY` |
| `paired/end_of_replay/` | 14:45:24,6: fin de la reproducción | drones `AGREE`, rover `RECORD_ONLY` |

## 3. Comando del reproductor

Desde WSL, en la raíz del repositorio. El directorio lo crea el operador (`PROCEDIMIENTO_SAFEFLIGHT_WINDOWS.md` §1).

```bash
mkdir -p ~/sf-exchange && chmod 700 ~/sf-exchange
```

```bash
.venv/bin/python -m multiagent.supervisor.observation_replay play --flight evaluation/first_agent_sitl_flight_20261128 --execution EXE-240672bc97e8 --mission evaluation/first_agent_sitl_review_20261128/proposal/real-sitl-mission --exchange-dir ~/sf-exchange --speed 0.5 --interval 1 --from 35 --with-mission
```

```bash
.venv/bin/python -m multiagent.supervisor.observation_replay inspect --exchange-dir ~/sf-exchange
```

En SafeFlight, la carpeta es `\\wsl.localhost\<distribución>\home\<usuario>\sf-exchange`.

- `--with-mission` publica primero `current.json` (registro histórico verificado, una vez). Sin esa opción,
  `current.json` no se toca.
- `--speed 0.5 --interval 1`: una vista por segundo, cada una con 0,5 s de vuelo. Con `--from 35`, unas 200 vistas
  (~3 min 20 s).
- `inspect` valida los dos ficheros como debe hacerlo SafeFlight e incluye su `relation`.

## 4. Identificadores de vehículo, SYSID y componente

| `vehicles[].vehicle_id` (vista, lo que ve el adaptador) | `observation.vehicles[].vehicle_id` (origen) | `sysid` | `component` | Clase |
|---|---|---|---|---|
| `drone_01` | `drone_01` | 1 | 1 (autopiloto) | ArduCopter |
| `drone_02` | `drone_02` | 2 | 1 | ArduCopter |
| `rover` | `rover_01` | 3 | 1 | ArduRover |

- La vista usa los ids del adaptador (`rover` es el alias explícito que el consumidor ya admite). La extensión
  mantiene el id de origen y el `view_id`, en el **mismo orden** que `vehicles[]`.
- `sysid` y `component` son los de las tramas recibidas. El observador solo acepta el autopiloto (componente 1)
  del SYSID asociado a cada vehículo; cualquier otro SYSID o componente se cuenta aparte y nunca entra en la vista.
- Un SYSID de la vista no cambia nunca la asociación local de vehículos de SafeFlight.
- `run_id` de la vista: `OBS-REPLAY-EXE-240672bc97e8-<YYYYMMDDTHHMMSSffffff>Z`, uno distinto por sesión de
  reproducción (empieza siempre por `OBS-`). `current.json` usa `run_id = EXE-240672bc97e8`.

## 5. Tiempos: `timestamp` y `replay_clock`

| Campo | Significado en el replay a ritmo |
|---|---|
| `timestamp` (vista) | instante de **publicación** del instante observado |
| `vehicles[].timestamp` | instante de publicación de la recepción más reciente de ese vehículo; nunca posterior al de la vista |
| `replay_clock.event_utc` | el instante del **vuelo original** que representa la vista |
| `replay_clock.vehicles_event_utc[<id de origen>]` | la recepción original más reciente de cada vehículo |
| `replay_clock.event_origin_utc`, `replay_origin_utc`, `speed` | `publicación = replay_origin + (evento − event_origin) / speed` |

- Se publica con la hora de ahora para que el consumidor, que mide la antigüedad con su propio reloj (más de 5 s
  es `stale`), no vea caducada una reproducción en curso. Las horas originales nunca se pierden.
- **Una fecha de publicación actual no convierte el replay en LIVE.** `source_class: "REPLAY"`, `live: false`,
  `exchange.content: "REPLAY_OBSERVATION"`, `exchange.live_telemetry: false`, `authority: "NONE"` y
  `provenance: "REPLAY_RECORDED_SITL"` se mantienen en todas las vistas. La clase la fija el código según la
  fuente; el lector rechaza un `replay_clock` en una vista que no sea `REPLAY`.
- En pantalla conviene mostrar `event_utc` como «hora del vuelo» y `speed` (p. ej. «REPLAY ×0,5 — 28/11/2026
  14:44:09 UTC»). `timestamp` es solo para la regla de frescura.
- Las antigüedades (`errors`, `link.heartbeat_age_s`) se miden en tiempo del vuelo.

## 6. Estados de tarea y su evidencia

| Estado | Qué significa en la observación |
|---|---|
| `NOT_STARTED` | hay latido actual y el vehículo no ha armado en este enlace |
| `RUNNING` | ha armado en el enlace asociado |
| `COMPLETED` | **solo** tras la decisión `RESULT` del coordinador con un informe de finalización de confianza (`task_state.class: DERIVED`, `rule: trusted completion report confirmed`). Nunca por aterrizar o desarmar |
| `UNKNOWN` | no se puede acreditar: sin latido actual, sin GPS, entre el aterrizaje y `RESULT`, o al acabar la grabación |

**Las dos vistas responden a preguntas distintas:**
- `current.json`: lo que registró la ejecución reverificada. Sus tres vehículos están `COMPLETED`. El rover lo está
  por el registro del run (`state_basis`: `ROVER_COMPLETION_FROM_RUN_RECORD (no independent rover completion
  contract yet)`).
- `observation.json`: lo que mostró el enlace. Los drones llegan a `COMPLETED` tras sus `RESULT`; el rover **nunca**,
  porque el run no registró un informe de finalización de confianza para él. Al acabar su grabación queda
  `UNKNOWN`.

**Cómo mostrarlo sin contradicciones artificiales (`relate`, `tfg.safeflight-document-relation/1`):** une los dos
documentos por `mission_id` + `execution_id`, y cada vehículo por id de origen, SYSID, `view_id` y SHA-256 del plan.

| Relación | Cuándo | Qué mostrar |
|---|---|---|
| `AGREE` | los dos acreditan `COMPLETED` | completado |
| `RECORD_ONLY` | el registro dice `COMPLETED` y la observación no lo acredita | «completado según el registro histórico; la observación no lo acredita» y la regla (`rule`) |
| `NO_COMPLETION_CLAIM` | ninguno dice `COMPLETED` | el estado observado |
| `NOT_OBSERVED` | el vehículo no está en la vista en ese instante | solo el registro |
| `CONTRADICTION` | la observación acredita un `COMPLETED` que el registro no tiene | error: estado `INCONSISTENT` |
| `IDENTITY_MISMATCH` | SYSID, `view_id` o plan distintos | error: estado `INCONSISTENT` |
| documento `UNRELATED` | otra misión u otra ejecución | mostrarlos por separado, sin unirlos |

El `plan.id` de los dos documentos tiene formatos distintos; el plan se compara por su `sha256`.

## 7. AGL desconocida

- En este vuelo la AGL es **desconocida siempre**: `observation.vehicles[].altitudes.agl_m: null`,
  `field_classes.altitude_agl_m: "UNKNOWN"` y `agl_source` con el motivo
  (`NO_TERRAIN_DATA_OR_DOWNWARD_RANGEFINDER…`). El mismo motivo aparece en `errors`.
- `relative_altitude_m` (vista) es la altitud relativa al punto de despegue; `altitudes.msl_m`, la del nivel del
  mar. **Ninguna es AGL** y no se debe etiquetar ni convertir como tal.
- El lector rechaza un `agl_m` que no venga de un campo `OBSERVED`.

## 8. Tamaños

- Máximo de cada fichero: 4 MiB (`MAX_BYTES`). Rechazar antes de parsear si es mayor.
- Tamaños reales: `observation.json` de tres vehículos, 8–10 KB; `current.json`, unos 10 KB.
- `vehicles[]`, como mucho 64 (regla del consumidor); `errors` por vehículo, como mucho 100 cadenas.

## 9. Validación del fichero

En este orden; si falla un paso, se conserva la última vista válida y se muestra el motivo:
1. Leer `observation.json` de una vez (abrir, leer, cerrar). Ignorar nombres que empiecen por `.`.
2. Tamaño ≤ 4 MiB; JSON UTF-8 completo; sin `NaN` ni `Infinity`.
3. `exchange`: el esquema `tfg.safeflight-observation-exchange/1` y exactamente los campos `schema`,
   `content_sha256`, `content`, `live_telemetry` y `authority`.
4. `content_sha256` = SHA-256 de
   `json.dumps({k: v for k, v in doc.items() if k != "exchange"}, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")`.
5. Las reglas de `read_view` (`live-observation-v1.md` §6): sin extensión `mission`; `source_class` en
   `LIVE`/`REPLAY`/`SYNTHETIC`; `live` coherente; `authority: "NONE"`, `commands_sent: 0`,
   `execution_authorized: false`, `is_execution_record: false`; `run_id` con `OBS-`; los mismos vehículos y en el
   mismo orden en la vista y en la extensión; estados válidos; `COMPLETED` solo con `DERIVED` y evento de tarea;
   procedencia coherente con la clase; AGL solo `OBSERVED`.
6. Si hay `replay_clock`: `check_replay_clock` (§5 de este documento y §10.2 del contrato).
7. `exchange.content` y `live_telemetry` coherentes con `source_class`.
8. Entregarlo a **una instancia del adaptador dedicada a la observación**.

Los fixtures del §2 cubren los casos de aceptación y rechazo.

## 10. Duplicados y datos antiguos

**Productor:**
- publicar el mismo contenido no reescribe nada (`UNCHANGED`);
- una vista con `timestamp` igual o anterior a la publicada y contenido distinto se rechaza
  (`OLDER_THAN_PUBLISHED`); el replay se detiene y el fichero queda como estaba;
- un `observation.json` corrupto se sustituye por una vista válida.

**Consumidor (reglas del adaptador fijado, que se mantienen):**
- rechaza un snapshot con `timestamp` igual o anterior al último mostrado, o con un `run_id` de una sesión
  anterior;
- rechaza un `timestamp` más de 30 s en el futuro respecto a su reloj;
- un `vehicles[].timestamp` no puede superar en más de 1 s el de la vista;
- ids desconocidos (fuera de su flota y de `rover`) o duplicados: rechazo del snapshot completo.

Cada sesión de reproducción tiene un `run_id` nuevo y horas de publicación nuevas, así que volver a reproducir el
mismo vuelo es aceptado como sesión distinta.

## 11. Permisos Windows/WSL

Resumen de `PROCEDIMIENTO_SAFEFLIGHT_WINDOWS.md` §2:
- recomendado: carpeta de WSL leída como `\\wsl.localhost\...`. Windows entra como el usuario Linux por defecto, y
  basta el modo por defecto `0600` si es el mismo que publica; si no, `--file-access group` o `everyone`;
- el directorio no debe ser escribible por otras cuentas (`chmod 700`);
- en una carpeta de Windows (`/mnt/c/...`) mandan las ACL de NTFS (`icacls`), y `mode_enforced` sale `false`;
- SafeFlight solo necesita **lectura**; nunca escribe en el directorio.

## 12. Al terminar la reproducción

- El proceso publica la última vista (14:45:24,6 del vuelo) y termina con `FINISHED`; con Ctrl+C, `STOPPED`. No
  quedan temporales ni ficheros a medias.
- La última vista se queda fija: el consumidor la marcará `stale` a los 5 s, que es lo correcto.
- Estado final de la observación: drones `COMPLETED` (sus campos ya `STALE`: su grabación terminó antes) y rover
  `UNKNOWN`. `current.json` sigue diciendo los tres `COMPLETED`.
- En los primeros instantes solo aparece el rover (primera trama decodificable); los drones entran desde el
  segundo tick. Un vehículo ausente de una vista no debe borrarse de golpe: se muestra su último estado como
  caducado.
- Ninguna vista emite, pide ni autoriza nada: `commands_sent: 0`, `authority: "NONE"`.
