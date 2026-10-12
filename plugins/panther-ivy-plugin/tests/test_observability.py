"""Tests for observability hook scripts and the log_event utility.

Unit tests import log_event directly.
Integration tests invoke each hook script via subprocess.
"""

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# Resolve the observability/ hook directory; log_event itself is imported
# from lib.log_event via _SCRIPTS_DIR after PR4 moved it into the lib/ package.
_OBS_DIR = (
    Path(__file__).resolve().parent.parent
    / "hooks"
    / "scripts"
    / "observability"
)


def _run_python_hook(
    script: Path,
    json_input: dict,
    env_extra: dict | None = None,
    event_type: str | None = None,
) -> subprocess.CompletedProcess:
    """Run a Python hook script with JSON piped to stdin."""
    run_env = os.environ.copy()
    if env_extra:
        run_env.update(env_extra)
    cmd = ["python3", str(script)]
    if event_type:
        cmd.extend(["--event", event_type])
    return subprocess.run(
        cmd,
        input=json.dumps(json_input),
        capture_output=True,
        text=True,
        timeout=10,
        env=run_env,
    )


def _read_last_event(events_file: Path) -> dict:
    """Read the last JSONL line from an events file."""
    lines = events_file.read_text().strip().splitlines()
    assert len(lines) > 0, "hook-events.jsonl is empty"
    return json.loads(lines[-1])


# ---------------------------------------------------------------------------
# Unit tests: log_event.py
# ---------------------------------------------------------------------------

import importlib
import sys

_SCRIPTS_DIR = (
    Path(__file__).resolve().parent.parent
    / "hooks"
    / "scripts"
)

sys.path.insert(0, str(_SCRIPTS_DIR))
from lib.hook_utils import resolve_log_dir
from lib.log_event import log_event


def _drain():
    """Drain the warning buffer the code under test is writing to *right now*.

    The same resolver as ``test_side_state.py::_io``. Fourteen files in this suite purge
    ``lib.hook_utils*`` from ``sys.modules`` in a fixture teardown, and xdist puts an arbitrary
    set of them in this worker ahead of this file. The unwritable-dir warning below is pushed by
    ``lib.side_state._store._warn``, which imports ``push_warning`` lazily and so pushes into
    whatever ``lib.hook_utils.io`` is current at call time; a module-level
    ``from lib.hook_utils import drain_warnings`` kept draining the object current at
    collection -- a buffer nobody writes to after such a purge. Measured 2026-09-18 (hook-review
    ticket 22): behind ``test_hook_utils.py`` in one process the assertion read ``len([]) == 1``
    and failed; in isolation it passed. Resolving per call puts both sides on one object.
    """
    return importlib.import_module("lib.hook_utils.io").drain_warnings()


def _drain_log_event_buffer():
    """Drain the buffer ``lib.log_event`` itself pushes into.

    One step further than ``_drain`` above, for the same hazard. ``log_event``
    binds ``push_warning`` at **module import** (``lib/log_event.py``'s
    top-level ``from lib.hook_utils import push_warning``), while ``_drain``
    resolves ``lib.hook_utils.io`` fresh at call time. Those are one object in
    isolation and two once any sibling file's teardown has purged
    ``lib.hook_utils*`` from ``sys.modules`` -- fourteen files do, and xdist
    decides which of them shares this worker. Measured on this very test
    (ticket 28): alone it read one warning, behind ``test_hook_utils.py`` it
    read zero.

    Reading ``drain_warnings`` out of the pushing function's own globals puts
    both halves on one buffer whatever the import history was. This is a test
    artefact only: a real hook process imports ``io`` once.
    """
    mod = importlib.import_module("lib.log_event")
    return mod.push_warning.__globals__["drain_warnings"]()


