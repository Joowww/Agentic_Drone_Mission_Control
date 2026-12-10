#!/usr/bin/env bash
# Passive observer of one autopilot of the isolated SITL (no heartbeat, no command).
#   tools/multivehicle_sitl/observe.sh <port> <sysid> <seconds> <name>
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd); OUT=${OUT:-$ROOT/evaluation/multivehicle_sitl_runs}
DEPS=${DEPS:-/home/joelm/TFG/multivehicle_deps}; IMAGE=${RUNNER_IMAGE:-tfg/app:2026.10.30}
[[ "$(docker inspect -f '{{.HostConfig.NetworkMode}}' tfg-multivehicle-sitl)" == none ]] || { echo "SITL container must run with --network none" >&2; exit 3; }
docker run --rm --network container:tfg-multivehicle-sitl --cpus 1 --memory 512m \
  -v "$ROOT:/work:ro" -v "$OUT:/out" -v "$DEPS:/deps:ro" -w /work -e PYTHONPATH=/work:/work/src:/work/gazebo:/deps \
  --entrypoint /opt/venv/bin/python "$IMAGE" -B -m mission_control.execution.sitl_observe \
  --port "$1" --sysid "$2" --seconds "$3" --out "/out/observe/$4"
