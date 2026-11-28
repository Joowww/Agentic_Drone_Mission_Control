#!/usr/bin/env bash
# Reproducible demo: 2 ArduCopter + 1 ArduRover on isolated ArduPilot SITL (native physics, no Gazebo).
#   EXECUTION_ID=EXE-<12 hex> tools/multivehicle_sitl/demo.sh [mission_dir] [operator]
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
# REAL_SITL accepts only operator approval records (approval.OPERATIONAL) bound to one execution ID. They are written
# in a WORKING COPY of the mission (never in the versioned evidence). Without the three records nothing is started.
EXECUTION_ID=${EXECUTION_ID:?set EXECUTION_ID=EXE-<12 hex>, chosen before approving}
MID=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))['mission_id'])" "$MISSION/manifest.json")
WORK="$OUT/missions/${MID}__$EXECUTION_ID"
[[ -d "$WORK" ]] || { mkdir -p "$OUT/missions"; cp -r "$MISSION" "$WORK"; }   # approvals already recorded in MISSION travel with it
missing=0
for v in drone_01 drone_02 rover_01; do
  [[ -f "$WORK/approvals/$v.approval.json" ]] && continue
  missing=1
  echo "PYTHONPATH=$ROOT $PY -m multiagent.supervisor approve --mission $WORK --vehicle $v --operator $OPERATOR --session $EXECUTION_ID --mode OPERATIONAL --valid-minutes 30 --session-minutes 60 --statement \"APPROVE SITL $MID $v\""
done
[[ $missing == 0 ]] || { echo "NOT STARTED: the operator must record the approvals above, then rerun with the same EXECUTION_ID" >&2; exit 4; }
MISSION="$WORK"
before=$(ls "$OUT/runs" 2>/dev/null | sort || true)
bash "$ROOT/tools/multivehicle_sitl/start_sitl.sh" "$MISSION"
trap 'docker stop tfg-multivehicle-sitl >/dev/null 2>&1 || true' EXIT
sleep 30                                   # autopilot boot; admission then waits for GPS, home and EKF itself
status=0
bash "$ROOT/tools/multivehicle_sitl/run_mission.sh" "$MISSION" "$OPERATOR" drone_01,drone_02,rover_01 --parallel-drones --execution-id "$EXECUTION_ID" || status=$?
new=$(comm -13 <(echo "$before") <(ls "$OUT/runs" | sort) | grep '__EXE-' | head -1)
echo "run: $OUT/runs/$new"
PYTHONPATH="$ROOT" "$PY" -m multiagent.supervisor.sitl_verify "$OUT/runs/$new" --mission "$MISSION" > "$OUT/runs/$new.verify.json" || status=$?
python3 -c "import json,sys;d=json.load(open(sys.argv[1]));print('verify:',d['global'],'verified' if d['verified'] else 'NOT VERIFIED',sum(c['ok'] for c in d['checks']),'/',len(d['checks']),'checks',[c['check'] for c in d['checks'] if not c['ok']])" "$OUT/runs/$new.verify.json"
echo "viewer: cd $ROOT && TFG_MULTI_VEHICLE_RUNS=$OUT/runs:$ROOT/evaluation/multivehicle_sitl_runs/runs PYTHONPATH=$ROOT $PY -m webapp.server --port 8765"
exit $status
