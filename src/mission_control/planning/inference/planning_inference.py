"""Optional structured planning inference over the existing provider adapters; never execution authority."""
from __future__ import annotations

import copy
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import time
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field
from mission_control.planning.inference import model_adapters as models
from mission_control.planning.inference import providers
from mission_control.domain import plans


MAX_SWARM_DRONES = 63   # a sanity bound (SITL port range), not a fleet size: the fleet decides how many fly


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)


class IntentReading(Strict):
    drones_requested: int | None = Field(None, ge=0, le=MAX_SWARM_DRONES)
    rovers_requested: int | None = Field(None, ge=0, le=1)
    aerial_sectors: int | None = Field(None, ge=1, le=MAX_SWARM_DRONES)
    ground_point_count: int | None = Field(None, ge=0, le=7)
    return_to_start: bool | None = None


class SupervisorSuggestion(Strict):
    intent: IntentReading
    assignment: dict[str, list[str]] = Field(default_factory=dict)


class RouteSuggestion(Strict):
    action: Literal['KEEP', 'REORDER', 'REASSIGN', 'CLARIFY', 'REJECT']
    point_sequence: list[str] = Field(default_factory=list, max_length=7)


class InferenceRejected(ValueError):
    pass


@dataclass(frozen=True)
class InferenceConfig:
    provider: str = 'none'
    model: str | None = None
    endpoint: str | None = None
    timeout_s: float = 8.0
    retries: int = 0
    max_calls: int = 12
    budget_s: float = 50.0
    max_tokens: int = 512
    seed: int = 1729
    generative_replanning: bool = True

    def __post_init__(self):
        if self.provider not in {'none', 'ollama', 'eetac', 'aida-qwen'}:
            raise ValueError('unknown planning provider')
        for value, low, high in [(self.timeout_s, .01, 60), (self.budget_s, .01, 55)]:
            if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
                raise ValueError('finite bounded inference time required')
        if type(self.retries) is not int or not 0 <= self.retries <= 1:
            raise ValueError('retries must be 0..1')
        if type(self.max_calls) is not int or not 1 <= self.max_calls <= 16:
            raise ValueError('max_calls must be 1..16')
        if type(self.max_tokens) is not int or not 32 <= self.max_tokens <= 1024:
            raise ValueError('token budget must be 32..1024')
        if type(self.seed) is not int or type(self.generative_replanning) is not bool:
            raise ValueError('invalid generation controls')


