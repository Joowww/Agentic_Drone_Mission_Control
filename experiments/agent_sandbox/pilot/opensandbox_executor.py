"""Real SDK adapter; disabled until a dedicated deployment has been independently verified.

Offline tests exercise SDK models and protocol doubles, NOT runtime isolation or performance.
No fallback to local execution under an OpenSandbox label.
"""
import asyncio
import base64
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
import re
import time
from urllib.parse import urlsplit
from experiments.agent_sandbox.pilot.validator import canonical, digest, MAX_BYTES


@dataclass(frozen=True)
class Deployment:
    endpoint: str
    image: str
    isolation_evidence_sha256: str
    enabled: bool = False

    def verify_configuration(self):
        url=urlsplit(self.endpoint)
        if url.scheme!='http' or url.hostname not in ('127.0.0.1','localhost','[::1]','::1') or url.username or url.password or url.path not in ('','/'):
            raise ValueError('dedicated loopback control plane required')
        if not re.fullmatch(r'[a-zA-Z0-9./_-]+@sha256:[a-f0-9]{64}',self.image): raise ValueError('digest-pinned image required')
        if not re.fullmatch(r'[a-f0-9]{64}',self.isolation_evidence_sha256): raise ValueError('operator isolation evidence required')


class OpenSandboxExecutor:
    name='opensandbox-sdk-real-runtime'
    def __init__(self,deployment=None,*,api_key='local-experiment-no-credentials',_factory=None):
        self.deployment=deployment;self.api_key=api_key;self.factory=_factory

    async def run(self,request,*,_probe=False):
        start=time.perf_counter(); sandbox=None
        result=dict(schema='tfg.sandbox.response/1',status='SANDBOX_UNAVAILABLE',sandbox_id=None,
                    authorized_for_execution=False,plan_hash=request.get('plan_hash'),metrics={},
                    errors=[],evidences=[],cleanup_confirmed=None,runtime_executed=False)
        try:
            if not self.deployment or not self.deployment.enabled:
                result['errors']=['DEDICATED_RUNTIME_NOT_ENABLED'];return result
            self.deployment.verify_configuration()
            from opensandbox import Sandbox
            from opensandbox.config import ConnectionConfig
            from opensandbox.models.sandboxes import NetworkPolicy
            from opensandbox.models.filesystem import WriteEntry
            from opensandbox.models.execd import RunCommandOpts
            timeout=request.get('timeout_s',2)
            if type(timeout) not in (int,float) or not .05<=timeout<=10 or len(canonical(request))>MAX_BYTES*2:
                result.update(status='REJECTED',errors=['REQUEST_LIMIT']);return result
            factory=self.factory or Sandbox.create
            async with asyncio.timeout(20+timeout):
                t=time.perf_counter()
                sandbox=await factory(image=self.deployment.image,entrypoint=['/bin/sleep','120'],
                    timeout=timedelta(seconds=120),ready_timeout=timedelta(seconds=15),
                    resource={'cpu':'1','memory':'256Mi','disk':'256M'},volumes=[],env={'HOME':'/nonexistent','LANG':'C.UTF-8'},
                    metadata={'experiment':'tfg-agent-sandbox','physical_execution':'forbidden'},
                    network_policy=NetworkPolicy(default_action='deny',egress=[]),secure_access=False,
                    connection_config=ConnectionConfig(domain=urlsplit(self.deployment.endpoint).netloc,protocol='http',
                        api_key=self.api_key,disable_metrics=True,enable_tracing=False,use_server_proxy=True,request_timeout=timedelta(seconds=10)))
                result['sandbox_id']=sandbox.id
                result['metrics']['initialization_s']=time.perf_counter()-t
                root=Path(__file__).parent; target='/tmp/tfg-analysis/'
                entries=[WriteEntry(path=target+name,data=(root/name).read_bytes(),mode=0o444,owner='nobody',group='nogroup')
                         for name in ('worker.py','validator.py','confinement.py')]
                entries += [WriteEntry(path=target+'request.json',data=canonical(request),mode=0o444,owner='nobody',group='nogroup'),
                            WriteEntry(path=target+'result.json',data=b'',mode=0o600,owner='nobody',group='nogroup')]
                await sandbox.files.write_files(entries)
                # Fixed argv; no plan strings, paths, shell text or commands supplied by the caller.
                t=time.perf_counter()
                execution=await sandbox.commands.run(['/usr/bin/python3','-I','-S','-B',target+'worker.py',target]+(['probe']if _probe else []),
                    opts=RunCommandOpts(timeout=timedelta(seconds=timeout),uid=65534,gid=65534,working_directory=target,
                                        envs={'HOME':'/nonexistent','LANG':'C.UTF-8'}))
                result['runtime_executed']=self.factory is None
                result['metrics']['command_rpc_s']=time.perf_counter()-t
                if execution.error or execution.exit_code!=0:
                    result.update(status='TOOL_ERROR',errors=['REMOTE_WORKER_FAILED']);return result
                from experiments.agent_sandbox.pilot.validator import strict_json
                # Worker file size is bounded by RLIMIT_FSIZE; request still limits transfer to <=128 KiB.
                raw=await sandbox.files.read_bytes(target+'result.json',limit=131072)
                output=strict_json(raw)
                if _probe:
                    required={'environment_scrubbed','outside_read','home_read','traversal','outside_write','new_file','network_tcp','network_udp_dds','docker_socket','existing_device','hardware','fork','exec'}
                    checks=output.get('probe',{})
                    passed=set(checks)==required and all(v is True for v in checks.values())
                    result.update(status='PROBE_PASSED'if passed else 'TOOL_ERROR',probe=output,errors=[]if passed else ['ISOLATION_PROBE_FAILED'])
                    return result
                if (output.get('plan_hash') is not None and output.get('plan_hash')!=digest(base64.b64decode(request['input_b64']))) or output.get('status') not in ('VALIDATED','REJECTED') or output.get('authorized_for_execution') is not False or (output.get('status')=='VALIDATED' and output.get('plan_hash')!=request['plan_hash']):
                    result.update(status='TOOL_ERROR',errors=['REMOTE_OUTPUT_HASH_OR_SCHEMA']);return result
                result.update(status=output['status'],errors=output['errors'],analysis=output)
                result['metrics']['validation_s']=output.get('worker_validation_s')
                result['metrics']['initialization_scope']='remote sandbox readiness; not local worker startup'
                result['evidences']=[{'kind':'ANALYSIS_JSON','sha256':digest(canonical(output))},{'kind':'DEPLOYMENT_REFERENCE_NOT_ATTESTATION','sha256':self.deployment.isolation_evidence_sha256}]
                try:
                    result['metrics']['runtime_metrics']= (await sandbox.get_metrics()).model_dump(mode='json')
                except Exception: result['metrics']['runtime_metrics']=None
                return result
        except TimeoutError:
            result.update(status='TIMEOUT',errors=['REMOTE_WALL_TIMEOUT']);return result
        except asyncio.CancelledError:
            result.update(status='TOOL_ERROR',errors=['CANCELLED']);raise
        except Exception as error:
            result['errors']=[type(error).__name__]
            if sandbox is not None: result['status']='TOOL_ERROR'
            return result
        finally:
            if sandbox is not None:
                try:
                    await asyncio.shield(asyncio.wait_for(sandbox.kill(),timeout=5))
                    result['cleanup_confirmed']=True
                except Exception:
                    result.update(status='TOOL_ERROR',cleanup_confirmed=False)
                    result['errors'].append('CLEANUP_NOT_CONFIRMED_TTL_REQUIRED')
                finally:
                    try: await asyncio.wait_for(sandbox.close(),timeout=5)
                    except Exception: pass
            result['duration_s']=time.perf_counter()-start
            result['output_hash']=digest(canonical(result))
