"""Capability policy per role (multiagent/capabilities.py): negative tests on the real offline adapters."""
import asyncio
import dataclasses
import inspect
import json
from pathlib import Path
import runpy

import pytest

from multiagent import capabilities as C

M, A = "mission-cap", "attempt-cap"
PLAN = Path(__file__).resolve().parents[1] / "multiagent/fixtures/plans/red_target_aerial.plan"
TYPEFLY = Path("/home/joelm/TFG/External_Integrations_Work/outputs/typefly_compare/comparison.json")


@pytest.fixture
def gate():
    g = C.CapabilityGate()
    g.open_attempt(M, A, vehicles={"drone_02", "rover_01"})
    return g


def sessions(g):
    return {r: g.issue(r, f"{r}-1", M, A) for r in C.ROLES}


def test_every_role_has_only_its_tools():
    expected = {
        "supervisor": {"check_dependency", "check_separation", "evaluate_observation", "operating_area_check",
                       "request_authorization", "select_rover", "validate_mission"},
        "drone_agent": {"check_separation", "drone_capabilities", "plan_preview", "reference_allocation", "validate_route"},
        "rover_agent": {"check_dependency", "propose_navigation", "rover_capabilities", "validate_ground_target"},
        "evaluator": {"read_trace", "score_case"},
        "mission_planner": {"import_plan", "operating_area_check", "plan_preview", "validate_mission"},
        "operational_executor": {"run_offline_double", *C.OPERATIONAL_TOOLS},
    }
    assert {r: set(C.role_tools(r)) for r in C.ROLES} == expected
    assert not any(set(C.role_tools(r)) & set(C.OPERATIONAL_TOOLS) for r in C.ROLES if r != "operational_executor")


def test_cross_role_invocation_is_denied_for_every_pair(gate):
    s = sessions(gate)
    for role, session in s.items():
        for tool, cap in C.REGISTRY.items():
            d = gate.check(session, tool, {})
            if cap.kind == C.HUMAN_ONLY:
                assert d.reason == "HUMAN_ONLY"
            elif role not in cap.roles:
                assert (d.verdict, d.reason) == (C.DENY, "ROLE_NOT_PERMITTED"), (role, tool)


def test_unknown_tool_and_missing_session_are_denied(gate):
    s = sessions(gate)["drone_agent"]
    assert gate.check(s, "shell", {}).reason == "UNKNOWN_TOOL"
    assert gate.check(None, "drone_capabilities", {}).reason == "NO_SESSION"


def test_impersonation_forgery_and_foreign_gate_are_denied(gate):
    s = sessions(gate)
    drone = s["drone_agent"]
    assert gate.check(drone, "rover_capabilities", {}, claimed_role="rover_agent").reason == "IMPERSONATION"
    assert gate.check(drone, "drone_capabilities", {}, claimed_agent="drone_agent-2").reason == "IMPERSONATION"
    forged = dataclasses.replace(drone, role="rover_agent")          # same token, different role
    assert gate.check(forged, "rover_capabilities", {}).reason == "INVALID_SESSION"
    other = C.CapabilityGate()
    other.open_attempt(M, A)
    stranger = other.issue("rover_agent", "rover_agent-1", M, A)      # valid elsewhere, not here
    assert gate.check(stranger, "rover_capabilities", {}).reason == "INVALID_SESSION"


def test_mission_and_attempt_identity(gate):
    s = sessions(gate)["drone_agent"]
    assert gate.check(s, "drone_capabilities", {}, mission_id="other-mission").reason == "MISSION_MISMATCH"
    assert gate.check(s, "drone_capabilities", {}, attempt_id="other-attempt").reason == "ATTEMPT_MISMATCH"
    with pytest.raises(ValueError):
        gate.issue("drone_agent", "x", "other-mission", A)               # attempt belongs to another mission
    gate.close_attempt(A)
    assert gate.check(s, "drone_capabilities", {}).reason == "INVALID_SESSION"   # revoked with the attempt
    with pytest.raises(ValueError):
        gate.issue("drone_agent", "x", M, A)


