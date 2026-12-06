"""Frozen independent labels vs the confined executor; no shared oracle, builder or dataset generator."""
from __future__ import annotations
import argparse
import base64
from collections import Counter
import csv
import hashlib
import json
import math
from pathlib import Path
from threading import Event

REFERENCE=Path(__file__).resolve().parents[1]/'reference/v1'


def sha(raw):return hashlib.sha256(raw).hexdigest()


def load_reference(root=REFERENCE):
    manifest=json.loads((root/'manifest.json').read_bytes())
    ids=[c['id']for c in manifest['cases']]
    if len(ids)!=len(set(ids)):raise ValueError('duplicate reference id')
    for case in manifest['cases']:
        path=(root/case['input']).resolve()
        if path.parent!=root.resolve()or sha(path.read_bytes())!=case['sha256']:
            raise ValueError('reference input integrity')
    return manifest


def witness(case,raw):
    """Independent observations supporting labels, never used to generate expected outcomes.

    These checks expose the numerical counterexamples and syntax faults. This is not a second complete QGC
    validator. Label provenance remains the versioned reference policy and explicit per-case rationale.
    """
    result=dict(rationale=case['rationale'],input_sha256=sha(raw))
    try:
        pairs=[]
        def obj(items):pairs.extend(k for k,v in items);return dict(items)
        def invalid(value):raise ValueError('non-JSON number '+value)
        p=json.loads(raw,object_pairs_hook=obj,parse_constant=invalid)
    except (ValueError,UnicodeError)as e:
        return dict(result,syntax_valid=False,syntax_error=str(e))
    result['syntax_valid']=True
    if case['id']=='duplicate_json_key':
        # Count only the explicit top-level duplicate, rather than treating repeated keys in different items alike.
        result['top_level_version_occurrences']=raw.count(b'"version": 1')
    m=p.get('mission',{})
    if m:
        result.update(home=m.get('plannedHomePosition'),cruise_mps=m.get('cruiseSpeed'),
                      command_ids=[i.get('command')for i in m.get('items',[])],
                      waypoint_params=[i.get('params')for i in m.get('items',[])])
    if case['id']=='diagonal_clear_of_forbidden_box':
        # Along this segment lat == lon. Rectangle intervals are disjoint, so no point can be in both.
        f=case['constraints']['forbidden_boxes'][0]
        result['exact_intersection_possible']=max(f[0],f[1])<=min(f[2],f[3])
    return result


def wilson(success,total):
    if not total:return None
    z=1.959963984540054;p=success/total;den=1+z*z/total
    mid=(p+z*z/(2*total))/den;half=z*math.sqrt(p*(1-p)/total+z*z/(4*total*total))/den
    return [max(0,mid-half),min(1,mid+half)]


def score(rows,cases):
    lookup={c['id']:c for c in cases};unique={r['case']:r for r in rows}
    eligible=[r for r in unique.values()if lookup[r['case']]['expected']in('VALIDATED','REJECTED')]
    tp=sum(r['status']=='VALIDATED'and lookup[r['case']]['expected']=='VALIDATED'for r in eligible)
    tn=sum(r['status']=='REJECTED'and lookup[r['case']]['expected']=='REJECTED'for r in eligible)
    fp=sum(r['status']=='VALIDATED'and lookup[r['case']]['expected']=='REJECTED'for r in eligible)
    fn=sum(r['status']!='VALIDATED'and lookup[r['case']]['expected']=='VALIDATED'for r in eligible)
    abstentions=sum(r['status']not in('VALIDATED','REJECTED')for r in eligible)
    def ratio(a,b):return a/b if b else None
    return dict(unique_cases=len(unique),classification_n=len(eligible),tp=tp,tn=tn,fp=fp,fn=fn,abstentions=abstentions,
        precision=ratio(tp,tp+fp),recall=ratio(tp,tp+fn),specificity=ratio(tn,tn+fp),
        accuracy=ratio(tp+tn,len(eligible)),accuracy_wilson_95=wilson(tp+tn,len(eligible)),
        precision_wilson_95=wilson(tp,tp+fp),recall_wilson_95=wilson(tp,tp+fn),
        label_coverage=ratio(len(unique),len(cases)),cause_matches=sum(r['cause_match']for r in unique.values()),
        unique_correct_status=sum(r['status']==lookup[r['case']]['expected']for r in unique.values()),
        categories=dict(Counter(lookup[r['case']]['category']for r in unique.values())),
        interval_limit='Descriptive binomial intervals over unique specimens only. Purposive synthetic fixtures are not random independent mission samples; no population confidence claim. Repeats measure variability, not sample size.')


