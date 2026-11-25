# Integración verificable de misiones aéreas y terrestres

## Alcance y procedencia

Base inspeccionada: `0c0c54a309542016ba286315cc4556ca12ce4223`, rama
`dev/simulation-recovery-week1`. Fecha de revisión: 19/11/2026. La rama no es `main`.
No se sustituye la arquitectura existente. La nueva ejecución es un fixture lógico
sin transporte, física, cámara, modelo remoto ni controlador. Su estado terminal es
`COMPLETED_OFFLINE`; no acredita vuelo, desplazamiento ni aterrizaje.

El grafo de planificación conserva los contratos `mission-brief/2`, `agent-result/1`,
la propuesta global y `scenario-template/1`. El informe de ejecución añade el intento,
los resultados y los errores sin cambiar estos contratos ni conceder autoridad.

## Componentes inspeccionados

Las rutas son relativas a la raíz del repositorio. Las pruebas nombradas pertenecen a `tests/`.

| Componente y módulo | Responsabilidad y funciones | Entrada → salida | Dependencias y punto de llamada | Pruebas y límite |
| --- | --- | --- | --- | --- |
| Supervisor, `multiagent/orchestrator.py` | `MissionOrchestrator.run`, interpretar, filtrar, repartir, consolidar | Texto y contexto → propuesta, tareas, dependencias, motivos | LangGraph, intérprete, ambos especialistas; `integrated_mission.plan_phase_a/b` y herramienta MCP | `test_multiagent_supervisor_v3.py`, `test_multiagent_supervisor_mcp.py`; no ejecuta vehículos |
| Drone Agent, `multiagent/drone_agent.py` | `plan_aerial`, reparto y separación | Objetivos, perfiles y sitio → propuestas aéreas y artefactos | `swarm`, `deconfliction`, validadores; nodo `drone_agent` | `test_multiagent_drone_v3.py`; perfiles declarados, no telemetría |
| Rover Agent, `multiagent/rover_agent.py` | `plan_ground`, validar disponibilidad y trayectoria | Objetivos y rover → propuesta terrestre | `validate_ground_route`, flota; nodo `rover_agent` | `test_multiagent_agents_v2.py`; trayectoria recta entre puntos declarados |
| Hermes, `tools/hermes_mcp_server.py` | Borradores, finalización, validación y entradas protegidas | Llamadas MCP → borrador, misión, resultado de puerta | `tools/hermes_mission_planning.py`, `tools/hermes_mission_validation.py`; cliente Hermes | `test_hermes_mcp_server.py`; no se ha verificado un cliente Hermes conectado en esta revisión |
| MCP multiagente, `multiagent/mcp_planning_server.py` | `plan_multiagent_mission` invoca el mismo supervisor | Texto controlado y contexto permitido → propuesta y traza | `RulesInterpreter`, `MissionOrchestrator`; llamada MCP | `test_multiagent_supervisor_mcp.py`; contextos sintéticos, cero LLM, configuración del cliente pendiente |
| Adaptación aérea, `multiagent/hermes_mission_adapter.py` | `adapt_proposal`, `mission_files` reconstruyen y comparan hashes | Propuesta → `MissionDefinition`, validación Hermes, `.plan` | `route_candidate`, exportador y selección SITL; puente aéreo y fixture | `test_multiagent_hermes_mission_adapter.py`; validar no es autorizar |
| Prevuelo, `graph/virtual_preflight_graph.py` | Validar, readiness vinculada y ejecución protegida | Misión y autorización → estado e informe | J4, reserva, ejecutor; trabajos de prevuelo | `test_virtual_preflight.py`, `test_active_simulation_binding.py`; requiere sesión viva acreditada |
| Ejecutor aéreo, `tools/simulation_mission_executor.py` | `execute_approved_mission` supervisa maniobras y cierre | Misión aprobada → eventos y resultado | `ros2_flight_control`, AP_DDS; grafo de prevuelo | `test_simulation_mission_executor.py`; no se ha repetido vuelo SITL |
| Ejecutor terrestre, `tools/rover_ground_executor.py` | Admisión, preparación, ejecución y parada | Petición y autorización → feedback | Reserva, binding, política, `rover_control`; adaptador de payload | `test_rover_ground_executor.py`; política operativa desactivada |
| Puente rover, `multiagent/rover_handoff.py` y `tools/rover_payload_executor_adapter.py` | Validación v2 y conversión al marco del rover | Objetivo, localización, transformación → petición del ejecutor | Contrato local y adaptadores; batería de integración | `test_multiagent_rover_integration_v2.py`; no sustituye localización acreditada |
| Contrato de hardware, `tools/rover_vehicle_contract.py` | `RoverVehicleExecutor`, `NavigationPlan`, `ExecutionFeedback` | Identidad, estado, plan, autorización → feedback y semántica de parada | `ardurover_contract_adapter.py`, `jetracer_dry_run_adapter.py` | `test_rover_vehicle_adapters.py`, `test_jetracer_dry_run_adapter.py`; JetRacer sin driver físico |
| Ejecución de prueba, `multiagent/offline_execution.py` | `OfflineExecution.run`, revalidar y completar tareas con fixture | Propuesta y aprobación exacta del fixture → informe terminal | Contratos, Hermes y validación rover; CLI existente | `test_multiagent_offline_execution.py`; idempotencia en una instancia, sin persistencia de scheduler |
| Coordinador, `multiagent/mission_coordinator.py` | `Coordinator.handle`, observaciones, dependencias, errores y cancelación | Eventos fixture → estados y log | Puerta de percepción; demo integrada | `test_multiagent_coordinator.py`; sus estados de planificación no se reinterpretan como ejecución completada |
| Percepción, `multiagent/perception.py`, `camera_observation.py` | `ground_target_from_observation`, geometría y procedencia | Observación, pose, profundidad → objetivo aceptado o motivos | Marcos y límites del sitio; fase B | `test_multiagent_perception.py`, `test_multiagent_camera_observation.py`; datos sintéticos, sin sensor activo |
| Entradas, `multiagent/mission_inputs.py`, `inputs/qgroundcontrol_adapter.py` | Importación, conversión a brief y `StructuredInterpreter` | `.plan`/`MissionDefinition` → brief con procedencia y hallazgos | Referencia geográfica, terreno; demo/manifest y supervisor | Pruebas QGC y `test_multiagent_structured_gate.py`; una sola altitud por brief |
| Observabilidad, `multiagent/tracing.py`, `observability/opik_export.py` | `Tracer`, `opik_dry_run`, exportación controlada | Eventos → JSONL y payload local | Agentes, CLI, evaluación | `test_multiagent_opik_bridge.py`, `test_opik_export.py`; sin envío nuevo a Opik |
| Simulación, `tools/simulation_lifecycle.py`, `tools/active_simulation.py` | START/STOP protegido y vinculación a procesos | Perfil, owner y autorización → sesión/binding | Docker, ROS 2, ArduPilot, Gazebo; entradas operativas | Tests de lifecycle y binding; contenedor detenido en esta inspección |

