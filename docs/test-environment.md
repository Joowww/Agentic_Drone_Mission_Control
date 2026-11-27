# Estado de las pruebas de la rama unificada y bloqueos del merge (26/11/2026, segunda revisión)

Rama `integration/tfg-2026-11-25`, worktree limpio `/home/joelm/TFG/Agentic_Drone_Mission_Control_unified`
(sin los artefactos ignorados por Git). Conjunto: `tests/test_supervisor_*`, `test_webapp_viewer`,
`test_multiagent_*`, `test_qgroundcontrol_*`, `test_rover_*`.

## Resultado

| | 25/11 | 26/11 (1ª revisión) | 26/11 (ahora) |
|---|---|---|---|
| Pasan | 3544 | 3566 | 3607 (+1 tras corregir la prueba del watchdog) |
| Omitidas con motivo | 12 | 808 | 796 (783 artefactos locales ignorados; 13 por entorno: Hermes real, credenciales remotas, identidad del rover, snapshot revisado) |
| Fallan / error | 846 | 28 | 1 (revisión de fuentes; ver bloqueos) |

## Qué se corrigió (sin rebajar garantías)

| Grupo | Nº | Causa comprobada | Corrección |
|---|---|---|---|
| `coordinated_cleanup` | 7 | **Cambio de contrato de cierre**, no regresión: el cierre diagnóstico exige ahora descriptor **y** fence de arranque juntos; con solo el descriptor caía antes en la selección genérica de procesos del proyecto (hueco de seguridad cerrado el 25/11, también rechazado por `simulation_lifecycle`). La prueba ejercía ese camino degradado. | El fixture da a todos los procesos de la sesión el descriptor heredado, como en producción (`start_sim_backend.sh` lanza los ayudantes con `docker exec -e TFG_DIAGNOSTIC_AGENT=…`), y el fence. Las 7 aserciones originales intactas: éxito, servidor/agente tardío, proceso persistente, señal denegada, salida temprana del agente, observación perdida, padre perdido, presupuesto de 20 s, observadores nunca señalizados. 3 repeticiones sin intermitencias. +2 pruebas nuevas: sin fence no se señaliza nada; procesos de otra sesión se informan y no se tocan. |
| Lectura de sesiones antiguas | 12 de 13 | El fixture común reconstruía registros desde `missions/generated` (ignorado, cambia al cerrar la sesión); la comprobación de arranque dependía del boot del host; el payload de START cambió de diseño (despliegue privado). | Los registros previos al cierre se leen de la evidencia **versionada** (`evaluation/rover_prelaunch_close_2026_11_21/scope.json`, `evaluation/rover_private_deployment_2026_11_22/close-scope.json`), sin crear datos nuevos; la prueba de importación se evalúa contra el checkout que produjo el log; identidad de sesión aislada en memoria para el boot; prueba del payload actualizada al contrato de despliegue privado conservando la garantía (bytes capturados). +20 pruebas de `prelaunch_close` ahora reproducibles. |
| Stubs C++ | 22 | Ya corregido el 26/11 (1ª revisión). | — |
| Anteriores | 7 de 8 | `present_recovery` (4): nueva relectura final del contenedor con `docker inspect` y motor Docker por socket; `clock_path_preparation` (2) y `xrce_pin_revision` (1): el conjunto de fuentes que debe cubrir una revisión incluye desde el 25/11 `parameter_contract.hpp`; las revisiones antiguas se rechazan antes, como incompletas. | Pruebas adaptadas manteniendo los rechazos y los casos de cambio. Pasan en el checkout principal; en uno limpio leen evidencia ignorada de `evaluation/operations` y `results` y se omiten con motivo. |

| Sincronización | 1 | `test_rover_pipe_watchdog::test_worker_alive_with_a_silent_host_trips_its_watchdog` falló una vez con la batería completa (6/6 aislada): bajo carga, el monitor del worker y el bucle principal publican ambos velocidad cero. Inocuo (dos órdenes de parada; `publish_lock` impide que un cero quede detrás de un valor no nulo). | La prueba exige el orden (0,2 y después solo ceros, al menos uno) y el HOLD, no un único cero. |

Commits (rama `integration/rover-isolated-demo`, fusionados en la unificada): `d77b6aac9`, `e2d282c3e`,
`17c7b3ae1`, `48e0660d3`, `340161070`, `825e15a6a`, `3fe32ae74`, `c1d0fe7ee`, `fb3255448`.

## Bloqueos reales del merge

