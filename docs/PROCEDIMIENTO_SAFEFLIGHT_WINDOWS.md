# Compartir las vistas del Supervisor con SafeFlight en Windows (WSL2)

**Para qué:** que SafeFlight, en Windows, lea los dos documentos que se producen en WSL:

| Fichero | Qué es | Contrato | Productor |
|---|---|---|---|
| `current.json` | el documento de misión: plan, aprobaciones y, si hay ejecución, el registro histórico reverificado | `tfg.safeflight-exchange/1` (`contracts/safeflight-mission-v1.md` §8) | `safeflight_exchange publish`, o `observation_replay play --with-mission` |
| `observation.json` | la observación de los vehículos: `LIVE`, `REPLAY` o `SYNTHETIC`, nunca el registro de ejecución | `tfg.safeflight-observation-exchange/1` (`contracts/live-observation-v1.md` §6 y §10) | `live_observation listen`/`replay`, o `observation_replay play` |

Los dos son de **solo lectura** para SafeFlight. Ninguno concede autoridad, habilita mandos ni cambia la asociación
de vehículos. Este procedimiento no modifica SafeFlightDesktop: describe lo que el productor garantiza y lo que el
lector debe hacer.

## 1. Ubicación

El directorio es **siempre explícito**: `--exchange-dir <dir>` o la variable `TFG_SAFEFLIGHT_EXCHANGE_DIR`. El
productor nunca lo crea ni supone una ruta, y el código no contiene rutas de ningún usuario.

| Opción | Dónde vive | Cómo lo ve Windows | Recomendación |
|---|---|---|---|
| **A. Carpeta de WSL** | sistema de ficheros Linux (ext4), p. ej. `~/sf-exchange` | `\\wsl.localhost\<distribución>\home\<usuario>\sf-exchange` (o `\\wsl$\...`) | **recomendada**: el modo Linux se aplica y el renombrado es atómico en ext4 |
| **B. Carpeta de Windows** | NTFS, vista desde WSL en `/mnt/c/...` (DrvFs) | la ruta normal de Windows | si SafeFlight no puede leer rutas `\\wsl.localhost` |

Preparación (opción A), una sola vez, por el operador:

```bash
mkdir -p ~/sf-exchange && chmod 700 ~/sf-exchange
export TFG_SAFEFLIGHT_EXCHANGE_DIR=~/sf-exchange
```

En SafeFlight se configura la ruta `\\wsl.localhost\<distribución>\home\<usuario>\sf-exchange`. `<distribución>` y
`<usuario>` son los de cada equipo (`wsl -l -v` y `whoami` los dicen).

## 2. Permisos de lectura

| Acceso (`--file-access` o `TFG_SAFEFLIGHT_EXCHANGE_ACCESS`) | Modo | Cuándo |
|---|---|---|
| `owner` (defecto) | `0600` | SafeFlight lee como el mismo usuario Linux que publica. Es el caso de la opción A: Windows entra en `\\wsl.localhost` como el usuario Linux por defecto |
| `group` | `0640` | el usuario por defecto de WSL no es quien publica, pero comparten grupo |
| `everyone` | `0644` | cualquier cuenta local puede leerlo |

- Ningún modo permite escribir el fichero a otra cuenta. El **directorio** no debe ser escribible por otros
  (`0700` o `0750`): quien puede escribir en él puede sustituir los ficheros.
- **Opción B (`/mnt/c`):** `chmod` no tiene efecto sin la opción de montaje `metadata`, y aunque la tenga Windows
  usa las ACL de NTFS. El resultado de cada publicación lo dice (`mode_enforced: false`). Quién lee o sustituye
  los ficheros lo deciden las ACL de la carpeta: deben dar escritura solo a la cuenta que publica y lectura a la
  que ejecuta SafeFlight. Se revisan con `icacls <carpeta>` en Windows.

## 3. Escritura atómica

Cada publicación, de cualquiera de los dos ficheros:
1. escribe un temporal en el **mismo** directorio (`.current.json.*.tmp` u `.observation.json.*.tmp`);
2. le aplica el modo y lo sincroniza a disco;
3. vuelve a leer y validar los bytes del disco con el lector del contrato;
4. lo renombra sobre el nombre final.

Si algo falla, el temporal se borra y el fichero anterior queda intacto. Un lector siempre ve un documento completo:
el anterior o el nuevo.

**Lo que debe hacer SafeFlight:**
- leer solo `current.json` y `observation.json`; ignorar cualquier nombre que empiece por `.`;
- abrir, leer todos los bytes y cerrar de una vez, sin mantener el fichero abierto. En NTFS (opción B), un fichero
  abierto sin compartir el borrado impide el renombrado. El productor informa del error y el lector sigue viendo el
  documento anterior, pero esa publicación se pierde.

## 4. Compatibilidad WSL/Windows

- **Opción A:** Windows lee a través del servidor 9P de WSL. El renombrado es atómico en ext4; los cambios no
  generan notificaciones fiables en Windows, así que SafeFlight debe **sondear** (§5). Si WSL se apaga
  (`wsl --shutdown`, reinicio), la ruta deja de existir: es una desconexión (§7).
- **Opción B:** el renombrado se hace sobre NTFS. El reemplazo es atómico, pero puede fallar si el fichero está
  abierto (§3).
