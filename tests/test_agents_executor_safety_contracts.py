"""The three agent/executor safety contracts: backend-bound approvals, persistent supersession, live admission.

No SITL, no MAVLink, no network. Accredited REAL_SITL stand-ins never open a link.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time
import types

import pytest

from mission_control.execution import coordinator as mv
from mission_control.authorization import admission
from mission_control.authorization import approval
from mission_control.supervisor.graph import Supervisor
from tests.sitl_operator_approvals import operator_records


@pytest.fixture(autouse=True)
def _signed_operator_trust(monkeypatch):
    """OPERATIONAL approvals are signed envelopes: install the TEST trust store of tests/sitl_operator_approvals."""
    from tests.sitl_operator_approvals import use_test_trust
    use_test_trust(monkeypatch)

ROOT = Path(__file__).resolve().parents[1]
SCENARIO = ROOT / "multiagent/fixtures/supervisor/sitl_joint_native.scenario.json"
TEXT = ("Planifica una inspección de la zona con dos drones y un rover. Divide la zona en dos sectores aéreos y el "
        "rover visita tres puntos terrestres a 0,5 m/s como máximo, con tramos de 6 m como máximo, sin volver al origen.")
RECORDED = ROOT / "evaluation/multivehicle_sitl_runs/telemetry/EXE-d068372b60b9"


class Accredited(mv.DeterministicSimAdapter):
    """Accredited like the MAVLink adapter; records every open so a refusal can be proven before any link."""
    data_kind = "REAL_SITL"

    def __init__(self):
        super().__init__()
        self.opened = []

    def accreditation(self):
        return {"backend": "ARDUPILOT_SITL", "network_interfaces": ["lo"]}

    def open(self, vid, binding, execution_id):
        self.opened.append(vid)
        return super().open(vid, binding, execution_id)


@pytest.fixture(scope="module")
def missions(tmp_path_factory):
    root = tmp_path_factory.mktemp("missions")
    a = Path(Supervisor(SCENARIO, out_root=root / "a").plan(TEXT)["mission_dir"])
    b = Path(Supervisor(SCENARIO, out_root=root / "b").plan(TEXT)["mission_dir"])
    return a, b


def manifest(m):
    return json.loads((m / "manifest.json").read_bytes())


def fixture_records(mission, execution_id, now=None):
    now = now or datetime.now(timezone.utc)
    man = manifest(mission)
    return {v["vehicle_id"]: approval.record(man, v["vehicle_id"], operator_id="offline-test-fixture",
                                             session_id=execution_id, session_expires_at=now + timedelta(hours=1),
                                             at=now, valid_for_s=600, statement="OFFLINE TEST ONLY",
                                             source="TEST_FIXTURE") for v in man["vehicles"]}


def legacy(mission, execution_id):
    man = manifest(mission)
    return {v["vehicle_id"]: mv.approve(man["mission_id"], v["vehicle_id"], v["plan"]["sha256"], execution_id, "op")
            for v in man["vehicles"]}


# ------------------------------------------------------------------ 1. backend-bound approvals
@pytest.mark.parametrize("records", [fixture_records, legacy])
def test_offline_approvals_never_open_a_real_sitl_vehicle(missions, records, tmp_path):
    mission = missions[0]
    ex = mv.new_execution_id()
    adapter = Accredited()
    r = mv.run_mission(mission, adapter, records(mission, ex), execution_id=ex, out_root=tmp_path / "runs",
                       rover_profile="SITL_NATIVE")
    assert adapter.opened == [] and r["commands_delivered"] == 0
    assert [r["vehicles"][v]["status"] for v in ("drone_01", "drone_02")] == ["REFUSED", "REFUSED"]
    assert r["vehicles"]["rover_01"]["status"] == "BLOCKED_DEPENDENCY"
    refusals = [d for d in r["decisions"] if d["decision"] == "APPROVAL_REFUSED"]
    expected = ("FIXTURE_APPROVAL_NOT_ACCEPTED_IN_OPERATIONAL_MODE" if records is fixture_records
                else "OFFLINE_FIXTURE_NOT_ACCEPTED_FOR_REAL_SITL")
    assert refusals and all(any(p.startswith(expected) for p in d["problems"]) for d in refusals)
    start = next(d for d in r["decisions"] if d["decision"] == "RUN_START")
    assert start["approval_mode"] == "OPERATIONAL"


def test_the_same_fixture_still_reaches_the_deterministic_adapter_only(missions, tmp_path):
    mission = missions[0]
    ex = mv.new_execution_id()
    r = mv.run_mission(mission, mv.DeterministicSimAdapter(), fixture_records(mission, ex), execution_id=ex,
                       out_root=tmp_path / "runs", rover_profile="SITL_NATIVE")
    assert r["global"] == "COMPLETED_SIMULATED_ADAPTERS" and r["data_kind"] == "SIMULATED_ADAPTER"
    assert next(d for d in r["decisions"] if d["decision"] == "RUN_START")["approval_mode"] == "OFFLINE_TEST"


def test_operator_records_are_admitted_for_real_sitl_and_bound_to_their_execution(missions, tmp_path):
    mission = missions[0]
    ex, other = mv.new_execution_id(), mv.new_execution_id()
    adapter = Accredited()
    mv.run_mission(mission, adapter, operator_records(mission, ex), execution_id=ex, out_root=tmp_path / "runs",
                   rover_profile="SITL_NATIVE")
    assert set(adapter.opened) >= {"drone_01", "drone_02"}
    second = Accredited()
    r = mv.run_mission(mission, second, operator_records(mission, ex), execution_id=other, out_root=tmp_path / "runs",
                       rover_profile="SITL_NATIVE")
    assert second.opened == [] and r["vehicles"]["drone_01"]["status"] == "REFUSED"


def test_an_approval_serialised_and_reloaded_keeps_its_mode(missions, tmp_path):
    mission = missions[0]
    ex = mv.new_execution_id()
    reloaded = json.loads(json.dumps(fixture_records(mission, ex)))
    adapter = Accredited()
    mv.run_mission(mission, adapter, reloaded, execution_id=ex, out_root=tmp_path / "runs", rover_profile="SITL_NATIVE")
    assert adapter.opened == []


# ------------------------------------------------------------------ 2. persistent supersession
def _run_in_new_process(mission, runs, kind):
    code = f"""
