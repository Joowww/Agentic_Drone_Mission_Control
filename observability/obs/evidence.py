"""Evidence references whose hash is recomputed from the bytes (the only way an Evidence gets verified=True)."""
from __future__ import annotations

import hashlib
from pathlib import Path

from observability.obs.contract import Evidence


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify(path, expected_sha256: str, role: str, *, display_path: str | None = None) -> Evidence:
    """Evidence(verified=True) only if the file exists and its bytes hash to the expected value. Otherwise
    Evidence(verified=False): a mismatch or a missing file is visible, never upgraded."""
    path = Path(path)
    actual = sha256_file(path) if path.is_file() else None
    return Evidence(path=display_path or str(path), sha256=expected_sha256, role=role,
                    verified=actual == expected_sha256)


def unverified(path: str, sha256: str, role: str) -> Evidence:
    return Evidence(path=path, sha256=sha256, role=role, verified=False)
