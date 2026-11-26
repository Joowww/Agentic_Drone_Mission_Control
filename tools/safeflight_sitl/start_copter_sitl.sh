#!/usr/bin/env bash
# Disposable ArduCopter SITL (internal physics, no Gazebo) + MAVProxy for SafeFlight Desktop tests. SIMULATION ONLY.
# Same MAVLink path as the Raspberry Pi: MAVProxy --out udpout:<Windows>:14560 (GUI) and :14561 (harness).
# Uses the image of the existing tfg-ardupilot-gazebo container WITHOUT touching that container or the protected
# simulation lifecycle/locks. Stop with: docker stop tfg-safeflight-sitl
#   NOGPS=1 tools/safeflight_sitl/start_copter_sitl.sh     # GPS disabled (rejection test)
set -euo pipefail
NAME=tfg-safeflight-sitl
NOGPS=${NOGPS:-0}
HOME_LOC=${HOME_LOC:--35.3632621,149.1652374,584,0}   # runway.sdf origin, the same as the rover demo
docker info >/dev/null 2>&1 || { echo "Docker is not running (start Docker Desktop)" >&2; exit 2; }
# The ArduCopter build, its parameters and MAVProxy live in the tfg-ardupilot-gazebo CONTAINER (installed after it
# was created), not in its image. A local snapshot image is made once with `docker commit` (reads the container; it
# is not started, stopped or modified).
BASE=tfg/safeflight-sitl-base:2026-11-26
if [[ -z "${IMAGE:-}" ]]; then
  docker image inspect "$BASE" >/dev/null 2>&1 || docker commit tfg-ardupilot-gazebo "$BASE" >/dev/null
  IMAGE=$BASE
fi
if docker ps -a --format '{{.Names}}' | grep -qx "$NAME"; then echo "$NAME already exists; docker stop $NAME first" >&2; exit 2; fi
WS=${ARDU_WS:-$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/root/ardu_ws"}}{{.Source}}{{end}}{{end}}' tfg-ardupilot-gazebo)}
[[ -d "$WS" ]] || { echo "ArduPilot workspace not found ($WS)" >&2; exit 2; }
# The ArduPilot build is the host workspace bound into tfg-ardupilot-gazebo; it is mounted READ-ONLY here.
LAUNCH='
set -e
BIN=/root/ardu_ws/src/ardupilot/build/sitl/bin/arducopter
PARM=/root/ardu_ws/src/ardupilot/Tools/autotest/default_params/copter.parm
MAVPROXY=$(command -v mavproxy.py || echo /usr/local/bin/mavproxy.py)
[ -x "$BIN" ] && [ -f "$PARM" ] && [ -x "$MAVPROXY" ] || { echo "missing: arducopter=$BIN copter.parm=$PARM mavproxy=$MAVPROXY"; exit 3; }
mkdir -p /tmp/sf && cd /tmp/sf
printf "FS_GCS_ENABLE 1\nWPNAV_SPEED 300\nSIM_GPS1_ENABLE %s\n" "$((1 - NOGPS))" > sf.parm   # ArduPilot 4.8: SIM_GPS1_ENABLE
echo "arducopter=$BIN params=$PARM+sf.parm (FS_GCS_ENABLE=1 RTL, WPNAV_SPEED=3 m/s, SIM_GPS1_ENABLE=$((1 - NOGPS))) mavproxy=$MAVPROXY" > launch.txt
"$BIN" -w --model + --speedup 1 --defaults "$PARM",/tmp/sf/sf.parm --home "$HOME_LOC" -I0 > sitl.log 2>&1 &
sleep 3
"$MAVPROXY" --master tcp:127.0.0.1:5760 --out udpout:host.docker.internal:14560 --out udpout:host.docker.internal:14561 \
  --daemon --non-interactive --state-basedir /tmp/sf > mavproxy.log 2>&1 &
wait -n
echo "a SITL process exited" >> launch.txt
'
# SITL and MAVProxy are children of the container's main shell (--init reaps); they live as long as the container.
docker run -d --rm --init --cpus 2 --memory 2g --name "$NAME" -v "$WS:/root/ardu_ws:ro" -e NOGPS="$NOGPS" -e HOME_LOC="$HOME_LOC" \
  --entrypoint bash "$IMAGE" -c "$LAUNCH" >/dev/null
trap '[[ $? -ne 0 ]] && docker stop "$NAME" >/dev/null 2>&1' EXIT
for _ in $(seq 1 30); do
  docker exec "$NAME" bash -c 'grep -q "Detected vehicle" /tmp/sf/mavproxy.log 2>/dev/null' && break
  docker ps --format '{{.Names}}' | grep -qx "$NAME" || { echo "SITL container exited" >&2; exit 3; }
  sleep 2
done
docker exec "$NAME" bash -c 'cat /tmp/sf/launch.txt; grep -m1 "Detected vehicle" /tmp/sf/mavproxy.log && pgrep -ax arducopter >/dev/null && echo "arducopter running"' \
  || { echo "SITL/MAVProxy not ready" >&2; exit 3; }
echo "SITL up in $NAME (image $IMAGE). MAVLink -> Windows UDP 14560 (SafeFlight GUI) and 14561 (harness)."
