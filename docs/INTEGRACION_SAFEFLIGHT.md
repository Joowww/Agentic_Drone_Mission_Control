# Integración con SafeFlight Desktop

**Propósito.** Este documento define el contrato entre este repositorio (el Supervisor de misiones) y SafeFlight
Desktop, la estación de tierra con control manual supervisado.
- Distingue lo **implementado y probado** de lo **propuesto**.
- Las referencias a SafeFlight describen la versión inspeccionada en lectura: `SafeFlightDesktop-GitHub`, rama
  `feature/mission-plan-import`, 0.3.0 (`bdaec12`).
- No se ha modificado ningún repositorio de SafeFlight: se está consolidando por separado.

## 1. Principios

1. **El Supervisor propone, valida y registra; SafeFlight muestra y controla.**
   - Ninguna interfaz de este documento transporta una autorización de ejecución ni un comando de vuelo.
   - La autoridad de mando sobre un vehículo real sigue en SafeFlight, con su `CommandGuard` (cada comando necesita
     permiso) y con el operador.
2. **Identidades fijas y explícitas.** Un SYSID MAVLink no se reasigna dentro de una ejecución, y una identidad
   desconocida se rechaza.
3. **Procedencia y reloj declarados.** Nunca se convierte un reloj monotónico a UTC, y un valor no observado se
   publica como `null`, no se estima.
4. **Versiones explícitas.** Entre esquemas no hay negociación ni conversión silenciosa.

## 2. Identificadores

| Concepto | Formato | Origen | En SafeFlight |
|---|---|---|---|
| Misión | `SUP-<UTC>-<hex10>` (p. ej. `SUP-20261128T143626Z-cfd65e71bf`) | Supervisor, al planificar | se conserva en la extensión `provenance` |
| Versión del plan | entero ≥ 1; directorio `versions/v000N` en adaptación | Supervisor o motor de adaptación | propuesto |
| Manifiesto | SHA-256 del manifiesto canónico | Supervisor | se conserva en `provenance` |
| Ejecución | `EXE-<hex12>` (p. ej. `EXE-240672bc97e8`) | elegido antes de autorizar | `run_id` |
| Vehículo | `drone_01`, `drone_02`, `rover_01` | registro de flota | `rover_01` → `rover` (alias explícito); los drones se conservan |
| SYSID | 1, 2, 3 (`BASELINE_FLEET`) | flota | registro MAVLink local de SafeFlight, que manda |
| Plan | SHA-256 de los bytes del `.plan` | exportador | `plan_id` / `plan_sha256` exactos, o `null` |

## 3. Interfaces implementadas en este repositorio

