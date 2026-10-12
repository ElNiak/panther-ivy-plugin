"""Tests for render/workflow-aware-annotation.py's per-session routing.

The hook tracks the most-recently-edited ``.ivy`` file as a statusline
``test_file`` segment. It once wrote to the workspace-shared cache, which
caused two Claude Code windows in the same workspace to overwrite each other's
segment. The write goes to the session's current-test file,
``statusline-current-test.json`` in its Session folder, under the session's
group, when ``session_id`` is present on the hook's stdin payload, and falls
back to the shared-cache write when it is not (offline smoke tests, the
historical CLI invocation pattern).

Three scenarios:

1. Hook payload includes ``session_id`` and the session has selected
   ``bgp`` → ``test_file`` lands in the session's ``bgp`` entry; the shared
   cache stays free of it.
2. Hook payload omits ``session_id`` → ``test_file`` falls back to the
   shared-cache write at the starting workspace's partition.
3. Two distinct ``session_id`` values produce two independent files for the
   same workspace+protocol — the per-session-isolation property the user
   actually asked for.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests._selection import write_selection

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "hooks" / "scripts" / "render/workflow-aware-annotation.py"
HOOK_SCRIPTS_DIR = PLUGIN_ROOT / "hooks" / "scripts"

# Constants copied from the hook so the tests are self-contained — if the
# hook's session-id-handling logic changes, these constants get reviewed too.
SESSION_A = "00893aaf-19fa-41d2-8238-13269b9b3ca0"
SESSION_B = "11111111-2222-3333-4444-555555555555"


def _make_panther_ivy_workspace(tmp_path: Path, active_group: str | None) -> Path:
    """Build a minimal panther_ivy/ tree whose two sessions chose ``active_group``.

    Args:
        tmp_path: pytest tmp_path root.
        active_group: When non-None, the group the root defines and both
            ``SESSION_A`` and ``SESSION_B`` selected (their files in their
            Session folders). When None, no session chose, so the cache
            resolves to the ``default`` partition.

    Returns:
        Absolute path to the panther_ivy/ directory.
    """
    ws = tmp_path / "panther_ivy"
    (ws / "protocol-testing").mkdir(parents=True)
    if active_group is not None:
        (ws / ".ivyworkspace").write_text(
            json.dumps({"workspace_groups": {active_group: [active_group]}})
        )
        for session_id in (SESSION_A, SESSION_B):
            write_selection(ws, session_id, active_group)
    return ws


def _run_hook(
    payload: dict,
    *,
    workspace_root: Path,
    cache_root: Path,
) -> dict:
    """Invoke the hook subprocess with stdin=payload and a hermetic cache root.

    The observability root is the one the suite's autouse fixture redirects
    under ``tmp_path``, so the session's files land there.
    """
    env = os.environ.copy()
    env.update(
        {
            "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT),
            "IVY_WORKSPACE_ROOT": str(workspace_root),
            "PANTHER_IVY_STATUSLINE_CACHE_ROOT": str(cache_root),
        }
    )
    # Override prevents the override-path short-circuit from masking partition tests.
    env.pop("PANTHER_IVY_STATUSLINE_CACHE_PATH", None)

    proc = subprocess.run(
        [sys.executable, str(SCRIPT)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=20,
        env=env,
    )
    assert (
        proc.returncode == 0
    ), f"hook exited {proc.returncode}: stderr={proc.stderr!r}"
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


def _current_test_path(session_id: str) -> Path:
    """The session's current-test file, in its Session folder under the redirected root."""
    obs = Path(os.environ["IVY_OBSERVABILITY_DIR"])
    return obs / "sessions" / session_id / "statusline-current-test.json"


def _shared_path(cache_root: Path, ws_root: Path, active_group: str) -> Path:
    """Compute the shared-cache path the hook falls back to."""
    sys.path.insert(0, str(HOOK_SCRIPTS_DIR))
    try:
        sys.modules.pop("lib.statusline_cache", None)
        os.environ["PANTHER_IVY_STATUSLINE_CACHE_ROOT"] = str(cache_root)
        import lib.statusline_cache as sc

        return sc.cache_path_for(str(ws_root), active_group)
    finally:
        if str(HOOK_SCRIPTS_DIR) in sys.path:
            sys.path.remove(str(HOOK_SCRIPTS_DIR))
        sys.modules.pop("lib.statusline_cache", None)