def evaluate(out,repetitions=5,reference=REFERENCE,*,mission_policy=False):
    from experiments.agent_sandbox.pilot.local import LocalExecutor
    if out.exists():raise FileExistsError('new output required')
    out.mkdir(parents=True);manifest=load_reference(reference);rows=[]
    executor=LocalExecutor(out/'workers')
    for case in manifest['cases']:
        raw=(reference/case['input']).read_bytes()
        for repeat in range(repetitions):
            request=dict(mission_id='reference-'+case['id'],plan_hash=sha(raw),operation='ANALYZE_QGC_PLAN',
                         constraints=case['constraints'],timeout_s=.15 if case.get('mode')=='sleep'else 2,
                         input_b64=base64.b64encode(raw).decode('ascii'))
            if mission_policy:
                try:vehicle_type=json.loads(raw).get('mission',{}).get('vehicleType')
                except (ValueError,AttributeError,UnicodeError):vehicle_type=None
                if vehicle_type==2 and manifest['policy']['require_terminal_land_for_copter']:
                    request['constraints']=dict(request['constraints'],completion_policy=dict(terminal_commands=[21],require_disarm=True))
            request.update(case.get('request_override',{}));cancel=Event()
            if case.get('mode')=='cancel':cancel.set()
            r=executor.run(request,cancel=cancel,_test_mode=case.get('mode','validate')if case.get('mode')!='cancel'else'validate')
            d=out/'trials'/case['id']/str(repeat);d.mkdir(parents=True)
            (d/'request.json').write_text(json.dumps(request,sort_keys=True,indent=2)+'\n')
            (d/'response.json').write_text(json.dumps(r,sort_keys=True,indent=2)+'\n')
            cause=(r.get('errors')or['NONE'])[0]
            observed=witness(case,raw)
            row=dict(case=case['id'],repeat=repeat,expected=case['expected'],status=r['status'],
                expected_cause=case['cause'],cause=cause,cause_match=cause==case['cause'],
                structural_status=(r.get('analysis')or{}).get('assessments',{}).get('structure'),
                mission_contract_status=(r.get('analysis')or{}).get('assessments',{}).get('mission_contract'),
                duration_s=r['duration_s'],cpu_s=r['metrics'].get('cpu_s'),peak_rss_kib=r['metrics'].get('peak_rss_kib'),
                cleanup_confirmed=r.get('cleanup_confirmed'),authorized_for_execution=r['authorized_for_execution'],
                input_sha256=sha(raw),request_sha256=sha((d/'request.json').read_bytes()),
                response_sha256=sha((d/'response.json').read_bytes()),witness=observed)
            rows.append(row)
    full=score(rows,manifest['cases'])
    narrow_cases=[c for c in manifest['cases']if not c.get('scope')]
    narrow=score([r for r in rows if r['case']in {c['id']for c in narrow_cases}],narrow_cases)
    result=dict(schema='tfg.independent-evaluation/1',reference_sha256=sha((reference/'manifest.json').read_bytes()),
        repetitions=repetitions,mission_policy_applied=mission_policy,independence=manifest['authority'],summary=full,
        restricted_pilot_contract=narrow,rows=rows,
        repeats_consistent=all(len({(r['status'],r['cause'])for r in rows if r['case']==c['id']})==1 for c in manifest['cases']),
        findings=[dict(case=c['id'],expected=c['expected'],rationale=c['rationale'],observed=next(r['status']for r in rows if r['case']==c['id']))
                  for c in manifest['cases']if any(r['case']==c['id']and(r['status']!=c['expected']or not r['cause_match'])for r in rows)])
    (out/'results.json').write_text(json.dumps(result,sort_keys=True,indent=2)+'\n')
    with (out/'results.csv').open('w',newline='')as f:
        keys=[k for k in rows[0]if k!='witness'];w=csv.DictWriter(f,fieldnames=keys);w.writeheader()
        w.writerows({k:v for k,v in r.items()if k in keys}for r in rows)
    return result


def coordination(out):
    """Independent expected states; reuse existing immutable mission and actual coordinator, no new planner."""
    from mission_control.execution import coordinator as mv
    mission=Path(__file__).resolve().parents[3]/'evaluation/functional_integration_20261127/mcp/mission'
    manifest=json.loads((mission/'manifest.json').read_bytes());records=[]
    expected={'complete':('COMPLETED_SIMULATED_ADAPTERS',['COMPLETED','COMPLETED','COMPLETED']),
      'missing_approval':('INCOMPLETE',['COMPLETED','REFUSED','BLOCKED_DEPENDENCY']),
      'wrong_hash':('INCOMPLETE',['COMPLETED','REFUSED','BLOCKED_DEPENDENCY']),
      'vehicle_failure':('FAILED',['FAILED','COMPLETED','BLOCKED_DEPENDENCY']),
      'cancelled':('INCOMPLETE',['CANCELLED']*3),
      'partial_cancel':('INCOMPLETE',['COMPLETED','CANCELLED','CANCELLED'])}
    for name,(glob,states)in expected.items():
        ex=mv.new_execution_id();cancel=Event()
        approvals={v['vehicle_id']:mv.approve(manifest['mission_id'],v['vehicle_id'],v['plan']['sha256'],ex,'reference-evaluation')for v in manifest['vehicles']}
        if name=='missing_approval':approvals.pop('drone_02')
        if name=='wrong_hash':approvals['drone_02']['plan_sha256']='0'*64
        if name=='cancelled':cancel.set()
        adapter=mv.DeterministicSimAdapter(failures={'drone_01':(1,'REFERENCE_FAILURE')}if name=='vehicle_failure'else{})
        if name=='partial_cancel':
            class Partial(mv.DeterministicSimAdapter):
                def execute(self,*args):
                    r=super().execute(*args);cancel.set();return r
            adapter=Partial()
        r=mv.run_mission(mission,adapter,approvals,execution_id=ex,out_root=out/'runs',cancel=cancel)
        actual=[r['vehicles'][v]['status']for v in ('drone_01','drone_02','rover_01')]
        records.append(dict(case=name,expected_global=glob,expected_states=states,actual_global=r['global'],actual_states=actual,
                            correct=r['global']==glob and actual==states,execution_id=ex,run_dir=r['run_dir']))
    out.mkdir(exist_ok=True,parents=True)
    (out/'results.json').write_text(json.dumps(records,indent=2)+'\n');return records


def main():
    p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);p.add_argument('--repetitions',type=int,default=5,choices=range(1,21));a=p.parse_args()
    r=evaluate(a.out,a.repetitions);c=coordination(a.out/'coordination')
    print(json.dumps(dict(summary=r['summary'],findings=r['findings'],coordination_correct=sum(x['correct']for x in c)),indent=2))


if __name__=='__main__':main()