| Interfaz | Contrato | Módulo | Estado |
|---|---|---|---|
| Planes por vehículo | `.plan` de QGroundControl: `QGC_PLAN_ARDUCOPTER_V2` y `QGC_PLAN_ARDUROVER_V1` | `inputs/qgc_plan_export.py`, `inputs/qgc_rover_plan_export.py` | **implementado y probado.** QGC 5.1.5 abre y guarda los planes sin diferencias semánticas. La lista blanca de comandos del importador ArduRover de SafeFlight se tuvo en cuenta en el perfil rover |
| Resultados de ejecución | `safeflight.sitl-result` v1 (por vehículo), `tfg.multiagent.vehicle-result/1`, `tfg.multiagent.global-result/1` | `multiagent/supervisor/results.py` | **implementado.** `result.json` solo existe si algo se ejecutó; `synthetic: true` para dobles de prueba |
| Recibos de resultado | `safeflight.sitl-receipt` v1, HMAC-SHA256 sobre los bytes de `result.json` | `results.write_receipt` | **implementado.** Clave aportada por el operador, nunca en el repositorio. Solo para resultados REAL_SITL. Protege la integridad, no la identidad del operador |
| Flujo de flota | `tfg.fleet.exchange/2` (NDJSON validado: TELEMETRY, estados, eventos de inicio, final y cierre) | `multiagent/supervisor/fleet_exchange.py`, `fleet_replay.py`; `docs/contracts/fleet-exchange-v2.md` y `.schema.json` | **implementado** como lector y productor de replay. Sin transporte entre procesos |
| Proyección para SafeFlight | `tfg.safeflight-projection/1`: snapshot completo `safeflight.supervisor-view/2` | `multiagent/supervisor/safeflight_view.py`; `docs/contracts/safeflight-projection-v1.md` | **implementado y probado contra una copia fijada** del adaptador `SupervisorFleetAdapter.py` de SafeFlight (hashes en `tests/contract_fixtures/safeflight_view_v2_pin.json`). Escritura atómica a fichero; SafeFlight decide cuándo leer |
| Snapshot de misión | `tfg.safeflight-mission/1`, extensión de un snapshot `safeflight.supervisor-view/2` con misión, ejecución, SYSID, plan, versión, estado acreditado (`PLANNED`, `APPROVED`, `ON_HOLD`, `EXECUTING`, `COMPLETED`, `FAILED`, `UNKNOWN`), eventos y procedencia | `multiagent/supervisor/safeflight_mission.py`; `docs/contracts/safeflight-mission-v1.md` | **implementado y probado** con el lector de referencia y con la copia fijada del consumidor de SafeFlight (que acepta la vista y hoy ignora la extensión). Fixtures para SafeFlight en `tests/contract_fixtures/safeflight_mission_v1/` |
| Transferencia de misión | `tfg.multiagent.mission-transfer/1` (bundle con HMAC y revalidación en destino) | `multiagent/supervisor/mission_transfer.py` | **implementado.** El transporte (scp o volumen compartido) no forma parte del contrato. Un bundle nunca es una aprobación |
| Observación y adaptación | `tfg.mission-observation/1`, `tfg.task-observation/1` | `mission_observation.py`, `task_observer.py` | **implementado.** No hay consumidor en SafeFlight (§5) |
| Observación MAVLink de solo lectura | `tfg.link-observation/1` (perfil `vehicle-telemetry/1`) y la vista `tfg.safeflight-observation/1` en `<dir>/observation.json` | `multiagent/supervisor/live_observation.py`; `docs/contracts/live-observation-v1.md` | **implementado y probado** con replay sellado, tramas sintéticas y un socket UDP local; clases LIVE, REPLAY, SYNTHETIC y UNKNOWN fijadas por el código; reutiliza `task_observer` para el estado de la tarea. **No probado con SITL vivo.** La vista la acepta la copia fijada del consumidor; fixtures en `tests/contract_fixtures/safeflight_observation_v1/` |
| Replay multivehículo a ritmo | la misma vista, con el bloque opcional `replay_clock` (`tfg.replay-clock/1`) | `multiagent/supervisor/observation_replay.py`; `live-observation-v1.md` §10; `docs/PROCEDIMIENTO_SAFEFLIGHT_WINDOWS.md` | **implementado y probado** sobre el vuelo sellado `EXE-240672bc97e8` (dos drones y un rover): verificación previa de 36 puntos, velocidad configurable, horas originales conservadas, parada limpia, `current.json` intacto o publicado una vez con `--with-mission`. La copia fijada del consumidor acepta todas las vistas en secuencia y no las ve caducadas mientras se reproducen |
| Relación entre `current.json` y `observation.json` | `tfg.safeflight-document-relation/1` (salida de referencia, no un fichero publicado) | `observation_replay.relate`; `docs/REFERENCIA_SAFEFLIGHT_OBSERVACION.md` | **implementado y probado**: drones `AGREE`, rover `RECORD_ONLY` (el registro completa el rover; la observación no, por falta de informe de finalización de confianza); fixtures emparejadas en `tests/contract_fixtures/safeflight_observation_v1/paired/` |

## 4. Datos que exporta el Supervisor

**Telemetría** (`tfg.fleet.exchange/2`, mensajes TELEMETRY):
- posición WGS84;
- altura relativa a HOME, en metros;
- velocidad en m/s (sin eje declarado, se publica `speed_mps` y `horizontal_speed_mps` queda `null`);
- batería en %, tensión y corriente;
- modo (`raw_mode` conservado);
- armado (booleano observado; `null` no significa desarmado);
- `waypoint_index` basado en cero, que no equivale a puntos completados;
- `connected`;
- `source_timestamp_utc`, solo si está registrado.

**Reloj de cada muestra** (`sample_clock`): `MAVPROXY_TLOG_RECORDED_EPOCH_SECONDS`, `RECORDED_HOST_MONOTONIC_SECONDS`,
`SOURCE_SECONDS`, `MODEL_SECONDS` o `UNAVAILABLE`.

