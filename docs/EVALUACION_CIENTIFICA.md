# Evaluación científica

**Alcance de este documento.** Reúne los experimentos del proyecto y remite a su evidencia sellada. Ningún dato
original se ha reescrito ni recalculado aquí: las cifras proceden de los informes citados.
- El código de análisis permite regenerar tablas y gráficos ([manual §7](MANUAL_INSTALACION_Y_DEMOS.md)).
- Las conclusiones se limitan a lo que la muestra permite afirmar.

## 1. Preguntas e hipótesis

| Id | Pregunta | Hipótesis de trabajo |
|---|---|---|
| H1 | ¿Puede una arquitectura jerárquica (Supervisor, DroneAgent y RoverAgent) producir planes multivehículo válidos y ejecutables en SITL? | Sí, con validación determinista y autorización humana |
| H2 | ¿Mejora la calidad de la planificación un LLM local (Qwen3-4B) frente a las heurísticas? | No se esperaba una mejora general; sí en casos de ambigüedad lingüística |
| H3 | ¿Aporta la reparación generativa una recuperación ante rechazos? | Sí, respecto a la misma arquitectura sin reparación |
| H4 | ¿Reduce una estrategia híbrida (heurística primero, LLM solo ante una laguna) el coste de inferencia sin perder calidad? | Sí, en la muestra |
| H5 | ¿Reacciona el motor de adaptación de forma segura a incidencias durante la ejecución? | Sí: conserva lo completado, reasigna solo lo pendiente y nunca autoriza |

## 2. Metodología común

**Fijación previa:** escenarios fijos con expectativas fijadas antes de ejecutar:
- benchmark D1: criterios en `comparison/reference.json`;
- evaluación D2: protocolo comprometido en `9c0c35b18`;
- adaptación: casos comprometidos en `4cf34dd1d`.

**Mismas condiciones para todas las estrategias:** las mismas solicitudes, límites, validadores y comprobador
externo de cobertura.

**Inferencia:**
- local, con Ollama y `qwen3-4b-instruct-64k:latest`;
- temperatura 0, semilla 1729, contexto 4096 y salida máxima de 512 tokens;
- 8 s por llamada, sin reintentos.

**Procedencia:** cada respuesta conserva el prompt, el texto, los hashes, los tokens y los tiempos del servicio. Los
controles sintéticos (respuesta malformada, fallo de transporte, herramienta averiada) se etiquetan aparte y **no**
se cuentan como respuestas reales.

**Métricas:**
- planes factibles aceptados y planes inviables rechazados;
- FP y FN;
- recuperación tras un rechazo;
- precisión, recall y exactitud, con intervalo de Wilson al 95 %;
- latencia mediana por caso y tokens;
- en adaptación: coincidencia de la decisión con la expectativa.

## 3. Experimento D1: benchmark de planificación (72 ensayos)

**Evidencia:** `evaluation/generative_planning_20261128/REPORT.md`.

**Diseño:** 6 escenarios (nominal, reorder, unavailable, new_constraint, infeasible, wind) × 4 variantes × 3
repeticiones. Se registraron 228 respuestas auténticas de Qwen.

| Variante | Factibles aceptados | Inviables rechazados | FP / FN | Recuperación | Mediana total |
|---|---:|---:|---:|---:|---:|
| A: supervisor anterior con reparaciones centrales | 9/9 | 9/9 | 0 / 0 | 6/6 | 0,144 s |
| B: jerarquía heurística actual | 9/9 | 9/9 | 0 / 0 | 6/6 | 0,152 s |
| C: jerarquía y LLM sin reparación | 3/9 | 9/9 | 0 / 6 | 0/6 | 7,921 s |
| D: jerarquía y LLM con reparación generativa | 9/9 | 9/9 | 0 / 0 | 6/6 | 10,086 s |

**Resultados:**
- **D frente a C:** D recupera lo que C pierde, pero **no mejora** a A ni a B. La diferencia entre C y D se debe a
  permitir la reparación, y no demuestra un efecto causal del número de agentes ni del uso del modelo.
- **Contrato de respuesta:** 0 incumplimientos en las 228 respuestas (0/96 en C, 0/132 en D). Esto mide el formato,
  no la ausencia de errores semánticos.
- **Coste:**
  - el LLM tarda unas 65 veces más que la heurística (≈ 8–10 s frente a 0,15 s);
  - tokens: C 44 559 de entrada y 3 969 de salida; D 65 757 y 5 454;
  - la mediana emparejada B−A es 29,7 ms, que no aísla el coste de coordinación.
- **Intervalos** (Wilson 95 %, seis escenarios únicos): [0,610; 1] para A, B y D; [0,300; 0,903] para C.

## 4. Experimento D2: cinco estrategias

**Evidencia:** `evaluation/agent_strategy_20261128/REPORT.md` y `docs/AGENT_STRATEGY_EVALUATION.md`.

