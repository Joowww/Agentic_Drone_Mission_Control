"""Opt-in advisory integration, correlation and deterministic-adapter failure boundaries."""
import copy
import hashlib
import json
from pathlib import Path
from threading import Event

import pytest

from mission_control.supervisor.graph import Supervisor
from mission_control.execution import coordinator as mv
from mission_control.tracing.events import from_spans, verify
from mission_control.safety.plan_analysis import AnalysisConfig, analyze_plan
from mission_control.tracing.trace import Tracer

ROOT = Path(__file__).resolve().parents[1]
SCENARIO = ROOT / 'multiagent/fixtures/supervisor/gazebo_joint_demo.scenario.json'
PLAN = ROOT / 'experiments/agent_sandbox/fixtures/recorded_rover.plan'
TEXT = ('Planifica una inspección de la zona con dos drones y un rover. Divide la zona en dos sectores aéreos y el '
        'rover visita tres puntos terrestres a 0,1 m/s como máximo, con tramos de 1 m como máximo, sin volver al origen.')


def analyze(tmp_path, raw=None, config=None, **kw):
    return analyze_plan(PLAN.read_bytes() if raw is None else raw, config=config or AnalysisConfig(True),
                        evidence_dir=tmp_path/'analysis', mission_id='M', vehicle_id='rover_01', run_id='R', **kw)


def test_default_disabled_no_worker_or_evidence(tmp_path):
    r = analyze(tmp_path, config=AnalysisConfig())
    assert r['status'] == 'DISABLED' and not (tmp_path/'analysis').exists()
    assert r['authorized_for_execution'] is False


def test_real_copied_plan_roundtrip_and_hashes(tmp_path):
    r = analyze(tmp_path)
    assert r['status'] == 'VALIDATED', r
    d = Path(r['evidence_dir'])
    assert (d/'input.plan').read_bytes() == PLAN.read_bytes()
    response = json.loads((d/'response.json').read_bytes())
    from experiments.agent_sandbox.pilot.validator import canonical, digest
    assert digest(canonical({k:v for k,v in response.items() if k != 'output_hash'})) == r['output_hash']
    assert digest((d/'response.json').read_bytes()) == r['response_sha256']
    assert r['input_sha256'] == hashlib.sha256(PLAN.read_bytes()).hexdigest()
    assert response['cleanup_confirmed'] and r['authorized_for_execution'] is False


@pytest.mark.parametrize('raw,config,status', [(b'{}', AnalysisConfig(True), 'REJECTED'),
    (b'{}', AnalysisConfig(True, 'opensandbox'), 'SANDBOX_UNAVAILABLE')])
def test_distinct_results(tmp_path, raw, config, status):
    assert analyze(tmp_path, raw, config)['status'] == status


def test_integrity_error_never_passes(tmp_path, monkeypatch):
    from experiments.agent_sandbox.pilot.local import LocalExecutor
    monkeypatch.setattr(LocalExecutor, 'run', lambda *a, **k: dict(status='VALIDATED', output_hash='tampered'))
    r = analyze(tmp_path)
    assert r['status'] == 'TOOL_ERROR' and not r['authorized_for_execution']


def test_executor_failure_redacts_secrets(tmp_path, monkeypatch):
    from experiments.agent_sandbox.pilot.local import LocalExecutor
    def fail(*a, **k): raise RuntimeError('Bearer secret-credential')
    monkeypatch.setattr(LocalExecutor, 'run', fail)
    r = analyze(tmp_path)
    assert r['status'] == 'TOOL_ERROR' and 'secret-credential' not in json.dumps(r)


def test_timeout_preserved(tmp_path, monkeypatch):
    from experiments.agent_sandbox.pilot.local import LocalExecutor
    from experiments.agent_sandbox.pilot.validator import canonical, digest
    def run(self, request):
        body = dict(status='TIMEOUT', plan_hash=request['plan_hash'], authorized_for_execution=False)
        return dict(body, output_hash=digest(canonical(body)))
    monkeypatch.setattr(LocalExecutor, 'run', run)
    assert analyze(tmp_path)['status'] == 'TIMEOUT'


def test_event_order_correlation_integrity_and_redaction():
    tracer = Tracer(mission_id='M', run_id='R')
    with tracer.span('supervisor', 'agent', 'planning', model={'provider':'fixture'},
                     inputs={'api_key':'secret', 'note':'Bearer private'}) as parent:
        with tracer.span('supervisor', 'tool', 'mcp', inputs={'vehicle_id':'v','plan_hash':'a'*64}): pass
        tracer.output(parent, {'status':'PLANNED'})
    events = from_spans(tracer.records)
    assert verify(events)
    assert events[0]['name'] == 'planning' and events[-1]['name'] == 'planning'
    assert events[1]['vehicle_id'] == 'v' and events[1]['plan_hash'] == 'a'*64
    assert all(e['mission_id']=='M' and e['run_id']=='R' for e in events)
    assert 'Bearer private' not in json.dumps(events) and '"secret"' not in json.dumps(events)
    for mutation in ('modify', 'reorder', 'delete'):
        broken = copy.deepcopy(events)
        if mutation=='modify': broken[1]['status']='APPROVED'
        if mutation=='reorder': broken[0],broken[1] = broken[1],broken[0]
        if mutation=='delete': del broken[1]
        assert not verify(broken)


@pytest.fixture
def mission(tmp_path):
    result = Supervisor(SCENARIO, out_root=tmp_path/'missions').plan(TEXT)
    assert result['status'] == 'PLANNED'
    return Path(result['mission_dir'])