**Estado de la misión:**
- **Por vehículo:** `PENDING`, `EXECUTING`, `COMPLETED`, `INCOMPLETE`, `FAILED`, `REFUSED`, `BLOCKED_DEPENDENCY` o
  `CANCELLED`.
- **Global:** `COMPLETED`, `INCOMPLETE`, `FAILED` o `COMPLETED_SIMULATED_ADAPTERS`.
- **Finalización:** `COMPLETED` exige una finalización confirmada por evidencia. En un Copter, la secuencia es
  `LAND_OBSERVED`/`RTL_OBSERVED`, luego `LANDED_OBSERVED`, luego `DISARM_OBSERVED`. En el rover, `STOP_OBSERVED` y
  luego `DISARM_OBSERVED`.

**Planes y versiones:**
- `plan_id`, `plan_hash`;
- el manifiesto con todos los hashes;
- la versión y la sustitución (`superseded_by`), en `tfg.mission-observation/1` (`PLAN_VERSION`).

**Propuestas y decisiones de los agentes:** mensajes `tfg.agent-message/1` y `decisions.json`; en la línea temporal,
`REVISION_PROPOSAL` / `REVISION_DECISION`. Son información: una propuesta aceptada **no** es una autorización.

**Validaciones y autorizaciones:**
- etapas de despacho: `IMPORTED`, `VALIDATED`, `TRANSFORMED`, `LOADED_AUTO`, `EXECUTED`, `CONFIRMED`;
- estado de la autorización (`AUTHORIZATION_STATUS` en `fleet.exchange/2`).

La autorización firmada (`tfg.operator-authorization/1`) la verifica el ejecutor del Supervisor; no se traspasa a
SafeFlight.

**Eventos:** `START_OBSERVED`, `WAYPOINT_REACHED`, `CANCEL_REQUESTED`, `CANCELLED`, `ERROR`, `TIMEOUT`,
`CONNECTION_LOST`, `RESOURCES_CLOSED` y `END_STATE`, con sus reglas de orden.

## 5. Qué necesita SafeFlight y qué falta

| Necesidad | Estado |
|---|---|
| Leer el estado acreditado de una misión del Supervisor | **implementado en este repositorio** (`tfg.safeflight-mission/1`); **pendiente en SafeFlight:** conservar y validar la extensión `mission` y mostrarla (requisitos en `safeflight-mission-v1.md` §7) |
| Leer el estado de la flota del Supervisor | **implementado** como snapshot `supervisor-view/2`, probado contra la copia fijada del adaptador; falta la prueba entre aplicaciones (procesos reales) |
| Conservar la procedencia | **pendiente en SafeFlight:** el consumidor actual descarta la extensión `provenance` |
| Modos HOLD / MANUAL del rover | **pendiente en SafeFlight:** el consumidor no los acepta; se publica `raw_mode` y `mode: null` |
| Semántica de velocidad y progreso | **contrato propuesto:** velocidad horizontal solo con eje declarado; progreso solo con conteo observado y ligado al hash del plan |
| Eventos del Supervisor (`safeflight.supervisor-event/1`) | **propuesto por SafeFlight, no consumido** todavía por su adaptador; no implementado aquí |
| Importar los `.plan` del Supervisor | **implementado en SafeFlight 0.3.0** (`feature/mission-plan-import`, lectura); la compatibilidad con los perfiles de este repositorio está comprobada en el exportador, no ejecutando SafeFlight |
| Telemetría observada (posición, actitud, altitudes, enlace) | **implementado en este repositorio** como `observation.json`, separado del histórico `current.json`; **pendiente en SafeFlight:** leerlo con otra instancia del adaptador, conservar la extensión y mostrar la clase de la fuente (`live-observation-v1.md` §6); para el replay, mostrar también el instante original (`replay_clock.event_utc`) y la velocidad (§10.2) |
| Observaciones y adaptación en la interfaz | **propuesto:** consumir `tfg.mission-observation/1` (solo lectura), mostrar las versiones del plan, la sustitución y las cuatro facetas de retención (intervención, solicitud, retención activa, inicio bloqueado) |
| Imágenes y metadatos de cámara | **propuesto, sin implementar** (§6) |
| Transporte | **intercambio por fichero implementado** (`tfg.safeflight-exchange/1`): `<dir>/current.json` con reemplazo atómico, hash de contenido y procedimiento de lectura (`safeflight-mission-v1.md` §8). No hay endpoint HTTP, bus ni socket, y no hace falta para demostrar el contrato |

