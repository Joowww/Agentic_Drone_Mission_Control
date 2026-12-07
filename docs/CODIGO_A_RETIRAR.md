# Código retirado y código pendiente de retirar

## Retirada del 7 de diciembre de 2026

Se han retirado **51 módulos** y **26 ficheros de pruebas** que solo probaban esos módulos. El código sigue en la historia de git y en la etiqueta `v1.1.0`. Las evidencias (`evaluation/`, resultados y conjuntos de datos) no se han tocado.

Criterio: se retira un módulo cuando ningún código que se mantiene lo importa, lo ejecuta por ruta (`python fichero.py`, `-m módulo`) ni lo usa como banco de pruebas de un test de código vigente. La primera pasada (solo importaciones estáticas) daba 82 candidatos; la batería completa mostró 31 que sí se usaban de esas otras formas, y se han conservado.

Módulos retirados:

- `agents/mission_parser.py`
- `graph/mission_graph.py`
- `graph/nodes.py`
- `graph/routes.py`
- `graph/state.py`
- `multiagent/benchmark/detector_cmp.py`
- `multiagent/benchmark/detector_cmp_opencv.py`
- `multiagent/benchmark/integration_v2_evidence.py`
- `multiagent/benchmark/rover_adapter_evidence.py`
- `multiagent/benchmark/two_drone_eval.py`
- `multiagent/handoff.py`
- `multiagent/integration_smoke.py`
- `multiagent/observation_contract.py`
- `multiagent/opik_op1.py`
- `multiagent/opik_pilots.py`
- `multiagent/sitl_events.py`
- `multiagent/supervisor/academic_demo.py`
- `multiagent/supervisor/adaptation_scenarios.py`
- `multiagent/supervisor/observation_scenarios.py`
- `multiagent/supervisor/task_observer_examples.py`
- `observability/obs/evidence.py`
- `observability/obs/explain.py`
- `observability/obs/hermes_adapter.py`
- `observability/obs/langgraph_adapter.py`
- `observability/obs/ledger.py`
- `observability/obs/lineage.py`
- `observability/obs/mission_demo.py`
- `observability/obs/openmct_contract.py`
- `observability/obs/opik_emitter.py`
- `observability/obs/opik_evaluation.py`
- `observability/obs/opik_projection.py`
- `observability/obs/opik_sdk_validate.py`
- `observability/obs/otel.py`
- `observability/obs/outcome_report.py`
- `observability/obs/perception_chain.py`
- `observability/obs/pj_lab.py`
- `observability/obs/pj_validate.py`
- `observability/obs/plotjuggler.py`
- `observability/obs/sequence_demo.py`
- `observability/obs/telemetry.py`
- `observability/obs/toni_view.py`
- `observability/obs/toni_view_v2.py`
- `observability/obs/tool_contract.py`
- `observability/obs/tracer_adapter.py`
- `observability/obs/trajectory_batch.py`
- `observability/obs/trajectory_report.py`
- `observability/obs/uav_metrics.py`
- `replanning/mission_replanner.py`
- `reporting/mission_report.py`
- `safety/mission_validator.py`
- `tools/demo_toni_offline.py`

Conservados tras comprobarlo (banco de pruebas de tests vigentes, ejecución por ruta o importados por `opik_phase2`):

