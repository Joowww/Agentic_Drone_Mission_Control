# `PASSIVE_SCOPE_POLICY_ENABLED`: qué garantiza y qué contrato reflejan las tres pruebas (28/11/2026)

**Decisión vigente de Joel (28/11):** la política sigue en `True` y la promoción sellada del 21/11 se conserva íntegra.
La democión a `False` queda archivada como alternativa, sin aplicar.

**Estado:** `tools/simulation_lifecycle.py` no se ha tocado; su SHA-256 sigue siendo `61c3a65e…`. No se ha modificado
ninguna evidencia ni ningún sello.

## 1. Qué garantiza `True` y qué lo impide todo lo demás

`True` es **una condición necesaria, no una autorización**. El valor solo aparece en dos sitios.

**Ruta original** (`run_lifecycle('start', profile='rover_only')`, `tools/simulation_lifecycle.py:712`). Con `False`
se rechaza antes de tocar el backend o las reservas. Con `True`, la petición solo pasa a los controles siguientes, y
todos son independientes de la política:

| Control | Dónde | Qué impide |
|---|---|---|
| alcance, hash y declaración obligatorios | `run_lifecycle` | arrancar sin sesión |
| mutex del SO `v1.execution.lock` y `registry.lock` | `run_lifecycle` | dos ciclos de vida a la vez |
| `protected_session_state()` | `run_lifecycle` | abrir con otra sesión pasiva o de diagnóstico abierta o incierta |
| comprobación previa reciente (`_fresh_passive_precheck`) e identidad del arranque del host | `run_lifecycle` | usar un entorno cambiado o desconocido |
| `validate_scope`: campos exactos, hash canónico, perfil, vehículo, arranque del host, ejecución del contenedor, operaciones permitidas y prohibidas, `single_use`, vigencia ≤ 60 s y declaración exacta `AUTHORIZE_PASSIVE_ROVER_SESSION <operador> <sha256>` | `tools/rover_passive_scope.py` | reutilizar, alterar, caducar o mezclar alcances |
| `consume_once`: reclamación atómica por hash; si la persistencia falla, la reclamación bloquea | `tools/rover_passive_scope.py` | volver a usar una declaración |
| directorio de propietario exclusivo | `run_lifecycle` | repetir la ejecución tras un cierre |
| STOP solo del mismo propietario | `run_lifecycle` | que otro cierre la sesión |
| movimiento: `ARM`, `GUIDED`, `CMD_VEL`, `MOVE`, `WRITE_PARAMETER`, `ACTIVATE_POLICY`… en `PROHIBITED_OPERATIONS`; `SITL_TRIAL_POLICY_ENABLED = False` y `OPERATIONAL_ROVER_ENABLED = False` | alcance y fuentes | cualquier movimiento en la ruta original |

**Ruta de la demo aislada** (`target_container='tfg-rover-demo-20261124'`). No pasa por la puerta de la línea 712.
Cada operación llama a `rover_demo_target.policies()`, que exige exactamente `True/False/False`:

- en `snapshot()`, bajo los mutex;
- en el cierre;
- en `rover_demo_control.validate_live`;
- en `rover_guid_timeout.fence`.

Además se exige, con independencia de la política:

- un alcance `tfg.rover-demo-lifecycle/1` con `movement_authorized: false`;
- la declaración exacta `AUTHORIZE_ROVER_DEMO_<ACCIÓN> <operador> <sha256>`;
- el mismo arranque del host;
- la vigencia (monotónica y de reloj);
- el estado protegido global y la identidad, generación y aislamiento del contenedor;
- una reclamación exclusiva por propietario.

Para mover o cambiar parámetros hacen falta, además, las declaraciones propias de cada START (control, parada,
restauración, `GUID_TIMEOUT`) y un arrendamiento `EXECUTING` del mismo proceso.

### Hechos que conviene tener presentes (no son fallos del código)

