# Consolidación del repositorio en `main` (29/11/2026)

## 1. Base Git y referencias

| Referencia | Commit | Papel |
|---|---|---|
| `main` anterior | `3cd8c9038` | rama principal hasta esta consolidación (10/11/2026) |
| `backup/main-before-consolidation-2026-11-29` (etiqueta anotada) | `3cd8c9038` | **punto de recuperación** del `main` anterior |
| `feature/operator-signed-authorization` | `7dd819f42` | candidata más avanzada; incorpora por ancestría `main` y las 19 ramas de la §3.1 |
| `consolidation/tfg-main-2026-11-29` | ver §6 | rama de trabajo de la consolidación (worktree aislado) |
| `baseline/agents-sitl-first-flight-2026-11-28` | `76ef12f99` | ejecución SITL de referencia; **protegida, sin modificar** |
| `archive/integration-history-2026-11-10` | sin cambios | historial anterior a la unificación del 10/11 |
| `phase-7-complete`, `sim-v0.1-working` | sin cambios | etiquetas históricas |

**Durante la consolidación** el remoto `origin` (`github.com/Joowww/Agentic_Drone_Mission_Control`) no se tocó: sin
push, sin publicación y sin Releases.

**Publicación posterior, autorizada expresamente:**

| Fecha | Qué se publicó | Cómo |
|---|---|---|
| 29/11/2026 | `main` `3cd8c9038` → `8a8dbbb82` y la etiqueta `v1.0-tfg-2026-11-29` | push normal |
| 29/11/2026 | `main` → `209ee3028` (entrada `.plan` del Supervisor) | push normal; la etiqueta no se mueve. Los commits posteriores quedan locales hasta su revisión |

Condiciones de ambos pushes:
- avance rápido (fast-forward), sin `--force`;
- solo `main`;
- sin Releases;
- revisión previa de todos los objetos nuevos en busca de secretos, tamaños y autoría.

El repositorio es público y no tiene flujos de GitHub Actions.

## 2. Método de revisión de ramas

**Criterio.** Un commit divergente no implica una funcionalidad ausente. Muchas ramas parten de `6e78668d9`, anterior
a la unificación de `main` (10/11), y por eso muestran cientos de commits «divergentes» cuyo contenido se reescribió
después. Se aplicaron tres criterios, de menos a más estricto:
1. **Ancestría:** la rama ya es ancestro de la candidata.
2. **Contenido nuevo:** se buscan blobs de la rama (contenido exacto de cada fichero) que **nunca** aparecieron en el
   historial de la candidata (`git rev-list --objects`).
3. **Fecha:** para cada blob nuevo, se compara la fecha del último cambio del fichero en la rama con la del último
   cambio en la candidata. Si la candidata es posterior, la versión de la rama está superada.

**Resultado:** **ninguna rama contiene un fichero más reciente que la candidata.** Las únicas rutas ausentes de la
candidata son:
- ficheros de configuración de herramientas de desarrollo (`AGENTS.md` y otro equivalente);
- dos informes de revisión de esas herramientas;
- el puente antiguo hacia un ejecutor externo, con sus tests (`feature/multiagent-opik-evaluation`, 07–08/11),
  sustituido por el ejecutor multivehículo integrado (`87b024027`).

Ninguno se incorpora.

## 3. Ramas inspeccionadas

### 3.1 Incorporadas por ancestría (19, más `main`)

- `integration/rover-isolated-demo`
- `integration/tfg-2026-11-25`
- rama candidata del 30/09/2026 en `6e78668d9` (su nombre incluye el de una herramienta de desarrollo; se identifica
  por su commit)
- `dev/simulation-recovery-week1`
- `staging/tfg-experimental-integration`
- `integration/multivehicle-staging-candidate`
- `integration/agents-multivehicle-sitl`
- `feature/agent-executor-preparation`
- `feature/agents-sitl-visual-demo`
- `feature/hierarchical-agent-replanning`
- `feature/llm-hierarchical-planning`
- `feature/agent-strategy-evaluation`
- `integration/llm-agents-visual-sitl`
- `integration/llm-agents-strategy-eval`
- `feature/mission-observation-feedback`
- `feature/mission-event-adaptation`
- `integration/observation-adaptation`
- `feature/accredited-task-observer`
- `feature/plan-hold-start-block`

### 3.2 Divergentes

