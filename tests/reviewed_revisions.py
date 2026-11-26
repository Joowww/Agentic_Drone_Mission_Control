"""Verify a reviewed source file's recorded revision chain from versioned evidence (no hash is trusted as given)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / 'tests/fixtures/reviewed_source_revisions.json'


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def recorded(name: str) -> dict | None:
    return json.loads(REGISTRY.read_text())['revisions'].get(name)


def verify(name: str) -> dict:
    """Raise AssertionError unless anchor + recorded patch == current bytes == the later review's pin."""
    entry = recorded(name)
    assert entry is not None, f'{name}: changed after its review and no recorded revision exists'
    anchor = (ROOT / entry['anchor']).read_bytes()
    patch = (ROOT / entry['patch']).read_bytes()
    current = (ROOT / name).read_bytes()
    assert _sha(anchor) == entry['anchor_sha256'], f'{name}: anchor evidence changed'
    assert _sha(patch) == entry['patch_sha256'], f'{name}: recorded patch changed'
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / name
        target.parent.mkdir(parents=True)
        shutil.copyfile(ROOT / entry['anchor'], target)
        subprocess.run(['git', 'init', '-q'], cwd=tmp, check=True)
        subprocess.run(['git', 'apply', '--include=' + name, str(ROOT / entry['patch'])], cwd=tmp, check=True)
        rebuilt = target.read_bytes()
    assert _sha(rebuilt) == entry['result_sha256'] == _sha(current), f'{name}: current bytes are not the recorded revision'
    pins = json.loads((ROOT / entry['pinned_by']).read_text())['scope']['reader_hashes']
    assert pins.get(name) == entry['result_sha256'], f'{name}: the later review does not pin these bytes'
    return entry
