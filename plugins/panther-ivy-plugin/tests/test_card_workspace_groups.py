"""The closing sentence of ``workspace/detect.py``'s card when no workspace is set.

The card lists the groups of the workspace it detected, read from that
workspace's ``.ivyworkspace`` file, in the file's order. It holds no group name
of its own: a list written in the hook is a copy of one workspace's data, shown
in every workspace, and it stays behind when the file changes.

With no readable list of groups the card names none and says how to list them.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
DETECT = SCRIPTS / "workspace" / "detect.py"
sys.path.insert(0, str(SCRIPTS))

from lib.workspace_root import (  # noqa: E402
    launcher_workspace_root,
    load_ivyworkspace,
)

POINTER = 'List this workspace\'s groups with `ivy_workspace(action="list")`.'

#: The names the card once carried in its own source, the starter group's under the
#: name it has now. They are checked in every checkout, so the source test never skips
#: where no workspace is found.
ONCE_WRITTEN = ("quic", "apt", "apt_quic", "minip", "bgp", "coap", "new_prot")


def _load_detect():
    spec = importlib.util.spec_from_file_location("workspace_detect_groups", DETECT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _workspace(tmp_path: Path, content: str | bytes | None) -> Path:
    """A workspace root whose ``.ivyworkspace`` file holds ``content``, or has none."""
    root = tmp_path / "workspace"
    root.mkdir()
    if isinstance(content, bytes):
        (root / ".ivyworkspace").write_bytes(content)
    elif content is not None:
        (root / ".ivyworkspace").write_text(content, "utf-8")
    return root


def _groups(groups: object) -> str:
    return json.dumps({"version": 3, "workspace_groups": groups})


def test_the_groups_are_listed_in_the_files_order(tmp_path: Path):
    """Two made-up groups, written in an order that is not the alphabetical one."""
    root = _workspace(tmp_path, _groups({"zeta": ["z"], "alpha": ["a"]}))
    assert _load_detect()._groups_clause(root) == "Available: zeta, alpha."


NOT_READABLE = {
    "no file": None,
    "not json": "{not json",
    "undecodable bytes": b"\xff\xfe\x00{",
    "the top level is a list": "[]",
    "no workspace_groups key": json.dumps({"version": 3}),
    "workspace_groups is a list": _groups(["alpha", "zeta"]),
    "no group": _groups({}),
    "an empty name": _groups({"": ["a"], "zeta": ["z"]}),
    "a name holding a space": _groups({"al pha": ["a"]}),
    "a name holding a newline": _groups({"al\npha": ["a"]}),
    "a name holding a control character": _groups({"al\u0007pha": ["a"]}),
}


@pytest.mark.parametrize("content", NOT_READABLE.values(), ids=NOT_READABLE.keys())
def test_without_a_readable_list_the_card_names_none_and_says_how_to_list(
    tmp_path: Path, content: str | bytes | None
):
    assert _load_detect()._groups_clause(_workspace(tmp_path, content)) == POINTER


def _group_names() -> set[str]:
    """The once-written names, plus the groups of the workspace this checkout sits in."""
    names: set[str] = set(ONCE_WRITTEN)
    root = launcher_workspace_root(start_dir=PLUGIN_ROOT, environ={})
    config = load_ivyworkspace(root) if root is not None else {}
    groups = config.get("workspace_groups") if isinstance(config, dict) else None
    if isinstance(groups, dict):
        names.update(groups)
    return names


def test_the_hooks_source_holds_no_group_name():
    """String constants only: a comment may name a protocol, the hook's text may not."""
    names = _group_names()
    tree = ast.parse(DETECT.read_text("utf-8"))
    held = sorted(
        (node.lineno, word)
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
        for word in set(re.findall(r"[A-Za-z0-9_]+", node.value)) & names
    )
    assert held == [], (
        "workspace/detect.py names a workspace group in a string it holds "
        f"(line, name): {held}. The card reads the groups from the workspace's "
        ".ivyworkspace file; a name written in the hook is a copy that drifts."
    )


def test_the_card_carries_the_workspaces_groups_to_the_model(
    run_hook, hook_scripts_dir: Path, tmp_path: Path
):
    """The real hook, started in a workspace that defines two made-up groups.

    The payload keys are the ones Claude Code sends at SessionStart, as a
    session's event record keeps them for that row (``session_id``, ``source``);
    the values are neutral.
    """
    root = _workspace(tmp_path, _groups({"zeta_group": ["z"], "alpha_group": ["a"]}))
    out = run_hook(
        hook_scripts_dir / "workspace/detect.py",
        {
            "session_id": "22222222-2222-2222-2222-222222222222",
            "hook_event_name": "SessionStart",
            "source": "startup",
        },
        env={
            "IVY_WORKSPACE_ROOT": str(root),
            "IVY_OBSERVABILITY_DIR": str(tmp_path / "obs"),
            "PANTHER_IVY_STATUSLINE_CACHE_ROOT": str(tmp_path / "cache"),
            "CLAUDE_ENV_FILE": "",
        },
        cwd=root,
    )
    context = out["hookSpecificOutput"]["additionalContext"]
    assert (
        "No active workspace set, and no starting workspace is stored: set the plugin "
        "option starting_workspace (or IVY_STARTING_WORKSPACE for one launch) to start "
        "each session in one. Use /set-workspace <protocol> to be warned of edits "
        "outside it. Available: zeta_group, alpha_group." in context
    )
