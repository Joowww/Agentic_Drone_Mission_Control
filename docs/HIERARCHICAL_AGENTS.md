# Planificación jerárquica con especialistas y replanificación acotada

La ruta nueva reutiliza `multiagent.supervisor.graph.Supervisor`, `DroneAgent` y
`RoverAgent`. Se activa explícitamente con `CoordinationConfig(enabled=True)` o
con las CLI siguientes. Las entradas anteriores conservan su comportamiento
legacy; no se ha sustituido el supervisor ni migrado automáticamente todo perfil
Hermes al nuevo protocolo.

## Demo académica

Python 3.12 y las dependencias existentes:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt -c constraints-verified.txt
.venv/bin/python -m multiagent.supervisor.academic_demo --out /tmp/tfg-academic-nuevo
TFG_PIPELINE_ROOT=/tmp/tfg-academic-nuevo .venv/bin/python -m mission_control viewer --port 8765
```

Abrir `http://127.0.0.1:8765/experiments.html`. Utilizar una salida nueva.
La CLI ejecuta planificación nominal, problema de orden terrestre, rechazo de
una alternativa todavía inviable y replay de la misión nativa conservada.
Por defecto hace análisis MCP stdio real con el worker local restringido.
`--without-mcp` omite ese análisis de forma explícita. No se aprueba ni ejecuta
ningún vehículo. Los resultados esperados son PLANNED_PENDING_AUTHORIZATION,
PLANNED_PENDING_AUTHORIZATION, INFEASIBLE y REPLAY_FINISHED, respectivamente.

Para estudiar una condición individual:

```bash
.venv/bin/python -m multiagent.supervisor.agent_demo --case reorder --out /tmp/reordenacion-nueva
.venv/bin/python -m multiagent.supervisor.agent_demo --with-mcp --tool-fault tool-timeout --out /tmp/plazo-nuevo
```

El segundo comando debe terminar con código 2 y BLOCKED_TOOL_ANALYSIS. El plazo de
cliente de 1 µs se impone deliberadamente: no es una latencia de red natural ni
una llamada LLM simulada. El transporte es real, y se espera la respuesta acotada
para conservar la evidencia de limpieza. La gracia se mide por separado.

## Roles, estado y decisiones

```mermaid
flowchart TD
    U[Solicitud y contexto declarado] --> S[Supervisor existente: LangGraph]
    S -->|TASK_DELEGATED| D1[DroneAgent: drone_01]
    S -->|TASK_DELEGATED| D2[DroneAgent: drone_02]
    S -->|TASK_DELEGATED| R[RoverAgent: rover_01]
    D1 -->|Propuesta / aclaración / reasignación| S
    D2 -->|Propuesta / aclaración / reasignación| S
    R -->|Ruta / dependencia / alternativa evaluada| S
    S --> V[Validadores primarios y globales]
    V -->|Revisión necesaria| S
    V --> P[Planes e índices inmutables]
    P --> A[Autorización independiente: fuera de la demo]
    S --> T[Diario estructurado, eventos, Opik local y visor]
    H[Evidencia SITL histórica] -->|Importación por hash, sin vuelo nuevo| T
```

Hay **tres roles**, con cuatro instancias para dos drones y un rover. El
supervisor conserva registro, objetivos, dependencias, asignación y decisión
final. Cada especialista tiene memoria de misión/run/tarea/revisión, hashes de
entrada y propuesta, y un repertorio de operaciones de su dominio.

DroneAgent evalúa exclusivamente su vehículo: perfil, batería/consumo declarados,
viento, altura y sector. Puede pedir aclaración o recomendar reasignación; el
receptor debe demostrar su propia factibilidad. Los dos drones no comparten
memoria ni presuponen capacidades o energía iguales.

RoverAgent evalúa geometría, cinemática, reserva declarada y dependencias. Si el
orden no está fijado y hay un fallo relevante, evalúa MIN_MAX_LEG y propone la
alternativa. El supervisor decide y vuelve a calcular la ruta desde los datos
originales; una propuesta positiva falsificada no pasa esa comprobación.

La autonomía demostrada es **heurística y de planificación**. No hay aprendizaje,
inferencia generativa nueva, autoridad operacional ni procesos distribuidos de
agentes. Las herramientas locales son funciones de validación, MCP es un
transporte de herramientas, y los ejecutores siguen siendo adaptadores separados.
El runtime LLM previo del proyecto permanece opcional y no cuenta como una
inferencia realizada por esta demo.

El contrato completo está en [agent-messages-v1.md](contracts/agent-messages-v1.md).
Los presupuestos acotan revisiones y mensajes; el tiempo de las operaciones
Python es cooperativo. Las herramientas tienen plazos propios, hasta un reintento
y cierre acotado. No se promete preempción de una función Python arbitraria.

Un campo interno heredado `checks.execution_status=APPROVED` pertenece al
validador de viabilidad. No es un registro de `approval.py`: el sobre mantiene
execution_authorized=false, el estado global queda pendiente de autorización y
los archivos/resultados de ejecución no se crean. El visor distingue la
viabilidad de una aprobación efectiva.

