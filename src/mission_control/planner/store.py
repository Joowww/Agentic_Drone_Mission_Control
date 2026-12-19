"""Planner missions on disk: one folder per mission, one numbered file per saved version.

Editing never overwrites: saving a change writes the next version and the earlier ones stay. The exported
``.plan`` files of a version are written beside it.
"""
from __future__ import annotations

import json
import os
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path

from mission_control.planner import export, mission as pm

ROOT = Path(os.environ.get("TFG_PLANNER_OUT", Path.home() / "tfg-supervisor-runs" / "planner"))
MISSION_ID = re.compile(r"^PLN-\d{8}T\d{6}Z-[0-9a-f]{6}$")


def _folder(mission_id):
    if not MISSION_ID.match(mission_id or ""):
        raise ValueError("Misión no válida.")
    return ROOT / mission_id


def versions(mission_id):
    return sorted(int(p.stem[1:]) for p in _folder(mission_id).glob("v*.json") if p.stem[1:].isdigit())


def save(mission, mission_id=None):
    """Validate and write a new version; returns (mission_id, version)."""
    pm.validate(mission)
    if mission_id is None:
        mission_id = f"PLN-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{secrets.token_hex(3)}"
    folder = _folder(mission_id)
    folder.mkdir(parents=True, exist_ok=True)
    version = (versions(mission_id) or [0])[-1] + 1
    record = dict(mission, schema=pm.SCHEMA, saved_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    (folder / f"v{version}.json").write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n")
    return mission_id, version


def load(mission_id, version=None):
    known = versions(mission_id)
    if not known:
        raise FileNotFoundError(mission_id)
    version = version or known[-1]
    if version not in known:
        raise FileNotFoundError(f"{mission_id} v{version}")
    return json.loads((_folder(mission_id) / f"v{version}.json").read_text()), version


def write_plans(mission_id, version):
    mission, _ = load(mission_id, version)
    folder = _folder(mission_id) / f"v{version}_plans"
    folder.mkdir(exist_ok=True)
    files = export.plans(mission)
    for name, text in files.items():
        (folder / name).write_text(text)
    return folder, files


def listing():
    out = []
    for folder in sorted(ROOT.glob("PLN-*"), reverse=True):
        try:
            mission, version = load(folder.name)
        except (FileNotFoundError, ValueError):
            continue
        out.append({"id": folder.name, "version": version, "name": mission.get("name") or "",
                    "place": (mission.get("place") or {}).get("name") or "", "saved_at": mission.get("saved_at"),
                    "vehicles": [v["id"] for v in mission.get("vehicles", [])]})
    return out
