import io
import json
import math

import pytest

from mission_control.domain.qgc import plan_export as qgc
from mission_control.planner import export, geocode, mission as pm, patterns, separation, store

PLACE = {"name": "Parc Agrari", "lat": 41.3172, "lon": 2.0632}


def drone(vid, home, tasks, **extra):
    return {"id": vid, "kind": "drone", "home": home, "speed_mps": 3, "tasks": tasks, **extra}


def mixed():
    return {"name": "mixta", "place": PLACE, "vehicles": [
        drone("drone_01", [41.3159, 2.0625], [
            {"type": "goto", "point": [41.3164, 2.0615], "alt_m": 10},
            {"type": "inspect", "pattern": "sweep", "center": [41.3180, 2.0628], "width_m": 60, "length_m": 40,
             "alt_m": 10, "overlap": 0.6}]),
        drone("drone_02", [41.3159, 2.0640], [{"type": "orbit", "center": [41.3177, 2.0647], "radius_m": 25,
                                              "alt_m": 12}]),
        {"id": "rover_01", "kind": "rover", "home": [41.3158, 2.0631], "speed_mps": 0.5,
         "tasks": [{"type": "ground", "points": [[41.3161, 2.0629], [41.3166, 2.0633]]}]}]}


def crossing():
    return {"place": PLACE, "vehicles": [
        drone("a", [41.3159, 2.0625], [{"type": "goto", "point": [41.3185, 2.0640], "alt_m": 10}]),
        drone("b", [41.3159, 2.0640], [{"type": "goto", "point": [41.3185, 2.0625], "alt_m": 10}])]}



def test_a_mission_without_a_site_is_a_dronelab_one_and_warns_above_ten_metres():
    warnings = pm.summary(mixed())["drone_02"]["warnings"]
    assert any("DroneLab" in w for w in warnings)


def test_an_open_field_warns_only_above_its_declared_ceiling():
    m = mixed() | {"site": {"kind": "field", "ceiling_m": 60}}
    assert not any(pm.summary(m)[v]["warnings"] for v in ("drone_01", "drone_02"))
    m["site"]["ceiling_m"] = 11
    assert any("11 m declarado" in w for w in pm.summary(m)["drone_02"]["warnings"])


@pytest.mark.parametrize("site", [{"kind": "field"}, {"kind": "field", "ceiling_m": 121},
                                  {"kind": "field", "ceiling_m": 0}, {"kind": "moon"}, "field"])
def test_a_site_must_be_dronelab_or_a_field_with_a_ceiling_up_to_120_m(site):
    with pytest.raises(ValueError):
        pm.validate(mixed() | {"site": site})

def test_the_pass_spacing_follows_the_camera_footprint_and_the_overlap():
    assert patterns.ground_width(10) == pytest.approx(14.0, abs=0.05)
    assert patterns.pass_spacing(10, 0.6) == pytest.approx(5.6, abs=0.05)


def test_a_sweep_covers_the_area_with_passes_that_alternate():
    points = patterns.sweep(0, 0, 60, 40, 0, 5.6)
    assert len(points) == 2 * math.ceil(60 / 5.6)
    assert all(abs(x) <= 30 and abs(y) <= 20 for x, y in points)
    assert points[0][1] == -20 and points[1][1] == 20 and points[2][1] == 20


def test_a_turned_sweep_keeps_its_size():
    flat, turned = patterns.sweep(0, 0, 60, 40, 0, 5.6), patterns.sweep(0, 0, 60, 40, 30, 5.6)
    assert math.dist(flat[0], flat[1]) == pytest.approx(math.dist(turned[0], turned[1]))


def test_an_orbit_closes_on_itself_at_the_radius():
    points = patterns.orbit(5, 5, 25)
    assert points[0] == pytest.approx(points[-1])
    assert all(math.dist(p, (5, 5)) == pytest.approx(25) for p in points)


def test_crosshatch_and_spiral_stay_inside_the_area():
    for pattern in (patterns.crosshatch, patterns.spiral):
        assert all(abs(x) <= 30.01 and abs(y) <= 30.01 for x, y in pattern(0, 0, 60, 60, 0, 5.6))


def test_a_corridor_runs_along_its_line():
    points = patterns.corridor((0, 0), (0, 100), 10, 5)
    assert {round(y) for _, y in points} == {0, 100}


