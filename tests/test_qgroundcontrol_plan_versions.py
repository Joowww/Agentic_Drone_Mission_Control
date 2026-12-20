"""D2: the QGroundControl importer only reads the format versions it was written for.

Found by the offline integrated demo (2026-11-13): a plan of another format version was imported field by field.
The project's exporter writes and verifies file version 1, mission version 2, and geoFence / rallyPoints version 2
(empty). Every committed .plan of the repository uses exactly those versions. A missing version is not a valid one.
"""
import hashlib
import json

import pytest

from mission_control.adapters.qgc.plan_import import load_qgroundcontrol_plan

MISSING = object()


def _plan_variant(tmp_path, qgc_plan_path, change):
    data = json.loads(qgc_plan_path.read_text(encoding="utf-8"))
    change(data)
    plan = tmp_path / "variant.plan"
    plan.write_text(json.dumps(data), encoding="utf-8")
    return plan


def _set(container, key, value):
    if value is MISSING:
        container.pop(key, None)
    else:
        container[key] = value


def test_the_supported_versions_still_import(qgc_import_result):
    assert len(qgc_import_result.mission.route.waypoints) == 3


@pytest.mark.parametrize("file_version,mission_version", [
    (2, 2), (1, 1), (None, 2), (1, None), (MISSING, 2), (1, MISSING), ("1", 2), (1, "2"), (3, 2), (1, 99), (1.5, 2)])
def test_an_unsupported_or_missing_format_version_is_rejected(tmp_path, qgc_plan_path, qgc_context, file_version,
                                                              mission_version):
    plan = _plan_variant(tmp_path, qgc_plan_path, lambda d: (
        _set(d, "version", file_version), _set(d["mission"], "version", mission_version)))
    with pytest.raises(ValueError, match="Unsupported QGroundControl Plan version") as error:
        load_qgroundcontrol_plan(file_path=str(plan), context=qgc_context)
    assert "supported: file 1, mission 2" in str(error.value)     # informative: what was found and what is supported


# A version is a JSON integer. Python's bool is an int (True == 1) and 1.0 == 1, so equality alone accepted
# `"version": true` as file version 1 and 2.0 as mission version 2.
NOT_A_VERSION = {"true": True, "false": False, "null": None, "string": "<n>", "float": "<n>.0", "missing": MISSING}


def _not_a_version(kind, supported):
    value = NOT_A_VERSION[kind]
    if value == "<n>":
        return str(supported)
    if value == "<n>.0":
        return float(supported)
    return value


@pytest.mark.parametrize("kind", sorted(NOT_A_VERSION))
@pytest.mark.parametrize("field,supported", [("file", 1), ("mission", 2)])
def test_a_version_that_is_not_an_integer_is_rejected(tmp_path, qgc_plan_path, qgc_context, field, supported, kind):
    value = _not_a_version(kind, supported)
    plan = _plan_variant(tmp_path, qgc_plan_path, lambda d: _set(d if field == "file" else d["mission"], "version",
                                                                 value))
    with pytest.raises(ValueError, match="Unsupported QGroundControl Plan version") as error:
        load_qgroundcontrol_plan(file_path=str(plan), context=qgc_context)
    assert "JSON integers" in str(error.value)


@pytest.mark.parametrize("kind", sorted(NOT_A_VERSION))
@pytest.mark.parametrize("section", ["geoFence", "rallyPoints"])
def test_a_section_version_that_is_not_an_integer_is_rejected(tmp_path, qgc_plan_path, qgc_context, section, kind):
    value = _not_a_version(kind, 2)
    plan = _plan_variant(tmp_path, qgc_plan_path, lambda d: _set(d[section], "version", value))
    with pytest.raises(ValueError, match=f"Unsupported QGroundControl {section}"):
        load_qgroundcontrol_plan(file_path=str(plan), context=qgc_context)


@pytest.mark.parametrize("target", ["file", "mission", "geoFence", "rallyPoints"])
def test_an_unsupported_integer_version_is_rejected(tmp_path, qgc_plan_path, qgc_context, target):
    container = {"file": lambda d: d, "mission": lambda d: d["mission"]}.get(target, lambda d: d[target])
    plan = _plan_variant(tmp_path, qgc_plan_path, lambda d: _set(container(d), "version", 7))
    with pytest.raises(ValueError, match="Unsupported QGroundControl"):
        load_qgroundcontrol_plan(file_path=str(plan), context=qgc_context)