class TestLogEvent:
    """Unit tests for the log_event utility."""

    def test_creates_directory_and_file(self, tmp_path, monkeypatch):
        monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "obs"))
        result = log_event("TestEvent", "test-sess")
        assert result is not None
        assert result.exists()
        assert result.name == "hook-events.jsonl"
        assert result == tmp_path / "obs" / "sessions" / "test-sess" / "hook-events.jsonl"

    def test_appends_jsonl_lines(self, tmp_path, monkeypatch):
        monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "obs"))
        events_file = tmp_path / "obs" / "sessions" / "test-sess" / "hook-events.jsonl"
        for i in range(3):
            log_event("Event", "test-sess", {"i": i})
        lines = events_file.read_text().strip().splitlines()
        assert len(lines) == 3
        for line in lines:
            parsed = json.loads(line)
            assert "timestamp" in parsed

    def test_event_fields(self, tmp_path, monkeypatch):
        monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "obs"))
        log_event("PreToolUse", "sess-123", {"tool": "Bash"})
        event = _read_last_event(
            tmp_path / "obs" / "sessions" / "sess-123" / "hook-events.jsonl"
        )
        assert event["event_type"] == "PreToolUse"
        assert event["session_id"] == "sess-123"
        assert event["payload"]["tool"] == "Bash"
        assert "timestamp" in event
        assert "cwd" in event

    def test_empty_payload_omitted(self, tmp_path, monkeypatch):
        monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "obs"))
        log_event("Stop", "sess-1", None)
        event = _read_last_event(
            tmp_path / "obs" / "sessions" / "sess-1" / "hook-events.jsonl"
        )
        assert "payload" not in event

    def test_never_raises(self, tmp_path, monkeypatch):
        """A ``None`` session id fails closed: no write, no raise.

        ``IVY_WORKSPACE_ROOT`` is cleared alongside the three session
        variables because the key chain does not stop at the environment --
        its last link reads the workspace session file for the resolved
        root, so leaving a root in place would let the id resolve after all.
        """
        monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "obs"))
        for var in (
            "IVY_SESSION_ID",
            "CLAUDE_SESSION_ID",
            "CLAUDE_CODE_SESSION_ID",
            "IVY_WORKSPACE_ROOT",
        ):
            monkeypatch.delenv(var, raising=False)
        monkeypatch.chdir(tmp_path)
        assert log_event("Bad", None) is None
        assert not (tmp_path / "obs").exists()

    def test_empty_session_id_is_refused_not_normalized(self, tmp_path, monkeypatch):
        """An empty id names no session, and the slot then writes nothing.

        Before the ``HOOK_EVENTS`` migration this wrote a real event whose
        ``session_id`` field read ``"unknown"``, into a ``sessions/unknown/``
        directory shared by every unidentifiable session. The store treats
        ``"unknown"`` as naming no session at all, so every verb on that
        handle returns without touching the disk -- a record nobody can
        attribute is not kept.

        The isolation is the same as ``test_never_raises`` above and as
        ``test_unknown_session_keeps_nothing`` in ``test_mcp_health_state``:
        the three session variables AND the workspace root, because the
        resolver's last link reads a workspace-scoped session-id file.
        """
        monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "obs"))
        for var in (
            "IVY_SESSION_ID",
            "CLAUDE_SESSION_ID",
            "CLAUDE_CODE_SESSION_ID",
            "IVY_WORKSPACE_ROOT",
        ):
            monkeypatch.delenv(var, raising=False)
        monkeypatch.chdir(tmp_path)
        assert log_event("Stop", "") is None
        assert not (tmp_path / "obs").exists()

    def test_extended_schema_fields(self, tmp_path, monkeypatch):
        monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "obs"))
        log_event(
            "PostToolUse",
            "sess-42",
            {"tool": "Bash"},
            channel="mcp",
            name="ivy_verify",
            status="error",
            duration_ms=12.345,
            call_id="cid-42",
        )
        event = _read_last_event(
            tmp_path / "obs" / "sessions" / "sess-42" / "hook-events.jsonl"
        )
        assert event["channel"] == "mcp"
        assert event["name"] == "ivy_verify"
        assert event["status"] == "error"
        assert event["call_id"] == "cid-42"
        assert event["duration_ms"] == 12.35

    @pytest.mark.parametrize(
        ("name", "value"),
        [
            ("IVY_OBSERVABILITY_ENABLED", "0"),
            ("CLAUDE_PLUGIN_OPTION_OBSERVABILITY_ENABLED", "false"),
        ],
    )
    def test_disabled_via_env(self, tmp_path, monkeypatch, name, value):
        """Either name switches the record off (Statusline Repair ticket 15 site 2c)."""
        monkeypatch.setenv(name, value)
        monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "obs"))
        result = log_event("Event", "sess")
        assert result is None
        assert not (tmp_path / "obs" / "sessions" / "sess" / "hook-events.jsonl").exists()

    def test_unwritable_session_dir_warns_and_names_the_path(self, tmp_path, monkeypatch):
        """A refused append is named, never silent -- by its writer.

        The prefix is ``[ivy-side-state]`` rather than
        ``[ivy-observability]`` because the slot's ``append_record`` is what
        meets the ``OSError``: it creates the session directory itself, and
        a plain file sitting where that directory belongs fails its
        ``mkdir``. It reports the refusal and returns ``False`` instead of
        raising, so ``log_event``'s own handler never sees this failure.
        """
        monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "obs"))
        _drain()
        blocked = tmp_path / "obs" / "sessions" / "sess-warn"
        blocked.parent.mkdir(parents=True)
        blocked.write_text("a file where the session directory should be")
        assert log_event("Stop", "sess-warn") is None
        warnings = _drain()
        assert len(warnings) == 1
        assert str(blocked) in warnings[0]
        assert "[ivy-side-state]" in warnings[0]

    def test_unexpected_exception_names_the_function_and_the_frame(
        self, tmp_path, monkeypatch
    ):
        """The never-raise handler must say where it caught (ticket 28, site 6).

        ``could not write <target>: unexpected <Type>: <exc>`` named neither
        the function that swallowed the exception nor the line it came from,
        so a reader of the line had no way back to the code -- and this is the
        handler of last resort, reached only by failures nothing else
        anticipated, which are exactly the ones worth locating.
        """
        monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "obs"))
        _drain_log_event_buffer()

        store_mod = importlib.import_module("lib.side_state._store")

        def _boom(self, slot, row):
            raise RuntimeError("boom")

        monkeypatch.setattr(store_mod.SideState, "append_record", _boom)

        assert log_event("Stop", "sess-boom") is None
        warnings = _drain_log_event_buffer()
        assert len(warnings) == 1
        warning = warnings[0]
        assert "[ivy-observability]" in warning
        assert "log_event" in warning
        assert "RuntimeError" in warning
        assert "boom" in warning
        assert re.search(r"\S+\.py:\d+", warning), warning

    def test_resolve_log_dir_explicit(self, monkeypatch, tmp_path):
        monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "obs"))
        path = resolve_log_dir("sess-1")
        assert path == str(tmp_path / "obs" / "sessions" / "sess-1")

    def test_resolve_log_dir_workspace(self, monkeypatch, tmp_path):
        monkeypatch.delenv("IVY_OBSERVABILITY_DIR", raising=False)
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path / "ws"))
        path = resolve_log_dir("sess-2")
        assert path == str(tmp_path / "ws" / ".observability" / "sessions" / "sess-2")

    def test_resolve_log_dir_fallback_is_tmpdir_not_literal_tmp(
        self, monkeypatch, tmp_path
    ):
        """The last resort follows $TMPDIR; the old literal /tmp was the defect.

        ``chdir`` into an empty directory is load-bearing: run from the
        plugin tree, the resolver's walk-up finds the real panther_ivy
        workspace and this never reaches the tempdir branch at all.
        """
        empty = tmp_path / "empty"
        empty.mkdir()
        monkeypatch.chdir(empty)
        monkeypatch.setenv("TMPDIR", str(tmp_path))
        monkeypatch.setattr(tempfile, "tempdir", None)
        path = resolve_log_dir("sess-3", environ={})
        assert path == str(tmp_path / "ivy-observability" / "sessions" / "sess-3")
        assert not path.startswith("/tmp/ivy-observability")

    def test_the_resolver_names_the_branch_that_gave_the_folder(
        self, monkeypatch, tmp_path
    ):
        """One folder, three ways to reach it; a caller that must tell them apart asks here.

        ``resolve_log_dir`` is that same folder with the branch dropped.
        """
        from lib.hook_utils.workspace import (
            LOG_DIR_FROM_OVERRIDE,
            LOG_DIR_FROM_TEMPDIR,
            LOG_DIR_FROM_WORKSPACE,
            resolve_log_dir_with_source,
        )

        monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "obs"))
        explicit = str(tmp_path / "obs" / "sessions" / "s")
        assert resolve_log_dir_with_source("s") == (explicit, LOG_DIR_FROM_OVERRIDE)
        assert resolve_log_dir("s") == explicit

        monkeypatch.delenv("IVY_OBSERVABILITY_DIR")
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path / "ws"))
        workspace = str(tmp_path / "ws" / ".observability" / "sessions" / "s")
        assert resolve_log_dir_with_source("s") == (workspace, LOG_DIR_FROM_WORKSPACE)
        assert resolve_log_dir("s") == workspace

        empty = tmp_path / "empty"
        empty.mkdir()
        monkeypatch.chdir(empty)
        monkeypatch.setenv("TMPDIR", str(tmp_path))
        monkeypatch.setattr(tempfile, "tempdir", None)
        fallback = str(tmp_path / "ivy-observability" / "sessions" / "s")
        assert resolve_log_dir_with_source("s", environ={}) == (
            fallback,
            LOG_DIR_FROM_TEMPDIR,
        )
        assert resolve_log_dir("s", environ={}) == fallback


