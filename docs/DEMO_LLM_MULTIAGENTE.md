# Demo para Toni: IA generativa + agentes + SITL (unos 7 minutos)

Rama `integration/llm-agents-visual-sitl`. El visor es de solo lectura. **No necesita** SITL, Docker, red ni el
proveedor LLM: muestra la evidencia sellada.

## Arranque

```bash
PYTHONPATH=. .venv/bin/python -m mission_control viewer --port 8765
```

Abre `http://127.0.0.1:8765/story.html`. El grupo «Demo para Toni» del selector tiene cinco entradas: A, B, C, D1 y D2.

| Opción | Qué enseñar | Resultado esperado |
|---|---|---|
| **A · Misión heurística: replay del vuelo REAL_SITL** | la banda dice REPLAY y «planificación: HEURISTIC… ningún LLM intervino»; trazabilidad, trayectorias (▶), métricas y verificación | `COMPLETED`, `sitl_verify` 22/22, sellos 23 + 91 |
| **B · Misión generada con LLM y validada offline** | §2: proveedor `ollama`, modelo `qwen3-4b-instruct-64k:latest` y las llamadas de cada agente; §3: cada propuesta del modelo (morado) y qué hizo la parte determinista (verde) | `PLANNED_PENDING_AUTHORIZATION`, 6 respuestas reales; planes con los mismos bytes que A |
| **C · Fallo y replanificación generativa** | §3, filas del RoverAgent: `KEEP` N3→N1→N2 → validador `INFEASIBLE` (7,07 m > 6 m) → el modelo propone `REORDER` N1→N2→N3 → el Supervisor pide revalidación independiente → revisión 1 aceptada; §6: texto de cada respuesta con su hash verificado | `PLANNED_PENDING_AUTHORIZATION`, 8 respuestas reales (Supervisor 1, cada dron 2, rover 3) |
| **D1 · Benchmark anterior** | tabla A/B/C/D (6 escenarios, 72 ensayos) y trazabilidad de las 228 respuestas | A, B y D empatan (9/9, 9/9); C falla 6 factibles; el LLM tarda 7,9–10,1 s frente a 0,15 s |
| **D2 · Evaluación ampliada** (enlace arriba de D1/D2) | cinco estrategias; 81 respuestas nuevas + 144 reutilizadas, 309 distintas en total; matriz por caso; «Donde el LLM falla»; latencias por caso; gráficas originales | factibles: A 6/7, B 6/7, C 4/7, D 6/7, E 7/7; los 2 negativos rechazados por todas |

**Mensaje para cerrar** (sin exagerar):
- El LLM interpreta la petición, propone asignaciones y propone reparaciones de ruta. Todo pasa por validadores deterministas antes de producir un plan, y el LLM nunca autoriza ni ejecuta.
- **D1:** en seis escenarios, el LLM con reparación iguala a las heurísticas y es unas 65 veces más lento.
- **D2:** la híbrida obtiene 7/7, pero solo por una paráfrasis que una regla léxica resuelve sin modelo en 0,28 s. No demuestra superioridad general.
- **Donde el LLM falla y la heurística acierta:** en la asignación por energía (C y D insisten en una distribución inviable) y, sin reparación, en ruta y disponibilidad.
- Muestras pequeñas y elegidas a mano: los intervalos de confianza son anchos.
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

## Conclusiones defendibles para la memoria

1. **Arquitectura:** delegación por rol, mensajes trazables y validación independiente funcionan de extremo a extremo, incluido un vuelo REAL_SITL (heurístico).
2. **LLM:** aporta interpretación de lenguaje fuera de la gramática del parser (una paráfrasis) y propuestas de reparación identificables. No mejora la calidad frente a las heurísticas en los escenarios evaluados, y añade varios segundos por misión.
3. **Híbrida:** consultar el modelo solo cuando la heurística deja una tarea pedida sin cubrir ahorra llamadas (12 frente a 37 en D2). Su 7/7 descansa en un único caso resoluble con una regla.
4. **Seguridad:** las propuestas del modelo nunca saltan los validadores, las aprobaciones ni la admisión. Las aprobaciones de un plan anterior no sirven para uno nuevo aunque los bytes coincidan.
5. **Validez:** 6 + 9 escenarios elegidos a mano, un modelo y una semilla, sin revisión externa de las etiquetas. No hay generalización poblacional ni causal.

**Trabajo pendiente:**
- una muestra de paráfrasis reservada y revisada externamente, con varias semillas y modelos;
- eventos temporales y prioridades representables;
- coste medido del servidor;
- corregir el registro de prompts fallidos: en 4 controles de proveedor, el hash guardado corresponde al prompt anterior. No se ha corregido de forma retroactiva y no afecta a las respuestas aceptadas.

Capturas de la vista científica: `evaluation/strategy_visual_demo_20261128/captures/`.

## Ampliación: observación y replanificación durante la ejecución (2 minutos)

En el grupo «Observación y adaptación» del selector:
- **`[REPLAY] Replay de un fallo de ejecución con replanificación`:** cada fila muestra su papel (evento observado, agente que lo recibe, propuesta, validación, aceptación, versión del plan, autorización y resultado), con su causa enlazada y el historial de versiones v1→v2. Es el adaptador determinista, no SITL.
- **`[REPLAY] Replay del vuelo REAL_SITL`:** los modos MAVLink leídos del `tlog` y la tabla de correlación temporal, que muestra la divergencia de relojes de WSL2 y por qué solo se usan relojes de pared.
- **`[SYNTHETIC] Disponibilidad sintética`:** el Supervisor real responde a una pérdida declarada y la línea se detiene en el punto donde se conectará la replanificación dinámica.

Contrato: `docs/contracts/mission-observation-v1.md`.

## Ampliación: adaptación dinámica con el motor real (2 minutos)

En el mismo grupo están las entradas que pasan por el motor `MissionAdaptation` real, a través de
`tfg.observation-bridge/1`. En las tres, `drone_01` ha ejecutado de verdad su tarea con el adaptador determinista,
que **no es SITL**. Lo demás es declarado (`SYNTHETIC`), y la banda lo dice así.

| Entrada | Qué enseñar | Resultado |
|---|---|---|
| **Comparación: nominal frente a adaptadas** | la tabla nominal/A/B: resultado, plan v2, sustitución de v1, autorización y comandos | `CONTINUE_MONITORING` / `NEW_VERSION_PENDING_REVIEW` / `REJECT_INFEASIBLE`, 0 comandos |
| **A · drone_02 no disponible** | el panel de 11 puntos: `AIR_drone_01` se conserva; solo se reasignan las tareas pendientes; el RoverAgent espera su dependencia; v2 da a drone_01 POI_A3→POI_A4 y al rover GP_N1→GP_N2→GP_N3; v1 queda sustituida y sus aprobaciones se rechazan (`MANIFEST_SUPERSEDED`) | v2 pendiente de revisión y de una autorización nueva |
| **B · sin alternativa viable** | el DroneAgent responde `INFEASIBLE` (por debajo de la reserva de batería) | rechazo, sin versión nueva ni comandos; requiere intervención |

Para regenerarlo, con una carpeta nueva:

```bash
PYTHONPATH=. .venv/bin/python -m multiagent.supervisor.adaptation_scenarios --out /tmp/adapt
```

Interfaz: `docs/contracts/observation-adaptation-interface-v1.md`.
