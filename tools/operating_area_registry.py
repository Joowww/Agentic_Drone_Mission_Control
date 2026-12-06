"""Registry of AUTHORIZED operating areas: the only way an area becomes ACCREDITED for tools/operating_area.py.

Joel registers a real area later, with its provenance; this module never writes or derives coordinates:

    python -m tools.operating_area_registry register --site missions/sites/<real>.site.json \
        --declared-by "<name>" --source "<survey/authorization reference>" --evidence <file> [<file> ...]
    python -m tools.operating_area_registry verify --site missions/sites/<real>.site.json

``register`` refuses unless the site file itself already declares status, perimeter, geo reference and orientation as
VERIFIED_DECLARED and at least one evidence file (survey, authorization document) is given. It writes one exclusive
record ``<site_id>.v<version>.registration.json`` with the sha256 of the site file and of every evidence file.
``verify`` recomputes them: any change of the site or the evidence invalidates the accreditation (never silently).
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from mission_control.domain.site import Site

SCHEMA = "tfg.operating-area-registration/1"
DEFAULT_ROOT = Path(__file__).resolve().parents[1] / "missions" / "sites" / "registry"
VERIFIED = "VERIFIED_DECLARED"


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class Registry:
    def __init__(self, root: Path = DEFAULT_ROOT, site_root: Path | None = None):
        self.root = Path(root)
        self.site_root = Path(site_root) if site_root else Path(__file__).resolve().parents[1]

    def _record_path(self, site: Site) -> Path:
        return self.root / f"{site.site_id}.v{site.version}.registration.json"

    def register(self, site_path: Path, *, declared_by: str, source: str, evidence: list[Path]) -> dict:
        site_path = Path(site_path)
        site = Site.model_validate_json(site_path.read_text(encoding="utf-8"))
        problems = []
        if site.status != VERIFIED:
            problems.append(f"site status {site.status}")
        if site.operation_perimeter.verification != VERIFIED or not site.operation_perimeter.polygon:
            problems.append("operation perimeter not VERIFIED_DECLARED or missing")
        if site.geo_reference is None or site.geo_reference.verification != VERIFIED:
            problems.append("geo reference not VERIFIED_DECLARED")
        if site.local_frame.orientation_verification != VERIFIED or site.local_frame.y_axis_bearing_deg is None:
            problems.append("local frame orientation not VERIFIED_DECLARED")
        if not declared_by.strip() or not source.strip():
            problems.append("declared_by and source are required")
        if not evidence:
            problems.append("at least one evidence file (survey, authorization) is required")
        if problems:
            raise ValueError("cannot register an operating area: " + "; ".join(problems))
        record = {"schema": SCHEMA, "site_id": site.site_id, "site_version": site.version,
                  "site_path": str(site_path.resolve()), "site_sha256": _sha(site_path),
                  "declared_by": declared_by, "source": source,
                  "evidence": [{"path": str(Path(e).resolve()), "sha256": _sha(e)} for e in evidence],
                  "registered_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        self.root.mkdir(parents=True, exist_ok=True)
        with self._record_path(site).open("x", encoding="utf-8") as stream:   # one registration per site version
            json.dump(record, stream, indent=1, sort_keys=True)
        return record

    def verify(self, site: Site) -> dict:
        path = self._record_path(site)
        if not path.is_file():
            return {"valid": False, "reason": "not registered"}
        record = json.loads(path.read_text(encoding="utf-8"))
        problems = []
        site_file = Path(record["site_path"])
        if not site_file.is_file() or _sha(site_file) != record["site_sha256"]:
            problems.append("registered site file missing or changed")
        elif Site.model_validate_json(site_file.read_text(encoding="utf-8")) != site:
            problems.append("the site being validated is not the registered one")
        for e in record["evidence"]:
            if not Path(e["path"]).is_file() or _sha(Path(e["path"])) != e["sha256"]:
                problems.append(f"evidence {e['path']} missing or changed")
        return {"valid": not problems, "reason": "; ".join(problems) or "registration verified", "record": record}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    r = sub.add_parser("register")
    r.add_argument("--site", type=Path, required=True)
    r.add_argument("--declared-by", required=True)
    r.add_argument("--source", required=True)
    r.add_argument("--evidence", type=Path, nargs="+", required=True)
    v = sub.add_parser("verify")
    v.add_argument("--site", type=Path, required=True)
    args = parser.parse_args(argv)
    registry = Registry()
    if args.command == "register":
        print(json.dumps(registry.register(args.site, declared_by=args.declared_by, source=args.source,
                                           evidence=args.evidence), indent=1))
        return 0
    site = Site.model_validate_json(args.site.read_text(encoding="utf-8"))
    result = registry.verify(site)
    print(json.dumps({k: v for k, v in result.items() if k != "record"}, indent=1))
    return 0 if result["valid"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