| Rama | HEAD | Blobs nuevos | Funcionalidad | Ya en la candidata | Decisión |
|---|---|---:|---|---|---|
| `integration/tfg-unified-2026-11` | `365b9b0b8` | 0 | unificación del 10/11 | todo | referencia histórica |
| `feature/multiagent-opik-evaluation` | `738037913` | 132 | prototipo multiagente, evaluación Opik, pilotos M4 | 120 versiones superadas; 12 ausentes (configuración de herramientas, puente antiguo al ejecutor externo y sus tests) | referencia; no se incorpora (sustituido e identificado con nombres de herramientas de desarrollo) |
| `feature/hermes-integration` | `83a147dda` | 46 | integración de Hermes y transporte del rover (21/10) | 46 superadas | referencia histórica |
| `feature/natural-language-qgc-plan` | `da70f5f07` | 5 | exportador QGC con salida RTL | sustituido por el exportador estricto `QGC_PLAN_ARDUCOPTER_V2` y su verificador (27/10); la importación `.plan` existe (`inputs/qgroundcontrol_adapter.py`) | referencia; **no** se reinstaura la versión anterior (escribía AMSL 0 y terminaba en RTL) |
| `feature/agent-sandbox-evaluation` | `5a3020fac` | 0 | evaluación con sandbox | todo, salvo un test de requisito de herramienta externa | referencia |
| `feature/multivehicle-sitl-validation` | `fdb944500` | 6 | validación SITL multivehículo | 6 superadas | referencia |
| `publication/tfg-experimental-core` | `7bf86c5f6` | 3 | instantánea pública de código (historia huérfana) con su alcance y manifiesto de publicación | contenido equivalente | **referencia de publicación**; no se fusiona (historia independiente) |
| `publish/multiagent-supervisor` | `1db2b7d4f` | 1 | publicación del supervisor (24/11) | índice superado | referencia |
| `integration/multiagent-supervisor` | `d87785d05` | 0 | integración del supervisor (26/11) | todo | referencia |
| `feature/rover-sitl-first-motion` | `2e206f1fa` | 76 | primer movimiento del rover (07/11) | 73 superadas; 3 ausentes (configuración e informe de herramientas) | referencia histórica |
| `fix/offline-regressions-2026-11-03`, `chore/protect-workspace-2026-11-02` | `ddbb7c33e` | 56 | correcciones offline (03/11) | 54 superadas; 2 ausentes (configuración de herramientas) | referencia histórica |
| `feature/tfg-functional-integration` | `1c3e619ac` | 0 | integración funcional (27/11) | todo | referencia |
| `feature/ardupilot-ros2` | `7e8855f6a` | 10 | base de simulación del 04–06/10 | 10 superadas (documentación histórica ya recuperada en `documentation/`) | referencia histórica |
| `integration/agent-contracts-offline` | `4c49f0f6c` | 0 | contratos de agentes offline | todo | referencia |
| `integration/multivehicle-staging-candidate-base-f13317fe1` | `02008b02c` | 1 | base del candidato de staging | `webapp/data.py` superado el mismo día | referencia |
| `backup/tfg-2026-11-25-before-trailer-cleanup` | `08f71b8c2` | 0 | copia de seguridad previa a la limpieza de metadatos | todo | referencia de recuperación |
| `experiment/gazebo-isolated-rtf` | `9de6e3f8a` | 65 | sonda de RTF de Gazebo Harmonic (evidencia y herramienta) | — | **no se incorpora**: experimento NO-GO (RTF 0,246); se conserva la rama como referencia, documentada en la guía y el estado final |

## 4. Integrado en esta consolidación

No hace falta recuperar código de ninguna rama (§2). La consolidación aporta:

1. **Documentación central:**
   - `README.md`;
   - `docs/GUIA_COMPLETA_TFG.md`;
   - `docs/INVENTARIO_TECNICO.md`;
   - `docs/MANUAL_INSTALACION_Y_DEMOS.md`;
   - `docs/EVALUACION_CIENTIFICA.md`;
   - `docs/ESTADO_FINAL_Y_PENDIENTES.md`;
   - `docs/INTEGRACION_SAFEFLIGHT.md`;
   - este documento;
   - una nota de vigencia en `docs/INDEX.md`.
2. **`tools/repo_inventory.py`:** inventario reproducible del código, de solo lectura.
3. **`tools/multivehicle_sitl/demo.sh`:** antes de arrancar el contenedor comprueba que la autorización operativa
   está habilitada y que las aprobaciones son sobres firmados `tfg.operator-authorization/1`. Antes, el script
   pedía registros sin firma y arrancaba el contenedor aunque el ejecutor fuese a rechazarlos. Comprobado: termina
   con código 5 sin arrancar ningún contenedor.
