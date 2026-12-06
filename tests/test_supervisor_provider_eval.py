"""Offline tests of the provider probe/benchmark (AIDA mocked: no credential on this machine). No network."""
from __future__ import annotations

import json

import pytest

from mission_control.planning.inference import model_adapters as m
from multiagent.supervisor import provider_eval as pe
from mission_control.planning.inference import providers as pv

SECRET = "s3cr3t-token-value"


def env(tmp_path, **extra):
    key = tmp_path / "aida_token"; key.write_text(SECRET); key.chmod(0o600)
    return {"AIDA_TOKEN_FILE": str(key), "AIDA_BASE_URL": "https://aida.example.test", **extra}


def fake(models_reply=None, chat_reply=None, fail=None):
    seen = []

    def transport(method, url, headers, body, timeout):
        seen.append((method, url, headers.get("Authorization")))
        if fail:
            raise fail
        if url.endswith("/v1/models"):
            return 200, json.dumps(models_reply or {"data": [{"id": "qwen", "max_model_len": 131072}]}).encode()
        return 200, json.dumps(chat_reply or {"choices": [{"message": {"tool_calls": [
            {"type": "function", "function": {"name": "supervisor_registry", "arguments": "{}"}}]}}],
            "usage": {"total_tokens": 42}}).encode()
    transport.seen = seen
    return transport


def test_aida_alias_selects_aida_qwen(tmp_path):
    client = pv.ProviderClient.from_env(env(tmp_path, TFG_LLM_PROVIDER="aida"))
    assert [s.name for s in client.chain] == ["aida-qwen"]


def test_probe_reports_models_context_and_structured_tool_calls_without_leaking_the_secret(tmp_path):
    t = fake()
    out = pe.probe("aida", environ=env(tmp_path), transport=t)
    assert out["status"] == "REACHABLE" and out["models"] == ["qwen"] and out["context_length"] == 131072
    assert out["context_ok_64k"] is True and out["tool_calls"] == "STRUCTURED" and out["usage"]["total_tokens"] == 42
    assert all(h == f"Bearer {SECRET}" for _, _, h in t.seen)          # sent only in the header
    assert SECRET not in json.dumps(out)                                  # never in the record


def test_probe_text_only_tool_reply_and_unknown_context(tmp_path):
    t = fake({"data": [{"id": "qwen"}]}, {"choices": [{"message": {"content": "I would call it"}}]})
    out = pe.probe("aida", environ=env(tmp_path, AIDA_QWEN_MODEL="qwen"), transport=t)
    assert out["tool_calls"] == "TEXT_ONLY" and out["context_length"] is None and out["context_ok_64k"] == "UNKNOWN"


def test_probe_refuses_without_credential_and_never_calls():
    t = fake()
    out = pe.probe("aida", environ={"AIDA_BASE_URL": "https://aida.example.test"}, transport=t)
    assert out["status"] == "REFUSED_BY_POLICY" and not t.seen
    assert any("CREDENTIAL_NOT_SET" in p for p in out["transport"]["problems"])


def test_probe_refuses_credential_over_plain_http(tmp_path):
    t = fake()
    out = pe.probe("aida", environ=env(tmp_path, AIDA_BASE_URL="http://aida.example.test"), transport=t)
    assert out["status"] == "REFUSED_BY_POLICY" and not t.seen


def test_probe_classifies_timeouts(tmp_path):
    out = pe.probe("aida", environ=env(tmp_path), transport=fake(fail=TimeoutError("slow")))
    assert out["tool_calls"] == "ERROR" and {e["step"] for e in out["errors"]} == {"models", "tool_call"}


class FakeClient:
    def __init__(self, replies):
        self.replies, self.records = list(replies), []

    def complete(self, messages, **kw):
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            self.records.append({"error_class": "TIMEOUT"}); raise reply
        rec = {"provider": "aida-qwen", "model": "qwen", "usage": {"total_tokens": 10}, "error_class": None}
        self.records.append(rec)
        return m.ModelResponse(reply, 0.1, "aida-qwen", "qwen", "MODEL_OUTPUT", {"total_tokens": 10}), rec


def test_benchmark_scores_fields_latency_tokens_and_errors(tmp_path):
    good = json.dumps({"drones_requested": 2, "rovers_requested": 1, "aerial_sectors": 2, "ground_point_count": 3,
                       "return_to_start": True})
    replies = [good, m.AdapterUnavailable("aida: TimeoutError"), json.dumps({"drones_requested": 0, "rovers_requested": 1,
                                                                             "ground_point_count": 3})]
    clients = iter(FakeClient([r]) for r in replies)
    bench = pe.benchmark(["aida"], environ=env(tmp_path), client_factory=lambda e: next(clients))
    s = bench["summary"]["aida-qwen"]
    assert s["cases"] == 3 and s["answered"] == 2 and s["availability"] == round(2 / 3, 3)
    assert bench["rows"][0]["score"]["ratio"] == 1.0 and bench["rows"][2]["score"]["correct"] == 2
    assert s["tokens"] == 20 and "NO_MODEL_INTENT" in s["errors"] or s["errors"]
    assert "| aida-qwen | 3 | 2 |" in pe.markdown(bench)


def test_benchmark_records_policy_refusal_per_provider():
    bench = pe.benchmark(["aida"], environ={"AIDA_BASE_URL": "https://aida.example.test"})
    assert {r["status"] for r in bench["rows"]} == {"REFUSED_BY_POLICY"} and bench["summary"]["aida-qwen"]["answered"] == 0
