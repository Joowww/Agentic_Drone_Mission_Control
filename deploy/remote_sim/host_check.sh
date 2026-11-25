#!/usr/bin/env bash
# Read-only capability check of a candidate simulation host. Changes nothing, installs nothing, sends nothing.
# Run it ON the host (after access is authorized) and bring back the JSON it prints.
set -u
j() { python3 -c 'import json,sys;print(json.dumps(sys.argv[1]))' "$1"; }
cpu_model=$(grep -m1 "model name" /proc/cpuinfo 2>/dev/null | cut -d: -f2- | sed 's/^ //')
threads=$(nproc 2>/dev/null || echo 0)
mem_gb=$(awk '/MemTotal/{printf "%.1f",$2/1048576}' /proc/meminfo 2>/dev/null)
disk_gb=$(df -BG --output=avail "${HOME}" 2>/dev/null | tail -1 | tr -dc 0-9)
gpu=$(nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader 2>/dev/null | head -1)
os=$(. /etc/os-release 2>/dev/null; echo "${PRETTY_NAME:-unknown}")
kernel=$(uname -r)
docker_v=$(docker --version 2>/dev/null || echo absent)
compose_v=$(docker compose version 2>/dev/null || echo absent)
nvidia_rt=$(docker info 2>/dev/null | grep -i -m1 "nvidia" || echo absent)
ros=$( [ -d /opt/ros/humble ] && echo humble-native || echo absent)
gz=$(gz sim --versions 2>/dev/null | head -1 || echo absent)
cg=$(stat -fc %T /sys/fs/cgroup 2>/dev/null)
cat <<JSON
{"schema":"tfg.remote-sim.host-check/1","at":"$(date -u +%FT%TZ)",
 "cpu_model":$(j "$cpu_model"),"threads":$threads,"memory_gb":$(j "$mem_gb"),"home_free_gb":$(j "$disk_gb"),
 "gpu":$(j "${gpu:-absent}"),"os":$(j "$os"),"kernel":$(j "$kernel"),"cgroup_fs":$(j "$cg"),
 "docker":$(j "$docker_v"),"compose":$(j "$compose_v"),"docker_nvidia_runtime":$(j "$nvidia_rt"),
 "ros2":$(j "$ros"),"gazebo":$(j "$gz")}
JSON
