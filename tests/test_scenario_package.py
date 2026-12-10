import json
import shutil
from pathlib import Path

import pytest

from mission_control.adapters.qgc.plan_export import ExportRefused, build_plan, plan_bytes, verify_plan
from mission_control.adapters.files.json_loader import load_mission_json
from mission_control.domain.fleet import Fleet
from mission_control.domain.scenario_template import ScenarioTemplate
from mission_control.planning.scenario_instance import (
    H2_ROOT, approval_draft, check_approval, coordination_checks, historical_h2_instance, instantiate,
)
from mission_control.scenarios.package import build_package, main, verify_package

FLEET = Path("missions/fleets/agri_demo_fleet.json")
TEMPLATES = Path("missions/templates")
SITES = Path("missions/sites")
BASE = TEMPLATES / "agri_poi_visit_v1.json"
SITE_V1 = SITES / "synthetic_orchard_v1.site.json"


def _package(tmp_path, name, template=BASE, site=SITE_V1, target="sitl", approval=None):
    return build_package(instantiate(template, site, FLEET), tmp_path / name, target=target, approval=approval)


def _states(manifest):
    return {a["task_id"]: a["state"] for a in manifest["artifacts"]}


def test_b_new_scenario_on_a_synthetic_site(tmp_path):
    manifest = _package(tmp_path, "b")
    assert manifest["provenance"] == "SYNTHETIC" and manifest["package_status"] == "COMPLETE_OFFLINE"
    assert _states(manifest) == {"A1": "GENERATED", "A2": "GENERATED"}
    assert manifest["deployment_ready"] is False
    assert manifest["lifecycle"] == {"exported": "DONE",
                                     "file_checks": "FILE_MATCHES_EXPECTATIONS; importer readback REDUCED",
                                     "imported_in_qgroundcontrol": "NOT_DONE", "uploaded_to_vehicle": "NOT_DONE",
                                     "read_back_from_vehicle": "NOT_DONE", "executed": "NOT_DONE"}
    plans = sorted(p.name for p in (tmp_path / "b/plans").iterdir())
    assert plans == ["drone_01.plan", "drone_02.plan"]  # one .plan per drone, never merged
    assert manifest["ground_tasks"][0]["export"].startswith("FORMAT_PENDING")
    assert verify_package(tmp_path / "b")["status"] == "INTEGRITY_VERIFIED"
    derivation = json.loads((tmp_path / "b/instance.json").read_text())["aerial"][0]["derivation"]
    assert derivation[1]["site_point"] == "POI_1" and derivation[1]["local_xy_m"] == [-4.0, 4.0]


def test_same_input_same_bytes_and_no_overwrite(tmp_path):
    _package(tmp_path, "one")
    _package(tmp_path, "two")
    for path in (tmp_path / "one").rglob("*"):
        if path.is_file():
            assert path.read_bytes() == (tmp_path / "two" / path.relative_to(tmp_path / "one")).read_bytes()
    with pytest.raises(FileExistsError):
        _package(tmp_path, "one")


def test_c_dronelab_template_refuses_geographic_export(tmp_path):
    for target in ("sitl", "field"):
        manifest = _package(tmp_path, f"c_{target}", site=SITES / "dronelab.template.site.json", target=target)
        assert set(_states(manifest).values()) == {"BLOCKED_MISSING_DATA"}
        assert manifest["package_status"] == "PARTIAL" and not (tmp_path / f"c_{target}/plans").exists()


def test_synthetic_site_never_exports_for_the_field(tmp_path):
    manifest = _package(tmp_path, "field", target="field")
    assert set(_states(manifest).values()) == {"BLOCKED_MISSING_DATA"}
    assert "SYNTHETIC site: never a proposal for hardware" in manifest["artifacts"][0]["reasons"]


def test_d_unresolved_or_unknown_vehicle(tmp_path):
    manifest = _package(tmp_path, "d", template=TEMPLATES / "agri_poi_visit_unresolved_fleet_v1.json")
    assert _states(manifest) == {"A1": "GENERATED", "A2": "COMPATIBILITY_PENDING", "A3": "BLOCKED_MISSING_DATA"}
    assert manifest["coordination"]["status"] == "FAIL" and manifest["package_status"] == "PARTIAL"
    assert not (tmp_path / "d/plans/mini_drone_01.plan").exists()


def test_e_route_through_an_exclusion_and_rover_line_needing_planning(tmp_path):
    manifest = _package(tmp_path, "e", template=TEMPLATES / "agri_poi_visit_crossing_v1.json")
    assert _states(manifest) == {"A1": "GENERATED", "A2": "BLOCKED_VALIDATION_FAILED"}
    assert any("TREE_ROW_1" in r for r in manifest["artifacts"][1]["reasons"])
    assert manifest["ground_tasks"][0]["spatial_validation"]["status"] == "REQUIRES_PLANNING"


