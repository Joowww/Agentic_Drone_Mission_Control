"""python -m mission_control.planner chat --mission FILE --text TEXT : one model call, JSON result on stdout.

Used by the Planner console as a separate process, so the model credential only lives in that process."""
from __future__ import annotations

import argparse
import json
import sys

from mission_control.planner import agents


def main(argv=None):
    ap = argparse.ArgumentParser(prog="mission_control.planner")
    sub = ap.add_subparsers(dest="command", required=True)
    chat = sub.add_parser("chat")
    chat.add_argument("--mission", required=True)
    chat.add_argument("--text", required=True)
    args = ap.parse_args(argv)
    from mission_control.planning.inference.providers import ProviderClient
    mission = json.loads(open(args.mission, encoding="utf-8").read())
    try:
        new, steps, questions = agents.interpret(args.text, mission, ProviderClient.from_env())
    except Exception as exc:  # noqa: BLE001 - the console shows the reason
        print(json.dumps({"ok": False, "error": str(exc)[:300]}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, "mission": new, "steps": steps or [], "questions": questions,
                      "changed": steps is not None}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
