# Revisión final de la democión de `PASSIVE_SCOPE_POLICY_ENABLED` (28/11/2026)

**Decisión de Joel (28/11):** el objetivo de seguridad es la democión a `False`, sin ratificar la promoción del 21/11.

**Estado: revisado y ensayado en un clon temporal. NO aplicado.** La propuesta sellada
`docs/proposals/passive-policy-default-closed-2026-11-28/` no se ha modificado: sus `SHA256SUMS` verifican. Esta
carpeta solo añade la revisión y dos parches de pruebas suplementarios que el ensayo ha demostrado necesarios.

## 1. Propuesta sellada: comprobaciones

| Comprobación | Resultado |
|---|---|
| `sha256sum -c SHA256SUMS` de la propuesta | 4/4 OK |
| base `110d2a854` antepasado de la rama candidata (`3064b66bb`) | sí; los dos archivos destino no han cambiado desde la base |
| `before_sha256` actuales | `tools/simulation_lifecycle.py` `61c3a65e…`, `tests/test_rover_demo_target.py` `f3b4d236…`: coinciden |
| `git apply --check` de `source.patch` y `tests.patch` | OK |
| `after_sha256` tras aplicarlos (clon) | `af8d7214…` y `adf81eac…`: coinciden con `request.json` |
| AST de `simulation_lifecycle.py` | solo cambia la asignación `PASSIVE_SCOPE_POLICY_ENABLED` (`True → False`); el resto del árbol, idéntico |
| archivos de `evaluation/` tocados | ninguno |

## 2. Lo que el ensayo ha revelado: `tests.patch` era incompleto

Con la propuesta sellada aplicada, la batería del rover dio **31 fallos**. Todos tenían el mismo error, el bloqueo
previsto: `VehicleBusy: Demo requires unchanged True/False/False policies`. Las pruebas afectadas son:

- `test_rover_demo_target` (9);
- `test_rover_demo_control` (18);
- `test_rover_demo_diagnostic` (2);
- `test_rover_demo_image_recreate` (1);
- `test_rover_demo_log_paths` (1).

Esas pruebas no comprueban la política: comprueban la mecánica de admisión, control y cierre de la demo, y heredaban
sin decirlo el valor global `True`. La corrección mínima justificada es que sus dos fixtures (`case` y `live`) **fijen
explícitamente** la política promovida, igual que ya hacía `setup()` en `test_rover_passive_scope_start`. El estado
cerrado real pasa a probarse aparte.

| Parche suplementario | Contenido |
|---|---|
| `tests-fixtures.patch` | `case` (`test_rover_demo_target`, usado también por `diagnostic`, `image_recreate` y `log_paths`) y `live` (`test_rover_demo_control`) fijan `PASSIVE_SCOPE_POLICY_ENABLED=True` con `monkeypatch`, con un comentario. Ninguna aserción cambia |
| `tests-closed-routes.patch` | archivo nuevo `tests/test_rover_policy_closed_blocks_routes.py` (8 pruebas), que **lee el valor publicado** |

Las 8 pruebas de `tests-closed-routes.patch` comprueban:

- el valor publicado es `False`;
- un START pasivo completo y válido se rechaza (`promotion gate is disabled`) sin backend, reclamación ni sesión;
- una sesión abierta **antes** del cierre aún puede hacer su STOP: el cierre no la deja colgada;
- `prepare('create'|'start'|'recreate')` de la demo se rechaza sin efectos en Docker;
- una concesión de demo preparada con `True` queda anulada al cerrar la política;
- las barreras de movimiento (`validate_live`) y de `GUID_TIMEOUT` (`fence`) se niegan.

## 3. Alcance exacto si se aprueba

| Archivo | Antes | Después | Cambio |
|---|---|---|---|
| `tools/simulation_lifecycle.py` | `61c3a65e…` | `af8d7214…` | `PASSIVE_SCOPE_POLICY_ENABLED = True` → `False` (1 línea) |
| `tests/test_rover_demo_target.py` | `f3b4d236…` | `cc55c9b2…` | sellado: `(False,False,False)` y `test_demo_operations_refuse_while_the_passive_policy_is_closed`; suplementario: fixture `case` explícita |
| `tests/test_rover_demo_control.py` | `c254fc5a…` | `981373c8…` | fixture `live` explícita (2 líneas) |
| `tests/test_rover_policy_closed_blocks_routes.py` | — | `9a1af5a7…` | nuevo |
| `evaluation/rover_passive_demotion_2026_11_28/` | — | nuevo | registro de la aplicación con `SHA256SUMS` |

**No cambia nada más.** En particular, siguen igual:

