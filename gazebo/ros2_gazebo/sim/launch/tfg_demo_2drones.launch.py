# Copyright 2025 ArduPilot.org.
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.

"""Launch N drones and M rovers in Gazebo (and optionally Rviz)."""
from enum import Enum
import json
import os
from pathlib import Path
import re
import tempfile

from ament_index_python.packages import get_package_share_directory

from launch import LaunchContext
from launch import LaunchDescription

from launch.actions import DeclareLaunchArgument
from launch.actions import IncludeLaunchDescription
from launch.actions import OpaqueFunction

from launch.conditions import IfCondition
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch.substitutions import PathJoinSubstitution
from launch_ros.actions import Node


class Vehicle(Enum):
    IRIS = "iris_with_gimbal"
    IRIS_LIDAR = "iris_lidar"
    WILD_THUMPER = "wildthumper"
    ALTI_TRANSITION = "alti_transition"


VEHICLE_PATHS = {
    Vehicle.IRIS: {
        "launch": "iris.launch.py",
        "rviz": "iris.rviz",
    },
    Vehicle.IRIS_LIDAR: {
        "launch": "iris_lidar.launch.py",
        "rviz": "iris_with_lidar.rviz",
    },
    Vehicle.WILD_THUMPER: {
        "launch": "wildthumper.launch.py",
        "rviz": "wildthumper.rviz",
    },
    Vehicle.ALTI_TRANSITION: {
        "launch": "alti_transition.launch.py",
        "rviz": "alti_transition.rviz",
    },
}


# Optional Iris variant. The default keeps the installed iris.launch.py path
# unchanged. "iris_no_camera" removes only the gimbal camera sensor and its
# video plugins (CameraZoomPlugin, GstCameraPlugin): airframe, rotors, IMU,
# gimbal joints and the ArduPilot plugin come from the same installed files.
# The installed models are read, never modified; variants go to temp files.
IRIS_VARIANT_ARGUMENT = "iris_variant"
DEFAULT_IRIS_VARIANT = "iris_with_gimbal"
IRIS_VARIANTS = (DEFAULT_IRIS_VARIANT, "iris_no_camera")
CAMERA_SENSOR = re.compile(
    r'\n[ \t]*<sensor name="camera" type="camera">.*?</sensor>[ \t]*(?=\n)', re.S
)
CAMERA_MARKERS = ('type="camera"', "GstCameraPlugin", "CameraZoomPlugin")
# Arguments iris.launch.py forwards from its own launch configuration.
IRIS_FORWARDED_ARGUMENTS = (
    "namespace", "use_gz_tf", "robot_name", "world_name", "model", "defaults",
    "synthetic_clock", "sim_address", "x", "y", "z", "R", "P", "Y",
    "instance", "sysid", "use_instance_dir", "use_dds_agent",
)


# Optional reduced ROS-Gazebo bridge, only for iris_no_camera. The default keeps
# the installed iris_bridge.yaml. "reduced" drops the GZ_TO_ROS entries that are
# republished every physics step or have no publisher without the camera: the
# Gazebo sensors and ArduPilotPlugin (which reads the IMU inside Gazebo) are
# unchanged. Every other entry, including clock and odometry, is kept verbatim.
BRIDGE_VARIANT_ARGUMENT = "bridge_variant"
DEFAULT_BRIDGE_VARIANT = "full"
BRIDGE_VARIANTS = (DEFAULT_BRIDGE_VARIANT, "reduced")
REDUCED_BRIDGE_DROPS = ("joint_states", "imu", "camera/image", "camera/camera_info", "gpsfix")
REDUCED_BRIDGE_KEEPS = ("clock", "odometry", "gz/tf", "gz/tf_static", "air_pressure",
                        "magnetometer", "navsat", "battery")
BRIDGE_ENTRY_KEYS = ("ros_topic_name", "gz_topic_name", "ros_type_name", "gz_type_name", "direction")


# Fleet size. Same identity rule as the native SITL fleet: drones first, then
# rovers; instance i has sysid i + 1 (/ap/v<i+1>) and SITL port 5760 + 10 i.
# Defaults keep the original two drones and no rover. Drone 0 starts the single
# DDS agent (UDP 2019); every other vehicle sends DDS to it.
MAX_FLEET = 63  # SITL ports 5760..6380
DRONE_COUNT_ARGUMENT = "drone_count"
DEFAULT_DRONE_COUNT = "2"
DRONE_COUNTS = tuple(str(n) for n in range(1, MAX_FLEET + 1))
ROVER_COUNT_ARGUMENT = "rover_count"
DEFAULT_ROVER_COUNT = "0"
ROVER_COUNTS = tuple(str(n) for n in range(0, MAX_FLEET))
DRONE_SPACING_M = 4.0  # drones on y=0 from x=-2: drone1 -2, drone2 2, drone3 6, ...
ROVER_ROW_Y = "-3.0"   # rovers on y=-3 from x=0: rover1 at (0, -3) as before
DDS_AGENT_PORT = "2019"  # must equal DDS_UDP_PORT in the dds_udp.parm loaded by every vehicle
ROVER_DDS_PARAMS = ("rover.parm", "rover-skid.parm", "dds_udp.parm", "dds_use_ns.parm")