def test_a_mixed_mission_gives_a_route_for_each_vehicle():
    summary = pm.summary(mixed())
    assert set(summary) == {"drone_01", "drone_02", "rover_01"}
    assert summary["drone_01"]["flight_s"] > 0 and summary["rover_01"]["max_alt_m"] == 0


def test_flying_above_the_real_drone_ceiling_warns_but_does_not_block():
    summary = pm.summary(mixed())
    assert summary["drone_02"]["warnings"] and not summary["drone_01"]["warnings"]


def test_a_mission_longer_than_the_battery_warns():
    m = mixed()
    m["vehicles"][0]["endurance_min"] = 1
    assert any("batería" in w for w in pm.summary(m)["drone_01"]["warnings"])


@pytest.mark.parametrize("change, error", [
    (lambda m: m["vehicles"][0]["tasks"][0].update(alt_m=150), "alt_m"),
    (lambda m: m["vehicles"][0]["tasks"][1].update(pattern="zigzag"), "pattern"),
    (lambda m: m["vehicles"][1].update(id="drone_01"), "repeated"),
    (lambda m: m["vehicles"][2]["tasks"].append({"type": "goto", "point": [41.3, 2.06], "alt_m": 5}), "rover"),
    (lambda m: m["vehicles"][0].update(tasks=[]), "no tasks"),
])
def test_a_wrong_mission_is_refused_not_repaired(change, error):
    m = mixed()
    change(m)
    with pytest.raises(ValueError, match=error):
        pm.validate(m)


def test_splitting_an_inspection_keeps_the_whole_width():
    task = mixed()["vehicles"][0]["tasks"][1]
    parts = pm.split_inspection(task, 3)
    assert [p["width_m"] for p in parts] == [20, 20, 20]
    assert parts[0]["center"][1] < parts[2]["center"][1]


def test_routes_that_never_meet_are_clear():
    result = separation.check(mixed())
    assert result["conflicts"] == [] and result["suggestion"] is None


def test_two_drones_at_the_same_place_and_moment_are_a_conflict_with_a_start_delay_that_clears_it():
    result = separation.check(crossing())
    assert result["conflicts"] and result["crossings"]
    suggestion = result["suggestion"]
    m = crossing()
    m["vehicles"][1]["start_delay_s"] = suggestion["start_delay_s"]
    assert separation.check(m)["conflicts"] == []


def test_crossing_lines_at_different_heights_are_not_a_conflict():
    m = crossing()
    m["vehicles"][1]["tasks"][0]["alt_m"] = 20
    assert separation.check(m)["conflicts"] == []


def test_every_exported_drone_item_passes_the_arducopter_profile_check():
    files = export.plans(mixed())
    assert set(files) == {"drone_01.plan", "drone_02.plan", "rover_01.plan"}
    plan = json.loads(files["drone_01.plan"])
    items = plan["mission"]["items"]
    assert [i["command"] for i in items[:2]] == [qgc.MAV_CMD_NAV_TAKEOFF, qgc.MAV_CMD_DO_CHANGE_SPEED]
    assert items[-1]["command"] == qgc.MAV_CMD_NAV_LAND
    assert items[-1]["params"][4:6] == [41.3159, 2.0625]
    assert all(not qgc.check_mavlink_item(i) for i in items)
    assert plan["mission"]["plannedHomePosition"][:2] == [41.3159, 2.0625]


def test_a_drone_that_does_not_return_lands_at_its_last_point():
    m = crossing()
    m["vehicles"][0]["return_home"] = False
    items = json.loads(export.plans(m)["a.plan"])["mission"]["items"]
    assert items[-1]["params"][4:6] == pytest.approx([41.3185, 2.0640])


def test_landing_points_go_into_every_drone_plan_as_rally_points_at_its_highest_height():
    m = mixed()
    m["landing"] = [[41.3170, 2.0610], [41.3150, 2.0650]]
    files = {name: json.loads(text) for name, text in export.plans(m).items()}
    assert files["drone_01.plan"]["rallyPoints"]["points"] == [[41.317, 2.061, 10], [41.315, 2.065, 10]]
    assert files["drone_02.plan"]["rallyPoints"]["points"][0] == [41.317, 2.061, 12]
    assert files["rover_01.plan"]["rallyPoints"]["points"] == []


def test_a_mission_without_landing_points_exports_none():
    files = export.plans(mixed())
    assert json.loads(files["drone_01.plan"])["rallyPoints"] == {"points": [], "version": 2}


