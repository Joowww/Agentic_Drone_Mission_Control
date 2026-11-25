# Local base alias is checked against the immutable image ID by build.py.
FROM tfg-rover-demo-base:20261124
USER root
SHELL ["/bin/bash", "-o", "pipefail", "-c"]
COPY osrf-keyring.gpg /usr/share/keyrings/pkgs-osrf-archive-keyring.gpg
COPY gazebo-stable.list /etc/apt/sources.list.d/gazebo-stable.list
COPY packages.lock /tmp/gazebo-packages.lock
RUN apt-get -o Acquire::https::No-Cache=true -o Acquire::http::No-Cache=true update \
 && apt-cache policy libgz-cmake3-dev libgz-transport13 libgz-sim8 \
 && DEBIAN_FRONTEND=noninteractive xargs -r -a /tmp/gazebo-packages.lock apt-get install -y --no-install-recommends \
 && rm -rf /var/lib/apt/lists/*
RUN command -v gz \
 && gz sim --versions | tee /usr/local/share/tfg-gazebo-versions.txt \
 && grep -Eq '(^|[^0-9])8[.]' /usr/local/share/tfg-gazebo-versions.txt \
 && dpkg-query -W gz-harmonic gz-tools2 libgz-sim8 gz-sim8-cli libgz-sim8-plugins \
 && source /opt/ros/humble/setup.bash \
 && python3 -c 'import rclpy, launch, launch_ros, nav_msgs.msg'
# Read existing compiled SDK only during verification. No rebuild or simulation.
RUN --mount=type=bind,from=sdk,target=/root/ardu_ws,readonly \
    source /opt/ros/humble/setup.bash \
 && source /root/ardu_ws/install/setup.bash \
 && test -x /root/ardu_ws/src/ardupilot/build/sitl/bin/ardurover \
 && python3 -c 'from ament_index_python.packages import get_package_share_directory as p; from pathlib import Path; assert (Path(p("ardupilot_gz_gazebo"))/"worlds/runway.sdf").is_file(); assert (Path(p("ardupilot_sitl_models"))/"models/wildthumper/model.sdf").is_file(); import ardupilot_msgs.msg'
LABEL org.safeflight.demo="tfg-rover-demo-20261124" org.safeflight.gazebo="harmonic-8"
