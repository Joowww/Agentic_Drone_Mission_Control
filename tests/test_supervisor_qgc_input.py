"""QGroundControl .plan files as the Supervisor's mission input (mission_control.supervisor.qgc_input)."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from mission_control.interfaces.cli import supervisor as cli
from mission_control.domain import plans as pl
from mission_control.supervisor import qgc_input as qi
from mission_control.supervisor.graph import Supervisor
from mission_control.domain.geometry import local_to_geo

SCENARIO = "multiagent/fixtures/supervisor/sitl_joint_native.scenario.json"
TEXT = ("Planifica una inspección de la zona con dos drones y un rover. Divide la zona en dos sectores aéreos y el "
        "rover visita tres puntos terrestres a 0,5 m/s como máximo, con tramos de 6 m como máximo, sin volver al origen.")


@pytest.fixture(scope="module")
def source(tmp_path_factory):
    """Plans produced by the project's own text path: the compatibility reference."""
    out = tmp_path_factory.mktemp("text-plan")
    result = Supervisor(SCENARIO, out_root=out).plan(TEXT)
    assert result["status"] == "PLANNED"
    mdir = Path(result["mission_dir"])
    return {name: json.loads((mdir / "plans" / f"{name}.plan").read_bytes())
            for name in ("drone_1", "drone_2", "rover")} | {"_dir": mdir}


def write(tmp_path, name, body) -> Path:
    path = tmp_path / f"{name}.plan"
    path.write_text(json.dumps(body, indent=4))
    return path


def files(tmp_path, source, **changes):
    """The three reference files, each optionally changed by a function(body) -> body."""
    out = []
    for name in ("drone_1", "drone_2", "rover"):
        body = copy.deepcopy(source[name])
        if name in changes:
            body = changes[name](body)
        if body is not None:
            out.append((None, write(tmp_path, name, body)))
    return out


def sup(tmp_path):
    return Supervisor(SCENARIO, out_root=tmp_path / "missions")


def geo(site, x, y):
    g = site.geo_reference
    return local_to_geo(x, y, origin_latitude=g.latitude, origin_longitude=g.longitude, y_axis_bearing_deg=0.0)


def kinds(record):
    return sorted({f["kind"] for f in record["findings"]})


# ---------------------------------------------------------------- positive and compatibility

def test_round_trip_reproduces_the_same_plan_files(tmp_path, source):
    s = sup(tmp_path)
    out = qi.plan_from_files(s, files(tmp_path, source))
    assert out["status"] == "PLANNED"
    mdir = Path(out["mission_dir"])
    for name in ("drone_1", "drone_2", "rover"):
        assert (mdir / "plans" / f"{name}.plan").read_bytes() == (source["_dir"] / "plans" / f"{name}.plan").read_bytes()
    assert out["qgc_input"]["deviations"] == []


def test_intent_is_built_from_the_files_not_from_text(tmp_path, source):
    record = qi.import_plans(sup(tmp_path), files(tmp_path, source))
    assert record["status"] == "OK"
    intent = record["intent"]
    assert intent["source"] == "QGC_PLAN_FILE"
    assert intent["aerial_points"] == ["POI_A1", "POI_A2", "POI_A3", "POI_A4"]
    assert intent["ground_points"] == ["GP_N1", "GP_N2", "GP_N3"]
    assert intent["named_vehicles"] == ["drone_01", "drone_02", "rover_01"]
    assert intent["altitude_m"] == 5.0 and intent["ground_speed_mps"] == 0.5 and intent["return_to_start"] is False
    assert [f["home_point"] for f in record["files"]] == ["TAKEOFF_1", "TAKEOFF_2", "ROVER_START"]


def test_traceability_from_file_to_manifest(tmp_path, source):
    specs = files(tmp_path, source)
    out = qi.plan_from_files(sup(tmp_path), specs)
    mdir = Path(out["mission_dir"])
    trace = json.loads((mdir / "inputs" / "qgc-import.json").read_bytes())
    manifest = json.loads((mdir / "manifest.json").read_bytes())
    request = json.loads((mdir / "request.json").read_bytes())
    for f, (_, path) in zip(trace["files"], specs):
        assert f["sha256"] == pl.sha256_bytes(path.read_bytes()) == pl.sha256_bytes((mdir / f["copy"]).read_bytes())
    assert trace["intent_sha256"] == manifest["intent_sha256"] == pl.digest(request["structured_intent"])
    assert trace["manifest_sha256"] == pl.sha256_bytes((mdir / "manifest.json").read_bytes())
    assert request["intent_provenance"]["source"] == "QGC_PLAN_FILE"
    assert [f["sha256"] for f in request["intent_provenance"]["files"]] == [f["sha256"] for f in trace["files"]]
    decisions = json.loads((mdir / "decisions.json").read_bytes())
    assert decisions[0]["decision"] == "INTENT_FROM_STRUCTURED_INPUT"


