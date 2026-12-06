"""tfg.mission-observation/1: contract, read-only adapter, delivery to the existing supervisor channel, offline
scenarios, plan version history and the WSL2 clock rule. No SITL, MAVLink link or model call."""
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import types

import pytest

from mission_control.observation import mission_observation as mo
from mission_control.observation import adapter as oa
from mission_control.observation import mission_story as ms

ROOT = Path(__file__).resolve().parents[1]
OBS = ROOT / "evaluation/mission_observation_20261128"
FLIGHT = ROOT / "evaluation/first_agent_sitl_flight_20261128"
RUN = next((FLIGHT / "runs").glob("*__EXE-240672bc97e8"))
TEL = FLIGHT / "telemetry/EXE-240672bc97e8"
UTC = "2026-11-28T14:00:00.000000+00:00"


def ev(**over):
    args = dict(provenance="SYNTHETIC", clock=mo.utc_clock(UTC, "DECLARED_SCENARIO"), mission_id="SUP-x", sequence=1,
                payload={"available": False, "reason": "test"}, vehicle_id="drone_02")
    args.update(over)
    return mo.make(over.pop("kind", "VEHICLE_AVAILABILITY"), **{k: v for k, v in args.items() if k != "kind"})


def timeline(name):
    return [json.loads(l) for l in (OBS / name / "timeline.jsonl").read_text().splitlines()]


# ------------------------------------------------------------------------------------------------- contract
def test_a_well_formed_observation_validates_and_carries_no_authority():
    e = ev()
    assert mo.validate(e) == [] and e["commands_sent"] == 0 and e["execution_authorized"] is False
    assert e["data_domain"] == "SYNTHETIC_FIXTURE"


@pytest.mark.parametrize("change,problem", [
    (lambda e: e.update(provenance="LIVE_TELEMETRY"), "PROVENANCE"),
    (lambda e: e.update(kind="DECISION"), "KIND"),
    (lambda e: e["clock"].update(t_s=3.0), "CLOCK_MIXES_DOMAINS"),
    (lambda e: e.update(clock={"domain": "HOST_UTC", "utc": "2026-11-28T14:00:00", "source": "TLOG_RECEIPT"}), "CLOCK_UTC_WITHOUT_ZONE"),
    (lambda e: e.update(execution_authorized=True), "OBSERVATION_CARRIES_AUTHORITY"),
    (lambda e: e.update(commands_sent=1), "OBSERVATION_CARRIES_AUTHORITY"),
    (lambda e: e["payload"].update(completion_confirmed=True), "SYNTHETIC_COMPLETION_CLAIM"),
    (lambda e: e["payload"].update(reason="edited"), "EVENT_ID"),
])
def test_contract_violations_are_reported(change, problem):
    e = json.loads(json.dumps(ev()))
    change(e)
    assert any(p.startswith(problem) for p in mo.validate(e)), mo.validate(e)


def test_live_observations_need_a_wall_clock_and_plan_versions_need_identity():
    with pytest.raises(ValueError, match="LIVE_OBSERVATION_WITHOUT_WALL_CLOCK"):
        ev(provenance="LIVE_MAVLINK", clock=mo.monotonic_clock(12.5))
    with pytest.raises(ValueError, match="PLAN_VERSION_IDENTITY"):
        ev(kind="PLAN_VERSION", payload={})


def test_timeline_files_are_write_once_and_strictly_ordered(tmp_path):
    a, b = ev(sequence=1), ev(sequence=2)
    mo.write_timeline(tmp_path / "t.jsonl", [a, b], scenario={"id": "x"})
    with pytest.raises(FileExistsError):
        mo.write_timeline(tmp_path / "t.jsonl", [a, b], scenario={"id": "x"})
    with pytest.raises(ValueError, match="sequence"):
        mo.write_timeline(tmp_path / "u.jsonl", [b, a], scenario={"id": "x"})


# ------------------------------------------------------------------------------------- recorded REAL_SITL replay
def test_recorded_flight_becomes_replay_observations_on_wall_clock_sources():
    events = oa.recorded_run(RUN, seq=oa.Sequencer(), root=ROOT, telemetry=TEL)
    assert {e["provenance"] for e in events} == {"REPLAY_RECORDED_SITL"}
    assert all(mo.validate(e) == [] for e in events)
    assert {e["clock"]["source"] for e in events} == {"COORDINATOR_DECISION", "TLOG_RECEIPT"}
    assert all(e["clock"]["domain"] == "HOST_UTC" for e in events)
    at = lambda vid, pred: next(datetime.fromisoformat(e["clock"]["utc"]) for e in events if e["vehicle_id"] == vid and pred(e["payload"]))
    for vid in ("drone_01", "drone_02"):
        disarm = at(vid, lambda p: p.get("mode") == "LAND" and p.get("armed") is False)
        result = at(vid, lambda p: p.get("decision") == "RESULT")
        assert disarm < result          # the autopilot disarmed before the coordinator closed the vehicle


