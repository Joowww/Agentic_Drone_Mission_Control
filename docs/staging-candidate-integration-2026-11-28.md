# Rama candidata: multivehículo SITL sobre staging (28/11/2026)

Rama `integration/multivehicle-staging-candidate` (worktree `Agentic_Drone_Mission_Control_candidate`), creada desde
`staging/tfg-experimental-integration` en `f13317fe1` (HEAD comprobado con `git rev-parse`). Durante el trabajo
staging avanzó a **`6b56ccef5`** (3 commits: observaciones obsoletas en la flota, catálogo de publicación, sellado de
evidencias); `git merge-tree` sin conflictos, así que la candidata se rebasó sobre `6b56ccef5`. La versión anterior se
conserva en `integration/multivehicle-staging-candidate-base-f13317fe1`. **No** se ha modificado
staging, ni la rama unificada, ni `main`; nada publicado.

## Qué contiene

Los cinco commits multivehículo de `feature/multivehicle-sitl-validation` (`416698d3b` … `fdb944500`) incorporados
sobre staging, más el trabajo del 28/11:

| Commit | Contenido |
|---|---|
| `cf41ec5b6` | coordinador: drones en paralelo, rechazo en admisión, perfil `SITL_NATIVE`, persistencia incremental, backend REAL_SITL acreditado |
| `25f6af656` | adaptador MAVLink REAL_SITL y herramientas del contenedor aislado |
| `42ae065d3` | informe de finalización para el contrato de staging, pre-admisión del rover, límite de velocidad absoluto |
| `860e622c8` | visor con ejecuciones REAL_SITL |
| `26d7600e4` | evidencias del 26–27/11 (sin cambios) |
| `bf8a0f87a` | documentación del 27/11 |
| `ca82512c0` | `sitl_recover`: reconstrucción tras la caída del supervisor |
| `3cd443f80` | evidencias de validación del 28/11 |
| `c95ff6933` | esta documentación y el procedimiento de la demo |
| `5144499a4` | corrección de la afirmación de velocidad del 27/11 (archivos nuevos, sin tocar los del 27/11) |

### Conflictos y cómo se resolvieron

- `multiagent/supervisor/multi_vehicle.py`: staging endureció el coordinador (`cbe3d1f36`): identidad de flota
  registrada, reclamaciones persistentes de ejecución y aprobación, presupuestos de tiempo, veredicto de finalización
  de los copter y rechazo de todo backend que no fuera SIMULATED_ADAPTER. Se conserva todo eso y se añade:
  - REAL_SITL como backend acreditado **solo** si el adaptador demuestra un espacio de red con únicamente `lo`
    (`accreditation()`); una etiqueta REAL_SITL sin esa prueba sigue rechazada (la prueba de staging
    `test_real_sitl_label_without_observations_cannot_complete` pasa sin cambios);
  - presupuestos por backend: simulado con su tope de 60 s; REAL_SITL 240/600/10 s, topes 300/900/30 s;
  - la finalización de los drones la decide el contrato de staging (`completion.assess_copter_execution`) a partir del
    informe `tfg.copter-completion-evidence/1` que escribe el adaptador y que el coordinador relee por hash.
- `webapp/static/app.js`: se mantiene la tabla de vehículos de staging y se añade la nota de validez.

## Regresiones

| Grupo | Pruebas | Estado en la candidata |
|---|---|---|
| `.dockerignore` desalineado con las importaciones | 1 (`test_agri_scenario_flow`) | resuelto por staging, `2fdabf444` |
| Arnés de `sim_processes.py` sin `passive_context` | 8 (`test_simulation_profiles`) | resuelto por staging, `ec190623b` (arnés con las entradas actuales del lanzamiento) |
| Artefactos ignorados (`missions/generated/…`) | 54 | resuelto por staging: `ad8cea8e4` lee las misiones del archivo conservado y versionado, verificado por hash (50 pasan); 4 pruebas de `test_agri_scenario` necesitan la captura pasiva /3 original ignorada y se omiten con su motivo («no recorded facts are fabricated») |
| Política pasiva del rover | 2 (`test_passive_stop_concurrency`, `test_recovery_environment`) | **pendiente de decisión** (abajo) |

Clon limpio de `f13317fe1`, siete archivos afectados: 346 pasan, 5 omitidas, 2 fallan (las dos de la política).

### La política pasiva: decisión pendiente

`tools/simulation_lifecycle.py` dice `PASSIVE_SCOPE_POLICY_ENABLED = True` desde `99a9ece10` (25/11), con el
comentario «remain disabled until the exact diff is reviewed and promoted». Ese commit habilitó el START pasivo de
`rover_only` para las sesiones autorizadas del rover del 25–26/11 (que registran «policies True/False/False»).

Contradicción dentro del propio `99a9ece10`:
- `test_recovery_environment` (añadida ahí) exige la política cerrada;
- `test_rover_demo_target::test_production_policies_remain_closed` (añadida ahí) exige `(True, False, False)`;
- `test_passive_stop_concurrency` (11/11) y toda la arquitectura documentada (`docs/integrated-architecture.md`,
  `docs/architecture/rover-sitl-decision-2026-11-19.md`) la exigen cerrada en las fuentes hasta una revisión
  protegida, que no consta.

Propuesta (no aplicada: el cambio de una política de seguridad quedó bloqueado por el control de permisos y debe
decidirlo Joel):
1. `PASSIVE_SCOPE_POLICY_ENABLED = False` en las fuentes (contrato documentado).
2. `test_rover_demo_target::test_production_policies_remain_closed` pasa a exigir `(False, False, False)`; se añade una
   prueba de que la demo del rover se niega con la política cerrada (ya lo hace: `rover_demo_target.policies()` y
   `rover_post_reboot_close` exigen el valor promovido).
