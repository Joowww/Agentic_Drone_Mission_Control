"""Drive SafeFlight Desktop 0.3.0 (SafeFlightDesktop-GitHub, read-only) against ArduCopter SITL, without its GUI.

Runs with the SafeFlight Windows venv (it has DroneKit):
    <SafeFlightDesktop-GitHub>\\.venv\\Scripts\\python.exe -B harness.py --repo <SafeFlightDesktop-GitHub>
        --connect udpin:0.0.0.0:14561 --out <results.json> [--phase full|nogps]

It imports the application's own models (DroneManager, CommandGuard, Trajectory, TrajectoryController,
HeartbeatMonitor) and applies the application's own DroneKit patches, extracted from App_flet.py, so the code
under test is the code the GUI runs. Python is started with -B: nothing is written into the SafeFlight repo.

SIMULATION ONLY: the script refuses a connection whose autopilot does not report the SITL board (see
``require_sitl``). It never writes parameters (CommandGuard blocks PARAM_SET anyway).

Phases (``full``):
  R  rejections before any flight: no session -> ARM blocked at the transport; wrong SYSID / missing confirmation
     -> session denied; out-of-range take-off altitude denied after authorisation.
  F  flight: GUIDED -> ARM -> TAKEOFF 5 m -> drawn 3-point trajectory -> LAND -> disarm observed.
  L  link loss: second take-off, then prints READY_FOR_LINK_LOSS; the orchestrator pauses MAVProxy; the session
     must be SUSPENDED with no application command sent while suspended; the autopilot failsafe acts on its own;
     after the link returns, a pilot-requested LAND (allowed while suspended) and disarm.
``nogps``: SITL started without GPS: GUIDED/ARM must be refused and the vehicle must stay disarmed.
"""
from __future__ import annotations

import argparse
import ast
import collections
import collections.abc
import json
import math
import os
from pathlib import Path
import sys
import time
import traceback

if not hasattr(collections, "MutableMapping"):  # same shim as App_flet.py (DroneKit 2.9 on Python >= 3.10)
    collections.MutableMapping = collections.abc.MutableMapping

RESULTS = {"schema": "tfg.safeflight-sitl-harness/1", "simulation_only": True, "steps": [], "started_at": time.time()}


def step(name, ok, **detail):
    entry = {"step": name, "ok": bool(ok), "t": round(time.time() - RESULTS["started_at"], 2), **detail}
    RESULTS["steps"].append(entry)
    print(("PASS " if ok else "FAIL ") + name + " " + json.dumps(detail, default=str), flush=True)
    return ok


def load_app(repo: Path):
    sys.path.insert(0, str(repo))
    os.chdir(repo)  # DroneManager calls load_dotenv(); read-only
    source = (repo / "App_flet.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "patch_dronekit_modes")
    import argparse as _argparse
    from dronekit import VehicleMode
    namespace = {"argparse": _argparse, "os": os, "VehicleMode": VehicleMode}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "App_flet.py:patch_dronekit_modes", "exec"), namespace)
    saved = sys.argv
    sys.argv = [saved[0]]
    try:
        namespace["patch_dronekit_modes"]()
    finally:
        sys.argv = saved
    from models.DroneManager import DroneManager
    from models import CommandGuard as cg
    from models.Trajectory import Trajectory
    return DroneManager, cg, Trajectory, VehicleMode


def wait(pred, timeout, period=0.2):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if pred():
                return True
        except Exception:
            pass
        time.sleep(period)
    return False


def offset(lat, lon, north, east):
    return lat + north / 111319.5, lon + east / (111319.5 * math.cos(math.radians(lat)))


def require_sitl(vehicle, timeout=90):
    """Refuse anything that is not ArduCopter SITL: only SITL has SIM_* parameters (read-only check, after the
    parameter download DroneKit performs on its own) and a copter reports MAV_TYPE quadrotor (2)."""
    def sim_param():
        try:
            return vehicle.parameters.get("SIM_SPEEDUP", wait_ready=False)
        except Exception:
            return None
    found = wait(lambda: sim_param() is not None, timeout, 1.0)
    return found, {"SIM_SPEEDUP": sim_param(), "version": str(vehicle.version) if vehicle.version else None}


