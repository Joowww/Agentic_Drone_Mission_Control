"""P1. Common observability contract ``tfg.obs.event/1``.

One event = one fact about one mission attempt. The same record feeds OpenTelemetry (otel.py), Opik (opik_adapter.py)
and the time series (telemetry.py), so there are not three incompatible schemas.

Design rules (each enforced by a validator below and tested in tests/test_contract.py):

* Identities are separate fields and are never derived from each other: mission, attempt, agent, vehicle, plan hash,
  and the J4 START reference (owner and START record are two different fields, even when a source repeats a value).
* J4 identities are REFERENCED, not produced: ``J4Ref`` only carries values copied from a J4 resolver binding, a
  lifecycle record or a recorded report, with the hash of that source. This module never generates a START or owner
  id, and it does not duplicate the J4 contract (no container, launch or DDS fields here).
* Categories keep what was observed apart from what was concluded: PLANNING, DECISION, EXECUTION (an action
  attempted), TELEMETRY_OBSERVED (a measured value), RESULT_INFERRED (a conclusion of a component), RESULT_ACCREDITED
  (a conclusion backed by verified evidence), ERROR and INCONCLUSIVE.
* Every timestamp declares its clock domain. Host UTC, monotonic, ROS header stamps and simulated time are never mixed
  in one field; a value read during a call interval carries that interval's half-width as uncertainty.
* Data domain is explicit: SYNTHETIC_FIXTURE, OFFLINE_REAL_CODE (real TFG code run offline), SITL_RECORDED (a past SITL
  run, replayed from sealed files), SITL_LIVE. A synthetic event can never be an accredited result.
"""
from __future__ import annotations

from datetime import datetime
from enum import Enum
import hashlib
import json
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA = "tfg.obs.event/1"
SHA256 = re.compile(r"[0-9a-f]{64}")
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:@/+-]{0,199}")


class Category(str, Enum):
    PLANNING = "PLANNING"
    DECISION = "DECISION"
    EXECUTION = "EXECUTION"
    TELEMETRY_OBSERVED = "TELEMETRY_OBSERVED"
    RESULT_INFERRED = "RESULT_INFERRED"
    RESULT_ACCREDITED = "RESULT_ACCREDITED"
    ERROR = "ERROR"
    INCONCLUSIVE = "INCONCLUSIVE"


class DataDomain(str, Enum):
    SYNTHETIC_FIXTURE = "SYNTHETIC_FIXTURE"
    OFFLINE_REAL_CODE = "OFFLINE_REAL_CODE"
    SITL_RECORDED = "SITL_RECORDED"
    SITL_LIVE = "SITL_LIVE"
    REAL_RUN_RECORDED = "REAL_RUN_RECORDED"   # a recorded run of real components outside SITL (e.g. Hermes + real LLM)


class Status(str, Enum):
    OK = "OK"
    REJECTED = "REJECTED"          # a deliberate refusal (validation, gate, policy)
    FAILED = "FAILED"              # the attempted thing did not happen
    ERROR = "ERROR"                # the component itself failed
    INCONCLUSIVE = "INCONCLUSIVE"  # not enough evidence either way
    OPEN = "OPEN"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Clock(_Strict):
    """A point in ONE clock domain. HOST_UTC uses ``utc``; the other domains use ``ns`` in their own epoch."""
    domain: Literal["HOST_UTC", "HOST_MONOTONIC", "ROS_HEADER_STAMP", "SIM_TIME"]
    utc: datetime | None = None
    ns: int | None = None
    uncertainty_s: float | None = Field(None, ge=0)
    note: str | None = None

    @model_validator(mode="after")
    def _one_representation(self):
        if self.domain == "HOST_UTC":
            if self.utc is None or self.ns is not None or self.utc.tzinfo is None:
                raise ValueError("HOST_UTC needs a timezone-aware utc and no ns")
        elif self.ns is None or self.utc is not None:
            raise ValueError(f"{self.domain} needs ns in its own epoch and no utc (domains are not converted)")
        return self


class J4Ref(_Strict):
    """Reference to a J4 START, copied from a source; never generated here. Owner and START are separate fields."""
    owner_id: str
    start_started_at: str | None = None
    start_finished_at: str
    source: Literal["J4_RESOLVER_BINDING", "LIFECYCLE_RECORD", "RECORDED_REPORT", "SYNTHETIC_FIXTURE"]
    source_sha256: str | None = None
    source_path: str | None = None

    @model_validator(mode="after")
    def _sourced(self):
        if self.source != "SYNTHETIC_FIXTURE" and not (self.source_sha256 and SHA256.fullmatch(self.source_sha256)):
            raise ValueError("a non-synthetic J4 reference needs the sha256 of the record it was copied from")
        return self


