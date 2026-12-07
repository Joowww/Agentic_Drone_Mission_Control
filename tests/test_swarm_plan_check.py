"""Offline swarm check of .plan files (mission_control.safety.swarm_plan_check)."""
import copy
import json
import math
from pathlib import Path

from mission_control.safety import swarm_plan_check as spc

ROOT = Path(__file__).resolve().parents[1]
ORIGIN = (41.0, 2.0)   # test coordinate far from the SITL default; not a real site


def geo(x, y, origin=ORIGIN):
    return origin[0] + y / spc.M_PER_DEG, origin[1] + x / (spc.M_PER_DEG * math.cos(math.radians(origin[0])))


def write_plan(path, home_xy, wps, *, alt=5.0, origin=ORIGIN, fence=None, land=True, speed=2.0):
    hl = geo(*home_xy, origin=origin)
    items = [{"type": "SimpleItem", "command": 22, "frame": 3, "params": [0, 0, 0, None, hl[0], hl[1], alt]}]
    if speed:
        items.append({"type": "SimpleItem", "command": 178, "frame": 2, "params": [1, speed, 0, 0, 0, 0, 0]})
    for x, y in wps:
        lat, lon = geo(x, y, origin=origin)
        items.append({"type": "SimpleItem", "command": 16, "frame": 3, "params": [0, 0, 0, None, lat, lon, alt]})
    if land:
        items.append({"type": "SimpleItem", "command": 21, "frame": 3, "params": [0, 0, 0, None, hl[0], hl[1], 0]})
    doc = {"fileType": "Plan", "version": 1, "groundStation": "QGroundControl",
           "mission": {"version": 2, "firmwareType": 3, "vehicleType": 2, "cruiseSpeed": 5, "hoverSpeed": 5,
                       "plannedHomePosition": [hl[0], hl[1], 10.0], "items": items},
           "geoFence": fence or {"circles": [], "polygons": [], "version": 2}, "rallyPoints": {"points": [], "version": 2}}
    path.write_text(json.dumps(doc))
    return path


def status(rep, check):
    return [c["status"] for c in rep["checks"] if c["check"].startswith(check)]


def test_two_separated_plans_pass_except_the_missing_geofence(tmp_path):
    a = write_plan(tmp_path / "a.plan", (-8, 0), [(-8, 10), (-4, 20)])
    b = write_plan(tmp_path / "b.plan", (8, 0), [(8, 10), (4, 20)])
    rep = spc.run([a, b], cage=(33, 72, 15))
    assert status(rep, "georreferenciado") == ["PASS", "PASS"]
    assert status(rep, "geovalla") == ["WARN", "WARN"]
    assert status(rep, "homes separados") == ["PASS"] and status(rep, "rutas separadas") == ["PASS"]
    assert status(rep, "huella cabe") == ["PASS"]
    assert rep["verdict"] == "REVIEW_REQUIRED"   # never "safe": the warning stays visible


def test_plans_at_the_sitl_default_site_are_not_real_swarm_plans(tmp_path):
    a = write_plan(tmp_path / "a.plan", (-8, 0), [(-8, 10)], origin=spc.SITL_DEFAULT)
    b = write_plan(tmp_path / "b.plan", (8, 0), [(8, 10)], origin=spc.SITL_DEFAULT)
    rep = spc.run([a, b])
    assert status(rep, "georreferenciado") == ["FAIL", "FAIL"] and rep["verdict"] == "NOT_FIT_FOR_REAL_SWARM"


def test_close_homes_fail_and_crossing_routes_need_sequencing(tmp_path):
    a = write_plan(tmp_path / "a.plan", (0, 0), [(10, 10)])
    b = write_plan(tmp_path / "b.plan", (2, 0), [(-10, 10)])
    rep = spc.run([a, b])
    assert status(rep, "homes separados") == ["FAIL"]
    assert status(rep, "rutas separadas") == ["REQUIRES_SEQUENCING"]


def test_per_plan_structure_errors(tmp_path):
    p = write_plan(tmp_path / "a.plan", (0, 0), [(0, 10)], alt=0.5, land=False, speed=None)
    rep = spc.run([p])
    assert status(rep, "termina con LAND") == ["FAIL"] and status(rep, "altitud de vuelo") == ["FAIL"]
    assert status(rep, "velocidad fijada") == ["WARN"]
    assert status(rep, "comprobaciones de enjambre") == ["NOT_CHECKABLE"]


def test_a_footprint_wider_than_the_cage_fails_the_dimension_check(tmp_path):
    a = write_plan(tmp_path / "a.plan", (-15, -15), [(-15, 15)])
    b = write_plan(tmp_path / "b.plan", (15, -15), [(15, 15)])
    assert status(spc.run([a, b], cage=(33, 72, 15)), "huella cabe") == ["FAIL"]   # 30 m + 2 x 3 m > 33 m
    assert status(spc.run([a, b], cage=(40, 72, 15)), "huella cabe") == ["PASS"]


def _measured_site():
    site = json.loads((ROOT / "missions/sites/dronelab.template.site.json").read_text())
    site = copy.deepcopy(site)
    site["status"] = "MEASURED_UNVERIFIED"
    site["geo_reference"].update(latitude=ORIGIN[0], longitude=ORIGIN[1])
    site["local_frame"]["y_axis_bearing_deg"] = 0.0
    site["vertical_limits"]["max_altitude_m"] = 15.0
    site["operation_perimeter"]["polygon"] = [[-16, -5], [16, -5], [16, 60], [-16, 60]]
    site["exclusions"] = [dict(site["exclusions"][0], polygon=[[-2, 30], [2, 30], [2, 34], [-2, 34]])]
    site["takeoff_landing_zones"] = [dict(site["takeoff_landing_zones"][0], polygon=[[-12, -4], [12, -4], [12, 4], [-12, 4]])]
    return site


def test_measured_site_containment_ceiling_and_exclusions(tmp_path):
    a = write_plan(tmp_path / "a.plan", (-8, 0), [(-8, 20)])
    b = write_plan(tmp_path / "b.plan", (8, 0), [(8, 20)])
    rep = spc.run([a, b], site=_measured_site())
    assert status(rep, "emplazamiento medido") == ["WARN"]   # measured but not verified
    assert status(rep, "home dentro") == ["PASS", "PASS"] and status(rep, "ruta dentro") == ["PASS", "PASS"]
    assert status(rep, "fuera de la exclusión") == ["PASS", "PASS"] and status(rep, "bajo el techo") == ["PASS", "PASS"]
    c = write_plan(tmp_path / "c.plan", (-8, 0), [(0, 32)], alt=14)   # through the obstacle, too high
    d = write_plan(tmp_path / "d.plan", (8, 0), [(15, 20)])           # 1 m from the edge
    rep = spc.run([c, d], site=_measured_site())
    assert "FAIL" in status(rep, "fuera de la exclusión") and status(rep, "bajo el techo")[0] == "FAIL"
    assert status(rep, "ruta dentro")[1] == "FAIL"


def test_the_template_site_is_not_checkable(tmp_path):
    a = write_plan(tmp_path / "a.plan", (-8, 0), [(-8, 20)])
    site = json.loads((ROOT / "missions/sites/dronelab.template.site.json").read_text())
    rep = spc.run([a], site=site)
    assert status(rep, "emplazamiento medido") == ["NOT_CHECKABLE"]
    assert rep["verdict"] != "CHECKS_PASSED"
