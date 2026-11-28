#!/usr/bin/env bash
# Three ArduPilot SITL autopilots (2 x ArduCopter, 1 x ArduRover) with ArduPilot's own physics models, in ONE
# disposable container WITHOUT network (--network none): no route to any hardware, radio, Raspberry Pi or LAN.
# Identities as in the 2+1 baseline: instance 0/1/2 -> TCP 5760/5770/5780, SYSID 1/2/3.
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
H1=$(home "$MISSION/plans/drone_1.plan"); H2=$(home "$MISSION/plans/drone_2.plan"); H3=$(home "$MISSION/plans/rover.plan")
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
S1=$(speed "$MISSION/plans/drone_1.plan"); S2=$(speed "$MISSION/plans/drone_2.plan"); S3=$(speed "$MISSION/plans/rover.plan")
LAUNCH='
set -e
B=/root/ardu_ws/src/ardupilot/build/sitl/bin; P=/root/ardu_ws/src/ardupilot/Tools/autotest/default_params
for i in 0 1 2; do mkdir -p /sitl/i$i; done
printf "MAV_SYSID 1\nFS_GCS_ENABLE 1\nWP_SPD $S1\n" > /sitl/i0/id.parm
printf "MAV_SYSID 2\nFS_GCS_ENABLE 1\nWP_SPD $S2\n" > /sitl/i1/id.parm
printf "MAV_SYSID 3\nFS_GCS_ENABLE 1\nWP_RADIUS 0.5\nWP_SPEED $S3\n" > /sitl/i2/id.parm
(cd /sitl/i0 && exec $B/arducopter -w --model + --speedup 1 --defaults $P/copter.parm,/sitl/i0/id.parm --home "$H1" -I0 > sitl.log 2>&1) &
(cd /sitl/i1 && exec $B/arducopter -w --model + --speedup 1 --defaults $P/copter.parm,/sitl/i1/id.parm --home "$H2" -I1 > sitl.log 2>&1) &
(cd /sitl/i2 && exec $B/ardurover -w --model rover-skid --speedup 1 --defaults $P/rover.parm,$P/rover-skid.parm,/sitl/i2/id.parm --home "$H3" -I2 > sitl.log 2>&1) &
wait -n
echo "a SITL process exited" > /sitl/exited.txt
'
docker run -d --rm --init --network none --cpus 6 --memory 6g --name "$NAME" \
  -v "$WS:/root/ardu_ws:ro" -v "$ROOT:/work:ro" -v "$MISSION:/mission:ro" -v "$OUT:/out" \
  -e H1="$H1" -e H2="$H2" -e H3="$H3" -e S1="$S1" -e S2="$S2" -e S3="$S3" --entrypoint bash "$IMAGE" -c "$LAUNCH" >/dev/null
trap '[[ $? -ne 0 ]] && docker stop "$NAME" >/dev/null 2>&1' EXIT
sleep 4
echo "network: $(docker inspect -f '{{.HostConfig.NetworkMode}}' "$NAME"); interfaces: $(docker exec "$NAME" ls /sys/class/net | tr '\n' ' ')"
docker exec "$NAME" bash -c 'pgrep -a "arducopter|ardurover" | cut -c1-120; test ! -f /sitl/exited.txt'
echo "SITL up: drone_01 tcp:5760 (home $H1), drone_02 tcp:5770 (home $H2), rover_01 tcp:5780 (home $H3)"