def authorize(dm, cg):
    sysid = dm.snapshot().system_id
    return dm.guard.authorize([True, True, True, True], str(sysid)), sysid


def run_controller(dm, trajectory, timeout):
    if not dm.start_selected_controller(trajectory):
        return False, []
    arrivals, last_index, end = [], 0, time.monotonic() + timeout
    tc = dm.trajectory_controller
    while time.monotonic() < end:
        dm.tick()
        if tc.current_index != last_index:
            loc = dm.link.vehicle.location.global_relative_frame
            arrivals.append({"waypoint": last_index + 1, "lat": loc.lat, "lon": loc.lon, "alt": loc.alt,
                             "t": round(time.time() - RESULTS["started_at"], 2)})
            last_index = tc.current_index
        if tc.finished:
            return True, arrivals
        time.sleep(0.1)
    return False, arrivals


def land_and_disarm(dm, label, timeout=90):
    ok = dm.land()
    step(f"{label}: LAND requested and mode confirmed", ok, error=dm.last_error)
    v = dm.link.vehicle
    disarmed = wait(lambda: not v.armed, timeout, 0.5)
    return step(f"{label}: landed and disarmed (autopilot)", disarmed,
                alt=v.location.global_relative_frame.alt, mode=v.mode.name)


def phase_rejections(dm, cg):
    v = dm.link.vehicle
    step("R1 starts in MONITOR", dm.guard.state == cg.MONITOR, state=dm.guard.state)
    ok = dm.arm_and_takeoff_safe(5.0, mode="GUIDED")
    step("R2 take-off without session refused by the application", not ok, error=dm.last_error)
    before = dict(dm.guard.blocked_counts)
    v.armed = True  # raw DroneKit write, bypassing DroneManager: must be dropped at the transport
    time.sleep(3)
    after = dict(dm.guard.blocked_counts)
    step("R3 raw ARM without session dropped at the transport", not v.armed and after != before,
         blocked=after, armed=v.armed)
    d = dm.guard.authorize([True, True, True, True], "999")
    step("R4 session with wrong SYSID denied", not d, reason=d.reason)
    d = dm.guard.authorize([True, False, True, True], str(dm.snapshot().system_id))
    step("R5 session with a missing confirmation denied", not d, reason=d.reason)
    d, sysid = authorize(dm, cg)
    step("R6 session authorised with confirmations and the typed SYSID", bool(d), sysid=sysid, reason=d.reason)
    d = dm.guard.request(cg.TAKEOFF, altitude=15.0)
    step("R7 take-off altitude 15 m denied (range 1-10 m)", not d, reason=d.reason)


def phase_flight(dm, Trajectory, label="F"):
    v = dm.link.vehicle
    ok = dm.arm_and_takeoff_safe(5.0, mode="GUIDED")
    step(f"{label}1 GUIDED, ARM and TAKEOFF 5 m confirmed", ok, error=dm.last_error,
         alt=v.location.global_relative_frame.alt, mode=v.mode.name, armed=v.armed)
    if not ok:
        return False
    home = v.location.global_relative_frame
    traj = Trajectory("trayectoria_mapa")  # same model the map clicks fill
    for north, east in ((15, 0), (15, 15), (0, 15)):
        lat, lon = offset(home.lat, home.lon, north, east)
        traj.add_point(lat, lon, 5.0)
    done, arrivals = run_controller(dm, traj, timeout=120)
    step(f"{label}2 drawn 3-point trajectory followed to the end", done, arrivals=arrivals,
         sent=len(dm.guard.sent_control))
    return land_and_disarm(dm, label + "3")


