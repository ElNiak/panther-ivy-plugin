"""RFC offline mode: one boolean option, handed by the launchers to the engine's variable.

``enable_rfc_offline`` stops every server the plugin starts from fetching an RFC from the
network. Claude Code renders it into each server's environment as
``CLAUDE_PLUGIN_OPTION_ENABLE_RFC_OFFLINE``, and ``export_rfc_offline`` in
``scripts/workspace-common.sh`` reads it with ``plugin_flag`` beside the older variable,
``IVY_LSP_RFC_OFFLINE``. The option is off by default, so either name saying on turns the
mode on (ADR 0005): the variable is then exported as ``1``, over an inherited ``0``. Off,
nothing is exported, so an inherited variable, then ``.ivy-lsp.yaml``, then the engine's
default decide.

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

OPTION = "CLAUDE_PLUGIN_OPTION_ENABLE_RFC_OFFLINE"
VARIABLE = "IVY_LSP_RFC_OFFLINE"

# Every spelling of on, each of which turns the mode on.
ON = ["1", "true", "yes", "TRUE", " On "]
# Off, empty, or no spelling at all: the default holds and nothing is exported.
OFF = ["", "0", "false", "no", "off", "maybe"]


# --- the shell function --------------------------------------------------------


def _export(env: dict[str, str]) -> str | None:
    """Run ``export_rfc_offline``; return the engine variable's value afterwards.

    The shell runs under ``set -euo pipefail``, as ``start-serena.sh`` does, so a function
    that returned non-zero at the default would fail the run.
    """
    result = subprocess.run(
        [
            "bash",
            "-c",
            'set -euo pipefail; source "$1"; export_rfc_offline; env',
            "_",
            str(WORKSPACE_COMMON),
        ],
        capture_output=True,
        text=True,
        timeout=10,
        env={"PATH": "/usr/bin:/bin", **env},
    )
    assert result.returncode == 0, result.stderr
    return env_value(result.stdout, VARIABLE)


@pytest.mark.parametrize("value", ON)
def test_the_option_on_hands_the_engine_the_mode(value):
    assert _export({OPTION: value}) == "1"


@pytest.mark.parametrize("value", OFF)
def test_the_option_at_its_default_exports_nothing(value):
    """A value exported at the default would hide the engine's config file."""
    assert _export({OPTION: value}) is None


def test_an_unset_option_exports_nothing():
    assert _export({}) is None


@pytest.mark.parametrize("value", ["1", "true"])
def test_the_variable_alone_turns_the_mode_on(value):
    assert _export({VARIABLE: value}) == "1"


@pytest.mark.parametrize("inherited", ["0", "false", "off"])
def test_the_option_on_overrides_an_inherited_off(inherited):
    """A stored on is not undone by a variable a shell left at off.

    Under ADR 0005 a value off the default wins from either name.
    """
    assert _export({OPTION: "true", VARIABLE: inherited}) == "1"


def test_the_option_off_leaves_an_inherited_off_as_it_is():
    assert _export({OPTION: "false", VARIABLE: "0"}) == "0"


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
        ({OPTION: "false"}, None),
        ({OPTION: "true"}, "1"),
        ({VARIABLE: "1"}, "1"),
        ({OPTION: "true", VARIABLE: "0"}, "1"),
    ],
    ids=["unset", "off", "on", "variable", "inherited-off"],
)
@pytest.mark.parametrize("launcher", LAUNCHERS)
def test_every_launcher_hands_its_server_the_mode(tmp_path, launcher, env, handed):
    environment, _ = _launch(tmp_path, launcher, env)
    assert env_value(environment, VARIABLE) == handed
