# Paquete del rover pendiente de revisión: análisis para su revisión formal (09/11/2026, actualizado el 10/11/2026)

Documento de trabajo para revisar el paquete del rover del 07/11/2026 que la rama de integración conserva sin
promover. No es una revisión ni una aprobación: describe su estado, las incidencias que causaba y los cambios exactos
que necesitaría una revisión formal nueva. Los registros de la revisión anterior (`docs/checkpoints/2026-11-07-rover-*`)
no se modifican.

## 1. Identidad del paquete

| Elemento | Valor |
| --- | --- |
| Base | `2e206f1fa4c0c6db056adac4a3fcaaa0835e47f1` (`feature/rover-sitl-first-motion`) |
| Archivos del paquete | 27 (código, scripts y esquemas: 14; pruebas: 13) |
| Manifiesto de revisión | `docs/checkpoints/2026-11-07-rover-protected-review-current-hashes.json` (SHA-256 `de36542f…`) |
| Parche de revisión | `docs/checkpoints/2026-11-07-rover-protected-review-current.patch` (SHA-256 `8a0d8ee5…`) |
| Conservación en la rama | commit `29220de2c`, idéntico byte a byte a la copia de seguridad previa a la integración |
| Fuera del manifiesto | `tests/test_rover_mission_payload.py` (modificado, sin hash registrado), `tests/test_stop_backend_boundary.py` y `tests/test_stop_close_modes.py` (nuevas, 10/11) |

## 2. Estado en la rama de integración

- **23 de 27** archivos coinciden con el estado registrado en el manifiesto (`worktree_sha256`).
- Las 4 diferencias:
  - `simulation/ros2_gazebo/scripts/stop_sim_backend.sh`: correcciones del 10/11 (§2.1 y §2.2); no es uno de los
    lectores fijos de `present_recovery.reader_hashes()`;
  - `tools/simulation_lifecycle.py`: modos de cierre excluyentes del 10/11 (§2.2); tampoco es un lector fijo;
  - dos pruebas adaptadas durante la integración, sin cambiar sus aserciones:
  `tests/test_rover_bridge_contract.py` (antes con otro nombre; lee el puente fijado `8fed7dc39` de este repositorio y
  restaura `sys.modules`) y `tests/test_rover_payload_executor_adapter.py` (registra los módulos fijados con
  `monkeypatch`).
- Los scripts de simulación `sim_processes.py` y `start_sim_backend.sh` están en su versión de `2e206f1fa`, como
  registra el manifiesto; `stop_sim_backend.sh` parte de esa versión con las correcciones del §2.1 y el §2.2. Las
  versiones propuestas de los tres figuran solo como `proposed_after_sha256` y el checkpoint dice que quedan sin
  aplicar hasta la revisión. Se habían aplicado el 07/11 a las 17:07, después del checkpoint; la
  rama los devolvió al estado registrado en el commit `4f042518c`. Los bytes propuestos siguen en el parche de revisión
  y en `29220de2c`.

### 2.1 STOP pasivo y estados desconocidos (10/11/2026)

La auditoría independiente del 10/11 reprodujo que un cierre pasivo ordinario llegaba al lector de procesos con un
descriptor de cierre vacío y fallaba en `json.loads("")` antes de inventariar (un fallo de cierre, sin señales
indebidas). Causa: el ciclo de vida pasa la valla de arranque y los identificadores de la sesión pasiva sin
descriptor, y con los lectores fijos actuales el START no marca los procesos de la sesión, así que su propiedad no se
puede verificar.

Corrección en `stop_sim_backend.sh`, sin tocar los lectores fijos ni reaplicar la propuesta:

- un cierre pasivo se rechaza antes de cualquier llamada a Docker (código 3, `PASSIVE_STOP_OWNERSHIP_UNVERIFIABLE`);
  el ciclo de vida lo registra como no confirmado y mantiene las restricciones;
- una valla de arranque sin descriptor se rechaza igual (`CLOSE_DESCRIPTOR_MISSING`);
- un `docker inspect` fallido o con un valor inesperado es UNKNOWN (código 1), no «contenedor parado».

