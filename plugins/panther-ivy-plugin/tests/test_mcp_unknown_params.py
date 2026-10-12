"""Tests for hooks/scripts/mcp/unknown-params.py and lib/hook_utils/tool_params.py.

The guard exists because of one measured fact (wire probe
``unknown-key-20260910-124020``): Claude Code sends an ivy-tools call with an
undeclared parameter unchanged, the engine's argument model drops the key, and
the tool runs with its defaults. Two things are pinned here:

* the hook's behaviour on the four inputs it can receive -- a non-ivy-tools
  call, an ivy-tools call it knows with clean parameters, one with undeclared
  parameters, and a tool missing from its table -- and that it never denies;
* the declared-parameter table against the engine source. The hooks are
  stdlib only, so the table is a copy, and a copy drifts. The parity test
  parses ``ivy_lsp/mcp/tools/*.py`` with ``ast`` (no import, no venv) and
  fails the moment a tool gains, loses or renames a parameter without the
  table following. Without an engine checkout it fails too, unless
  ``IVY_LSP_ABSENT=1`` states the absence (``tests/_parity.py``).
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests import _parity

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
HOOK = PLUGIN_ROOT / "hooks" / "scripts" / "mcp" / "unknown-params.py"
HOOKS_SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
sys.path.insert(0, str(HOOKS_SCRIPTS))

from lib.hook_utils.tool_params import (  # noqa: E402
    TOOL_PARAMS,
    suggest_parameter,
    unknown_parameters,
)

_PREFIX = "mcp__plugin_panther-ivy-plugin_ivy-tools__"


def _load_hook_module():
    """Import the hyphenated hook script so its helpers can be called directly."""
    spec = importlib.util.spec_from_file_location("ivy_unknown_params_hook", HOOK)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_card_survives_a_tool_absent_from_the_table() -> None:
    """``_card`` composes a card for a tool the table does not declare.

    ``main`` guards the unknown-tool case before it reaches ``_card``, so the
    ``TOOL_PARAMS[tool]`` subscript was unreachable *today* — and a guard one
    caller away is not a property. Regenerating the table against a renamed
    engine tool, or a second caller, turns it into a ``KeyError`` inside a
    PreToolUse hook. The ``declared:`` line is the only part that needs the
    table, so it is the only part that is dropped.
    """
    mod = _load_hook_module()
    card = mod._card("no_such_tool", ["target"])
    assert "no_such_tool does not declare: target" in card
    assert "declared:" not in card


def test_card_lists_declared_parameters_for_a_known_tool() -> None:
    """The ``declared:`` line survives for every tool the table does carry."""
    mod = _load_hook_module()
    card = mod._card("ivy_workspace", ["target"])
    assert f"  declared: {', '.join(TOOL_PARAMS['ivy_workspace'])}" in card


def _run_hook(tmp_path: Path, payload: dict) -> dict:
    env = os.environ.copy()
    env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
    env["IVY_WORKSPACE_ROOT"] = str(tmp_path)
    env["IVY_OBSERVABILITY_DIR"] = str(tmp_path / "obs")
    proc = subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=20,
        env=env,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


# --------------------------------------------------------------------- library


def test_unknown_parameters_names_undeclared_keys_in_order() -> None:
    sent = {"action": "get", "protocol": "minip", "target": "x"}
    assert unknown_parameters("ivy_workspace", sent) == ["protocol", "target"]


def test_unknown_parameters_is_empty_for_a_clean_call() -> None:
    assert unknown_parameters("ivy_verify", {"relative_path": "a.ivy", "timeout": 5}) == []


def test_unknown_parameters_is_empty_for_a_tool_it_does_not_know() -> None:
    """A guard that does not know the tool has nothing to say, never a false alarm."""
    assert unknown_parameters("ivy_future_tool", {"anything": 1}) == []


@pytest.mark.parametrize(
    ("tool", "key"),
    [
        ("ivy_workspace", "target"),
        ("ivy_workspace", "protocol"),
        ("ivy_verify", "target"),
        ("ivy_workflow_state", "payload"),
    ],
)
def test_card_gives_no_hint_for_a_parameter_name_no_tool_declares(tool: str, key: str) -> None:
    """A name that was a parameter once gets the same card as any other undeclared key.

    The card still names the dropped key and lists what the tool does declare, so the
    model can re-issue the call; it carries no ``->`` line, because nothing declared is
    close to these names by spelling.
    """
    mod = _load_hook_module()
    card = mod._card(tool, [key])
    assert f"{tool} does not declare: {key}." in card
    assert f"  declared: {', '.join(TOOL_PARAMS[tool])}" in card
    assert not [line for line in card.splitlines() if "->" in line]
    assert suggest_parameter(tool, key) is None


def test_suggest_parameter_catches_a_near_miss_by_spelling() -> None:
    assert suggest_parameter("ivy_verify", "isolat") == "isolate="
    assert suggest_parameter("ivy_verify", "relative_paths") == "relative_path="


def test_suggest_parameter_says_nothing_when_nothing_is_close() -> None:
    assert suggest_parameter("ivy_status", "banana") is None


# ------------------------------------------------------------------------ hook


def test_hook_warns_and_never_denies_on_an_undeclared_parameter(tmp_path: Path) -> None:
    out = _run_hook(
        tmp_path,
        {
            "session_id": "s",
            "tool_name": f"{_PREFIX}ivy_workspace",
            "tool_input": {"action": "get", "protocol": "minip"},
        },
    )
    hso = out["hookSpecificOutput"]
    assert hso["hookEventName"] == "PreToolUse"
    assert "permissionDecision" not in hso
    assert "updatedInput" not in hso
    assert out["systemMessage"].startswith("[ivy-params] ivy_workspace")
    assert "protocol" in out["systemMessage"]
    card = hso["additionalContext"]
    assert "ran with its defaults" in card
    assert "protocol= ->" not in card
    assert "declared: action, group, relative_path, roles" in card


def test_hook_is_a_noop_on_a_clean_call(tmp_path: Path) -> None:
    out = _run_hook(
        tmp_path,
        {
            "session_id": "s",
            "tool_name": f"{_PREFIX}ivy_verify",
            "tool_input": {"relative_path": "a.ivy", "isolate": "this", "timeout": 60},
        },
    )
    assert out["systemMessage"].startswith("[ivy-noop]")
    assert "additionalContext" not in out["hookSpecificOutput"]


def test_hook_ignores_other_servers(tmp_path: Path) -> None:
    """Serena's ``ivy_diagnostics`` has its own parameters; the table is not for it."""
    out = _run_hook(
        tmp_path,
        {
            "session_id": "s",
            "tool_name": "mcp__plugin_panther-ivy-plugin_serena__ivy_diagnostics",
            "tool_input": {"file": "a.ivy"},
        },
    )
    assert out["systemMessage"].startswith("[ivy-noop]")


def test_hook_names_a_tool_missing_from_its_table(tmp_path: Path) -> None:
    out = _run_hook(
        tmp_path,
        {
            "session_id": "s",
            "tool_name": f"{_PREFIX}ivy_brand_new",
            "tool_input": {"x": 1},
        },
    )
    assert out["systemMessage"].startswith("[ivy-noop]")
    assert "regenerate" in out["systemMessage"]


def test_hook_is_registered_on_every_ivy_tools_call() -> None:
    config = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text())
    matchers = [
        entry["matcher"]
        for entry in config["hooks"]["PreToolUse"]
        for hook in entry["hooks"]
        if "mcp/unknown-params.py" in hook["command"]
    ]
    assert matchers == [f"{_PREFIX}.*"]


# ---------------------------------------------------------------------- parity


def test_table_matches_the_engine_source() -> None:
    tools_dir = _parity.require_engine("ivy_lsp/mcp/tools")
    engine = _parity.declared_in_engine(tools_dir)
    assert engine, f"no @mcp.tool() handlers found under {tools_dir}"
    assert dict(TOOL_PARAMS) == engine, (
        "lib/hook_utils/tool_params.py has drifted from the engine; regenerate "
        "it with scripts/probe/extract_tool_params.py"
    )
