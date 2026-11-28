# Frontera de confianza con `PASSIVE_SCOPE_POLICY_ENABLED=True` (28/11/2026)

**Decisión vigente de Joel: opción C.** La política se mantiene en `True`, sin ratificación ni democión, y el
conflicto contractual sigue abierto y explícito.

**Estado:**
- `tools/simulation_lifecycle.py` sigue en `61c3a65e…`;
- no se ha modificado ninguna evidencia, procedimiento protegido ni propuesta;
- no se ha ejecutado ninguna operación del rover.

Esta revisión es focalizada: solo responde a qué puede hacer un proceso local y qué decisión conviene tomar.

## 1. Qué puede hacer un proceso local sin autorización legítima

El proceso de referencia corre como el usuario `joelm`, que pertenece a los grupos `docker`, `sudo` y `dialout`. Es el
mismo usuario que ejecuta las herramientas del proyecto, incluidas las automatizadas.

| Vía | ¿Lo para el sistema? | Por qué |
|---|---|---|
| **A. Por la API protegida** (`run_lifecycle`, `rover_demo_session`) **sin construir una declaración** | **Sí** | las 28 pruebas de `tests/test_rover_policy_true_requires_session.py`: sin sesión, con alcance ajeno, caducado, de otro arranque o ya usado, no hay ningún efecto |
| **B. Por la API, construyendo él mismo la declaración** | **No** | `rover_passive_scope.build_scope` / `prepare_current` y `rover_demo_target.prepare()` / `rover_demo_session prepare-*` **devuelven la frase exacta** que hay que presentar. Basta con prepararla y consumirla. Lo que sí sigue frenando es todo lo que no depende de la persona: comprobación previa reciente, arranque del host, identidad y estado del contenedor, mutex, un solo uso y prohibiciones de movimiento del alcance |
| **C. Fuera de la API** | **No** (ningún control del repositorio lo impide) | puede editar la fuente de la política, borrar reclamaciones y registros, ignorar los `flock` (que son consultivos), usar `docker exec`/`run` sobre cualquier contenedor (el grupo `docker` equivale a root) o hablar MAVLink o ROS directamente con un SITL en marcha |

**Riesgo residual real:**

- **Físico: ninguno por esta vía.**
  - Todo es SITL.
  - El contenedor de la demo no tiene dispositivos, puertos ni privilegios, y su red es `internal`. `metadata()` lo comprueba en vivo.
  - El grupo `dialout` permitiría abrir un puerto serie si se conectara una controladora real, pero ninguna ruta del proyecto lo usa y la norma es no operar hardware.
- **Integridad de la evidencia y del protocolo:** sí. Un proceso del mismo usuario puede generar una sesión «autorizada» que nadie aprobó. También puede alterar registros sin sellar.

`True` no amplía la vía C, que existe con cualquier valor. Solo amplía la vía B: con `False`, la ruta original y toda la
demo se niegan antes de cualquier preparación útil.

## 2. Declaraciones: tres cosas distintas

| Propiedad | ¿La da la frase actual `<PREFIJO> <operador> <sha256>`? |
|---|---|
| **Conocimiento del alcance** (quien la presenta ha visto exactamente este alcance) | **Sí.** El hash vincula la frase a un alcance concreto y la invalida si cambia un byte |
| **Identidad del operador** | **No.** `operator_id` es texto libre (`'joelm'` en la demo, `'uid:1000'` en la ruta original) y nada lo compara con una identidad del sistema. El propio alcance lo declara: `authorization_basis: OPERATOR_DECLARED_NOT_AUTHENTICATED` |
| **Autorización verificable** (un tercero puede comprobar después que esa persona aprobó) | **No.** La frase es una función pública del alcance; quien la tenga en un registro no prueba quién la escribió |

La frase sirve para confirmar una intención y para que la evidencia sea coherente, pero no es una firma. El checkpoint del
07/11 ya lo decía: el protocolo «no se ofrece como autenticado» hasta tener un aprobador con identidad separada.

## 3. ¿Funcionan las barreras?

