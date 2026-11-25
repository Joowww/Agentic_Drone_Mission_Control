# build.py verifies this alias against the existing immutable Harmonic image.
FROM tfg-rover-demo-harmonic-base:20261124
USER root
SHELL ["/bin/bash", "-o", "pipefail", "-c"]
COPY packages.lock /tmp/demo-packages.lock
COPY python.lock /tmp/demo-python.lock
COPY verify_runtime.py /usr/local/share/verify-demo-runtime.py
RUN apt-get -o Acquire::https::No-Cache=true -o Acquire::http::No-Cache=true update \
 && DEBIAN_FRONTEND=noninteractive xargs -r -a /tmp/demo-packages.lock apt-get install -y --no-install-recommends \
 && /usr/bin/python3 -m pip install --no-cache-dir -r /tmp/demo-python.lock \
 && rm -rf /var/lib/apt/lists/*
ENV MAVPROXY_CMD="/usr/bin/python3 /usr/local/bin/mavproxy.py"
RUN --mount=type=bind,from=sdk,target=/root/ardu_ws,readonly \
    source /opt/ros/humble/setup.bash \
 && source /root/ardu_ws/install/setup.bash \
 && /usr/bin/python3 /usr/local/share/verify-demo-runtime.py
LABEL org.safeflight.demo="tfg-rover-demo-20261124" org.safeflight.runtime-deps="verified"