def test_preparation_only_nothing_authorized_or_sent(tmp_path, source):
    out = qi.plan_from_files(sup(tmp_path), files(tmp_path, source))
    mdir = Path(out["mission_dir"])
    proposal = json.loads((mdir / "proposal.json").read_bytes())
    trace = json.loads((mdir / "inputs" / "qgc-import.json").read_bytes())
    assert proposal["movement_authorized"] is False and proposal["commands_sent"] == 0
    assert proposal["authorization"]["granted"] is False
    assert trace["movement_authorized"] is False and trace["commands_sent"] == 0
    assert not (mdir / "approvals").exists()
    assert pl.check_manifest(mdir)[1] == []  # an ordinary manifest: the normal approval path applies


def test_drones_only_and_rover_only_inputs(tmp_path, source):
    (tmp_path / "d").mkdir()
    drones = qi.plan_from_files(sup(tmp_path / "d"), files(tmp_path / "d", source, rover=lambda b: None))
    assert drones["status"] == "PLANNED"
    assert json.loads((Path(drones["mission_dir"]) / "proposal.json").read_bytes())["plan"]["ground_task"] is None
    (tmp_path / "r").mkdir()
    rover = qi.plan_from_files(sup(tmp_path / "r"), [(None, write(tmp_path / "r", "rover", source["rover"]))])
    assert rover["status"] == "PLANNED"
    proposal = json.loads((Path(rover["mission_dir"]) / "proposal.json").read_bytes())
    assert proposal["plan"]["aerial_tasks"] == [] and proposal["plan"]["ground_points"] == ["GP_N1", "GP_N2", "GP_N3"]


def test_explicit_vehicle_binding(tmp_path, source):
    path = write(tmp_path, "d1", source["drone_1"])
    assert qi.import_plans(sup(tmp_path), [("drone_01", path)])["status"] == "OK"
    wrong = qi.import_plans(sup(tmp_path), [("drone_02", path)])
    assert kinds(wrong) == ["HOME_DOES_NOT_MATCH_VEHICLE"]
    assert qi.parse_spec("drone_01=a/b.plan") == ("drone_01", Path("a/b.plan"))
    assert qi.parse_spec("a/b=c.plan") == (None, Path("a/b=c.plan"))


def test_agents_may_reassign_and_the_change_is_recorded(tmp_path, source):
    # drone_01 (west pad) is given the two eastern points and drone_02 the western ones
    swapped = files(tmp_path, source)
    d1, d2 = copy.deepcopy(source["drone_1"]), copy.deepcopy(source["drone_2"])
    for body, other in ((d1, source["drone_2"]), (d2, source["drone_1"])):
        body["mission"]["items"] = [it if it["command"] in (22, 178, 21) else oth
                                    for it, oth in zip(body["mission"]["items"], other["mission"]["items"])]
    swapped[0] = (None, write(tmp_path, "s1", d1))
    swapped[1] = (None, write(tmp_path, "s2", d2))
    out = qi.plan_from_files(sup(tmp_path), swapped)
    proposal = json.loads((Path(out["mission_dir"]) / "proposal.json").read_bytes())
    trace = json.loads((Path(out["mission_dir"]) / "inputs" / "qgc-import.json").read_bytes())
    got = {t["vehicle_id"]: t["poi_sequence"] for t in proposal["plan"]["aerial_tasks"]}
    expected = [d for d in trace["deviations"] if d["vehicle_id"].startswith("drone")]
    for f in trace["files"]:
        if f["role"] == "drone" and got.get(f["vehicle_id"]) != f["points"]:
            assert any(d["vehicle_id"] == f["vehicle_id"] for d in expected)
    assert trace["deviations"] == qi.deviations({"files": trace["files"]}, proposal)


def test_deviation_kinds():
    record = {"files": [{"role": "drone", "vehicle_id": "drone_01", "points": ["A", "B"]},
                        {"role": "drone", "vehicle_id": "drone_02", "points": ["C"]},
                        {"role": "rover", "vehicle_id": "rover_01", "points": ["G1", "G2"], "speed_mps": 0.5}]}
    proposal = {"plan": {"aerial_tasks": [{"vehicle_id": "drone_01", "poi_sequence": ["B", "A"]}],
                         "ground_points": ["G2", "G1"], "ground_task": {"speed_limit_mps": 0.4}}}
    assert [d["kind"] for d in qi.deviations(record, proposal)] == [
        "ORDER_CHANGED", "VEHICLE_NOT_ASSIGNED", "GROUND_ORDER_CHANGED", "GROUND_SPEED_CHANGED"]
    assert qi.deviations(record, {"plan": None}) == []


