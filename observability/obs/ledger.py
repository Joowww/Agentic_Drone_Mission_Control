"""Event collector for one or more mission attempts: correlation, duplicates, late events, incompatible identities.

Every ``add`` returns an explicit admission; nothing is silently dropped or merged. Rules:

* An attempt is opened once with its mission, its declared vehicles and (optionally) its J4 START reference.
  An event of that attempt with another mission, an undeclared vehicle or another J4 reference is REJECTED_IDENTITY.
* The same event_id with the same canonical payload is DUPLICATE (idempotent re-import); with another payload it is
  CONFLICT (never overwritten).
* After ``close`` an event whose HOST_UTC time is later than the closing time is LATE: kept for audit, excluded from
  results. An event in another clock domain cannot be compared with the closing time and is LATE_UNORDERED.
* A parent must already be accepted in the same attempt, otherwise ORPHAN.
* Unknown attempt: UNKNOWN_ATTEMPT.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from observability.obs.contract import J4Ref, ObsEvent

ACCEPTED, DUPLICATE, CONFLICT = "ACCEPTED", "DUPLICATE", "CONFLICT"
REJECTED_IDENTITY, LATE, LATE_UNORDERED, ORPHAN, UNKNOWN_ATTEMPT = (
    "REJECTED_IDENTITY", "LATE", "LATE_UNORDERED", "ORPHAN", "UNKNOWN_ATTEMPT")


@dataclass
class Attempt:
    mission_id: str
    attempt_id: str
    vehicles: frozenset
    j4: J4Ref | None
    opened_at: datetime
    closed_at: datetime | None = None
    events: dict = field(default_factory=dict)       # event_id -> ObsEvent (accepted, in order)
    digests: dict = field(default_factory=dict)      # event_id -> digest of every admitted-or-duplicate payload
    held: list = field(default_factory=list)         # (admission, event) not counted in results


class Ledger:
    def __init__(self):
        self.attempts: dict[str, Attempt] = {}
        self.admissions: list[dict] = []

    def open(self, *, mission_id: str, attempt_id: str, vehicles, opened_at: datetime, j4: J4Ref | None = None):
        if attempt_id in self.attempts:
            existing = self.attempts[attempt_id]
            if (existing.mission_id, existing.vehicles, existing.j4) != (mission_id, frozenset(vehicles), j4):
                raise ValueError(f"attempt {attempt_id} already open with another identity")
            return existing
        self.attempts[attempt_id] = Attempt(mission_id, attempt_id, frozenset(vehicles), j4, opened_at)
        return self.attempts[attempt_id]

    def close(self, attempt_id: str, closed_at: datetime):
        self.attempts[attempt_id].closed_at = closed_at

    def _record(self, event, admission, detail=None):
        self.admissions.append({"event_id": event.event_id, "attempt_id": event.identity.attempt_id,
                                "admission": admission, "detail": detail})
        return admission

    def add(self, event: ObsEvent) -> str:
        attempt = self.attempts.get(event.identity.attempt_id)
        if attempt is None:
            return self._record(event, UNKNOWN_ATTEMPT)
        ident = event.identity
        problems = []
        if ident.mission_id != attempt.mission_id:
            problems.append(f"mission {ident.mission_id} is not the attempt's {attempt.mission_id}")
        if ident.vehicle_id is not None and ident.vehicle_id not in attempt.vehicles:
            problems.append(f"vehicle {ident.vehicle_id} not declared for the attempt")
        if ident.j4 is not None and ident.j4 != attempt.j4:
            problems.append("J4 START reference differs from the attempt's")
        if problems:
            attempt.held.append((REJECTED_IDENTITY, event))
            return self._record(event, REJECTED_IDENTITY, "; ".join(problems))
        digest = event.digest()
        if event.event_id in attempt.digests:
            same = attempt.digests[event.event_id] == digest
            if not same:
                attempt.held.append((CONFLICT, event))
            return self._record(event, DUPLICATE if same else CONFLICT)
        if event.parent_event_id is not None and event.parent_event_id not in attempt.events:
            attempt.held.append((ORPHAN, event))
            return self._record(event, ORPHAN, f"parent {event.parent_event_id} not accepted in this attempt")
        if attempt.closed_at is not None:
            if event.time.domain != "HOST_UTC":
                attempt.held.append((LATE_UNORDERED, event))
                return self._record(event, LATE_UNORDERED, f"{event.time.domain} cannot be ordered against close")
            if event.time.utc > attempt.closed_at:
                attempt.held.append((LATE, event))
                return self._record(event, LATE, f"after attempt close {attempt.closed_at.isoformat()}")
        attempt.digests[event.event_id] = digest
        attempt.events[event.event_id] = event
        return self._record(event, ACCEPTED)

    def events(self, attempt_id: str) -> list[ObsEvent]:
        return list(self.attempts[attempt_id].events.values())

    def summary(self, attempt_id: str) -> dict:
        counts = {}
        for a in self.admissions:
            if a["attempt_id"] == attempt_id:
                counts[a["admission"]] = counts.get(a["admission"], 0) + 1
        return counts
