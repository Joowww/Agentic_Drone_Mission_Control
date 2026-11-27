# Trazabilidad de evidencias

Retrospective evidence index, NOT new historical events. Available stages and missing links remain explicit; states are preserved from each source.

| Ejecución | Estado | request | interpretation | plan | mcp_analysis | validation | decision | execution | telemetry | report |
|---|---|---|---|---|---|---|---|---|---|---|
| RECORDED_GAZEBO_ROVER | PLAN_MISSION_COMPLETED | OBSERVED | PARTIAL | OBSERVED | POSTHOC | OBSERVED | OBSERVED | OBSERVED | OBSERVED | OBSERVED |
| RECORDED_ARDUCOPTER_SITL | INTERRUPTED_WITHOUT_LAND_DISARM | NOT_RECORDED | NOT_RECORDED | PARTIAL | NOT_RECORDED | NOT_RECORDED | PARTIAL | OBSERVED | OBSERVED | OBSERVED |
| RECORDED_ARDUCOPTER_SITL_HARNESS | LAND_DISARM_CONFIRMED_IN_HARNESS_REPORT | PARTIAL | NOT_RECORDED | PARTIAL | NOT_RECORDED | OBSERVED | PARTIAL | OBSERVED | SUMMARY_ONLY | OBSERVED |
| SIMULATED_ADAPTER | COMPLETED_SIMULATED_ADAPTERS | OBSERVED | OBSERVED | OBSERVED | OBSERVED | OBSERVED | OBSERVED | OBSERVED | OBSERVED | OBSERVED |

POSTHOC no se cuenta como validación previa. SUMMARY_ONLY no representa telemetría cruda. PARTIAL no demuestra causalidad completa.

El multivehículo enlaza la cadena documental completa por misión/hash, con datos SIMULATED_ADAPTER. Las cadenas históricas mantienen sus huecos.
