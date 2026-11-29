# Plan de integración de ramas (25/11/2026)

Nada se ha fusionado en `main` ni publicado. `main` (3cd8c9038) y la etiqueta `sim-v0.1-working` siguen intactas.
Copia del trabajo sin commit previo: copia de seguridad local fuera del repositorio, del 25/11/2026 a las 07:15Z (diff, lista y tar).

## Ramas con trabajo nuevo

| Rama | Sobre `main` | Contenido |
|---|---|---|
| `integration/multiagent-supervisor` (worktree `_supervisor`) | +58 | Supervisor LangGraph, Hermes/MCP, EETAC, AIDA (sonda y comparativa), lectura de resultados del rover y de rutas `.plan`, despacho por vehículo, transferencia firmada, informe automático, visor web |
| `integration/rover-isolated-demo` (checkout principal) | +33 (incluye `dev/simulation-recovery-week1`) | Controlador de la demo aislada del rover, recuperación, GUID_TIMEOUT, primer metro, rutas `.plan`, conversor, documentación y evidencias |

## Ramas sin trabajo pendiente (se conservan, no se fusionan)

- `integration/tfg-unified-2026-11`: árbol idéntico a `main` (`main` es su consolidación).
- `publish/multiagent-supervisor`: sus 2 commits están contenidos (como parches) en `integration/multiagent-supervisor`.
- `feature/multiagent-opik-evaluation`, `feature/rover-sitl-first-motion`, `feature/hermes-integration`,
  `chore/protect-workspace-2026-11-02`, `fix/offline-regressions-2026-11-03`: frente a `main` son casi solo
  borrados (main ya los consolidó el 10/11). Quedan como archivo histórico.
- `feature/ardupilot-ros2` (+2), `feature/natural-language-qgc-plan` (+1): revisar si aportan algo no consolidado
  antes de archivarlas.

## Conflictos detectados (`git merge-tree`, sin tocar nada)

| Fusión | Conflictos |
|---|---|
| `main` ← `integration/multiagent-supervisor` | ninguno |
| `main` ← `integration/rover-isolated-demo` | ninguno |
| `integration/multiagent-supervisor` ↔ `integration/rover-isolated-demo` | `inputs/qgroundcontrol_adapter.py`, `multiagent/mcp_planning_server.py`, `tests/test_multiagent_mission_inputs.py`, `tests/test_qgroundcontrol_altitude_reference.py` |
| `publish/…` ↔ `integration/multiagent-supervisor` | `multiagent/supervisor/mcp_server.py`, `providers.py` (add/add; la versión de integración la sustituye) |

Los cuatro conflictos son la misma área (importación QGC: altitud, versiones de formato, home) ampliada en
paralelo en ambas ramas: commits revisados en el supervisor (`99ea43f6d`, `c88f7e26e`) y una variante sin commit
del checkout principal (ahora `932c26503`). Resolución propuesta: partir de la versión del supervisor, incorporar
solo las diferencias de la otra rama que tengan prueba (`home position`, casos extra de altitud) y pasar
`tests/test_qgroundcontrol_*` y `tests/test_multiagent_mission_inputs.py`.

### Revisión de comportamiento y fusión de prueba (25/11, tarde)

Fusión de prueba `integration/multiagent-supervisor` ← `integration/rover-isolated-demo` en un worktree desechable
(sin commit; ninguna rama modificada; el worktree se eliminó). Diferencias reales entre las puntas:

| Archivo | Supervisor | Rover | Resolución probada |
|---|---|---|---|
| `inputs/qgroundcontrol_adapter.py` | altitud nunca cambiada en silencio, rechazo de versiones/secciones no leídas | lo mismo **más** comprobaciones de tipo: `frame`/`AltitudeMode` enteros JSON, altitudes finitas, `plannedHomePosition` numérica (antes `int(True)` o `float(None)` pasaban o daban `TypeError`) | versión del rover (superconjunto más estricto) |
| `tests/test_qgroundcontrol_altitude_reference.py` | casos de altitud | los mismos + 15 casos de campos verticales inválidos sin coerción | versión del rover |
| `tests/test_multiagent_mission_inputs.py` | altitud no representable → aclaración | además comprueba que la planificación queda bloqueada (0 tareas, 0 comandos) | versión del rover |
| `multiagent/mcp_planning_server.py` | servidor **por rol** (`build_server`, puerta de capacidades) y stdio sin rol **rechazado** | añade la herramienta `plan_multiagent_mission` y reactiva el stdio sin rol (lo usa `tools/hermes_supervisor_probe.py`, 19/11) | versión del supervisor + `plan_multiagent_mission` como función, **no expuesta** por ningún servidor; Hermes llega al supervisor por `multiagent/supervisor/mcp_server.py` |

Resultado en el árbol fusionado: 0 marcadores de conflicto; 362 pruebas QGC/multiagente/supervisor/visor y 1245
de multiagente + ruta/controlador del rover pasan. El único fallo (`test_passive_start_rejects_control_bundle_before_docker`)
era la deuda de restauración real filtrándose en la prueba; con el aislamiento de `tests/conftest.py` pasan las 135
del rover. Parche de la resolución: `docs/integration-merge-trial-2026-11-25.diff`. Consecuencia: la sonda
`tools/hermes_supervisor_probe.py` (stdio sin rol) queda como evidencia histórica; no se reactiva el stdio sin rol.

## Evidencias versionadas (`abfe548bb`)

94 directorios, 3329 archivos, 22,0 MB de texto (3,3 MB comprimidos; `evaluation/` entera 7,6 MB comprimidos).
- 56 directorios del 24–25/11 (demo aislada: primer metro, ruta, cierres, GUID_TIMEOUT): **1,8 MB**. Necesarios:
  son la prueba de los resultados presentados.
- 38 directorios del 19–23/11 (cadena de bloqueos y sucesores del diseño anterior del rover): **20,1 MB**; 76 de
  los 94 no los cita ningún documento, prueba ni herramienta. Los mayores: `rover_r1_2026_11_19` (3,5 MB),
  `rover_r1_adoption_2026_11_20` (3,2 MB, 2568 archivos de hooks), `rover_final_transition_application_…` (2,2 MB),
  `rover_successor_application_…` (2,1 MB).
- Opciones (decisión del autor; la rama no está publicada, así que aún se puede reescribir sin coste):
  (a) conservar todo (recomendado para no perder trazabilidad; el tamaño comprimido es pequeño);
  (b) sacar los 38 directorios previos a un archivo `tar` fuera de Git con su SHA-256 en un manifiesto versionado.

## Orden propuesto

1. Rama nueva `integration/tfg-2026-11-25` desde `main`.
2. Fusionar `integration/multiagent-supervisor` (sin conflictos). Pruebas del supervisor.
3. Fusionar `integration/rover-isolated-demo`, resolver los 4 conflictos QGC como arriba. Pruebas focalizadas
   del rover, QGC y multiagente.
4. Revisión del resultado por el autor; solo entonces `main` ← `integration/tfg-2026-11-25` y, si se desea, push.

## Notas

- Los binarios ELF de la demo se excluyen de Git (`.gitignore`); son reproducibles y sus SHA-256 están en las
  evidencias. Un clon limpio necesita reconstruirlos para repetir sesiones protegidas.
- El commit del conversor `.plan` (`4840ea798`) precede al commit del controlador que lo consume (`99a9ece10`):
  sus pruebas de ejecución solo pasan a partir de este último.
- Hay referencias históricas a herramientas en rutas y nombres antiguos ya versionados (p. ej. directorios de
  resultados de noviembre); no se renombran para no romper enlaces ni evidencias.
