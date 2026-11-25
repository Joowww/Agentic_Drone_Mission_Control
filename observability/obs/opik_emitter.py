"""Experimental Opik emitter for the offline demo evaluations. DRY-RUN ONLY: real sending is DISABLED in code.

    python -B -m observability.obs.opik_emitter --run <demo out> [--run ...] --endpoint <https url> \
        --workspace <w> --project <p> --out <new dir> [--sdk-python <isolated venv python>]

What it does (no credential is read, no connection is opened):
  serialize   collect the bodies of every opik_evaluation.json into one batch per kind
  validate    optionally run opik_sdk_validate.py with the ISOLATED SDK venv (subprocess, network refused)
  destination https only, and the endpoint must be in ALLOWED_ENDPOINTS (EMPTY: nothing is allowed until a later,
              explicit authorization adds one destination in a reviewed commit)
  review      write the exact payload that would be sent, per batch, with its SHA-256
  sensitive   scan for credentials, e-mail addresses, private keys, personal paths; any finding blocks
  ledger      a local JSONL of what was prepared (WOULD_SEND); content already recorded as SENT is a DUPLICATE
``send()`` checks authorization (bound to destination + content hashes), endpoint, duplicates and sensitive findings,
and then refuses with REAL_SEND_DISABLED regardless: ``REAL_SEND_ENABLED`` is False and the transport is never called.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import urlparse

REAL_SEND_ENABLED = False
ALLOWED_ENDPOINTS: frozenset = frozenset()
KINDS = {"traces": "traces", "spans": "spans", "feedback_scores": "scores", "dataset_items": "items",
         "experiment_items": "experiment_items"}
SENSITIVE = [
    ("EMAIL", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")),
    ("BEARER_TOKEN", re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/-]{12,}")),
    ("API_KEY_FIELD", re.compile(r"(?i)\"(api[_-]?key|apikey|secret|password|access[_-]?token)\"\s*:\s*\"[^\"]+\"")),
    ("PROVIDER_KEY", re.compile(r"\b(sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})\b")),
    ("PRIVATE_KEY", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("PERSONAL_PATH", re.compile(r"(/home/[A-Za-z0-9_.-]+/|[A-Za-z]:\\\\Users\\\\[^\\\\\"]+)")),
]


class EmitRefused(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}")
        self.code = code


@dataclass(frozen=True)
class Destination:
    endpoint: str
    workspace: str
    project: str

    @property
    def key(self) -> str:
        return f"{self.endpoint.rstrip('/')}|{self.workspace}|{self.project}"


def check_destination(dest: Destination, allowed=None) -> list[str]:
    allowed = ALLOWED_ENDPOINTS if allowed is None else allowed
    problems = []
    url = urlparse(dest.endpoint)
    if url.scheme != "https" or not url.hostname:
        problems.append("ENDPOINT_NOT_HTTPS")
    if dest.endpoint.rstrip("/") not in {e.rstrip("/") for e in allowed}:
        problems.append("ENDPOINT_NOT_ALLOWED")
    if not dest.workspace or not dest.project:
        problems.append("DESTINATION_INCOMPLETE")
    return problems


def collect(runs: list[Path]) -> dict:
    batches = {k: [] for k in KINDS}
    cases = []
    for run in runs:
        for path in sorted(Path(run).glob("*/opik_evaluation.json")):
            cases.append(f"{Path(run).name}/{path.parent.name}")
            bodies = json.loads(path.read_text())["bodies"]
            for kind, key in KINDS.items():
                body = bodies.get(kind)
                for batch in body if isinstance(body, list) else ([body] if body else []):
                    batches[kind].extend(batch.get(key, []))
    return {"cases": cases, "batches": batches}


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()


def scan_sensitive(obj) -> list[dict]:
    text = canonical(obj).decode()
    out = []
    for name, rx in SENSITIVE:
        for m in rx.finditer(text):
            out.append({"kind": name, "at": m.start(), "excerpt": m.group(0)[:6] + "…"})   # never echo the secret
    return out


def validate_sdk(runs: list[Path], sdk_python: Path | None) -> dict:
    if sdk_python is None or not Path(sdk_python).is_file():
        return {"status": "NOT_RUN", "reason": "isolated SDK interpreter not given or not found"}
    script = Path(__file__).with_name("opik_sdk_validate.py")
    proc = subprocess.run([str(sdk_python), "-I", "-B", str(script), *map(str, runs)], capture_output=True, text=True,
                          timeout=300, env={"PATH": "/usr/bin:/bin", "OPIK_TRACK_DISABLE": "true"})
    try:
        report = json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"status": "FAILED", "stderr": proc.stderr[-800:]}
    return {"status": "PASS" if proc.returncode == 0 else "FAIL", **report}


def _ledger(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()] if path.exists() else []


def prepare(runs: list[Path], dest: Destination, *, out: Path, ledger: Path, sdk_python: Path | None = None,
            allowed=None) -> dict:
    """Dry run: writes payload_<kind>.json + manifest.json in ``out`` and appends WOULD_SEND to ``ledger``."""
    if out.exists() and any(out.iterdir()):
        raise SystemExit("--out must be a new or empty directory (no evidence is overwritten)")
    out.mkdir(parents=True, exist_ok=True)
    data = collect(runs)
    batch_sha = {}
    for kind, items in data["batches"].items():
        raw = canonical(items)
        (out / f"payload_{kind}.json").write_bytes(raw + b"\n")
        batch_sha[kind] = hashlib.sha256(raw).hexdigest()
    content_sha = hashlib.sha256(canonical(batch_sha)).hexdigest()
    previous = _ledger(ledger)
    findings = scan_sensitive(data["batches"])
    problems = check_destination(dest, allowed)
    if findings:
        problems.append("SENSITIVE_DATA")
    if any(e["content_sha256"] == content_sha and e["status"] == "SENT" for e in previous):
        problems.append("DUPLICATE")
    manifest = {"schema": "tfg.opik-emitter/1", "mode": "DRY_RUN", "real_send_enabled": REAL_SEND_ENABLED,
                "destination": {"endpoint": dest.endpoint, "workspace": dest.workspace, "project": dest.project,
                                "key": dest.key},
                "cases": data["cases"], "item_counts": {k: len(v) for k, v in data["batches"].items()},
                "batch_sha256": batch_sha, "content_sha256": content_sha,
                "sensitive_findings": findings, "sdk_validation": validate_sdk(runs, sdk_python),
                "would_refuse": problems + ["REAL_SEND_DISABLED"],
                "already_prepared": any(e["content_sha256"] == content_sha for e in previous),
                "credentials_read": False, "connections_opened": 0,
                "prepared_at_utc": datetime.now(timezone.utc).isoformat()}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with ledger.open("a") as f:
        f.write(json.dumps({"status": "WOULD_SEND", "content_sha256": content_sha, "destination": dest.key,
                            "at_utc": manifest["prepared_at_utc"]}, sort_keys=True) + "\n")
    return manifest


def send(manifest: dict, authorization: dict | None, *, ledger: Path, transport=None, allowed=None) -> None:
    """Every check a real send would need, then REAL_SEND_DISABLED. ``transport`` is never called."""
    if not authorization:
        raise EmitRefused("NO_AUTHORIZATION", "an explicit authorization bound to destination and content is required")
    if authorization.get("destination") != manifest["destination"]["key"]:
        raise EmitRefused("AUTHORIZATION_DESTINATION_MISMATCH")
    if authorization.get("content_sha256") != manifest["content_sha256"] or \
            authorization.get("batch_sha256") != manifest["batch_sha256"]:
        raise EmitRefused("AUTHORIZATION_CONTENT_MISMATCH")
    dest = Destination(**{k: manifest["destination"][k] for k in ("endpoint", "workspace", "project")})
    problems = check_destination(dest, allowed)
    if problems:
        raise EmitRefused(problems[0])
    if manifest["sensitive_findings"]:
        raise EmitRefused("SENSITIVE_DATA", f"{len(manifest['sensitive_findings'])} finding(s)")
    if any(e["content_sha256"] == manifest["content_sha256"] and e["status"] == "SENT" for e in _ledger(ledger)):
        raise EmitRefused("DUPLICATE")
    if not REAL_SEND_ENABLED:
        raise EmitRefused("REAL_SEND_DISABLED", "real sending needs a later explicit authorization and a reviewed change")
    raise EmitRefused("REAL_SEND_DISABLED")  # unreachable while the constant is False; no transport code exists


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", type=Path, action="append", required=True)
    ap.add_argument("--endpoint", required=True)
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--project", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--ledger", type=Path)
    ap.add_argument("--sdk-python", type=Path)
    a = ap.parse_args(argv)
    m = prepare(a.run, Destination(a.endpoint, a.workspace, a.project), out=a.out,
                ledger=a.ledger or a.out.parent / "opik_emitter_ledger.jsonl", sdk_python=a.sdk_python)
    print(json.dumps({k: m[k] for k in ("mode", "item_counts", "content_sha256", "would_refuse", "already_prepared")}
                     | {"sdk": m["sdk_validation"]["status"], "sensitive": len(m["sensitive_findings"])}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
