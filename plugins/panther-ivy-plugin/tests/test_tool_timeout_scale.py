"""The tool budget scale: one number option, handed by the launchers to the engine's variable.

``tool_timeout_scale`` stretches every ivy-tools call's budget, from 1 to 10. Claude Code
renders it into each server's environment as ``CLAUDE_PLUGIN_OPTION_TOOL_TIMEOUT_SCALE``, and
``export_tool_timeout_scale`` in ``scripts/workspace-common.sh`` exports a value off the default
as ``IVY_LSP_TOOL_TIMEOUT_SCALE`` just before a launcher starts its server. At the default,
1, it exports nothing, so the engine's own configuration (its file, then its default) decides.
A ``IVY_LSP_TOOL_TIMEOUT_SCALE`` already in the environment keeps its value.

The shell function is run through ``bash``, and each launcher is run to its ``exec`` with a
stand-in program that records the environment it was handed.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from tests._launchers import env_value, ivy_server_launch, serena_launch

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_COMMON = PLUGIN_ROOT / "scripts" / "workspace-common.sh"

OPTION = "CLAUDE_PLUGIN_OPTION_TOOL_TIMEOUT_SCALE"
VARIABLE = "IVY_LSP_TOOL_TIMEOUT_SCALE"
NOTE = "Tool budget scale"

# Values off the default and inside 1 to 10, each with what the engine is handed.
EXPORTED = {"2.5": "2.5", "10": "10", "10.0": "10.0", "9.99": "9.99", " 2.5 ": "2.5"}
# Numerically 1, or no value at all: nothing is exported and nothing is said.
DEFAULT = ["", "1", "1.0", "1.000", "01"]
# Not a plain decimal, or outside 1 to 10: nothing is exported, and the value is named.
REFUSED = ["0.5", "0", "10.5", "11", "100000000000000000000", "fast", "-1", "2e0", ".", "1.2.3"]


# --- the shell function --------------------------------------------------------


def _export(env: dict[str, str]) -> tuple[str | None, str]:
    """Run ``export_tool_timeout_scale``; return the engine variable's value and the note.

    The shell runs under ``set -euo pipefail``, as ``start-serena.sh`` does, so a note
    variable the function left unassigned would fail the run instead of reading as empty.
    """
    result = subprocess.run(
        [
            "bash",
            "-c",
            'set -euo pipefail; source "$1"; export_tool_timeout_scale; '
            'printf "%s\\n" "$TOOL_TIMEOUT_SCALE_NOTE"; env',
            "_",
            str(WORKSPACE_COMMON),
        ],
        capture_output=True,
        text=True,
        timeout=10,
        env={"PATH": "/usr/bin:/bin", **env},
    )
    assert result.returncode == 0, result.stderr
    note, _, environment = result.stdout.partition("\n")
    return env_value(environment, VARIABLE), note


@pytest.mark.parametrize(("value", "exported"), sorted(EXPORTED.items()))
def test_a_value_off_the_default_is_handed_to_the_engine(value, exported):
    scale, note = _export({OPTION: value})
    assert scale == exported
    assert note == ""


@pytest.mark.parametrize("value", DEFAULT)
def test_the_default_exports_nothing(value):
    """A value exported at the default would hide the engine's config file."""
    scale, note = _export({OPTION: value})
    assert scale is None
    assert note == ""


def test_an_unset_option_exports_nothing():
    scale, note = _export({})
    assert scale is None
    assert note == ""


@pytest.mark.parametrize("value", REFUSED)
def test_a_value_the_setters_would_refuse_exports_nothing_and_is_named(value):
    """Claude Code's setters keep the option a number from 1 to 10, so another value means a
    hand run or a hand-edited settings file. It is named for the launcher's log, and no scale
    is guessed from it.
    """
    scale, note = _export({OPTION: value})
    assert scale is None
    assert note.startswith(NOTE)
    assert f"'{value}'" in note


@pytest.mark.parametrize("value", ["2.5", "1", "11"])
def test_a_scale_already_in_the_environment_keeps_its_value(value):
    """A developer's own variable outranks the option, whatever the option holds."""
    scale, _ = _export({OPTION: value, VARIABLE: "3"})
    assert scale == "3"


# --- the launchers -------------------------------------------------------------

# Every way the plugin starts a server: the engine as a language server, the engine as
# the MCP tool server, and Serena, whose engine child inherits Serena's environment.
LAUNCHERS = ["lsp", "mcp", "serena"]


def _launch(tmp_path: Path, launcher: str, extra_env: dict[str, str]) -> tuple[str, str]:
    if launcher == "serena":
        return serena_launch(tmp_path, extra_env)
    return ivy_server_launch(tmp_path, launcher, extra_env)


@pytest.mark.parametrize(
    ("env", "handed"),
    [
        ({}, None),
        ({OPTION: "1"}, None),
        ({OPTION: "1.0"}, None),
        ({OPTION: "2.5"}, "2.5"),
        ({OPTION: "0.5"}, None),
        ({OPTION: "11"}, None),
        ({OPTION: "fast"}, None),
        ({OPTION: "2.5", VARIABLE: "3"}, "3"),
    ],
    ids=["unset", "1", "1.0", "2.5", "0.5", "11", "text", "inherited"],
)
@pytest.mark.parametrize("launcher", LAUNCHERS)
def test_every_launcher_hands_its_server_the_scale(tmp_path, launcher, env, handed):
    environment, _ = _launch(tmp_path, launcher, env)
    assert env_value(environment, VARIABLE) == handed


@pytest.mark.parametrize("value", ["0.5", "11", "fast"])
@pytest.mark.parametrize("launcher", LAUNCHERS)
def test_every_launcher_logs_a_refused_value_once(tmp_path, launcher, value):
    _, log = _launch(tmp_path, launcher, {OPTION: value})
    assert log.count(NOTE) == 1
    assert f"'{value}'" in log


@pytest.mark.parametrize("value", ["1", "2.5"])
@pytest.mark.parametrize("launcher", LAUNCHERS)
def test_every_launcher_says_nothing_of_an_accepted_value(tmp_path, launcher, value):
    _, log = _launch(tmp_path, launcher, {OPTION: value})
    assert NOTE not in log
