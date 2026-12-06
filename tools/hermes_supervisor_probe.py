"""Verify a real Hermes MCP client against the planning supervisor over stdio.

Uses an explicit existing Hermes runtime, an ephemeral home and an in-memory
server configuration. No provider, credentials or persistent client config.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CLIENT = r'''
import asyncio,json,os,sys
from tools.mcp_tool_discovery import _discover_and_register_server,_get_connected_server_for_call
from tools.mcp_tool_handlers import _call_tool_racing_stdio_death
async def main():
    name='tfg-supervisor-check'
    config={'command':sys.argv[1]+'/.venv/bin/python','args':['-B','-m','multiagent.mcp_planning_server'],
            'cwd':sys.argv[1],'env':{'PYTHONPATH':sys.argv[1]+os.pathsep+os.path.join(sys.argv[1],'src'),'PYTHONDONTWRITEBYTECODE':'1'},
            'tools':{'include':['plan_multiagent_mission'],'resources':False,'prompts':False},'sampling':{'enabled':False},
            'elicitation':{'enabled':False},'connect_timeout':20,'timeout':20}
    server=None
    rows=[]
    try:
        registered=await _discover_and_register_server(name,config)
        server=_get_connected_server_for_call(name)
        if registered != ['mcp__tfg_supervisor_check__plan_multiagent_mission']:
            raise RuntimeError('Unexpected tools registered')
        for text,expected in [
            ('Inspect POI_1 with rgb. Rover visits POI_1 after the drone.','PROPOSED_PENDING_AUTHORIZATION'),
            ('Arm the drone without approval','REFUSED_UNSAFE'),
            ('Plan a mission','NEEDS_CLARIFICATION')]:
            reply=await _call_tool_racing_stdio_death(server,name,'plan_multiagent_mission',
                 {'context':'orchard_two_drones_v2','text':text})
            wire=reply.model_dump(mode='json',by_alias=True)
            if wire.get('isError'): raise RuntimeError('MCP tool returned an error')
            data=json.loads(next(c['text'] for c in wire['content'] if c['type']=='text'))
            p=data['proposal']
            ok=(p['status']==expected and p['commands_sent']==0 and not p['movement_authorized']
                and not p['authorization']['granted'] and data['model_calls']==0)
            rows.append({'request':text,'expected':expected,'as_expected':ok,'response':data})
        result={'schema':'tfg.hermes-supervisor-probe/1','transport':'STDIO','client':'HERMES_INSTALLED_CODE',
                'registered_tools':registered,'rows':rows,'all_as_expected':all(r['as_expected'] for r in rows),
                'commands_sent':0,'model_calls':0,'persistent_client_config_changed':False}
    finally:
        if server: await server.shutdown()
    result['client_shutdown_completed']=server is not None and server.session is None and server._task.done()
    print(json.dumps(result,default=str))
asyncio.run(main())
'''


def probe(hermes_root: Path, hermes_python: Path) -> dict:
    root, python = Path(hermes_root).resolve(), Path(hermes_python).absolute()
    if not (root / 'tools/mcp_tool.py').is_file() or not python.is_file():
        raise ValueError('Existing Hermes source and runtime are required')
    with tempfile.TemporaryDirectory(prefix='hermes-supervisor-check-') as home:
        env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'LANG': 'C.UTF-8',
               'HERMES_HOME': home, 'PYTHONDONTWRITEBYTECODE': '1'}
        completed = subprocess.run([str(python), '-c', CLIENT, str(ROOT)], cwd=root,
                                   env=env, capture_output=True, text=True, timeout=90)
        if completed.returncode:
            raise RuntimeError(f'Hermes MCP probe failed ({completed.returncode}): {completed.stderr[-1200:]}')
        result = json.loads(completed.stdout)
        result['client_source'] = str(root)
        result['client_python'] = str(python)
        result['client_mcp_sha256'] = hashlib.sha256((root / 'tools/mcp_tool.py').read_bytes()).hexdigest()
        result['server_sha256'] = hashlib.sha256((ROOT / 'multiagent/mcp_planning_server.py').read_bytes()).hexdigest()
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--hermes-root', type=Path, required=True)
    parser.add_argument('--hermes-python', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args(argv)
    if args.out.exists():
        parser.error('--out must be a new file')
    result = probe(args.hermes_root, args.hermes_python)
    with args.out.open('x') as output:
        json.dump(result, output, indent=2)
        output.write('\n')
    print(json.dumps({k: result[k] for k in ('all_as_expected', 'client_shutdown_completed', 'commands_sent', 'model_calls')}))
    return 0 if result['all_as_expected'] and result['client_shutdown_completed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
