"""Correlated local event journal derived from live spans, compatible with the existing trace exporter.

No historical events are inferred. Hash chaining detects modifications and ordering errors, not a malicious
rewrite of the whole journal. Truncated tails require an independently preserved count/head to detect.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from mission_control.persistence.redaction import redact


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def from_spans(records):
    events = []
    # Span list is insertion order, not completion order. Emit true start/end timestamps by measured duration.
    from datetime import datetime, timedelta
    for index, span in enumerate(records):
        common = {k: span.get(k) for k in ('mission_id', 'run_id', 'span_id', 'parent_span_id', 'model', 'data_kind')}
        payload = span.get('input') if isinstance(span.get('input'), dict) else {}
        output = span.get('output') if isinstance(span.get('output'), dict) else {}
        for key in ('vehicle_id', 'plan_hash'):
            common[key] = output.get(key, payload.get(key))
        start = datetime.fromisoformat(span['started_utc'])
        for phase in ('start', 'end'):
            at = start if phase == 'start' else (datetime.fromisoformat(span['ended_utc'])
                  if span.get('ended_utc') else start + timedelta(seconds=span.get('duration_s', 0)))
            events.append(redact(dict(common, event=f"{span['kind']}.{phase}", name=span['name'],
                                      at=at.isoformat(), status='OPEN' if phase == 'start' else span['status'],
                                      duration_s=None if phase == 'start' else span.get('duration_s'),
                                      detail=span.get('input') if phase == 'start' else span.get('output'),
                                      error=span.get('error') if phase == 'end' else None, _index=index)))
    events.sort(key=lambda e: (e['at'], 0 if e['event'].endswith('.start') else 1,
                              e['_index'] if e['event'].endswith('.start') else -e['_index']))
    for event in events:
        event.pop('_index')
    previous = None
    for i, event in enumerate(events, 1):
        event.update(schema='tfg.supervisor.event/1', sequence=i, previous_hash=previous)
        event['event_hash'] = previous = _digest(event)
    return events


def verify(events, *, expected_head=None, expected_count=None):
    previous = None
    correlation = None
    for index, event in enumerate(events, 1):
        if event.get('sequence') != index or event.get('previous_hash') != previous:
            return False
        if event.get('event_hash') != _digest({k: v for k, v in event.items() if k != 'event_hash'}):
            return False
        if correlation is None:
            correlation = event['mission_id'], event['run_id']
        if correlation != (event['mission_id'], event['run_id']):
            return False
        previous = event['event_hash']
    return ((expected_head is None or previous == expected_head)
            and (expected_count is None or len(events) == expected_count))


def write_events(path: Path, records):
    events = from_spans(records)
    path.write_text(''.join(json.dumps(e, sort_keys=True, allow_nan=False)+'\n' for e in events))
    return dict(events=len(events), head=events[-1]['event_hash'] if events else None,
                file_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