# ---------------------------------------------------------------------------
# Integration tests: observability hook scripts
# ---------------------------------------------------------------------------

# Map of event_type -> (sample_input, expected_payload_keys)
# All events except PostToolUseFailure use observe.py --event <type>
_OBSERVE_SPECS = {
    "SessionStart": (
        {
            "session_id": "int-test",
            "source": "startup",
            "model": "claude-opus-4-7",
            "agent_type": "main",
            "permission_mode": "default",
        },
        ["source", "model", "agent_type", "permission_mode"],
    ),
    "PreToolUse": (
        {
            "session_id": "int-test",
            "tool_name": "Bash",
            "tool_use_id": "tu_1",
            "tool_input": {"command": "ls -la"},
        },
        ["tool_name", "tool_use_id", "tool_summary"],
    ),
    "PostToolUse": (
        {
            "session_id": "int-test",
            "tool_name": "Bash",
            "tool_use_id": "tu_2",
        },
        ["tool_name", "tool_use_id", "is_mcp_tool"],
    ),
    "Stop": (
        {
            "session_id": "int-test",
            "stop_hook_active": False,
            "last_assistant_message": "Done.",
        },
        ["stop_hook_active", "message_length"],
    ),
    "SubagentStart": (
        {
            "session_id": "int-test",
            "agent_id": "agent-42",
            "agent_type": "Explore",
        },
        ["agent_id", "agent_type"],
    ),
    "SubagentStop": (
        {
            "session_id": "int-test",
            "agent_id": "agent-42",
            "agent_type": "Explore",
            "stop_hook_active": False,
            "last_assistant_message": "Found it.",
        },
        ["agent_id", "agent_type", "stop_hook_active", "message_length"],
    ),
    "SessionEnd": (
        {
            "session_id": "int-test",
            "reason": "prompt_input_exit",
        },
        ["reason"],
    ),
    "PreCompact": (
        {
            "session_id": "int-test",
            "trigger": "auto",
            "custom_instructions": "keep context",
        },
        ["trigger", "has_custom_instructions"],
    ),
    "UserPromptSubmit": (
        {
            "session_id": "int-test",
            "prompt": "Fix the bug in auth module",
        },
        ["prompt_length", "prompt_preview"],
    ),
    "Notification": (
        {
            "session_id": "int-test",
            "notification_type": "permission_prompt",
            "title": "Permission needed",
            "message": "Allow Bash?",
        },
        ["notification_type", "title", "message_length"],
    ),
    "PermissionRequest": (
        {
            "session_id": "int-test",
            "tool_name": "Bash",
            "permission_suggestions": ["allow", "deny"],
        },
        ["tool_name", "suggestion_count"],
    ),
    "PostToolUseFailure": (
        {
            "session_id": "int-test",
            "tool_name": "Bash",
            "tool_use_id": "tu_3",
            "error": "command not found",
            "is_interrupt": False,
        },
        ["tool_name", "tool_use_id", "error", "is_interrupt"],
    ),
}