def select_drone_count(launch_configurations):
    """Return how many drones to launch (1..MAX_FLEET)."""
    count = launch_configurations.get(DRONE_COUNT_ARGUMENT, DEFAULT_DRONE_COUNT)
    if count not in DRONE_COUNTS:
        raise ValueError(f"Unknown {DRONE_COUNT_ARGUMENT} {count!r}; expected 1..{MAX_FLEET}")
    return int(count)


def select_rover_count(launch_configurations, drone_count):
    """Return how many rovers to launch; drones + rovers never exceed MAX_FLEET."""
    count = launch_configurations.get(ROVER_COUNT_ARGUMENT, DEFAULT_ROVER_COUNT)
    if count not in ROVER_COUNTS or drone_count + int(count) > MAX_FLEET:
        raise ValueError(f"Unknown {ROVER_COUNT_ARGUMENT} {count!r} for {drone_count} drones; "
                         f"drones + rovers must be at most {MAX_FLEET}")
    return int(count)


def fleet(drone_count, rover_count):
    """Robots in launch order with their instance, sysid and spawn pose."""
    robots = []
    for k in range(drone_count):
        x = f"{-2.0 + DRONE_SPACING_M * k:.1f}"
        robots.append({"name": f"drone{k + 1}", "model": Vehicle.IRIS,
                       "position": [x, "0.0", "0.195", "0", "0", "1.5708"]})
    for k in range(rover_count):
        x = f"{DRONE_SPACING_M * k:.1f}"
        robots.append({"name": f"rover{k + 1}", "model": Vehicle.WILD_THUMPER,
                       "position": [x, ROVER_ROW_Y, "0.195", "0", "0", "1.5708"]})
    for instance, robot in enumerate(robots):
        robot["instance"], robot["sysid"] = instance, instance + 1
    return robots


def dds_udp_port(parm_text):
    """DDS_UDP_PORT declared in an ArduPilot .parm text; None when absent or ambiguous."""
    values = [line.split()[1] for line in parm_text.splitlines()
              if len(line.split()) >= 2 and line.split()[0] == "DDS_UDP_PORT"]
    return values[0] if len(values) == 1 else None


def require_matching_dds_port(parm_texts):
    """Fail the launch at once instead of waiting for a rover interface that never appears."""
    declared = [port for port in (dds_udp_port(text) for text in parm_texts) if port is not None]
    if declared != [DDS_AGENT_PORT]:
        raise RuntimeError(f"Rover DDS mismatch: agent UDP {DDS_AGENT_PORT}, "
                           f"rover DDS_UDP_PORT {declared or 'absent'}")


def rover_launch(robot, pkg_project_bringup):
    """Lidar-free wild thumper through robot.launch.py, as in tfg_rover_only.launch.py."""
    pkg_models = get_package_share_directory("ardupilot_sitl_models")
    pkg_ardupilot_sitl = get_package_share_directory("ardupilot_sitl")
    sdf = Path(os.path.join(pkg_models, "models", "wildthumper", "model.sdf")).read_text()
    sdf = sdf.replace("model://wildthumper", "package://ardupilot_sitl_models/models/wildthumper")
    with tempfile.NamedTemporaryFile("w", delete=False, prefix="tfg_rover_", suffix=".sdf") as handle:
        handle.write(sdf)
    params = Path(pkg_ardupilot_sitl) / "config" / "default_params"
    require_matching_dds_port([(params / name).read_text() for name in ROVER_DDS_PARAMS])
    x, y, z, roll, pitch, yaw = robot["position"]
    return IncludeLaunchDescription(
        PythonLaunchDescriptionSource(
            str(Path(pkg_project_bringup) / "launch" / "robots" / "robot.launch.py")
        ),
        launch_arguments={
            "namespace": robot["name"],
            "use_gz_tf": "true",
            "sdf_file": handle.name,
            "bridge_config_file": str(Path(pkg_project_bringup) / "config" / "wildthumper_bridge.yaml"),
            "command": "ardurover",
            "robot_name": robot["name"],
            "world_name": "runway",
            "model": "json",
            "defaults": ",".join(str(params / name) for name in ROVER_DDS_PARAMS),
            "synthetic_clock": "True",
            "sim_address": "127.0.0.1",
            "x": x, "y": y, "z": z, "R": roll, "P": pitch, "Y": yaw,
            "instance": str(robot["instance"]),
            "sysid": str(robot["sysid"]),
            "use_instance_dir": "True",
            "use_dds_agent": "False",
        }.items(),
    )


