#!/usr/bin/env bash
# Run a supervisor mission on the isolated SITL started by start_sitl.sh. The coordinator runs in a separate
# container that SHARES the SITL container's network namespace (--network container:...), i.e. loopback only:
# it can reach the mission's autopilots and nothing else.
#   tools/multivehicle_sitl/run_mission.sh <mission_dir> <operator> [vehicles] [--parallel-drones]
# Gazebo: SITL=tfg-ardupilot-gazebo tools/multivehicle_sitl/run_mission.sh <mission_dir> <operator> <vehicles> \
#             --parallel-drones --simulator gazebo --execution-id EXE-...
set -euo pipefail
MISSION=$(cd "${1:?mission dir}" && pwd); OPERATOR=${2:?operator}; VEHICLES=${3:-}; shift 3 || true
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
OUT=${OUT:-$ROOT/evaluation/multivehicle_sitl_runs}
DEPS=${DEPS:-/home/joelm/TFG/multivehicle_deps}          # pymavlink copied from the SITL image (local, read-only)
IMAGE=${RUNNER_IMAGE:-tfg/app:2026.10.30}                 # Python 3.12 + pydantic, as the project venv
SITL=${SITL:-tfg-multivehicle-sitl}                       # container whose network namespace holds the autopilots
MID=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))['mission_id'])" "$MISSION/manifest.json")   # the manifest, not the folder name
[[ -n "$VEHICLES" ]] || VEHICLES=$(python3 -c "import json,sys;print(','.join(v['vehicle_id'] for v in json.load(open(sys.argv[1]))['vehicles']))" "$MISSION/manifest.json")
[[ "$(docker exec "$SITL" ls /sys/class/net | tr '\n' ' ')" == "lo " ]] || { echo "$SITL must have no network interface other than loopback" >&2; exit 3; }
mkdir -p "$OUT"
timeout --kill-after=10 "${LIMIT_S:-1200}" docker run --rm --name "${RUN_NAME:-tfg-multivehicle-coordinator}" --network "container:$SITL" --cpus 2 --memory 2g \
  -v "$ROOT:/work:ro" -v "$MISSION:/mission:ro" -v "$OUT:/out" -v "$DEPS:/deps:ro" -w /work -e PYTHONPATH=/work:/work/src:/work/gazebo:/deps \
  --entrypoint /opt/venv/bin/python "$IMAGE" -B -m mission_control.interfaces.cli.sitl_run --mission /mission --out /out \
  --operator "$OPERATOR" --approve "APPROVE SITL $MID" --vehicles "$VEHICLES" "$@"
