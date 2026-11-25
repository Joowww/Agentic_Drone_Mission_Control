
// Separate, demo-only worker. Never called by the passive observation executable.
#define main observation_main_not_called
#include "observation_receiver.cpp"
#undef main
#include "guid_timeout_rpc.hpp"
int main(int argc,char**argv){
 if(argc!=5||std::string(argv[1])!="--session-id"||std::string(argv[3])!="--action")return 2;
 const std::string action=argv[4];if(action!="read"&&action!="set2"&&action!="restore3")return 2;
 try{
  tfg_identity_probe::Session session(argv[2]);
  auto selected=YAML::Load(session.selection)["descriptor"]["manifest"];
  if(selected["container_id"].as<std::string>()!="15506e2c59e8545e66a9e7f7cbad0bfd52b74fdb63ebf84d551f9ac5d3bdd7e2"||
     selected["image_id"].as<std::string>()!="sha256:01826bb6390fa763a03b6cc0e16230f8252dc1fa1f16a1e62109b929d27b2e32")return 2;
  if(!std::getenv("ROS_DOMAIN_ID")||std::string(std::getenv("ROS_DOMAIN_ID"))!="87")return 2;
  if(!std::getenv("FASTRTPS_DEFAULT_PROFILES_FILE")||std::string(std::getenv("FASTRTPS_DEFAULT_PROFILES_FILE"))!="/demo/config/fastdds-loopback.xml")return 2;
  if(action!="read"){
   auto a=YAML::Load(tfg_identity_probe::read(session.prefix+"/guid-timeout-authority.json"));
   auto now=std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
   if(a["session_id"].as<std::string>()!=session.id||a["target"].as<std::string>()!="tfg-rover-demo-20261124"||
      a["container_id"].as<std::string>()!=selected["container_id"].as<std::string>()||
      a["image_id"].as<std::string>()!=selected["image_id"].as<std::string>()||
      a["host_boot_id"].as<std::string>()!=session.boot||now>a["expires_monotonic"].as<double>()||
      !a["change_approved"].as<bool>()||!a["restore_approved"].as<bool>())return 2;
   int fd=open((session.prefix+"/guid-timeout-"+action+".claim").c_str(),O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW,0600);
   if(fd<0)return 2;
   if(close(fd)!=0)return 2;
  }
  Output output(session);output.emit("header","\"action\":"+quote(action)+",\"parameter\":\"GUID_TIMEOUT\"");
  const auto until=std::chrono::steady_clock::now()+std::chrono::seconds(5);
  if(action=="read"){
   tfg_identity_probe::ParameterRpc rpc(87,[&](const auto&e,const auto&v){output.emit(e,v);});
   while(!rpc.finished()&&std::chrono::steady_clock::now()<until){session.check();rpc.poll(std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count());std::this_thread::sleep_for(std::chrono::milliseconds(10));}
   if(!rpc.finished())return 2;
  }else{
   tfg_identity_probe::GuidTimeoutSetRpc rpc(87,action=="set2"?2.0:3.0,[&](const auto&e,const auto&v){output.emit(e,v);});
   while(!rpc.finished()&&std::chrono::steady_clock::now()<until){session.check();rpc.poll(std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count());std::this_thread::sleep_for(std::chrono::milliseconds(10));}
   if(!rpc.finished())return 2;
  }
  output.emit("footer","\"worker_closed\":true");return 0;
 }catch(const std::exception&){return 2;}
}
