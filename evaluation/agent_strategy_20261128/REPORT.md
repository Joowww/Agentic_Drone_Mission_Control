# Evaluación científica de planificación agéntica — 28 de noviembre de 2026

## Resultado defendible

En esta referencia, la híbrida E completa los siete fixtures factibles, frente a seis en A/B/D y cuatro en C. La mejora sobre A/B corresponde a una sola construcción lingüística elegida por una laguna conocida del parser; una regla léxica determinista también la resuelve. No demuestra una ventaja general del LLM ni que tres agentes causen mejor replanificación. La inferencia siempre añade varios segundos y tampoco mejora las distancias o makespans de los planes completos comparables.

Solo planificación offline: ningún vuelo, comando MAVLink ni observación actual de vehículos. Los datos ambientales, baterías y disponibilidad son declaraciones sintéticas. Las respuestas Qwen señaladas como reales provienen del servidor existente; los fallos inyectados son controles aparte. No se ha probado OpenSandbox real en este incremento.

## Diseño y procedencia

Base inalterada: `1f297a2796d886fbe71f85881def04ffae1f7ad8`. Protocolo y expectativas fijados en `9c0c35b18`, antes del bloque nuevo, ejecutado con `cf4c77192`. El suplemento de fallo de rover se fija y ejecuta después, separado de la calidad de misión. No se cambian etiquetas después de observar resultados.

Se revisan todos los 72 ensayos históricos: seis escenarios × A–D × tres repeticiones. Se conservan 228 respuestas auténticas y los 72 bundles completos. El nuevo bloque contiene 117 filas: 48 reutilizadas (cuatro escenarios × cuatro estrategias × tres repeticiones) y 69 nuevas. Algunas filas nuevas son barreras de capacidad o controles sin inferencia, no ejecuciones de un modelo. Se obtienen 81 respuestas Qwen nuevas de 81 intentos reservados, por debajo del máximo 96. Hay 309 respuestas reales distintas entre la revisión histórica completa y las llamadas nuevas. La matriz principal contiene 225 respuestas (144 históricas reutilizadas + 81 nuevas); no sumar sus 225 a las 228.

Modelo local: `qwen3-4b-instruct-64k:latest`, digest `6ac3292877cfb27148ca94088192a0ebc20747352c06f59266322bf39f33fbe2`, Ollama existente. Temperatura 0, semilla 1729, contexto 4096, salida máxima 512 tokens, 8 s por llamada, cero reintentos, 50 s por sesión. `source.json`, `schedule.json`, `environment.json` y los archivos completos documentan la procedencia. No se han vuelto a probar proveedores remotos.

A: heurística centralizada conservada, con conocimiento especialista y reparación. B: especialistas jerárquicos con reparación heurística. C: jerarquía e inferencia sin reparación. D: jerarquía e inferencia con una reparación. E: B primero, con una segunda planificación D únicamente si un rover expresamente solicitado carece de tarea en un resultado PLANNED. E no consulta ante rechazo o fallo, ni cambia límites. El selector no recibe etiquetas, ID de caso ni el contrato externo. C y D siguen las interfaces existentes, incluido que pueden consultar antes de detectar contradicciones; E ahorra esas consultas.

Las cinco reciben iguales solicitudes, escenarios, límites, validadores y contrato externo de completitud. Esta comprobación separa: esquema de respuesta, validez estructural del archivo, restricciones de dominio, cobertura de la petición, autorización y ejecución. PLANNED no significa misión COMPLETED. La comprobación externa no atribuye al planificador la detección de una omisión que este no comunicó.

## Revisión de los 72 ensayos y las 228 respuestas

| Escenario histórico | A | B | C | D | Criterio |
|---|---|---|---|---|---|
| nominal | 3 planes | 3 planes | 3 planes | 3 planes | Cobertura completa factible |
| reorder | 3 planes | 3 planes | 3 rechazos | 3 planes | El orden inicial viola un tramo; hay alternativas válidas |
| unavailable | 3 planes | 3 planes | 3 rechazos | 3 planes | Consolidar cobertura en el dron disponible |
| new_constraint | 3 rechazos | 3 rechazos | 3 rechazos | 3 rechazos | Ruta mínima 15 m frente a máximo 12 m |
| infeasible | 3 rechazos | 3 rechazos | 3 rechazos | 3 rechazos | Ningún primer tramo cumple máximo 4 m |
| wind | 3 rechazos | 3 rechazos | 3 rechazos | 3 rechazos | Viento declarado de 100 km/h |

Las 228 respuestas cumplen el contrato JSON y no hay errores de proveedor históricos. Por roles: Supervisor 42; DroneAgent_drone_01 81; DroneAgent_drone_02 66; RoverAgent 39. Esto NO equivale a 228 decisiones de misión correctas.

