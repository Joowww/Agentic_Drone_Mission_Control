"""Pin keys recorded in sealed evidence use the historical repository paths.

The files now live under gazebo/ros2_gazebo/, but the keys stay as recorded
so old and new records compare key for key. Hashes are always taken from the
current file location.
"""
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
_PREFIXES = (('simulation/ros2_gazebo/', 'gazebo/ros2_gazebo/sim/'),
             ('tools/', 'gazebo/ros2_gazebo/'))


def pin_path(key):
    """Current repository path of a historical pin key."""
    for old, new in _PREFIXES:
        if key.startswith(old):
            return new + key[len(old):]
    return key


def pin_file(key):
    return PROJECT_ROOT / pin_path(key)