`review_agent_result` registra observación → feedback → decisión en un directorio
nuevo, manteniendo intacta la planificación previa. Un fallo bloquea dependientes;
un COMPLETED declarado requiere el contrato terminal independiente. Ese método
no acredita la autenticidad del emisor ni permite completar un vuelo por etiqueta.

## Comparación reproducible

```bash
.venv/bin/python -m pip install -r experiments/agent_sandbox/requirements-science.lock
.venv/bin/python -m experiments.agent_architecture.evaluate --out /tmp/evaluacion-nueva --repetitions 3 --without-plots
.venv/bin/python -m experiments.agent_architecture.figures --source /tmp/evaluacion-nueva --out /tmp/figuras-nuevas
```

Las expectativas están fijadas antes de ejecutar en `experiments/agent_architecture/cases.json`.
Son 18 casos nuevos, sin mezclar ni modificar la referencia anterior de 56 casos.
La comparación contiene 14 problemas de planificación, dos controles de integridad
y dos fallos MCP. Solo la familia de planificación tiene la clase positiva
«propuesta completa factible, con desviaciones declaradas y autorización pendiente».
Los cambios de asignación aún requieren aceptación humana; no se miden como vuelos.

A recorre proceduralmente los mismos nodos; B usa el LangGraph previo. Ambos
reutilizan proponentes estateless y conocimiento de dominio, por lo que **no son
baselines sin validación especializada**. C añade memoria/mensajes y desactiva
reparaciones. D activa las propuestas y revisiones acotadas. E añade MCP y análisis
local. F no se ejecuta sin un proveedor configurado y verificado.

El resultado observado no demuestra superioridad de calidad frente a B: B y D
coinciden en los 14 casos. D recupera los tres positivos que C deja sin resolver
por tener desactivada la reparación. Esa diferencia aísla la política de reparación,
no una propiedad general de «más agentes». La conversación explícita y la memoria
por vehículo sí se verifican directamente, con su coste medido.

Los intervalos Wilson usan casos únicos estables. Repetir tres veces un caso no
triplica su tamaño muestral independiente. Las etiquetas no tienen revisión externa;
la muestra es sintética e intencional. Los deltas temporales incluyen política,
validación, registro y E/S; no son coste causal puro de coordinación o aislamiento.
Los tiempos de worker, CPU y RSS se publican con sus unidades y alcance.

## Evidencia nativa e integración

`native_evidence` importa el extracto por hash de EXE-0c16b23d00c1. Conserva bytes,
IDs, estados y anotaciones; el dossier es POSTHOC. La física fue ArduPilot SITL
nativo, no Gazebo, y la interpretación fue determinista. Los relojes de arranque de
los vehículos no se suman ni se convierten implícitamente a UTC. Las dependencias
se contrastan con decisiones UTC registradas.

La proyección al consumidor SafeFlight se documenta en
[safeflight-projection-v1.md](contracts/safeflight-projection-v1.md). Se prueba el
componente exacto conservado, no la aplicación completa ni un enlace MAVLink.
La procedencia extendida, HOLD, el eje de velocidad y los índices de progreso
siguen necesitando acuerdo entre repositorios. SafeFlight no se modifica.

## Incorporación futura

Base: staging en `6b56ccef54`. La rama de este incremento es hija independiente.
El orden exacto está en `evaluation/hierarchical_agents_20261128/source-commits.json`.
No aplicar estos cambios directamente sobre cc6cd73a0 sin la consolidación previa.
No se ha hecho cherry-pick sobre la unificada, push, merge ni Release.

Los conflictos previsibles están en `supervisor/graph.py`, `agents.py`,
`fleet_replay.py` y `webapp/data.py`; preservar los cambios de los ejecutores SITL
que se entreguen por separado. No sustituir su admisión, recuperación ni cierre.
La copia nativa es evidencia de lectura, no la incorporación de ese ejecutor.

Tras cada incremento, ejecutar sus tests específicos; al consolidar, usar la
selección registrada en tests.json, los hashes de los bundles y los controles de
autorización/finalización. Ante un conflicto no verificable, abortar el cherry-pick.
Un rollback posterior debe usar reverts en orden inverso y conservar el paquete
sellado; no resetear worktrees ajenos ni regenerar sellos para admitir diferencias.
La rama publicable anterior permanece intacta. Su política de distribución deberá
revisar las nuevas unidades selladas completas, incluidos los tlogs legítimos;
no omitir solo un archivo de un extracto indexado y presentarlo como íntegro.

## Comprobación focalizada del incremento

```bash
.venv/bin/python -m pytest -q tests/test_agent_hierarchy.py tests/test_agent_demo_evaluation.py tests/test_academic_agent_demo.py tests/test_native_evidence.py tests/test_safeflight_view_contract.py tests/test_failed_close_clock_contract.py
```

La selección más amplia realmente ejecutada está en
`evaluation/hierarchical_agents_20261128/regression-command.txt`; sus 181 casos
preceden a los deltas de presentación/wrapper que se probaron por separado.
Los dos conflictos de política se documentan como fallos, no se convierten en
omisiones para presentar una suite global verde.
