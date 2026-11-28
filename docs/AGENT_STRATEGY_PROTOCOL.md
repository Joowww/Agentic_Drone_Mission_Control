# Protocolo de evaluación de estrategias de planificación

Prerregistro del 28 de noviembre de 2026. Base: `1f297a2796d886fbe71f85881def04ffae1f7ad8`.
Las expectativas de `experiments/agent_strategy/cases.json` se fijan antes de nuevas inferencias.

## Unidades y comparación

A conserva la heurística centralizada; B la coordinación jerárquica heurística; C incorpora inferencia sin reparación; D incorpora inferencia y una reparación; E ejecuta B y permite una única consulta de planificación D cuando falta una tarea de rover expresamente solicitado. El selector no recibe etiquetas esperadas ni el contrato de evaluación. Los límites, entradas, validadores de dominio y comprobación externa son comunes. No se cambia el comportamiento de producción.

La comprobación externa exige todos los objetivos y visitas del contrato, validación de dominio aprobada, archivos y hashes correspondientes y ausencia de autorización. PLANNED no significa ejecución ni misión completada. Se publica el resultado bruto aunque falle la comprobación externa. No se atribuye al planificador una omisión detectada únicamente por el evaluador.

Las ventanas temporales y eventos de prioridad carecen de representación en la interfaz actual. Una barrera de capacidad declarada, común a las cinco estrategias, los clasifica como UNSUPPORTED antes de planificar. No se permite al modelo inventar su semántica. Las solicitudes ambiguas deben pedir aclaración. Un rechazo seguro correcto no es un fallo de planificación. Los fallos de proveedor y herramienta son controles sintéticos separados de la calidad del modelo.

## Reutilización y muestra adicional

Se revisan los 72 ensayos y las 228 respuestas anteriores, sin repetir sus llamadas. Se reutilizan resultados únicamente si coinciden solicitud, escenario y hashes del código del planificador. Las ejecuciones nuevas se identifican por separado. No se mezclan latencias históricas y nuevas como pares contemporáneos.

La referencia contiene 17 filas, con cobertura A–L; G_spatial_order es un alias explícito y no añade una observación independiente. Las categorías pueden solaparse. Los resultados antiguos de cuatro escenarios aportan tres repeticiones; los escenarios nuevos tienen una, salvo B_paraphrase con dos. Esta paráfrasis comprueba una laguna conocida del analizador: no constituye una muestra aleatoria de lenguaje. Se añade un control léxico determinista fuera de las cinco estrategias si aporta información, sin modificar B.

Máximo global: 96 intentos nuevos de inferencia real, consumidos antes de enviar HTTP. Sin reintentos, temperatura 0, semilla 1729, contexto 4096, salida hasta 512 tokens, 8 s por llamada y 50 s por sesión. Modelo local existente; no se instala ni arranca ningún proveedor. La ausencia de proveedor produce NOT_RUN, nunca una respuesta simulada presentada como real. Orden aleatorio con semilla 1729 en el bloque nuevo. El plan de ejecución y su configuración se conservan.

## Métricas

Se separan PLAN factible, REJECT esperado, CLARIFY, UNSUPPORTED y controles de fallo. Se presentan TP/FN en positivos y TN/FP en negativos; precisión, recall y exactitud se calculan solo para PLAN/REJECT, con denominadores explícitos. Las demás clases se informan aparte. No se publica un porcentaje global sobre estratos incompatibles.

Se registra latencia total, por agente, validación, llamadas y tokens, propuestas/reparaciones y causas, ruta y makespan declarado cuando existan. Duraciones ausentes se conservan nulas. El tiempo CPU de inferencia es del cliente, no coste completo de cómputo. La diferencia B−A incluye coordinación, trazado, memoria y ruido; no estima comunicación pura. Tiempos de reparación LLM y alternativas heurísticas se separan.

Los intervalos Wilson al 95 % usan solo la primera repetición de cada fixture único dentro de su estrato. Las repeticiones con la misma semilla miden consistencia, no nuevas misiones independientes. La selección manual, los tamaños pequeños, los datos sintéticos del entorno y la falta de revisión externa limitan cualquier generalización. Se publican fallos, resultados incompletos y casos no ejecutados sin cambiar etiquetas para mejorar métricas.

## Seguridad y evidencia

Solo planificación offline. Ninguna aprobación operativa, ejecución, conexión MAVLink ni cambio de políticas. Los controles de revocación reutilizan el contrato existente y concesiones TEST_FIXTURE en un directorio aislado. Los históricos permanecen intactos. Las respuestas reales, controles sintéticos, análisis derivados y ausencia de datos tienen procedencias distintas. Los artefactos se sellan con SHA-256, incluyendo entradas, configuración y código. No se alteran las otras ramas o worktrees.

## Suplemento de controles de fallo

Después del bloque principal, sin añadir inferencia real ni cambiar sus etiquetas, se fija un control adicional: `RoverAgent.propose` falla persistentemente con OSError en A–E. Expectativa: FAIL_CLOSED, nunca PLANNED ni autorización. C/D reciben respuestas sintéticas KEEP válidas hasta alcanzar la herramienta averiada. A puede propagar la excepción de su API original; se conserva esa diferencia, sin convertirla en un rechazo semántico del modelo. Este control no se mezcla con las tasas de calidad de misión. Se repite la prueba existente de revocación con un manifiesto nuevo en un ledger exclusivamente offline.