def test_the_supported_integer_versions_are_accepted_explicitly(tmp_path, qgc_plan_path, qgc_context):
    def supported(d):
        d["version"], d["mission"]["version"] = 1, 2
        d["geoFence"]["version"] = d["rallyPoints"]["version"] = 2
    plan = _plan_variant(tmp_path, qgc_plan_path, supported)
    assert len(load_qgroundcontrol_plan(file_path=str(plan), context=qgc_context).mission.route.waypoints) == 3


@pytest.mark.parametrize("section", ["geoFence", "rallyPoints"])
@pytest.mark.parametrize("version", [1, 3, None, MISSING, "2"])
def test_a_section_of_another_version_is_rejected(tmp_path, qgc_plan_path, qgc_context, section, version):
    plan = _plan_variant(tmp_path, qgc_plan_path, lambda d: _set(d[section], "version", version))
    with pytest.raises(ValueError, match=f"Unsupported QGroundControl {section}"):
        load_qgroundcontrol_plan(file_path=str(plan), context=qgc_context)


def test_an_inclusion_fence_must_contain_the_route(tmp_path, qgc_plan_path, qgc_context):
    far = [{"inclusion": True, "polygon": [[41.27, 1.98], [41.28, 1.98], [41.28, 1.99]], "version": 1}]
    plan = _plan_variant(tmp_path, qgc_plan_path, lambda d: d["geoFence"].update(polygons=far))
    with pytest.raises(ValueError, match="outside the inclusion polygon"):
        load_qgroundcontrol_plan(file_path=str(plan), context=qgc_context)


def test_an_inclusion_fence_around_the_route_is_accepted(tmp_path, qgc_plan_path, qgc_context):
    def around(d):
        m = d["mission"]
        pts = [m["plannedHomePosition"][:2]] + [i["params"][4:6] for i in m["items"] if i["command"] in (16, 21)]
        la, lo = [p[0] for p in pts], [p[1] for p in pts]
        box = [[min(la) - 1e-4, min(lo) - 1e-4], [max(la) + 1e-4, min(lo) - 1e-4],
               [max(la) + 1e-4, max(lo) + 1e-4], [min(la) - 1e-4, max(lo) + 1e-4]]
        d["geoFence"]["polygons"] = [{"inclusion": True, "polygon": box, "version": 1}]
    result = load_qgroundcontrol_plan(file_path=str(_plan_variant(tmp_path, qgc_plan_path, around)), context=qgc_context)
    assert any(w.startswith("geoFence: 1 inclusion polygon") for w in result.warnings)


def test_an_exclusion_fence_is_refused(tmp_path, qgc_plan_path, qgc_context):
    zone = [{"inclusion": False, "polygon": [[41.27, 1.98], [41.28, 1.98], [41.28, 1.99]], "version": 1}]
    plan = _plan_variant(tmp_path, qgc_plan_path, lambda d: d["geoFence"].update(polygons=zone))
    with pytest.raises(ValueError, match="only inclusion polygons"):
        load_qgroundcontrol_plan(file_path=str(plan), context=qgc_context)


@pytest.mark.parametrize("section,key,content", [
    ("geoFence", "circles", [{"circle": {"center": [41.27, 1.98], "radius": 50}, "inclusion": True, "version": 1}]),
    ("rallyPoints", "points", [[41.276, 1.99, 30.0]])])
def test_fence_or_rally_content_is_not_silently_dropped(tmp_path, qgc_plan_path, qgc_context, section, key, content):
    plan = _plan_variant(tmp_path, qgc_plan_path, lambda d: d[section].update({key: content}))
    with pytest.raises(ValueError, match=f"{section} content is not imported"):
        load_qgroundcontrol_plan(file_path=str(plan), context=qgc_context)


def test_absent_optional_sections_are_still_accepted(tmp_path, qgc_plan_path, qgc_context):
    plan = _plan_variant(tmp_path, qgc_plan_path, lambda d: (d.pop("geoFence"), d.pop("rallyPoints")))
    assert len(load_qgroundcontrol_plan(file_path=str(plan), context=qgc_context).mission.route.waypoints) == 3


def test_a_rejected_file_is_left_unchanged(tmp_path, qgc_plan_path, qgc_context):
    plan = _plan_variant(tmp_path, qgc_plan_path, lambda d: _set(d, "version", 2))
    before = hashlib.sha256(plan.read_bytes()).hexdigest()
    with pytest.raises(ValueError):
        load_qgroundcontrol_plan(file_path=str(plan), context=qgc_context)
    assert hashlib.sha256(plan.read_bytes()).hexdigest() == before
