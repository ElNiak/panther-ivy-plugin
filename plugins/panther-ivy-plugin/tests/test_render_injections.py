"""Tests for ``scripts/render-injections.py``: its ledger file and its agents.

The reader is run by a person, so it has no hook payload: given no session it
reads the current session's ledger, and it finds that session itself. Each row
names the agent its hook's input named; the report counts injections per agent
group and can be narrowed to one agent.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests._hook_run import plugin_python

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "scripts" / "render-injections.py"

_HOOK_SCRIPTS_DIR = str(PLUGIN_ROOT / "hooks" / "scripts")
if _HOOK_SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _HOOK_SCRIPTS_DIR)


def _load():
    spec = importlib.util.spec_from_file_location("render_injections", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class TestResolveLedger:
    def test_no_session_given_reads_the_current_sessions_ledger(self, monkeypatch):
        from lib.side_state import INJECTIONS, side_state

        for var in ("CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID"):
            monkeypatch.delenv(var, raising=False)
        monkeypatch.setenv("IVY_SESSION_ID", "sess-current")
        seeded = side_state({"session_id": "sess-current"})
        assert seeded.append_record(INJECTIONS, {"event": "SessionStart"})

        found = _load().resolve_ledger(None, None)

        assert found is not None and found == seeded.path(INJECTIONS)

    def test_a_named_session_wins_over_the_current_one(self, monkeypatch):
        from lib.side_state import INJECTIONS, side_state

        monkeypatch.setenv("IVY_SESSION_ID", "sess-current")
        named = side_state({"session_id": "sess-named"}).path(INJECTIONS)

        assert _load().resolve_ledger("sess-named", None) == named

    def test_an_explicit_file_wins_over_every_session(self, monkeypatch, tmp_path: Path):
        monkeypatch.setenv("IVY_SESSION_ID", "sess-current")
        explicit = tmp_path / "elsewhere.jsonl"

        assert _load().resolve_ledger("sess-named", str(explicit)) == explicit


def _row(event, hook, size, agent=None, tag="-"):
    """One ledger row naming ``agent`` (``(agent_id, agent_type)``).

    None writes neither key, the shape of a row written before rows named
    their agent.
    """
    pair = {} if agent is None else {"agent_id": agent[0], "agent_type": agent[1]}
    return {
        "event": event, "hook": hook, "tag": tag, "bytes": size, "emitted": True,
        "delivers_to": "model", **pair,
    }


def _agent_rows() -> list[dict]:
    return [
        _row("SessionStart", "workspace/detect.py", 900, ("", "")),
        _row("PostToolUse", "record/skill-invocation.py", 700, ("aexp1", "Explore")),
        _row("PostToolUse", "record/skill-invocation.py", 600, ("aexp2", "Explore")),
        _row("PreToolUse", "workspace/scope.py", 1600, ("agp1", "general-purpose")),
        _row("SessionStart", "prompt/using-plugin.py", 500),
    ]


class TestTheAgents:
    """The per-agent line, and the ``--agent`` filter."""

    LINE = (
        "agents: main thread 1 · Explore 2 (2 agents) · general-purpose 1 (1 agent)"
        " · not recorded (written before rows named their agent) 1"
    )

    def test_the_line_counts_injections_per_group_in_order(self):
        lines = _load().render(_agent_rows(), "sid-a").splitlines()
        assert lines[1] == self.LINE, lines

    def test_a_type_narrows_the_table_and_the_header(self):
        text = _load().render(_agent_rows(), "sid-a", agent="Explore")
        lines = text.splitlines()
        assert "2 injections" in lines[0] and "agent: Explore" in lines[0], lines[0]
        assert "1.3 KB to the model" in lines[0], lines[0]
        assert lines[1] == self.LINE, "the line counts the whole ledger"
        assert "record/skill-invocation.py" in text
        assert "workspace/detect.py" not in text and "workspace/scope.py" not in text

    def test_the_main_thread_is_asked_for_by_its_label(self):
        text = _load().render(_agent_rows(), "sid-a", agent="main thread")
        assert "1 injections" in text.splitlines()[0], text
        assert "workspace/detect.py" in text
        assert "prompt/using-plugin.py" not in text, "a row with no key is not the main thread's"

    def test_rows_written_before_rows_named_their_agent_are_asked_for_by_their_label(self):
        text = _load().render(
            _agent_rows(), "sid-a",
            agent="not recorded (written before rows named their agent)",
        )
        assert "prompt/using-plugin.py" in text and "workspace/detect.py" not in text

    def test_a_filter_that_selects_nothing_says_so_and_keeps_the_line(self):
        lines = _load().render(_agent_rows(), "sid-a", agent="nobody").splitlines()
        assert lines == ["session sid-a   no injection names agent nobody", self.LINE]

    def test_the_command_line_takes_the_filter(self, tmp_path: Path):
        ledger = tmp_path / "injections.jsonl"
        ledger.write_text("".join(json.dumps(r) + "\n" for r in _agent_rows()))
        proc = subprocess.run(
            [plugin_python(), str(SCRIPT), "--file", str(ledger), "--agent", "agp1"],
            capture_output=True, text=True, timeout=30, env=os.environ.copy(),
        )
        assert proc.returncode == 0, proc.stderr
        head = proc.stdout.splitlines()[0]
        assert "1 injections" in head and "agent: agp1" in head, proc.stdout
        assert "workspace/scope.py" in proc.stdout