**Estrategias:**
- **A:** heurística centralizada;
- **B:** especialistas jerárquicos con reparación heurística;
- **C:** jerarquía con inferencia, sin reparación;
- **D:** jerarquía con inferencia y una reparación;
- **E:** híbrida (B primero; D solo si B deja una laguna de cobertura).

**Muestra:** se revisan los 72 ensayos históricos y sus 228 respuestas. Un bloque nuevo añade 117 filas (48
reutilizadas y 69 nuevas) sobre 16 fixtures distintos. En total hay 309 respuestas auténticas distintas.

**Resultados en la primera repetición** (siete casos positivos y dos negativos):

| Estrategia | TP | FN | TN | FP | Recall | Exactitud (IC Wilson 95 %) |
|---|---:|---:|---:|---:|---:|---|
| A | 6 | 1 | 2 | 0 | 0,857 | 0,889 [0,565; 0,980] |
| B | 6 | 1 | 2 | 0 | 0,857 | 0,889 [0,565; 0,980] |
| C | 4 | 3 | 2 | 0 | 0,571 | 0,667 [0,354; 0,879] |
| D | 6 | 1 | 2 | 0 | 0,857 | 0,889 [0,565; 0,980] |
| E | 7 | 0 | 2 | 0 | 1,000 | 1,000 [0,701; 1,000] |

**Lectura correcta:**
- **E completa 7/7,** pero su ventaja sobre A y B se debe a **una sola paráfrasis**, elegida conociendo una laguna
  del analizador. Una regla léxica determinista la resuelve sin modelo en 0,283 s.
- **No se demuestra superioridad general** del LLM ni de la estrategia híbrida.
- **Resultado negativo real (`E_energy_assignment`):**
  - C y D insisten en una distribución energéticamente inviable: drone_02 terminaría por debajo de la reserva;
  - A, B y E concentran los objetivos en drone_01.
- **Coste en el bloque nuevo:**
  - C usa 32 respuestas, D 37 y E 12; E hace un 67,6 % menos de llamadas que D;
  - las latencias por caso son de 0,03–0,33 s en A y B, frente a 2,7–13 s en C y D.
- **Calidad del plan:** no hay mejora de distancia ni de makespan por usar el LLM.
- **Con n = 2 negativos:** cero falsos positivos sigue siendo compatible con una tasa de FP de hasta 0,658.

## 5. Replanificación

**Rutas del rover:**
- Hay nueve alternativas enlazadas con una llamada real: tres casos `reorder` pasan la revalidación independiente y
  seis (`new_constraint`, `infeasible`) se rechazan por causas geométricas reales.
- La imposibilidad del máximo de 12 m se demuestra por enumeración: las seis permutaciones dan un mínimo de 15 m.

**Controles de fallo:**
- herramienta averiada, truncado y timeout: todas las estrategias fallan cerradas;
- la ausencia de proveedor no se puntúa como fallo de calidad del modelo.

**Supersesión persistente:**
- el manifiesto anterior se rechaza (`MANIFEST_SUPERSEDED`) también desde otro proceso;
- las aprobaciones de prueba nunca se aceptan como REAL_SITL.

## 6. Adaptación dinámica a eventos de ejecución

**Evidencia:**
- motor: `evaluation/mission_adaptation_20261128/REPORT.md`;
- integración con observaciones: `evaluation/observation_adaptation_20261128/`;
- observador: `evaluation/task_observer_examples_20261128/`.

**Motor (nueve fixtures × tres estrategias).** La heurística y la híbrida coinciden con la expectativa en todas las
cohortes:

| Cohorte | Coincidencias de la estrategia LLM | Causa |
|---|---|---|
| Inicial | 8/9 | un fixture de reasignación vacío |
| Límite de 8 s | 6/9 | tres timeouts reales del proveedor, con parada segura |
| Límite de 30 s | 9/9 | diez respuestas reales |

Las 27 coincidencias son decisiones de caso, no misiones independientes.

**Integración con el contrato de observación.** El cambio de `drone_01` en el escenario A lo ejecuta de verdad el
adaptador determinista; lo demás es declarado:

| Escenario | Resultado |
|---|---|
| nominal | `CONTINUE_MONITORING` |
| A (drone_02 no disponible) | `NEW_VERSION_PENDING_REVIEW`: `AIR_drone_01` conservada; v2 con drone_01 POI_A3→POI_A4 y rover GP_N1→GP_N2→GP_N3; aprobaciones de v1 rechazadas (`MANIFEST_SUPERSEDED`) |
| B (sin alternativa) | `REJECT_INFEASIBLE`, sin versión ni comandos |

**Observador sobre evidencia SITL real**, por replay:

