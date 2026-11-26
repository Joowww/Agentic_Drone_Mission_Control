"""Multi-vehicle execution of a supervisor mission: 2 ArduCopter + 1 ArduRover under one supervision.

Vertical slice: mission dir (manifest + one .plan per vehicle) -> per-vehicle approval -> ordered execution through
adapters -> per-vehicle observation -> global result -> exported run (decisions, traces, hashes) for the viewer.

Guarantees enforced here (tests/test_supervisor_multi_vehicle.py):
  * identity: each vehicle has its own binding (vehicle id, class, SYSID, instance, endpoint) from the 2+1 baseline;
    every command goes through ``Router.send``, which refuses a packet whose target SYSID is not the bound vehicle's;
  * approvals are bound to (mission, vehicle, plan SHA-256, execution id) and are single-use per execution;
  * order and isolation: drones first; the rover runs only if every drone COMPLETED. A failure never authorises
    another vehicle to move (dependants are BLOCKED_DEPENDENCY, never executed);
  * resources: every adapter must report its session released; otherwise the run is CLOSE_UNVERIFIED;
  * honesty: a run through ``DeterministicSimAdapter`` is labelled SIMULATED_ADAPTER and its best global state is
    COMPLETED_SIMULATED_ADAPTERS. ``COMPLETED`` is reserved for runs where every vehicle reports REAL_SITL evidence.

The deterministic adapter replays the .plan kinematically (no physics, no MAVLink socket). Real adapters plug into
the same interface: the drone H2 protected request and the accredited rover route executor (both need operator
authorisations on the simulation host; see docs/NEXT_INCREMENT_2DRONES_ROVER.md).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import uuid

from multiagent.supervisor import plan_dispatch as pd

SCHEMA = "tfg.multiagent.multi-vehicle-run/1"
TAKEOFF, WAYPOINT, LAND, RTL, SPEED = 22, 16, 21, 20, 178

# Baseline 2 x ArduCopter + 1 x ArduRover (tfg_demo_2drones.launch.py: instance i -> sysid i+1, tcp 5760 + 10 i;
# tfg_rover_only.launch.py keeps the rover at instance 2, sysid 3).
BASELINE_FLEET = {
    "drone_01": {"vehicle_class": "ArduCopter", "sysid": 1, "instance": 0, "namespace": "drone1", "endpoint": "tcp:5760"},
    "drone_02": {"vehicle_class": "ArduCopter", "sysid": 2, "instance": 1, "namespace": "drone2", "endpoint": "tcp:5770"},
    "rover_01": {"vehicle_class": "ArduRover", "sysid": 3, "instance": 2, "namespace": "rover1", "endpoint": "tcp:5780"},
}


class RunRefused(PermissionError):
    pass


def _utc():
    return datetime.now(timezone.utc).isoformat()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------------------------- approvals
def approve(mission_id: str, vehicle_id: str, plan_sha256: str, execution_id: str, operator: str) -> dict:
    """Operator approval for ONE vehicle, ONE plan, ONE execution. Never created by an adapter or a model."""
    body = {"mission_id": mission_id, "vehicle_id": vehicle_id, "plan_sha256": plan_sha256,
            "execution_id": execution_id, "operator": operator, "issued_at": _utc()}
    body["approval_id"] = _sha(json.dumps(body, sort_keys=True).encode())[:16]
    return body


def check_approval(approval: dict | None, *, mission_id, vehicle_id, plan_sha256, execution_id) -> list[str]:
    if not approval:
        return ["NO_APPROVAL"]
    expected = {"mission_id": mission_id, "vehicle_id": vehicle_id, "plan_sha256": plan_sha256,
                "execution_id": execution_id}
    return [f"APPROVAL_{k.upper()}_MISMATCH" for k, v in expected.items() if approval.get(k) != v]


# ---------------------------------------------------------------------------------------------- routing
class Router:
    """The only path from the coordinator to a vehicle: a packet must name the SYSID of the vehicle it is for."""

    def __init__(self, bindings: dict):
        self.bindings, self.delivered, self.refused = bindings, [], []

    def send(self, vehicle_id: str, packet: dict):
        b = self.bindings.get(vehicle_id)
        if b is None or packet.get("target_sysid") != b["sysid"]:
            self.refused.append({"vehicle_id": vehicle_id, "packet": packet})
            raise RunRefused(f"WRONG_VEHICLE: packet for SYSID {packet.get('target_sysid')} is not {vehicle_id}")
        self.delivered.append({"vehicle_id": vehicle_id, **packet})


# --------------------------------------------------------------------------------------------- adapters
def plan_route(plan_bytes: bytes) -> dict:
    m = json.loads(plan_bytes)["mission"]
    home = m["plannedHomePosition"]
    speed = float(m.get("cruiseSpeed") or 1.0)
    steps, alt = [], 0.0
    for it in m["items"]:
        c, p = it["command"], it["params"]
        if c == SPEED and p[1]:
            speed = float(p[1])
        elif c == TAKEOFF:
            alt = float(p[6])
            steps.append(("TAKEOFF", home[0], home[1], alt))
        elif c == WAYPOINT:
            steps.append(("WAYPOINT", p[4], p[5], float(p[6]) if p[6] else alt))
        elif c in (LAND, RTL):
            steps.append(("LAND" if c == LAND else "RTL", p[4] or home[0], p[5] or home[1], 0.0))
    return {"home": home, "speed": speed, "steps": steps}


class DeterministicSimAdapter:
    """Kinematic replay of a .plan (1 Hz samples, constant speed). Not physics, not SITL: SIMULATED_ADAPTER."""
    data_kind = "SIMULATED_ADAPTER"

    def __init__(self, failures: dict | None = None, leak: set | None = None):
        # failures: {vehicle_id: (step_index, reason)}; leak: vehicles whose session is never released
        self.failures, self.leak, self.sessions = dict(failures or {}), set(leak or ()), {}

    def open(self, vehicle_id: str, binding: dict, execution_id: str) -> dict:
        self.sessions[vehicle_id] = {"execution_id": execution_id, "sysid": binding["sysid"], "open": True}
        return {"vehicle_id": vehicle_id, "sysid": binding["sysid"], "session": execution_id}

    def execute(self, vehicle_id: str, binding: dict, plan_bytes: bytes, router: Router) -> dict:
        route = plan_route(plan_bytes)
        lat, lon, alt = route["home"][0], route["home"][1], 0.0
        t, trace, events, path = 0.0, [], [], 0.0
        fail = self.failures.get(vehicle_id)
        router.send(vehicle_id, {"target_sysid": binding["sysid"], "command": "ARM_AND_START"})
        for i, (kind, tlat, tlon, talt) in enumerate(route["steps"]):
            if fail and i == fail[0]:
                events.append({"t": t, "type": "FAILURE", "label": fail[1]})
                return {"status": "FAILED", "failure": fail[1], "trace": trace, "events": events, "path_m": path,
                        "duration_s": t, "final_armed": True}
            router.send(vehicle_id, {"target_sysid": binding["sysid"], "command": kind, "lat": tlat, "lon": tlon,
                                     "alt": talt})
            d = math.hypot((tlat - lat) * 111319.5, (tlon - lon) * 111319.5 * math.cos(math.radians(lat)))
            n = max(1, int(math.ceil(max(d, abs(talt - alt)) / max(route["speed"], 0.1))))
            for k in range(1, n + 1):
                f = k / n
                x, y = pd.to_gazebo(lat + (tlat - lat) * f, lon + (tlon - lon) * f)
                trace.append({"t": t + k, "lat": lat + (tlat - lat) * f, "lon": lon + (tlon - lon) * f,
                              "alt": alt + (talt - alt) * f, "x": x, "y": y})
            t += n
            path += d
            lat, lon, alt = tlat, tlon, talt
            events.append({"t": t, "type": "STEP", "label": f"{kind} {i + 1} reached"})
        return {"status": "COMPLETED", "trace": trace, "events": events, "path_m": round(path, 1),
                "duration_s": t, "final_armed": False}

    def close(self, vehicle_id: str) -> dict:
        s = self.sessions.get(vehicle_id)
        if s and vehicle_id not in self.leak:
            s["open"] = False
        return {"vehicle_id": vehicle_id, "released": bool(s) and not s["open"]}


# ------------------------------------------------------------------------------------------- coordinator
@dataclass
class Run:
    execution_id: str
    mission_id: str
    decisions: list = field(default_factory=list)
    vehicles: dict = field(default_factory=dict)

    def decide(self, what, **detail):
        self.decisions.append({"at": _utc(), "decision": what, **detail})


_USED_EXECUTIONS: set = set()


def run_mission(mission_dir: Path, adapter, approvals: dict, *, execution_id: str, out_root: Path | None = None,
                fleet: dict = BASELINE_FLEET) -> dict:
    mission_dir = Path(mission_dir)
    if execution_id in _USED_EXECUTIONS:
        raise RunRefused("EXECUTION_ID_ALREADY_USED")
    _USED_EXECUTIONS.add(execution_id)
    manifest = json.loads((mission_dir / "manifest.json").read_bytes())
    run = Run(execution_id, manifest["mission_id"])
    dispatch = {v["vehicle_id"]: v for v in pd.dispatch_mission(mission_dir)["vehicles"]}
    order = sorted(manifest["vehicles"], key=lambda v: (v["vehicle_id"].startswith("rover"), v["vehicle_id"]))
    bindings = {v["vehicle_id"]: fleet[v["vehicle_id"]] for v in manifest["vehicles"] if v["vehicle_id"] in fleet}
    router = Router(bindings)
    for v in order:
        vid = v["vehicle_id"]
        rec = run.vehicles[vid] = {"vehicle_id": vid, "binding": bindings.get(vid), "status": "PENDING",
                                   "plan_sha256": v["plan"]["sha256"]}
        if vid not in bindings:
            rec["status"] = "REFUSED"
            run.decide("NO_BINDING", vehicle_id=vid)
            continue
        if dispatch[vid]["stages"]["IMPORTED"] != "DONE" or dispatch[vid]["stages"]["VALIDATED"] != "VALIDATED":
            rec["status"] = "REFUSED"
            run.decide("PLAN_NOT_VALIDATED", vehicle_id=vid, stages=dispatch[vid]["stages"],
                       reasons=dispatch[vid]["reasons"])
            continue
        plan_bytes = (mission_dir / v["plan"]["path"]).read_bytes()
        if _sha(plan_bytes) != v["plan"]["sha256"]:
            rec["status"] = "REFUSED"
            run.decide("PLAN_MODIFIED_AFTER_APPROVAL", vehicle_id=vid)
            continue
        if vid.startswith("rover"):
            drones = [r for k, r in run.vehicles.items() if not k.startswith("rover")]
            if not drones or any(r["status"] not in ("COMPLETED",) for r in drones):
                rec["status"] = "BLOCKED_DEPENDENCY"
                run.decide("ROVER_NOT_RELEASED", vehicle_id=vid,
                           drones={r["vehicle_id"]: r["status"] for r in drones})
                continue
        problems = check_approval(approvals.get(vid), mission_id=run.mission_id, vehicle_id=vid,
                                  plan_sha256=v["plan"]["sha256"], execution_id=execution_id)
        if problems:
            rec["status"] = "REFUSED"
            run.decide("APPROVAL_REFUSED", vehicle_id=vid, problems=problems)
            continue
        adapter.open(vid, bindings[vid], execution_id)
        run.decide("EXECUTE", vehicle_id=vid, sysid=bindings[vid]["sysid"], approval=approvals[vid]["approval_id"])
        try:
            result = adapter.execute(vid, bindings[vid], plan_bytes, router)
        except RunRefused as exc:
            result = {"status": "FAILED", "failure": str(exc), "trace": [], "events": []}
        closed = adapter.close(vid)
        rec.update(status=result["status"], data_kind=adapter.data_kind, result={k: v for k, v in result.items()
                   if k != "trace"}, released=closed["released"], samples=len(result.get("trace", [])))
        rec["_trace"] = result.get("trace", [])
        run.decide("RESULT", vehicle_id=vid, status=result["status"], released=closed["released"])
    statuses = [r["status"] for r in run.vehicles.values()]
    released = all(r.get("released", True) for r in run.vehicles.values() if r["status"] in ("COMPLETED", "FAILED"))
    if not released:
        overall = "CLOSE_UNVERIFIED"
    elif all(s == "COMPLETED" for s in statuses):
        real = all(r.get("data_kind") == "REAL_SITL" for r in run.vehicles.values())
        overall = "COMPLETED" if real else "COMPLETED_SIMULATED_ADAPTERS"
    elif "FAILED" in statuses:
        overall = "FAILED"
    else:
        overall = "INCOMPLETE"
    out = {"schema": SCHEMA, "execution_id": execution_id, "mission_id": run.mission_id, "global": overall,
           "data_kind": getattr(adapter, "data_kind", None), "vehicles": {}, "decisions": run.decisions,
           "commands_delivered": len(router.delivered), "commands_refused": router.refused}
    if out_root:
        d = Path(out_root) / f"{run.mission_id}__{execution_id}"
        d.mkdir(parents=True, exist_ok=False)
        files = {}
        for vid, rec in run.vehicles.items():
            trace = rec.pop("_trace", [])
            if trace:
                p = d / f"{vid}.trace.jsonl"
                p.write_text("".join(json.dumps(s) + "\n" for s in trace))
                files[p.name] = _sha(p.read_bytes())
        out["files_sha256"] = files
    for vid, rec in run.vehicles.items():
        rec.pop("_trace", None)
        out["vehicles"][vid] = rec
    if out_root:
        (d / "run.json").write_text(json.dumps(out, indent=2, default=str) + "\n")
        out["run_dir"] = str(d)
    return out


def new_execution_id() -> str:
    return "EXE-" + uuid.uuid4().hex[:12]
