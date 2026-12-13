import json
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from mission_control.interfaces.web import console as c
from mission_control.interfaces.web import server

MID = "SUP-20261211T082716Z-417ec9f713"
EXE = "EXE-0123456789ab"


@pytest.fixture
def env(tmp_path, monkeypatch):
    sup, runs = tmp_path / "out", tmp_path / "runs"
    d = sup / MID
    (d / "plans").mkdir(parents=True)
    (d / "approvals").mkdir()
    plan = {"mission": {"items": [{"command": 22, "params": [0] * 6 + [5]}, {"command": 178, "params": [0, 3.3]},
                                  {"command": 16, "params": [0] * 6 + [5]}, {"command": 21, "params": [0] * 7}]}}
    (d / "plans" / "drone_1.plan").write_text(json.dumps(plan))
    (d / "manifest.json").write_text(json.dumps({"mission_id": MID, "vehicles": [
        {"vehicle_id": "drone_01", "role": "AIR", "validation": "PASS", "plan": {"path": "plans/drone_1.plan"}}]}))
    (d / "request.json").write_text(json.dumps({"text": "inspecciona", "intent_provenance": {"provider": "ollama-local"}}))
    (d / "approvals" / "drone_01.approval.json").write_text(json.dumps({"session": {"session_id": "EXE-ffffffffffff"}}))
    monkeypatch.setattr(c, "SUP_OUT", sup)
    monkeypatch.setattr(c, "RUNS_OUT", runs)
    monkeypatch.setattr(c, "CREDENTIALS", tmp_path / "cred")
    calls = []

    def runner(argv, env_, cwd, emit):
        calls.append((argv, env_))
        emit("hecho")
        return 0
    return c.Console(runner=runner), calls, runs


def wait(con, job):
    for _ in range(200):
        if not con.jobs[job["id"]].view()["running"]:
            return con.jobs[job["id"]].view()
        time.sleep(0.01)
    raise AssertionError("job did not end")


def test_mission_summary_reads_the_plan(env):
    con, _, _ = env
    v = con.mission(MID)
    assert v["request"] == "inspecciona" and v["model"] == "ollama-local"
    assert {k: v["vehicles"][0][k] for k in ("waypoints", "takeoff", "land", "speed_mps")} == {
        "waypoints": 1, "takeoff": True, "land": True, "speed_mps": 3.3}


def test_prepare_copies_the_mission_and_drops_approvals_of_other_executions(env):
    con, _, runs = env
    v = con.prepare(MID, EXE)
    work = runs / "missions" / f"{MID}__{EXE}"
    assert work.is_dir() and not (work / "approvals" / "drone_01.approval.json").exists()
    assert v["prepared"] and not v["ready_to_fly"] and v["vehicles"][0]["approval"] is None


def test_approval_needs_the_operators_own_statement_and_a_known_vehicle(env):
    con, calls, _ = env
    with pytest.raises(c.ConsoleError, match="Prepara"):
        con.approve(MID, EXE, "drone_01", "joelm", "x" * 30)
    con.prepare(MID, EXE)
    with pytest.raises(c.ConsoleError, match="mínimo"):
        con.approve(MID, EXE, "drone_01", "joelm", "ok")
    with pytest.raises(c.ConsoleError, match="no forma parte"):
        con.approve(MID, EXE, "rover_09", "joelm", "x" * 30)
    wait(con, con.approve(MID, EXE, "drone_01", "joelm", "He revisado el plan del dron y lo apruebo"))
    argv = calls[-1][0]
    assert argv[argv.index("--vehicle") + 1] == "drone_01" and argv[argv.index("--session") + 1] == EXE
    assert argv[argv.index("--statement") + 1] == "He revisado el plan del dron y lo apruebo"


