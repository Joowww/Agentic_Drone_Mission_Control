#!/usr/bin/env bash
# One ArduPilot SITL autopilot per vehicle of the mission (N x ArduCopter, ArduRover) with ArduPilot's own physics, in ONE
# disposable container WITHOUT network (--network none): no route to any hardware, radio, Raspberry Pi or LAN.
# Identities: drones first, instance i -> TCP 5760 + 10 i, SYSID i + 1 (the 2+1 baseline is 5760/5770/5780).
# Homes come from each vehicle's .plan (plannedHomePosition), so the SITL starts where the plan starts.
#   tools/multivehicle_sitl/start_sitl.sh <mission_dir>
# Stop: docker stop tfg-multivehicle-sitl
set -euo pipefail
MISSION=$(cd "${1:?mission dir}" && pwd)
NAME=tfg-multivehicle-sitl
IMAGE=${IMAGE:-tfg/safeflight-sitl-base:2026-11-26}
WS=${ARDU_WS:-/home/joelm/TFG/ardupilot_ros2_ws}
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
OUT=${OUT:-$ROOT/evaluation/multivehicle_sitl_runs}
mkdir -p "$OUT"
docker info >/dev/null 2>&1 || { echo "Docker is not running" >&2; exit 2; }
docker image inspect "$IMAGE" >/dev/null 2>&1 || { echo "image $IMAGE missing" >&2; exit 2; }
[[ -x "$WS/src/ardupilot/build/sitl/bin/arducopter" && -x "$WS/src/ardupilot/build/sitl/bin/ardurover" ]] || { echo "SITL binaries missing in $WS" >&2; exit 2; }
if docker ps -a --format '{{.Names}}' | grep -qx "$NAME"; then echo "$NAME exists; docker stop $NAME first" >&2; exit 2; fi
home() { python3 -c "import json,sys;h=json.load(open(sys.argv[1]))['mission']['plannedHomePosition'];print(f'{h[0]},{h[1]},{h[2]},0')" "$1"; }
# Speed setpoint of each autopilot = 90 % of the effective speed limit of its validated plan (last DO_CHANGE_SPEED item, otherwise
# cruiseSpeed), in m/s: copter WP_SPD (ArduPilot >= 4.7), rover WP_SPEED (CRUISE_SPEED/CRUISE_THROTTLE are the throttle
# feedforward calibration pair and stay at their defaults). The adapter re-reads these
# values before arming and refuses the vehicle if any is above the plan.
speed() { python3 -c "
import json,sys
m=json.load(open(sys.argv[1]))['mission']; s=float(m.get('cruiseSpeed') or 1.0)
for it in m['items']:
    if it.get('command')==178 and it['params'][1] and it['params'][1]>0: s=float(it['params'][1])
print(round(s*0.9,3))" "$1"; }   # configured at 90 % of the plan's limit (SPEED_SETPOINT_FRACTION)
# One autopilot per vehicle of the manifest, with the identity rule of mission_control.execution.sitl_fleet
# (drones first; instance i -> SYSID i+1, TCP 5760 + 10 i). Any number of drones.
PY=${PY:-$ROOT/.venv/bin/python}
LINES=$(PYTHONPATH="$ROOT/src" "$PY" -m mission_control.execution.sitl_fleet "$MISSION")
LAUNCH='set -e
B=/root/ardu_ws/src/ardupilot/build/sitl/bin; P=/root/ardu_ws/src/ardupilot/Tools/autotest/default_params
'
SUMMARY=""
while read -r I VID CLS PLAN; do
  H=$(home "$MISSION/$PLAN"); S=$(speed "$MISSION/$PLAN")
  if [[ $CLS == ArduCopter ]]; then
    PARM="MAV_SYSID $((I+1))\nFS_GCS_ENABLE 1\nWP_SPD $S\n"
    RUN="\$B/arducopter -w --model + --speedup 1 --defaults \$P/copter.parm,/sitl/i$I/id.parm"
  else
    PARM="MAV_SYSID $((I+1))\nFS_GCS_ENABLE 1\nWP_RADIUS 0.5\nWP_SPEED $S\n"
    RUN="\$B/ardurover -w --model rover-skid --speedup 1 --defaults \$P/rover.parm,\$P/rover-skid.parm,/sitl/i$I/id.parm"
  fi
  LAUNCH+="mkdir -p /sitl/i$I; printf \"$PARM\" > /sitl/i$I/id.parm
(cd /sitl/i$I && exec $RUN --home \"$H\" -I$I > sitl.log 2>&1) &
"
  SUMMARY+="$VID tcp:$((5760+10*I)) (home $H); "
done <<< "$LINES"
LAUNCH+='wait -n
echo "a SITL process exited" > /sitl/exited.txt
'
docker run -d --rm --init --network none --cpus 6 --memory 6g --name "$NAME" \
  -v "$WS:/root/ardu_ws:ro" -v "$ROOT:/work:ro" -v "$MISSION:/mission:ro" -v "$OUT:/out" \
  --entrypoint bash "$IMAGE" -c "$LAUNCH" >/dev/null
trap '[[ $? -ne 0 ]] && docker stop "$NAME" >/dev/null 2>&1' EXIT
sleep 4
echo "network: $(docker inspect -f '{{.HostConfig.NetworkMode}}' "$NAME"); interfaces: $(docker exec "$NAME" ls /sys/class/net | tr '\n' ' ')"
docker exec "$NAME" bash -c 'pgrep -a "arducopter|ardurover" | cut -c1-120; test ! -f /sitl/exited.txt'
echo "SITL up: $SUMMARY"
