import asyncio
from pathlib import Path
from types import SimpleNamespace
import pytest
from experiments.agent_sandbox.pilot.contract import request_for
from experiments.agent_sandbox.pilot.validator import analyze,canonical
from experiments.agent_sandbox.pilot.opensandbox_executor import Deployment,OpenSandboxExecutor

RAW=(Path(__file__).parents[1]/'fixtures/recorded_rover.plan').read_bytes()


def test_runtime_unavailable_is_not_local_success():
    r=asyncio.run(OpenSandboxExecutor().run(request_for(RAW)))
    assert r['status']=='SANDBOX_UNAVAILABLE' and r['runtime_executed'] is False
    assert r['cleanup_confirmed'] is None


@pytest.mark.parametrize('endpoint,image,evidence',[
 ('https://external.invalid','demo@sha256:'+'a'*64,'b'*64),
 ('http://127.0.0.1:9099','latest','b'*64),
 ('http://127.0.0.1:9099','demo@sha256:'+'a'*64,'')])
def test_deployment_configuration_fail_closed(endpoint,image,evidence):
    with pytest.raises(ValueError):Deployment(endpoint,image,evidence,True).verify_configuration()


def test_actual_sdk_models_and_adapter_lifecycle_offline():
    pytest.importorskip('opensandbox')
    saved={}
    request=request_for(RAW)
    class Fake:
        id='protocol-double-NOT-A-RUNTIME'
        def __init__(self): self.files=self;self.commands=self
        async def write_files(self,entries): saved['entries']=entries
        async def read_bytes(self,path,**kwargs): return canonical(analyze(request))
        async def run(self,argv,**kwargs): saved['argv']=argv;return SimpleNamespace(error=None,exit_code=0)
        async def get_metrics(self): raise NotImplementedError
        async def kill(self): saved['killed']=True
        async def close(self): saved['closed']=True
    async def factory(**kwargs): saved.update(kwargs);return Fake()
    d=Deployment('http://127.0.0.1:39089','test/analysis@sha256:'+'a'*64,'b'*64,True)
    r=asyncio.run(OpenSandboxExecutor(d,_factory=factory).run(request))
    assert r['status']=='VALIDATED' and r['runtime_executed'] is False
    assert saved['network_policy'].default_action=='deny' and saved['volumes']==[]
    assert saved['resource']=={'cpu':'1','memory':'256Mi','disk':'256M'}
    assert saved['secure_access']is False  # pinned upstream Docker runtime rejects secureAccess
    assert saved['argv'][0]=='/usr/bin/python3'
    assert saved['killed'] and saved['closed'] and r['cleanup_confirmed']


def test_real_sdk_http_serialization_without_runtime_or_network():
    pytest.importorskip('opensandbox')
    import httpx
    from datetime import timedelta
    from opensandbox import Sandbox
    from opensandbox.config import ConnectionConfig
    from opensandbox.models.sandboxes import NetworkPolicy
    observed=[]
    def transport(request):
        import json
        observed.append((request.method,request.url.path,json.loads(request.content)))
        return httpx.Response(400,json={'code':'INVALID_ARGUMENT','message':'intentional offline boundary'})
    async def invoke():
        with pytest.raises(Exception):
            await Sandbox.create('test/pinned@sha256:'+'a'*64,
                network_policy=NetworkPolicy(default_action='deny',egress=[]),volumes=[],
                resource={'cpu':'1','memory':'256Mi'},skip_health_check=True,
                connection_config=ConnectionConfig(domain='127.0.0.1:39089',api_key='synthetic-no-credentials',
                    disable_metrics=True,transport=httpx.MockTransport(transport)))
    asyncio.run(invoke())
    assert observed and observed[0][0]=='POST'
    assert observed[0][2]['networkPolicy']['defaultAction']=='deny'
    assert observed[0][2]['resourceLimits']=={'cpu':'1','memory':'256Mi'}
