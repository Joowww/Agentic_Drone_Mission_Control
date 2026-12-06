"""Evaluate the corrected algorithms with frozen labels and explicit scope, preserving all prior evidence."""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import subprocess
from pathlib import Path

from experiments.agent_sandbox.consolidation import reference_eval as ref, lineage, science, demo

OLD=lineage.REPO/'evaluation/consolidation_20261127'


def save(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,sort_keys=True,indent=2)+'\n')


def review_table(out,contract,file_scope):
    manifest=ref.load_reference();records=[]
    for case in manifest['cases']:
        rows=[r for r in contract['rows']if r['case']==case['id']];actual=rows[0]
        structural=next(r for r in file_scope['rows']if r['case']==case['id'])
        response=json.loads((out/'reference/trials'/case['id']/'0/response.json').read_bytes())
        layers=(response.get('analysis')or{}).get('assessments',{})
        choice=case['id']in ('copter_missing_land','diagonal_clear_of_forbidden_box')
        review_class='ACADEMIC_POLICY_OR_MODEL_REVIEW'if choice else'OBJECTIVE_UNDER_DECLARED_CONTRACT'
        policy=('Explicit full-flight terminal LAND requirement; disarm is an execution evidence requirement.'
                if case['id']=='copter_missing_land'else
                'Closed straight segments in latitude/longitude; boundaries forbidden; actual flown curves unassessed.'
                if case['id']=='diagonal_clear_of_forbidden_box'else case['rationale'])
        records.append(dict(case=case['id'],input=str(ref.REFERENCE/case['input']),input_sha256=case['sha256'],
            expected_class_frozen=case['expected'],expected_cause_frozen=case['cause'],policy=policy,
            technical_criterion=case['rationale'],file_and_constraints_result=structural['status'],
            structural_validation=layers.get('structure','NOT_ASSESSED'),constraint_validation=layers.get('constraints','NOT_ASSESSED'),
            mission_contract_validation=layers.get('mission_contract','NOT_ASSESSED'),
            execution_authorization='NOT_GRANTED',observed_execution='NOT_OBSERVED',safe_completion='NOT_CONFIRMED',
            declared_contract_result=actual['status'],actual_cause=actual['cause'],
            discrepancy=actual['status']!=case['expected']or not actual['cause_match'],
            review_class=review_class,external_review='PENDING',
            limits='Threshold/model approval is distinct from objective arithmetic or syntax checks.',
            justification=actual['witness'],trials=len(rows)))
    save(out/'case-review.json',dict(schema='tfg.reference-review/1',reference_sha256=contract['reference_sha256'],
        labels_changed=False,external_review_performed=False,cases=records))
    with (out/'case-review.csv').open('w',newline='')as f:
        keys=[k for k in records[0]if k!='justification'];w=csv.DictWriter(f,fieldnames=keys);w.writeheader()
        w.writerows({k:r[k]for k in keys}for r in records)
    lines=['# Revisión independiente caso por caso','',
        'Etiquetas y bytes v1 sin modificar. La revisión técnica siguiente no constituye adjudicación externa. Los límites declarados y los modelos físicos requieren aceptación académica cuando se usen fuera del perfil experimental.', '',
        '| Caso / entrada | Esperado congelado | Archivo / contrato | Causa real | Discrepancia | Tipo de revisión |',
        '|---|---|---|---|---|---|']
    for r in records:lines.append(f"| {r['case']} | {r['expected_class_frozen']} | {r['file_and_constraints_result']} / {r['declared_contract_result']} | {r['actual_cause']} | {r['discrepancy']} | {r['review_class']} |")
    lines+=['','Cada criterio, política, SHA, justificación y resultado está en case-review.csv y case-review.json. PENDING no debe sustituirse por una aprobación supuesta.']
    (out/'case-review.md').write_text('\n'.join(lines)+'\n')
    return records


