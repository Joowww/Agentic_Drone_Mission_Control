#!/usr/bin/env bash

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)"
(cd "$PROJECT_DIR" && PYTHONPATH="$PROJECT_DIR/gazebo${PYTHONPATH:+:$PYTHONPATH}" "$PROJECT_DIR/.venv/bin/python" -m ros2_gazebo.simulation_lifecycle verify)

CONTAINER="tfg-ardupilot-gazebo"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SIM_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

# Serialize lifecycle operations against the same container, including callers
# whose MCP request has already timed out while the backend is still running.
exec 9>/tmp/tfg_simulation_control.lock
if ! flock -n 9; then
    echo "[ERROR] Another simulation lifecycle operation is in progress."
    exit 1
fi

PROFILE="${TFG_SIM_PROFILE-two_drones}"
profile_field() {
    (cd "$PROJECT_DIR" && PYTHONPATH="$PROJECT_DIR/gazebo${PYTHONPATH:+:$PYTHONPATH}" "$PROJECT_DIR/.venv/bin/python" -m ros2_gazebo.simulation_profiles --profile "$PROFILE" "$1")
}
LAUNCH_PACKAGE="$(profile_field launch-package)"
LAUNCH_FILE="$(profile_field launch-file)"
PORTS_JSON="$(profile_field ports-json)"
PROFILE_TOPICS="$(profile_field status-topics)"
mapfile -t STATUS_TOPICS <<< "$PROFILE_TOPICS"
HOST_LAUNCH="$SIM_DIR/launch/$LAUNCH_FILE"
CONTAINER_SOURCE_LAUNCH="/root/ardu_ws/src/ardupilot_gz/$LAUNCH_PACKAGE/launch/$LAUNCH_FILE"
CONTAINER_INSTALL_LAUNCH="/root/ardu_ws/install/$LAUNCH_PACKAGE/share/$LAUNCH_PACKAGE/launch/$LAUNCH_FILE"

ROVER_CONTEXT_ENV=()
if [[ ( "$PROFILE" == "two_drones_rover" || "$PROFILE" == "rover_only" ) && -z "${TFG_SIM_START_CONTEXT:-}" ]]; then
    echo "[ERROR] Missing protected rover environment reference."
    exit 1
fi
if [[ "$PROFILE" == "two_drones_rover" || "$PROFILE" == "rover_only" ]]; then
    ROVER_CONTEXT_ENV=(-e "TFG_SIM_START_CONTEXT=$TFG_SIM_START_CONTEXT")
fi

PASSIVE_ENV=()
if [[ "$PROFILE" == "rover_only" ]]; then
    if [[ -n "${TFG_DIAGNOSTIC_AGENT:-}" || -n "${TFG_DIAGNOSTIC_CLOSE_TARGET:-}" || -n "${TFG_DIAGNOSTIC_CLOSE_BOOT_ID:-}" ]]; then
        echo "[BLOCKED] Passive and diagnostic modes are exclusive." >&2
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
    [[ "$(docker inspect --format '{{.State.Running}}' "$CONTAINER")" == "true" ]] || exit 1
    [[ "$(docker inspect --format '{{.State.StartedAt}}' "$CONTAINER")" == "$EXPECTED_STARTED_AT" ]] || exit 1
    PASSIVE_ENV=(-e "TFG_PASSIVE_SESSION_ID=$TFG_PASSIVE_SESSION_ID"
                 -e "TFG_PASSIVE_SESSION_BOOT_ID=$TFG_PASSIVE_SESSION_BOOT_ID"
                 -e "TFG_PASSIVE_SESSION_EXECUTION=$TFG_PASSIVE_SESSION_EXECUTION")
    PASSIVE_SOURCE_DIR="$(mktemp -d /tmp/tfg-passive-source.XXXXXXXX)"
    trap 'rm -rf -- "$PASSIVE_SOURCE_DIR"' EXIT
    "$PROJECT_DIR/.venv/bin/python" "$SCRIPT_DIR/sim_processes.py" stage-passive-start --directory "$PASSIVE_SOURCE_DIR"
    passive_source_command() {
        (cd "$PASSIVE_SOURCE_DIR" && PYTHONPATH="$PASSIVE_SOURCE_DIR" "$PROJECT_DIR/.venv/bin/python" -B \
            "$PASSIVE_SOURCE_DIR/gazebo/ros2_gazebo/sim/scripts/sim_processes.py" "$@" --directory "$PASSIVE_SOURCE_DIR")
    }
    passive_source_command guard-passive-start
    READONLY_PROBE="$(passive_source_command passive-start-payload --kind probe)"
    PROBE_RESULT="$(docker exec "${PASSIVE_ENV[@]}" -e "TFG_SIM_PROFILE=$PROFILE" -e "TFG_SIM_START_CONTEXT=$TFG_SIM_START_CONTEXT" \
        "$CONTAINER" python3 -c "$READONLY_PROBE")"
    PASSIVE_INIT_TICKS="$("$PROJECT_DIR/.venv/bin/python" -c 'import json,sys; value=json.loads(sys.argv[1])["container_init_ticks"]; assert type(value) is int and value>=0; print(value)' "$PROBE_RESULT")"
    # Reject a restart between the successful inspection and the PID1 probe.
    # Do not accept the new generation as evidence for the old StartedAt.
    passive_source_command guard-passive-start
    PASSIVE_ENV+=(-e "TFG_PASSIVE_SESSION_INIT_TICKS=$PASSIVE_INIT_TICKS")
