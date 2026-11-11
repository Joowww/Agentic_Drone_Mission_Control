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

"""Launch multiple vehicles in Gazebo and Rviz."""
from enum import Enum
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


def no_camera_robot_launch(arguments, pkg_ardupilot_gazebo, pkg_project_bringup, gimbal):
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
            "bridge_config_file": str(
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

    robots = [
        {
            "name": "drone1",
            "model": Vehicle.IRIS,
            "position": ["-2.0", "0.0", "0.195", "0", "0", "1.5708"],
        },
        {
            "name": "drone2",
            "model": Vehicle.IRIS,
            "position": ["2.0", "0.0", "0.195", "0", "0", "1.5708"],
        },
    ]

    def generate_launch_actions(context: LaunchContext, *args, **kwargs):
        variant = select_iris_variant(context.launch_configurations)
        gimbal = None
        if variant == "iris_no_camera":
            pkg_ardupilot_gazebo = get_package_share_directory("ardupilot_gazebo")
            gimbal = write_no_camera_gimbal(pkg_ardupilot_gazebo)
        launch_actions = [
            DeclareLaunchArgument(
                IRIS_VARIANT_ARGUMENT,
                default_value=DEFAULT_IRIS_VARIANT,
                choices=list(IRIS_VARIANTS),
                description="Iris model variant (iris_no_camera drops the gimbal camera).",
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

        for i, robot in enumerate(robots):
            instance = i
            sysid = i + 1

            namespace = robot["name"]
            name = robot["name"]
            model = robot["model"]
            position = robot["position"]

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
                    pkg_project_bringup, gimbal,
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
