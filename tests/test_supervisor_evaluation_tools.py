"""Offline scientific exports, passive measurement and explicit observability destination boundaries."""
import asyncio
import copy
import csv
import json
import os
from pathlib import Path

import pytest

from experiments.agent_sandbox.gazebo.perf_probe import measure, rtf
from experiments.agent_sandbox.gazebo.preflight import check_fleet, matrix
from experiments.agent_sandbox.pilot.flight_metrics import metrics, normalize_tlog
from mission_control.execution.coordinator import BASELINE_FLEET
from multiagent.supervisor.observability import export_trace
from mission_control.tracing.trace import Tracer


def test_rtf_from_recorded_times_skips_pauses_and_rewinds():
    result=rtf([dict(real_time=i,sim_time=s,paused=p)for i,s,p in [(0,0,False),(2,1,False),(4,1,True),(6,2,False)]])
    assert result['median']==.5 and result['samples']==2 and result['skipped_intervals']==1


def test_rtf_absent_is_not_fabricated(tmp_path):
    report=measure([os.getpid()],tmp_path/'perf',duration_s=.1,interval_s=.05)
    assert report['rtf'] is None and report['samples']>=1 and report['peak_rss_kib']>0


@pytest.mark.parametrize('field', ['sysid','instance','endpoint','namespace'])
def test_fleet_duplicate_identity_rejected(field):
    fleet=copy.deepcopy(BASELINE_FLEET);fleet['drone_02'][field]=fleet['drone_01'][field]
    assert check_fleet(fleet)['status']=='REFUSED'
    assert matrix()['executed']is False and matrix()['identity_check']['status']=='PASS'


def test_telemetry_unknown_arm_and_absent_positions_stay_unknown():
    r=metrics([dict(monotonic=1,kind='mavlink',message={'mavpackettype':'SYS_STATUS'})])
    assert r['final_armed']is None and r['path_horizontal_m']is None
    assert r['waypoint_min_observed_horizontal_error_m']is None
    assert r['mission_completion']=='NOT_INFERRED_FROM_TELEMETRY'


def test_telemetry_position_timing_units_and_armed():
    rows=[dict(monotonic=t,kind='mavlink',message=dict(mavpackettype='GLOBAL_POSITION_INT',lat=450000000,
          lon=10000000+i*100,relative_alt=5000))for i,t in enumerate([10,12,15])]
    rows.append(dict(monotonic=15,kind='mavlink',message=dict(mavpackettype='HEARTBEAT',base_mode=128,custom_mode=4)))
    r=metrics(rows)
    assert r['final_armed'] is True and r['duration_s']==5
    assert [p[0]for p in r['actual_trajectory']]==[10,12,15]
    assert all(p[3]==5 for p in r['actual_trajectory'])
    assert r['path_horizontal_m']>0


def test_tlog_rejects_network_endpoints_and_bad_hash_before_import(tmp_path):
    with pytest.raises(ValueError):normalize_tlog(Path('udp:127.0.0.1:14550'),tmp_path/'out',expected_sha='x')
    p=tmp_path/'empty.tlog';p.write_bytes(b'')
    with pytest.raises(ValueError,match='hash mismatch'):normalize_tlog(p,tmp_path/'out',expected_sha='bad')


def test_local_opik_export_never_calls_transport_and_redacts(tmp_path):
    t=Tracer(mission_id='M',run_id='R')
    with t.span('supervisor','tool','test',inputs={'api_key':'TEST_SECRET_ABC123'}):pass
    def forbidden(*a,**kw):pytest.fail('unexpected remote request')
    r=export_trace(t.records,tmp_path/'export',transport=forbidden)
    assert r['status']=='DRY_RUN_NOT_SENT'
    assert 'TEST_SECRET_ABC123' not in (tmp_path/'export/opik_dry_run.json').read_text()


def test_opik_remote_requires_explicit_destination(tmp_path):
    with pytest.raises(ValueError,match='explicit endpoint and workspace'):
        export_trace([],tmp_path/'export',send=True,endpoint='https://example.invalid')


