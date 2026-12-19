import io
import json
import math

import pytest

from mission_control.adapters.qgc import plan_export as qgc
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
