# Snapshot de misión para SafeFlight (`tfg.safeflight-mission/1`)

**Estado:** implementado y probado en este repositorio.
- Productor y lector de referencia: `multiagent/supervisor/safeflight_mission.py`.
- Tests: `tests/test_safeflight_mission_snapshot.py`.
- Fixtures: `tests/contract_fixtures/safeflight_mission_v1/`.

El extremo SafeFlight **no está implementado**: §7 dice qué falta.

## 1. Qué es y qué reutiliza

El documento **es un snapshot `safeflight.supervisor-view/2`**, el que ya ingiere el `SupervisorFleetAdapter` de
SafeFlight (`tfg.safeflight-projection/1`). No es un protocolo nuevo:
- el consumidor actual lo acepta sin cambios: está probado contra su copia fijada (`safeflight_view_v2_pin.json`);
- añade **una** extensión versionada, `mission` (`tfg.safeflight-mission/1`), que el consumidor actual ignora y que
  un consumidor con conocimiento de misión debe validar como el lector de referencia (`read`).

**Diferencia con la proyección de flota existente:**

| | Proyección `tfg.safeflight-projection/1` | Este snapshot |
|---|---|---|
| Fuente | el flujo de telemetría `tfg.fleet.exchange/2` | un directorio de misión del Supervisor, y opcionalmente su ejecución registrada |
| Uso | posición y estado en vuelo | qué plan es, en qué estado acreditado está y por qué |

Ninguno de los dos transporta autoridad de ejecución.

## 2. Identificación

| Campo | Dónde | Formato |
|---|---|---|
| Misión | `mission.mission_id` | `SUP-<UTC>-<hex10>` |
| Ejecución | `mission.execution_id` | `EXE-<hex12>` o `null` (sin ejecución elegida) |
| `run_id` del snapshot | raíz | la ejecución si existe; si no, la misión |
| Manifiesto | `mission.manifest_sha256` | el resumen interno del manifiesto; además, `source.manifest_file_sha256` de sus bytes |
| Versión del plan | `mission.plan_version` | entero ≥ 1 (`versions/v000N`) |
| Vehículo | `vehicles[].vehicle_id` | `drone_01`, `drone_02`, `rover` (alias explícito de `rover_01`; el original va en `source_vehicle_id`) |
| SYSID | `mission.vehicles[].sysid` | 1–255, únicos. `sysid_source`: `RUN_BINDING` (de la ejecución) o `FLEET_DECLARATION` (`BASELINE_FLEET`). El registro MAVLink local de SafeFlight sigue mandando |
| Plan | `vehicles[].plan` = `{id, sha256}` y `mission.vehicles[].plan` = `{id, sha256, profile, path}` | `id` = `<misión>/<ruta>`; `sha256` de los bytes del `.plan` |
| Procedencia | `mission.data_kind`, `planning_data_kind`, `source`, `run_verification` | `PLANNING_ONLY`, `REAL_SITL`… |

## 3. Estados: solo con evidencia

| Estado | Condición acreditada |
|---|---|
| `PLANNED` | manifiesto cuyos hashes se recomprueban en disco (`plans.check_manifest`) y validación por vehículo `PASS` |
| `APPROVED` | `APPROVE_START` firmada (`tfg.operator-authorization/1`) que el **mismo control de arranque** del ejecutor (`multi_vehicle.check_approval`, REAL_SITL) acepta ahora, para esta ejecución y sin consumir (`.approval-claims`) |
| `ON_HOLD` | retención `tfg.plan-hold/1` `ACTIVE` de este manifiesto y esta ejecución, verificada por su lector |
| `EXECUTING` | registro de ejecución verificado que declara el vehículo `EXECUTING` |
| `COMPLETED` | registro REAL_SITL que **reverifica** `sitl_verify` (trazas, telemetría, sellos, `.plan`, contrato de finalización del Copter) y que dice `COMPLETED` |
| `FAILED` | registro verificado con `FAILED`, `REFUSED`, `BLOCKED_DEPENDENCY` o `CANCELLED` (el original en `source_status`) |
| `UNKNOWN` | todo lo demás: almacén de retenciones dudoso, aprobación consumida sin su ejecución, ejecución no verificada, `INCOMPLETE`, finalización en otra clase de datos… |

**Cada vehículo lleva `state_basis`:** la lista de evidencias o motivos.

