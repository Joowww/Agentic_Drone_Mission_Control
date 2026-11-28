# Contrato de los roles agénticos con el ejecutor multivehículo existente

Base revisada: `integration/multivehicle-staging-candidate`, commit
`92145a41f8011b1e0a782dfa622c27b048f909b8`. Rama hija independiente:
`integration/agent-contracts-offline`. El worktree del ejecutor no se modifica.
No se implementa otro ejecutor MAVLink, coordinador, autorizador o adaptador SITL.
Esta preparación añade pruebas de compatibilidad y documentación sobre el código
existente, sin activar modelos remotos, red ni vuelos.

## Responsabilidades existentes

| Función | Implementación reutilizada | Salida y autoridad |
|---|---|---|
| Supervisor Agent | `multiagent.supervisor.graph.Supervisor.plan` (LangGraph) | reconciliación de intención, delegación, validación, propuesta y manifiesto; cero órdenes, autorización pendiente |
| Drone Agent | `multiagent.supervisor.agents.DroneAgent.propose`, `joint_aerial_plan`, `multiagent.drone_agent.plan_aerial` | propuesta FEASIBLE/INFEASIBLE por vehículo/sector y planes ArduCopter validados; no abre vehículo |
| Rover Agent | `multiagent.supervisor.agents.RoverAgent.propose`, `rover_route.plan_rover_route` | propuesta terrestre con límites declarados y plan ArduRover; no contiene órdenes aéreas |
| Validación de entrega | `plans.check_manifest`, `plan_dispatch.dispatch_mission` | hashes y perfil de ejecutor; validación no equivale a aprobación |
| Autorización | `supervisor.approval` y gate del ejecutor existente | registros humanos por misión, vehículo, plan, sesión y vigencia; no producidos por agentes |
| Ejecución | `multi_vehicle.run_mission` y `sitl_mavlink_adapter` existentes | única coordinación y ruta de comandos, dependencias y admisión acreditada |
| Observación | resultados/telemetría y verificadores existentes | diferencia planificación, simulación, ejecución real e incompletitud |

## Documentos que intercambiar

- Intención: `supervisor.scenario.Intent`, contrato `tfg.multiagent.supervisor-intent/1`
  (`supervisor.scenario.INTENT_SCHEMA`),
  petición original, escenario, vehículos/puntos declarados y procedencia del modelo.
  Campos desconocidos no conceden autoridad. La lectura determinista reconcilia la intención.
- `proposal.json`: `tfg.multiagent.supervisor-plan/1`, mission_id, estado, motivos,
  plan y validaciones, desviaciones, `movement_authorized=false`, `commands_sent=0`.
- `manifest.json`: `tfg.multiagent.mission-manifest/1`, scenario_id, mission_id,
  created_at UTC, intent/proposal/manifest SHA-256, vehículos y referencias path/hash
  de `.plan` y `.mission.json`, dependencias y orden. Reutilizar exactamente los
  bytes del exportador existente; no regenerar ni traducir planes después del sello.
- Propuestas de especialistas: `{agent, vehicle_id, sector_id/point_sequence,
  status, reasons/findings, checks, mission_sha256/...}` según los retornos actuales.
  No introducir un formato paralelo de comandos ni dar valor de permiso a FEASIBLE.
- `decisions.json`: decisiones del supervisor con stage, decision, detail y `at` UTC.
- `trace/events.jsonl`: `tfg.supervisor.event/1`, mission_id, run_id, span_id,
  parent_span_id, vehículo/hash cuando corresponda, `at`, event, status, detalle,
  sequence, previous_hash y event_hash. Mantener su ancla events-integrity.json.
  No inferir de un evento de planificación que un vehículo se movió.
- Ejecución: execution_id nuevo, aprobaciones externas y plan hash exacto; salidas
  del coordinador con data_kind/backend, estados y telemetría observada. La prueba
  offline conserva `COMPLETED_SIMULATED_ADAPTERS`, nunca éxito SITL real.