def test_actual_supervisor_mcp_stdio_integration(tmp_path):
    pytest.importorskip('mcp')
    from experiments.agent_sandbox.pilot.integration_demo import demo
    result=asyncio.run(demo(tmp_path/'demo'))
    assert result['transport']=='REAL_STDIO_MCP'
    assert result['planning']['status']=='PLANNED'
    assert all(x['status']=='VALIDATED'for x in result['planning']['experimental_analysis'])
    calls=[json.loads(l)for l in (tmp_path/'demo/mcp_calls.jsonl').read_text().splitlines()]
    assert [r['tool']for r in calls]==['supervisor_plan_mission','supervisor_analyze_plan','supervisor_get_manifest']
    assert calls[0]['run_id']==result['planning']['run_id']


def test_profile_exposes_analysis_only_by_explicit_flag():
    from mission_control.adapters.hermes.mcp_server import hermes_profile_entry
    regular=next(iter(hermes_profile_entry('/python','/private').values()))
    experimental=next(iter(hermes_profile_entry('/python','/private',experimental_analysis=True).values()))
    assert 'supervisor_analyze_plan' not in regular['tools']['include']
    assert experimental['env']['TFG_PLAN_ANALYSIS']=='1'
    assert 'supervisor_analyze_plan' in experimental['tools']['include']


def test_battery_monitors_units_and_unknown_values_stay_separate(tmp_path):
    from experiments.agent_sandbox.pilot.telemetry_csv import export_jsonl
    rows=[]
    for monitor,fields in [(0,dict(battery_remaining=70,current_battery=1234,voltages=[4000,4000]+[65535]*8,time_remaining=120)),
                           (1,dict(battery_remaining=-1,current_battery=-1,voltages=[65535]*10,time_remaining=0))]:
        rows.append(dict(monotonic=10,kind='mavlink',message=dict(mavpackettype='BATTERY_STATUS',id=monitor,**fields)))
    source=tmp_path/'battery.jsonl';source.write_text('\n'.join(map(json.dumps,rows)))
    report=export_jsonl(source,tmp_path/'csv',mission_id='m',vehicle_id='v')
    names={s['file']for s in report['signals']}
    assert 'v__battery_0__voltage_v.csv' in names
    assert not any('battery_1' in n for n in names)
    data=list(csv.reader((tmp_path/'csv/v__battery_0__voltage_v.csv').open()))
    assert float(data[1][1])==8.0
    data=list(csv.reader((tmp_path/'csv/v__battery_0__current_a.csv').open()))
    assert float(data[1][1])==12.34


def test_guided_targets_are_observations_and_not_qgc_mission_completion():
    target=dict(monotonic=1,kind='planned_target',message=dict(mavpackettype='SET_POSITION_TARGET_GLOBAL_INT',
        coordinate_frame=6,type_mask=3576,lat_int=450000000,lon_int=10000000,alt=5))
    pos=dict(monotonic=2,kind='mavlink',message=dict(mavpackettype='GLOBAL_POSITION_INT',lat=450000000,
        lon=10000000,relative_alt=5000))
    r=metrics([target,target,pos])
    assert len(r['planned_waypoints_wgs84'])==1
    assert r['planned_source']=='OBSERVED_GUIDED_SETPOINTS'
    assert r['waypoint_min_observed_horizontal_error_m']==[0]
    assert r['mission_completion']=='NOT_INFERRED_FROM_TELEMETRY'


def test_emitted_evidence_auditor_detects_changed_response(tmp_path):
    from experiments.agent_sandbox.pilot.verify_integration import audit
    from experiments.agent_sandbox.pilot.integration_eval import SEED
    from mission_control.safety.plan_analysis import analyze_plan,AnalysisConfig
    r=analyze_plan(SEED.read_bytes(),config=AnalysisConfig(True),evidence_dir=tmp_path/'proof',
                   mission_id='M',vehicle_id='rover_01',run_id='R')
    report=audit(tmp_path)
    assert not report['failures'] and len(report['analysis_checks'])==1
    (Path(r['evidence_dir'])/'response.json').write_text('{}')
    # An unauthorized malformed response can be reported as invalid or refused by the strict reader.
    with pytest.raises(KeyError):audit(tmp_path)
