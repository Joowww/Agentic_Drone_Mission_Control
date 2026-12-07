# Identidad verificable de operador y autorizaciones operativas (`tfg.operator-authorization/1`)

> **Decisión D7-4a (07/12/2026).** El coordinador REAL_SITL vuelve a aceptar como aprobación operativa el registro `tfg.multiagent.plan-approval/1` con origen `OPERATOR_CLI` (`mission-control supervisor approve --mode OPERATIONAL`), ligado al manifiesto, al vehículo, a los hashes del `.plan` y de la misión, a un único ID de ejecución y a una ventana de validez. No está autenticado: cualquier proceso del usuario del operador podría escribirlo, aunque ningún agente ni herramienta MCP lo ofrece. El sobre firmado de este contrato sigue verificándose si se presenta, y solo se acepta con un almacén de confianza habilitado. La retención del plan (`tfg.plan-hold/1`) sigue requiriendo este contrato y, por tanto, sigue desactivada.

**Estado:** implementado en `feature/operator-signed-authorization`, desde `feature/plan-hold-start-block` (`543e8939d`).

**Código:**
- `multiagent/supervisor/operator_auth.py`: el consumidor; solo verifica;
- `operator_console/`: revisión y firma, fuera del paquete `multiagent`;
- la conexión, en `multi_vehicle.check_approval` y `run_mission`, y en `plan_hold`.

**Tests:** `tests/test_operator_auth.py`.

**Ejemplo:** `evaluation/operator_auth_examples_20261129/`.

> **Estado real de la habilitación: DESHABILITADA.** En este equipo, `operator_auth.deployment_status()` informa:
> - `WSL_INTEROP_ENABLED`;
> - `PROCESS_USER_IN_DOCKER_GROUP`;
> - `PROCESS_USER_CAN_SUDO`;
> - `TRUST_STORE_NOT_CONFIGURED`.
>
> En consecuencia:
> - `trust_store()` devuelve `None`.
> - Toda aprobación REAL_SITL se rechaza (`OPERATOR_TRUST_NOT_ENABLED`), incluida una firmada correctamente.
> - Crear y liberar retenciones siguen deshabilitados.
> - El firmante funciona, pero en **modo experimental**: sus firmas no las acepta ningún consumidor de producción.

## 1. Modelo de confianza

| Papel | Quién | Qué puede hacer |
|---|---|---|
| **Proponente** | Supervisor, agentes y LLM | planificar, validar, recomendar y **solicitar** una retención (sin efecto) |
| **Operador** | una persona con una clave Ed25519 propia | firmar `APPROVE_START`, `HOLD` o `RELEASE` tras revisar el texto |
| **Ancla de confianza** | el almacén de claves **públicas** (`tfg.operator-trust/1`) | decir qué claves son de qué operador, para qué acciones, y cuáles están revocadas |
| **Consumidor** | `check_approval`, `run_mission` y `plan_hold.state` | verificar firma, confianza, vigencia y vínculos **en cada uso**; nunca se fía de lo que afirma el emisor |

**Biblioteca:** `cryptography` (pyca), versión verificada 50.0.2 y ya instalada, para Ed25519. No hay criptografía
propia. Se declara en `requirements.txt`.

## 2. Contrato

### Sobre

```
{"schema": "tfg.operator-authorization/1",
 "payload": { ... },
 "signature": {"alg": "Ed25519", "key_id": "<sha256 de la clave pública cruda>", "value": "<base64>"}}
```

### Campos del `payload`