@pytest.mark.parametrize("landing", [[[41.3, 2.06]] * 9, [[41.3]], "A"])
def test_wrong_landing_points_are_refused(landing):
    m = mixed()
    m["landing"] = landing
    with pytest.raises(ValueError, match="landing point"):
        pm.validate(m)


def test_a_landing_point_too_far_from_every_drone_route_is_refused():
    m = mixed()
    m["landing"] = [[41.3170, 2.0610], [41.3500, 2.0630]]
    with pytest.raises(ValueError, match="H2 está a 3.5 km de la ruta de los drones; el máximo es 1 km"):
        pm.validate(m)


def test_the_distance_counts_from_the_middle_of_a_leg_not_only_its_ends():
    m = crossing()
    middle = [41.3172, 2.06325]
    assert pm.landing_distance_m(m, middle, m["vehicles"]) < 1.0
    assert pm.landing_distance_m(m, middle, []) == 0.0


def test_the_landing_limit_is_one_constant(monkeypatch):
    m = mixed()
    m["landing"] = [[41.3170, 2.0610]]
    pm.validate(m)
    monkeypatch.setattr(pm, "LANDING_MAX_FROM_ROUTE_M", 5.0)
    with pytest.raises(ValueError, match="el máximo es 5 m"):
        pm.validate(m)


def test_typed_coordinates_need_no_internet():
    def offline(*_a, **_k):
        raise OSError("no network")
    assert geocode.search("41.3172, 2.0632", opener=offline)[0]["lat"] == 41.3172
    with pytest.raises(OSError):
        geocode.search("Sant Boi", opener=offline)


def test_a_place_search_sends_only_the_text_and_reads_the_results():
    seen = {}

    def fake(request, timeout):
        seen["url"], seen["agent"] = request.full_url, request.get_header("User-agent")
        return io.BytesIO(json.dumps([{"name": "Allende", "display_name": "Allende, Nuevo León, México",
                                       "lat": "25.28", "lon": "-100.02"}]).encode())
    found = geocode.search("Allende", opener=fake)
    assert found == [{"name": "Allende", "detail": "Nuevo León, México", "lat": 25.28, "lon": -100.02}]
    assert "q=Allende" in seen["url"] and seen["agent"] == geocode.AGENT


def test_saving_again_keeps_the_earlier_version(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "ROOT", tmp_path)
    mid, first = store.save(mixed())
    changed = mixed()
    changed["vehicles"][0]["tasks"].append({"type": "goto", "point": [41.3170, 2.0620], "alt_m": 8})
    _, second = store.save(changed, mid)
    assert (first, second) == (1, 2)
    assert len(store.load(mid, 1)[0]["vehicles"][0]["tasks"]) == 2
    assert len(store.load(mid)[0]["vehicles"][0]["tasks"]) == 3
    folder, files = store.write_plans(mid, 2)
    assert sorted(p.name for p in folder.iterdir()) == sorted(files)
    assert store.listing()[0]["id"] == mid


# ------------------------------------------------------------------ requests in words
from mission_control.planner import agents  # noqa: E402


def marked():
    m = mixed()
    m["marks"] = {"A": [41.3164, 2.0615], "B": [41.3170, 2.0615], "C": [41.3180, 2.0628], "D": [41.3177, 2.0647],
                  "1": [41.3161, 2.0629], "2": [41.3166, 2.0633]}
    return m


class Reply:
    def __init__(self, text):
        self.text = text


class FakeClient:
    def __init__(self, reply):
        self.reply = reply
        self.messages = None

    def complete(self, messages, purpose):
        self.messages = messages
        return Reply(json.dumps(self.reply)), {"provider": "ollama-local", "model": "qwen"}


def test_a_reply_with_marked_points_becomes_routes():
    reply = {"vehicles": [{"id": "drone_01", "tasks": [
        {"type": "goto", "at": "A", "alt_m": 10}, {"type": "goto", "at": "B", "alt_m": 10},
        {"type": "inspect", "at": "C", "pattern": "sweep", "width_m": 60, "length_m": 40, "alt_m": 10}]},
        {"id": "drone_02", "tasks": [{"type": "orbit", "at": "D", "radius_m": 25, "alt_m": 12}]},
        {"id": "rover_01", "tasks": [{"type": "ground", "at": ["1", "2"]}]}], "questions": []}
    client = FakeClient(reply)
    new, steps, questions = agents.interpret("dron 1 por A y B e inspección en C", marked(), client)
    assert [t["type"] for t in new["vehicles"][0]["tasks"]] == ["goto", "goto", "inspect"]
    assert new["vehicles"][0]["tasks"][2]["center"] == [41.3180, 2.0628]
    assert [s["title"] for s in steps][:2] == ["Petición", "Supervisor"] and steps[-1]["title"] == "Aprobación"
    assert "puntos_marcados" in client.messages[1]["content"]


