"""Offline reproduction of the installed ROS launch failure; never starts ROS/Gazebo."""
import ast
from pathlib import Path
from types import SimpleNamespace

import pytest
from ros2_gazebo import rover_demo_target as demo


def test_missing_gz_is_diagnosed_before_upstream_none_lower():
    source=Path('/home/joelm/TFG/ardupilot_ros2_ws/install/ros_gz_sim/share/ros_gz_sim/launch/gz_sim.launch.py').read_text()
    tree=ast.parse(source)
    original=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='get_executable_path')
    namespace={'shutil':SimpleNamespace(which=lambda name:None)}
    exec(compile(ast.Module(body=[original],type_ignores=[]),'upstream_gz_sim.launch.py','exec'),namespace)
    with pytest.raises(AttributeError,match='lower'):namespace['get_executable_path']('gz')
    code=(demo.FOLDER/'rover_demo.launch.py').read_text();tree=ast.parse(code)
    guard=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='require_gazebo_executable')
    exec(compile(ast.Module(body=[guard],type_ignores=[]),'demo_launch','exec'),namespace)
    with pytest.raises(RuntimeError,match='Gazebo Harmonic executable gz is absent'):
        namespace['require_gazebo_executable']()
    namespace['shutil']=SimpleNamespace(which=lambda name:'/usr/bin/gz')
    assert namespace['require_gazebo_executable']()=='/usr/bin/gz'
    assert code.index('    require_gazebo_executable()')<code.index('    pkg_project_bringup =')
    payload=demo.passive_payload('11111111-1111-4111-8111-111111111111')
    assert 'ros2 launch --debug ' in payload