**El rover:** su `COMPLETED` se apoya en el registro de ejecución. Aún no hay un contrato de finalización propio del
rover, y se dice expresamente.

**Estado de la misión** (`aggregate`), con esta precedencia:
1. si algún vehículo está `FAILED`, la misión está `FAILED`;
2. si no, `UNKNOWN` si algún vehículo lo está;
3. si no, `EXECUTING` si algún vehículo lo está;
4. `COMPLETED` si todos lo están; una mezcla de `COMPLETED` con otros estados da `UNKNOWN`;
5. `ON_HOLD` si algún vehículo lo está;
6. `APPROVED` si todos lo están;
7. en otro caso, `PLANNED`.

**Autorización** (`authorization.status`):
- `NONE`;
- `NOT_EVALUATED` (sin ejecución no se puede evaluar);
- `UNSIGNED_RECORD` (registro histórico sin firma: evidencia, no autorización);
- `NOT_VERIFIED` (con `problems`; es el caso de este equipo, donde la autorización operativa está deshabilitada);
- `VERIFIED`;
- `CONSUMED`;
- `ACCEPTED_BY_RECORDED_RUN` / `NOT_ACCEPTED_BY_RECORDED_RUN`.

Una ejecución registrada hace la autorización **histórica**: se informa, nunca se vuelve a evaluar como vigente.

## 4. Eventos y tiempo

`mission.events`: lista ordenada en UTC de `{at, kind, vehicle_id, status, source}`.

| Fuente | Eventos |
|---|---|
| `MANIFEST` | `MISSION_PLANNED` |
| `APPROVAL_RECORD` | `APPROVAL_RECORDED` |
| `PLAN_HOLD` | `HOLD_REQUESTED`, `HOLD_ACTIVE` |
| `RUN_EVENTS` | cierres de la cadena `observability/events.jsonl`, cuyo SHA-256 debe coincidir con el registro: `RUN_START`, `APPROVAL_ACCEPTED`, `EXECUTE`, `RESULT`, `RUN_END`… |

**Tiempo:**
- `timestamp` del snapshot = **la última evidencia**, nunca la hora de exportación;
- volver a exportar lo mismo produce el mismo instante, y el consumidor lo rechaza como repetido: no hay refresco
  falso;
- cada vehículo lleva el instante de su última evidencia.

**Sin telemetría:**
- `position` es `null`, `trajectory` es `[]` y `progress`, `mode` y `armed` son `null`;
- la posición en vuelo sigue viniendo de la proyección de flota o del enlace MAVLink local de SafeFlight.

## 5. Rechazo

**El productor se niega (`ExportRefused`) si:**
- el manifiesto o un `.plan` no coinciden con sus hashes, o falta el directorio;
- el registro de ejecución es de otra misión o de otra ejecución;
- el identificador de ejecución tiene un formato inválido;
- hay colisión de alias o un vehículo sin asignación de flota.

**El lector de referencia (`read`) rechaza (`SnapshotRejected`):**

| Motivo | Códigos |
|---|---|
| Versión | esquema de vista o de misión desconocido |
| Forma | campos que faltan o sobran (conjuntos exactos); formato de identificadores y hashes; SYSID repetido |
| Autoridad | `execution_authorized` distinto de `false`, `commands_sent` distinto de 0 o `read_only` distinto de `true` |
| Coherencia | listas de vehículos o estados distintos entre la vista y la extensión; plan distinto; estado de misión que no es el agregado; eventos desordenados; `timestamp` que no es la última evidencia; `run_id` incoherente |
| **Autorización ambigua** | `APPROVED` sin `VERIFIED` firmado, sin ejecución, con ejecución registrada, con retención activa o sin caducidad; `VERIFIED` en otro estado; `ON_HOLD` sin retención activa; `EXECUTING`/`COMPLETED`/`FAILED` sin ejecución verificada; `COMPLETED` fuera de REAL_SITL; `PLANNED` con ejecución o con retención dudosa |

Con `now`, el lector marca `authorization_expired` cuando la aprobación ha caducado.

## 6. Uso

