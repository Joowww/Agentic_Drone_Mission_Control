"""Fresh-checkout end-to-end demo using the actual MCP supervisor and isolated workers.

The execution backend is deterministic only. Offline security fixtures never authorize physical flight.
"""
from __future__ import annotations
import argparse
import asyncio
from datetime import datetime,timezone,timedelta
import hashlib
import json
from pathlib import Path
import shutil
import sys
import subprocess
import tempfile
import time
import uuid

from mission_control.execution import coordinator as mv
from mission_control.authorization import approval
from mission_control.domain import plans
from mission_control.adapters.safeflight.fleet_exchange import FleetReader, envelope

TEXT=('Planifica una inspección de la zona con dos drones y un rover. Divide la zona en dos sectores aéreos y el '
      'rover visita tres puntos terrestres a 0,1 m/s como máximo, con tramos de 1 m como máximo, sin volver al origen.')
ROOT=Path(__file__).resolve().parents[2]
SCENARIO='multiagent/fixtures/supervisor/gazebo_joint_demo.scenario.json'


def save(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,sort_keys=True,indent=2,ensure_ascii=False,allow_nan=False)+'\n')


class PipelineError(Exception):
    def __init__(self,stage,reason):self.stage,self.reason=stage,reason;super().__init__(reason)


def decode(result,stage):
    if result.is_error:raise PipelineError(stage,'MCP_TOOL_ERROR')
    return result.structured_content or json.loads(result.content[0].text)


def exchange_from_run(out,manifest,run,analyses,approvals):
    bindings={v['vehicle_id']:dict(sysid=mv.BASELINE_FLEET[v['vehicle_id']]['sysid'],link_id='sim-link-'+v['vehicle_id'],
          plan_hash=v['plan']['sha256'],vehicle_class=v['vehicle_class'])for v in manifest['vehicles']}
    reader=FleetReader(manifest['mission_id'],run['execution_id'],bindings);messages=[]
    analysis={a['vehicle_id']:a for a in analyses}
    for vid,record in run['vehicles'].items():
        sequence=0
        def emit(typ,payload):
            nonlocal sequence
            sequence+=1
            m=envelope(mission_id=manifest['mission_id'],run_id=run['execution_id'],vehicle_id=vid,binding=bindings[vid],
                       plan_hash=bindings[vid]['plan_hash'],sequence=sequence,typ=typ,payload=payload)
            r=reader.consume(m)
            if r['status']!='ACCEPTED':raise PipelineError('fleet_exchange',r['reason'])
            messages.append(m)
        emit('PLAN_ASSIGNED',dict(artifact_sha256=bindings[vid]['plan_hash'],format='QGC_PLAN'))
        emit('VALIDATION_RESULT',dict(status=analysis[vid]['status'],authorized_for_execution=False,errors=analysis[vid]['errors']))
        emit('AUTHORIZATION_STATUS',dict(state='APPROVED',approval_id=approvals[vid]['approval_id'],source='TEST_FIXTURE',
                                          expires_at=approvals[vid]['expires_at_utc']))
        samples=[];trace=Path(run['run_dir'])/(vid+'.trace.jsonl')
        if trace.exists():samples=[json.loads(l)for l in trace.read_text().splitlines()]
        ordered=[]
        for sample in samples:ordered.append((sample['t'],0,'TELEMETRY',dict(sample_t_s=sample['t'],latitude_deg=sample['lat'],
                longitude_deg=sample['lon'],relative_height_m=sample['alt'])))
        for event in (record.get('result')or{}).get('events',[]):
            label=event.get('label','').split(' ',1)[0];t=event['t']
            if event['type']=='MODEL_STATE':
                if event.get('stopped')and bindings[vid]['vehicle_class']=='ArduRover':ordered.append((t,2,'EXECUTION_EVENT',dict(event='STOP_OBSERVED',sample_t_s=t,detail='Kinematic adapter state')))
                ordered.append((t,3,'EXECUTION_EVENT',dict(event='ARM_OBSERVED'if event['armed']else'DISARM_OBSERVED',sample_t_s=t,detail='Kinematic adapter state')))
            elif event['type']=='STEP':
                typ={'TAKEOFF':'TAKEOFF_OBSERVED','WAYPOINT':'WAYPOINT_REACHED','LAND':'LAND_OBSERVED','RTL':'RTL_OBSERVED'}[label]
                ordered.append((t,1,'EXECUTION_EVENT',dict(event=typ,sample_t_s=t,detail='Recorded model step')))
                if label in('LAND','RTL'):ordered.append((t,2,'EXECUTION_EVENT',dict(event='LANDED_OBSERVED',sample_t_s=t,detail='Model terminal at ground height')))
            elif event['type']=='COMMUNICATION_LOST':ordered.append((t,1,'EXECUTION_EVENT',dict(event='CONNECTION_LOST',sample_t_s=t,detail='Simulated fault injection')))
        for _,_,typ,payload in sorted(ordered,key=lambda x:(x[0],x[1])):emit(typ,payload)
        status=record['status'];completed=status=='COMPLETED'
        emit('END_STATE',dict(state='COMPLETED_SIMULATED_ADAPTERS'if completed else status,completion_confirmed=completed))
    directory=out/'fleet';directory.mkdir()
    (directory/'messages.jsonl').write_text(''.join(json.dumps(m,sort_keys=True)+'\n'for m in messages))
    save(directory/'bindings.json',bindings);save(directory/'snapshot.json',reader.snapshot());save(directory/'audit.json',reader.audit)
    return dict(messages=len(messages),refused=0,commands_sent=0,authority_granted=False)