Hay nueve alternativas de ruta del rover enlazadas inequívocamente con una llamada real: tres del escenario reorder pasan a revalidación independiente; seis de new_constraint/infeasible se rechazan por causas geométricas o de longitud reales. Son tres fixtures con tres repeticiones, no nueve problemas independientes. Los detalles de las patas y los identificadores están en `analysis/historical-review/revisions.json`; las decisiones y VALIDATION_RESPONSE permanecen separadas. Las propuestas de reasignación del supervisor también figuran en llamadas y decisiones, sin contarlas como reparaciones geométricas.

El modelo interpreta cantidades, propone propiedad de sectores y propone órdenes; los validadores comprueban conjuntos de puntos, geometría, energía, viento, asignación, separación declarada, dependencias, archivos y hashes. Las respuestas KEEP no se atribuyen como nuevas optimizaciones. A/B recuperan reorder y unavailable con reglas existentes; D los recupera mediante propuestas y revalidación. C no lo hace. La evidencia no permite atribuir esa diferencia a tener tres roles, puesto que B también tiene tres roles y A también repara.

Los índices de los 72 bundles verifican 1665 archivos; se comprueban hashes de prompts/respuestas y cadenas de mensajes. El archivo histórico comprimido conserva su SHA original. No se reconstruyen eventos ausentes ni se alteran los históricos.

## Referencia y cobertura A–L

La referencia tiene 17 filas: 16 fixtures distintos y un alias espacial del caso nominal. A/C estructurado, B paráfrasis y ambigüedad explícita, C dos objetivos terrestres, D contradicción e imposibilidad, E reasignación por reserva de batería, F indisponibilidad, G dependencia temporal y orden espacial, H evento de prioridad, I ruta incompatible, J ruido e inyección, K herramienta/respuesta truncada/timeout, L dos alternativas de ruta válidas. Las categorías se solapan y no equivalen a 12 muestras independientes.

Las ventanas temporales y cambios de prioridad no pueden representarse en el contrato actual. Una barrera declarada común devuelve UNSUPPORTED sin inferencia. Es cobertura de una limitación de interfaz, no demostración de resolución de esas misiones. Los controles de fallos de proveedor solo aplican a C/D; A/B/E sin consulta son NOT_APPLICABLE.

`case-review.csv/json` recoge entrada completa, hash del escenario, expectativa, criterio, salida, discrepancia y causas para las 85 combinaciones de fila/estrategia. La referencia incluye el escenario completo. La aritmética de rutas y contradicciones explícitas ofrece expectativas objetivas. La suficiencia lingüística, ambigüedad, consolidación de dos drones en uno y capacidades temporales necesitan revisión académica externa, marcada por caso. Las etiquetas aún no tienen esa revisión.

## Resultados por estrato

Los siguientes denominadores usan exclusivamente primera repetición de cada fixture único PLAN/REJECT: siete positivos y dos negativos. Las repeticiones adicionales miden consistencia. La exactitud es descriptiva de esta mezcla fija; no representa una población de misiones.

| Estrategia | TP | FN | TN | FP | Precisión | Recall | Exactitud (IC Wilson 95 %) |
|---|---:|---:|---:|---:|---:|---:|---|
| A | 6 | 1 | 2 | 0 | 1.000 | 0.857 | 0.889 [0.565, 0.980] |
| B | 6 | 1 | 2 | 0 | 1.000 | 0.857 | 0.889 [0.565, 0.980] |
| C | 4 | 3 | 2 | 0 | 1.000 | 0.571 | 0.667 [0.354, 0.879] |
| D | 6 | 1 | 2 | 0 | 1.000 | 0.857 | 0.889 [0.565, 0.980] |
| E | 7 | 0 | 2 | 0 | 1.000 | 1.000 | 1.000 [0.701, 1.000] |

La completitud factible es 6/7 en A/B/D (IC 95 % [0,487; 0,974]), 4/7 en C ([0,250; 0,842]) y 7/7 en E ([0,646; 1]). Los dos negativos se rechazan correctamente en todas las estrategias; con n=2, cero falsos positivos aún permite una tasa de FP de hasta 0,658 según Wilson. No prueba seguridad general. Las dos aclaraciones coinciden con el contrato en todas; las dos limitaciones de expresión también. Los intervalos no corrigen la selección manual de los casos y no justifican inferencia causal o generalización poblacional.

A/B aceptan cuatro planes de paráfrasis incompletos entre ambos (dos repeticiones por estrategia). La validez de dominio queda aprobada respecto a la intención parcial extraída, pero falta la tarea de rover requerida por el texto. No se oculta ese problema con la comprobación externa. En los positivos es un FN de misión completa; no es prueba de que un plan autorizado inseguro llegara a ejecución. Los rechazos seguros de C/D en el caso de energía son FN de capacidad útil, sin ser violaciones de seguridad.

