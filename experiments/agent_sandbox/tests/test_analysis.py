import base64
import copy
import hashlib
import json
from pathlib import Path
import pytest
from experiments.agent_sandbox.pilot.contract import request_for
from experiments.agent_sandbox.pilot.validator import analyze, canonical, MAX_BYTES

BASE=Path(__file__).parents[1]
RAW=(BASE/'fixtures/recorded_rover.plan').read_bytes()


def test_recorded_plan_identity_geometry_and_no_authority():
    r=analyze(request_for(RAW))
    assert r['status']=='VALIDATED'
    assert r['authorized_for_execution'] is False
    assert r['plan_hash']=='691e907b0d97f2cb8550e59ec8d3f6e8e96b84169cd50ed441395a282fefa94a'
    assert r['metrics']['waypoint_count']==3
    assert r['metrics']['horizontal_distance_m']==pytest.approx(2.3967593568)


@pytest.mark.parametrize('raw', [b'{',b'[]',b'null',b'{"x":1,"x":2}',b'{"x":NaN}',b'{"x":1e999}',b'\xff'])
def test_corrupt_input_rejected(raw):
    assert analyze(request_for(raw))['status']=='REJECTED'


@pytest.mark.parametrize('mutate,code',[
 (lambda p:p.update(command='rm -rf /'), 'PLAN_SCHEMA'),
 (lambda p:p['mission']['items'][0].update(command=400), 'COMMAND_NOT_ALLOWED'),
 (lambda p:p['mission']['items'][1]['params'].__setitem__(4,91), 'COORDINATES_INVALID'),
 (lambda p:p['mission'].update(cruiseSpeed=31), 'SPEED_EXCESSIVE_OR_INVALID'),
 (lambda p:p['mission']['items'][1]['params'].__setitem__(6,-1), 'ALTITUDE_LIMIT'),
 (lambda p:p['mission']['items'][0].update(params=['$(touch /tmp/a)']*7),'PARAMETERS_INVALID'),
 (lambda p:p.pop('geoFence'),'AUXILIARY_SCHEMA'),
 (lambda p:p['mission']['items'][1].update(frame=0),'RELATIVE_ALTITUDE_REQUIRED'),
 (lambda p:p['mission']['items'][1].update(type='ComplexItem'),'COMMAND_NOT_ALLOWED')])
def test_schema_and_injection(mutate,code):
    p=json.loads(RAW);mutate(p)
    r=analyze(request_for(canonical(p)))
    assert r['status']=='REJECTED' and code in r['errors']


@pytest.mark.parametrize('c,code',[
 ({'battery_percent':5},'BATTERY_INSUFFICIENT'),({'wind_mps':15},'WIND_EXCESSIVE'),
 ({'max_items':2},'ITEM_COUNT'),({'bbox':[0,0,1,1]},'OUTSIDE_BOUNDS'),
 ({'forbidden_boxes':[[-36,149,-35,150]]},'FORBIDDEN_SEGMENT_INTERSECTION'),
 ({'max_route_m':1},'ROUTE_DISTANCE_LIMIT'),({'max_items':999999},'CONSTRAINT_RANGE'),
 ({'allow_commands':True},'CONSTRAINT_SCHEMA'),({'wind_mps':True},'CONTEXT_RANGE')])
def test_experimental_constraints(c,code):
    assert code in analyze(request_for(RAW,constraints=c))['errors']


def test_hash_and_operations():
    r=request_for(RAW);r['plan_hash']='f'*64
    assert analyze(r)['errors']==['INPUT_HASH_MISMATCH']
    r=request_for(RAW);r['operation']='EXECUTE_PHYSICAL_MISSION'
    assert analyze(r)['errors']==['OPERATION_NOT_ALLOWED']
    with pytest.raises(ValueError):request_for(b'x'*(MAX_BYTES+1))


@pytest.mark.parametrize('edit',[
 lambda p:p['mission']['items'][1].update(Altitude=99),
 lambda p:p['mission']['items'][1].update(AltitudeMode='shell'),
 lambda p:p['mission']['items'][1].update(command=22),
 lambda p:p['mission']['items'][0]['params'].__setitem__(0,0),
 lambda p:p['mission'].update(firmwareType=3.0)])
def test_conflicting_display_metadata_and_rover_commands(edit):
    p=json.loads(RAW);edit(p)
    assert analyze(request_for(canonical(p)))['status']=='REJECTED'


def test_machine_readable_contract_and_actual_response(tmp_path):
    import jsonschema
    from experiments.agent_sandbox.pilot.local import LocalExecutor
    request=request_for(RAW)
    jsonschema.validate(request,json.loads((BASE/'schemas/request.schema.json').read_text()))
    response=LocalExecutor(tmp_path/'runs').run(request)
    jsonschema.validate(response,json.loads((BASE/'schemas/response.schema.json').read_text()))