| Barrera | Frente a un error o una sesión concurrente por la API | Frente a un proceso hostil del mismo usuario |
|---|---|---|
| Mutex del SO (`flock` sobre `missions/generated/vehicle_locks`) | **Sí**: dos ciclos de vida del mismo checkout se excluyen (prueba existente con otro proceso real) | No: es consultivo y está en un directorio que el mismo usuario puede escribir |
| **Ámbito de los mutex y reclamaciones** | **Solo dentro del checkout.** `LOCK_ROOT` cuelga del checkout, y hay 10 checkouts del repositorio en esta máquina. Mitigación parcial: la comprobación previa observa procesos y sesiones del host y del contenedor, y Docker impone nombres de contenedor únicos | — |
| Propiedad exclusiva (directorio del propietario, `mkdir` exclusivo) | **Sí** | No: se puede borrar |
| Un solo uso (`consume_once`, `O_EXCL`; en la demo, la reclamación más el estado del contenedor) | **Sí**, en las dos rutas. Además, en la demo la concesión queda **anulada en cuanto cambia el estado de Docker**, aunque se pierda la reclamación (prueba nueva) | Parcial: la vigencia y el estado del contenedor siguen frenando una repetición tardía |
| Movimiento, ruta original | **Sí**: operaciones prohibidas en el alcance; `SITL_TRIAL_POLICY_ENABLED` y `OPERATIONAL_ROVER_ENABLED` en `False` | No (vía C) |
| Movimiento, demo | **Sí, pero por otra vía**: siete declaraciones propias por START, arrendamiento `EXECUTING` del mismo proceso, contrato de 1 m y 0,10 m/s, ventana de 300 s y restauración de `GUID_TIMEOUT` | No (vía B o C) |

Una contradicción documental menor: el README de `simulation/ros2_gazebo/demo_20261124/` dice que el movimiento sigue
«bloqueado por las políticas False». El código posterior (25/11) permite el movimiento en la demo mediante sus
declaraciones, y exige precisamente que esas políticas sigan en `False`. No lo he modificado.

## 4. ¿Por qué 3600 s en la demo y 60 s en la ruta original?

Ningún documento da el motivo. El README de la demo solo dice «Los permisos caducan en una hora». Lo que sí
muestra el código:

- **Ruta original (60 s):** el alcance incorpora una **observación previa** (`precheck`) y su vigencia es la edad
  máxima de esa observación (`MAX_SCOPE_AGE_S`). Se pensó para un único START pasivo inmediato.
- **Demo (3600 s):** la petición se prepara, el operador revisa y copia entre tres y siete declaraciones, y se ejecuta
  después. Una ventana corta haría fracasar el flujo manual. A cambio, al consumirla, **todo se vuelve a observar
  bajo los mutex**: identidad, generación, estado completo de Docker, configuración, hashes de las fuentes, estado
  protegido global, arranque del host y reloj monotónico. Cualquier diferencia anula la concesión.

La hora de la demo ensancha la ventana en la que una concesión preparada pero no usada es válida. Las comprobaciones de
estado reducen el riesgo de repetición, pero no el de uso indebido (vía B). No se han cambiado las vigencias.

## 5. Garantías separadas por ruta

| | Ruta original (`tfg-ardupilot-gazebo`) | Demo aislada (`tfg-rover-demo-20261124`) |
|---|---|---|
| Papel de `True` | permite que un START pasivo llegue a los controles | requisito de **toda** operación de la demo, incluido el movimiento |
| Vigencia | 60 s | 3600 s, con nueva observación completa al consumir |
| Qué se puede hacer como máximo | sesión pasiva: observar, leer parámetros y STOP; nada de movimiento | crear o recrear el contenedor; START pasivo; cambio de `GUID_TIMEOUT` 3→2→3; ruta de 1 m a 0,10 m/s |
| Aislamiento de red | el del contenedor original (no se revisa aquí) | red `internal`, `ROS_LOCALHOST_ONLY=1`, dominio 87, sin puertos ni dispositivos, `cap_drop: ALL`, raíz de solo lectura |
| Un solo uso | reclamación por hash y directorio del propietario | directorio del propietario, más el estado de Docker |

## 6. Pruebas nuevas, solo donde faltaba cobertura

- **`test_policy_true_demo_grant_is_void_once_the_live_container_state_changes`:** si cambia el estado de Docker, la concesión START de la demo queda sin efecto, aunque la reclamación de un solo uso no exista. Esto no estaba cubierto.
- **`tests/test_signed_policy_authorization.py`** (7): pruebas del prototipo del apartado 8, con claves efímeras.

No he añadido pruebas para la vía B ni la C, porque probarían que no hay protección, no una propiedad.

