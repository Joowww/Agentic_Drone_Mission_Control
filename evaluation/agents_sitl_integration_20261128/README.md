# Demo integrada agentes → ejecutor multivehículo (28/11/2026)

Generada con `python -m multiagent.supervisor.agents_sitl` en el commit `788cf64e2a06237ca6e32e0f869075d87fbe6bf2` (rama
`integration/agents-multivehicle-sitl`). Cada carpeta contiene un `integrated-result.json` con sus etapas y el
`sha256` de cada archivo; `SHA256SUMS` sella toda la carpeta. Ninguna ejecución arrancó SITL, MAVLink ni hardware.

| Carpeta | Modo y escenario | Estado |
|---|---|---|
| `OFFLINE_VALIDATION-nominal` | solo validación | `VALIDATED_NOT_AUTHORIZED` |
| `SIMULATED_ADAPTERS-nominal` | adaptador determinista, no SITL | `COMPLETED_SIMULATED_ADAPTERS` |
| `SIMULATED_ADAPTERS-route-fault` | revisión del RoverAgent y supersession | `COMPLETED_SIMULATED_ADAPTERS` (solo la misión nueva; la antigua, `MANIFEST_SUPERSEDED`) |
| `SIMULATED_ADAPTERS-execution-fault` | fallo de `drone_02` y replanificación | `REPLANNED_PENDING_NEW_AUTHORIZATION` |
| `REPLAY-nominal` | evidencia REAL_SITL registrada `EXE-d068372b60b9` | `REPLAYED_RECORDED_REAL_SITL` (no es una ejecución nueva) |
| `REAL_SITL-nominal` | solo preparación operativa | `NOT_ADMITTED_NO_LIVE_OBSERVATIONS` |

La planificación de los agentes es determinista y heurística; ninguna decisión procede de un LLM.
