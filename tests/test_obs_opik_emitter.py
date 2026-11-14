"""Opik emitter (observability/obs/opik_emitter.py): dry run only; every refusal named; never a connection."""
import json
from pathlib import Path
import socket

import pytest

from observability.obs import opik_emitter as E, perception_chain

SDK_PYTHON = Path("/home/joelm/TFG/External_Integrations_Work/.venv-sdk/bin/python")
DEST = E.Destination("https://opik.example.invalid/api", "tfg-workspace", "tfg-offline-demo")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("a connection was attempted")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    out = tmp_path_factory.mktemp("chain")
    assert perception_chain.main(["--out", str(out)]) == 0
    return out


def _prepare(run, tmp_path, dest=DEST, allowed=None, name="p"):
    return E.prepare([run], dest, out=tmp_path / name, ledger=tmp_path / "ledger.jsonl", allowed=allowed)


def test_dry_run_writes_the_exact_payload_hashes_and_ledger(run, tmp_path):
    m = _prepare(run, tmp_path)
    assert m["mode"] == "DRY_RUN" and m["real_send_enabled"] is False and m["connections_opened"] == 0
    assert m["item_counts"]["traces"] == 8 and m["sensitive_findings"] == []
    assert m["would_refuse"] == ["ENDPOINT_NOT_ALLOWED", "REAL_SEND_DISABLED"]
    for kind, sha in m["batch_sha256"].items():
        raw = (tmp_path / "p" / f"payload_{kind}.json").read_bytes().rstrip(b"\n")
        assert __import__("hashlib").sha256(raw).hexdigest() == sha
    ledger = [json.loads(l) for l in (tmp_path / "ledger.jsonl").read_text().splitlines()]
    assert ledger[-1]["status"] == "WOULD_SEND" and ledger[-1]["content_sha256"] == m["content_sha256"]
    again = _prepare(run, tmp_path, name="q")
    assert again["already_prepared"] is True and again["content_sha256"] == m["content_sha256"]
    with pytest.raises(SystemExit, match="new or empty"):
        _prepare(run, tmp_path)


def test_destination_rules():
    assert E.check_destination(E.Destination("http://opik.example.invalid", "w", "p"), {"http://opik.example.invalid"}) \
        == ["ENDPOINT_NOT_HTTPS"]
    assert E.check_destination(DEST) == ["ENDPOINT_NOT_ALLOWED"]          # nothing is allowed by default
    assert E.ALLOWED_ENDPOINTS == frozenset() and E.REAL_SEND_ENABLED is False
    assert E.check_destination(E.Destination(DEST.endpoint, "", "p"), {DEST.endpoint}) == ["DESTINATION_INCOMPLETE"]


def test_sensitive_data_is_found_and_never_echoed():
    secret = "sk-" + "A" * 24
    body = {"metadata": {"note": "contact someone@example.org", "k": secret, "path": "/home/someone/x",
                         "api_key": "abc123"}, "auth": "Bearer " + "b" * 20}
    kinds = {f["kind"] for f in E.scan_sensitive(body)}
    assert {"EMAIL", "PROVIDER_KEY", "PERSONAL_PATH", "API_KEY_FIELD", "BEARER_TOKEN"} <= kinds
    assert secret not in json.dumps(E.scan_sensitive(body))


def test_send_checks_everything_and_then_refuses(run, tmp_path):
    m = _prepare(run, tmp_path)
    good = {"destination": DEST.key, "content_sha256": m["content_sha256"], "batch_sha256": m["batch_sha256"]}
    calls = []
    transport = lambda *a, **k: calls.append(a)  # noqa: E731
    cases = [(None, None, "NO_AUTHORIZATION"),
             ({**good, "destination": "https://other|w|p"}, None, "AUTHORIZATION_DESTINATION_MISMATCH"),
             ({**good, "content_sha256": "0" * 64}, None, "AUTHORIZATION_CONTENT_MISMATCH"),
             (good, None, "ENDPOINT_NOT_ALLOWED"),
             (good, {DEST.endpoint}, "REAL_SEND_DISABLED")]
    for auth, allowed, code in cases:
        with pytest.raises(E.EmitRefused) as info:
            E.send(m, auth, ledger=tmp_path / "ledger.jsonl", transport=transport, allowed=allowed)
        assert info.value.code == code
    with (tmp_path / "ledger.jsonl").open("a") as f:
        f.write(json.dumps({"status": "SENT", "content_sha256": m["content_sha256"]}) + "\n")
    with pytest.raises(E.EmitRefused) as info:
        E.send(m, good, ledger=tmp_path / "ledger.jsonl", transport=transport, allowed={DEST.endpoint})
    assert info.value.code == "DUPLICATE" and calls == []


def test_sensitive_payload_blocks_the_send(run, tmp_path):
    m = _prepare(run, tmp_path)
    m = {**m, "sensitive_findings": [{"kind": "EMAIL", "at": 0, "excerpt": "x"}]}
    good = {"destination": DEST.key, "content_sha256": m["content_sha256"], "batch_sha256": m["batch_sha256"]}
    with pytest.raises(E.EmitRefused) as info:
        E.send(m, good, ledger=tmp_path / "ledger.jsonl", allowed={DEST.endpoint})
    assert info.value.code == "SENSITIVE_DATA"


@pytest.mark.skipif(not SDK_PYTHON.is_file(), reason="isolated Opik SDK venv not available")
def test_payload_validates_against_the_official_sdk_models(run, tmp_path):
    m = E.prepare([run], DEST, out=tmp_path / "s", ledger=tmp_path / "l.jsonl", sdk_python=SDK_PYTHON)
    assert m["sdk_validation"]["status"] == "PASS" and m["sdk_validation"]["files"] == 8
    assert m["sdk_validation"]["errors"] == []
