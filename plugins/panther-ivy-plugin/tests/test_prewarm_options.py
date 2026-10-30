"""Pre-warm: two boolean options, handed by the launchers to the engine's two variables.

``enable_prewarm_model`` and ``enable_prewarm_graph`` say whether a server builds its semantic
model and its requirement graph in the background at start. Claude Code renders each into a
server's environment as ``CLAUDE_PLUGIN_OPTION_ENABLE_PREWARM_MODEL`` and its graph twin, and
``export_prewarm_stages`` in ``scripts/workspace-common.sh`` reads each with ``plugin_flag``
beside its older variable, ``IVY_LSP_PREWARM_MODEL`` or ``IVY_LSP_PREWARM_GRAPH``. Both options
are on by default, so either name saying off turns the stage off (ADR 0005): the variable is
then exported as ``0``, over an inherited ``1``. At the default nothing is exported, so an
inherited variable, then ``.ivy-lsp.yaml``, then the engine's default decide.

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

MODEL_OPTION = "CLAUDE_PLUGIN_OPTION_ENABLE_PREWARM_MODEL"
MODEL_VARIABLE = "IVY_LSP_PREWARM_MODEL"
GRAPH_OPTION = "CLAUDE_PLUGIN_OPTION_ENABLE_PREWARM_GRAPH"
GRAPH_VARIABLE = "IVY_LSP_PREWARM_GRAPH"

#: Each stage's option and the variable it is handed to.
STAGES = [(MODEL_OPTION, MODEL_VARIABLE), (GRAPH_OPTION, GRAPH_VARIABLE)]
STAGE_IDS = ["model", "graph"]

# Every spelling of off, each of which turns the stage off.
OFF = ["0", "false", "no", "FALSE", " Off "]
# On, empty, or no spelling at all: the default holds and nothing is exported.
DEFAULT = ["", "1", "true", "yes", "on", "maybe"]


# --- the shell function --------------------------------------------------------


def _export(env: dict[str, str]) -> dict[str, str | None]:
    """Run ``export_prewarm_stages``; return both engine variables' values afterwards.

    The shell runs under ``set -euo pipefail``, as ``start-serena.sh`` does, so a function
    that returned non-zero at the default would fail the run.
    """
    result = subprocess.run(
        [
            "bash",
            "-c",
            'set -euo pipefail; source "$1"; export_prewarm_stages; env',
            "_",
            str(WORKSPACE_COMMON),
        ],
        capture_output=True,
        text=True,
        timeout=10,
        env={"PATH": "/usr/bin:/bin", **env},
    )
    assert result.returncode == 0, result.stderr
    return {
        MODEL_VARIABLE: env_value(result.stdout, MODEL_VARIABLE),
        GRAPH_VARIABLE: env_value(result.stdout, GRAPH_VARIABLE),
    }


@pytest.mark.parametrize("value", OFF)
@pytest.mark.parametrize(("option", "variable"), STAGES, ids=STAGE_IDS)
def test_the_option_off_turns_the_stage_off(option, variable, value):
    assert _export({option: value})[variable] == "0"


@pytest.mark.parametrize("value", DEFAULT)
@pytest.mark.parametrize(("option", "variable"), STAGES, ids=STAGE_IDS)
def test_the_option_at_its_default_exports_nothing(option, variable, value):
    """A value exported at the default would hide the engine's config file."""
    assert _export({option: value})[variable] is None


def test_nothing_set_exports_nothing():
    assert _export({}) == {MODEL_VARIABLE: None, GRAPH_VARIABLE: None}


@pytest.mark.parametrize(("option", "variable"), STAGES, ids=STAGE_IDS)
def test_the_variable_alone_turns_the_stage_off(option, variable):
    assert _export({variable: "false"})[variable] == "0"


@pytest.mark.parametrize(("option", "variable"), STAGES, ids=STAGE_IDS)
def test_an_inherited_on_is_left_as_it_is_at_the_default(option, variable):
    """At the default the plugin has no opinion, so the inherited variable decides."""
    assert _export({variable: "1"})[variable] == "1"


@pytest.mark.parametrize("inherited", ["1", "true", "on"])
@pytest.mark.parametrize(("option", "variable"), STAGES, ids=STAGE_IDS)
def test_the_option_off_overrides_an_inherited_on(option, variable, inherited):
    """A stored off is not undone by a variable a shell left at on."""
    assert _export({option: "false", variable: inherited})[variable] == "0"


@pytest.mark.parametrize("inherited", ["0", "false", "off"])
@pytest.mark.parametrize(("option", "variable"), STAGES, ids=STAGE_IDS)
def test_the_variable_off_wins_over_the_option_on(option, variable, inherited):
    """Under ADR 0005 a value off the default wins from either name, not the option alone.

    The off is exported as ``0`` whatever spelling the variable held; a launcher that let the
    stored on decide alone would leave ``false`` or ``off`` as it found it.
    """
    assert _export({option: "true", variable: inherited})[variable] == "0"


@pytest.mark.parametrize(
    ("env", "handed"),
    [
        ({}, (None, None)),
        ({MODEL_OPTION: "false"}, ("0", None)),
        ({GRAPH_OPTION: "false"}, (None, "0")),
        ({MODEL_OPTION: "false", GRAPH_OPTION: "false"}, ("0", "0")),
    ],
    ids=["both-on", "model-off", "graph-off", "both-off"],
)
def test_each_stage_is_turned_off_alone(env, handed):
    assert _export(env) == dict(zip((MODEL_VARIABLE, GRAPH_VARIABLE), handed))


# --- the launchers -------------------------------------------------------------

# Every way the plugin starts a server: the engine as a language server (its sidecar reads
# the model flag), the engine as the MCP tool server, and Serena, whose engine child
# inherits Serena's environment.
LAUNCHERS = ["lsp", "mcp", "serena"]


def _launch(tmp_path: Path, launcher: str, extra_env: dict[str, str]) -> tuple[str, str]:
    if launcher == "serena":
        return serena_launch(tmp_path, extra_env)
    return ivy_server_launch(tmp_path, launcher, extra_env)


@pytest.mark.parametrize(
    ("env", "handed"),
    [
        ({}, (None, None)),
        ({MODEL_OPTION: "false"}, ("0", None)),
        ({GRAPH_OPTION: "false"}, (None, "0")),
        ({MODEL_OPTION: "false", GRAPH_OPTION: "false"}, ("0", "0")),
        ({MODEL_VARIABLE: "0"}, ("0", None)),
        ({MODEL_OPTION: "false", MODEL_VARIABLE: "1"}, ("0", None)),
    ],
    ids=["both-on", "model-off", "graph-off", "both-off", "variable", "inherited-on"],
)
@pytest.mark.parametrize("launcher", LAUNCHERS)
def test_every_launcher_hands_its_server_the_stages(tmp_path, launcher, env, handed):
    environment, _ = _launch(tmp_path, launcher, env)
    assert (
        env_value(environment, MODEL_VARIABLE),
        env_value(environment, GRAPH_VARIABLE),
    ) == handed