Pruebas: `tests/test_stop_backend_boundary.py` ejecuta el script real con un doble de Docker que registra cada llamada
(cierre pasivo, descriptor ausente, inspección fallida, contenedor parado, STOP correcto y fallido) y comprueba en el
lector fijo que un descriptor vacío se rechaza antes de inventariar y que el STOP ordinario nunca señaliza procesos
ajenos. Seis de ellas fallaban con el script anterior.

**START pasivo.** Para `rover_only`, el START pasivo sigue sin marca de sesión y hace una parada general previa. Esa
lógica está en `start_sim_backend.sh`, lector fijo: no se ha cambiado y queda como bloqueo documentado
(`PASSIVE_SCOPE_POLICY_ENABLED=False`).

### 2.2 Modos de cierre excluyentes (10/11/2026, tras la revisión de `c41b846b8`)

**Problema detectado en la revisión independiente.** El lector fijo `sim_processes.shutdown` solo usa la selección exacta de una sesión (`select_session_owned`) cuando recibe el descriptor diagnóstico **y** su arranque. Con el descriptor solo, usa la selección general del proyecto (`select_owned`).
- **STOP sin arranque.** El ciclo de vida admitía un STOP ordinario con una sesión diagnóstica abierta y pasaba el descriptor sin arranque, porque `_backend` solo añadía el arranque para los cierres de START fallido y de ensayo en tierra. El lector elegía entonces procesos de dos sesiones distintas del proyecto.
- **Caso mixto.** El script aceptaba una marca pasiva junto con un descriptor.
- **Otro perfil.** El ciclo de vida admitía el STOP de otro perfil con una sesión pasiva abierta.

**Corrección.** No toca los lectores fijos. Cada STOP se clasifica en un único modo:

| Modo | Cuándo | Qué recibe el lector |
| --- | --- | --- |
| PASIVO | `rover_only` con el propietario de la única sesión pasiva STARTED | Nada: el script lo rechaza (código 3) aunque haya también un descriptor |
| DIAGNÓSTICO | Sesión diagnóstica abierta (no `CLOSED`) | Descriptor y arranque exactos, o nada |
| ORDINARIO | Ninguna sesión protegida abierta ni incierta | Ni descriptor, ni arranque, ni marca pasiva |

- **Diagnóstico ordinario.** Solo se admite con el perfil `two_drones_rover`. Además debe cumplir dos condiciones:
  - el registro de la sesión guarda la ejecución del contenedor (identidad, inicio y arranque), que el START diagnóstico registra ahora;
  - esa ejecución sigue siendo la actual y corresponde al descriptor.

  Una sesión abierta antes de este cambio no tiene la ejecución registrada y queda bloqueada para el cierre ordinario.
- **Cierres que se rechazan antes de crear ninguna reserva:**
  - un STOP de cualquier otro modo con una sesión pasiva abierta o incierta (OPENING, STARTED, STOPPING, UNCONFIRMED);
  - un STOP pasivo con una sesión diagnóstica abierta;
  - el cierre de un START ordinario con una sesión diagnóstica abierta.
- **Registros dudosos.** Un registro de sesión pasiva o diagnóstica que sea un enlace, del tipo incorrecto o ilegible es UNKNOWN y bloquea; nunca equivale a «no hay sesión».
- **Defensa en profundidad.** Pase lo que pase, ningún descriptor sale sin su arranque:
  - `_backend` lo impide antes de lanzar el subproceso;
  - el script lo rechaza antes de llamar a Docker (`CLOSE_BOOT_MISSING`), igual que una marca pasiva parcial.

**Pruebas.**
- `tests/test_stop_close_modes.py` (30) cubre la entrada pública y el lector fijo; 18 fallaban con `c41b846b8`.
- `tests/test_stop_backend_boundary.py` añade 6 casos del script; 5 fallaban.
- Ambas comprueban que no se llega al *backend*, al subproceso ni a Docker cuando el propietario es desconocido, ambiguo o incompatible.
- `tests/test_rover_diagnostic_selection.py` declara una ejecución `TEST_FIXTURE` y comprueba que la forma anterior (descriptor sin arranque) se rechaza.

