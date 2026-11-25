# Plan de integración de ramas (25/11/2026)

Nada se ha fusionado en `main` ni publicado. `main` (3cd8c9038) y la etiqueta `sim-v0.1-working` siguen intactas.
Copia del trabajo sin commit previo: `/home/joelm/TFG/codex_handoff_backup_20261125T0715Z` (diff, lista y tar).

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