def test_flight_is_refused_until_every_vehicle_is_approved(env):
    con, calls, runs = env
    con.prepare(MID, EXE)
    with pytest.raises(c.ConsoleError) as e:
        con.fly(MID, EXE, "joelm", opik=False)
    assert e.value.code == 409 and not calls
    rec = {"schema": "tfg.multiagent.plan-approval/1", "source": "OPERATOR_CLI",
           "session": {"session_id": EXE, "expires_at_utc": "2000-01-01T00:00:00+00:00"},
           "approved_by": {"id": "joelm"}, "statement": "revisado", "expires_at_utc": "2999-01-01T00:00:00+00:00"}
    path = runs / "missions" / f"{MID}__{EXE}" / "approvals" / "drone_01.approval.json"
    path.write_text(json.dumps(rec))
    v = con.mission(MID, EXE)
    assert v["vehicles"][0]["approval"]["expired"] and not v["ready_to_fly"]      # the session window has passed
    with pytest.raises(c.ConsoleError):
        con.fly(MID, EXE, "joelm", opik=False)
    rec["session"]["expires_at_utc"] = "2999-01-01T00:00:00+00:00"
    path.write_text(json.dumps(rec))
    wait(con, con.fly(MID, EXE, "joelm", opik=True))
    argv, env_ = calls[-1]
    assert argv[-1] == "--opik" and env_["EXECUTION_ID"] == EXE
    assert env_["SIMULATOR"] == "sitl"
    with pytest.raises(c.ConsoleError, match="simulador"):          # this scenario has no Gazebo world
        con.fly(MID, EXE, "joelm", opik=False, simulator="gazebo-gui")


def test_request_text_is_one_argument_and_model_choice_reaches_the_planner(env):
    con, calls, _ = env
    text = "Planifica; rm -rf / && echo"
    wait(con, con.chat(text, "ollama-local"))
    argv, env_ = calls[-1]
    assert argv[argv.index("-q") + 1] == text and env_["TFG_LLM_PROVIDER"] == "ollama-local"
    assert argv[argv.index("-p") + 1] == "tfg-monitor-local"
    assert env_["TFG_SUPERVISOR_SCENARIO"].endswith("sitl_joint_native.scenario.json")
    with pytest.raises(c.ConsoleError, match="Escenario"):
        con.chat("hola", "ollama-local", scenario="otro")
    with pytest.raises(c.ConsoleError, match="credencial"):
        con.plan("hola", "aida-qwen")
    with pytest.raises(c.ConsoleError):
        con.plan("hola", "otro")


def test_eetac_needs_the_vpn_confirmation(env, tmp_path):
    con, calls, _ = env
    (tmp_path / "cred").mkdir()
    (tmp_path / "cred" / "eetac_api_key").write_text("k\n")
    with pytest.raises(c.ConsoleError, match="VPN"):
        con.plan("hola", "eetac")
    wait(con, con.plan("hola", "eetac", vpn=True))
    env_ = calls[-1][1]
    assert env_["EETAC_ALLOW_HTTP_OVER_VPN"] == c.EETAC_OPT_IN and env_["EETAC_API_KEY"] == "k"


def test_bad_identifiers_are_refused(env):
    con, _, _ = env
    for bad in ("../etc", "SUP-x", ""):
        with pytest.raises(c.ConsoleError):
            con.mission(bad)
    with pytest.raises(c.ConsoleError):
        con.prepare(MID, "EXE-../../x")


def _serve(console):
    handler = type("H", (server.Handler,), {"console": console})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def _post(url, headers=None):
    req = urllib.request.Request(url, data=b"{}", headers={"Content-Type": "application/json", **(headers or {})},
                                 method="POST")
    try:
        return urllib.request.urlopen(req).status
    except urllib.error.HTTPError as e:
        return e.code


def test_viewer_without_console_stays_read_only():
    srv, base = _serve(None)
    try:
        assert _post(base + "/api/console/ollama", {"X-TFG-Console": "1"}) == 405
        assert json.loads(urllib.request.urlopen(base + "/api/console/status").read()) == {"enabled": False}
    finally:
        srv.shutdown()


