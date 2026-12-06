"""``python -m mission_control <subcommand>``: the same command as the installed ``mission-control`` script."""
import sys

from mission_control.interfaces.cli.main import main

sys.exit(main())
