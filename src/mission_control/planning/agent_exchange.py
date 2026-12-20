"""Versioned in-process planning conversation; records are decisions, never execution authority."""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, timezone
import copy
import hashlib
import json
import math
import time
import uuid

KINDS = frozenset({'TASK_DELEGATED', 'PLAN_PROPOSAL', 'VALIDATION_RESPONSE', 'CLARIFICATION_REQUEST',
                   'REPLAN_PROPOSAL', 'REVISION_REQUEST', 'ERROR_REPORT', 'INDIVIDUAL_STATE',
                   'EXECUTION_RESULT', 'TASK_CLOSED', 'SUPERVISOR_DECISION',
                   'MODEL_PROPOSAL', 'MODEL_PROPOSAL_REJECTED'})


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


@dataclass(frozen=True)
class CoordinationConfig:
    enabled: bool = False
    replan: bool = True
    max_replans: int = 3
    budget_s: float = 15.0
    max_messages: int = 512

    def __post_init__(self):
        if type(self.enabled)is not bool or type(self.replan)is not bool:raise ValueError('coordination flags must be booleans')
        if type(self.max_replans) is not int or not 0 <= self.max_replans <= 3:
            raise ValueError('max_replans must be 0..3')
        if type(self.budget_s) not in (float, int) or not math.isfinite(self.budget_s) or not .01 <= self.budget_s <= 60:
            raise ValueError('budget_s must be finite, .01..60')
        if type(self.max_messages) is not int or not 16 <= self.max_messages <= 2048:
            raise ValueError('max_messages must be 16..2048')


class AgentExchange:
    """One bounded mission conversation, using the existing tracer/Opik event export.

    Transport is local synchronous message delivery. Checksums bind content, not a trusted external sender.
    The time budget is cooperative between bounded local operations, not CPU preemption.
    """
    def __init__(self, mission_id, run_id, config, tracer=None):
        self.mission_id, self.run_id, self.config, self.tracer = mission_id, run_id, config, tracer
        self.messages, self.tasks = [], {}
        self.started = time.monotonic()

    def check_budget(self):
        if time.monotonic() - self.started > self.config.budget_s:
            raise TimeoutError('AGENT_TIME_BUDGET')
        if len(self.messages) >= self.config.max_messages:
            raise TimeoutError('AGENT_MESSAGE_BUDGET')

    def emit(self, kind, *, sender, recipient, vehicle_id, task_id, revision, payload,
             reply_to=None, plan_hash=None, execution_id=None, decision_kind='DETERMINISTIC_RULES'):
        self.check_budget()
        if decision_kind not in {'DETERMINISTIC_RULES', 'MODEL_OUTPUT', 'SYNTHETIC_MODEL_FIXTURE', 'MODEL_INFERENCE_ERROR'}:
            raise ValueError('unknown decision provenance')
        if kind not in KINDS or type(revision) is not int or revision < 0:
            raise ValueError('message type/revision')
        if plan_hash is not None and (len(plan_hash) != 64 or any(c not in '0123456789abcdef' for c in plan_hash)):
            raise ValueError('plan hash')
        if reply_to is not None and not any(m['message_id'] == reply_to and m['task_id'] == task_id
                                             and m['vehicle_id'] == vehicle_id for m in self.messages):
            raise ValueError('reply correlation')
        record = dict(schema='tfg.agent-message/1', message_id=uuid.uuid4().hex, sequence=len(self.messages)+1,
                      mission_id=self.mission_id, planning_run_id=self.run_id, execution_id=execution_id,
                      task_id=task_id, sender=sender, recipient=recipient, vehicle_id=vehicle_id,
                      revision=revision, in_reply_to=reply_to, plan_sha256=plan_hash,
                      timestamp=datetime.now(timezone.utc).isoformat(), decision_kind=decision_kind,
                      payload=copy.deepcopy(payload), execution_authorized=False, commands_sent=0)
        record['type'] = kind
        raw=json.dumps(record, allow_nan=False).encode()
        if len(raw)>65536:raise ValueError('message too large')
        record['message_sha256']=digest(record)
        self.messages.append(record)
        if self.tracer:
            with self.tracer.span(sender, 'agent', 'message:'+kind,
                    inputs={k:record[k] for k in ('vehicle_id','task_id','revision','in_reply_to','plan_sha256')}) as span:
                self.tracer.output(span, record)
        return copy.deepcopy(record)

    def delegate(self, agent, task_id, payload):
        key=(agent.vehicle_id,task_id)
        revision=self.tasks.get(key,-1)+1;self.tasks[key]=revision
        return self.emit('TASK_DELEGATED' if revision==0 else 'REVISION_REQUEST', sender='SupervisorAgent',
                         recipient=agent.name,vehicle_id=agent.vehicle_id,task_id=task_id,revision=revision,payload=payload)

    def reply(self, task, agent, kind, payload, **extra):
        return self.emit(kind,sender=agent.name,recipient='SupervisorAgent',vehicle_id=agent.vehicle_id,
                         task_id=task['task_id'],revision=task['revision'],payload=payload,
                         reply_to=task['message_id'],**extra)

    def decide(self, proposal, decision, evidence):
        return self.emit('SUPERVISOR_DECISION',sender='SupervisorAgent',recipient=proposal['sender'],
                         vehicle_id=proposal['vehicle_id'],task_id=proposal['task_id'],revision=proposal['revision'],
                         payload=dict(decision=decision,evidence=evidence),reply_to=proposal['message_id'],
                         plan_hash=proposal.get('plan_sha256')or evidence.get('plan_sha256'),execution_id=proposal.get('execution_id'))


