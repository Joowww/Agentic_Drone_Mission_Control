# Revisión de operador: APPROVE_START

- Misión: `SUP-20261128T143626Z-cfd65e71bf`
- Manifiesto (SHA-256 completo): `497b8ba09deaa4993b9377675d1fd2c772073ad37aedbfefe3c609593b15a240`
- Versión del plan: 1
- Ejecución: `EXE-example000001`
- Validez solicitada: 600 s desde la firma (máximo 3600 s)

## Vehículos y planes afectados

| Vehículo | Clase | SYSID | Tarea | Plan | SHA-256 del plan | Validación |
|---|---|---|---|---|---|---|
| drone_01 | ArduCopter | 1 | AIR_drone_01 | plans/drone_1.plan | `44210be1876e0394ab1481f387b4358c6f515e62f84b78f1b501ee1a6b40ae5d` | PASS |
|  | ítems de navegación: 4; último comando: 21; home [-35.36339685, 149.16507217] |  |  |  |  |  |

## Restricciones

- Dependencias: [{"after": "AIR_drone_02", "condition": "COMPLETED", "reason": "air-ground proximity 4.11 m < 8.5 m: sequential", "task_id": "GROUND_rover_01"}]
- Registro de capacidades (SHA-256): `90d85917cd33815b6fb8b5851b8178a88189c8f5eb4e9cb11557244d3d0d40ce`
- Admisión en vivo, dependencias y failsafes de ArduPilot siguen aplicándose; esta firma no los sustituye.

## Consecuencias

- Autoriza UN inicio de este vehículo, con este plan y este manifiesto, en esta ejecución.
- Se consume al iniciar: no sirve para otra ejecución, otro manifiesto, otra versión ni otro vehículo.
- No sustituye a la admisión en vivo, a las dependencias ni a los failsafes de ArduPilot.
- Con una retención activa sobre el manifiesto, el inicio se rechaza igualmente.

## Estado de la habilitación

- Autorización operativa: **DISABLED**
- Bloqueo: WSL_INTEROP_ENABLED: any process can run wsl.exe -u root without a password
- Bloqueo: PROCESS_USER_IN_DOCKER_GROUP: root-equivalent
- Bloqueo: PROCESS_USER_CAN_SUDO (['sudo']): separation depends on a password agents could capture; not verifiable here
- Bloqueo: TRUST_STORE_NOT_CONFIGURED (TFG_OPERATOR_TRUST_STORE)