SYSID/puertos no se deducen de nombres ni de texto del modelo: proceden del
registro y bindings existentes (`drone_01`, `drone_02`, `rover_01`). Una propuesta
no puede retargetear una aprobación. El rover espera a que terminen los drones
según las dependencias existentes. Fracaso, plan alterado, falta de aprobación o
sesión repetida mantienen los rechazos del ejecutor.

## Pruebas preparadas

`tests/test_agent_executor_contracts.py` llama al Supervisor y a sus dos tipos de
especialista reales, entrega sus planes sin cambios al `DeterministicSimAdapter`
existente y comprueba los contratos, correlación temporal, hashes, dependencias,
ausencia de aprobación implícita, alteración de planes/permisos/eventos y replay.
El operador de pruebas crea fixtures OFFLINE_FIXTURE_ONLY explícitos fuera de los
agentes. Un fixture impide connect/connect_ex/bind/sendto durante estas pruebas.
No se importa ni se instancia el adaptador MAVLink real para ejecutarlas.

```bash
python -m pytest tests/test_agent_executor_contracts.py tests/test_supervisor_multi_vehicle.py tests/test_supervisor_sitl_native_mission.py tests/test_supervisor_integration.py -q
```

Estos tests acreditan compatibilidad offline y no sustituyen los vuelos/evidencias
previos del ejecutor. Ningún resultado nuevo se presenta como vuelo o llamada LLM.

## Qué falta para conectar las tres funciones agénticas a SITL real

1. Acordar la versión de contratos y revisar esta rama contra el HEAD futuro del
   ejecutor. Importar los tests/documentos mediante commits normales en una nueva
   candidata, conservando historia y evidencias. No tocar su worktree activo.
2. La entrada modelada del supervisor ya dispone de `providers.model_intent` y
   `Supervisor.plan(model_intent=..., intent_provenance=...)`, con reconciliación.
   Los wrappers DroneAgent/RoverAgent de este supervisor son planificadores
   deterministas. Los bucles LLM por rol de `multiagent.llm_agents` pertenecen al
   MissionOrchestrator existente: no están conectados automáticamente al supervisor
   multivehículo. Falta adaptar sus propuestas a las interfaces existentes de
   asignación/revisión, con sus gates y presupuesto, sin añadir otra coordinación.
3. Acreditar con adaptadores de modelo offline/simulados que esos hooks de
   especialistas preservan refusals, límites, procedencia y estados pendientes;
   después validar por separado proveedores reales y calidad de sus propuestas.
   Esta rama no afirma que ya haya tres LLM operando conjuntamente sobre SITL.
4. Entregar la misión sellada al ejecutor existente después de validarla con el
   perfil explícito SITL_NATIVE para el rover; mantener el perfil por defecto y
   sus límites sin ampliación automática. No usar el perfil físico como sustituto.
5. Un operador independiente debe acreditar aislamiento/admisión y emitir nuevas
   autorizaciones por vehículo/plan/sesión. Los agentes solo proponen y supervisan;
   no crear aprobaciones, no llamar execute desde MCP ni copiar permisos de fixtures.
6. Una futura campaña expresamente autorizada conectará el adaptador real existente,
   verificará datos/identidades, observará finalización y desarmado, y conservará
   métricas/telemetría/recibos mediante verificadores existentes. Aquí no se ejecuta.
7. SafeFlight continúa como consumidor de información de solo lectura; este contrato
   no le añade otro camino MAVLink desde agentes o supervisor.

La conservación de estas barreras es requisito de integración, no una afirmación
de seguridad física. Los nombres Hermes, LangGraph, LLM y MCP son tecnologías del
proyecto y mantienen sus nombres técnicos.

## Resultado local

90 pruebas offline aprobadas el 28/11/2026: 14 nuevas comprobaciones de intercambio
agente/ejecutor y 76 regresiones existentes del supervisor, coordinador y perfil
SITL nativo. Cero nuevos vuelos, conexiones de vehículo o llamadas de modelo.
Informe JUnit externo: `agent-contracts-offline-results.xml` junto al entorno TFG.
Solo cambian este documento y `tests/test_agent_executor_contracts.py`; no cambia
ningún archivo de ejecución, autorización, coordinador o implementación de agentes.