3. Repetir la demo del rover en Gazebo exigirá una promoción explícita y revisada (un commit de una línea con su
   autorización). Las sesiones del 25–26/11 siguen siendo evidencia válida: registran la política con la que corrieron.

La alternativa (declarar la promoción ya revisada y mantener `True`) exige cambiar dos pruebas que protegen el cierre;
no se ha hecho.

## Robustez SITL (28/11)

- **Persistencia incremental:** el coordinador crea la carpeta de la ejecución al empezar y reescribe
  `run.partial.json` de forma atómica tras cada decisión; `run.json` lo sustituye solo al terminar.
  `python -m multiagent.supervisor.sitl_recover <run_dir> [--observer v=dir]` escribe `run.recovered.json`: resultados
  ya cerrados se conservan; un vehículo en ejecución queda `INTERRUPTED` con el último estado de su autopiloto; uno no
  alcanzado, `NOT_STARTED`; observaciones pasivas posteriores se adjuntan por hash. Global
  `INTERRUPTED_SUPERVISOR_LOST`; nunca `COMPLETED`. Validado en `EXE-b92190fd22b7`.
- **Pre-admisión del rover:** con `--parallel-drones`, si su plan está validado y su aprobación es válida, la admisión
  de solo lectura del rover (heartbeat y peticiones de lectura; nada de ARM ni movimiento) empieza mientras vuelan los
  drones; al ejecutarse se reutiliza solo si el enlace sigue vivo, el rover sigue desarmado y con la misma identidad.
  Si nunca se ejecuta, se libera y se registra. En `EXE-d068372b60b9` el rover empezó 8 ms después del segundo dron
  (antes, 42 s). Alternativa no aplicada: arrancar el SITL sin esperar al primer cliente TCP.
- **Velocidad:** el límite del plan es absoluto. 3,44 m/s frente a 3,33 (y 2,83 frente a 2,78) **superaron** el límite
  en `EXE-0c16b23d00c1`; venían de enviar la consigna exactamente igual al límite (el control de velocidad sobrepasa
  ligeramente en aceleraciones y en la aproximación al aterrizaje, medida sobre `GLOBAL_POSITION_INT` del EKF). Ahora
  el autopiloto se configura (`WP_SPD` / `WP_SPEED`) y se manda (`DO_CHANGE_SPEED`) al 90 % del límite; cada tramo
  registra `within_absolute_limit` y el resultado `speed_compliance` (`WITHIN_LIMIT` o `EXCEEDED_WITHIN_TOLERANCE`).
  El umbral de fallo (1,2 × límite + 0,2 m/s) no cambia. Fases de aterrizaje: la aproximación (`LAND_APPROACH`) cuenta
  como tramo; el descenso vertical de LAND no entra en la velocidad horizontal. Resultado: 3,12 / 2,55 / 0,44 m/s.

## Pruebas

| Batería | Alcance | Resultado |
|---|---|---|
| Dirigida multivehículo | `test_supervisor_sitl_adapter`, `test_supervisor_sitl_native_mission`, `test_supervisor_multi_vehicle`, `test_supervisor_plan_dispatch`, `test_webapp_viewer`, `test_webapp_viewer_sitl_runs` | **83 pasan, 0 fallan** |
| Completa en clon limpio | todo `tests/` en un clon local nuevo de la candidata rebasada (`5144499a4`, con rama `main`; Python 3.12 del `.venv` principal) | **6124 pasan, 812 omitidas, 2 fallan** (19 min 40 s) |

Los 2 fallos son los de la política pasiva (decisión pendiente). Salida completa:
`/home/joelm/TFG/test_runs/candidate_full_clean_6b56_20261128.txt`. (Una corrida previa sobre `f13317fe1`, en un
clon sin rama local `main`, dio además un fallo de entorno en
`test_multiagent_integration_v2_evidence`, que ejecuta `git rev-parse main`; con `main` presente pasa.)

## Integridad

- `evaluation/staging_sprint_20261127/SHA256SUMS` de staging: verificado en la candidata.
- Los 5 archivos fijados en `historical-integrity.json` de staging: hash idéntico.
- `evaluation/multivehicle_sitl_runs/SHA256SUMS` (27/11): verificado, sin cambios. `SHA256SUMS.2026-11-28` cubre solo
  los archivos nuevos (las correcciones van en `README.2026-11-28.md` y `ANNOTATIONS.2026-11-28.json`). Verificados de
nuevo tras el rebase, junto con el `SHA256SUMS` de staging.
- Los commits de la candidata solo añaden archivos o modifican: coordinador, `plan_dispatch`, visor, `.gitignore` y el
  alcance de `docs/test-environment.md`. Ninguna evidencia histórica modificada.

## Rollback

La candidata es una rama aparte; staging no se ha tocado (`6b56ccef5`), la rama multivehículo sigue en `fdb944500`.
```bash
git -C /home/joelm/TFG/Agentic_Drone_Mission_Control worktree remove /home/joelm/TFG/Agentic_Drone_Mission_Control_candidate
```
```bash
git -C /home/joelm/TFG/Agentic_Drone_Mission_Control branch -D integration/multivehicle-staging-candidate
```
Para retirar solo una pieza dentro de la candidata: `git revert <commit>` (cada commit es independiente salvo
`42ae065d3`, que depende de `25f6af656`). La versión sobre `f13317fe1` sigue en
`integration/multivehicle-staging-candidate-base-f13317fe1` (borrar con `git branch -D` cuando no haga falta).

## Demo

`docs/DEMO_SITL_MULTIVEHICULO.md`, desde este worktree.
