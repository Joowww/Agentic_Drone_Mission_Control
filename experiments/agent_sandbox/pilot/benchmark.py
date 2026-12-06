"""Repeated measurements; runtime unavailable stays missing, never substituted by mocks."""
import asyncio
import copy
import json
from pathlib import Path
import statistics
import time
from experiments.agent_sandbox.pilot.contract import request_for
from experiments.agent_sandbox.pilot.local import LocalExecutor
from experiments.agent_sandbox.pilot.opensandbox_executor import OpenSandboxExecutor
from experiments.agent_sandbox.pilot.validator import canonical, digest


def dataset(raw):
    p=json.loads(raw)
    def changed(fn):
        q=copy.deepcopy(p);fn(q);return canonical(q)
    return [
      ('valid',raw,{},'VALIDATED','SYNTHETIC_SCENARIO_RECORDED_PLAN'),
      ('battery_insufficient',raw,{'battery_percent':5},'REJECTED','SYNTHETIC'),
      ('wind_excessive',raw,{'wind_mps':20},'REJECTED','SYNTHETIC'),
      ('malformed',b'{',{},'REJECTED','SYNTHETIC'),
      ('forbidden_coordinates',raw,{'forbidden_boxes':[[-36,149,-35,150]]},'REJECTED','SYNTHETIC'),
      ('excessive_speed',changed(lambda q:q['mission'].update(cruiseSpeed=99)),{},'REJECTED','SYNTHETIC'),
      ('rover_outside_bounds',raw,{'bbox':[0,0,1,1]},'REJECTED','SYNTHETIC'),
      ('tool_timeout',raw,{},'TIMEOUT','SYNTHETIC_FAULT_INJECTION'),
      ('unauthorized_execution',raw,{},'REJECTED','SYNTHETIC'),
      ('multi_vehicle_payload',canonical({'vehicles':[p,p]}),{},'REJECTED','SYNTHETIC_UNSUPPORTED_PROFILE')]


def run(raw,root,repetitions=5):
    local=LocalExecutor(Path(root)/'runs')
    records=[]
    for name,data,constraints,expected,kind in dataset(raw):
        for index in range(repetitions):
            request=request_for(data,mission_id='benchmark-'+name,constraints=constraints,
                                timeout_s=.15 if name=='tool_timeout' else 2)
            if name=='unauthorized_execution': request['operation']='EXECUTE_PHYSICAL_MISSION'
            response=local.run(request,_test_mode='sleep' if name=='tool_timeout' else 'validate')
            analysis=response.get('analysis',{})
            stable={k:analysis.get(k) for k in ['status','errors','metrics','waypoints','plan_hash']}
            records.append(dict(case=name,iteration=index,executor=local.name,data_kind=kind,
                expected=expected,correct=response['status']==expected,
                semantic_hash=digest(canonical(stable)),request_hash=digest(canonical(request)),response=response))
    remote=asyncio.run(OpenSandboxExecutor().run(request_for(raw)))
    metrics={}
    for name in ('initialization_s','validation_s','cpu_s','peak_rss_kib'):
        values=[row['response']['metrics'][name] for row in records if name in row['response']['metrics']]
        metrics[name]={'n':len(values),'median':statistics.median(values),'min':min(values),'max':max(values)} if values else None
    consistency={name:len({row['semantic_hash'] for row in records if row['case']==name})==1 for name,*_ in dataset(raw)}
    return dict(schema='tfg.sandbox.benchmark/1',synthetic_cases=10,repetitions=repetitions,
        records=records,summary=dict(trials=len(records),correct=sum(r['correct'] for r in records),
            accepted=sum(r['response']['status']=='VALIDATED' for r in records),
            rejected=sum(r['response']['status']=='REJECTED' for r in records),
            timeouts=sum(r['response']['status']=='TIMEOUT' for r in records),
            cleanup_failures=sum(not r['response']['cleanup_confirmed'] for r in records),
            metrics=metrics,semantic_consistency=consistency,
            planning_latency_s=None,planning_latency_reason='No planner invoked by this experiment'),
        opensandbox=dict(status='NOT_EXECUTED',reason='INDEPENDENT_RUNTIME_NOT_CONFIGURED',
                         availability_check=remote,comparative_latency=None),
        interpretation='Ten synthetic cases and repeated implementation trials; not a statistical evaluation of mission safety.')
