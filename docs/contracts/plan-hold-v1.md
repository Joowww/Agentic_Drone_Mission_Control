# Retención del plan (`tfg.plan-hold/1`): bloqueo lógico de nuevos inicios

**Estado:** implementado en `feature/plan-hold-start-block`, desde `feature/accredited-task-observer` (`ed30944ab`).

**Código:**
- `multiagent/supervisor/plan_hold.py`: el registro, la consulta y la escritura;
- `multi_vehicle.check_approval` y `run_mission`: la conexión.

**Tests:** `tests/test_plan_hold.py`.

**Evidencia:**
- casos: `evaluation/plan_hold_20261129/`;
- capturas: `evaluation/plan_hold_visual_20261129/`.

## 1. Qué es y qué no es

**Qué es:** un bloqueo **lógico** de **nuevos inicios** de un manifiesto concreto en una ejecución concreta.
`check_approval` lo consulta en el momento de cada inicio.

**Qué no hace:**
- No envía órdenes ni MAVLink.
- No toca un vehículo que ya está ejecutando: se lee solo donde un vehículo va a empezar.
- No cambia los failsafes de ArduPilot ni la política pasiva, que sigue en `False`.
- No genera aprobaciones.
- No bloquea otras misiones ni otras ejecuciones.

## 2. Estado real de la autenticación

> **Actualización (29/11/2026):** el autenticador ya existe: firmas Ed25519 `tfg.operator-authorization/1`
> (`docs/contracts/operator-authorization-v1.md`). Crear y liberar retenciones siguen deshabilitados mientras
> `operator_auth.deployment_status()` informe de bloqueos; hoy los hay en este equipo.

**No existe autenticación verificable de operador en el repositorio.** Las aprobaciones OPERATIONAL son registros
`OPERATOR_CLI` con `authentication: NOT_AUTHENTICATED` (`approval.py`). Por eso:

- `plan_hold.operator_authenticator()` devuelve `None`, y `AUTHENTICATION_STATUS` lo declara.
- `create_hold` y `release_hold` están **deshabilitados**. Un intento lanza `HoldOperationDisabled` y queda registrado
  como `ATTEMPT_REFUSED`, sin efecto.
- No se simula ninguna firma.
  - Los tests y el caso `B-test-authenticator` usan una clave HMAC de prueba que solo existe en ese proceso. Está
    etiquetada `TEST_ONLY_HMAC (not an operator authentication)`.
  - Vive fuera del paquete de producción: en `experiments/plan_hold_demo` y en los tests.

**Interfaz para cuando exista:** `operator_authenticator()` tendrá que devolver un objeto con:
- `scheme`;
- `verify(statement, credential) -> operator_id`, que lanza una excepción si la credencial no es válida;
- `authorized(operator_id, action, scope)`, para limitar a cada operador a sus manifiestos.

## 3. Quién puede hacer qué

| Acción | Quién | Efecto |
|---|---|---|
| `request_hold` | cualquiera: agente, Supervisor, observador, replay, modelo | **ninguno**; se registra la base (caso B o C, hash de la evaluación, evidencia con su procedencia) |
| `create_hold` | operador autenticado y autorizado para ese manifiesto | retención activa: bloquea nuevos inicios |
| `release_hold` | ídem | retira la retención; los inicios vuelven a depender solo de sus aprobaciones y controles |
| leer (`state`) | `run_mission` en cada inicio, el visor | solo lectura; no crea nada si el alcance no existe |

**Quién verifica:** si un registro cuenta lo decide el **lector**, con su autenticador, nunca quien lo escribió.
- Un `HOLD` o un `RELEASE` que el lector no puede verificar deja el alcance `INVALID`: bloquea y **no** se presenta
  como retención activa.
- Esto incluye: una credencial falsa, un operador no autorizado, una entrada escrita sin autenticación o una
  declaración local.

## 4. Persistencia e integridad

**Ficheros:**
- `<runs_root>/.plan-holds/<manifest_sha256>/<execution_id>.jsonl`: entradas encadenadas por hash, añadidas bajo un
  bloqueo exclusivo con `fsync`.
- `<execution_id>.head`: número de entradas y último hash, reescrito de forma atómica.

`runs_root` es el mismo directorio de ejecuciones que ya usa la sustitución de manifiestos.

**Fallo cerrado:** cualquiera de estos casos deja el alcance `INVALID` y rechaza todo nuevo inicio de **ese** alcance:
- una entrada editada, eliminada, añadida o reordenada;
- un log sin su head, o al revés;
- una entrada de otro alcance;
- versiones de plan mezcladas;
- una entrada ilegible;
- un `RELEASE` sin retención activa, o un segundo `HOLD` estando activa;
- un almacén ilegible.

**Después del fallo:** no se puede añadir nada para «arreglarlo» (`STORE_INVALID`). Los demás alcances siguen igual.