def test_f_site_change_makes_the_previous_approval_stale(tmp_path):
    bundle = instantiate(BASE, SITE_V1, FLEET)
    approval = approval_draft(bundle["instance"], "SITL_REHEARSAL")
    assert check_approval(approval, bundle["instance"], "SITL_REHEARSAL")["mismatches"] == ["approved_by empty"]
    approval.update(kind="SYNTHETIC_TEST_FIXTURE", approved_by="SYNTHETIC_TEST_FIXTURE (not a person)")
    first = build_package(bundle, tmp_path / "v1", target="sitl", approval=approval)
    second = _package(tmp_path, "v2", site=SITES / "synthetic_orchard_v2.site.json", approval=approval)
    assert first["approval"]["status"] == "BOUND" and second["approval"]["status"] == "STALE"
    assert first["instance_id"] != second["instance_id"]
    assert first["artifacts"][0]["mission_sha256"] != second["artifacts"][0]["mission_sha256"]
    assert "operator approval STALE" in second["deployment_blockers"] and second["deployment_ready"] is False
    assert check_approval(approval, bundle["instance"], "FIELD")["status"] == "STALE"






def test_verify_detects_tampering(tmp_path):
    _package(tmp_path, "t")
    plan = tmp_path / "t/plans/drone_01.plan"
    plan.write_text(plan.read_text().replace("-35.3633159", "-35.3633150"))
    result = verify_package(tmp_path / "t")
    assert result["status"] == "FAILED" and any("drone_01.plan" in p for p in result["problems"])
    (tmp_path / "t/extra.txt").write_text("x")
    assert "unlisted file: extra.txt" in verify_package(tmp_path / "t")["problems"]


def test_exporter_refuses_what_it_cannot_express(tmp_path):
    mission = load_mission_json("missions/examples/agri_demo_001_sector_a.json")
    with pytest.raises(ExportRefused, match="AMSL"):
        build_plan(mission, planned_home_amsl_m=None)
    photo = mission.model_copy(deep=True)
    photo.route.waypoints[0].action = "take_photo"
    ground = mission.model_copy(deep=True)
    ground.route.waypoints[0].altitude_m = 0.0
    raised = mission.model_copy(deep=True)
    raised.route.home.altitude_m = 100.0
    for bad, fragment in ((photo, "take_photo"), (ground, "keep the current altitude"), (raised, "ambiguous")):
        with pytest.raises(ExportRefused, match=fragment):
            build_plan(bad, planned_home_amsl_m=100.0)


def test_exporter_items_and_independent_verification(tmp_path):
    mission = load_mission_json("missions/examples/agri_demo_001_sector_a.json")
    plan, log = build_plan(mission, planned_home_amsl_m=100.0)
    # Literal expectations written from the sources (ArduPilot 755258db mode_auto.cpp / AP_Mission.cpp, QGC
    # plan format), not computed by build_plan: command, frame, params, coordinates and altitude.
    expected = [
        (22, 3, [0, 0, 0, None, 41.275, 1.987, 5.0]),
        (178, 2, [1, 2.778, 0, 0, 0, 0, 0]),
        (16, 3, [0, 0, 0, None, 41.27507186, 1.98695219, 5.0]),
        (16, 3, [0, 0, 0, None, 41.27514373, 1.98695219, 5.0]),
        (21, 3, [0, 0, 0, None, 41.275, 1.987, 0]),
    ]
    assert [(i["command"], i["frame"], i["params"]) for i in plan["mission"]["items"]] == expected
    assert [i["doJumpId"] for i in plan["mission"]["items"]] == [1, 2, 3, 4, 5]
    assert [i["Altitude"] for i in plan["mission"]["items"]] == [5.0, 0, 5.0, 5.0, 0]
    assert plan["mission"]["plannedHomePosition"] == [41.275, 1.987, 100.0]
    assert "not validated" in log["items"][1]["note"]
    path = tmp_path / "a.plan"
    path.write_bytes(plan_bytes(plan))
    result = verify_plan(path, mission, planned_home_amsl_m=100.0)
    assert result["status"] == "FILE_MATCHES_EXPECTATIONS" and result["max_degE7_quantization_m"] < 0.02
    assert result["compatibility"].startswith("NOT_ESTABLISHED")
    # Our importer drops TAKEOFF and reduces LAND to a waypoint: visible, never "verified".
    readback = result["importer_readback"]
    assert readback["status"] == "REDUCED" and readback["waypoint_geometry"] == "MATCH"
    assert any("TAKEOFF" in loss for loss in readback["losses"])
    assert any("NAV_LAND represented as an extra navigation waypoint" in loss for loss in readback["losses"])
    assert verify_plan(path, mission, planned_home_amsl_m=101.0)["status"] == "FAILED"


