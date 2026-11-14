"""PlotJuggler test kit: everything needed to check the exports in a REAL PlotJuggler installed in isolation
(Windows-native or a sandboxed AppImage), without touching the operational Docker or installing anything here.

    python -B -m observability.obs.pj_lab --dataset <pilot_v0_2_1> --out <new dir>

Writes, per recorded run with a trajectory: the CSVs + manifest (observability.obs.telemetry.export), the 4.1 layout
(observability.obs.plotjuggler), the offline validator report (pj_validate), the OpenMCT-compatible dictionary and
history (same data, contract only), and EXPECTED.json: the values a human must see in PlotJuggler (row counts, first
and last time, min/max of each plotted column), computed from the CSV files themselves. CHECKLIST.md says how to install
PlotJuggler in isolation and what to compare. The kit never claims PlotJuggler opened it: that is the human's check.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path

from observability.obs import openmct_contract, pj_validate, plotjuggler, telemetry
from observability.obs.trajectory_batch import _jsonl

CHECKLIST = """# PlotJuggler: comprobación manual del kit (no realizada todavía)

Estado: el kit está generado y validado offline. **Nadie ha abierto todavía estos ficheros en PlotJuggler.**

## Opción A (recomendada): PlotJuggler nativo en Windows, fuera de WSL y de Docker
1. Descargar el instalador oficial de Windows desde la página de *releases* del proyecto PlotJuggler en GitHub.
2. Anotar el nombre exacto del fichero, su versión y su SHA-256 (`Get-FileHash <fichero> -Algorithm SHA256` en
   PowerShell) en `PJ_RESULTS.md`. No se ha fijado ningún hash de antemano: no se inventa.
3. Instalar en Windows. No toca WSL, el checkout del TFG ni el Docker operativo.
4. Copiar esta carpeta a Windows (o abrirla desde `\\\\wsl.localhost\\<distro>\\...`).

## Opción B: AppImage de Linux, en una carpeta propia y sin red
Solo con autorización explícita (instala un binario en el anfitrión WSL). Ejecutarlo desde una carpeta dedicada,
nunca desde el checkout ni con el Docker operativo arrancado. No se ha preparado ningún script de descarga.

## Qué comprobar, por cada `run_*`
1. *File > Load data*: cargar `positions.csv`, `tracking.csv`, `status.csv` y `events.csv`; la columna de tiempo es
   `t_s`.
2. Cargar `layout.xml` (*File > Load layout*). Si las curvas no se enlazan, arrastrar las columnas a mano: el
   enlace columna→curva del layout NO se ha podido verificar sin PlotJuggler.
3. Comparar con `EXPECTED.json`: número de filas de cada CSV, primer y último `t_s` y mínimo/máximo de `up_m`,
   `north_m`, `east_m` y `cross_track_m`. Deben coincidir exactamente (PlotJuggler muestra los valores grabados).
4. Anotar en `PJ_RESULTS.md`: versión, si el layout enlazó, capturas y cualquier diferencia.
"""


def _expected(export_dir: Path) -> dict:
    out = {}
    for path in sorted(export_dir.glob("*.csv")):
        with path.open() as f:
            rows = list(csv.DictReader(f))
        cols = {}
        for col in (rows[0].keys() if rows else []):
            vals = []
            for r in rows:
                try:
                    vals.append(float(r[col]))
                except (TypeError, ValueError):
                    pass
            if vals:
                cols[col] = {"min": min(vals), "max": max(vals)}
        out[path.name] = {"rows": len(rows), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                          "t_s_first": cols.get("t_s", {}).get("min"), "t_s_last": cols.get("t_s", {}).get("max"),
                          "columns": cols}
    return out


def build(dataset: Path, out: Path) -> dict:
    kit = {"schema": "tfg.obs.pj-lab/1", "dataset": str(dataset), "runs": [], "plotjuggler_opened": False}
    for ex in sorted(p for p in (Path(dataset) / "normalized").iterdir() if p.is_dir()):
        for run in sorted({c.get("run_id") for c in _jsonl(ex / "commands.jsonl") if c.get("run_id")}):
            norm = telemetry.normalize(telemetry.load_run(Path(dataset), ex.name, run))
            d = out / f"run_{run[:8]}"
            telemetry.export(norm, d, provenance={"dataset": str(dataset), "execution_id": ex.name, "run_id": run,
                                                  "data_domain": "SITL_RECORDED"})
            (d / "layout.xml").write_text(plotjuggler.layout(f"TFG {ex.name[:12]} {run[:8]}"))
            report = pj_validate.validate(d, (Path(dataset), ex.name, run))
            (d / "pj_validate.json").write_text(json.dumps(report, indent=1, sort_keys=True, default=str) + "\n")
            (d / "openmct_dictionary.json").write_text(json.dumps(openmct_contract.dictionary(norm), indent=1) + "\n")
            (d / "openmct_history.json").write_text(json.dumps(openmct_contract.history(norm), indent=1) + "\n")
            expected = _expected(d)
            (d / "EXPECTED.json").write_text(json.dumps(expected, indent=1, sort_keys=True) + "\n")
            kit["runs"].append({"dir": d.name, "execution_id": ex.name, "run_id": run,
                                "validator": {k: report[k] for k in ("content_and_schema", "passed", "failed", "plotjuggler_load")},
                                "csv_rows": {k: v["rows"] for k, v in expected.items()}})
    (out / "CHECKLIST.md").write_text(CHECKLIST)
    (out / "kit.json").write_text(json.dumps(kit, indent=1, sort_keys=True) + "\n")
    return kit


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.out.exists() and any(a.out.iterdir()):
        raise SystemExit("--out must be new or empty")
    a.out.mkdir(parents=True, exist_ok=True)
    print(json.dumps(build(a.dataset, a.out), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
