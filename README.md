# Agentic Drone Mission Control

Sistema de control de misiones para una flota heterogénea (dos ArduCopter y un ArduRover) en un escenario de
agricultura de precisión. Trabajo de Fin de Grado.

**Reparto de responsabilidades:**
- una arquitectura jerárquica de agentes (Supervisor, DroneAgent ×2 y RoverAgent), con apoyo opcional de un modelo
  de lenguaje (Qwen), **propone** los planes;
- validadores deterministas los **validan**;
- un operador identificado los **autoriza**;
- el sistema los **ejecuta** en ArduPilot SITL y deja trazabilidad completa de cada decisión.

El proyecto evoluciona del repositorio anterior `Langchain_Agent_Basics` (`05_langgraph_autonomous_mission_planner.py`).

## Estado en una línea

**Funciona offline y está demostrado en ArduPilot SITL** con la ejecución `EXE-240672bc97e8`: misión de los agentes
`COMPLETED` y reverificada 22/22.

**Las ejecuciones SITL nuevas están bloqueadas por diseño en el equipo actual:** la autorización operativa firmada
(Ed25519) existe, pero no puede habilitarse mientras no se separen las credenciales del operador de las de los
agentes. No hay ningún procedimiento para hardware físico.

## Documentación

| Documento | Contenido |
|---|---|
| [Guía general del proyecto](docs/GUIA_COMPLETA_TFG.md) | objetivo, problema, arquitectura, tecnologías, agentes, LLM, validación, autorización, SITL, observación, visor y limitaciones |
| [Inventario técnico](docs/INVENTARIO_TECNICO.md) | áreas, componentes principales, scripts, contratos, pruebas y tabla completa de los 475 módulos |
| [Manual de instalación y demostraciones](docs/MANUAL_INSTALACION_Y_DEMOS.md) | entorno, tests, modo offline, inferencia opcional, visor, replay, evaluación, SITL y diagnóstico |
| [Evaluación científica](docs/EVALUACION_CIENTIFICA.md) | hipótesis, metodología, benchmarks D1 y D2, adaptación, SITL, amenazas a la validez y conclusiones demostradas |
| [Estado final y pendientes](docs/ESTADO_FINAL_Y_PENDIENTES.md) | matriz de funcionalidades, clasificación y prioridades para cerrar el TFG |
| [Integración con SafeFlight](docs/INTEGRACION_SAFEFLIGHT.md) | identificadores, datos exportados, interfaces implementadas y propuestas |
| [Referencia para el consumidor SafeFlight](docs/REFERENCIA_SAFEFLIGHT_OBSERVACION.md) | contrato, fixtures, ids, tiempos, estados, AGL, validación y relación entre `observation.json` y `current.json` |
| [SafeFlight en Windows/WSL](docs/PROCEDIMIENTO_SAFEFLIGHT_WINDOWS.md) | ubicación, permisos, escritura atómica, frecuencia, validación, desconexión y diagnóstico de los ficheros compartidos |
| [Propuesta: observación pasiva de SITL vivos](docs/PROPUESTA_OBSERVACION_DOS_SITL.md) | propuesta revisable, **no aplicada**: puertos, tasas `MAV2_*`, pasividad y qué requiere autorización operativa |
| [Consolidación del repositorio](docs/CONSOLIDACION_REPOSITORIO.md) | ramas revisadas, criterios, comprobaciones, commits y vuelta atrás |
| [Índice histórico](docs/INDEX.md) | mapa de la documentación y las evidencias anteriores (registros de su fecha) |
| Contratos | [`docs/contracts/`](docs/contracts/) |

## Inicio rápido (solo lectura)

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt -c constraints-verified.txt
.venv/bin/python -m pytest -q
.venv/bin/python -m webapp.server --port 8765      # http://127.0.0.1:8765/story.html
```

Planificar una misión de forma determinista, sin vehículos ni modelo:

```bash
.venv/bin/python -m mission_control supervisor plan --scenario multiagent/fixtures/supervisor/sitl_joint_native.scenario.json \
  --out /tmp/tfg-plan --text "Planifica una inspección de la zona con dos drones y un rover. Divide la zona en dos sectores aéreos y el rover visita tres puntos terrestres a 0,5 m/s como máximo, con tramos de 6 m como máximo, sin volver al origen."
```

La misma planificación puede partir de ficheros `.plan` de QGroundControl, uno por vehículo:
`--qgc-plan multiagent/fixtures/supervisor/qgc_input/drone_01.plan …` (ver el
[contrato](docs/contracts/supervisor-qgc-input-v1.md)).

El resto de los procedimientos, con sus resultados esperados, está en el
[manual](docs/MANUAL_INSTALACION_Y_DEMOS.md).

## Estructura

| Ruta | Contenido |
|---|---|
| `multiagent/supervisor/` | Supervisor y agentes, inferencia, validación, autorización, retención, coordinador multivehículo, SITL, observación, adaptación y SafeFlight |
| `operator_console/` | revisión y firma de autorizaciones de operador (fuera del paquete de los agentes) |
| `inputs/` | exportación e importación de QGroundControl `.plan` |
| `webapp/` | visor de solo lectura |
| `tools/` | escenario agrícola, servidor MCP de Hermes, ciclo de vida del simulador, scripts SITL e inventario |
| `observability/` | captura de Hermes, contrato de eventos, OpenTelemetry, Opik y PlotJuggler |
| `experiments/` | evaluaciones reproducibles |
| `evaluation/` | evidencias selladas (`SHA256SUMS`); no se modifican |
| `models/`, `planning/`, `graph/`, `sessions/`… | línea inicial de planificación de una misión y menú `main.py` |

## Reglas que el repositorio mantiene

- Un LLM nunca aprueba ni ejecuta: el servidor MCP solo ofrece planificación y consulta.
- Una validación no es una autorización, y una evidencia histórica no es una autorización actual.
- La ejecución falla cerrada:
  - sin autorización firmada verificada no se inicia ningún vehículo;
  - un plan retenido no se inicia;
  - la telemetría incompleta o caducada no habilita nada.
- `PASSIVE_SCOPE_POLICY_ENABLED = False`; los failsafes de ArduPilot no se modifican.
- Las evidencias de `evaluation/` no se reescriben. La ejecución de referencia está protegida por la etiqueta
  `baseline/agents-sitl-first-flight-2026-11-28`.
