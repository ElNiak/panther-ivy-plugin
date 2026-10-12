"""Tests for mcp/activity.py PostToolUse hook.

Verifies the flag flips on every mcp__plugin_panther-ivy-plugin_* tool call,
including ivy_workspace, ivy_workflow_state, and ivy_status (the three tools
the existing testing-tool matcher misses), and does NOT flip for non-plugin tools.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "hooks" / "scripts" / "mcp/activity.py"


def _run_hook(tmp_path: Path, tool_name: str, *, session_id: str = "test-mcp-activity-42") -> dict:
    env = os.environ.copy()
    env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
    env["IVY_SESSION_ID"] = session_id
    env["TMPDIR"] = str(tmp_path)

    # The payload names the session too, as the runtime's always does: an id
    # from the environment alone is ambient, and the outcome record then writes
    # no row and says so ahead of the line these cases pin (hook-review ticket 44).
    proc = subprocess.run(
        [sys.executable, str(SCRIPT)],
        input=json.dumps(
            {"session_id": session_id, "tool_name": tool_name, "tool_input": {}}
        ),
        capture_output=True,
        text=True,
        timeout=10,
        env=env,
        cwd=str(tmp_path),
    )
    assert proc.returncode == 0, f"Hook exited {proc.returncode}: {proc.stderr}"
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


def _flag_path(tmp_path: Path, session_id: str = "test-mcp-activity-42") -> Path:
    return tmp_path / "observability" / "sessions" / session_id / "session-activity"


class TestFlagOnPantherIvyMcpTools:
    @pytest.mark.parametrize("tool_name", [
        "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workspace",
        "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
        "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_status",
        "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_verify",
        "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_compile",
        "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_diagnostics",
        "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_coverage",
        "mcp__plugin_panther-ivy-plugin_serena__find_symbol",
    ])
    def test_flag_set_for_panther_ivy_mcp_tool(self, tmp_path, tool_name):
        _run_hook(tmp_path, tool_name)
        assert _flag_path(tmp_path).exists(), (
            f"Activity flag should be created for panther-ivy MCP tool: {tool_name}"
        )

    def test_flag_uses_prefix_match_not_suffix(self, tmp_path):
        """Any tool starting with the plugin prefix flips the flag."""
        _run_hook(tmp_path, "mcp__plugin_panther-ivy-plugin_future-server__new_tool")
        assert _flag_path(tmp_path).exists(), "Broad prefix match should catch future tools"


class TestNoFlagForNonPantherTools:
    @pytest.mark.parametrize("tool_name", [
        "Read",
        "Write",
        "Bash",
        "mcp__plugin_other-plugin__some_tool",
        "ivy_verify",  # bare tool name without full MCP prefix
        "",
    ])
    def test_no_flag_for_non_panther_tool(self, tmp_path, tool_name):
        _run_hook(tmp_path, tool_name)
        assert not _flag_path(tmp_path).exists(), (
            f"Activity flag must NOT be created for non-panther tool: {tool_name!r}"
        )

    def test_emits_noop_for_non_panther_tool(self, tmp_path):
        out = _run_hook(tmp_path, "Read")
        msg = out.get("systemMessage", "")
        assert msg.startswith("[ivy-noop]"), f"Non-plugin tool should emit noop, got: {msg!r}"


class TestTheLineNamesWhatWasWritten:
    """Hook-review ticket 31, site 5: a write is reported as a write.

    Until then the action path emitted ``[ivy-noop] session activity marked
    for …`` -- a hook that had just persisted state calling itself a no-op,
    invisible to ``test_observability_write_discipline.py`` because the lint
    matched the called name and not what the import bound. A side-state slot
    has no caller-visible path, so the T1 line names the slot, exactly as
    ``mcp/plan-approved-watermark.py`` does.
    """

    def test_plugin_tool_call_is_a_t1_line_naming_the_slot(self, tmp_path):
        """A plugin tool call is reported as one recorded signal, to the slot."""
        tool = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workspace"
        out = _run_hook(tmp_path, tool)
        msg = out.get("systemMessage", "")
        assert msg == (
            f"[ivy-activity] recorded 1 activity signal (mcp:{tool}) "
            "to side-state slot SESSION_ACTIVITY"
        ), msg
        assert _flag_path(tmp_path).exists()

    def test_unknown_session_writes_nothing_and_says_so(self, tmp_path):
        """No session key means no flag, and the line says so instead of 'recorded'."""
        tool = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_status"
        env = os.environ.copy()
        env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
        env["TMPDIR"] = str(tmp_path)
        env.pop("IVY_SESSION_ID", None)
        env.pop("CLAUDE_SESSION_ID", None)
        env.pop("CLAUDE_CODE_SESSION_ID", None)
        proc = subprocess.run(
            [sys.executable, str(SCRIPT)],
            input=json.dumps({"tool_name": tool, "tool_input": {}}),
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
            cwd=str(tmp_path),
        )
        assert proc.returncode == 0, proc.stderr
        out = json.loads(proc.stdout) if proc.stdout.strip() else {}
        msg = out.get("systemMessage", "")
        # The outcome record's own "not written" warning is drained into the
        # same line ahead of the hook's text, which is the point: both say
        # nothing was written. Until hook-review ticket 46 the store's
        # "session unknown; not touched" was the drained warning and the line
        # said "(session unknown)"; the mark now returns before the store for
        # a payload naming no session, and the line names that reason.
        assert (
            f"[ivy-activity] activity signal mcp:{tool} not recorded "
            "(the hook input names no session)"
        ) in msg, msg
        assert "outcome record not written: the hook input names no session" in msg, msg
        assert not any(tmp_path.rglob("session-activity"))

    def test_an_ambient_session_is_not_recorded_to(self, tmp_path):
        """Hook-review ticket 46: the flag is the payload's session's, and the line says so.

        With no session in the input and ``IVY_SESSION_ID`` naming one, the
        hook touched THAT session's flag and said ``recorded`` -- the key the
        line tested came through the ambient fallback, so it was always there.
        """
        tool = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_status"
        env = os.environ.copy()
        env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
        env["TMPDIR"] = str(tmp_path)
        env["IVY_SESSION_ID"] = "peer"
        proc = subprocess.run(
            [sys.executable, str(SCRIPT)],
            input=json.dumps({"tool_name": tool, "tool_input": {}}),
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
            cwd=str(tmp_path),
        )
        assert proc.returncode == 0, proc.stderr
        msg = json.loads(proc.stdout).get("systemMessage", "")
        assert not _flag_path(tmp_path, "peer").exists(), msg
        assert (
            f"[ivy-activity] activity signal mcp:{tool} not recorded "
            "(the hook input names no session)"
        ) in msg, msg
        assert "recorded 1 activity signal" not in msg, msg