4. **Limpieza de referencias a herramientas de desarrollo** en el contenido vigente (§7).

## 5. Comprobaciones antes de actualizar `main`

| Comprobación | Resultado |
|---|---|
| Suite completa (`pytest tests/`), 1.ª ejecución sobre la candidata | 6543 correctos, 812 omitidos, 0 fallos (17 min 40 s) |
| Suite completa, 2.ª ejecución sobre el árbol final (`-rs`) | **6543 correctos, 812 omitidos, 0 fallos** (17 min 24 s) |
| Planificación determinista (`plan`) | `PLANNED` |
| Flujo integrado `agents_sitl` OFFLINE_VALIDATION | `VALIDATED_NOT_AUTHORIZED`, 0 comandos |
| Reverificación del vuelo `EXE-240672bc97e8` (`sitl_verify`) | `COMPLETED`, verificado |
| Estado de la autorización (`operator_auth status`) | `DISABLED` con 4 bloqueos (falla cerrado) |
| `demo.sh` sin autorización | `NOT STARTED`, código 5, ningún contenedor |
| Sellos `SHA256SUMS` | 69/71 en `evaluation/` y 44/44 en `simulation/ros2_gazebo/results/` y `multiagent/benchmark/results/`; las dos excepciones se describen abajo |
| Etiqueta del baseline | `76ef12f99` |
| `PASSIVE_SCOPE_POLICY_ENABLED` | `False` |
| Contratos de seguridad (`multi_vehicle.py`, `approval.py`, `admission.py`, `completion.py`, `sitl_mavlink_adapter.py`, `sitl_run.py`, `operator_auth.py`, `plan_hold.py`, `tools/simulation_lifecycle.py`) frente a la candidata | sin cambios |
| Evidencias históricas | sin cambios (`git diff 7dd819f42 -- evaluation simulation/ros2_gazebo/results multiagent/benchmark/results` vacío) |

**Clasificación de los 812 tests omitidos** (segunda ejecución):

| Motivo | Tests |
|---|---:|
| artefactos locales o datos no versionados (resultados del simulador del rover, registros H2, prueba de identidad del rover, ledger revisado, ejecuciones locales); ausentes en un worktree o en un clon limpio | 804 |
| proveedores remotos sin credenciales (`TFG_REMOTE_PROVIDER_TESTS=1`) | 3 |
| bibliotecas opcionales no instaladas (`matplotlib` ×2, `opensandbox`) | 3 |
| sesión real de Hermes (`TFG_RUN_HERMES_SESSION=1`) | 1 |
| conjunto de parámetros vacío (`journal`) | 1 |

Ningún test depende de hardware físico.

**Dos sellos no se verifican en un clon limpio:**

| Sello | Situación |
|---|---|
| `evaluation/rover_failsafe_native_build_20261124/` | enumera artefactos ignorados por Git (binarios del receptor). Se verifica en la copia de trabajo principal, donde existen |
| `evaluation/rover_socket_admission_start_20261125T064438Z/` | sus 24 líneas corresponden a artefactos `runtime/` que **nunca se versionaron** (commit `abfe548bb`) y no existen en ninguna copia actual. No es verificable desde que se confirmó; no lo ha alterado esta consolidación y no se regenera. Los ficheros versionados de la carpeta no están cubiertos por ese sello |

## 6. Commits y actualización de `main`

Commits de la consolidación sobre `7dd819f42`, con autor Joel Moreno y sin trailers:

| Commit | Contenido |
|---|---|
| `eaeca5e05` | `fix(sitl)`: la demo multivehículo no arranca nada sin autorizaciones firmadas |
| `bce662979` | `feat(tools)`: inventario reproducible del código |
| `345231001` | `docs`: documentación central |
| el siguiente commit | `docs`: resultados de validación de este documento |

**Actualización de `main`:**
- se hace por *fast-forward* desde `3cd8c9038`, sin merge, reset ni reescritura;
- `main` no estaba desprotegida en ningún worktree;
- la etiqueta de versión `v1.0-tfg-2026-11-29` apunta al resultado;
- la copia de trabajo principal (`/home/joelm/TFG/Agentic_Drone_Mission_Control`) pasa de
  `integration/rover-isolated-demo`, que es ancestro, a `main`, con el árbol limpio.

## 7. Referencias a herramientas de desarrollo

**Contenido vigente** (código, tests, documentación central y contratos): sin referencias a asistentes de
programación ni a herramientas de generación de código.

