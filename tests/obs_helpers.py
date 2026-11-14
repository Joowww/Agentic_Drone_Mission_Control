from datetime import datetime, timedelta, timezone

from observability.obs.contract import (Category, Clock, DataDomain, Evidence, Identity, J4Ref, ObsEvent, Provenance, Status,
                              event_id_for)

T0 = datetime(2026, 11, 14, 10, 0, 0, tzinfo=timezone.utc)
H = "a" * 64
J4 = J4Ref(owner_id="owner-1", start_finished_at="2026-11-14T09:59:00+00:00", source="J4_RESOLVER_BINDING",
           source_sha256=H)


def ident(**kw):
    base = {"mission_id": "m1", "attempt_id": "a1"}
    base.update(kw)
    return Identity(**base)


def event(name="e", category=Category.PLANNING, status=Status.OK, *, t=0.0, domain=DataDomain.OFFLINE_REAL_CODE,
          identity=None, **kw):
    return ObsEvent(event_id=kw.pop("event_id", event_id_for(name)), identity=identity or ident(), category=category,
                    name=name, status=status, time=kw.pop("time", Clock(domain="HOST_UTC", utc=T0 + timedelta(seconds=t))),
                    provenance=Provenance(data_domain=domain, producer="test"), **kw)


def verified_evidence():
    return Evidence(path="x", sha256=H, role="r", verified=True)
