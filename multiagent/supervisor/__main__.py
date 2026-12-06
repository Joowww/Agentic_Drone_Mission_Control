"""Single command for the multi-vehicle supervisor.

  python -m multiagent.supervisor registry  --scenario S
  python -m multiagent.supervisor plan      --scenario S --out DIR (--text T | --text-file F) [--hermes-intent J]
  python -m multiagent.supervisor plan      --scenario S --out DIR --qgc-plan [VEHICLE=]FILE.plan [--qgc-plan ...]
  python -m multiagent.supervisor approve   --mission M --vehicle V --operator ID --session SID --statement TEXT
                                            [--mode OFFLINE_TEST|OPERATIONAL] [--valid-minutes N] [--session-minutes N]
  python -m multiagent.supervisor execute   --mission M --session SID --executor test-double|real
                                            [--mode ...] [--outcome V=FAILED ...] [--receipt-key FILE]
  python -m multiagent.supervisor ingest    --mission M --vehicle V --report PREFLIGHT_REPORT [--receipt-key FILE]
  python -m multiagent.supervisor status    --mission M
  python -m multiagent.supervisor run-sim   --mission M --operator ID [--fail VEHICLE:STEP:REASON]

``execute --executor real`` never moves anything: drones get the exact protected H2 request (READY_TO_REQUEST_EXECUTION)
for the operator to run; the rover stays BLOCKED until a .plan mission executor exists. ``ingest`` brings a real
protected-entry report back and writes the SafeFlight result (receipt only for real SITL and with a key file).
"""
from __future__ import annotations

import argparse
from datetime import timedelta
import json
import os
from pathlib import Path
import sys

from mission_control.authorization import approval as appr
from mission_control.execution import requests as ex
from mission_control.domain import plans as pl
from mission_control.execution import results as res
from mission_control.supervisor.graph import Supervisor, _now
from mission_control.safety.plan_analysis import AnalysisConfig