# ---------------------------------------------------------------- negative: explicit, safe rejection

def _set_cmd(index, command):
    def change(body):
        body["mission"]["items"][index]["command"] = command
        return body
    return change


@pytest.mark.parametrize("change, expected", [
    (_set_cmd(2, 19), "UNSUPPORTED_COMMAND"),             # LOITER_TIME
    (_set_cmd(2, 206), "UNSUPPORTED_COMMAND"),            # DO_SET_CAM_TRIGG_DIST
    (lambda b: b["mission"].update(firmwareType=12) or b, "UNSUPPORTED_FIRMWARE"),
    (lambda b: b["mission"].update(vehicleType=1) or b, "UNSUPPORTED_VEHICLE_TYPE"),
    (lambda b: b["mission"].update(version=3) or b, "QGC_PLAN_INVALID"),
    (lambda b: b.update(geoFence={"version": 2, "polygons": [{"polygon": [[0, 0]]}], "circles": []}) or b,
     "QGC_PLAN_INVALID"),
    (lambda b: b["mission"]["items"].insert(2, {"type": "ComplexItem", "complexItemType": "survey"}) or b,
     "UNSUPPORTED_COMMAND"),
])
def test_unsupported_elements_are_rejected(tmp_path, source, change, expected):
    record = qi.import_plans(sup(tmp_path), files(tmp_path, source, drone_1=change))
    assert record["status"] == "REJECTED" and expected in kinds(record)
    assert "intent" not in record


def test_waypoint_that_is_not_a_declared_point(tmp_path, source):
    s = sup(tmp_path)
    lat, lon = geo(s.site, -12.0, 10.0)  # 3 m from POI_A1

    def change(body):
        body["mission"]["items"][2]["params"][4:6] = [lat, lon]
        return body
    assert kinds(qi.import_plans(s, files(tmp_path, source, drone_1=change))) == ["WAYPOINT_NOT_A_DECLARED_POINT"]


def test_altitudes(tmp_path, source):
    def alt(value):
        def change(body):
            for it in body["mission"]["items"]:
                if it["command"] in (16, 22):
                    it["params"][6] = value
                    if "Altitude" in it:
                        it["Altitude"] = value
            return body
        return change
    s = sup(tmp_path)
    assert "ALTITUDE_ABOVE_SITE_LIMIT" in kinds(qi.import_plans(s, files(tmp_path, source, drone_1=alt(40.0))))
    assert kinds(qi.import_plans(s, files(tmp_path, source, drone_1=alt(8.0)))) == ["ALTITUDE_DIFFERS_BETWEEN_PLANS"]

    def mixed(body):
        body["mission"]["items"][3]["params"][6] = 7.0
        body["mission"]["items"][3]["Altitude"] = 7.0
        return body
    assert "ALTITUDE_PROFILE_NOT_REPRESENTABLE" in kinds(qi.import_plans(s, files(tmp_path, source, drone_1=mixed)))

    def rover_up(body):
        body["mission"]["items"][1]["params"][6] = 2.0
        body["mission"]["items"][1]["Altitude"] = 2.0
        return body
    assert kinds(qi.import_plans(s, files(tmp_path, source, rover=rover_up))) == ["ROVER_ALTITUDE_NOT_GROUND"]


def test_home_must_be_a_declared_start(tmp_path, source):
    s = sup(tmp_path)
    lat, lon = geo(s.site, -5.0, -15.0)

    def change(body):
        body["mission"]["plannedHomePosition"][:2] = [lat, lon]
        return body
    assert kinds(qi.import_plans(s, files(tmp_path, source, drone_1=change))) == ["HOME_NOT_DECLARED"]


def test_fleet_level_conflicts(tmp_path, source):
    s = sup(tmp_path)
    one = write(tmp_path, "one", source["drone_1"])
    assert "VEHICLE_REPEATED" in kinds(qi.import_plans(s, [(None, one), (None, one)]))
    assert "AERIAL_POINT_IN_TWO_FILES" in kinds(qi.import_plans(s, [(None, one), (None, one)]))
    r = write(tmp_path, "r", source["rover"])
    assert "MORE_THAN_ONE_ROVER_PLAN" in kinds(qi.import_plans(s, [(None, r), (None, r)]))
    assert kinds(qi.import_plans(s, [])) == ["NO_QGC_PLAN"]


def test_structural_errors(tmp_path, source):
    s = sup(tmp_path)
    bad = tmp_path / "bad.plan"
    bad.write_text("{not json")
    assert kinds(qi.import_plans(s, [(None, bad)])) == ["QGC_PLAN_INVALID"]
    assert kinds(qi.import_plans(s, [(None, tmp_path / "missing.plan")])) == ["QGC_PLAN_UNREADABLE"]
    txt = tmp_path / "drone.json"
    txt.write_text(json.dumps(source["drone_1"]))
    assert kinds(qi.import_plans(s, [(None, txt)])) == ["QGC_PLAN_INVALID"]  # the importer requires .plan