- `multiagent/benchmark/agents_pilot.py`
- `multiagent/benchmark/experiments.py`
- `multiagent/benchmark/m4_pilot.py`
- `multiagent/benchmark/milestone.py`
- `multiagent/benchmark/pilot.py`
- `multiagent/camera_observation.py`
- `multiagent/capabilities.py`
- `multiagent/card_detector.py`
- `multiagent/demo.py`
- `multiagent/drone_schedule.py`
- `multiagent/frames2d.py`
- `multiagent/historical_identifiers.py`
- `multiagent/integration_battery.py`
- `multiagent/isolation.py`
- `multiagent/isolation_worker.py`
- `multiagent/model_allocator.py`
- `multiagent/precision_demo.py`
- `multiagent/replay.py`
- `multiagent/rover_contract_local.py`
- `multiagent/rover_goal_contract.py`
- `multiagent/rover_handoff.py`
- `multiagent/rover_handoff_fixtures.py`
- `multiagent/rover_mission_payload_bridge.py`
- `multiagent/rover_sitl_interfaces.py`
- `multiagent/rover_snapshot_runner.py`
- `multiagent/rover_v2_bridge.py`
- `multiagent/scenarios.py`
- `multiagent/synthetic_scenes.py`
- `multiagent/two_drone_demo.py`
- `multiagent/vision_image.py`
- `observability/obs/contract.py`

Pendientes: el servidor MCP antiguo (`tools/hermes_mcp_server.py` y su superficie), que ya solo usan los ensayos registrados del capturador de Hermes, y las herramientas del rover ROS 2 (grupo G7), que se moverán o retirarán con la simplificación del ciclo de vida (D7-2).

---

## Inventario de la revisión de diciembre de 2026 (bloque B7 del plan de migración). **No se ha retirado nada.**
Al comprobarlo, el plan inicial resultó demasiado agresivo, por tres motivos:

- el supervisor y la evaluación aún importan parte de la línea histórica (orquestador, misión integrada, benchmark);
- el contenedor de planificación usa todavía el servidor MCP «histórico» (`tools/hermes_mcp_server.py`);
- 64 ficheros de pruebas tocan los candidatos, entre ellos las pruebas que sostienen los resultados publicados del benchmark.

Retirar significa borrar del árbol. El código sigue en la historia de git y en la etiqueta `v1.1.0`.
Cada retirada se hará con sus pruebas, en un commit propio y con la decisión del autor.

## Candidatos sin ninguna referencia desde código que se mantiene

