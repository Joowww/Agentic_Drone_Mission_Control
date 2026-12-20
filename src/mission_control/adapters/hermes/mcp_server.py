"""Hermes-facing MCP server of the supervisor (stdio). Hermes is the conversational interface: it reads the
operator's natural-language mission, may produce a structured intent, and calls ``supervisor_plan_mission``; the
LangGraph supervisor does the rest (agents, .plan files, validation, manifest) and returns a structured outcome that
Hermes explains to the operator (including blocks and replanning decisions).

Exposed tools (planning and read-only):
  supervisor_registry          vehicles, capabilities with their evidence status, availability, executors
  supervisor_plan_mission      text (+ optional Hermes intent) -> mission directory, status, reasons, decisions
  supervisor_mission_status    the global result and per-vehicle state of a mission
NOT exposed: approval and execution. A model can never approve or execute; the operator uses the CLI
(``mission-control supervisor approve|execute``).

Environment: TFG_SUPERVISOR_OUT (absolute private directory OUTSIDE the repository, chmod 700) and optionally
TFG_SUPERVISOR_SCENARIO (default: the synthetic three-vehicle parcel). ``hermes_profile_entry`` prints the
``mcp_servers`` entry for a Hermes profile with tools.include limited to these three names.
"""
from __future__ import annotations
from mission_control.paths import PROJECT_ROOT

import json
import os
from pathlib import Path
import re
import sys

ROOT = PROJECT_ROOT
SERVER = "tfg-supervisor"
TOOLS = ("supervisor_registry", "supervisor_plan_mission", "supervisor_mission_status", "supervisor_get_manifest",
         "rover_readiness")
SESSION_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
CALL_LOG = "mcp_calls.jsonl"   # server-side record of every tool call: name, argument digest, outcome, duration
DEFAULT_SCENARIO = ROOT / "multiagent/fixtures/supervisor/agri_parcel_3v.scenario.json"
MISSION_ID = re.compile(r"^SUP-\d{8}T\d{6}Z-[0-9a-f]{10}$")


def out_root(environ=os.environ) -> Path:
    raw = environ.get("TFG_SUPERVISOR_OUT", "")
    if not raw or not Path(raw).is_absolute():
        raise SystemExit("TFG_SUPERVISOR_OUT must be an absolute private directory outside the repository")
    root = Path(raw).resolve()
    if root == ROOT or ROOT in root.parents:
        raise SystemExit(f"TFG_SUPERVISOR_OUT must be outside the repository ({ROOT})")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.stat().st_mode & 0o077:
        raise SystemExit("TFG_SUPERVISOR_OUT must not be accessible by group or others (chmod 700)")
    return root


def _supervisor(environ=os.environ):
    from mission_control.supervisor.graph import Supervisor
    from mission_control.safety.plan_analysis import AnalysisConfig
    from mission_control.planning.inference.runtime import supervisor_options
    return Supervisor(environ.get("TFG_SUPERVISOR_SCENARIO") or DEFAULT_SCENARIO, out_root=out_root(environ),
                      analysis_config=AnalysisConfig.from_env(environ),**supervisor_options(environ))


