# Intercambio de flota v1

Contrato portable de lectura. El consumidor de referencia es `FleetReader` en
`multiagent/supervisor/fleet_exchange.py`, sin importaciones del ejecutor ni
transporte MAVLink. Puede copiarse con la biblioteca estándar de Python.
No hay mensajes de mando ni concesión de autoridad; la recepción de APPROVED
solo refleja el registro externo. SafeFlight conserva su propia autorización.

Cada registro JSON tiene exactamente estos campos:

| Campo | Regla |
|---|---|
| schema, version | `tfg.fleet.exchange/1`, entero `1` |
| message_id | Identificador único, 1–200 caracteres alfanuméricos o `_.:-` |
| mission_id, run_id, vehicle_id | Deben coincidir con la sesión fijada por el lector |
| sysid, link_id | Identidad y enlace fijados por vehículo; sin ambigüedad en la flota |
| plan_hash | SHA-256 del archivo asignado, fijado antes de consumir mensajes |
| sequence | Entero consecutivo desde 1 por vehículo y ejecución |
| sent_at | Fecha ISO 8601 UTC con zona; ventana por defecto 5 s, futuro máximo 0,5 s |
| data_kind | SIMULATED_ADAPTER, RECORDED_SITL, OFFLINE_REPLAY o DECLARED; inmutable durante la ejecución |
| category, type | Pareja exacta de la tabla siguiente |
| payload | Objeto con campos restringidos por tipo; máximo 16 KiB por registro |

| Categoría | Tipo | Payload |
|---|---|---|
| MONITORING | STATE | state, connected opcional booleano |
| MONITORING | TELEMETRY | sample_t_s; latitude_deg, longitude_deg, relative_height_m, speed_mps, battery_percent, battery_monitor_id, voltage_v, current_a, mode, armed opcionales |
| PROPOSAL | PLAN_ASSIGNED | artifact_sha256 igual a plan_hash, format QGC_PLAN |
| VALIDATION | VALIDATION_RESULT | status, authorized_for_execution obligatoriamente false; errors opcional |
| AUTHORIZATION | AUTHORIZATION_STATUS | state, approval_id, source; expires_at requerido para APPROVED |
| AUTHORIZATION | REVOCATION | approval_id, reason |
| EXECUTION | EXECUTION_EVENT | event, sample_t_s; detail opcional |
| EXECUTION | END_STATE | state, completion_confirmed booleano; report_sha256 opcional |
| MONITORING | ERROR | stage, reason |

Unidades: segundos relativos al inicio de ejecución para sample_t_s, grados WGS84,
metros de altura relativa, m/s, voltios, amperios y porcentaje 0–100. Un valor
no disponible se omite o es null; nunca se sustituye por cero. La demo no mide
batería: omite esos campos. Los valores numéricos deben ser finitos. Los eventos
y las muestras no pueden retroceder en su reloj relativo. El reloj de recepción
comprueba frescura del sobre; no certifica el origen de una medida.

Eventos admitidos: ARM_OBSERVED, GUIDED_OBSERVED, TAKEOFF_OBSERVED,
WAYPOINT_REACHED, LAND_OBSERVED, RTL_OBSERVED, LANDED_OBSERVED, STOP_OBSERVED,
DISARM_OBSERVED, CONNECTION_LOST, TIMEOUT, CANCELLED y COMPLETION_UNCONFIRMED.

Un duplicado idéntico es idempotente dentro de la ventana de frescura; un mismo
ID con contenido distinto se rechaza. Una revocación es persistente en el lector.
Los rechazos no mutan el estado admitido. Los datos obsoletos muestran conexión
no disponible. La pérdida de un vehículo no cambia la conexión de sus compañeros.

Para confirmar el final del Copter hacen falta LAND/RTL → LANDED → DISARM,
ordenados y sin una observación posterior de armado. Para ArduRover se exige
STOP → DISARM. Una declaración no confirma final; un replay no confirma un final
actual. Los adaptadores solo anuncian COMPLETED_SIMULATED_ADAPTERS. Estos son
estados observados de lectura, sin acreditación física ni autenticación criptográfica.

La demo genera ejemplos completos en `fleet/messages.jsonl`, sus bindings,
snapshot y auditoría. Los tests de contrato son ejecutables sin SafeFlight. La
integración de red, autenticación del emisor, persistencia del lector, conversión
de relojes entre equipos y pruebas Windows/SafeFlight permanecen pendientes.
