# Ejemplo del flujo de autorización de operador (`tfg.operator-authorization/1`), 29/11/2026

Generado con `python -m experiments.operator_auth_demo.build --out DIR`. La clave es **de prueba y efímera**: se creó en
memoria y se descartó al terminar. Aquí solo está su mitad pública (`trust.json`, marcado `test_only`). No hay ninguna
clave privada en esta carpeta ni en el repositorio.

| Fichero | Contenido |
|---|---|
| `review.md` | lo que lee el operador: misión, manifiesto completo, versión, vehículo y SYSID, plan y su hash, restricciones, consecuencias, estado de habilitación |
| `request.json` | la petición sin firmar; `review_sha256` la vincula al texto revisado |
| `envelope.json` | el sobre firmado (Ed25519) que recibe el consumidor |
| `verdicts.json` | la respuesta de `check_approval` (REAL_SITL) en cada caso y el estado real de habilitación de este equipo |

| Caso | Respuesta del consumidor |
|---|---|
| sobre auténtico (con el almacén de prueba) | aceptado |
| carga útil manipulada | `SIGNATURE_INVALID` |
| otro manifiesto | `MISSION_ID_MISMATCH` / `MANIFEST_SHA256_MISMATCH` |
| otra ejecución | `EXECUTION_ID_MISMATCH` |
| versión 2 del plan | `PLAN_VERSION_MISMATCH` |
| caducado | `AUTHORIZATION_EXPIRED` |
| operador sin permiso de aprobación | `OPERATOR_NOT_AUTHORIZED_FOR APPROVE_START` |
| clave revocada | `KEY_REVOKED` |
| aprobación histórica sin firma | `OPERATOR_SIGNATURE_REQUIRED` (el fichero histórico no se modifica) |
| **almacén de producción de este equipo** | `OPERATOR_TRUST_NOT_ENABLED`: la autorización operativa está deshabilitada |
