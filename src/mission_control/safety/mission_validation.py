"""Hermes-facing deterministic mission validation wrapper.

Loads a mission JSON file, evaluates it through the deterministic
waypoint mission graph, and emits a compact, machine-readable JSON
result via the command line.

No LLM is used for mission safety decisions; every safety verdict is
produced by the deterministic models/sessions pipeline
(``evaluate_structured_mission`` below).

When ``--export-qgc`` is supplied the wrapper additionally exports a
QGroundControl ``.plan`` file for the validated mission:

* FEASIBLE  -> APPROVED  ->  ``<mission_id>.plan``
* NOT FEASIBLE -> BLOCKED ->  ``<mission_id>_candidate.plan``

The export uses the strict exporter (``mission_control.domain.qgc.plan_export``). A mission
without an AMSL source for its planned home is REFUSED: ``qgc_plan_path`` is
null and ``qgc_export`` gives the reasons.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
from pathlib import Path

from pydantic import ValidationError

from mission_control.persistence.json_loader import load_mission_json
from mission_control.domain.mission import MissionDefinition
from mission_control.safety.waypoint_graph import (
    waypoint_mission_graph,
)
from mission_control.domain.qgc.exporter import (
    ExportRefused,
    export_qgroundcontrol_plan,
)
from mission_control.domain.qgc.plan_export import (
    PROFILE as QGC_PROFILE,
)


def evaluate_structured_mission(
    mission: MissionDefinition,
    *,
    re_evaluation: bool = False,
) -> dict:
    if re_evaluation:
        print(
            "\n[LANGGRAPH] "
            "Re-evaluating mission..."
        )

    else:
        print(
            "\n[LANGGRAPH] Running waypoint "
            "mission graph..."
        )

    final_state = (
        waypoint_mission_graph.invoke(
            {
                "mission": mission,
            }
        )
    )

    print(
        "\nAGENT:"
    )

    print(
        final_state[
            "final_report"
        ]
    )

    return final_state


def export_validated_mission_plan(
    mission: MissionDefinition,
    final_state: dict,
    *,
    output_directory: str | Path | None = None,
) -> dict:
    """Export a QGroundControl .plan for a validated mission.

    ``output_directory`` defaults to ``missions/generated``.  When
    provided it overrides the destination so callers (e.g. the
    Hermes wrapper and tests) can target a temporary directory.

    Returns a dict with ``execution_status`` (APPROVED / BLOCKED),
    ``qgc_plan_path`` (Path or None) and ``qgc_export`` (EXPORTED /
    REFUSED / FAILED with reasons). Missions from this session carry
    no AMSL for the planned home, so the strict exporter refuses them
    instead of writing a placeholder; earlier files are listed, not
    deleted.
    """
    mission_status = final_state.get(
        "mission_status",
        "UNKNOWN",
    )
    if output_directory is None:
        output_directory = Path(
            "missions/generated"
        )
    else:
        output_directory = Path(
            output_directory
        )

    output_directory.mkdir(
        parents=True,
        exist_ok=True,
    )

    approved_path = (
        output_directory
        / f"{mission.mission_id}.plan"
    )

    candidate_path = (
        output_directory
        / (
            f"{mission.mission_id}"
            "_candidate.plan"
        )
    )

    if mission_status == "FEASIBLE":
        file_path = approved_path
        stale_path = candidate_path
        execution_status = "APPROVED"

    else:
        file_path = candidate_path
        stale_path = approved_path
        execution_status = "BLOCKED"

    earlier = sorted(
        str(path)
        for path in (approved_path, candidate_path)
        if path.exists()
    )

    try:
        saved_path = (
            export_qgroundcontrol_plan(
                mission=mission,
                file_path=file_path,
            )
        )

    except ExportRefused as refusal:
        print(
            "\n[QGC EXPORT REFUSED] No .plan written:"
        )
        for reason in refusal.reasons:
            print(
                f"- {reason}"
            )
        if earlier:
            print(
                "Earlier .plan files (not from this "
                f"operation) remain: {', '.join(earlier)}"
            )
        return {
            "execution_status": execution_status,
            "qgc_plan_path": None,
            "qgc_export": {
                "status": "REFUSED",
                "profile": QGC_PROFILE,
                "reasons": refusal.reasons,
                "earlier_files_not_from_this_operation": earlier,
            },
        }

    except Exception as error:  # noqa: BLE001
        print(
            "\n[QGC EXPORT ERROR]"
        )
        print(
            error
        )
        return {
            "execution_status": execution_status,
            "qgc_plan_path": None,
            "qgc_export": {
                "status": "FAILED",
                "profile": QGC_PROFILE,
                "reasons": [str(error)],
                "earlier_files_not_from_this_operation": earlier,
            },
        }

    stale_path.unlink(
        missing_ok=True
    )

    print(
        "\n[QGC EXPORT] "
        "QGroundControl plan generated."
    )
    print(
        f"Plan: {saved_path}"
    )
    print(
        "Execution status: "
        f"{execution_status}"
    )

    return {
        "execution_status": execution_status,
        "qgc_plan_path": saved_path,
        "qgc_export": {
            "status": "EXPORTED",
            "profile": QGC_PROFILE,
            "reasons": [],
            "earlier_files_not_from_this_operation": [],
        },
    }


# ---------------------------------------------------------------------------
# Result keys (kept as module-level constants so tests can reference them)
# ---------------------------------------------------------------------------
MISSION_ID = "mission_id"
MISSION_STATUS = "mission_status"
EXECUTION_STATUS = "execution_status"
QGC_PLAN_PATH = "qgc_plan_path"
FAILURE_REASONS = "failure_reasons"
ERRORS = "errors"
REPLAN_STATUS = "replan_status"
REPLAN_ACTIONS = "replan_actions"


def _empty_result() -> dict[str, object]:
    """Create a result dict with all required keys initialised."""
    return {
        MISSION_ID: None,
        MISSION_STATUS: "UNKNOWN",
        EXECUTION_STATUS: None,
        QGC_PLAN_PATH: None,
        FAILURE_REASONS: [],
        ERRORS: [],
        REPLAN_STATUS: "",
        REPLAN_ACTIONS: [],
    }


def _derive_execution_status(
    mission_status: str,
) -> str | None:
    """Map a mission_status to an execution_status.

    FEASIBLE -> APPROVED, NOT FEASIBLE -> BLOCKED, otherwise None.
    """
    if mission_status == "FEASIBLE":
        return "APPROVED"
    if mission_status == "NOT FEASIBLE":
        return "BLOCKED"
    return None


def validate_mission(
    mission: MissionDefinition,
    *,
    export_qgc: bool = False,
    output_dir: str | None = None,
) -> dict[str, object]:
    """Evaluate an already-loaded mission deterministically.

    All human-readable stdout produced by the evaluation pipeline is
    captured and discarded so that callers receive only the machine-
    readable result.

    When *export_qgc* is true a QGroundControl ``.plan`` file is
    exported via ``export_validated_mission_plan`` and the
    ``execution_status`` / ``qgc_plan_path`` fields are populated.
    """
    captured = io.StringIO()
    with contextlib.redirect_stdout(captured):
        final_state = evaluate_structured_mission(mission)

        export_meta = None
        if export_qgc:
            export_meta = export_validated_mission_plan(
                mission=mission,
                final_state=final_state,
                output_directory=output_dir,
            )

    result = _empty_result()
    result[MISSION_ID] = mission.mission_id
    result[MISSION_STATUS] = final_state.get(
        MISSION_STATUS, "UNKNOWN"
    )
    result[FAILURE_REASONS] = final_state.get(
        FAILURE_REASONS, []
    )
    result[ERRORS] = final_state.get(ERRORS, [])
    result[REPLAN_STATUS] = final_state.get(
        REPLAN_STATUS, ""
    )
    result[REPLAN_ACTIONS] = final_state.get(
        REPLAN_ACTIONS, []
    )

    # Always derive execution_status from the safety verdict.
    result[EXECUTION_STATUS] = _derive_execution_status(
        result[MISSION_STATUS]
    )

    if export_meta is not None:
        result[EXECUTION_STATUS] = export_meta[
            "execution_status"
        ]
        qgc_path = export_meta.get("qgc_plan_path")
        result[QGC_PLAN_PATH] = (
            str(qgc_path) if qgc_path is not None else None
        )
        # EXPORTED / REFUSED / FAILED and why: a null path is never silent.
        result["qgc_export"] = export_meta.get("qgc_export")

    return result


def validate_mission_file(
    mission_path: str,
    *,
    export_qgc: bool = False,
    output_dir: str | None = None,
) -> dict[str, object]:
    """Load a mission JSON file and validate it deterministically.

    Load-time errors (missing file, malformed JSON, invalid schema) are
    captured in the ``errors`` list and the ``mission_status`` is set
    to ``ERROR`` or ``INVALID`` accordingly.

    When *export_qgc* is true a QGroundControl ``.plan`` file is
    exported alongside validation (see ``validate_mission``).
    """
    result = _empty_result()

    try:
        mission = load_mission_json(mission_path)
    except FileNotFoundError as exc:
        result[MISSION_STATUS] = "ERROR"
        result[ERRORS].append(
            f"File not found: {exc}"
        )
        return result
    except (ValueError, ValidationError) as exc:
        result[MISSION_STATUS] = "INVALID"
        result[ERRORS].append(str(exc))
        return result

    return validate_mission(
        mission,
        export_qgc=export_qgc,
        output_dir=output_dir,
    )


def main(
    argv: list[str] | None = None,
) -> int:
    """Command-line entry point.

    Prints a single JSON object to stdout and nothing else.
    """
    parser = argparse.ArgumentParser(
        prog=(
            "python -m mission_control.safety.mission_validation"
        ),
        description=(
            "Deterministic mission validation wrapper. Loads a "
            "mission JSON file and evaluates it through the "
            "deterministic waypoint mission graph, printing a "
            "compact JSON result. No LLM is used for safety. "
            "Use --export-qgc to additionally export a "
            "QGroundControl .plan file."
        ),
    )
    parser.add_argument(
        "--mission",
        required=True,
        help="Path to the mission JSON file to validate.",
    )
    parser.add_argument(
        "--export-qgc",
        action="store_true",
        default=False,
        help=(
            "Attempt a strict QGroundControl .plan export "
            "alongside validation (APPROVED: <mission_id>.plan, "
            "BLOCKED: <mission_id>_candidate.plan). Refused, with "
            "reasons in qgc_export, when no planned-home AMSL exists."
        ),
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help=(
            "Directory for exported .plan files. "
            "Defaults to missions/generated."
        ),
    )
    args = parser.parse_args(argv)

    result = validate_mission_file(
        args.mission,
        export_qgc=args.export_qgc,
        output_dir=args.output_dir,
    )
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
