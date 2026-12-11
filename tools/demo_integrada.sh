#!/usr/bin/env bash
# Integrated demo: natural-language request -> local LLM interprets it -> supervisor and agents plan ->
# deterministic validation -> real-swarm plan check (informative) -> operator approvals -> ArduPilot SITL (2 drones +
# rover) -> re-verification -> viewer.
#
#   tools/demo_integrada.sh plan                      # steps 1-3: plan with the LLM and check the plans (no vehicles)
#   EXECUTION_ID=EXE-<12 hex> tools/demo_integrada.sh fly <mission_dir>   # steps 4-6 (needs the 3 approvals)
#   EXECUTION_ID=EXE-<12 hex> tools/demo_integrada.sh fly <mission_dir> --opik
#       same, then sends this run to Opik (one trace + scores; credential in ~/.opik.config or OPIK_API_KEY).
#       Without --opik nothing leaves the computer.
#
# The LLM only interprets the request (intent). Plans, validation and approvals stay deterministic and human.
# Nothing flies without the operator's three approval records for this EXECUTION_ID (demo.sh refuses, exit 4).
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
PY=${PY:-$ROOT/.venv/bin/python}
SUP_OUT=${TFG_SUPERVISOR_OUT:-$HOME/tfg-supervisor-runs/out}
SCENARIO=${SCENARIO:-$ROOT/multiagent/fixtures/supervisor/sitl_joint_native.scenario.json}
REQUEST=${REQUEST:-"Planifica una inspección de la zona con dos drones y un rover. Divide la zona en dos sectores aéreos y el rover visita tres puntos terrestres a 0,5 m/s como máximo, con tramos de 6 m como máximo, sin volver al origen."}
export TFG_LLM_PROVIDER=${TFG_LLM_PROVIDER:-ollama-local}
export TFG_OLLAMA_BASE_URL=${TFG_OLLAMA_BASE_URL:-http://127.0.0.1:11434}

case "${1:-}" in
plan)
  echo "== 1. Petición: $REQUEST"
  echo "== 2. El modelo ($TFG_LLM_PROVIDER, $TFG_OLLAMA_BASE_URL) interpreta la petición; el supervisor y los agentes planifican"
  out=$("$PY" -m mission_control supervisor plan --scenario "$SCENARIO" --out "$SUP_OUT" --llm-intent --text "$REQUEST")
  echo "$out"
  dir=$(python3 -c "import json,sys;print(json.loads(sys.argv[1])['mission_dir'])" "$out")
  python3 - "$dir/manifest.json" <<'EOF'
import json, sys
m = json.load(open(sys.argv[1]))
for v in m["vehicles"]:
    print(f"   {v['vehicle_id']}: validación {v.get('validation')} · plan {v['plan']['sha256'][:12]}…")
EOF
  echo "== 3. ¿Valdrían estos .plan para un enjambre real en el DroneLab? (informativo: en SITL el home es CMAC)"
  "$PY" -m mission_control plan-check "$dir"/plans/drone_*.plan --cage 33x72x15 || true
  echo
  echo "Siguiente paso (operador): elige un identificador y lanza el vuelo; demo.sh imprime las 3 aprobaciones:"
  echo "  export EXECUTION_ID=EXE-$(python3 -c 'import secrets;print(secrets.token_hex(6))')"
  echo "  tools/demo_integrada.sh fly $dir"
  ;;
fly)
  dir=${2:?mission directory from the plan step}
  : "${EXECUTION_ID:?export EXECUTION_ID=EXE-<12 hex> first}"
  echo "== 4-6. Aprobaciones del operador, vuelo SITL y re-verificación ($EXECUTION_ID)"
  bash "$ROOT/tools/multivehicle_sitl/demo.sh" "$dir" "${OPERATOR:-joelm}"
  if [[ "${3:-}" == "--opik" ]]; then
    echo "== Opik: una traza de esta ejecución con sus puntuaciones (el operador ha pedido --opik)"
    PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}" "$PY" -m mission_control.tracing.export.opik_run \
      send "$dir" "$EXECUTION_ID" --i-authorize-send || echo "   Opik: no enviado o incierto (ver arriba); el vuelo no cambia"
  fi
  echo "== 7. Visor: $PY -m mission_control viewer --port 8765  ->  http://127.0.0.1:8765"
  ;;
*) sed -n 2,11p "$0"; exit 2 ;;
esac