def _logged(name):
    """Every call is appended to <out>/mcp_calls.jsonl (tool name, sha256 of the arguments, status, mission id,
    duration, server pid). Argument VALUES are not stored, only their digest; no credential reaches this server."""
    import functools
    import hashlib
    import time
    import uuid
    from datetime import datetime, timezone

    def wrap(fn):
        @functools.wraps(fn)
        def inner(*args, **kwargs):
            started, record = time.perf_counter(), {"tool": name, "at": datetime.now(timezone.utc).isoformat(),
                                                    "pid": os.getpid(), "run_id": os.environ.get("TFG_SUPERVISOR_RUN_ID") or ("mcp-"+uuid.uuid4().hex)}
            record["arguments_sha256"] = hashlib.sha256(json.dumps(kwargs, sort_keys=True, default=str)
                                                        .encode()).hexdigest()
            try:
                out = fn(*args, **kwargs)
                record.update(status="OK", mission_id=(out or {}).get("mission_id"),
                              run_id=(out or {}).get("run_id") or record["run_id"],
                              result_status=(out or {}).get("status"),
                              interpretation=((out or {}).get("interpretation") or {}).get("provider"))
                return out
            except Exception as exc:
                from mission_control.persistence.redaction import redact
                record.update(status="ERROR", error=redact(f"{type(exc).__name__}: {str(exc)[:200]}"))
                raise
            finally:
                record["duration_s"] = round(time.perf_counter() - started, 6)
                # A separate live span preserves actual MCP timing without rewriting the planning trace.
                try:
                    from mission_control.tracing.trace import Tracer, opik_dry_run
                    from mission_control.tracing.events import write_events
                    mid = record.get('mission_id') or kwargs.get('mission_id')
                    if mid and MISSION_ID.fullmatch(mid):
                        t = Tracer(mission_id=mid, run_id=record.get('run_id') or ('mcp-' + uuid.uuid4().hex))
                        with t.span('supervisor', 'tool', name, inputs={'arguments_sha256':record['arguments_sha256']}) as sp:
                            t.output(sp, record, status=record.get('status'))
                        sp.update(started_utc=record['at'], duration_s=record['duration_s'])
                        trace_dir = out_root() / mid / 'trace' / ('mcp-' + uuid.uuid4().hex)
                        t.write(trace_dir / 'trace.jsonl')
                        write_events(trace_dir / 'events.jsonl', t.records)
                        (trace_dir / 'opik_dry_run.json').write_text(json.dumps(opik_dry_run(t.records)))
                except (OSError, ValueError):
                    pass
                try:
                    with open(out_root() / CALL_LOG, "a", encoding="utf-8") as fh:
                        fh.write(json.dumps(record, sort_keys=True) + "\n")
                except OSError:
                    pass
        return inner
    return wrap


def supervisor_registry() -> dict:
    """Compact: one entry per vehicle with class, availability and the status of its execution capability."""
    sup = _supervisor()
    vehicles = []
    for v in sup.registry["vehicles"]:
        usable = v["availability"]["status"] == "AVAILABLE_DECLARED"
        vehicles.append({
            "vehicle_id": v["vehicle_id"], "role": v["role"], "vehicle_class": v["vehicle_class"],
            "can_be_used_in_mission": usable,
            "use": (f"YES: {v['vehicle_id']} can be planned and assigned tasks; it runs as part of the joint mission, "
                    "executed by the coordinator only after the operator approves its plan."
                    if usable else f"NO: {v['vehicle_id']} is unavailable ({v['availability']['reason']})."),
            "availability": v["availability"]["status"], "availability_reason": v["availability"]["reason"],
            "actions_not_applicable": v["actions_forbidden"],
            # The status of a separate single-vehicle executor; it does not decide whether the vehicle can be used.
            "single_vehicle_executor": {"capability": v["executor"]["capability"], "status": v["executor"]["status"]},
            "constraints": v["constraints"]})
    return {"scenario_id": sup.scenario.scenario_id, "vehicles": vehicles,
            "declared_parcel": sup.scenario.parcel.model_dump(),
            "notice": "Whether a vehicle can be used is given by can_be_used_in_mission. availability is declared, not "
                      "a live readiness check. actions_not_applicable lists actions that make no sense for that vehicle "
                      "(a ground rover does not take off or land); they do not make the vehicle unusable. "
                      "single_vehicle_executor describes only a separate executor for that one vehicle, not the joint "
                      "mission. Being usable is not an authorization: nothing runs until the operator approves each "
                      "vehicle's plan. Answer in the operator's language."}


MODEL_CALL_LOG = "model_calls.jsonl"   # tfg.multiagent.model-call/1 records of the supervisor's interpretation model


def _model_interpretation(text: str, hermes_intent: dict | None) -> tuple[dict | None, dict | None]:
    """When the server is configured with TFG_LLM_PROVIDER (e.g. eetac), the supervisor's interpretation model is
    called HERE, inside the MCP server process (Hermes never sees its credential). (None, None) when no provider is
    configured: the behaviour is then the one of the planning-only server (Hermes intent, if any, plus the
    deterministic reading). A configured provider that fails returns a BLOCKED provenance: the caller must not plan."""
    if not os.environ.get("TFG_LLM_PROVIDER"):
        return hermes_intent, ({"source": "HERMES_INTENT_ARGUMENT"} if hermes_intent is not None else None)
    from mission_control.planning.inference import providers
    import uuid
    client = providers.ProviderClient.from_env(log_path=out_root() / MODEL_CALL_LOG)
    intent, prov = providers.model_intent(client, text, run_id="mcp-" + uuid.uuid4().hex[:12])
    prov = {**prov, "configured_provider": client.chain[0].name,
            "fallback_chain": [s.name for s in client.chain[1:]],
            "hermes_intent_received": hermes_intent is not None,
            "hermes_intent_use": "NOT_USED: the configured interpretation model is the only model intent"}
    return intent, prov


