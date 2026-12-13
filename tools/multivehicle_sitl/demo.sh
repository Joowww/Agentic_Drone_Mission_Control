#!/usr/bin/env bash
# Reproducible demo: 2 ArduCopter + 1 ArduRover on isolated ArduPilot SITL (native physics), or the Gazebo fleet.
#   EXECUTION_ID=EXE-<12 hex> tools/multivehicle_sitl/demo.sh [mission_dir] [operator]
#   SIMULATOR=gazebo|gazebo-gui: the same steps on the Gazebo fleet (4 drones + rover, profile fleet_4d_1r) in the
#   running tfg-ardupilot-gazebo container, headless or with its window; the simulator is stopped at the end.
# Defaults: the versioned mission evaluation/multivehicle_sitl_runs/missions/SUP-20261127T190007Z-6ce40de7ee and
# operator joelm. Output goes OUTSIDE the repository (OUT, default ~/tfg-multivehicle-demo-runs) so a demo never mixes
# with the versioned evidence. Steps: start the isolated SITL, run the joint mission (drones in parallel, rover
# pre-admitted read-only and released after both), stop the SITL, re-verify the new run from its files.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
MISSION=${1:-$ROOT/evaluation/multivehicle_sitl_runs/missions/SUP-20261127T190007Z-6ce40de7ee}
OPERATOR=${2:-joelm}
export OUT=${OUT:-$HOME/tfg-multivehicle-demo-runs}
PY=${PY:-/home/joelm/TFG/Agentic_Drone_Mission_Control/.venv/bin/python}
mkdir -p "$OUT"
# REAL_SITL accepts the operator's approval record (tfg.multiagent.plan-approval/1, source OPERATOR_CLI)
# bound to this manifest, vehicle, .plan and mission hashes, ONE execution ID and a validity window. The records live
# in a WORKING COPY of the mission (never in the versioned evidence). Without the three records nothing is started.
EXECUTION_ID=${EXECUTION_ID:?set EXECUTION_ID=EXE-<12 hex>, chosen before approving}
MID=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))['mission_id'])" "$MISSION/manifest.json")
WORK="$OUT/missions/${MID}__$EXECUTION_ID"
if [[ ! -d "$WORK" ]]; then   # approvals of OTHER executions do not travel: they could only be refused, and block a new record
  mkdir -p "$OUT/missions"; cp -r "$MISSION" "$WORK"
  for f in "$WORK"/approvals/*.approval.json; do
    [[ -f "$f" ]] || continue
    python3 -c "import json,sys;sys.exit(0 if (json.load(open(sys.argv[1])).get('session') or {}).get('session_id')==sys.argv[2] else 1)" "$f" "$EXECUTION_ID" || rm -f "$f"
  done
fi
VEHICLES=$(python3 -c "import json,sys;print(' '.join(v['vehicle_id'] for v in json.load(open(sys.argv[1]))['vehicles']))" "$WORK/manifest.json")
missing=0
for v in $VEHICLES; do
  f="$WORK/approvals/$v.approval.json"
  if [[ -f "$f" ]] && python3 -c "import json,sys;r=json.load(open(sys.argv[1]));sys.exit(0 if r.get('schema')=='tfg.multiagent.plan-approval/1' and r.get('source')=='OPERATOR_CLI' and (r.get('session') or {}).get('session_id')==sys.argv[2] else 1)" "$f" "$EXECUTION_ID"; then continue; fi
  missing=1
  echo "operator: $PY -m mission_control supervisor approve --mode OPERATIONAL --mission $WORK --vehicle $v --operator $OPERATOR --session $EXECUTION_ID --valid-minutes 30 --statement \"<what you reviewed and approve>\""
done
[[ $missing == 0 ]] || { echo "NOT STARTED: the operator must approve the vehicles above, then rerun with the same EXECUTION_ID" >&2; exit 4; }
MISSION="$WORK"
before=$(ls "$OUT/runs" 2>/dev/null | sort || true)
status=0
case "${SIMULATOR:-sitl}" in
sitl)
  bash "$ROOT/tools/multivehicle_sitl/start_sitl.sh" "$MISSION"
  trap 'docker stop tfg-multivehicle-sitl >/dev/null 2>&1 || true' EXIT
  sleep 30                                 # autopilot boot; admission then waits for GPS, home and EKF itself
  bash "$ROOT/tools/multivehicle_sitl/run_mission.sh" "$MISSION" "$OPERATOR" "${VEHICLES// /,}" --parallel-drones --execution-id "$EXECUTION_ID" || status=$?
  ;;
gazebo|gazebo-gui)
  GZ=tfg-ardupilot-gazebo
  for _ in $(seq 1 24); do                 # sockets of the previous run must leave TIME_WAIT before the ports are reused
    n=$(docker exec "$GZ" sh -c "cat /proc/net/tcp /proc/net/tcp6 2>/dev/null | awk '\$4==\"06\"' | wc -l")
    [[ "$n" == 0 ]] && break; sleep 5
  done
  headless=(); [[ "$SIMULATOR" == gazebo ]] && headless=(--headless)
  "$PY" -m ros2_gazebo.simulation_lifecycle start "${headless[@]}" --profile fleet_4d_1r
  trap '"$PY" -m ros2_gazebo.simulation_lifecycle stop >/dev/null 2>&1 || true' EXIT
  SITL=$GZ LIMIT_S=7200 RUN_NAME=tfg-gazebo-coordinator bash "$ROOT/tools/multivehicle_sitl/run_mission.sh" "$MISSION" "$OPERATOR" "${VEHICLES// /,}" --parallel-drones --simulator gazebo --execution-id "$EXECUTION_ID" || status=$?
  ;;
*) echo "SIMULATOR must be sitl, gazebo or gazebo-gui" >&2; exit 2 ;;
esac
new=$(comm -13 <(echo "$before") <(ls "$OUT/runs" | sort) | grep '__EXE-' | head -1)
echo "run: $OUT/runs/$new"
PYTHONPATH="$ROOT:$ROOT/src:$ROOT/gazebo" "$PY" -m mission_control.execution.sitl_verify "$OUT/runs/$new" --mission "$MISSION" > "$OUT/runs/$new.verify.json" || status=$?
python3 -c "import json,sys;d=json.load(open(sys.argv[1]));print('verify:',d['global'],'verified' if d['verified'] else 'NOT VERIFIED',sum(c['ok'] for c in d['checks']),'/',len(d['checks']),'checks',*(['failed:',', '.join(c['check'] for c in d['checks'] if not c['ok'])] if not d['verified'] else []))" "$OUT/runs/$new.verify.json"
echo "viewer: cd $ROOT && TFG_MULTI_VEHICLE_RUNS=$OUT/runs:$ROOT/evaluation/multivehicle_sitl_runs/runs $PY -m mission_control viewer --port 8765"
exit $status
