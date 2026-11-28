# Inferencia real en la arquitectura jerárquica

28/11/2026. Rama `feature/llm-hierarchical-planning`, worktree independiente.
Base: `6a863df6fdec7d2fb28fafd72b4ca96b1ea7d099`. El tag del primer vuelo sigue
apuntando a `76ef12f99fbc46d19fb826e08739af8a4189c1b5`; no se ha modificado el
baseline ni ejecutado un vuelo nuevo. No se ha hecho push, merge o Release.

**Resultado funcional:** lenguaje natural → inferencia auténtica → Supervisor
existente → DroneAgent/RoverAgent existentes → validadores deterministas →
planes offline pendientes de autorización. Un mismo modelo sirve a los tres
roles: supervisor, dos instancias aéreas y una terrestre; no son tres modelos
independientes ni procesos distribuidos.

## Implementación y reutilización

Se reutilizan LangGraph, las clases stateful del incremento jerárquico, el
cliente de proveedores y adaptadores de modelos existentes, los validadores
primarios y globales, los exportadores QGC, el adaptador offline y el visor.
No se crea un segundo supervisor ni otro contrato de autorización.

`planning_inference.py` añade configuración y respuesta estricta, duración,
errores, reintentos y presupuestos de sesión/llamadas. El proveedor `none` no
necesita ningún servicio. Un proveedor habilitado que falla bloquea el flujo;
no hay sustitución silenciosa de inferencia por heurística. Los adapters de
test inyectados se etiquetan siempre como SYNTHETIC.

El Supervisor propone cantidades/sectores/retorno y propiedad de sectores;
normaliza la intención y verifica disponibilidad, objetivos y propuestas. Los
DroneAgent pueden proponer permutaciones de sus puntos delegados. El RoverAgent
consulta una alternativa después de un rechazo, preserva objetivos y límites,
la evalúa y recibe una revisión que el Supervisor reconstruye independientemente.
Las llamadas y decisiones quedan vinculadas a misión, run, rol, vehículo, tarea
y revisión. Solo después se conocen los hashes de bytes .plan finales.

El CLI y MCP existentes permiten el opt-in con `TFG_PLANNING_INFERENCE=1` y
selección explícita de proveedor. No se añade ninguna herramienta de aprobación
o ejecución a MCP. La solicitud original se conserva; la intención realmente
consumida queda enlazada al registro de inferencia en un archivo complementario.

El adaptador anterior reconoce el estado de planificación pendiente, comprueba
esa intención y las revisiones generativas, y vuelve a validar los archivos.
Los paquetes nominal y replanteado reales terminaron en
REVALIDATED_PENDING_TEST_APPROVAL: [nominal](preparation-nominal/preparation.json)
y [replanteado](preparation-reordered/preparation.json). Ambos mantienen autoridad
false y no son admisiones operacionales.

## Proveedores y modelo realmente utilizado

| Fuente inspeccionada | Observación conservada | Alcance |
|---|---|---|
| EETAC, configuración del perfil Hermes | Credencial externa efectiva y transporte previamente permitido. La solicitud autenticada agotó 4 s sin respuesta HTTP útil. | No se afirma inferencia remota válida ni ausencia definitiva del servicio. |
| AIDA Qwen | Sin credencial efectiva en el entorno/perfil inspeccionado; política existente impide la llamada. | No se inventa ni busca una credencial alternativa. |
| Ollama, 127.0.0.1:11434 | Lista modelos; después devuelve respuestas válidas e integradas. | Proveedor opcional utilizado para las mediciones reales. |
| Perfil local antiguo en 11435 | Servicio no disponible en la sonda. | No se reinicia ni reconfigura. |
| Perfil Hermes global, Nous | Configuración inventariada. | No se hizo una inferencia con ese perfil ni se certifica su disponibilidad. |

Evidencia: [inventario](provider-inventory.json). El modelo usado es
`qwen3-4b-instruct-64k:latest`, digest anunciado
`6ac3292877cfb27148ca94088192a0ebc20747352c06f59266322bf39f33fbe2`.
Los requests locales usan temperatura 0, semilla 1729, contexto solicitado 4096,
máximo 512 tokens y timeout de 8 s. El nombre del modelo no supone haber probado
su ventana completa de 64k. Un primer smoke agotó 20 s; el posterior respondió
en 5,72 s. Los warmups quedan separados del benchmark.

## Inferencia auténtica y demo

