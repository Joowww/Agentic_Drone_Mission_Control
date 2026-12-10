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
from dataclasses import dataclass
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
    from ros2_gazebo.vehicle_execution_lock import utc_now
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
    """Every lifecycle operation record. An operation directory without its record (an operation being written,
    interrupted or unreadable) means the history cannot be shown complete: UNKNOWN, never skipped."""
    base = Path(lock_root).parent / "simulation_lifecycle"
    records = []
    for name in lifecycle._list_protected_dir(base, "lifecycle operations") or ():
        value = lifecycle._read_protected_record(base / name / "operation.json", "lifecycle operation " + name)
        if value is None:
            raise _Refusal(UNKNOWN, f"Lifecycle operation {name} has no record; history cannot be shown complete")
        if value.get("kind") != "SIMULATION_LIFECYCLE":
            raise _Refusal(UNKNOWN, f"Lifecycle operation {name} has an unexpected kind {value.get('kind')!r}")
        if value.get("owner_id") != name or not isinstance(value.get("started_at"), str):
            raise _Refusal(UNKNOWN, f"Lifecycle record {name} has no consistent owner/start time")
        records.append(value)
    return records


def _latest_operation(lifecycle, records):
    _require(records, "No lifecycle START recorded")
    ordered = [(lifecycle._wall(record["started_at"]), record) for record in records]
    newest = max(stamp for stamp, _ in ordered)
    candidates = [record for stamp, record in ordered if stamp == newest]
    _require(len(candidates) == 1, "Latest lifecycle operation is ambiguous (tied start time)", UNKNOWN)
    return candidates[0]


def resolve_active_simulation(*, lifecycle=None, locks=None, inspect_execution=None, inventory_reader=None):
    """Return the active-simulation binding. Dependencies are injectable for offline tests only."""
    if lifecycle is None:
        from ros2_gazebo import simulation_lifecycle as lifecycle
    if locks is None:
        from ros2_gazebo import vehicle_execution_lock as locks
    if inspect_execution is None:
        from ros2_gazebo.reconciliation_environment import inspect_active_execution as inspect_execution
    if inventory_reader is None:
        inventory_reader = lifecycle.read_container_inventory
    try:
        return _resolve(lifecycle, locks, inspect_execution, inventory_reader)
    except _Refusal as exc:
        return _result(exc.status, [exc.reason])
    except Exception as exc:  # any unreadable/uncertain source: never bound, never a default
        return _result(UNKNOWN, [f"{type(exc).__name__}: {exc}"])


