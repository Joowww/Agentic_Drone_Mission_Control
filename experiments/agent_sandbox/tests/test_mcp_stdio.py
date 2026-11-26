import asyncio
import json
from pathlib import Path
import sys
import pytest


def test_actual_mcp_stdio_handshake_and_tool_call():
    pytest.importorskip('mcp')
    from mcp import ClientSession,StdioServerParameters
    from mcp.client.stdio import stdio_client
    from experiments.agent_sandbox.pilot.contract import request_for
    raw=(Path(__file__).parents[1]/'fixtures/recorded_rover.plan').read_bytes()
    async def run():
        params=StdioServerParameters(command=sys.executable,args=['-B','-m','experiments.agent_sandbox.pilot.cli','mcp'])
        async with stdio_client(params) as (read,write):
            async with ClientSession(read,write) as session:
                await session.initialize()
                tools=await session.list_tools()
                assert [t.name for t in tools.tools]==['experimental_analyze_qgc_plan']
                response=await session.call_tool('experimental_analyze_qgc_plan',request_for(raw,mission_id='stdio-demo'))
                assert not response.is_error
                value=response.structured_content
                if value is None: value=json.loads(response.content[0].text)
                assert value['status']=='VALIDATED' and value['authorized_for_execution'] is False
                assert value['plan_hash']==request_for(raw)['plan_hash']
    asyncio.run(run())