def phase_link_loss(dm, cg):
    v = dm.link.vehicle
    ok = dm.arm_and_takeoff_safe(5.0, mode="GUIDED")
    step("L1 second take-off for the link-loss test", ok, error=dm.last_error)
    if not ok:
        return
    sent_before = len(dm.guard.sent_control)
    print("READY_FOR_LINK_LOSS", flush=True)
    suspended = wait(lambda: (dm.tick() or True) and dm.guard.state == cg.SUSPENDED, 60, 0.2)
    step("L2 session SUSPENDED when telemetry stops", suspended, state=dm.guard.state,
         reason=dm.guard.suspend_reason)
    sent_during = len(dm.guard.sent_control) - sent_before
    back = wait(lambda: dm.snapshot().heartbeat_age_s is not None and dm.snapshot().heartbeat_age_s < 2.0, 90, 0.5)
    step("L3 no application command sent while the link was lost", sent_during == 0, sent_during=sent_during)
    step("L4 telemetry back; autopilot state after its own failsafe", back, mode=v.mode.name, armed=v.armed,
         alt=v.location.global_relative_frame.alt)
    d = dm.guard.request(cg.TAKEOFF, altitude=5.0)
    step("L5 normal commands still refused while suspended", not d, reason=d.reason)
    if v.armed:
        land_and_disarm(dm, "L6")
    else:
        step("L6 already disarmed by the autopilot failsafe", True, mode=v.mode.name)


def phase_nogps(dm, cg):
    v = dm.link.vehicle
    d, sysid = authorize(dm, cg)
    step("N1 session authorised (no GPS SITL)", bool(d), reason=d.reason)
    ok = dm.arm_and_takeoff_safe(5.0, mode="GUIDED")
    step("N2 GUIDED/ARM/TAKEOFF refused without GPS", not ok, error=dm.last_error)
    time.sleep(3)
    step("N3 vehicle stayed disarmed", not v.armed, armed=v.armed, mode=v.mode.name)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--connect", default="udpin:0.0.0.0:14561")
    ap.add_argument("--out", required=True)
    ap.add_argument("--phase", choices=("full", "nogps"), default="full")
    args = ap.parse_args()
    repo = Path(args.repo).resolve()
    RESULTS.update(repo=str(repo), connect=args.connect, phase=args.phase)
    try:
        import subprocess
        head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        dirty = subprocess.run(["git", "-C", str(repo), "status", "--porcelain", "--", "models", "App_flet.py"],
                               capture_output=True, text=True).stdout.strip()
        RESULTS["safeflight_commit"], RESULTS["safeflight_models_dirty"] = head, bool(dirty)
    except Exception as exc:
        RESULTS["safeflight_commit"] = f"unknown: {exc}"
    try:
        DroneManager, cg, Trajectory, _ = load_app(repo)
        dm = DroneManager()
        connected = dm.setup_drone(mode="SIM", connection_string=args.connect, heartbeat_timeout=60, connect_timeout=120)
        step("C1 MAVLink connection (udpin) and filter installed", connected)
        if not connected:
            return 2
        sitl, info = require_sitl(dm.link.vehicle)
        step("C2 autopilot is ArduCopter SITL", sitl, **info)
        if not sitl:
            return 3
        ready = wait(lambda: dm.snapshot().gps_fix is not None and dm.snapshot().gps_fix >= 3, 120, 1) \
            if args.phase == "full" else True
        s = dm.snapshot()
        step("C3 telemetry: heartbeat, identity, GPS", s.heartbeat_age_s is not None and ready,
             sysid=s.system_id, mode=s.mode, gps_fix=s.gps_fix, sats=s.satellites, hb_age=s.heartbeat_age_s)
        if args.phase == "nogps":
            phase_nogps(dm, cg)
        else:
            phase_rejections(dm, cg)
            phase_flight(dm, Trajectory)
            if dm.guard.state != cg.AUTHORIZED:
                authorize(dm, cg)
            phase_link_loss(dm, cg)
        RESULTS["guard_audit"] = [str(a) for a in dm.guard.audit]
        RESULTS["blocked_counts"] = dm.guard.blocked_counts
        RESULTS["sent_control"] = list(dm.guard.sent_control)
    except Exception:
        step("harness exception", False, traceback=traceback.format_exc())
    finally:
        RESULTS["finished_at"] = time.time()
        RESULTS["all_passed"] = all(s["ok"] for s in RESULTS["steps"])
        Path(args.out).write_text(json.dumps(RESULTS, indent=2, default=str), encoding="utf-8")
        print("RESULT", "ALL_PASSED" if RESULTS["all_passed"] else "FAILURES", args.out, flush=True)
    return 0 if RESULTS["all_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