| Prueba | Causa | ¿Afecta al comportamiento actual? | ¿Bloquea? | Propuesta |
|---|---|---|---|---|
| `test_rover_passive_stop_sources.py::test_stop_proposal_preserves_all_reviewed_fixed_reader_bytes` | `simulation/ros2_gazebo/scripts/start_sim_backend.sh` cambió el 25/11 (soporte `rover_only`, exclusión pasivo/diagnóstico, ejecución pasiva) respecto a los bytes revisados el 19/11; esos bytes nunca se versionaron. | No en la demo aislada del rover (no usa este script). Sí en el lanzamiento multi-vehículo. | **Sí**: un archivo revisado cambió sin nueva revisión. | Revisión humana del diff y nuevo registro de revisión; no actualizar el hash sin ella. |
| `test_rover_disposition_version_review.py::test_offline_candidate_changes_only_the_exact_reader_version` (solo en el checkout principal) | `tools/rover_xrce_trace/present_recovery.py` cambió el 25/11 fuera del conjunto de cambios que permite la revisión de versión. | Herramienta de recuperación antigua; no la usa la demo. | **Sí**, por el mismo motivo. | Igual: revisión y nuevo registro. |
| Instalación limpia | **Ejecutada 26/11** con permiso: clon local + venv nuevo + PyPI (`requirements-dev.txt` con `constraints-verified.txt`, 65 paquetes). Resultado: 3607 pasan, 796 omitidas con motivo, 2 fallan: la revisión de `start_sim_backend.sh` (arriba) y una prueba que necesita la rama local `main` (un clon con `--branch` no la crea; el script ya la crea, 4/4 pasan). | — | No | `deploy/clean_install/clean_install_check.sh` |

Las pruebas que necesitan los artefactos históricos (≈ 7,7 GB, ignorados) se ejecutan en el checkout principal
y se omiten con su motivo en uno limpio (`tests/local_artifact_tests.txt`). No se han copiado al repositorio.

## Cómo repetirlo

```bash
cd /home/joelm/TFG/Agentic_Drone_Mission_Control_unified && /home/joelm/TFG/Agentic_Drone_Mission_Control/.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_supervisor_*.py tests/test_webapp_viewer.py tests/test_multiagent_*.py tests/test_qgroundcontrol_*.py tests/test_rover_*.py -rfEs
```
Instalación limpia (con red, entorno nuevo, no toca el `.venv` principal):
```bash
bash /home/joelm/TFG/Agentic_Drone_Mission_Control/deploy/clean_install/clean_install_check.sh /home/joelm/TFG/Agentic_Drone_Mission_Control integration/tfg-2026-11-25 /tmp/tfg-clean-check
```

## Resultado definitivo (26/11, tarde) — instalación limpia

Clon local de `integration/tfg-2026-11-25` (`231391bd4`), venv nuevo desde PyPI (`requirements-dev.txt` +
`constraints-verified.txt`): **3609 pasan, 0 fallan, 796 omitidas**. Los dos bloqueos de revisión
(`start_sim_backend.sh`, `present_recovery.py`) quedan cerrados con la cadena de revisión registrada
(`docs/reviews/source-revisions-2026-11-26.md`).

| Omitidas | Motivo | Dónde se ejecutan |
|---|---|---|
| 784 | Necesitan artefactos históricos ignorados por Git (`simulation/ros2_gazebo/results/…`, `evaluation/operations/…`, `missions/generated/…`, ≈ 7,7 GB) — lista `tests/local_artifact_tests.txt` | Checkout principal |
| 5 | `test_rover_identity_facts.py`: la prueba de identidad del rover del 26/10 no está en el repositorio | Checkout principal |
| 3 | `test_supervisor_providers.py`: inferencia remota real (EETAC/AIDA) solo con credenciales y `TFG_REMOTE_PROVIDER_TESTS=1` | Con autorización explícita |
| 2 | `test_multiagent_rover_integration_v2.py`: el ledger existe solo en el snapshot revisado | Snapshot revisado |
| 1 | `test_supervisor_hermes.py`: sesión real de Hermes con `TFG_RUN_HERMES_SESSION=1` y el modelo local | Con Ollama en marcha |
| 1 | `test_rover_passive_odometry_fields.py`: conjunto de parámetros vacío (no hay journal local) | Checkout principal |

## Batería completa tras el sprint del 26/11 (ejecutada el 27/11 tras un reinicio del equipo)

Worktree limpio de `integration/tfg-2026-11-25` en `c8e409ed1`: **3624 pasan, 0 fallan, 796 omitidas** (mismos
motivos que arriba). Incluye el coordinador 2+1, el visor con ejecuciones multivehículo y las revisiones de
fuentes. Salida completa: `/home/joelm/TFG/test_runs/unified_20261127.txt`.

## Corrección (27/11): qué cubre esta batería

La «batería completa» de arriba es la **selección de cinco patrones** del comando de «Cómo repetirlo»
(`test_supervisor_*`, `test_webapp_viewer`, `test_multiagent_*`, `test_qgroundcontrol_*`, `test_rover_*`; ≈ 4420
pruebas), no todo `tests/` (≈ 6830). Con todo `tests/`, `cc6cd73a0` da 23 fallos y 42 errores en siete archivos fuera
de esa selección; diagnóstico por causa raíz en `docs/multivehicle-sitl-validation-2026-11-27.md` §5. Los resultados
anteriores no se modifican: solo se corrige su alcance.
