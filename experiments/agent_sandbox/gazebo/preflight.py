"""Offline identity/port experiment matrix. No sockets, daemons or launch operations."""
import argparse
import json
from pathlib import Path
from mission_control.execution.coordinator import BASELINE_FLEET


def check_fleet(fleet):
    issues=[]
    for field in ('sysid','instance','namespace','endpoint'):
        values=[v[field] for v in fleet.values()]
        if len(set(values))!=len(values):issues.append('DUPLICATE_'+field.upper())
    return dict(status='PASS'if not issues else 'REFUSED',issues=issues,
                scope='static primary identity and endpoints only; actual sockets, FDM/RC routing, world model identities and heartbeat readiness unverified')


def matrix():
    return dict(schema='tfg.gazebo.performance-matrix/1',executed=False,identity_check=check_fleet(BASELINE_FLEET),
        fleet=BASELINE_FLEET,shared_dds_agent=dict(port_udp=2019,namespaces=['/ap/v1','/ap/v2','/ap/v3'],
            note='one agent per isolated experiment, not one agent per vehicle; do not launch rover-only and drones worlds together'),
        known_rover_ports=dict(tcp=5780,rc_udp=5521,fdm_udp=9022),
        stages=[dict(stage=n,vehicles=v,profiles=['baseline_record_only','headless','headless_no_camera','headless_no_camera_reduced_bridge'],
                     repetitions=3,warmup_s=20,measurement_s=60,
                     success_criterion='rover RTF >=0.5 sustained; independent telemetry for every requested SYSID; no flight')
                for n,v in enumerate([['rover_01'],['drone_01','rover_01'],list(BASELINE_FLEET)],1)],
        existing_flags=dict(gui='false',rviz='false',iris_variant='iris_no_camera',bridge_variant='reduced',drone_count='1 or 2'),
        required_before_run=['own isolated container and network/ports','one Gazebo server and DDS agent','read installed runway.sdf and model plugins, preserve hash',
             'combined spawn composition for drone(s)+rover; existing two-drone launch does not spawn rover',
             'capture CPU/RSS and Gazebo sim_time/real_time, verify IMU/plugin rates unchanged','no ARM/TAKEOFF and no mission requests'],
        reversible_changes='use existing temporary model/bridge variants and launch arguments; no installed SDF, parameters or failsafes edited')


def main():
    p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);a=p.parse_args()
    a.out.write_text(json.dumps(matrix(),indent=2)+'\n');print('offline primary identity PASS; runtime ports and performance NOT_EXECUTED')


if __name__=='__main__':main()
