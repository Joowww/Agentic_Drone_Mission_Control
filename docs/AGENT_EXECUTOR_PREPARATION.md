# Preparación offline de agentes y ejecutor multivehículo

El adaptador `multiagent.supervisor.executor_preparation` traduce la salida real
del Supervisor con DroneAgent y RoverAgent a un directorio de misión compatible
con el contrato congelado del ejecutor candidato. **PREPARED_OFFLINE_ONLY es una
preparación de prueba, nunca autorización de movimiento ni ejecución SITL.**

La base de agentes permanece en `86b8cb6ae24fe1b379268837bd182eef6c061cd6`.
La revisión concreta de `integration/multivehicle-staging-candidate` queda
identificada por el commit `EXECUTOR_CONTRACT_COMMIT` (en la 2.0 se retiró la fijación por
SHA de cada archivo, `executor_contract/source.json`; ver decisión D7). La
[inspección previa](AGENT_EXECUTOR_INTERFACE_BASELINE.md) identifica las
diferencias entre los contratos. No se ha incorporado el runtime a los agentes.

```mermaid
flowchart TD
    R[Solicitud y contexto declarados] --> S[Supervisor existente]
    S --> D[DroneAgent por dron]
    S --> G[RoverAgent]
    D --> P[Propuestas, tareas y revisión conservadas]
    G --> P
    P --> V[Reconstrucción y revalidación de planes]
    V --> C[Validación candidata SITL_NATIVE congelada]
    C --> F[Puerta OFFLINE_TEST separada]
    F --> O[Misión preparada, ejecución no iniciada]
    C --> X[Rechazo con causa]
```

## Reproducir

Desde este checkout, con Python 3.12 y las dependencias del proyecto:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt -c constraints-verified.txt
.venv/bin/python -m multiagent.supervisor.executor_preparation_demo --out /tmp/preparacion-agentes-nueva
TFG_PIPELINE_ROOT=/tmp/preparacion-agentes-nueva .venv/bin/python -m mission_control viewer --port 8765
```

Abrir `http://127.0.0.1:8765/experiments.html?run=replanned` o seleccionar
`success`, `failure`, `without-approval` y `stale-approval`. Usar un directorio
nuevo en cada ejecución. No requiere Docker, Gazebo, MAVLink, hardware, GPU,
credenciales ni un servidor de modelos. El visor solo admite lectura.

| Caso | Entrada y resultado verificable |
|---|---|
| success-source → success | Delegación real; ruta terrestre N3,N2,N1 válida; revalidación y tres aprobaciones TEST_FIXTURE → PREPARED_OFFLINE_ONLY. |
| without-approval | Los mismos archivos pasan validación; sin registros de aprobación → REVALIDATED_PENDING_TEST_APPROVAL. |
| failure-source → failure | Orden N3,N1,N2; un tramo de sqrt(50) ≈7,071 m supera 6 m. Replanificación desactivada para este control; hay propuesta alternativa conservada, pero no revisión aplicada → rechazo. |
| replanned-source → stale-approval | Mismo problema y mismos límites, replanificación habilitada; RoverAgent propone MIN_MAX_LEG, Supervisor pide revisión y revalida N1,N2,N3. Las aprobaciones de success se rechazan. |
| replanned | Nueva fixture explícita ligada al nuevo manifiesto, planes y sesión → PREPARED_OFFLINE_ONLY. |

Los tres tramos de las dos rutas válidas miden 5 m en coordenadas locales.
Las pequeñas diferencias geodésicas y redondeos se comprueban con los validadores
existentes, sin modificar los umbrales. El escenario nativo sintético ya existía
en el candidato: 0,5 m/s, 6 m por tramo, 20 m totales. El perfil admisible del
ejecutor nativo es más amplio (<=1 m/s, 2–10 m por tramo, <=50 m); **también se
exigen los límites más restrictivos del escenario**. La ruta submétrica del
controlador Gazebo se rechaza para este destino. Su política queda intacta.

Cada llamada a `Supervisor.plan` crea su propia misión y run, conservados sin
renombrar. `demo-result.json` relaciona explícitamente las sesiones. La revisión
interna del rover sí pertenece a una misma conversación en `replanned-source`.
No se presenta esa relación posterior como una única misión histórica.

## Contrato del adaptador

Entrada: bundle indexado `tfg.pipeline-artifacts/1`, `pipeline.json`, misión del
Supervisor y copia de los cinco inputs declarados en `inputs/`: escenario,
contexto, sitio, flota y capacidades. `executor_preparation_demo.planning_bundle`
produce ese formato invocando el Supervisor existente. No modifica la API ni
el modo de producción de los agentes. El adaptador no acepta planes sueltos
desvinculados de una conversación ni una etiqueta de validación como garantía.