### 2.3 Criterio central de admisión del STOP (10/11/2026, tras la revisión de `cd47f2ccc`)

**Causa.** La revisión de `cd47f2ccc` reprodujo dos estados desconocidos que se leían como ausencia de sesión:
- **Registro diagnóstico nulo.** Un registro que contenía `null` daba `None` en `json.loads`, el mismo valor que representaba «no existe».
- **Registro pasivo no enumerable.** `Path.glob()` suprime el `PermissionError` al enumerar, así que el registro pasivo devolvía una lista vacía con una sesión STARTED dentro.

En ambos casos un STOP ordinario llegaba al *backend*.

**Corrección.** No toca los lectores fijos. `protected_session_state()` en `tools/simulation_lifecycle.py` es el único punto de decisión para START, STOP y RESTART, y también para el cierre de un START fallido. Solo responde si ha leído **completas** las tres fuentes:
- el registro de sesiones pasivas, con cada registro válido;
- el registro de la sesión diagnóstica;
- el tipo de cada registro de *lock* (`lifecycle`, `reconciliation`, `sequence`, `v1`–`v3`); su contenido lo sigue validando `locks.restriction`.

Cualquier otro resultado lanza `ProtectedStateUnknown` antes del *lease* y del *backend*. Un STOP ordinario solo se admite cuando esa lectura muestra que no hay ninguna sesión protegida abierta. Un STOP dirigido necesita además el propietario y la identidad compatibles (§2.2).

| Lectura | Resultado |
| --- | --- |
| `lstat` → `FileNotFoundError` (registro o registro pasivo inexistente) | AUSENTE: legítimo |
| Objeto JSON válido con su esquema, identificador y estado conocidos | VÁLIDO: decide el modo de cierre |
| Contenido `null`, lista, texto, número, booleano, `{}`, vacío o JSON inválido | INVÁLIDO → BLOQUEADO |
| Objeto incompleto (sin descriptor o estado), estado desconocido, esquema o `session_id` distintos, descriptor que no supera su comprobación | INVÁLIDO → BLOQUEADO |
| Enlace (colgante o no), directorio, FIFO u otro tipo | INVÁLIDO → BLOQUEADO (un FIFO nunca se abre) |
| Error de permisos o de E/S al hacer `lstat`, abrir, leer o enumerar (`os.scandir`, nunca `glob`) | DESCONOCIDO → BLOQUEADO |
| Registro sustituido mientras se lee (inodo o mtime distintos) o directorio que cambia mientras se enumera | DESCONOCIDO → BLOQUEADO |
| Entrada inesperada en el registro pasivo (nombre no UUID canónico, temporal de una escritura interrumpida, archivo ajeno) | DESCONOCIDO → BLOQUEADO |
| Raíz de estado o de *locks* que es un enlace o no es un directorio | DESCONOCIDO → BLOQUEADO |
| Registro de *lock* que es un enlace (colgante o no) o no es un archivo regular | DESCONOCIDO → BLOQUEADO |

**Mismo criterio en las demás lecturas del STOP:**
- en el cierre de un START fallido (`_start_close_scope`, `completed_start_close`);
- en la exploración de procesos del anfitrión (`host_role_processes`): solo un proceso que termina mientras se lee se descarta; cualquier otro error de lectura bloquea;
- en `_read_passive_session`, que usan las fases pasivas.

**Pruebas.** `tests/test_stop_protected_state.py` (82 pruebas). Cada caso rechazado comprueba:
- resultado BLOQUEADO;
- cero llamadas al *backend* y a `subprocess`;
- cero señales (`os.kill` y `os.killpg` son dobles que fallan);
- registros protegidos sin cambios, sin *lease* ni directorio de operación creados.

Los casos legítimos comprueban que el STOP ordinario sigue funcionando sin sesiones protegidas. 21 de estas pruebas fallaban con `cd47f2ccc`, entre ellas los dos contraejemplos.

## 3. Las 74 incidencias que causaba el paquete