import json, sys
from pathlib import Path
sys.path.insert(0, {str(ROOT)!r})
from mission_control.execution import coordinator as mv
from tests.sitl_operator_approvals import operator_records, use_test_trust; use_test_trust()
from tests.test_agents_executor_safety_contracts import Accredited, fixture_records
mission = Path({str(mission)!r}); ex = mv.new_execution_id()
adapter = Accredited() if {kind!r} == 'REAL_SITL' else mv.DeterministicSimAdapter()
records = operator_records(mission, ex) if {kind!r} == 'REAL_SITL' else fixture_records(mission, ex)
r = mv.run_mission(mission, adapter, records, execution_id=ex, out_root=Path({str(runs)!r}), rover_profile='SITL_NATIVE')
print(json.dumps({{'global': r['global'], 'opened': getattr(adapter, 'opened', None),
                  'refusals': [d['problems'] for d in r['decisions'] if d['decision'] == 'APPROVAL_REFUSED']}}))
"""
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def _tree_sha(path):
    return {str(p.relative_to(path)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(path.rglob("*")) if p.is_file()}


@pytest.mark.parametrize("kind", ["SIMULATED_ADAPTER", "REAL_SITL"])
def test_supersession_survives_a_restart_and_refuses_the_old_plan(missions, tmp_path, kind):
    old, new = missions
    runs = tmp_path / "runs"
    before = _tree_sha(old)
    record = mv.supersede(runs, manifest(old), new_manifest=manifest(new), reason="REPLANNED_AFTER_ROUTE_FAULT")
    assert record["superseded_by_mission_id"] == manifest(new)["mission_id"]
    result = _run_in_new_process(old, runs, kind)                       # a fresh process: nothing held in memory
    assert not result["global"].startswith("COMPLETED") and result["opened"] in (None, [])
    assert all(any(p.startswith("MANIFEST_SUPERSEDED") for p in probs) for probs in result["refusals"])
    assert len(result["refusals"]) == 2                                  # both drones; the rover stays blocked
    assert _tree_sha(old) == before                                     # nothing of the old mission was touched
    assert _run_in_new_process(new, runs, "SIMULATED_ADAPTER")["global"] == "COMPLETED_SIMULATED_ADAPTERS"


def test_supersession_is_write_once_and_a_damaged_record_fails_closed(missions, tmp_path):
    old, new = missions
    runs = tmp_path / "runs"
    first = mv.supersede(runs, manifest(old), new_manifest=manifest(new), reason="REPLANNED")
    again = mv.supersede(runs, manifest(old), new_manifest=manifest(new), reason="OTHER")
    assert again == first
    with pytest.raises(ValueError):
        mv.supersede(runs, manifest(old), new_manifest=manifest(old), reason="SAME")
    (runs / mv.SUPERSEDED_DIR / (manifest(old)["manifest_sha256"] + ".json")).write_text("{damaged")
    assert mv.superseded(runs, manifest(old))["reason"] == "UNREADABLE_SUPERSESSION_RECORD"


def test_a_stale_approval_of_the_old_manifest_is_refused_on_the_new_one(missions):
    old, new = missions
    ex = mv.new_execution_id()
    rec = fixture_records(old, ex)["drone_01"]
    man = manifest(new)
    v = next(x for x in man["vehicles"] if x["vehicle_id"] == "drone_01")
    problems = mv.check_approval(rec, mission_id=man["mission_id"], vehicle_id="drone_01",
                                 plan_sha256=v["plan"]["sha256"], execution_id=ex, manifest=man)
    assert "MISSION_ID_MISMATCH" in problems and "MANIFEST_SHA256_MISMATCH" in problems


# ------------------------------------------------------------------ 3. observation-based admission
BINDING = mv.BASELINE_FLEET["drone_01"]


def live(now, **over):
    hb = types.SimpleNamespace(type=2, autopilot=3, get_srcSystem=lambda: 1)
    v = types.SimpleNamespace(
        hb=hb, version=types.SimpleNamespace(board_version=0, vendor_id=0, product_id=0, uid=0),
        params={"MAV_SYSID": 1.0, "SIM_SPEEDUP": 1.0, "FS_GCS_ENABLE": 1.0}, ekf_flags=0x10,
        sys_status=types.SimpleNamespace(onboard_control_sensors_health=0x10000000), gps_fix=6,
        home=object(), last_hb=now - 0.5, armed=lambda: False)
    for k, x in over.items():
        setattr(v, k, x)
    return admission.observation("drone_01", BINDING, v, execution_id="EXE-aaaaaaaaaaaa", observed_monotonic=now)


def check(obs, now):
    return admission.check(obs, vehicle_id="drone_01", binding=BINDING, execution_id="EXE-aaaaaaaaaaaa",
                           now_monotonic=now)


def test_a_live_current_bound_disarmed_ready_vehicle_is_admitted():
    now = time.monotonic()
    assert check(live(now), now) == []


@pytest.mark.parametrize("change,reason", [
    (dict(last_hb=-100.0), "STALE_OR_FOREIGN_CLOCK_OBSERVATION"),
    (dict(armed=lambda: True), "NOT_DISARMED"),
    (dict(gps_fix=2), "NOT_READY"),
    (dict(home=None), "NOT_READY"),
    (dict(ekf_flags=0x410), "NOT_READY"),
    (dict(params={"MAV_SYSID": 2.0, "SIM_SPEEDUP": 1.0, "FS_GCS_ENABLE": 1.0}), "SYSID_MISMATCH"),
    (dict(params={"MAV_SYSID": 1.0, "FS_GCS_ENABLE": 1.0}), "NOT_SITL_PROVENANCE"),
    (dict(params={"MAV_SYSID": 1.0, "SIM_SPEEDUP": 1.0}), "FAILSAFE_STATE_UNKNOWN"),
    (dict(version=types.SimpleNamespace(board_version=0, vendor_id=4660, product_id=0, uid=0)), "NOT_SITL_PROVENANCE"),
])
def test_each_missing_live_condition_refuses_admission(change, reason):
    now = time.monotonic()
    assert any(r.startswith(reason) for r in check(live(now, **change), now))


def test_no_observation_and_another_execution_are_refused():
    now = time.monotonic()
    assert check(None, now) == ["NO_ADMISSION_OBSERVATION"]
    obs = live(now)
    assert "OBSERVATION_BELONGS_TO_ANOTHER_VEHICLE_OR_EXECUTION" in admission.check(
        obs, vehicle_id="drone_01", binding=BINDING, execution_id="EXE-bbbbbbbbbbbb", now_monotonic=now)


def test_recorded_admissions_of_a_real_sitl_run_never_admit_a_new_execution():
    """The authentic ADMITTED lines of EXE-d068372b60b9 (real SITL, 28/11) are history, not current observations."""
    now = time.monotonic()
    lines = [json.loads(l) for f in sorted(RECORDED.glob("*.events.jsonl")) for l in f.read_text().splitlines()]
    admitted = [e for e in lines if e.get("event") == "ADMITTED"]
    assert {e["vehicle_id"] for e in admitted} == {"drone_01", "drone_02", "rover_01"}
    for e in admitted:
        b = mv.BASELINE_FLEET[e["vehicle_id"]]
        obs = admission.from_recorded_event(e, vehicle_id=e["vehicle_id"], execution_id="EXE-aaaaaaaaaaaa")
        problems = admission.check(obs, vehicle_id=e["vehicle_id"], binding=b, execution_id="EXE-aaaaaaaaaaaa",
                                   now_monotonic=now)
        assert any(p.startswith("NOT_A_LIVE_OBSERVATION") for p in problems)
        assert "STALE_OR_FOREIGN_CLOCK_OBSERVATION" in problems