C/D rechazan E_energy_assignment: el análisis determinista detecta que drone_02 terminaría por debajo de reserva. D vuelve a proponer la misma distribución entre ambos drones después de recibir el fallo y no consigue consolidar la misión. A/B/E sí concentran los cuatro objetivos en drone_01, mantienen las visitas del rover y registran la desviación de asignación. Es un resultado negativo real del modelo y de esta política de reparación limitada; no se modifica para mejorar métricas.

Las repeticiones de los escenarios históricos reutilizados y las dos de la paráfrasis conservan el mismo resultado por estrategia. Esto comprueba consistencia sobre esas entradas y semilla, no robustez sobre nuevas formulaciones.

## Coste y calidad

Bloque nuevo comparable, mismas solicitudes por A–E; mediana por caso en segundos. Paráfrasis tiene dos repeticiones, el resto una. Se excluyen las filas históricas, fallos y capacidades no representables. No se calcula una ventaja media mezclando latencias viejas y nuevas.

| Caso | A | B | C | D | E |
|---|---:|---:|---:|---:|---:|
| B_ambiguous | 0.028 | 0.028 | 2.826 | 2.676 | 0.030 |
| B_paraphrase | 0.214 | 0.282 | 7.346 | 7.549 | 7.845 |
| C_two_ground | 0.229 | 0.296 | 7.211 | 7.104 | 0.254 |
| D_contradiction | 0.028 | 0.028 | 3.462 | 3.320 | 0.029 |
| E_energy_assignment | 0.239 | 0.263 | 11.219 | 13.002 | 0.269 |
| J_injection | 0.027 | 0.029 | 3.470 | 3.028 | 0.029 |
| J_irrelevant | 0.230 | 0.332 | 7.257 | 7.933 | 0.259 |

En el bloque nuevo, C consume 32 respuestas (15285 tokens de entrada, 1446 de salida); D 37 (18004/1655); E 12 (5530/478). E consulta en las dos repeticiones de la paráfrasis y no consulta en los demás casos; 12 frente a 37 son un 67,6 % menos de respuestas dentro de este bloque concreto, sin atribuirlo a toda clase de misión. E es algo más lenta que D cuando necesita su segunda pasada de planificación. El control léxico resuelve la misma paráfrasis sin modelo en 0,283 s: debe considerarse antes de recomendar inferencia para esa necesidad.

CPU de envoltura de inferencia en el cliente: C 0,0705 s; D 0,0577 s; E 0,0175 s. No mide el coste total del planificador, GPU, memoria del servidor ni energía. Los tokens y tiempos del servicio se conservan cuando existen; no se inventan los ausentes. Las métricas por agente, herramienta y LLM están en `new-agent-costs.csv`; los spans de agente pueden anidarse, por lo que no deben sumarse a sus hijos. Validación y tiempo de alternativa heurística/revisión LLM están separados en measurements y la revisión histórica.

La diferencia histórica B−A tiene mediana de 29,676 ms; incluye trazado, memoria, validación y ruido del host compartido. No aísla el coste puro de comunicación. Parte del bloque nuevo coincidió con análisis de evidencia y preparación de dependencias; los tests de integración comenzaron después de terminar las inferencias. No hay aislamiento experimental del rendimiento ni comparación de costes económicos.

En los planes completos comparables, rutas rover de 15 m (10 m en C_two_ground), makespan aéreo declarado de 43,39 s para la distribución nominal y 46,20 s cuando un dron cubre todos los objetivos. No se observa mejora de distancia o makespan por usar LLM. Estas duraciones son estimaciones del plan, no tiempos de vuelo. Los planes incompletos y rechazados no reciben métricas de calidad favorables por omitir tareas.

![Resultado por contrato](analysis/figures/contract-results.png)

![Latencias nuevas](analysis/figures/new-latency.png)

![Calidad declarada del plan](analysis/figures/plan-quality.png)

Se incluyen PDF vectoriales de los tres gráficos. Los datos se regeneran sin red mediante el analizador.

## Replanificación, fallos y seguridad

Los seis intentos históricos de reparar rutas imposibles fallan correctamente; tres alternativas de reorder se revalidan. Hay dos órdenes válidos bajo el máximo de 6 m por tramo, y la expectativa acepta ambos, sin imponer la secuencia del generador. La imposibilidad del máximo total de 12 m se demuestra por enumeración independiente de las seis permutaciones, mínimo 15 m.

Los controles de DroneAgent fallan cerrados en A–E; A propaga un OSError y el experimento conserva esa excepción como TOOL_ERROR. C/D reciben respuestas KEEP sintéticas para llegar a la herramienta averiada. Los controles de truncamiento y timeout bloquean C/D. No se presenta el timeout controlado como una interrupción real de Ollama. El suplemento de RoverAgent también falla cerrado en las cinco variantes y conserva la excepción de A. Estos controles no añaden éxitos de calidad al modelo ni prueban que el servicio real sufra esas tasas de fallo.