def select_bridge_variant(launch_configurations, iris_variant):
    """Return the requested bridge; reduced is only valid with iris_no_camera."""
    variant = launch_configurations.get(BRIDGE_VARIANT_ARGUMENT, DEFAULT_BRIDGE_VARIANT)
    if variant not in BRIDGE_VARIANTS:
        raise ValueError(
            f"Unknown {BRIDGE_VARIANT_ARGUMENT} {variant!r}; expected one of {BRIDGE_VARIANTS}"
        )
    if variant != DEFAULT_BRIDGE_VARIANT and iris_variant != "iris_no_camera":
        raise ValueError(f"{BRIDGE_VARIANT_ARGUMENT}:={variant} requires iris_variant:=iris_no_camera")
    return variant


def reduce_bridge_entries(entries):
    """Drop exactly REDUCED_BRIDGE_DROPS from the parsed installed bridge list.

    The structure must be the expected one (unique GZ_TO_ROS entries with the
    five keys, every dropped and kept topic present); otherwise this fails.
    """
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        raise ValueError("Bridge configuration is not a list of entries")
    names = [e.get("ros_topic_name") for e in entries]
    if len(set(names)) != len(names):
        raise ValueError("Duplicate ros_topic_name in bridge configuration")
    for entry in entries:
        if tuple(sorted(entry)) != tuple(sorted(BRIDGE_ENTRY_KEYS)) or entry["direction"] != "GZ_TO_ROS" \
                or not all(isinstance(entry[k], str) for k in BRIDGE_ENTRY_KEYS):
            raise ValueError(f"Unexpected bridge entry {entry.get('ros_topic_name')!r}")
    missing = [n for n in REDUCED_BRIDGE_DROPS + REDUCED_BRIDGE_KEEPS if n not in names]
    if missing or set(names) != set(REDUCED_BRIDGE_DROPS + REDUCED_BRIDGE_KEEPS):
        raise ValueError(f"Bridge topics differ from the reviewed set (missing {missing})")
    return [dict(e) for e in entries if e["ros_topic_name"] not in REDUCED_BRIDGE_DROPS]


def bridge_yaml(entries):
    """One key per line, JSON-quoted values: no folding of '{{ robot_name }}'."""
    lines = ["---"]
    for entry in entries:
        for index, key in enumerate(BRIDGE_ENTRY_KEYS):
            value = entry[key] if key == "direction" else json.dumps(entry[key])
            lines.append(("- " if index == 0 else "  ") + f"{key}: {value}")
    return "\n".join(lines) + "\n"


def write_reduced_bridge(pkg_project_bringup):
    """Write the reduced copy of the installed iris_bridge.yaml to a temp file."""
    import yaml  # available with ROS; imported lazily so offline tests need no ROS

    source = Path(pkg_project_bringup) / "config" / "iris_bridge.yaml"
    kept = reduce_bridge_entries(yaml.safe_load(source.read_text()))
    text = bridge_yaml(kept)
    if yaml.safe_load(text) != kept:
        raise ValueError("Reduced bridge configuration does not round-trip")
    with tempfile.NamedTemporaryFile(
        "w", delete=False, prefix="tfg_bridge_reduced_", suffix=".yaml"
    ) as handle:
        handle.write(text)
    return handle.name


def select_iris_variant(launch_configurations):
    """Return the requested variant; anything else is an error, not a fallback."""
    variant = launch_configurations.get(IRIS_VARIANT_ARGUMENT, DEFAULT_IRIS_VARIANT)
    if variant not in IRIS_VARIANTS:
        raise ValueError(
            f"Unknown {IRIS_VARIANT_ARGUMENT} {variant!r}; expected one of {IRIS_VARIANTS}"
        )
    return variant


