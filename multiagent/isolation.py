"""Isolation backends for capability-gated tools that read untrusted input (e.g. ``import_plan``).

NamespaceBackend   REAL, unprivileged Linux namespaces (unshare --user --map-root-user --mount --net --pid), private
                   tmpfs over $HOME, /run, /mnt, /tmp, /dev/shm, the input bind-mounted read-only, ALL capabilities
                   dropped + no_new_privs (setpriv), empty environment, prlimit CPU/AS/fsize/nproc, wall timeout.
                   Ported from the External_Integrations_Work prototype; same guarantees, same limits.
OpenSandboxBackend NOT DEPLOYED: needs its own container runtime (Docker/Kubernetes) separate from the operational
                   Docker; ``available()`` is False and ``run`` refuses. No OpenSandbox integration is claimed.

Guarantees that only a real isolated runtime (OpenSandbox or equivalent) would add, and that this host does NOT give:
image reproducibility and pinning, egress policy with an allow-list, per-sandbox TTL and inventory, remote lifecycle
and execd, resource scheduling separate from Gazebo, a kernel boundary (VM) against kernel exploits.
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import time

WORKER = Path(__file__).with_name("isolation_worker.py")
MAX_INPUT_BYTES = 1 << 20

GUARANTEES = {
    "no network (external TCP, host-gateway MAVLink UDP)": "NamespaceBackend (tested)",
    "no docker.sock, no $HOME, no Windows drives": "NamespaceBackend (tested)",
    "input read-only": "NamespaceBackend (tested)",
    "cannot undo the isolation (umount)": "NamespaceBackend, only because capabilities are dropped (negative control)",
    "CPU / memory / file-size limits": "NamespaceBackend configured (prlimit); NOT measured under hostile load",
    "kernel-exploit resistance": "NOT GIVEN (needs a VM boundary)",
    "reproducible pinned image, TTL, inventory, remote lifecycle": "NOT GIVEN (OpenSandbox runtime required)",
    "egress allow-list (instead of no network at all)": "NOT GIVEN (OpenSandbox runtime required)",
    "no CPU competition with Gazebo": "NOT GIVEN (same host)",
}


class IsolationUnavailable(RuntimeError):
    pass


class NamespaceBackend:
    name = "linux-namespaces"

    def __init__(self, home: Path | None = None, *, cpu_s: int = 5, mem_bytes: int = 256 << 20):
        self.home, self.cpu_s, self.mem_bytes = Path(home or Path.home()), cpu_s, mem_bytes

    @staticmethod
    def available() -> bool:
        return all(shutil.which(x) for x in ("unshare", "setpriv", "prlimit")) and Path("/usr/bin/python3").exists()

    def command(self, input_file: Path | None, mode: str, *, drop_capabilities: bool = True) -> list[str]:
        steps = ["set -e", "mount -t tmpfs -o size=8m tmpfs /run", "mkdir -p /run/sbx/worker"]
        if input_file is not None:
            steps += ["touch /run/sbx/input.plan", f"mount --bind '{input_file}' /run/sbx/input.plan",
                      "mount -o remount,bind,ro /run/sbx/input.plan"]
        drop = "setpriv --bounding-set=-all --inh-caps=-all --ambient-caps=-all --no-new-privs " if drop_capabilities else ""
        steps += [f"mount --bind '{WORKER.parent}' /run/sbx/worker", "mount -o remount,bind,ro /run/sbx/worker",
                  f"mount -t tmpfs -o size=8m tmpfs '{self.home}'", "mount -t tmpfs -o size=8m tmpfs /mnt",
                  "mount -t tmpfs -o size=16m tmpfs /tmp", "mount -t tmpfs -o size=8m tmpfs /dev/shm",
                  f"exec {drop}prlimit --cpu={self.cpu_s} --as={self.mem_bytes} --fsize=1048576 --nproc=64 "
                  f"env -i PATH=/usr/bin:/bin HOME=/run/sbx LANG=C.UTF-8 "
                  f"/usr/bin/python3 -I -S /run/sbx/worker/{WORKER.name} {mode} '{self.home}'"]
        return ["unshare", "--user", "--map-root-user", "--mount", "--net", "--pid", "--fork", "--mount-proc",
                "--propagation", "private", "sh", "-c", "; ".join(steps)]

    def run(self, input_file: Path | None, mode: str = "analyze", *, timeout_s: float = 10.0,
            drop_capabilities: bool = True) -> dict:
        if not self.available():
            raise IsolationUnavailable("unshare/setpriv/prlimit or /usr/bin/python3 missing")
        if input_file is not None:
            input_file = Path(input_file).resolve()
            if not input_file.is_file() or input_file.stat().st_size > MAX_INPUT_BYTES or "'" in str(input_file):
                return {"status": "REFUSED_INPUT", "backend": self.name}
        started = time.monotonic()
        try:
            proc = subprocess.run(self.command(input_file, mode, drop_capabilities=drop_capabilities),
                                  capture_output=True, timeout=timeout_s, env={})
        except subprocess.TimeoutExpired:
            return {"status": "TIMEOUT", "backend": self.name, "elapsed_s": time.monotonic() - started}
        try:
            result = json.loads(proc.stdout[:65536])
        except ValueError:
            result = None
        return {"status": "OK" if proc.returncode == 0 and result is not None else "FAILED", "backend": self.name,
                "returncode": proc.returncode, "result": result, "stderr": proc.stderr[:2000].decode(errors="replace"),
                "elapsed_s": time.monotonic() - started}


class OpenSandboxBackend:
    name = "opensandbox"

    @staticmethod
    def available() -> bool:
        return False  # not deployed: needs a runtime separate from the operational Docker

    def run(self, *a, **k):
        raise IsolationUnavailable("OpenSandbox runtime not deployed; no integration is claimed")
