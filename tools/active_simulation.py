"""Read-only binding to the simulation the lifecycle actually started (J4).

resolve_active_simulation() answers one question: which lifecycle START is the
simulation running right now, with which profile and which vehicles? It reads
the lifecycle records, the container execution identity and the container
process inventory, and requires all of them to agree:

- no lifecycle/reconciliation operation in progress, no open protected session;
- the most recent lifecycle record is a FINISHED, infrastructure-only START;
- that START belongs to the current container execution (identity, StartedAt,
  boot);
- exactly one live project launch root, recorded in the launch state file with
  the same start ticks (PID reuse is refused), whose argv is exactly the
  profile's command, whose TFG_SIM_PROFILE is that profile and whose state file
  was written inside the START window;
- one SITL process per profile vehicle with the matching sysid/instance, no
  other SITL process, and one ROS-Gazebo bridge per vehicle namespace only.

Status is BOUND, BLOCKED or UNKNOWN. Only BOUND binds; there is no default
profile. BOUND never authorizes movement: it is an identity, not a permission.
Nothing here starts, stops, signals or writes.
"""
from __future__ import annotations

from contextlib import contextmanager
import contextvars
import json
from pathlib import Path
from uuid import UUID

SCHEMA = "tfg.active-simulation/1"
BOUND, BLOCKED, UNKNOWN = "BOUND", "BLOCKED", "UNKNOWN"
LAUNCH_STATE = "/tmp/tfg_demo.processes.json"
PROJECT = "Agentic_Drone_Mission_Control"
STATE_WINDOW_SLACK_S = 2

_EXPECTED = contextvars.ContextVar("tfg_expected_active_simulation", default=None)


class _Refusal(Exception):
    def __init__(self, status, reason):
        super().__init__(reason)
        self.status, self.reason = status, reason


def _require(condition, reason, status=BLOCKED):
    if not condition:
        raise _Refusal(status, reason)


def _result(status, reasons, **extra):
    from tools.vehicle_execution_lock import utc_now
    return {"schema": SCHEMA, "status": status, "bound": status == BOUND, "reasons": list(reasons),
            "movement_authorized": False, "observed_at": utc_now(), **extra}


def _option(argv, name):
    """Value of a '--name value' or '--name=value' option; None if absent or repeated."""
    values = []
    for index, token in enumerate(argv):
        if token == name and index + 1 < len(argv):
            values.append(argv[index + 1])
        elif token.startswith(name + "="):
            values.append(token.split("=", 1)[1])
    return values[0] if len(values) == 1 else None


def _sysid(interface):
    """AP_DDS namespace /ap/vN is SITL sysid N (dds_use_ns), instance N-1 (launch order)."""
    if not (isinstance(interface, str) and interface.startswith("v") and interface[1:].isdigit()):
        raise _Refusal(BLOCKED, f"Profile interface {interface!r} has no sysid")
    return int(interface[1:])


def _lifecycle_records(lifecycle, lock_root):
    base = Path(lock_root).parent / "simulation_lifecycle"
    records = []
    for name in lifecycle._list_protected_dir(base, "lifecycle operations") or ():
        value = lifecycle._read_protected_record(base / name / "operation.json", "lifecycle operation " + name)
        if value is None:
            continue
        if value.get("kind") != "SIMULATION_LIFECYCLE":
            continue
        if value.get("owner_id") != name or not isinstance(value.get("started_at"), str):
            raise _Refusal(UNKNOWN, f"Lifecycle record {name} has no consistent owner/start time")
        records.append(value)
    return records


def resolve_active_simulation(*, lifecycle=None, locks=None, inspect_execution=None, inventory_reader=None):
    """Return the active-simulation binding. Dependencies are injectable for offline tests only."""
    if lifecycle is None:
        from tools import simulation_lifecycle as lifecycle
    if locks is None:
        from tools import vehicle_execution_lock as locks
    if inspect_execution is None:
        from tools.reconciliation_environment import inspect_active_execution as inspect_execution
    if inventory_reader is None:
        inventory_reader = lifecycle.read_container_inventory
    try:
        return _resolve(lifecycle, locks, inspect_execution, inventory_reader)
    except _Refusal as exc:
        return _result(exc.status, [exc.reason])
    except Exception as exc:  # any unreadable/uncertain source: never bound, never a default
        return _result(UNKNOWN, [f"{type(exc).__name__}: {exc}"])


