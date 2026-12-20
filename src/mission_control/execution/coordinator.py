"""Multi-vehicle execution of a supervisor mission: 2 ArduCopter + 1 ArduRover under one supervision.

Vertical slice: mission dir (manifest + one .plan per vehicle) -> per-vehicle approval -> ordered execution through
adapters -> per-vehicle observation -> global result -> exported run (decisions, traces, hashes) for the viewer.

Guarantees enforced here (tests/test_supervisor_multi_vehicle.py, tests/test_supervisor_sitl_native_mission.py):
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
from datetime import datetime, timezone, timedelta
import hashlib
import json
import math
from pathlib import Path
import uuid
import os
import re
import copy
import time

from mission_control.persistence.redaction import redact
from mission_control.tracing.trace import Tracer, opik_dry_run

from mission_control.execution import dispatch as pd
from mission_control.authorization import plan_hold
from mission_control.execution.sitl_fleet import sitl_fleet, mission_fleet

SCHEMA = "tfg.multiagent.multi-vehicle-run/1"
TAKEOFF, WAYPOINT, LAND, RTL, SPEED = 22, 16, 21, 20, 178

# Fleet identities follow ONE rule for any number of vehicles (mission_control.execution.sitl_fleet): drones first,
# instance i -> sysid i+1, tcp 5760 + 10 i. The 2+1 baseline below is that rule applied to drone_01, drone_02, rover_01.
BASELINE_FLEET = sitl_fleet(("drone_01", "drone_02", "rover_01"))
# Backends the coordinator admits. A real autopilot backend is admitted only when the adapter itself proves that it
# runs in a loopback-only network namespace (accreditation()); a REAL_SITL label alone is refused.
ACCREDITED_BACKENDS = {"SIMULATED_ADAPTER": "DETERMINISTIC_ADAPTER_NO_SITL",
                       "REAL_SITL": "ARDUPILOT_SITL_NATIVE_ISOLATED"}
DEFAULT_TIMEOUTS_S = {"SIMULATED_ADAPTER": dict(open_s=1.0, execute_s=5.0, close_s=1.0),
                      # admission waits for the autopilot boot, GPS and EKF; a flight lasts minutes
                      "REAL_SITL": dict(open_s=240.0, execute_s=600.0, close_s=10.0)}
MAX_WALL_TIME_SCALE = 50
TIMEOUT_CAPS_S = {"SIMULATED_ADAPTER": dict(open_s=60, execute_s=60, close_s=60),
                  "REAL_SITL": dict(open_s=300, execute_s=900, close_s=30)}


def _accredit(adapter) -> dict | None:
    kind = getattr(adapter, "data_kind", None)
    if kind not in ACCREDITED_BACKENDS:
        raise RunRefused("UNACCREDITED_BACKEND")
    if kind != "REAL_SITL":
        return None
    proof = adapter.accreditation() if callable(getattr(adapter, "accreditation", None)) else None
    if not (isinstance(proof, dict) and proof.get("backend") == "ARDUPILOT_SITL"
            and proof.get("network_interfaces") == ["lo"]):
        raise RunRefused("UNACCREDITED_BACKEND: REAL_SITL requires an adapter proving a loopback-only namespace")
    return proof


def _write_atomic(path: Path, value) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(value, indent=2, default=str) + "\n")
    os.replace(tmp, path)

class RunRefused(PermissionError):
    pass


# ------------------------------------------------------------------------------------- persistent supersession
# A replanned mission supersedes the previous manifest. The record is durable (one file per manifest hash, written
# once) and is read by every later run_mission on the same runs root, after a restart too: approvals bound to a
# superseded manifest are refused even though their own hashes still match the old files. Nothing is deleted.
SUPERSEDED_DIR = ".superseded-manifests"


def supersede(out_root: Path, old_manifest: dict, *, new_manifest: dict, reason: str, at: str | None = None) -> dict:
    if not reason or old_manifest["manifest_sha256"] == new_manifest["manifest_sha256"]:
        raise ValueError("a supersession needs a reason and a different manifest")
    root = Path(out_root) / SUPERSEDED_DIR
    root.mkdir(parents=True, exist_ok=True)
    record = {"schema": "tfg.multiagent.manifest-supersession/1", "mission_id": old_manifest["mission_id"],
              "manifest_sha256": old_manifest["manifest_sha256"], "reason": reason,
              "superseded_by_mission_id": new_manifest["mission_id"],
              "superseded_by_manifest_sha256": new_manifest["manifest_sha256"], "recorded_at": at or _utc()}
    path = root / (old_manifest["manifest_sha256"] + ".json")
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return json.loads(path.read_bytes())          # already superseded: the first record stays authoritative
    with os.fdopen(fd, "w") as f:
        json.dump(record, f, indent=2)
    return record


def superseded(out_root: Path | None, manifest: dict) -> dict | None:
    if not out_root:
        return None
    path = Path(out_root) / SUPERSEDED_DIR / (manifest["manifest_sha256"] + ".json")
    if not path.exists():
        return None
    try:
        record = json.loads(path.read_bytes())
    except ValueError:
        return {"reason": "UNREADABLE_SUPERSESSION_RECORD", "superseded_by_mission_id": None}   # fail closed
    return record if record.get("manifest_sha256") == manifest["manifest_sha256"] else \
        {"reason": "INCONSISTENT_SUPERSESSION_RECORD", "superseded_by_mission_id": None}


def _utc():
    return datetime.now(timezone.utc).isoformat()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------------------------- approvals
def approve(mission_id: str, vehicle_id: str, plan_sha256: str, execution_id: str, operator: str, *, valid_for_s=300, now=None) -> dict:
    """Operator approval for ONE vehicle, ONE plan, ONE execution. Never created by an adapter or a model."""
    now=now or datetime.now(timezone.utc)
    if not operator or type(valid_for_s)not in(int,float)or not math.isfinite(valid_for_s)or not 0<valid_for_s<=3600:raise ValueError('identified operator and bounded validity required')
    body = {"schema":"tfg.adapter-approval/2", "source":"OFFLINE_FIXTURE_ONLY", "mission_id": mission_id, "vehicle_id": vehicle_id, "plan_sha256": plan_sha256,
            "execution_id": execution_id, "operator": operator, "issued_at": now.isoformat(),
            "expires_at":(now+timedelta(seconds=valid_for_s)).isoformat()}
    body["approval_id"] = _sha(json.dumps(body, sort_keys=True).encode())[:16]
    return body


# The approval contract mode is decided by the ACCREDITED backend, never by the record or the caller: a test-fixture
# approval can reach only the deterministic adapter; REAL_SITL accepts only operator records (approval.OPERATIONAL).
APPROVAL_MODE_BY_BACKEND = {"SIMULATED_ADAPTER": "OFFLINE_TEST", "REAL_SITL": "OPERATIONAL"}


def _approval_id(approval: dict) -> str:
    """The identity the existing one-start claim (.approval-claims) is keyed on: approval_id of a record, or the
    nonce of a signed tfg.operator-authorization/1 envelope."""
    return approval.get("approval_id") or approval["payload"]["nonce"]


def check_approval(approval: dict | None, *, mission_id, vehicle_id, plan_sha256, execution_id, manifest=None, now=None,
                   backend: str = "SIMULATED_ADAPTER", superseded: dict | None = None, hold: dict | None = None,
                   plan_version: int = 1) -> list[str]:
    if backend not in APPROVAL_MODE_BY_BACKEND:
        return [f"BACKEND_NOT_ADMITTED_FOR_APPROVAL: {backend!r}"]
    # plan_hold.state() of THIS manifest and execution: an active hold or a doubtful hold store refuses a new start
    # whatever approval exists (OPERATIONAL included). Read only where a vehicle is about to start.
    if hold is not None and hold.get("blocks_new_starts") is not False:
        if hold.get("status") == "ACTIVE":
            return [f"PLAN_ON_HOLD: new starts of this manifest are held (entry {(hold.get('hold') or {}).get('seq')})"]
        return [f"PLAN_HOLD_STATE_INVALID: {hold.get('problems') or hold.get('status')}"]
    if superseded:
        return [f"MANIFEST_SUPERSEDED: {superseded.get('reason')} by {superseded.get('superseded_by_mission_id')}"]
    if not approval:
        return ["NO_APPROVAL"]
    now=now or datetime.now(timezone.utc)
    from mission_control.authorization import approval as security
    if APPROVAL_MODE_BY_BACKEND[backend] == "OPERATIONAL":
        # OPERATIONAL: the operator's plan-approval/1 record (OPERATOR_CLI, written by
        # `mission-control supervisor approve`) bound to this manifest, vehicle, .plan and executor mission hashes,
        # this execution ID and a validity window. It is NOT authenticated: any process of the operator's user could
        # write one; no agent or MCP tool can. A signed tfg.operator-authorization/1 envelope is still verified when
        # given, and only accepted with an enabled trust store.
        if manifest is None:return ['MANIFEST_REQUIRED']
        mission_json=(security.entry(manifest,vehicle_id)or{}).get('mission_json')or{}
        if approval.get('schema')==security.SCHEMA:
            return security.check(approval,manifest,vehicle_id,now=now,mode="OPERATIONAL",session_id=execution_id,
                plan_sha256_on_disk=plan_sha256,mission_json_sha256_on_disk=mission_json.get('sha256'))
        from mission_control.authorization import operator_auth
        if approval.get('schema')!=operator_auth.SCHEMA:
            return ["OFFLINE_FIXTURE_NOT_ACCEPTED_FOR_REAL_SITL: an operator approval record (approval.OPERATIONAL) is required"]
        return operator_auth.check_start(approval,manifest,vehicle_id,execution_id=execution_id,plan_version=plan_version,
            now=now,plan_sha256_on_disk=plan_sha256,mission_json_sha256_on_disk=mission_json.get('sha256'),
            trust=operator_auth.trust_store())
    if approval.get('schema')==security.SCHEMA:
        if manifest is None:return ['MANIFEST_REQUIRED']
        errors=security.check(approval,manifest,vehicle_id,now=now,mode=APPROVAL_MODE_BY_BACKEND[backend],session_id=execution_id,
            plan_sha256_on_disk=plan_sha256,mission_json_sha256_on_disk=(security.entry(manifest,vehicle_id).get('mission_json')or{}).get('sha256'))
        return errors
    if backend != "SIMULATED_ADAPTER":
        return ["OFFLINE_FIXTURE_NOT_ACCEPTED_FOR_REAL_SITL: an operator approval record (approval.OPERATIONAL) is required"]
    errors=[]
    body={k:v for k,v in approval.items()if k!='approval_id'}
    if approval.get('schema')!='tfg.adapter-approval/2' or approval.get('source')!='OFFLINE_FIXTURE_ONLY':errors.append('LEGACY_OR_UNSUPPORTED_APPROVAL')
    if approval.get('approval_id')!=_sha(json.dumps(body,sort_keys=True).encode())[:16]:errors.append('APPROVAL_TAMPERED')
    try:
        issued=datetime.fromisoformat(approval['issued_at']);expires=datetime.fromisoformat(approval['expires_at'])
        if not issued<=now<=expires:errors.append('APPROVAL_EXPIRED_OR_NOT_YET_VALID')
    except (KeyError,ValueError,TypeError):errors.append('APPROVAL_TIME_INVALID')
    expected = {"mission_id": mission_id, "vehicle_id": vehicle_id, "plan_sha256": plan_sha256,
                "execution_id": execution_id}
    return errors+[f"APPROVAL_{k.upper()}_MISMATCH" for k, v in expected.items() if approval.get(k) != v]


# ---------------------------------------------------------------------------------------------- routing
class Router:
    """The only path from the coordinator to a vehicle: a packet must name the SYSID of the vehicle it is for."""

    def __init__(self, bindings: dict):
        self.bindings, self.delivered, self.refused = copy.deepcopy(bindings), [], []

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

    def __init__(self, failures: dict | None = None, leak: set | None = None, cancel=None, link_loss=None, delays=None):
        # failures: {vehicle_id: (step_index, reason)}; leak: vehicles whose session is never released
        self.link_loss=dict(link_loss or {});self.delays=dict(delays or {});self._deadline=None
        self.cancel = cancel
        self.failures, self.leak, self.sessions = dict(failures or {}), set(leak or ()), {}

    def budget(self,phase,vehicle_id,seconds):
        self._deadline=time.perf_counter()+seconds
        delay=self.delays.get((vehicle_id,phase),0)
        if delay:
            time.sleep(min(delay,seconds))
            if delay>=seconds:raise TimeoutError('STATE_TIMEOUT_'+phase.upper())

    def _check_deadline(self):
        if self._deadline is not None and time.perf_counter()>self._deadline:raise TimeoutError('STATE_TIMEOUT_EXECUTE')

    def open(self, vehicle_id: str, binding: dict, execution_id: str) -> dict:
        self.sessions[vehicle_id] = {"execution_id": execution_id, "sysid": binding["sysid"], "open": True}
        return {"vehicle_id": vehicle_id, "sysid": binding["sysid"], "session": execution_id}

    def execute(self, vehicle_id: str, binding: dict, plan_bytes: bytes, router: Router) -> dict:
        route = plan_route(plan_bytes)
        lat, lon, alt = route["home"][0], route["home"][1], 0.0
        t, trace, events, path = 0.0, [], [], 0.0
        fail = self.failures.get(vehicle_id)
        if self.cancel is not None and self.cancel.is_set():
            return {"status":"CANCELLED", "trace":[], "events":[], "path_m":0.0,
                    "duration_s":0.0, "final_armed":False}
        router.send(vehicle_id, {"target_sysid": binding["sysid"], "command": "ARM_AND_START"})
        events.append({"t":0.0,"type":"MODEL_STATE","label":"ARMED","armed":True})
        for i, (kind, tlat, tlon, talt) in enumerate(route["steps"]):
            if self.cancel is not None and self.cancel.is_set():
                return {"status": "CANCELLED", "failure": "COOPERATIVE_CANCEL", "trace": trace,
                        "events": events, "path_m": path, "duration_s": t, "final_armed": True}
            if fail and i == fail[0]:
                events.append({"t": t, "type": "FAILURE", "label": fail[1]})
                return {"status": "FAILED", "failure": fail[1], "trace": trace, "events": events, "path_m": path,
                        "duration_s": t, "final_armed": True}
            router.send(vehicle_id, {"target_sysid": binding["sysid"], "command": kind, "lat": tlat, "lon": tlon,
                                     "alt": talt})
            d = math.hypot((tlat - lat) * 111319.5, (tlon - lon) * 111319.5 * math.cos(math.radians(lat)))
            n = max(1, int(math.ceil(max(d, abs(talt - alt)) / max(route["speed"], 0.1))))
            for k in range(1, n + 1):
                self._check_deadline()
                if vehicle_id in self.link_loss and t+k>=self.link_loss[vehicle_id]:
                    events.append({'t':t+k,'type':'COMMUNICATION_LOST','label':'SIMULATED_LINK_LOSS'})
                    return dict(status='COMMUNICATION_LOST',failure='SIMULATED_LINK_LOSS',trace=trace,events=events,
                                path_m=path,duration_s=t+k,final_armed=True)
                if self.cancel is not None and self.cancel.is_set():
                    return {"status":"CANCELLED", "failure":"COOPERATIVE_CANCEL", "trace":trace,
                            "events":events, "path_m":path, "duration_s":trace[-1]['t'] if trace else t,
                            "final_armed":True}
                f = k / n
                x, y = pd.to_gazebo(lat + (tlat - lat) * f, lon + (tlon - lon) * f)
                trace.append({"t": t + k, "lat": lat + (tlat - lat) * f, "lon": lon + (tlon - lon) * f,
                              "alt": alt + (talt - alt) * f, "x": x, "y": y})
            t += n
            path += d
            lat, lon, alt = tlat, tlon, talt
            events.append({"t": t, "type": "STEP", "label": f"{kind} {i + 1} reached"})
        events.append({"t":t,"type":"MODEL_STATE","label":"STOPPED_DISARMED","armed":False,"stopped":True})
        return {"status": "COMPLETED", "trace": trace, "events": events, "path_m": round(path, 1),
                "duration_s": t, "final_armed": False}

    def close(self, vehicle_id: str) -> dict:
        s = self.sessions.get(vehicle_id)
        if s and vehicle_id not in self.leak:
            s["open"] = False
        return {"vehicle_id": vehicle_id, "released": s is None or not s["open"]}


# ------------------------------------------------------------------------------------------- coordinator
@dataclass
class Run:
    execution_id: str
    mission_id: str
    decisions: list = field(default_factory=list)
    vehicles: dict = field(default_factory=dict)
    tracer: object = None
    on_decide: object = None          # incremental persistence (run.partial.json), called after every decision
    lock: object = field(default_factory=__import__("threading").RLock)

    def decide(self, what, **detail):
        with self.lock:
            self.decisions.append({"at": _utc(), "decision": what, **detail})
            if self.on_decide is not None:
                self.on_decide()
        if self.tracer is not None:
            vid = detail.get("vehicle_id")
            correlation = dict(detail, plan_hash=self.vehicles.get(vid, {}).get("plan_sha256"))
            with self.tracer.span("supervisor", "validation", what, inputs=correlation) as span:
                self.tracer.output(span, correlation, status=detail.get("status", what))


_USED_EXECUTIONS: set = set()


def run_mission(mission_dir: Path, adapter, approvals: dict, *, execution_id: str, out_root: Path | None = None,
                fleet: dict | None = None, analysis_config=None, cancel=None, cancel_vehicles=None, timeouts=None,
                parallel_drones: bool = False, rover_profile: str = "ACCREDITED_GAZEBO", sitl_serial: int = 0) -> dict:
    mission_dir = Path(mission_dir)
    accreditation = _accredit(adapter)
    kind = adapter.data_kind
    if not re.fullmatch(r'EXE-[A-Za-z0-9_-]{1,100}',execution_id):raise RunRefused('EXECUTION_ID_FORMAT')
    # Phase limits are wall-clock. An adapter on a simulator slower than real time declares how much they stretch
    # (1 / its slowest accepted real-time factor); its own waits run on the simulated clock.
    scale=getattr(adapter,'wall_time_scale',1.0)
    if type(scale)not in(int,float)or not 1<=scale<=MAX_WALL_TIME_SCALE:raise RunRefused('INVALID_WALL_TIME_SCALE')
    timeouts={k:v*scale for k,v in DEFAULT_TIMEOUTS_S[kind].items()}|dict(timeouts or {})
    fleet=copy.deepcopy(fleet) if fleet is not None else mission_fleet(mission_dir, serial=sitl_serial)
    if set(timeouts)!={'open_s','execute_s','close_s'}or any(type(v)not in(int,float)or not math.isfinite(v)or not 0<v<=TIMEOUT_CAPS_S[kind][k]*scale for k,v in timeouts.items()):raise RunRefused('INVALID_TIMEOUTS')
    try:
        expected = sitl_fleet(fleet, serial=sitl_serial)
    except ValueError:
        raise RunRefused('FLEET_IDENTITY_NOT_REGISTERED') from None
    for vid,binding in fleet.items():
        if tuple(sorted(binding.items()))!=tuple(sorted(expected[vid].items())):raise RunRefused('FLEET_IDENTITY_NOT_REGISTERED')
    if out_root:
        claims=Path(out_root)/'.execution-claims';claims.mkdir(parents=True,exist_ok=True)
        try:
            fd=os.open(claims/(execution_id+'.json'),os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            with os.fdopen(fd,'w')as f:json.dump({'execution_id':execution_id,'state':'CLAIMED'},f)
        except FileExistsError:raise RunRefused('EXECUTION_ID_ALREADY_USED')from None
    if cancel is not None and isinstance(adapter, DeterministicSimAdapter):
        adapter.cancel = cancel
    if execution_id in _USED_EXECUTIONS:
        raise RunRefused("EXECUTION_ID_ALREADY_USED")
    _USED_EXECUTIONS.add(execution_id)
    manifest = json.loads((mission_dir / "manifest.json").read_bytes())
    tracer = Tracer(mission_id=manifest["mission_id"], run_id=execution_id, data_kind=adapter.data_kind)
    run = Run(execution_id, manifest["mission_id"], tracer=tracer)
    run_dir = None
    if out_root:
        # Created now (not at the end) so that a supervisor that dies leaves its decisions: run.partial.json is
        # rewritten atomically after every decision and replaced by run.json only when the run really ends.
        run_dir = Path(out_root) / f"{run.mission_id}__{execution_id}"
        run_dir.mkdir(parents=True, exist_ok=False)

        def persist():
            _write_atomic(run_dir / "run.partial.json", {
                "schema": SCHEMA, "state": "RUNNING_OR_INTERRUPTED", "execution_id": execution_id,
                "mission_id": run.mission_id, "data_kind": kind, "execution_backend": ACCREDITED_BACKENDS[kind],
                "updated_at": _utc(), "planned_vehicles": [x["vehicle_id"] for x in manifest["vehicles"]],
                "decisions": run.decisions,
                "vehicles": {k: {x: y for x, y in r.items() if x != "_trace"} for k, r in run.vehicles.items()}})
        run.on_decide = persist
    supersession = superseded(out_root, manifest)
    version_dir = re.fullmatch(r"v(\d{4})", mission_dir.parent.name or "")
    plan_version = int(version_dir.group(1)) if version_dir and mission_dir.name == "mission" else 1
    run.decide("RUN_START", dependencies=manifest.get("dependencies", []), backend=ACCREDITED_BACKENDS[kind],
               accreditation=accreditation, approval_mode=APPROVAL_MODE_BY_BACKEND[kind],
               manifest_superseded=supersession)
    dispatch = {v["vehicle_id"]: v for v in pd.dispatch_mission(mission_dir, rover_profile=rover_profile)["vehicles"]}
    order = sorted(manifest["vehicles"], key=lambda v: (v["vehicle_id"].startswith("rover"), v["vehicle_id"]))
    bindings = {v["vehicle_id"]: fleet[v["vehicle_id"]] for v in manifest["vehicles"] if v["vehicle_id"] in fleet}
    router = Router(bindings)
    pending = []

    def flush_parallel():
        import threading
        threads = [threading.Thread(target=execute_vehicle, args=args) for args in pending]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        pending.clear()

    def execute_vehicle(vid, rec, plan_bytes):
        wall_started = time.perf_counter()
        phase = "claim"
        closed = {"released": False}
        try:
            if out_root:
                claims=Path(out_root)/'.approval-claims';claims.mkdir(exist_ok=True)
                aid=_sha(str(_approval_id(approvals[vid])).encode())
                try:
                    fd=os.open(claims/aid,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
                    with os.fdopen(fd,'w')as f:f.write(execution_id)
                except FileExistsError:raise RunRefused('APPROVAL_ALREADY_CONSUMED')from None
            if hasattr(adapter, "bind_context"):
                adapter.bind_context(vid, mission_id=run.mission_id, execution_id=execution_id)
            phase = "open"
            phase_started=time.perf_counter()
            if hasattr(adapter,'budget'):adapter.budget('open',vid,timeouts['open_s'])
            adapter.open(vid, bindings[vid], execution_id)
            if time.perf_counter()-phase_started>timeouts['open_s']:raise TimeoutError('STATE_TIMEOUT_OPEN')
            phase = "execute"
            run.decide("APPROVAL_ACCEPTED", vehicle_id=vid, approval_id=_approval_id(approvals[vid]))
            rec["status"] = "EXECUTING"
            run.decide("EXECUTE", vehicle_id=vid, sysid=bindings[vid]["sysid"], approval=_approval_id(approvals[vid]))
            phase_started=time.perf_counter()
            if hasattr(adapter,'budget'):adapter.budget('execute',vid,timeouts['execute_s'])
            result = adapter.execute(vid, bindings[vid], plan_bytes, router)
            if time.perf_counter()-phase_started>timeouts['execute_s']:raise TimeoutError('STATE_TIMEOUT_EXECUTE')
        except Exception as exc:
            if phase == "open" and isinstance(exc, PermissionError):
                # admission refused before any command (identity, provenance, readiness): nothing was sent
                result = {"status": "REFUSED", "failure": redact(f"{type(exc).__name__}: {exc}"), "trace": [], "events": []}
                run.decide("ADMISSION_REFUSED", vehicle_id=vid, reason=result["failure"])
            else:
                result = {"status": "TIMEOUT" if isinstance(exc,TimeoutError) else "FAILED", "failure": redact(f"{type(exc).__name__}: {exc}"), "trace": [], "events": []}
                run.decide("ADAPTER_ERROR", vehicle_id=vid, status=result["status"], error=result["failure"])
        finally:
            try:
                phase_started=time.perf_counter()
                # Always attempt release; a slow close is reported as unverified.
                closed = adapter.close(vid)
                if time.perf_counter()-phase_started>timeouts['close_s']or getattr(adapter,'delays',{}).get((vid,'close'),0)>=timeouts['close_s']:
                    closed={'released':False}
            except Exception as exc:
                closed = {"released": False}
                run.decide("CLOSE_ERROR", vehicle_id=vid, error=redact(str(exc)))
        if result['status']=='COMPLETED' and bindings[vid]['vehicle_class']=='ArduCopter':
            from mission_control.execution.completion import assess_copter_execution
            verdict=assess_copter_execution(plan_bytes,result,mission_id=run.mission_id,vehicle_id=vid,
                execution_id=execution_id,data_kind=adapter.data_kind,evidence_root=getattr(adapter,'evidence_root',None))
            result['completion']=verdict
            if verdict['status']not in ('CONFIRMED_SIMULATED','CONFIRMED_OBSERVATIONS'):
                result['observed_adapter_status']=result['status']
                result['status']='INCOMPLETE'
                run.decide('COMPLETION_UNCONFIRMED',vehicle_id=vid,errors=verdict['errors'])
        rec['wall_duration_s'] = time.perf_counter() - wall_started
        rec.update(status=result["status"], data_kind=adapter.data_kind, result={k: v for k, v in result.items()
                   if k != "trace"}, released=closed["released"], samples=len(result.get("trace", [])))
        if closed.get("evidence_sha256"):
            rec["evidence_sha256"] = closed["evidence_sha256"]
        rec["_trace"] = result.get("trace", [])
        run.decide("RESULT", vehicle_id=vid, status=result["status"], released=closed["released"],
                   failure=result.get("failure"))

    preadmitted = set()
    if parallel_drones and hasattr(adapter, "preadmit"):
        # Read-only admission of the rover while the drones fly (only for a validated plan with a valid approval).
        # ARM and every movement stay behind the dependency check below; a blocked rover is released at the end.
        for v in order:
            vid = v["vehicle_id"]
            if (vid.startswith("rover") and vid in bindings and approvals.get(vid) is not None
                    and dispatch[vid]["stages"]["VALIDATED"] == "VALIDATED"
                    and not check_approval(approvals[vid], mission_id=run.mission_id, vehicle_id=vid,
                                           plan_sha256=v["plan"]["sha256"], execution_id=execution_id, manifest=manifest,
                                           backend=kind, superseded=supersession, plan_version=plan_version,
                                           hold=plan_hold.state(out_root, manifest, execution_id) if out_root else None)):
                adapter.preadmit(vid, bindings[vid], execution_id)
                preadmitted.add(vid)
                run.decide("PREADMISSION_STARTED", vehicle_id=vid, read_only=True)
    for v in order:
        vid = v["vehicle_id"]
        if vid.startswith("rover") and pending:
            flush_parallel()                 # the rover's dependency check needs both drone results
        rec = run.vehicles[vid] = {"vehicle_id": vid, "binding": bindings.get(vid), "status": "PENDING",
                                   "plan_sha256": v["plan"]["sha256"]}
        if analysis_config is not None and analysis_config.enabled:
            from mission_control.safety.plan_analysis import analyze_plan, registry_constraints
            from mission_control.sandbox.local import read_copy
            try:
                rec['experimental_analysis'] = analyze_plan(
                    read_copy(mission_dir, v['plan']['path']), config=analysis_config,
                    evidence_dir=Path(out_root or mission_dir) / 'analysis', mission_id=run.mission_id,
                    vehicle_id=vid, run_id=execution_id, tracer=tracer,
                    constraints=registry_constraints(json.loads((mission_dir / "registry.json").read_bytes())).get(vid))
            except Exception as exc:
                rec['experimental_analysis'] = dict(status='TOOL_ERROR', errors=[redact(str(exc))],
                                                    authorized_for_execution=False)
        if (cancel is not None and cancel.is_set())or vid in (cancel_vehicles or set()):
            rec['status'] = 'CANCELLED'
            run.decide('CANCELLED', vehicle_id=vid, status='CANCELLED')
            continue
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
            if not drones or any(r["status"] != "COMPLETED" or not r.get("released",True) for r in drones):
                rec["status"] = "BLOCKED_DEPENDENCY"
                run.decide("ROVER_NOT_RELEASED", vehicle_id=vid,
                           drones={r["vehicle_id"]: r["status"] for r in drones})
                continue
        hold = plan_hold.state(out_root, manifest, execution_id) if out_root else None     # read now, at this start
        problems = check_approval(approvals.get(vid), mission_id=run.mission_id, vehicle_id=vid,
                                  plan_sha256=v["plan"]["sha256"], execution_id=execution_id, manifest=manifest,
                                  backend=kind, superseded=supersession, hold=hold, plan_version=plan_version)
        if problems and problems[0].startswith(("PLAN_ON_HOLD", "PLAN_HOLD_STATE_INVALID")):
            rec["status"] = "REFUSED"
            run.decide("START_BLOCKED_BY_HOLD", vehicle_id=vid, problems=problems, hold_status=hold["status"],
                       hold_active=hold["hold_active"])
            continue
        if problems:
            rec["status"] = "REFUSED"
            run.decide("APPROVAL_REFUSED", vehicle_id=vid, problems=problems)
            continue
        if parallel_drones and not vid.startswith("rover"):
            pending.append((vid, rec, plan_bytes))
            continue
        execute_vehicle(vid, rec, plan_bytes)
    if pending:
        flush_parallel()
    for vid in sorted(preadmitted):
        rec = run.vehicles.get(vid)
        if rec is not None and "released" not in rec:          # pre-admitted but never executed (blocked, refused)
            try:
                closed = adapter.close(vid)
                rec["released"] = closed["released"]
                if closed.get("evidence_sha256"):
                    rec["evidence_sha256"] = closed["evidence_sha256"]
            except Exception as exc:
                rec["released"] = False
                run.decide("CLOSE_ERROR", vehicle_id=vid, error=redact(str(exc)))
            run.decide("PREADMISSION_RELEASED", vehicle_id=vid, released=rec["released"])
    statuses = [r["status"] for r in run.vehicles.values()]
    released = all(r.get("released", True) for r in run.vehicles.values())
    if not released:
        overall = "CLOSE_UNVERIFIED"
    elif all(s == "COMPLETED" for s in statuses):
        real = all(r.get("data_kind") == "REAL_SITL" for r in run.vehicles.values())
        overall = "COMPLETED" if real else "COMPLETED_SIMULATED_ADAPTERS"
    elif any(s in ("FAILED","TIMEOUT","COMMUNICATION_LOST")for s in statuses):
        overall = "FAILED"
    else:
        overall = "INCOMPLETE"
    run.decide("RUN_END", status=overall)
    out = {"schema": SCHEMA, "execution_id": execution_id, "mission_id": run.mission_id, "global": overall,
           "data_kind": getattr(adapter, "data_kind", None), "vehicles": {}, "decisions": run.decisions,
           "run_id": execution_id, "dependencies": manifest.get("dependencies", []),
           "timeouts_s":timeouts,"execution_backend":ACCREDITED_BACKENDS[kind],"accreditation":accreditation,
           "rover_profile":rover_profile,
           "replay_protection":"PERSISTENT_CLAIMS"if out_root else"PROCESS_ONLY",
           "failure_vehicles":[vid for vid,v in run.vehicles.items()if v['status']not in ('COMPLETED','PENDING')or not v.get('released',True)],
           "root_failure_vehicles":[vid for vid,v in run.vehicles.items()if v['status']not in ('COMPLETED','PENDING','BLOCKED_DEPENDENCY')or not v.get('released',True)],
           "commands_delivered": len(router.delivered), "commands_refused": router.refused}
    if out_root:
        d = run_dir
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
        from mission_control.tracing.events import write_events
        obs = d / 'observability'
        obs.mkdir()
        tracer.write(obs / 'trace.jsonl')
        out['event_integrity'] = write_events(obs / 'events.jsonl', tracer.records)
        (obs / 'opik_dry_run.json').write_text(json.dumps(opik_dry_run(tracer.records), indent=2))
        run.on_decide = None
        _write_atomic(d / "run.json", out)
        (d / "run.partial.json").unlink(missing_ok=True)   # superseded by the final record
        out["run_dir"] = str(d)
    return out


def new_execution_id() -> str:
    return "EXE-" + uuid.uuid4().hex[:12]