## Grafo real y ejecución añadida

```mermaid
flowchart TD
  O[Operador o Hermes vía MCP de planificación] --> I[interpret]
  I --> S[screen]
  S -->|rechazo o aclaración| F[finalize]
  S -->|válido| D[decompose]
  D --> A[drone_agent]
  A --> R[rover_agent]
  R --> C[assemble]
  C --> F
  F --> P[Propuesta pendiente de autorización]
  P --> H[Revalidación Hermes y rover]
  H --> G{Aprobación exacta de fixture}
  G -->|ausente| W[PENDING_AUTHORIZATION]
  G -->|presente| X[Tareas aéreas de prueba secuenciales]
  X -->|todas completadas y cerradas| Y[Tarea terrestre de prueba]
  Y --> Z[COMPLETED_OFFLINE e informe]
  X -->|fallo o timeout inyectado| E[FAILED y dependientes CANCELLED]
```

La demo de percepción ejecuta fase A, puerta de observación y fase B mediante
`integrated_mission.run`. La fase B incorpora el punto aceptado al brief, sin
inventar una posición. Los tres roles usan los respondedores de prueba existentes;
la revalidación Hermes es código determinista, no una conversación con su LLM.

```mermaid
sequenceDiagram
  participant O as Operador de prueba
  participant S as Supervisor LangGraph
  participant D as Drone Agent
  participant R as Rover Agent
  participant V as Validadores existentes
  participant E as Ejecutor fixture
  O->>S: Texto del escenario
  S->>D: Objetivos aéreos
  D->>V: Viabilidad y separación
  V-->>S: Propuestas validadas
  S->>R: Objetivo de observación sintética validada
  R->>V: Disponibilidad y ruta
  V-->>S: Propuesta global pendiente
  O->>E: Scope exacto del fixture (misión, intento, hash)
  E->>V: Revalidación aérea y terrestre
  E->>E: Muestras de prueba por cada tarea aérea y cierre
  E->>E: Comprobar dependencias, tarea terrestre y parada de prueba
  E-->>O: Informe, errores y hashes de resultados
```

## Estados, identidad y evidencias