def test_clock_rule_naive_monotonic_anchoring_breaks_causality_and_the_rule_avoids_it():
    run = json.loads((RUN / "run.json").read_bytes())
    report = oa.clock_report(TEL, run)
    assert all(v["rate_ratio"] > 1.03 for v in report["vehicles"].values())
    assert report["vehicles"]["rover_01"]["divergence_s"] > 5
    # naive: anchor the adapter clock once at its first MODE event, then add 't'
    rover = [json.loads(l) for l in (TEL / "rover_01.events.jsonl").read_text().splitlines()]
    modes = [e for e in rover if e["event"] == "MODE"]
    first_tlog = oa.tlog_series(TEL / "rover_01.tlog", 3)["transitions"][0]
    anchor = datetime.fromisoformat(first_tlog["utc"]) - timedelta(seconds=modes[0]["t"])
    naive_disarm = anchor + timedelta(seconds=next(m["t"] for m in modes if m["custom_mode"] == 4 and not m["armed"]))
    result = datetime.fromisoformat(next(d["at"] for d in run["decisions"] if d["decision"] == "RESULT" and d.get("vehicle_id") == "rover_01"))
    assert naive_disarm > result        # naive placement puts the disarm AFTER the coordinator's result: wrong
    real = [e for e in timeline("replay-real-sitl") if e["vehicle_id"] == "rover_01" and e["payload"].get("mode") == "HOLD"
            and e["payload"].get("armed") is False][0]
    assert datetime.fromisoformat(real["clock"]["utc"]) < result   # the contract rule keeps causality


# ------------------------------------------------------------------------------------------------- live adapter
class Frozen(types.SimpleNamespace):
    def __setattr__(self, k, v):
        if getattr(self, "_frozen", False):
            raise AttributeError("the adapter must not write to the live vehicle")
        super().__setattr__(k, v)


def live(last_hb, sysid=1):
    v = Frozen(hb=types.SimpleNamespace(custom_mode=4, base_mode=128, get_srcSystem=lambda: sysid), last_hb=last_hb)
    v._frozen = True
    return v


def test_live_reading_is_read_only_and_reports_staleness():
    from mission_control.execution.coordinator import BASELINE_FLEET as F
    fresh = oa.live_vehicle("drone_01", F["drone_01"], live(99.5), mission_id="SUP-x", execution_id="EXE-aaaaaaaaaaaa",
                            plan_sha256=None, sequence=1, now_monotonic=100.0)
    assert [e["kind"] for e in fresh] == ["VEHICLE_STATE"] and fresh[0]["provenance"] == "LIVE_MAVLINK"
    assert fresh[0]["payload"] == {"mode": "GUIDED", "armed": True, "heartbeat_sysid": 1, "link_age_s": 0.5}
    stale = oa.live_vehicle("drone_01", F["drone_01"], live(90.0), mission_id="SUP-x", execution_id="EXE-aaaaaaaaaaaa",
                            plan_sha256=None, sequence=1, now_monotonic=100.0)
    assert stale[1]["kind"] == "VEHICLE_AVAILABILITY" and stale[1]["payload"]["available"] is False
    wrong = oa.live_vehicle("drone_01", F["drone_01"], live(99.9, sysid=2), mission_id="SUP-x",
                            execution_id="EXE-aaaaaaaaaaaa", plan_sha256=None, sequence=1, now_monotonic=100.0)
    assert wrong[1]["payload"]["reason"] == "SYSID_MISMATCH"


def test_delivery_only_through_the_existing_channel_and_never_for_live_yet(tmp_path):
    with pytest.raises(PermissionError, match="integration point"):
        oa.deliver(object(), ev(provenance="LIVE_MAVLINK", clock=mo.utc_clock(UTC, "HOST_CLOCK_AT_READ")),
                   task_id="T", out=tmp_path / "x", seq=oa.Sequencer())
    with pytest.raises(ValueError):
        oa.deliver(object(), ev(kind="MISSION_STATE", payload={"decision": "RUN_START"}), task_id="T",
                   out=tmp_path / "y", seq=oa.Sequencer())


