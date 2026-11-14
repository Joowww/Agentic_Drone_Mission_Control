"""Answers over one attempt's events (the questions of the brief), computed only from the contract fields.

* who decided what (agent_id of each DECISION, its status and reason)
* what input each decision/planning step received
* which validations passed or failed (evaluations of DECISION events)
* why the mission was rejected (reasons of REJECTED events, in order)
* how long each stage took (measured durations only, with their clock; unmeasured stages are listed as such)
* what result was produced, and whether it is inferred or accredited
* which evidence backs the result (path, sha256, verified)
"""
from __future__ import annotations

from collections import defaultdict

from observability.obs.contract import Category, ObsEvent, Status


def explain(events: list[ObsEvent]) -> dict:
    decisions = [{"agent": e.identity.agent_id, "decision": e.name, "status": e.status.value, "reason": e.reason,
                  "input": e.input if e.input is None or len(str(e.input)) < 300 else "[omitted: >300 chars]"}
                 for e in events if e.category == Category.DECISION]
    validations = [{"validator": e.identity.agent_id, "check": x.metric, "value": x.value, "verdict": x.verdict}
                   for e in events if e.category == Category.DECISION for x in e.evaluation]
    rejected = [{"by": e.identity.agent_id or e.provenance.producer, "step": e.name, "reason": e.reason}
                for e in events if e.status == Status.REJECTED]
    stages = defaultdict(lambda: {"measured_s": 0.0, "top_level_measured_s": 0.0, "measured_events": 0,
                                  "unmeasured_events": 0, "clocks": set(),
                                  "note": "measured_s sums nested spans (they overlap); top_level_measured_s counts only "
                                          "events whose parent is of another category"})
    category_of = {e.event_id: e.category for e in events}
    for e in events:
        s = stages[e.category.value]
        if e.duration_s is not None:
            s["measured_s"] += e.duration_s
            if category_of.get(e.parent_event_id) != e.category:
                s["top_level_measured_s"] += e.duration_s
            s["measured_events"] += 1
            s["clocks"].add(e.duration_clock)
        else:
            s["unmeasured_events"] += 1
    results = [e for e in events if e.category in (Category.RESULT_INFERRED, Category.RESULT_ACCREDITED,
                                                   Category.INCONCLUSIVE)]
    final = results[-1] if results else None
    return {"decisions": decisions, "validations": validations, "rejected": rejected,
            "stage_durations": {k: {**v, "clocks": sorted(v["clocks"])} for k, v in stages.items()},
            "result": None if final is None else {"category": final.category.value, "status": final.status.value,
                                                  "reason": final.reason, "output": final.output,
                                                  "data_domain": final.provenance.data_domain.value},
            "evidence": [] if final is None else [{"path": x.path, "sha256": x.sha256, "verified": x.verified}
                                                  for x in final.evidence]}