| Grupo | Pruebas | Causa | Estado | Tipo |
| --- | --- | --- | --- | --- |
| Sucesores de disposición (`test_rover_boot_recovery_successor`, `test_rover_consumer_successor`) y revisión de versión (`test_rover_disposition_version_review`) | 73 | `present_recovery.reader_hashes()` incluye `simulation/ros2_gazebo/scripts/sim_processes.py` y `start_sim_backend.sh`. `historical_disposition` solo admite revisar los pines `historical_disposition.py` y `simulation_profiles.py` (y el lector de recursos con una transición verificada); los lectores de procesos y del *backend* quedan fijos y cualquier cambio exige una autorización exacta nueva. Con los scripts aplicados, todo sucesor queda `BLOCKED` («Incompatible successor reader versions/pins»), que es el comportamiento de seguridad previsto | Resuelto al devolver los scripts al estado registrado; con ellos sin aplicar pasan las 106 pruebas de esos tres archivos | Revisión de contrato |
| Listas de la imagen (`test_agri_scenario_flow`) | 1 | `simulation_lifecycle.py` del paquete importa `rover_passive_scope`, `rover_passive_phases`, `rover_parameter_correlation` y `rover_stationarity`; las listas generadas de las imágenes `app` y `planner` los excluían y una imagen construida no habría podido importar el ciclo de vida | Resuelto: listas regeneradas con `python -m tools.agri_scenario_distribution dockerignore` (commit `d0e2a165f`) | Actualización legítima de un artefacto generado |

## 4. Cambios que necesita una revisión formal nueva

1. **Corregir y aplicar los scripts de simulación.** La propuesta no está lista para reaplicarse tal cual:
   - en el `start_sim_backend.sh` propuesto, la comprobación de ausencia de procesos de `rover_only` va seguida de una
     parada incondicional, y los demás perfiles recibirían dos paradas;
   - en el `sim_processes.py` propuesto, `shutdown` sigue seleccionando con `select_owned` cuando no hay descriptor
     diagnóstico, y el camino pasivo hereda el análisis del descriptor vacío;
   - el STOP pasivo debe separar el cierre diagnóstico del cierre de sesión e integrar el rechazo del §2.1.

   Antes de reaplicarla hay que probar en la frontera shell–proceso, con dobles: procesos ajenos, PID reciclado,
   sesión o arranque incorrectos, inventario incompleto, *timeout* y fallo de STOP.
   Además, `sim_processes.py` y `start_sim_backend.sh` forman parte del conjunto de lectores fijos.
   La revisión debe decidir una de estas vías y registrarla:
   - cerrar antes las disposiciones históricas pendientes, de modo que ningún sucesor necesite los lectores
     antiguos; o
   - definir una transición verificada para estos lectores, análoga a la del lector de recursos
     (`_verified_resource_reader_transition`): hashes de origen y destino, motivo y autorización exacta.
   En ambos casos, tras aplicarlos, deben volver a pasar las pruebas de sucesores con la vía elegida.
2. **Lector del 04/11.** El checkpoint registra que la revisión del lector preparada el 04/11 sigue
   `PREPARED_FOR_REVIEW_NOT_AUTHORIZED_NOT_APPLIED` y que sus pines no coinciden con el paquete para `tools/rover_control.py`.
3. **Incluir en el manifiesto de la revisión nueva:**
   - `tests/test_rover_mission_payload.py`, `tests/test_stop_backend_boundary.py`, `tests/test_stop_close_modes.py` y
     `tests/test_stop_protected_state.py`;
   - las versiones corregidas de `stop_sim_backend.sh` y `simulation_lifecycle.py`.
4. **Nomenclatura dentro del paquete.** Dos textos de archivos del paquete conservan el nombre de una herramienta de
   desarrollo. No se han cambiado porque alterarían los hashes que la revisión debe aprobar:

   | Archivo | Texto actual | Propuesta |
   | --- | --- | --- |
   | `schemas/rover-mission-execution-v2.schema.json` (línea 366, `description`) | «… binds a human receipt to both bridge and C… plans.» | «… binds a human receipt to both the bridge plan and the rover plan.» |
   | `tools/rover_payload_executor_adapter.py` (línea 3, docstring) | «C… applies the site-to-navigation transform once, …» | «The rover adapter applies the site-to-navigation transform once, …» |

   El cambio del esquema es solo de `description` y no altera la validación.