class SpecialistMemory:
    """Per-instance, per-mission task state; domain choices remain in the specialised classes."""
    def __init__(self, vehicle_id, role):
        self.vehicle_id=vehicle_id;self.name=f'{role}_{vehicle_id}'
        self.mission_id=None;self.planning_run_id=None;self.tasks={};self.received={};self.observations={};self.responses={}

    def receive(self, message):
        raw={k:v for k,v in message.items() if k!='message_sha256'}
        if message.get('message_sha256')!=digest(raw):raise ValueError('MESSAGE_HASH')
        if (message.get('schema')!='tfg.agent-message/1' or message.get('recipient')!=self.name
            or message.get('vehicle_id')!=self.vehicle_id or message.get('sender')!='SupervisorAgent'
            or message.get('type') not in {'TASK_DELEGATED','REVISION_REQUEST'}
            or message.get('execution_id')is not None or type(message.get('revision'))is not int
            or any(not isinstance(message.get(k),str)or not message[k] for k in ('mission_id','planning_run_id','task_id','message_id'))
            or message.get('execution_authorized') is not False or message.get('commands_sent')!=0):
            raise ValueError('DELEGATION_IDENTITY_OR_AUTHORITY')
        if self.mission_id is not None and self.mission_id!=message['mission_id']:raise ValueError('MISSION_MISMATCH')
        if self.planning_run_id is not None and self.planning_run_id!=message['planning_run_id']:raise ValueError('PLANNING_RUN_MISMATCH')
        if message['message_id'] in self.received:
            if self.received[message['message_id']]!=message:raise ValueError('MESSAGE_COLLISION')
            return False
        key=message['task_id'];old=self.tasks.get(key)
        if message['revision']!=(old['revision']+1 if old else 0):raise ValueError('TASK_REVISION_ORDER')
        self.mission_id=message['mission_id'];self.planning_run_id=message['planning_run_id'];self.received[message['message_id']]=copy.deepcopy(message)
        self.tasks[key]=dict(revision=message['revision'],input_sha256=digest(message['payload']),
                             state='RECEIVED',proposal_sha256=None,plan_sha256=None)
        return True

    def proposed(self, task, proposal):
        state=self.tasks[task['task_id']]
        state.update(state='PROPOSED' if proposal.get('status') in {'FEASIBLE','PROPOSED_PENDING_AUTHORIZATION'} else 'BLOCKED',
                     proposal_sha256=digest(proposal),reasons=proposal.get('reasons',proposal.get('findings',[])))

    def observe(self, *, mission_id, execution_id, plan_sha256, task_id, result):
        """Interpret a correlated observation only; even a reported COMPLETED is not a completion certificate."""
        task=self.tasks.get(task_id)
        if (mission_id!=self.mission_id or not task or not execution_id or not plan_sha256
            or task.get('plan_sha256')!=plan_sha256):raise ValueError('OBSERVATION_BINDING')
        state=result.get('status')
        if state not in {'RUNNING','COMPLETED','FAILED','ABORTED','TIMEOUT','LINK_LOST'}:raise ValueError('OBSERVATION_STATE')
        prior=self.observations.get(task_id)
        if prior and prior['execution_id']!=execution_id:raise ValueError('EXECUTION_MISMATCH')
        self.observations[task_id]=dict(execution_id=execution_id,reported_state=state,
                                      completion_confirmed=False,source_result_sha256=digest(result))
        return dict(recommendation='BLOCK_DEPENDENTS' if state in {'FAILED','ABORTED','TIMEOUT','LINK_LOST'}
                    else 'REQUIRE_COMPLETION_EVIDENCE' if state=='COMPLETED' else 'MONITOR',
                    execution_authorized=False,completion_confirmed=False)

    def report_observation(self, *, exchange, execution_id, plan_sha256, task_id, result, source_data_kind):
        """Record an actual supplied result and the specialist's interpretation, without certifying a flight."""
        if source_data_kind not in {'SIMULATED_ADAPTER','RECORDED_SITL','DECLARED'}:raise ValueError('observation provenance')
        exchange.check_budget()
        recommendation=self.observe(mission_id=exchange.mission_id,execution_id=execution_id,
                                    plan_sha256=plan_sha256,task_id=task_id,result=result)
        observation=exchange.emit('EXECUTION_RESULT',sender='EvidenceReader',recipient=self.name,
            vehicle_id=self.vehicle_id,task_id=task_id,revision=self.tasks[task_id]['revision'],execution_id=execution_id,
            plan_hash=plan_sha256,payload=dict(result=result,source_data_kind=source_data_kind))
        exchange.reply(observation,self,'INDIVIDUAL_STATE',recommendation,execution_id=execution_id,plan_hash=plan_sha256)
        return recommendation


def verify_messages(messages,*,mission_id,planning_run_id=None):
    """Integrity/correlation for a recorded conversation; this is not sender authentication."""
    seen={};run=planning_run_id
    if len(messages)>2048:return False
    try:
        for sequence,m in enumerate(messages,1):
            if (m['schema']!='tfg.agent-message/1'or m['type']not in KINDS or m['sequence']!=sequence
                or m.get('decision_kind')not in {'DETERMINISTIC_RULES','MODEL_OUTPUT','SYNTHETIC_MODEL_FIXTURE','MODEL_INFERENCE_ERROR'}
                or m['mission_id']!=mission_id or m['execution_authorized']is not False or m['commands_sent']!=0
                or m['message_id']in seen or m['message_sha256']!=digest({k:v for k,v in m.items()if k!='message_sha256'})):return False
            if run is None:run=m['planning_run_id']
            if run!=m['planning_run_id']:return False
            reply=m['in_reply_to']
            if reply is not None and(reply not in seen or any(m[k]!=seen[reply][k]for k in ('vehicle_id','task_id'))):return False
            seen[m['message_id']]=m
        return True
    except (KeyError,ValueError,TypeError):return False
