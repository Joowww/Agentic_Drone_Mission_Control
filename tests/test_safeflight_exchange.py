"""Local file exchange of mission snapshots (mission_control.observation.safeflight.exchange, tfg.safeflight-exchange/1)."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading

import pytest

from mission_control.observation.safeflight import exchange as sx
from mission_control.observation.safeflight import mission as sm
from tests import test_safeflight_mission_snapshot as base

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = base.FIXTURES / "exchange"


def planned():
    return sm.export(base.MISSION)


def completed():
    return base.completed()


def raw(directory):
    return (Path(directory) / sx.CURRENT).read_bytes()


# ------------------------------------------------------------------ producer

def test_publish_planned_then_completed(tmp_path):
    out = sx.publish(tmp_path, planned())
    assert out["status"] == "PUBLISHED" and out["mission_state"] == "PLANNED" and out["content"] == "PLANNING_STATE"
    document, view = sx.read_current(tmp_path)
    assert view["state"] == "PLANNED" and document["exchange"]["live_telemetry"] is False
    out = sx.publish(tmp_path, completed())
    assert out["mission_state"] == "COMPLETED" and out["content"] == "HISTORICAL_RECORD"
    document, view = sx.read_current(tmp_path)
    assert view["state"] == "COMPLETED" and document["exchange"]["authority"] == "NONE"
    assert [p.name for p in tmp_path.iterdir()] == [sx.CURRENT]          # no temporaries left behind
    assert oct((tmp_path / sx.CURRENT).stat().st_mode & 0o777) == "0o600"          # owner-only by default
    assert out["file_mode"] == "0600" and out["mode_enforced"] is True


def test_evidence_is_published_unchanged(tmp_path):
    snap = completed()
    sx.publish(tmp_path, snap)
    document, _ = sx.read_current(tmp_path)
    assert {k: v for k, v in document.items() if k != "exchange"} == snap
    assert document["timestamp"] == "2026-11-28T14:45:20.583403Z"         # the evidence time, not the export time


def test_republishing_is_a_no_op_and_older_is_refused(tmp_path):
    sx.publish(tmp_path, completed())
    before = (raw(tmp_path), (tmp_path / sx.CURRENT).stat().st_mtime_ns)
    assert sx.publish(tmp_path, completed())["status"] == "UNCHANGED"
    assert (raw(tmp_path), (tmp_path / sx.CURRENT).stat().st_mtime_ns) == before
    with pytest.raises(sx.ExchangeRejected, match="OLDER_THAN_PUBLISHED"):
        sx.publish(tmp_path, planned())
    assert raw(tmp_path) == before[0]


def test_invalid_snapshots_are_never_published(tmp_path):
    bad = copy.deepcopy(completed())
    bad["mission"]["data_kind"] = "SIMULATED_ADAPTER"
    with pytest.raises(sx.ExchangeRejected, match="COMPLETION_DATA_KIND"):
        sx.publish(tmp_path, bad)
    assert not (tmp_path / sx.CURRENT).exists()


def test_exchange_dir_is_explicit_and_never_created(tmp_path, monkeypatch):
    monkeypatch.delenv(sx.ENV, raising=False)
    with pytest.raises(sx.ExchangeRejected, match="NOT_CONFIGURED"):
        sx.publish(None, planned())
    with pytest.raises(sx.ExchangeRejected, match="EXCHANGE_DIR_MISSING"):
        sx.publish(tmp_path / "missing", planned())
    assert not (tmp_path / "missing").exists()
    monkeypatch.setenv(sx.ENV, str(tmp_path))
    assert sx.publish(None, planned())["status"] == "PUBLISHED"


def test_a_corrupt_current_file_is_replaced_by_a_valid_one(tmp_path):
    (tmp_path / sx.CURRENT).write_text('{"schema": "safeflight.supervisor-view/2", ')
    assert sx.publish(tmp_path, planned())["status"] == "PUBLISHED"
    assert sx.read_current(tmp_path)[1]["state"] == "PLANNED"


@pytest.mark.parametrize("access, mode", [("owner", 0o600), ("group", 0o640), ("everyone", 0o644)])
def test_access_is_explicit(tmp_path, access, mode):
    out = sx.publish(tmp_path, planned(), access=access)
    assert (tmp_path / sx.CURRENT).stat().st_mode & 0o777 == mode and out["file_mode"] == f"{mode:04o}"


def test_access_from_environment_and_invalid_values(tmp_path, monkeypatch):
    monkeypatch.setenv(sx.ACCESS_ENV, "group")
    sx.publish(tmp_path, planned())
    assert (tmp_path / sx.CURRENT).stat().st_mode & 0o777 == 0o640
    monkeypatch.setenv(sx.ACCESS_ENV, "world-writable")
    with pytest.raises(sx.ExchangeRejected, match="FILE_ACCESS_NOT_SUPPORTED"):
        sx.publish(tmp_path, completed())
    assert sx.read_current(tmp_path)[1]["state"] == "PLANNED"                # nothing replaced


def test_changing_access_of_unchanged_content_rewrites_only_the_mode(tmp_path):
    sx.publish(tmp_path, planned())
    data = raw(tmp_path)
    out = sx.publish(tmp_path, planned(), access="everyone")
    assert out["status"] == "UNCHANGED" and out["file_mode"] == "0644" and raw(tmp_path) == data
    assert sx.publish(tmp_path, planned())["file_mode"] == "0600"


def test_mode_not_enforced_by_the_filesystem_is_reported(tmp_path, monkeypatch):
    """On Windows folders mounted in WSL (DrvFs) chmod is ignored: the result says so instead of claiming the mode."""
    monkeypatch.setattr(os, "chmod", lambda *a, **k: None)
    out = sx.publish(tmp_path, planned(), access="everyone")
    assert out["mode_enforced"] is False and out["requested_mode"] == "0644" and out["file_mode"] == "0600"


# ------------------------------------------------------------------ consumer side: integrity

def test_truncated_or_altered_files_are_rejected(tmp_path):
    sx.publish(tmp_path, completed())
    data = raw(tmp_path)
    for cut in (1, len(data) // 2, len(data) - 3):
        with pytest.raises(sx.ExchangeRejected, match="NOT_COMPLETE_JSON|CONTENT_HASH"):
            sx.parse(data[:cut])
    doc = json.loads(data)
    doc["mission"]["vehicles"][0]["sysid"] = 9                           # an edit that keeps valid JSON
    with pytest.raises(sx.ExchangeRejected, match="CONTENT_HASH_MISMATCH"):
        sx.parse(json.dumps(doc).encode())
    (tmp_path / "empty").mkdir()
    with pytest.raises(sx.ExchangeRejected, match="NOTHING_PUBLISHED"):
        sx.read_current(tmp_path / "empty")


def _resealed(document):
    document["exchange"]["content_sha256"] = hashlib.sha256(sx.canonical(document)).hexdigest()
    return json.dumps(document).encode()


@pytest.mark.parametrize("change, reason", [
    (lambda d: d["exchange"].update(schema="tfg.safeflight-exchange/2"), "EXCHANGE_SCHEMA_NOT_SUPPORTED"),
    (lambda d: d.pop("exchange"), "EXCHANGE_SCHEMA_NOT_SUPPORTED"),
    (lambda d: d["exchange"].update(live_telemetry=True), "EXCHANGE_CLAIMS_LIVE_DATA_OR_AUTHORITY"),
    (lambda d: d["exchange"].update(authority="START"), "EXCHANGE_CLAIMS_LIVE_DATA_OR_AUTHORITY"),
    (lambda d: d["exchange"].update(content="PLANNING_STATE"), "CONTENT_LABEL"),
    (lambda d: d["exchange"].update(extra=1), "EXCHANGE_FIELDS"),
    (lambda d: d["mission"].update(schema="tfg.safeflight-mission/2"), "MISSION_SCHEMA_NOT_SUPPORTED"),
    (lambda d: [v.update(state="APPROVED") for v in d["mission"]["vehicles"] + d["vehicles"]]
     and d["mission"].update(state="APPROVED"), "AMBIGUOUS_APPROVAL|STATE"),
])
def test_consistently_resealed_but_invalid_documents_are_rejected(tmp_path, change, reason):
    """Even with a matching hash (anyone who can write the directory), the contract rules still apply."""
    sx.publish(tmp_path, completed())
    doc = json.loads(raw(tmp_path))
    change(doc)
    data = _resealed(doc) if "exchange" in doc and doc["exchange"].get("schema") == sx.SCHEMA \
        and set(doc["exchange"]) == sx.EXCHANGE_KEYS else json.dumps(doc).encode()
    with pytest.raises(sx.ExchangeRejected, match=reason):
        sx.parse(data)


def test_non_finite_numbers_are_rejected():
    with pytest.raises(sx.ExchangeRejected, match="NOT_COMPLETE_JSON"):
        sx.parse(b'{"schema": "x", "v": NaN}')
    with pytest.raises(sx.ExchangeRejected, match="FILE_TOO_LARGE"):
        sx.parse(b" " * (sx.MAX_BYTES + 1))


def test_readers_never_see_a_partial_document_while_publishing(tmp_path):
    """A reader polling current.json during many replacements always gets a complete, valid document."""
    docs = [sx.document_bytes(sx.seal(s)) for s in (planned(), completed())]
    sx._replace_atomically(tmp_path, docs[0])
    stop, seen, errors = threading.Event(), set(), []

    def poll():
        while not stop.is_set():
            try:
                seen.add(sx.read_current(tmp_path)[1]["state"])
            except Exception as exc:   # noqa: BLE001 - any failure is the finding
                errors.append(repr(exc))
    reader = threading.Thread(target=poll)
    reader.start()
    for i in range(200):
        sx._replace_atomically(tmp_path, docs[i % 2])
    stop.set()
    reader.join()
    assert errors == [] and seen <= {"PLANNED", "COMPLETED"} and seen
    assert sorted(p.name for p in tmp_path.iterdir()) == [sx.CURRENT]


# ------------------------------------------------------------------ the actual SafeFlight consumer, across processes

def test_cross_process_publish_and_pinned_consumer(tmp_path):
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    cmd = [sys.executable, "-m", "mission_control.observation.safeflight.exchange", "publish", "--exchange-dir", str(tmp_path),
           "--mission", str(base.MISSION)]
    first = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
    assert first.returncode == 0, first.stdout + first.stderr
    a = base.adapter(base.completed()["timestamp"])
    document = json.loads(raw(tmp_path))
    a.ingest(document)
    assert a.external_view("drone_01")["state"] == "PLANNED"
    second = subprocess.run(cmd + ["--run", str(base.RUN), "--approvals", str(base.FLIGHT / "approvals")], cwd=ROOT,
                            env=env, capture_output=True, text=True, timeout=300)
    assert second.returncode == 0, second.stdout + second.stderr
    document = json.loads(raw(tmp_path))
    a.ingest(document)
    for vid in ("drone_01", "drone_02", "rover"):
        view = a.external_view(vid)
        assert view["state"] == "COMPLETED" and view["source"] == "EXTERNAL_READ_ONLY"
        assert view["authenticated_live_telemetry"] is False
    # the consumer's local fleet (sessions, SYSIDs) is untouched by the external snapshot
    assert a.fleet.vehicles == {"drone_01": None, "drone_02": None}
    older = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
    assert older.returncode == 3 and "OLDER_THAN_PUBLISHED" in older.stdout


def test_cli_read(tmp_path, capsys):
    assert sx.main(["read", "--exchange-dir", str(tmp_path)]) == 3
    assert "NOTHING_PUBLISHED" in capsys.readouterr().out
    sx.publish(tmp_path, completed())
    assert sx.main(["read", "--exchange-dir", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)["view"]["state"] == "COMPLETED"


# ------------------------------------------------------------------ fixtures for the SafeFlight side

def test_committed_exchange_fixtures_are_reproducible_and_valid():
    index = json.loads((FIXTURES / "index.json").read_bytes())
    regenerated = {"planned/current.json": planned(), "completed/current.json": completed()}
    for name, expect in index["fixtures"].items():
        data = (FIXTURES / name).read_bytes()
        if expect["reader"] == "ACCEPT":
            document, view = sx.parse(data)
            assert view["state"] == expect["state"], name
            if name in regenerated:
                assert data == sx.document_bytes(sx.seal(regenerated[name])), name
        else:
            with pytest.raises(sx.ExchangeRejected, match=expect["reason"]):
                sx.parse(data)


# ------------------------------------------------------------------ no authority flows back from a file

def test_an_exchanged_approved_snapshot_is_not_an_approval(tmp_path):
    """A document saying APPROVED (TEST-key fixture), even well formed and sealed, is refused by the start gate
    exactly like no approval, and no module other than the exchange itself reads the exchange directory."""
    from mission_control.execution import coordinator as mv
    snap = json.loads((base.FIXTURES / "approved_test_key.json").read_bytes())
    sx.publish(tmp_path, snap)
    document, view = sx.read_current(tmp_path)
    assert view["state"] == "APPROVED" and document["exchange"]["authority"] == "NONE"
    man = json.loads((base.MISSION / "manifest.json").read_bytes())
    for v in document["mission"]["vehicles"]:
        for candidate in (v["authorization"], v, document):
            problems = mv.check_approval(candidate, mission_id=man["mission_id"], vehicle_id=v["vehicle_id"],
                                         plan_sha256=v["plan"]["sha256"], execution_id=document["mission"]["execution_id"],
                                         manifest=man, backend="REAL_SITL")
            assert problems, candidate
    exchange = ROOT / "src/mission_control/observation/safeflight/exchange.py"
    users = re.compile(r"observation\.safeflight\.exchange|observation\.safeflight import exchange")
    importers = {p.name: p.read_text(encoding="utf-8") for p in [*(ROOT / "multiagent").rglob("*.py"),
                                                                *(ROOT / "src/mission_control").rglob("*.py")]
                 if users.search(p.read_text(encoding="utf-8")) and p not in (exchange, ROOT / "src/mission_control/interfaces/cli/main.py")}
    # (interfaces/cli/main.py only names the module for the mission-control safeflight subcommand)
    # the other users are the observation publisher (writes observation.json, never reads current.json) and the
    # recorded-flight replay, which publishes the historical mission document and reads current.json only in its
    # read-only diagnosis; neither reaches approvals, holds or the executor (tests/test_observation_replay.py)
    assert set(importers) <= {"live.py", "replay.py"}  # observation/live.py and observation/replay.py
    assert not re.search(r"\bsx\.(read_current|parse|publish)\(|\bCURRENT\b", importers["live.py"])
    replay = importers.get("replay.py", "")
    assert "sx.read_current(" not in replay
    inspect_src = replay.split("def inspect(", 1)[1].split("\n# ---", 1)[0] if replay else ""
    assert replay.count("sx.parse(") == inspect_src.count("sx.parse(")