def supervisor_plan_mission(text: str, intent: dict | None = None) -> dict:
    hierarchical_model=os.environ.get('TFG_PLANNING_INFERENCE')=='1'
    if hierarchical_model and intent is not None:
        return dict(mission_id=None,status='BLOCKED_INTERPRETATION_MODEL',reasons=['AMBIGUOUS_MODEL_INTENT_SOURCES'],movement_authorized=False)
    model_intent, provenance = (None,None) if hierarchical_model else _model_interpretation(text, intent)
    if provenance is not None and os.environ.get("TFG_LLM_PROVIDER") and provenance.get("status") != "MODEL_INTENT":
        last = (provenance.get("records") or [{}])[-1]
        return {"mission_id": None, "status": "BLOCKED_INTERPRETATION_MODEL",
                "reasons": [f"{provenance.get('configured_provider')}: {provenance.get('status')} "
                            f"({last.get('error_class') or provenance.get('error') or provenance.get('error_class')})",
                            "no plan was generated: the deterministic reading is not used in place of the "
                            "configured model"],
                "interpretation": {k: provenance.get(k) for k in ("status", "configured_provider", "fallback_chain")},
                "movement_authorized": False}
    sup = _supervisor()
    result = sup.plan(text, model_intent=model_intent, intent_provenance=provenance)
    inference_summary=None
    if hierarchical_model:
        calls=sup.inference.records
        inference_summary=json.loads((Path(result['mission_dir'])/'inference/summary.json').read_bytes())
        first=next((r for r in calls if r['role']=='SupervisorAgent'),{})
        provenance=dict(status='HIERARCHICAL_MODEL_PROPOSALS',provider=first.get('provider'),model=first.get('requested_model'),
            records=[dict(status='OK' if r['status']=='VALID_SCHEMA' else r['status'],response_model=r.get('response_model'),
                latency_s=r['duration_s'],run_id=r['planning_run_id'])for r in calls])
    mdir = Path(result["mission_dir"])
    proposal = json.loads((mdir / "proposal.json").read_bytes())
    decisions = json.loads((mdir / "decisions.json").read_bytes())
    manifest = json.loads((mdir / "manifest.json").read_bytes()) if (mdir / "manifest.json").exists() else None
    return {"mission_id": result["mission_id"], "status": result["status"], "reasons": result["reasons"],
            "decisions": [{k: d[k] for k in ("stage", "decision")} for d in decisions],
            "deviations_from_request": proposal["deviations_from_request"],
            "vehicles": [{k: v[k] for k in ("vehicle_id", "vehicle_class", "task_id", "validation")}
                         | {"plan_sha256": v["plan"]["sha256"], "plan": v["plan"]["path"],
                            "route": _route(proposal, v["vehicle_id"])}
                         for v in (manifest or {}).get("vehicles", [])],
            "dependencies": (manifest or {}).get("dependencies", []),
            "mission_dir": result["mission_dir"],
            "run_id": result["run_id"],
            "experimental_analysis": result["experimental_analysis"],
            "manifest_sha256": (manifest or {}).get("manifest_sha256"),
            "interpretation": _interpretation_summary(provenance),
            "hierarchical_inference":inference_summary,
            "next_step": "the operator reviews and approves each vehicle with the CLI; nothing has been executed",
            "movement_authorized": False}


def _interpretation_summary(prov: dict | None) -> dict | None:
    if not prov:
        return None
    ok = next((r for r in prov.get("records") or [] if r.get("status") == "OK"), {})
    return {"status": prov.get("status") or prov.get("source"), "provider": prov.get("provider"),
            "model": prov.get("model"), "response_model": ok.get("response_model"),
            "latency_s": ok.get("latency_s"), "run_id": ok.get("run_id"),
            "fallback_used": bool(ok.get("fallback"))}


def _route(proposal: dict, vehicle_id: str) -> list[str]:
    plan = proposal.get("plan") or {}
    for t in plan.get("aerial_tasks") or []:
        if t["vehicle_id"] == vehicle_id:
            return [t["takeoff_point"], *t["poi_sequence"], t["takeoff_point"]]
    g = plan.get("ground_task") or {}
    if g.get("vehicle_id") == vehicle_id:
        return [g["start_point"], *g["point_sequence"]] + ([g["start_point"]] if g.get("return_to_start") else [])
    return []


