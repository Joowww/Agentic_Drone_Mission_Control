# Inferencia real sobre la candidata integrada (28/11/2026)

Rama `integration/llm-agents-visual-sitl`. Proveedor: Ollama local `127.0.0.1:11434`, modelo
`qwen3-4b-instruct-64k:latest` (digest `6ac3292877cf…`, el mismo del benchmark sellado), temperatura 0, semilla 1729,
contexto 4096, máximo 512 tokens y timeout de 8 s. No se ha ejecutado ningún vuelo ni se ha emitido ninguna aprobación.

| Carpeta | Qué es | Resultado |
|---|---|---|
| `fresh-run/` | primera ejecución de `generative_demo` con el modelo en frío | `nominal`, `infeasible` y `reorder`: **BLOCKED** por `PROVIDER_ERROR` (`AdapterUnavailable`, 8 s), sin sustituir el modelo por heurísticas. `unavailable` y `new_constraint` recibieron 6 y 7 respuestas reales |
| `warmup.txt` | una petición de calentamiento separada | carga del modelo 36,9 s (no forma parte de ninguna medición) |
| `fresh-run-2/` | segunda ejecución completa | `reorder` (8 respuestas) y `unavailable` (6): `PLANNED_PENDING_AUTHORIZATION`; `infeasible` y `new_constraint`: `INFEASIBLE`; controles `BLOCKED`. `nominal` volvió a agotar el tiempo: el primer caso recarga el modelo con contexto 4096 |
| `fresh-run-2-nominal/` | solo `nominal`, con la misma configuración, el modelo ya cargado | `PLANNED_PENDING_AUTHORIZATION`, 6 respuestas reales |
| `package-llm-nominal/`, `package-llm-reorder/` | `executor_preparation` sobre esas dos misiones, sin aprobaciones | `REVALIDATED_PENDING_TEST_APPROVAL` |

Los planes `.plan` de ambos paquetes son idénticos byte a byte a los de la misión heurística volada en
`EXE-240672bc97e8` (`44210be1…`, `5c605392…` y `89415a0e…`). El modelo llegó por otra vía al mismo resultado.
Las misiones y los manifiestos son distintos.
