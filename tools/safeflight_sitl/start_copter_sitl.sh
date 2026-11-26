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
docker run -d --rm --name "$NAME" --add-host host.docker.internal:host-gateway -v "$WS:/root/ardu_ws:ro" \
  --entrypoint sleep "$IMAGE" infinity >/dev/null
trap '[[ $? -ne 0 ]] && docker stop "$NAME" >/dev/null 2>&1' EXIT
docker exec -e NOGPS="$NOGPS" -e HOME_LOC="$HOME_LOC" "$NAME" bash -lc '
set -e
BIN=/root/ardu_ws/src/ardupilot/build/sitl/bin/arducopter; [ -x "$BIN" ] || BIN=$(find / -xdev -type f -name arducopter -perm -u+x 2>/dev/null | head -1)
PARM=/root/ardu_ws/src/ardupilot/Tools/autotest/default_params/copter.parm; [ -f "$PARM" ] || PARM=$(find / -xdev -type f -path "*autotest/default_params/copter.parm" 2>/dev/null | head -1)
MAVPROXY=$(command -v mavproxy.py || find / -xdev -type f -name mavproxy.py 2>/dev/null | head -1)
[ -n "$BIN" ] && [ -n "$PARM" ] && [ -n "$MAVPROXY" ] || { echo "missing: arducopter=$BIN copter.parm=$PARM mavproxy=$MAVPROXY" >&2; exit 3; }
mkdir -p /tmp/sf && cd /tmp/sf
cat > sf.parm <<P
FS_GCS_ENABLE 1
WPNAV_SPEED 300
SIM_GPS_DISABLE $NOGPS
P
nohup "$BIN" -w --model + --speedup 1 --defaults "$PARM",/tmp/sf/sf.parm --home "$HOME_LOC" -I0 > sitl.log 2>&1 &
sleep 3
nohup "$MAVPROXY" --master tcp:127.0.0.1:5760 --out udpout:host.docker.internal:14560 --out udpout:host.docker.internal:14561 \
  --daemon --non-interactive --state-basedir /tmp/sf > mavproxy.log 2>&1 &
sleep 2
echo "arducopter=$BIN"; echo "params=$PARM + /tmp/sf/sf.parm (FS_GCS_ENABLE=1 RTL, WPNAV_SPEED=3 m/s, SIM_GPS_DISABLE=$NOGPS)"; echo "mavproxy=$MAVPROXY"
pgrep -af "arducopter|mavproxy" | head -4
'
echo "SITL up in $NAME (image $IMAGE). MAVLink -> Windows UDP 14560 (SafeFlight GUI) and 14561 (harness)."