def supervisor_get_manifest(mission_id: str) -> dict:
    """The manifest of a planned mission, re-checked on disk (digest and every file hash)."""
    from mission_control.domain.plans import check_manifest
    if not MISSION_ID.fullmatch(mission_id or ""):
        raise ValueError("unknown mission id format")
    manifest, problems = check_manifest(out_root() / mission_id)
    if manifest is None:
        raise ValueError(f"no manifest for {mission_id}: {problems}")
    return {"mission_id": mission_id, "status": "INTACT" if not problems else "MODIFIED", "problems": problems,
            "manifest": manifest}


def supervisor_mission_status(mission_id: str) -> dict:
    if not MISSION_ID.fullmatch(mission_id or ""):
        raise ValueError("unknown mission id format")
    path = out_root() / mission_id / "results" / "global_result.json"
    if not path.exists():
        raise ValueError(f"no such mission {mission_id}")
    return json.loads(path.read_bytes())


def controller_root() -> Path:
    return Path(os.environ.get("TFG_ROVER_CONTROLLER_ROOT", "/home/joelm/TFG/Agentic_Drone_Mission_Control"))


def rover_readiness(session_id: str) -> dict:
    """READ-ONLY. Evidence of ONE closed rover demo session: the one-metre GUIDED trial, or a .plan route
    (sequential GUIDED goals) which alone can count as a .plan execution.

    Reads the protected lifecycle record and trial report the controller wrote; re-derives the verdict with
    rover_plan_execution.read_first_metre. Never a .plan execution result, never an authorization."""
    from mission_control.execution import rover_plan as rpe
    if not SESSION_ID.fullmatch(session_id or ""):
        raise ValueError("session_id must be a canonical lifecycle UUID")
    root = controller_root() / "missions/generated/simulation_lifecycle" / session_id
    op_path = root / "operation.json"
    if not op_path.exists():
        return {"session_id": session_id, "state": "UNKNOWN_SESSION", "counts_as_plan_execution": False,
                "movement_authorized": False}
    operation = json.loads(op_path.read_bytes())
    result_json = {"status": operation.get("outcome") or operation.get("state"),
                   "success": operation.get("state") == "FINISHED", "identity": operation.get("identity"),
                   "operation_path": str(op_path), "movement_authorized": False}
    base = {"session_id": session_id, "lifecycle_state": operation.get("state"),
            "outcome": operation.get("outcome"), "counts_as_plan_execution": False, "movement_authorized": False}
    if "control_contract" not in (operation.get("scope") or {}):
        return {**base, "state": "NOT_A_MOTION_SESSION"}
    if "route_contract" in operation["scope"]:
        trial = root / "trial-result.json"
        if operation.get("state") != "FINISHED" or not trial.exists():
            return {**base, "kind": rpe.ROUTE_KIND, "state": "NOT_EXECUTED_OR_NOT_CLOSED"}
        ev = rpe.read_route_execution(json.loads(trial.read_bytes()), request_json={"scope": operation["scope"]},
                                      result_json=result_json)
        return {**base, "kind": ev["kind"], "state": ev["state"], "reasons": ev["reasons"], "legs": ev.get("legs"),
                "metrics": ev.get("metrics"), "plan_sha256": ev["plan_sha256"],
                "counts_as_plan_execution": ev["counts_as_plan_execution"], "trial_result_path": str(trial)}
    trial = root / "trial-result.json"
    if operation.get("state") != "FINISHED" or not trial.exists():
        return {**base, "state": "NOT_EXECUTED_OR_NOT_CLOSED"}
    evidence = rpe.read_first_metre(json.loads(trial.read_bytes()), request_json={"scope": operation["scope"]},
                                    result_json=result_json)
    return {**base, "state": evidence["state"], "reasons": evidence["reasons"],
            "metrics": evidence.get("metrics"), "socket_owner_pid": evidence.get("socket_owner_pid"),
            "report_sha256": evidence["report_sha256"], "trial_result_path": str(trial)}


