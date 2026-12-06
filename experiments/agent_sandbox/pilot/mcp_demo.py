"""One narrow MCP tool, no generic shell, file, runtime creation, approval or flight tool."""
from experiments.agent_sandbox.pilot.contract import request_for
from experiments.agent_sandbox.pilot.local import LocalExecutor
from experiments.agent_sandbox.pilot.validator import MAX_BYTES

TOOL={"name":"experimental_analyze_qgc_plan", "description":"Static non-operational analysis; NEVER flight authorization.",
      "inputSchema":{"type":"object","required":["mission_id","plan_hash","operation","constraints","timeout_s","input_b64"],
                     "additionalProperties":False,"properties":{
                         "mission_id":{"type":"string","maxLength":120},"plan_hash":{"type":"string","pattern":"^[a-f0-9]{64}$"},
                         "operation":{"const":"ANALYZE_QGC_PLAN"},"constraints":{"type":"object"},
                         "timeout_s":{"type":"number","minimum":.05,"maximum":10},
                         "input_b64":{"type":"string","maxLength":((MAX_BYTES+2)//3)*4}}}}


def call(arguments,run_root):
    return LocalExecutor(run_root).run(arguments)


def serve(run_root):
    # Optional existing MCP dependency; never imports or modifies the production supervisor.
    from mcp.server.mcpserver import MCPServer
    server=MCPServer('experimental-plan-analysis')
    @server.tool(name=TOOL['name'])
    def analyze_qgc_plan(mission_id:str,plan_hash:str,operation:str,constraints:dict,timeout_s:float,input_b64:str)->dict:
        return call(dict(mission_id=mission_id,plan_hash=plan_hash,operation=operation,constraints=constraints,
                         timeout_s=timeout_s,input_b64=input_b64),run_root)
    server.run(transport='stdio')