def test_console_posts_need_the_header_and_the_same_origin(env):
    con, _, _ = env
    srv, base = _serve(con)
    try:
        assert _post(base + "/api/console/prepare") == 403
        assert _post(base + "/api/console/prepare", {"X-TFG-Console": "1", "Origin": "http://evil.example"}) == 403
        assert _post(base + "/api/console/prepare", {"X-TFG-Console": "1"}) == 404   # missing mission: refused
    finally:
        srv.shutdown()


def _approval_record(runs, exe, vehicle, plan_sha, until):
    d = runs / "missions" / f"{MID}__{exe}" / "approvals"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{vehicle}.approval.json").write_text(json.dumps({
        "schema": "tfg.multiagent.plan-approval/1", "source": "OPERATOR_CLI", "mission_id": MID, "vehicle_id": vehicle,
        "plan_sha256": plan_sha, "approved_by": {"id": "joelm"}, "statement": "revisat",
        "expires_at_utc": until, "session": {"session_id": exe, "expires_at_utc": until}}))


def test_import_check_offers_only_an_execution_whose_approvals_are_still_valid(env, tmp_path):
    import hashlib
    con, calls, runs = env
    text = json.dumps({"fileType": "Plan", "mission": {"items": []}})
    sha = hashlib.sha256(text.encode()).hexdigest()
    _approval_record(runs, "EXE-aaaaaaaaaaaa", "drone_01", sha, "2000-01-01T00:00:00+00:00")
    r = con.import_check([{"name": "drone_1.plan", "text": text}])
    assert r["authorized"] is None and r["files"][0]["approvals"][0]["execution_id"] == "EXE-aaaaaaaaaaaa"
    assert (tmp_path / "imports" / r["upload"] / "drone_1.plan").read_text() == text
    _approval_record(runs, "EXE-bbbbbbbbbbbb", "drone_01", sha, "2999-01-01T00:00:00+00:00")
    r = con.import_check([{"name": "drone_1.plan", "text": text}])
    assert r["authorized"]["execution_id"] == "EXE-bbbbbbbbbbbb" and r["authorized"]["mission_id"] == MID
    job = wait(con, con.import_plans(r["upload"]))
    argv = calls[-1][0]
    assert job["kind"] == "import" and argv[argv.index("--qgc-plan") + 1].endswith(f"{r['upload']}/drone_1.plan")
    assert con.missions(executions=True)[0]["executions"][0]["approved"] == ["drone_01"]


@pytest.mark.parametrize("files, message", [
    ([], "Elige"), ([{"name": "../a.plan", "text": "{}"}], "Nombre"), ([{"name": "a.plan", "text": "no"}], "JSON"),
    ([{"name": "a.plan", "text": "{}"}], "QGroundControl"),
    ([{"name": "a.plan", "text": '{"fileType":"Plan"}'}] * 2, "Nombre")])
def test_import_check_refuses_what_is_not_a_plan(env, files, message):
    con, _, _ = env
    with pytest.raises(c.ConsoleError, match=message):
        con.import_check(files)
    with pytest.raises(c.ConsoleError):
        con.import_plans("IMP-000000000000")


def test_opik_export_is_a_dry_run_and_serves_only_its_own_file(env):
    con, calls, runs = env
    wait(con, con.opik_export(MID, EXE))
    argv, _ = calls[-1]
    assert argv[argv.index("mission_control.tracing.export.opik_run") + 1] == "dry-run"
    assert "send" not in argv and "--i-authorize-send" not in argv
    assert argv[argv.index("--out") + 1] == str(runs / "opik" / "exports" / f"{EXE}.json")
    with pytest.raises(c.ConsoleError):
        con.opik_file(EXE)                                         # the fake runner wrote nothing
    (runs / "opik" / "exports").mkdir(parents=True)
    (runs / "opik" / "exports" / f"{EXE}.json").write_text("{}")
    assert con.opik_file(EXE) == b"{}"
    for bad in ("../x", "EXE-1"):
        with pytest.raises(c.ConsoleError):
            con.opik_file(bad)
    assert con.status()["opik_url"].startswith("https://www.comet.com/opik/")
