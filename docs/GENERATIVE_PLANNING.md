# Inferencia opcional en la planificación jerárquica

El incremento parte de `6a863df6fdec7d2fb28fafd72b4ca96b1ea7d099`. El primer
vuelo `76ef12f99fbc46d19fb826e08739af8a4189c1b5`, la etiqueta
`baseline/agents-sitl-first-flight-2026-11-28` y sus evidencias se conservan.
No se ejecutan vuelos ni se cambian autorizaciones REAL_SITL o failsafes.

`PlanningInference` es un contrato de propuestas estructuradas desacoplado de
los agentes. Reutiliza `providers.ProviderClient` para EETAC/AIDA y el adaptador
local existente para Ollama. Ningún proveedor es obligatorio: `provider=none`
mantiene la planificación determinista sin efectuar llamadas ni inventar
respuestas. Un proveedor habilitado que falla bloquea la propuesta; no se
sustituye silenciosamente por otro proveedor ni por un resultado determinista.

La configuración permite elegir proveedor, modelo, endpoint, timeout, semilla,
presupuesto de llamadas y tiempo, tokens locales y hasta un reintento. El
presupuesto de sesión es cooperativo entre llamadas y el transporte HTTP tiene
su propio timeout. No implica preempción arbitraria de Python ni cancelación
del cálculo remoto después de que el cliente agote su plazo.

## Responsabilidades

| Rol existente | Propuesta generativa | Comprobación y aplicación |
|---|---|---|
| Supervisor | Interpretación estructurada de cantidades/sectores/retorno y asignación de sectores a vehículos disponibles; alternativa de asignación tras fallo. | `scenario.reconcile`, registro de disponibilidad, conservación de objetivos, factibilidad por especialista y validación conjunta. La asignación identifica propiedad del sector; su orden se normaliza al validado por el especialista. |
| DroneAgent, una instancia por dron | KEEP o permutación de puntos ya delegados. | Valida la permutación y vuelve a ejecutar `propose`, restricciones de batería/viento/geometría, coordinación conjunta y exportador QGC. Un REASSIGN/CLARIFY no autoriza ni se convierte automáticamente en una ruta. |
| RoverAgent | Interpreta la tarea; tras rechazo geométrico puede proponer una permutación explícita. | Primero se valida la tarea original. La alternativa conserva todos los puntos y límites, se evalúa, se solicita revisión y el Supervisor la reconstruye independientemente antes de generar el plan. |

No hay agentes nuevos ni un segundo supervisor. Las alternativas se limitan a
objetivos y límites declarados. No se aplican coordenadas libres, nuevos
objetivos, DAGs arbitrarios, prioridades operacionales o relajaciones generadas
por un modelo. Es una integración de interpretación, asignación y decisiones de
orden de visita; no se afirma navegación generativa libre ni autonomía de vuelo.

Los mensajes MODEL_PROPOSAL distinguen MODEL_OUTPUT, SYNTHETIC_MODEL_FIXTURE y
MODEL_INFERENCE_ERROR. Las decisiones de aceptación siguen siendo deterministas.
VALID_SCHEMA significa solo que el contrato de respuesta pasó sus comprobaciones;
no significa misión factible, autorización o finalización.

Cada llamada conserva rol, vehículo, tarea, revisión, misión y run, proveedor,
modelo solicitado/respondido, prompt y respuesta con hashes, duración, fallos y
tokens/timing del servicio cuando existen. No se guarda razonamiento interno.
`mission/inference/selected-intent.json` enlaza la interpretación efectivamente
consumida sin reescribir la solicitud original. Las respuestas de adapters de
test inyectados se etiquetan siempre SYNTHETIC.

El adaptador offline anterior se reutiliza: comprueba esa interpretación y
reconstruye la permutación seleccionada desde las evidencias de revisión. No se
modifica su puerta de autorización ni se llama al ejecutor. Las misiones nuevas
no copian aprobaciones anteriores; el contrato existente vincula cada aprobación
a los bytes y al manifiesto exactos. La supersesión persistente del baseline
permanece disponible sin cambios.

El mismo opt-in está conectado al CLI y al servidor MCP existentes. No añade
herramientas de aprobación o ejecución. Por ejemplo, para el comando `plan` o
el proceso `mcp_server`, configurar explícitamente:

```bash
export TFG_PLANNING_INFERENCE=1
export TFG_PLANNING_PROVIDER=ollama
export TFG_PLANNING_MODEL=qwen3-4b-instruct-64k:latest
export TFG_PLANNING_ENDPOINT=http://127.0.0.1:11434
```