| Campo | Contenido |
|---|---|
| `contract_version` | `1` |
| `action` | `APPROVE_START`, `HOLD` o `RELEASE` |
| `operator` | `{id, key_id}`; `key_id` tiene que coincidir con la firma, y `id` con el almacén de confianza |
| `mission_id`, `execution_id`, `manifest_sha256`, `plan_version` | la misión, la ejecución, el manifiesto y la versión |
| `scope` | `APPROVE_START`: `{kind: VEHICLE, vehicle_id, vehicle_class, task_id, plan_sha256, mission_json_sha256}`, exactamente los vínculos de `plan-approval/1`. `HOLD` y `RELEASE`: `{kind: MANIFEST}` |
| `target_nonce` | solo en `RELEASE`: el `nonce` de la retención que libera |
| `nonce` | 256 bits aleatorios, para impedir la reutilización |
| `issued_at`, `expires_at` | formato `YYYY-MM-DDTHH:MM:SSZ`; ventana ≤ 3600 s; tolerancia de reloj de 60 s |
| `statement` | la declaración del operador |
| `review_sha256` | el hash del texto de revisión que leyó el operador |

### Forma canónica

Los bytes firmados son `b"tfg.operator-authorization/1\n"` seguidos de la forma canónica del `payload`:
- **codificación:** JSON UTF-8 con escapes ASCII, claves ordenadas y sin espacios;
- **tipos permitidos:** solo `str`, `int`, `bool`, `null`, objetos y listas (los `float` se rechazan);
- **conjunto de claves:** exacto en el sobre, en el `payload` y en el `scope`.

El prefijo separa dominios: una firma de este contrato no vale para otro.

### Verificación (`operator_auth.verify`)

El consumidor aplica, en este orden:
1. **Forma:** comprueba la forma exacta y la forma canónica.
2. **Confianza:** la clave tiene que estar en el almacén y la identidad tiene que coincidir.
3. **Revocación:** la clave o la autorización (`nonce`) no pueden estar revocadas.
4. **Permiso:** la acción tiene que estar permitida a ese operador.
5. **Firma:** la firma Ed25519 tiene que ser válida.
6. **Vigencia:** emisión, caducidad, ventana y emisión no futura.
7. **Vínculos:** cada valor esperado tiene que coincidir **exactamente**: acción, misión, ejecución, manifiesto, versión, alcance y operador.

## 3. Integración (sin un segundo sistema de permisos)

**`check_approval`, para un backend REAL_SITL (modo OPERATIONAL):**
- Solo acepta un sobre `APPROVE_START`, verificado con `operator_auth.check_start`.
- Recomprueba además los bytes del plan y del `mission_json` en disco.
- Un registro `plan-approval/1` sin firma (`OPERATOR_CLI`) recibe `OPERATOR_SIGNATURE_REQUIRED`, más sus propios motivos
  heredados. Los registros históricos se conservan intactos y siguen siendo evidencia (el test comprueba su hash). No
  se reinterpretan y no se ha cambiado ningún resultado histórico.

**El modo OFFLINE_TEST no cambia:** los registros `TEST_FIXTURE` siguen llegando solo al adaptador determinista.

**`run_mission`:**
- **Versión del plan:** la deduce de la estructura `versions/v000N/mission` del motor de adaptación; si no la hay, es 1.
- **Un inicio por autorización:** usa el **mecanismo existente** `.approval-claims`, ahora con clave en el `nonce` del
  sobre. No hay un registro nuevo.
- **Retenciones:** se siguen consultando en cada inicio.

**`plan_hold`:**
- `operator_authenticator()` devuelve `operator_auth.HoldAuthenticator` sobre el almacén habilitado; hoy devuelve
  `None`.
- Una entrada `HOLD` o `RELEASE` solo cuenta si su sobre tiene la acción correcta, el mismo manifiesto, ejecución y
  versión, el operador de la entrada, y era vigente en el momento de la entrada.
- Un `RELEASE` tiene que nombrar el `nonce` de la retención activa.
- Un `nonce` repetido deja el alcance `INVALID`, y lo mismo pasa si un `RELEASE` apunta a otra retención.
- Una clave revocada después **no** libera la retención: el alcance pasa a `INVALID` y sigue bloqueando.

**Reinicio:** la verificación no guarda estado. Se rehace con el almacén, el registro y los ficheros de reclamación; el
test lo comprueba en un proceso nuevo.

**`python -m multiagent.supervisor approve --mode OPERATIONAL`:** sigue escribiendo el registro sin firmar como
evidencia, pero ahora avisa de que el ejecutor lo rechazará.