El benchmark conserva **228 respuestas reales** de Qwen mediante HTTP, con
prompts, texto de respuesta, hashes, tokens y tiempos reportados por el servicio.
No son muestras de un doble de prueba. Además, una petición al servidor MCP
real por STDIO produjo un plan con **6 respuestas reales**, validación de los
tres vehículos y `movement_authorized=false`: [prueba MCP](mcp-real/proof.json).
No se ejecutó una sesión completa del binario Hermes con su perfil de usuario.

La [demo](demo/lineage.json) conserva copias exactas de seis ensayos D del
benchmark, sin contarlas de nuevo como inferencias:

- Nominal: plan validado pendiente de autorización.
- Ruta inválida: N3→N1 supera 6 m; el modelo propone N1,N2,N3, tres tramos de 5 m;
  revisión 1, revalidación y plan pendiente.
- Vehículo no disponible: propuesta generativa de reasignación/consolidación,
  validación nueva con drone_01 y rover_01; la desviación exige revisión humana.
- Restricción nueva e inviabilidad: rechazo sin ampliar límites.
- Viento excesivo: rechazo de la misión aérea solicitada.

Controles separados: `invalid_reply` es una respuesta **sintética** malformada
para el contrato; no se presenta como una alucinación observada del Qwen real.
`provider_failure` provoca una conexión local sin servicio y conserva el fallo
real de transporte. `tool_failure` inyecta explícitamente una excepción en el
validador después de dos respuestas reales del modelo: bloquea, sin sustituir
el validador por un veredicto generativo ni afirmar recuperación de la herramienta.

Capturas reales del visor, con perfil temporal de Chrome y servidor propio de
lectura: [nominal](browser/nominal.png), [inviable](browser/infeasible.png),
[replanificación](browser/reorder.png), [control inválido](browser/invalid_reply.png)
y [fallo de proveedor](browser/provider_failure.png). PNG y DOM no se han
recreado ni editado. Los recuentos de filas se contrastan con el backend;
la primera captura fallida y el diagnóstico permanecen privados. La vinculación
exacta de fuentes está en [browser/source-verification.json](browser/source-verification.json).
La vista mantiene NOT_EXECUTED y canales de telemetría desconocidos.

## Comparación científica

Seis escenarios fijos × cuatro variantes × tres repeticiones = **72 ensayos**.
Los [criterios](comparison/reference.json) se fijaron antes del benchmark completo;
hubo pilotos previos, por lo que no se presenta como un estudio prerregistrado.
La aritmética terrestre independiente comprueba los límites de los casos de ruta.
No hay revisión académica externa de las etiquetas. El caso de indisponibilidad
permite reasignación con desviación declarada, según la política existente; no
se interpreta como cumplimiento literal de una exigencia rígida de dos drones.

| Variante | Factibles aceptados | Inviables rechazados | FP / FN | Recuperación | Mediana total |
|---|---:|---:|---:|---:|---:|
| A: supervisor anterior, reparaciones centrales | 9/9 | 9/9 | 0 / 0 | 6/6 | 0,144 s |
| B: jerarquía heurística actual | 9/9 | 9/9 | 0 / 0 | 6/6 | 0,152 s |
| C: jerarquía + LLM sin reparación | 3/9 | 9/9 | 0 / 6 | 0/6 | 7,921 s |
| D: jerarquía + LLM con reparación generativa | 9/9 | 9/9 | 0 / 0 | 6/6 | 10,086 s |

Los denominadores incluyen repeticiones: solo hay tres casos factibles y tres
inviables únicos, dos de ellos recuperables. No hubo inestabilidad de resultado
entre repeticiones. A y B ya tienen conocimiento especializado y reparación:
**D recupera frente a C, pero no mejora la calidad frente a B o A**. La diferencia
C/D corresponde también a permitir reparación; no demuestra un efecto causal
del número de agentes ni de usar un modelo.

Precisión observada 1 en todas las variantes; recall 1 en A/B/D y 1/3 en C;
exactitud 1 en A/B/D y 2/3 en C. Wilson 95% sobre seis escenarios únicos de la
primera repetición: [0,610;1] para A/B/D y [0,300;0,903] para C. Son intervalos
descriptivos bajo el modelo binomial, no garantía poblacional: fixtures elegidas
manualmente y llamadas correlacionadas no son una muestra aleatoria de misiones.

No hubo violaciones del contrato de respuesta en las 228 respuestas reales:
0/96 en C y 0/132 en D. Esto mide formato, campos y vinculación de puntos bajo
prompts acotados; no demuestra ausencia general de alucinaciones o errores
semánticos. Los validadores, no ese indicador, determinan la aceptación.