def _resolve(lifecycle, locks, inspect_execution, inventory_reader):
    from tools.simulation_profiles import UnknownSimulationProfile, get_profile

    # 1. No operation in progress and no open protected session.
    barrier = locks.infrastructure_restriction()
    _require(barrier is None, f"Infrastructure operation in progress or unresolved ({barrier.get('owner_id') if isinstance(barrier, dict) else barrier})")
    sessions = lifecycle.protected_session_state()
    _require(sessions.get("passive_open") == [], "Open passive session")
    diagnostic = sessions.get("diagnostic")
    _require(diagnostic is None or diagnostic.get("state") == "CLOSED",
             f"Diagnostic session not closed ({diagnostic.get('state') if isinstance(diagnostic, dict) else diagnostic})")

    # 2. The most recent lifecycle operation is a FINISHED infrastructure-only START.
    records = _lifecycle_records(lifecycle, locks.LOCK_ROOT)
    _require(records, "No lifecycle START recorded")
    latest = max(records, key=lambda r: lifecycle._wall(r["started_at"]))
    _require(latest.get("action") == "start",
             f"Latest lifecycle operation is a {latest.get('action')} ({latest['owner_id']}); no START in force")
    _require(latest.get("state") == "FINISHED", f"Latest START {latest['owner_id']} is {latest.get('state')}")
    _require(latest.get("movement_authorized") is False and latest.get("scope") == "SIMULATION_INFRASTRUCTURE_ONLY",
             "Latest START is not an infrastructure-only operation")
    owner = latest["owner_id"]
    _require(str(UUID(owner)) == owner, "START owner is not a canonical UUID")
    try:
        profile = get_profile(latest.get("profile"))
    except UnknownSimulationProfile as exc:
        raise _Refusal(BLOCKED, str(exc)) from None
    _require(isinstance(latest.get("finished_at"), str), "START has no finish time")
    started, finished = lifecycle._wall(latest["started_at"]), lifecycle._wall(latest["finished_at"])

    # 3. The START belongs to the current container execution.
    recorded = latest.get("environment_execution")
    _require(isinstance(recorded, dict) and recorded.get("persistent_identity"), "START has no execution reference")
    current = inspect_execution()
    _require(current == recorded, "START belongs to another container execution (restarted container or host)")
    boot = current.get("container_boot_id")
    _require((latest.get("process") or {}).get("boot_id") == boot, "START was recorded on another host boot")

    # 4. Exactly one live launch root of this profile, not a reused PID.
    inventory = inventory_reader(current["persistent_identity"]["container_id"])
    _require(inventory.get("boot_id") == boot, "Container inventory from another boot")
    _require(inventory.get("ambiguous") == [], "Processes of uncertain ownership present")
    state = json.loads(inventory.get("state_files", {}).get(LAUNCH_STATE, "null"))
    _require(isinstance(state, dict) and state.get("project") == PROJECT
             and isinstance(state.get("identities"), list) and len(state["identities"]) == 1,
             "Launch state absent or not exactly one recorded launch")
    root_pid, root_ticks = state["identities"][0]
    owned = {row["pid"]: row for row in inventory.get("owned", [])}
    root = owned.get(root_pid)
    _require(root is not None and root.get("start_ticks") == root_ticks,
             "Recorded launch is not alive (exited or PID reused)")
    _require(type(inventory.get("container_init_ticks")) is int and root_ticks > inventory["container_init_ticks"],
             "Launch root predates the current container execution")
    _require(inventory.get("pid_file") == str(root_pid), "Launch PID file differs from the recorded launch")
    _require(lifecycle.launch_argv_matches(profile, latest.get("gui"), root.get("argv", [])),
             "Launch root argv differs from the START profile")
    _require(root.get("profile_tag") == profile.name,
             f"Launch TFG_SIM_PROFILE {root.get('profile_tag')!r} differs from the START profile {profile.name!r}")
    tags = {row.get("profile_tag") for row in owned.values()} - {None}
    _require(tags <= {profile.name}, f"Launch processes carry other profiles: {sorted(tags - {profile.name})}")
    roots = [row for row in owned.values()
             if Path(str((row.get("argv") or [""])[0])).name.startswith(("ros2", "python"))
             and "launch" in (row.get("argv") or []) and row["pid"] != root_pid
             and row.get("ppid") not in owned]
    _require(not roots, "More than one project launch root")
    mtime = inventory.get("launch_state_mtime")
    _require(isinstance(mtime, (int, float))
             and started - STATE_WINDOW_SLACK_S <= mtime <= finished + STATE_WINDOW_SLACK_S,
             "Launch state was not written inside the START window")

    # 5. One SITL per profile vehicle (sysid/instance) and one bridge per vehicle namespace.
    executables = {v.sitl_executable for v in profile.vehicles}
    sitl = [row for row in owned.values()
            if row.get("argv") and Path(str(row["argv"][0])).name in executables | {"arducopter", "ardurover"}]
    _require(len(sitl) == len(profile.vehicles),
             f"{len(sitl)} SITL processes for {len(profile.vehicles)} profile vehicles")
    vehicles = []
    for vehicle in profile.vehicles:
        sysid = _sysid(vehicle.interface)
        match = [row for row in sitl if Path(str(row["argv"][0])).name == vehicle.sitl_executable
                 and _option(row["argv"], "--sysid") == str(sysid)
                 and _option(row["argv"], "--instance") == str(sysid - 1)]
        _require(len(match) == 1, f"No unique {vehicle.sitl_executable} with sysid {sysid} for {vehicle.vehicle_id}")
        vehicles.append({"vehicle_id": vehicle.vehicle_id, "interface": vehicle.interface,
                         "robot_name": vehicle.robot_name, "sysid": sysid, "instance": sysid - 1,
                         "sitl_pid": match[0]["pid"], "sitl_start_ticks": match[0]["start_ticks"]})
    bridges = {_option(row["argv"], "-r") for row in owned.values()
               if row.get("argv") and Path(str(row["argv"][0])).name == "parameter_bridge"}
    expected_ns = {f"__ns:=/{v.robot_name}" for v in profile.vehicles}
    _require(bridges == expected_ns, f"Bridge namespaces {sorted(map(str, bridges))} differ from the profile")

    return _result(BOUND, [], owner_id=owner, profile=profile.name, gui=bool(latest.get("gui")),
                   environment_execution=current,
                   launch_root={"pid": root_pid, "start_ticks": root_ticks},
                   start_record={"started_at": latest["started_at"], "finished_at": latest["finished_at"]},
                   vehicles=vehicles)


def binding_identity(binding):
    """What must not change between two observations of the same simulation."""
    if not isinstance(binding, dict) or binding.get("status") != BOUND:
        return None
    return json.dumps({k: binding.get(k) for k in ("owner_id", "profile", "gui", "environment_execution",
                                                    "launch_root", "start_record", "vehicles")}, sort_keys=True)


def same_simulation(first, second):
    identity = binding_identity(first)
    return identity is not None and identity == binding_identity(second)


def vehicle_in_binding(binding, vehicle_id, interface):
    if not isinstance(binding, dict) or binding.get("status") != BOUND:
        return False
    return any(v.get("vehicle_id") == vehicle_id and v.get("interface") == interface
               for v in binding.get("vehicles", []))


@contextmanager
def expected_simulation(binding):
    """Every readiness/gate check inside this scope must observe this same simulation."""
    if binding_identity(binding) is None:
        raise ValueError("Only a BOUND active simulation can be expected")
    token = _EXPECTED.set(binding)
    try:
        yield binding
    finally:
        _EXPECTED.reset(token)


def expected_simulation_binding():
    return _EXPECTED.get()
