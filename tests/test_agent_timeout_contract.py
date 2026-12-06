"""Agent timeouts, layer by layer (P1). Offline: test-double responders and a stub graph; no model, no vehicle.

Contract (the one _HttpAdapter already had): an infrastructure failure of a model call (TimeoutError, connection,
OSError) becomes AdapterUnavailable. Each layer then records it with its EXISTING vocabulary:
  supervisor interpret  -> span ERROR_INFRASTRUCTURE, proposal BLOCKED_INFRASTRUCTURE_ERROR (nothing planned)
  drone / rover agent   -> agent FAILED "INFRASTRUCTURE: ...", span ERROR_INFRASTRUCTURE; the deterministic reference
                           keeps the last word (documented fallback) and the proposal still awaits human authorization
  tfg.obs               -> Category.ERROR / Status.ERROR naming the TimeoutError (OTLP status ERROR, Opik error score)
  LangGraph             -> one ERROR event of the graph, then the original exception is re-raised unchanged
  Hermes capture        -> llm_error -> Status.ERROR with the error type
No timeout may grant authorization or send a command.
"""
import pytest

from multiagent import integrated_mission as im
from mission_control.planning.inference import model_adapters as models
from mission_control.planning.inference import simulated_llm


def _timeout(prompt):
    raise TimeoutError("agent timed out (injected)")


def _with_timeout(role_key):
    sim = dict(simulated_llm.RESPONDERS)
    for key in [k for k in sim if role_key in k]:
        sim[key] = _timeout
    return sim


@pytest.mark.parametrize("exc", [TimeoutError("t"), ConnectionError("c"), OSError("o")])
def test_test_double_maps_infrastructure_errors_like_the_http_adapter(exc):
    def boom(prompt):
        raise exc
    adapter = models.ScriptedAdapter(responder=boom)
    with pytest.raises(models.AdapterUnavailable, match=type(exc).__name__) as info:
        adapter.complete([{"role": "user", "content": "x"}])
    assert info.value.__cause__ is exc


def test_test_double_does_not_hide_programming_errors():
    def bug(prompt):
        raise KeyError("bug")
    with pytest.raises(KeyError):
        models.ScriptedAdapter(responder=bug).complete([{"role": "user", "content": "x"}])


def _assert_no_approval(result):
    final = result["final"]
    assert final["authorization"]["granted"] is False and final["authorization"]["by"] is None
    assert not final["commands_sent"]


def test_supervisor_timeout_blocks_the_mission_without_raising():
    result = im.run(im.SIMULATED, simulated=_with_timeout("orchestrator"))
    assert result["final"]["status"] == "BLOCKED_INFRASTRUCTURE_ERROR"
    assert not result["final"].get("tasks")
    failures = im.agent_failures(result)
    assert [(f["agent"], f["name"]) for f in failures] == [("mission_orchestrator", "interpret")]
    assert "TimeoutError" in failures[0]["error"]
    assert "handoff_dry_run" not in result


@pytest.mark.parametrize("role_key,agent", [("drone", "drone_swarm_agent"), ("rover", "rover_agent")])
def test_agent_timeout_fails_the_agent_and_keeps_the_deterministic_reference(role_key, agent):
    result = im.run(im.SIMULATED, simulated=_with_timeout(role_key))
    failures = [f for f in im.agent_failures(result) if f["agent"] == agent]
    assert failures and all(f["status"] == "ERROR_INFRASTRUCTURE" and "TimeoutError" in f["error"] for f in failures)
    assert {f["agent"] for f in im.agent_failures(result)} == {agent}
    assert result["final"]["status"] == "PROPOSED_PENDING_AUTHORIZATION"
    _assert_no_approval(result)
    if agent == "rover_agent":
        review = result["final"]["ground"]["evidence"]["llm_review"]
        assert review["agreement"] == "AGENT_FAILED"
        assert review["status"] == "FAILED" and review["reason"].startswith("INFRASTRUCTURE: AdapterUnavailable")


def test_tracer_adapter_turns_an_infrastructure_span_into_a_named_error():
    from observability.obs import tracer_adapter
    from observability.obs.contract import Category, Status
    result = im.run(im.SIMULATED, simulated=_with_timeout("orchestrator"))
    events = tracer_adapter.from_records(result["traces"]["phase_a"], mission_id="m", attempt_id="a",
                                         plan_sha256=None, input_kind="TEST")
    errors = [e for e in events if e.status == Status.ERROR]
    assert errors and all(e.category == Category.ERROR and "TimeoutError" in e.reason for e in errors)


class _Graph:
    """Stub compiled graph: one node runs, the second raises."""
    def __init__(self, exc):
        self.exc = exc

    def stream(self, state, stream_mode):
        yield {"validator": {"mission_status": "FEASIBLE"}}
        raise self.exc


def test_langgraph_node_timeout_is_recorded_and_re_raised():
    from observability.obs import langgraph_adapter
    from observability.obs.contract import Category, Status
    exc = TimeoutError("node timed out (injected)")
    with pytest.raises(TimeoutError) as info:
        langgraph_adapter.traced_invoke(_Graph(exc), {}, mission_id="m", attempt_id="a", graph_name="g")
    assert info.value is exc
    events = info.value.tfg_obs_events
    assert [e.status for e in events] == [Status.OK, Status.ERROR]
    assert events[1].category == Category.ERROR and events[1].reason.startswith("TimeoutError")
    assert events[1].identity.agent_id == "langgraph:g" and events[1].output == {"nodes_completed": 1}


def test_langgraph_success_path_is_unchanged():
    from observability.obs import langgraph_adapter

    class Ok:
        def stream(self, state, stream_mode):
            yield {"validator": {"mission_status": "FEASIBLE"}}
    merged, events = langgraph_adapter.traced_invoke(Ok(), {}, mission_id="m", attempt_id="a", graph_name="g")
    assert merged == {"mission_status": "FEASIBLE"} and len(events) == 1


def test_hermes_llm_timeout_becomes_an_error_event():
    from mission_control.tracing.capture.hermes_plugin import capture
    from observability.obs import hermes_adapter
    from observability.obs.contract import Status
    row = capture.llm_error_event({"provider": "ollama", "model": "m", "api_mode": "chat", "started_at": 100.0,
                                   "ended_at": 160.0, "reason": "timeout", "error": {"type": "TimeoutError"}}, environ={})
    events = hermes_adapter.to_events([row], mission_id="m", attempt_id="a")
    assert len(events) == 1 and events[0].status == Status.ERROR and events[0].reason == "TimeoutError"
    assert events[0].duration_s == 60.0
