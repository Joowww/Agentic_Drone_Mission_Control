"""Inventory of the repository's own Python source (read-only): one row per module.

    python -m tools.repo_inventory [--markdown] [--json OUT]

For every tracked ``.py`` outside ``tests/``, ``evaluation/`` and sealed result folders it reports: path, lines, the
first sentence of the module docstring, the project modules it imports, the project modules that import it, the test
files that import it, whether it has a command-line entry, and a state derived from explicit rules (documented in
docs/INVENTARIO_TECNICO.md). Nothing is executed or imported: the source is parsed with ``ast``.
"""
from __future__ import annotations

import argparse
import ast
from collections import defaultdict
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED_PREFIXES = ("tests/", "evaluation/", "simulation/ros2_gazebo/results/", "multiagent/benchmark/results/",
                     "experiments/agent_sandbox/results/")


def tracked_python() -> list[str]:
    out = subprocess.run(["git", "ls-files", "*.py"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return sorted(p for p in out.split() if not p.startswith(EXCLUDED_PREFIXES))


def module_name(path: str) -> str:
    p = path[:-3].replace("/", ".")
    return p[: -len(".__init__")] if p.endswith(".__init__") else p


def _imports(tree: ast.AST, own: str) -> set[str]:
    found = set()
    pkg = own.rsplit(".", 1)[0] if "." in own else ""
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            found.update(a.name for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            base = n.module or ""
            if n.level:
                parts = own.split(".")[: -n.level] if not own.endswith("__init__") else own.split(".")[: -n.level + 1]
                base = ".".join(parts + ([base] if base else []))
            found.add(base)
            found.update(f"{base}.{a.name}" for a in n.names)
    return found


def state(path: str, doc: str, tests: int, importers: int, cli: bool) -> str:
    low = doc.lower()
    if path.endswith("__init__.py") and not doc:
        return "PAQUETE"
    if path.startswith("experiments/"):
        return "EXPERIMENTAL"
    if "gazebo" in path or "gz_" in path:
        return "EXPERIMENTAL (Gazebo NO-GO)"
    if any(w in low for w in ("superseded", "deprecated", "obsolete", "legacy", "retired")):
        return "HISTÓRICO/OBSOLETO"
    if "simulation/ros2_gazebo/" in path:
        return "PARCIAL (simulador ROS 2)"
    if tests and (importers or cli):
        return "FUNCIONAL (probado)"
    if tests:
        return "FUNCIONAL (probado, sin consumidor interno)"
    if importers or cli:
        return "FUNCIONAL (sin test directo)"
    return "SIN USO DETECTADO"


def build() -> list[dict]:
    files = tracked_python()
    names = {module_name(p): p for p in files}
    info, imported_by = {}, defaultdict(set)
    for p in files:
        src = (ROOT / p).read_text(encoding="utf-8", errors="replace")
        try:
            tree = ast.parse(src)
        except SyntaxError:
            info[p] = {"doc": "(no analizable)", "deps": set(), "cli": False, "lines": src.count("\n")}
            continue
        doc = (ast.get_docstring(tree) or "").strip().split("\n\n")[0].replace("\n", " ")
        own = module_name(p)
        deps = {names[m] for m in _imports(tree, own) if m in names and names[m] != p}
        cli = "__main__" in src or p.endswith("__main__.py")
        info[p] = {"doc": doc, "deps": deps, "cli": cli, "lines": src.count("\n") + 1}
        for d in deps:
            imported_by[d].add(p)
    tests = defaultdict(set)
    for t in subprocess.run(["git", "ls-files", "tests/*.py"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split():
        try:
            tree = ast.parse((ROOT / t).read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        for m in _imports(tree, module_name(t)):
            if m in names:
                tests[names[m]].add(t)
    rows = []
    for p in files:
        i = info[p]
        rows.append({"path": p, "lines": i["lines"], "purpose": i["doc"][:220], "imports": sorted(i["deps"]),
                     "imported_by": sorted(imported_by[p]), "tests": sorted(tests[p]), "cli": i["cli"],
                     "state": state(p, i["doc"], len(tests[p]), len(imported_by[p]), i["cli"])})
    return rows


def markdown(rows: list[dict]) -> str:
    out, area = [], None
    for r in rows:
        a = r["path"].split("/")[0] if "/" in r["path"] else "(raíz)"
        if a != area:
            area = a
            out += ["", f"### `{a}/`" if a != "(raíz)" else "### Raíz", "",
                    "| Módulo | Líneas | Responsabilidad (docstring) | Importa | Importado por | Tests | CLI | Estado |",
                    "|---|---:|---|---:|---:|---:|---|---|"]
        purpose = (r["purpose"] or "—").replace("|", "\\|")
        out.append(f"| `{r['path']}` | {r['lines']} | {purpose} | {len(r['imports'])} | {len(r['imported_by'])} | "
                   f"{len(r['tests'])} | {'sí' if r['cli'] else '—'} | {r['state']} |")
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--markdown", action="store_true")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args(argv)
    rows = build()
    if a.json:
        a.json.write_text(json.dumps(rows, indent=2, ensure_ascii=False))
    if a.markdown:
        print(markdown(rows))
    else:
        from collections import Counter
        print(json.dumps({"modules": len(rows), "states": Counter(r["state"] for r in rows)}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
