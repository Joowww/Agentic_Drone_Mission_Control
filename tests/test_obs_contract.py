"""P1 contract: every category rule, identities kept apart, clocks never mixed, synthetic never accredited."""
import pytest
from pydantic import ValidationError

from tests.obs_helpers import H, J4, T0, event, ident, verified_evidence
from observability.obs.contract import Category, Clock, DataDomain, Evidence, J4Ref, Status


def test_a_minimal_planning_event_is_valid_and_its_digest_is_stable():
    e = event()
    assert e.digest() == event().digest()
    assert e.canonical()["schema"] == "tfg.obs.event/1"


def test_identities_are_separate_fields_and_owner_is_not_start():
    i = ident(agent_id="agent", vehicle_id="drone_01", plan_sha256=H, j4=J4)
    dumped = i.model_dump()
    assert dumped["j4"]["owner_id"] == "owner-1" and dumped["j4"]["start_finished_at"].startswith("2026")
    assert {"mission_id", "attempt_id", "agent_id", "vehicle_id", "plan_sha256", "j4"} == set(dumped)


def test_a_real_j4_reference_needs_the_hash_of_its_source():
    with pytest.raises(ValidationError, match="sha256 of the record"):
        J4Ref(owner_id="o", start_finished_at="t", source="J4_RESOLVER_BINDING")


@pytest.mark.parametrize("synthetic_ref, domain", [(True, DataDomain.OFFLINE_REAL_CODE),
                                                   (False, DataDomain.SYNTHETIC_FIXTURE)])
def test_synthetic_j4_references_only_in_synthetic_events(synthetic_ref, domain):
    ref = J4Ref(owner_id="o", start_finished_at="t", source="SYNTHETIC_FIXTURE") if synthetic_ref else J4
    with pytest.raises(ValidationError, match="synthetic J4 reference"):
        event(identity=ident(j4=ref), domain=domain)


def test_a_decision_names_its_agent():
    with pytest.raises(ValidationError, match="names the agent"):
        event(category=Category.DECISION)
    assert event(category=Category.DECISION, identity=ident(agent_id="supervisor")).identity.agent_id == "supervisor"


@pytest.mark.parametrize("category", [Category.EXECUTION, Category.TELEMETRY_OBSERVED])
def test_execution_and_telemetry_need_a_vehicle(category):
    with pytest.raises(ValidationError, match="needs the vehicle"):
        event(category=category, output={"x": 1})


def test_ok_telemetry_carries_the_observed_values():
    with pytest.raises(ValidationError, match="observed values"):
        event(category=Category.TELEMETRY_OBSERVED, identity=ident(vehicle_id="drone_01"))


@pytest.mark.parametrize("category", [Category.ERROR, Category.INCONCLUSIVE, Category.RESULT_INFERRED])
def test_errors_inconclusive_and_inferred_results_state_a_reason(category):
    status = Status.INCONCLUSIVE if category == Category.INCONCLUSIVE else Status.OK
    with pytest.raises(ValidationError, match="states its reason"):
        event(category=category, status=status)


def test_inconclusive_category_has_inconclusive_status():
    with pytest.raises(ValidationError, match="status INCONCLUSIVE"):
        event(category=Category.INCONCLUSIVE, status=Status.OK, reason="r")


def test_a_synthetic_fixture_can_never_be_accredited():
    with pytest.raises(ValidationError, match="never be an accredited"):
        event(category=Category.RESULT_ACCREDITED, domain=DataDomain.SYNTHETIC_FIXTURE,
              evidence=(verified_evidence(),), attributes={"accreditation_scope": "x"})


def test_accreditation_needs_verified_evidence_and_a_declared_scope():
    unverified = Evidence(path="x", sha256=H, role="r", verified=False)
    with pytest.raises(ValidationError, match="verified"):
        event(category=Category.RESULT_ACCREDITED, evidence=(unverified,), attributes={"accreditation_scope": "x"})
    with pytest.raises(ValidationError, match="accreditation_scope"):
        event(category=Category.RESULT_ACCREDITED, evidence=(verified_evidence(),))
    ok = event(category=Category.RESULT_ACCREDITED, domain=DataDomain.SITL_RECORDED, evidence=(verified_evidence(),),
               attributes={"accreditation_scope": "EVIDENCE_INTEGRITY"})
    assert ok.category == Category.RESULT_ACCREDITED


def test_clock_domains_are_not_mixed():
    with pytest.raises(ValidationError, match="timezone-aware"):
        Clock(domain="HOST_UTC", ns=1)
    with pytest.raises(ValidationError, match="own epoch"):
        Clock(domain="ROS_HEADER_STAMP", utc=T0)
    assert Clock(domain="SIM_TIME", ns=5).ns == 5


def test_duration_requires_its_clock():
    with pytest.raises(ValidationError, match="go together"):
        event(duration_s=1.0)


@pytest.mark.parametrize("bad", ["", "has space", "x" * 300])
def test_identifiers_are_bounded(bad):
    with pytest.raises(ValidationError):
        ident(mission_id=bad)


def test_unknown_fields_are_refused():
    with pytest.raises(ValidationError):
        event(attributes={}, unexpected=1)