- `test_passive_stop_concurrency` y `test_recovery_environment`: pasan sin cambios;
- las 28 pruebas de `test_rover_policy_true_requires_session`: fuerzan `True` y siguen pasando;
- el prototipo `tools/signed_policy_authorization.py`: experimental, sin conectar a ninguna ruta de vuelo ni de movimiento;
- todas las evidencias y sellos de noviembre.

## 4. Estado operativo comprobado (28/11, solo lectura)

- **Contenedores:** `tfg-ardupilot-gazebo` parado (`Exited (255)`, hace 42 h); `tfg-rover-demo-20261124` parado (`Exited (143)`, hace 2 días).
- **Procesos:** ninguno de SITL, Gazebo, MAVProxy ni del trabajador del rover.
- **Reservas:**
  - no hay `lifecycle.json` en ningún checkout;
  - `restriction(v1/v2/v3)`, `sequence_restriction()` e `infrastructure_restriction()` devuelven `None`.
- **Sesiones pasivas:** las 3 están cerradas (`CLOSED_INCOMPLETE`).
- **Registros de operación:**
  - demo: 30/30 `FINISHED`;
  - ruta original: 92 `FINISHED` y 8 `UNCONFIRMED` históricos. Sus sesiones están cerradas y no tienen ninguna reserva activa.
- **Demo:** no queda ninguna restauración de `GUID_TIMEOUT` pendiente (`restoration-owed.json` no existe). El último cierre es `f47a70d4`, `CLOSED_INCOMPLETE`.

**Consecuencia que hay que aceptar:** con `False` también se niegan las herramientas de cierre de la demo
(`close_unconfirmed` y `close_incident`, que llaman a `policies()`) y `rover_post_reboot_close`, que exige `True/False/False`.
Hoy no hay nada pendiente de cerrar, pero si apareciera un arrendamiento de la demo sin cerrar, se necesitaría una nueva
promoción revisada para cerrarlo por esas herramientas. Es un bloqueo hacia el lado seguro.

## 5. Resultado del ensayo completo

Clon local nuevo de `3064b66bb`, con la rama local `main`, la propuesta sellada y los dos parches suplementarios:
**6178 pasan, 812 omitidas, 0 fallos** (21 min 57 s). Salida: `/home/joelm/TFG/test_runs/demotion_rehearsal_full_clean_20261128.txt`. Antes de la democión, la misma batería daba 2 fallos: los de la política.

## 6. Procedimiento de aplicación

Cada paso solo se da tras la aprobación explícita:

1. Volver a comprobar el estado operativo del §4 y que el worktree esté limpio.
2. `sha256sum -c` de la propuesta sellada y de esta carpeta.
3. `git apply --check` y aplicar, en este orden:
   1. `source.patch` y `tests.patch` (sellados);
   2. `tests-fixtures.patch` y `tests-closed-routes.patch`.
4. Verificar los hashes de «Después» del §3 y la comprobación del AST.
5. Crear `evaluation/rover_passive_demotion_2026_11_28/` con:
   - la declaración y la aprobación;
   - los hashes antes y después;
   - el `git status` de antes y de después;
   - el estado operativo;
   - los resultados de las pruebas;
   - y sellarla con su `SHA256SUMS`.
6. Pruebas:
   - las del §3;
   - la batería completa en un clon limpio, con objetivo de 0 fallos;
   - los `SHA256SUMS` de `evaluation/` y de staging, sin cambios.
7. Commit local en `integration/multivehicle-staging-candidate`. Sin push ni merge, y sin reescribir el historial.
8. Rollback: solo mediante una nueva promoción, con una petición firmada (`tools/signed_policy_authorization.py`, si se adopta) y su propio registro.

**Si el control de permisos del entorno rechaza la edición, no se insiste ni se busca otra vía.** En ese caso, Joel
aplica los parches con los comandos del paso 3 y se continúa desde el paso 4.

## 7. Autorización que requiere el procedimiento protegido

Dos líneas, escritas por Joel:

```
AUTHORIZE_POLICY_DEMOTION joelm 5b03976604c86def6f64150623077461acaab52d33027f9dbf5070775d8ee773
APPROVE_DEMOTION_FINAL_REVIEW joelm <sha256 del SHA256SUMS de esta carpeta>
```

- **La primera** es la frase fijada en el `request.json` sellado y se refiere a `source.patch`.
- **La segunda** aprueba esta revisión y los dos parches suplementarios.

Las dos son declaraciones no autenticadas: como se analizó en `docs/passive-policy-trust-boundary-review-2026-11-28.md`,
cualquiera podría construirlas. Para una **restricción** se acepta según la regla propuesta (cerrar no debilita la
seguridad). La aprobación cuenta porque Joel la da en la conversación, no porque la frase lo demuestre.