1. Verifica índice, tamaños, rutas y ausencia de symlinks. Copia una sola vez los
   bytes consumidos a un directorio nuevo. Nunca escribe en la misión fuente.
2. Comprueba misión, manifiesto, tipos y roles 2+1, tareas únicas, orden,
   dependencias, hashes .plan y misión JSON. Las rutas deben ser relativas a
   `plans/`. La flota de destino está contrastada con BASELINE_FLEET del candidato.
3. Verifica diario y fingerprints de los modelos realmente delegados. Reconcilia
   de nuevo solicitud e interpretación; reconstruye rutas aéreas con
   `joint_aerial_plan`, coordinación temporal y bytes de misión. Reconstruye la
   ruta terrestre desde los puntos y límites declarados. Compara los bytes y
   ejecuta los verificadores QGC y `validate_global` existentes.
4. Relaciona la propuesta seleccionada y su VALIDATION_RESPONSE con el hash final.
   Conserva `agent_task_id` (p. ej., AIR_SECTOR_A) y `executor_task_id`
   (AIR_drone_01); no presupone que sean iguales. Conserva revisión, IDs de
   mensajes, misión, run, plan y dependencias.
5. Ejecuta el dispatcher exacto del candidato en modo SITL_NATIVE. Se rechazan
   retardos aéreos distintos de cero y dependencias que el runtime actual no
   representa: solo rover después de drone(s), condición COMPLETED.
6. Comprueba los registros recibidos usando `approval.check(mode=OFFLINE_TEST)`.
   No crea registros de aprobación: el generador de fixtures está separado en el
   harness de demostración. Un booleano, un hash suelto, una fixture caducada o
   una identidad/sesión/manifiesto distintos no bastan.

Salida: `preparation.json` (`tfg.agent-executor-preparation/1`), copia exacta de
`mission/manifest.json`, `mission/plans/*`, input snapshots y diarios locales.
El candidato puede leer ese directorio de misión sin conversión de .plan. El
target nativo consume bytes .plan para objetivos GUIDED; el JSON de misión aéreo
se conserva y vincula por integridad y compatibilidad con otros ejecutores.
Los textos `execution`/`TRANSFORMED` heredados del dispatcher describen también
el camino H2/Gazebo: no son prueba de una transformación, upload o ejecución
nativa realizada. El adaptador declara por separado su destino nativo.

Los eventos de preparación son comprobaciones realmente realizadas, atribuidas
a OfflinePreparationValidator y OfflineTestApprovalGate. La conversación del
Supervisor/DroneAgent/RoverAgent se preserva aparte, sin reconstruir mensajes.
Ambos diarios tienen correlación y hashes; el segundo no prolonga de manera
ficticia el run original de planificación. Las trazas y el export Opik son locales.

La aprobación se evalúa en `evaluated_at_utc`; el visor presenta ese resultado
registrado, no una aprobación vigente al abrir la página. `test_approval_inputs_sha256`
permite vincular las fixtures guardadas por el harness sin exportar una concesión
operacional. El candidato también comprueba `approval_id` y caducidad.

Invocación independiente (sin fixtures deja la preparación pendiente):

```bash
.venv/bin/python -m multiagent.supervisor.executor_preparation \
  --source /tmp/preparacion-agentes-nueva/replanned-source \
  --out /tmp/otra-preparacion-nueva --execution-id EXE-offline-check
```

El CLI devuelve 2 para rechazo estructural/semántico y 0 para preparación o
validación pendiente de aprobación de prueba; **el código 0 no autoriza ejecutar**.
La corrupción del índice/contrato o una ruta no segura se rechazan antes de crear
salida. No se habilita un modo OPERATIONAL ni un callback al runtime.

## Replanificación y autorizaciones

Las aprobaciones detalladas vinculan plan, misión JSON, tarea, vehículo, clase,
misión, manifiesto y sesión. Cualquier revisión del manifiesto obliga a solicitar
nuevos registros incluso para vehículos con bytes .plan idénticos. Las
regresiones incluyen cambios de plan y cambios solo de dependencias manteniendo
el mismo mission_id: no dependen únicamente del cambio de ID entre sesiones.

Esto invalida el uso de registros antiguos **con la preparación revisada**.
No elimina evidencia ni reescribe registros antiguos; tampoco revoca una sesión
real ya abierta ni bloquea globalmente la ejecución manual de un bundle anterior.
La selección de revisión activa, revocación persistente y exclusión entre
sesiones requieren integración transaccional en la frontera operacional.

