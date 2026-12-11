"""Native-SITL joint mission: rover SITL_NATIVE profile, parallel drones and admission refusal (offline)."""
from __future__ import annotations

import json
from pathlib import Path
import threading

import pytest

from mission_control.execution import coordinator as mv
from mission_control.execution import dispatch as pd
from mission_control.supervisor.graph import Supervisor


@pytest.fixture(autouse=True)
def _signed_operator_trust(monkeypatch):
    """OPERATIONAL approvals are signed envelopes: install the TEST trust store of tests/sitl_operator_approvals."""
    from tests.sitl_operator_approvals import use_test_trust
    use_test_trust(monkeypatch)

ROOT = Path(__file__).resolve().parents[1]
SCENARIO = ROOT / "multiagent/fixtures/supervisor/sitl_joint_native.scenario.json"
TEXT = ("Planifica una inspección de la zona con dos drones y un rover. Divide la zona en dos sectores aéreos y el "
        "rover visita tres puntos terrestres a 0,5 m/s como máximo, con tramos de 6 m como máximo, sin volver al origen.")


@pytest.fixture(scope="module")
def mission(tmp_path_factory):
    out = Supervisor(SCENARIO, out_root=tmp_path_factory.mktemp("native")).plan(TEXT)
    assert out["status"] == "PLANNED", out["reasons"]
    return Path(out["mission_dir"])


from tests.sitl_operator_approvals import operator_records


def approvals(mission, execution_id):
    man = json.loads((mission / "manifest.json").read_bytes())
    return {v["vehicle_id"]: mv.approve(man["mission_id"], v["vehicle_id"], v["plan"]["sha256"], execution_id, "op")
            for v in man["vehicles"]}


def rover_doc(**over):
    doc = {"fileType": "Plan", "geoFence": {}, "rallyPoints": {}, "mission": {
        "firmwareType": 3, "vehicleType": 10, "cruiseSpeed": 0.5, "plannedHomePosition": [-35.36329, 149.16524, 584],
        "items": [{"command": 178, "frame": 2, "params": [1, 0.5, -1, 0, 0, 0, 0]},
                  {"command": 16, "frame": 3, "params": [0, 0, 0, 0, -35.36324, 149.16524, 0]},
                  {"command": 16, "frame": 3, "params": [0, 0, 0, 0, -35.36324, 149.16529, 0]}]}}
    doc["mission"].update(over)
    return doc


def test_native_mission_validates_all_three_only_with_the_native_profile(mission):
    native = {v["vehicle_id"]: v["stages"]["VALIDATED"]
              for v in pd.dispatch_mission(mission, rover_profile="SITL_NATIVE")["vehicles"]}
    assert native == {"drone_01": "VALIDATED", "drone_02": "VALIDATED", "rover_01": "VALIDATED"}
    accredited = {v["vehicle_id"]: v for v in pd.dispatch_mission(mission)["vehicles"]}        # default profile
    assert accredited["rover_01"]["stages"]["VALIDATED"] == "REJECTED"                     # legs > 1 m, 0.5 m/s


def test_native_profile_accepts_a_compliant_plan():
    assert pd.validate_rover_native(rover_doc())["reasons"] == []


@pytest.mark.parametrize("mutate,reason", [
    (lambda d: d["mission"]["items"][0]["params"].__setitem__(1, 1.5), "SPEED_OUT_OF_PROFILE"),
    (lambda d: d["mission"]["items"].pop(0), "EXPLICIT_SPEED_REQUIRED"),
    (lambda d: d["mission"].update(vehicleType=2), "NOT_AN_ARDUROVER_PLAN"),
    (lambda d: d["mission"]["items"][1]["params"].__setitem__(6, 3.0), "WAYPOINT_FRAME_OR_ALTITUDE"),
    (lambda d: d["mission"]["items"].append({"command": 20, "frame": 2, "params": [0] * 7}), "COMMAND_NOT_IN_PROFILE"),
    (lambda d: d["geoFence"].update(polygons=[{"polygon": []}]), "GEOFENCE_OR_RALLY_NOT_SUPPORTED"),
    (lambda d: d["mission"]["items"][2]["params"].__setitem__(5, 149.1660), "LEG"),            # ~66 m leg
])
def test_native_profile_rejects(mutate, reason):
    doc = rover_doc()
    mutate(doc)
    assert any(r.startswith(reason) for r in pd.validate_rover_native(doc)["reasons"])


