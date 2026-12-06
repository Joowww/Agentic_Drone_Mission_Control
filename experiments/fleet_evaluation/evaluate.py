"""Separate scientific metrics for plan constraints, mission contracts, execution evidence and transports."""
from __future__ import annotations
import argparse
import copy
import csv
from datetime import datetime,timezone,timedelta
import hashlib
import json
from pathlib import Path
import statistics
import time
from experiments.agent_sandbox.pilot.local import LocalExecutor
from experiments.agent_sandbox.pilot.contract import request_for
from mission_control.execution.completion import assess_observations
from mission_control.adapters.safeflight.fleet_exchange import FleetReader,envelope

FIXTURES=Path(__file__).with_name('fixtures')


def save(p,value):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(value,sort_keys=True,indent=2)+'\n')


def transport_cases():
    # Independent fixed scenarios and reason labels; a fixed replay clock tests freshness deterministically.
    now=datetime(2026,11,27,12,tzinfo=timezone.utc);binding=dict(sysid=1,link_id='link-1',plan_hash='a'*64)
    def msg(n=1,typ='STATE',payload=None):return envelope(mission_id='m',run_id='r',vehicle_id='v',binding=binding,plan_hash='a'*64,sequence=n,typ=typ,payload=payload or dict(state='READY'),sent_at=now.isoformat())
    base=msg();cases=[]
    for name,field,value,reason in [('version','version',2,'INCOMPATIBLE_VERSION'),('sysid','sysid',2,'VEHICLE_LINK_MISMATCH'),
        ('link','link_id','wrong-link','VEHICLE_LINK_MISMATCH'),('plan','plan_hash','b'*64,'PLAN_HASH_MISMATCH'),
        ('run','run_id','old','RUN_BINDING'),('sequence','sequence',3,'SEQUENCE_GAP_OR_REORDER'),('command','type','ARM','COMMAND_OR_TYPE_NOT_ALLOWED')]:
        m=copy.deepcopy(base);m[field]=value;cases.append((name,[m],'REFUSED',reason))
    stale=copy.deepcopy(base);stale['sent_at']=(now-timedelta(seconds=10)).isoformat();cases.append(('stale',[stale],'REFUSED','STALE_OR_FUTURE_MESSAGE'))
    future=copy.deepcopy(base);future['sent_at']=(now+timedelta(seconds=10)).isoformat();cases.append(('future',[future],'REFUSED','STALE_OR_FUTURE_MESSAGE'))
    command=copy.deepcopy(base);command['payload']['command']='TAKEOFF';cases.append(('embedded_command',[command],'REFUSED','PAYLOAD_SCHEMA'))
    cases.append(('valid_state',[base],'ACCEPTED','NONE'));cases.append(('duplicate',[base,base],'DUPLICATE','NONE'))
    changed=copy.deepcopy(base);changed['payload']['state']='OTHER';cases.append(('collision',[base,changed],'REFUSED','MESSAGE_ID_COLLISION'))
    bad=msg(typ='VALIDATION_RESULT',payload=dict(status='VALIDATED',authorized_for_execution=True));cases.append(('validation_as_authority',[bad],'REFUSED','VALIDATION_IS_NOT_AUTHORITY'))
    p=dict(state='APPROVED',approval_id='ap',source='SAFEFLIGHT',expires_at=(now-timedelta(seconds=1)).isoformat())
    cases.append(('expired_approval',[msg(typ='AUTHORIZATION_STATUS',payload=copy.deepcopy(p))],'REFUSED','EXPIRED_OR_REVOKED_APPROVAL'))
    revoked=msg(typ='REVOCATION',payload=dict(approval_id='ap',reason='fixture'));p['expires_at']=(now+timedelta(seconds=60)).isoformat()
    cases.append(('revoked_approval',[revoked,msg(2,'AUTHORIZATION_STATUS',p)],'REFUSED','EXPIRED_OR_REVOKED_APPROVAL'))
    end=msg(typ='END_STATE',payload=dict(state='COMPLETED_SIMULATED_ADAPTERS',completion_confirmed=True));cases.append(('false_completion',[end],'REFUSED','END_SEQUENCE_UNCONFIRMED'))
    for value in(-1,101):cases.append(('battery_range_'+str(value),[msg(typ='TELEMETRY',payload=dict(sample_t_s=1,battery_percent=value))],'REFUSED','TELEMETRY_RANGE'))
    return now,binding,cases


