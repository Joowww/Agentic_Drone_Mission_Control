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


def test_llm_packages_come_from_real_inference_and_are_unauthorized():
    for pkg in (RUN / "package-llm-nominal", RUN / "package-llm-reorder"):
        prep = load(pkg / "preparation.json")
        assert prep["status"] == "REVALIDATED_PENDING_TEST_APPROVAL" and prep["execution_authorized"] is False
    for case in (RUN / "fresh-run-2-nominal", RUN / "fresh-run-2/reorder"):
        calls = [json.loads(l) for l in (case / "mission/inference/calls.jsonl").read_text().splitlines()]
        assert calls and all(c["data_kind"] == "MODEL_OUTPUT" and c["provider"] == "ollama" for c in calls)
        assert all(c["execution_authorized"] is False and c["commands_sent"] == 0 for c in calls)


def test_llm_plans_pass_the_executor_dispatcher_with_registered_identities(missions):
    for m in missions:
        man = load(m / "manifest.json")
        assert pd.dispatch_mission(m, rover_profile="SITL_NATIVE")["global"] == "ALL_VALIDATED_NOT_EXECUTED"
        assert {v["vehicle_id"]: v["vehicle_class"] for v in man["vehicles"]} == \
            {k: b["vehicle_class"] for k, b in mv.BASELINE_FLEET.items()}
        assert all(d["condition"] == "COMPLETED" and d["task_id"] == "GROUND_rover_01" for d in man["dependencies"])


def test_planning_code_has_no_path_to_mavlink():
    forbidden = {"pymavlink", "mavutil", "sitl_mavlink_adapter", "sitl_run"}
    for name in ("planning_inference.py", "agents.py", "graph.py", "generative_demo.py", "agent_exchange.py"):
        tree = ast.parse(source_path("multiagent/supervisor/" + name).read_text())
        imported = {(n.module or "") for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
                   {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        assert not {i for i in imported if any(f in i for f in forbidden)}, (name, imported)
        calls = {n.func.attr for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
        assert not calls & {"run_mission", "command_long_send", "arm", "send"}, name


def test_the_heuristic_flight_approvals_never_authorize_the_llm_mission_even_with_identical_plan_bytes(missions):
    m = missions[0]
    man = load(m / "manifest.json")
    for vid in ("drone_01", "drone_02", "rover_01"):
        rec = load(FLIGHT_APPROVALS / f"{vid}.approval.json")
        v = next(x for x in man["vehicles"] if x["vehicle_id"] == vid)
        assert rec["plan_sha256"] == v["plan"]["sha256"]                      # same bytes as the flown plan ...
        problems = mv.check_approval(rec, mission_id=man["mission_id"], vehicle_id=vid, plan_sha256=v["plan"]["sha256"],
                                     execution_id=rec["session"]["session_id"], manifest=man, backend="REAL_SITL")
        assert "MISSION_ID_MISMATCH" in problems and "MANIFEST_SHA256_MISMATCH" in problems   # ... still refused


def test_offline_fixture_reaches_only_the_deterministic_adapter(missions, tmp_path):
    m = missions[0]
    ex = mv.new_execution_id()
    sim = mv.run_mission(m, mv.DeterministicSimAdapter(), fixtures(m, ex), execution_id=ex, out_root=tmp_path / "r1",
                         parallel_drones=True, rover_profile="SITL_NATIVE")
    assert sim["global"] == "COMPLETED_SIMULATED_ADAPTERS" and sim["data_kind"] == "SIMULATED_ADAPTER"
    ex2 = mv.new_execution_id()
    adapter = Accredited()
    real = mv.run_mission(m, adapter, fixtures(m, ex2), execution_id=ex2, out_root=tmp_path / "r2", rover_profile="SITL_NATIVE")
    assert adapter.opened == [] and real["commands_delivered"] == 0
    assert all(any(p.startswith("FIXTURE_APPROVAL_NOT_ACCEPTED_IN_OPERATIONAL_MODE") for p in d["problems"])
               for d in real["decisions"] if d["decision"] == "APPROVAL_REFUSED")


def test_a_replanned_llm_mission_supersedes_the_previous_one(missions, tmp_path):
    old, new = missions
    runs = tmp_path / "runs"
    mv.supersede(runs, load(old / "manifest.json"), new_manifest=load(new / "manifest.json"), reason="LLM_REPLANNING")
    ex = mv.new_execution_id()
    r = mv.run_mission(old, mv.DeterministicSimAdapter(), fixtures(old, ex), execution_id=ex, out_root=runs,
                       rover_profile="SITL_NATIVE")
    assert not r["global"].startswith("COMPLETED")
    assert all(d["problems"][0].startswith("MANIFEST_SUPERSEDED") for d in r["decisions"] if d["decision"] == "APPROVAL_REFUSED")
    ex2 = mv.new_execution_id()
    assert mv.run_mission(new, mv.DeterministicSimAdapter(), fixtures(new, ex2), execution_id=ex2, out_root=runs,
                          rover_profile="SITL_NATIVE")["global"] == "COMPLETED_SIMULATED_ADAPTERS"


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
