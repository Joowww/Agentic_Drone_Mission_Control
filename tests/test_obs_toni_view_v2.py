"""Interactive mission view v2: self-contained, every scenario embedded with its trace, real/synthetic labelled.
The JavaScript is checked structurally only (no browser or JS engine here). Skipped without the sealed dataset."""
import json
import re
from pathlib import Path

import pytest

from observability.obs import (mission_demo, outcome_report, perception_chain, sequence_demo, toni_view, toni_view_v2,
                               trajectory_batch)

DATASET = Path("/home/joelm/TFG/Agentic_Drone_Mission_Control_Datasets/pilot_v0_2_1")
pytestmark = pytest.mark.skipif(not DATASET.is_dir(), reason="sealed telemetry dataset (external repo) not available")


def test_view_v2_embeds_all_scenarios_and_needs_nothing_external(tmp_path):
    d, c, s, r, b, v = (tmp_path / n for n in ("d", "c", "s", "r", "b", "v"))
    assert mission_demo.main(["--out", str(d)]) == 0 and perception_chain.main(["--out", str(c)]) == 0
    assert sequence_demo.main(["--out", str(s)]) == 0
    assert outcome_report.main(["--run", str(d), "--run", str(c), "--run", str(s), "--out", str(r)]) == 0
    assert trajectory_batch.main(["--dataset", str(DATASET), "--out", str(b)]) == 0
    args = ["--dataset", str(DATASET), "--demo-run", str(d), "--chain-run", str(c), "--sequence-run", str(s),
            "--outcome", str(r / "outcome_report.json"), "--batch", str(b / "trajectory_batch.json"), "--out", str(v)]
    assert toni_view_v2.main(args) == 0
    html = (v / "mission_explorer.html").read_text()
    data = json.loads(re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S).group(1))
    assert len(data["scenarios"]) == 38 and set(data["classes"]) == {x["case"] for x in data["scenarios"]}
    assert all(x["events"] for x in data["scenarios"])
    assert not re.findall(r'(?:src|href)="(?:https?:)?//', html) and "fetch(" not in html and "XMLHttpRequest" not in html
    js = re.findall(r"<script>(.*?)</script>", html, re.S)[-1]
    assert all(js.count(a) == js.count(b) for a, b in ("()", "{}", "[]"))
    assert "innerHTML" not in js                          # trace text is inserted as text, never as markup
    for tab in ("arq", "flujo", "esc", "h2", "met", "eva"):
        assert f'data-tab="{tab}"' in html and f'class="tab" id="{tab}"' in html
    assert "SITL_RECORDED" in html and html.count("read t=") == 20
    with pytest.raises(SystemExit, match="new or empty"):
        toni_view_v2.main(args)


def test_v1_view_is_kept_and_reused_not_replaced():
    assert callable(toni_view.build) and toni_view_v2.toni_view is toni_view