class PlanningInference:
    """One session of optional proposals. No silent fallback to another provider or to fake inference.

    An injected adapter is used only in tests, where MODEL_OUTPUT versus SYNTHETIC
    comes from its actual ModelResponse. HTTP calls remain in existing adapters.
    """
    def __init__(self, config=InferenceConfig(), *, adapter=None, environ=None):
        self.config = config; self.adapter = adapter; self.environ = environ
        self.records = []; self.started = None; self.tracer = None

    @property
    def enabled(self):
        return self.config.provider != 'none'

    def start_session(self, tracer):
        self.records = []; self.started = time.monotonic(); self.tracer = tracer

    def _complete(self, messages, timeout):
        c = self.config
        if self.adapter is not None:
            return self.adapter.complete(messages, json_output=True)
        if c.provider == 'ollama':
            from urllib.parse import urlparse
            import ipaddress
            endpoint = c.endpoint or 'http://127.0.0.1:11434'
            parsed = urlparse(endpoint)
            if parsed.username or parsed.password or parsed.query or parsed.scheme not in {'http', 'https'}:
                raise InferenceRejected('LOCAL_ENDPOINT_INVALID')
            if parsed.hostname != 'localhost' and not ipaddress.ip_address(parsed.hostname).is_loopback:
                raise InferenceRejected('LOCAL_PROVIDER_REQUIRES_LOOPBACK')
            return models.OllamaChatAdapter(enabled=True, base_url=endpoint, model=c.model or 'qwen3:4b',
                timeout_s=timeout, num_predict=c.max_tokens, num_ctx=4096, temperature=0, seed=c.seed, think=False).complete(messages, json_output=True)
        table = providers.specs(self.environ); spec = table[c.provider]
        # Preserve the existing secret resolution and transport policy.
        from dataclasses import replace
        spec = replace(spec, model=c.model or spec.model, base_url=c.endpoint or spec.base_url)
        client = providers.ProviderClient([spec], retries=0, timeout_s=timeout, environ=self.environ)
        response, _ = client.complete(messages, run_id=self.tracer.run_id, purpose='hierarchical_planning')
        return response

    def propose(self, role, task_id, payload, *, vehicle_id=None, revision=0, exchange=None, reply_to=None):
        if not self.enabled:
            return None
        schema = SupervisorSuggestion if role == 'SupervisorAgent' else RouteSuggestion
        guidance = ('Read the user mission. Return intent using only explicitly stated counts and return policy. '
            'An optional assignment maps AVAILABLE vehicle IDs to complete sector point lists; use {} to leave assignment to the deterministic optimizer.'
            if role == 'SupervisorAgent' else
            'Propose a planning decision for this vehicle. KEEP preserves given points; REORDER must return each given point exactly once. '
            'Use geometry and failed constraints to suggest an alternative when requested. Do not invent points or limits. '
            'REASSIGN recommends another evaluation only, never movement. No rationale or executable commands.')
        prompt = dict(role=role, task_id=task_id, vehicle_id=vehicle_id, revision=revision, instruction=guidance,
            input=payload, response_schema=schema.model_json_schema())
        messages = [dict(role='system', content='You propose plans only. Return one JSON object matching the schema. No tools, commands, authorization, free coordinates or extra fields.'),
                    dict(role='user', content=json.dumps(prompt, sort_keys=True, allow_nan=False))]
        last = None
        for attempt in range(self.config.retries + 1):
            remaining = self.config.budget_s - (time.monotonic() - self.started)
            if len(self.records) >= self.config.max_calls or remaining <= .01:
                raise InferenceRejected('MODEL_SESSION_BUDGET_EXHAUSTED')
            call_id = uuid.uuid4().hex; started = time.perf_counter(); cpu = time.process_time()
            record = dict(schema='tfg.planning-inference/1', call_id=call_id, mission_id=self.tracer.mission_id,
                planning_run_id=self.tracer.run_id, role=role, task_id=task_id, vehicle_id=vehicle_id, revision=revision,
                provider=self.config.provider, requested_model=self.config.model, attempt=attempt + 1,
                transport='INJECTED_TEST_ADAPTER' if self.adapter is not None else 'EXISTING_PROVIDER_HTTP_ADAPTER',
                requested_timeout_s=min(remaining, self.config.timeout_s), seed_requested=self.config.seed,
                prompt=copy.deepcopy(messages), prompt_sha256=plans.digest(messages), at=datetime.now(timezone.utc).isoformat(),
                execution_authorized=False, commands_sent=0, usage=None, server_timing=None)
            with self.tracer.span(role, 'llm', 'structured_planning_proposal', inputs=dict(call_id=call_id, task_id=task_id,
                vehicle_id=vehicle_id, prompt_sha256=record['prompt_sha256']), model=dict(provider=self.config.provider, model=self.config.model)) as span:
                try:
                    response = self._complete(messages, record['requested_timeout_s'])
                    record.update(data_kind='SYNTHETIC' if self.adapter is not None else response.data_kind, response_model=response.model, raw_text=response.text,
                        response_sha256=plans.sha256_bytes(response.text.encode()), usage=response.usage,
                        server_timing=response.server_timing, finish_reason=response.finish_reason)
                    if response.finish_reason in {'length', 'max_tokens'}:
                        raise InferenceRejected('TRUNCATED_RESPONSE')
                    def pairs(items):
                        if len(dict(items)) != len(items): raise InferenceRejected('DUPLICATE_JSON_KEY')
                        return dict(items)
                    value = json.loads(response.text, object_pairs_hook=pairs)
                    suggestion = schema.model_validate(value)
                    if isinstance(suggestion, RouteSuggestion) and suggestion.action == 'REORDER':
                        if sorted(suggestion.point_sequence) != sorted(payload['points']):
                            raise InferenceRejected('MODEL_POINT_SET_CHANGED')
                    if isinstance(suggestion, RouteSuggestion) and suggestion.action == 'KEEP' and suggestion.point_sequence:
                        if suggestion.point_sequence != payload['points']:
                            raise InferenceRejected('MODEL_KEEP_CHANGED_ROUTE')
                    record.update(status='VALID_SCHEMA', proposal=suggestion.model_dump())
                    self.tracer.output(span, dict(call_id=call_id, status=record['status'], proposal=record['proposal']), status=record['status'])
                    last = None
                except Exception as error:
                    last = error
                    record.update(status='INVALID_RESPONSE' if 'raw_text' in record else 'PROVIDER_ERROR', error_class=type(error).__name__,
                        error_code=str(error) if isinstance(error, InferenceRejected) else type(error).__name__)
                    self.tracer.output(span, dict(call_id=call_id, status=record['status'], error_class=record['error_class']), status=record['status'])
                finally:
                    span['data_kind'] = record.get('data_kind', 'INFERENCE_UNAVAILABLE')
                    record['duration_s'] = time.perf_counter() - started
                    record['client_cpu_s'] = time.process_time() - cpu
                    self.records.append(record)
            if exchange is not None:
                kind = 'MODEL_PROPOSAL' if last is None else 'MODEL_PROPOSAL_REJECTED'
                exchange.emit(kind, sender=role, recipient='SupervisorAgent' if role != 'SupervisorAgent' else 'PlanningValidator',
                    vehicle_id=vehicle_id, task_id=task_id, revision=revision, reply_to=reply_to,
                    decision_kind='MODEL_OUTPUT' if record.get('data_kind') == 'MODEL_OUTPUT' else
                        'SYNTHETIC_MODEL_FIXTURE' if self.adapter is not None else 'MODEL_INFERENCE_ERROR',
                    payload=dict(call_id=call_id, status=record['status'], proposal=record.get('proposal'), error_class=record.get('error_class')))
            if last is None:
                return suggestion
            messages.append(dict(role='user', content='The previous response failed validation: ' + record['error_code'] + '. Return a corrected JSON object using the original inputs.'))
        raise InferenceRejected('MODEL_PROPOSAL_NOT_ACCEPTED:' + record['status']) from last

    def write(self, directory):
        directory = Path(directory); directory.mkdir(parents=True, exist_ok=True)
        (directory / 'calls.jsonl').write_text(''.join(json.dumps(r, sort_keys=True, allow_nan=False) + '\n' for r in self.records))
        summary = dict(schema='tfg.planning-inference-summary/1', calls=len(self.records),
            valid_schema=sum(r['status'] == 'VALID_SCHEMA' for r in self.records),
            provider_errors=sum(r['status'] == 'PROVIDER_ERROR' for r in self.records),
            invalid_responses=sum(r['status'] == 'INVALID_RESPONSE' for r in self.records),
            duration_s=sum(r['duration_s'] for r in self.records), client_cpu_s=sum(r['client_cpu_s'] for r in self.records),
            actual_model_calls=sum(r.get('data_kind') == 'MODEL_OUTPUT' for r in self.records),
            execution_authorized=False, commands_sent=0)
        plans.write_json(directory / 'summary.json', summary)
        return summary