- **Relojes:** el consumidor rechaza un snapshot más de 30 s en el futuro y marca `stale` uno de más de 5 s. WSL2
  puede desincronizarse del reloj de Windows tras suspender el equipo. Si `inspect` da `age_s` negativos o
  SafeFlight marca todo como caducado recién publicado, se comparan `date -u` en WSL y la hora de Windows; `wsl
  --shutdown` y volver a entrar resincroniza el reloj.

## 5. Frecuencia de actualización

| | Valor |
|---|---|
| Observación en vivo (`listen`) | una publicación por `--interval` (1 s por defecto) |
| Replay a ritmo (`observation_replay play`) | una por `--interval` de reloj (1 s por defecto, entre 0,2 y 4 s), cada una de `interval × speed` s de evento |
| Documento de misión | una vez por cambio; publicar el mismo contenido no reescribe nada (`UNCHANGED`) |
| Lectura en SafeFlight | sondeo cada 0,5–1 s; volver a procesar solo si cambian el tamaño, la fecha de modificación o el `content_sha256` |

Cada vista ocupa unos 9 KB con tres vehículos; la carga es despreciable.

## 6. Validación de tamaños y hashes (lado SafeFlight)

Para cada fichero, en este orden; si falla un paso, se conserva la última vista válida y se muestra el motivo:
1. **Tamaño** como máximo 4 MiB; JSON UTF-8 completo, sin `NaN` ni `Infinity`.
2. **Esquema del bloque `exchange`:** `tfg.safeflight-exchange/1` en `current.json` y
   `tfg.safeflight-observation-exchange/1` en `observation.json`. Un fichero con el esquema del otro se rechaza:
   no se pueden confundir.
3. **Hash:** `content_sha256` = SHA-256 del JSON canónico del documento sin `exchange` (claves ordenadas,
   separadores `,` y `:`, UTF-8). Da integridad frente a truncados o ediciones accidentales, **no autenticidad**.
4. **Etiquetas:** `authority == "NONE"`. En `current.json`, `live_telemetry == false`. En `observation.json`,
   `content` y `live_telemetry` deben coincidir con `source_class` (`live_telemetry` solo es `true` en `LIVE`).
5. **Reglas del contrato:** las de `read_view` (extensión, estados, `COMPLETED`, AGL, `replay_clock`) o las de la
   misión (§5 de su contrato).
6. **Orden:** ningún documento anterior al ya mostrado. Una instancia del adaptador por fichero, para que la regla
   de «snapshot posterior» no compare instantes de los dos.

El productor aplica 1–5 antes de cada publicación sobre los bytes del disco. `observation_replay inspect` (§8) los
aplica también desde fuera.

## 7. Desconexión o falta de datos

| Situación | Qué ve SafeFlight | Qué debe mostrar |
|---|---|---|
| No existe el fichero | nada publicado | «sin publicación», nunca un estado inventado |
| El productor se para (Ctrl+C, fin del replay, cierre de WSL) | el último documento deja de avanzar | `stale` a los 5 s, según su regla actual |
| Un vehículo sin tramas recientes | sus campos en `errors` como `STALE` y `null` en la vista | sin posición; la tarea mantiene su último estado acreditado o `UNKNOWN` |
| Un vehículo que todavía no tiene tramas | no aparece en la vista | nada para ese vehículo |
| Fichero rechazado (hash, esquema, etiquetas) | el motivo | la última vista válida y el motivo |
| Ruta inaccesible (WSL apagado, ACL) | error de lectura | la última vista válida, marcada como caducada |
| Fin del replay | la última vista se queda fija | `stale` a los 5 s; los `COMPLETED` siguen siendo los acreditados |

## 8. Diagnóstico

Desde WSL, sin cambiar nada:

```bash
.venv/bin/python -m multiagent.supervisor.observation_replay inspect --exchange-dir "$TFG_SAFEFLIGHT_EXCHANGE_DIR"
```

Por cada fichero informa de: tamaño, `file_sha256`, modo, segundos desde la escritura, validez con el motivo de
rechazo, `content`, `run_id`, `timestamp`, `age_s`, los estados de cada vehículo y, en la observación,
`source_class`, `live`, el instante del evento (`event_utc`), la velocidad del replay y si SafeFlight la vería
caducada. También informa del modo del directorio, de si otras cuentas pueden escribir en él y de los temporales
que hayan quedado. Código de salida 0 si todo es válido; 1 si algún fichero se rechaza.

| Síntoma | Causa probable | Qué hacer |
|---|---|---|
| SafeFlight: acceso denegado | modo `0600` y SafeFlight entra con otra cuenta; o ACL de NTFS | `--file-access group`/`everyone` (opción A) o revisar `icacls` (opción B) |
| `mode_enforced: false` | carpeta de Windows (DrvFs) | normal en la opción B: mandan las ACL |
| Todo `stale` aunque se está publicando | `--clock event` (horas originales del vuelo) o relojes desincronizados | usar `--clock replay` (defecto); comparar los relojes (§4) |
| `REFUSED_OLDER_THAN_PUBLISHED` | ya hay una vista más reciente (p. ej. otro replay con `--clock event`) | decidir si se conserva; para empezar de cero, el operador borra `observation.json` a mano |
| Un error de renombrado al publicar | SafeFlight mantiene abierto el fichero en NTFS | leer y cerrar de una vez (§3) |
| Temporales `.…tmp` que quedan | proceso matado con `SIGKILL` en mitad de una escritura | se pueden borrar; nunca se leen |
| `directory_writable_by_others: true` | permisos del directorio demasiado abiertos | `chmod 700` o `750` |