_OBSERVE_SCRIPT = _OBS_DIR / "observe.py"


class TestObsHooksHappyPath:
    """Integration tests: observe.py --event produces correct JSONL output."""

    @pytest.fixture(params=list(_OBSERVE_SPECS.keys()))
    def event_type(self, request):
        return request.param

    def test_happy_path_observe(self, tmp_path, has_python3, event_type):
        if not has_python3:
            pytest.skip("python3 required")

        sample_input, expected_keys = _OBSERVE_SPECS[event_type]
        result = _run_python_hook(
            _OBSERVE_SCRIPT,
            sample_input,
            env_extra={"IVY_OBSERVABILITY_DIR": str(tmp_path)},
            event_type=event_type,
        )
        assert result.returncode == 0

        events_file = tmp_path / "sessions" / "int-test" / "hook-events.jsonl"
        assert events_file.exists(), f"hook-events.jsonl not created for {event_type}"

        event = _read_last_event(events_file)
        assert event["event_type"] == event_type
        assert event["session_id"] == "int-test"
        for key in expected_keys:
            assert key in event.get("payload", {}), (
                f"Missing payload key '{key}' in {event_type} output"
            )



class TestObsHooksGracefulFailure:
    """Integration tests: hooks exit 0 on bad input."""

    @pytest.fixture(params=list(_OBSERVE_SPECS.keys()))
    def event_type(self, request):
        return request.param

    def test_invalid_json(self, has_python3, event_type):
        if not has_python3:
            pytest.skip("python3 required")

        result = subprocess.run(
            ["python3", str(_OBSERVE_SCRIPT), "--event", event_type],
            input="not valid json {{{",
            capture_output=True,
            text=True,
            timeout=10,
            env=os.environ.copy(),
        )
        assert result.returncode == 0

    def test_missing_session_id(self, tmp_path, has_python3, event_type):
        if not has_python3:
            pytest.skip("python3 required")

        result = _run_python_hook(
            _OBSERVE_SCRIPT,
            {"tool_name": "Bash"},
            env_extra={"IVY_OBSERVABILITY_DIR": str(tmp_path)},
            event_type=event_type,
        )
        assert result.returncode == 0


