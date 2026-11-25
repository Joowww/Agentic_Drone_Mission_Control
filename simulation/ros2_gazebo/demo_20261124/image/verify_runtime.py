"""One build-time load check; never starts ROS nodes, simulator or vehicle."""
import ctypes,importlib.metadata,json,os,subprocess,sys
from pathlib import Path
from ament_index_python.packages import get_package_prefix,get_package_share_directory

result={'python':sys.executable,'packages':{},'loaded_libraries':[],'dynamic_checks':{}}
for package in ('topic_tools','micro_ros_msgs','actuator_msgs'):
    result['packages'][package]=get_package_prefix(package)
for name in ('libmicro_ros_msgs__rosidl_typesupport_cpp.so','libactuator_msgs__rosidl_typesupport_cpp.so','libgflags.so.2.2'):
    ctypes.CDLL(name,mode=os.RTLD_NOW|os.RTLD_LOCAL)
    result['loaded_libraries'].append(name)
soname=subprocess.check_output(['readelf','-d','/usr/lib/x86_64-linux-gnu/libgflags.so.2.2'],text=True)
assert '(SONAME)' in soname and '[libgflags.so.2.2]' in soname
binaries=[Path('/root/ardu_ws/install/micro_ros_agent/lib/micro_ros_agent/micro_ros_agent'),
 Path('/root/ardu_ws/install/ros_gz_sim/lib/ros_gz_sim/create'),
 Path('/root/ardu_ws/install/ros_gz_bridge/lib/ros_gz_bridge/parameter_bridge'),
 Path('/root/ardu_ws/src/ardupilot/build/sitl/bin/ardurover')]
for path in binaries:
    check=subprocess.run(['ldd','-r',str(path)],capture_output=True,text=True,check=False)
    output=check.stdout+check.stderr
    assert check.returncode==0 and 'not found' not in output and 'undefined symbol:' not in output,(str(path),output)
    result['dynamic_checks'][str(path)]='resolved'
for package,filename in (('ardupilot_gz_gazebo','worlds/runway.sdf'),('ardupilot_sitl_models','models/wildthumper/model.sdf')):
    assert (Path(get_package_share_directory(package))/filename).is_file()
import rclpy,launch,launch_ros,nav_msgs.msg,ardupilot_msgs.msg
assert importlib.metadata.version('MAVProxy')=='1.8.75'
assert Path('/usr/local/bin/mavproxy.py').read_text().splitlines()[0]=='#!/usr/bin/python3'
subprocess.run(['/usr/bin/python3','/usr/local/bin/mavproxy.py','--help'],stdout=subprocess.DEVNULL,check=True,timeout=15)
result['mavproxy']={'version':importlib.metadata.version('MAVProxy'),'interpreter':'/usr/bin/python3','help':'passed'}
versions=subprocess.check_output(['gz','sim','--versions'],text=True).strip();assert '8.' in versions
result['gazebo_versions']=versions;result['simulation_started']=False
Path('/usr/local/share/tfg-demo-runtime-check.json').write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps(result,indent=2))
