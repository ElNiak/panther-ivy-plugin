"""Tests for posttooluse/lint/ivy.py PostToolUse hook.

Verifies:
  - Activity flag is touched on .ivy file edits.
  - Activity flag is NOT touched for non-.ivy files.
  - Existing lint-output behavior is unchanged.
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
SCRIPT = PLUGIN_ROOT / "hooks" / "scripts" / "posttooluse/lint/ivy.py"


#: The agent keys a subagent's PostToolUse input carries at its top level, with
#: neutral values. The main thread's input carries neither key: the key shape
#: ``tests/test_observe.py`` records for that event.
SUBAGENT = {"agent_id": "a0b1c2d3e4f5a6b7c", "agent_type": "general-purpose"}


def _run_hook(
    tmp_path: Path,
    file_path: str,
    *,
    session_id: str = "test-ivy-lint-42",
    agent: dict[str, str] | None = None,
) -> dict:
    env = os.environ.copy()
    env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
    env["IVY_SESSION_ID"] = session_id
    env["TMPDIR"] = str(tmp_path)

    # The payload names the session too, as the runtime's always does: an id
    # from the environment alone is ambient, and the outcome record then writes
    # no row and says so ahead of the line these cases pin (hook-review ticket 44).
    payload = {
        "session_id": session_id,
        "tool_name": "Write",
        "tool_input": {"file_path": file_path},
        **(agent or {}),
    }
    proc = subprocess.run(
        [sys.executable, str(SCRIPT)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=10,
        env=env,
        cwd=str(tmp_path),
    )
    assert proc.returncode == 0, f"Hook exited {proc.returncode}: {proc.stderr}"
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


def _flag_path(tmp_path: Path, session_id: str = "test-ivy-lint-42") -> Path:
    return tmp_path / "observability" / "sessions" / session_id / "session-activity"


class TestActivityFlagOnIvyEdit:
    def test_flag_created_for_ivy_file(self, tmp_path):
        ivy_file = tmp_path / "test.ivy"
        ivy_file.write_text("#lang ivy1.7\nrelation foo(X:t)\n")
        _run_hook(tmp_path, str(ivy_file))
        assert _flag_path(tmp_path).exists(), "Activity flag should be created for .ivy file edit"

    def test_flag_idempotent_on_repeated_edits(self, tmp_path):
        ivy_file = tmp_path / "test.ivy"
        ivy_file.write_text("#lang ivy1.7\nrelation foo(X:t)\n")
        _run_hook(tmp_path, str(ivy_file))
        mtime1 = _flag_path(tmp_path).stat().st_mtime
        _run_hook(tmp_path, str(ivy_file))
        # Flag should still exist (touch is idempotent)
        assert _flag_path(tmp_path).exists()

    def test_flag_not_created_for_py_file(self, tmp_path):
        py_file = tmp_path / "test.py"
        py_file.write_text("x = 1\n")
        _run_hook(tmp_path, str(py_file))
        assert not _flag_path(tmp_path).exists(), "Activity flag must NOT be created for .py file"

    def test_flag_not_created_for_empty_path(self, tmp_path):
        _run_hook(tmp_path, "")
        assert not _flag_path(tmp_path).exists(), "Activity flag must NOT be created for empty path"


class TestLintOutputUnchanged:
    def test_structurally_clean_file_emits_noop(self, tmp_path):
        ivy_file = tmp_path / "clean.ivy"
        ivy_file.write_text("#lang ivy1.7\nrelation foo(X:t)\n")
        out = _run_hook(tmp_path, str(ivy_file))
        msg = out.get("systemMessage", "")
        assert msg.startswith("[ivy-noop] clean.ivy: main session;"), f"main-session line, got: {msg!r}"
        out = _run_hook(tmp_path, str(ivy_file), agent=SUBAGENT)
        msg = out.get("systemMessage", "")
        assert msg.startswith("[ivy-noop] clean.ivy structurally clean"), f"subagent line, got: {msg!r}"

    def test_missing_lang_header_emits_lint_warning(self, tmp_path):
        ivy_file = tmp_path / "bad.ivy"
        ivy_file.write_text("# no lang header\nrelation foo(X:t)\n")
        out = _run_hook(tmp_path, str(ivy_file), agent=SUBAGENT)
        msg = out.get("systemMessage", "")
        assert "[ivy-lint]" in msg, f"Missing lang header should emit lint warning, got: {msg!r}"


def _context(out: dict) -> str:
    return (out.get("hookSpecificOutput") or {}).get("additionalContext", "") or ""


class TestHashInsideAStringIsNotAComment:
    """Site 4 (hook-review ticket 30): strings are stripped with comments, in one pass.

    Comments used to be stripped first, so the ``#`` inside ``"#"`` began a
    "comment" that ate the rest of its line -- closing brace included -- and a
    well-formed file was reported as ``Unbalanced braces``.
    """

    def test_a_hash_in_a_string_literal_does_not_unbalance_the_braces(self, tmp_path):
        ivy_file = tmp_path / "hash_in_string.ivy"
        ivy_file.write_text(
            "#lang ivy1.7\n"
            "object probe = {\n"
            '    after init { marker := "#" }\n'
            "}\n"
        )
        out = _run_hook(tmp_path, str(ivy_file), agent=SUBAGENT)
        assert "Unbalanced braces" not in _context(out), out
        assert out.get("systemMessage", "").startswith("[ivy-noop]"), out

    def test_a_brace_inside_a_comment_or_a_string_is_still_ignored(self, tmp_path):
        ivy_file = tmp_path / "ignored_braces.ivy"
        ivy_file.write_text(
            "#lang ivy1.7\n"
            "# a stray { in a comment\n"
            'object probe = { after init { marker := "}" } }\n'
        )
        out = _run_hook(tmp_path, str(ivy_file), agent=SUBAGENT)
        assert out.get("systemMessage", "").startswith("[ivy-noop]"), out

    def test_a_real_imbalance_is_still_reported(self, tmp_path):
        ivy_file = tmp_path / "unbalanced.ivy"
        ivy_file.write_text('#lang ivy1.7\nobject probe = {\n    after init { marker := "#" }\n')
        out = _run_hook(tmp_path, str(ivy_file), agent=SUBAGENT)
        assert "Unbalanced braces: 2 open vs 1 close" in _context(out), out


class TestAnEmptyFileIsStillCheckedForItsHeader:
    """Site 5: an empty file returned before the header check ran."""

    @pytest.mark.parametrize("content", ["", "\n\n  \n"])
    def test_an_empty_file_reports_both_findings(self, tmp_path, content):
        ivy_file = tmp_path / "empty.ivy"
        ivy_file.write_text(content)
        out = _run_hook(tmp_path, str(ivy_file), agent=SUBAGENT)
        context = _context(out)
        assert "File is empty" in context, out
        assert "Missing #lang ivy1.7 header" in context, out


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a mode-000 file")
class TestActivityIsMarkedOnlyForAFileThatWasRead:
    """Site 6: ``mark_session_activity`` ran before the read, so a failed read marked it."""

    def test_an_unreadable_file_marks_no_activity(self, tmp_path):
        ivy_file = tmp_path / "locked.ivy"
        ivy_file.write_text("#lang ivy1.7\n")
        ivy_file.chmod(0)
        try:
            out = _run_hook(tmp_path, str(ivy_file))
        finally:
            ivy_file.chmod(0o644)
        assert "Could not read file" in _context(out), out
        assert "subagent only" not in _context(out), "the main session is told nothing false about its reach"
        assert not _flag_path(tmp_path).exists(), "a file the hook could not read is not activity"


#: No header and one unclosed brace: two findings wherever they are reported.
MALFORMED = "type probe_t\nobject probe_o = {\n"


class TestFindingsReachASubagentOnly:
    """The main session gets the Language Server's diagnostics for its own edits;
    a subagent gets none for its edits, so the findings are reported to a subagent
    alone. The id, not the type, marks a subagent. An unreadable file is still
    reported in the main session: ``TestActivityIsMarkedOnlyForAFileThatWasRead``
    runs as the main session.
    """

    def test_the_main_session_gets_a_noop_and_is_still_marked_active(self, tmp_path: Path):
        ivy_file = tmp_path / "malformed.ivy"
        ivy_file.write_text(MALFORMED)
        out = _run_hook(tmp_path, str(ivy_file))
        assert out.get("systemMessage", "").startswith("[ivy-noop] malformed.ivy: main session"), out
        assert _context(out) == "", out
        assert _flag_path(tmp_path).exists(), "the main session's .ivy write is still activity"

    def test_a_subagent_gets_the_findings(self, tmp_path: Path):
        ivy_file = tmp_path / "malformed.ivy"
        ivy_file.write_text(MALFORMED)
        out = _run_hook(tmp_path, str(ivy_file), agent=SUBAGENT)
        assert out.get("systemMessage", "").startswith("[ivy-lint] 2 warning(s) in malformed.ivy"), out
        assert "[IVY-LINT] Structural issues in malformed.ivy" in _context(out), out
        assert "Unbalanced braces: 1 open vs 0 close" in _context(out), out
        assert _context(out).endswith("the main session reads the Language Server's diagnostics."), out
        assert _flag_path(tmp_path).exists()

    def test_an_agent_type_without_an_id_is_the_main_session(self, tmp_path: Path):
        ivy_file = tmp_path / "malformed.ivy"
        ivy_file.write_text(MALFORMED)
        out = _run_hook(tmp_path, str(ivy_file), agent={"agent_type": "panther-ivy-plugin:ivy-meta-agent"})
        assert out.get("systemMessage", "").startswith("[ivy-noop] malformed.ivy: main session"), out
        assert _context(out) == "", out

    def test_an_empty_agent_id_is_the_main_session(self, tmp_path: Path):
        ivy_file = tmp_path / "malformed.ivy"
        ivy_file.write_text(MALFORMED)
        out = _run_hook(tmp_path, str(ivy_file), agent={"agent_id": "", "agent_type": "general-purpose"})
        assert out.get("systemMessage", "").startswith("[ivy-noop] malformed.ivy: main session"), out
        assert _context(out) == "", out

    def test_a_clean_file_in_a_subagent_is_a_noop(self, tmp_path: Path):
        ivy_file = tmp_path / "clean.ivy"
        ivy_file.write_text("#lang ivy1.7\nobject probe_o = {}\n")
        out = _run_hook(tmp_path, str(ivy_file), agent=SUBAGENT)
        assert out.get("systemMessage", "").startswith("[ivy-noop] clean.ivy structurally clean"), out

    @pytest.mark.parametrize("agent", [None, SUBAGENT], ids=["main session", "subagent"])
    def test_a_file_that_is_not_utf8_is_reported_unread(self, tmp_path: Path, agent: dict[str, str] | None):
        ivy_file = tmp_path / "latin1.ivy"
        ivy_file.write_bytes(b"#lang ivy1.7\nobject o = { \xe9 }\n")
        out = _run_hook(tmp_path, str(ivy_file), agent=agent)
        assert "Could not read file" in _context(out), out
        assert not _flag_path(tmp_path).exists(), "a file the hook could not read is not activity"
