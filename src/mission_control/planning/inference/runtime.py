"""Explicit opt-in wiring for the existing CLI and MCP entrypoints; no default model dependency."""
from mission_control.planning.inference.planning_inference import PlanningInference, InferenceConfig
from mission_control.supervisor.agent_exchange import CoordinationConfig


def supervisor_options(environ):
    if environ.get('TFG_PLANNING_INFERENCE')!='1':return {}
    provider=environ.get('TFG_PLANNING_PROVIDER')
    if provider not in {'ollama','eetac','aida-qwen'}:
        raise ValueError('TFG_PLANNING_PROVIDER must explicitly select ollama, eetac or aida-qwen')
    config=InferenceConfig(provider=provider,model=environ.get('TFG_PLANNING_MODEL'),endpoint=environ.get('TFG_PLANNING_ENDPOINT'),
        timeout_s=float(environ.get('TFG_PLANNING_TIMEOUT_S','8')),retries=int(environ.get('TFG_PLANNING_RETRIES','0')),
        max_calls=int(environ.get('TFG_PLANNING_MAX_CALLS','12')),generative_replanning=environ.get('TFG_PLANNING_REPLAN','1')=='1')
    return dict(inference=PlanningInference(config,environ=environ),coordination_config=CoordinationConfig(
        enabled=True,budget_s=60,max_replans=1,replan=config.generative_replanning))