**Reinicio:**
- Un proceso nuevo lee el mismo estado.
- Si el proceso nuevo no tiene autenticador, la retención no se pierde: pasa a `INVALID` y sigue bloqueando.

**Limitación:** borrar a la vez el log y el head de un alcance no se puede detectar sin un ancla externa autenticada.
El test lo deja documentado.

## 5. Conexión

**`check_approval(..., hold=state)`:** si `blocks_new_starts` no es `False`, responde `PLAN_ON_HOLD` (retención activa)
o `PLAN_HOLD_STATE_INVALID` antes de mirar ninguna aprobación, incluida una OPERATIONAL existente. El test lo
comprueba con la aprobación histórica sellada de drone_01 (`OPERATOR_CLI`), dentro de su ventana de validez: sin la
retención se acepta; con la retención, `PLAN_ON_HOLD`.

**`run_mission`:**
- vuelve a leer el estado en cada inicio, también en la preadmisión del rover;
- registra `START_BLOCKED_BY_HOLD` (con `hold_status` y `hold_active`) en lugar de `APPROVAL_REFUSED`.

Una retención creada mientras drone_01 ejecuta no le afecta: completa su tarea sin órdenes nuevas. drone_02 queda
bloqueado al ir a empezar.

**Nuevas versiones:**
- El alcance es el manifiesto, así que generar V2 no levanta la retención de V1, que sigue activa aunque V1 quede
  sustituida.
- V2 no está retenida, pero necesita sus propias aprobaciones: las de V1 se rechazan por su vínculo con el manifiesto.
- Cambiar el identificador de ejecución exige aprobaciones nuevas para esa ejecución.

## 6. Casos

| Caso | Intervención recomendada | Retención solicitada | Retención activa | Nuevo inicio bloqueado |
|---|---|---|---|---|
| **A**: V1 segura, sin retención | no | no | no | no: V1 se ejecuta |
| **B** en producción (sin autenticación) | sí | sí | **no**: creación rechazada | **no por la retención**: se queda en `INTERVENTION_REQUIRED` |
| **B** con autenticador de prueba | sí | sí | sí | sí: drone_02 por `PLAN_ON_HOLD`; el rover por la dependencia |
| registro manipulado | sí | — | no | sí: `PLAN_HOLD_STATE_INVALID` |
| **C**: estado desconocido | sí | sí | no | no se habilita nada; un inicio en vivo seguiría necesitando admisión vigente (≤ 3 s) y aprobación |

**Caso B en producción:** el hueco solo queda cerrado de forma lógica. Mientras no haya autenticación, en el caso B
solo bloquean los controles existentes:
- **la admisión al iniciar:** cubre enlace perdido, vehículo no disponible, identidad y no preparado; **no** cubre la
  reserva de batería;
- **la liberación de dependencias.**

El sistema no afirma en ningún sitio que la retención esté activa.

## 7. Tests (`tests/test_plan_hold.py`, 22)

| Tema | Qué comprueba |
|---|---|
| ausencia de credenciales | creación y retirada deshabilitadas; los intentos quedan registrados; nada aparenta estar retenido |
| identidad | operador no autorizado; credencial falsa; operador sin permiso sobre ese manifiesto; `HOLD` escrito a mano |
| manifiestos y ejecuciones distintos | una retención no afecta a otro manifiesto ni a otra ejecución |
| replay y agentes | sus solicitudes no tienen efecto; no se aceptan evidencias de otro alcance ni un caso A como fundamento |
| ficheros manipulados | edición, truncado, log o head borrados, reordenación, entrada de otro alcance, versión mezclada |
| reinicio | un proceso nuevo, con y sin autenticador |
| concurrencia | 8 procesos × 5 solicitudes: cadena íntegra, 40 entradas |
| nuevas versiones | V2 no levanta la retención de V1; las aprobaciones de V1 no sirven para V2 |
| retirada y contradicciones | retirada correcta; `RELEASE` falsificado; contradicciones |
| `run_mission` | retención a mitad de ejecución; caso A; caso B en producción; almacén manipulado frente a otra ejecución |
| aprobación OPERATIONAL existente | bloqueada por la retención |
| visor | los cuatro hechos por separado y el sello |

## 8. Pendiente

1. **Autenticación verificable de operador.** Es el requisito para habilitar `create_hold` y `release_hold`:
   - credencial con clave fuera del alcance de agentes y procesos de la misión;
   - lista de operadores y permisos por manifiesto;
   - revocación de credenciales.

   La misma pieza falta para las aprobaciones OPERATIONAL.
2. **Un ancla externa** del registro, para detectar el borrado completo de un alcance.
3. **Una CLI de operador** para solicitar, crear y retirar, que solo funcione con el autenticador.
4. **El vínculo con el observador en vivo**, en `task-observer-v1.md` §7. Hoy la solicitud de retención se presenta a
   mano en los casos registrados.
