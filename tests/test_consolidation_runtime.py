"""Focused consolidation checks; optional runtime and plotting dependencies stay isolated."""
import asyncio
import builtins
import copy
import json
from pathlib import Path
import shutil
import tomllib
import pytest

from experiments.agent_sandbox.consolidation import reference_eval as ref
from experiments.agent_sandbox.consolidation import lineage
from experiments.agent_sandbox.consolidation import runtime_prepare as runtime


def test_preparer_is_blocked_and_does_not_contact_sdk(tmp_path,monkeypatch):
    from experiments.agent_sandbox.pilot.opensandbox_executor import OpenSandboxExecutor
    async def forbidden(*args,**kwargs):pytest.fail('runtime call without accreditation')
    monkeypatch.setattr(OpenSandboxExecutor,'run',forbidden)
    report=runtime.prepare(tmp_path/'runtime')
    assert report['runtime_executed']is False and report['issues']
    with pytest.raises(ValueError,match='not accredited'):
        asyncio.run(runtime.smoke(tmp_path/'runtime/deployment.json',tmp_path/'smoke','synthetic-key'))
    config=tomllib.loads((tmp_path/'runtime/server.template.toml').read_text())
    assert config['docker']['network_mode']=='bridge'
    assert config['docker']['sandbox_binds']==[] and config['storage']['allowed_host_paths']==[]
    assert config['docker']['publish_host']=='127.0.0.1'



@pytest.mark.parametrize('field,value', [('docker_host','unix:///var/run/docker.sock'),('secure_access',True),('upstream_revision','unknown')])
def test_preparation_rejects_incompatible_or_shared_configuration(field,value):
    config=runtime.template();config[field]=value
    assert runtime.requirements(config)



def test_remote_probe_is_not_a_runtime_when_using_protocol_double():
    pytest.importorskip('opensandbox')
    from types import SimpleNamespace
    from experiments.agent_sandbox.pilot.opensandbox_executor import Deployment,OpenSandboxExecutor
    from experiments.agent_sandbox.pilot.contract import request_for
    saved={}
    checks={k:True for k in ['environment_scrubbed','outside_read','home_read','traversal','outside_write','new_file',
        'network_tcp','network_udp_dds','docker_socket','existing_device','hardware','fork','exec']}
    class Double:
        id='PROTOCOL_DOUBLE'
        def __init__(self):self.files=self;self.commands=self
        async def write_files(self,entries):pass
        async def read_bytes(self,*args,**kwargs):return json.dumps(dict(probe=checks,policy={})).encode()
        async def run(self,argv,**kwargs):saved['argv']=argv;return SimpleNamespace(error=None,exit_code=0)
        async def kill(self):saved['kill']=True
        async def close(self):saved['close']=True
    async def factory(**kwargs):saved.update(kwargs);return Double()
    d=Deployment('http://127.0.0.1:39089','image@sha256:'+'a'*64,'b'*64,True)
    raw=(ref.REFERENCE/'valid_rover.plan').read_bytes()
    r=asyncio.run(OpenSandboxExecutor(d,_factory=factory).run(request_for(raw),_probe=True))
    assert r['status']=='PROBE_PASSED'and r['runtime_executed']is False
    assert saved['secure_access']is False and saved['resource']['disk']=='256M'
    assert saved['argv'][-1]=='probe'and saved['kill']and saved['close']