fi

echo "========================================"
echo " TFG - Start Drone Simulation"
echo "========================================"
echo

if ! docker inspect "$CONTAINER" >/dev/null 2>&1; then
    echo "[ERROR] Docker container '$CONTAINER' does not exist."
    exit 1
fi

if [[ ! -f "$HOST_LAUNCH" ]]; then
    echo "[ERROR] Launch file not found:"
    echo "$HOST_LAUNCH"
    exit 1
fi

# Diagnostic selection was pinned under the inherited lifecycle lease. Bind all
# operations to that full container ID; never auto-start a stopped diagnostic env.
DIAGNOSTIC_ENV=(-e TFG_DIAGNOSTIC_AGENT= -e TFG_XRCE_TRACE=)
if [[ -n "${TFG_DIAGNOSTIC_AGENT:-}" ]]; then
    CONTAINER="$("$PROJECT_DIR/.venv/bin/python" -c 'import json,os; print(json.loads(os.environ["TFG_DIAGNOSTIC_AGENT"])["manifest"]["container_id"])')"
    [[ "$(docker inspect --format '{{.State.Running}}' "$CONTAINER")" == "true" ]] || exit 1
    # Validate the full helper set before copying or launching any process.
    HELPER_LAYOUT="$(PYTHONPATH="$PROJECT_DIR/gazebo${PYTHONPATH:+:$PYTHONPATH}" "$PROJECT_DIR/.venv/bin/python" -c 'from ros2_gazebo.rover_xrce_trace.selection import deployment; print("\n".join("\t".join(row) for row in deployment()))')"
    while IFS=$'\t' read -r source destination; do
        docker cp "$source" "$CONTAINER:$destination" >/dev/null
    done <<< "$HELPER_LAYOUT"
    DIAGNOSTIC_ENTRY="$(PYTHONPATH="$PROJECT_DIR/gazebo${PYTHONPATH:+:$PYTHONPATH}" "$PROJECT_DIR/.venv/bin/python" -c 'from ros2_gazebo.rover_xrce_trace.selection import HELPERS; print(HELPERS["selection.py"])')"
    DIAGNOSTIC_ENV=(-e "TFG_DIAGNOSTIC_AGENT=$TFG_DIAGNOSTIC_AGENT" -e TFG_XRCE_TRACE=)
    docker exec "${DIAGNOSTIC_ENV[@]}" "$CONTAINER" python3 "$DIAGNOSTIC_ENTRY" prepare
elif [[ "$PROFILE" != "rover_only" ]]; then
    echo "[1/6] Starting Docker container..."
    docker start "$CONTAINER" >/dev/null
fi

echo "[2/6] Stopping previous simulation processes..."

