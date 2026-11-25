FROM tfg-rover-failsafe-build-base:20261124-01826bb6390f AS build
SHELL ["/bin/bash","-o","pipefail","-c"]
COPY source /src
RUN --network=none source /opt/ros/humble/setup.bash && cmake -S /src -B /build -DCMAKE_BUILD_TYPE=Release -DUAGENT_SUPERBUILD=OFF -DUAGENT_USE_SYSTEM_FASTDDS=ON -DUAGENT_USE_SYSTEM_FASTCDR=ON -DUAGENT_USE_SYSTEM_LOGGER=ON -DUAGENT_CED_PROFILE=OFF -DUAGENT_P2P_PROFILE=OFF -DUAGENT_BUILD_EXECUTABLE=OFF -DUAGENT_TWEAK_XRCE_WRITE_LIMIT=ON && cmake --build /build --target microxrcedds_agent --parallel 2
RUN --network=none source /opt/ros/humble/setup.bash && mkdir /export && cp -L /build/libmicroxrcedds_agent.so.2.4.2 /export/library.elf && ldd -r /export/library.elf > /export/ldd.txt && ! grep -E 'not found|undefined symbol:' /export/ldd.txt && sha256sum /export/library.elf > /export/SHA256SUMS
COPY association_probe.cpp /probe/association_probe.cpp
COPY probe.CMakeLists.txt /probe/CMakeLists.txt
COPY fastdds-loopback.xml /probe/fastdds-loopback.xml
COPY baseline /baseline
COPY restricted-*.xml standard-*.xml pair-test.py /probe/
RUN --network=none --mount=type=bind,from=sdk,target=/root/ardu_ws,readonly source /opt/ros/humble/setup.bash && source /root/ardu_ws/install/setup.bash && cmake -S /probe -B /probe-build && cmake --build /probe-build --parallel 2 && timeout 20s /probe-build/association_probe && cp /export/offline-association.json /export/baseline-default-transport.json && LD_LIBRARY_PATH=/baseline:$LD_LIBRARY_PATH timeout 20s /probe-build/association_probe /probe/fastdds-loopback.xml && cp /export/offline-loopback-association.json /export/current-library-profile-applied.json && timeout 20s /probe-build/association_probe /probe/fastdds-loopback.xml && python3 /probe/pair-test.py
FROM scratch
COPY --from=build /export/ /
