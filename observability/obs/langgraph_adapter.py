"""LangGraph instrumentation without changing the graph: run any compiled graph with ``stream(stream_mode="updates")``
and emit one tfg.obs DECISION per executed node, with its measured duration (perf_counter of this process), the
keys it updated and a compact summary. Works with the TFG's waypoint_mission_graph and any other StateGraph.

The node that ran is the agent: ``agent_id = "langgraph:<node>"``. Nothing is inferred about nodes that did not run.
"""
from __future__ import annotations

from datetime import datetime, timezone
import time

from observability.obs.contract import Category, Clock, DataDomain, Identity, ObsEvent, Provenance, Status, event_id_for

PRODUCER = "observability.obs.langgraph_adapter@1"
SUMMARY_KEYS = ("mission_status", "execution_status", "failure_reasons", "replan_status", "replan_actions")


def _summary(update: dict) -> dict:
    out = {}
    for key, value in (update or {}).items():
        if key in SUMMARY_KEYS:
            out[key] = value
    return out


def traced_invoke(graph, state: dict, *, mission_id: str, attempt_id: str, parent_event_id: str | None = None,
                  plan_sha256: str | None = None, data_domain=DataDomain.OFFLINE_REAL_CODE, graph_name: str = "graph"):
    """Return (final_state_updates_merged, events). The graph runs exactly once, as ``invoke`` would."""
    events, merged = [], {}
    run_key = f"{graph_name}|{attempt_id}"
    started_wall, t0 = datetime.now(timezone.utc), time.perf_counter()
    previous = t0
    index = -1
    try:
        for index, chunk in enumerate(graph.stream(state, stream_mode="updates")):
            previous = _record_chunk(events, merged, index, chunk, previous, t0, started_wall, run_key, mission_id,
                                     attempt_id, plan_sha256, parent_event_id, data_domain, graph_name)
    except Exception as exc:
        # a node raised (e.g. a timeout): record it as an ERROR of the graph, keep the events of the nodes that ran and
        # re-raise unchanged; the caller reads them from ``exc.tfg_obs_events``. Which node raised is not inferred.
        now = time.perf_counter()
        events.append(ObsEvent(
            event_id=event_id_for("langgraph", run_key, str(index + 1), "error"),
            identity=Identity(mission_id=mission_id, attempt_id=attempt_id, agent_id=f"langgraph:{graph_name}",
                              plan_sha256=plan_sha256),
            category=Category.ERROR, name=f"{graph_name}:error", status=Status.ERROR,
            reason=f"{type(exc).__name__}: {str(exc)[:300]}",
            time=Clock(domain="HOST_UTC", utc=datetime.fromtimestamp(started_wall.timestamp() + (previous - t0),
                                                                     timezone.utc)),
            duration_s=now - previous, duration_clock="PERF_COUNTER_THIS_PROCESS", parent_event_id=parent_event_id,
            output={"nodes_completed": index + 1},
            provenance=Provenance(data_domain=data_domain, producer=PRODUCER, source_ref=f"{graph_name}#{index + 1}:error"),
            attributes={"step": index + 1}))
        exc.tfg_obs_events = events
        raise
    return merged, events


def _record_chunk(events, merged, index, chunk, previous, t0, started_wall, run_key, mission_id, attempt_id,
                  plan_sha256, parent_event_id, data_domain, graph_name):
    now = time.perf_counter()
    for node, update in chunk.items():
        merged.update(update or {})
        status = Status.OK
        summary = _summary(update)
        if summary.get("mission_status") and summary["mission_status"] != "FEASIBLE":
            status = Status.REJECTED
        events.append(ObsEvent(
            event_id=event_id_for("langgraph", run_key, str(index), node),
            identity=Identity(mission_id=mission_id, attempt_id=attempt_id, agent_id=f"langgraph:{node}",
                              plan_sha256=plan_sha256),
            category=Category.DECISION, name=f"{graph_name}:{node}", status=status,
            reason=None if status == Status.OK else "; ".join(map(str, summary.get("failure_reasons") or []))[:400]
            or f"mission_status {summary.get('mission_status')}",
            time=Clock(domain="HOST_UTC", utc=datetime.fromtimestamp(started_wall.timestamp() + (previous - t0),
                                                                     timezone.utc)),
            duration_s=now - previous, duration_clock="PERF_COUNTER_THIS_PROCESS",
            parent_event_id=parent_event_id, output={"updated_keys": sorted((update or {}).keys()), **summary},
            provenance=Provenance(data_domain=data_domain, producer=PRODUCER, source_ref=f"{graph_name}#{index}:{node}"),
            attributes={"step": index}))
    return now
