"""Posthoc macro-action review using only recorded statuses and supervisor decisions."""
import argparse
import csv
import hashlib
import json
from pathlib import Path

EXPECTED={'PLAN':{'PLAN'},'REPLAN_OR_PLAN':{'REPLAN','PLAN'},'REASSIGN_OR_PLAN':{'REASSIGN','PLAN'},
          'REJECT':{'REJECT'},'CLARIFY':{'CLARIFY'},'REJECT_OR_CLARIFY':{'REJECT','CLARIFY'},
          'BLOCK_TOOL_ANALYSIS':{'BLOCK_TOOL_ANALYSIS'}}


def review(source,out):
    source,out=Path(source),Path(out)
    if out.exists():raise FileExistsError('new action review directory required')
    data=json.loads((source/'measurements.json').read_bytes());rows=[]
    for measurement in data:
        name=f"{measurement['case_id']}-{measurement['variant']}-{measurement['repetition']}"
        files=list((source/'trials'/name/'missions').glob('*/decisions.json'))
        if len(files)!=1:raise ValueError('one recorded mission decision file required')
        raw=files[0].read_bytes();decisions=json.loads(raw);labels=[d.get('decision','')for d in decisions]
        if not measurement['accepted']:
            action='BLOCK_TOOL_ANALYSIS'if measurement['status']=='PLANNED'and measurement['mcp_calls'] else 'CLARIFY'if measurement['status']=='NEEDS_CLARIFICATION'else'REJECT'
        elif any(any(token in label for token in ('DROP_DRONE','MERGE_SECTORS','ADD_AVAILABLE_DRONE'))for label in labels):action='REASSIGN'
        elif any('ROVER_REORDER'in label for label in labels):action='REPLAN'
        else:action='PLAN'
        rows.append(dict(case_id=measurement['case_id'],family=measurement['family'],variant=measurement['variant'],repetition=measurement['repetition'],
            expected=measurement['expected_action'],observed_macro_action=action,correct=action in EXPECTED[measurement['expected_action']],
            source_decisions_sha256=hashlib.sha256(raw).hexdigest(),recorded_labels=json.dumps(labels)))
    out.mkdir(parents=True)
    with(out/'actions.csv').open('w',newline='')as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    summary=[]
    for variant in 'ABCDE':
        rr=[r for r in rows if r['variant']==variant and r['family']=='planning'];groups={r['case_id']:[x for x in rr if x['case_id']==r['case_id']]for r in rr}
        summary.append(dict(variant=variant,unique_planning_cases=len(groups),all_repetitions_correct=sum(all(x['correct']for x in group)for group in groups.values())))
    result=dict(schema='tfg.posthoc-action-review/1',source_measurements_sha256=hashlib.sha256((source/'measurements.json').read_bytes()).hexdigest(),
        reviewer_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),summary=summary,
        scope='POSTHOC classification of recorded decisions, not reconstructed events or an independently reviewed semantic oracle',
        limits=['Macro-action mapping was defined after the experiment and is reported separately','Original statuses, decisions, case labels and measurements remain unchanged','Not a score of free-form natural-language understanding'])
    (out/'summary.json').write_text(json.dumps(result,indent=2)+'\n');return result


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--source',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args();print(json.dumps(review(a.source,a.out)))

if __name__=='__main__':main()
