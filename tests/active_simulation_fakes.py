"""Explicit active-simulation bindings for offline workflow tests (J4).

Workflow tests used to replace the profile-less readiness with a stub. Since
J4, mission paths require a BOUND active simulation; these helpers give each
test an explicit binding instead of weakening the graph or the gate.
"""
from unittest.mock import Mock

from ros2_gazebo.vehicle_execution_lock import flight_attempt_identity, flight_closure_observed

from ros2_gazebo.active_simulation import BOUND, SCHEMA, TargetNotCurrent, expected_simulation_binding, flight_target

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
    """Replace a module's bound readiness and active-simulation resolver with explicit test values.

    The host-side 'still current' check of a flight target then compares against this same binding
    (a target of another owner/launch is refused, as in the real check)."""
    binding = binding or bound()
    monkeypatch.setattr(module, "check_bound_simulation_ready", bound_readiness(readiness, binding))
    if hasattr(module, "resolve_active_simulation"):
        monkeypatch.setattr(module, "resolve_active_simulation", lambda: binding)
    if hasattr(module, "assert_target_current"):
        def still_current(target, **_):
            current = module.resolve_active_simulation() if hasattr(module, "resolve_active_simulation") else binding
            vehicle = target.vehicle_id, target.interface
            if flight_target(current, *vehicle) != target:
                raise TargetNotCurrent("test binding changed")
        monkeypatch.setattr(module, "assert_target_current", still_current)
    return binding


def install_executor(monkeypatch, module, executor, *, attributed):
    """A doubled executor stamps its successful result with the attempt's flight target, exactly as the real
    executor does, from the expected binding captured before invoking the test double."""
    if not attributed:
        monkeypatch.setattr(module, "execute_approved_mission", executor)
        return executor

    def stamped_call(path, *args, vehicle, **kwargs):
        binding = expected_simulation_binding()
        attempt = flight_attempt_identity(path)
        raw = executor(path, *args, vehicle=vehicle, **kwargs)
        if (isinstance(raw, dict) and (raw.get("success") is True
                                      or flight_closure_observed(raw))
                and "flight_target" not in raw and "flight_attempt" not in raw):
            selected = next((v for v in binding["vehicles"] if v["interface"] == vehicle), None)
            if selected is not None and raw.get("vehicle_id") == selected["vehicle_id"]:
                target = flight_target(binding, selected["vehicle_id"], vehicle)
                return {**raw, "flight_target": target.as_dict(), "flight_attempt": attempt}
        return raw

    if isinstance(executor, Mock):
        class StampingMock:
            """Calls go through the Mock (its later side_effect/return_value and call records apply); the outcome
            is stamped like the real executor's. Attribute access (assert_not_called, ...) is the Mock's."""
            def __call__(self, path, *a, vehicle, **k):
                return stamped_call(path, *a, vehicle=vehicle, **k)

            def __getattr__(self, name):
                return getattr(executor, name)
        wrapper = StampingMock()
        monkeypatch.setattr(module, "execute_approved_mission", wrapper)
        return executor

    def stamped(path, *, vehicle, progress=True, **kwargs):
        return stamped_call(path, vehicle=vehicle, progress=progress, **kwargs)
    monkeypatch.setattr(module, "execute_approved_mission", stamped)
    return stamped


def accept_current(monkeypatch, binding=None):
    """Transport-level host check: only targets of this binding are 'still current' (no real lifecycle read)."""
    from ros2_gazebo import active_simulation
    binding = binding or bound()

    def still_current(target, **_):
        if flight_target(binding, target.vehicle_id, target.interface) != target:
            raise TargetNotCurrent("not the test binding")
    monkeypatch.setattr(active_simulation, "assert_target_current", still_current)
    return binding


def authorized_gate(binding=None, **extra):
    """An authorizing gate double that, like the real gate, carries the bound simulation."""
    binding = binding or bound()
    return {"execution_authorized": True, "simulation": {"ready": True, "binding": binding}, **extra}