def test_parallel_drones_run_concurrently_and_the_rover_waits_for_both(mission):
    started = []
    barrier = threading.Barrier(2, timeout=5)

    class Probe(mv.DeterministicSimAdapter):
        def execute(self, vid, binding, plan_bytes, router):
            if vid.startswith("drone"):
                started.append(vid)
                barrier.wait()                       # both drones inside execute at the same time, or it times out
            return super().execute(vid, binding, plan_bytes, router)

    ex = mv.new_execution_id()
    r = mv.run_mission(mission, Probe(), approvals(mission, ex), execution_id=ex, parallel_drones=True,
                       rover_profile="SITL_NATIVE")
    assert sorted(started) == ["drone_01", "drone_02"]
    seq = [(d["decision"], d.get("vehicle_id"), d.get("status")) for d in r["decisions"]]
    rover_exec = seq.index(("EXECUTE", "rover_01", None))
    assert {("RESULT", "drone_01", "COMPLETED"), ("RESULT", "drone_02", "COMPLETED")} <= set(seq[:rover_exec])
    assert r["global"] == "COMPLETED_SIMULATED_ADAPTERS"


def test_admission_refusal_sends_nothing_and_blocks_the_rover(mission):
    class Refusing(mv.DeterministicSimAdapter):
        def open(self, vid, binding, execution_id):
            if vid == "drone_02":
                raise PermissionError("drone_02: not the bound SITL autopilot (MAV_SYSID 1)")
            return super().open(vid, binding, execution_id)

    ex = mv.new_execution_id()
    r = mv.run_mission(mission, Refusing(), approvals(mission, ex), execution_id=ex, parallel_drones=True,
                       rover_profile="SITL_NATIVE")
    assert r["vehicles"]["drone_02"]["status"] == "REFUSED"
    assert r["vehicles"]["drone_01"]["status"] == "COMPLETED"
    assert r["vehicles"]["rover_01"]["status"] == "BLOCKED_DEPENDENCY"
    assert any(d["decision"] == "ADMISSION_REFUSED" and d["vehicle_id"] == "drone_02" for d in r["decisions"])
    assert not any(d["decision"] == "EXECUTE" and d["vehicle_id"] == "drone_02" for d in r["decisions"])


def test_adapter_exception_fails_only_that_vehicle(mission):
    class Crashing(mv.DeterministicSimAdapter):
        def execute(self, vid, binding, plan_bytes, router):
            if vid == "drone_01":
                raise OSError("connection reset")
            return super().execute(vid, binding, plan_bytes, router)

    ex = mv.new_execution_id()
    r = mv.run_mission(mission, Crashing(), approvals(mission, ex), execution_id=ex, rover_profile="SITL_NATIVE")
    assert r["vehicles"]["drone_01"]["status"] == "FAILED"
    assert "OSError" in r["vehicles"]["drone_01"]["result"]["failure"]
    assert r["vehicles"]["drone_02"]["status"] == "COMPLETED"
    assert r["vehicles"]["rover_01"]["status"] == "BLOCKED_DEPENDENCY" and r["global"] == "FAILED"


# ------------------------------------------------------------------------------------- REAL_SITL admission
class AccreditedLabel(mv.DeterministicSimAdapter):
    """Accredited like the MAVLink adapter, but its results carry no observation report."""
    data_kind = "REAL_SITL"

    def accreditation(self):
        return {"backend": "ARDUPILOT_SITL", "network_interfaces": ["lo"]}


