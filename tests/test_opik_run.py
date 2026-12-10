"""One end-to-end run -> one Opik trace plus feedback scores; nothing is sent in these tests."""
import json

import pytest

from mission_control.tracing.export import opik
from mission_control.tracing.export import opik_run
from mission_control.tracing.export import opik_sitl_series as series

from tests.test_opik_sitl_series import write_repetition

MID, EXE = "SUP-X", "EXE-000000000001"
STEPS = {
    "drone_01": [{"step": 1, "kind": "TAKEOFF", "reached": True},
                 {"step": 2, "kind": "WAYPOINT", "closest_m": 0.9, "tolerance_m": 1.0,
                  "max_speed_mps": 3.0, "speed_limit_mps": 3.3}],
    "drone_02": [{"step": 2, "kind": "WAYPOINT", "closest_m": 0.5, "tolerance_m": 1.0,
                  "max_speed_mps": 2.5, "speed_limit_mps": 2.6}],
    "rover_01": [{"step": 3, "kind": "WAYPOINT", "closest_m": 0.58, "tolerance_m": 0.6,
                  "max_speed_mps": 0.44, "speed_limit_mps": 0.5}],
}


def run(tmp_path, steps=STEPS):
    write_repetition(tmp_path, MID, EXE)
    run_json = tmp_path / "runs" / f"{MID}__{EXE}" / "run.json"
    run_json.write_text(json.dumps({"vehicles": {v: {"status": "COMPLETED", "result": {"steps": steps.get(v, [])}}
                                                 for v in series.VEHICLES}}))
    return opik_run.run_record(MID, EXE, missions=tmp_path / "missions", runs=tmp_path / "runs",
                               approvals=tmp_path / "approvals")


def test_scores_are_the_tightest_margins_and_the_verification(tmp_path):
    named = {name: (value, reason) for name, value, reason in opik_run.scores(run(tmp_path))}
    assert named["verified"][0] == 1.0 and named["checks_passed"][0] == 1.0
    assert named["arrival_margin_min_m"] == (0.02, "rover_01 step 3")
    assert named["speed_margin_min_mps"] == (0.06, "rover_01 step 3")
    assert named["model_latency_s"][0] == 40.0


def test_a_score_without_data_is_left_out(tmp_path):
    names = [name for name, _, _ in opik_run.scores(run(tmp_path, steps={}))]
    assert names == ["verified", "checks_passed", "model_latency_s"]


def test_one_trace_and_a_feedback_score_body_bound_to_it(tmp_path):
    plan, body = opik_run.build(run(tmp_path))
    assert len(plan.traces) == 1 and plan.traces[0]["name"] == f"Execució {EXE}"
    assert plan.traces[0]["metadata"]["tfg_approvals"] == ["OPERATOR_CLI"]
    assert plan.traces[0]["metadata"]["tfg_case_id"] == f"{MID}/{EXE}"
    tid = plan.traces[0]["id"]
    for score in body["scores"]:  # FeedbackScoreBatchItem: id, name, source and value are required
        assert score["id"] == tid and score["source"] == "sdk" and score["project_name"] == opik_run.DEFAULT_PROJECT
        assert isinstance(score["value"], float) and score["name"]
    assert not plan.errors


def test_scores_are_one_put_with_the_workspace_and_no_retry(tmp_path):
    _, body = opik_run.build(run(tmp_path))
    calls = []

    def transport(url, headers, data, timeout):
        calls.append((url, headers, json.loads(data)))
        return 204

    result = opik_run.send_scores(body, transport=transport, environ={"OPIK_API_KEY": "k"},
                                  config_path=tmp_path / "none")
    assert result == {"status": "HTTP_ACCEPTED", "http": 204}
    assert len(calls) == 1 and calls[0][0].endswith("/v1/private/traces/feedback-scores")
    assert calls[0][1]["Comet-Workspace"] == "joowww" and calls[0][2] == body


def test_rejected_or_lost_scores_are_reported(tmp_path):
    _, body = opik_run.build(run(tmp_path))
    env = {"OPIK_API_KEY": "k"}
    assert opik_run.send_scores(body, transport=lambda *a: 400, environ=env,
                                config_path=tmp_path / "none")["status"] == "REJECTED"

    def lost(*_):
        raise TimeoutError

    assert opik_run.send_scores(body, transport=lost, environ=env, config_path=tmp_path / "none")["status"] == "UNCERTAIN"


def test_scores_need_a_credential(tmp_path):
    _, body = opik_run.build(run(tmp_path))
    with pytest.raises(opik.ExportError):
        opik_run.send_scores(body, transport=lambda *a: 204, environ={}, config_path=tmp_path / "none")


def test_dry_run_sends_nothing_and_writes_the_bodies(tmp_path, capsys):
    run(tmp_path)
    out = tmp_path / "dry.json"
    rc = opik_run.main(["dry-run", MID, EXE, "--missions", str(tmp_path / "missions"), "--runs",
                        str(tmp_path / "runs"), "--approvals", str(tmp_path / "approvals"), "--out", str(out)])
    assert rc == 0 and json.loads(capsys.readouterr().out)["status"] == "DRY_RUN_NOT_SENT"
    assert json.loads(out.read_text())["bodies"]["feedback_scores"]["scores"]


def test_send_without_authorization_is_refused_before_connecting(tmp_path):
    run(tmp_path)
    with pytest.raises(Exception, match="authorization"):
        opik_run.main(["send", MID, EXE, "--missions", str(tmp_path / "missions"), "--runs", str(tmp_path / "runs"),
                       "--approvals", str(tmp_path / "approvals"), "--ledger", str(tmp_path / "ledger")])
