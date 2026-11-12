"""Trusted infrastructure settings consumed by lifecycle, backend and readiness.

No operations on import. Only built-in profiles are selectable; this module
never accepts launch paths, commands or vehicle definitions from the caller.
Robot topology/world construction still lives in the ROS launch and is checked
for drift offline. Infrastructure selection never grants movement authority.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class ProfileVehicle:
    vehicle_id: str  # logical id, as in tools.simulated_vehicle
    interface: str  # AP_DDS interface name under /ap/
    robot_name: str  # Gazebo model/ROS namespace in the launch file
    launch_model: str  # Vehicle enum member in the launch file
    sitl_executable: str
    mission_executor_supported: bool = True


@dataclass(frozen=True)
class SimulationProfile:
    name: str
    launch_package: str
    launch_file: str
    fixed_launch_arguments: tuple[str, ...]
    world: str
    vehicles: tuple[ProfileVehicle, ...]
    sitl_ports_awaited_before_start: tuple[int, ...]
    expected_process_counts: tuple[tuple[str, int], ...]
    # Facts that only a running simulation can confirm; never asserted offline.
    unverified_offline: tuple[str, ...]

    @property
    def status_topics(self) -> tuple[str, ...]:
        return tuple(f"/ap/{v.interface}/status" for v in self.vehicles)

    @property
    def prearm_services(self) -> tuple[str, ...]:
        return tuple(f"/ap/{v.interface}/prearm_check" for v in self.vehicles)

    @property
    def bindings(self) -> tuple[tuple[str, str], ...]:
        return tuple((v.vehicle_id, v.interface) for v in self.vehicles)


TWO_DRONES = SimulationProfile(
    name="two_drones",
    launch_package="ardupilot_gz_bringup",
    launch_file="tfg_demo_2drones.launch.py",
    fixed_launch_arguments=("rviz:=false",),  # gui:= is chosen per start request
    world="runway",
    vehicles=(
        ProfileVehicle("drone_01", "v1", "drone1", "IRIS", "arducopter"),
        ProfileVehicle("drone_02", "v2", "drone2", "IRIS", "arducopter"),
    ),
    sitl_ports_awaited_before_start=(5760, 5770),
    expected_process_counts=(("arducopter", 2),),
    unverified_offline=(
        "robot_to_interface: drone1->v1 and drone2->v2 follow launch order "
        "(sysid = index + 1) and upstream dds_use_ns.parm inside the container",
        "sitl_ports: that instances 0/1 bind 5760/5770 depends on the installed "
        "ArduPilot SITL; the repository only records which ports it awaits",
        "installed_launch: the container copy is overwritten from the host file "
        "at start; its content is not inspected offline",
        "process_counts: readiness counts arducopter processes at runtime only",
    ),
)

TWO_DRONES_ROVER = SimulationProfile(
    name="two_drones_rover",
    launch_package=TWO_DRONES.launch_package,
    launch_file="tfg_demo.launch.py",
    fixed_launch_arguments=TWO_DRONES.fixed_launch_arguments,
    world="runway",
    vehicles=(*TWO_DRONES.vehicles,
              ProfileVehicle("rover_01", "v3", "rover1", "WILD_THUMPER", "ardurover", False)),
    # Expected base 5760 + 10*instance; not observed sockets or an executor binding.
    sitl_ports_awaited_before_start=(5760, 5770, 5780),
    expected_process_counts=(("arducopter", 2), ("ardurover", 1)),
    unverified_offline=(*TWO_DRONES.unverified_offline,
        "rover: v3/defaults and port 5780 depend on installed child launch, "
        "DDS_USE_NS and SITL instance handling; no rover motion executor exists"),
)

ROVER_ONLY = SimulationProfile(
    name="rover_only",
    launch_package=TWO_DRONES.launch_package,
    launch_file="tfg_rover_only.launch.py",
    fixed_launch_arguments=TWO_DRONES.fixed_launch_arguments,
    world="runway",
    # Same identity as in two_drones_rover: instance 2 / sysid 3 -> /ap/v3, /rover1.
    vehicles=(TWO_DRONES_ROVER.vehicles[2],),
    sitl_ports_awaited_before_start=(5780,),
    expected_process_counts=(("ardurover", 1),),
    unverified_offline=(
        "robot_to_interface: rover1->v3 relies on the explicit instance=2/sysid=3 in "
        "the launch file and upstream dds_use_ns.parm inside the container",
        "model: plain wildthumper SDF without the gpu_lidar; no other sensor differs",
        "sitl_ports: that instance 2 binds 5780 depends on the installed ArduPilot SITL",
        "installed_launch: the container copy is overwritten from the host file at start",
        "process_counts: readiness counts ardurover processes at runtime only",
        "rover: no rover motion executor exists"),
)

TWO_DRONES_NO_CAMERA = SimulationProfile(
    name="two_drones_no_camera",
    launch_package=TWO_DRONES.launch_package,
    launch_file=TWO_DRONES.launch_file,
    # Same launch, world, robots and SITL; only the gimbal camera is left out.
    fixed_launch_arguments=(*TWO_DRONES.fixed_launch_arguments, "iris_variant:=iris_no_camera"),
    world=TWO_DRONES.world,
    vehicles=TWO_DRONES.vehicles,
    sitl_ports_awaited_before_start=TWO_DRONES.sitl_ports_awaited_before_start,
    expected_process_counts=TWO_DRONES.expected_process_counts,
    unverified_offline=(*TWO_DRONES.unverified_offline,
        "model: the launch removes the gimbal camera sensor and its video plugins "
        "from a temporary copy; installed models are not inspected at runtime"),
)

TWO_DRONES_NOCAM_LEAN_BRIDGE = SimulationProfile(
    name="two_drones_nocam_lean_bridge",
    launch_package=TWO_DRONES_NO_CAMERA.launch_package,
    launch_file=TWO_DRONES_NO_CAMERA.launch_file,
    # Same as two_drones_no_camera; only the ROS-Gazebo bridge drops the per-step
    # joint_states/imu and the camera/gpsfix entries. Physics and sensors unchanged.
    fixed_launch_arguments=(*TWO_DRONES_NO_CAMERA.fixed_launch_arguments, "bridge_variant:=reduced"),
    world=TWO_DRONES_NO_CAMERA.world,
    vehicles=TWO_DRONES_NO_CAMERA.vehicles,
    sitl_ports_awaited_before_start=TWO_DRONES_NO_CAMERA.sitl_ports_awaited_before_start,
    expected_process_counts=TWO_DRONES_NO_CAMERA.expected_process_counts,
    unverified_offline=(*TWO_DRONES_NO_CAMERA.unverified_offline,
        "bridge: the launch writes a reduced copy of the installed iris_bridge.yaml; "
        "the bridged topic set is only observable at runtime"),
)

ONE_DRONE_NO_CAMERA = SimulationProfile(
    name="one_drone_no_camera",
    launch_package=TWO_DRONES_NO_CAMERA.launch_package,
    launch_file=TWO_DRONES_NO_CAMERA.launch_file,
    # two_drones_no_camera (full bridge) with drone2 left out: drone1/v1 only,
    # same world, physics, model, SITL parameters and single DDS agent.
    fixed_launch_arguments=(*TWO_DRONES_NO_CAMERA.fixed_launch_arguments, "drone_count:=1"),
    world=TWO_DRONES_NO_CAMERA.world,
    vehicles=TWO_DRONES_NO_CAMERA.vehicles[:1],
    sitl_ports_awaited_before_start=TWO_DRONES_NO_CAMERA.sitl_ports_awaited_before_start[:1],
    expected_process_counts=(("arducopter", 1),),
    unverified_offline=(*TWO_DRONES_NO_CAMERA.unverified_offline,
        "drone_count: that only drone1 is spawned is only observable at runtime"),
)

PROFILES = {p.name: p for p in (TWO_DRONES, TWO_DRONES_ROVER, ROVER_ONLY, TWO_DRONES_NO_CAMERA,
                                TWO_DRONES_NOCAM_LEAN_BRIDGE, ONE_DRONE_NO_CAMERA)}
ACTIVE_PROFILE = TWO_DRONES


class UnknownSimulationProfile(ValueError):
    pass


def get_profile(name: str = "two_drones") -> SimulationProfile:
    if not isinstance(name, str) or name not in PROFILES:
        raise UnknownSimulationProfile(f"Unknown simulation profile: {name!r}; expected {', '.join(PROFILES)}")
    return PROFILES[name]


def main():
    """Emit data fields, never shell source or commands."""
    import argparse
    import json
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', default='two_drones')
    parser.add_argument('field', choices=('launch-package', 'launch-file', 'ports-json',
                                        'status-topics', 'prearm-services', 'process-check', 'world'))
    args = parser.parse_args()
    try:
        profile = get_profile(args.profile)
    except UnknownSimulationProfile as exc:
        parser.error(str(exc))
    values = {
        'launch-package': profile.launch_package,
        'launch-file': profile.launch_file,
        'ports-json': json.dumps(profile.sitl_ports_awaited_before_start),
        'status-topics': '\n'.join(profile.status_topics),
        'prearm-services': '\n'.join(profile.prearm_services),
        'process-check': '\n'.join(f'{name} {count}' for name, count in profile.expected_process_counts),
        'world': profile.world,
    }
    print(values[args.field])


if __name__ == '__main__':
    main()
