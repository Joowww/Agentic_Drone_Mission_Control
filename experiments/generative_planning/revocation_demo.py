"""Reuse the baseline supersession ledger for new offline model plans; never authorize a live backend."""
from datetime import datetime,timezone
import argparse
import json
from pathlib import Path
import subprocess
import sys
from mission_control.execution import coordinator as runtime
from mission_control.domain import plans
from mission_control.observation.evidence_bundle import VerifiedBundle
from mission_control.interfaces.cli.preparation_demo import fixture_records


def prove(previous,revised,out):
    previous,revised,out=Path(previous),Path(revised),Path(out)
    out.mkdir(parents=True,exist_ok=False)
    old_bundle,new_bundle=VerifiedBundle(previous),VerifiedBundle(revised)
    old_bundle.verify();new_bundle.verify()
    old,new=old_bundle.json('mission/manifest.json'),new_bundle.json('mission/manifest.json')
    for bundle,manifest in [(old_bundle,old),(new_bundle,new)]:
        for v in manifest['vehicles']:
            assert plans.sha256_bytes(bundle.read('mission/'+v['plan']['path']))==v['plan']['sha256']
    now=datetime.now(timezone.utc);execution='EXE-offline-revocation-check'
    records=fixture_records(old,execution,now)
    plans.write_json(out/'previous-manifest.json',old);plans.write_json(out/'revised-manifest.json',new)
    plans.write_json(out/'test-fixtures.json',records)
    accepted={}
    for vid,record in records.items():
        v=next(v for v in old['vehicles']if v['vehicle_id']==vid)
        args=dict(mission_id=old['mission_id'],vehicle_id=vid,plan_sha256=v['plan']['sha256'],execution_id=execution,manifest=old,now=now)
        assert runtime.check_approval(record,backend='SIMULATED_ADAPTER',**args)==[]
        rejected_real=runtime.check_approval(record,backend='REAL_SITL',**args)
        assert rejected_real
        accepted[vid]=dict(offline_test_check='ACCEPTED_BEFORE_SUPERSESSION',real_backend_errors=rejected_real)
    record=runtime.supersede(out/'ledger',old,new_manifest=new,reason='New model planning session supersedes the previous manifest; offline proof only')
    child_code='''import json,sys
from pathlib import Path
from mission_control.execution import coordinator as runtime
root=Path(sys.argv[1]);old=json.loads((root/'previous-manifest.json').read_bytes());records=json.loads((root/'test-fixtures.json').read_bytes())
revoked=runtime.superseded(root/'ledger',old);result={}
for v in old['vehicles']:
 vid=v['vehicle_id'];errors=runtime.check_approval(records[vid],mission_id=old['mission_id'],vehicle_id=vid,plan_sha256=v['plan']['sha256'],execution_id='EXE-offline-revocation-check',manifest=old,backend='SIMULATED_ADAPTER',superseded=revoked)
 assert any('MANIFEST_SUPERSEDED'in e for e in errors)
 result[vid]=errors
print(json.dumps(result))
'''
    process=subprocess.run([sys.executable,'-c',child_code,str(out.resolve())],capture_output=True,timeout=15)
    if process.returncode:raise RuntimeError('offline restart check failed')
    result=json.loads(process.stdout)
    changed=[v['vehicle_id']for v in old['vehicles']if v['plan']['sha256']!=next(x for x in new['vehicles']if x['vehicle_id']==v['vehicle_id'])['plan']['sha256']]
    proof=dict(schema='tfg.generative-revocation-proof/1',previous_mission_id=old['mission_id'],revised_mission_id=new['mission_id'],
        previous_manifest_sha256=old['manifest_sha256'],revised_manifest_sha256=new['manifest_sha256'],
        changed_plan_vehicles=changed,initial_checks=accepted,after_fresh_process=result,
        ledger_record_sha256=plans.sha256_file(out/'ledger'/runtime.SUPERSEDED_DIR/(old['manifest_sha256']+'.json')),
        persistent_root_scope='Only this new offline demo ledger; no operational ledger was accessed',
        execution_authorized=False,commands_sent=0,real_authorizations_modified=False,
        note='Supersession invalidates the old manifest even if final .plan bytes coincide. No historic evidence or approval was changed.')
    plans.write_json(out/'proof.json',proof);return proof


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--previous',type=Path,required=True);p.add_argument('--revised',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args();print(json.dumps(prove(a.previous,a.revised,a.out),indent=2))


if __name__=='__main__':main()
