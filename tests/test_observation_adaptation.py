"""Observation contract -> bridge -> real adaptation engine -> timeline. Reads the sealed cycles; anything that runs
again (new sessions, recovery, restarts) works on copies in tmp_path. No MAVLink, SITL or model call."""
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from mission_control.execution import coordinator as mv
from mission_control.supervisor import adaptation_bridge as ab
from mission_control.observation import mission_observation as mo
from mission_control.observation import mission_story as ms
from mission_control.supervisor.adaptation import ExecutionEvent, MissionAdaptation
from mission_control.interfaces.cli.preparation_demo import SCENARIO

ROOT = Path(__file__).resolve().parents[1]
EV = ROOT / "evaluation/observation_adaptation_20261128"


def load(p):
    return json.loads(Path(p).read_bytes())


def cycle(case):
    return EV / case / "cycle"


def records(case):
    return [json.loads(l) for l in (cycle(case) / "input-observations.jsonl").read_text().splitlines()]


def timeline(case):
    return [json.loads(l) for l in (cycle(case) / "timeline.jsonl").read_text().splitlines()]


def test_evidence_is_sealed():
    assert ms.seal_status(EV)["verified"]


@pytest.mark.parametrize("case,action", [("nominal", "CONTINUE_MONITORING"), ("A-drone-unavailable", "NEW_VERSION_PENDING_REVIEW"),
                                         ("B-no-viable-option", "REJECT_INFEASIBLE")])
def test_observation_records_reach_the_engine_and_its_answer_is_recorded(case, action):
    event, meta = ab.to_execution_event(records(case), event_id=case.replace("-", "_"), sequence=1)
    assert event == load(cycle(case) / "engine-event.json")
    ExecutionEvent.model_validate(event)                                  # the engine's own strict schema
    assert meta["input_event_ids"] == [r["event_id"] for r in records(case)]
    result = load(cycle(case) / "engine-result.json")
    assert result["action"] == action and result["commands_sent"] == 0 and result["execution_authorized"] is False


def test_provenance_is_kept_per_field_and_never_upgraded():
    meta = load(cycle("A-drone-unavailable") / "bridge.json")
    assert meta["engine_source_kind"] == meta["engine_origin_kind"] == "SYNTHETIC"
    assert meta["field_provenance"]["drone_01.completion_result"]["provenance"] == "REPLAY_RECORDED_SIMULATED"
    assert meta["field_provenance"]["drone_02.available"]["provenance"] == "SYNTHETIC"


def _relabel(r, **change):
    r = {k: v for k, v in r.items() if k != "event_id"} | change
    r["event_id"] = mo._digest(r)
    return r


def test_historical_or_replayed_observations_are_never_admitted_as_live():
    recs = records("A-drone-unavailable")
    replay = [r for r in recs if r["provenance"] == "REPLAY_RECORDED_SIMULATED"]
    event, meta = ab.to_execution_event(replay, event_id="replay_only", sequence=1)
    assert (event["source_kind"], event["origin_kind"]) == ("REPLAY", "SIMULATED_ADAPTER") and meta["replay_at"]
    forged = dict(replay[0], provenance="LIVE_MAVLINK", data_domain="SITL_LIVE")        # relabel without re-hashing
    with pytest.raises(ValueError, match="INVALID_OBSERVATION"):
        ab.to_execution_event([forged], event_id="x", sequence=1)
    live = _relabel(replay[0], provenance="LIVE_MAVLINK", data_domain="SITL_LIVE")
    with pytest.raises(ValueError, match="LIVE_MIXED_WITH_NON_LIVE"):
        ab.to_execution_event([live] + recs[1:], event_id="x", sequence=1)


