#!/usr/bin/env bash

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
(cd "$PROJECT_DIR" && "$PROJECT_DIR/.venv/bin/python" -m tools.simulation_lifecycle verify)

CONTAINER="tfg-ardupilot-gazebo"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

exec 9>/tmp/tfg_simulation_control.lock
if ! flock -n 9; then
    echo "[ERROR] Another simulation lifecycle operation is in progress."
    exit 1
fi

# Close modes are exclusive and checked before any inspection, copy or signal:
#   PASSIVE    exact inherited owner, execution, init generation and process inventory.
#              Legacy unmarked state and mixed modes are refused, without general fallback.
#   DIAGNOSTIC (descriptor AND boot): the pinned reader selects exactly that session. A descriptor without its
#              boot would degrade to the general project selection, and a boot without descriptor is malformed.
#   ORDINARY   (none of them): the project's general cleanup; the lifecycle admits it only with no protected
#              session open or uncertain.
PROFILE="${TFG_SIM_PROFILE-two_drones}"
PASSIVE_ENV=()
PASSIVE=false
if [[ -n "${TFG_PASSIVE_SESSION_ID:-}" || -n "${TFG_PASSIVE_SESSION_BOOT_ID:-}" || -n "${TFG_PASSIVE_SESSION_EXECUTION:-}" ]]; then
    if [[ "$PROFILE" != "rover_only" || -n "${TFG_DIAGNOSTIC_CLOSE_TARGET:-}" || -n "${TFG_DIAGNOSTIC_CLOSE_BOOT_ID:-}" ]]; then
        echo "[BLOCKED] PASSIVE_STOP_OWNERSHIP_UNVERIFIABLE: mixed mode or wrong profile." >&2
        exit 3
    fi
    PASSIVE_EXECUTION="$("$PROJECT_DIR/.venv/bin/python" -c '
import json,os
from uuid import UUID
owner=os.environ.get("TFG_PASSIVE_SESSION_ID", "")
boot=os.environ.get("TFG_PASSIVE_SESSION_BOOT_ID", "")
execution=json.loads(os.environ.get("TFG_PASSIVE_SESSION_EXECUTION", "{}"))
cid=execution.get("persistent_identity",{}).get("container_id", "")
if str(UUID(owner))!=owner or not boot or execution.get("container_boot_id")!=boot or len(cid)!=64 or any(c not in "0123456789abcdef" for c in cid) or not execution.get("container_started_at"):
    raise ValueError("Incomplete passive owner/container execution")
print(cid)
print(execution["container_started_at"])
')" || { echo "[BLOCKED] PASSIVE_STOP_OWNERSHIP_UNVERIFIABLE: invalid session execution." >&2; exit 3; }
    CONTAINER="${PASSIVE_EXECUTION%%$'\n'*}"
    EXPECTED_STARTED_AT="${PASSIVE_EXECUTION#*$'\n'}"
    [[ "$(docker inspect -f '{{.State.Running}}' "$CONTAINER")" == "true" ]] || exit 1
    [[ "$(docker inspect -f '{{.State.StartedAt}}' "$CONTAINER")" == "$EXPECTED_STARTED_AT" ]] || exit 1
    PASSIVE=true
    PASSIVE_ENV=(-e "TFG_PASSIVE_SESSION_ID=$TFG_PASSIVE_SESSION_ID"
                 -e "TFG_PASSIVE_SESSION_BOOT_ID=$TFG_PASSIVE_SESSION_BOOT_ID"
                 -e "TFG_PASSIVE_SESSION_EXECUTION=$TFG_PASSIVE_SESSION_EXECUTION")
    # Proposal only: same captured R1 reader for the probe AND selective STOP.
    # This context binds local source consistency; it grants no lifecycle authority.
    TFG_SIM_START_CONTEXT="$(cd "$PROJECT_DIR" && "$PROJECT_DIR/.venv/bin/python" -c '