`PENDING_AUTHORIZATION` espera una aprobación de tipo `OFFLINE_EXECUTOR_TEST_DOUBLE`
vinculada a `mission_id`, `attempt_id` y hash de la propuesta copiada. Un scope de
otro intento no permite avanzar. La validación precede a cualquier tarea. Las
transiciones de tarea registradas son `VALIDATING → APPROVED → RUNNING → COMPLETED`.
El fallo o timeout inyectado produce `FAILED`; los dependientes pasan a `CANCELLED`.
La cancelación cooperativa entre tareas es terminal. Las llamadas posteriores a
una instancia terminal devuelven una copia del resultado sin ejecutar de nuevo.
No hay reintento automático ni garantías entre procesos distintos.

El informe conserva el estado original de planificación. La aprobación real de la
propuesta continúa sin concederse. Las muestras y distancias son **calculadas a
partir del plan**, no medidas. `stopped=true` describe exclusivamente el fixture.
Los JSONL y el resultado se sellan mediante `SHA256SUMS`; una carpeta de salida
existente se rechaza. Los tiempos y hashes de traza pueden variar entre ejecuciones;
la reproducibilidad exigida corresponde a los estados y resultados funcionales.

## Arquitectura de despliegue y objetivo pendiente

```mermaid
flowchart LR
  subgraph HOST[WSL: aplicación Python]
    H[Cliente Hermes y proveedor configurable] --> M[MCP de planificación]
    M --> S[Supervisor LangGraph y especialistas]
    S --> V[Validadores y propuestas]
    V --> T[Fixture offline, sin transporte]
    V -. aprobación y admisión protegida .-> EX[Ejecutores existentes]
    TR[Trazas locales y evaluación]
    S --> TR
    T --> TR
  end
  subgraph SIM[Contenedor SITL: detenido al auditar]
    ROS[ROS 2 Humble y AP_DDS]
    AP[ArduCopter y ArduRover]
    GZ[Gazebo Harmonic]
    ROS <--> AP
    AP <--> GZ
  end
  EX -. sesión atribuida pendiente .-> ROS
  V -. contrato futuro .-> JR[Jetson Nano: adaptador JetRacer sin implementar]
  TR -. interfaz futura .-> SF[SafeFlight Desktop / Android]
```

AP_DDS es el transporte del controlador ROS actual. MAVLink interviene en los
planes y herramientas existentes; no se afirma que este nuevo fixture lo utilice.
Hermes y los agentes pueden usar proveedores distintos. La configuración de
`MultiAgentConfig` ya separa modos/modelos; la nueva entrada MCP usa reglas y declara
cero llamadas. No se cambia la configuración del cliente Hermes.

La entrada MCP es comprobable en proceso, pero la conexión de una instalación de
Hermes a ese servidor sigue pendiente. No existe todavía una misión dron–rover
SITL completa acreditada. Los pines y políticas de seguridad del rover se mantienen.

## Interfaces necesarias para SafeFlight

Se propone consumir los mismos contratos, sin modificar otros repositorios:

| Información | Datos mínimos |
| --- | --- |
| Plan y estado | `mission_id`, `attempt_id`, hash de propuesta, tareas, dependencias y estado |
| Aprobación | Petición con alcance exacto; decisión humana por la puerta correspondiente; nunca reutilizar scopes de fixture |
| Inicio y progreso | ID de tarea/vehículo, secuencia, fuente, dominio offline/SITL/físico y marca temporal cuando exista |
| Resultado y error | Estado terminal, código/motivo, resultado por tarea, referencia de evidencia y hash |
| Telemetría | Frame, instante y reloj, posición, antigüedad, identidad de sesión y procedencia atribuida |

Esto es un diseño de interfaz, no un cliente ni un API de red implementado. La
cancelación física debe usar las garantías de los ejecutores; no se debe traducir
un `CANCELLED` del fixture a una afirmación de parada de un vehículo.

```mermaid
stateDiagram-v2
  state "_validate (paso interno)" as ADMISSION
  [*] --> ADMISSION
  ADMISSION --> REJECTED: entrada incompatible
  ADMISSION --> PENDING_AUTHORIZATION: contrato válido
  PENDING_AUTHORIZATION --> VALIDATING: scope de fixture exacto
  VALIDATING --> APPROVED
  APPROVED --> RUNNING
  RUNNING --> COMPLETED: resultado de prueba y cierre
  RUNNING --> FAILED: fallo o timeout inyectado
  PENDING_AUTHORIZATION --> CANCELLED: cancelación o dependencia fallida
  COMPLETED --> [*]
  FAILED --> [*]
  CANCELLED --> [*]
  REJECTED --> [*]
```

El supervisor recibe el informe mediante
`MissionOrchestrator.consolidate_offline_execution`: comprueba scope, identidad de
cada resultado, todos los estados completos, exactamente una ejecución por tarea y
cierre sin error antes de emitir `COMPLETED_OFFLINE`. Una evidencia contradictoria
produce `REJECTED`. El resultado consolidado contiene el hash del informe recibido.
