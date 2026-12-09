"""The ``mission-control`` command: one entry point, one subcommand per tool.

    mission-control <subcommand> [arguments of that tool]
    python -m mission_control <subcommand> [...]      (same, without installing the script)

Each subcommand runs an existing module as ``python -m <module>`` would, with its own arguments and ``--help``.
The dispatcher adds no behaviour of its own: approvals, execution and every other check stay in the modules.
"""
from __future__ import annotations

import runpy
import sys

# subcommand -> (module, one-line description)
COMMANDS: dict[str, tuple[str, str]] = {
    "menu": ("mission_control.interactive.menu", "interactive menu: missions, QGroundControl import/export, agri flow"),
    "supervisor": ("mission_control.interfaces.cli.supervisor",
                   "multi-vehicle supervisor: plan, approve, execute, ingest, run-sim"),
    "agents-sitl": ("mission_control.interfaces.cli.agents_sitl",
                    "the three agents against the multi-vehicle SITL backend (offline, simulated, replay, live)"),
    "sitl-run": ("mission_control.interfaces.cli.sitl_run", "run an approved plan on ArduPilot SITL"),
    "verify": ("mission_control.execution.sitl_verify", "re-verify a recorded SITL run against its mission"),
    "observe": ("mission_control.observation.live", "publish live observation.json for SafeFlight"),
    "replay": ("mission_control.observation.replay", "paced replay of a sealed SITL execution into observation.json"),
    "safeflight": ("mission_control.adapters.safeflight.exchange", "publish or read the SafeFlight exchange file"),
    "console": ("mission_control.interfaces.cli.operator_console", "operator console: review and approve a plan"),
    "viewer": ("mission_control.interfaces.web.server", "local web viewer of missions and runs"),
    "plan-check": ("mission_control.safety.swarm_plan_check", "offline check of .plan files for a real drone swarm"),
    "dronelab": ("mission_control.scenarios.dronelab", "DroneLab: site from corner readings, plans and supervisor scenario inside the net, rehome"),
    "agri": ("mission_control.scenarios.agri.flow", "agricultural scenario flow"),
}


def usage() -> str:
    width = max(map(len, COMMANDS))
    rows = "\n".join(f"  {name.ljust(width)}  {text}" for name, (_, text) in COMMANDS.items())
    return f"usage: mission-control <subcommand> [arguments]\n\nsubcommands:\n{rows}\n\n" \
           "mission-control <subcommand> --help shows the arguments of each one."


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(usage())
        return 0
    name, rest = argv[0], argv[1:]
    if name not in COMMANDS:
        print(f"mission-control: unknown subcommand {name!r}\n\n{usage()}", file=sys.stderr)
        return 2
    module = COMMANDS[name][0]
    sys.argv = [f"mission-control {name}", *rest]
    try:
        runpy.run_module(module, run_name="__main__", alter_sys=True)
    except SystemExit as exc:
        code = exc.code
        return code if isinstance(code, int) else (0 if code is None else 1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