class Identity(_Strict):
    mission_id: str
    attempt_id: str
    agent_id: str | None = None
    vehicle_id: str | None = None
    plan_sha256: str | None = None
    j4: J4Ref | None = None

    @field_validator("mission_id", "attempt_id", "agent_id", "vehicle_id")
    @classmethod
    def _id(cls, value):
        if value is not None and not ID.fullmatch(value):
            raise ValueError(f"invalid identifier {value!r}")
        return value

    @field_validator("plan_sha256")
    @classmethod
    def _plan(cls, value):
        if value is not None and not SHA256.fullmatch(value):
            raise ValueError("plan_sha256 must be 64 lowercase hex")
        return value


class Evidence(_Strict):
    path: str
    sha256: str
    role: str
    verified: bool = False   # True only when obs.evidence.verify recomputed the hash from the bytes

    @field_validator("sha256")
    @classmethod
    def _hash(cls, value):
        if not SHA256.fullmatch(value):
            raise ValueError("evidence sha256 must be 64 lowercase hex")
        return value


class Provenance(_Strict):
    data_domain: DataDomain
    producer: str                 # module@version or tool that emitted the event
    source_ref: str | None = None  # pointer into the source record (file + JSON pointer, line, span id...)


class Evaluation(_Strict):
    evaluator: str
    metric: str
    value: float | int | bool | str | None
    verdict: Literal["PASS", "FAIL", "INCONCLUSIVE", "INFO"]
    reason: str | None = None


class ObsEvent(_Strict):
    schema_: Literal["tfg.obs.event/1"] = Field(SCHEMA, alias="schema")
    event_id: str
    identity: Identity
    category: Category
    name: str
    status: Status
    time: Clock
    duration_s: float | None = Field(None, ge=0)
    duration_clock: Literal["HOST_MONOTONIC", "HOST_UTC_DIFFERENCE", "PERF_COUNTER_THIS_PROCESS", "SIM_TIME"] | None = None
    parent_event_id: str | None = None
    input: Any = None
    output: Any = None
    result: Any = None
    reason: str | None = None
    evidence: tuple[Evidence, ...] = ()
    provenance: Provenance
    evaluation: tuple[Evaluation, ...] = ()
    attributes: dict[str, Any] = Field(default_factory=dict)

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    @field_validator("event_id")
    @classmethod
    def _event_id(cls, value):
        if not ID.fullmatch(value):
            raise ValueError("invalid event_id")
        return value

    @model_validator(mode="after")
    def _category_rules(self):
        c, ident, domain = self.category, self.identity, self.provenance.data_domain
        if (self.duration_s is None) != (self.duration_clock is None):
            raise ValueError("duration_s and duration_clock go together")
        if c == Category.DECISION and not ident.agent_id:
            raise ValueError("a DECISION names the agent that took it")
        if c in (Category.EXECUTION, Category.TELEMETRY_OBSERVED) and not ident.vehicle_id:
            raise ValueError(f"{c.value} needs the vehicle it concerns")
        if c == Category.TELEMETRY_OBSERVED and self.output is None and self.status == Status.OK:
            raise ValueError("an OK TELEMETRY_OBSERVED event carries the observed values in output")
        if c in (Category.ERROR, Category.INCONCLUSIVE, Category.RESULT_INFERRED) and not self.reason:
            raise ValueError(f"{c.value} states its reason")
        if c == Category.RESULT_ACCREDITED:
            if domain == DataDomain.SYNTHETIC_FIXTURE:
                raise ValueError("a synthetic fixture can never be an accredited result")
            if not self.evidence or not all(e.verified for e in self.evidence):
                raise ValueError("an accredited result needs evidence whose hash was verified from the bytes")
            if "accreditation_scope" not in self.attributes:
                raise ValueError("an accredited result declares accreditation_scope (what the evidence proves)")
        if ident.j4 is not None and (ident.j4.source == "SYNTHETIC_FIXTURE") != (domain == DataDomain.SYNTHETIC_FIXTURE):
            raise ValueError("a synthetic J4 reference only appears in synthetic events, and vice versa")
        if c == Category.INCONCLUSIVE and self.status != Status.INCONCLUSIVE:
            raise ValueError("an INCONCLUSIVE event has status INCONCLUSIVE")
        return self

    def canonical(self) -> dict:
        return self.model_dump(mode="json", by_alias=True)

    def digest(self) -> str:
        return hashlib.sha256(json.dumps(self.canonical(), sort_keys=True, separators=(",", ":"),
                                         allow_nan=False).encode()).hexdigest()


def event_id_for(*parts: str) -> str:
    """Deterministic event id from stable source facts (so a re-import yields the same id: duplicates are visible)."""
    return "ev-" + hashlib.sha256("|".join(parts).encode()).hexdigest()[:32]