5. **Manifiesto nuevo.** Tras los cambios anteriores, un manifiesto y un parche nuevos, con su propia fecha, en lugar
   de reescribir los del 07/11.

## 5. Comprobaciones para la revisión

- Suite offline completa de la rama (con los datos locales ignorados por Git disponibles).
- Pruebas de sucesores, de revisión de versión, del ámbito pasivo y de integración vertical del paquete.
- `python -m tools.agri_scenario_distribution dockerignore --set app_image --check deploy/app/Dockerfile.dockerignore`
  y lo mismo con `planner_image`.
- La batería de traspaso contra el código del rover integrado: `python -m multiagent.demo --battery` (18/18, cero
  comandos).

## 6. Estado al 11/11/2026 (rama `dev/simulation-recovery-week1`)

**Comparación con el manifiesto del 07/11: 20 de 27.** No se busca 27/27. El manifiesto del 07/11 y su parche son
registros fijos: no se regeneran ni se sustituyen sus hashes.

| Archivo | Manifiesto | `main` | Rama | Origen de la diferencia |
| --- | --- | --- | --- | --- |
| `simulation/ros2_gazebo/scripts/stop_sim_backend.sh` | `1d6ed8c5` | `32df9913` | `32df9913` | Anterior a la rama: cierres del 10/11 (§2.1–§2.2). No es lector fijado |
| `tools/simulation_lifecycle.py` | `be56289a` | `cb0c29e4` | ver `git log` | Anterior: modos de cierre y `protected_session_state` (10/11). De esta rama: compuerta y prioridad del STOP pasivo, entrega única tras agotar la compuerta, espera de confirmación derivada |
| `tests/test_rover_claude_bridge_contract.py` | `3a52bda4` | — | — | Anterior: renombrado a `tests/test_rover_bridge_contract.py` (`61d4d41c`) en la integración |
| `tests/test_rover_payload_executor_adapter.py` | `b29ff392` | `944d6ab4` | `944d6ab4` | Anterior: módulos fijados registrados con `monkeypatch`, sin cambiar las aserciones |
| `schemas/rover-mission-execution-v2.schema.json` | `7ad07a8b` | `7ad07a8b` | `63986df0` | De esta rama: texto de nomenclatura (§4.4), solo `description` |
| `tools/rover_payload_executor_adapter.py` | `acc132ee` | `acc132ee` | `6ae748ff` | De esta rama: texto de nomenclatura (§4.4), solo docstring |
| `tests/test_rover_passive_vertical_integration.py` | `87ce23f4` | `87ce23f4` | ver `git log` | De esta rama: las pruebas de STOP pasan a un orden explícito (eventos y disparo manual del supervisor), sin pausas |

`sim_processes.py` y `start_sim_backend.sh` coinciden con el manifiesto y con los pines de la cadena `0100eb54`. **No
se han tocado.**

**STOP pasivo (código de esta rama).** Garantías probadas offline en `tests/test_passive_stop_concurrency.py`:
- **Prioridad del STOP.** En cuanto se pide el STOP, no empieza ninguna sección de fase nueva (`_PASSIVE_STOP_REQUESTED`). La que estuviera en curso termina y el STOP entra a continuación.
- **Orden de locks.** Compuerta, `v1.execution.lock` y `registry.lock`, igual en las secciones y en el STOP. La exclusión entre procesos sigue en los `flock` no bloqueantes y nunca se esquiva: con otro proceso dueño del mutex, el resultado es `STOP_NOT_DELIVERED` y la sesión sigue `STARTED`.
- **Agotamiento de la compuerta** (`PASSIVE_STOP_GATE_TIMEOUT`). Es un rechazo previo a cualquier efecto y con causa conocida. Se entrega una sola vez más cuando el coordinador sale de la sección. Un STOP entregado sin confirmación (`UNCONFIRMED`) no se repite.
- **Ningún estado falso.** Sin confirmación del *backend*, el resultado es `STOP_NOT_DELIVERED` o `UNCONFIRMED` y la sesión queda `STARTED` o `UNCONFIRMED`, nunca `CLOSED`. Mientras siga abierta o incierta, `protected_session_state()` rechaza cualquier START y cualquier STOP ajeno, y solo admite su propio STOP protegido.
- **Presupuesto.** El supervisor actúa 0,25 s antes del plazo de 300 s. La espera de confirmación (`PASSIVE_STOP_CONFIRMATION_WAIT_S`, 70 s) se deriva de la compuerta (5 s), del `_backend` de STOP (60 s) y de 5 s de lecturas. Antes era de 15 s, menos que el propio STOP.

