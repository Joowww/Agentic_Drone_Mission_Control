# Demo para Toni: IA generativa + agentes + SITL (unos 6 minutos)

Rama `integration/llm-agents-visual-sitl`. El visor es de solo lectura. **No necesita** SITL, Docker, red ni el
proveedor LLM: muestra la evidencia sellada.

## Arranque

```bash
PYTHONPATH=. .venv/bin/python -m webapp.server --port 8765
```

Abre `http://127.0.0.1:8765/story.html`. El grupo «Demo para Toni» del selector tiene cuatro entradas.

| Opción | Qué enseñar | Resultado esperado |
|---|---|---|
| **A · Misión heurística: replay del vuelo REAL_SITL** | la banda dice REPLAY y «planificación: HEURISTIC… ningún LLM intervino»; trazabilidad, trayectorias (▶), métricas y verificación | `COMPLETED`, `sitl_verify` 22/22, sellos 23 + 91 |
| **B · Misión generada con LLM y validada offline** | §2: proveedor `ollama`, modelo `qwen3-4b-instruct-64k:latest` y las llamadas de cada agente; §3: cada propuesta del modelo (morado) y qué hizo la parte determinista (verde) | `PLANNED_PENDING_AUTHORIZATION`, 6 respuestas reales; planes con los mismos bytes que A |
| **C · Fallo y replanificación generativa** | §3, filas del RoverAgent: `KEEP` N3→N1→N2 → validador `INFEASIBLE` (7,07 m > 6 m) → el modelo propone `REORDER` N1→N2→N3 → el Supervisor pide revalidación independiente → revisión 1 aceptada; §6: texto de cada respuesta con su hash verificado | `PLANNED_PENDING_AUTHORIZATION`, 8 respuestas reales (Supervisor 1, cada dron 2, rover 3) |
| **D · Comparación científica** | la tabla A/B/C/D y la trazabilidad de las 228 respuestas | A, B y D empatan (9/9, 9/9); C falla 6 factibles; el LLM tarda 7,9–10,1 s frente a 0,15 s |

**Mensaje para cerrar:**
- El LLM interpreta la petición, propone asignaciones y propone una reparación de ruta. Todo se valida de forma determinista antes de producir un plan.
- En estos seis escenarios no mejora a las heurísticas y es unas 65 veces más lento.
- Ningún plan generado con LLM ha volado: la misión A es heurística.

**Controles opcionales** (en «Todas las evidencias registradas»):
- `LLM · provider_failure`: el fallo real del transporte se registra y el flujo se bloquea; no se sustituye por heurísticas;
- `LLM · invalid_reply`: una respuesta sintética malformada, marcada como `SYNTHETIC_MODEL_FIXTURE`.

## Clases visuales

| Clase | Significado |
|---|---|
| `REAL_LLM_INFERENCE` | respuesta real del modelo registrada en `calls.jsonl` |
| `HEURISTIC` | regla o heurística de un agente |
| `DETERMINISTIC_VALIDATION` | validadores y decisiones del Supervisor |
| `REPLAY` | reproducción de evidencia registrada |
| `REAL_SITL` | ejecución sobre ArduPilot SITL |
| `SYNTHETIC_MODEL_FIXTURE` y `MODEL_INFERENCE_ERROR` | controles sintéticos y fallos registrados |

## Reproducir la inferencia (opcional, con Ollama local)

```bash
PYTHONPATH=. .venv/bin/python -m multiagent.supervisor.generative_demo --provider ollama --model qwen3-4b-instruct-64k:latest --endpoint http://127.0.0.1:11434 --out /tmp/demo-llm-nueva
```

La primera llamada puede agotar los 8 s mientras el modelo se carga: el caso queda `BLOCKED` y no se sustituye.
Véase `evaluation/llm_integration_20261128/README.md`.

Capturas reales: `evaluation/llm_visual_demo_20261128/captures/`.
