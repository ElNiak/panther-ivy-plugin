"""The performance profile: one plugin option, expanded by the launchers into worker counts.

``performance_profile`` is a closed choice: ``low``, ``balanced`` or ``high``. Claude Code
renders it into each server's environment as ``CLAUDE_PLUGIN_OPTION_PERFORMANCE_PROFILE``, and
``export_performance_profile`` in ``scripts/workspace-common.sh`` turns a non-default member
into the engine's per-count variables just before a launcher starts its server. ``balanced``
exports nothing, so the engine's own configuration (its file, then its defaults) decides.

The shell function is run through ``bash``, and each launcher is run to its ``exec`` with a
stand-in program that records the environment it was handed.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from tests._launchers import ivy_server_launch, serena_launch

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_COMMON = PLUGIN_ROOT / "scripts" / "workspace-common.sh"

OPTION = "CLAUDE_PLUGIN_OPTION_PERFORMANCE_PROFILE"

# The engine's per-count variables, in the order each row below gives their values.
COUNTS = (
    "IVY_LSP_FAST_INDEX_WORKERS",
    "IVY_LSP_PARSE_WORKERS",
    "IVY_LSP_BULK_WORKERS",
    "IVY_LSP_COMPILE_WORKERS",
    "IVY_LSP_MAX_CONCURRENT_TOOLS",
)
ROWS = {
    "low": ("2", "2", "2", "1", "2"),
    "high": ("8", "8", "6", "2", "6"),
}


def _row(member: str) -> dict[str, str]:
    return dict(zip(COUNTS, ROWS[member], strict=True))


def _counts_in(environment: str) -> dict[str, str]:
    """The per-count variables found in the output of ``env``."""
    pairs = (line.partition("=") for line in environment.splitlines())
    return {name: value for name, _, value in pairs if name in COUNTS}


# --- the shell function --------------------------------------------------------


def _expand(env: dict[str, str]) -> tuple[dict[str, str], str]:
    """Run ``export_performance_profile``; return the exported counts and the note.

    The shell runs under ``set -euo pipefail``, as ``start-serena.sh`` does, so a note
    variable the function left unassigned would fail the run instead of reading as empty.
    """
    result = subprocess.run(
        [
            "bash",
            "-c",
            'set -euo pipefail; source "$1"; export_performance_profile; '
            'printf "%s\\n" "$PERFORMANCE_PROFILE_NOTE"; env',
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
    return _counts_in(environment), note


@pytest.mark.parametrize("member", sorted(ROWS))
def test_a_non_default_member_exports_exactly_its_row(member):
    counts, note = _expand({OPTION: member})
    assert counts == _row(member)
    assert note == ""


@pytest.mark.parametrize(
    "env",
    [{OPTION: "balanced"}, {OPTION: ""}, {}],
    ids=["balanced", "empty", "unset"],
)
def test_the_default_exports_no_count(env):
    """A count exported at the default would hide the engine's config file and defaults."""
    counts, note = _expand(env)
    assert counts == {}
    assert note == ""


@pytest.mark.parametrize("value", ["turbo", "LOW", "low "])
def test_a_value_outside_the_set_exports_no_count_and_is_named(value):
    """Claude Code offers only the declared members, so another value means a hand run.

    It is named for the launcher's log and no count is guessed from it.
    """
    counts, note = _expand({OPTION: value})
    assert counts == {}
    assert f"'{value}'" in note


@pytest.mark.parametrize("member", sorted(ROWS))
def test_a_count_already_in_the_environment_wins_for_itself(member):
    """A developer's own per-count variable outranks the profile, one count at a time."""
    counts, _ = _expand({OPTION: member, "IVY_LSP_PARSE_WORKERS": "3"})
    assert counts == {**_row(member), "IVY_LSP_PARSE_WORKERS": "3"}


def test_the_default_leaves_a_count_in_the_environment_alone():
    counts, _ = _expand({OPTION: "balanced", "IVY_LSP_PARSE_WORKERS": "3"})
    assert counts == {"IVY_LSP_PARSE_WORKERS": "3"}


# --- the launchers -------------------------------------------------------------

# Every way the plugin starts a server: the engine as a language server, the engine as
# the MCP tool server, and Serena, whose engine child inherits Serena's environment.
LAUNCHERS = ["lsp", "mcp", "serena"]


def _launch(tmp_path: Path, launcher: str, extra_env: dict[str, str]) -> tuple[str, str]:
    if launcher == "serena":
        return serena_launch(tmp_path, extra_env)
    return ivy_server_launch(tmp_path, launcher, extra_env)


@pytest.mark.parametrize("member", sorted(ROWS))
@pytest.mark.parametrize("launcher", LAUNCHERS)
def test_every_launcher_hands_its_server_the_members_row(tmp_path, launcher, member):
    environment, _ = _launch(tmp_path, launcher, {OPTION: member})
    assert _counts_in(environment) == _row(member)


@pytest.mark.parametrize("env", [{OPTION: "balanced"}, {}], ids=["balanced", "unset"])
@pytest.mark.parametrize("launcher", LAUNCHERS)
def test_every_launcher_hands_its_server_no_count_at_the_default(tmp_path, launcher, env):
    environment, _ = _launch(tmp_path, launcher, env)
    assert _counts_in(environment) == {}


@pytest.mark.parametrize("launcher", LAUNCHERS)
def test_every_launcher_logs_a_value_outside_the_set(tmp_path, launcher):
    environment, log = _launch(tmp_path, launcher, {OPTION: "turbo"})
    assert _counts_in(environment) == {}
    assert "'turbo'" in log


@pytest.mark.parametrize("launcher", LAUNCHERS)
def test_a_count_in_the_environment_reaches_the_server_under_a_profile(tmp_path, launcher):
    environment, _ = _launch(tmp_path, launcher, {OPTION: "high", "IVY_LSP_PARSE_WORKERS": "3"})
    assert _counts_in(environment) == {**_row("high"), "IVY_LSP_PARSE_WORKERS": "3"}


# --- the servers' delivery and the documented rows -----------------------------

SERVER_BLOCKS = [
    (".lsp.json", ("ivy",)),
    (".mcp.json", ("mcpServers", "ivy-tools")),
    (".mcp.json", ("mcpServers", "serena")),
]


def _server_env(manifest: str, *path: str) -> dict[str, str]:
    data = json.loads((PLUGIN_ROOT / manifest).read_text())
    for key in path:
        data = data[key]
    return data["env"]


@pytest.mark.parametrize(("manifest", "path"), SERVER_BLOCKS, ids=["ivy", "ivy-tools", "serena"])
def test_every_server_block_passes_the_option_and_sets_no_count(manifest, path):
    """A count set in a block reaches the launcher as one already in the environment.

    It would then outrank every member, and at ``balanced`` it would hide the engine's config
    file, so the blocks carry the option and leave the counts to the launcher.
    """
    env = _server_env(manifest, *path)
    assert env.get(OPTION) == "${user_config.performance_profile}"
    assert not set(COUNTS) & set(env)


def test_the_readme_gives_each_member_its_row():
    readme = (PLUGIN_ROOT / "README.md").read_text()
    for member, row in ROWS.items():
        assert f"`{member}`: {' / '.join(row)}" in readme