def supervisor_analyze_plan(mission_id: str, vehicle_id: str) -> dict:
    from mission_control.safety.plan_analysis import (
        AnalysisConfig,
        analyze_plan,
        registry_constraints,
    )
    from mission_control.sandbox.local import read_copy
    from mission_control.tracing.trace import Tracer
    import uuid
    config = AnalysisConfig.from_env(os.environ)
    if not config.enabled:
        return {"status": "DISABLED", "movement_authorized": False}
    checked = supervisor_get_manifest(mission_id)
    if checked["status"] != "INTACT":
        raise ValueError("manifest or plan modified")
    vehicle = next((v for v in checked["manifest"]["vehicles"] if v["vehicle_id"] == vehicle_id), None)
    if vehicle is None:
        raise ValueError("unknown manifest vehicle")
    mdir = out_root() / mission_id
    tracer = Tracer(mission_id=mission_id, run_id="mcp-analysis-" + uuid.uuid4().hex)
    result = analyze_plan(read_copy(mdir, vehicle["plan"]["path"]), config=config,
                          evidence_dir=mdir / "analysis", mission_id=mission_id, vehicle_id=vehicle_id,
                          run_id=tracer.run_id, tracer=tracer,
                          constraints=registry_constraints(json.loads((mdir / "registry.json").read_bytes())).get(vehicle_id))
    from mission_control.tracing.events import write_events
    trace_dir = Path(result["evidence_dir"])
    tracer.write(trace_dir / "trace.jsonl")
    write_events(trace_dir / "events.jsonl", tracer.records)
    return result


def build_server():
    from mcp.server import MCPServer
    server = MCPServer(name=SERVER, title="TFG Hermes supervisor (planning)",
                       description="Multi-vehicle mission planning through the LangGraph supervisor",
                       instructions="Planning and status only. Nothing here approves, uploads, arms or moves a "
                                    "vehicle. Report blocked vehicles and replanning decisions to the operator; never "
                                    "invent positions, wind, battery or availability.")
    server.add_tool(_logged("supervisor_registry")(supervisor_registry), name="supervisor_registry",
                    description="Call FIRST. Lists the declared vehicles (drones, rover), whether each one can be used in "
                                "a mission (can_be_used_in_mission), their availability and constraints.")
    server.add_tool(_logged("supervisor_plan_mission")(supervisor_plan_mission), name="supervisor_plan_mission",
                    description="Plans a multi-vehicle mission with the LangGraph supervisor and writes one .plan "
                                "per vehicle plus a manifest. Pass the operator's request VERBATIM in 'text'. "
                                "Optional 'intent' object with integer/boolean fields only when you are sure: "
                                "drones_requested, rovers_requested, aerial_sectors, ground_point_count, "
                                "return_to_start. Facts stated in the text always prevail. Returns status, "
                                "reasons, decisions, per-vehicle plan path, sha256 and route.")
    server.add_tool(_logged("supervisor_get_manifest")(supervisor_get_manifest), name="supervisor_get_manifest",
                    description="Manifest of a planned mission (files, sha256, dependencies, execution order), "
                                "re-checked on disk. Argument: mission_id returned by supervisor_plan_mission.")
    server.add_tool(_logged("supervisor_mission_status")(supervisor_mission_status), name="supervisor_mission_status",
                    description="Global and per-vehicle status of a planned mission (mission_id).")
    server.add_tool(_logged("rover_readiness")(rover_readiness), name="rover_readiness",
                    description="READ-ONLY. Re-derived readiness evidence of one closed ArduRover demo session "
                                "(one-metre GUIDED trial, session_id UUID). Never a .plan mission result; it does not "
                                "authorize, arm or move anything.")
    if os.environ.get("TFG_PLAN_ANALYSIS") == "1":
        server.add_tool(_logged("supervisor_analyze_plan")(supervisor_analyze_plan),
                        name="supervisor_analyze_plan",
                        description="Advisory isolated analysis of a manifest-owned plan. Never approves execution.")
    return server


def hermes_profile_entry(python: str, out: str, scenario: str | None = None, *, experimental_analysis=False) -> dict:
    from mission_control.paths import pythonpath
    env = {"PYTHONPATH": pythonpath(ROOT), "TFG_SUPERVISOR_OUT": out}
    if scenario:
        env["TFG_SUPERVISOR_SCENARIO"] = scenario
    if experimental_analysis:
        env["TFG_PLAN_ANALYSIS"] = "1"
    return {SERVER: {"command": python, "args": ["-m", "mission_control.adapters.hermes.mcp_server"], "env": env,
                     "enabled": True, "tools": {"include": list(TOOLS) + (["supervisor_analyze_plan"] if experimental_analysis else []), "resources": False, "prompts": False}}}


def main() -> None:
    out_root()
    build_server().run(transport="stdio")


if __name__ == "__main__":
    sys.exit(main())
