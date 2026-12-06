"""Read-only inventory: configured provider, connection, model listing and optional authenticated response are distinct."""
from datetime import datetime,timezone
import argparse
import json
import os
from pathlib import Path
import time
import urllib.request
from urllib.parse import urlparse
import yaml
from mission_control.planning.inference import providers
from mission_control.domain import plans


def collect(*,profile=None,probe_remote=False):
    env=dict(os.environ);profiles=[]
    paths=[Path.home()/'.hermes/config.yaml',Path(profile)if profile else Path.home()/'.hermes/profiles/tfg-supervisor/config.yaml']
    for path in paths:
        if not path.is_file():continue
        value=yaml.safe_load(path.read_text())or{};model=value.get('model')or{}
        profiles.append(dict(kind='supervisor'if'tfg-supervisor'in str(path)else'default',provider=model.get('provider'),
            model=model.get('default'),endpoint_host=urlparse(model.get('base_url')or'').hostname,
            inference_status='CONFIGURATION_ONLY_NOT_A_RESPONSE'))
        if path==paths[-1]:
            configured=(value.get('mcp_servers')or{}).get('tfg-supervisor',{}).get('env')or{}
            # Values are used by the existing secret resolver, never serialized into the inventory.
            for key,val in configured.items():
                if key.startswith(('EETAC_','AIDA_','TFG_LLM_')):env[key]=val
    local=[]
    for port in (11434,11435):
        start=time.perf_counter();record=dict(host='127.0.0.1',port=port,at=datetime.now(timezone.utc).isoformat())
        try:
            with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/tags',timeout=3)as response:value=json.load(response)
            record.update(connection='HTTP_200',models=[{k:m.get(k)for k in ('name','digest','size')}for m in value.get('models',[])],inference_status='NOT_INFERRED_FROM_MODEL_LIST')
        except Exception as error:record.update(connection='UNAVAILABLE',error_class=type(error).__name__)
        record['duration_s']=time.perf_counter()-start;local.append(record)
    remote=[]
    for name in ('eetac','aida-qwen'):
        spec=providers.specs(env)[name];check=providers.transport_check(spec,env)
        record=dict(provider=name,requested_model=spec.model,host=check['host'],credential_present=check['credential_present'],
            transport_allowed=check['ok'],plaintext_optin_configured=bool(check['plaintext_optin']),at=datetime.now(timezone.utc).isoformat())
        if probe_remote and check['ok']:
            client=providers.ProviderClient([spec],timeout_s=4,retries=0,environ=env)
            try:
                response,_=client.complete([dict(role='user',content='Return one JSON object only: {"ready":true}.')],purpose='availability_probe')
                record.update(inference_status='RESPONSE_RECEIVED',response_text=response.text,response_metadata=response.metadata())
            except Exception as error:record.update(inference_status='NO_RESPONSE',error_class=type(error).__name__)
            record['attempts']=[{k:r.get(k)for k in ('provider','model','endpoint_host','status','error_class','latency_s','http_status')}for r in client.records]
        else:record['inference_status']='NOT_PROBED'if check['ok']else'REFUSED_BY_EXISTING_TRANSPORT_POLICY'
        remote.append(record)
    return dict(schema='tfg.planning-provider-inventory/1',local=local,remote=remote,hermes_profiles=profiles,
        note='Listing and configuration do not prove inference or end-to-end integration. No credentials are included. No service was started or modified.')


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--out',type=Path,required=True);p.add_argument('--profile',type=Path);p.add_argument('--probe-remote',action='store_true');a=p.parse_args()
    if a.out.exists():raise FileExistsError('inventory output must be new')
    report=collect(profile=a.profile,probe_remote=a.probe_remote);plans.write_json(a.out,report);print(json.dumps(report,indent=2))


if __name__=='__main__':main()