- **Las declaraciones no están autenticadas.** El alcance fija `authorization_basis: OPERATOR_DECLARED_NOT_AUTHENTICATED`. La frase se deriva del alcance, así que cualquier proceso con acceso local puede construirla. Confirma la intención del operador, pero no es una firma. El checkpoint del 07/11 ya pedía decidir la «separate approver identity/revocation».
- **En la ruta de la demo, `True` es requisito de sus ensayos de movimiento.** Esos ensayos exigen `SITL_TRIAL_POLICY_ENABLED = False`, porque esa política gobierna la otra ruta, y se controlan con sus propias declaraciones por START. Por eso «política pasiva» describe la ruta original, pero no la demo.
- **La vigencia es distinta en cada ruta:** 60 s en la original (`MAX_SCOPE_AGE_S`) y 3600 s en la demo (`TTL`). La ventana de ejecución de la demo sigue limitada a 300 s por START.

## 2. Las tres pruebas: contrato y origen

| Prueba | Exige | Origen (evidencia sellada) | Qué contrato refleja |
|---|---|---|---|
| `test_recovery_environment::test_prepare_is_independent_one_shot_and_preserves_history` | antes: `not PASSIVE_SCOPE_POLICY_ENABLED` | escrita en la preparación de recuperación del 21/11. El archivo estaba sin seguimiento en `rover_passive_promotion_…/git-status-before.txt` antes de la promoción de las 10:41Z, y el manifiesto de `rover_recovery_prepare_2026_11_21` registra la política en `False` | el del módulo, que no lee ni escribe la política (`tools/recovery_environment.py` no la menciona). La aserción comprobaba el estado global del momento, no el módulo |
| `test_passive_stop_concurrency::test_policies_stay_closed_in_the_shipped_sources` | `= False` en las tres fuentes | `c1cba6b40`, 11/11 | el **documentado**: checkpoint del 07/11 («keep gate false until the approved changes are installed and verified») y `docs/integrated-architecture.md` §2.4 |
| `test_rover_demo_target::test_production_policies_remain_closed` | `(True, False, False)` | demo del 22–25/11, después de la promoción | el **aplicado**, y coincide con lo que el código exige en `policies()` |

## 3. Clasificación

| Tipo | Pruebas |
|---|---|
| **Estado global** (fijan un valor del repositorio) | `test_policies_stay_closed_in_the_shipped_sources` y `test_production_policies_remain_closed`. Las dos son además **pruebas de seguridad**: detectan una edición no revisada de la política |
| **Transición** (un efecto, o la falta de él) | `test_prepare_is_independent…`, que comprueba que la preparación no activa nada; `test_rover_passive_scope_start` (cerrada por defecto, consumo exacto, repetición) |
| **Seguridad funcional** (rechazo sin sesión válida) | `test_rover_passive_scope`, `test_rover_passive_scope_start`, `test_permission_scope_generation_and_global_policy_are_required` y las nuevas de `test_rover_policy_true_requires_session` |

El fallo de `test_prepare_is_independent…` venía de mezclar dos tipos: era una prueba de transición escrita como
prueba de estado global.

## 4. Correcciones

| Prueba | Decisión | Justificación |
|---|---|---|
| `test_recovery_environment` | **corregida** (5 líneas) | el contrato del módulo es la independencia (README de `rover_recovery_prepare_2026_11_21`: «independiente de START y sesiones pasivas»). La aserción compara ahora la política y los bytes de `tools/simulation_lifecycle.py` antes y después de preparar: falla si la preparación cambiara la política, con cualquier valor. El hecho histórico (`False` aquel día) sigue en su manifiesto sellado |
| `test_policies_stay_closed_in_the_shipped_sources` | **no se cambia: bloqueo para decisión explícita** | hay una contradicción real (abajo). Cambiarla a `True` sería validar una aprobación que la evidencia no permite atribuir |
| `test_production_policies_remain_closed` | sin cambios | es coherente con el estado aplicado y con el código. Solo cambia si se aplica la democión (`tests.patch` archivado) |

### La contradicción real

El procedimiento documentado exige que la aprobación de una promoción sea **atribuible**. El checkpoint del 07/11 dice
«Abort review/promotion if … approval is not independently attributable or revocable».

