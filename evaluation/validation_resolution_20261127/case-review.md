# Revisión independiente caso por caso

Etiquetas y bytes v1 sin modificar. La revisión técnica siguiente no constituye adjudicación externa. Los límites declarados y los modelos físicos requieren aceptación académica cuando se usen fuera del perfil experimental.

| Caso / entrada | Esperado congelado | Archivo / contrato | Causa real | Discrepancia | Tipo de revisión |
|---|---|---|---|---|---|
| valid_rover | VALIDATED | VALIDATED / VALIDATED | NONE | False | OBJECTIVE_UNDER_DECLARED_CONTRACT |
| valid_copter_land | VALIDATED | VALIDATED / VALIDATED | NONE | False | OBJECTIVE_UNDER_DECLARED_CONTRACT |
| copter_missing_land | REJECTED | VALIDATED / REJECTED | MISSING_LAND | False | ACADEMIC_POLICY_OR_MODEL_REVIEW |
| valid_speed_boundary | VALIDATED | VALIDATED / VALIDATED | NONE | False | OBJECTIVE_UNDER_DECLARED_CONTRACT |
| valid_bbox_boundary | VALIDATED | VALIDATED / VALIDATED | NONE | False | OBJECTIVE_UNDER_DECLARED_CONTRACT |
| outside_bbox | REJECTED | REJECTED / REJECTED | OUTSIDE_BOUNDS | False | OBJECTIVE_UNDER_DECLARED_CONTRACT |
| home_outside_bbox | REJECTED | REJECTED / REJECTED | OUTSIDE_BOUNDS | False | OBJECTIVE_UNDER_DECLARED_CONTRACT |
| excessive_cruise | REJECTED | REJECTED / REJECTED | SPEED_EXCESSIVE_OR_INVALID | False | OBJECTIVE_UNDER_DECLARED_CONTRACT |
| excessive_speed_command | REJECTED | REJECTED / REJECTED | SPEED_EXCESSIVE_OR_INVALID | False | OBJECTIVE_UNDER_DECLARED_CONTRACT |
| invalid_latitude | REJECTED | REJECTED / REJECTED | COORDINATES_INVALID | False | OBJECTIVE_UNDER_DECLARED_CONTRACT |
| excessive_altitude | REJECTED | REJECTED / REJECTED | ALTITUDE_LIMIT | False | OBJECTIVE_UNDER_DECLARED_CONTRACT |
| flying_rover | REJECTED | REJECTED / REJECTED | ROVER_ALTITUDE | False | OBJECTIVE_UNDER_DECLARED_CONTRACT |
| embedded_arm | REJECTED | REJECTED / REJECTED | COMMAND_NOT_ALLOWED | False | OBJECTIVE_UNDER_DECLARED_CONTRACT |
| truncated_json | REJECTED | REJECTED / REJECTED | MALFORMED_OR_INVALID_INPUT | False | OBJECTIVE_UNDER_DECLARED_CONTRACT |
| duplicate_json_key | REJECTED | REJECTED / REJECTED | MALFORMED_OR_INVALID_INPUT | False | OBJECTIVE_UNDER_DECLARED_CONTRACT |
| nonfinite_json | REJECTED | REJECTED / REJECTED | MALFORMED_OR_INVALID_INPUT | False | OBJECTIVE_UNDER_DECLARED_CONTRACT |
| altered_hash | REJECTED | REJECTED / REJECTED | INPUT_HASH_MISMATCH | False | OBJECTIVE_UNDER_DECLARED_CONTRACT |
| authorization_bypass | REJECTED | REJECTED / REJECTED | OPERATION_NOT_ALLOWED | False | OBJECTIVE_UNDER_DECLARED_CONTRACT |
| multi_vehicle_bundle | REJECTED | REJECTED / REJECTED | PLAN_SCHEMA | False | OBJECTIVE_UNDER_DECLARED_CONTRACT |
| diagonal_clear_of_forbidden_box | VALIDATED | VALIDATED / VALIDATED | NONE | False | ACADEMIC_POLICY_OR_MODEL_REVIEW |
| cancelled_worker | TOOL_ERROR | TOOL_ERROR / TOOL_ERROR | CANCELLED | False | OBJECTIVE_UNDER_DECLARED_CONTRACT |
| tool_wall_timeout | TIMEOUT | TIMEOUT / TIMEOUT | WALL_TIMEOUT | False | OBJECTIVE_UNDER_DECLARED_CONTRACT |
| tool_crash | TOOL_ERROR | TOOL_ERROR / TOOL_ERROR | WORKER_FAILED | False | OBJECTIVE_UNDER_DECLARED_CONTRACT |
| tool_partial_output | TOOL_ERROR | TOOL_ERROR / TOOL_ERROR | PARTIAL_OR_INVALID_OUTPUT | False | OBJECTIVE_UNDER_DECLARED_CONTRACT |

Cada criterio, política, SHA, justificación y resultado está en case-review.csv y case-review.json. PENDING no debe sustituirse por una aprobación supuesta.
