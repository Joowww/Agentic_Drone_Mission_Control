"""Dependency direction between the layers of src/mission_control.

A module may import only layers with a lower or equal rank. There are no exceptions.
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "src" / "mission_control"
RANK = {"paths": 0, "resources": 0, "domain": 1, "sandbox": 1, "safety": 2, "persistence": 2, "planning": 3, "multiagent": 3, "tracing": 3,
        "authorization": 3, "execution": 4, "observation": 5, "supervisor": 5, "adapters": 6, "scenarios": 6,
        "interactive": 6, "planner": 6, "interfaces": 7}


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


def test_no_module_imports_a_higher_layer():
    assert violations() == set()
