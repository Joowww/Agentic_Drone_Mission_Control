"""Read-only mission story over the sealed REAL_SITL flight EXE-240672bc97e8 and the integrated-mode runs."""
import csv
from datetime import datetime
import io
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from mission_control.observation import mission_story as ms

FLIGHT = "real-sitl-EXE-240672bc97e8"
utc = lambda s: datetime.fromisoformat(s)


@pytest.fixture(scope="module")
def story():
    return ms.story(FLIGHT)


def test_sources_are_sealed_and_unchanged(story):
    seals = {s["folder"]: s for s in story["verification"]["seals"]}
    assert seals["evaluation/first_agent_sitl_flight_20261128"]["files"] == 23
    assert seals["evaluation/first_agent_sitl_review_20261128"]["files"] == 91
    assert all(s["verified"] and not s["mismatches"] for s in seals.values())
    assert story["verification"]["sitl_verify"] == {"verified": True, "global": "COMPLETED", "checks": 22, "failed": []}


def test_it_is_labelled_as_a_replay_of_recorded_real_sitl_evidence(story):
    assert story["mode"] == "REAL_SITL" and story["presentation"] == "RECORDED_EVIDENCE_REPLAY"
    assert "No es un vuelo en directo" in story["banner"]
    assert story["inference"] == "DETERMINISTIC_AND_HEURISTIC_AGENTS_NO_LLM"


def test_every_vehicle_chain_comes_from_recorded_messages(story):
    expected = {"drone_01": ("DroneAgent_drone_01", "AIR_SECTOR_A"), "drone_02": ("DroneAgent_drone_02", "AIR_SECTOR_B"),
                "rover_01": ("RoverAgent_rover_01", "GROUND_rover_01")}
    for vid, (agent, task) in expected.items():
        v = story["vehicles"][vid]
        c = v["chain"]
        assert (c["proposed_by"], c["proposal_task_id"]) == (agent, task)
        assert agent in c["delegated_to"]
        assert c["supervisor_decision"]["decision"] == "ACCEPT_PLAN_PENDING_AUTHORIZATION"
        assert c["supervisor_validation"]["global_validation"] == "PASS"
        assert c["approved_by"] == {"id": "joelm", "role": "HUMAN_OPERATOR"}
        assert v["plan_hash_chain_ok"] and v["status"] == "COMPLETED" and v["speed_compliance"] == "WITHIN_LIMIT"
        assert v["admission"]["problems"] == [] and v["admission"]["source"] == "LIVE_MAVLINK_BOUND_LINK"
    for vid in ("drone_01", "drone_02"):
        assert story["vehicles"][vid]["completion"] == "CONFIRMED_OBSERVATIONS"
    ids = {m["message_id"] for m in story["timeline"] if m.get("message_id")}
    assert all(story["vehicles"][v]["chain"]["proposal_message_id"] in ids for v in expected)


def test_tlog_timeline_is_consistent_with_the_coordinator_decisions(story):
    tl = story["timeline"]
    first = lambda kind, vid: next(utc(e["utc"]) for e in tl if e["kind"] == kind and e.get("vehicle_id") == vid)
    for vid in ("drone_01", "drone_02"):
        assert first("EXECUTE", vid) < first("MODE GUIDED (armed)", vid)
        assert first("MODE LAND (disarmed)", vid) < first("RESULT", vid)        # disarmed before the coordinator closed it
    assert first("EXECUTE", "rover_01") >= max(first("RESULT", "drone_01"), first("RESULT", "drone_02"))
    assert first("MODE HOLD (disarmed)", "rover_01") < first("RESULT", "rover_01")
    assert [utc(e["utc"]) for e in tl] == sorted(utc(e["utc"]) for e in tl)