class TestObsPreToolUseSummarization:
    """Tests for tool input summarization in observe.py --event PreToolUse."""

    def _run(self, tmp_path, tool_name, tool_input):
        result = _run_python_hook(
            _OBSERVE_SCRIPT,
            {
                "session_id": "sum-test",
                "tool_name": tool_name,
                "tool_use_id": "tu_sum",
                "tool_input": tool_input,
            },
            env_extra={
                "IVY_OBSERVABILITY_DIR": str(tmp_path),
                "IVY_OBSERVABILITY_ALL_TOOLS": "1",
            },
            event_type="PreToolUse",
        )
        assert result.returncode == 0
        events_file = tmp_path / "sessions" / "sum-test" / "hook-events.jsonl"
        return _read_last_event(events_file)

    def test_bash_command_truncated(self, tmp_path, has_python3):
        if not has_python3:
            pytest.skip("python3 required")
        event = self._run(tmp_path, "Bash", {"command": "x" * 500})
        summary = event["payload"]["tool_summary"]
        assert len(summary["command"]) == 200

    def test_write_shows_file_path_and_length(self, tmp_path, has_python3):
        if not has_python3:
            pytest.skip("python3 required")
        event = self._run(
            tmp_path, "Write",
            {"file_path": "/tmp/test.py", "content": "hello world"},
        )
        summary = event["payload"]["tool_summary"]
        assert summary["file_path"] == "/tmp/test.py"
        assert summary["content_length"] == 11

    def test_mcp_tool_parsed(self, tmp_path, has_python3):
        if not has_python3:
            pytest.skip("python3 required")
        event = self._run(
            tmp_path,
            "mcp__plugin_ivy__ivy_verify",
            {"file": "model.ivy"},
        )
        summary = event["payload"]["tool_summary"]
        assert summary["mcp_server"] == "plugin_ivy"
        assert summary["mcp_tool"] == "ivy_verify"

    def test_read_shows_file_path(self, tmp_path, has_python3):
        if not has_python3:
            pytest.skip("python3 required")
        event = self._run(
            tmp_path, "Read",
            {"file_path": "/tmp/data.txt"},
        )
        summary = event["payload"]["tool_summary"]
        assert summary["file_path"] == "/tmp/data.txt"

    def test_unknown_tool_shows_keys(self, tmp_path, has_python3):
        if not has_python3:
            pytest.skip("python3 required")
        event = self._run(
            tmp_path, "CustomTool",
            {"alpha": 1, "beta": 2},
        )
        summary = event["payload"]["tool_summary"]
        assert set(summary["keys"]) == {"alpha", "beta"}