| Fichero | Grupo |
|---|---|
| `agents/mission_parser.py` | G1: Línea MissionOrchestrator y misión integrada offline |
| `graph/mission_graph.py` | G1: Línea MissionOrchestrator y misión integrada offline |
| `graph/nodes.py` | G1: Línea MissionOrchestrator y misión integrada offline |
| `graph/routes.py` | G1: Línea MissionOrchestrator y misión integrada offline |
| `graph/state.py` | G1: Línea MissionOrchestrator y misión integrada offline |
| `multiagent/benchmark/agents_pilot.py` | G1: Línea MissionOrchestrator y misión integrada offline |
| `multiagent/benchmark/detector_cmp.py` | G1: Línea MissionOrchestrator y misión integrada offline |
| `multiagent/benchmark/detector_cmp_opencv.py` | G1: Línea MissionOrchestrator y misión integrada offline |
| `multiagent/benchmark/experiments.py` | G1: Línea MissionOrchestrator y misión integrada offline |
| `multiagent/benchmark/integration_v2_evidence.py` | G1: Línea MissionOrchestrator y misión integrada offline |
| `multiagent/benchmark/m4_pilot.py` | G1: Línea MissionOrchestrator y misión integrada offline |
| `multiagent/benchmark/milestone.py` | G1: Línea MissionOrchestrator y misión integrada offline |
| `multiagent/benchmark/pilot.py` | G1: Línea MissionOrchestrator y misión integrada offline |
| `multiagent/benchmark/rover_adapter_evidence.py` | G1: Línea MissionOrchestrator y misión integrada offline |
| `multiagent/benchmark/two_drone_eval.py` | G1: Línea MissionOrchestrator y misión integrada offline |
| `multiagent/camera_observation.py` | G5: Percepción sintética y cámara |
| `multiagent/card_detector.py` | G5: Percepción sintética y cámara |
| `multiagent/drone_schedule.py` | G5: Percepción sintética y cámara |
| `multiagent/frames2d.py` | G5: Percepción sintética y cámara |
| `multiagent/handoff.py` | G6: Puentes rover y baterías de integración de noviembre |
| `multiagent/historical_identifiers.py` | G6: Puentes rover y baterías de integración de noviembre |
| `multiagent/integration_battery.py` | G6: Puentes rover y baterías de integración de noviembre |
| `multiagent/integration_smoke.py` | G6: Puentes rover y baterías de integración de noviembre |
| `multiagent/isolation.py` | G6: Puentes rover y baterías de integración de noviembre |
| `multiagent/isolation_worker.py` | G6: Puentes rover y baterías de integración de noviembre |
| `multiagent/model_allocator.py` | G1: Línea MissionOrchestrator y misión integrada offline |
| `multiagent/observation_contract.py` | G6: Puentes rover y baterías de integración de noviembre |
| `multiagent/opik_op1.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `multiagent/opik_pilots.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `multiagent/precision_demo.py` | G4: Demos, vistas para Toni y escenarios de ejemplo |
| `multiagent/replay.py` | G6: Puentes rover y baterías de integración de noviembre |
| `multiagent/rover_contract_local.py` | G6: Puentes rover y baterías de integración de noviembre |
| `multiagent/rover_goal_contract.py` | G6: Puentes rover y baterías de integración de noviembre |
| `multiagent/rover_handoff.py` | G6: Puentes rover y baterías de integración de noviembre |
| `multiagent/rover_handoff_fixtures.py` | G6: Puentes rover y baterías de integración de noviembre |
| `multiagent/rover_mission_payload_bridge.py` | G6: Puentes rover y baterías de integración de noviembre |
| `multiagent/rover_sitl_interfaces.py` | G6: Puentes rover y baterías de integración de noviembre |
| `multiagent/rover_snapshot_runner.py` | G6: Puentes rover y baterías de integración de noviembre |
| `multiagent/rover_v2_bridge.py` | G6: Puentes rover y baterías de integración de noviembre |
| `multiagent/sitl_events.py` | G6: Puentes rover y baterías de integración de noviembre |
| `multiagent/supervisor/academic_demo.py` | G4: Demos, vistas para Toni y escenarios de ejemplo |
| `multiagent/supervisor/adaptation_scenarios.py` | G4: Demos, vistas para Toni y escenarios de ejemplo |
| `multiagent/supervisor/observation_scenarios.py` | G4: Demos, vistas para Toni y escenarios de ejemplo |
| `multiagent/supervisor/task_observer_examples.py` | G4: Demos, vistas para Toni y escenarios de ejemplo |
| `multiagent/synthetic_scenes.py` | G5: Percepción sintética y cámara |
| `multiagent/two_drone_demo.py` | G4: Demos, vistas para Toni y escenarios de ejemplo |
| `multiagent/vision_image.py` | G5: Percepción sintética y cámara |
| `observability/obs/contract.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/evidence.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/explain.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/hermes_adapter.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/langgraph_adapter.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/ledger.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/lineage.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/mission_demo.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/openmct_contract.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/opik_emitter.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/opik_evaluation.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/opik_projection.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/opik_sdk_validate.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/otel.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/outcome_report.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/perception_chain.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/pj_lab.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/pj_validate.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/plotjuggler.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/sequence_demo.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/telemetry.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/toni_view.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/toni_view_v2.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/tool_contract.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/tracer_adapter.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/trajectory_batch.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/trajectory_report.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `observability/obs/uav_metrics.py` | G3: Pilotos y paneles de Opik / LangSmith / OTel / PlotJuggler |
| `replanning/mission_replanner.py` | G1: Línea MissionOrchestrator y misión integrada offline |
| `reporting/mission_report.py` | G1: Línea MissionOrchestrator y misión integrada offline |
| `safety/mission_validator.py` | G1: Línea MissionOrchestrator y misión integrada offline |
| `tools/demo_toni_offline.py` | G4: Demos, vistas para Toni y escenarios de ejemplo |

## Candidatos aplazados (aún referenciados)

| Fichero | Grupo |
|---|---|
| `multiagent/capabilities.py` | G2 |
| `multiagent/demo.py` | G4 |
| `multiagent/geometry.py` | G5 |
| `multiagent/mcp_planning_server.py` | G2 |
| `multiagent/opik_phase2.py` | G3 |
| `multiagent/plan_semantics.py` | G5 |
| `multiagent/scenarios.py` | G2 |
| `observability/local_planning_demo.py` | G3 |
| `tools/ardurover_contract_adapter.py` | G7 |
| `tools/execution_reconciliation.py` | G2 |
| `tools/guarded_demo.py` | G4 |
| `tools/hermes_mcp_server.py` | G2 |
| `tools/jetracer_dry_run_adapter.py` | G7 |
| `tools/legacy_administrative_retirement.py` | G2 |
| `tools/mission_external_view.py` | G2 |
| `tools/mission_response_views.py` | G2 |
| `tools/mission_state.py` | G2 |
| `tools/multiagent_drone_sequence.py` | G4 |
| `tools/reconciliation_observer.py` | G2 |
| `tools/rover_agent_adapter.py` | G7 |
| `tools/rover_demo_session.py` | G4 |
| `tools/rover_failsafe_metrics.py` | G7 |
| `tools/rover_first_meter_evaluator.py` | G7 |
| `tools/rover_local_authorization.py` | G7 |
| `tools/rover_mavlink_parameters.py` | G7 |
| `tools/rover_mission_payload.py` | G7 |
| `tools/rover_passive_parameters.py` | G7 |
| `tools/rover_passive_report.py` | G7 |
| `tools/rover_payload_executor_adapter.py` | G7 |
| `tools/rover_pipe_latency.py` | G7 |
| `tools/rover_post_reboot_close.py` | G7 |
| `tools/rover_residual_reconciliation.py` | G7 |
| `tools/rover_sitl_readiness.py` | G7 |
| `tools/rover_vehicle_contract.py` | G7 |
| `tools/rover_xrce_trace/passive_trial.py` | G7 |
| `tools/rover_xrce_trace/peer-build-2026-10-24/verify.py` | G7 |
| `tools/rover_xrce_trace/prelaunch_recovery.py` | G7 |
| `tools/rover_xrce_trace/prepare.py` | G7 |
| `tools/rover_xrce_trace/prepare_identity.py` | G7 |
| `tools/rover_xrce_trace/prepare_model.py` | G7 |
| `tools/rover_xrce_trace/prepare_status.py` | G7 |
| `tools/rover_xrce_trace/prepare_timing.py` | G7 |
| `tools/rover_xrce_trace/reader_compat/present_recovery_window_v1.py` | G7 |
| `tools/rover_xrce_trace/reader_compat/present_resources_v1.py` | G7 |
| `tools/rover_xrce_trace/reader_compat/process_readers_r1/sim_processes.py` | G7 |
| `tools/rover_xrce_trace/reader_compat/process_readers_v1/sim_processes.py` | G7 |
| `tools/rover_xrce_trace/reader_compat/process_readers_v2/sim_processes.py` | G7 |
| `tools/rover_xrce_trace/reader_pin_successor_design.py` | G7 |
| `tools/simulation_control.py` | G2 |

## Necesarios hoy (usados por código que se mantiene)

- `models/__init__.py`
- `multiagent/benchmark/__init__.py`
- `multiagent/benchmark/failures.py`
- `multiagent/benchmark/run.py`
- `multiagent/evaluation.py`
- `multiagent/execution_handoff.py`
- `multiagent/integrated_mission.py`
- `multiagent/mission_coordinator.py`
- `multiagent/offline_execution.py`
- `multiagent/orchestrator.py`
- `multiagent/supervisor/agent_demo.py`
- `multiagent/supervisor/generative_demo.py`
- `multiagent/supervisor/pipeline_demo.py`
- `tools/__init__.py`