```bash
# misión recién planificada (o la del primer vuelo, antes de ejecutarse)
.venv/bin/python -m multiagent.supervisor.safeflight_mission export \
  --mission evaluation/first_agent_sitl_review_20261128/proposal/real-sitl-mission --out /tmp/sf/planned.json

# la misma misión con su ejecución REAL_SITL registrada
.venv/bin/python -m multiagent.supervisor.safeflight_mission export \
  --mission evaluation/first_agent_sitl_review_20261128/proposal/real-sitl-mission \
  --run evaluation/first_agent_sitl_flight_20261128/runs/SUP-20261128T143626Z-cfd65e71bf__EXE-240672bc97e8 \
  --approvals evaluation/first_agent_sitl_flight_20261128/approvals --out /tmp/sf/completed.json

.venv/bin/python -m multiagent.supervisor.safeflight_mission read /tmp/sf/completed.json
```

**Otras opciones de `export`:**
- `--execution EXE-…` y `--approvals DIR` evalúan las aprobaciones;
- `--runs-root DIR` lee retenciones y consumos.

**Escritura:** `export` escribe con `safeflight_view.write_atomic` (temporal y renombrado). No crea ningún otro
fichero, reclamación ni bloqueo; un test lo comprueba.

## 7. Qué debe implementar el extremo SafeFlight

**Fixtures** (`tests/contract_fixtures/safeflight_mission_v1/`):
- `index.json` dice, para cada fichero, si el lector debe aceptarlo y con qué estado, o rechazarlo y por qué;
- `SHA256SUMS` fija sus bytes;
- se regeneran con `python -m experiments.safeflight_mission_fixtures.build`;
- `planned.json` y `completed_real_sitl.json` se reproducen byte a byte desde las evidencias del repositorio;
- `approved_test_key.json` y `on_hold_test_key.json` usan una clave de **prueba** y solo muestran el formato.

**Requisitos del consumidor:**
1. **Seguir aceptando la vista** (`SupervisorFleetAdapter.ingest`) sin cambios. Ya funciona: estado, plan e
   instante por vehículo.
2. **Conservar la extensión `mission`** en lugar de descartarla. Hoy el adaptador construye `data` solo con sus campos
   y la pierde.
3. **Validar `mission`** con las reglas del §5. La referencia es `read()` y las fixtures `REJECT`, que deben
   rechazarse por el mismo motivo. Si la validación falla, no se muestra nada de la extensión.
4. **Mostrarla en solo lectura:**
   - estado de la misión;
   - estado por vehículo con su `state_basis`;
   - plan (`id`, `sha256`, perfil);
   - SYSID y su origen;
   - estado de la autorización (y caducidad);
   - retención;
   - verificación de la ejecución;
   - línea temporal de eventos;
   - `data_kind`.
5. **Separar autoridades:**
   - un `APPROVED` externo no habilita ningún mando: `CommandGuard` y la sesión local siguen siendo la única
     autoridad;
   - el SYSID externo no reasigna el registro MAVLink local; si no coincide, se muestra el conflicto.
6. **Mantener las reglas de antigüedad del consumidor:** antigüedad, `stale` a los 5 s y rechazo de snapshots
   repetidos o anteriores.
7. **Leer por el intercambio de fichero (§8):** primero comprobar `exchange`, luego la extensión.
8. **Probar entre procesos:** el Supervisor publica con `safeflight_exchange publish` y SafeFlight lee el fichero.
   Conservar como evidencia el `current.json`, su hash y la captura de la vista.

## 8. Intercambio por fichero (`tfg.safeflight-exchange/1`)

No es otra API: el fichero es el snapshot anterior (vista `/2` y extensión `mission`) con un bloque `exchange`. El
módulo `multiagent/supervisor/safeflight_exchange.py` lo publica y lo valida.

### 8.1 Directorio

| Ruta | Contenido |
|---|---|
| `<dir>/current.json` | el **único** documento que se lee |
| `<dir>/.current.json.*.tmp` | temporales del productor; un lector nunca abre un nombre que empiece por `.` |

- El directorio se indica de forma explícita con `--exchange-dir` o con `TFG_SAFEFLIGHT_EXCHANGE_DIR`.
- Debe existir: el productor nunca lo crea ni supone una ruta de Windows o de WSL.
- Para que lo lea SafeFlight en Windows, puede ser una carpeta de `/mnt/c/...` vista desde WSL, o una carpeta de WSL
  leída como `\\wsl$\<distribución>\...`; la elige el operador.

**Permisos de `current.json`.** Por defecto, solo el propietario puede leerlo (`0600`). Abrirlo a otra cuenta es
una decisión explícita del operador, con `--file-access` o `TFG_SAFEFLIGHT_EXCHANGE_ACCESS`:

| Valor | Modo | Cuándo |
|---|---|---|
| `owner` (defecto) | `0600` | SafeFlight lee con la misma cuenta que publica |
| `group` | `0640` | SafeFlight corre con otra cuenta del mismo grupo; el operador elige el grupo del directorio (`chgrp`, bit `setgid`) |
| `everyone` | `0644` | cualquier cuenta local puede leerlo |

- Ningún modo permite que otra cuenta escriba el fichero. Quien pueda escribir en el **directorio** puede sustituirlo:
  el directorio no debe ser escribible por otras cuentas (por ejemplo, `0700` o `0750`). Eso lo decide el operador;
  el productor no cambia los permisos del directorio.
- El resultado de `publish` informa del modo pedido (`requested_mode`), del modo real (`file_mode`) y de si el
  sistema de ficheros lo aplica (`mode_enforced`).
- Republicar el mismo contenido con otro acceso cambia solo el modo; los bytes no se tocan.

**Implicaciones en Windows y WSL:**
- **Carpeta de WSL** leída desde Windows como `\\wsl$\<distribución>\...` (o `\\wsl.localhost\...`): Windows
  accede como el usuario Linux por defecto de la distribución. Si ese usuario es quien publica, `owner` basta; si
  no, hace falta `group` o `everyone`.
- **Carpeta de Windows** montada en `/mnt/c/...` (DrvFs):
  - sin la opción de montaje `metadata`, `chmod` no tiene efecto y `mode_enforced` sale `false`;
  - con `metadata`, los bits se guardan, pero Windows sigue usando las ACL de NTFS;
  - en los dos casos, **quién puede leer o sustituir el fichero lo deciden las ACL de la carpeta en Windows**
    (`icacls`), no el modo de Linux.
- En NTFS, si un lector mantiene `current.json` abierto sin permitir el borrado compartido, el renombrado puede
  fallar. El productor devuelve el error, borra su temporal y `current.json` queda como estaba. Por eso SafeFlight
  debe abrir, leer y cerrar el fichero de una vez (§8.4, paso 1).

### 8.2 Bloque `exchange`

| Campo | Valor |
|---|---|
| `schema` | `tfg.safeflight-exchange/1` |
| `content_sha256` | SHA-256 del JSON canónico del documento **sin** `exchange` (claves ordenadas, separadores `,` y `:` sin espacios, UTF-8, sin NaN) |
| `content` | `PLANNING_STATE` (sin ejecución), `HISTORICAL_RECORD` (ejecución reverificada) o `HISTORICAL_RECORD_NOT_VERIFIED` |
| `live_telemetry` | siempre `false`: un snapshot nunca es telemetría viva |
| `authority` | siempre `"NONE"` |

El hash garantiza **integridad estructural** frente a truncados, copias parciales y ediciones accidentales.
**No da autenticidad criptográfica:**
- no hay clave ni firma;
- quien pueda escribir en el directorio puede fabricar un documento coherente, con su hash correcto.

Por eso el lector aplica además todas las reglas del §5, y ningún documento, por bien formado que esté, concede
autoridad. Un `APPROVED` sellado e intercambiado no es una aprobación. El control de arranque
(`multi_vehicle.check_approval`) lo rechaza igual que la ausencia de aprobación, y ningún módulo del Supervisor ni
del ejecutor lee `current.json`. Los otros módulos que usan el intercambio son:
- el publicador de observaciones (`live_observation.py`), que escribe solo `observation.json`
  (`live-observation-v1.md` §6);
- el replay de vuelos grabados (`observation_replay.py`), que puede publicar una vez este documento histórico
  (`--with-mission`) y lee `current.json` solo en su diagnóstico de solo lectura (`inspect`).

Ninguno llega a aprobaciones, retenciones ni al ejecutor. Hay tests que comprueban todo esto.

### 8.3 Publicación

`safeflight_exchange publish` hace, en orden:
1. exporta y valida con el lector de referencia;
2. sella;
3. escribe un temporal en el mismo directorio, le aplica el modo elegido (`0600` por defecto, §8.1) y lo sincroniza a
   disco (`fsync`);
4. vuelve a leer y validar **los bytes del disco**;
5. lo renombra sobre `current.json`, de forma atómica en el mismo sistema de ficheros;
6. sincroniza el directorio.