## Antes de conectar SITL real

- Integrar y revisar el contrato fijado contra el HEAD que se seleccione entonces;
  si cambian las dependencias congeladas, el adaptador rechaza por drift.
- Separar explícitamente las aprobaciones offline de las concesiones del backend
  REAL_SITL. La prueba de contrato reproduce que el checker candidato delega al
  modo OFFLINE_TEST independientemente del backend; no se ha corregido en otro
  worktree ni se afirma que una fixture sea imposible de reutilizar allí.
- Definir el punto único de admisión operacional, identidad del operador,
  consentimiento para misión/planes exactos y registro persistente de revisión
  activa, revocación y consumo único. El CLI sitl_run exige una declaración humana
  y aislamiento, pero sus registros actuales no son autenticación criptográfica.
- Ejecutar solo en una sesión SITL independiente acreditada, con enlaces,
  SYSID/instancia y procedencia comprobados de nuevo al abrir. Los endpoints
  presentes aquí son datos declarados; no se ha hecho ningún socket MAVLink.
- Mantener los drones antes del rover; el rover necesita resultados terminales
  confirmados y sesiones liberadas. LAND/RTL y DISARM se verifican con el contrato
  de finalización y evidencias de esa ejecución, nunca con último waypoint.
- Integrar retardos/DAG en el ejecutor o seguir rechazando planes que los necesitan.
  No ensanchar la política del controlador rover para resolver incompatibilidades.
- Añadir retorno de observaciones real, trazas, cancelación, pérdida de enlace,
  cierre y recuperación a través de la interfaz de resultados ya existente. Esta
  demo no inventa telemetría ni pone una misión en COMPLETED.

## Inferencia LLM real: componentes existentes y trabajo pendiente

Inspección estática del código, sin llamada de inferencia ni prueba de un endpoint:

| Pieza existente | Conexión pendiente |
|---|---|
| `providers.ProviderClient`, `model_intent`, `scenario.reconcile` | El Supervisor admite `model_intent` y procedencia; el harness actual es determinista. Cablear una llamada explícita y registrar modelo, proveedor, hashes, latencia, fallos y fallback declarado. Esto afecta interpretación, no convierte a ambos especialistas en generativos. |
| `llm_agents.AgentLoop`, ToolRunner y presupuestos | Son un runtime opcional anterior, no las instancias stateful del incremento jerárquico. Definir para cada especialista un esquema de propuesta/revisión ligado al mismo task_id, mission_id, run, revisión y fingerprints; después pasar por los mismos validadores deterministas. |
| Prompts y adaptadores de modelos existentes | Catálogo restringido a consulta/análisis; no ofrecer ejecución, autorización, red de vehículos ni secretos. Limitar iteraciones, herramientas, tokens, tiempo y reintentos; rechazar respuestas inválidas y cambios de límites no autorizados. |
| Tracer y mensajes `decision_kind=DETERMINISTIC_RULES` | Registrar llamadas generativas como tales y versionar el contrato si se añaden decisiones LLM. No etiquetar inferencias nuevas como reglas ni inventar conversaciones históricas. |

La disponibilidad de proveedor, recursos y credenciales debe comprobarse antes
de inferencia. No se ha inspeccionado el contenido de secretos ni contactado
servicios. Se necesitan ensayos separados con fallos de modelo y propuestas
adversarias. Mantener la comparación A–F anterior intacta y distinguir claramente
los factores: tres roles, memoria, heurística de reparación, herramientas e
inferencia. Esta conexión offline no mide una mejora de calidad ni demuestra
que tres agentes superen al coordinador anterior.

## Integración Git y rollback

La rama nueva parte del HEAD de agentes, sin incorporar commits a staging.
Orden local: fijación de contratos/fixtures e inspección → adaptador, demo,
regresiones y visor → documentación y evidencias selladas. Incorporar ese orden
solo tras revisión; no se ha realizado cherry-pick, merge ni push.

Los conflictos probables son `webapp/data.py`, `experiments.html/js` si el visor
ha avanzado. Los archivos nuevos del adaptador son opt-in. No sustituir
`plan_dispatch.py` de producción por la copia congelada ni mover la fixture del
runtime a imports de producción. Después de integrar, ejecutar la suite focalizada
registrada en el informe y verificar SHA256SUMS y los pins de contrato.

Rollback: retirar el comando de preparación y la sección opcional del visor;
revertir el incremento en orden inverso dejando las evidencias conservadas en
una copia sellada. Sin cambios de políticas, bases de datos, servicios o sesiones
operacionales que restaurar. No reescribir commits citados por evidencias.
