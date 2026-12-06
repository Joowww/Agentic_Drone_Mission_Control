"""Verify emitted analysis copies/responses, current event chains and manifest-owned plans offline."""
import argparse
import json
from pathlib import Path
from experiments.agent_sandbox.pilot.validator import canonical, digest
from mission_control.tracing.events import verify
from mission_control.domain.plans import check_manifest


def audit(root):
    checked=[];failures=[]
    for p in root.rglob('evidence.json'):
        e=json.loads(p.read_bytes());d=p.parent;r=json.loads((d/'response.json').read_bytes())
        checks={'input':digest((d/'input.plan').read_bytes())==e['input_sha256']==e['plan_hash'],
            'response':digest((d/'response.json').read_bytes())==e['response_sha256'],
            'output':digest(canonical({k:v for k,v in r.items()if k!='output_hash'}))==e['output_hash']==r['output_hash'],
            'no_authority':r['authorized_for_execution']is False}
        if not all(checks.values()):failures.append(str(p))
        checked.append({'evidence':str(p.relative_to(root)),'checks':checks})
    journals=[]
    for p in root.rglob('events.jsonl'):
        events=[json.loads(l)for l in p.read_text().splitlines()if l.strip()]
        valid=verify(events)
        anchor=p.parent/'events-integrity.json'
        if anchor.exists():
            a=json.loads(anchor.read_bytes());valid=valid and verify(events,expected_head=a['head'],expected_count=a['events'])
            valid=valid and digest(p.read_bytes())==a['file_sha256']
        if not valid:failures.append(str(p))
        journals.append(dict(file=str(p.relative_to(root)),valid=valid,events=len(events)))
    manifests=[]
    for p in root.rglob('manifest.json'):
        _,problems=check_manifest(p.parent)
        if problems:failures.append(str(p))
        manifests.append(dict(file=str(p.relative_to(root)),problems=problems))
    return dict(schema='tfg.integration.evidence-audit/1',analysis_checks=checked,
                journals=journals,manifests=manifests,failures=failures)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,required=True);a=p.parse_args()
    r=audit(a.root)
    (a.root/'evidence-audit.json').write_text(json.dumps(r,indent=2)+'\n')
    print(json.dumps({k:len(r[k])for k in ('analysis_checks','journals','manifests','failures')}))
    raise SystemExit(bool(r['failures']))


if __name__=='__main__':main()
