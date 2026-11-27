# Evaluación funcional reproducible

Implementation trials, synthetic scenarios, deterministic planning without model calls. Small sample, no safety or population inference. Direct and isolated C share validator, paired consistency is not independent correctness evidence.

| Grupo | Ensayos | Resultado esperado | Mediana s | Mín–máx s | FP | FN |
|---|---:|---:|---:|---|---:|---:|
| A | 15 | 15 | 0.0512 | 0.0412–0.3867 | None | None |
| B | 15 | 15 | 0.0549 | 0.0409–0.6033 | None | None |
| C_direct | 45 | 45 | 0.0005 | 0.0003–0.0021 | 0 | 0 |
| C_isolated | 50 | 50 | 0.0822 | 0.0758–0.1643 | 0 | 0 |
| D | 25 | 25 | 0.2950 | 0.2458–0.4068 | None | None |

A/B invocan el supervisor real; B añade análisis consultivo. C usa el dataset adversarial versionado. D usa el coordinador existente y adaptadores cinemáticos; sus resultados no equivalen a SITL.

La comparación A/B debe hacerse por caso: by_case en results.json separa la misión válida de las peticiones rechazadas o sin información. El orden fijo A antes de B y las cachés no permiten atribuir causalmente diferencias al aislamiento.

RUSAGE_SELF peak RSS is cumulative parent high-water, not per-trial RSS. Worker CPU/RSS only where executor measured it.

Latencias por etapa: stages.csv. Valores ausentes se conservan como null. OpenSandbox real NOT_EXECUTED; local Landlock/seccomp only
