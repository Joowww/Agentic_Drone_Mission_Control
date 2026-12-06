"""Actual stdio MCP -> main supervisor -> isolated plan worker -> local Opik/evidence, no vehicle transport."""
import argparse
import asyncio
import json
from pathlib import Path
import shutil
import sys
import tempfile

from experiments.agent_sandbox.pilot.integration_eval import SCENARIO, TEXT


def decode(result):
    if result.is_error:raise RuntimeError(str(result.content))
    return result.structured_content or json.loads(result.content[0].text)


async def demo(out):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    if out.exists():raise FileExistsError('new demo evidence directory required')
    out.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix='tfg-supervisor-mcp-') as private:
        params=StdioServerParameters(command=sys.executable,args=['-B','-m','mission_control.adapters.hermes.mcp_server'],
            env={'TFG_SUPERVISOR_OUT':private,'TFG_SUPERVISOR_SCENARIO':str(SCENARIO),
                 'TFG_PLAN_ANALYSIS':'1','TFG_LLM_PROVIDER':''})
        async with stdio_client(params)as (read,write):
            async with ClientSession(read,write)as session:
                await session.initialize();listing=await session.list_tools()
                planned=decode(await session.call_tool('supervisor_plan_mission',{'text':TEXT}))
                analysis=decode(await session.call_tool('supervisor_analyze_plan',
                    {'mission_id':planned['mission_id'],'vehicle_id':'rover_01'}))
                checked=decode(await session.call_tool('supervisor_get_manifest',{'mission_id':planned['mission_id']}))
        assert planned['status']=='PLANNED' and len(planned['experimental_analysis'])==3
        assert all(r['status']=='VALIDATED'for r in planned['experimental_analysis'])
        assert analysis['status']=='VALIDATED' and checked['status']=='INTACT'
        assert not planned['movement_authorized'] and not analysis['authorized_for_execution']
        shutil.copytree(Path(private)/planned['mission_id'],out/'mission')
        shutil.copyfile(Path(private)/'mcp_calls.jsonl',out/'mcp_calls.jsonl')
        result=dict(schema='tfg.supervisor.integration-demo/1',transport='REAL_STDIO_MCP',
            backend='LOCAL_LANDLOCK_SECCOMP_NOT_OPENSANDBOX',tools=[t.name for t in listing.tools],
            planning=planned,analysis=analysis,manifest_status=checked['status'],movement_authorized=False,
            evidence_relocation='private temporary server output copied verbatim into mission/; original evidence_dir paths are historical provenance, not live paths',
            opik_remote_sent=False)
        (out/'demo.json').write_text(json.dumps(result,indent=2)+'\n')
        return result


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--out',type=Path,required=True);a=p.parse_args()
    r=asyncio.run(demo(a.out));print(json.dumps(dict(status=r['planning']['status'],analysis=r['analysis']['status'],
        manifest=r['manifest_status'],movement_authorized=False,opik_remote_sent=False)))


if __name__=='__main__':main()