Tokens declarados por el servicio: C 44.559 de prompt / 3.969 de salida; D
65.757 / 5.454. Sin reintentos ni errores de proveedor dentro del benchmark.
La CPU agregada del wrapper cliente de inferencia fue 0,126 s en C y 0,134 s
en D; los ceros de A/B significan ausencia de llamadas, no coste de planificación
nulo. No se midieron CPU total del servicio, GPU, energía, memoria máxima o precio.

La mediana emparejada B−A es 29,7 ms, incluyendo memoria, mensajes,
revalidación, escritura y ruido del host. Las diferencias con C/D incluyen
inferencia y etapas distintas; no son coste aislado de coordinación. El host
estaba compartido y algunas regresiones se ejecutaron durante las primeras
mediciones. No se atribuye significación estadística a las latencias.

[Mediciones CSV](comparison/measurements.csv), [resumen completo](comparison/summary.json),
[diferencias emparejadas](comparison/paired-differences.json),
[tiempos/tokens por llamada](comparison/service-metrics.csv),
[gráficos](figures/planning-comparison.png). Los 72 ensayos originales completos
se conservan en el [archivo privado identificado por SHA](comparison/raw-archive.json);
la demo publicada declara exactamente qué ensayos reproduce. Las comparativas
anteriores permanecen intactas y no se mezclan sus métricas con estas.

## Seguridad y pruebas

**326 tests superados, incluidos 37 nuevos; 4 omitidos**, 146,28 s. Tres requieren
inferencia remota y uno la sesión completa de Hermes. La prueba real MCP/local
se ejecutó por separado. Es una suite focalizada, no toda la suite del repositorio:
[resumen](tests-summary.json), [casos derivados del JUnit](test-cases.json),
[salida final](final-regression.log). XML y fallos iniciales se conservan sin
modificar fuera de Git, con hashes en [private-log-index.json](private-log-index.json).

Se cubren esquemas inválidos, puntos inventados, vehículo desconocido,
contradicciones con el texto, permisos inyectados, límites nuevos, herramientas
fallidas, presupuestos, reintentos, fuente sintética y falta de proveedor.
Las pruebas integradas verifican CLI, MCP, visor y la reutilización del adaptador.

No se modifica ningún contrato REAL_SITL, failsafe ni política pasiva.
`PASSIVE_SCOPE_POLICY_ENABLED=False`. Se reutiliza la supersesión persistente
del baseline en un ledger nuevo exclusivamente offline: el manifiesto anterior
es rechazado tras abrir un proceso nuevo y las fixtures no son aceptadas como
REAL_SITL. [Prueba](revocation-proof/proof.json). En los dos planes reales de esa
demostración coinciden los bytes finales .plan, pero los manifiestos son
distintos; el test adicional de permutación aérea sintética sí cambia hashes
y demuestra el rechazo persistente. No se altera evidencia o aprobación anterior.

## Reproducción y siguientes pasos

La [guía](../../docs/GENERATIVE_PLANNING.md) incluye CLI, configuración MCP,
demo sin proveedor, demo real, evaluación y gráficos. Un directorio nuevo evita
sobrescribir evidencias. Para inspeccionar las evidencias conservadas:

```bash
TFG_PIPELINE_ROOT=evaluation/generative_planning_20261128/demo .venv/bin/python -m webapp.server --port 8765
```

Quedan pendientes: EETAC/AIDA accesibles con respuesta verificada; evaluación
externa y más escenarios/semillas/modelos; decisiones fuera del vocabulario
acotado actual; coste de servicio/GPU medido independientemente. No se aplican
prioridades libres, nuevos objetivos o DAGs generados ni se garantiza navegación
general con lenguaje arbitrario.

Antes del primer vuelo **generado con LLM**: revisar el paquete y sus propuestas,
mantener la revisión activa en el ledger persistente, emitir autorizaciones
nuevas del operador para los archivos exactos y obtener observaciones actuales
de identidad, procedencia SITL, estado, vigencia y condiciones de seguridad.
El vuelo histórico EXE-240672bc97e8 no satisface esa nueva admisión. No hay una
ejecución programada, autorizada o iniciada por este incremento.

Los [commits de código](source-commits.json), [archivos modificados](changed-source-files.json),
[preservación del baseline](preservation.json) y [hashes del algoritmo medido](algorithm-preservation.json)
permiten revisar la incorporación. Las zonas de conflicto probables son graph,
agents, mcp_server, CLI y visor. El incremento es opt-in; rollback consiste en
revertir sus commits en orden inverso conservando una copia sellada de las
evidencias. No requiere revertir estado operacional ni reescribir el baseline.
