# Estado de las pruebas de la rama unificada y bloqueos del merge (26/11/2026)

Rama `integration/tfg-2026-11-25` (worktree limpio `/home/joelm/TFG/Agentic_Drone_Mission_Control_unified`,
sin archivos ignorados). Conjunto ejecutado: `tests/test_supervisor_*`, `test_webapp_viewer`, `test_multiagent_*`,
`test_qgroundcontrol_*`, `test_rover_*` (≈ 4400 pruebas).

## Resultado

| | Antes (25/11) | Ahora |
|---|---|---|
| Pasan | 3544 | 3566 (+22 por los stubs corregidos) |
| Omitidas con motivo explícito | 12 | 808 (796 por artefactos locales ausentes) |
| Fallan / error | 212 + 634 = 846 | 28 |

Supervisor, multiagente, QGC, visor web y controlador nuevo del rover: **todo pasa**.

## Clasificación de los 846 fallos iniciales

Método: los 846 ID se repitieron en el checkout principal (que tiene los artefactos ignorados) y, los que seguían
fallando, en dos checkouts limpios: antes (`583637915`) y después (`c4e2622de`) del commit del controlador
(`99a9ece10`, 25/11, que consolidó el trabajo del 19–25/11 hasta entonces sin commit).

| Grupo | Nº | Causa comprobada | Tratamiento |
|---|---|---|---|
| Necesitan artefactos locales ignorados | 796 | Leen `simulation/ros2_gazebo/results/…` (218 MB), `evaluation/operations/…` (7,5 GB) y `missions/generated/…` de las sesiones de oct–nov. Pasan en el checkout principal. | `tests/local_artifact_tests.txt` + `tests/conftest.py`: se omiten con el motivo cuando faltan; se ejecutan donde existen. No se versionan (tamaño y naturaleza de evidencia local). |
| Stubs de compilación desfasados | 22 | `observation_receiver.cpp` usa desde `99a9ece10` `parameter_domain`, `ParameterRpc::finished` y `Node::get_service_names_and_types`; el stub de prueba no los tenía. | Corregido (`tests/fixtures/rover_receiver_protocol_native.py`); 59/59 pasan. |
| Ya fallaban antes de `99a9ece10` | 8 | `clock_path_preparation` (2), `disposition_version_review` (1), `present_recovery` (4), `xrce_pin_revision` (1): revisiones históricas que fijan fuentes o el orden de comandos `docker` de octubre. | Sin cambio. Antiguos. |
| Empezaron a fallar con `99a9ece10` | 7 | `coordinated_cleanup`: el cierre diagnóstico de `sim_processes.py` exige ahora descriptor **y** fence de arranque juntos; con el fence la prueba falla más adelante, en el protocolo del monitor. | **Sin resolver**: no se ha demostrado si la prueba está obsoleta o es una regresión. Ruta del lanzamiento multi-vehículo antiguo; la demo aislada del rover no la usa (cierra con `docker stop` desde `rover_demo_target`). |
| Pruebas nuevas que dependen de estado de ejecución pasado | 13 | `partial_deployment_close` (10), `passive_stop_sources` (2), `stop_context_recovery` (1), añadidas en `99a9ece10`: leen sesiones pasivas y el arranque del contenedor de días anteriores; fallan también en el checkout principal. | **Sin resolver**: necesitan fixtures congelados en lugar del estado vivo. |

(796 = 792 que pasan en el checkout principal + 4 que allí se omiten por diseño y aquí fallaban en el fixture.)

## Bloqueos reales antes del merge a `main`

1. **7 pruebas de `coordinated_cleanup`**: decidir si el cambio de contrato de `sim_processes.shutdown` (descriptor +
   arranque) es intencionado y actualizar la prueba, o corregir el código. Afecta al cierre diagnóstico del
   lanzamiento multi-vehículo (necesario para la futura simulación conjunta 2 drones + rover).
2. **13 pruebas ligadas a estado vivo**: convertirlas en fixtures versionados pequeños o marcarlas como evidencia
   histórica no reproducible.
3. **8 pruebas antiguas**: revisar si siguen teniendo valor; hoy fallan en cualquier checkout.
4. **Instalación limpia de dependencias no probada**: `requirements*.txt` + `constraints-verified.txt` cubren lo que
   importa el código (comprobación estática; `numpy`/`cv2` solo en un benchmark opcional), pero no se ha creado un
   entorno virtual nuevo descargando de PyPI. Hace falta tu permiso para esa descarga.
5. **Binarios de la demo**: los ELF nativos del rover están excluidos de Git; un clon limpio debe reconstruirlos
   (`simulation/ros2_gazebo/demo_20261124/image`) para repetir sesiones protegidas. Las pruebas no los necesitan.

## Cómo reproducirlo

```bash
cd /home/joelm/TFG/Agentic_Drone_Mission_Control_unified && /home/joelm/TFG/Agentic_Drone_Mission_Control/.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_supervisor_*.py tests/test_webapp_viewer.py tests/test_multiagent_*.py tests/test_qgroundcontrol_*.py tests/test_rover_*.py
```
≈ 11 min. En el checkout principal las 796 pruebas de artefactos locales se ejecutan de verdad.
