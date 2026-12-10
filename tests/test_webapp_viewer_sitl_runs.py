"""Viewer over REAL_SITL multi-vehicle runs: evidence class, executed tracks, per-vehicle metrics, annotations."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from mission_control.execution import coordinator as mv
from mission_control.supervisor.graph import Supervisor
from mission_control.interfaces.web import data


@pytest.fixture(autouse=True)
def _signed_operator_trust(monkeypatch):
    """OPERATIONAL approvals are signed envelopes: install the TEST trust store of tests/sitl_operator_approvals."""
    from tests.sitl_operator_approvals import use_test_trust
    use_test_trust(monkeypatch)

ROOT = Path(__file__).resolve().parents[1]
TEXT = ("Planifica una inspección de la zona con dos drones y un rover. Divide la zona en dos sectores aéreos y el "
        "rover visita tres puntos terrestres a 0,5 m/s como máximo, con tramos de 6 m como máximo, sin volver al origen.")


class RecordedSitl(mv.DeterministicSimAdapter):
    """Stands in for the MAVLink adapter: same result shape, REAL_SITL label, trace with boot/unarmed samples."""
    data_kind = "REAL_SITL"

    def accreditation(self):
        return {"backend": "ARDUPILOT_SITL", "network_interfaces": ["lo"]}

    def execute(self, vehicle_id, binding, plan_bytes, router):
        out = super().execute(vehicle_id, binding, plan_bytes, router)
        trace = [{"t": 0.0, "lat": 0.0, "lon": 0.0, "alt": 0.0, "speed": 0.0, "armed": False, "x": -1e7, "y": 3e6},
                 {"t": 1.0, "lat": -35.3633, "lon": 149.1652, "alt": 0.0, "speed": 0.0, "armed": False, "x": 0.0, "y": -9.0},
                 {"t": 2.0, "lat": -35.3633, "lon": 149.1652, "alt": 0.0, "speed": 0.0, "armed": True, "x": 0.0, "y": -3.0},
                 {"t": 3.0, "lat": -35.3632, "lon": 149.1652, "alt": 0.0, "speed": 0.4, "armed": True, "x": 0.0, "y": 2.0}]
        out.update(trace=trace, final_mode=4, final_armed=False, path_m=5.0, max_speed_mps=0.4,
                   steps=[{"step": 1, "kind": "WAYPOINT", "closest_m": 0.55, "reached": True}])
        return out


def test_real_sitl_runs_show_evidence_tracks_metrics_and_annotations(tmp_path, monkeypatch):
    scenario = ROOT / "multiagent/fixtures/supervisor/sitl_joint_native.scenario.json"
    mission = Path(Supervisor(scenario, out_root=tmp_path).plan(TEXT)["mission_dir"])
    man = json.loads((mission / "manifest.json").read_bytes())
    sitl = tmp_path / "multivehicle_sitl_runs"
    ex = mv.new_execution_id()
    from tests.sitl_operator_approvals import operator_records
    ap = operator_records(mission, ex)
    run = mv.run_mission(mission, RecordedSitl(), ap, execution_id=ex, out_root=sitl / "runs",
                         parallel_drones=True, rover_profile="SITL_NATIVE")
    (sitl / "telemetry" / ex).mkdir(parents=True)
    (sitl / "telemetry" / ex / "drone_01.tlog").write_bytes(b"\xfd\x00")
    (sitl / "ANNOTATIONS.json").write_text(json.dumps({"runs": {ex: {"validity": "VALID", "note": "checked"}}}))
    monkeypatch.setattr(data, "OUT", tmp_path)
    monkeypatch.setattr(data, "RUNS", tmp_path / "multi_vehicle_runs")          # absent
    monkeypatch.setattr(data, "EXTRA_RUNS", [sitl / "runs"])

    rows = [r for r in data.list_missions() if r["kind"] == "MULTI_VEHICLE_RUN"]
    # no observation report from this stand-in: the copters are INCOMPLETE and the rover is never released
    assert [(r["state"], r["evidence"], r["annotation"]["validity"]) for r in rows] == [("INCOMPLETE", "REAL_SITL", "VALID")]
    planned = [r for r in data.list_missions() if r["kind"] == "SUPERVISOR_MISSION"]
    assert {r["evidence"] for r in planned} == {"OFFLINE_VALIDATION"}           # planned, never executed

    d = data.mission_detail(Path(run["run_dir"]).name)
    assert d["evidence"] == "REAL_SITL" and "ArduPilot SITL reales" in d["report"]["summary_es"]
    assert {r["vehicle_id"]: r["points"] for r in d["executed_tracks"]}["drone_01"] == [[0.0, -3.0], [0.0, 2.0]]  # armed only
    rover_route = next(r for r in d["planned_routes"] if r["vehicle_id"] == "rover_01")
    assert len(rover_route["points"]) == 4                                     # plan home + 3 waypoints (SITL_NATIVE)
    drone = next(v for v in d["vehicle_details"] if v["vehicle_id"] == "drone_01")
    assert drone["sysid"] == 1 and drone["waypoint_errors_m"] == [0.55] and drone["final_mode"] == 4
    assert drone["state"] == "INCOMPLETE" and set(drone["telemetry_files"]) == {"drone_01.tlog"} and drone["trace_sha256"]
    assert d["annotation"] == {"validity": "VALID", "note": "checked"}


def test_a_recovered_run_is_listed_as_interrupted_never_completed(tmp_path, monkeypatch):
    import pytest
    from mission_control.execution import sitl_recover
    scenario = ROOT / "multiagent/fixtures/supervisor/sitl_joint_native.scenario.json"
    mission = Path(Supervisor(scenario, out_root=tmp_path).plan(TEXT)["mission_dir"])
    man = json.loads((mission / "manifest.json").read_bytes())

    class Dies(mv.DeterministicSimAdapter):
        def execute(self, vid, binding, plan_bytes, router):
            raise SystemExit("supervisor killed")
    ex = mv.new_execution_id()
    ap = {v["vehicle_id"]: mv.approve(man["mission_id"], v["vehicle_id"], v["plan"]["sha256"], ex, "op")
          for v in man["vehicles"]}
    runs = tmp_path / "sitl" / "runs"
    with pytest.raises(SystemExit):
        mv.run_mission(mission, Dies(), ap, execution_id=ex, out_root=runs, rover_profile="SITL_NATIVE")
    sitl_recover.recover(next(runs.glob("SUP-*")))
    monkeypatch.setattr(data, "OUT", tmp_path)
    monkeypatch.setattr(data, "RUNS", tmp_path / "multi_vehicle_runs")
    monkeypatch.setattr(data, "EXTRA_RUNS", [runs])
    rows = [r for r in data.list_missions() if r["kind"] == "MULTI_VEHICLE_RUN"]
    assert [r["state"] for r in rows] == ["INTERRUPTED_SUPERVISOR_LOST"]
    d = data.mission_detail(rows[0]["id"])
    assert {v["vehicle_id"]: v["state"] for v in d["vehicle_details"]}["drone_01"] == "INTERRUPTED"
