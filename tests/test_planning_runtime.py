"""Optional existing CLI/MCP entrypoints use the same inference contract and expose no execution tools."""
import json
import os
import socket
import subprocess
import sys
from pathlib import Path
import pytest
from mission_control.adapters.hermes import mcp_server
from mission_control.planning.inference import runtime
from mission_control.planning.inference.planning_inference import PlanningInference
from mission_control.interfaces.cli.preparation_demo import SCENARIO,TEXT
from tests.test_planning_inference import FixtureModel


def test_runtime_requires_explicit_provider_and_is_disabled_by_default():
    assert runtime.supervisor_options({})=={}
    with pytest.raises(ValueError):runtime.supervisor_options({'TFG_PLANNING_INFERENCE':'1'})
    result=runtime.supervisor_options({'TFG_PLANNING_INFERENCE':'1','TFG_PLANNING_PROVIDER':'eetac'})
    assert result['inference'].config.provider=='eetac'
    assert result['coordination_config'].enabled


def test_mcp_uses_actual_existing_roles_without_a_second_legacy_model_call(tmp_path,monkeypatch):
    out=tmp_path/'out';out.mkdir(mode=0o700)
    for k,v in dict(TFG_SUPERVISOR_OUT=str(out),TFG_SUPERVISOR_SCENARIO=str(SCENARIO),TFG_PLANNING_INFERENCE='1',
        TFG_PLANNING_PROVIDER='ollama',TFG_LLM_PROVIDER='eetac').items():monkeypatch.setenv(k,v)
    def fixture(config,environ=None):return PlanningInference(config,adapter=FixtureModel())
    monkeypatch.setattr(runtime,'PlanningInference',fixture)
    def forbidden(*a,**kw):pytest.fail('legacy interpretation must not be called in explicitly selected hierarchical mode')
    monkeypatch.setattr(mcp_server,'_model_interpretation',forbidden)
    result=mcp_server.supervisor_plan_mission(TEXT)
    assert result['status']=='PLANNED'and not result['movement_authorized']
    assert result['hierarchical_inference']['calls']==6
    assert result['hierarchical_inference']['actual_model_calls']==0
    assert result['interpretation']['status']=='HIERARCHICAL_MODEL_PROPOSALS'
    assert not any('approv'in tool or'execut'in tool for tool in mcp_server.TOOLS)


def test_mcp_rejects_ambiguous_model_intent_before_inference(monkeypatch):
    monkeypatch.setenv('TFG_PLANNING_INFERENCE','1')
    result=mcp_server.supervisor_plan_mission(TEXT,intent={'drones_requested':1})
    assert result['status']=='BLOCKED_INTERPRETATION_MODEL'and result['mission_id']is None


def test_existing_cli_fails_closed_when_selected_provider_connection_fails(tmp_path):
    with socket.socket()as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
    env={**os.environ,'TFG_PLANNING_INFERENCE':'1','TFG_PLANNING_PROVIDER':'ollama',
        'TFG_PLANNING_ENDPOINT':f'http://127.0.0.1:{port}','TFG_PLANNING_TIMEOUT_S':'0.1'}
    process=subprocess.run([sys.executable,'-m','mission_control','supervisor','plan','--scenario',str(SCENARIO),
        '--out',str(tmp_path/'missions'),'--text',TEXT],env=env,capture_output=True,timeout=15)
    assert process.returncode==2,process.stderr.decode()
    report=json.loads(process.stdout)
    assert report['status']=='BLOCKED'and report['hierarchical_inference']['provider_errors']==1
    assert not list((tmp_path/'missions').glob('*/approvals'))