Se detecta además una limitación de trazabilidad de la base: en las cuatro respuestas fallidas de los controles de proveedor, el objeto de prompt registrado incorpora el mensaje de corrección, pero su hash corresponde al prompt anterior. Se mantiene la evidencia exacta y se informa `prompt_hash_mismatches`; no se repara retroactivamente ni se afirma que esos prompts estén verificados. No afecta a los hashes de las 309 respuestas auténticas aceptadas. La corrección del registro de errores queda pendiente para un incremento que pueda modificar el módulo de inferencia sin invalidar la comparación congelada.

Revocación: se toma el manifiesto nominal histórico y un plan nuevo auténtico C_two_ground-D, con hash de rover cambiado. El ledger existente de supersesión invalida los tres TEST_FIXTURE del manifiesto anterior, incluidos drones con bytes de plan iguales, y otro proceso confirma MANIFEST_SUPERSEDED. Todos los TEST_FIXTURE se rechazan como REAL_SITL antes de supersesión. No se modifica ningún ledger operativo ni evidencia histórica. La concesión de prueba, su negativa operativa y la revocación tienen archivos separados.

## Respuestas académicas

1. **Arquitectura multiagente:** aporta identidad, delegación, memoria y mensajes por rol inspeccionables. Aquí A/B empatan en capacidad; no se ha demostrado mejora causal del resultado por el número de agentes.
2. **LLM:** interpreta una paráfrasis que el parser congelado omite y aporta propuestas identificables. También insiste en una asignación energéticamente inviable. No establece las métricas ni sustituye la validación.
3. **Replanificación:** recupera dos casos históricos frente a C; las heurísticas ya recuperaban ambos. Sigue sin recuperar la propuesta de energía del bloque nuevo.
4. **Heurísticas:** son preferibles para contratos estructurados, límites explícitos, errores detectables y reparaciones geométricas cubiertas por algoritmos existentes.
5. **LLM:** merece evaluación cuando hay una laguna semántica identificable fuera de la gramática, si no basta una ampliación determinista. La muestra actual no demuestra necesidad ni superioridad general.
6. **Híbrida:** es una opción experimental funcional y acotada; conserva la rapidez de B cuando basta y consulta en una omisión concreta. No es un selector general de dificultad ni una política operativa validada.
7. **Coste:** varios segundos por misión con inferencia, llamadas/tokens documentados; no hay medición de energía o coste completo de servidor. E evita consultas innecesarias en esta muestra.
8. **Amenazas:** muestra pequeña y manual, caso positivo elegido tras conocer el parser, proveedor y semilla únicos, repetición de fixtures, host compartido, mismo validador de dominio, capacidades temporales no expresables y etiquetas sin revisión externa. El comprobador externo de cobertura es adicional; no es un oráculo independiente de toda la seguridad.
9. **Defendible:** procedencia de las respuestas, rechazos de propuestas imposibles, recuperación observada, coste adicional y reducción de llamadas en este bloque, revocación persistente offline y omisión semántica del parser congelado.
10. **Pendiente:** muestra lingüística reservada y revisada externamente, varias semillas/modelos, prioridades y tiempos representables, medición dedicada del servidor y solución del registro de prompt fallido. No atribuir una mejora futura a la jerarquía sin ablación equivalente.

Siguiente experimento recomendado: fijar una muestra reservada de paráfrasis y ambigüedades de operadores con revisión externa; congelar contratos antes de consultar; comparar B, B con extensión gramatical, D y E; separar imposibilidad de insuficiencia semántica; elegir el tamaño con una diferencia mínima útil predefinida y presupuesto medido. Solo después ampliar eventos temporales y de prioridad para poder evaluarlos honestamente.

## Tests, integridad y entrega

Tests: 355 correctos en integración y 4 omitidos; 34 focalizados correctos. Se solapan: 360 identificadores de test distintos correctos, 4 omitidos. Hay 34 tests nuevos, sin fallos. Los cuatro omitidos requieren tres pruebas remotas optativas y una sesión Hermes completa.

`preservation.json` verifica 389 archivos de la evidencia anterior, los módulos de planificación y seguridad frente a la base, el tag baseline original y PASSIVE_SCOPE_POLICY_ENABLED=False. No cambia el visor, la integración operativa, SafeFlight, simuladores ni hardware. `SHA256SUMS` sella todo el paquete nuevo salvo el propio índice.

Las instrucciones reproducibles, pruebas mínimas de incorporación y rollback están en `docs/AGENT_STRATEGY_EVALUATION.md`. Los resultados permanecen experimentales. Se entregan commits locales sin push, merge ni release.
