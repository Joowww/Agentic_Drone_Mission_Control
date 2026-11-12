"""Explicit active-simulation bindings for offline workflow tests (J4).

Workflow tests used to replace the profile-less readiness with a stub. Since
J4, mission paths require a BOUND active simulation; these helpers give each
test an explicit binding instead of weakening the graph or the gate.
"""
from tools.active_simulation import BOUND, SCHEMA

DEFAULT_OWNER = "00000000-0000-4000-8000-0000000000aa"
TWO_DRONE_VEHICLES = (("drone_01", "v1", "drone1"), ("drone_02", "v2", "drone2"))


def bound(profile="two_drones", vehicles=TWO_DRONE_VEHICLES, owner=DEFAULT_OWNER, launch_pid=4242):
    return {
        "schema": SCHEMA, "status": BOUND, "bound": True, "reasons": [], "movement_authorized": False,
        "observed_at": "2026-11-12T00:00:00+00:00", "owner_id": owner, "profile": profile, "gui": False,
        "environment_execution": {"persistent_identity": {"container_id": "c" * 64},
                                  "container_started_at": "2026-11-12T10:12:55Z", "container_boot_id": "boot"},
        "launch_root": {"pid": launch_pid, "start_ticks": 777},
        "start_record": {"started_at": "2026-11-12T10:20:00+00:00", "finished_at": "2026-11-12T10:20:30+00:00"},
        "vehicles": [{"vehicle_id": v, "interface": i, "robot_name": r, "sysid": int(i[1:]),
                      "instance": int(i[1:]) - 1, "sitl_pid": 5000 + n, "sitl_start_ticks": 900 + n}
                     for n, (v, i, r) in enumerate(vehicles)],
    }


def bound_readiness(readiness, binding):
    """check_bound_simulation_ready double: the test's own readiness plus the explicit binding."""
    def check(**_):
        result = dict(readiness())
        return {**result, "ready": result.get("ready") is True, "binding": binding,
                "profile": binding["profile"], "movement_authorized": False}
    return check


def install(monkeypatch, module, readiness, binding=None):
    """Replace a module's bound readiness and active-simulation resolver with explicit test values."""
    binding = binding or bound()
    monkeypatch.setattr(module, "check_bound_simulation_ready", bound_readiness(readiness, binding))
    if hasattr(module, "resolve_active_simulation"):
        monkeypatch.setattr(module, "resolve_active_simulation", lambda: binding)
    return binding