@pytest.mark.parametrize("mutate,error", [
    (lambda rs: [_relabel(rs[0], clock=mo.monotonic_clock(12.0))] + rs[1:], "NO_UTC_FROM_MONOTONIC"),
    (lambda rs: [_relabel(rs[0], provenance="OFFLINE_REAL_CODE", data_domain="OFFLINE_REAL_CODE")] + rs[1:], "PLANNING_OUTPUT"),
    (lambda rs: rs[:1] + [_relabel(rs[1], mission_id="SUP-other")] + rs[2:], "MIXED_OR_MISSING_IDENTITIES"),
    (lambda rs: rs[:1] + [_relabel(rs[1], task_id="AIR_drone_02")] + rs[2:], "VEHICLE_TASK_MISMATCH"),
    (lambda rs: rs + [_relabel(rs[2], sequence=99, payload=dict(rs[2]["payload"], available=True))], "CONFLICTING_FIELD"),
    (lambda rs: [dict(rs[0], payload=dict(rs[0]["payload"], task_state="RUNNING"))] + rs[1:], "INVALID_OBSERVATION"),
])
def test_invalid_or_mixed_input_never_reaches_the_engine(mutate, error, tmp_path):
    bad = mutate(records("A-drone-unavailable"))
    with pytest.raises(ValueError, match=error):
        ab.run_cycle(tmp_path / "c", cycle("A-drone-unavailable") / "session/versions/v0001/mission", SCENARIO, bad, event_id="bad")
    assert not (tmp_path / "c" / "session").exists()                     # no session, no candidate, no version


def test_live_input_reaches_the_engine_only_to_require_intervention(tmp_path):
    live = [_relabel(r, provenance="LIVE_MAVLINK", data_domain="SITL_LIVE", clock=mo.utc_clock(r["clock"]["utc"], "HOST_CLOCK_AT_READ"))
            for r in records("A-drone-unavailable")]
    from datetime import datetime, timedelta
    latest = max(datetime.fromisoformat(r["clock"]["utc"]) for r in live) + timedelta(seconds=1)   # recorded run: pin "now"
    result = ab.run_cycle(tmp_path / "c", cycle("A-drone-unavailable") / "session/versions/v0001/mission", SCENARIO, live,
                          event_id="live_label", now=latest)
    assert result["action"] == "INTERVENTION_REQUIRED" and result["commands_sent"] == 0
    assert load(tmp_path / "c/session/state.json")["version"] == 1


def test_scenario_a_keeps_completed_work_reassigns_only_pending_and_keeps_rover_dependency():
    s = load(cycle("A-drone-unavailable") / "session/state.json")
    v1 = load(cycle("A-drone-unavailable") / "session/versions/v0001/mission/manifest.json")
    v2_dir = cycle("A-drone-unavailable") / "session" / s["mission"]
    v2, p2 = load(v2_dir / "manifest.json"), load(v2_dir / "proposal.json")["plan"]
    assert s["version"] == 2 and {v["vehicle_id"] for v in v2["vehicles"]} == {"drone_01", "rover_01"}
    air = {t["vehicle_id"]: t["poi_sequence"] for t in p2["aerial_tasks"]}
    assert air == {"drone_01": ["POI_A3", "POI_A4"]}                      # A1/A2 were done: not repeated
    assert p2["ground_task"]["point_sequence"] == ["GP_N1", "GP_N2", "GP_N3"]
    assert any(d["task_id"] == "GROUND_rover_01" and d["condition"] == "COMPLETED" for d in v2["dependencies"])
    lineage = load(cycle("A-drone-unavailable") / "session/versions/v0002/lineage.json")
    assert list(lineage["completed_tasks"]) == ["AIR_drone_01"] and lineage["previous_manifest_sha256"] == v1["manifest_sha256"]
    t = timeline("A-drone-unavailable")
    rover = next(e for e in t if e["kind"] == "DELIVERY" and e["recipient"] == "RoverAgent_rover_01")
    assert rover["payload"]["recommendation"] == "WAITING_FOR_EXECUTION_DEPENDENCIES"   # dependency not released
    out = t[-1]
    assert out["authorization_required"] is True and out["payload"]["completed_tasks_preserved"] == ["AIR_drone_01"]
    assert all(p[0].startswith("MANIFEST_SUPERSEDED") for v in out["payload"]["previous_approvals"].values() for p in v.values())


