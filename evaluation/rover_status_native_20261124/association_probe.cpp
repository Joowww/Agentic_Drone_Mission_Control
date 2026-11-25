
#include <uxr/agent/middleware/fastdds/FastDDSMiddleware.hpp>
#include <uxr/agent/middleware/utils/Callbacks.hpp>
#include <uxr/agent/utils/Conversion.hpp>
#include <fastdds/dds/publisher/DataWriter.hpp>
#include <fastdds/dds/domain/DomainParticipantFactory.hpp>
#include <fastdds/rtps/transport/UDPv4TransportDescriptor.h>
#include <fastdds/dds/core/status/PublicationMatchedStatus.hpp>
#include <rclcpp/rclcpp.hpp>
#include <ardupilot_msgs/msg/status.hpp>
#include <nav_msgs/msg/odometry.hpp>
#include <chrono>
#include <iostream>
#include <fstream>
#include <stdexcept>
namespace dd=eprosima::fastdds::dds;
namespace ux=eprosima::uxr;
int main(int argc,char**argv){
 if(argc==3){
  setenv("FASTRTPS_DEFAULT_PROFILES_FILE",argv[1],1);setenv("ROS_DOMAIN_ID","87",1);setenv("ROS_LOCALHOST_ONLY","1",1);
  const bool publishing=std::string(argv[2])=="publisher";
  rclcpp::init(0,nullptr);auto node=std::make_shared<rclcpp::Node>(publishing?"offline_pair_publisher":"offline_pair_subscriber");
  auto q=rclcpp::QoS(rclcpp::KeepLast(5)).best_effort().durability_volatile();
  rclcpp::Publisher<nav_msgs::msg::Odometry>::SharedPtr pub;
  rclcpp::Subscription<nav_msgs::msg::Odometry>::SharedPtr sub;
  if(publishing)pub=node->create_publisher<nav_msgs::msg::Odometry>("/rover1/odometry",q);
  else sub=node->create_subscription<nav_msgs::msg::Odometry>("/rover1/odometry",q,[](nav_msgs::msg::Odometry::ConstSharedPtr){});
  auto until=std::chrono::steady_clock::now()+std::chrono::seconds(7);
  while(std::chrono::steady_clock::now()<until)rclcpp::spin_some(node);
  std::cout<<"{\"offline_only\":true,\"samples_published\":0,\"matched\":"<<(publishing?pub->get_subscription_count():sub->get_publisher_count())<<"}\n";
  pub.reset();sub.reset();node.reset();rclcpp::shutdown();return 0;
 }

 bool profile=argc==2;
 if(profile)setenv("FASTRTPS_DEFAULT_PROFILES_FILE",argv[1],1);
 bool native_loopback=false;
 setenv("ROS_DOMAIN_ID","87",1);setenv("ROS_LOCALHOST_ONLY","1",1);
 const dd::DataWriter* status_writer=nullptr;
 std::function<void(const dd::DomainParticipant*,const dd::DataWriter*)> callback=
 [&](const dd::DomainParticipant* participant,const dd::DataWriter* w){
  status_writer=w;const auto q=participant->get_qos();
  if(!q.transport().use_builtin_transports&&q.transport().user_transports.size()==1){
   auto udp=std::dynamic_pointer_cast<eprosima::fastdds::rtps::UDPv4TransportDescriptor>(q.transport().user_transports[0]);
   native_loopback=udp&&udp->interfaceWhiteList==std::vector<std::string>{"127.0.0.1"};
  }
 };
 ux::middleware::CallbackFactory::getInstance().add_callback(ux::Middleware::Kind::FASTDDS,
   ux::middleware::CallbackKind::CREATE_DATAWRITER,std::move(callback));
 auto check=[](bool v){if(!v)throw std::runtime_error("OFFLINE_ENDPOINT_CONSTRUCTION_FAILED");};
 ux::FastDDSMiddleware middleware;
 dds::xrce::OBJK_DomainParticipant_Binary participant;participant.domain_id(87);participant.qos_profile("offline_ap");
 check(middleware.create_participant_by_bin(1,participant));
 dds::xrce::OBJK_Topic_Binary topic;topic.topic_name("rt/ap/v3/status");topic.type_name("ardupilot_msgs::msg::dds_::Status_");
 check(middleware.create_topic_by_bin(1,1,topic));
 dds::xrce::OBJK_Publisher_Binary publisher;check(middleware.create_publisher_by_bin(1,1,publisher));
 dds::xrce::OBJK_DataWriter_Binary writer;writer.topic_id(ux::conversion::raw_to_objectid(1,dds::xrce::OBJK_TOPIC));
 dds::xrce::OBJK_DataWriter_Binary_Qos qos;
 qos.base().qos_flags(static_cast<dds::xrce::EndpointQosFlags>(dds::xrce::is_reliable|dds::xrce::is_history_keep_last|dds::xrce::is_durability_transient_local));
 qos.base().history_depth(1);writer.qos(qos);
 check(middleware.create_datawriter_by_bin(14,1,writer));check(status_writer);
 rclcpp::init(0,nullptr);auto node=std::make_shared<rclcpp::Node>("offline_association_test");
 auto rq=rclcpp::QoS(rclcpp::KeepLast(5)).best_effort().durability_volatile();
 auto status=node->create_subscription<ardupilot_msgs::msg::Status>("/ap/v3/status",rq,[](ardupilot_msgs::msg::Status::ConstSharedPtr){});
 auto odom=node->create_subscription<nav_msgs::msg::Odometry>("/rover1/odometry",rq,[](nav_msgs::msg::Odometry::ConstSharedPtr){});
 auto odom_pub=node->create_publisher<nav_msgs::msg::Odometry>("/rover1/odometry",rq);
 auto until=std::chrono::steady_clock::now()+std::chrono::seconds(5);
 while(std::chrono::steady_clock::now()<until)rclcpp::spin_some(node);
 dd::PublicationMatchedStatus match;const_cast<dd::DataWriter*>(status_writer)->get_publication_matched_status(match);
 dd::OfferedIncompatibleQosStatus offered;
 const bool offered_supported=const_cast<dd::DataWriter*>(status_writer)->get_offered_incompatible_qos_status(offered)==eprosima::fastrtps::types::ReturnCode_t::RETCODE_OK;
 auto out=std::string("{\"offline_only\":true,\"status_samples_published\":0,\"motion_authorized\":false,\"domain\":87,\"native_status_matched_readers\":")+std::to_string(match.current_count)+
   ",\"rmw_status_matched_publishers\":"+std::to_string(status->get_publisher_count())+
   ",\"rmw_odometry_matched_publishers\":"+std::to_string(odom->get_publisher_count())+
   ",\"native_loopback_profile_applied\":"+(native_loopback?"true":"false")+
   ",\"offered_incompatible_qos_api_supported\":"+(offered_supported?"true":"false")+
   ",\"offered_incompatible_qos_count\":"+std::to_string(offered.total_count)+"}";
 std::ofstream(profile?"/export/offline-loopback-association.json":"/export/offline-association.json")<<out<<"\n";std::cout<<out<<"\n";
 status.reset();odom.reset();odom_pub.reset();node.reset();rclcpp::shutdown();
 return profile&&!native_loopback?15:profile&&(match.current_count!=1)?14:0;
}