La promoción del 21/11 está registrada y sellada: petición, parche, AST y hashes antes y después verificados. Pero:

- su `promotion.json` no tiene campo de autorización;
- la evidencia solo contiene declaraciones de sesión.

Mientras esa aprobación no se pueda atribuir, el repositorio tiene dos contratos documentados incompatibles. **No es una
vulnerabilidad del código**: la sección 5 demuestra que `True` no abre nada sin sesión. Es un hueco de procedencia, y
solo lo cierra una decisión de Joel:

- **A. Ratificar** (`docs/proposals/passive-policy-promotion-ratification-2026-11-28/`). Se registra la declaración
  `RATIFY_POLICY_PROMOTION joelm eacd9865…`, que se refiere a `promotion.json` por su hash, y la prueba de las fuentes
  acepta `True` solo con esa procedencia sellada. La política no cambia.
- **B. Democión** (`docs/proposals/passive-policy-default-closed-2026-11-28/`, archivada). Vuelve a `False`; queda
  bloqueada toda la demo del rover hasta una nueva promoción revisada.

Las dos están preparadas y aplican limpias (`git apply --check`). No se ha aplicado ninguna.

## 5. Pruebas negativas nuevas: `tests/test_rover_policy_true_requires_session.py` (27)

La política se fuerza a `True` dentro de cada prueba, así que el resultado no depende del valor publicado: siguen
siendo válidas tras una democión. Todo lo externo es simulado (backend, Docker, comprobación previa); no se arranca
nada real.

**Ruta original:**

- **Sin sesión:** falta el alcance, el hash, la declaración o todo.
- **Vinculación al alcance:**
  - la declaración de otro alcance, o el hash de otro, se rechaza;
  - la declaración de otro operador, en minúsculas o con otro prefijo, se rechaza;
  - el alcance no vale para `two_drones_rover` ni para `two_drones`, ni para `restart` ni como alcance de un STOP;
  - añadir `ARM`, `GUIDED`, `CMD_VEL`, `MOVE` o `ACTIVATE_POLICY` lo invalida aunque se vuelva a declarar.
- **Expiración:** un alcance de hace más de 60 s se rechaza con `SCOPE_EXPIRED_OR_STALE`, aunque la comprobación previa sea reciente.
- **Otro arranque del host:** se rechaza con `HOST_BOOT_MISMATCH`.
- **Reutilización:** tras un START y su STOP correctos, el mismo alcance y la misma declaración no vuelven a abrir («no replay»), y el STOP repetido también se rechaza.
- **STOP sin propietario o con uno ajeno:** se rechaza.

En todos los casos se comprueba que no hubo ninguna llamada al backend, ninguna reclamación, ningún registro de sesión
ni ningún arrendamiento.

**Ruta de la demo:**

- **Sin alcance o sin declaración:** `create`, `start`, `stop` y `recreate` se rechazan.
- **Vinculación a la acción:** la declaración de `create` no vale para `start`, ni al revés, ni con la acción cambiada.
- **Expiración:** caducidad monotónica y de reloj.
- **Otro arranque del host:** se rechaza.
- **Un solo uso:** la repetición se rechaza. Incluso quitando la precondición de carpeta nueva, la reclamación exclusiva del propietario la sigue bloqueando, y `compose` se ejecuta una sola vez.
- **Sin sesión abierta:** las barreras de movimiento (`validate_live`) y de `GUID_TIMEOUT` (`fence`) se niegan.

En ninguno de los casos de rechazo hay efectos en Docker.

## 6. Resultado

**Respuesta:** de los dos fallos, uno era una expectativa histórica obsoleta (`test_recovery_environment`), ya
corregida con justificación. El otro (`test_passive_stop_concurrency`) no indica una vulnerabilidad, pero sí una
contradicción real de procedencia en el contrato de seguridad. Queda bloqueado hasta que Joel elija A o B.

**Pruebas pendientes:** las de la opción elegida, que se enumeran en su carpeta, y la batería completa en un clon
limpio después de aplicarla.
