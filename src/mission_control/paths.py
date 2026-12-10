"""Repository paths.

``PROJECT_ROOT`` is the checkout that contains ``src/mission_control``. Modules use it instead of counting
``Path(__file__).parents`` so that moving a module does not change what it reads.

Recorded evidence (datasets, manifests, sealed results) names source files by the path they had when the evidence
was written. ``source_path`` resolves such a recorded path to the file's current location using the relocation table
written when the package layout changed; the recorded evidence itself is never rewritten.
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RELOCATIONS = Path(__file__).resolve().parent / 'resources' / 'relocations.json'


@lru_cache(maxsize=1)
def relocations() -> dict[str, str]:
    """Old repository-relative path -> current repository-relative path."""
    try:
        return json.loads(RELOCATIONS.read_text(encoding='utf-8'))['relocations']
    except FileNotFoundError:
        return {}


def pythonpath(root: str | Path = PROJECT_ROOT) -> str:
    """PYTHONPATH that makes a checkout importable without installing it: the checkout, src/ and gazebo/."""
    root = Path(root)
    return os.pathsep.join(str(p) for p in (root, root / "src", root / "gazebo"))


def source_path(recorded: str | Path) -> Path:
    """Current location of a file recorded under an older repository-relative path."""
    rel = Path(recorded).as_posix()
    return PROJECT_ROOT / relocations().get(rel, rel)