async def run(out,*,text=TEXT,operator='offline-demo-fixture',fault=None,backend='deterministic'):
    from mcp import ClientSession,StdioServerParameters
    from mcp.client.stdio import stdio_client
    if out.exists():raise FileExistsError('output directory must be new')
    out.mkdir(parents=True);execution_id=mv.new_execution_id()
    result=dict(schema='tfg.pipeline-demo/1',run_id=execution_id,mission_id=None,status='STARTING',
        interpretation='DETERMINISTIC_INTERPRETATION_NO_NEW_LLM_INFERENCE',backend=backend,
        data_kind='SIMULATED_ADAPTER',stages=[],physical_commands_sent=0,opik_remote_sent=False,errors=[])
    source_files=[Path(__file__),Path(mv.__file__),ROOT/'src/mission_control/adapters/safeflight/fleet_exchange.py',
        ROOT/'src/mission_control/execution/completion.py',ROOT/'src/mission_control/observation/fleet_replay.py',
        ROOT/'src/mission_control/observation/evidence_bundle.py',ROOT/'experiments/agent_sandbox/pilot/validator.py',
        ROOT/'experiments/agent_sandbox/pilot/worker.py']
    result['source']=dict(files_sha256={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest()for p in source_files})
    try:
        result['source']['git_head']=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
        result['source']['code_dirty']=bool(subprocess.check_output(['git','status','--porcelain','--',*[str(p.relative_to(ROOT))for p in source_files]],cwd=ROOT,text=True).strip())
    except subprocess.CalledProcessError:
        result['source']['git_head']=None;result['source']['code_dirty']=None
    async def call(session,name,arguments,stage):
        started=time.perf_counter();entry=dict(schema='tfg.pipeline.rpc/1',tool=name,stage=stage,run_id=execution_id,
            mission_id=result['mission_id'],vehicle_id=arguments.get('vehicle_id'),
            arguments_sha256=hashlib.sha256(json.dumps(arguments,sort_keys=True).encode()).hexdigest())
        try:
            reply=await session.call_tool(name,arguments)
            value=decode(reply,stage);entry['status']='OK';return value
        except Exception as error:
            entry.update(status='ERROR',error_type=type(error).__name__)
            if isinstance(error,PipelineError):raise
            raise PipelineError(stage,'MCP_TOOL_ERROR:'+type(error).__name__)from error
        finally:
            entry['duration_s']=time.perf_counter()-started
            with(out/'protocol-calls.jsonl').open('a')as f:f.write(json.dumps(entry,sort_keys=True)+'\n')
    def copy_missing(source,target):
        for path in Path(source).rglob('*'):
            dest=target/path.relative_to(source)
            if path.is_dir():dest.mkdir(parents=True,exist_ok=True)
            elif not dest.exists():dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,dest)
    def record(name,status='PASS',**detail):
        result['stages'].append(dict(stage=name,status=status,at=datetime.now(timezone.utc).isoformat(),**detail))
        save(out/'pipeline.json',result)
    try:
        record('request_received',request=text)
        with tempfile.TemporaryDirectory(prefix='tfg-mission-pipeline-')as private:
            params=StdioServerParameters(command=sys.executable,args=['-B','-m','mission_control.adapters.hermes.mcp_server'],cwd=ROOT,
                env={'TFG_SUPERVISOR_OUT':private,'TFG_SUPERVISOR_SCENARIO':SCENARIO,'TFG_PLAN_ANALYSIS':'1',
                     'TFG_LLM_PROVIDER':'','TFG_SUPERVISOR_RUN_ID':execution_id})
            record('mcp_connection',status='STARTED')
            async with stdio_client(params)as(read,write):
                async with ClientSession(read,write)as session:
                    await session.initialize();record('mcp_connected',transport='ACTUAL_STDIO')
                    start=time.perf_counter()
                    planned=await call(session,'supervisor_plan_mission',{'text':text},'planning')
                    result['mission_id']=planned.get('mission_id');result['planning_run_id']=planned.get('run_id')
                    record('planning',status=planned['status'],duration_s=time.perf_counter()-start)
                    if planned['status']!='PLANNED':raise PipelineError('planning','; '.join(planned.get('reasons',[]))or planned['status'])
                    copy_missing(planned['mission_dir'],out/'mission')
                    analyses=[]
                    if fault=='tool-error':await call(session,'intentionally_unavailable_tool',{},'analysis_mcp')
                    for vehicle in planned['vehicles']:
                        analyses.append(await call(session,'supervisor_analyze_plan',dict(mission_id=planned['mission_id'],vehicle_id=vehicle['vehicle_id']),'analysis_mcp'))
                    record('analysis_mcp',statuses={a['vehicle_id']:a['status']for a in analyses})
                    save(out/'mcp-analysis.json',analyses)
                    checked=await call(session,'supervisor_get_manifest',{'mission_id':planned['mission_id']},'manifest')
                    if checked['status']!='INTACT':raise PipelineError('manifest','MCP_MANIFEST_MODIFIED')
                    copy_missing(planned['mission_dir'],out/'mission')
                    shutil.copyfile(Path(private)/'mcp_calls.jsonl',out/'mcp-calls.jsonl')
            if any(a['status']!='VALIDATED'for a in analyses):raise PipelineError('mission_validation','ISOLATED_CHECK_DID_NOT_VALIDATE')
        manifest=checked['manifest'];result['vehicles']=[dict(vehicle_id=v['vehicle_id'],plan_hash=v['plan']['sha256'])for v in manifest['vehicles']]
        if fault=='tampered-plan':
            p=out/'mission'/manifest['vehicles'][0]['plan']['path'];p.chmod(0o644);p.write_bytes(p.read_bytes()+b'\n')
        _,problems=plans.check_manifest(out/'mission')
        if problems:raise PipelineError('integrity_before_authorization','; '.join(problems))
        record('integrity_before_authorization',manifest_hash=manifest['manifest_sha256'])
        if backend!='deterministic':raise PipelineError('backend_admission','NO_INDEPENDENT_AUTHORIZED_SITL_SESSION_CONFIGURED')
        now=datetime.now(timezone.utc);fixture_time=now-timedelta(minutes=10)if fault=='expired-approval'else now
        approvals={v['vehicle_id']:approval.record(manifest,v['vehicle_id'],operator_id=operator,session_id=execution_id,
            session_expires_at=fixture_time+timedelta(minutes=5),at=fixture_time,valid_for_s=300,
            statement='Offline deterministic demonstration; no operational permission',source='TEST_FIXTURE')for v in manifest['vehicles']}
        save(out/'authorization-fixtures.json',approvals)
        for vid,rec in approvals.items():
            errors=mv.check_approval(rec,mission_id=manifest['mission_id'],vehicle_id=vid,plan_sha256=next(v['plan']['sha256']for v in manifest['vehicles']if v['vehicle_id']==vid),execution_id=execution_id,manifest=manifest)
            if errors:raise PipelineError('authorization','; '.join(errors))
        record('authorization',source='TEST_FIXTURE_OFFLINE_TEST_ONLY',operational_authority=False)
        link={fault[5:]:1}if fault and fault.startswith('link-')else{}
        adapter=mv.DeterministicSimAdapter(link_loss=link,delays={('drone_01','open'):.01}if fault=='timeout-open'else{},leak={'drone_02'}if fault=='close-leak'else None)
        start=time.perf_counter()
        observed=mv.run_mission(out/'mission',adapter,approvals,execution_id=execution_id,out_root=out/'runs',
            cancel_vehicles={'drone_01'}if fault=='partial-cancel'else None,timeouts={'open_s':.001}if fault=='timeout-open'else None)
        result['status']=observed['global'];record('execution',status=observed['global'],duration_s=time.perf_counter()-start,
                                                 root_failure_vehicles=observed['root_failure_vehicles'])
        if observed['global']!='COMPLETED_SIMULATED_ADAPTERS':result['errors'].append(dict(stage='execution',reason=observed['global'],vehicles=observed['root_failure_vehicles']))
        if fault=='reused-approval':
            try:mv.run_mission(out/'mission',mv.DeterministicSimAdapter(),approvals,execution_id=execution_id,out_root=out/'runs')
            except mv.RunRefused as error:record('replay_guard',status='REFUSED_AS_EXPECTED',reason=str(error))
            else:raise PipelineError('replay_guard','REPLAY_WAS_NOT_REFUSED')
        fleet=exchange_from_run(out,manifest,observed,analyses,approvals);record('fleet_exchange',**fleet)
        from experiments.agent_sandbox.pilot.flight_metrics import export_simulated_run
        export_simulated_run(Path(observed['run_dir']),out/'telemetry');record('telemetry_export',source='RECORDED_KINEMATIC_SAMPLES',battery='NOT_AVAILABLE')
        result['execution']=observed
        result['correlation']=dict(mission_id=manifest['mission_id'],run_id=execution_id,planning_run_id=planned['run_id'],
            analysis_run_ids={a['vehicle_id']:a['run_id']for a in analyses},
            plan_hashes={v['vehicle_id']:v['plan']['sha256']for v in manifest['vehicles']})
        record('report',status=result['status'])
    except PipelineError as error:
        result.update(status='BLOCKED');result['errors'].append(dict(stage=error.stage,reason=error.reason));record(error.stage,status='FAILED',reason=error.reason)
    except Exception as error:
        from mission_control.tracing.trace import redact
        def nested_failure(value):
            if isinstance(value,PipelineError):return value
            for child in getattr(value,'exceptions',[]):
                found=nested_failure(child)
                if found:return found
            return None
        failure=nested_failure(error)
        if failure:
            result.update(status='BLOCKED');result['errors'].append(dict(stage=failure.stage,reason=failure.reason))
            record(failure.stage,status='FAILED',reason=failure.reason)
        else:
            result.update(status='TOOL_ERROR');result['errors'].append(dict(stage=result['stages'][-1]['stage']if result['stages']else'setup',reason=redact(str(error)),error_type=type(error).__name__))
    result['limitations']=['No new LLM inference','No real SITL or hardware execution','Security approvals are TEST_FIXTURE only',
        'MCP and local restricted workers actually executed','Remote observability not sent','Native planning/analysis run IDs preserved in correlation map']
    save(out/'pipeline.json',result)
    files={str(p.relative_to(out)):hashlib.sha256(p.read_bytes()).hexdigest()for p in sorted(out.rglob('*'))if p.is_file()and not any(part.startswith('.')for part in p.relative_to(out).parts)}
    save(out/'artifacts.json',dict(schema='tfg.pipeline-artifacts/1',files=files))
    return result


