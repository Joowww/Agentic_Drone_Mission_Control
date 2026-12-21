# Agentic Drone Mission Control

Sistema de control de misiones para un enjambre heterogéneo (N ArduCopter y un ArduRover) en un escenario de
agricultura de precisión. Trabajo de Fin de Grado.

**Reparto de responsabilidades:**
- una arquitectura jerárquica de agentes (Supervisor, un DroneAgent por dron y RoverAgent), con apoyo opcional de un modelo
  de lenguaje (Qwen), **propone** los planes;
- validadores deterministas los **validan**;
- un operador identificado los **autoriza**;
- el sistema los **ejecuta** en ArduPilot SITL y deja trazabilidad completa de cada decisión.

El proyecto evoluciona del repositorio anterior `Langchain_Agent_Basics` (`05_langgraph_autonomous_mission_planner.py`).

## Estado

La misión conjunta de los agentes (dos ArduCopter y un ArduRover) está demostrada en ArduPilot SITL, con la
aprobación del operador por línea de órdenes y la reverificación independiente de cada ejecución. El rover también
se puede simular con ROS 2 y Gazebo. No hay ningún vuelo físico hecho con este sistema.

El número de drones no está fijado: el planificador y SITL aceptan N drones (cada uno con su identidad SITL:
instancia i → SYSID i+1, TCP 5760+10·i, drones primero). SafeFlight, la estación de tierra, muestra como máximo seis;
`plan-check` y la exportación a SafeFlight lo comprueban. Las ejecuciones demostradas en SITL son de 2 drones + rover.

## Inicio rápido (solo lectura)

```bash
python3.14 -m venv .venv     # Python 3.14 (p. ej. uv python install 3.14)
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pytest -q
.venv/bin/python -m pip install -e . --no-deps    # orden mission-control
.venv/bin/mission-control viewer --port 8765          # http://127.0.0.1:8765/story.html
```

Planificar una misión de forma determinista, sin vehículos ni modelo:

```bash
.venv/bin/python -m mission_control supervisor plan --scenario multiagent/fixtures/supervisor/sitl_joint_native.scenario.json \
  --out /tmp/tfg-plan --text "Planifica una inspección de la zona con dos drones y un rover. Divide la zona en dos sectores aéreos y el rover visita tres puntos terrestres a 0,5 m/s como máximo, con tramos de 6 m como máximo, sin volver al origen."
```

Un escenario sintético con N drones, con puntos que cambian con la semilla:

```bash
.venv/bin/python -m mission_control swarm --drones 6 --seed 3 --out /tmp/swarm6
```

La misma planificación puede partir de ficheros `.plan` de QGroundControl, uno por vehículo:
`--qgc-plan multiagent/fixtures/supervisor/qgc_input/drone_01.plan …`.

La demo integrada completa (planificación con el modelo, comprobación de los `.plan`, aprobaciones del operador,
SITL, reverificación y visor) es `tools/demo_integrada.sh`.
Con `fly <mission_dir> --opik` la ejecución se envía además a Opik (proyecto `TFG-Execucions-SITL`) como una
traza con puntuaciones: verificación, comprobaciones superadas, margen mínimo de llegada y de velocidad y latencia
del modelo. Sin `--opik` no sale nada del ordenador; `python -m mission_control.tracing.export.opik_run dry-run
<mission> <EXE-…>` muestra lo que se enviaría.

## SafeFlight Planner en tu ordenador

```bash
docker compose up -d      # y abrir http://127.0.0.1:8765
```

Las misiones y sus `.plan` quedan en `planner_missions/`. La guía, también sin Docker: [deploy/web/README.md](deploy/web/README.md).

## Órdenes

`mission-control --help` lista las órdenes: `supervisor`, `agents-sitl`, `sitl-run`, `verify`, `observe`, `replay`,
`safeflight`, `console`, `viewer`, `plan-check`, `swarm` y `dronelab`.

## Estructura

| Ruta | Contenido |
|---|---|
| `src/mission_control/` | el sistema, por capas: dominio, seguridad, planificación (agentes e inferencia), trazas, autorización, ejecución, observación, supervisor, adaptadores (QGroundControl, SafeFlight, Hermes), escenarios e interfaces |
| `gazebo/ros2_gazebo/` | paquete Python `ros2_gazebo`: backend ROS 2 y Gazebo (ciclo de vida del simulador, cerrojos, prevuelo virtual en `preflight_graph/`, rover y trazas XRCE). En `sim/` están el mundo, los lanzadores, los scripts y los resultados de Gazebo. Ver `gazebo/README.md` |
| `tools/` | scripts SITL nativos multivehículo (`multivehicle_sitl/`, `safeflight_sitl/`) y la demo integrada |
| `deploy/` | imágenes y composición de contenedores |
| `multiagent/fixtures/` | escenarios, flotas y emplazamientos de prueba de los agentes (solo datos) |
| `missions/` | ejemplos de misión, flotas y plantillas de emplazamiento (DroneLab) |
| `evaluation/multivehicle_sitl_runs/` | ejecuciones SITL selladas que muestra el visor; no se modifican |
| `tests/` | pruebas automáticas (`pytest`) |

## Reglas que el repositorio mantiene

- Un modelo de lenguaje nunca aprueba ni ejecuta: el servidor MCP solo ofrece planificación y consulta.
- Una validación no es una autorización, y una evidencia histórica no es una autorización actual.
- La ejecución falla cerrada: sin la aprobación del operador para esa ejecución no se inicia ningún vehículo, y la
  telemetría incompleta o caducada no habilita nada.
- Los failsafes de ArduPilot no se modifican.
- Las ejecuciones selladas no se reescriben.