class TestObsPreToolUseActorIdentity:
    """PreToolUse must record who acted, and what the runtime actually sent.

    The archive is only as good as the fields this hook chose to look for. Before
    these cases the PreToolUse branch built a fixed four-key payload that omitted
    agent identity while SubagentStart/Stop captured it, so 6,138 archived records
    could not answer "does PreToolUse carry the acting agent?" -- the absence proved
    only what the hook stored. Any guard keyed on the acting agent (an enforcement
    check for an agent's declared `forbidden_tools`, say) depends on that answer.
    """

    def _run(self, tmp_path, payload, env_extra=None):
        env = {
            "IVY_OBSERVABILITY_DIR": str(tmp_path),
            "IVY_OBSERVABILITY_ALL_TOOLS": "1",
        }
        env.update(env_extra or {})
        result = _run_python_hook(
            _OBSERVE_SCRIPT, payload, env_extra=env, event_type="PreToolUse"
        )
        assert result.returncode == 0
        events = tmp_path / "sessions" / payload["session_id"] / "hook-events.jsonl"
        return _read_last_event(events)

    def test_agent_identity_recorded_when_sent(self, tmp_path, has_python3):
        if not has_python3:
            pytest.skip("python3 required")
        event = self._run(
            tmp_path,
            {
                "session_id": "actor-present",
                "tool_name": "Write",
                "tool_use_id": "tu_1",
                "tool_input": {"file_path": "/tmp/x.ivy", "content": "hi"},
                "agent_id": "ag_42",
                "agent_type": "panther-ivy-plugin:ivy-reviewer-agent",
            },
        )
        assert event["payload"]["agent_id"] == "ag_42"
        assert (
            event["payload"]["agent_type"]
            == "panther-ivy-plugin:ivy-reviewer-agent"
        )

    def test_identity_keys_present_but_empty_when_not_sent(
        self, tmp_path, has_python3
    ):
        if not has_python3:
            pytest.skip("python3 required")
        event = self._run(
            tmp_path,
            {
                "session_id": "actor-absent",
                "tool_name": "Write",
                "tool_use_id": "tu_2",
                "tool_input": {"file_path": "/tmp/x.ivy", "content": "hi"},
            },
        )
        assert event["payload"]["agent_id"] == ""
        assert event["payload"]["agent_type"] == ""

    def test_raw_input_keys_are_not_recorded_by_default(
        self, tmp_path, has_python3
    ):
        if not has_python3:
            pytest.skip("python3 required")
        event = self._run(
            tmp_path,
            {
                "session_id": "keys-off",
                "tool_name": "Write",
                "tool_use_id": "tu_3",
                "tool_input": {"file_path": "/tmp/x.ivy", "content": "hi"},
            },
        )
        assert "input_keys" not in event["payload"]

    def test_raw_input_keys_distinguish_absent_from_empty(
        self, tmp_path, has_python3
    ):
        """The whole point: an empty agent_type is ambiguous, input_keys is not."""
        if not has_python3:
            pytest.skip("python3 required")
        event = self._run(
            tmp_path,
            {
                "session_id": "keys-on",
                "tool_name": "Write",
                "tool_use_id": "tu_4",
                "tool_input": {"file_path": "/tmp/x.ivy", "content": "hi"},
                "agent_type": "",
            },
            env_extra={"IVY_OBSERVABILITY_RAW_KEYS": "1"},
        )
        keys = event["payload"]["input_keys"]
        assert keys == sorted(keys), "keys must be sorted for stable diffing"
        # agent_type was sent, as an empty string -- the payload field alone cannot
        # say that, which is exactly what input_keys is here to disambiguate.
        assert event["payload"]["agent_type"] == ""
        assert "agent_type" in keys
        assert "agent_id" not in keys