También se admiten `TFG_PLANNING_TIMEOUT_S`, `TFG_PLANNING_RETRIES`,
`TFG_PLANNING_MAX_CALLS` y `TFG_PLANNING_REPLAN`. Sin ese opt-in se conserva el
comportamiento anterior. El modo nuevo evita una segunda llamada del intérprete
legacy incluso si `TFG_LLM_PROVIDER` existe en el entorno. Se rechaza combinarlo
con otro argumento/archivo de intención modelada. No se ha reconfigurado el
perfil Hermes del usuario; las pruebas lanzan su propio servidor MCP aislado.

## Uso reproducible

Con las dependencias del proyecto instaladas en una `.venv` propia:

```bash
# Solo inventario; las credenciales no se serializan.
.venv/bin/python -m multiagent.supervisor.provider_inventory --out /tmp/proveedores-nuevos.json --probe-remote

# Sin proveedor: no requiere un servicio local o remoto.
.venv/bin/python -m multiagent.supervisor.generative_demo --out /tmp/demo-determinista-nueva

# Inferencia auténtica, únicamente si ese modelo aparece en el servicio existente.
.venv/bin/python -m multiagent.supervisor.generative_demo \
  --provider ollama --model qwen3-4b-instruct-64k:latest --endpoint http://127.0.0.1:11434 \
  --out /tmp/demo-generativa-nueva

TFG_PIPELINE_ROOT=/tmp/demo-generativa-nueva .venv/bin/python -m mission_control viewer --port 8765
```

Abrir `http://127.0.0.1:8765/experiments.html`: propuestas, llamadas, errores y
validaciones se presentan en el visor de solo lectura. El caso `invalid_reply`
es un control sintético deliberado, separado de las respuestas reales. El caso
`provider_failure` intenta una conexión local sin servicio y registra el error
real del transporte. `tool_failure` inyecta explícitamente una excepción en el
validador desde el harness y debe bloquear; no se presenta como un fallo
espontáneo del modelo ni como una recuperación de infraestructura inexistente.

EETAC y AIDA usan los nombres/configuración del proveedor existente y sus reglas
de credenciales y transporte. La inferencia desde CLI lee su configuración del
entorno; el inventario también puede inspeccionar el perfil Hermes. Tener una
credencial o listar modelos no equivale a recibir una respuesta válida.
No se inicia, reinicia, instala ni descarga un servicio/modelo para la demo.

## Comparación científica

```bash
.venv/bin/python -m experiments.generative_planning.evaluate \
  --provider ollama --model qwen3-4b-instruct-64k:latest --repetitions 3 \
  --out /tmp/comparacion-generativa-nueva
.venv/bin/python -m experiments.generative_planning.figures \
  --source /tmp/comparacion-generativa-nueva --out /tmp/figuras-generativas-nuevas
```

A es el Supervisor anterior sin conversación stateful; B activa jerarquía y
reparación heurística; C añade LLM sin reparación; D permite propuestas de
reparación generativas. A y B ya contienen conocimiento especializado y
validadores de dominio: no son controles sin especialistas. Las seis entradas
son idénticas entre variantes, el orden se aleatoriza con semilla y se conservan
todas las respuestas, fallos y resultados. Si no se selecciona proveedor, C/D
quedan NOT_RUN y no se presentan como modelos reales.

Las expectativas y criterios técnicos están en `cases.json`. Tres casos son
factibles (incluyendo reasignación con desviación explícita de número de drones)
y tres deben rechazarse. Los controles de respuesta inválida/proveedor/herramienta
se mantienen separados del benchmark de factibilidad. Las expectativas no tienen
revisión académica externa; las cotas terrestres se comprueban además con
aritmética independiente en tests.

Se conservan tasas de planificación/recuperación/rechazo, FP/FN, violaciones del
contrato de respuesta, latencias, llamadas, tokens declarados, reintentos y CPU
del cliente. No se interpreta esa CPU como coste total del servidor/GPU ni se
infiere coste monetario. Los intervalos Wilson usan seis escenarios únicos de
la primera repetición; las repeticiones no se cuentan como nuevas misiones
independientes. Si cambia el resultado entre repeticiones, se declara.

Las diferencias de latencia entre flujos incluyen modelo, validación, trazas y
etapas alcanzadas; el residuo tras restar duración del modelo tampoco es una
medición aislada de coordinación. No se presupone ventaja del LLM ni se atribuye
recuperación a tener tres roles. Las comparativas históricas permanecen intactas.
