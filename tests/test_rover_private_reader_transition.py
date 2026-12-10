"""Exact V2 -> private-deployment transition; immutable predecessor bytes."""
import hashlib
from pathlib import Path

from ros2_gazebo.rover_xrce_trace import historical_disposition as d


def test_private_transition_requires_both_exact_archived_v2_readers():
    before={n:r['to_sha256'] for n,r in d.PROCESS_READER_V2_REVISIONS.items()}
    after={n:r['to_sha256'] for n,r in d.PROCESS_READER_REVISIONS.items()}
    proof=d._verified_process_reader_transition(before=before,after=after)
    assert set(proof['reader_revisions'])==set(before)
    assert proof['opening_authorized'] is proof['movement_authorized'] is False
    root=Path(d.__file__).resolve().parents[3]
    for name,row in proof['reader_revisions'].items():
        assert row['from_sha256']==before[name] and row['to_sha256']==after[name]
        assert hashlib.sha256((root/d.pin_path(row['archive'])).read_bytes()).hexdigest()==before[name]
        assert hashlib.sha256((root/d.pin_path(name)).read_bytes()).hexdigest()==after[name]
