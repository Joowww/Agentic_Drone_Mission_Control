# Proyección de lectura TFG → SafeFlight

El contrato del productor `tfg.fleet.exchange/2` es un flujo de eventos validado.
El consumidor candidato recibe **un snapshot JSON completo**
`safeflight.supervisor-view/2`. Compartir el número 2 no los hace intercambiables.
`safeflight_view.project` implementa la adaptación `tfg.safeflight-projection/1`.
No abre conexiones ni concede autorización. `write_atomic` escribe un temporal
en el mismo directorio y lo renombra; SafeFlight decide cuándo cargarlo.

Se inspeccionaron en lectura `docs/integration/tfg-readonly-contract.md` y
`models/SupervisorFleetAdapter.py` del candidato. Los tests usan una copia exacta
del adaptador, con hashes de ambos archivos en
`tests/contract_fixtures/safeflight_view_v2_pin.json`. No se modificó SafeFlight.
La prueba es del consumidor de datos, no de su UI, transporte ni enlace MAVLink.

| Concepto | Proyección / diferencia real |
|---|---|
| Identidad | drone_01/drone_02 se conservan; rover_01 → rover es un alias explícito. SYSID/link originales se conservan en provenance; el registro MAVLink local sigue mandando |
| Misión/ejecución | run_id conserva el ID nativo de la ejecución fuente del lector; mission_id queda en la extensión provenance |
| Plan | plan_id y SHA exactos; null si no están registrados |
| Timestamps | snapshot = última emisión registrada, no la hora actual de cada export. UTC de observación si existe; nunca convertir un reloj monotónico desconocido a UTC |
| Estados | Estado declarado, separado del control local. REPLAY_FINISHED no se convierte en una misión nueva completada |
| Posición/altura | WGS84 y metros relativos a HOME. No aplicar transformaciones ni altitudes MSL implícitas |
| Velocidad | speed_mps sin eje declarado no es horizontal_speed_mps. Se conserva el valor original en provenance y el campo horizontal queda null. No fabricar velocidad vertical |
| Progreso | Índice MAVLink actual basado en cero no equivale a puntos completados. progress queda null salvo conteo observado, explícito y ligado al hash del plan |
| Modo | El consumidor no acepta HOLD/MANUAL del rover. Se conserva raw_mode y se publica null, sin inventar GUIDED. Es una limitación pendiente del consumidor |
| Armado/final | Solo un bool observado; null no significa DISARM. Ni progreso finished ni estado externo completan el contrato de vuelo |
| Errores | Mensajes de datos, sin instrucciones ejecutables |
| Procedencia | Se añade provenance versionado con identidad fuente, hash, reloj, tipo y huecos. El consumidor actual **no conserva esa extensión**; no se afirma compatibilidad completa de procedencia |

El consumidor probado rechaza identidades desconocidas/duplicadas, hashes de
formato inválido, progreso incoherente, versiones desconocidas y snapshots
repetidos/anteriores. Etiqueta sus vistas EXTERNAL_READ_ONLY y las envejece a los
cinco segundos. El productor no refresca una muestra antigua repitiendo el export.
No se traspasan aprobaciones ni se registra un nuevo vehículo mediante este JSON.

La propuesta `safeflight.supervisor-event/1` descrita en el candidato todavía no
es consumida por su adaptador. No se presenta este módulo como un bus de eventos
entre aplicaciones ni como telemetría autenticada. Para la conexión futura hay
que acordar retención de procedencia, HOLD/MANUAL, semántica de velocidad y
progreso, y después probar la integración entre procesos/aplicaciones.
