"""Run a supervisor mission on the isolated multi-vehicle SITL (REAL_SITL adapter). Executed INSIDE the SITL container.

    python3 -B -m mission_control.interfaces.cli.sitl_run --mission /mission --out /out --operator ID \\
        --approve "APPROVE SITL <mission_id>" --execution-id EXE-... [--vehicles drone_01,drone_02,rover_01]
        [--parallel-drones] [--simulator native|gazebo]
        [--fault-gcs-silence drone_01:2]   (experiment only)

--simulator gazebo: the autopilots are the ones the Gazebo fleet profile launched (same identity rule). The coordinator
uses their second TCP port (the launch's MAVProxy holds the first), writes the plan's speed setpoint and FS_GCS_ENABLE
as the native launcher does, and waits on the autopilots' own clock because Gazebo runs slower than real time.

Refuses to start unless: the container has no network interface other than loopback, the operator typed the exact
approval statement for this mission, every vehicle passes the adapter admission (live observations: identity, SITL
provenance, pre-arm) and each vehicle has an operator approval record for THIS execution ID in <mission>/approvals
(approval.OPERATIONAL; test fixtures are refused for REAL_SITL). Vehicles without one stay REFUSED / BLOCKED.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

from mission_control.execution import coordinator as mv
from mission_control.execution.sitl_fleet import mission_fleet
from mission_control.execution.backends.mavlink_sitl import AdapterRefused, MavlinkSitlAdapter
from mission_control.execution.backends import sitl_parameters

# Per simulator: autopilot serial port, vehicle clock and the slowest real-time factor accepted.
SIMULATORS = {"native": {"serial": 0, "clock": "wall", "min_rtf": 1.0},
              "gazebo": {"serial": 1, "clock": "autopilot", "min_rtf": 0.03}}


def network_isolated() -> tuple[bool, list[str]]:
    interfaces = sorted(os.listdir("/sys/class/net")) if os.path.isdir("/sys/class/net") else []
    return interfaces == ["lo"], interfaces


def gcs_silence_hook(step: int):
    def hook(vehicle, index):
        if index + 1 == step and vehicle.send_heartbeat:
            vehicle.send_heartbeat = False          # telemetry keeps being read; only the GCS heartbeat stops
            vehicle.log("FAULT_INJECTED", fault="GCS_HEARTBEAT_SILENCE", step=step)
    return hook


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mission", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--operator", required=True)
    ap.add_argument("--approve", required=True, help='exact statement: "APPROVE SITL <mission_id>"')
    ap.add_argument("--execution-id", required=True,
                    help="EXE-... chosen before approving: every operator approval record names it as its session")
    ap.add_argument("--vehicles", default="drone_01,drone_02,rover_01")
    ap.add_argument("--parallel-drones", action="store_true")
    ap.add_argument("--simulator", choices=sorted(SIMULATORS), default="native")
    ap.add_argument("--rover-profile", choices=("ACCREDITED_GAZEBO", "SITL_NATIVE"), default="SITL_NATIVE",
                    help="validation profile of the rover plan for THIS executor (ArduRover native GUIDED in SITL)")
    ap.add_argument("--fault-gcs-silence", action="append", default=[], metavar="VEHICLE:STEP",
                    help="EXPERIMENT: from plan step STEP (1-based) the supervisor stops its GCS heartbeat to VEHICLE "
                         "but keeps reading telemetry (tests the autopilot's own GCS failsafe). Recorded in run.json.")
    args = ap.parse_args(argv)
    mission = Path(args.mission)
    man = json.loads((mission / "manifest.json").read_bytes())
    isolated, interfaces = network_isolated()
    if not isolated:
        print(json.dumps({"status": "REFUSED", "reason": f"network interfaces {interfaces}: SITL must run without network"}))
        return 3
    if args.approve.strip() != f"APPROVE SITL {man['mission_id']}":
        print(json.dumps({"status": "REFUSED", "reason": "approval statement does not name this mission"}))
        return 3
    execution_id = args.execution_id
    wanted = [v.strip() for v in args.vehicles.split(",") if v.strip()]
    # Operator approval records (mission-control supervisor approve --mode OPERATIONAL --session <execution_id>).
    # The coordinator checks them in OPERATIONAL mode because the backend is REAL_SITL: a TEST_FIXTURE record or a
    # legacy offline fixture is refused there. Nothing is synthesised here.
    approvals = {}
    for v in man["vehicles"]:
        path = mission / "approvals" / f"{v['vehicle_id']}.approval.json"
        if v["vehicle_id"] in wanted and path.exists():
            approvals[v["vehicle_id"]] = json.loads(path.read_bytes())
    faults = {}
    for spec in args.fault_gcs_silence:
        vid, step = spec.split(":")
        faults[vid] = int(step)
    sim = SIMULATORS[args.simulator]
    fleet = mission_fleet(mission, serial=sim["serial"])
    parameters = {}
    if args.simulator != "native":
        # only for the approved vehicles: the others are never touched
        try:
            for vid, values in sitl_parameters.mission_parameters(mission, fleet).items():
                if vid in approvals:
                    parameters[vid] = sitl_parameters.write_parameters(fleet[vid], values)
        except AdapterRefused as exc:
            print(json.dumps({"status": "REFUSED", "reason": f"autopilot parameters: {exc}"}))
            return 3
    adapter = MavlinkSitlAdapter(Path(args.out) / "telemetry", hooks={vid: gcs_silence_hook(step)
                                                                      for vid, step in faults.items()},
                                 clock=sim["clock"], min_rtf=sim["min_rtf"])
    out = mv.run_mission(mission, adapter, approvals, execution_id=execution_id, out_root=Path(args.out) / "runs",
                         fleet=fleet, parallel_drones=args.parallel_drones, rover_profile=args.rover_profile,
                         sitl_serial=sim["serial"])
    out["simulator"] = {"name": args.simulator, **sim, "parameters_written": parameters}
    if args.simulator == "gazebo":
        out["simulator"]["note"] = ("the launch's MAVProxy also sends GCS heartbeats, so FS_GCS does not trigger if "
                                    "this coordinator stops; the coordinator's own link checks still apply")
    out["isolation"] = {"network_interfaces": interfaces, "endpoints": {k: v["endpoint"] for k, v in fleet.items()}}
    out["approved_vehicles"] = sorted(approvals)
    out["fault_injection"] = {vid: {"kind": "GCS_HEARTBEAT_SILENCE", "from_step": step} for vid, step in faults.items()}
    Path(out["run_dir"], "run.json").write_text(json.dumps(out, indent=2, default=str) + "\n")
    summary = {"execution_id": execution_id, "mission_id": man["mission_id"], "global": out["global"],
               "vehicles": {k: {"status": v["status"], "failure": (v.get("result") or {}).get("failure")}
                            for k, v in out["vehicles"].items()}, "run_dir": out["run_dir"]}
    print(json.dumps(summary, indent=2))
    return 0 if out["global"] in ("COMPLETED",) else 1


if __name__ == "__main__":
    sys.exit(main())
