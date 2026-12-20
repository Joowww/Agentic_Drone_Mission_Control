"""Where mission drafts and their finalizations are kept.

The Hermes planning server points ROOT at a private directory outside the repository before it serves anything.
"""
from __future__ import annotations

from pathlib import Path

from mission_control.paths import PROJECT_ROOT
from mission_control.persistence.artifact_store import child

ROOT = PROJECT_ROOT / "missions/generated/drafts"


def directory(draft_id: str) -> Path:
    return child(ROOT, draft_id)