def test_the_model_can_turn_a_marked_point_into_a_landing_point():
    reply = {"vehicles": [{"id": "drone_01", "tasks": [{"type": "goto", "at": "A", "alt_m": 10}]}],
             "landing": ["B"]}
    notes = []
    new = agents.apply(reply, marked(), notes)
    assert new["landing"] == [marked()["marks"]["B"]]
    assert "punto de aterrizaje en B" in notes
    with pytest.raises(ValueError, match="no está marcado"):
        agents.apply(reply | {"landing": ["Z"]}, marked())


def test_the_validation_step_says_whether_there_are_landing_points():
    m = mixed()
    assert "sin puntos de aterrizaje" in agents.steps("x", m)[-2]["detail"]
    m["landing"] = [[41.3170, 2.0610]]
    assert "1 puntos de aterrizaje" in agents.steps("x", m)[-2]["detail"]


def test_a_point_that_is_not_marked_is_refused_not_invented():
    with pytest.raises(ValueError, match="no está marcado"):
        agents.apply({"vehicles": [{"id": "drone_01", "tasks": [{"type": "goto", "at": "Z", "alt_m": 10}]}]}, marked())


def test_a_new_drone_starts_next_to_the_others_and_the_given_mission_is_not_changed():
    before = marked()
    new = agents.apply({"vehicles": [{"id": "drone_03", "tasks": [{"type": "goto", "at": "A", "alt_m": 10}]}]}, before)
    assert len(new["vehicles"]) == 4 and len(before["vehicles"]) == 3
    assert new["vehicles"][-1]["home"][1] > new["vehicles"][1]["home"][1]


def test_the_validation_step_reports_a_conflict_and_its_fix():
    detail = agents.steps("", crossing())[-2]["detail"]
    assert "coinciden" in detail and "más tarde" in detail


def test_a_missing_height_takes_another_task_height_and_is_reported():
    notes = []
    new = agents.apply({"vehicles": [{"id": "drone__1", "tasks": [
        {"type": "goto", "at": "A"},
        {"type": "orbit", "at": "D", "radius_m": 20, "alt_m": 15}]}]}, marked(), notes)
    assert new["vehicles"][0]["tasks"][0]["alt_m"] == 15
    assert notes and "15 m" in notes[0]



def empty_mission():
    return {"name": "", "place": PLACE, "marks": {}, "vehicles": [], "landing": []}


def test_a_reply_without_tasks_keeps_the_mission_and_passes_on_the_model_questions():
    before = empty_mission()
    client = FakeClient({"vehicles": [], "questions": ["¿Sobre qué punto hago el barrido?"]})
    new, steps, questions = agents.interpret("escanea el pueblo", before, client)
    assert new == before and steps is None
    assert questions == ["¿Sobre qué punto hago el barrido?"]
    new, steps, questions = agents.interpret("hola", before, FakeClient({"vehicles": []}))
    assert steps is None and "ninguna tarea" in questions[0]


def test_the_place_is_a_point_a_new_drone_is_created_and_a_missing_size_is_reported():
    notes = []
    reply = {"vehicles": [{"id": "drone_01", "tasks": [{"type": "inspect", "at": "LUGAR", "alt_m": 20}]}]}
    new = agents.apply(reply, empty_mission(), notes)
    task = new["vehicles"][0]["tasks"][0]
    assert task["center"] == [PLACE["lat"], PLACE["lon"]] and task["pattern"] == "sweep"
    assert task["label"] == PLACE["name"]
    assert task["width_m"] == task["length_m"] == agents.DEFAULT_AREA_M
    assert any("sin tamaño" in n for n in notes)
    assert new["vehicles"][0]["home"][0] < PLACE["lat"]


def test_the_model_is_told_about_the_place_point_but_a_mark_with_that_name_wins():
    client = FakeClient({"vehicles": []})
    agents.interpret("x", empty_mission(), client)
    assert '"LUGAR"' in client.messages[1]["content"]
    m = marked() | {"marks": {"LUGAR": [41.3170, 2.0615]}}
    new = agents.apply({"vehicles": [{"id": "drone_01", "tasks": [{"type": "goto", "at": "LUGAR", "alt_m": 10}]}]}, m)
    assert new["vehicles"][0]["tasks"][0]["point"] == [41.3170, 2.0615]