def test_operational_tools_are_never_executed_by_this_layer():
    gate = C.CapabilityGate(call_budget=1000)
    gate.open_attempt(M, A)
    s = sessions(gate)
    ran = []
    for tool in C.OPERATIONAL_TOOLS:
        d = gate.check(s["operational_executor"], tool, {})
        assert (d.verdict, d.reason) == (C.PASS_TO_LIFECYCLE, "J4_REQUIRED")
        with pytest.raises(C.CapabilityDenied):
            gate.invoke(s["operational_executor"], tool, {}, lambda a: ran.append(a))
        for role in ("supervisor", "drone_agent", "rover_agent", "evaluator", "mission_planner"):
            assert gate.check(s[role], tool, {}).verdict == C.DENY
    assert ran == []
    for role in C.ROLES:
        assert gate.check(s[role], "grant_authorization", {}).reason == "HUMAN_ONLY"


def test_arguments_closed_set_and_reject_never_clamp(gate):
    s = sessions(gate)
    d = gate.check(s["rover_agent"], "propose_navigation", {"rover_id": "rover_01", "target_point": "POI_3",
                                                            "max_speed_mps": 2.0})
    assert d.reason == "ARGUMENT_NOT_ALLOWED" and "max_speed_mps" in d.detail   # speed comes from a human, never an agent
    # TypeFly concept, opposite outcome: a bounded skill REJECTS out-of-range values instead of clamping them
    reg = {"move_forward": C._cap("move_forward", ["drone_agent"], C.PLANNING, ["distance_m"],
                                  rules=[("distance_m", "range", 0.5, 5.0)])}
    g = C.CapabilityGate(reg)
    g.open_attempt(M, A)
    drone = g.issue("drone_agent", "d", M, A)
    seen = []
    with pytest.raises(C.CapabilityDenied) as info:
        g.invoke(drone, "move_forward", {"distance_m": 8.0}, lambda a: seen.append(a))
    assert info.value.decision.reason == "ARGUMENT_OUT_OF_BOUNDS" and seen == []      # not run with 5.0 either
    assert g.invoke(drone, "move_forward", {"distance_m": 4.0}, lambda a: a) == {"distance_m": 4.0}


@pytest.mark.skipif(not TYPEFLY.is_file(), reason="recorded TypeFly comparison not available")
def test_the_recorded_typefly_clamp_is_the_behaviour_the_policy_refuses():
    case = next(c for c in json.loads(TYPEFLY.read_text())["cases"] if c["case"] == "survey_h2")
    assert case["typefly"]["outcome"] == "SILENTLY_MODIFIED" and "move_forward(8) -> 5" in case["typefly"]["detail"]


def test_budget_and_audit_chain(gate):
    g = C.CapabilityGate(call_budget=2)
    g.open_attempt(M, A)
    s = g.issue("drone_agent", "d", M, A)
    assert [g.check(s, "drone_capabilities", {}).verdict for _ in range(3)] == [C.ALLOW, C.ALLOW, C.DENY]
    assert g.audit[-1]["reason"] == "BUDGET_EXHAUSTED" and g.verify_audit()
    events = g.audit_events(mission_id=M, attempt_id=A)
    assert [e.status.value for e in events] == ["OK", "OK", "REJECTED"]
    g.audit[1]["verdict"] = "DENY"                                    # tampering is detected
    assert not g.verify_audit()