def _read_entry(session_id: str, active_group: str) -> dict | None:
    """Read the session's entry for one group, or ``None``."""
    path = _current_test_path(session_id)
    if not path.exists():
        return None
    return json.loads(path.read_text())["groups"].get(active_group)


def _read_shared(cache_root: Path, ws_root: Path, active_group: str) -> dict | None:
    """Read the shared cache JSON via the same path computation."""
    path = _shared_path(cache_root, ws_root, active_group)
    if not path.exists():
        return None
    return json.loads(path.read_text())


class TestSessionRouting:
    def test_session_id_routes_to_the_current_test_file(self, tmp_path: Path):
        ws = _make_panther_ivy_workspace(tmp_path, active_group="bgp")
        cache_root = tmp_path / "_cache"
        ivy_file = ws / "protocol-testing" / "bgp_frame.ivy"
        ivy_file.write_text("# minimal\n")

        _run_hook(
            {
                "hook_event_name": "PostToolUse",
                "session_id": SESSION_A,
                "tool_name": "Write",
                "tool_input": {"file_path": str(ivy_file)},
            },
            workspace_root=ws,
            cache_root=cache_root,
        )

        entry = _read_entry(SESSION_A, "bgp")
        assert (
            entry is not None
        ), "the session's bgp entry must exist when session_id present"
        assert entry["test_file"]["basename"] == "bgp_frame.ivy"
        assert entry["test_file"]["source"] == "last-edited"

        shared = _read_shared(cache_root, ws, "bgp")
        assert (
            shared is None or "test_file" not in shared
        ), "shared cache must not receive test_file when session_id is present"

    def test_missing_session_id_falls_back_to_shared(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        # A payload naming no session takes the starting workspace.
        monkeypatch.setenv("IVY_STARTING_WORKSPACE", "bgp")
        ws = _make_panther_ivy_workspace(tmp_path, active_group="bgp")
        cache_root = tmp_path / "_cache"
        ivy_file = ws / "protocol-testing" / "bgp_route.ivy"
        ivy_file.write_text("# minimal\n")

        _run_hook(
            {
                "hook_event_name": "PostToolUse",
                "tool_name": "Edit",
                "tool_input": {"file_path": str(ivy_file)},
            },
            workspace_root=ws,
            cache_root=cache_root,
        )

        entry = _read_entry(SESSION_A, "bgp")
        assert (
            entry is None
        ), "no per-session file should be written without a session_id"

        shared = _read_shared(cache_root, ws, "bgp")
        assert shared is not None
        assert shared["test_file"]["basename"] == "bgp_route.ivy"
        assert shared["test_file"]["source"] == "last-edited"

    def test_two_sessions_produce_independent_files(self, tmp_path: Path):
        ws = _make_panther_ivy_workspace(tmp_path, active_group="bgp")
        cache_root = tmp_path / "_cache"

        ivy_a = ws / "protocol-testing" / "edit_by_a.ivy"
        ivy_b = ws / "protocol-testing" / "edit_by_b.ivy"
        ivy_a.write_text("# a\n")
        ivy_b.write_text("# b\n")

        _run_hook(
            {
                "hook_event_name": "PostToolUse",
                "session_id": SESSION_A,
                "tool_name": "Write",
                "tool_input": {"file_path": str(ivy_a)},
            },
            workspace_root=ws,
            cache_root=cache_root,
        )
        _run_hook(
            {
                "hook_event_name": "PostToolUse",
                "session_id": SESSION_B,
                "tool_name": "Write",
                "tool_input": {"file_path": str(ivy_b)},
            },
            workspace_root=ws,
            cache_root=cache_root,
        )

        entry_a = _read_entry(SESSION_A, "bgp")
        entry_b = _read_entry(SESSION_B, "bgp")
        assert entry_a is not None
        assert entry_b is not None
        assert entry_a["test_file"]["basename"] == "edit_by_a.ivy"
        assert entry_b["test_file"]["basename"] == "edit_by_b.ivy"

    def test_line_names_the_file_it_wrote(self, tmp_path: Path):
        """T1: a hook that persists state says where it put it.

        The per-session write was invisible to the user and to
        ``test_observability_write_discipline`` alike (the writer is
        imported under an alias), so the only line the user saw was an
        orientation hint that named nothing.
        """
        ws = _make_panther_ivy_workspace(tmp_path, active_group="bgp")
        cache_root = tmp_path / "_cache"
        ivy_file = ws / "protocol-testing" / "bgp_cited.ivy"
        ivy_file.write_text("# minimal\n")

        out = _run_hook(
            {
                "hook_event_name": "PostToolUse",
                "session_id": SESSION_A,
                "tool_name": "Write",
                "tool_input": {"file_path": str(ivy_file)},
            },
            workspace_root=ws,
            cache_root=cache_root,
        )

        written = _current_test_path(SESSION_A)
        assert written.exists(), "the current-test file must actually have been written"
        # Outside a workflow the orientation hint still rides along, and
        # emit_hook_output appends its "-> model <size>" note to the line.
        assert out.get("systemMessage", "").startswith(
            f"[ivy-state] recorded test_file bgp_cited.ivy to {written}"
        ), f"got: {out.get('systemMessage', '')!r}"

    def test_inside_a_workflow_the_line_replaces_the_noop(self, tmp_path: Path):
        """A hook that just wrote a file is not a no-op.

        Inside a workflow the orientation hint is dropped (the workflow
        handles quality checks inline), and the ``[ivy-noop]`` that used to
        stand in its place denied a write that had already happened.
        """
        ws = _make_panther_ivy_workspace(tmp_path, active_group="bgp")
        flag_dir = ws / "protocol-testing" / "bgp" / ".panther-ivy"
        flag_dir.mkdir(parents=True)
        (flag_dir / "active-workflow").write_text("workflow: refine\nphase: compile\n")
        cache_root = tmp_path / "_cache"
        ivy_file = ws / "protocol-testing" / "bgp" / "bgp_inflow.ivy"
        ivy_file.write_text("# minimal\n")

        out = _run_hook(
            {
                "hook_event_name": "PostToolUse",
                "session_id": SESSION_A,
                "tool_name": "Edit",
                "tool_input": {"file_path": str(ivy_file)},
            },
            workspace_root=ws,
            cache_root=cache_root,
        )

        written = _current_test_path(SESSION_A)
        assert written.exists(), "the current-test file must actually have been written"
        assert out.get("systemMessage", "") == (
            f"[ivy-state] recorded test_file bgp_inflow.ivy to {written}"
        )

    def test_shared_fallback_line_names_the_shared_cache(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """Without a session_id the write goes to the shared cache -- say so."""
        # A payload naming no session takes the starting workspace.
        monkeypatch.setenv("IVY_STARTING_WORKSPACE", "bgp")
        ws = _make_panther_ivy_workspace(tmp_path, active_group="bgp")
        cache_root = tmp_path / "_cache"
        ivy_file = ws / "protocol-testing" / "bgp_shared.ivy"
        ivy_file.write_text("# minimal\n")

        out = _run_hook(
            {
                "hook_event_name": "PostToolUse",
                "tool_name": "Edit",
                "tool_input": {"file_path": str(ivy_file)},
            },
            workspace_root=ws,
            cache_root=cache_root,
        )

        written = _shared_path(cache_root, ws, "bgp")
        assert written.exists(), "the shared cache must actually have been written"
        # No session_id: the outcome record writes no row for this run and
        # says so ahead of the hook's own line (hook-review ticket 44).
        warn, _, line = out.get("systemMessage", "").partition(" | ")
        assert warn.startswith("WARN: [ivy-hook] outcome record not written"), warn
        assert line.startswith(
            f"[ivy-state] recorded test_file bgp_shared.ivy to {written}"
        ), f"got: {line!r}"

    def test_no_active_group_routes_to_default_partition(self, tmp_path: Path):
        """Sessions without ``ivy_workspace(set)`` write under default/."""
        ws = _make_panther_ivy_workspace(tmp_path, active_group=None)
        cache_root = tmp_path / "_cache"
        ivy_file = ws / "protocol-testing" / "anywhere.ivy"
        ivy_file.write_text("# any\n")

        _run_hook(
            {
                "hook_event_name": "PostToolUse",
                "session_id": SESSION_A,
                "tool_name": "Write",
                "tool_input": {"file_path": str(ivy_file)},
            },
            workspace_root=ws,
            cache_root=cache_root,
        )

        # The entry is the default group's, not bgp's.
        entry_default = _read_entry(SESSION_A, "default")
        entry_bgp = _read_entry(SESSION_A, "bgp")
        assert entry_default is not None
        assert entry_default["test_file"]["basename"] == "anywhere.ivy"
        assert entry_bgp is None
