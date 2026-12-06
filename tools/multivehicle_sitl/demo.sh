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
# REAL_SITL accepts only SIGNED operator authorizations (tfg.operator-authorization/1, APPROVE_START) bound to one
# execution ID, verified against an enabled trust store. They live in a WORKING COPY of the mission (never in the
# versioned evidence). Without operational authorization enabled and the three signed envelopes nothing is started.
EXECUTION_ID=${EXECUTION_ID:?set EXECUTION_ID=EXE-<12 hex>, chosen before approving}
if ! PYTHONPATH="$ROOT:$ROOT/src" "$PY" -m mission_control.authorization.operator_auth status \
     | python3 -c "import json,sys;sys.exit(0 if json.load(sys.stdin)['enabled'] else 1)"; then
  echo "NOT STARTED: operational authorization is DISABLED on this host" >&2
  echo "  (python -m mission_control.authorization.operator_auth status; docs/contracts/operator-authorization-v1.md)" >&2
  exit 5
fi
MID=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1]))['mission_id'])" "$MISSION/manifest.json")
WORK="$OUT/missions/${MID}__$EXECUTION_ID"
[[ -d "$WORK" ]] || { mkdir -p "$OUT/missions"; cp -r "$MISSION" "$WORK"; }   # approvals already recorded in MISSION travel with it
missing=0
for v in drone_01 drone_02 rover_01; do
  f="$WORK/approvals/$v.approval.json"
  if [[ -f "$f" ]] && python3 -c "import json,sys;sys.exit(0 if json.load(open(sys.argv[1])).get('schema')=='tfg.operator-authorization/1' else 1)" "$f"; then continue; fi
  missing=1
  echo "operator, in an interactive terminal: PYTHONPATH=$ROOT:$ROOT/src $PY -m operator_console review --mission $WORK --action APPROVE_START --vehicle $v --execution $EXECUTION_ID --out <review_dir>  &&  python -m operator_console sign --review <review_dir> --key <key outside the project> --operator-id <id> --out $f"
done
[[ $missing == 0 ]] || { echo "NOT STARTED: the operator must review and sign the authorizations above, then rerun with the same EXECUTION_ID" >&2; exit 4; }
MISSION="$WORK"
before=$(ls "$OUT/runs" 2>/dev/null | sort || true)
bash "$ROOT/tools/multivehicle_sitl/start_sitl.sh" "$MISSION"
trap 'docker stop tfg-multivehicle-sitl >/dev/null 2>&1 || true' EXIT
sleep 30                                   # autopilot boot; admission then waits for GPS, home and EKF itself
status=0
bash "$ROOT/tools/multivehicle_sitl/run_mission.sh" "$MISSION" "$OPERATOR" drone_01,drone_02,rover_01 --parallel-drones --execution-id "$EXECUTION_ID" || status=$?
new=$(comm -13 <(echo "$before") <(ls "$OUT/runs" | sort) | grep '__EXE-' | head -1)
echo "run: $OUT/runs/$new"
PYTHONPATH="$ROOT:$ROOT/src" "$PY" -m mission_control.execution.sitl_verify "$OUT/runs/$new" --mission "$MISSION" > "$OUT/runs/$new.verify.json" || status=$?
python3 -c "import json,sys;d=json.load(open(sys.argv[1]));print('verify:',d['global'],'verified' if d['verified'] else 'NOT VERIFIED',sum(c['ok'] for c in d['checks']),'/',len(d['checks']),'checks',[c['check'] for c in d['checks'] if not c['ok']])" "$OUT/runs/$new.verify.json"
echo "viewer: cd $ROOT && TFG_MULTI_VEHICLE_RUNS=$OUT/runs:$ROOT/evaluation/multivehicle_sitl_runs/runs PYTHONPATH=$ROOT:$ROOT/src $PY -m mission_control.interfaces.web.server --port 8765"
exit $status