def permissions(mission, ex):
    m = json.loads((mission/'manifest.json').read_bytes())
    return {v['vehicle_id']:mv.approve(m['mission_id'], v['vehicle_id'], v['plan']['sha256'],ex,'test-operator')
            for v in m['vehicles']}


def test_plan_backend_unavailable_does_not_change_main_result(tmp_path):
    r = Supervisor(SCENARIO, out_root=tmp_path, analysis_config=AnalysisConfig(True, 'opensandbox')).plan(TEXT)
    assert r['status']=='PLANNED'
    assert len(r['experimental_analysis']) == 3
    assert all(x['status']=='SANDBOX_UNAVAILABLE' for x in r['experimental_analysis'])
    assert json.loads((Path(r['mission_dir'])/'proposal.json').read_bytes())['movement_authorized'] is False


def test_default_plan_has_no_analysis(mission):
    assert not (mission/'analysis').exists()
    assert verify([json.loads(l) for l in (mission/'trace/events.jsonl').read_text().splitlines()])


def test_three_analyses_and_independent_approval_hashes(mission,tmp_path):
    ex = mv.new_execution_id()
    approvals = permissions(mission,ex)
    approvals['drone_02']['plan_sha256']='0'*64
    r = mv.run_mission(mission,mv.DeterministicSimAdapter(), approvals, execution_id=ex,
                       analysis_config=AnalysisConfig(True), out_root=tmp_path/'runs')
    assert all('experimental_analysis' in v for v in r['vehicles'].values())
    assert r['vehicles']['drone_02']['status']=='REFUSED'
    assert r['vehicles']['rover_01']['status']=='BLOCKED_DEPENDENCY'
    events = [json.loads(l) for l in (Path(r['run_dir'])/'observability/events.jsonl').read_text().splitlines()]
    assert verify(events)
    assert {e['vehicle_id'] for e in events if e['vehicle_id']} == set(r['vehicles'])


def test_cancel_before_start_sends_nothing(mission):
    cancel = Event();cancel.set();ex=mv.new_execution_id()
    r=mv.run_mission(mission,mv.DeterministicSimAdapter(),permissions(mission,ex),execution_id=ex,cancel=cancel)
    assert r['commands_delivered']==0 and all(v['status']=='CANCELLED' for v in r['vehicles'].values())


def test_partial_cancel_closes_session_and_blocks_dependents(mission):
    cancel=Event()
    class Partial(mv.DeterministicSimAdapter):
        def execute(self,vid,*args):
            result=super().execute(vid,*args)
            cancel.set()
            return result
    ex=mv.new_execution_id();adapter=Partial()
    r=mv.run_mission(mission,adapter,permissions(mission,ex),execution_id=ex,cancel=cancel)
    assert r['vehicles']['drone_01']['status']=='COMPLETED'
    assert r['vehicles']['drone_02']['status']=='CANCELLED'
    assert r['vehicles']['rover_01']['status']=='CANCELLED'
    assert all(not s['open'] for s in adapter.sessions.values())
    assert r['global']=='INCOMPLETE'


def test_unexpected_adapter_error_closes_and_recovery_uses_new_run(mission):
    class Broken(mv.DeterministicSimAdapter):
        def execute(self,*args): raise RuntimeError('adapter offline')
    ex=mv.new_execution_id();adapter=Broken()
    r=mv.run_mission(mission,adapter,permissions(mission,ex),execution_id=ex)
    assert r['global']=='FAILED' and all(not s['open'] for s in adapter.sessions.values())
    ex2=mv.new_execution_id()
    recovered=mv.run_mission(mission,mv.DeterministicSimAdapter(),permissions(mission,ex2),execution_id=ex2)
    assert recovered['global']=='COMPLETED_SIMULATED_ADAPTERS'
    with pytest.raises(mv.RunRefused):
        mv.run_mission(mission,mv.DeterministicSimAdapter(),permissions(mission,ex),execution_id=ex)


def test_equal_timestamp_order_and_tail_anchor():
    t=Tracer(mission_id='M',run_id='R')
    with t.span('s','agent','parent'):
        with t.span('s','tool','child'):pass
    for s in t.records:
        s['started_utc']=s['ended_utc']='2026-11-27T00:00:00+00:00'
        s['duration_s']=0
    events=from_spans(t.records)
    assert [(e['name'],e['event'])for e in events]==[
        ('parent','agent.start'),('child','tool.start'),('child','tool.end'),('parent','agent.end')]
    assert verify(events,expected_head=events[-1]['event_hash'],expected_count=4)
    assert not verify(events[:-1],expected_head=events[-1]['event_hash'],expected_count=4)


def test_disabled_flag_ignores_unrelated_experimental_configuration():
    assert AnalysisConfig.from_env({'TFG_PLAN_ANALYSIS_BACKEND':'invalid',
                                    'TFG_PLAN_ANALYSIS_TIMEOUT_S':'not-a-number'})==AnalysisConfig()


def test_optional_evidence_write_failure_preserves_main_planning(tmp_path,monkeypatch):
    from mission_control.domain import plans
    original=plans.write_json
    def write(path,value):
        if Path(path).parent.name=='analysis':raise OSError('synthetic unavailable evidence destination')
        return original(path,value)
    monkeypatch.setattr(plans,'write_json',write)
    r=Supervisor(SCENARIO,out_root=tmp_path,analysis_config=AnalysisConfig(True,'opensandbox')).plan(TEXT)
    assert r['status']=='PLANNED'
    assert r['experimental_analysis'][-1]['status']=='TOOL_ERROR'
    assert r['experimental_analysis'][-1]['authorized_for_execution']is False
    assert 'ANALYSIS_EVIDENCE_NOT_WRITTEN'in r['experimental_analysis'][-1]['errors']
