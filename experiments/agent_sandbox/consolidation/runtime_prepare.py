"""Render isolated-VM deployment requirements and smoke entrypoint. Never starts infrastructure."""
from __future__ import annotations
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import re

ROOT=Path(__file__).parent
REVISION=json.loads((ROOT/'upstream-reference.json').read_bytes())['revision']
REQUIRED=('independent_vm','dedicated_daemon','no_shared_host_routes','container_mounts_inspected',
          'no_hardware_devices','network_policy_measured','cpu_memory_pids_measured','disk_quota_measured',
          'lifetime_cleanup_measured','no_host_credentials','image_digests_verified','server_dependencies_locked')


def template():
    return dict(schema='tfg.opensandbox.deployment/1',enabled=False,upstream_revision=REVISION,
        endpoint='http://127.0.0.1:39089',docker_host='unix:///run/tfg-opensandbox/docker.sock',
        backend='docker',secure_access=False,server_source='git+https://github.com/opensandbox-group/OpenSandbox.git@'+REVISION+'#subdirectory=server',
        sdk_version='1.2.1',images={name:None for name in ('analysis','execd','egress')},
        attestations={k:None for k in REQUIRED},
        limits=dict(cpu='1',memory='256Mi',disk='256M',pids=64,lifetime_s=120,request_timeout_s=2),
        vm_resources_proposed=dict(vcpus=2,memory_mib=4096,disk_gib=12,
                                  note='experiment capacity recommendation, not an upstream minimum'),
        pending=['fill immutable image digests','build image with /usr/bin/python3, libseccomp.so.2 and staged writable directory',
                 'resolve server transitive dependency lock in VM','measure all controls with independent host observations'])


def requirements(config):
    issues=[]
    if config.get('upstream_revision')!=REVISION:issues.append('UNREVIEWED_SERVER_REVISION')
    if config.get('endpoint')!='http://127.0.0.1:39089':issues.append('CONTROL_ENDPOINT')
    if config.get('docker_host')!='unix:///run/tfg-opensandbox/docker.sock':issues.append('SHARED_OR_UNEXPECTED_DAEMON')
    if config.get('backend')!='docker' or config.get('secure_access')is not False:issues.append('DOCKER_SECURE_ACCESS_UNSUPPORTED')
    for name in ('analysis','execd','egress'):
        image=config.get('images',{}).get(name)
        if not isinstance(image,str)or not re.fullmatch(r'[A-Za-z0-9./_-]+@sha256:[a-f0-9]{64}',image):issues.append('UNPINNED_IMAGE_'+name)
    limits=config.get('limits',{})
    if limits!=dict(cpu='1',memory='256Mi',disk='256M',pids=64,lifetime_s=120,request_timeout_s=2):issues.append('UNREVIEWED_LIMITS')
    for key in REQUIRED:
        if not re.fullmatch('[a-f0-9]{64}',str(config.get('attestations',{}).get(key,''))):issues.append('MISSING_EVIDENCE_'+key)
    return issues


def prepare(out):
    if out.exists():raise FileExistsError('new preparation directory required')
    out.mkdir(parents=True);config=template()
    (out/'deployment.json').write_text(json.dumps(config,indent=2)+'\n')
    # A template, deliberately not runnable until image digests have been supplied.
    toml='''# TEMPLATE: dedicated VM only; replace the two digest markers before server startup.
[server]
host = "127.0.0.1"
port = 39089
max_sandbox_timeout_seconds = 120
[runtime]
type = "docker"
execd_image = "EXECUTABLE_IMAGE_DIGEST_REQUIRED"
[docker]
network_mode = "bridge"
publish_host = "127.0.0.1"
port_range_min = 39100
port_range_max = 39199
pids_limit = 64
no_new_privileges = true
drop_capabilities = ["AUDIT_WRITE", "MKNOD", "NET_ADMIN", "NET_RAW", "SYS_ADMIN", "SYS_MODULE", "SYS_PTRACE", "SYS_TIME", "SYS_TTY_CONFIG"]
sandbox_binds = []
sandbox_env = {}
[storage]
allowed_host_paths = []
[store]
type = "sqlite"
path = "/var/lib/tfg-opensandbox/server.db"
[ingress]
mode = "direct"
[egress]
image = "EGRESS_IMAGE_DIGEST_REQUIRED"
mode = "dns"
readiness_timeout_seconds = 30
'''
    (out/'server.template.toml').write_text(toml)
    report=dict(status='BLOCKED_NOT_EXECUTED',runtime_executed=False,issues=requirements(config),
                explanation='Reference hashes alone are not proof of isolation. No daemon or container has been contacted by this preparer.')
    (out/'readiness.json').write_text(json.dumps(report,indent=2)+'\n');return report


async def smoke(config_path,evidence_dir,api_key):
    """Actual SDK only after independent operator accreditation; no fake factory or local fallback.

    API key is passed by the operator, never taken from repository/home credentials. Evidence attestations
    must be reviewed independently; this tool verifies content digests, not the truth of those attestations.
    """
    from experiments.agent_sandbox.pilot.opensandbox_executor import Deployment,OpenSandboxExecutor
    from experiments.agent_sandbox.pilot.contract import request_for
    config=json.loads(config_path.read_bytes())
    issues=requirements(config)
    if issues or config.get('enabled')is not True:raise ValueError('deployment not accredited: '+','.join(issues or ['DISABLED']))
    refs=config.get('evidence_files',{})
    for name in REQUIRED:
        path=Path(refs[name]);raw=path.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=config['attestations'][name]:raise ValueError('attestation file hash mismatch')
    evidence_dir.mkdir(parents=True,exist_ok=False)
    d=Deployment(config['endpoint'],config['images']['analysis'],hashlib.sha256(config_path.read_bytes()).hexdigest(),True)
    executor=OpenSandboxExecutor(d,api_key=api_key)
    raw=(ROOT.parent/'reference/v1/valid_rover.plan').read_bytes();request=request_for(raw,mission_id='runtime-smoke')
    records=[]
    for name,req,probe in [('isolation',request,True),('valid',request,False),
                          ('reject_hash',dict(request,plan_hash='0'*64),False),
                          ('reject_authorization',dict(request,operation='ARM_AND_TAKEOFF'),False)]:
        r=await executor.run(req,_probe=probe);records.append(dict(case=name,response=r))
    expected=['PROBE_PASSED','VALIDATED','REJECTED','REJECTED']
    passed=all(r['response']['status']==want and r['response']['runtime_executed']is True and r['response']['cleanup_confirmed']is True
               for r,want in zip(records,expected))
    result=dict(status='PASS'if passed else'FAILED',runtime_executed=any(r['response']['runtime_executed']for r in records),records=records,
                scope='actual execution and child probes; outer VM/daemon resource and routing evidence remains separately required')
    (evidence_dir/'smoke.json').write_text(json.dumps(result,indent=2)+'\n');return result


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--out',type=Path,required=True);a=p.parse_args()
    print(json.dumps(prepare(a.out),indent=2))


if __name__=='__main__':main()
