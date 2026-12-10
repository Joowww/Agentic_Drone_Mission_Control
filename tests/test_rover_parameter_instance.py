"""Pure synthetic RPC evidence; never starts a server, participant or simulation."""
from copy import deepcopy
import pytest
from ros2_gazebo import rover_passive_validation as validation
from tests.test_rover_pending_links import rpc_fixture


@pytest.mark.parametrize('bad',[None,'pid','start_ticks','boot','domain','writer','public_future','old_session','uncommitted'])
def test_exact_server_incarnation_and_received_response_are_required(bad):
    request,reply,events,writer=deepcopy(rpc_fixture())
    # Synthetic domain 87, not an observation of the stopped demo.
    writer['domain']=87
    for event in events:
        if 'domain' in event:event['domain']=87
    if bad=='pid':writer['pid']+=1
    elif bad=='start_ticks':writer['process_start_ticks']=str(int(writer['process_start_ticks'])+1)
    elif bad=='boot':writer['boot_id']='another-host-boot'
    elif bad=='domain':writer['domain']=0
    elif bad=='writer':reply['sample_identity']['writer_guid']='09'*16
    elif bad=='public_future':reply['metadata_source']='PUBLIC_RCLPY_GET_PARAMETERS_RESPONSE'
    elif bad=='old_session':reply['session_id']='another-lifecycle'
    elif bad=='uncommitted':events[1]['committed']=False
    result=validation.correlate_rpc_v2(request,reply,events,writer)
    assert (result['state']=='PER_RESPONSE_METADATA_TO_XRCE_OBSERVED')==(bad is None)
    # Even correct per-response metadata is not a read of failsafe values or motion permission.
    assert result['movement_authorized'] is False
    assert result['source_association_verified'] is False


def test_fixed_native_failsafe_contract_without_ros_or_dds(tmp_path):
    import json, subprocess
    from pathlib import Path
    source=tmp_path/'parameters.cpp';binary=tmp_path/'parameters'
    source.write_text(r'''#include "parameter_contract.hpp"
#include <cassert>
#include <iostream>
#include <limits>
struct Value { int type=2;long integer_value=0;double double_value=0.; };
template<class F>void rejects(F f){bool rejected=false;try{f();}catch(const std::runtime_error&){rejected=true;}assert(rejected);}
int main(){using namespace tfg_identity_probe;
 assert(parameter_domain(0)==0&&parameter_domain(87)==87);
 rejects([]{parameter_domain(88);});
 assert(parameter_names(false).size()==2&&parameter_names(true).size()==8);
 std::vector<Value>v(8);v[0].integer_value=3;v[1].integer_value=1;
 for(int i=2;i<=4;++i){v[i].type=3;v[i].double_value=1.;}
 const auto good=parameter_values_json(v,true);
 auto bad=v;bad.pop_back();rejects([&]{parameter_values_json(bad,true);});
 bad=v;bad[0].integer_value=2;rejects([&]{parameter_values_json(bad,true);});
 bad=v;bad[2].type=2;rejects([&]{parameter_values_json(bad,true);});
 bad=v;bad[3].double_value=std::numeric_limits<double>::quiet_NaN();rejects([&]{parameter_values_json(bad,true);});
 std::cout<<good;
}''')
    include=Path(__file__).resolve().parents[1]/'gazebo/ros2_gazebo/rover_identity_probe'
    subprocess.run(['g++','-std=c++17','-Wall','-Wextra','-Werror','-I',str(include),str(source),'-o',str(binary)],check=True,capture_output=True)
    values=json.loads(subprocess.check_output([str(binary)],text=True))
    assert set(values)=={'MAV_SYSID','DDS_USE_NS','GUID_TIMEOUT','ATC_ACCEL_MAX','ATC_DECEL_MAX','FS_GCS_ENABLE','FS_ACTION','FS_CRASH_CHECK'}
    assert values['MAV_SYSID']==3 and values['DDS_USE_NS']==1
