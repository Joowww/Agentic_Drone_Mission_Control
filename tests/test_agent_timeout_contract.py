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

from mission_control.multiagent import integrated_mission as im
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




class _Graph:
    """Stub compiled graph: one node runs, the second raises."""
    def __init__(self, exc):
        self.exc = exc

    def stream(self, state, stream_mode):
        yield {"validator": {"mission_status": "FEASIBLE"}}
        raise self.exc






