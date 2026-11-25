"""Trajectory report on the REAL recorded H2 SITL run (UAVbook method). Skipped if the sealed dataset is not present."""
import json
from pathlib import Path

import pytest

from observability.obs import trajectory_report

DATASET = Path("/home/joelm/TFG/Agentic_Drone_Mission_Control_Datasets/pilot_v0_2_1")
pytestmark = pytest.mark.skipif(not DATASET.is_dir(), reason="sealed telemetry dataset (external repo) not available")
ARGS = ["--dataset", str(DATASET), "--execution", "seq-6628bc51-e232-45f5-901e-f5fdeb05c6f4",
        "--run", "2f7db1f6-ef92-4302-b1ae-ec5566e24757"]


def test_report_reproduces_the_executor_and_declares_its_limits(tmp_path):
    assert trajectory_report.main([*ARGS, "--out", str(tmp_path / "r")]) == 0
    r = json.loads((tmp_path / "r" / "report.json").read_text())
    assert r["data_domain"] == "SITL_RECORDED" and "ROS stamps not mixed" in r["time_axis"]
    assert all(w["difference_m"] < 0.001 for w in r["waypoint_tracking"]) and len(r["waypoint_tracking"]) == 3
    assert r["altitude"]["commanded_m"] == [5.0] and abs(r["altitude"]["cruise_mean_m"] - 5.0) < 0.1
    assert r["altitude"]["takeoff_step"]["identifiable"] is False
    assert r["final_error"]["landed"] == {"armed": False, "flying": False}
    assert any("not a physical flight" in x for x in r["limits"])


def test_report_is_deterministic_and_never_overwrites(tmp_path):
    trajectory_report.main([*ARGS, "--out", str(tmp_path / "a")])
    trajectory_report.main([*ARGS, "--out", str(tmp_path / "b")])
    assert (tmp_path / "a" / "report.json").read_bytes() == (tmp_path / "b" / "report.json").read_bytes()
    with pytest.raises(SystemExit, match="new or empty"):
        trajectory_report.main([*ARGS, "--out", str(tmp_path / "a")])
