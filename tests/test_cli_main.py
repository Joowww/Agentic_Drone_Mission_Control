"""The single mission-control command: every subcommand resolves to an existing module and passes its arguments."""
import importlib.util
import subprocess
import sys

import pytest

from mission_control.interfaces.cli import main as cli


def test_every_subcommand_names_an_importable_module():
    for name, (module, text) in cli.COMMANDS.items():
        assert importlib.util.find_spec(module) is not None, name
        assert text


def test_help_lists_every_subcommand(capsys):
    assert cli.main(["--help"]) == 0
    out = capsys.readouterr().out
    assert all(name in out for name in cli.COMMANDS)


def test_unknown_subcommand_is_refused(capsys):
    assert cli.main(["fly-now"]) == 2
    assert "unknown subcommand" in capsys.readouterr().err


@pytest.mark.parametrize("name", ["supervisor", "verify", "safeflight", "replay", "agents-sitl"])
def test_subcommand_help_reaches_the_tool(name):
    result = subprocess.run([sys.executable, "-m", "mission_control", name, "--help"],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    assert "usage:" in result.stdout