## 6. Contrato propuesto para imágenes y metadatos de cámara

Nada de esta sección existe todavía. El registro propuesto, por fotografía, sería:

| Campo | Contenido |
|---|---|
| `schema` | `tfg.camera-capture/1` (propuesto) |
| identidades | `mission_id`, `execution_id`, `vehicle_id`, `sysid`, `task_id`, `plan_sha256`, `waypoint_id` |
| `captured_at` | UTC de pared, con su fuente (`CAMERA_EXIF`, `AUTOPILOT_CAMERA_FEEDBACK` o `HOST_RECEIPT`); un reloj monotónico se conserva aparte, sin convertir |
| `pose` | lat, lon, altura relativa y altura AMSL si es conocida, actitud; cada valor marcado como observado o interpolado (no se interpola sin declararlo) |
| `image` | ruta relativa, SHA-256, formato y resolución |
| `camera` | modelo, intrínsecos y orientación del gimbal, si se conocen |
| `provenance` | `REAL`, `SITL_SIMULATED_CAMERA`, `SYNTHETIC` |

**Requisitos previos:**
- un simulador con cámara con RTF suficiente (Gazebo está en NO-GO en la configuración probada);
- el mensaje MAVLink de disparo y retroalimentación (`CAMERA_FEEDBACK`).

## 7. Procedencia y dominios de reloj

**Procedencia:**

| Contrato | Valores |
|---|---|
| `tfg.fleet.exchange/2` | `source_data_kind`: `SIMULATED_ADAPTER`, `RECORDED_SITL` o `DECLARED` |
| `tfg.mission-observation/1` | `LIVE_MAVLINK`, `REPLAY_RECORDED_SITL`, `REPLAY_RECORDED_SIMULATED`, `OFFLINE_REAL_CODE` o `SYNTHETIC` |

Un replay nunca se publica como dato vivo.

**Relojes:**
- solo se sitúan en UTC los relojes de pared: recepción en el `tlog`, decisiones del coordinador, mensajes y
  registros;
- en WSL2, el reloj monotónico del adaptador divergió un 4–5 % bajo carga (`docs/contracts/mission-observation-v1.md`
  §3).

**Frescura:** el consumidor de SafeFlight envejece las vistas externas a los 5 s, y el productor no renueva una
muestra antigua repitiendo la exportación.

## 8. Evidencia de SafeFlight en este repositorio

| Evidencia | Qué demuestra |
|---|---|
| `evaluation/safeflight_sitl_20261126T*` | arnés con el código de SafeFlight 0.3.0 contra ArduCopter SITL: conexión, filtro de comandos, rechazos sin sesión o con SYSID incorrecto, GUIDED → ARM → TAKEOFF → trayectoria → LAND, pérdida de enlace con failsafe del autopiloto; casos sin GPS y de pre-arm no listo |
| `evaluation/safeflight_gui_flight_20261126_P1P4/` | vuelo con la interfaz gráfica: trayectoria completada; la misión no se completó (análisis del incidente incluido) |
| `docs/SAFEFLIGHT_SITL_DEMO.md`, `docs/SAFEFLIGHT_CHECKLIST_2026-11-26.md`, `docs/SAFEFLIGHT_DESKTOP_FLIGHT_AUDIT_2026-11-26.md` | procedimiento, lista de comprobación y auditoría de las copias de SafeFlight |

## 9. Siguientes pasos acordables entre ambos repositorios

1. Acordar la retención de la extensión `provenance` y el tratamiento de HOLD/MANUAL en el consumidor.
2. Acordar la semántica de velocidad y progreso.
3. Probar entre procesos: el Supervisor escribe el snapshot (`safeflight_mission export`) y SafeFlight lo carga;
   conservar la evidencia. Las fixtures de `tests/contract_fixtures/safeflight_mission_v1/` fijan el contrato para
   ambos lados.
4. Decidir el transporte, cuando lo haya, sin mezclarlo con el mando: lectura, nunca órdenes.
5. Incorporar la vista de observaciones y retenciones.
6. Definir `tfg.camera-capture/1` cuando exista una fuente de imágenes.