def test_no_return_lands_at_the_last_waypoint_like_the_executor(tmp_path):
    mission = load_mission_json("missions/examples/agri_demo_001_sector_a.json")
    mission.route.return_to_home = False
    plan, log = build_plan(mission, planned_home_amsl_m=100.0)
    assert plan["mission"]["items"][-1]["params"][4:6] == [41.27514373, 1.98695219]
    assert {r["element"]: r["detail"] for r in log["semantics"]}["return coordinate"].startswith("no return")


@pytest.mark.parametrize("index, field, value, fragment", [
    (0, "params", [0, 0, 0, None, 41.275, 1.987, 0], "altitude must be > 0"),
    (2, "frame", 0, "frame 0 != 3"),
    (2, "params", [0, 2, 0, None, 41.27507186, 1.98695219, 5.0], "param2 2 != 0"),
    (1, "params", [1, 2.778, -1, 0, 0, 0, 0], "param3 -1 != 0"),
    (4, "params", [0, 0, 0, None, 0, 0, 0], "lat/lon must be explicit"),
    (4, "command", 20, "not part of"),
])
def test_mavlink_expectations_catch_shared_mistakes(tmp_path, index, field, value, fragment):
    from mission_control.adapters.qgc.plan_export import check_mavlink_item
    mission = load_mission_json("missions/examples/agri_demo_001_sector_a.json")
    plan, _ = build_plan(mission, planned_home_amsl_m=100.0)
    plan["mission"]["items"][index][field] = value
    assert any(fragment in p for p in check_mavlink_item(plan["mission"]["items"][index]))
    path = tmp_path / "x.plan"
    path.write_bytes(plan_bytes(plan))
    assert verify_plan(path, mission, planned_home_amsl_m=100.0)["status"] == "FAILED"


def test_superseded_v1_package_is_reported_not_reverified():
    root = Path("evaluation/observability/agri_site_fleet_export_2026_10_27/packages/b_synthetic_orchard_v1_sitl")
    if not root.is_dir():
        pytest.skip("27/10 evidence not present in this copy")
    result = verify_package(root)
    assert result["status"] == "INTEGRITY_VERIFIED"
    assert {p["status"] for p in result["plans"]} == {"PROFILE_SUPERSEDED"}


def test_summary_shows_margin_parameters_and_approval(tmp_path):
    from mission_control.scenarios.package import summary_lines
    _package(tmp_path, "s")
    text = "\n".join(summary_lines(tmp_path / "s"))
    assert "margin NOT_ACCREDITED" in text and "WP_RADIUS_M" in text and "operator approval ABSENT" in text
    assert "importer REDUCED" in text
    report = (tmp_path / "s/export_report.md").read_text()
    assert "NOT_ACCREDITED" in report and "CONDITIONED" in report and "755258db" in report


def test_editing_declarations_in_the_template_does_not_produce_an_approved_package(tmp_path):
    data = json.loads((SITES / "dronelab.template.site.json").read_text())
    data["status"] = "VERIFIED_DECLARED"
    for section in ("local_frame", "geo_reference", "vertical_reference"):
        key = "orientation_verification" if section == "local_frame" else "verification"
        data[section][key] = "VERIFIED_DECLARED"
    edited = tmp_path / "edited.site.json"
    edited.write_text(json.dumps(data))
    manifest = build_package(instantiate(BASE, edited, FLEET), tmp_path / "e1", target="field")
    assert set(_states(manifest).values()) == {"BLOCKED_MISSING_DATA"}  # provenance TEMPLATE + no geometry
    assert manifest["layers"]["geometric_validation"] == "INVALID"
    # Even a complete, declared-verified site only yields files: approval stays a separate hash binding.
    full = json.loads(SITE_V1.read_text())
    full.update(status="VERIFIED_DECLARED", provenance={"kind": "MEASURED", "source": "test", "measured_on": "2026-10-27"})
    full["local_frame"]["orientation_verification"] = "VERIFIED_DECLARED"
    full["geo_reference"]["verification"] = full["vertical_reference"]["verification"] = "VERIFIED_DECLARED"
    unsigned = tmp_path / "unsigned.site.json"   # declared verified, but nobody is named as having confirmed it
    unsigned.write_text(json.dumps(full))
    blocked = build_package(instantiate(BASE, unsigned, FLEET), tmp_path / "e0", target="field")
    assert set(_states(blocked).values()) == {"BLOCKED_MISSING_DATA"}
    full["provenance"].update(declared_by="test", declared_on="2026-10-27")
    declared = tmp_path / "declared.site.json"
    declared.write_text(json.dumps(full))
    manifest = build_package(instantiate(BASE, declared, FLEET), tmp_path / "e2", target="field")
    assert set(_states(manifest).values()) == {"GENERATED"}
    assert manifest["approval"]["status"] == "ABSENT" and manifest["deployment_ready"] is False
    assert manifest["layers"] == {"operator_declaration": "VERIFIED_DECLARED", "measurement_provenance": "MEASURED",
                                  "geometric_validation": "VALID", "deployment_approval": "ABSENT"}


