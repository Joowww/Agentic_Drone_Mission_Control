FROM tfg-rover-failsafe-build-base:20261124-01826bb6390f AS verify
SHELL ["/bin/bash","-o","pipefail","-c"]
COPY --from=demo / /demo/config/
COPY sdk_lib /sdk_lib/
COPY verify.py /verify.py
RUN --network=none source /opt/ros/humble/setup.bash && python3 -B /verify.py
FROM scratch
COPY --from=verify /export/ /