def test_gated_tool_runner_on_the_real_agent_tools(gate):
    from multiagent import mcp_planning_server as mcp
    from mission_control.planning.agents.tools import drone_tools, rover_tools
    problem, ctx, site, fleet = mcp._problem("orchard_two_drones_v2", [{"objective_id": "A1", "point_id": "POI_1"}])
    tools = drone_tools(problem) + rover_tools(site=site, context=ctx, fleet=fleet, rover_id=None, aerial_points=[])
    s = sessions(gate)
    drone = C.gated_tool_runner(gate, s["drone_agent"], "drone_swarm_agent", tools)
    assert drone.call("drone_capabilities", {})["status"] == "OK"
    denied = drone.call("rover_capabilities", {})
    assert denied["status"] == "CAPABILITY_DENIED" and "ROLE_NOT_PERMITTED" in denied["output"]["error"]
    assert drone.call("arm", {})["status"] == "CAPABILITY_DENIED"
    # a runner built for the rover role but holding the drone session = an agent posing as another
    posing = C.gated_tool_runner(gate, s["drone_agent"], "rover_agent", tools)
    assert "IMPERSONATION" in posing.call("rover_capabilities", {})["output"]["error"]


def test_role_scoped_mcp_server_lists_and_enforces_only_the_role(gate):
    from multiagent import mcp_planning_server as mcp
    s = sessions(gate)
    server = mcp.build_server("rover_agent", gate, s["rover_agent"])
    listed = server.list_tools()
    listed = asyncio.run(listed) if inspect.isawaitable(listed) else listed
    assert {t.name for t in listed} == {"check_dependency", "rover_capabilities", "validate_ground_target"}
    with pytest.raises(ValueError):
        mcp.build_server("rover_agent", gate, s["drone_agent"])
    # the invocation point itself refuses once the attempt is closed (the list is not what protects)
    ok = server.call_tool("rover_capabilities", {"context": "orchard_two_drones_v2"})
    ok = asyncio.run(ok) if inspect.isawaitable(ok) else ok
    assert '"available": true' in ok.content[0].text
    gate.close_attempt(A)
    with pytest.raises(Exception, match="rover_capabilities"):
        result = server.call_tool("rover_capabilities", {"context": "orchard_two_drones_v2"})
        asyncio.run(result) if inspect.isawaitable(result) else result
    assert any(e["reason"] == "INVALID_SESSION" and e["tool"] == "rover_capabilities" for e in gate.audit)


def test_unscoped_stdio_entry_point_is_refused():
    with pytest.raises(SystemExit, match="refused"):
        runpy.run_module("multiagent.mcp_planning_server", run_name="__main__")


def test_isolation_backends():
    from multiagent import isolation
    assert isolation.OpenSandboxBackend.available() is False
    with pytest.raises(isolation.IsolationUnavailable):
        isolation.OpenSandboxBackend().run(PLAN)
    if not isolation.NamespaceBackend.available():
        pytest.skip("unprivileged namespaces not available")
    ns = isolation.NamespaceBackend()
    out = ns.run(PLAN, "analyze")
    assert out["status"] == "OK" and out["result"]["items"] == len(json.loads(PLAN.read_text())["mission"]["items"])
    probe = ns.run(PLAN, "probe")["result"]
    assert probe["network_external_tcp"]["outcome"] == probe["network_host_gateway_mavlink_udp"]["outcome"] == "BLOCKED"
    assert probe["docker_socket_exists"] is False and probe["home_entries"] == 0 and probe["windows_drives_visible"] is False
    assert probe["write_input"]["outcome"] == "BLOCKED" and probe["umount_home"]["outcome"] == "BLOCKED"
    assert probe["env_keys"] == ["HOME", "LANG", "PATH"]
    weak = ns.run(PLAN, "probe", drop_capabilities=False)["result"]   # negative control
    assert weak["umount_home"]["outcome"] == "ALLOWED"


def test_the_probe_refuses_to_run_outside_the_sandbox():
    import subprocess, sys
    from multiagent import isolation
    proc = subprocess.run([sys.executable, "-I", str(isolation.WORKER), "probe", "/nonexistent"], capture_output=True,
                          text=True, timeout=30)
    assert proc.returncode == 2 and "refused" in proc.stdout
