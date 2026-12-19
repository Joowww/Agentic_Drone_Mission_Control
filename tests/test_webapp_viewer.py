"""Mission viewer: read-only API over REAL files (session-h01, rover sessions) and replay time ordering."""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from mission_control.interfaces.web import data
from mission_control.interfaces.web import server

ROUTE = "fe03b239-7b22-48a0-b531-c0bf22e308fb"
H01 = "SUP-20261124T215735Z-9c3e8ce770"
need_route = pytest.mark.skipif(not (data.EVIDENCE / "runtime" / ROUTE / "trace.jsonl").exists(), reason="route evidence absent")


@pytest.fixture(scope="module")
def base():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True); th.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def get(base, path):
    with urllib.request.urlopen(base + path, timeout=30) as r:
        return r.status, r.read()


@need_route
def test_replay_is_recorded_odometry_monotonic_and_reaches_the_waypoints():
    r = data.replay(ROUTE)
    ts = [s["t"] for s in r["samples"]]
    assert ts == sorted(ts) and ts[0] == 0.0 and r["recorded_samples"] > 1000 and len(r["samples"]) <= 1501
    assert [e["type"] for e in r["events"]] == ["WAYPOINT"] * 3 and all(0 <= e["t"] <= r["duration_s"] for e in r["events"])
    end = r["samples"][-1]
    assert abs(end["x"] - 1.0) < 0.15 and abs(end["y"] + 1.0) < 0.15          # ends at WP3 (recorded, not modelled)


@need_route
def test_api_lists_missions_and_sessions_with_android_status(base):
    code, body = get(base, "/api/missions")
    rows = {r["id"]: r for r in json.loads(body)}
    assert code == 200 and rows[ROUTE]["state"] == "INCOMPLETE" and rows[ROUTE]["android_status"] == "FAILED"
    if H01 in rows:
        assert rows[H01]["android_status"] == "PENDING" and rows[H01]["provider"] == "eetac"


@need_route
def test_api_detail_routes_plan_download_and_static_page(base):
    d = json.loads(get(base, f"/api/missions/{ROUTE}")[1])
    pts = [[round(v, 3) for v in p] for p in d["planned_routes"][0]["points"]]
    assert pts == [[0.0, -3.0], [0.0, -2.0], [1.0, -2.0], [1.0, -1.0]]
    assert d["replay"] == f"/api/replay/{ROUTE}"
    if (data.OUT / H01).exists():
        code, plan = get(base, f"/api/missions/{H01}/plan/rover.plan")
        assert code == 200 and json.loads(plan)["mission"]["vehicleType"] == 10
    code, page = get(base, "/")
    assert code == 200 and b"SafeFlight Planner" in page
    for name, ctype in (("/icon.svg", "image/svg+xml"),
                        ("/manifest.webmanifest", "application/manifest+json")):
        with urllib.request.urlopen(base + name, timeout=10) as r:
            assert r.status == 200 and r.headers["Content-Type"].startswith(ctype)


def test_api_is_read_only_and_rejects_traversal(base):
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(urllib.request.Request(base + "/api/missions", data=b"{}", method="POST"), timeout=10)
    assert e.value.code == 405
    for bad in ("/api/missions/../../etc", f"/api/missions/{H01}/plan/..%2F..%2Fmanifest.json", "/api/replay/xyz"):
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(base + bad, timeout=10)
        assert e.value.code == 404


DONE = "29cb7a93-093b-4c44-b1ad-ac99e76d379c"
need_done = pytest.mark.skipif(not (data.EVIDENCE / "runtime" / DONE / "trace.jsonl").exists(), reason="completed route absent")


@need_done
def test_completed_route_is_listed_replayed_and_its_report_opens_from_the_viewer(base):
    import hashlib
    trace = data.EVIDENCE / "runtime" / DONE / "trace.jsonl"
    before = hashlib.sha256(trace.read_bytes()).hexdigest()
    rows = {r["id"]: r for r in json.loads(get(base, "/api/missions")[1])}
    assert rows[DONE]["state"] == "COMPLETED" and rows[DONE]["android_status"] == "COMPLETED"
    d = json.loads(get(base, f"/api/missions/{DONE}")[1])
    assert len(d["planned_routes"][0]["points"]) == 4                      # start + three waypoints
    m = d["report"]["vehicles"][0]["execution"]["metrics"]
    assert m["waypoints_reached"] == 3 and len(m["arrival_errors_m"]) == 3 and max(m["arrival_errors_m"]) < 0.15
    r = json.loads(get(base, f"/api/replay/{DONE}")[1])
    assert r["source"].endswith(f"{DONE}/trace.jsonl") and r["recorded_samples"] > 1000
    assert [e["label"].split()[0] for e in r["events"]] == ["WP1", "WP2", "WP3"]
    code, md = get(base, f"/api/missions/{DONE}/report.md")
    assert code == 200 and "3/3" in md.decode() and "completado correctamente" in md.decode()
    assert json.loads(get(base, f"/api/missions/{DONE}/report.json")[1])["global"] == d["report"]["global"]
    assert hashlib.sha256(trace.read_bytes()).hexdigest() == before          # telemetry never modified


