# Interfaz de flota v2: observación y replay

La versión 1 conserva su lector y sus mensajes anteriores. La versión 2 es
explícita: `schema=tfg.fleet.exchange/2`, `version=2`. No hay negociación ni
conversión silenciosa entre versiones. El consumidor se configura con
`FleetReader(..., version=2)`. El contrato estructural está en
`fleet-exchange-v2.schema.json`; la correlación, frescura y secuencias de final
requieren además el consumidor con estado. El módulo usa la biblioteca estándar.

El sobre conserva mission_id, run_id, vehicle_id, sysid, link_id, plan_hash,
sequence, message_id, sent_at, category, type, payload y data_kind de v1. Añade:

| Campo | Significado y validación |
|---|---|
| plan_id | ID fijado por la sesión; null si no se registró. Un ID `sha256:...` es derivado, no un UUID nativo inventado |
| source_data_kind | SIMULATED_ADAPTER, RECORDED_SITL o DECLARED; fijado al construir el lector |
| source_sha256 | SHA-256 del índice/catálogo de entrada, fijado por sesión. No acredita autoría |
| sample_clock | MODEL_SECONDS, SOURCE_SECONDS, UNAVAILABLE, MAVPROXY_TLOG_RECORDED_EPOCH_SECONDS o RECORDED_HOST_MONOTONIC_SECONDS |

El plan_hash también puede ser null para una grabación sin archivo .plan.
Eso no permite anunciar PLAN_ASSIGNED: una asignación necesita un SHA-256 real.
Identidades y enlaces son unívocos y fijos. SYSID es entero 1–255. Ningún mensaje
puede cambiar de misión, ejecución, origen, plan o reloj dentro del lector.
La hora `sent_at` indica la emisión del sobre, no la hora de un vuelo histórico.

TELEMETRY añade waypoint_index (secuencia de misión MAVLink basada en cero),
connected y source_timestamp_utc opcionales. Mantiene grados WGS84, metros de
altura relativa, m/s, V, A y batería porcentual. Los valores no registrados se
omiten o son null: no se obtienen modo, velocidad ni waypoint actual por
interpolación. Los timestamps de origen solo se transmiten si están registrados;
no se convierte un reloj monotónico desconocido a UTC.

La entrada NDJSON utiliza `consume_json`: máximo 16 KiB por registro, sin claves
repetidas ni NaN/Infinity. Los duplicados idénticos son idempotentes. Colisiones,
secuencias discontinuas, muestras/eventos desordenados y sobres obsoletos se
rechazan sin mutar el estado. La ventana por defecto es 5 s, futuro máximo 0,5 s.
En telemetría actual, un `source_timestamp_utc` registrado también debe estar
dentro de esa ventana; renovar el sobre no renueva una observación antigua.
ARM/DISARM y telemetría de armado comparten orden temporal. Un `connected=false`
explícito se conserva. Los rechazos nunca ejecutan comandos ni conceden autoridad.

## Ciclo de vida para un productor externo

| Fase | Evidencia que debe emitir el propietario del ejecutor |
|---|---|
| Inicio | AUTHORIZATION_STATUS vigente de la autorización independiente y START_OBSERVED, ligados a vehículo, misión, ejecución y hash |
| Progreso | TELEMETRY y WAYPOINT_REACHED observados; modo/armado/posición con reloj y origen identificados |
| Cancelación | CANCEL_REQUESTED refleja la solicitud; CANCELLED refleja el resultado. Ninguno es una orden emitida por esta interfaz |
| Error | ERROR con stage/reason o ERROR_OBSERVED; TIMEOUT y CONNECTION_LOST conservan la causa por vehículo |
| Final Copter | LAND_OBSERVED o RTL_OBSERVED → LANDED_OBSERVED → DISARM_OBSERVED, sin armado posterior |
| Final rover | STOP_OBSERVED → DISARM_OBSERVED |
| Cierre | RESOURCES_CLOSED después de liberar los recursos propios; RESOURCES_UNVERIFIED si no puede demostrarse |
| Informe | END_STATE con resultado y confirmación, conservando estados incompletos y fallidos |

Una confirmación de final v2 necesita plan_id y plan_hash asignados, inicio, autorización reflejada vigente,
secuencia terminal y cierre de recursos. Un error, cancelación, timeout o pérdida
de comunicación impide completar esa misma ejecución: una recuperación debe tener
una nueva identidad y su autorización correspondiente. Un STATE de monitorización
no puede anunciar COMPLETED. TEST_FIXTURE no autoriza un origen RECORDED_SITL.

Incluso una secuencia admitida solo actualiza un **espejo de lectura**. Todos los
recibos mantienen authority_granted=false y commands_sent=0. No hay transporte,
encoder MAVLink, ARM, TAKEOFF ni llamada al ejecutor desde el lector. La veracidad
de un emisor externo necesita autenticación y acreditación independientes; los
checksums no las sustituyen. SafeFlight mantiene sus gates y autorizaciones.

## Replay funcional

```bash
.venv/bin/python -m multiagent.supervisor.fleet_replay \
  --pipeline multiagent/fixtures/fleet/three_vehicle_pipeline \
  --out /tmp/flota-replay-nuevo
```

Se verifica el índice de artefactos, cada archivo de entrada, asignaciones de
planes, IDs y los mensajes v1 registrados. Solo se vuelven a emitir eventos que
existen. El nuevo espejo conserva run_id de la ejecución fuente; la sesión
replay tiene un replay_id propio. `reconstruct` reproduce su snapshot con el
reloj de emisión registrado y no pretende verificar frescura actual.

Todo sobre replay usa data_kind=OFFLINE_REPLAY y conserva source_data_kind.
El lector muestra connected=false y, cuando existe, recorded_connected por
separado. No vuelve a activar aprobaciones antiguas. El END_STATE es
REPLAY_FINISHED, completion_confirmed=false; recorded_state y las observaciones
finales conservan lo registrado sin convertirlo en una ejecución nueva.

Los exports `tfg.flight.metrics/1` y trajectory.csv también se consumen:

```bash
.venv/bin/python -m multiagent.supervisor.fleet_replay \
  --telemetry multiagent/fixtures/fleet/recorded_copter_export \
  --sysid 1 --link-id recorded-sysid-1 --vehicle-class ArduCopter \
  --out /tmp/telemetria-replay-nuevo
```

Si no hay run_id nativo, se crea un ID derivado del hash, etiquetado como tal.
Un link_id configurado identifica la grabación, no certifica un enlace actual.
Si el export contiene SYSID, debe coincidir. Si falta, el binding sigue siendo
declarado. Las copias de metrics.json y CSV conservan sus bytes. El export P1–P4
no contiene un .plan ni transiciones terminales en su CSV: se conservan como
no registrados; final_armed=true no se transforma en LAND/DISARM.

## Información pendiente del productor SITL y de SafeFlight

Se necesitan IDs nativos por ejecución y vehículo; SYSID/enlace acreditados;
planes exactos y sus hashes; registros de autorizaciones independientes,
vigencia y revocación; timestamps UTC/monotónicos con origen; observaciones de
LAND/RTL, aterrizaje, DISARM y STOP del rover; errores, cancelación y evidencia
de cierre por vehículo; índices SHA-256 y logs originales. No basta un ACK de
comando ni alcanzar el último waypoint. Una fuente incompleta debe conservar
sus huecos y su estado real.

Esta interfaz está probada localmente. No acredita conexión Windows/SafeFlight,
transporte de red autenticado, nuevo vuelo SITL ni hardware. El runtime y la
cancelación operacional pertenecen al ejecutor externo; aquí se observan.