# ------------------------------------------------------------------ console
from mission_control.interfaces.web import console as console_mod  # noqa: E402


def test_the_console_check_returns_routes_times_and_separation():
    out = console_mod.Console.planner_check(mixed())
    assert out["ok"] and set(out["routes"]) == {"drone_01", "drone_02", "rover_01"}
    assert len(out["routes"]["drone_01"]) == len(out["times"]["drone_01"])
    assert out["steps"][-1]["title"] == "Aprobación"


def test_the_console_check_explains_a_wrong_mission_instead_of_failing():
    m = mixed()
    m["vehicles"][0]["tasks"][0]["alt_m"] = 500
    out = console_mod.Console.planner_check(m)
    assert not out["ok"] and "alt_m" in out["error"]


def test_the_console_refuses_to_export_vehicles_that_meet(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "ROOT", tmp_path)
    with pytest.raises(console_mod.ConsoleError, match="a la vez"):
        console_mod.Console.planner_save(crossing())
    out = console_mod.Console.planner_save(mixed())
    assert out["version"] == 1 and set(out["files"]) == {"drone_01.plan", "drone_02.plan", "rover_01.plan"}
    assert console_mod.Console.planner_mission(out["id"])["mission"]["name"] == "mixta"


# ---------------------------------------------------------------- terrain and obstacles (ICGC)
from mission_control.planner import terrain  # noqa: E402


def _terrain_mission(alt=5.0):
    return {"place": {"lat": 41.2756, "lon": 1.9866}, "landing": [],
            "vehicles": [{"id": "drone_01", "kind": "drone", "home": [41.2750, 1.9866], "speed_mps": 3,
                          "tasks": [{"type": "goto", "point": [41.2770, 1.9866], "alt_m": alt, "label": "A"}]}]}


def _ground(slope_per_m=0.0, building=None):
    """Fake ICGC: ground rising northwards, and a building between two latitudes."""
    def value(layer, lat, lon):
        north = (lat - 41.2750) * 111_195
        if layer == terrain.TERRAIN:
            return 10.0 + slope_per_m * north
        if building and building[0] <= lat <= building[1]:
            return building[2]
        return 0.0
    return value


def test_a_building_under_the_route_asks_for_a_safe_height():
    out = terrain.check(_terrain_mission(5.0), _ground(building=(41.2759, 41.2761, 19.3)))
    d = out["drones"]["drone_01"]
    assert out["ok"] and d["low"] and d["obstacle_m"] == 19.3
    assert d["lowest_clearance_m"] == -14.3 and d["safe_alt_m"] == 25  # 19.3 + 5 m of margin
    assert 41.2759 <= d["at"][0] <= 41.2761
    assert not terrain.check(_terrain_mission(25.0), _ground(building=(41.2759, 41.2761, 19.3)))["drones"]["drone_01"]["low"]


def test_heights_are_relative_to_the_take_off_so_a_hill_comes_closer():
    # 222 m north the ground is 22 m higher: at 20 m over the take-off the drone would hit it.
    d = terrain.check(_terrain_mission(20.0), _ground(slope_per_m=0.1))["drones"]["drone_01"]
    assert d["low"] and d["lowest_clearance_m"] < 0 and d["safe_alt_m"] >= 27
    # Going down a valley the drone gets far above the ground: over 120 m is flagged.
    d = terrain.check(_terrain_mission(110.0), _ground(slope_per_m=-0.1))["drones"]["drone_01"]
    assert d["too_high"] and d["max_agl_m"] > 120


def test_no_icgc_data_or_no_connection_is_said_not_guessed():
    out = terrain.check(_terrain_mission(), lambda layer, lat, lon: None)
    assert out["drones"]["drone_01"] == {"data": False}

    def offline(layer, lat, lon):
        raise OSError("sin red")

    out = terrain.check(_terrain_mission(), offline)
    assert not out["ok"] and "ICGC" in out["error"]


def test_long_routes_are_sampled_more_sparsely():
    m = _terrain_mission()
    m["vehicles"][0]["tasks"] = [  # back and forth: almost 4 km of route
        {"type": "goto", "point": p, "alt_m": 5.0, "label": "A"}
        for p in [[41.2830, 1.9866], [41.2700, 1.9866]] * 3
    ]
    seen = set()
    terrain.check(m, lambda layer, lat, lon: seen.add((layer, lat, lon)) or 0.0)
    assert len({(lat, lon) for _, lat, lon in seen}) <= terrain.MAX_SAMPLES + 5