def run(out,repetitions=5,figures=True):
    if out.exists():raise FileExistsError('new evidence output required')
    out.mkdir(parents=True)
    code=[Path(__file__),Path(ref.__file__),Path(lineage.__file__),Path(science.__file__)]+[lineage.REPO/p for p in (
        'experiments/agent_sandbox/pilot/validator.py','src/mission_control/execution/completion.py',
        'src/mission_control/execution/coordinator.py','src/mission_control/execution/results.py','src/mission_control/execution/requests.py',
        'src/mission_control/safety/plan_analysis.py')]
    source={str(p.relative_to(lineage.REPO)):hashlib.sha256(p.read_bytes()).hexdigest()for p in code}
    head=subprocess.run(['git','rev-parse','HEAD'],cwd=lineage.REPO,check=True,capture_output=True,text=True).stdout.strip()
    dirty=subprocess.run(['git','diff','--quiet','HEAD','--',*source],cwd=lineage.REPO).returncode!=0
    save(out/'execution-source.json',dict(git_head=head,code_dirty=dirty,source_hashes=source,
        scope='snapshot at invocation, not backfilled historical evidence'))
    original=ref.load_reference();original_hash=hashlib.sha256((ref.REFERENCE/'manifest.json').read_bytes()).hexdigest()
    file_scope=ref.evaluate(out/'file-scope',repetitions,mission_policy=False)
    contracted=ref.evaluate(out/'reference',repetitions,mission_policy=True)
    coordination=ref.coordination(out/'reference/coordination')
    index=lineage.build(out/'lineage',out/'reference/coordination')
    if figures:science.build(out/'science',out/'reference',out/'lineage')
    review=review_table(out,contracted,file_scope)
    rca=[]
    for name in ('copter_missing_land','diagonal_clear_of_forbidden_box'):
        case=next(c for c in original['cases']if c['id']==name)
        p=out/'root-causes'/name;p.mkdir(parents=True)
        raw=(ref.REFERENCE/case['input']).read_bytes();(p/'input.plan').write_bytes(raw)
        before=OLD/'reference/trials'/name/'0/response.json'
        after_file=out/'file-scope/trials'/name/'0/response.json'
        after_contract=out/'reference/trials'/name/'0/response.json'
        record=dict(case=name,input_sha256=hashlib.sha256(raw).hexdigest(),frozen_expected=case['expected'],
            policy=case['rationale'],original_request=json.loads((before.parent/'request.json').read_bytes()),
            original_response=json.loads(before.read_bytes()),file_scope_response=json.loads(after_file.read_bytes()),
            contract_request=json.loads((after_contract.parent/'request.json').read_bytes()),
            contract_response=json.loads(after_contract.read_bytes()),
            source_hashes={str(x):hashlib.sha256(x.read_bytes()).hexdigest()for x in (before,after_file,after_contract)})
        save(p/'analysis.json',record);rca.append(record)
    summary=dict(schema='tfg.validation-resolution/1',reference_manifest_sha256=original_hash,labels_changed=False,
        original_summary=json.loads((OLD/'reference/results.json').read_bytes())['summary'],
        corrected_file_scope=file_scope['summary'],declared_mission_contract=contracted['summary'],
        contract_transmission='completion_policy forwarded explicitly from the already-frozen mission reference policy',
        cases=len(review),repetitions=repetitions,total_analysis_trials=len(file_scope['rows'])+len(contracted['rows']),
        coordination_correct=sum(c['correct']for c in coordination),dossiers=len(index['runs']),
        no_flight_authority=True,opensandbox_real_runtime_executed=False,integrity_errors=demo.verify(out))
    assert original_hash==hashlib.sha256((ref.REFERENCE/'manifest.json').read_bytes()).hexdigest()
    save(out/'results.json',summary)
    if figures:
        import matplotlib.pyplot as plt
        s=[summary[k]for k in ('original_summary','corrected_file_scope','declared_mission_contract')]
        fig,ax=plt.subplots(figsize=(7.5,4));x=range(3)
        ax.bar([i-.18 for i in x],[v['fp']for v in s],width=.36,label='False positives')
        ax.bar([i+.18 for i in x],[v['fn']for v in s],width=.36,label='False negatives')
        ax.set_xticks(list(x),['Original mixed scopes','Corrected file scope','Declared mission contract'])
        ax.set_ylabel('Unique specimens (same frozen n=20)');ax.set_title('Different scopes remain explicit; labels are unchanged');ax.legend()
        fig.tight_layout()
        for ext in ('png','svg','pdf'):
            kwargs={'dpi':180}if ext=='png'else{'metadata':{'Date':None}}if ext=='svg'else{'metadata':{'CreationDate':None,'ModDate':None}}
            fig.savefig(out/'science'/('scope_comparison.'+ext),**kwargs)
        plt.close(fig)
    rows=[]
    for name in ('original_summary','corrected_file_scope','declared_mission_contract'):
        s=summary[name];rows.append(dict(scope=name,n=s['classification_n'],tp=s['tp'],tn=s['tn'],fp=s['fp'],fn=s['fn'],
                                       precision=s['precision'],recall=s['recall'],accuracy=s['accuracy']))
    with (out/'scope-metrics.csv').open('w',newline='')as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    return summary


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--out',type=Path,required=True)
    p.add_argument('--repetitions',type=int,default=5,choices=range(1,21));p.add_argument('--without-figures',action='store_true');a=p.parse_args()
    r=run(a.out,a.repetitions,not a.without_figures);print(json.dumps({k:r[k]for k in (
        'original_summary','corrected_file_scope','declared_mission_contract','total_analysis_trials','integrity_errors')},indent=2))


if __name__=='__main__':main()