# ---------------------------------------------------------------------------------------------- scenarios
def test_execution_fault_timeline_links_cause_proposal_decision_and_new_version():
    t = timeline("replay-execution-fault")
    by = {e["event_id"]: e for e in t}
    assert all(mo.validate(e) == [] for e in t) and [e["sequence"] for e in t] == list(range(1, len(t) + 1))
    problem = next(e for e in t if e["kind"] == "EXECUTION_PROBLEM" and e["vehicle_id"] == "drone_02")
    delivery = next(e for e in t if e["kind"] == "DELIVERY" and e["vehicle_id"] == "drone_02")
    proposal = next(e for e in t if e["kind"] == "REVISION_PROPOSAL")
    decision = next(e for e in t if e["kind"] == "REVISION_DECISION")
    assert by[delivery["caused_by"]] is problem and delivery["payload"]["recommendation"] == "BLOCK_DEPENDENTS"
    assert delivery["recipient"] == "DroneAgent_drone_02"
    assert by[proposal["caused_by"]] is problem and by[decision["caused_by"]] is proposal
    assert decision["payload"]["accepted"] and decision["authorization_required"] is True
    versions = [e for e in t if e["kind"] == "PLAN_VERSION"]
    assert [v["plan_version"] for v in versions] == [1, 2]
    assert versions[0]["payload"]["superseded_by"] == versions[1]["mission_id"]
    assert set(versions[1]["payload"]["vehicles"]) == {"drone_01", "rover_01"}
    refused = [e for e in t if e["payload"].get("decision") == "APPROVAL_REFUSED"]
    assert refused and all(p.startswith("MANIFEST_SUPERSEDED") for e in refused for p in e["payload"]["problems"])
    out = t[-1]
    assert out["kind"] == "OUTCOME" and out["payload"]["global"] == "REPLANNED_PENDING_NEW_AUTHORIZATION"
    assert all(datetime.fromisoformat(a["clock"]["utc"]) <= datetime.fromisoformat(b["clock"]["utc"]) for a, b in zip(t, t[1:]))


def test_real_sitl_replay_has_one_version_no_revision_and_a_verified_outcome():
    t = timeline("replay-real-sitl")
    assert {e["provenance"] for e in t} == {"REPLAY_RECORDED_SITL"}
    assert not any(e["kind"].startswith("REVISION") for e in t)
    assert [e["plan_version"] for e in t if e["kind"] == "PLAN_VERSION"] == [1]
    assert t[-1]["payload"]["global"] == "COMPLETED" and t[-1]["payload"]["completion_confirmed"] is True


def test_synthetic_availability_is_answered_by_the_real_supervisor_and_stops_at_the_integration_point():
    t = timeline("synthetic-availability")
    obs = next(e for e in t if e["kind"] == "VEHICLE_AVAILABILITY")
    d = next(e for e in t if e["kind"] == "DELIVERY")
    assert obs["provenance"] == "SYNTHETIC" and d["caused_by"] == obs["event_id"]
    assert d["payload"]["source_data_kind"] == "DECLARED" and d["payload"]["recommendation"] == "BLOCK_DEPENDENTS"
    assert t[-1]["payload"]["global"] == "AWAITING_REPLANNING_LOGIC"
    assert not any(e["kind"].startswith("REVISION") for e in t)


def test_scenarios_are_sealed_and_the_sources_they_read_are_unchanged():
    assert ms.seal_status(OBS)["verified"]
    for folder in ("evaluation/first_agent_sitl_flight_20261128", "evaluation/agents_sitl_integration_20261128"):
        assert ms.seal_status(ROOT / folder)["verified"]


def test_viewer_lists_the_timelines_and_keeps_the_demo_views():
    rows = {r["id"]: r for r in ms.stories()}
    assert {"obs-replay-real-sitl", "obs-replay-execution-fault", "obs-synthetic-availability"} <= set(rows)
    assert {"real-sitl-EXE-240672bc97e8", "llm-run-nominal", "llm-run-reorder", "llm-benchmark",
            "llm-strategy-benchmark"} <= {k for k, r in rows.items() if r.get("demo")}
    s = ms.story("obs-replay-execution-fault")
    assert s["invalid_events"] == {} and s["timeline_sha256_ok"] and len(s["versions"]) == 2
