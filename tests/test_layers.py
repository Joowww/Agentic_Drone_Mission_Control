"""Dependency direction between the layers of src/mission_control (see docs/ARCHITECTURE.md).

A module may import layers with a lower or equal rank. KNOWN lists the imports that break the rule today; the
test fails on any new one, and also when a listed one disappears (remove it from KNOWN: the debt was paid).
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "src" / "mission_control"
RANK = {"paths": 0, "resources": 0, "domain": 1, "sandbox": 1, "safety": 2, "persistence": 2, "planning": 3, "multiagent": 3, "tracing": 3,
        "authorization": 3, "execution": 4, "observation": 5, "supervisor": 5, "adapters": 6, "scenarios": 6,
        "interactive": 6, "planner": 6, "interfaces": 7}
KNOWN = {
    "multiagent/orchestrator.py -> mission_control.supervisor",
    "authorization/human_authorization.py -> mission_control.execution",
    "domain/scenario.py -> mission_control.planning.inference",
    "execution/rover_contract.py -> mission_control.adapters.qgc",
    "observation/fleet_replay.py -> mission_control.adapters.safeflight",
    "observation/live.py -> mission_control.adapters.safeflight",
    "observation/replay.py -> mission_control.adapters.safeflight",
    "planning/agents/drone.py -> mission_control.adapters.qgc",
    "planning/agents/tools.py -> mission_control.adapters.qgc",
    "planning/inference/runtime.py -> mission_control.supervisor.agent_exchange",
    "planning/mission_adapter.py -> mission_control.adapters.qgc",
    "planning/mission_artifacts.py -> mission_control.adapters.hermes",
    "planning/mission_inputs.py -> mission_control.adapters.qgc",
    "planning/mission_revisions.py -> mission_control.interactive.update_service",
    "safety/mission_validation.py -> mission_control.adapters.files",
    "safety/mission_validation.py -> mission_control.interactive.session",
    "safety/plan_analysis.py -> mission_control.tracing.trace",
    "safety/risk_signals.py -> mission_control.planning.inference",
    "supervisor/executor_preparation.py -> mission_control.adapters.qgc",
    "supervisor/graph.py -> mission_control.adapters.qgc",
    "supervisor/qgc_input.py -> mission_control.adapters.qgc",
}


def violations():
    found = set()
    for path in sorted(ROOT.rglob("*.py")):
        parts = path.relative_to(ROOT).parts
        layer = parts[0] if len(parts) > 1 else path.stem
        if layer not in RANK:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                modules = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                modules = [node.module]
            else:
                continue
            for module in modules:
                if module.startswith("mission_control."):
                    target = module.split(".")[1]
                    if target in RANK and RANK[target] > RANK[layer]:
                        found.add(f"{path.relative_to(ROOT).as_posix()} -> {'.'.join(module.split('.')[:3])}")
    return found


def test_every_top_level_package_has_a_rank():
    packages = {p.name for p in ROOT.iterdir() if p.is_dir() and p.name != "__pycache__"}
    assert packages <= set(RANK), packages - set(RANK)


def test_no_new_upward_dependency():
    assert violations() - KNOWN == set()


def test_known_debt_is_current():
    assert KNOWN - violations() == set()