if [[ "$PROFILE" != "rover_only" ]]; then
    docker cp "$PROJECT_DIR/gazebo/ros2_gazebo/simulation_profiles.py" "$CONTAINER:/tmp/tfg_simulation_profiles.py" >/dev/null
    docker cp "$SCRIPT_DIR/sim_processes.py" "$CONTAINER:/tmp/tfg_sim_processes.py" >/dev/null
fi
if [[ "$PROFILE" == "two_drones_rover" ]]; then
    docker cp "$PROJECT_DIR/gazebo/ros2_gazebo/rover_environment_identity.py" "$CONTAINER:/tmp/tfg_rover_environment_identity.py" >/dev/null
    docker cp "$PROJECT_DIR/gazebo/ros2_gazebo/rover_identity_worker.py" "$CONTAINER:/tmp/tfg_rover_identity_worker.py" >/dev/null
fi
if [[ "$PROFILE" != "rover_only" ]]; then
    docker exec -e TFG_SIM_PROFILE="${TFG_SIM_PROFILE-two_drones}" "$CONTAINER" python3 /tmp/tfg_sim_processes.py stop
fi

echo "      Waiting for expected SITL ports $PORTS_JSON to be released..."

for i in $(seq 1 30); do

    PORT_STATUS="$(
        docker exec -e TFG_SIM_PORTS="$PORTS_JSON" -i "$CONTAINER" python3 - <<'PYPORT'
import json
import os
ports = set(json.loads(os.environ["TFG_SIM_PORTS"]))
busy = set()

for filename in ("/proc/net/tcp", "/proc/net/tcp6"):
    with open(filename) as f:
        next(f)

        for line in f:
            fields = line.split()
            port = int(fields[1].split(":")[1], 16)
            state = fields[3]

            if port in ports and state == "0A":
                busy.add(port)

print(" ".join(str(p) for p in sorted(busy)))
PYPORT
    )"

    if [[ -z "$PORT_STATUS" ]]; then
        echo "      SITL ports are free."
        break
    fi

    if [[ "$i" -eq 30 ]]; then
        echo "[ERROR] SITL ports still occupied: $PORT_STATUS"
        exit 1
    fi

    sleep 1
done

echo "[3/6] Preparing scoped Gazebo resource lookup (no model rewriting)..."

echo "[4/6] Updating launch file inside Docker..."

if [[ "$PROFILE" != "rover_only" ]]; then
docker exec "$CONTAINER" mkdir -p "${CONTAINER_SOURCE_LAUNCH%/*}" "${CONTAINER_INSTALL_LAUNCH%/*}"

docker cp \
"$HOST_LAUNCH" \
"$CONTAINER:$CONTAINER_SOURCE_LAUNCH" \
>/dev/null

docker cp \
"$HOST_LAUNCH" \
"$CONTAINER:$CONTAINER_INSTALL_LAUNCH" \
>/dev/null

fi

PASSIVE_RUNNER_ENV=()
if [[ "$PROFILE" == "rover_only" ]]; then
    PASSIVE_RUNNER="$(passive_source_command passive-start-payload --kind launch)"
    # Final host source and complete execution fence before any container writes.
    passive_source_command guard-passive-start
    PASSIVE_RUNNER_ENV=(-e "TFG_PASSIVE_VERIFIED_RUNNER=$PASSIVE_RUNNER")
fi

echo "[5/6] Starting Gazebo + ArduPilot..."

docker exec -e TFG_SIM_GUI="${TFG_SIM_GUI:-true}" -e TFG_SIM_PROFILE="$PROFILE" "${ROVER_CONTEXT_ENV[@]}" "${DIAGNOSTIC_ENV[@]}" "${PASSIVE_ENV[@]}" "${PASSIVE_RUNNER_ENV[@]}" "$CONTAINER" bash -lc '
source /opt/ros/humble/setup.bash
source /root/ardu_ws/install/setup.bash

