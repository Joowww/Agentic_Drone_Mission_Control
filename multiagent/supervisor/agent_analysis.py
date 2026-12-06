"""Bounded actual MCP stdio analysis of an already generated immutable mission; read-only tools only."""
from __future__ import annotations
import asyncio
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time
from multiagent.supervisor.pipeline_demo import ROOT, decode, save


def check_result(value,*,mission_id,vehicle_id,plan_hash):
    if not isinstance(value,dict)or value.get('authorized_for_execution')is not False:
        raise ValueError('analysis cannot grant authority')
    if (value.get('mission_id'),value.get('vehicle_id'),value.get('plan_hash'))!=(mission_id,vehicle_id,plan_hash):
        raise ValueError('analysis identity/hash mismatch')
    if value.get('status')not in {'VALIDATED','REJECTED','TOOL_ERROR','TIMEOUT','SANDBOX_UNAVAILABLE'}:
        raise ValueError('analysis status')
    return value


async def analyze(mission,out,*,scenario,deadline_s=5.0,retries=0,fault=None):
    from mcp import ClientSession,StdioServerParameters
    from mcp.client.stdio import stdio_client
    if type(retries)is not int or not 0<=retries<=1 or not .000001<=deadline_s<=10:raise ValueError('bounded tool budget required')
    if fault not in {None,'tool-error','tool-timeout'}:raise ValueError('unknown fault')
    mission,out=Path(mission),Path(out);out.mkdir(parents=True,exist_ok=False)
    manifest=json.loads((mission/'manifest.json').read_bytes());rows=[]
    with tempfile.TemporaryDirectory(prefix='tfg-agent-analysis-')as tmp:
        private=Path(tmp);shutil.copytree(mission,private/manifest['mission_id'])
        params=StdioServerParameters(command=sys.executable,args=['-B','-m','mission_control.adapters.hermes.mcp_server'],cwd=ROOT,
            env={'TFG_SUPERVISOR_OUT':str(private),'TFG_SUPERVISOR_SCENARIO':str(scenario),'TFG_PLAN_ANALYSIS':'1',
                 'TFG_PLAN_ANALYSIS_TIMEOUT_S':'2','TFG_LLM_PROVIDER':''})
        async with stdio_client(params)as(read,write):
            async with ClientSession(read,write)as session:
                await asyncio.wait_for(session.initialize(),10)
                for v in manifest['vehicles']:
                    for attempt in range(retries+1):
                        start=time.perf_counter();tool='unavailable_readonly_analysis'if fault=='tool-error'else'supervisor_analyze_plan'
                        arguments=dict(mission_id=manifest['mission_id'],vehicle_id=v['vehicle_id'])
                        row=dict(tool=tool,transport='ACTUAL_MCP_STDIO',vehicle_id=v['vehicle_id'],mission_id=manifest['mission_id'],
                                 plan_sha256=v['plan']['sha256'],attempt=attempt+1,execution_authorized=False,
                                 client_deadline_s=.000001 if fault=='tool-timeout'else deadline_s)
                        pending=asyncio.create_task(session.call_tool(tool,arguments));response=None
                        try:
                            try:reply=await asyncio.wait_for(asyncio.shield(pending),row['client_deadline_s'])
                            except asyncio.TimeoutError:
                                row['status']='TIMEOUT';row['deadline_exceeded']=True
                                # Allow the bounded read-only worker to finish and expose cleanup evidence.
                                # This grace is measured, not concealed as meeting the client deadline.
                                reply=await asyncio.wait_for(pending,8)
                            response=check_result(decode(reply,'agent_analysis'),mission_id=manifest['mission_id'],
                                                   vehicle_id=v['vehicle_id'],plan_hash=v['plan']['sha256'])
                            row.setdefault('status',response['status']);row['eventual_response']=response
                            directory=Path(response['evidence_dir'])
                            if not directory.resolve().is_relative_to(private.resolve()):raise ValueError('analysis evidence escaped private root')
                            target=out/(v['vehicle_id']+'-'+str(attempt+1));shutil.copytree(directory,target)
                            raw=json.loads((target/'response.json').read_bytes());row['cleanup_confirmed']=raw.get('cleanup_confirmed')is True
                        except Exception as error:
                            row.setdefault('status','TOOL_ERROR');row['error_type']=type(error).__name__
                            if not pending.done():pending.cancel()
                        row['duration_s']=time.perf_counter()-start;rows.append(row)
                        if row['status']not in {'TOOL_ERROR','TIMEOUT'}:break
    save(out/'calls.json',rows)
    return rows
