"""D1 (importer side): a QGroundControl altitude is imported exactly as stated, or the plan is refused.

Found by the offline integrated demo (2026-11-13). The project's exporter writes and verifies every positional item
with an explicit frame, AltitudeMode 1 (relative) and Altitude == params[6], and TAKEOFF at the first waypoint
altitude. Before: a missing frame was assumed relative, a disagreeing ``Altitude`` was ignored, a terrain
AltitudeMode was read as a plain altitude, and a TAKEOFF altitude was dropped (the executor takes off to the first
waypoint altitude). The only conversion made is AMSL -> relative with the planned home written in the file.
"""
import hashlib
import json

import pytest

from mission_control.adapters.qgc.plan_import import load_qgroundcontrol_plan


def _plan_variant(tmp_path, qgc_plan_path, change):
    data = json.loads(qgc_plan_path.read_text(encoding="utf-8"))
    change(data)
    plan = tmp_path / "variant.plan"
    plan.write_text(json.dumps(data), encoding="utf-8")
    return plan


def _items(data, *commands):
    return [i for i in data["mission"]["items"] if i["command"] in commands]


def test_the_example_plan_keeps_its_altitudes(qgc_import_result):
    assert [w.altitude_m for w in qgc_import_result.mission.route.waypoints] == [30.0, 30.0, 30.0]


@pytest.mark.parametrize("change,message", [
    (lambda i: i.pop("frame"), "has no frame"),
    (lambda i: i.update(Altitude=120.0), "ambiguous"),
    (lambda i: i.update(AltitudeMode=3), "terrain AltitudeMode 3"),
    (lambda i: i.update(AltitudeMode=4), "terrain AltitudeMode 4"),
    (lambda i: i.update(AltitudeMode=2), "AltitudeMode 2 does not match frame 3"),
    (lambda i: i.update(AltitudeMode=7), "AltitudeMode 7 does not match"),
    (lambda i: i.update(frame=10), "AltitudeMode 1 does not match frame 10"),
    (lambda i: (i.pop("AltitudeMode"), i.update(frame=10)), "Terrain-relative"),
    (lambda i: (i.pop("AltitudeMode"), i.update(frame=1)), "Unsupported MAVLink coordinate frame"),
])
def test_a_waypoint_altitude_is_never_reinterpreted(tmp_path, qgc_plan_path, qgc_context, change, message):
    plan = _plan_variant(tmp_path, qgc_plan_path, lambda d: change(_items(d, 16)[1]))
    with pytest.raises(ValueError, match=message):
        load_qgroundcontrol_plan(file_path=str(plan), context=qgc_context)


def test_an_item_without_altitude_mode_or_altitude_field_keeps_params(tmp_path, qgc_plan_path, qgc_context):
    plan = _plan_variant(tmp_path, qgc_plan_path, lambda d: [(i.pop("AltitudeMode"), i.pop("Altitude"))
                                                             for i in _items(d, 16, 22)])
    result = load_qgroundcontrol_plan(file_path=str(plan), context=qgc_context)
    assert [w.altitude_m for w in result.mission.route.waypoints] == [30.0, 30.0, 30.0]


def test_an_absolute_frame_is_converted_with_the_plans_own_home(tmp_path, qgc_plan_path, qgc_context):
    # AMSL 280 m with a planned home at 250 m AMSL is 30 m above that home
    def change(d):
        wp = _items(d, 16)[1]
        wp.update(frame=0, AltitudeMode=2, Altitude=280.0, params=[*wp["params"][:6], 280.0])
    result = load_qgroundcontrol_plan(file_path=str(_plan_variant(tmp_path, qgc_plan_path, change)), context=qgc_context)
    assert [w.altitude_m for w in result.mission.route.waypoints] == [30.0, 30.0, 30.0]


@pytest.mark.parametrize("takeoff_altitude,accepted", [(30.0, True), (30.004, True), (10.0, False), (45.0, False)])
def test_the_takeoff_altitude_must_match_the_first_waypoint(tmp_path, qgc_plan_path, qgc_context, takeoff_altitude,
                                                            accepted):
    def change(d):
        takeoff = _items(d, 22)[0]
        takeoff["params"][6] = takeoff_altitude
        takeoff["Altitude"] = takeoff_altitude
    plan = _plan_variant(tmp_path, qgc_plan_path, change)
    if accepted:
        assert load_qgroundcontrol_plan(file_path=str(plan), context=qgc_context).mission.route.waypoints
    else:
        with pytest.raises(ValueError, match="TAKEOFF altitude"):
            load_qgroundcontrol_plan(file_path=str(plan), context=qgc_context)


def test_the_takeoff_needs_a_stated_frame_too(tmp_path, qgc_plan_path, qgc_context):
    plan = _plan_variant(tmp_path, qgc_plan_path, lambda d: _items(d, 22)[0].pop("frame"))
    with pytest.raises(ValueError, match="has no frame"):
        load_qgroundcontrol_plan(file_path=str(plan), context=qgc_context)


def test_import_leaves_the_input_file_unchanged(tmp_path, qgc_plan_path, qgc_context):
    copy = tmp_path / "copy.plan"
    copy.write_bytes(qgc_plan_path.read_bytes())
    before = hashlib.sha256(copy.read_bytes()).hexdigest()
    load_qgroundcontrol_plan(file_path=str(copy), context=qgc_context)
    assert hashlib.sha256(copy.read_bytes()).hexdigest() == before


@pytest.mark.parametrize("field,value", [
    ("frame", None), ("frame", True), ("frame", 3.5), ("frame", "3"),
    ("AltitudeMode", True), ("AltitudeMode", 1.5), ("AltitudeMode", "1"),
    ("altitude", True), ("altitude", "40"), ("altitude", float("inf")),
    ("altitude", float("nan")), ("altitude", [40]),
    ("Altitude", [40]), ("Altitude", float("nan")), ("Altitude", True),
])
def test_invalid_vertical_fields_are_rejected_without_coercion(field, value):
    from mission_control.adapters.qgc.plan_import import _item_altitude_m
    item = {"command": 16, "frame": 3, "params": [0, 0, 0, 0, 0, 0, 40]}
    if field == "altitude":
        item["params"][6] = value
    else:
        item[field] = value
    with pytest.raises(ValueError):
        _item_altitude_m(item, 584.0)