def test_outside_catalonia_the_ign_ground_is_used_and_obstacles_are_not_checked():
    def ign_only(layer, lat, lon):
        return 450.0 if layer == terrain.IGN_TERRAIN else None
    out = terrain.check(_terrain_mission(5.0), ign_only)
    d = out["drones"]["drone_01"]
    assert d["data"] and not d["obstacles"] and d["source"] == terrain.IGN_SOURCE and out["source"] == terrain.IGN_SOURCE
    assert d["lowest_clearance_m"] == 5.0 and not d["low"]  # level ground, nothing known on it


def test_an_arcgrid_answer_is_averaged_without_its_no_data_cells():
    text = "--wcs\nncols 2\nnrows 2\nxllcorner 1\nyllcorner 41\ncellsize 0.00005\nNODATA_value -9999\n" \
           " 5.5 -9999\n 6.5 6.0\n\n--wcs\n<PAMDataset>"
    assert terrain.grid_mean(text) == 6.0
    assert terrain.grid_mean("ncols 1\nnrows 1\ndx 5616.9\ndy 6065.1\n 0.000\n") is None  # no cellsize: not a grid


# ---------------------------------------------------------------- airspace (ENAIRE UAS zones)
from mission_control.planner import airspace  # noqa: E402


def _zones(*zones):
    def query(layer, path):
        assert len(path) >= 2
        return [z for lay, z in zones if lay == layer]
    return query


def test_the_lowest_zone_crossed_sets_the_height_and_a_higher_route_is_flagged():
    aero = {"identifier": "LEBL45", "name": "Aeropuerto", "type": "REQ_AUTHORIZATION", "lower": 45, "lowerReference": "AGL"}
    ctr = {"identifier": "CTR", "name": "CTR", "type": "REQ_AUTHORIZATION", "lower": 60, "lowerReference": "AGL"}
    town = {"identifier": "NPLONA", "name": "NPLONA", "type": "REQ_AUTHORIZATION", "lower": 0}
    out = airspace.check(_terrain_mission(50.0), _zones((2, aero), (2, ctr), (3, town)), lambda *a: 5.0)
    d = out["drones"]["drone_01"]
    assert out["ok"] and d["limit_m"] == 45 and d["limit_zone"] == "Aeropuerto" and d["over"] and d["urban"]
    assert not d["from_ground"]                     # the urban zone only asks to check, it sets no height
    assert not airspace.check(_terrain_mission(40.0), _zones((2, aero)), lambda *a: 5.0)["drones"]["drone_01"]["over"]


def test_a_zone_from_the_ground_or_given_above_sea_level():
    ground_zone = {"identifier": "LEBL0", "name": "Aeropuerto", "lower": 0, "lowerReference": "AGL"}
    d = airspace.check(_terrain_mission(10.0), _zones((2, ground_zone)), lambda *a: 5.0)["drones"]["drone_01"]
    assert d["from_ground"] and d["limit_m"] == 0
    amsl = {"identifier": "CTA", "name": "CTA", "lower": 500, "lowerReference": "AMSL"}
    d = airspace.check(_terrain_mission(10.0), _zones((2, amsl)), lambda *a: 450.0)["drones"]["drone_01"]
    assert d["limit_m"] == 50.0                    # 500 m above the sea over ground at 450 m
    d = airspace.check(_terrain_mission(10.0), _zones((2, amsl)), lambda *a: None)["drones"]["drone_01"]
    assert d["limit_m"] is None and d["unknown_limit"] == ["CTA"]


def test_no_zone_or_no_connection_is_said_not_guessed():
    d = airspace.check(_terrain_mission(), _zones(), lambda *a: 5.0)["drones"]["drone_01"]
    assert d["limit_m"] is None and d["zones"] == [] and not d["over"]

    def offline(layer, path):
        raise OSError("timed out")
    out = airspace.check(_terrain_mission(), offline, lambda *a: 5.0)
    assert out == {"ok": False, "error": "sin conexión con ENAIRE: timed out"}


def test_the_planner_chat_says_when_the_local_model_is_stopped(monkeypatch):
    monkeypatch.setattr(console_mod, "_ollama", lambda: {"up": False, "models": []})
    with pytest.raises(console_mod.ConsoleError, match="Ollama parado"):
        console_mod.Console.planner_chat(object(), "escanea el pueblo", "ollama-local", False, empty_mission())
