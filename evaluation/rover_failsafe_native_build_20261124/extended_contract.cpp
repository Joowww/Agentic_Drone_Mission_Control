#undef NDEBUG // this is a test TU: execute assertions even in Release
#define main receiver_entry_never_called
#include "observation_receiver.cpp"
#undef main
#include <cassert>
#include "guid_timeout_rpc.hpp"
#include <iostream>
#include <limits>
int main(){

 using namespace tfg_identity_probe;
 SetParameterType<SetRequest> set_type("rcl_interfaces::srv::dds_::SetParameters_Request_");
 SetRequest sr,copy;sr.parameters.resize(1);sr.parameters[0].name="GUID_TIMEOUT";
 sr.parameters[0].value.type=3;sr.parameters[0].value.double_value=2.;
 rt::SerializedPayload_t set_payload(32768);
 assert(set_type.serialize(&sr,&set_payload)&&set_type.deserialize(&set_payload,&copy));
 assert(copy.parameters.size()==1&&copy.parameters[0].name=="GUID_TIMEOUT"&&copy.parameters[0].value.double_value==2.);
 SetParameterType<SetResponse> result_type("rcl_interfaces::srv::dds_::SetParameters_Response_");
 SetResponse sa,sb;sa.results.resize(1);sa.results[0].successful=true;
 assert(result_type.serialize(&sa,&set_payload)&&result_type.deserialize(&set_payload,&sb)&&sb.results.size()==1&&sb.results[0].successful);

 assert(parameter_domain(0)==0 && parameter_domain(87)==87);
 bool rejected=false;try{parameter_domain(88);}catch(const std::runtime_error&){rejected=true;}assert(rejected);
 ParameterType<Request>rtq("rcl_interfaces::srv::dds_::GetParameters_Request_");
 ParameterType<Response>rta("rcl_interfaces::srv::dds_::GetParameters_Response_");
 rt::SerializedPayload_t payload(32768);Request q,qr;q.names=parameter_names(true);assert(q.names.size()==8);
 assert(rtq.serialize(&q,&payload)&&rtq.deserialize(&payload,&qr)&&q.names==qr.names);
 Response a,b;a.values.resize(8);a.values[0].type=2;a.values[0].integer_value=3;a.values[1].type=2;a.values[1].integer_value=1;
 for(int i=2;i<=4;++i){a.values[i].type=3;a.values[i].double_value=1.0;}
 for(int i=5;i<8;++i){a.values[i].type=2;a.values[i].integer_value=0;}
 assert(rta.serialize(&a,&payload)&&rta.deserialize(&payload,&b));
 assert(parameter_values_json(a.values,true)==parameter_values_json(b.values,true));
 ParameterType<Request>request_type("rcl_interfaces::srv::dds_::GetParameters_Request_");
 Request original_request,original_copy;original_request.names=parameter_names(false);
 assert(request_type.serialize(&original_request,&payload)&&request_type.deserialize(&payload,&original_copy));
 assert(original_copy.names==original_request.names&&original_copy.names.size()==2);
 std::vector<rcl_interfaces::msg::ParameterValue> original_values(a.values.begin(),a.values.begin()+2);
 assert(parameter_values_json(original_values,false).find("MAV_SYSID")!=std::string::npos);
 auto bad=b.values;bad.pop_back();rejected=false;try{parameter_values_json(bad,true);}catch(const std::runtime_error&){rejected=true;}assert(rejected);
 bad=b.values;bad[2].double_value=std::numeric_limits<double>::quiet_NaN();rejected=false;
 try{parameter_values_json(bad,true);}catch(const std::runtime_error&){rejected=true;}assert(rejected);
 std::cout<<"{\"native_failsafe_cdr_contract\":\"PASSED\",\"domain_0_preserved\":true,\"domain_87_supported\":true,\"dds_participant_created\":false,\"ros_initialized\":false}\n";
 return 0;
}
