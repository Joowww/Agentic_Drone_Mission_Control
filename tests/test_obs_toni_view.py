"""Static mission view: real H2 SITL reads + offline chain, self-contained, labelled. Skipped without the dataset."""
import re
from pathlib import Path

import pytest

from observability.obs import mission_demo, outcome_report, perception_chain, toni_view

DATASET = Path("/home/joelm/TFG/Agentic_Drone_Mission_Control_Datasets/pilot_v0_2_1")
pytestmark = pytest.mark.skipif(not DATASET.is_dir(), reason="sealed telemetry dataset (external repo) not available")
RUN = ["--dataset", str(DATASET), "--execution", "seq-6628bc51-e232-45f5-901e-f5fdeb05c6f4",
       "--run", "2f7db1f6-ef92-4302-b1ae-ec5566e24757"]


def test_view_is_self_contained_labelled_and_never_overwrites(tmp_path):
    d, c, r, v = (tmp_path / n for n in ("d", "c", "r", "v"))
    assert mission_demo.main(["--out", str(d)]) == 0 and perception_chain.main(["--out", str(c)]) == 0
    assert outcome_report.main(["--run", str(d), "--run", str(c), "--out", str(r)]) == 0
    args = [*RUN, "--chain-run", str(c), "--outcome", str(r / "outcome_report.json"), "--out", str(v)]
    assert toni_view.main(args) == 0
    html = (v / "mission_view.html").read_text()
    assert "<script" not in html and not re.findall(r"(?:src|href)=\"https?://", html)
    assert html.count("<svg") == 3 and "SITL_RECORDED" in html and "OFFLINE + SYNTHETIC" in html
    assert html.count("read t=") == 20  # one marker per recorded position read, nothing interpolated
    assert "rover_result" in html and "TEST_DOUBLE_LLM_CALL" in html
    with pytest.raises(SystemExit, match="new or empty"):
        toni_view.main(args)
