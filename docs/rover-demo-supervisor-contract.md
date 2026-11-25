# Rover demonstration and supervisor integration

Status: NOT_EXECUTED for the one-metre movement and for QGC mission execution.
The successful prior passive observation is evidence of startup/telemetry only.

## Available interfaces (inspected at compatibility commit 940a881cb)

`inputs.qgroundcontrol_adapter.load_qgroundcontrol_plan(file_path, context)`
returns QGroundControlImportResult with MissionDefinition in `mission`, import
`warnings`, `planned_home_amsl_m`, `source_item_count` and `imported_waypoint_count`.
The context is QGroundControlImportContext; do not invent missing battery/weather
state or frame calibration. The existing importer is a planning input, not an
execution authorization. It can skip unsupported commands with warnings: the
ground execution boundary must reject such plans rather than silently skip them.

The inspected ardurover_one_meter.plan has firmwareType 3, vehicleType 10,
one SimpleItem NAV_WAYPOINT (16), frame 3, no TAKEOFF. Its cruiseSpeed is 0.3 m/s,
which exceeds the first trial contract (0.10 m/s); do not silently execute or
rewrite it under that trial's approval. Preserve the exact source plan SHA-256.

Existing safe control is RoverControlCore navigation through the typed ROS 2
adapter/private pipe. First-navigation uses one accredited local odom goal;
that is NOT an uploaded or completed QGC mission. The demo permits one consumed
control grant, not a loop of separately armed goals under one-metre approval.

## Next plan execution contract, after the authentic first metre

Reuse the importer and deterministic mission validation. Require ArduPilot UGV,
firmwareType 3, vehicleType 10, explicit supported commands/frames and no aerial
actions. Bind source bytes/hash, vehicle, current lifecycle/image/container,
complete waypoint sequence, limits, geographic-to-odom evidence and authority.
Geographic coordinates cannot be treated as odom coordinates; numerical ENU
conversion alone is not an accredited frame transform.

The supervisor can already submit `.plan` to planning/import and inspect warnings.
Execution must remain NOT_EXECUTED/BLOCKED until the ground adapter, full route
authorization and frame evidence exist. Reuse the same safe core/ARM/stop path;
never add a second MAVLink or arming path.

Prepare a later three-leg synthetic test using local offsets (0,0)->(1,0)->
(1,1)->(0,1), then generate the corresponding geographic plan only from an
explicit verified frame. Every leg is 1 m, larger than the 0.15 m acceptance
tolerance. This is a test design, not real motion evidence or approval. A route
requires a new complete mission scope; do not reuse the first-metre grant.

Final execution results must distinguish COMPLETED, FAILED, INCOMPLETE and
NOT_EXECUTED, retain plan-original and plan-executed hashes, per-waypoint motion
evidence, sampled path/net distances, stop/disarm, protected closure and logs.
Use the existing safeflight.sitl-result/receipt contracts for later Desktop
integration. No result or receipt authorizes physical operations.

No multiagent input/exporter/supervisor file is changed by this preparation.

## Supervisor request: tfg.rover.plan-mission-execution/1

Prepared integration contract; no execution handler is claimed by this document.
The existing supervisor input remains multiagent.mission_inputs.from_qgc_plan;
readiness feedback remains multiagent.rover_agent.sitl_readiness_feedback.
Importing or planning a mission must never be reported as execution.

The future execution request must carry these fields, all mandatory at admission:

- schema: literal tfg.rover.plan-mission-execution/1.
- request_id: unique request identifier; vehicle_id: the selected rover identity.
- plan: path, sha256 of exact original bytes, firmware_type=3, vehicle_type=10.
- execution_binding: session_id, engine_id, container_id, image_id,
  container_created_at, container_started_at and host_boot_id, verified live.
- route: complete ordered imported waypoints with original item indices, command,
  frame and parameters; supported command/frame allowlist must be explicit.
- frame_evidence: reference to the verified geographic/local-odom transform and
  its SHA-256; never substitute an assumed orientation or ENU origin.
- limits: approved speed, distance, lateral and stop limits for the complete route.
- authority: references to independent START, scoped SITL policy, motion,
  stop/disarm and restoration approvals bound to the same execution_binding.

Reject missing bindings, skipped or unsupported items, import warnings requiring
clarification, changed plan hashes, incompatible vehicle/firmware, stale evidence
or limits exceeding approval. A request alone confers no authority. The current
one-metre grant cannot authorize a full route or a second armed goal. The example
with cruiseSpeed=0.30 remains blocked by the demo limit 0.10 m/s; no silent rewrite.

Execution output must reuse safeflight.sitl-result v1 and its receipt contract,
not invent a second result format. Keep original/executed hashes distinct and
report NOT_EXECUTED until actual authorized motion is evidenced. The receipt
proves shared-key authentication, not that simulation really happened.

## Prepared first-metre rehearsal (offline only)

Use tools.rover_demo_control.CONTRACT, not the broader original first-navigation
defaults: GUIDED after stationary checks, then verified ARM, at most 0.10 m/s.
Measure the current quaternion and project its horizontal heading; target is
initial pose plus 1.0 m along that heading. Longitudinal tolerance is +/-0.15 m,
lateral abort 0.15 m, absolute departure abort 1.50 m. Never raise speed to overcome
no movement. Missing/stale Status or odometry aborts admission/control.

Finish with zero velocity, HOLD, observed speed <=0.02 m/s for >=3 s and verified
DISARM, then protected closure inside 300 s with at least the existing 30 s closure
reserve. Current source-specific failsafe provenance must pass before admission.
Do not force the run if readiness leaves insufficient time.

Permission order when eligible: prepare one fresh control START scope; obtain its
START approval plus the separate declarations returned by
rover_demo_control.declarations(scope): AUTHORIZE_ROVER_DEMO_SITL_POLICY,
AUTHORIZE_ROVER_SITL_TRIAL, AUTHORIZE_ROVER_DEMO_STOP_DISARM and
AUTHORIZE_ROVER_DEMO_RESTORE_POLICY. No live hashes are generated while NO-GO.
The temporary authority is confined to the existing owning call context and must
be cleared on normal return or exception; global flags stay True/False/False.

## Diagnostic decision for b3040dee-55b1-462b-994b-7af12cc4c7b3

NO-GO. Status callbacks=0; odometry callbacks=3234 but gated from retention;
RPC requests=0 because RPC waits for Status. Native writer/replier creation in
87 is evidenced, but it is not equivalent to sample delivery or service availability.
The socket scan error predates shutdown and ends at /proc/170/stat; its saved
journal cannot distinguish a zombie from malformed stat data. It does not prove
that agent PID72 died. No transport/QoS/namespace root cause is established.
No protected START or movement authorization is requested without a demonstrated
correction. The detailed evidence index is in evaluation/
rover_demo_diagnostic_start_20261124T202900Z/status-rpc-decision.json.

For a demonstration, label planning, QGC import, deterministic checks and offline
controller tests as offline. Show the recorded successful passive Gazebo/MAVLink/
odometry run as prior evidence, not a new live execution or completed ground mission.