def strip_camera_sensor(gimbal_sdf):
    """Remove the single gimbal camera sensor, including the plugins nested in it."""
    found = CAMERA_SENSOR.findall(gimbal_sdf)
    if len(found) != 1:
        raise ValueError(f"Expected exactly one gimbal camera sensor, found {len(found)}")
    stripped = CAMERA_SENSOR.sub("", gimbal_sdf, count=1)
    if any(marker in stripped for marker in CAMERA_MARKERS):
        raise ValueError("Camera or video plugin still present after removal")
    return stripped


def no_camera_iris_sdf(iris_sdf, gimbal_uri, variant_gimbal_uri, robot_name, sim_address):
    """Iris SDF pointing at the camera-less gimbal, with iris.launch.py's own edits."""
    original = f"<uri>{gimbal_uri}</uri>"
    if iris_sdf.count(original) != 1:
        raise ValueError(f"Expected exactly one gimbal include {original}")
    sdf = iris_sdf.replace(original, f"<uri>{variant_gimbal_uri}</uri>")
    # Same substitutions as iris.launch.py: model name and FDM address.
    sdf = sdf.replace("<name>iris</name>", f"<name>{robot_name}</name>")
    return sdf.replace(
        "<fdm_addr>127.0.0.1</fdm_addr>", f"<fdm_addr>{sim_address}</fdm_addr>"
    )


def write_no_camera_gimbal(pkg_ardupilot_gazebo):
    """Copy model.config and a camera-less model.sdf of gimbal_small_3d to a temp dir."""
    source = Path(pkg_ardupilot_gazebo) / "models" / "gimbal_small_3d"
    target = Path(tempfile.mkdtemp(prefix="tfg_iris_no_camera_")) / "gimbal_small_3d"
    target.mkdir()
    (target / "model.config").write_text((source / "model.config").read_text())
    (target / "model.sdf").write_text(strip_camera_sensor((source / "model.sdf").read_text()))
    return f"file://{source}", f"file://{target}"


def no_camera_robot_launch(arguments, pkg_ardupilot_gazebo, pkg_project_bringup, gimbal,
                           bridge_config_file=None):
    """Include robot.launch.py exactly as iris.launch.py does, with the variant SDF."""
    gimbal_uri, variant_gimbal_uri = gimbal
    iris_sdf = (
        Path(pkg_ardupilot_gazebo) / "models" / "iris_with_gimbal" / "model.sdf"
    ).read_text()
    sdf = no_camera_iris_sdf(
        iris_sdf, gimbal_uri, variant_gimbal_uri,
        arguments["robot_name"], arguments["sim_address"],
    )
    with tempfile.NamedTemporaryFile(
        "w", delete=False, prefix="tfg_iris_no_camera_", suffix=".sdf"
    ) as handle:
        handle.write(sdf)
    forwarded = {name: arguments[name] for name in IRIS_FORWARDED_ARGUMENTS}
    forwarded.update(
        {
            "sdf_file": handle.name,
            "bridge_config_file": bridge_config_file or str(
                Path(pkg_project_bringup) / "config" / "iris_bridge.yaml"
            ),
            "command": "arducopter",
        }
    )
    return IncludeLaunchDescription(
        PythonLaunchDescriptionSource(
            str(Path(pkg_project_bringup) / "launch" / "robots" / "robot.launch.py")
        ),
        launch_arguments=forwarded.items(),
    )


def get_default_launch_arguments(launch_description_source, context):
    """Retrieve default launch arguments from a LaunchDescriptionSource."""
    ild = IncludeLaunchDescription(
        launch_description_source,
    )
    ld = LaunchDescription([ild])
    default_args = {}
    for arg in ld.get_launch_arguments():
        name = arg.name
        default_value = arg.default_value[0].perform(context)
        default_args[name] = default_value
    return default_args


