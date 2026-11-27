"""Current identifiers and optional access to immutable archival compatibility data.

The archival catalog is not part of the public source distribution. A local Git
object or an explicitly supplied private catalog can reproduce earlier digests.
No archive is downloaded and no historical identifier is renamed or synthesized.
"""
from __future__ import annotations
import ast
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import subprocess

PINNED_BRIDGE_COMMIT = "8fed7dc39770c70eb599c9e41d17c9ede7bb52e8"

PILOT_MANIFEST_REGISTRATIONS = {"m4c_r1_integrated_v1": "ac92b087f"}

DEVELOPMENT_HISTORY_TAG = "archive/integration-history-2026-11-10"

INTEGRATED_BRANCH_TIPS = {
    "feature/hermes-integration": "83a147dda9065c812e0ff3b931cb22948fe52346",
    "feature/natural-language-qgc-plan": "da70f5f07ac95e20d3da67926e7c681706d029b7",
    "feature/ardupilot-ros2": "7e8855f6a288dd5c5354b7201329b561da89f024",
}

ARCHIVE_BLOB = '4c715158446311bac8b82616c8b1c9605e84e5d1'
ARCHIVE_SOURCE_SHA256 = '99e4a8d8c76e9f378242ff568c1722f7d6b25cb0196dc79e65c77610ae965f05'
CATALOG_VALUES_SHA256 = 'a0ee46baea0d79c435129cfb2acb8f0ac27b53774df68467ce4555a2ed18fa58'
ARCHIVAL_FIELDS = frozenset(['PINNED_BRIDGE_SOURCES', 'PINNED_V2_BRIDGE_FILE', 'RENAMED', 'SNAPSHOT_ADAPTER_PROVENANCE_SOURCE'])


class HistoricalEvidenceUnavailable(RuntimeError):
    """The explicitly optional immutable compatibility catalog is unavailable."""


def _canonical(value):
    return json.dumps(value,sort_keys=True,separators=(',',':')).encode()


@lru_cache(maxsize=1)
def _catalog():
    filename=os.environ.get('TFG_PRIVATE_ARCHIVE_CATALOG')
    try:
        if filename:
            p=Path(filename)
            if p.stat().st_size>1024*1024:raise ValueError('catalog size')
            record=json.loads(p.read_bytes())
            if set(record)!={'schema','values'}or record['schema']!='tfg.historical-catalog/1':raise ValueError('catalog schema')
            values=record['values']
        else:
            raw=subprocess.check_output(['git','cat-file','blob',ARCHIVE_BLOB],cwd=Path(__file__).resolve().parents[1],stderr=subprocess.DEVNULL,timeout=3,env={'PATH':os.environ.get('PATH','/usr/bin:/bin'),'GIT_NO_LAZY_FETCH':'1','GIT_TERMINAL_PROMPT':'0'})
            if len(raw)>1024*1024 or hashlib.sha256(raw).hexdigest()!=ARCHIVE_SOURCE_SHA256:raise ValueError('archival source digest')
            values={}
            for node in ast.parse(raw).body:
                if isinstance(node,ast.Assign)and isinstance(node.targets[0],ast.Name)and node.targets[0].id in ARCHIVAL_FIELDS:
                    values[node.targets[0].id]=ast.literal_eval(node.value)
        if set(values)!=ARCHIVAL_FIELDS or hashlib.sha256(_canonical(values)).hexdigest()!=CATALOG_VALUES_SHA256:raise ValueError('catalog values digest')
        return values
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError)as error:
        raise HistoricalEvidenceUnavailable('Optional archival catalog unavailable or modified; supply the pinned private catalog through TFG_PRIVATE_ARCHIVE_CATALOG')from error


def catalog_available():
    try:_catalog();return True
    except HistoricalEvidenceUnavailable:return False


def __getattr__(name):
    if name not in ARCHIVAL_FIELDS:raise AttributeError(name)
    return _catalog()[name]


# Preserve the original constant-access API when the private archive is locally
# available. A source-only distribution still imports normally without it.
try:
    globals().update(_catalog())
except HistoricalEvidenceUnavailable:
    pass
