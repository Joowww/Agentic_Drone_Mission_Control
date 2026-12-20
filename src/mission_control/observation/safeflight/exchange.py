"""Local file exchange of mission snapshots with SafeFlight (``tfg.safeflight-exchange/1``).

Not a new API: the file is the ``safeflight.supervisor-view/2`` snapshot with its ``tfg.safeflight-mission/1``
extension (safeflight_mission). This module only fixes HOW it is handed over:

  <exchange dir>/current.json      the one document SafeFlight reads; replaced atomically, never edited in place
  <exchange dir>/.current.json.*   temporaries of the writer; a reader never opens a name starting with '.'

The exchange directory is explicit (``--exchange-dir`` or ``TFG_SAFEFLIGHT_EXCHANGE_DIR``) and must already exist:
no Windows or WSL path is assumed. Each document carries ``exchange``: its content SHA-256 over the canonical JSON of
everything else, so a truncated, partially copied or edited file is rejected, plus explicit labels that the content
is a historical record or planning state, never live telemetry, and grants no authority. The hash detects corruption
and accidental edits; it is not a signature (anyone who can write the directory can write a consistent file).

Access: current.json is created owner-only (0600) unless the operator explicitly widens it with ``--file-access``
(``group`` = 0640, ``everyone`` = 0644) or ``TFG_SAFEFLIGHT_EXCHANGE_ACCESS``, for a reader running as another account.
The mode actually on disk is reported: on Windows-mounted folders (/mnt/c, DrvFs) mode bits are not enforced and the
folder's Windows ACLs decide who can read.

Publishing writes a temporary in the same directory, flushes it to disk, validates the bytes as a reader would,
then replaces current.json in one rename. A snapshot older than the one already published is refused: timestamps are
the evidence's own and are never moved forward to look recent. Receiving a snapshot triggers nothing.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

from mission_control.observation.safeflight import mission as sm

SCHEMA = "tfg.safeflight-exchange/1"
CURRENT = "current.json"
ENV = "TFG_SAFEFLIGHT_EXCHANGE_DIR"
ACCESS_ENV = "TFG_SAFEFLIGHT_EXCHANGE_ACCESS"
FILE_ACCESS = {"owner": 0o600, "group": 0o640, "everyone": 0o644}
DEFAULT_ACCESS = "owner"
MAX_BYTES = 4 * 1024 * 1024
EXCHANGE_KEYS = {"schema", "content_sha256", "content", "live_telemetry", "authority"}


class ExchangeRejected(ValueError):
    pass


def canonical(document: dict) -> bytes:
    """The bytes the content hash covers: the document without ``exchange``, sorted keys, no whitespace."""
    body = {k: v for k, v in document.items() if k != "exchange"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def seal(snapshot: dict) -> dict:
    """Validate a snapshot with the reference reader and add the exchange block. Never changes the evidence."""
    sm.read(snapshot)
    document = copy.deepcopy({k: v for k, v in snapshot.items() if k != "exchange"})
    run_verified = (document["mission"]["run_verification"] or {}).get("status") == "VERIFIED"
    document["exchange"] = {
        "schema": SCHEMA, "content_sha256": hashlib.sha256(canonical(document)).hexdigest(),
        "content": "HISTORICAL_RECORD" if document["mission"]["run_verification"] is not None else "PLANNING_STATE",
        "live_telemetry": False, "authority": "NONE"}
    if document["mission"]["run_verification"] is not None and not run_verified:
        document["exchange"]["content"] = "HISTORICAL_RECORD_NOT_VERIFIED"
    return document


def document_bytes(document: dict) -> bytes:
    """The exact bytes of current.json for a sealed document (deterministic: same evidence, same file)."""
    return (json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n").encode()


def parse(data: bytes, *, now=None) -> tuple[dict, dict]:
    """(document, reader view) from the exact bytes of a file, or ExchangeRejected. What SafeFlight must do too."""
    if len(data) > MAX_BYTES:
        raise ExchangeRejected("FILE_TOO_LARGE")
    try:
        document = json.loads(data.decode("utf-8"), parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ExchangeRejected(f"NOT_COMPLETE_JSON: {str(exc)[:120]}") from None
    if not isinstance(document, dict):
        raise ExchangeRejected("NOT_A_DOCUMENT")
    ex = document.get("exchange")
    if not isinstance(ex, dict) or ex.get("schema") != SCHEMA:
        raise ExchangeRejected(f"EXCHANGE_SCHEMA_NOT_SUPPORTED: {ex.get('schema') if isinstance(ex, dict) else None!r}")
    if set(ex) != EXCHANGE_KEYS:
        raise ExchangeRejected(f"EXCHANGE_FIELDS: {sorted(set(ex) ^ EXCHANGE_KEYS)}")
    if ex["live_telemetry"] is not False or ex["authority"] != "NONE":
        raise ExchangeRejected("EXCHANGE_CLAIMS_LIVE_DATA_OR_AUTHORITY")
    if hashlib.sha256(canonical(document)).hexdigest() != ex["content_sha256"]:
        raise ExchangeRejected("CONTENT_HASH_MISMATCH: altered or incomplete document")
    try:
        view = sm.read(document, now=now)
    except sm.SnapshotRejected as exc:
        raise ExchangeRejected(f"SNAPSHOT_REJECTED: {exc}") from None
    expected = sealed_content(document)
    if ex["content"] != expected:
        raise ExchangeRejected(f"CONTENT_LABEL: {ex['content']!r} for {expected!r}")
    return document, view


def sealed_content(document: dict) -> str:
    rv = document["mission"]["run_verification"]
    if rv is None:
        return "PLANNING_STATE"
    return "HISTORICAL_RECORD" if rv.get("status") == "VERIFIED" else "HISTORICAL_RECORD_NOT_VERIFIED"


def exchange_dir(value: str | os.PathLike | None) -> Path:
    """The explicit exchange directory: the argument, else the environment variable. It must exist."""
    raw = value if value is not None else os.environ.get(ENV)
    if not raw:
        raise ExchangeRejected(f"EXCHANGE_DIR_NOT_CONFIGURED: pass --exchange-dir or set {ENV}")
    path = Path(raw)
    if not path.is_dir():
        raise ExchangeRejected(f"EXCHANGE_DIR_MISSING: {path} (create it explicitly; it is never created here)")
    return path


def file_mode(access: str | None) -> int:
    """The mode of current.json for an access level (the argument, else the environment, else owner-only)."""
    name = access if access is not None else (os.environ.get(ACCESS_ENV) or DEFAULT_ACCESS)
    if name not in FILE_ACCESS:
        raise ExchangeRejected(f"FILE_ACCESS_NOT_SUPPORTED: {name!r} (one of {sorted(FILE_ACCESS)})")
    return FILE_ACCESS[name]


def _mode_report(path: Path, wanted: int) -> dict:
    actual = path.stat().st_mode & 0o777
    return {"file_mode": f"{actual:04o}", "requested_mode": f"{wanted:04o}", "mode_enforced": actual == wanted}


def read_current(directory, *, now=None) -> tuple[dict, dict]:
    """Reference consumer: read <dir>/current.json once and validate it."""
    path = Path(directory) / CURRENT
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        raise ExchangeRejected("NOTHING_PUBLISHED") from None
    return parse(data, now=now)


def _replace_atomically(directory: Path, data: bytes, mode: int = FILE_ACCESS[DEFAULT_ACCESS], *,
                        name: str = CURRENT, validate=None) -> None:
    """Temporary in the same directory, fsync, mode, validation of the bytes on disk, one rename onto ``name``."""
    validate = parse if validate is None else validate
    fd, tmp = tempfile.mkstemp(prefix=f".{name}.", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(tmp, mode)                  # owner-only unless the operator widened it; never writable by others
        validate(Path(tmp).read_bytes())     # the bytes on disk, exactly as a reader will see them
        os.replace(tmp, directory / name)
        try:
            dfd = os.open(directory, os.O_RDONLY)
        except OSError:
            dfd = None                       # directories cannot be opened on some filesystems; the rename stands
        if dfd is not None:
            try:
                os.fsync(dfd)
            except OSError:
                pass
            finally:
                os.close(dfd)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def publish(directory, snapshot: dict, *, access: str | None = None) -> dict:
    """Seal and publish one snapshot as <dir>/current.json. Returns what happened; raises ExchangeRejected."""
    directory = exchange_dir(directory)
    mode = file_mode(access)
    try:
        document = seal(snapshot)
    except sm.SnapshotRejected as exc:
        raise ExchangeRejected(f"SNAPSHOT_REJECTED: {exc}") from None
    data = document_bytes(document)
    previous = None
    if (directory / CURRENT).exists():
        try:
            previous, _ = read_current(directory)
        except ExchangeRejected:
            previous = None                  # an unreadable current file is replaced by a valid one
    if previous is not None:
        if previous["exchange"]["content_sha256"] == document["exchange"]["content_sha256"]:
            if (directory / CURRENT).stat().st_mode & 0o777 != mode:
                os.chmod(directory / CURRENT, mode)   # same bytes, access changed explicitly by the operator
            return {"status": "UNCHANGED", "path": str(directory / CURRENT),
                    "content_sha256": document["exchange"]["content_sha256"],
                    **_mode_report(directory / CURRENT, mode)}
        if sm._when(document["timestamp"]) <= sm._when(previous["timestamp"]):
            raise ExchangeRejected(f"OLDER_THAN_PUBLISHED: {document['timestamp']} <= {previous['timestamp']} "
                                   "(timestamps are evidence times and are never moved forward)")
    _replace_atomically(directory, data, mode)
    return {"status": "PUBLISHED", "path": str(directory / CURRENT), "run_id": document["run_id"],
            "timestamp": document["timestamp"], "mission_state": document["mission"]["state"],
            "content": document["exchange"]["content"], "content_sha256": document["exchange"]["content_sha256"],
            "file_sha256": hashlib.sha256(data).hexdigest(), **_mode_report(directory / CURRENT, mode)}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m mission_control.observation.safeflight.exchange")
    sub = p.add_subparsers(dest="cmd", required=True)
    pub = sub.add_parser("publish", help="export a mission snapshot and publish it as <exchange dir>/current.json")
    pub.add_argument("--exchange-dir", help=f"existing directory SafeFlight reads (or {ENV})")
    pub.add_argument("--mission", required=True)
    pub.add_argument("--execution")
    pub.add_argument("--approvals")
    pub.add_argument("--runs-root")
    pub.add_argument("--run")
    pub.add_argument("--telemetry")
    pub.add_argument("--file-access", choices=sorted(FILE_ACCESS),
                     help=f"who may read current.json: owner (0600, default), group (0640), everyone (0644); or {ACCESS_ENV}")
    rd = sub.add_parser("read", help="validate <exchange dir>/current.json as SafeFlight must")
    rd.add_argument("--exchange-dir")
    args = p.parse_args(argv)
    try:
        if args.cmd == "publish":
            snap = sm.export(args.mission, execution_id=args.execution, approvals=args.approvals,
                             runs_root=args.runs_root, run_dir=args.run, telemetry=args.telemetry)
            out = publish(args.exchange_dir, snap, access=args.file_access)
        else:
            document, view = read_current(exchange_dir(args.exchange_dir))
            out = {"status": "VALID", "exchange": document["exchange"], "view": view}
    except (ExchangeRejected, sm.ExportRefused) as exc:
        print(json.dumps({"status": "REFUSED", "reason": str(exc)}, indent=2))
        return 3
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
