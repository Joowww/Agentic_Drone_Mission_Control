# Retención del plan (`tfg.plan-hold/1`): casos registrados (29/11/2026)

Generado con `python -m experiments.plan_hold_demo.build --out DIR`. Es offline: se usa el adaptador determinista, sin
MAVLink ni SITL, y no se ha generado ninguna aprobación operativa (las de prueba son registros `TEST_FIXTURE`).

En el repositorio **no existe autenticación verificable de operador**, así que crear y retirar retenciones está
deshabilitado. El caso `B-test-authenticator` usa una clave HMAC de prueba que solo existe en el proceso generador y
que **no es** autenticación de operador. Se ha usado únicamente para ejercitar el efecto del bloqueo.

| Caso | Intervención | Solicitada | Activa | Nuevo inicio bloqueado |
|---|---|---|---|---|
| `A-v1-safe` | no | no | no | no (V1 se ejecuta) |
| `B-production-no-authentication` | sí | sí (observador) | **no**: la creación se rechaza y queda registrada | no por la retención: se queda en `INTERVENTION_REQUIRED` |
| `B-test-authenticator` | sí | sí | sí (autenticador de prueba) | drone_02 por la retención; el rover por la dependencia. drone_01, que ya estaba ejecutando, no recibe ninguna orden |
| `tampered-store` | sí | — | no (registro inválido) | sí: el alcance falla cerrado (`PLAN_HOLD_STATE_INVALID`) |
| `C-unknown` | sí | sí | no | no se habilita nada; un inicio en vivo seguiría necesitando admisión vigente y una aprobación nueva |

Los ficheros `.lock` (vacíos) no forman parte del sello.
