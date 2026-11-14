"""Validate local Opik evaluation bodies against the OFFICIAL SDK REST models. Run ONLY with the isolated SDK venv:

    <.venv-sdk>/bin/python -I -B observability/obs/opik_sdk_validate.py <run dir> [<run dir> ...]

Stdlib + opik only (no TFG import). Network is refused by an audit hook before opik is imported. Every key must be a
declared field of the model (the models allow extras). Prints one JSON report; exit 0 only if every item validates.
"""
import json
import os
from pathlib import Path
import sys


def _no_network(event, args):
    if event in ("socket.connect", "socket.getaddrinfo"):
        raise PermissionError("network refused (offline validation)")


sys.addaudithook(_no_network)
os.environ["OPIK_TRACK_DISABLE"] = "true"

from opik.rest_api.types import (DatasetItemWrite, ExperimentItem, FeedbackScoreBatchItem, SpanWrite,  # noqa: E402
                                 TraceWrite)

MODELS = {"traces": ("traces", TraceWrite), "spans": ("spans", SpanWrite), "feedback_scores": ("scores", FeedbackScoreBatchItem),
          "dataset_items": ("items", DatasetItemWrite), "experiment_items": ("experiment_items", ExperimentItem)}


def check(model, item):
    unknown = set(item) - set(model.model_fields)
    if unknown:
        return f"{model.__name__}: undeclared keys {sorted(unknown)}"
    try:
        model.model_validate(item)
    except Exception as exc:  # noqa: BLE001
        return f"{model.__name__}: {str(exc)[:200]}"
    return None


def main(argv):
    import opik
    report = {"sdk_version": getattr(opik, "__version__", None), "files": 0, "items": {}, "errors": []}
    for run in argv:
        for path in sorted(Path(run).glob("*/opik_evaluation.json")):
            report["files"] += 1
            bodies = json.loads(path.read_text())["bodies"]
            for kind, (key, model) in MODELS.items():
                body = bodies.get(kind)
                for batch in body if isinstance(body, list) else ([body] if body else []):
                    for item in batch.get(key, []):
                        report["items"][kind] = report["items"].get(kind, 0) + 1
                        err = check(model, item)
                        if err:
                            report["errors"].append(f"{path.parent.name}/{kind}: {err}")
    print(json.dumps(report, sort_keys=True))
    return 0 if report["files"] and not report["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
