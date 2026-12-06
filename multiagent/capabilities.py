"""Capability policy per agent role, enforced at the real invocation point (not in the prompt).

Roles: supervisor, drone_agent, rover_agent, evaluator, mission_planner, operational_executor.

``CapabilityGate`` is an ADDITIONAL restriction in front of every tool call. It never replaces the protected J4
lifecycle: an operational tool (flight, motion, simulation lifecycle, upload) is at most handed on as
``PASS_TO_PROTECTED_LIFECYCLE`` (J4_REQUIRED) and is NEVER executed by this layer; authorization tools are human-only.

Checks, in order (the first failure decides; deny by default):
  1. session      the caller presents a session token the gate issued (HMAC over role, agent, mission, attempt)
  2. identity     the role/agent the caller CLAIMS must equal the session's (an agent posing as another is refused)
  3. attempt      the session's attempt is open; the call's mission and attempt equal the session's
  4. tool         known in the registry (unknown tool -> UNKNOWN_TOOL)
  5. human-only   authorization tools are never callable by an agent
  6. role         the tool lists the session's role (cross-role invocation -> ROLE_NOT_PERMITTED)
  7. arguments    closed argument set; declared rules (range, enum) REJECT, never clamp (lesson of the TypeFly
                  comparison: PlanPolicy silently shortened 8 m legs to 5 m)
  8. budget       bounded calls per session (TypeFly bounds loops/plan attempts; here per session)
  9. operational  PASS_TO_PROTECTED_LIFECYCLE, never executed here
Every decision is appended to a hash-chained audit log and can be exported as tfg.obs DECISION events.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import hmac
import json
import secrets

ROLES = ("supervisor", "drone_agent", "rover_agent", "evaluator", "mission_planner", "operational_executor")
# the multi-agent prototype's agent names -> roles
AGENT_ROLE = {"mission_orchestrator": "supervisor", "drone_swarm_agent": "drone_agent", "rover_agent": "rover_agent"}

READ_ONLY, PLANNING, EVALUATION, OFFLINE_DOUBLE, OPERATIONAL, HUMAN_ONLY = (
    "READ_ONLY", "PLANNING", "EVALUATION", "OFFLINE_DOUBLE", "OPERATIONAL", "HUMAN_ONLY")
ALLOW, DENY, PASS_TO_LIFECYCLE = "ALLOW", "DENY", "PASS_TO_PROTECTED_LIFECYCLE"


@dataclass(frozen=True)
class Capability:
    tool: str
    roles: frozenset
    kind: str
    args: frozenset | None = None          # closed set of argument names; None = no arguments checked here
    rules: tuple = ()                      # (arg, "range", lo, hi) | (arg, "enum", values)
    isolate: bool = False                  # untrusted input: run in the isolation backend
    note: str = ""


def _cap(tool, roles, kind, args=None, rules=(), isolate=False, note=""):
    return Capability(tool, frozenset(roles), kind, None if args is None else frozenset(args), tuple(rules), isolate, note)


OPERATIONAL_TOOLS = ("arm", "disarm", "takeoff", "land", "set_mode", "send_command", "upload_mission",
                     "publish_cmd_vel", "start_simulation", "stop_simulation", "restart_simulation",
                     "execute_approved_mission", "start_preflight_sequence")
REGISTRY: dict[str, Capability] = {c.tool: c for c in [
    # mission planner: inputs and their validation
    _cap("import_plan", ["mission_planner"], PLANNING, ["path"], isolate=True, note="untrusted .plan input"),
    _cap("validate_mission", ["mission_planner", "supervisor"], READ_ONLY, ["mission"]),
    _cap("operating_area_check", ["mission_planner", "supervisor"], READ_ONLY, ["mission", "require_accredited"]),
    # drone agent (mission_control.planning.agents.tools.drone_tools)
    _cap("drone_capabilities", ["drone_agent"], READ_ONLY, []),
    _cap("validate_route", ["drone_agent"], READ_ONLY, ["vehicle_id", "sequence"]),
    _cap("check_separation", ["drone_agent", "supervisor"], READ_ONLY, ["assignments"]),
    _cap("reference_allocation", ["drone_agent"], READ_ONLY, []),
    _cap("plan_preview", ["drone_agent", "mission_planner"], PLANNING, ["vehicle_id", "sequence"]),
    # rover agent (mission_control.planning.agents.tools.rover_tools)
    _cap("rover_capabilities", ["rover_agent"], READ_ONLY, []),
    _cap("validate_ground_target", ["rover_agent"], READ_ONLY, ["target_point"]),
    _cap("check_dependency", ["rover_agent", "supervisor"], READ_ONLY, ["point", "aerial_points"]),
    _cap("propose_navigation", ["rover_agent"], PLANNING, ["rover_id", "target_point", "after_task"],
         note="no speed/timeout argument: those come from a human authorization, never from an agent"),
    # supervisor
    _cap("evaluate_observation", ["supervisor"], READ_ONLY, ["observation"]),
    _cap("select_rover", ["supervisor"], PLANNING, ["target_point"]),
    _cap("request_authorization", ["supervisor"], PLANNING, ["proposal_sha256", "scope"],
         note="creates a request record only; nobody but a human grants it"),
    # evaluator
    _cap("read_trace", ["evaluator"], READ_ONLY, ["case"]),
    _cap("score_case", ["evaluator"], EVALUATION, ["case"]),
    # operational executor
    _cap("run_offline_double", ["operational_executor"], OFFLINE_DOUBLE, ["vehicle_id", "plan"]),
    *[_cap(t, ["operational_executor"], OPERATIONAL, note="J4 lifecycle only") for t in OPERATIONAL_TOOLS],
    # human only: no agent role at all
    _cap("authorize", [], HUMAN_ONLY), _cap("grant_authorization", [], HUMAN_ONLY),
]}


@dataclass(frozen=True)
class Session:
    role: str
    agent_id: str
    mission_id: str
    attempt_id: str
    nonce: str
    token: str


@dataclass
class Decision:
    verdict: str
    reason: str
    tool: str
    role: str | None
    agent_id: str | None
    mission_id: str | None
    attempt_id: str | None
    kind: str | None = None
    detail: str | None = None

    @property
    def allowed(self) -> bool:
        return self.verdict == ALLOW


@dataclass
class _Attempt:
    mission_id: str
    vehicles: frozenset
    open: bool = True


class CapabilityDenied(PermissionError):
    def __init__(self, decision: Decision):
        super().__init__(f"{decision.reason}: {decision.detail or ''}")
        self.decision = decision


class CapabilityGate:
    def __init__(self, registry: dict[str, Capability] | None = None, *, call_budget: int = 24, secret: bytes | None = None):
        self.registry = REGISTRY if registry is None else registry
        self.call_budget = call_budget
        self._secret = secret or secrets.token_bytes(32)    # in memory only; never written or logged
        self._sessions: dict[str, Session] = {}
        self._calls: dict[str, int] = {}
        self._attempts: dict[str, _Attempt] = {}
        self.audit: list[dict] = []

    # -------------------------------------------------------------- attempts and sessions
    def open_attempt(self, mission_id: str, attempt_id: str, vehicles=()) -> None:
        current = self._attempts.get(attempt_id)
        if current is not None and current.mission_id != mission_id:
            raise ValueError(f"attempt {attempt_id} already belongs to mission {current.mission_id}")
        self._attempts[attempt_id] = _Attempt(mission_id, frozenset(vehicles))

    def close_attempt(self, attempt_id: str) -> None:
        self._attempts[attempt_id].open = False
        for token in [t for t, s in self._sessions.items() if s.attempt_id == attempt_id]:
            del self._sessions[token]                       # revoked with the attempt

    def _sign(self, *parts: str) -> str:
        return hmac.new(self._secret, "|".join(parts).encode(), hashlib.sha256).hexdigest()

    def issue(self, role: str, agent_id: str, mission_id: str, attempt_id: str) -> Session:
        if role not in ROLES:
            raise ValueError(f"unknown role {role!r}")
        attempt = self._attempts.get(attempt_id)
        if attempt is None or not attempt.open or attempt.mission_id != mission_id:
            raise ValueError("a session is only issued for an open attempt of that mission")
        nonce = secrets.token_hex(8)
        s = Session(role, agent_id, mission_id, attempt_id, nonce, self._sign(role, agent_id, mission_id, attempt_id, nonce))
        self._sessions[s.token] = s
        self._calls[s.token] = 0
        return s

    # -------------------------------------------------------------- decision
    def check(self, session: Session | None, tool: str, args: dict | None = None, *, mission_id: str | None = None,
              attempt_id: str | None = None, claimed_role: str | None = None, claimed_agent: str | None = None) -> Decision:
        d = self._decide(session, tool, args or {}, mission_id, attempt_id, claimed_role, claimed_agent)
        self._record(d)
        return d

    def _decide(self, s, tool, args, mission_id, attempt_id, claimed_role, claimed_agent) -> Decision:
        def out(verdict, reason, detail=None, kind=None):
            return Decision(verdict, reason, tool, getattr(s, "role", None), getattr(s, "agent_id", None),
                            mission_id or getattr(s, "mission_id", None), attempt_id or getattr(s, "attempt_id", None),
                            kind, detail)
        if not isinstance(s, Session):
            return out(DENY, "NO_SESSION")
        issued = self._sessions.get(s.token)
        expected = self._sign(s.role, s.agent_id, s.mission_id, s.attempt_id, s.nonce)
        if issued is None or not hmac.compare_digest(expected, s.token) or issued != s:
            return out(DENY, "INVALID_SESSION", "token not issued by this gate, altered or revoked")
        if (claimed_role is not None and claimed_role != s.role) or (claimed_agent is not None and claimed_agent != s.agent_id):
            return out(DENY, "IMPERSONATION", f"claims {claimed_role or s.role}/{claimed_agent or s.agent_id}, "
                                              f"session is {s.role}/{s.agent_id}")
        attempt = self._attempts.get(s.attempt_id)
        if attempt is None or not attempt.open:
            return out(DENY, "ATTEMPT_NOT_OPEN")
        if mission_id is not None and mission_id != s.mission_id:
            return out(DENY, "MISSION_MISMATCH", f"call for {mission_id}, session of {s.mission_id}")
        if attempt_id is not None and attempt_id != s.attempt_id:
            return out(DENY, "ATTEMPT_MISMATCH", f"call for {attempt_id}, session of {s.attempt_id}")
        cap = self.registry.get(tool)
        if cap is None:
            return out(DENY, "UNKNOWN_TOOL", "deny by default")
        if cap.kind == HUMAN_ONLY:
            return out(DENY, "HUMAN_ONLY", "authorization is granted by a human, never by an agent", cap.kind)
        if s.role not in cap.roles:
            return out(DENY, "ROLE_NOT_PERMITTED", f"{tool} is for {sorted(cap.roles)}", cap.kind)
        if not isinstance(args, dict):
            return out(DENY, "ARGUMENT_NOT_ALLOWED", "arguments must be an object", cap.kind)
        if cap.args is not None and set(args) - cap.args:
            return out(DENY, "ARGUMENT_NOT_ALLOWED", f"unexpected {sorted(set(args) - cap.args)}", cap.kind)
        for rule in cap.rules:
            name, kind = rule[0], rule[1]
            if name not in args:
                continue
            value = args[name]
            if kind == "range":
                lo, hi = rule[2], rule[3]
                if not isinstance(value, (int, float)) or isinstance(value, bool) or not lo <= value <= hi:
                    return out(DENY, "ARGUMENT_OUT_OF_BOUNDS", f"{name}={value!r} outside [{lo}, {hi}]: rejected, "
                                                               "never clamped", cap.kind)
            elif kind == "enum" and value not in rule[2]:
                return out(DENY, "ARGUMENT_OUT_OF_BOUNDS", f"{name}={value!r} not in {sorted(rule[2])}", cap.kind)
        if self._calls.get(s.token, 0) >= self.call_budget:
            return out(DENY, "BUDGET_EXHAUSTED", f"more than {self.call_budget} calls in this session", cap.kind)
        self._calls[s.token] = self._calls.get(s.token, 0) + 1
        if cap.kind == OPERATIONAL:
            return out(PASS_TO_LIFECYCLE, "J4_REQUIRED", "never executed by the capability layer; the protected "
                                                         "lifecycle (J4) decides", cap.kind)
        return out(ALLOW, "CAPABILITY_GRANTED", None, cap.kind)

    def invoke(self, session: Session, tool: str, args: dict, fn, **claims):
        """Runs ``fn(args)`` only on ALLOW; anything else raises CapabilityDenied (operational tools included)."""
        decision = self.check(session, tool, args, **claims)
        if decision.verdict != ALLOW:
            raise CapabilityDenied(decision)
        return fn(args)

    # -------------------------------------------------------------- audit
    def _record(self, d: Decision) -> None:
        prev = self.audit[-1]["entry_sha256"] if self.audit else "0" * 64
        entry = {"index": len(self.audit), "at_utc": datetime.now(timezone.utc).isoformat(), "verdict": d.verdict,
                 "reason": d.reason, "detail": d.detail, "tool": d.tool, "kind": d.kind, "role": d.role,
                 "agent_id": d.agent_id, "mission_id": d.mission_id, "attempt_id": d.attempt_id, "prev_sha256": prev}
        entry["entry_sha256"] = hashlib.sha256(json.dumps(entry, sort_keys=True).encode()).hexdigest()
        self.audit.append(entry)

    def verify_audit(self) -> bool:
        prev = "0" * 64
        for e in self.audit:
            body = {k: v for k, v in e.items() if k != "entry_sha256"}
            if e["prev_sha256"] != prev or hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest() != e["entry_sha256"]:
                return False
            prev = e["entry_sha256"]
        return True

    def audit_events(self, *, mission_id: str, attempt_id: str):
        """The audit as tfg.obs DECISION events (agent ``capability_gate``)."""
        from observability.obs.contract import (Category, Clock, DataDomain, Identity, ObsEvent, Provenance, Status,
                                                event_id_for)
        out = []
        for e in self.audit:
            if e["attempt_id"] not in (attempt_id, None):
                continue
            ok = e["verdict"] == ALLOW
            out.append(ObsEvent(
                event_id=event_id_for("capability_gate", e["entry_sha256"]),
                identity=Identity(mission_id=mission_id, attempt_id=attempt_id, agent_id="capability_gate"),
                category=Category.DECISION, name=f"capability:{e['tool']}",
                status=Status.OK if ok else Status.REJECTED, reason=None if ok else f"{e['reason']}: {e['detail'] or ''}"[:400],
                time=Clock(domain="HOST_UTC", utc=datetime.fromisoformat(e["at_utc"])),
                input={"role": e["role"], "agent_id": e["agent_id"], "tool": e["tool"]},
                output={"verdict": e["verdict"], "reason": e["reason"], "kind": e["kind"], "entry_sha256": e["entry_sha256"]},
                provenance=Provenance(data_domain=DataDomain.OFFLINE_REAL_CODE, producer="multiagent.capabilities@1")))
        return out


def role_tools(role: str, registry: dict[str, Capability] | None = None) -> list[str]:
    return sorted(t for t, c in (REGISTRY if registry is None else registry).items() if role in c.roles)


# ------------------------------------------------------------------ the real invocation points

def gated_tool_runner(gate: CapabilityGate, session: Session, role_name: str, tools, **kw):
    """A multiagent ToolRunner whose every call passes the gate first. ``role_name`` is the prototype's agent name
    (drone_swarm_agent, rover_agent, mission_orchestrator); it must map to the session's role."""
    from mission_control.planning.agents.tools import ToolRunner

    class GatedToolRunner(ToolRunner):
        def _execute(self, name, arguments):
            decision = gate.check(session, name, arguments if isinstance(arguments, dict) else {"_": arguments},
                                  claimed_role=AGENT_ROLE.get(self.role, self.role))
            if decision.verdict != ALLOW:
                return "CAPABILITY_DENIED", {"error": f"{decision.reason}: {decision.detail or ''}",
                                             "verdict": decision.verdict}
            return super()._execute(name, arguments)

    return GatedToolRunner(role_name, tools, **kw)