def test_rejection_creates_no_mission(tmp_path, source):
    s = sup(tmp_path)
    with pytest.raises(qi.QgcInputRejected) as info:
        qi.plan_from_files(s, files(tmp_path, source, drone_1=_set_cmd(2, 19)))
    assert info.value.record["status"] == "REJECTED"
    assert not (tmp_path / "missions").exists() or not any((tmp_path / "missions").iterdir())


def test_stated_rover_speed_is_never_widened(tmp_path, source):
    def fast(body):
        body["mission"]["items"][0]["params"][1] = 0.9
        body["mission"]["cruiseSpeed"] = body["mission"]["hoverSpeed"] = 0.9
        return body
    out = qi.plan_from_files(sup(tmp_path), files(tmp_path, source, rover=fast))
    assert out["status"] == "NEEDS_CLARIFICATION"
    assert any("STATED_GROUND_LIMIT_ABOVE_DECLARED" in r for r in out["reasons"])
    assert not (Path(out["mission_dir"]) / "manifest.json").exists()


# ---------------------------------------------------------------- Supervisor intake guard and CLI

def test_structured_intake_accepts_only_known_deterministic_sources(tmp_path, source):
    record = qi.import_plans(sup(tmp_path), files(tmp_path, source))
    forged = {**record["intent"], "source": "HERMES_MODEL"}
    out = sup(tmp_path).plan("x", structured_intent=forged)
    assert out["status"] == "BLOCKED" and out["reasons"][0].startswith("STRUCTURED_INTAKE_REJECTED")
    mixed = sup(tmp_path).plan("x", structured_intent=record["intent"], model_intent={"drones_requested": 1})
    assert mixed["status"] == "BLOCKED"


def test_cli(tmp_path, source, capsys):
    specs = files(tmp_path, source)
    args = ["plan", "--scenario", SCENARIO, "--out", str(tmp_path / "cli")]
    for _, p in specs:
        args += ["--qgc-plan", str(p)]
    assert cli.main(args) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "PLANNED"
    bad = write(tmp_path, "bad", _set_cmd(2, 19)(copy.deepcopy(source["drone_1"])))
    assert cli.main(["plan", "--scenario", SCENARIO, "--out", str(tmp_path / "cli2"), "--qgc-plan", str(bad)]) == 3
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "REJECTED" and out["findings"][0]["kind"] == "UNSUPPORTED_COMMAND"
    assert not (tmp_path / "cli2").exists()
    with pytest.raises(SystemExit):
        cli.main(args + ["--text", "dos drones"])


def test_committed_example_plans(tmp_path):
    """The documented example (multiagent/fixtures/supervisor/qgc_input) keeps planning and round-tripping."""
    example = Path("multiagent/fixtures/supervisor/qgc_input")
    specs = [(None, example / f"{name}.plan") for name in ("drone_01", "drone_02", "rover_01")]
    out = qi.plan_from_files(sup(tmp_path), specs)
    assert out["status"] == "PLANNED" and out["qgc_input"]["deviations"] == []
    mdir = Path(out["mission_dir"])
    for (_, path), name in zip(specs, ("drone_1", "drone_2", "rover")):
        assert (mdir / "plans" / f"{name}.plan").read_bytes() == path.read_bytes()


def test_a_plan_whose_route_leaves_its_own_fence_is_rejected(tmp_path, source):
    moved = copy.deepcopy(source["drone_1"])
    m = moved["mission"]
    pts = [m["plannedHomePosition"][:2]] + [i["params"][4:6] for i in m["items"] if i["command"] in (16, 21)]
    la, lo = [q[0] for q in pts], [q[1] for q in pts]
    box = [[min(la) - 2e-5, min(lo) - 2e-5], [max(la) + 2e-5, min(lo) - 2e-5],
           [max(la) + 2e-5, max(lo) + 2e-5], [min(la) - 2e-5, max(lo) + 2e-5]]
    moved["geoFence"]["polygons"] = [{"inclusion": True, "polygon": box, "version": 1}]
    m["items"] = [it if it["command"] in (22, 178, 21) else oth
                  for it, oth in zip(m["items"], source["drone_2"]["mission"]["items"])]
    specs = files(tmp_path, source)
    specs[0] = (None, write(tmp_path, "moved", moved))
    with pytest.raises(qi.QgcInputRejected, match="outside the inclusion polygon"):
        qi.plan_from_files(sup(tmp_path), specs)
