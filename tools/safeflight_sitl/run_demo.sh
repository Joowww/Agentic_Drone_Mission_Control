#!/usr/bin/env bash
# Automated SafeFlight Desktop 0.3.0 run against ArduCopter SITL (SIMULATION ONLY). Close the SafeFlight GUI first
# or keep it: the harness uses UDP 14561, the GUI 14560.
#   tools/safeflight_sitl/run_demo.sh [full|nogps]
set -euo pipefail
PHASE=${1:-full}
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
SF=${SF:-/mnt/c/Users/joelm/SafeFlightDesktop-sitl-auth}      # branch feature/desktop-sitl-authorization
PY=/mnt/c/Users/joelm/SafeFlightDesktop-GitHub/.venv/Scripts/python.exe   # SafeFlight venv (DroneKit)
LIMIT_S=${LIMIT_S:-900}                                        # whole harness, then it is stopped
OUT=$ROOT/evaluation/safeflight_sitl_$(date -u +%Y%m%dT%H%M%SZ)_$PHASE
mkdir -p "$OUT"
[[ "$PHASE" == nogps ]] && export NOGPS=1
trap 'docker exec tfg-safeflight-sitl bash -lc "cat /tmp/sf/sitl.log" > "$OUT/sitl.log" 2>/dev/null || true;
      docker exec tfg-safeflight-sitl bash -lc "cat /tmp/sf/mavproxy.log" > "$OUT/mavproxy.log" 2>/dev/null || true;
      docker stop tfg-safeflight-sitl >/dev/null 2>&1 || true' EXIT
set -o pipefail
bash "$ROOT/tools/safeflight_sitl/start_copter_sitl.sh" | tee "$OUT/sitl-start.txt"
timeout --kill-after=10 "$LIMIT_S" "$PY" -B -u "$(wslpath -w "$ROOT/tools/safeflight_sitl/harness.py")" --repo "$(wslpath -w "$SF")" \
    --connect udpin:0.0.0.0:14561 --out "$(wslpath -w "$OUT/results.json")" --phase "$PHASE" 2>&1 | tee "$OUT/harness.log" |
while IFS= read -r line; do
  echo "$line"
  if [[ "$line" == READY_FOR_LINK_LOSS* ]]; then
    echo "[orchestrator] pausing MAVProxy 25 s (link loss in both directions)"
    docker exec tfg-safeflight-sitl pkill -STOP -f mavproxy.py
    sleep 25
    docker exec tfg-safeflight-sitl pkill -CONT -f mavproxy.py
    echo "[orchestrator] MAVProxy resumed"
  fi
  if [[ "$line" == READY_FOR_FOREIGN_SENDER* ]]; then
    WIN=$(ip route | awk '/^default/{print $3; exit}')
    echo "[orchestrator] one GCS heartbeat from WSL to $WIN:14561 (non-local sender)"
    python3 "$ROOT/tools/safeflight_sitl/foreign_heartbeat.py" "$WIN" 14561 || true
  fi
done
echo "evidence: $OUT"
echo "stop at any time: Ctrl+C here, or: docker stop tfg-safeflight-sitl"