@pytest.mark.parametrize("proof", [None, {"backend": "ARDUPILOT_SITL", "network_interfaces": ["eth0", "lo"]},
                                   {"backend": "GAZEBO", "network_interfaces": ["lo"]}])
def test_real_sitl_needs_the_adapter_to_prove_a_loopback_only_namespace(mission, proof):
    class Unproven(AccreditedLabel):
        def accreditation(self):
            return proof
    ex = mv.new_execution_id()
    with pytest.raises(mv.RunRefused, match="UNACCREDITED_BACKEND"):
        mv.run_mission(mission, Unproven(), approvals(mission, ex), execution_id=ex, rover_profile="SITL_NATIVE")


def test_accredited_real_sitl_without_observation_report_is_never_completed(mission):
    ex = mv.new_execution_id()
    r = mv.run_mission(mission, AccreditedLabel(), operator_records(mission, ex), execution_id=ex, rover_profile="SITL_NATIVE",
                       timeouts={"open_s": 5, "execute_s": 120, "close_s": 5})
    assert r["execution_backend"] == "ARDUPILOT_SITL_NATIVE_ISOLATED"
    assert [r["vehicles"][v]["status"] for v in ("drone_01", "drone_02")] == ["INCOMPLETE", "INCOMPLETE"]
    assert r["vehicles"]["drone_01"]["result"]["completion"]["errors"] == ["TRUSTED_OBSERVATION_ROOT_REQUIRED"]
    assert r["vehicles"]["rover_01"]["status"] == "BLOCKED_DEPENDENCY" and r["global"] == "INCOMPLETE"


@pytest.mark.parametrize("kind,timeouts,ok", [
    (mv.DeterministicSimAdapter, {"execute_s": 61}, False),             # simulated budgets keep their 60 s cap
    (AccreditedLabel, {"execute_s": 900}, True),
    (AccreditedLabel, {"execute_s": 901}, False),
    (AccreditedLabel, {"open_s": 301}, False)])
def test_time_budgets_are_capped_per_backend(mission, kind, timeouts, ok):
    ex = mv.new_execution_id()
    call = lambda: mv.run_mission(mission, kind(), approvals(mission, ex), execution_id=ex, timeouts=timeouts,
                                  rover_profile="SITL_NATIVE")
    if ok:
        call()
    else:
        with pytest.raises(mv.RunRefused, match="INVALID_TIMEOUTS"):
            call()


class SlowSimulatorLabel(AccreditedLabel):
    def __init__(self, scale):
        super().__init__()
        self.wall_time_scale = scale


@pytest.mark.parametrize("scale,timeouts,ok", [
    (10.0, None, True),
    (10.0, {"execute_s": 9000}, True),               # the cap stretches with the simulator
    (10.0, {"execute_s": 9001}, False),
    (0.5, None, False),                              # never shorter than real time
    (51.0, None, False)])
def test_phase_limits_stretch_with_a_slower_simulator(mission, scale, timeouts, ok):
    ex = mv.new_execution_id()
    call = lambda: mv.run_mission(mission, SlowSimulatorLabel(scale), approvals(mission, ex), execution_id=ex,
                                  timeouts=timeouts, rover_profile="SITL_NATIVE")
    if ok:
        assert call()["timeouts_s"]["open_s"] == mv.DEFAULT_TIMEOUTS_S["REAL_SITL"]["open_s"] * scale
    else:
        with pytest.raises(mv.RunRefused, match="INVALID_(TIMEOUTS|WALL_TIME_SCALE)"):
            call()