def refresh_artifacts(out):
    files={str(p.relative_to(out)):hashlib.sha256(p.read_bytes()).hexdigest()for p in sorted(out.rglob('*'))
           if p.is_file()and p!=out/'artifacts.json'and not any(part.startswith('.')for part in p.relative_to(out).parts)}
    save(out/'artifacts.json',dict(schema='tfg.pipeline-artifacts/1',files=files))


def replay_bundle(source,out):
    """A new replay report around unchanged recorded bytes. No planning or execution is invoked."""
    from mission_control.observation.evidence_bundle import VerifiedBundle
    from mission_control.observation.fleet_replay import from_pipeline
    if out.exists():raise FileExistsError('output directory must be new')
    try:
        bundle=VerifiedBundle(source);bundle.verify();recorded=bundle.json('pipeline.json')
        session=from_pipeline(source,out/'fleet-v2')
        for name in bundle.files:
            target=out/'source'/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(bundle.read(name))
        save(out/'source/artifacts.json',bundle.index)
        result=dict(schema='tfg.pipeline-demo/1',mission_id=recorded['mission_id'],run_id=session['replay_id'],
            status='REPLAY_FINISHED',data_kind='OFFLINE_REPLAY',source_data_kind=recorded['data_kind'],
            interpretation='RECORDED_REQUEST_AND_PLANNING_NO_NEW_INFERENCE',physical_commands_sent=0,opik_remote_sent=False,
            stages=[dict(stage='source_evidence_integrity',status='PASS'),dict(stage='offline_replay',status='REPLAY_FINISHED')],
            recorded_stages=recorded['stages'],recorded_execution=recorded['execution'],recorded_result=recorded['status'],
            correlation=dict(mission_id=recorded['mission_id'],run_id=session['replay_id'],source_execution_id=session['source_run_id'],
                             source_correlation=recorded.get('correlation')),errors=[],
            limitations=session['limits']+['Source decisions and authorizations are recorded history only'])
    except(Exception)as error:
        from mission_control.tracing.trace import redact
        out.mkdir(parents=True,exist_ok=True)
        result=dict(schema='tfg.pipeline-demo/1',mission_id=None,run_id='REPLAY-'+uuid.uuid4().hex[:12],
            status='BLOCKED',data_kind='OFFLINE_REPLAY',interpretation='NO_NEW_INFERENCE',physical_commands_sent=0,opik_remote_sent=False,
            stages=[dict(stage='source_evidence_integrity',status='FAILED')],
            errors=[dict(stage='source_evidence_integrity',reason=redact(str(error)),error_type=type(error).__name__)],
            limitations=['No new execution attempted'])
    save(out/'pipeline.json',result);refresh_artifacts(out);return result