def _template(**changes):
    data = json.loads(BASE.read_text())
    data.update(changes)
    return ScenarioTemplate.model_validate(data)


def test_coordination_detects_cycles_unknown_tasks_and_bad_order():
    fleet = Fleet.model_validate_json(FLEET.read_bytes())
    base = json.loads(BASE.read_text())
    cyclic = _template(dependencies=[*base["dependencies"], {"task_id": "A1", "after": "R1", "condition": "COMPLETED"}])
    assert any("cycle" in e for e in coordination_checks(cyclic, fleet)["errors"])
    unknown = _template(dependencies=[{"task_id": "A2", "after": "A9", "condition": "COMPLETED"}])
    assert any("unknown task" in e for e in coordination_checks(unknown, fleet)["errors"])
    wrong_point = _template(dependencies=[{"task_id": "R1", "after": "A1", "condition": "POI_REACHED", "point": "POI_4"}])
    assert any("not visited" in e for e in coordination_checks(wrong_point, fleet)["errors"])
    reordered = _template(execution_order=["A2", "A1", "R1"])
    assert any("before A1" in e for e in coordination_checks(reordered, fleet)["errors"])
    tasks = json.loads(BASE.read_text())["aerial_tasks"]
    tasks[1]["vehicle_id"] = "drone_01"
    assert any("more than one task" in e for e in coordination_checks(_template(aerial_tasks=tasks), fleet)["errors"])
    tasks[1]["vehicle_id"] = "rover_01"
    assert any("air task assigned to rover" in e for e in coordination_checks(_template(aerial_tasks=tasks), fleet)["errors"])
    assert coordination_checks(_template(), fleet)["status"] == "PASS"


def test_cli_validate_and_refuse(tmp_path, capsys):
    assert main(["validate-site", str(SITE_V1)]) == 0
    assert main(["validate-site", str(SITES / "dronelab.template.site.json")]) == 1
    assert main(["validate-fleet", str(FLEET)]) == 0
    out = tmp_path / "p"
    args = ["package", "--template", str(BASE), "--site", str(SITE_V1), "--fleet", str(FLEET), "--target", "sitl",
            "--out", str(out)]
    assert main(args) == 0 and main(args) == 2
    assert main(["verify", str(out)]) == 0
    assert main(["approval-draft", "--package", str(out), "--out", str(tmp_path / "a.json")]) == 0
    assert json.loads((tmp_path / "a.json").read_text())["approved_by"] is None
    assert "COMPLETE_OFFLINE" in capsys.readouterr().out




# --- finalized Hermes missions (real r2 run, read-only) over an explicitly selected site -------------------------
R2 = Path("evaluation/observability/planning_container_real_2026_10_28_r2")
H1_BINDING = Path("evaluation/observability/agri_planning_h1_nous_2026_10_24/h1_binding.json")
SECTOR_A = "e31bd08d-19ed-440e-b815-94f8b9c062d5/0b6af58a-943c-4f06-a631-1a55d4a66d6d"
SECTOR_B = "c244d68c-819e-4324-b99a-7d299b97081d/dd6055ee-5090-40c9-98b9-d0b8cb85e93a"


def _finalized_args(out, store=R2 / "store", evidence=R2, a=SECTOR_A, b=SECTOR_B, site=SITE_V1, takeoff_a="TAKEOFF_A"):
    return ["package-finalized", "--store", str(store), *(["--hermes-evidence", str(evidence)] if evidence else []),
            "--scenario-binding", str(H1_BINDING), "--assign", f"drone_01={a}@{takeoff_a}",
            "--assign", f"drone_02={b}@TAKEOFF_B", "--rover", "rover_01@ROVER_START", "--site", str(site),
            "--fleet", str(FLEET), "--target", "sitl", "--out", str(out)]












REHEARSAL = SITES / "synthetic_hermes_rehearsal_v1.site.json"


