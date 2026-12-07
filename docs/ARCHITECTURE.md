# Arquitectura del paquete `mission_control`

Desde la versión 2.0 el código del sistema vive en un único paquete Python, `src/mission_control/`, organizado por
capas. Este documento describe esas capas, el sentido permitido de las dependencias y lo que todavía queda fuera del
paquete.

## Capas

| Rango | Capa | Contenido |
|---|---|---|
| 0 | `paths`, `resources` | raíz del proyecto, `PYTHONPATH` sin instalar y tabla de reubicaciones (`resources/relocations.json`) |
| 1 | `domain` | flota, misión, borradores, sitio, geometría, rutas, planes y registro: modelos sin efectos |
| 2 | `safety` | validadores deterministas: altitud, batería, viento, energía, sitio, análisis de la misión y del plan |
| 2 | `persistence` | almacén de artefactos |
| 3 | `planning` | agentes (Supervisor, DroneAgent, RoverAgent), mensajes, asignación, inferencia (adaptadores de modelo, prompts, proveedores) y servicios de planificación |
| 3 | `tracing` | eventos, trazas, captura de Hermes (`capture/hermes_plugin`), exportación a Opik y LangSmith y su evaluación |
| 3 | `authorization` | aprobación ligada al hash del plan, admisión, retención del plan y autorización del operador |
| 4 | `execution` | coordinador multivehículo, despacho, peticiones, resultados, finalización, contrato del rover, verificador de ejecuciones y backend MAVLink SITL |
| 5 | `observation` | observación de misión y de tareas, observación viva, *replay* y paquetes de evidencia |
| 5 | `supervisor` | grafo del supervisor, intercambio entre agentes, validación, política y adaptación |
| 6 | `adapters` | ficheros JSON, QGroundControl, SafeFlight y Hermes (servidores MCP y consultas) |
| 6 | `scenarios` | escenario agrícola y empaquetado de escenarios |
| 6 | `interactive` | menú, sesiones, edición y replanificación de misiones por waypoints |
| 7 | `interfaces` | línea de órdenes (`mission-control`) y visor web |

**Regla:** un módulo solo importa capas de rango menor o igual. `tests/test_layers.py` la comprueba en cada ejecución
de la batería. Las 20 importaciones que hoy la incumplen están listadas allí como deuda conocida. La mayoría son
dependencias de la planificación y del supervisor hacia el adaptador de QGroundControl. El test falla si aparece
una nueva, y también si una de la lista desaparece y no se quita de ella.

## Una sola orden

```bash
mission-control <subcomando> [argumentos]       # instalado (pip install -e .)
python -m mission_control <subcomando> [...]    # sin instalar, con PYTHONPATH=.:src
```

| Subcomando | Módulo |
|---|---|
| `menu` | `mission_control.interactive.menu` |
| `supervisor` | `mission_control.interfaces.cli.supervisor` (plan, approve, execute, ingest, status, run-sim) |
| `agents-sitl` | `mission_control.interfaces.cli.agents_sitl` |
| `sitl-run` | `mission_control.interfaces.cli.sitl_run` |
| `verify` | `mission_control.execution.sitl_verify` |
| `observe`, `replay` | `mission_control.observation.live`, `mission_control.observation.replay` |
| `safeflight` | `mission_control.adapters.safeflight.exchange` |
| `console` | `mission_control.interfaces.cli.operator_console` |
| `viewer` | `mission_control.interfaces.web.server` |
| `plan-check` | `mission_control.safety.swarm_plan_check` (aptitud offline de varios `.plan` para un enjambre real) |
| `agri` | `mission_control.scenarios.agri.flow` |

El despachador no añade comportamiento: cada subcomando ejecuta el módulo como `python -m` lo haría, con sus propios
argumentos y `--help`.

## Evidencias y rutas antiguas

Las evidencias selladas (`evaluation/`, `results/`, conjuntos de datos y manifiestos) no se reescriben. Cuando
nombran un fichero fuente por su ruta anterior a la 2.0, `mission_control.paths.source_path()` lo resuelve con
`resources/relocations.json`. Los conjuntos de evaluación conservan su hash de datos. La comprobación de las fuentes
contra las que se escribieron se **informa** (`MATCH` o `CHANGED_AFTER_DATASET_WAS_WRITTEN`) y ya no bloquea, porque
los ficheros fuente dejaron de fijarse byte a byte (decisión D7).

Dos identificadores publicados conservan su forma anterior porque forman parte de contratos externos. El primero es
el verificador de `tfg.safeflight-mission/1`, que sigue siendo `multiagent.supervisor.sitl_verify`. El segundo es
el plugin de captura de Hermes, que sigue siendo una carpeta autocontenida con importaciones relativas, porque Hermes
la copia a su propio *home*.

## Lo que sigue fuera del paquete

| Ubicación | Motivo | Próximo paso |
|---|---|---|
| `tools/` del backend ROS 2: ciclo de vida, cerrojos, prevuelo virtual, rover y trazas XRCE | su evidencia sellada liga rutas y bytes de código; los ayudantes se despliegan dentro del contenedor | moverlo junto con la simplificación del ciclo de vida (D7-2), con una comprobación en SITL |
| `tools/hermes_mcp_server.py` y su superficie (`mission_state`, vistas de respuesta) | el perfil de planificación ya usa `adapters/hermes/draft_server` (solo las dos herramientas de planificación); el servidor antiguo sigue porque los ensayos registrados del capturador de Hermes lo nombran | retirarlo cuando se archive ese capturador |
| `multiagent/` (orquestador, benchmark, pilotos, demostraciones) | el supervisor y la evaluación aún lo usan; los resultados publicados dependen del benchmark | ver [CODIGO_A_RETIRAR.md](CODIGO_A_RETIRAR.md) |
| `observability/` (contrato `tfg_obs`, OTel, Opik, PlotJuggler) | integración pedida en la revisión del TFG | decidir qué parte entra en `tracing` |
| `experiments/` | experimentos reproducibles de la memoria | se mantienen |
| `simulation/`, `deploy/` | infraestructura (Gazebo, ROS 2, imágenes) | pasar a `infra/` cuando se mueva el backend ROS 2 |