def replay_telemetry(source,out,*,sysid,link_id,vehicle_class):
    from mission_control.observation.fleet_replay import from_telemetry
    if out.exists():raise FileExistsError('output directory must be new')
    try:
        session=from_telemetry(source,out/'fleet-v2',sysid=sysid,link_id=link_id,vehicle_class=vehicle_class)
        metrics=json.loads((out/'fleet-v2/source/metrics.json').read_bytes())
        result=dict(schema='tfg.pipeline-demo/1',mission_id=session['mission_id'],run_id=session['replay_id'],status='REPLAY_FINISHED',
            data_kind='OFFLINE_REPLAY',source_data_kind=next(iter(session['bindings'].values()))['source_data_kind'],
            interpretation='RECORDED_TELEMETRY_EXPORT_NO_NEW_PLANNING_OR_EXECUTION',physical_commands_sent=0,opik_remote_sent=False,
            stages=[dict(stage='telemetry_source_validation',status='PASS'),dict(stage='offline_replay',status='REPLAY_FINISHED')],
            recorded_result=metrics.get('state',metrics.get('mission_completion','NOT_RECORDED')),telemetry_source='fleet-v2/source',
            correlation=dict(mission_id=session['mission_id'],run_id=session['replay_id'],source_execution_id=session['source_run_id'],
                             source_identity_origin=session['identity_origin']),errors=[],
            limitations=session['limits']+['A telemetry export alone does not confirm a complete mission','No .plan is fabricated for a recording without one'])
    except Exception as error:
        from mission_control.tracing.trace import redact
        out.mkdir(parents=True,exist_ok=True)
        result=dict(schema='tfg.pipeline-demo/1',mission_id=None,run_id='REPLAY-'+uuid.uuid4().hex[:12],status='BLOCKED',
            data_kind='OFFLINE_REPLAY',interpretation='NO_NEW_INFERENCE',physical_commands_sent=0,opik_remote_sent=False,
            stages=[dict(stage='telemetry_source_validation',status='FAILED')],errors=[dict(stage='telemetry_source_validation',reason=redact(str(error)))],
            limitations=['No new execution attempted'])
    save(out/'pipeline.json',result);refresh_artifacts(out);return result


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--out',type=Path,required=True);p.add_argument('--text',default=TEXT)
    p.add_argument('--operator',default='offline-demo-fixture');p.add_argument('--backend',choices=['deterministic','real-sitl'],default='deterministic')
    p.add_argument('--fault',choices=['tool-error','tampered-plan','expired-approval','reused-approval','link-drone_01','link-drone_02','link-rover_01','timeout-open','partial-cancel','close-leak'])
    replay=p.add_mutually_exclusive_group()
    replay.add_argument('--telemetry-export',type=Path,help='replay an existing metrics/trajectory export without inventing a plan')
    p.add_argument('--sysid',type=int);p.add_argument('--link-id');p.add_argument('--vehicle-class',choices=['ArduCopter','ArduRover'])
    replay.add_argument('--replay-bundle',type=Path,help='read-only replay of a previously recorded bundle; no new planning or execution')
    p.add_argument('--evaluate',action='store_true',help='append the independent layered evaluation')
    a=p.parse_args()
    is_replay=bool(a.replay_bundle or a.telemetry_export)
    if a.telemetry_export and(not a.sysid or not a.link_id or not a.vehicle_class):p.error('telemetry export needs explicit identity and class')
    if is_replay and(a.fault or a.backend!='deterministic'or a.evaluate):p.error('replay cannot be combined with new execution or evaluation flags')
    if a.telemetry_export:r=replay_telemetry(a.telemetry_export,a.out,sysid=a.sysid,link_id=a.link_id,vehicle_class=a.vehicle_class)
    else:r=replay_bundle(a.replay_bundle,a.out)if a.replay_bundle else asyncio.run(run(a.out,text=a.text,operator=a.operator,backend=a.backend,fault=a.fault))
    if not is_replay and'execution'in r:
        from mission_control.observation.fleet_replay import from_pipeline
        try:
            mirror=from_pipeline(a.out,a.out/'fleet-v2');r['fleet_v2_replay_id']=mirror['replay_id']
            r['stages'].append(dict(stage='fleet_v2_export',status='PASS'))
        except Exception as error:
            from mission_control.tracing.trace import redact
            r['status']='REPORT_INCOMPLETE';r['errors'].append(dict(stage='fleet_v2_export',reason=redact(str(error)),error_type=type(error).__name__))
            r['stages'].append(dict(stage='fleet_v2_export',status='FAILED'))
        save(a.out/'pipeline.json',r);refresh_artifacts(a.out)
    if a.evaluate and r['status']=='COMPLETED_SIMULATED_ADAPTERS':
        from experiments.fleet_evaluation.evaluate import evaluate
        evaluated=evaluate(a.out/'evaluation')
        r['evaluation_summary']=evaluated['summary'];save(a.out/'pipeline.json',r)
        files={str(p.relative_to(a.out)):hashlib.sha256(p.read_bytes()).hexdigest()for p in sorted(a.out.rglob('*'))if p.is_file()and p.name!='artifacts.json'and not any(part.startswith('.')for part in p.relative_to(a.out).parts)}
        save(a.out/'artifacts.json',dict(schema='tfg.pipeline-artifacts/1',files=files))
    print(json.dumps({k:r.get(k)for k in ('mission_id','run_id','status','errors','physical_commands_sent')},indent=2))
    return 0 if r['status']in{'COMPLETED_SIMULATED_ADAPTERS','REPLAY_FINISHED'}else 2


if __name__=='__main__':raise SystemExit(main())
