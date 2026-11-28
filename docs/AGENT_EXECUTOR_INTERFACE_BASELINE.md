# Interfaces de preparación de misión multivehículo

Inspección del 28/11/2026, antes de implementar el adaptador. Base de agentes:
`86b8cb6ae24fe1b379268837bd182eef6c061cd6`. La revisión candidata exacta y los
hashes de los archivos consultados están en
`multiagent/supervisor/executor_contract/source.json`.

| Productor / consumidor | Contrato y responsabilidad |
|---|---|
| Supervisor existente | `graph.Supervisor.plan`: solicitud, interpretación, asignación, validación global y manifiesto `tfg.multiagent.mission-manifest/1`. No autoriza. |
| DroneAgent | `agents.DroneAgent.handle_task`: propuestas por sector y revisión; la tarea de conversación `AIR_SECTOR_A` se transforma en tarea ensamblada `AIR_drone_01`. Ambas identidades deben conservarse explícitamente. |
| RoverAgent | `agents.RoverAgent.handle_task`: ruta, límites declarados, propuesta de cambio de orden y dependencias pendientes. La tarea `GROUND_rover_01` permanece. |
| Conversación | `tfg.agent-message/1`: misión, run de planificación, vehículo, tarea local, revisión y SHA del plan final en VALIDATION_RESPONSE. Hashes de propuestas y de bytes .plan son distintos. |
| Ejecutable candidato | `multi_vehicle.run_mission(mission_dir, adapter, approvals, execution_id=..., rover_profile=...)`: consume manifiesto, planes y aprobaciones; enlaza vehículos a SYSID 1/2/3. Se inspecciona, no se conecta. |
| Validación candidata | `plan_dispatch.dispatch_mission`: perfil conservador ACCREDITED_GAZEBO por defecto; SITL_NATIVE requiere selección explícita. No convierte automáticamente una ruta entre perfiles. |
| Autorización detallada | `approval.record/check`: misión + manifiesto + vehículo + clase + tarea + SHA .plan + SHA misión JSON + sesión + caducidad. OFFLINE_TEST admite TEST_FIXTURE; OPERATIONAL lo rechaza. Registros sin autenticación. |
| Autorización simplificada | `multi_vehicle.approve/check_approval`: `tfg.adapter-approval/2`, OFFLINE_FIXTURE_ONLY; no vincula manifiesto ni tarea. El adaptador nuevo usará el contrato detallado. |

El ejecutor candidato ordena todos los drones antes del rover y exige resultados
COMPLETED y liberación de sesiones. No es un intérprete general de DAG ni aplica
`start_delay_s`. Se deben bloquear dependencias no representables y planes que
necesiten retardos temporales antes de preparar una conexión a ese ejecutor.
Un rover planificado aún no tiene dependencias satisfechas por observación.

Hay una diferencia de admisión que queda pendiente antes de conexión real:
`multi_vehicle.check_approval` comprueba el registro detallado siempre en modo
OFFLINE_TEST, sin discriminar el backend. `sitl_run` exige una declaración humana
en su CLI y aislamiento de red, pero después crea el registro simplificado
OFFLINE_FIXTURE_ONLY incluso para REAL_SITL. Por ello no es correcto afirmar que
el propio ejecutor candidato rechaza todas las fixtures en modo real. Esta rama
no modifica esa política ni conecta el runtime; su salida es exclusivamente
preparación offline, con autoridad false y sin invocación a run_mission.

Los límites del rover nativo (2–10 m por tramo, velocidad <=1 m/s, ruta <=50 m)
son un perfil distinto del controlador Gazebo (tramos <=1 m, 0,1 m/s). Se copian
sin cambios los tres archivos sintéticos nativos existentes del candidato para
ejercitar compatibilidad; no se ensanchan los límites del controlador ni se
reutilizan evidencias históricas como una ejecución nueva.

La validación congelada conserva exactamente los bytes del candidato. El runtime
completo se conserva solo como fixture de contrato de tests, fuera de los imports
del adaptador. Los módulos compartidos de autorización, manifiesto y política
del rover son idénticos entre ambas revisiones. Ningún archivo del worktree
candidato se ha escrito.
