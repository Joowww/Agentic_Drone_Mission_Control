# Propuesta: `PASSIVE_SCOPE_POLICY_ENABLED` cerrada por defecto (28/11/2026)

**Estado: preparada, NO aplicada.** Ningún archivo fuente ni de prueba se ha modificado; ninguna evidencia, sello ni
hash se ha tocado. `request.json` fija la base, los hashes antes/después y los parches.

## Historia verificada de la política

| Fecha | Evidencia (sellada, `SHA256SUMS` verificado) | Valor |
|---|---|---|
| 07/11 | `docs/checkpoints/2026-11-07-rover-protected-review.md`: «remains False»; la promoción exige el proceso protegido | `False` |
| 20–21/11 | `rover_stop_v2_implementation_2026_11_20`, `rover_recovery_activation_2026_11_21` | `False` |
| 21/11 10:10Z | `rover_successor_application_2026_11_21T101037Z/policy-promotion-request.json`: «False -> True only», patch `0a60da93…`, AST solo difiere en el booleano, `git apply --check`, `AWAITING_INDEPENDENT_CODE_PROMOTION_AUTHORIZATION` | `False` (preparado) |
| 21/11 10:41Z | `rover_passive_promotion_2026_11_21T104103Z/promotion.json`: `APPLIED_TARGET_HASH_VERIFIED` (`b7d9d2dc…` → `d22e39b6…`), sin sesión, simulación ni movimiento | **`True`** |
| 22–26/11 | sesiones pasivas y de movimiento del rover (p. ej. `rover_final_transition_application_2026_11_22T163325Z`), cada una con su propia declaración | `True` |
| 25/11 | commit `99a9ece10` lleva el valor `True` al repositorio | `True` |

**Corrección de un informe anterior:** el 27–28/11 se dijo que la promoción «no consta». Sí consta (filas 21/11).
Lo que **no** se conserva es la declaración de la autorización de la promoción de código: `promotion.json` no tiene
campo de autorización y en la evidencia solo aparecen declaraciones de sesión (`AUTHORIZE_PASSIVE_ROVER_SESSION`) y de
disposición diagnóstica. Esta propuesta exige registrar esa declaración.

## Las dos pruebas contradictorias de `99a9ece10`

| Prueba | Qué exige | Cuándo se escribió | Lectura |
|---|---|---|---|
| `test_recovery_environment::test_prepare_is_independent_one_shot_and_preserves_history` (última línea) | `not life.PASSIVE_SCOPE_POLICY_ENABLED` | preparación de recuperación del 21/11 por la mañana, **antes** de la promoción (en ese momento `False`) | su intención es que la preparación no active la política; lo comprueba leyendo el valor global, así que falla en cuanto la política está promovida por otra vía |
| `test_rover_demo_target::test_production_policies_remain_closed` | `(True, False, False)` | demo del rover, 22–25/11, **después** de la promoción | fija el estado promovido; «remain closed» se refiere a la prueba SITL y a la ejecución operativa |
| `test_passive_stop_concurrency::test_policies_stay_closed_in_the_shipped_sources` (11/11, `c1cba6b40`) | `= False` en las fuentes | antes de la promoción | contrato documentado; nadie la actualizó al promover |

Contrato vigente: **el aplicado** es la promoción del 21/11 (`True`), y la única prueba que lo refleja es
`test_rover_demo_target`. **El documentado** (arquitectura, checkpoint del 07/11, comentario de la fuente) y las otras
dos pruebas exigen `False`. La decisión de Joel (28/11) es volver al documentado: estado seguro por defecto `False`.
Ninguna prueba se ha cambiado para conseguir verde.

## Procedimiento de cambio legítimo (sucesor inverso de la promoción del 21/11)

1. **Revisión** de esta carpeta: `request.json` (base `HEAD`, rama, hashes antes/después), `source.patch` (solo el
   booleano; el AST solo difiere en esa constante) y `tests.patch`. Comprobar los hashes:
   `sha256sum source.patch tests.patch` frente a `request.json`.
2. **Autorización independiente de promoción de código**, dada por Joel fuera del proceso que aplica el cambio y
   **registrada** (lo que faltó el 21/11), con la frase exacta de `request.json`:
   `AUTHORIZE_POLICY_DEMOTION joelm <sha256 de source.patch>`.
3. **Aplicación**, en la rama candidata, sin sesión ni simulación en marcha y con el worktree limpio:
   `git apply --check` de ambos parches; aplicar; verificar que `tools/simulation_lifecycle.py` y
   `tests/test_rover_demo_target.py` tienen exactamente los `after_sha256` de `request.json`.
4. **Registro** en una carpeta nueva `evaluation/rover_passive_demotion_<fecha>/`: request, declaración, hashes
   verificados, `git status` antes/después, resultado de pruebas y `SHA256SUMS`. Las carpetas del 21–26/11 no se tocan.
5. **Pruebas** (pendientes, se ejecutan en la aplicación): ver abajo.
6. **Commit** en la rama candidata. Nada de push ni merge sin nueva autorización.
7. **Rollback**: un nuevo sucesor (otra promoción `False -> True`) con el mismo procedimiento; nunca editar ni revertir
   evidencias.

Esta transición no autoriza ninguna sesión, simulación ni movimiento.

## Efectos

- `run_lifecycle('start', profile='rover_only')` se rechaza antes del backend y de las reservas («Passive rover START
  promotion gate is disabled pending protected review»).
- `rover_demo_target.policies()` (usada por `rover_demo_control`, `rover_guid_timeout`, `rover_demo_target` y
  `rover_post_reboot_close`) lanza `VehicleBusy`: toda operación de la demo del rover queda bloqueada hasta una nueva
  promoción revisada.
- Las ejecuciones históricas conservan su política y su procedencia: cada una registra la política con la que corrió
  (`policies: True/False/False`) y sus `SHA256SUMS` no cambian.
- Nada del multivehículo SITL nativo depende de esta política.

## Pruebas pendientes en la aplicación

- `tests/test_passive_stop_concurrency.py::test_policies_stay_closed_in_the_shipped_sources` → debe pasar sin cambios.
- `tests/test_recovery_environment.py::test_prepare_is_independent_one_shot_and_preserves_history` → debe pasar sin
  cambios.
- `tests/test_rover_demo_target.py` con `tests.patch`: `(False, False, False)` y la nueva
  `test_demo_operations_refuse_while_the_passive_policy_is_closed`.
- Pruebas del rover que leen la política real (`test_rover_demo_control`, `test_rover_post_reboot_close`,
  `test_rover_sitl_readiness_report`, `test_simulation_lifecycle`, `test_simulation_start_close`): deben pasar;
  cualquier fallo se revisa, no se ajusta.
- Batería completa `tests/` en clon limpio (con rama local `main`): objetivo 0 fallos.
- `SHA256SUMS` de `evaluation/` y los sellos de staging: sin cambios.
