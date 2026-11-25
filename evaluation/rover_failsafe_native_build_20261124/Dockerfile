# Build/export only. Base alias is verified against the authorized immutable ID.
FROM tfg-rover-failsafe-build-base:20261124-01826bb6390f AS build
SHELL ["/bin/bash", "-o", "pipefail", "-c"]
COPY --from=source / /src/tools/
COPY focused.CMakeLists.txt /src/tools/rover_identity_probe/CMakeLists.txt
RUN --network=none --mount=type=bind,from=sdk,target=/root/ardu_ws,readonly \
    source /opt/ros/humble/setup.bash \
 && source /root/ardu_ws/install/setup.bash \
 && cmake -S /src/tools/rover_identity_probe -B /build -DCMAKE_BUILD_TYPE=Release \
 && cmake --build /build --target rover_observation_receiver rover_guid_timeout_worker --parallel 2
COPY extended_contract.cpp /src/tools/rover_identity_probe/contract_test.cpp
COPY verify.py /verify.py
RUN --network=none --mount=type=bind,from=sdk,target=/root/ardu_ws,readonly \
    source /opt/ros/humble/setup.bash \
 && source /root/ardu_ws/install/setup.bash \
 && cmake --build /build --target rover_observation_contract_test --parallel 2 \
 && /usr/bin/python3 /verify.py
FROM scratch AS artifacts
COPY --from=build /export/ /
