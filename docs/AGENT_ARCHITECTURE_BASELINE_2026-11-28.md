# Arquitectura antes del sprint de delegación y replanificación

Inspección del código en `6b56ccef54bf19680db9e9a6ec2a876cbd9d7897`, no solo de
sus nombres. Esta matriz describe esa revisión anterior a los cambios del sprint.

| Aspecto | Estado inicial | Evidencia y decisión efectiva |
|---|---|---|
| Supervisor Agent | IMPLEMENTADO, autonomía acotada y determinista | `multiagent/supervisor/graph.py:Supervisor`: dos StateGraph, intake/screen/registry/decompose, asignación por factibilidad y makespan, revisión, validación, manifiesto y gates independientes |
| Drone Agent especializado | IMPLEMENTADO como proponente; estado persistente PARCIAL | `supervisor/agents.py:DroneAgent.propose` restringe `plan_aerial` a su vehículo y evalúa cobertura, batería declarada, viento y geometría. Devuelve factibilidad y motivos. `_delegate_drones` recrea la instancia en cada ronda |
| Rover Agent especializado | IMPLEMENTADO como proponente; iniciativa de revisión PARCIAL | `RoverAgent.propose` llama `plan_rover_route`: tramos, geometría, límites, energía declarada y georreferencia. El supervisor elige MIN_MAX_LEG tras el fallo; el especialista todavía no propone esa revisión |
| Dos drones independientes | PARCIAL | Cada propuesta usa vehicle_id y filtra su batería; no comparte supuestos de capacidad. Las instancias integradas solo mantienen nombre/vehicle_id, sin memoria de tareas/revisiones |
| Delegación y retorno | IMPLEMENTADO en proceso | `_delegate_drones`/`_delegate_rover` envían contexto y reciben propuestas. No hay bus interagente ni contrato versionado de conversaciones en este flujo |
| Estado/correlación de conversación | PARCIAL | Tracer registra agente, misión/run, spans y validaciones. Faltan task/proposal/revision/reply explícitos y una memoria del especialista ligada a esos mensajes |
| Alternativas de los especialistas | PARCIAL | `drone_agent.plan_aerial` reutiliza asignación/deconflicción; las decisiones DROP/MERGE/ADD del flujo integrado y el cambio de orden terrestre están en `_assign`/`_delegate_rover` |
| Dependencias | IMPLEMENTADO global; feedback local PARCIAL | `_assemble`, validación global y ejecución bloquean dependientes. El RoverAgent integrado no conserva un estado propio de espera por observaciones aéreas |
| Propuestas frente a autorización | IMPLEMENTADO | Validación, manifest y `approval.py` están separados. Los agentes no conceden aprobación ni ejecutan movimiento |
| Interpretación LLM | OPCIONAL, no requerida por la ruta determinista | `model_intent`/`intent_provenance`, `providers.py` y MCP permiten entrada de modelo; sin ella `scenario.reconcile` usa hechos/reglas |
| Tres roles con runtime LLM | IMPLEMENTADO en prototipos anteriores, no equivale a esta demo | `multiagent/llm_agents.py:AgentLoop`, `drone_allocator`, `rover_reviewer`, `build_orchestrator` tienen presupuestos, herramientas y compuertas. `orchestrator.py:MissionOrchestrator` es la línea previa de planificación. No se ha ejecutado un modelo durante esta inspección |
| Ejecución física/SITL | ADAPTADORES, no agentes deliberativos | `executors.py`, `multi_vehicle.py` y los bridges hacen despacho/admisión/resultados. No interpretan por ello objetivos ni negocian propuestas |

## Cuántos agentes había

Había **tres roles funcionales diferenciados**, con especialistas de planificación
reales y un supervisor que toma decisiones globales. Para dos drones, el flujo
creaba dos instancias del rol aéreo, no cuatro roles. No eran tres agentes
operacionales autónomos ni tres inferencias LLM en la demo determinista.
Tampoco era exacto reducir todo a un supervisor con ejecutores: los proponentes
sí evaluaban restricciones de dominio. La carencia a cubrir es la iniciativa y
memoria verificable del especialista dentro del supervisor integrado.

La autonomía inicial del flujo integrado era determinista, acotada y de
planificación. La ejecución conjunta `EXE-0c16b23d00c1`, cuya evidencia se revisará
por separado, no prueba una deliberación generativa: su interpretación fue
determinista y utilizó física nativa de ArduPilot SITL, no Gazebo.

## Herramientas y comunicación

Los agentes integrados llaman bibliotecas locales de validación. Eso no es una
llamada MCP de red. `multiagent/mcp_planning_server.py` expone esas capacidades de
solo lectura (`drone_capabilities`, `validate_route`, `check_separation`,
`plan_preview`, `rover_capabilities`, `validate_ground_target`, `check_dependency`)
y la interfaz del supervisor expone planificación/consulta y análisis opcional.
Solo una traza de protocolo real permite contar una llamada como MCP.

`multiagent/agent_tools.py` y `llm_agents.py` permiten herramientas por rol y
feedback en los prototipos; su existencia no demuestra que la demo integrada las
haya invocado. Los nodos del grafo son pasos del supervisor; un nodo, una función,
un vehículo y una herramienta no constituyen por sí solos un agente.

## Incremento previsto

Extender los mismos `Supervisor`, `DroneAgent` y `RoverAgent`: sesiones persistentes
por misión/vehículo, contratos de tarea/propuesta/revisión/validación/cierre,
alternativas decididas por especialistas y revalidadas por el supervisor, límites
explícitos y trazas locales. Mantener la ruta anterior como baseline, sin sustituir
validadores ni mecanismos de autorización. La autonomía nueva seguirá siendo
heurística/determinista mientras no exista evidencia de una llamada LLM real.