def _resolve(lifecycle, locks, inspect_execution, inventory_reader):
    from ros2_gazebo.simulation_profiles import UnknownSimulationProfile, get_profile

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
    latest = _latest_operation(lifecycle, records)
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
    _require(isinstance(latest.get("finished_at"), str), "START has no finish time", UNKNOWN)
    _require(isinstance(latest.get("gui"), bool), "START does not record whether it is headless", UNKNOWN)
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
    # Every project process must descend from the recorded launch root, after it, with a readable profile:
    # evidence outside that tree (orphans, a second launch, reparented processes) never counts.
    tree, frontier = {root_pid}, {root_pid}
    while frontier:
        frontier = {pid for pid, row in owned.items() if row.get("ppid") in frontier} - tree
        tree |= frontier
    outside = sorted(set(owned) - tree)
    _require(not outside, f"Project processes outside the recorded launch tree: {outside}")
    for pid in tree:
        row = owned[pid]
        _require(row.get("profile_tag") is not None, f"Process {pid} environment unreadable; profile not shown",
                 UNKNOWN)
        _require(row.get("profile_tag") == profile.name,
                 f"Launch process {pid} carries profile {row.get('profile_tag')!r}, not {profile.name!r}")
        _require(type(row.get("start_ticks")) is int and row["start_ticks"] >= root_ticks,
                 f"Process {pid} predates the recorded launch")
    agents = inventory.get("agents")
    _require(isinstance(agents, list), "Container DDS agents not reported", UNKNOWN)
    _require(len(agents) == 1 and agents[0].get("pid") in tree
             and agents[0].get("start_ticks") == owned[agents[0]["pid"]].get("start_ticks"),
             f"Expected exactly one DDS agent inside the launch, found {len(agents)}")
    tree_agents = [pid for pid in tree
                   if Path(str((owned[pid].get("argv") or [""])[0])).name == "micro_ros_agent"]
    _require(tree_agents == [agents[0]["pid"]],
             f"Launch tree holds {len(tree_agents)} DDS agents; exactly the reported one is required")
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
    bridges = sorted(str(_option(row["argv"], "-r")) for row in owned.values()
                     if row.get("argv") and Path(str(row["argv"][0])).name == "parameter_bridge")
    expected_ns = sorted(f"__ns:=/{v.robot_name}" for v in profile.vehicles)
    _require(bridges == expected_ns, f"Bridges {bridges} differ from exactly one per profile namespace {expected_ns}")

    # 6. All evidence must describe the same instant: nothing changed while it was read.
    again = _lifecycle_records(lifecycle, locks.LOCK_ROOT)
    _require({r["owner_id"]: r for r in again} == {r["owner_id"]: r for r in records},
             "Lifecycle history changed during the observation", UNKNOWN)
    _require(locks.infrastructure_restriction() is None, "Infrastructure operation began during the observation",
             UNKNOWN)
    _require(inspect_execution() == current, "Container execution changed during the observation", UNKNOWN)

    return _result(BOUND, [], owner_id=owner, profile=profile.name, gui=latest["gui"],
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


# --------------------------------------------------------------------------------------------- flight target
# The destination of every ROS/AP_DDS command of one authorized attempt. It is built ONCE from the BOUND binding
# the gate accepted, cannot be changed afterwards (frozen; a scope refuses a different target), and is enforced at
# the transport: each command runs only in that exact container and only while, inside it, the exact launch root
# and the exact SITL process of that vehicle (pid + start ticks + sysid) still exist on the same boot.

GUARD_EXIT = 97  # in-container guard refused: nothing was sent


class TargetNotCurrent(RuntimeError):
    """The authorized flight target is no longer the running simulation; no command may be sent."""


@dataclass(frozen=True)
class FlightTarget:
    owner_id: str
    profile: str
    container_id: str
    container_started_at: str
    boot_id: str
    launch_root_pid: int
    launch_root_ticks: int
    vehicle_id: str
    interface: str
    sysid: int
    sitl_pid: int
    sitl_ticks: int

    def as_dict(self):
        return dict(self.__dict__)


def flight_target(binding, vehicle_id, interface):
    """The single destination an attempt may command, from a BOUND binding that contains this vehicle."""
    if binding_identity(binding) is None:
        raise TargetNotCurrent("No BOUND simulation: no flight target")
    vehicle = next((v for v in binding["vehicles"]
                    if v.get("vehicle_id") == vehicle_id and v.get("interface") == interface), None)
    if vehicle is None:
        raise TargetNotCurrent(f"{vehicle_id}/{interface} is not a vehicle of the bound simulation")
    execution = binding["environment_execution"]
    return FlightTarget(
        owner_id=binding["owner_id"], profile=binding["profile"],
        container_id=execution["persistent_identity"]["container_id"],
        container_started_at=execution["container_started_at"], boot_id=execution["container_boot_id"],
        launch_root_pid=binding["launch_root"]["pid"], launch_root_ticks=binding["launch_root"]["start_ticks"],
        vehicle_id=vehicle_id, interface=interface, sysid=vehicle["sysid"],
        sitl_pid=vehicle["sitl_pid"], sitl_ticks=vehicle["sitl_start_ticks"])


_TARGET = contextvars.ContextVar("tfg_flight_target", default=None)


@contextmanager
def flight_target_scope(target):
    """Install the attempt's target; a nested different target is refused (no silent retargeting)."""
    if not isinstance(target, FlightTarget):
        raise TargetNotCurrent("Flight target scope requires a FlightTarget")
    active = _TARGET.get()
    if active is not None and active != target:
        raise TargetNotCurrent("Another flight target is already active in this attempt")
    token = _TARGET.set(target)
    try:
        yield target
    finally:
        _TARGET.reset(token)


def current_flight_target():
    return _TARGET.get()


def assert_target_current(target, *, lifecycle=None, locks=None):
    """Host-side, before every command: no lifecycle operation in progress and the newest lifecycle record is
    still this target's FINISHED START (a later STOP/START, an unfinished or unreadable record refuses)."""
    if lifecycle is None:
        from ros2_gazebo import simulation_lifecycle as lifecycle
    if locks is None:
        from ros2_gazebo import vehicle_execution_lock as locks
    try:
        _require(locks.infrastructure_restriction() is None, "A lifecycle operation is in progress")
        records = _lifecycle_records(lifecycle, locks.LOCK_ROOT)
        latest = _latest_operation(lifecycle, records)
        _require(latest.get("owner_id") == target.owner_id and latest.get("action") == "start"
                 and latest.get("state") == "FINISHED" and latest.get("profile") == target.profile,
                 f"Newest lifecycle operation is {latest.get('action')} {latest.get('owner_id')}, "
                 f"not the authorized START {target.owner_id}")
    except _Refusal as exc:
        raise TargetNotCurrent(exc.reason) from None
    except TargetNotCurrent:
        raise
    except Exception as exc:
        raise TargetNotCurrent(f"Lifecycle state unreadable: {type(exc).__name__}: {exc}") from None


def target_guard_script(target):
    """Bash run inside the container BEFORE the ROS command, in the same exec: exits GUARD_EXIT unless this is the
    same boot and the authorized launch root and SITL process are alive with their exact start ticks and sysid."""
    def ticks_check(pid, ticks):
        return (f'stat=$(cat /proc/{int(pid)}/stat 2>/dev/null) || exit {GUARD_EXIT}; rest=${{stat##*) }}; '
                f'set -- $rest; [ "${{20}}" = "{int(ticks)}" ] || exit {GUARD_EXIT}')
    return "\n".join([
        f'[ "$(cat /proc/sys/kernel/random/boot_id)" = "{target.boot_id}" ] || exit {GUARD_EXIT}',
        ticks_check(target.launch_root_pid, target.launch_root_ticks),
        ticks_check(target.sitl_pid, target.sitl_ticks),
        f'tr "\\0" " " < /proc/{int(target.sitl_pid)}/cmdline | grep -Eq -- "--sysid {int(target.sysid)}( |$)" '
        f'|| exit {GUARD_EXIT}',
    ])
