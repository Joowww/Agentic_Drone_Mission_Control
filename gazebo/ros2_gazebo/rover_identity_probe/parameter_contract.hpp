#pragma once
// Pure fixed request/value contract. No ROS/DDS participant or control command.
#include <cmath>
#include <iomanip>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>
namespace tfg_identity_probe {
inline unsigned parameter_domain(unsigned domain) {
 if(domain!=0 && domain!=87)throw std::runtime_error("Unreviewed DDS domain");
 return domain;
}
inline std::vector<std::string> parameter_names(bool failsafe) {
 if(!failsafe)return {"MAV_SYSID","DDS_USE_NS"};
 return {"MAV_SYSID","DDS_USE_NS","GUID_TIMEOUT","ATC_ACCEL_MAX","ATC_DECEL_MAX",
         "FS_GCS_ENABLE","FS_ACTION","FS_CRASH_CHECK"};
}
inline std::string parameter_names_json(bool failsafe) {
 std::string out="[";for(const auto& name:parameter_names(failsafe)){
  if(out.size()>1){out+=",";}
  out+="\""+name+"\"";
 }return out+"]";
}
template<class Values>std::string parameter_values_json(const Values& values,bool failsafe) {
 const auto names=parameter_names(failsafe);
 if(values.size()!=names.size())throw std::runtime_error("Incomplete parameter response");
 if(values[0].type!=2 || values[1].type!=2 || values[0].integer_value!=3 || values[1].integer_value!=1)
  throw std::runtime_error("Unexpected rover identity parameters");
 std::ostringstream out;out<<std::setprecision(17)<<"{";
 for(size_t i=0;i<names.size();++i){
  const bool real=i>=2&&i<=4;
  if(values[i].type!=(real?3:2))throw std::runtime_error("Wrong parameter type");
  if((i==0&&values[i].integer_value!=3)||(i==1&&values[i].integer_value!=1))
   throw std::runtime_error("Unexpected rover parameter identity");
  if(real&&!std::isfinite(values[i].double_value))throw std::runtime_error("Nonfinite parameter value");
  if(i){out<<",";}
  out<<"\""<<names[i]<<"\":";
  if(real)out<<values[i].double_value;else out<<values[i].integer_value;
 }
 out<<"}";return out.str();
}
}