def test_trajectories_have_no_invalid_fixes_and_respect_the_limits(story):
    for vid, t in story["trajectories"].items():
        assert len(t["executed"]) > 300 and len(t["planned"]) >= 3
        assert all(abs(p["east_m"]) < 200 and abs(p["north_m"]) < 200 for p in t["executed"])
        assert max(p["speed_mps"] for p in t["executed"]) <= story["vehicles"][vid]["speed_limit_mps"]


def test_metrics_are_derived_from_recorded_times(story):
    m = story["metrics"]
    assert m["data_kind"] == "REAL_SITL" and m["global"] == "COMPLETED" and m["commands_refused"] == []
    assert all(p["duration_s"] >= 0 for p in m["phases"])
    total = next(p for p in m["phases"] if p["phase"].startswith("execution total"))
    assert 120 < total["duration_s"] < 140
    assert 0 <= m["dependency_latency_s"]["last_drone_result_to_rover_execute"] < 1
    assert {v: x["waypoints_reached"] for v, x in m["vehicles"].items()} == {"drone_01": "4/5", "drone_02": "4/5", "rover_01": "3/4"}


def test_export_writes_new_files_only_and_keeps_the_evidence_sealed(tmp_path):
    manifest = ms.export(tmp_path / "x")
    assert manifest["mode"] == "REAL_SITL" and manifest["opik"]["status"] == "DRY_RUN_NOT_SENT"
    for name, digest in manifest["files_sha256"].items():
        assert ms._sha(tmp_path / "x" / name) == digest
    rows = list(csv.reader(io.StringIO((tmp_path / "x" / "trajectory_drone_01.csv").read_text())))
    assert rows[0][0] == "t_s" and float(rows[1][0]) == 0.0 and all(float(c) == float(c) for c in rows[5])
    assert json.loads((tmp_path / "x" / "metrics.json").read_text())["global"] == "COMPLETED"
    with pytest.raises(FileExistsError):
        ms.export(tmp_path / "x")
    assert all(s["verified"] for s in [ms.seal_status(ms.FLIGHT), ms.seal_status(ms.REVIEW)])


def test_integrated_mode_runs_keep_their_own_labels():
    rows = {r["id"]: r for r in ms.stories()}
    assert rows[FLIGHT]["mode"] == "REAL_SITL"
    seen = {}
    for sid, r in rows.items():
        if sid == FLIGHT or r["presentation"] != "RECORDED_INTEGRATED_RUN":
            continue
        s = ms.story(sid)
        seen[s["mode"]] = s["banner"]
        assert s["presentation"] == "RECORDED_INTEGRATED_RUN" and s["stages"]
    assert set(seen) == set(ms.MODES)
    assert "no es SITL" in seen["SIMULATED_ADAPTERS"] and "no es una ejecución nueva" in seen["REPLAY"]
    assert "no se arranca nada" in seen["REAL_SITL"]


@pytest.mark.parametrize("bad", ["../x", "..", "first_agent_sitl_flight_20261128", "SIMULATED_ADAPTERS-nominal/../.."])
def test_unknown_or_traversing_ids_are_refused(bad):
    with pytest.raises((KeyError, FileNotFoundError, ValueError)):
        ms.story(bad)


def test_viewer_api_serves_the_story_and_stays_read_only():
    from mission_control.interfaces.web import server
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        listed = json.load(urllib.request.urlopen(base + "/api/stories", timeout=10))
        assert any(r["id"] == FLIGHT for r in listed)
        detail = json.load(urllib.request.urlopen(base + "/api/stories/" + FLIGHT, timeout=30))
        assert detail["execution_id"] == "EXE-240672bc97e8" and set(detail["vehicles"]) == {"drone_01", "drone_02", "rover_01"}
        page = urllib.request.urlopen(base + "/story.html", timeout=10).read().decode()
        assert "story.js" in page
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(urllib.request.Request(base + "/api/stories/" + FLIGHT, data=b"{}", method="POST"), timeout=10)
        assert e.value.code == 405
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(base + "/api/stories/..%2F..%2Fetc", timeout=10)
        assert e.value.code == 404
    finally:
        srv.shutdown()
