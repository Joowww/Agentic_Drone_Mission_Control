"""Plans produced with real model inference meet the SAME executor contracts as heuristic plans.

Uses the recorded LLM packages of this candidate (evaluation/llm_integration_20261128). Offline only: copies in
tmp_path, deterministic adapter or accredited stand-ins that never open a link. Nothing is approved operationally.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import time

import pytest

from mission_control.execution import coordinator as mv
from mission_control.execution import dispatch as pd
from mission_control.authorization import admission
from mission_control.authorization import approval
from mission_control.paths import source_path

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "evaluation/llm_integration_20261128"
NOMINAL = RUN / "package-llm-nominal/mission"
REORDER = RUN / "package-llm-reorder/mission"
FLIGHT_APPROVALS = ROOT / "evaluation/first_agent_sitl_flight_20261128/approvals"
FLIGHT_EVENTS = ROOT / "evaluation/first_agent_sitl_flight_20261128/telemetry/EXE-240672bc97e8"


def load(p):
    return json.loads(Path(p).read_bytes())


@pytest.fixture
def missions(tmp_path):
    a, b = tmp_path / "nominal", tmp_path / "reorder"
    shutil.copytree(NOMINAL, a)
    shutil.copytree(REORDER, b)
    return a, b


def fixtures(mission, ex, source="TEST_FIXTURE"):
    now = datetime.now(timezone.utc)
    man = load(mission / "manifest.json")
    return {v["vehicle_id"]: approval.record(man, v["vehicle_id"], operator_id="op" if source == "OPERATOR_CLI" else "offline-test-fixture",
                                             session_id=ex, session_expires_at=now + timedelta(hours=1), at=now, valid_for_s=600,
                                             statement="TEST", source=source) for v in man["vehicles"]}


class Accredited(mv.DeterministicSimAdapter):
    data_kind = "REAL_SITL"

    def __init__(self):
        super().__init__()
        self.opened = []

    def accreditation(self):
        return {"backend": "ARDUPILOT_SITL", "network_interfaces": ["lo"]}

    def open(self, vid, binding, execution_id):
        self.opened.append(vid)
        return super().open(vid, binding, execution_id)














def test_admission_still_requires_current_live_observations():
    now = time.monotonic()
    for vid, b in mv.BASELINE_FLEET.items():
        assert admission.check(None, vehicle_id=vid, binding=b, execution_id="EXE-aaaaaaaaaaaa",
                               now_monotonic=now) == ["NO_ADMISSION_OBSERVATION"]
        recorded = next(json.loads(l) for l in (FLIGHT_EVENTS / f"{vid}.events.jsonl").read_text().splitlines()
                        if json.loads(l)["event"] == "ADMITTED")
        obs = admission.from_recorded_event(recorded, vehicle_id=vid, execution_id="EXE-aaaaaaaaaaaa")
        assert any(p.startswith("NOT_A_LIVE_OBSERVATION") for p in admission.check(
            obs, vehicle_id=vid, binding=b, execution_id="EXE-aaaaaaaaaaaa", now_monotonic=now))


def test_the_recorded_flight_is_never_labelled_as_llm_planned():
    from mission_control.observation import mission_story as ms
    s = ms.story("real-sitl-EXE-240672bc97e8")
    assert s["planning_kind"] == "HEURISTIC" and "ningún LLM" in s["banner"]
    msgs = [json.loads(l) for l in (ROOT / "evaluation/first_agent_sitl_review_20261128/proposal/real-sitl-mission/agents/messages.jsonl").read_text().splitlines()]
    assert not any(m["type"] == "MODEL_PROPOSAL" for m in msgs)
    assert {m.get("decision_kind") for m in msgs} == {"DETERMINISTIC_RULES"}