**Límite que permanece.** Si el hilo coordinador se queda bloqueado **dentro** de una sección (con los `flock` tomados), el STOP no puede entrar sin saltarse la exclusión, y eso no se hace. La sesión queda `STARTED` y la recuperación es su propio STOP protegido cuando el proceso libere los *locks*. Si el coordinador se bloquea **fuera** de una sección (en un proveedor), el STOP entra con normalidad, como comprueba `test_blocked_worker_observation_is_stopped_and_not_closed_late`.

**Pendiente para cerrar formalmente el paquete (todo con revisión y autorización propias):**
1. **Lectores fijados `sim_processes.py` y `start_sim_backend.sh`.** Están en `present_recovery.reader_hashes()`, así que cualquier cambio deja `BLOCKED` todos los sucesores. La revisión debe elegir una vía (§4.1): cerrar antes las disposiciones históricas, o una transición verificada análoga a `_verified_resource_reader_transition` (hashes de origen y destino, motivo y autorización exacta), seguida de una revisión de disposición nueva con el contenedor activo.
2. **Scripts propuestos.** No son aplicables tal cual (§4.1): `start_sim_backend.sh` hace una parada incondicional después de la comprobación de `rover_only` y doble parada en los demás perfiles; `sim_processes.py` sigue usando `select_owned` sin descriptor y su camino pasivo hereda el análisis del descriptor vacío. Antes de aplicarlos, pruebas en la frontera shell–proceso con dobles.
3. **START pasivo de `rover_only`.** Sigue sin marcar la sesión y con una parada general previa, en el lector fijo `start_sim_backend.sh`.
4. **Lector XRCE del 04/11.** Sigue `PREPARED_FOR_REVIEW_NOT_AUTHORIZED_NOT_APPLIED`, y sus pines no coinciden para `tools/rover_control.py` (§4.2).
5. **Manifiesto y parche nuevos**, con su fecha. Deben incluir `tests/test_rover_mission_payload.py`, las cuatro pruebas de STOP (`test_stop_*`), `tests/test_passive_stop_concurrency.py` y las versiones vigentes de los 7 archivos de la tabla.
6. **Las tres políticas siguen en `False`** (comprobado en las fuentes por `test_policies_stay_closed_in_the_shipped_sources`). Habilitarlas exige una revisión aparte, después de lo anterior.

**Requisitos del movimiento del rover (ninguno resuelto en esta rama).**
- **GUID_TIMEOUT.** Con un presupuesto de 0,25 m, el máximo admisible es 0,8 s a 0,2 m/s y 0,4 s a 0,3 m/s; el compilado es de 3,0 s. Hace falta una lectura pasiva autorizada del valor efectivo y, con esa evidencia, decidir el cambio del parámetro.
- **GUIDED+ARM.** `GUIDED_ARM_AFTER_STATIONARY_V1` está implementado offline y no se ha ejecutado en SITL.
- **Localización y transformación sitio → `odom`.** Solo `TEST_FIXTURE`.
- **Cadencia del rover.** Desde esta rama solo la acredita una muestra `MEASURED` de `rover_01` (métricas `/3` con identidad de topics, publicadores, `vehicle_type 1` y perfil del START); una muestra de un dron se rechaza.
- **NO_GO del 04/11 y puntos 1–5.** Abiertos.