def test_scenario_b_rejects_without_version_or_commands():
    t = timeline("B-no-viable-option")
    proposals = [e for e in t if e["kind"] == "REVISION_PROPOSAL" and e["payload"].get("proposed_by") == "DroneAgent_drone_01"]
    assert any(p["payload"]["status"] == "INFEASIBLE" and any("battery reserve" in r for r in p["payload"]["reasons"]) for p in proposals)
    final = next(e for e in t if e["kind"] == "REVISION_DECISION" and e["payload"]["status"] == "REJECT_INFEASIBLE")
    assert final["payload"]["accepted"] is False
    assert load(cycle("B-no-viable-option") / "session/state.json")["version"] == 1
    assert [e["plan_version"] for e in t if e["kind"] == "PLAN_VERSION"] == [1]
    assert t[-1]["payload"]["global"] == "REJECT_INFEASIBLE" and t[-1]["payload"]["commands_sent"] == 0


def test_revocation_survives_a_restart_in_a_new_process():
    session = cycle("A-drone-unavailable") / "session"
    code = ("import json,sys;from pathlib import Path;sys.path.insert(0,%r);from mission_control.execution import coordinator as mv;"
            "m=json.loads(Path(%r).read_bytes());r=mv.superseded(Path(%r),m);print(json.dumps(r))"
            % (str(ROOT), str(session / "versions/v0001/mission/manifest.json"), str(session / "offline-runs")))
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, check=True)
    record = json.loads(out.stdout)
    assert record["superseded_by_manifest_sha256"] == load(session / "state.json")["manifest_sha256"]


def test_recovery_on_a_copy_keeps_state_causality_and_reruns_nothing(tmp_path):
    shutil.copytree(cycle("A-drone-unavailable") / "session", tmp_path / "s", ignore=shutil.ignore_patterns(".writer.lock"))
    before = load(tmp_path / "s/state.json")
    c = MissionAdaptation(tmp_path / "s")
    try:
        rec = c.recover()
        journal = c.export()
    finally:
        c.close()
    assert rec["commands_sent"] == 0 and rec["execution_authorized"] is False and rec["results"] == []   # nothing unfinished
    assert load(tmp_path / "s/state.json") == before
    assert len(journal) == len(load(cycle("A-drone-unavailable") / "session/decisions.json"))
    t = timeline("A-drone-unavailable")
    seqs = {e["event_id"]: e["sequence"] for e in t}
    assert all(seqs[e["caused_by"]] < e["sequence"] for e in t if e["caused_by"] in seqs)


def test_the_timeline_shows_exactly_what_the_engine_journaled():
    for case in ("nominal", "A-drone-unavailable", "B-no-viable-option"):
        journal = load(cycle(case) / "session/decisions.json")
        rows = [e for e in timeline(case) if e["clock"]["source"] == "SUPERVISION_RECORD"
                and e["kind"] not in ("PLAN_VERSION", "OUTCOME")]
        assert len(rows) == len(journal)
        assert [r["clock"]["utc"] for r in rows] == [n["at"] for n in journal]
        story = ms.story("obs-adapt-" + case)
        assert story["invalid_events"] == {} and story["timeline_sha256_ok"] and story["adaptation"]["result"] == journal[-1]["decision"]


def test_viewer_comparison_and_previous_views():
    c = ms.story("adapt-compare")
    assert [x["result"] for x in c["cases"]] == ["CONTINUE_MONITORING", "NEW_VERSION_PENDING_REVIEW", "REJECT_INFEASIBLE"]
    ids = {r["id"] for r in ms.stories()}
    assert {"real-sitl-EXE-240672bc97e8", "llm-run-nominal", "llm-run-reorder", "llm-benchmark", "llm-strategy-benchmark",
            "obs-replay-execution-fault", "obs-replay-real-sitl", "obs-synthetic-availability"} <= ids