# ------------------------------------------------------------------------------------- incremental persistence
def test_a_supervisor_that_dies_leaves_its_decisions_and_no_final_record(mission, tmp_path):
    class Dies(mv.DeterministicSimAdapter):
        def execute(self, vid, binding, plan_bytes, router):
            if vid == "drone_02":
                raise SystemExit("supervisor killed")                    # not an Exception: nothing handles it
            return super().execute(vid, binding, plan_bytes, router)
    ex = mv.new_execution_id()
    with pytest.raises(SystemExit):
        mv.run_mission(mission, Dies(), approvals(mission, ex), execution_id=ex, out_root=tmp_path,
                       rover_profile="SITL_NATIVE")
    run_dir = next(tmp_path.glob("SUP-*__" + ex))
    assert not (run_dir / "run.json").exists()
    partial = json.loads((run_dir / "run.partial.json").read_text())
    assert partial["state"] == "RUNNING_OR_INTERRUPTED"
    assert partial["vehicles"]["drone_01"]["status"] == "COMPLETED"
    assert partial["vehicles"]["drone_02"]["status"] == "EXECUTING"
    assert [d["decision"] for d in partial["decisions"]][-1] == "EXECUTE"


def test_a_finished_run_replaces_the_partial_record(mission, tmp_path):
    ex = mv.new_execution_id()
    r = mv.run_mission(mission, mv.DeterministicSimAdapter(), approvals(mission, ex), execution_id=ex,
                       out_root=tmp_path, rover_profile="SITL_NATIVE")
    run_dir = Path(r["run_dir"])
    assert (run_dir / "run.json").exists() and not (run_dir / "run.partial.json").exists()


def test_recovery_after_a_supervisor_crash_never_fabricates_a_completion(mission, tmp_path):
    from mission_control.execution import sitl_recover

    class Dies(mv.DeterministicSimAdapter):
        def execute(self, vid, binding, plan_bytes, router):
            if vid == "drone_02":
                raise SystemExit("supervisor killed")
            return super().execute(vid, binding, plan_bytes, router)
    ex = mv.new_execution_id()
    with pytest.raises(SystemExit):
        mv.run_mission(mission, Dies(), approvals(mission, ex), execution_id=ex, out_root=tmp_path / "runs",
                       rover_profile="SITL_NATIVE")
    run_dir = next((tmp_path / "runs").glob("SUP-*__" + ex))
    tele = tmp_path / "telemetry" / ex
    tele.mkdir(parents=True)
    (tele / "drone_02.events.jsonl").write_text(
        '{"t": 40.0, "event": "MODE", "custom_mode": 4, "armed": true}\n'
        '{"t": 55.0, "event": "WAYPOINT", "index": 2, "reached": true}\n{"t": 56.0, "ev')    # cut by the crash
    obs = tmp_path / "observe"
    obs.mkdir()
    (obs / "observer.jsonl").write_text('{"t": 3.1, "event": "MODE", "custom_mode": 6, "armed": true}\n'
                                        '{"t": 22.0, "event": "MODE", "custom_mode": 6, "armed": false}\n')
    rec = sitl_recover.recover(run_dir, observers={"drone_02": obs})
    assert rec["global"] == "INTERRUPTED_SUPERVISOR_LOST"
    assert rec["vehicles"]["drone_01"]["status"] == "COMPLETED"                 # recorded by the coordinator
    d2 = rec["vehicles"]["drone_02"]
    assert d2["status"] == "INTERRUPTED" and d2["status_at_interruption"] == "EXECUTING"
    assert d2["last_observed"]["mode"] == 4 and d2["last_observed"]["unreadable_lines"] == 1
    assert d2["after_interruption"]["final"]["armed"] is False                  # landed by itself: still INTERRUPTED
    assert rec["vehicles"]["rover_01"]["status"] == "NOT_STARTED"
    assert rec["vehicles"]["rover_01"]["read_only_preadmission_started"] is False
    assert not (run_dir / "run.json").exists() and (run_dir / "run.recovered.json").exists()


def test_recovery_refuses_a_run_that_ended_normally(mission, tmp_path):
    from mission_control.execution import sitl_recover
    ex = mv.new_execution_id()
    r = mv.run_mission(mission, mv.DeterministicSimAdapter(), approvals(mission, ex), execution_id=ex,
                       out_root=tmp_path, rover_profile="SITL_NATIVE")
    with pytest.raises(SystemExit, match="ended normally"):
        sitl_recover.recover(Path(r["run_dir"]))
