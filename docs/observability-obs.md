# observability/obs: contrato común `tfg.obs.event/1` (experimental, offline)

Paquete **nuevo**. No modifica ningún módulo existente, no añade dependencias (usa pydantic, ya presente) y no envía nada.

## Qué es

Un evento es un hecho sobre un intento de misión. El mismo registro alimenta:

- OpenTelemetry: `otel.py`, exportación OTLP/JSON a fichero;
- Opik: `opik_projection.py`, en dry-run, construido con `observability/opik_export.py` (su gate, sus UUIDv7 y sus lotes);
- las series de PlotJuggler: `telemetry.py`, `plotjuggler.py` y `pj_validate.py`;
- las métricas de trayectoria: `uav_metrics.py`.

## Contrato

- **Identidades separadas:** misión, intento, agente, vehículo, hash del plan, y owner y START de J4 como campos distintos.
- **J4 se referencia, nunca se genera:** `J4Ref` con `source` y `source_sha256`.
- **Categorías:** PLANNING, DECISION, EXECUTION, TELEMETRY_OBSERVED, RESULT_INFERRED, RESULT_ACCREDITED, ERROR e INCONCLUSIVE.
- **Relojes:** cada instante declara su dominio (HOST_UTC, HOST_MONOTONIC, ROS_HEADER_STAMP o SIM_TIME) y nunca se convierten entre sí.
- **Procedencia:** SYNTHETIC_FIXTURE, OFFLINE_REAL_CODE, REAL_RUN_RECORDED, SITL_RECORDED o SITL_LIVE. Un resultado acreditado nunca es sintético y exige evidencia verificada a partir de sus bytes.
- **Colector** (`ledger.py`): acepta los eventos y marca DUPLICATE, CONFLICT, LATE, LATE_UNORDERED, REJECTED_IDENTITY, ORPHAN y UNKNOWN_ATTEMPT.

## Puntos reales del TFG conectados (offline)

| Punto | Adaptador |
|---|---|
| Hermes | `hermes_adapter.py`: captura `tfg.hermes.capture/3`. `llm_call` es un intervalo medido; `tool_call` es un evento puntual con la duración que reporta Hermes |
| LangGraph | `langgraph_adapter.traced_invoke`: `stream(stream_mode="updates")`, un DECISION por nodo ejecutado, sin tocar el grafo |
| Supervisor y agentes | `tracer_adapter.py`: registros de `multiagent/tracing.py` (`tfg.multiagent.trace/1`), sin cambios |
| Varias pasadas de una misión | `lineage.py`: une intentos solo por `mission_id` y `plan_sha256` con evidencia verificada |
| Respuestas | `explain.py`: quién decidió, con qué entrada, qué validó, por qué se rechazó, duraciones, resultado y evidencia |

## Pruebas

`tests/test_obs_*.py` (56 pruebas). Las de PlotJuggler se saltan, con su motivo, si el dataset sellado (un repositorio aparte) no está disponible.

## Límites

- El envío a Opik **no** está aquí: sigue siendo `opik_export.send`, que requiere autorización.
- La carga en PlotJuggler está **sin verificar** con el programa real.
- El paquete se genera desde `External_Integrations_Work/tfg_obs` con `tools/build_tfg_obs_package.py`, que solo reescribe imports.
