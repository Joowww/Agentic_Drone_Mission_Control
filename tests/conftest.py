from pathlib import Path

import pytest

from mission_control.adapters.qgc.plan_import import (
    load_qgroundcontrol_plan,
)
from mission_control.adapters.qgc.import_context import (
    QGroundControlImportContext,
)

PROJECT_ROOT = (
    Path(__file__)
    .resolve()
    .parents[1]
)


@pytest.fixture
def qgc_plan_path() -> Path:
    return (
        PROJECT_ROOT
        / "missions"
        / "qgroundcontrol_examples"
        / "simple_field_mission.plan"
    )


@pytest.fixture
def qgc_context() -> QGroundControlImportContext:
    return QGroundControlImportContext(
        battery_percent=82.0,
        battery_consumption_percent_per_minute=0.8,
        wind_speed_kmh=12.0,
        wind_direction_from_deg=0.0,
        minimum_battery_reserve_percent=20.0,
        maximum_wind_speed_kmh=30.0,
        maximum_altitude_m=120.0,
    )


@pytest.fixture
def qgc_import_result(
    qgc_plan_path,
    qgc_context,
):
    return load_qgroundcontrol_plan(
        file_path=str(
            qgc_plan_path
        ),
        context=qgc_context,
    )


@pytest.fixture
def qgc_mission(
    qgc_import_result,
):
    return (
        qgc_import_result
        .mission
        .model_copy(
            deep=True
        )
    )

@pytest.fixture(autouse=True)
def isolated_vehicle_lock(tmp_path, monkeypatch):
    # Never create or clear a real vehicle restriction from offline tests.
    import ros2_gazebo.vehicle_execution_lock as vehicle_lock
    monkeypatch.setattr(vehicle_lock, "LOCK_ROOT", tmp_path / "vehicle_locks")


@pytest.fixture(autouse=True)
def isolated_demo_restoration_debt(tmp_path, monkeypatch):
    # The real restoration-owed marker of the rover demo must never leak into offline tests (nor be written by them).
    import ros2_gazebo.rover_demo_target as demo_target
    monkeypatch.setattr(demo_target, "OWED", tmp_path / "restoration-owed.json")


# ---------------------------------------------------------------- tests that need gitignored local artifacts
# A clean checkout does not contain the Oct-Nov rover session artifacts (gitignored, ~7.7 GB). The tests listed in
# tests/local_artifact_tests.txt read them; there they are SKIPPED with an explicit reason instead of failing as if
# the code had regressed. Where the artifacts exist (the original checkout) they run normally.
_LOCAL_ARTIFACT_ROOTS = ("gazebo/ros2_gazebo/sim/results/rover_xrce_trial_2026_10_24", "evaluation/operations",
                         "missions/generated/simulation_lifecycle")


def pytest_collection_modifyitems(config, items):
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    missing = [p for p in _LOCAL_ARTIFACT_ROOTS if not (root / p).exists()]
    if not missing:
        return
    listed = {line.strip() for line in (root / "tests/local_artifact_tests.txt").read_text().splitlines()
              if line.strip() and not line.startswith("#")}
    marker = pytest.mark.skip(reason=f"needs gitignored local artifacts absent here: {missing}")
    for item in items:
        if item.nodeid in listed:
            item.add_marker(marker)