def generate_launch_description():
    """Generate a launch description for a iris quadcopter."""
    pkg_project_bringup = get_package_share_directory("ardupilot_gz_bringup")
    pkg_project_gazebo = get_package_share_directory("ardupilot_gz_gazebo")
    pkg_ros_gz_sim = get_package_share_directory("ros_gz_sim")

    def generate_launch_actions(context: LaunchContext, *args, **kwargs):
        variant = select_iris_variant(context.launch_configurations)
        bridge_variant = select_bridge_variant(context.launch_configurations, variant)
        drone_count = select_drone_count(context.launch_configurations)
        rover_count = select_rover_count(context.launch_configurations, drone_count)
        gimbal = None
        reduced_bridge = None
        if variant == "iris_no_camera":
            pkg_ardupilot_gazebo = get_package_share_directory("ardupilot_gazebo")
            gimbal = write_no_camera_gimbal(pkg_ardupilot_gazebo)
        if bridge_variant == "reduced":
            reduced_bridge = write_reduced_bridge(pkg_project_bringup)
        launch_actions = [
            DeclareLaunchArgument(
                IRIS_VARIANT_ARGUMENT,
                default_value=DEFAULT_IRIS_VARIANT,
                choices=list(IRIS_VARIANTS),
                description="Iris model variant (iris_no_camera drops the gimbal camera).",
            ),
            DeclareLaunchArgument(
                BRIDGE_VARIANT_ARGUMENT,
                default_value=DEFAULT_BRIDGE_VARIANT,
                choices=list(BRIDGE_VARIANTS),
                description="ROS-Gazebo bridge (reduced: no per-step joint_states/imu, "
                            "camera or gpsfix; iris_no_camera only).",
            ),
            DeclareLaunchArgument(
                DRONE_COUNT_ARGUMENT,
                default_value=DEFAULT_DRONE_COUNT,
                choices=list(DRONE_COUNTS),
                description="Number of drones (drone1..droneN, /ap/v1..vN).",
            ),
            DeclareLaunchArgument(
                ROVER_COUNT_ARGUMENT,
                default_value=DEFAULT_ROVER_COUNT,
                choices=list(ROVER_COUNTS),
                description="Number of lidar-free rovers after the drones (rover1..roverM).",
            ),
            DeclareLaunchArgument(
                "namespace",
                default_value="",
                description="Robot namespace.",
            ),
            DeclareLaunchArgument(
                "rviz", default_value="true", description="Open RViz."
            ),
            DeclareLaunchArgument(
                "gui",
                default_value="true",
                description="Open Gazebo GUI (false runs the backend headless).",
            ),
            IncludeLaunchDescription(
                PythonLaunchDescriptionSource(
                    f'{Path(pkg_ros_gz_sim) / "launch" / "gz_sim.launch.py"}'
                ),
                launch_arguments={
                    "gz_args": "-v4 -s -r "
                    f'{Path(pkg_project_gazebo) / "worlds" / "runway.sdf"}'
                }.items(),
            ),
            IncludeLaunchDescription(
                PythonLaunchDescriptionSource(
                    f'{Path(pkg_ros_gz_sim) / "launch" / "gz_sim.launch.py"}'
                ),
                launch_arguments={"gz_args": "-v1 -g"}.items(),
                condition=IfCondition(LaunchConfiguration("gui")),
            ),
        ]

        for robot in fleet(drone_count, rover_count):
            instance = robot["instance"]
            sysid = robot["sysid"]

            namespace = robot["name"]
            name = robot["name"]
            model = robot["model"]
            position = robot["position"]

            if model is Vehicle.WILD_THUMPER:
                launch_actions.append(rover_launch(robot, pkg_project_bringup))
                continue

            drone_lds = PythonLaunchDescriptionSource(
                [
                    PathJoinSubstitution(
                        [
                            pkg_project_bringup,
                            "launch",
                            "robots",
                            VEHICLE_PATHS[model]["launch"],
                        ]
                    ),
                ]
            )

            # Create launch arguments, overriding defaults
            drone_launch_arguments = get_default_launch_arguments(drone_lds, context)
            drone_launch_arguments.update(
                {
                    "namespace": namespace,
                    "robot_name": name,
                    "world_name": "runway",
                    "x": position[0],
                    "y": position[1],
                    "z": position[2],
                    "R": position[3],
                    "P": position[4],
                    "Y": position[5],
                    "instance": str(instance),
                    "sysid": str(sysid),
                    "use_instance_dir": "True",
                }
            )

            # Only launch a single instance of the micro_ros_agent
            if instance > 0:
                drone_launch_arguments.update({"use_dds_agent": "False"})

            if gimbal is None:
                drone = IncludeLaunchDescription(
                    drone_lds,
                    launch_arguments=drone_launch_arguments.items(),
                )
            else:
                drone = no_camera_robot_launch(
                    drone_launch_arguments, pkg_ardupilot_gazebo,
                    pkg_project_bringup, gimbal, reduced_bridge,
                )
            launch_actions.append(drone)

            rviz = Node(
                package="rviz2",
                executable="rviz2",
                namespace=namespace,
                arguments=[
                    "-d",
                    f'{Path(pkg_project_bringup) / "rviz" / VEHICLE_PATHS[model]["rviz"]}',
                ],
                condition=IfCondition(LaunchConfiguration("rviz")),
                remappings=[
                    ("/tf", "tf"),
                    ("/tf_static", "tf_static"),
                ],
            )
            launch_actions.append(rviz)

        return launch_actions

    return LaunchDescription([OpaqueFunction(function=generate_launch_actions)])
