"""Recorded cases of tfg.plan-hold/1 for the viewer (offline, deterministic adapter, no MAVLink, no SITL):

    python -m experiments.plan_hold_demo.build --out DIR

  A-v1-safe                     no hold: V1 starts as authorized
  B-production-no-authentication incident B: the observer REQUESTS a hold; create is refused (no operator
                                authentication exists); the hold is NOT active and the system stays INTERVENTION_REQUIRED
  B-test-authenticator          the same incident with a TEST-ONLY HMAC authenticator installed in this process: the
                                hold is created while drone_01 executes; drone_01 is left alone, later starts are blocked
  C-unknown                     the sealed flight's final instant (rover task unknown): request only, nothing enabled
  tampered-store                a hold store edited by hand: the scope fails closed, no hold is reported active

The test authenticator lives here, outside the production package, and is labelled in every record it touches.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import hmac
import json
from pathlib import Path
import secrets

from multiagent.supervisor import plan_continuity as pc
from mission_control.execution import coordinator as mv
from mission_control.authorization import plan_hold as ph
from mission_control.interfaces.cli.preparation_demo import fixture_records

ROOT = Path(__file__).resolve().parents[2]
ADAPT = ROOT / "evaluation/observation_adaptation_20261128"
V1 = ADAPT / "B-no-viable-option/cycle/session/versions/v0001/mission"
OBS = ROOT / "evaluation/task_observer_examples_20261128"
SITL_MISSION = ROOT / "evaluation/first_agent_sitl_review_20261128/proposal/real-sitl-mission"


class TestOnlyHmacAuthenticator:
    scheme = "TEST_ONLY_HMAC (not an operator authentication)"

    def __init__(self, operators):
        self.key, self.operators = secrets.token_bytes(32), operators

    def sign(self, oid):
        return lambda stmt: {"scheme": self.scheme, "operator_id": oid,
                             "mac": hmac.new(self.key, oid.encode() + b"\0" + stmt, hashlib.sha256).hexdigest()}

    def verify(self, stmt, cred):
        oid = cred.get("operator_id", "")
        if cred.get("scheme") != self.scheme or not hmac.compare_digest(
                hmac.new(self.key, oid.encode() + b"\0" + stmt, hashlib.sha256).hexdigest(), cred.get("mac", "")):
            raise PermissionError("bad credential")
        return oid

    def authorized(self, oid, action, scope):
        return scope["manifest_sha256"] in self.operators.get(oid, set())


def _w(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False, default=str) + "\n")


def _load(p):
    return json.loads(Path(p).read_bytes())


def _starts(root, man, exe):
    now = datetime.now(timezone.utc)
    approvals = fixture_records(man, exe, now)
    st = ph.state(root, man, exe)
    return {v["vehicle_id"]: mv.check_approval(approvals[v["vehicle_id"]], mission_id=man["mission_id"], vehicle_id=v["vehicle_id"],
                                               plan_sha256=v["plan"]["sha256"], execution_id=exe, manifest=man, now=now, hold=st)
            for v in man["vehicles"]}


def _ledger(root, man, exe):
    log, _ = ph._paths(root, man["manifest_sha256"], exe)
    out = []
    for line in log.read_text().splitlines() if log.exists() else []:
        e = json.loads(line)
        out.append({k: e.get(k) for k in ("seq", "kind", "by", "at", "reason")} |
                   {"basis_case": (e.get("basis") or {}).get("case"),
                    "credential": (e.get("credential") or {}).get("scheme") if e.get("credential") else None})
    return out


def _view(out, case, *, title, root, man, exe, assessment, run=None, notes=(), checks=True):
    st = ph.state(root, man, exe)
    if run is not None:
        checks = {d["vehicle_id"]: d.get("problems") or [f"{d['decision']} (existing dependency control)"]
                  for d in run["decisions"] if d["decision"] in ("START_BLOCKED_BY_HOLD", "APPROVAL_REFUSED", "ROVER_NOT_RELEASED")}
    else:
        checks = _starts(root, man, exe) if checks else {}
    view = {"schema": "tfg.plan-hold-view/1", "case": case, "title": title, "scope": {"mission_id": man["mission_id"],
            "manifest_sha256": man["manifest_sha256"], "execution_id": exe}, "assessment_case": assessment and assessment["case"],
            "assessment_v1": assessment and assessment["v1"], "hold": st, "ledger": _ledger(root, man, exe),
            "start_checks": checks, "states": ph.continuity_view(assessment, st, start_checks=checks),
            "run": run and {"global": run["global"], "vehicles": {k: v["status"] for k, v in run["vehicles"].items()},
                            "decisions": [{k: d.get(k) for k in ("at", "decision", "vehicle_id", "problems", "hold_status")}
                                          for d in run["decisions"]]},
            "notes": list(notes), "commands_sent": 0, "mavlink": "none", "authentication_in_repository": ph.AUTHENTICATION_STATUS}
    _w(out / case / "hold-view.json", view)
    return view["states"]


def build(out: Path) -> dict:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    man = _load(V1 / "manifest.json")
    event = _load(ADAPT / "B-no-viable-option/cycle/engine-event.json")
    evidence = [json.loads(l) for l in (ADAPT / "B-no-viable-option/cycle/input-observations.jsonl").read_text().splitlines()]
    b = pc.assess_v1(event, man, reserve_percent=20.0, completed={"AIR_drone_01"})
    approvals_for = lambda exe: fixture_records(man, exe, datetime.now(timezone.utc))
    res = {}
    # A: no hold
    exe = mv.new_execution_id()
    run = mv.run_mission(V1, mv.DeterministicSimAdapter(), approvals_for(exe), execution_id=exe, out_root=out / "A-v1-safe/runs",
                         rover_profile="SITL_NATIVE")
    res["A-v1-safe"] = _view(out, "A-v1-safe", title="A · V1 sigue siendo segura y no hay retención: los inicios proceden",
                             root=out / "A-v1-safe/runs", man=man, exe=exe, assessment={"case": "A", "v1": "V1_OBSERVED_SAFE"},
                             run=run, notes=["V1 starts under its own offline-test approvals; nothing is held"])
    # B without authentication (the real state of the repository)
    root, exe = out / "B-production-no-authentication/runs", event["execution_id"]
    ph.request_hold(root, man, exe, plan_version=1, requested_by={"role": "OBSERVER", "id": "task_observer"}, assessment=b,
                    evidence=evidence)
    try:
        ph.create_hold(root, man, exe, plan_version=1, operator_id="operator", credential_for=lambda s: {"local": "declared"},
                       assessment=b, evidence=evidence, reason="incident B")
    except ph.HoldOperationDisabled as exc:
        refused = str(exc)
    res["B-production-no-authentication"] = _view(
        out, "B-production-no-authentication", title="B · incidencia que invalida V1, sin autenticación de operador",
        root=root, man=man, exe=exe, assessment=b, notes=[
            "the observer's request is recorded and has no effect", f"create refused: {refused}",
            "the hold is NOT active; new starts are not blocked by it: the system stays INTERVENTION_REQUIRED",
            "existing controls still apply at a live start: admission refuses an unavailable / stale vehicle"])
    # B with the test-only authenticator, hold created while drone_01 executes
    auth = TestOnlyHmacAuthenticator({"test-operator": {man["manifest_sha256"]}})
    original = ph.operator_authenticator
    ph.operator_authenticator = lambda: auth
    try:
        exe = mv.new_execution_id()
        root = out / "B-test-authenticator/runs"
        bb = dict(b)

        class Adapter(mv.DeterministicSimAdapter):
            def execute(self, vehicle_id, binding, plan_bytes, router):
                if vehicle_id == "drone_01":
                    ph.request_hold(root, man, exe, plan_version=1, requested_by={"role": "OBSERVER", "id": "task_observer"},
                                    assessment=bb, evidence=[])
                    ph.create_hold(root, man, exe, plan_version=1, operator_id="test-operator", credential_for=auth.sign("test-operator"),
                                   assessment=bb, evidence=[], reason="incident B (test authenticator)")
                return super().execute(vehicle_id, binding, plan_bytes, router)
        run = mv.run_mission(V1, Adapter(), approvals_for(exe), execution_id=exe, out_root=root, rover_profile="SITL_NATIVE")
        res["B-test-authenticator"] = _view(
            out, "B-test-authenticator", title="B · retención activa con un autenticador DE PRUEBA (no es autenticación de operador)",
            root=root, man=man, exe=exe, assessment=b, run=run, notes=[
                "TEST ONLY: an HMAC key held by this process stands in for an operator credential",
                "hold created while drone_01 executes: drone_01 receives no new order and completes",
                "later starts are refused PLAN_ON_HOLD whatever approval exists"])
        # tampered store
        exe = mv.new_execution_id()
        root = out / "tampered-store/runs"
        ph.create_hold(root, man, exe, plan_version=1, operator_id="test-operator", credential_for=auth.sign("test-operator"),
                       assessment=b, evidence=[], reason="incident B")
        log, _ = ph._paths(root, man["manifest_sha256"], exe)
        log.write_text(log.read_text().replace("incident B", "nothing to see"))
        run = mv.run_mission(V1, mv.DeterministicSimAdapter(), approvals_for(exe), execution_id=exe, out_root=root,
                             rover_profile="SITL_NATIVE")
        res["tampered-store"] = _view(out, "tampered-store", title="Registro de retención manipulado: el alcance falla cerrado",
                                      root=root, man=man, exe=exe, assessment=b, run=run, notes=[
                                          "an edited entry is TAMPERED: the scope is INVALID, every new start is refused",
                                          "no hold is reported as active; nothing can be appended to 'fix' it"])
    finally:
        ph.operator_authenticator = original
    # C: the sealed flight's final instant
    c = _load(OBS / "v1/sitl-4-rover-result.json")
    sman = _load(SITL_MISSION / "manifest.json")
    root, exe = out / "C-unknown/runs", "EXE-240672bc97e8"
    recs = [json.loads(l) for l in (OBS / "replay/4-rover-result.jsonl").read_text().splitlines()]
    ph.request_hold(root, sman, exe, plan_version=1, requested_by={"role": "OBSERVER", "id": "task_observer"}, assessment=c,
                    evidence=recs)
    res["C-unknown"] = _view(out, "C-unknown", title="C · estado de V1 desconocido (telemetría cerrada, rover sin finalización)",
                             root=root, man=sman, exe=exe, assessment=c, checks=False, notes=[
                                 "no offline start check is shown: an offline test approval would say nothing about a live start",
                                 "uncertainty enables nothing: the observer only records a request",
                                 "a live start would still need a current admission observation (≤ 3 s) and a new approval"])
    _w(out / "summary.json", res)
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True)
    print(json.dumps(build(ap.parse_args(argv).out), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