## 4. Protección de claves y condiciones de habilitación

**La clave privada:**
- **Dónde no debe estar:** en Git, en la evidencia, en los logs, ni accesible al usuario del ejecutor y de los agentes.
- **Qué impide el firmante:**
  - claves dentro del proyecto (`KEY_INSIDE_PROJECT`);
  - claves con permisos de grupo u otros (`KEY_FILE_PERMISSIONS`);
  - claves sin cifrar (`UNENCRYPTED_KEY`).
- **Generación:** `keygen` la crea cifrada con frase de paso, con modo `0600` y fuera del proyecto. Solo imprime la
  entrada pública.

**`deployment_status()` exige, para habilitar:**
1. `TFG_OPERATOR_TRUST_STORE` apunta a un almacén:
   - absoluto y fuera del proyecto;
   - **propiedad de otra cuenta**;
   - **no escribible** por el proceso, ni el fichero ni su directorio;
   - sin permisos de escritura para grupo u otros;
   - que no sea `test_only`.
2. Que el usuario del proceso no pueda convertirse en otra cuenta:
   - sin interoperabilidad WSL (`wsl.exe -u root` da root sin contraseña);
   - fuera del grupo `docker`, que equivale a root;
   - fuera de `sudo`, `wheel` o `admin`.

**Hoy no se cumple ninguna de las dos.** Con la misma cuenta para el ejecutor, los agentes, Hermes/MCP y las herramientas de desarrollo,
y con root alcanzable sin contraseña, **no hay separación real de credenciales**. Por eso la autorización operativa
queda deshabilitada y el firmante, en modo experimental.

## 5. Flujo de operador

**Paso 1, revisión.** Escribe `review.md` y `request.json`:

```
python -m operator_console review --mission <dir> --action APPROVE_START --vehicle drone_01 --execution EXE-… --out <revisión>
```

`review.md` muestra:
- la misión y el **hash completo** del manifiesto;
- la versión del plan y la ejecución;
- por cada vehículo: clase, SYSID, tarea, plan y su hash, validación y resumen de navegación;
- dependencias y registro de capacidades;
- las **consecuencias** de aprobar, retener o liberar;
- el estado de habilitación, con sus bloqueos.

**Paso 2, firma.**

```
python -m operator_console sign --review <revisión> --key <clave fuera del proyecto> --operator-id <id> --out <sobre>
```

`sign`:
1. muestra de nuevo la revisión;
2. **se niega a funcionar sin una terminal interactiva**;
3. pide que la persona escriba la frase exacta `FIRMO <acción> <misión> <12 primeros del manifiesto>`;
4. pide la frase de paso de la clave;
5. comprueba que la revisión no ha cambiado (`review_sha256`);
6. solo entonces firma.

Nada se firma automáticamente. La terminal y la frase evitan una firma accidental, pero **no son una barrera de
seguridad**: la barrera es la custodia de la clave.

## 6. Modelo de amenazas

| Amenaza | Mitigación | Estado |
|---|---|---|
| Un agente o LLM aprueba o retiene por su cuenta | no hay herramienta MCP de firma ni de aprobación; `multiagent`, `webapp` y `tools` no importan `operator_console` ni tienen código de firma (test por AST y búsqueda de texto); sin firma de una clave de confianza nada se acepta | cubierto en código |
| Un agente lee la clave del operador | la clave tiene que pertenecer a otra cuenta y estar cifrada | **no cubierto en este equipo** (misma cuenta y root alcanzable): por eso está deshabilitado |
| Un agente añade su propia clave al almacén de confianza | almacén de otra cuenta, no escribible, fuera del proyecto | **no cubierto en este equipo**: deshabilitado |
| Manipular la carga, la firma o el formato | Ed25519 sobre la forma canónica con separación de dominio y claves exactas | cubierto |
| Reutilizar una firma en otro manifiesto, vehículo, ejecución o versión, o con otra acción | vínculo exacto de todos los campos | cubierto |
| Reutilizar una aprobación para otro inicio | `nonce` más la reclamación existente `.approval-claims`, escrita una sola vez | cubierto mientras exista el directorio de ejecuciones; ver la limitación 1 |
| Reutilizar una firma de retención o liberación | `nonce` único en el registro; `RELEASE` vinculado al `nonce` de la retención | cubierto; si no se cumple, el alcance pasa a `INVALID` |
| Firma caducada o fuera de ventana | vigencia comprobada en cada uso (en las retenciones, en el instante de la entrada) | cubierto |
| Operador no autorizado o clave revocada | permisos por acción y revocación de claves y autorizaciones en el almacén | cubierto (la revocación depende de la integridad del almacén) |
| Aprobación histórica sin firma | `OPERATOR_SIGNATURE_REQUIRED`; el fichero no se toca | cubierto |
| Borrar o corromper registros | ver las limitaciones | parcial |