**Si falla un paso:** se borra el temporal y `current.json` queda como estaba.

**Casos especiales:**
- publicar el mismo contenido no hace nada (`UNCHANGED`, sin reescribir);
- un snapshot **anterior** al publicado se rechaza (`OLDER_THAN_PUBLISHED`), porque los instantes son los de la
  evidencia y nunca se adelantan;
- un `current.json` ilegible se sustituye por uno válido.

### 8.4 Procedimiento exacto de lectura en SafeFlight

1. Leer **una vez** los bytes completos de `<dir>/current.json`. Ignorar cualquier otro nombre, y en especial los que
   empiezan por `.`. Si no existe, no hay nada publicado.
2. Rechazar si ocupa más de 4 MiB o no es JSON UTF-8 completo. Rechazar también `NaN` e `Infinity`.
3. Comprobar `exchange`:
   - el esquema exacto `tfg.safeflight-exchange/1`;
   - el conjunto exacto de campos;
   - `live_telemetry == false` y `authority == "NONE"`;
   - que `content_sha256` coincide con el SHA-256 del JSON canónico del resto del documento.

   Para calcularlo en Python:

   ```python
   json.dumps({k: v for k, v in doc.items() if k != "exchange"}, sort_keys=True, separators=(",", ":"),
              ensure_ascii=False, allow_nan=False).encode("utf-8")
   ```
4. Validar `mission` con las reglas del §5 y comprobar que `content` corresponde a `run_verification`.
5. Solo entonces:
   - entregar el documento a `SupervisorFleetAdapter.ingest`, que lo trata como estado externo de solo lectura con su
     regla de antigüedad y de snapshots repetidos o anteriores;
   - mostrar la extensión.
6. **Si algo falla:** se conserva la última vista válida y se muestra el motivo. Recibir un snapshot nunca ejecuta
   nada:
   - un `APPROVED` externo no habilita mandos;
   - un SYSID externo no cambia la asociación local de vehículos.
7. **Releer:** cuando cambien la fecha de modificación o el tamaño de `current.json`, o cada pocos segundos. No hace
   falta bloquear el fichero: el renombrado garantiza que siempre se lee un documento completo, el anterior o el nuevo.

**Ejemplo reproducible, en dos pasos** (el directorio lo crea el operador):

```bash
mkdir -p /tmp/sf-exchange
.venv/bin/python -m multiagent.supervisor.safeflight_exchange publish --exchange-dir /tmp/sf-exchange \
  --mission evaluation/first_agent_sitl_review_20261128/proposal/real-sitl-mission
.venv/bin/python -m multiagent.supervisor.safeflight_exchange publish --exchange-dir /tmp/sf-exchange \
  --mission evaluation/first_agent_sitl_review_20261128/proposal/real-sitl-mission \
  --run evaluation/first_agent_sitl_flight_20261128/runs/SUP-20261128T143626Z-cfd65e71bf__EXE-240672bc97e8 \
  --approvals evaluation/first_agent_sitl_flight_20261128/approvals
.venv/bin/python -m multiagent.supervisor.safeflight_exchange read --exchange-dir /tmp/sf-exchange
```

**Resultado esperado:**
- primero `PLANNED` (`PLANNING_STATE`) y después `COMPLETED` (`HISTORICAL_RECORD`);
- volver a publicar el `PLANNED` da `OLDER_THAN_PUBLISHED`.

**Fixtures del intercambio** (`tests/contract_fixtures/safeflight_mission_v1/exchange/`):
- `planned/current.json` y `completed/current.json` son idénticos byte a byte a lo que escribe `publish`;
- en `rejected/` hay un truncado, una edición sin hash nuevo y un documento que dice ser telemetría viva;
- `index.json` dice qué esperar de cada fichero.

## 9. Límites

- **Solo fichero:** sin servidor, MQTT, socket ni streaming. SafeFlight decide cuándo leer.
- **Estados de ejecución solo desde registros:**
  - `EXECUTING` aparece únicamente si un registro lo declara;
  - la observación en vivo no está conectada.
- **Clase de datos:** una ejecución con adaptadores simulados nunca produce `COMPLETED`, sino `UNKNOWN` con el motivo.
- **Autorización:** en este equipo está deshabilitada, así que fuera de los tests ninguna exportación real puede dar
  `APPROVED`.
