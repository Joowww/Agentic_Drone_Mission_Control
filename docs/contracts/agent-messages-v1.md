# Conversación de planificación jerárquica, versión 1

`AgentExchange` entrega mensajes estructurados realmente consumidos por los
mismos DroneAgent y RoverAgent del supervisor. El transporte actual es síncrono,
en proceso. No es un bus distribuido ni una interfaz MAVLink. El supervisor
existente sigue siendo el único coordinador global; no se añade otro controlador.

| Campo del sobre `tfg.agent-message/1` | Significado |
|---|---|
| message_id, sequence, message_sha256 | Identidad, orden del diario y hash canónico de todos los campos restantes |
| mission_id, planning_run_id | Misión y conversación de planificación concretas |
| execution_id | null durante planificación; obligatorio en los informes de ejecución observados |
| task_id, revision | Tarea local al vehículo y revisión consecutiva desde cero |
| sender, recipient, vehicle_id | Responsables y vehículo; el rol DroneAgent tiene una instancia por dron |
| in_reply_to | Mensaje anterior de la misma tarea/vehículo, o null |
| plan_sha256 | Hash de bytes QGC cuando ya se ha generado el archivo; null antes. No sustituir por un hash de propuesta |
| timestamp | UTC de emisión del mensaje, no un evento de vuelo inferido |
| decision_kind | DETERMINISTIC_RULES; la inferencia opcional distingue MODEL_OUTPUT, SYNTHETIC_MODEL_FIXTURE y MODEL_INFERENCE_ERROR |
| payload | Datos de tarea, propuesta, hallazgos, decisión o resultado registrado |
| execution_authorized, commands_sent | Siempre false y 0 |

Tipos: TASK_DELEGATED, PLAN_PROPOSAL, VALIDATION_RESPONSE,
CLARIFICATION_REQUEST, REPLAN_PROPOSAL, REVISION_REQUEST, ERROR_REPORT,
INDIVIDUAL_STATE, EXECUTION_RESULT, TASK_CLOSED y SUPERVISOR_DECISION.

La extensión generativa opt-in añade MODEL_PROPOSAL y MODEL_PROPOSAL_REJECTED.
Los mensajes enlazan `call_id` con `mission/inference/calls.jsonl`; su validación
de formato no implica aceptación de la misión ni autoridad operacional. Los
lectores estrictos anteriores deben actualizar su catálogo para estas
conversaciones; los mensajes históricos conservan su esquema y bytes.

La delegación aérea incluye sector, perfil individual, batería declarada y límites,
y fingerprints de los modelos de contexto, sitio y flota realmente usados. La
terrestre incluye puntos, orden, límites, retorno y dependencias. El especialista
comprueba esa vinculación antes de decidir. Un duplicado completado devuelve la
respuesta conservada; colisiones, identidades, misión/run o revisiones incorrectas
se rechazan. `verify_messages` comprueba diarios copiados para el visor; hashes
no autentican a un emisor externo.

La propuesta lleva su propio hash canónico en la memoria de tarea; solo después
del ensamblado/deconflicción y validación existe el hash del .plan final. Un nuevo
orden o asignación es una propuesta distinta. Un cambio de bytes invalida los
registros de aprobación anteriores a través de approval.check; no se copia una
aprobación al replantear. Los candidatos no seleccionados no son ejecuciones.

El DroneAgent puede pedir aclaración o reasignación preservando objetivos. No
asume capacidad de otro dron: ese dron y los validadores globales deben volver a
evaluar la tarea. El RoverAgent propone y evalúa MIN_MAX_LEG solo si no se fijó un
orden y el motivo es geométrico/energético. El supervisor puede rechazar esa
alternativa y vuelve a comprobar la ruta desde los datos originales; no confía
solo en el veredicto del proponente.

## Estados y cierre

Memoria separada por misión/run, vehículo y tarea: RECEIVED, PROPOSED/BLOCKED,
ERROR, REJECTED o VALIDATED_PENDING_AUTHORIZATION, más revisión, hashes y datos de
dependencia. TASK_CLOSED cierra una **tarea de planificación**, nunca un vuelo.
Un rover puede tener ruta validada y seguir WAITING_FOR_EXECUTION_DEPENDENCIES.
Ni un reporte COMPLETED sin acreditación ni el último waypoint liberan una misión.

`Supervisor.review_agent_result` exige misión, vehículo, tarea, ejecución y plan
ligados a una sesión existente e íntegra. Registra resultado observado → respuesta
del especialista → decisión del supervisor en un directorio nuevo; no modifica el
bundle previo. Un fallo recomienda BLOCK_DEPENDENTS; un COMPLETED declarado exige
pruebas del contrato terminal independiente. No certifica ni autoriza la ejecución.
EvidenceReader es la fuente de observaciones, no un cuarto rol planificador.

## Límites y autonomía

Hasta tres replanteamientos aéreos; revisión terrestre de AS_GIVEN a MIN_MAX_LEG,
sin ciclo inverso. Presupuesto de tiempo cooperativo entre operaciones locales y
máximo de mensajes. Los plazos de herramientas MCP son independientes: hasta un
reintento, worker local acotado y una gracia de cierre medida por separado si el
cliente agotó su plazo. No se afirma preempción de CPU de una función Python.

Los mensajes se registran también mediante Tracer y los exportadores locales ya
existentes de eventos/Opik. Son propuestas y hallazgos estructurados, no cadenas
de razonamiento internas inventadas. No se envían a servicios externos.

Hay tres roles y, para dos drones y un rover, cuatro instancias: un supervisor,
dos instancias del rol aéreo y una del terrestre. La autonomía es heurística,
acotada y de planificación, sin aprendizaje ni autoridad operacional. El runtime
LLM previo sigue siendo opcional y no se ejecutó en esta demostración.