# package://ardupilot_gazebo/... includes the package name (URI authority).
# Search its share PARENT, not only its models directory. This environment is
# scoped to this launch and inherited by BOTH server and GUI via ros_gz_sim.
# Resolve inside the container; never embed a host workspace pathname.
PACKAGE_SHARE_PARENT="$(ros2 pkg prefix ardupilot_gazebo)/share"
[[ -d "$PACKAGE_SHARE_PARENT/ardupilot_gazebo/models" ]] || {
    echo "[ERROR] Missing ArduPilot package resources." >&2
    exit 1
}
case ":${GZ_SIM_RESOURCE_PATH-}:" in
    *":$PACKAGE_SHARE_PARENT:"*) ;;
    *) export GZ_SIM_RESOURCE_PATH="$PACKAGE_SHARE_PARENT${GZ_SIM_RESOURCE_PATH:+:$GZ_SIM_RESOURCE_PATH}" ;;
esac
if [[ "$TFG_SIM_PROFILE" == "rover_only" ]]; then
    exec python3 -B -c "$TFG_PASSIVE_VERIFIED_RUNNER"
fi
exec python3 /tmp/tfg_sim_processes.py start
'

echo "[6/6] Waiting for AP_DDS..."

for i in $(seq 1 60); do

    TOPICS="$(
        docker exec "$CONTAINER" bash -lc '
        source /opt/ros/humble/setup.bash
        source /root/ardu_ws/install/setup.bash
        ros2 topic list 2>/dev/null || true
        '
    )"

    READY=1
    for TOPIC in "${STATUS_TOPICS[@]}"; do
        if ! echo "$TOPICS" | grep -qxF "$TOPIC"; then READY=0; fi
    done
    # A foreign process may acquire a port after the recovery observation.
    # Inspect only this launch log; failures propagate to lifecycle UNCONFIRMED.
    if [[ "$PROFILE" == "rover_only" ]]; then
        passive_source_command guard-passive-start
        PRIVATE_VERIFY="$(passive_source_command passive-start-payload --kind verify)"
        docker exec "${PASSIVE_ENV[@]}" -e "TFG_SIM_PROFILE=$PROFILE" -e "TFG_SIM_START_CONTEXT=$TFG_SIM_START_CONTEXT" \
            "$CONTAINER" python3 -B -c "$PRIVATE_VERIFY"
    else
        docker exec "$CONTAINER" python3 /tmp/tfg_sim_processes.py verify-start
    fi

    if [[ "$READY" -eq 1 ]]; then
        if [[ "$PROFILE" == "two_drones_rover" ]]; then
            # Keep original stdout/stderr and rc even on rejection. Never replay
            # or reconstruct the failed row from a later resource observation.
            (
                set -o noclobber
                RESULT_DIR="${TFG_LIFECYCLE_RESULT_DIR:?Missing protected result directory}"
                ACQUISITION_RC=0
                docker exec "${DIAGNOSTIC_ENV[@]}" "$CONTAINER" python3 /tmp/tfg_sim_processes.py verify-acquisition \
                    >"$RESULT_DIR/acquisition.stdout" 2>"$RESULT_DIR/acquisition.stderr" || ACQUISITION_RC=$?
                printf '%s\n' "$ACQUISITION_RC" >"$RESULT_DIR/acquisition.returncode"
                cat "$RESULT_DIR/acquisition.stdout"
                cat "$RESULT_DIR/acquisition.stderr" >&2
                exit "$ACQUISITION_RC"
            )
        fi

        echo
        echo "========================================"
        echo " SIMULATION READY"
        echo "========================================"
        echo
        for TOPIC in "${STATUS_TOPICS[@]}"; do echo "Infrastructure interface expected: ${TOPIC%/status}"; done
        echo "No movement authorization; rover mission execution unsupported."
        echo
        echo "Gazebo GUI requested: ${TFG_SIM_GUI:-true} (visual confirmation required)"
        echo "RViz:       OFF"
        echo
        exit 0
    fi

    printf "."
    sleep 2
done

echo
echo
echo "[ERROR] Simulation did not become ready."
echo
echo "Last log lines:"
echo

if [[ "$PROFILE" == "rover_only" ]]; then
    docker exec "$CONTAINER" tail -n 80 "/tmp/tfg-passive-$TFG_PASSIVE_SESSION_ID/tfg_demo.log" || true
else
    docker exec "$CONTAINER" tail -n 80 /tmp/tfg_demo.log || true
fi

exit 1