| Ejecución | Instante | Respuesta |
|---|---|---|
| vuelo `EXE-240672bc97e8` | antes del inicio | `CONTINUE_MONITORING` |
| | en vuelo | `WAIT_FOR_DEPENDENCY` |
| | al terminar drone_01 | `INTERVENTION_REQUIRED` (el motor offline no acepta una finalización REAL_SITL) |
| fallo controlado `EXE-f94c6caa37fc` (silencio GCS, «GCS Failsafe», RTL) | durante el failsafe | `INTERVENTION_REQUIRED` (`ACTIVE_TASK_SAFETY_EVENT`); continuidad de V1 en caso B |

## 7. Ejecución en SITL y simulación

| Experimento | Resultado | Evidencia |
|---|---|---|
| Primera misión de los agentes en ArduPilot SITL (`EXE-240672bc97e8`) | `COMPLETED`; 206 comandos entregados y 0 rechazados; velocidades dentro del límite; `sitl_verify` 22/22 | `evaluation/first_agent_sitl_flight_20261128/` |
| Ejecuciones multivehículo del 27/11, incluido el fallo controlado | válidas y no válidas anotadas; fallo GCS observado y rover no liberado | `evaluation/multivehicle_sitl_runs/` |
| Gazebo Harmonic: dos drones y un rover | RTF 0,246: **NO-GO** | rama `experiment/gazebo-isolated-rtf` (`9de6e3f8a`) |
| Gazebo: cámaras de gimbal / sin cámaras / un dron | RTF 0,045 / 0,237 / 0,413 | `docs/simulation-*.md` |
| SafeFlight Desktop 0.3.0 contra ArduCopter SITL | flujo de sesión, despegue, trayectoria, LAND y pérdida de enlace verificados por el arnés; la misión GUI P1–P4 completó la trayectoria, pero no la misión | `evaluation/safeflight_sitl_*`, `evaluation/safeflight_gui_flight_20261126_P1P4/` |

## 8. Proveedores remotos

**Medición del 25/11:** `docs/providers-aida-status.md`; tres casos de interpretación.

| Proveedor | Respuestas | Precisión de campos | Latencia mediana |
|---|---|---|---|
| Ollama local | 3/3 | 1,000 | 1,28 s |
| EETAC (Qwen3-Coder-30B) | 3/3 | 0,778 | 0,51 s |
| AIDA | — | — | — |

**Limitaciones:**
- AIDA se ha probado solo con dobles: no hay inferencia real.
- Tres casos indican una tendencia, no una evaluación.

## 9. Amenazas a la validez

**Validez interna:**
- los fixtures los eligió el autor;
- el caso positivo de D2 se eligió conociendo el analizador;
- el validador de dominio es el mismo en todas las estrategias;
- el host era compartido: las latencias no son medidas aisladas;
- el registro del prompt de cuatro respuestas fallidas tiene un hash desfasado, informado y no reparado de forma
  retroactiva.

**Validez externa:**
- un solo modelo y una sola semilla;
- vocabulario de misiones acotado;
- escenario agrícola sintético;
- solo SITL.

**Validez de constructo:**
- `PLANNED` no significa misión correcta;
- el cumplimiento del formato JSON no implica corrección semántica;
- la coincidencia con la expectativa depende de etiquetas sin revisión externa.

**Conclusión estadística:**
- muestras pequeñas;
- los intervalos de Wilson son descriptivos y no corrigen la selección manual;
- no se atribuye significación a ninguna diferencia.

## 10. Conclusiones demostradas

1. La arquitectura jerárquica produce planes multivehículo validados de forma determinista. Uno de ellos se
   **ejecutó en ArduPilot SITL con resultado verificado** (H1, demostrada en un caso).
2. Las heurísticas igualan o superan al LLM en todos los casos estructurados de la muestra. El LLM **no supera** a las
   heurísticas en general (H2 no se refuta como «sin mejora general»).
3. La reparación generativa recupera lo que el LLM sin reparación pierde, pero no aporta frente a la reparación
   heurística existente (H3, parcial).
4. La estrategia híbrida reduce las llamadas al modelo en la muestra y resuelve una paráfrasis concreta, que también
   resuelve una regla determinista (H4, en la muestra y sin generalización).
5. El motor de adaptación responde de forma segura en todos los casos evaluados: nunca autoriza, falla cerrado ante
   proveedores caídos y requiere intervención con datos vivos o finalizaciones no verificadas (H5, offline y por
   replay).

**Lo que no se ha demostrado:**
- superioridad del LLM;
- efecto causal del número de agentes;
- robustez lingüística general;
- adaptación con observaciones vivas;
- ejecución con un plan generado por LLM en SITL;
- cualquier comportamiento en hardware.

**Siguiente experimento recomendado** (detalle en `evaluation/agent_strategy_20261128/REPORT.md`):
- una muestra reservada de paráfrasis con revisión externa;
- comparar B, B con extensión gramatical, D y E, con tamaño de muestra predefinido y medición dedicada del servidor.
