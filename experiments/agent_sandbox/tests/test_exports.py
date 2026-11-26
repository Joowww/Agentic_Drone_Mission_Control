import csv
import json
from pathlib import Path
import pytest
from experiments.agent_sandbox.pilot.observability import redact,export_graph
from experiments.agent_sandbox.pilot.telemetry_csv import export_jsonl


def test_secrets_prompts_and_coordinates_are_redacted():
    r=redact({'api_key':'sk-private-123456789','prompt':'confidential','x':'Bearer abcXYZ123',
              'coordinates':[1,2],'other':'password=abc lat -35.12345, 149.12345'})
    encoded=json.dumps(r)
    for secret in ['sk-private','confidential','abcXYZ','password=abc','35.12345','149.12345']:
        assert secret not in encoded
    assert r['prompt']['sha256']


def test_observed_graph_correlation_and_no_fabricated_spans(tmp_path):
    p=tmp_path/'events.jsonl'
    rows=[dict(schema='tfg.multiagent.trace/1',mission_id='M1',run_id='R1',span_id='a',parent_span_id=None,
               started_utc='2026-11-26T00:00:00+00:00',kind='agent',name='request',status='OK',duration_s=1),
          dict(schema='tfg.multiagent.trace/1',mission_id='M1',run_id='R1',span_id='b',parent_span_id='a',
               started_utc='2026-11-26T00:00:01+00:00',kind='tool',name='validate',status='REJECTED')]
    p.write_text('\n'.join(map(json.dumps,rows)))
    r=export_graph(p)
    assert len(r['events'])==2 and len(r['span_batches'][0]['spans'])==1
    assert r['events'][0]['trace_id']==r['events'][1]['trace_id']
    assert r['events'][1]['parent_span_id']==r['events'][0]['span_id']
    assert r['events'][1]['duration_s'] is None and r['events'][1]['measured_cost'] is None
    assert r['remote_sent'] is False
    rows[1]['parent_span_id']='missing';p.write_text('\n'.join(map(json.dumps,rows)))
    with pytest.raises(ValueError):export_graph(p)


def test_csv_preserves_frequencies_and_missing_battery(tmp_path):
    rows=[{'monotonic':10.,'kind':'odometry','speed':.1,'z':.2,'x':100},
          {'monotonic':10.1,'kind':'odometry','speed':.2,'z':.3},
          {'monotonic':11.,'kind':'mavlink','message':{'mavpackettype':'HEARTBEAT','base_mode':128,'custom_mode':4}}]
    p=tmp_path/'trace.jsonl';p.write_text('\n'.join(map(json.dumps,rows)))
    r=export_jsonl(p,tmp_path/'csv',mission_id='m',vehicle_id='rover')
    counts={x['file']:x['rows'] for x in r['signals']}
    assert counts['rover__speed_mps.csv']==2 and counts['rover__armed.csv']==1
    assert not (tmp_path/'csv/rover__battery_percent.csv').exists()
    assert not (tmp_path/'csv/rover__position_x_m.csv').exists()
    assert r['interpolation'] is False
    with pytest.raises(ValueError):export_jsonl(p,tmp_path/'other',mission_id='m',vehicle_id='../a')
    with pytest.raises(ValueError):export_jsonl(p,tmp_path/'other',mission_id='m',vehicle_id='r',expected_sha='0'*64)


def test_versioned_ros_keeps_observer_clock_and_signal_counts(tmp_path):
    from experiments.agent_sandbox.pilot.telemetry_csv import export_versioned_ros
    wrapper={'stdout':json.dumps({'observations':{
      '/ap/v1/status':[{'elapsed_seconds':1.25,'received_at_utc':'2026-11-26T00:00:00Z','message':{'armed':False,'mode':9}}],
      '/ap/v1/geopose/filtered':[{'elapsed_seconds':1.3,'received_at_utc':'2026-11-26T00:00:00Z','message':{'pose':{'position':{'altitude':584,'latitude':-35.,'longitude':149.}}}}]}})}
    p=tmp_path/'observer.json';p.write_text(json.dumps(wrapper))
    r=export_versioned_ros(p,tmp_path/'csv')[0]
    assert r['origin_s']==0 and r['clock']=='RECORDED_OBSERVER_ELAPSED_SECONDS'
    assert {s['rows'] for s in r['signals']}=={1}
    assert not (tmp_path/'csv/ap_v1/ap_v1__latitude.csv').exists()


def test_actual_local_decision_span(tmp_path):
    from experiments.agent_sandbox.pilot.decision_trace import invoke
    from experiments.agent_sandbox.pilot.local import LocalExecutor
    from experiments.agent_sandbox.pilot.contract import request_for
    raw=(Path(__file__).parents[1]/'fixtures/recorded_rover.plan').read_bytes()
    path=tmp_path/'decisions.jsonl'
    result=invoke(LocalExecutor(tmp_path/'runs'),request_for(raw,mission_id='m',constraints={'battery_percent':1}),path)
    payload=export_graph(path)
    assert result['status']=='REJECTED'
    assert payload['events'][0]['status']=='REJECTED'
    assert payload['events'][0]['output']['errors']==['BATTERY_INSUFFICIENT']
    assert payload['events'][0]['duration_s']>0
    assert payload['events'][0]['measured_tokens'] is None


def test_mavlink_units_frames_and_position_opt_in(tmp_path):
    rows=[{'monotonic':10.,'kind':'mavlink','message':{'mavpackettype':'GLOBAL_POSITION_INT',
        'alt':584000,'relative_alt':1200,'vx':300,'vy':400,'vz':-50,'hdg':65535,'lat':-353000000,'lon':1490000000}},
        {'monotonic':11.,'kind':'mavlink','message':{'mavpackettype':'LOCAL_POSITION_NED','vx':1.,'vy':2.,'vz':-.5,'x':10.,'y':20.,'z':-1.}}]
    p=tmp_path/'trace.jsonl';p.write_text('\n'.join(map(json.dumps,rows)))
    export_jsonl(p,tmp_path/'safe',mission_id='m',vehicle_id='r')
    def value(name):
        with (tmp_path/'safe'/('r__'+name+'.csv')).open() as f:return float(list(csv.reader(f))[1][1])
    assert value('height_amsl_m')==584 and value('relative_height_m')==1.2
    assert value('global_horizontal_speed_mps')==5 and value('vertical_speed_up_mps')==.5
    assert value('ned_z_down_m')==-1
    assert not (tmp_path/'safe/r__latitude.csv').exists()
    assert not (tmp_path/'safe/r__heading_deg.csv').exists()
    export_jsonl(p,tmp_path/'position',mission_id='m',vehicle_id='r',include_positions=True)
    assert (tmp_path/'position/r__latitude.csv').exists()
