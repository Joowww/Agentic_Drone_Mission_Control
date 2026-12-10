"""Numerical offline tests for the demo limits; no live provenance or authority."""
import pytest
from ros2_gazebo import rover_autopilot_failsafe as a


def envelope(timeout):
    return a.runaway_envelope(speed_mps=.10,guided_timeout_s=timeout,
        accel_max=1.,decel_max=0.,worker_watchdog_s=3.,rtf_upper=1.,budget_m=.35)


def test_three_second_timeout_exceeds_the_one_metre_demo_runaway_area():
    result=envelope(3.)
    assert result['layers']['AUTOPILOT_GUID_TIMEOUT']['bound_m']==pytest.approx(.3828125)
    assert all(not value['within_budget'] for value in result['scenarios'].values())
    assert a.required_guided_timeout_s(.10,budget_m=.35,accel_max=1.,decel_max=0.)==2.7


def test_proposed_timeout_fits_distance_but_is_not_live_accreditation():
    result=envelope(2.)
    assert result['layers']['AUTOPILOT_GUID_TIMEOUT']['bound_m']==pytest.approx(.2578125)
    assert all(value['within_budget'] for value in result['scenarios'].values())
    assert 'movement_authorized' not in result


def test_existing_observer_records_real_qos_and_never_grants_admission():
    import importlib.util
    from pathlib import Path
    from types import SimpleNamespace as S
    path=Path(__file__).parents[1]/'gazebo/ros2_gazebo/sim/demo_20261124/observe.py'
    spec=importlib.util.spec_from_file_location('demo_observer_qos_test',path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    endpoint=S(node_name='reader',node_namespace='/',topic_type='ardupilot_msgs/msg/Status',
        endpoint_gid=bytes(range(24)),qos_profile=S(reliability=2,durability=2,history=1,depth=5))
    node=S(get_publishers_info_by_topic=lambda topic:[],get_subscriptions_info_by_topic=lambda topic:[endpoint])
    result=module.status_endpoints(node)
    assert result['publishers']==[] and result['subscribers'][0]['qos']['depth']==5
    assert result['subscribers'][0]['gid']==bytes(range(24)).hex()
    assert result['eligible_for_motion_admission'] is False


@pytest.mark.parametrize('change',[None,'container_id','image_id','library_sha256','bridge_sha256'])
def test_status_probe_pair_is_exact_and_private_to_demo(change):
    import importlib.util,json
    from pathlib import Path
    from ros2_gazebo.rover_xrce_trace import selection as original
    folder=Path(__file__).parents[1]/'gazebo/ros2_gazebo/sim/demo_20261124'
    spec=importlib.util.spec_from_file_location('demo_status_pair_test',folder/'diagnostic_helpers/selection.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    manifest=json.loads((folder/'diagnostic-selection.json').read_text())['manifest']
    if change:manifest[change]=('sha256:' if change=='image_id' else '')+'0'*64
    with pytest.raises(ValueError):original.check_manifest(manifest)
    if change:
        with pytest.raises(ValueError):module.check_manifest(manifest)
    else:assert module.check_manifest(manifest)==manifest


def test_common_dds_profile_is_bound_before_existing_observer_starts():
    from ros2_gazebo import rover_demo_target as target
    payload=target.passive_payload('11111111-1111-4111-8111-111111111111',diagnostic=True)
    assert payload.index('export FASTRTPS_DEFAULT_PROFILES_FILE=')<payload.index('/demo/config/observe.py')
    assert payload.index('export FASTDDS_DEFAULT_PROFILES_FILE=')<payload.index('/demo/config/observe.py')
    assert 'DEFAULT_PROFILES_FILE' not in target.passive_payload('11111111-1111-4111-8111-111111111111',diagnostic=False)


@pytest.mark.parametrize('profile',[None,'/wrong/profile.xml'])
def test_diagnostic_bootstrap_refuses_an_unbound_dds_profile(tmp_path,monkeypatch,profile):
    import importlib.util,json,sys
    from pathlib import Path
    from types import SimpleNamespace
    folder=Path(__file__).parents[1]/'gazebo/ros2_gazebo/sim/demo_20261124'
    spec=importlib.util.spec_from_file_location('bootstrap_profile_guard',folder/'diagnostic_runtime.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    monkeypatch.setattr(module,'ROOT',tmp_path)
    (tmp_path/'diagnostic-selection.json').write_text(json.dumps({'domain':87}))
    owner='11111111-1111-4111-8111-111111111111'
    monkeypatch.setenv('TFG_DEMO_SESSION',owner)
    monkeypatch.setenv('TFG_DEMO_RUNTIME','/evidence/runtime/'+owner)
    monkeypatch.setenv('ROS_DOMAIN_ID','87')
    monkeypatch.setitem(sys.modules,'selection',SimpleNamespace())
    monkeypatch.setitem(sys.modules,'monitor',SimpleNamespace())
    monkeypatch.delenv('FASTRTPS_DEFAULT_PROFILES_FILE',raising=False)
    if profile:monkeypatch.setenv('FASTRTPS_DEFAULT_PROFILES_FILE',profile)
    with pytest.raises(AssertionError):module.bootstrap()


def test_loopback_restriction_preserves_standard_participant_discovery():
    import xml.etree.ElementTree as E
    from pathlib import Path
    root=Path(__file__).parents[1]/'gazebo/ros2_gazebo/sim/demo_20261124/fastdds-loopback.xml'
    tree=E.parse(root);ns={'f':'http://www.eprosima.com/XMLSchemas/fastRTPS_Profiles'}
    assert [n.text for n in tree.findall('.//f:interfaceWhiteList/f:address',ns)]==['127.0.0.1']
    assert tree.find('.//f:useBuiltinTransports',ns).text=='false'
    for name in ('initialPeersList','metatrafficUnicastLocatorList','defaultUnicastLocatorList','participantID'):
        assert tree.find('.//f:'+name,ns) is None
