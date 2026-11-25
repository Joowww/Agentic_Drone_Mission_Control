"""Read-only acquisition inside the demo container; never sends MAVLink or ROS commands."""
import json,math,time,os
from pathlib import Path

def status_endpoints(node):
    """Read-only graph metadata from the existing observer, never authority."""
    result={'kind':'status_endpoints','topic':'/ap/v3/status','eligible_for_motion_admission':False}
    for role,query in [('publishers',node.get_publishers_info_by_topic),('subscribers',node.get_subscriptions_info_by_topic)]:
        endpoints=query('/ap/v3/status');rows=[]
        for value in endpoints[:16]:
            qos=value.qos_profile
            rows.append({'node_name':value.node_name,'node_namespace':value.node_namespace,
                'type':value.topic_type,'gid':bytes(value.endpoint_gid).hex(),
                'qos':{'reliability':int(qos.reliability),'durability':int(qos.durability),
                       'history':int(qos.history),'depth':qos.depth}})
        result[role]=rows;result[role+'_total']=len(endpoints)
    return result


def main():
    import rclpy
    from nav_msgs.msg import Odometry
    from rclpy.qos import qos_profile_sensor_data
    from pymavlink import mavutil
    rclpy.init()
    node=rclpy.create_node('rover_demo_readonly')
    if node.context.get_domain_id()!=87:raise RuntimeError('Expected isolated DDS domain 87')
    runtime=Path(os.environ['TFG_DEMO_RUNTIME'])
    if not runtime.resolve().is_relative_to(Path('/evidence/runtime').resolve()):raise RuntimeError('Unsafe trace destination')
    output=runtime/'trace.jsonl'
    with output.open('x') as stream:
        def write(row):
            stream.write(json.dumps({'monotonic':time.monotonic(),**row})+'\n');stream.flush()
        def odom(msg):
            p=msg.pose.pose.position;q=msg.pose.pose.orientation;v=msg.twist.twist.linear
            write({'kind':'odometry','frame':msg.header.frame_id,'child_frame':msg.child_frame_id,
                   'stamp':{'sec':msg.header.stamp.sec,'nanosec':msg.header.stamp.nanosec},
                   'x':p.x,'y':p.y,'z':p.z,'yaw':math.atan2(2*(q.w*q.z+q.x*q.y),1-2*(q.y*q.y+q.z*q.z)),
                   'speed':math.sqrt(v.x*v.x+v.y*v.y+v.z*v.z)})
        node.create_subscription(Odometry,'/rover1/odometry',odom,qos_profile_sensor_data)
        link=mavutil.mavlink_connection('udpin:127.0.0.1:14570')
        deadline=time.monotonic()+300
        graph_due=time.monotonic();graph_count=0
        try:
            while time.monotonic()<deadline:
                rclpy.spin_once(node,timeout_sec=0.05)
                if graph_count<10 and time.monotonic()>=graph_due:
                    try:write(status_endpoints(node))
                    except Exception as error:write({'kind':'status_endpoints_error','reason':type(error).__name__})
                    graph_count+=1;graph_due=time.monotonic()+2
                for _ in range(20):
                    message=link.recv_match(blocking=False)
                    if message is None:break
                    if message.get_type() in ('HEARTBEAT','GLOBAL_POSITION_INT','LOCAL_POSITION_NED','STATUSTEXT'):
                        write({'kind':'mavlink','message':message.to_dict()})
        finally:
            link.close();node.destroy_node();rclpy.shutdown()
if __name__=='__main__':main()
