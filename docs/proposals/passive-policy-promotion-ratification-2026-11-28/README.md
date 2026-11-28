# Propuesta: ratificar la promoción de `PASSIVE_SCOPE_POLICY_ENABLED` del 21/11 (28/11/2026)

**Estado: preparada, NO aplicada.** Es la alternativa a la democión archivada en
`docs/proposals/passive-policy-default-closed-2026-11-28/`, que sigue intacta y aplicable. Las dos se excluyen entre
sí, y solo Joel decide cuál se aplica, o ninguna.

## Qué resuelve

La promoción del 21/11 (`False → True`) está registrada y sellada, pero no se conserva la declaración que la autorizó. El checkpoint del 07/11
(`docs/checkpoints/2026-11-07-rover-protected-review.md`) exige abortar si la aprobación «is not independently
attributable». Por eso hoy hay dos contratos documentados incompatibles:

- el **aplicado**: `True`, por la promoción sellada;
- el **documentado**: `False`, en `docs/integrated-architecture.md` §2.4 y en `test_policies_stay_closed_in_the_shipped_sources`.

Ratificar deja la política en `True`, con el mismo código y el mismo hash, y añade la pieza que falta: una declaración
atribuible, registrada y sellada, que se refiere a `promotion.json` por su hash.

## Cambios (solo si se aplica)

| Archivo | Cambio |
|---|---|
| `evaluation/rover_passive_promotion_ratification_2026_11_28/` (nuevo) | `ratification.json` con la declaración y la referencia por hash a la promoción, más su `SHA256SUMS` |
| `tests/test_passive_stop_concurrency.py` (`tests.patch`) | las políticas de movimiento siguen exigiendo `= False`. La pasiva acepta `False`, o `True` solo si `promotion.json` tiene su hash, estado `APPLIED_TARGET_HASH_VERIFIED` y políticas `True/False/False`, si existe la ratificación con la declaración exacta y si los dos `SHA256SUMS` verifican |
| `docs/integrated-architecture.md` (`docs.patch`) | la fila de la política refleja el valor promovido y su procedencia |

`tools/simulation_lifecycle.py` no cambia (`61c3a65e…`). No se edita ninguna evidencia del 21–26/11.

La prueba corregida, ensayada en un clon temporal:

| Situación | Resultado |
|---|---|
| `True` sin ratificación | falla |
| `True` con ratificación | pasa |
| un byte alterado en la carpeta sellada de la promoción | falla |
| `False`, por ejemplo tras una democión | pasa |
| cualquier política de movimiento en `True` | falla |

## Procedimiento

1. **Revisión** de `request.json`, `tests.patch` y `docs.patch`, con `sha256sum -c SHA256SUMS`.
2. **Declaración** de Joel, independiente del proceso que aplica el cambio:
   `RATIFY_POLICY_PROMOTION joelm eacd986537c0b1520092ad18d787ae015d9bf2882c0911bcc03c4d16da75b457`
3. **Aplicación**:
   - con el worktree limpio y sin ninguna sesión ni simulación;
   - crear la carpeta de ratificación con la declaración, la fecha UTC y el `git status` de antes y de después, y sellarla con `SHA256SUMS`;
   - `git apply --check` de los dos parches, aplicarlos y comprobar los `after_sha256`.
4. **Pruebas**:
   - `test_passive_stop_concurrency`, `test_recovery_environment` y `test_rover_demo_target` completas;
   - `test_rover_policy_true_requires_session`;
   - la batería completa en un clon limpio, con la rama local `main`; objetivo, 0 fallos.
5. **Commit** local, sin push ni merge.
6. **Rollback**: la democión archivada, por su propio procedimiento. Nunca se edita ni se borra la ratificación.

La ratificación no autoriza ninguna sesión, simulación ni movimiento. Cada sesión sigue necesitando su propio alcance,
su declaración y una comprobación previa reciente.
