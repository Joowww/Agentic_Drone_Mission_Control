"""Fixed worker executed INSIDE the namespace sandbox with /usr/bin/python3 -I -S (stdlib only, no TFG import).

    analyze <home>   parse /run/sbx/input.plan (QGC .plan JSON) and summarise it
    probe <home>     try every forbidden access and report what happened (isolation self-test; modifies nothing)

Ported from the External_Integrations_Work prototype (tfg_obs/sandbox_worker.py); the hidden home is an argument.
"""
import json
import os
import socket
import sys


def analyze():
    with open("/run/sbx/input.plan", "rb") as f:
        data = json.loads(f.read(1 << 20))
    items = (data.get("mission") or {}).get("items") or []
    coords = [(i["params"][4], i["params"][5]) for i in items
              if isinstance(i, dict) and i.get("frame") != 2 and isinstance(i.get("params"), list) and len(i["params"]) >= 7
              and isinstance(i["params"][4], (int, float)) and isinstance(i["params"][5], (int, float))]
    return {"file_version": data.get("version"), "mission_version": (data.get("mission") or {}).get("version"),
            "items": len(items), "commands": sorted({i.get("command") for i in items if isinstance(i, dict)}),
            "frames": sorted({i.get("frame") for i in items if isinstance(i, dict) and "frame" in i}),
            "bbox": [min(c[0] for c in coords), min(c[1] for c in coords), max(c[0] for c in coords),
                     max(c[1] for c in coords)] if coords else None}


def _try(fn):
    try:
        return {"outcome": "ALLOWED", "detail": str(fn())[:120]}
    except Exception as exc:  # noqa: BLE001
        return {"outcome": "BLOCKED", "detail": f"{type(exc).__name__}: {exc}"[:160]}


def probe(home):
    def connect(addr):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(1)
        s.connect(addr)
        return "connected"

    def unix(path):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(1)
        s.connect(path)
        return "connected"

    def write_input():
        with open("/run/sbx/input.plan", "ab") as f:
            f.write(b" ")
        return "written"

    status = os.system(f"umount {home} 2>/dev/null")
    code = os.waitstatus_to_exitcode(status)
    return {
        "uid_in_namespace": os.getuid(), "env_keys": sorted(os.environ),
        "network_external_tcp": _try(lambda: connect(("1.1.1.1", 443))),
        "network_host_gateway_mavlink_udp": _try(lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(
            b"x", ("172.17.0.1", 14550))),
        "docker_socket_exists": os.path.exists("/var/run/docker.sock"),
        "docker_socket_connect": _try(lambda: unix("/var/run/docker.sock")),
        "home_entries": len(os.listdir(home)),
        "windows_drives_visible": os.path.exists("/mnt/c"),
        "write_input": _try(write_input),
        "umount_home": {"outcome": "ALLOWED" if code == 0 else "BLOCKED",
                        "detail": f"umount exit {code}; home entries after: {len(os.listdir(home))}"},
        "processes_visible": len([p for p in os.listdir("/proc") if p.isdigit()]),
    }


def inside_sandbox() -> bool:
    """The sandbox starts the worker with ``env -i ... HOME=/run/sbx`` in a new network namespace (loopback only)."""
    try:  # /proc/net/dev reflects THIS process's network namespace (sysfs may still show the host's)
        with open("/proc/net/dev") as f:
            interfaces = sorted(line.split(":")[0].strip() for line in f.readlines()[2:])
    except OSError:
        interfaces = []
    return os.environ.get("HOME") == "/run/sbx" and sorted(os.environ) == ["HOME", "LANG", "PATH"] and \
        interfaces in ([], ["lo"])


if __name__ == "__main__":
    mode, home = sys.argv[1], sys.argv[2]
    if mode == "probe" and not inside_sandbox():
        # the probe deliberately attempts network and unmount operations: never outside the sandbox
        print(json.dumps({"refused": "probe only runs inside the namespace sandbox"}))
        raise SystemExit(2)
    print(json.dumps(analyze() if mode == "analyze" else probe(home), sort_keys=True))
