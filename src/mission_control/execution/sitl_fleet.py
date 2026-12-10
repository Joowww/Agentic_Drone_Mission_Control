"""SITL identity of every vehicle of a mission: instance, MAVLink SYSID, TCP endpoint and namespace.

One rule for any fleet size. Drones first, ordered by their number, then rovers:

    instance i  ->  SYSID i + 1,  tcp:5760 + 10 i   (ArduPilot SITL's own port convention, -I i)

With two drones and one rover this is exactly the 2+1 baseline (drone_01 5760, drone_02 5770, rover_01 5780), so
runs recorded before the swarm generalisation keep the same identities. The launcher (start_sitl.sh) and the
coordinator both derive the fleet from the mission manifest with this module, so they cannot disagree.

    python -m mission_control.execution.sitl_fleet <mission_dir>   # one line per vehicle, for start_sitl.sh
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

BASE_PORT = 5760
PORT_STEP = 10
MAX_VEHICLES = 64          # a sanity bound for the port range, not a planning limit

_ID = re.compile(r"(drone|rover)_(\d{2,})")
CLASS = {"drone": "ArduCopter", "rover": "ArduRover"}


def _key(vehicle_id: str) -> tuple[int, int]:
    m = _ID.fullmatch(vehicle_id)
    if not m:
        raise ValueError(f"vehicle id {vehicle_id!r} does not follow drone_NN / rover_NN")
    return (0 if m.group(1) == "drone" else 1, int(m.group(2)))


def sitl_fleet(vehicle_ids) -> dict[str, dict]:
    """{vehicle_id: binding} for the given vehicles (any order, no duplicates)."""
    ids = list(vehicle_ids)
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate vehicle ids")
    if not 0 < len(ids) <= MAX_VEHICLES:
        raise ValueError(f"between 1 and {MAX_VEHICLES} vehicles")
    fleet = {}
    for instance, vid in enumerate(sorted(ids, key=_key)):
        role, number = _ID.fullmatch(vid).groups()
        fleet[vid] = {"vehicle_class": CLASS[role], "sysid": instance + 1, "instance": instance,
                      "namespace": f"{role}{int(number)}", "endpoint": f"tcp:{BASE_PORT + PORT_STEP * instance}"}
    return fleet


def mission_fleet(mission_dir: Path | str) -> dict[str, dict]:
    manifest = json.loads((Path(mission_dir) / "manifest.json").read_bytes())
    return sitl_fleet(v["vehicle_id"] for v in manifest["vehicles"])


def launch_lines(mission_dir: Path | str) -> list[str]:
    """``instance vehicle_id class plan_file`` per vehicle, in instance order (read by start_sitl.sh)."""
    mission_dir = Path(mission_dir)
    manifest = json.loads((mission_dir / "manifest.json").read_bytes())
    plan_of = {v["vehicle_id"]: v["plan"]["path"] for v in manifest["vehicles"]}
    return [f"{b['instance']} {vid} {b['vehicle_class']} {plan_of[vid]}"
            for vid, b in mission_fleet(mission_dir).items()]


if __name__ == "__main__":
    print("\n".join(launch_lines(sys.argv[1])))
