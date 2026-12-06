"""plannedHomePosition must be three finite numbers: a null or non-numeric value is a ValueError, never a TypeError.

Pre-existing defect found 2026-11-13 (not part of D1/D2): `float(None)` raised TypeError, which escapes every caller
that handles the importer's structural errors as ValueError (mission_inputs.from_qgc_plan, the exporter readback,
plan_semantics, main.py).
"""
import hashlib
import json

import pytest

from mission_control.adapters.qgc.plan_import import load_qgroundcontrol_plan


def _variant(tmp_path, qgc_plan_path, index, value):
    data = json.loads(qgc_plan_path.read_text(encoding="utf-8"))
    data["mission"]["plannedHomePosition"][index] = value
    plan = tmp_path / "home.plan"
    plan.write_text(json.dumps(data), encoding="utf-8")
    return plan


@pytest.mark.parametrize("index,name", [(0, "latitude"), (1, "longitude"), (2, "altitude")])
@pytest.mark.parametrize("value", [None, True, "584", [584], float("nan"), float("inf")])
def test_a_home_value_that_is_not_a_finite_number_is_a_clear_value_error(tmp_path, qgc_plan_path, qgc_context, index,
                                                                         name, value):
    plan = _variant(tmp_path, qgc_plan_path, index, value)
    before = hashlib.sha256(plan.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match=f"plannedHomePosition {name} is not a finite number"):
        load_qgroundcontrol_plan(file_path=str(plan), context=qgc_context)
    assert hashlib.sha256(plan.read_bytes()).hexdigest() == before


@pytest.mark.parametrize("value", [0, 0.0, -12.5, 584])
def test_numeric_home_altitudes_still_import(tmp_path, qgc_plan_path, qgc_context, value):
    plan = _variant(tmp_path, qgc_plan_path, 2, value)
    result = load_qgroundcontrol_plan(file_path=str(plan), context=qgc_context)
    assert result.planned_home_amsl_m == float(value)
