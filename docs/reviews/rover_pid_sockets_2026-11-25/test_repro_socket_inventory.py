"""Independent reproductions for the rover PID/socket review of 2026-11-25. Fake /proc trees only.

Loads the rover controller's collectors READ-ONLY by path (never edits them, never writes bytecode next to them):
  NEW    simulation/ros2_gazebo/demo_20261124/diagnostic_helpers/socket_inventory.py  (sha 4b42b292..., 06:47Z run)
  LEGACY tools/rover_xrce_trace/socket_inventory.py                                  (sha e26d1628..., 23:31Z run)
Run:  PYTHONDONTWRITEBYTECODE=1 python -m pytest -q -p no:cacheprovider <this file>
Tests marked DEFECT pass when the defect is present (they document current behaviour)."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import sys

import pytest

CONTROLLER = Path(os.environ.get("TFG_ROVER_CONTROLLER_ROOT", "/home/joelm/TFG/Agentic_Drone_Mission_Control"))
NEW = CONTROLLER / "simulation/ros2_gazebo/demo_20261124/diagnostic_helpers/socket_inventory.py"
LEGACY = CONTROLLER / "tools/rover_xrce_trace/socket_inventory.py"
pytestmark = pytest.mark.skipif(not NEW.exists() or not LEGACY.exists(), reason="controller worktree absent")
sys.dont_write_bytecode = True


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    if str(path.parent) not in sys.path:         # NEW imports siblings budget.py / analyze.py lazily
        sys.path.append(str(path.parent))
    spec.loader.exec_module(mod)
    return mod


HEADER = "sl local_address rem_address st tx_queue rx_queue tr tm->when retrnsmt uid timeout inode\n"


def put(root, name, data):
    p = root / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data if isinstance(data, bytes) else data.encode())


def stat(pid, ticks, state="S", ppid=1, comm="name"):
    return f"{pid} ({comm}) " + " ".join([state, str(ppid)] + ["0"] * 17 + [str(ticks)])


def process(root, pid, ticks, exe, *, ppid=1):
    put(root, f"{pid}/stat", stat(pid, ticks, ppid=ppid))
    p = root / str(pid)
    (p / "fd").mkdir(exist_ok=True)
    (p / "ns").mkdir(exist_ok=True)
    (p / "exe").symlink_to(exe)
    (p / "ns/net").symlink_to("net:[42]")
    (p / "ns/pid").symlink_to("pid:[43]")
    put(root, f"{pid}/cmdline", (Path(exe).name + "\0--sysid\x003\0").encode())


def udp(inode, port, address="0100007F"):
    return f"0: {address}:{port:04X} 0100007F:07E3 01 00000000:00000000 00:00000000 00000000 0 0 {inode} 2 0 0\n"


@pytest.fixture
def tree(tmp_path):
    """Mirrors the 06:47Z session: anchor 37, agent 75, ardurover 81 owning the connected XRCE client socket,
    MAVProxy 83 and its never-reaped child 181 (Z)."""
    root = tmp_path / "proc"
    root.mkdir()
    put(root, "sys/kernel/random/boot_id", "boot")
    (root / "self/ns").mkdir(parents=True)
    (root / "self/ns/net").symlink_to("net:[42]")
    (root / "self/ns/pid").symlink_to("pid:[43]")
    put(root, "self/net/udp", HEADER + udp(3433411, 59728))
    put(root, "self/net/udp6", HEADER.replace("rem_address", "remote_address"))
    process(root, 37, 4016668, "/usr/bin/python3.10", ppid=14)
    process(root, 75, 4016849, "/opt/micro_ros_agent", ppid=37)
    process(root, 81, 4016850, "/root/ardurover", ppid=37)
    process(root, 83, 4016850, "/usr/bin/python3.10", ppid=37)
    (root / "81/fd/16").symlink_to("socket:[3433411]")
    context = {"lifecycle_id": "trial",
               "environment": {"engine_id": "e", "container_id": "c", "image_id": "i"},
               "anchor_process": {"pid": 37, "start_ticks": 4016668, "boot_id": "boot"},
               "agent_process": {"pid": 75, "start_ticks": 4016849, "boot_id": "boot"},
               "agent_executable": "/opt/micro_ros_agent",
               "peers": [{"family": "IPv4", "address": "127.0.0.1", "port": 59728}],
               "native_byte_order": "little",
               "transport_source_sha256": "0d3d11252c58b65c85762390b5c79f72a2b9f4efdae6547b09da43a611a96217"}
    return root, context


def zombie(root, pid=181, ticks=4016924, ppid=83):
    put(root, f"{pid}/stat", stat(pid, ticks, state="Z", ppid=ppid, comm="mavproxy.py"))
    (root / str(pid) / "fd").mkdir(parents=True, exist_ok=True)   # a zombie's fd directory is empty


class Clock:
    def __init__(self):
        self.n = 0

    def __call__(self):
        self.n += 1
        return 1000.0 + self.n / 1e7


def writer():
    return {"pid": 75, "process_start_ticks": "4016849", "boot_id": "boot",
            "transport_peer": {"family": "IPv4", "address": "127.0.0.1",
                               "port": int.from_bytes((59728).to_bytes(2, "big"), "little"),
                               "source": "Processor InputMessage metadata before session queue",
                               "generation_binding": "SAME_PROXYCLIENT_REFERENCE"}}


# --- F1: the historical PROCESS_INVALID_OR_ZOMBIE ----------------------------------------------------------------

def test_F1_legacy_collector_blocks_on_any_unrelated_zombie(tree):
    """DEFECT (legacy, used by the 23:31Z session): one unreaped MAVProxy child anywhere in the PID namespace
    aborts the whole inventory with the same code a malformed stat would produce."""
    legacy = load(LEGACY, "legacy_socket_inventory_review")
    root, context = tree
    zombie(root)
    result = legacy.collect(context, reader=legacy.Reader(root, clock=Clock()))
    assert result["snapshot_state"] == "INCOMPLETE" and result["reasons"] == ["PROCESS_INVALID_OR_ZOMBIE"]
    assert result["reads"][-1]["source"] == "/proc/181/stat"   # same last read as the historical journal


def test_F1_legacy_cannot_tell_malformed_from_zombie(tree):
    legacy = load(LEGACY, "legacy_socket_inventory_review2")
    root, context = tree
    put(root, "181/stat", "181 (x) S 1 2 3")                    # truncated, not a zombie
    (root / "181/fd").mkdir(parents=True, exist_ok=True)
    result = legacy.collect(context, reader=legacy.Reader(root, clock=Clock()))
    assert result["reasons"] == ["PROCESS_INVALID_OR_ZOMBIE"]   # identical code -> undecidable post hoc


def test_F1_new_collector_excludes_proven_zombie_and_attributes_ardurover(tree):
    new = load(NEW, "new_socket_inventory_review")
    root, context = tree
    zombie(root)
    result = new.collect(context, reader=new.Reader(root, clock=Clock()))
    assert result["snapshot_state"] == "REPEATED_READS_AGREE", result["reasons"]
    assert {(z["pid"], z["ppid"]) for z in result["terminal_non_owners"]} == {(181, 83)}
    match = new.match_peer(result, writer(), "trial")
    assert match["link_state"] == "EXACT_ENDPOINT_UNIQUE_VISIBLE_PROCESS_CANDIDATE"
    assert match["candidates"][0]["owners"][0]["process"]["pid"] == 81


# --- F2: non-owner exiting DURING the sweep ------------------------------------------------------------------------

def _exits_after_fd_listing(new, root, pid=83):
    class Exiting(new.Reader):
        def get(self, relative, operation="bytes", limit=65536):
            value = super().get(relative, operation, limit)
            if relative == f"{pid}/fd" and operation == "list":
                put(root, f"{pid}/stat", stat(pid, 4016850, state="Z", ppid=37))
            return value
    return Exiting(root, clock=Clock())


def test_F2_transient_non_owner_turning_zombie_mid_sweep_voids_snapshot(tree):
    """DEFECT (new): a process with a COMPLETE fd listing that holds no target inode, which becomes a zombie
    between that listing and the post-FD stat (same start_ticks, so the same process), aborts the snapshot with
    PROCESS_INVALID_OR_ZOMBIE. analyze_series then requires ALL rows EXACT, so one such race voids the series."""
    new = load(NEW, "new_socket_inventory_review_f2")
    root, context = tree
    result = new.collect(context, reader=_exits_after_fd_listing(new, root))
    assert result["snapshot_state"] == "INCOMPLETE" and result["reasons"] == ["PROCESS_INVALID_OR_ZOMBIE"]


def test_F2_same_race_on_the_owner_must_stay_blocked(tree):
    """Guard for the proposed fix: the owner (81) dying mid-sweep must keep blocking."""
    new = load(NEW, "new_socket_inventory_review_f2b")
    root, context = tree
    result = new.collect(context, reader=_exits_after_fd_listing(new, root, pid=81))
    assert result["snapshot_state"] == "INCOMPLETE"


# --- F3: analyzer does not re-derive sweep coverage ---------------------------------------------------------------

def test_F3_validate_inventory_accepts_row_whose_sweep_skipped_a_pid(tree):
    """DEFECT (analyzer): uniqueness of the owner depends on every visible PID's fd directory having been listed,
    but validate_inventory/match_peer never check that from the retained reads. A row whose second sweep omits
    PID 83's fd listing still validates as EXACT_ENDPOINT_UNIQUE_VISIBLE_PROCESS_CANDIDATE."""
    new = load(NEW, "new_socket_inventory_review_f3")
    root, context = tree
    result = new.collect(context, reader=new.Reader(root, clock=Clock()))
    assert result["snapshot_state"] == "REPEATED_READS_AGREE"
    reads = result["reads"]
    fd_lists = [r for r in reads if r["source"] == "/proc/83/fd"]
    assert len(fd_lists) == 2
    fd_lists[1]["source"] = "/proc/83/cmdline"                  # erase the evidence of one fd listing
    assert new.match_peer(result, writer(), "trial")["link_state"] == \
        "EXACT_ENDPOINT_UNIQUE_VISIBLE_PROCESS_CANDIDATE"
