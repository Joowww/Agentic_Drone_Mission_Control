"""The PlotJuggler export validator passes the real H2 export and catches every kind of corruption."""
import shutil

from pathlib import Path

import pytest

from observability.obs import pj_validate, plotjuggler, telemetry

DATASET = ("/home/joelm/TFG/Agentic_Drone_Mission_Control_Datasets/pilot_v0_2_1",
           "seq-6628bc51-e232-45f5-901e-f5fdeb05c6f4", "2f7db1f6-ef92-4302-b1ae-ec5566e24757")
pytestmark = pytest.mark.skipif(
    not Path(DATASET[0]).is_dir(), reason="sealed telemetry dataset (external repo) not available")


@pytest.fixture
def export(tmp_path):
    norm = telemetry.normalize(telemetry.load_run(*DATASET))
    telemetry.export(norm, tmp_path, provenance={"data_domain": "SITL_RECORDED"})
    (tmp_path / "mission.pj4.xml").write_text(plotjuggler.layout())
    return tmp_path


def test_real_h2_export_passes_content_schema_and_source_checks(export):
    r = pj_validate.validate(export, DATASET)
    assert r["failed"] == 0 and r["content_and_schema"] == "PASS" and r["passed"] >= 50
    assert r["plotjuggler_load"].startswith("NOT_VERIFIED")


@pytest.mark.parametrize("corruption, check", [
    (lambda d: (d / "positions.csv").write_text((d / "positions.csv").read_text().replace("584.190002", "")),
     "positions.csv:sha256"),
    (lambda d: (d / "status.csv").write_text((d / "status.csv").read_text() + "1.0,0.1,2,1,4,0,1\n"), "status.csv:armed_in_range"),
    (lambda d: (d / "tracking.csv").write_text((d / "tracking.csv").read_text().replace("t_s,", "time,", 1)),
     "tracking.csv:header"),
    (lambda d: (d / "events.csv").write_text((d / "events.csv").read_text() + "abc,1,1,1\n"), "events.csv:numeric_no_empty"),
    (lambda d: (d / "mission.pj4.xml").write_text(plotjuggler.layout().replace("positions/up_m", "positions/altitude")),
     "layout:curves_reference_exported_columns"),
])
def test_corruptions_are_detected(export, corruption, check):
    corruption(export)
    r = pj_validate.validate(export, DATASET)
    assert r["content_and_schema"] == "FAIL"
    assert any(c["check"] == check and c["result"] == "FAIL" for c in r["checks"]), [c for c in r["checks"]
                                                                                   if c["result"] == "FAIL"]


def test_source_mismatch_is_detected(export, tmp_path):
    other = ("/home/joelm/TFG/Agentic_Drone_Mission_Control_Datasets/pilot_v0_2_1",
             "seq-6628bc51-e232-45f5-901e-f5fdeb05c6f4", "febf7c4f-27c8-4486-bd3b-63ce0a5f261a")   # drone_02 of H2
    r = pj_validate.validate(export, other)
    assert any(c["check"].startswith("source:") and c["result"] == "FAIL" for c in r["checks"])
