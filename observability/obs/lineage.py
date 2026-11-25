"""Mission lineage across attempts: one mission can span several traces (Hermes planning, offline revalidation, SITL
execution). They are joined ONLY by recorded facts: the same mission_id AND the same plan hash, where each hash is
backed by verified evidence. No trace id is reused across attempts and no temporal guess is used."""
from __future__ import annotations

from collections import defaultdict

from observability.obs import otel
from observability.obs.contract import ObsEvent


def lineage(attempts: dict[str, list[ObsEvent]]) -> dict:
    by_mission = defaultdict(list)
    for attempt_id, events in attempts.items():
        missions = {e.identity.mission_id for e in events}
        if len(missions) != 1:
            raise ValueError(f"attempt {attempt_id} mixes missions {sorted(missions)}")
        mission = missions.pop()
        plans = sorted({e.identity.plan_sha256 for e in events if e.identity.plan_sha256})
        verified = sorted({x.sha256 for e in events for x in e.evidence if x.verified})
        timed = [e.time.utc for e in events if e.time.domain == "HOST_UTC"]
        by_mission[mission].append({
            "attempt_id": attempt_id, "otel_trace_id": otel.trace_id(mission, attempt_id), "plan_sha256": plans,
            "plan_hash_backed_by_verified_evidence": bool(plans) and all(p in verified for p in plans),
            "stages": sorted({e.category.value for e in events}),
            "agents": sorted({e.identity.agent_id for e in events if e.identity.agent_id}),
            "first_utc": min(timed).isoformat() if timed else None, "last_utc": max(timed).isoformat() if timed else None,
            "data_domains": sorted({e.provenance.data_domain.value for e in events})})
    out = {}
    for mission, items in by_mission.items():
        items.sort(key=lambda x: x["first_utc"] or "")
        hashes = {h for x in items for h in x["plan_sha256"]}
        out[mission] = {"attempts": items, "single_plan": len(hashes) == 1,
                        "joined_by": "mission_id + plan_sha256" if len(hashes) == 1 else "mission_id only (plans differ)",
                        "join_verified": len(hashes) == 1 and all(x["plan_hash_backed_by_verified_evidence"] for x in items)}
    return out
