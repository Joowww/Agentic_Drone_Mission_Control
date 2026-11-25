# Misión terrestre generada por Hermes + EETAC (25/11/2026, 17:46 UTC)

Cadena: Hermes (Qwen3-4B local, Ollama :11435) → MCP `tfg-supervisor` (`supervisor_plan_mission`) → proveedor
EETAC (`raonador.upc.edu`, HTTP 200, 0,87 s, `run_id mcp-c8b671cff942`) → supervisor LangGraph (intake, filtro
de peticiones inseguras, descomposición, RoverAgent, validación) → `plans/rover.plan` + manifiesto.

- Petición: «Planifica una misión terrestre con un rover. Visita tres puntos terrestres a 0,1 m/s como máximo,
  con tramos de 1 m como máximo, sin volver al origen.»
- Escenario: `multiagent/fixtures/supervisor/gazebo_rover_demo.scenario.json` (zona de la demo en el mundo
  `runway.sdf`; límites = envolvente del controlador: 0,10 m/s, tramos ≤ 1 m, ruta ≤ 3 m; puntos GP_A, GP_B,
  GP_C declarados dentro del área ya recorrida en sesiones acreditadas).
- Misión: `SUP-20261125T174640Z-37dfa27b50`, `PLANNED_PENDING_APPROVAL`, manifiesto `4f63a870…`.
- `rover.plan` SHA-256 `691e907b0d97f2cb8550e59ec8d3f6e8e96b84169cd50ed441395a282fefa94a` (copia byte a byte).

## Qué hizo la IA y qué no

- Hermes decidió llamar a la herramienta (intento 2 de 2; en el intento 1 respondió sin llamarla y no se generó
  nada). Prueba: `hermes/session-attempt-2.json`, `hermes/hermes-events-*.jsonl`, `hermes/server-side-calls.jsonl`.
- EETAC produjo la intención estructurada `{ground_point_count: 3, return_to_start: false, rovers_requested: 1}`.
  El supervisor la acepta solo donde coincide con la lectura determinista del texto (`request.json`,
  `intent_provenance`); aquí coincide en todo.
- Las coordenadas **no** las escribe ningún modelo: salen de los puntos declarados del escenario. Por eso el mismo
  texto planificado sin modelo produce los mismos bytes; es intencionado (el LLM no puede inventar posiciones).
- Los límites que dice el operador (0,1 m/s, 1 m) se leen de forma determinista y solo pueden **endurecer** los
  declarados; uno mayor pide aclaración (p. ej. 1 m/s → `NEEDS_CLARIFICATION`), y volver al origen se rechaza
  (tramo de 1,8 m > 1 m).

## Transformación para el ejecutor (no es una misión AUTO)

`tools/rover_plan_route.plan_to_route` sobre los mismos bytes, desde el inicio acreditado (0, −3):

| Punto | `.plan` (lat, lon) | Gazebo ENU (m) | Declarado | Diferencia |
|---|---|---|---|---|
| GP_A | −35.36328186, 149.1652374 | (0.000, −2.197) | (0.0, −2.2) | 2,8 mm |
| GP_B | −35.36328186, 149.16524621 | (0.799, −2.197) | (0.8, −2.2) | 3,0 mm |
| GP_C | −35.36327468, 149.16524621 | (0.799, −1.399) | (0.8, −1.4) | 1,6 mm |

Tramos 0,803 / 0,799 / 0,798 m; giros de 90° en GP_A y GP_B; total 2,40 m; 0,10 m/s. `plannedHomePosition`
queda a 3 mm del inicio acreditado (tolerancia 0,15 m); el primer tramo parte del inicio acreditado, no del home.
Los milímetros vienen de dos aproximaciones geodésicas distintas (sitio ↔ ejecutor), muy por debajo de la
tolerancia de llegada (0,15 m).

Ejecución: `executed_as = SEQUENTIAL_GUIDED_GOALS_NOT_AUTO_MISSION`. Cada waypoint se convierte en un objetivo
GUIDED del controlador acreditado; **no** se sube ninguna misión a ArduPilot ni se usa el modo AUTO
(`LOADED_AUTO: NOT_AVAILABLE` en el despacho del supervisor). El resultado debe declararse como plan
transformado.

Sesión protegida preparada: `evaluation/rover_plan_route_start_20261125T174802Z/` (dad45aac), sin ejecutar.