**Historial:** las 278 confirmaciones del historial de la candidata tienen un único autor (Joel Moreno), ningún
trailer de coautoría y ninguna mención en sus mensajes. Los commits de esta consolidación siguen igual.

**Excepciones conservadas, por no ser contenido modificable o por ser técnicas:**

| Excepción | Ficheros | Motivo |
|---|---:|---|
| Evidencias selladas en `evaluation/` | 148 | registros con `SHA256SUMS`; modificarlos rompería el sello y falsearía la evidencia |
| Resultados sellados de `simulation/ros2_gazebo/results/` | 36 | ídem; registran quién ejecutó cada experimento |
| Resultados sellados de `multiagent/benchmark/results/` | 186 | ídem; incluye dos carpetas cuyo nombre contiene el de una herramienta (puente al ejecutor externo del 07/11) |
| Pilotos y experimentos registrados de `multiagent/benchmark/` | 6 | datos registrados de pilotos |
| `docs/checkpoints/` | 16 | registros históricos de revisión, incluidos parches con hash verificado |
| Resultados de `experiments/agent_sandbox/results/` | 1 | salida registrada |
| Informes fechados | 10 (`docs/demo-integral-audit-2026-11-12.md`, `integration-audit-2026-11-19.md`, `integration-merge-plan-2026-11-25.md`, `rover-handoff-report-2026-11-07.md`, `rover-package-review-2026-11-09.md`, `tfg-integration-preparation-2026-11-07.md`, `tfg-unified-integration-map-2026-11-07.md`, `borradores_memoria/06_estado_del_arte.md`, `documentation/demo_technical_script_2026-11-07_en.md`, `documentation/tfg_status_for_toni_en.md`) | quedan solo identificadores reales: nombres de ramas, rutas de evidencia y nombres de tests anteriores. Las menciones narrativas de herramientas como actores se han neutralizado. El estado del arte cita un artículo académico sobre robótica con LLM (bibliografía) |
| `multiagent/supervisor/hermes_profile.py`, `observability/local_planning_demo.py` | 2 | filtros de variables secretas: incluyen prefijos de credenciales de proveedores de modelos. Eliminarlos debilitaría el filtrado de secretos |
| `tests/test_hermes_capture_run.py` | 1 | lee un fichero de Hermes Agent (dependencia de terceros) cuyo nombre contiene el de una herramienta |
| «compatible con OpenAI» | varios | protocolo HTTP que usan Ollama, EETAC y AIDA (`OpenAICompatibleChatAdapter`): tecnología del sistema |
| La rama local en `6e78668d9` y los worktrees de un directorio externo de herramientas, ambos con nombres que incluyen el de una herramienta | — | referencias Git y directorios fuera del repositorio; no se renombran ni se borran sin decisión expresa |

## 8. Vuelta atrás

**El `main` anterior queda en la etiqueta `backup/main-before-consolidation-2026-11-29`.** Para volver, sin reescribir
el historial:

```bash
git switch -c main-restaurado backup/main-before-consolidation-2026-11-29   # inspeccionar
git branch -f main backup/main-before-consolidation-2026-11-29             # solo si main NO está desprotegida en ningún worktree
```

La segunda orden mueve la referencia `main`, pero no borra commits: la consolidación sigue accesible en
`consolidation/tfg-main-2026-11-29` y en la etiqueta de versión.

## 9. Ramas y worktrees retirables

**Una vez verificada esta consolidación,** se pueden retirar las ramas incorporadas por ancestría (§3.1) y sus
worktrees en `/home/joelm/TFG/Agentic_Drone_Mission_Control_*`, porque su contenido está en `main`. Conviene conservar:

| Conservar | Motivo |
|---|---|
| `backup/main-before-consolidation-2026-11-29`, `baseline/agents-sitl-first-flight-2026-11-28`, `archive/integration-history-2026-11-10` y las etiquetas históricas | referencias protegidas |
| `experiment/gazebo-isolated-rtf` | evidencia NO-GO no incorporada |
| `publication/tfg-experimental-core` | instantánea de publicación con historia propia |
| `feature/multiagent-opik-evaluation`, `feature/rover-sitl-first-motion`, `feature/hermes-integration` | contienen versiones anteriores y material no incorporado; retirarlas solo después de exportar o archivar lo que interese |

**Worktrees externos:** los del directorio externo de herramientas (`git worktree list`) pertenecen a ramas ya
incorporadas o en detached HEAD. Se
retiran con `git worktree remove` una vez revisado que no tienen cambios sin confirmar.

No se ha borrado ninguna rama, worktree ni etiqueta en esta consolidación.