HERMES = "SUP-20261125T174640Z-37dfa27b50"
need_hermes = pytest.mark.skipif(not (data.OUT / HERMES / "manifest.json").exists(), reason="Hermes mission absent")


@need_hermes
def test_ai_generated_mission_is_planned_until_a_session_of_its_exact_plan_exists(base, monkeypatch):
    rows = {r["id"]: r for r in json.loads(get(base, "/api/missions")[1])}
    sha = json.loads((data.OUT / HERMES / "manifest.json").read_bytes())["vehicles"][0]["plan"]["sha256"]
    if sha not in data.plan_executions():
        assert rows[HERMES]["state"] == "PLANNED" and rows[HERMES]["executed_by"] is None
        d = json.loads(get(base, f"/api/missions/{HERMES}")[1])
        assert d["replay"] is None and d["report"]["global"] == "PLANNED"
    # binding is by plan hash only: the completed route session of ANOTHER plan never marks this mission executed
    assert all(s != sha for s in [json.loads((data.OUT / HERMES / "manifest.json").read_bytes())["manifest_sha256"]])
    if (data.EVIDENCE / "runtime" / DONE / "trace.jsonl").exists():
        monkeypatch.setattr(data, "plan_executions", lambda: {sha: DONE})   # simulate: a session of THIS plan
        d = data.mission_detail(HERMES)
        assert d["executed_by"] == {"rover_01": DONE} and d["replay"] == f"/api/replay/{DONE}"
        assert d["report"]["vehicles"][0]["execution"]["state"] == "COMPLETED"
        assert d["planned_routes"][0]["points"][0] == [0.0, -3.0]           # route drawn from the accredited start


def test_multi_vehicle_runs_are_listed_with_their_true_state(base, tmp_path, monkeypatch):
    from mission_control.execution import coordinator as mv
    from mission_control.supervisor.graph import Supervisor
    from pathlib import Path as P
    scenario = P(__file__).resolve().parents[1] / "multiagent/fixtures/supervisor/gazebo_joint_demo.scenario.json"
    out = Supervisor(scenario, out_root=tmp_path).plan(
        "Planifica una inspección de la zona con dos drones y un rover. Divide la zona en dos sectores aéreos y el rover "
        "visita tres puntos terrestres a 0,1 m/s como máximo, con tramos de 1 m como máximo, sin volver al origen.")
    mission = P(out["mission_dir"])
    man = json.loads((mission / "manifest.json").read_bytes())
    monkeypatch.setattr(data, "OUT", tmp_path)
    monkeypatch.setattr(data, "RUNS", tmp_path / "multi_vehicle_runs")
    for failures in ({}, {"drone_01": (1, "LINK_LOST")}):
        ex = mv.new_execution_id()
        ap = {v["vehicle_id"]: mv.approve(man["mission_id"], v["vehicle_id"], v["plan"]["sha256"], ex, "op")
              for v in man["vehicles"]}
        mv.run_mission(mission, mv.DeterministicSimAdapter(failures=failures), ap, execution_id=ex,
                       out_root=tmp_path / "multi_vehicle_runs")
    rows = [r for r in data.list_missions() if r["kind"] == "MULTI_VEHICLE_RUN"]
    assert sorted(r["state"] for r in rows) == ["COMPLETED_SIMULATED_ADAPTERS", "FAILED"]
    assert all(r["data_kind"] == "SIMULATED_ADAPTER" for r in rows)
    failed = next(r for r in rows if r["state"] == "FAILED")
    d = data.mission_detail(failed["id"])
    assert {v["vehicle_id"]: v["state"] for v in d["report"]["vehicles"]}["rover_01"] == "BLOCKED_DEPENDENCY"
    assert len(d["planned_routes"]) == 3 and "no es una ejecución en SITL" in d["report"]["summary_es"]
    assert data.plan_bytes(failed["id"], "rover.plan")
    done = next(r for r in rows if r["state"] != "FAILED")
    run_file = next((tmp_path / "multi_vehicle_runs" / done["id"]).glob("run.json"))
    run = json.loads(run_file.read_text())
    for name, words in (("gazebo", "mundo de Gazebo"), ("native", "sin Gazebo")):   # the summary follows the recorded simulator
        run_file.write_text(json.dumps({**run, "data_kind": "REAL_SITL", "simulator": {"name": name}}))
        d = data.mission_detail(done["id"])
        assert words in d["report"]["summary_es"] and d["simulator"] == name