def _sup_for(mission: Path) -> Supervisor:
    req = json.loads((mission / "request.json").read_bytes())
    return Supervisor(req["scenario_path"], out_root=mission.parent)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m multiagent.supervisor")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("registry"); r.add_argument("--scenario", required=True)  # noqa: E702
    pp = sub.add_parser("plan")
    pp.add_argument("--scenario", required=True); pp.add_argument("--out", required=True)  # noqa: E702
    pp.add_argument("--text"); pp.add_argument("--text-file"); pp.add_argument("--hermes-intent")  # noqa: E702
    pp.add_argument("--qgc-plan", action="append", default=[], metavar="[VEHICLE=]FILE",
                    help="QGroundControl .plan as the mission input (one per vehicle; instead of --text)")
    pp.add_argument('--experimental-analysis', action='store_true', help='advisory confined analysis, never authorization')
    pp.add_argument('--analysis-backend', choices=('local', 'opensandbox'), default='local')
    pp.add_argument("--llm-intent", action="store_true",
                    help="ask the provider selected by TFG_LLM_PROVIDER (and explicit TFG_LLM_FALLBACK) for the intent")
    a = sub.add_parser("approve")
    for k in ("--mission", "--vehicle", "--operator", "--session", "--statement"):
        a.add_argument(k, required=True)
    a.add_argument("--mode", default="OFFLINE_TEST", choices=sorted(appr.ACCEPTED_SOURCES))
    a.add_argument("--valid-minutes", type=float, default=30.0)
    a.add_argument("--session-minutes", type=float, default=60.0)
    e = sub.add_parser("execute")
    e.add_argument("--mission", required=True); e.add_argument("--session", required=True)  # noqa: E702
    e.add_argument("--executor", required=True, choices=("test-double", "real"))
    e.add_argument("--mode", default="OFFLINE_TEST", choices=sorted(appr.ACCEPTED_SOURCES))
    e.add_argument("--outcome", action="append", default=[], help="test double only: VEHICLE=FAILED|ABORTED|TIMEOUT")
    e.add_argument("--receipt-key")
    i = sub.add_parser("ingest")
    for k in ("--mission", "--vehicle", "--report"):
        i.add_argument(k, required=True)
    i.add_argument("--receipt-key")
    s = sub.add_parser("status"); s.add_argument("--mission", required=True)  # noqa: E702
    rs = sub.add_parser("run-sim", help="all vehicles through the DETERMINISTIC simulated adapter (no simulator)")
    rs.add_argument("--mission", required=True); rs.add_argument("--operator", required=True)  # noqa: E702
    rs.add_argument('--experimental-analysis', action='store_true')
    rs.add_argument("--fail", action="append", default=[], metavar="VEHICLE:STEP:REASON")
    args = p.parse_args(argv)

    if args.cmd == "registry":
        sup = Supervisor(args.scenario, out_root=Path("."))
        print(json.dumps(sup.registry, indent=2))
        return 0
    if args.cmd == "plan" and args.qgc_plan:
        if args.text or args.text_file or args.hermes_intent or args.llm_intent:
            p.error("--qgc-plan replaces --text/--text-file and cannot be combined with a model intent")
        from mission_control.planning.inference.runtime import supervisor_options
        from mission_control.supervisor import qgc_input
        try:options=supervisor_options(os.environ)
        except ValueError as error:p.error(str(error))
        if options:
            p.error("--qgc-plan cannot be combined with hierarchical inference (the file is the intent)")
        sup = Supervisor(args.scenario, out_root=Path(args.out),
                         analysis_config=AnalysisConfig(args.experimental_analysis, args.analysis_backend))
        try:
            out = qgc_input.plan_from_files(sup, [qgc_input.parse_spec(s) for s in args.qgc_plan])
        except qgc_input.QgcInputRejected as rejected:
            print(json.dumps({"status": "REJECTED", "findings": rejected.record["findings"],
                              "files": [{k: f.get(k) for k in ("name", "sha256", "role", "vehicle_id")}
                                        for f in rejected.record["files"]],
                              "note": "nothing was planned; no mission directory was created"}, indent=2))
            return 3
        print(json.dumps(out, indent=2))
        return 0 if out["status"] == "PLANNED" else 2
    if args.cmd == "plan":
        if bool(args.text) == bool(args.text_file):
            p.error("give exactly one of --text / --text-file")
        text = args.text or Path(args.text_file).read_text(encoding="utf-8")
        intent = json.loads(Path(args.hermes_intent).read_text()) if args.hermes_intent else None
        provenance = {"source": "HERMES_INTENT_FILE"} if intent is not None else None
        from mission_control.planning.inference.runtime import supervisor_options
        try:options=supervisor_options(os.environ)
        except ValueError as error:p.error(str(error))
        if options and (intent is not None or args.llm_intent):
            p.error('hierarchical inference cannot be combined with another model-intent source')
        if args.llm_intent:
            if intent is not None:
                p.error("--hermes-intent and --llm-intent are exclusive")
            from mission_control.planning.inference import providers
            client = providers.ProviderClient.from_env()
            intent, provenance = providers.model_intent(client, text)
        out = Supervisor(args.scenario, out_root=Path(args.out),
                         analysis_config=AnalysisConfig(args.experimental_analysis, args.analysis_backend),**options).plan(text, model_intent=intent,
                                                                      intent_provenance=provenance)
        out["intent_provenance"] = {k: v for k, v in (provenance or {}).items() if k != "records"} or None
        if options:
            out['hierarchical_inference']=json.loads((Path(out['mission_dir'])/'inference/summary.json').read_bytes())
        print(json.dumps(out, indent=2))
        return 0 if out["status"] == "PLANNED" else 2
    mission = Path(args.mission).resolve()
    if args.cmd == "approve":
        manifest, problems = pl.check_manifest(mission)
        if problems:
            print(json.dumps({"status": "REFUSED", "problems": problems}, indent=2))
            return 3
        now = _now()
        rec = appr.record(manifest, args.vehicle, operator_id=args.operator, session_id=args.session,
                          session_expires_at=now + timedelta(minutes=args.session_minutes), at=now,
                          valid_for_s=args.valid_minutes * 60, statement=args.statement,
                          source="TEST_FIXTURE" if args.mode == "OFFLINE_TEST" else "OPERATOR_CLI")
        pl.write_json_once(mission / "approvals" / f"{args.vehicle}.approval.json", rec)
        out = {"status": "APPROVAL_RECORDED", "approval_id": rec["approval_id"], "source": rec["source"],
               "note": "an approval is not an execution"}
        if args.mode == "OPERATIONAL":
            out["warning"] = ("UNSIGNED: since tfg.operator-authorization/1 the REAL_SITL executor refuses this record "
                              "(OPERATOR_SIGNATURE_REQUIRED). An operational approval is a signed APPROVE_START from "
                              "'python -m operator_console review|sign'; see docs/contracts/operator-authorization-v1.md")
        print(json.dumps(out, indent=2))
        return 0
    if args.cmd == "execute":
        outcomes = dict(o.split("=", 1) for o in args.outcome)
        if outcomes and args.executor != "test-double":
            p.error("--outcome only applies to the test double")
        key = res.load_key_file(Path(args.receipt_key)) if args.receipt_key else None
        glob = _sup_for(mission).execute(mission, mode=args.mode, executor=args.executor, session_id=args.session,
                                         double=ex.OfflineTestDouble(outcomes), receipt_key=key)
        print(json.dumps(glob, indent=2))
        return 0
    if args.cmd == "ingest":
        key = res.load_key_file(Path(args.receipt_key)) if args.receipt_key else None
        glob = _sup_for(mission).ingest_report(mission, vehicle_id=args.vehicle, report_path=Path(args.report),
                                               receipt_key=key)
        print(json.dumps(glob, indent=2))
        return 0
    if args.cmd == "run-sim":
        from mission_control.execution import coordinator as mv
        mission = Path(args.mission)
        man = json.loads((mission / "manifest.json").read_bytes())
        execution_id = mv.new_execution_id()
        approvals = {v["vehicle_id"]: mv.approve(man["mission_id"], v["vehicle_id"], v["plan"]["sha256"], execution_id,
                                                 args.operator) for v in man["vehicles"]}
        failures = {f.split(":")[0]: (int(f.split(":")[1]), f.split(":", 2)[2]) for f in args.fail}
        out = mv.run_mission(mission, mv.DeterministicSimAdapter(failures=failures), approvals, execution_id=execution_id,
                             out_root=mission.parent / "multi_vehicle_runs",
                             analysis_config=AnalysisConfig(enabled=args.experimental_analysis))
        print(json.dumps({k: out[k] for k in ("execution_id", "mission_id", "global", "data_kind", "run_dir")} |
                         {"vehicles": {k: v["status"] for k, v in out["vehicles"].items()}}, indent=2))
        return 0 if out["global"] == "COMPLETED_SIMULATED_ADAPTERS" else 1
    if args.cmd == "status":
        print((mission / "results" / "global_result.json").read_text())
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
