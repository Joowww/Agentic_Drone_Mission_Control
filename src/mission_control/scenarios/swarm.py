"""Swarm scenarios for the supervisor: N drones and one rover on ArduPilot SITL, with routes that change with a seed.

    mission-control swarm --drones 6 --out /tmp/swarm6 [--points-per-drone 2] [--seed 7]

Writes four files next to each other (site, fleet, operating context, supervisor scenario) and prints the
``supervisor plan`` command that uses them. The layout is synthetic, in the same local frame and geographic origin
as the 2+1 SITL scenario (sitl_joint_native_v1), so the homes of the .plan files are valid SITL homes:

* one take-off pad per drone along the south edge, 10 m apart (plan-check asks for >= 5 m between homes);
* ``points_per_drone`` survey points per drone in the north band, ordered west to east, so the supervisor's sector
  split (by x) gives each drone a neighbouring strip; the seed moves every point inside its cell;
* the rover starts where the 2+1 scenario's rover starts and visits three ground points chosen by the seed inside
  the drivable area, with legs <= 5.5 m and a route <= 20 m (the native ArduRover limits of that scenario).

Nothing here is measured: every file says SYNTHETIC. The number of drones has no limit in the planner or in SITL;
SafeFlight (the ground station) shows at most six, and ``plan-check`` / the SafeFlight export say so.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import random
import sys
from pathlib import Path

from mission_control.paths import PROJECT_ROOT as ROOT

TEMPLATE_SITE = "multiagent/fixtures/sitl_joint_native_v1.site.json"
TEMPLATE_CONTEXT = "multiagent/fixtures/sitl_joint_native_v1.context.json"
TEMPLATE_FLEET = "multiagent/fixtures/swarm_fleet_v1.json"
TEMPLATE_SCENARIO = "multiagent/fixtures/supervisor/sitl_joint_native.scenario.json"
EVIDENCE = "multiagent/fixtures/supervisor/capability_evidence.json"

PAD_SPACING_M = 10.0
PAD_Y_M = -20.0
SURVEY_Y_M = (6.0, 20.0)
MARGIN_M = 5.0
ROVER_LEG_M = (3.0, 5.5)
ROVER_POINTS = 3
MAX_DRONES = 63            # SITL port range (mission_control.execution.sitl_fleet), not a planning limit


def _load(rel: str) -> dict:
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def _rel(path: Path) -> str:
    path = path.resolve()
    return str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path)


def _point(pid: str, kind: str, x: float, y: float, **extra) -> dict:
    return {"point_id": pid, "kind": kind, "x_m": round(x, 2), "y_m": round(y, 2), "verification": "SYNTHETIC",
            "uncertainty_m": None, **extra}


def _inside(poly, x, y) -> bool:
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    return min(xs) <= x <= max(xs) and min(ys) <= y <= max(ys)


def rover_route(rng: random.Random, start: tuple[float, float], area) -> list[tuple[float, float]]:
    """Three ground points by a bounded random walk from the rover start, every leg and the whole route in limits."""
    for _ in range(500):
        pts, (x, y) = [], start
        for _ in range(ROVER_POINTS):
            for _ in range(100):
                ang, leg = rng.uniform(0, 2 * math.pi), rng.uniform(*ROVER_LEG_M)
                nx, ny = x + leg * math.cos(ang), y + leg * math.sin(ang)
                if _inside(area, nx, ny) and all(math.dist((nx, ny), p) >= 2.0 for p in pts + [start]):
                    break
            else:
                break
            pts.append((nx, ny))
            x, y = nx, ny
        if len(pts) == ROVER_POINTS:
            return pts
    raise ValueError("no rover route fits the drivable area")


def build(drones: int, *, points_per_drone: int = 2, seed: int = 0, out_dir: Path) -> dict[str, dict]:
    if not 1 <= drones <= MAX_DRONES:
        raise ValueError(f"between 1 and {MAX_DRONES} drones")
    if points_per_drone < 1:
        raise ValueError("at least one survey point per drone")
    rng = random.Random(seed)
    tag = f"swarm_{drones}d_s{seed}"
    site, context, fleet, scenario = (_load(TEMPLATE_SITE), _load(TEMPLATE_CONTEXT), _load(TEMPLATE_FLEET),
                                      _load(TEMPLATE_SCENARIO))

    # --- site: pads, survey points, the rover as in the 2+1 scenario
    span = PAD_SPACING_M * (drones - 1)
    half_x = max(25.0, span / 2 + MARGIN_M + 5.0)
    half_y = 25.0
    site = copy.deepcopy(site)
    site.update(site_id=tag, name=f"Synthetic swarm area: {drones} drones + rover (seed {seed})")
    site["provenance"] = {"kind": "SYNTHETIC", "source": f"mission_control.scenarios.swarm (seed {seed})",
                          "notes": "Generated layout in the frame and origin of sitl_joint_native_v1. Declarations, "
                                   "not a survey."}
    site["operation_perimeter"]["polygon"] = [[-half_x, -half_y], [half_x, -half_y], [half_x, half_y], [-half_x, half_y]]
    rover_start = next(p for p in site["points"] if p["point_id"] == "ROVER_START")
    area = site["rover_drivable_area"]["polygon"]
    points = [p for p in site["points"] if p["kind"] in ("reference", "rover_start")]
    pads = []
    for i in range(drones):
        x = -span / 2 + PAD_SPACING_M * i
        zid = f"PAD_{i + 1}"
        pads.append({"zone_id": zid, "polygon": [[x - 2, PAD_Y_M - 2], [x + 2, PAD_Y_M - 2], [x + 2, PAD_Y_M + 2],
                                                 [x - 2, PAD_Y_M + 2]],
                     "verification": "SYNTHETIC", "uncertainty_m": None, "description": f"drone pad {i + 1}"})
        points.append(_point(f"TAKEOFF_{i + 1}", "planned_takeoff", x, PAD_Y_M, zone_id=zid))
    site["takeoff_landing_zones"] = pads
    n_survey = drones * points_per_drone
    width = 2 * (half_x - MARGIN_M)
    cell = width / n_survey
    survey = []
    for j in range(n_survey):
        x = -half_x + MARGIN_M + cell * (j + 0.5) + rng.uniform(-0.3, 0.3) * cell
        y = rng.uniform(*SURVEY_Y_M)
        pid = f"POI_A{j + 1}"
        survey.append(pid)
        points.append(_point(pid, "poi", x, y))
    ground = []
    for k, (x, y) in enumerate(rover_route(rng, (rover_start["x_m"], rover_start["y_m"]), area), 1):
        pid = f"GP_N{k}"
        ground.append(pid)
        points.append(_point(pid, "poi", x, y))
    site["points"] = points

    # --- fleet: N copies of the SITL multirotor, the SITL rover
    template_drone = next(v for v in fleet["vehicles"] if v["vehicle_id"] == "drone_01")
    template_rover = next(v for v in fleet["vehicles"] if v["vehicle_id"] == "rover_01")
    vehicles = []
    for i in range(drones):
        vid = f"drone_{i + 1:02d}"
        vehicles.append({**copy.deepcopy(template_drone), "vehicle_id": vid, "sim_binding": vid})
    vehicles.append(copy.deepcopy(template_rover))
    fleet = {**fleet, "fleet_id": tag, "provenance": f"{drones} copies of the SITL ArduCopter profile of drone_01 and "
                                                     "the SITL ArduRover rover_01 (SYNTHETIC)", "vehicles": vehicles}

    # --- operating context and scenario
    paths = {k: out_dir / f"{tag}.{k}.json" for k in ("site", "fleet", "context", "scenario")}
    template_profile = context["drones"][0]
    context = {**context, "context_id": tag, "site_path": _rel(paths["site"]), "fleet_path": _rel(paths["fleet"]),
               "drones": [{**template_profile, "vehicle_id": f"drone_{i + 1:02d}", "takeoff_point": f"TAKEOFF_{i + 1}"}
                          for i in range(drones)]}
    scenario = {**scenario, "scenario_id": tag,
                "description": (f"{drones} ArduCopter and one ArduRover on ArduPilot SITL (native physics), "
                                f"{points_per_drone} survey points per drone, layout from seed {seed}. "
                                "Synthetic declarations."),
                "context_path": _rel(paths["context"]), "evidence_path": EVIDENCE,
                "parcel": {"parcel_id": f"SWARM_AREA_{drones}", "aerial_survey_points": survey,
                           "ground_visit_points": ground}}
    return {paths["site"].name: site, paths["fleet"].name: fleet, paths["context"].name: context,
            paths["scenario"].name: scenario}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mission-control swarm", description=__doc__.split("\n\n")[0])
    ap.add_argument("--drones", type=int, required=True)
    ap.add_argument("--points-per-drone", type=int, default=2)
    ap.add_argument("--seed", type=int, default=0, help="changes where the survey and ground points fall")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    files = build(a.drones, points_per_drone=a.points_per_drone, seed=a.seed, out_dir=a.out)
    for name, doc in files.items():
        (a.out / name).write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    scenario = next(a.out / n for n in files if n.endswith(".scenario.json"))
    print(f"escenario: {scenario}")
    print(f"planificar: mission-control supervisor plan --scenario {scenario} --out <carpeta> --text "
          f"\"Revisa la zona amb {a.drones} drons i que el rover visiti els tres punts terrestres.\"")
    if a.drones > 6:
        print("avís: SafeFlight mostra com a màxim 6 drons; aquesta missió només es pot fer en simulació")
    return 0


if __name__ == "__main__":
    sys.exit(main())
