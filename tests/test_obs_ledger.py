"""Correlation of mission and attempt; duplicates, conflicts, late events, orphans and incompatible identities."""
from datetime import timedelta

import pytest

from tests.obs_helpers import H, J4, T0, event, ident
from observability.obs.contract import Category, Clock, J4Ref
from observability.obs.ledger import (ACCEPTED, CONFLICT, DUPLICATE, LATE, LATE_UNORDERED, Ledger, ORPHAN, REJECTED_IDENTITY,
                            UNKNOWN_ATTEMPT)


@pytest.fixture
def ledger():
    led = Ledger()
    led.open(mission_id="m1", attempt_id="a1", vehicles={"drone_01"}, opened_at=T0, j4=J4)
    return led


def test_events_of_the_attempt_are_accepted_in_order(ledger):
    a, b = event("a"), event("b", t=1, parent_event_id=event("a").event_id)
    assert [ledger.add(a), ledger.add(b)] == [ACCEPTED, ACCEPTED]
    assert [e.name for e in ledger.events("a1")] == ["a", "b"]


def test_a_reimported_event_is_a_duplicate_and_a_changed_one_a_conflict(ledger):
    a = event("a")
    assert ledger.add(a) == ACCEPTED
    assert ledger.add(a) == DUPLICATE
    changed = a.model_copy(update={"output": {"different": True}})
    assert ledger.add(changed) == CONFLICT
    assert ledger.events("a1")[0].output is None          # never overwritten


@pytest.mark.parametrize("identity, why", [
    (ident(mission_id="m2"), "mission"),
    (ident(vehicle_id="drone_02"), "vehicle"),
    (ident(j4=J4Ref(owner_id="owner-2", start_finished_at=J4.start_finished_at, source="J4_RESOLVER_BINDING",
                    source_sha256=H)), "owner"),
    (ident(j4=J4Ref(owner_id="owner-1", start_finished_at="2026-11-14T08:00:00+00:00", source="J4_RESOLVER_BINDING",
                    source_sha256=H)), "START"),
])
def test_incompatible_identities_are_rejected(ledger, identity, why):
    assert ledger.add(event("x", identity=identity)) == REJECTED_IDENTITY
    assert ledger.events("a1") == []
    assert ledger.admissions[-1]["detail"]


def test_an_event_of_an_unknown_attempt_is_not_attached_anywhere(ledger):
    assert ledger.add(event("x", identity=ident(attempt_id="a9"))) == UNKNOWN_ATTEMPT


def test_a_child_whose_parent_was_not_accepted_is_an_orphan(ledger):
    assert ledger.add(event("child", parent_event_id="ev-missing")) == ORPHAN


def test_late_events_after_close_are_held_not_counted(ledger):
    ledger.add(event("a"))
    ledger.close("a1", T0 + timedelta(seconds=10))
    assert ledger.add(event("in_time", t=5)) == ACCEPTED
    assert ledger.add(event("late", t=11)) == LATE
    sim = event("sim", time=Clock(domain="SIM_TIME", ns=1))
    assert ledger.add(sim) == LATE_UNORDERED
    assert [e.name for e in ledger.events("a1")] == ["a", "in_time"]
    assert ledger.summary("a1") == {ACCEPTED: 2, LATE: 1, LATE_UNORDERED: 1}


def test_reopening_an_attempt_with_another_identity_fails(ledger):
    with pytest.raises(ValueError, match="another identity"):
        ledger.open(mission_id="m2", attempt_id="a1", vehicles={"drone_01"}, opened_at=T0, j4=J4)


def test_two_attempts_of_the_same_mission_stay_separate(ledger):
    ledger.open(mission_id="m1", attempt_id="a2", vehicles={"drone_01"}, opened_at=T0)
    ledger.add(event("a"))
    ledger.add(event("a", identity=ident(attempt_id="a2")))
    assert len(ledger.events("a1")) == len(ledger.events("a2")) == 1


def test_decisions_keep_their_agent_through_the_ledger(ledger):
    d = event("decide", category=Category.DECISION, identity=ident(agent_id="mission_orchestrator"))
    ledger.add(d)
    assert ledger.events("a1")[0].identity.agent_id == "mission_orchestrator"
