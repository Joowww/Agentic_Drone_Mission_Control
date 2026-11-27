#!/usr/bin/env bash
# Fault injection for the isolated SITL started by start_sitl.sh (simulation only).
#   freeze_vehicle.sh <instance 0|1|2> <events.jsonl to watch> <seconds after TAKEOFF/ARM> <freeze seconds>
# Waits until the watched vehicle logged its TAKEOFF command (rover: ARM), waits the given delay, then SIGSTOPs that
# instance's autopilot process (the whole simulated vehicle stops: link, physics and clock), and SIGCONTs it after
# <freeze seconds>. Every step is logged with UTC times to stdout.
set -euo pipefail
I=${1:?instance}; EV=${2:?events file}; DELAY=${3:?delay}; HOLD=${4:?freeze seconds}; NAME=tfg-multivehicle-sitl
[[ "$(docker inspect -f '{{.HostConfig.NetworkMode}}' $NAME)" == none ]] || { echo "not the isolated SITL" >&2; exit 3; }
PID=$(docker exec $NAME pgrep -f -- "--home .* -I$I\$" | head -1); [[ -n "$PID" ]] || { echo "instance $I not found" >&2; exit 3; }
log() { echo "$(date -u +%FT%T.%3NZ) $*"; }
log "instance $I pid $PID; waiting for TAKEOFF/ARM in $EV"
until [[ -f "$EV" ]] && grep -q '"label": "\(TAKEOFF\|ARM\)"' "$EV"; do sleep 0.2; done
log "seen; freezing in $DELAY s"; sleep "$DELAY"
docker exec $NAME kill -STOP "$PID"; log "SIGSTOP instance $I"
sleep "$HOLD"
docker exec $NAME kill -CONT "$PID"; log "SIGCONT instance $I"