## 7. ¿Qué sería la ratificación propuesta?

La propuesta archivada (`passive-policy-promotion-ratification-2026-11-28`) pediría la frase
`RATIFY_POLICY_PROMOTION joelm <sha256 de promotion.json>` con fecha del 28/11.

- **No puede acreditar la autorización del 21/11.** Una declaración escrita hoy no prueba qué se aprobó, ni quién, aquel día. Su README dice que «añade la pieza que falta», y eso se puede leer como una atribución retroactiva. No debe usarse con ese sentido.
- **Solo podría ser una autorización nueva para mantener `True` desde el 28/11.** Pero tendría la misma debilidad que las demás: se construye a partir de un hash público, así que cualquier proceso local podría escribirla.

Si se elige ratificar, habría que reformularla: «mantener `True` desde el 28/11, con firma verificable; el 21/11 queda
como *aplicada, aprobación no atribuible*». Esa propuesta está sellada y no la he editado. Haría falta una versión nueva.

## 8. Mecanismo atribuible y verificable para futuras promociones

Prototipo **no conectado a ninguna ruta**: `tools/signed_policy_authorization.py`.

1. **Petición canónica:** commit, archivos con sus hashes antes y después, hash del parche, valores resultantes de las políticas, emisión, caducidad (máximo 24 h), nonce y operador.
2. **Firma de Joel** con OpenSSH: `ssh-keygen -Y sign -n tfg-policy-promotion`. La clave no debe poder usarla la cuenta automatizada: o una llave de hardware con pulsación (`ed25519-sk`), o una clave con frase de paso que no esté cargada en ningún agente.
3. **Verificación** con `ssh-keygen -Y verify` contra `allowed_signers`. Se comprueban la identidad, el espacio de nombres, el contenido canónico y la ventana de validez, y el nonce se consume una sola vez.
4. **Raíz de confianza fuera del alcance de escritura de la automatización.** Joel debe comprobar `allowed_signers` y el verificador desde una copia propia, en un checkout limpio, en el momento de la revisión.

Las pruebas lo confirman:

| Caso | Resultado |
|---|---|
| firma válida | se verifica una vez |
| repetición del nonce | se rechaza |
| la frase actual, construida con el hash | no vale |
| otra clave, otra identidad u otro espacio de nombres | se rechaza |
| un byte cambiado en la petición | se rechaza |
| fuera de la ventana o con vigencia excesiva | se rechaza |

**Lo que no resuelve:** un proceso del mismo usuario sigue pudiendo editar la política (vía C). La firma aporta
**atribución y detección de manipulación**, que es lo que le falta a la promoción del 21/11. No crea un aislamiento que
no existe. El aislamiento real sería el aprobador con otro UID, diseñado el 07/11 y sin implementar.

**Regla propuesta:**
- **abrir** una puerta exige una petición firmada;
- **cerrarla** (democión) basta con una declaración registrada, porque restringir nunca debilita la seguridad.

## Conclusión técnica

- **Riesgo residual de seguir con `True`:**
  - **Físico:** nulo.
  - **De integridad:** limitado pero real. Cualquier proceso local con el usuario `joelm` puede preparar y consumir una sesión de la demo del rover, movimiento simulado incluido, sin que nadie la apruebe, y la evidencia la mostraría como «declarada por joelm».
  - Con `False`, esa vía (B) se cierra. La vía C queda igual con cualquier valor.
- **Nada de lo que el TFG necesita ahora depende de `True`:**
  - el multivehículo SITL nativo no lo usa;
  - el hito del rover ya está cerrado y sellado (25–26/11);
  - el guion para profesores (`docs/DEMO_PROFESORES.md`) muestra el rover desde la evidencia, sin una sesión en vivo.

**Decisión recomendada:**

1. **Aplicar la democión archivada (B).** Es una restricción, así que la declaración registrada basta, y deja la
   evidencia del 21–26/11 intacta.
2. **No ratificar con la frase.** No acreditaría el 21/11 y no añadiría verificabilidad.
3. **Si más adelante hace falta otra sesión del rover, volver a promover** con una petición firmada (apartado 8), como
   autorización nueva y con su propia fecha.

**Mientras se decide, en C:**
- no preparar ni consumir sesiones del rover;
- cada una seguiría necesitando una declaración nueva tuya, y ahora sabemos que esa declaración por sí sola no
  acredita que la diste tú.