def wilson(successes, n):
    """Descriptive 95% interval per unique case; no population validity claim."""
    if not n:return None
    z=1.959963984540054;p=successes/n;den=1+z*z/n
    center=(p+z*z/(2*n))/den
    radius=z*((p*(1-p)/n+z*z/(4*n*n))**.5)/den
    return [max(0,center-radius),min(1,center+radius)]


def evaluate(out,repetitions=3,plots=True):
    if out.exists():raise FileExistsError('new evaluation directory required')
    out.mkdir(parents=True);manifest=json.loads((FIXTURES/'manifest.json').read_bytes());executor=LocalExecutor(out/'workers');rows=[]
    frozen=[]
    for case in manifest['cases']:
        p=FIXTURES/case['input'];raw=p.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=case['sha256']:raise ValueError('fixture modified')
        value=json.loads(raw);frozen.append(case)
        for rep in range(repetitions):
            start=time.perf_counter()
            if case['kind']=='plan':
                request=request_for(json.dumps(value['plan'],sort_keys=True).encode(),constraints=value['constraints'],mission_id='expanded-'+case['id'])
                response=executor.run(request);actual=response['status'];reasons=response.get('errors',[])
            else:
                response=assess_observations(value['contract'],value['report']);actual=response['status'];reasons=response['errors']
            d=out/'trials'/case['id']/str(rep);save(d/'response.json',response)
            positive={'VALIDATED','CONFIRMED_OBSERVATIONS'}
            rows.append(dict(case=case['id'],category=case['category'],repeat=rep,expected=case['expected_status'],actual=actual,
                correct=actual==case['expected_status'],reason_correct=case['expected_reason']=='NONE'and not reasons or case['expected_reason']in reasons,
                reasons=reasons,expected_positive=case['expected_status']in positive,actual_positive=actual in positive,
                classifiable=True,latency_s=time.perf_counter()-start,provenance='SYNTHETIC_REFERENCE',input_sha256=case['sha256']))
    now,binding,cases=transport_cases()
    for name,messages,expected,reason in cases:
        frozen.append(dict(id='transport_'+name,category='read_only_transport',expected_status=expected,expected_reason=reason,
                           rationale='Explicit portable contract rule; fixed replay clock, no network.',messages=messages))
        for rep in range(repetitions):
            reader=FleetReader('m','r',{'v':binding});start=time.perf_counter()
            for message in messages:observed=reader.consume(message,now=now.timestamp())
            save(out/'trials'/('transport_'+name)/str(rep)/'response.json',observed)
            rows.append(dict(case='transport_'+name,category='read_only_transport',repeat=rep,expected=expected,actual=observed['status'],
                correct=observed['status']==expected,reason_correct=reason=='NONE'and'reason'not in observed or observed.get('reason')==reason,
                reasons=[observed['reason']]if'reason'in observed else[],expected_positive=expected=='ACCEPTED',actual_positive=observed['status']=='ACCEPTED',
                classifiable=expected!='DUPLICATE',latency_s=time.perf_counter()-start,provenance='FIXED_CLOCK_SYNTHETIC_TRANSPORT',input_sha256=hashlib.sha256(json.dumps(messages,sort_keys=True).encode()).hexdigest()))
    # These fault outcomes are categorical tool results, not binary plan labels.
    for name,mode,status,reason in [('wall_timeout','sleep','TIMEOUT','WALL_TIMEOUT'),
                                  ('worker_exit','exit','TOOL_ERROR','WORKER_FAILED'),
                                  ('partial_output','partial','TOOL_ERROR','PARTIAL_OR_INVALID_OUTPUT')]:
        frozen.append(dict(id='tool_'+name,category='tool_failures',expected_status=status,expected_reason=reason,
                           rationale='Host-controlled bounded fault injection; no untrusted command execution.'))
        raw=(FIXTURES.parent.parent/'agent_sandbox/reference/v1/valid_rover.plan').read_bytes()
        for rep in range(repetitions):
            start=time.perf_counter();response=executor.run(request_for(raw,timeout_s=.15 if mode=='sleep'else 2),_test_mode=mode)
            save(out/'trials'/('tool_'+name)/str(rep)/'response.json',response)
            rows.append(dict(case='tool_'+name,category='tool_failures',repeat=rep,expected=status,actual=response['status'],
                correct=response['status']==status,reason_correct=reason in response['errors'],reasons=response['errors'],
                expected_positive=None,actual_positive=None,classifiable=False,latency_s=time.perf_counter()-start,
                provenance='ACTUAL_LOCAL_WORKER_FAULT_INJECTION',input_sha256=hashlib.sha256(raw).hexdigest()))
    import asyncio
    from multiagent.supervisor.pipeline_demo import run as pipeline
    start=time.perf_counter();observed=asyncio.run(pipeline(out/'mcp-failure',fault='tool-error'))
    errors=observed.get('errors',[])
    rows.append(dict(case='actual_mcp_tool_error',category='tool_failures',repeat=0,expected='BLOCKED',actual=observed['status'],
        correct=observed['status']=='BLOCKED',reason_correct=bool(errors and errors[0]['stage']=='analysis_mcp'),
        reasons=errors,expected_positive=None,actual_positive=None,classifiable=False,latency_s=time.perf_counter()-start,
        provenance='ACTUAL_STDIO_MCP_CONTROLLED_FAILURE',input_sha256=hashlib.sha256(b'intentionally_unavailable_tool').hexdigest()))
    frozen.append(dict(id='actual_mcp_tool_error',expected_status='BLOCKED',category='tool_failures',
                       rationale='Actual MCP request to an unavailable tool must block at analysis_mcp.'))
    summary={}
    for category in sorted({r['category']for r in rows}):
        rr=[r for r in rows if r['category']==category];unique={r['case']:r for r in rr};binary=[r for r in unique.values()if r['classifiable']]
        known={'VALIDATED','REJECTED','CONFIRMED_OBSERVATIONS','NOT_CONFIRMED','ACCEPTED','REFUSED'}
        abstentions=[r for r in binary if r['actual']not in known]
        binary=[r for r in binary if r['actual']in known]
        tp=sum(r['expected_positive']and r['actual_positive']for r in binary);tn=sum(not r['expected_positive']and not r['actual_positive']for r in binary)
        fp=sum(not r['expected_positive']and r['actual_positive']for r in binary);fn=sum(r['expected_positive']and not r['actual_positive']for r in binary)
        times=[r['latency_s']for r in rr]
        intervals=dict(precision=wilson(tp,tp+fp),recall=wilson(tp,tp+fn),accuracy=wilson(tp+tn,len(binary)))
        summary[category]=dict(unique_cases=len(unique),trials=len(rr),classifiable=len(binary),not_classifiable=len(unique)-len(binary),abstentions=len(abstentions),
            tp=tp,tn=tn,fp=fp,fn=fn,wilson_95_descriptive=intervals,precision=tp/(tp+fp)if tp+fp else None,recall=tp/(tp+fn)if tp+fn else None,
            accuracy=(tp+tn)/len(binary)if binary else None,correct_status=sum(r['correct']for r in rr),correct_reason=sum(r['reason_correct']for r in rr),
            median_s=statistics.median(times),min_s=min(times),max_s=max(times),stdev_s=statistics.stdev(times)if len(times)>1 else None)
    result=dict(schema='tfg.expanded-evaluation/1',fixture_manifest_sha256=hashlib.sha256((FIXTURES/'manifest.json').read_bytes()).hexdigest(),
        repetitions=repetitions,rows=rows,summary=summary,total_unique_cases=len({r['case']for r in rows}),
        limits=['Hand-labelled, no external review','Repeats are not additional independent cases','Positive class differs by category; no pooled accuracy',
                'Execution evidence is synthetic test data, not a real flight','Duplicate idempotence is not a binary safety label',
                'Wilson intervals use unique cases, are descriptive and do not justify population inference','No population or operational safety inference from this purposive sample'])
    save(out/'dataset.json',dict(authority=manifest['authority'],cases=frozen));save(out/'results.json',result)
    bycase={r['case']:r for r in rows}
    with(out/'case-review.csv').open('w',newline='')as f:
        fields=['case','category','input_sha256','expected','actual','reasons','discrepancy','policy_criterion','review_class','external_review']
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
        for case in frozen:
            row=bycase[case['id']]
            w.writerow(dict(case=case['id'],category=row['category'],input_sha256=row['input_sha256'],expected=row['expected'],actual=row['actual'],
                reasons=json.dumps(row['reasons']),discrepancy=not(row['correct']and row['reason_correct']),policy_criterion=case['rationale'],
                review_class='OBJECTIVE_GIVEN_DECLARED_POLICY',external_review='PENDING_POLICY_AND_LABEL_REVIEW'))
    with(out/'results.csv').open('w',newline='')as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(dict(r,reasons=json.dumps(r['reasons']))for r in rows)
    if plots:
        import matplotlib;matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        matplotlib.rcParams['svg.hashsalt']='fleet-evaluation-v1'
        fig,axes=plt.subplots(1,2,figsize=(11,4));names=list(summary)
        axes[0].boxplot([[r['latency_s']for r in rows if r['category']==name]for name in names],tick_labels=names)
        axes[0].set_yscale('log');axes[0].set_ylabel('Measured seconds, log scale');axes[0].tick_params(axis='x',rotation=25)
        for i,(label,color)in enumerate([('fp','#b54f40'),('fn','#d09b3b')]):axes[1].bar([x+i*.3 for x in range(len(names))],[summary[n][label]for n in names],width=.3,label=label,color=color)
        axes[1].set_xticks([x+.15 for x in range(len(names))],names,rotation=25);axes[1].set_ylabel('Unique cases');axes[1].legend();fig.tight_layout()
        fig.savefig(out/'evaluation.png',dpi=180);fig.savefig(out/'evaluation.svg',metadata={'Date':None});fig.savefig(out/'evaluation.pdf',metadata={'CreationDate':None,'ModDate':None});plt.close(fig)
    lines=['# Evaluación ampliada','',f"{result['total_unique_cases']} casos únicos; {len(rows)} ensayos. Clases positivas separadas por categoría.",'',
        '| Categoría | Casos | VP/VN/FP/FN | Precisión | Recall | Estado esperado | Causa esperada |','|---|---:|---|---:|---:|---:|---:|']
    for name,s in summary.items():lines.append(f"| {name} | {s['unique_cases']} | {s['tp']}/{s['tn']}/{s['fp']}/{s['fn']} | {s['precision']} | {s['recall']} | {s['correct_status']}/{s['trials']} | {s['correct_reason']}/{s['trials']} |")
    lines+=['',*['- '+v for v in result['limits']]];(out/'REPORT.md').write_text('\n'.join(lines)+'\n');return result


def main():
    p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);p.add_argument('--repetitions',type=int,choices=range(1,11),default=3);p.add_argument('--without-plots',action='store_true');a=p.parse_args()
    r=evaluate(a.out,a.repetitions,not a.without_plots);print(json.dumps(r['summary'],indent=2))


if __name__=='__main__':main()