## 7. Limitaciones (sin exagerar las garantías)

1. **Registros locales.** Los hashes encadenados, el fichero de cabecera y las reclamaciones escritas una sola vez
   **detectan** cambios accidentales o parciales.
   - **No impiden** que un atacante local con escritura reescriba o borre los registros. En particular, si desaparecen
     a la vez el registro y la cabecera de una retención, o el directorio `.approval-claims`, no hay garantía de
     detección.
   - Para eso hace falta un **ancla externa de confianza**: almacenamiento de solo anexado en otra cuenta o máquina,
     una marca de tiempo firmada o un contador monotónico en hardware.
   - Las firmas protegen la **autenticidad** de lo que se presenta, no su **presencia**.
2. **El almacén de confianza es local.** Su integridad depende de los permisos del sistema operativo. Sin separación de
   cuentas, quien escriba el almacén decide quién es operador.
3. **Revocación.** Depende de que el consumidor lea el almacén actualizado; no hay distribución ni consulta en línea.
4. **Reloj.** La vigencia usa el reloj del consumidor, con una tolerancia de 60 s. Un reloj manipulado amplía o reduce
   las ventanas.
5. **La frase y la terminal** evitan errores, no ataques.
6. **Recibos SafeFlight.** El HMAC de `results.py` (`safeflight.sitl-receipt/1`) protege resultados, no identidades. Es
   un mecanismo distinto, y no se ha tocado.

## 8. Requisitos pendientes para una futura prueba SITL supervisada

1. **Separar las cuentas.**
   - Una cuenta de operador distinta, sin sudo sin contraseña, propietaria del almacén de confianza.
   - El ejecutor y los agentes, en una cuenta sin `docker`, sin `sudo` y **sin interoperabilidad WSL**
     (`[interop] enabled=false` en `/etc/wsl.conf`), o en una máquina o contenedor aparte.
   - Mejor aún: claves en hardware (FIDO2, PKCS#11), de modo que la firma exija presencia física.
2. **Un almacén de confianza** propiedad de esa cuenta, con las claves públicas, los permisos por acción y la lista de
   revocación. `TFG_OPERATOR_TRUST_STORE` tiene que apuntar a él, y `operator_auth status` tiene que dar `ENABLED`.
3. **Un ancla externa** para los registros de retención y de reclamación (limitación 1).
4. **El observador acreditado en vivo** y su enganche de solo lectura en el adaptador (`task-observer-v1.md` §7).
5. **Revisión de seguridad** de esta rama antes de habilitar nada:
   - el pin del ejecutor (`executor_contract/source.json`) se ha actualizado con el nuevo `multi_vehicle.py`;
   - `tests/sitl_operator_approvals.py` firma ahora con una clave de prueba derivada de una constante etiquetada como de
     prueba.
6. **En la prueba:**
   - aprobaciones `APPROVE_START` firmadas por la persona responsable para esa ejecución, con validez corta;
   - sin Gazebo, que sigue en NO-GO;
   - con `PASSIVE_SCOPE_POLICY_ENABLED=False` y los failsafes sin tocar.