import hashlib,json,os
from pathlib import Path
from simulation.ros2_gazebo.scripts.sim_processes import PASSIVE_START_SOURCES
root=Path.cwd()
print(json.dumps({"lifecycle_id":os.environ["TFG_PASSIVE_SESSION_ID"],"profile":"rover_only",
 "environment":json.loads(os.environ["TFG_PASSIVE_SESSION_EXECUTION"])["persistent_identity"],
 "passive_source_hashes":{name:hashlib.sha256((root/name).read_bytes()).hexdigest() for name in PASSIVE_START_SOURCES}}))')"
    export TFG_SIM_START_CONTEXT
    STOP_SOURCE_SHA="$("$PROJECT_DIR/.venv/bin/python" -c 'import hashlib,sys;print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$SCRIPT_DIR/stop_sim_backend.sh")"
    PASSIVE_SOURCE_DIR="$(mktemp -d /tmp/tfg-passive-stop.XXXXXXXX)"
    trap 'rm -rf -- "$PASSIVE_SOURCE_DIR"' EXIT
    "$PROJECT_DIR/.venv/bin/python" "$SCRIPT_DIR/sim_processes.py" stage-passive-start --directory "$PASSIVE_SOURCE_DIR"
    passive_stop_source_command() {
        "$PROJECT_DIR/.venv/bin/python" -c 'import hashlib,sys;assert hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest()==sys.argv[2],"STOP source changed"' "$SCRIPT_DIR/stop_sim_backend.sh" "$STOP_SOURCE_SHA"
        (cd "$PASSIVE_SOURCE_DIR" && PYTHONPATH="$PASSIVE_SOURCE_DIR" "$PROJECT_DIR/.venv/bin/python" -B \
            "$PASSIVE_SOURCE_DIR/simulation/ros2_gazebo/scripts/sim_processes.py" "$@" --directory "$PASSIVE_SOURCE_DIR")
    }
    passive_stop_source_command guard-passive-start
    READONLY_PROBE="$(passive_stop_source_command probe-source --probe verify_passive_stop)"
    PROBE_RESULT="$(docker exec "${PASSIVE_ENV[@]}" -e "TFG_SIM_PROFILE=$PROFILE" "$CONTAINER" python3 -c "$READONLY_PROBE")"
    PASSIVE_INIT_TICKS="$("$PROJECT_DIR/.venv/bin/python" -c 'import json,sys; value=json.loads(sys.argv[1])["container_init_ticks"]; assert type(value) is int and value>=0; print(value)' "$PROBE_RESULT")"
    passive_stop_source_command guard-passive-start
    PASSIVE_ENV+=(-e "TFG_PASSIVE_SESSION_INIT_TICKS=$PASSIVE_INIT_TICKS")
    # No docker cp, no reload of a mutable container helper, no general fallback.
    STOP_RUNNER="$(printf '%s' "$READONLY_PROBE" | "$PROJECT_DIR/.venv/bin/python" -c '
import sys
probe=sys.stdin.read()
print(probe.rsplit("print(json.dumps(",1)[0]+"result=m.shutdown();print(json.dumps(result));sys.exit(0 if result[\"success\"] else 1)\n")')"
    passive_stop_source_command guard-passive-start
    docker exec "${PASSIVE_ENV[@]}" -e "TFG_SIM_PROFILE=$PROFILE" "$CONTAINER" python3 -B -c "$STOP_RUNNER" stop
    echo "SIMULATION STOPPED: exact passive session closure confirmed."
    exit 0
fi
if [[ -n "${TFG_DIAGNOSTIC_CLOSE_BOOT_ID:-}" && -z "${TFG_DIAGNOSTIC_CLOSE_TARGET:-}" ]]; then
    echo "[BLOCKED] CLOSE_DESCRIPTOR_MISSING: boot fence given without its close descriptor; nothing signalled." >&2
    exit 3
fi
if [[ -n "${TFG_DIAGNOSTIC_CLOSE_TARGET:-}" && -z "${TFG_DIAGNOSTIC_CLOSE_BOOT_ID:-}" ]]; then
    echo "[BLOCKED] CLOSE_BOOT_MISSING: diagnostic descriptor without its boot fence; no general selection, nothing signalled." >&2
    exit 3
fi

if [[ -n "${TFG_DIAGNOSTIC_CLOSE_TARGET:-}" ]]; then
    CONTAINER="$("$PROJECT_DIR/.venv/bin/python" -c 'import json,os; print(json.loads(os.environ["TFG_DIAGNOSTIC_CLOSE_TARGET"])["manifest"]["container_id"])')"
    # An inspection failure is UNKNOWN, never evidence of a stopped container.
    RUNNING="$(docker inspect -f '{{.State.Running}}' "$CONTAINER")"
    if [[ "$RUNNING" == "false" ]]; then
        echo "[INFO] Exact diagnostic container is stopped; no process cleanup run."
        exit 0
    fi
    [[ "$RUNNING" == "true" ]] || exit 1
fi

if [[ "$PASSIVE" == "false" && -z "${TFG_DIAGNOSTIC_CLOSE_TARGET:-}" ]]; then
    # An inspection failure is UNKNOWN, never evidence of a stopped container.
    if ! RUNNING="$(docker inspect -f '{{.State.Running}}' "$CONTAINER")"; then
        echo "[ERROR] Container state could not be inspected; stop result UNKNOWN." >&2
        exit 1
    fi
    if [[ "$RUNNING" == "false" ]]; then
        echo "[INFO] Container is not running."
        exit 0
    fi
    [[ "$RUNNING" == "true" ]] || { echo "[ERROR] Unexpected container state '$RUNNING'; stop result UNKNOWN." >&2; exit 1; }
fi

# Share exactly the same project ownership, shutdown and final verification as
# start_sim.sh. Includes all launch supervisors and their auxiliary processes.
docker cp "$PROJECT_DIR/tools/simulation_profiles.py" "$CONTAINER:/tmp/tfg_simulation_profiles.py" >/dev/null
docker cp "$SCRIPT_DIR/sim_processes.py" "$CONTAINER:/tmp/tfg_sim_processes.py" >/dev/null
docker exec "${PASSIVE_ENV[@]}" -e TFG_SIM_PROFILE="${TFG_SIM_PROFILE-two_drones}" \
    -e "TFG_DIAGNOSTIC_CLOSE_TARGET=${TFG_DIAGNOSTIC_CLOSE_TARGET:-}" \
    -e "TFG_DIAGNOSTIC_CLOSE_BOOT_ID=${TFG_DIAGNOSTIC_CLOSE_BOOT_ID:-}" \
    "$CONTAINER" python3 /tmp/tfg_sim_processes.py stop

echo "SIMULATION STOPPED: no live processes attributable to the project remain."
