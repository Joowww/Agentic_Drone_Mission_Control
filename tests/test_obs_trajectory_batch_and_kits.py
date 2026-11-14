"""Consolidated UAVbook metrics, PlotJuggler test kit and OpenMCT contract over the sealed dataset (skipped without it)."""
import csv
import json
from pathlib import Path

import pytest

from observability.obs import openmct_contract, pj_lab, telemetry, trajectory_batch, trajectory_report

DATASET = Path("/home/joelm/TFG/Agentic_Drone_Mission_Control_Datasets/pilot_v0_2_1")
FROZEN_H2 = Path("/home/joelm/TFG/TFG_Integration_20261114/evidence/trajectory_h2/report.json")
H2 = ("seq-6628bc51-e232-45f5-901e-f5fdeb05c6f4", "2f7db1f6-ef92-4302-b1ae-ec5566e24757")
pytestmark = pytest.mark.skipif(not DATASET.is_dir(), reason="sealed telemetry dataset (external repo) not available")


@pytest.mark.skipif(not FROZEN_H2.is_file(), reason="frozen v1 H2 report not available")
def test_historical_h2_metrics_are_reproduced_not_altered():
    frozen = json.loads(FROZEN_H2.read_text())
    assert json.loads(json.dumps(trajectory_report.build(DATASET, *H2))) == frozen


def test_batch_covers_every_run_and_fills_nothing():
    r = trajectory_batch.build(DATASET)
    assert [(x["execution_id"], x["run_id"][:8]) for x in r["runs"]] == [(H2[0], "2f7db1f6"), (H2[0], "febf7c4f")]
    assert len(r["executions_without_trajectory"]) == 4
    assert all(e["contains"]["samples"] == 0 and e["status"] == "NO_TRAJECTORY" for e in r["executions_without_trajectory"])
    assert r["pooled"]["nav_reads"] == sum(x["nav_reads"] for x in r["runs"])
    first = r["runs"][0]
    assert abs(first["cross_track_rmse_m"] - 0.4251) < 1e-4 and first["arrival_reproduction_max_diff_m"] < 0.001
    assert all(x["takeoff_step_identifiable"] is False for x in r["runs"])


def test_openmct_contract_only_recorded_points():
    norm = telemetry.normalize(telemetry.load_run(DATASET, *H2))
    d = openmct_contract.dictionary(norm)
    assert {m["key"] for m in d["measurements"]} == set(openmct_contract.SERIES)
    assert all(any(v.get("hints", {}).get("domain") for v in m["values"]) for m in d["measurements"])
    h = openmct_contract.history(norm)
    assert len(h["pos.up"]) == len(norm["positions"]) == 20
    assert [p["timestamp"] for p in h["pos.up"]] == sorted(p["timestamp"] for p in h["pos.up"])


def test_pj_kit_expected_values_come_from_the_csv_and_nothing_claims_pj_opened(tmp_path):
    kit = pj_lab.build(DATASET, tmp_path)
    assert kit["plotjuggler_opened"] is False and len(kit["runs"]) == 2
    assert all(r["validator"]["content_and_schema"] == "PASS" and r["validator"]["failed"] == 0 for r in kit["runs"])
    run = tmp_path / kit["runs"][0]["dir"]
    expected = json.loads((run / "EXPECTED.json").read_text())
    with (run / "positions.csv").open() as f:
        rows = list(csv.DictReader(f))
    assert expected["positions.csv"]["rows"] == len(rows) == 20
    assert expected["positions.csv"]["columns"]["up_m"]["max"] == max(float(r["up_m"]) for r in rows)
    assert "NOT_VERIFIED" in kit["runs"][0]["validator"]["plotjuggler_load"]
    assert "Nadie ha abierto" in (tmp_path / "CHECKLIST.md").read_text()
