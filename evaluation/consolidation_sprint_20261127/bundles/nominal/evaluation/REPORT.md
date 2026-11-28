# Evaluación ampliada

56 casos únicos; 166 ensayos. Clases positivas separadas por categoría.

| Categoría | Casos | VP/VN/FP/FN | Precisión | Recall | Estado esperado | Causa esperada |
|---|---:|---|---:|---:|---:|---:|
| execution_evidence | 11 | 1/10/0/0 | 1.0 | 1.0 | 33/33 | 33/33 |
| mission_contract | 5 | 2/3/0/0 | 1.0 | 1.0 | 15/15 | 15/15 |
| plan_constraints | 17 | 7/10/0/0 | 1.0 | 1.0 | 51/51 | 51/51 |
| read_only_transport | 19 | 1/17/0/0 | 1.0 | 1.0 | 57/57 | 57/57 |
| tool_failures | 4 | 0/0/0/0 | None | None | 10/10 | 10/10 |

- Hand-labelled, no external review
- Repeats are not additional independent cases
- Positive class differs by category; no pooled accuracy
- Execution evidence is synthetic test data, not a real flight
- Duplicate idempotence is not a binary safety label
- Wilson intervals use unique cases, are descriptive and do not justify population inference
- No population or operational safety inference from this purposive sample
