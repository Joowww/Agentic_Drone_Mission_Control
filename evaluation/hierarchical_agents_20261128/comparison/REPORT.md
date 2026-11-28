# Architectural comparison

18 unique cases; 246 trials. No new flight or model inference.

| Variant | Family | n | TP/TN/FP/FN | Precision | Recall | Accuracy |
|---|---|---:|---|---:|---:|---:|
| A | planning | 14 | 4/10/0/0 | 1.0 | 1.0 | 1.0 |
| A | integrity_controls | 2 | 0/2/0/0 | None | None | 1.0 |
| B | planning | 14 | 4/10/0/0 | 1.0 | 1.0 | 1.0 |
| B | integrity_controls | 2 | 0/2/0/0 | None | None | 1.0 |
| C | planning | 14 | 1/10/0/3 | 1.0 | 0.25 | 0.7857142857142857 |
| C | integrity_controls | 2 | 0/2/0/0 | None | None | 1.0 |
| D | planning | 14 | 4/10/0/0 | 1.0 | 1.0 | 1.0 |
| D | integrity_controls | 2 | 0/2/0/0 | None | None | 1.0 |
| E | planning | 14 | 4/10/0/0 | 1.0 | 1.0 | 1.0 |
| E | integrity_controls | 2 | 0/2/0/0 | None | None | 1.0 |

- Hand-labelled synthetic sample, no external review or population safety inference
- A/B reuse existing stateless domain proposers and the same validation/repair policy; they are not architectures without domain knowledge
- A isolates procedural traversal versus LangGraph; C/D isolate the configured repair policy, not an inherent advantage of agents
- B already repairs centrally; no assumption that multiagent quality is superior
- Planning and integrity/fault families have different meanings and are never pooled
- Unique stable cases, not repeated trials, determine confusion matrices and descriptive Wilson intervals
- Fixed seed randomized execution order; warm caches, same host; paired deltas are descriptive, not causal coordination-only costs
- Final validation timing is the existing final validation node, not every domain check
- MCP duration includes explicit cleanup grace after client deadline failure
- F not run: no configured verified provider; no model output was invented
- No existing baseline labels, original evidence or physical controls are modified
