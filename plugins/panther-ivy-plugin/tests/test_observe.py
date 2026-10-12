"""Tests for the consolidated observe.py observability script."""

import json
import re
import subprocess
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

OBSERVE_SCRIPT = (
    Path(__file__).parent.parent
    / "hooks"
    / "scripts"
    / "observability"
    / "observe.py"
)


def _run_observe(event_type: str, json_input: dict, env: dict | None = None) -> subprocess.CompletedProcess:
    run_env = os.environ.copy()
    run_env["IVY_OBSERVABILITY_ENABLED"] = "1"
    if env:
        run_env.update(env)
    return subprocess.run(
        ["python3", str(OBSERVE_SCRIPT), "--event", event_type],
        input=json.dumps(json_input),
        capture_output=True,
        text=True,
        timeout=10,
        env=run_env,
    )


class TestObserveParametric:
    """Test that the parametric observer handles all event types."""

    @pytest.mark.parametrize("event_type", [
        "SessionStart", "SessionEnd", "Stop",
        "SubagentStart", "SubagentStop",
        "UserPromptSubmit", "Notification",
        "PermissionRequest", "PreCompact",
        "PreToolUse", "PostToolUse",
    ])
    def test_event_logged(self, event_type, tmp_path):
        """Each event type should produce a JSONL event in the log directory."""
        session_dir = tmp_path / "sessions" / "test-sess"
        result = _run_observe(
            event_type,
            {"session_id": "test-sess", "tool_name": "Bash", "command": "ls"},
            env={"IVY_OBSERVABILITY_DIR": str(tmp_path)},
        )
        assert result.returncode == 0
        events_file = session_dir / "hook-events.jsonl"
        assert events_file.exists(), f"No hook-events.jsonl for {event_type}"
        lines = events_file.read_text().strip().split("\n")
        assert len(lines) >= 1
        event = json.loads(lines[-1])
        assert event["event_type"] == event_type

    def test_pre_tool_use_skips_read_tools(self, tmp_path):
        """PreToolUse should skip Read/Grep/Glob unless IVY_OBSERVABILITY_ALL_TOOLS."""
        session_dir = tmp_path / "sessions" / "test-sess"
        result = _run_observe(
            "PreToolUse",
            {"session_id": "test-sess", "tool_name": "Read"},
            env={"IVY_OBSERVABILITY_DIR": str(tmp_path)},
        )
        assert result.returncode == 0
        events_file = session_dir / "hook-events.jsonl"
        assert not events_file.exists()

    def test_session_end_includes_tool_summary(self, tmp_path):
        """SessionEnd should read back events and produce a tool summary."""
        session_dir = tmp_path / "sessions" / "test-sess"
        session_dir.mkdir(parents=True)
        events_file = session_dir / "hook-events.jsonl"
        events_file.write_text(
            json.dumps({"event_type": "PreToolUse", "payload": {"tool_name": "Bash"}}) + "\n"
            + json.dumps({"event_type": "PreToolUse", "payload": {"tool_name": "Bash"}}) + "\n"
            + json.dumps({"event_type": "PreToolUse", "payload": {"tool_name": "Read"}}) + "\n"
        )
        result = _run_observe(
            "SessionEnd",
            {"session_id": "test-sess", "reason": "logout"},
            env={"IVY_OBSERVABILITY_DIR": str(tmp_path)},
        )
        assert result.returncode == 0
        lines = events_file.read_text().strip().split("\n")
        last = json.loads(lines[-1])
        assert last["event_type"] == "SessionEnd"
        assert "tool_summary" in last.get("payload", {})

    def test_session_end_envelope_is_top_level_only(self, tmp_path):
        """The Claude Code runtime rejects hookSpecificOutput for SessionEnd,
        so the real hook's stdout must carry only top-level fields.
        """
        result = _run_observe(
            "SessionEnd",
            {"session_id": "int-test", "reason": "prompt_input_exit"},
            env={"IVY_OBSERVABILITY_DIR": str(tmp_path)},
        )
        assert result.returncode == 0
        payload = json.loads(result.stdout.strip())
        assert "hookSpecificOutput" not in payload
        assert payload["systemMessage"].startswith("[ivy-obs]")

    def test_post_tool_use_captures_the_ivy_tools_tool_response(self, tmp_path):
        """B3a/R5: the hook-side tool_response for an ivy-tools call is unobserved.

        No session has ever recorded it, so every consumer of it was written
        against a guess. This capture is what lets the next session cut a
        fixture from a real payload -- so it records the raw shape verbatim
        (here a content-block list), never an unwrapped string.
        """
        session_dir = tmp_path / "sessions" / "test-sess"
        blocks = [
            {"type": "text", "text": "## Verification: PASS\n**Duration**: 0.38s"}
        ]
        result = _run_observe(
            "PostToolUse",
            {
                "session_id": "test-sess",
                "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_verify",
                "tool_response": blocks,
            },
            env={"IVY_OBSERVABILITY_DIR": str(tmp_path)},
        )
        assert result.returncode == 0, result.stderr

        event = json.loads(
            (session_dir / "hook-events.jsonl").read_text().strip().split("\n")[-1]
        )
        payload = event["payload"]
        assert json.loads(payload["tool_response"]) == blocks
        assert payload["tool_response_truncated"] is False

    def test_post_tool_use_does_not_capture_other_servers(self, tmp_path):
        """Only the plugin's own MCP server is captured, not Serena's."""
        session_dir = tmp_path / "sessions" / "test-sess"
        result = _run_observe(
            "PostToolUse",
            {
                "session_id": "test-sess",
                "tool_name": "mcp__plugin_panther-ivy-plugin_serena__ivy_diagnostics",
                "tool_response": [{"type": "text", "text": "not ivy-lsp markdown"}],
            },
            env={"IVY_OBSERVABILITY_DIR": str(tmp_path)},
        )
        assert result.returncode == 0, result.stderr

        event = json.loads(
            (session_dir / "hook-events.jsonl").read_text().strip().split("\n")[-1]
        )
        assert "tool_response" not in event["payload"]

    def test_post_tool_use_caps_a_large_tool_response(self, tmp_path):
        """A huge result is capped rather than flooding the JSONL stream."""
        session_dir = tmp_path / "sessions" / "test-sess"
        result = _run_observe(
            "PostToolUse",
            {
                "session_id": "test-sess",
                "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_coverage",
                "tool_response": [{"type": "text", "text": "x" * 9000}],
            },
            env={"IVY_OBSERVABILITY_DIR": str(tmp_path)},
        )
        assert result.returncode == 0, result.stderr

        event = json.loads(
            (session_dir / "hook-events.jsonl").read_text().strip().split("\n")[-1]
        )
        payload = event["payload"]
        assert len(payload["tool_response"]) == 4096
        assert payload["tool_response_truncated"] is True

    def test_pre_tool_use_records_ivy_tools_parameters(self, tmp_path):
        """Ticket 07 (hook-tool-contract): an ivy-tools call was logged as its
        server and tool name only, so no parameter question could be answered
        from the plugin's own log. Keys and values are recorded, values capped.
        """
        session_dir = tmp_path / "sessions" / "test-sess"
        result = _run_observe(
            "PreToolUse",
            {
                "session_id": "test-sess",
                "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_verify",
                "tool_input": {
                    "relative_path": "protocol-testing/bgp/x.ivy",
                    "timeout": 900,
                    "fan_out": False,
                    "scope": "y" * 500,
                    "extra": ["a", "b"],
                },
            },
            env={"IVY_OBSERVABILITY_DIR": str(tmp_path)},
        )
        assert result.returncode == 0, result.stderr
        event = json.loads(
            (session_dir / "hook-events.jsonl").read_text().strip().split("\n")[-1]
        )
        summary = event["payload"]["tool_summary"]
        assert summary["mcp_tool"] == "ivy_verify"
        recorded = summary["tool_input"]
        assert recorded["relative_path"] == "protocol-testing/bgp/x.ivy"
        assert recorded["timeout"] == 900
        assert recorded["fan_out"] is False
        assert len(recorded["scope"]) == 200
        assert recorded["extra"] == '["a", "b"]'

    def test_pre_tool_use_does_not_record_other_servers_parameters(self, tmp_path):
        session_dir = tmp_path / "sessions" / "test-sess"
        result = _run_observe(
            "PreToolUse",
            {
                "session_id": "test-sess",
                "tool_name": "mcp__plugin_panther-ivy-plugin_serena__find_symbol",
                "tool_input": {"name_path": "Foo"},
            },
            env={"IVY_OBSERVABILITY_DIR": str(tmp_path)},
        )
        assert result.returncode == 0, result.stderr
        event = json.loads(
            (session_dir / "hook-events.jsonl").read_text().strip().split("\n")[-1]
        )
        assert "tool_input" not in event["payload"]["tool_summary"]

    def test_post_tool_use_keeps_outcome_and_context_past_the_cap(self, tmp_path):
        """The engine appends ``outcome`` LAST, so the 4096 cap on the verbatim
        response kept it in 29 of 285 captured responses. The two contract
        blocks are recorded whole and apart, from the shape the runtime
        delivers: the structuredContent dict as JSON text.
        """
        session_dir = tmp_path / "sessions" / "test-sess"
        outcome = {"contract_version": "1.0.0", "tool": "ivy_verify", "status": "INCOMPLETE"}
        context = {"workspace": "bgp", "closure_size": 42}
        structured = {
            "success": False,
            "raw_output": "z" * 9000,
            "_context": context,
            "outcome": outcome,
        }
        result = _run_observe(
            "PostToolUse",
            {
                "session_id": "test-sess",
                "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_verify",
                "tool_input": {"relative_path": "x.ivy"},
                "tool_response": json.dumps(structured),
            },
            env={"IVY_OBSERVABILITY_DIR": str(tmp_path)},
        )
        assert result.returncode == 0, result.stderr
        payload = json.loads(
            (session_dir / "hook-events.jsonl").read_text().strip().split("\n")[-1]
        )["payload"]
        assert payload["tool_response_truncated"] is True
        assert "outcome" not in payload["tool_response"]
        assert payload["outcome"] == outcome
        assert payload["_context"] == context
        assert payload["tool_input"] == {"relative_path": "x.ivy"}

    def test_post_tool_use_reads_the_contract_from_a_dict_and_from_blocks(self, tmp_path):
        session_dir = tmp_path / "sessions" / "test-sess"
        outcome = {"status": "PASS"}
        for raw in (
            {"success": True, "outcome": outcome},
            [{"type": "text", "text": json.dumps({"success": True, "outcome": outcome})}],
        ):
            result = _run_observe(
                "PostToolUse",
                {
                    "session_id": "test-sess",
                    "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_status",
                    "tool_response": raw,
                },
                env={"IVY_OBSERVABILITY_DIR": str(tmp_path)},
            )
            assert result.returncode == 0, result.stderr
            payload = json.loads(
                (session_dir / "hook-events.jsonl").read_text().strip().split("\n")[-1]
            )["payload"]
            assert payload["outcome"] == outcome
            assert "_context" not in payload

    def test_post_tool_use_records_no_contract_for_a_plain_error_string(self, tmp_path):
        session_dir = tmp_path / "sessions" / "test-sess"
        result = _run_observe(
            "PostToolUse",
            {
                "session_id": "test-sess",
                "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_status",
                "tool_response": "Error: server not started",
            },
            env={"IVY_OBSERVABILITY_DIR": str(tmp_path)},
        )
        assert result.returncode == 0, result.stderr
        payload = json.loads(
            (session_dir / "hook-events.jsonl").read_text().strip().split("\n")[-1]
        )["payload"]
        assert "outcome" not in payload
        assert "_context" not in payload

    def test_invalid_json_graceful(self):
        """Invalid JSON on stdin should exit 0 silently."""
        result = subprocess.run(
            ["python3", str(OBSERVE_SCRIPT), "--event", "Stop"],
            input="not json",
            capture_output=True,
            text=True,
            timeout=10,
            env={**os.environ, "IVY_OBSERVABILITY_ENABLED": "1"},
        )
        assert result.returncode == 0

    @pytest.mark.parametrize(
        ("name", "value"),
        [
            ("IVY_OBSERVABILITY_ENABLED", "0"),
            ("CLAUDE_PLUGIN_OPTION_OBSERVABILITY_ENABLED", "false"),
        ],
    )
    def test_disabled_via_env(self, tmp_path, name, value):
        """IVY_OBSERVABILITY_ENABLED=0, or the plugin option alone, skips logging.

        Statusline Repair ticket 15 site 2c: either name switches it off. The
        observer's own early exit is asserted by its line: ``lib/log_event.py``
        refuses the write too, so the absent file alone cannot tell whether
        this hook honoured the switch (a mutation check found exactly that).
        """
        result = _run_observe(
            "SessionStart",
            {"session_id": "test-sess"},
            env={
                "IVY_OBSERVABILITY_DIR": str(tmp_path),
                name: value,
            },
        )
        assert result.returncode == 0
        assert "observability disabled" in result.stdout
        session_dir = tmp_path / "sessions" / "test-sess"
        assert (
            not session_dir.exists()
            or not (session_dir / "hook-events.jsonl").exists()
        )

    def test_session_start_records_resolved_workspace_root(self, tmp_path):
        """B1c/F1: cwd sits above the panther_ivy submodule and
        IVY_WORKSPACE_ROOT is deleted -- the real topology. Before B1c the
        SessionStart payload's ``workspace_root`` field read the env var
        directly, which no hook subprocess ever receives, so it was always
        the empty string. It now resolves via
        lib.workspace_root.launcher_workspace_root().
        """
        obs_dir = tmp_path / "obs"
        project_root = tmp_path / "project"
        workspace_root = (
            project_root
            / "panther"
            / "plugins"
            / "services"
            / "testers"
            / "panther_ivy"
        )
        (workspace_root / "protocol-testing").mkdir(parents=True)

        session_dir = obs_dir / "sessions" / "test-sess"
        run_env = os.environ.copy()
        run_env["IVY_OBSERVABILITY_ENABLED"] = "1"
        run_env["IVY_OBSERVABILITY_DIR"] = str(obs_dir)
        run_env.pop("IVY_WORKSPACE_ROOT", None)

        result = subprocess.run(
            ["python3", str(OBSERVE_SCRIPT), "--event", "SessionStart"],
            input=json.dumps({"session_id": "test-sess"}),
            capture_output=True,
            text=True,
            timeout=10,
            cwd=str(project_root),
            env=run_env,
        )
        assert result.returncode == 0, result.stderr
        events_file = session_dir / "hook-events.jsonl"
        assert events_file.exists()
        event = json.loads(events_file.read_text().strip().split("\n")[-1])
        assert event["payload"]["workspace_root"] == str(workspace_root)


class TestAnAgentRowKeepsTheDispatchedTypeAndName:
    """An ``Agent`` row says which agent was dispatched, and under which label.

    The row is the plugin's own record of a dispatch, so "which agents did this
    session start?" is answered from it. The prompt and the description are the
    model's own words and never reach the row.
    """

    # The key sets are the ones recorded on real ``Agent`` calls, as the
    # ``tool_summary.keys`` of sessions' ``hook-events.jsonl`` rows: a call
    # carries ``description``, ``prompt`` and ``subagent_type``, and may add
    # ``model`` and ``name``. Every value is neutral.
    NAMED = {
        "description": "DESCRIPTION-SENTINEL three words",
        "prompt": "PROMPT-SENTINEL reply with one word",
        "subagent_type": "Explore",
        "model": "sonnet",
        "name": "row-label",
    }
    UNNAMED = {
        "description": "DESCRIPTION-SENTINEL three words",
        "prompt": "PROMPT-SENTINEL reply with one word",
        "subagent_type": "Explore",
    }

    @staticmethod
    def _last_row(tmp_path, event_type: str, tool_input: dict) -> str:
        result = _run_observe(
            event_type,
            {"session_id": "test-sess", "tool_name": "Agent", "tool_input": tool_input},
            env={"IVY_OBSERVABILITY_DIR": str(tmp_path)},
        )
        assert result.returncode == 0, result.stderr
        log = tmp_path / "sessions" / "test-sess" / "hook-events.jsonl"
        return log.read_text().strip().split("\n")[-1]

    def test_a_named_dispatch_keeps_its_type_and_name(self, tmp_path):
        row = json.loads(self._last_row(tmp_path, "PreToolUse", self.NAMED))
        summary = row["payload"]["tool_summary"]
        assert summary["subagent_type"] == "Explore"
        assert summary["name"] == "row-label"
        assert summary["keys"] == list(self.NAMED)

    def test_the_prompt_and_the_description_never_reach_the_row(self, tmp_path):
        row = self._last_row(tmp_path, "PreToolUse", self.NAMED)
        assert "PROMPT-SENTINEL" not in row
        assert "DESCRIPTION-SENTINEL" not in row

    def test_an_unnamed_dispatch_keeps_the_type_alone(self, tmp_path):
        row = json.loads(self._last_row(tmp_path, "PreToolUse", self.UNNAMED))
        summary = row["payload"]["tool_summary"]
        assert summary["subagent_type"] == "Explore"
        assert "name" not in summary

    def test_a_failed_dispatch_keeps_its_type(self, tmp_path):
        # A failed call is summarised by the same function as a call about to run.
        row = json.loads(self._last_row(tmp_path, "PostToolUseFailure", self.UNNAMED))
        assert row["payload"]["tool_summary"]["subagent_type"] == "Explore"


class TestASkillRowKeepsTheSkillsName:
    """A ``Skill`` row says which skill the model called through the tool.

    The arguments are the caller's own words and never reach the row.
    """

    # The key sets are the ones recorded on real ``Skill`` calls, as the tool
    # inputs in sessions' transcripts and on a headless run's PreToolUse hook
    # input: a call carries ``skill``, the namespaced name, and may add
    # ``args``. Every value is neutral.
    BARE = {"skill": "some-plugin:some-skill"}
    WITH_ARGS = {
        "skill": "some-plugin:some-skill",
        "args": "ARGS-SENTINEL the caller's own words",
    }

    @staticmethod
    def _last_row(tmp_path, tool_input: dict) -> str:
        result = _run_observe(
            "PreToolUse",
            {"session_id": "test-sess", "tool_name": "Skill", "tool_input": tool_input},
            env={"IVY_OBSERVABILITY_DIR": str(tmp_path)},
        )
        assert result.returncode == 0, result.stderr
        log = tmp_path / "sessions" / "test-sess" / "hook-events.jsonl"
        return log.read_text().strip().split("\n")[-1]

    def test_a_skill_call_keeps_the_skills_name(self, tmp_path):
        row = json.loads(self._last_row(tmp_path, self.BARE))
        summary = row["payload"]["tool_summary"]
        assert summary["skill"] == "some-plugin:some-skill"
        assert summary["keys"] == ["skill"]

    def test_the_arguments_never_reach_the_row(self, tmp_path):
        line = self._last_row(tmp_path, self.WITH_ARGS)
        assert "ARGS-SENTINEL" not in line
        summary = json.loads(line)["payload"]["tool_summary"]
        assert summary["keys"] == ["skill", "args"]
        assert "args" not in summary


class TestTheHookIsRegisteredOnSkillCalls:
    """A ``Skill`` call reaches the hook at its start and at its end.

    Without the registration the row above is never written: the runtime hands
    the hook only the tool calls its matcher names.
    """

    MANIFEST = OBSERVE_SCRIPT.parents[2] / "hooks.json"

    @classmethod
    def _matchers(cls, event: str) -> list[str]:
        hooks = json.loads(cls.MANIFEST.read_text())["hooks"]
        return [
            entry["matcher"]
            for entry in hooks[event]
            for hook in entry["hooks"]
            if hook["command"].endswith(f"observability/observe.py --event {event}")
        ]

    @pytest.mark.parametrize("event", ["PreToolUse", "PostToolUse"])
    def test_both_tool_call_registrations_match_a_skill_call(self, event):
        matchers = self._matchers(event)
        assert len(matchers) == 1
        assert re.fullmatch(matchers[0], "Skill")

    @pytest.mark.parametrize("event", ["PreToolUse", "PostToolUse"])
    @pytest.mark.parametrize(
        "tool",
        ["Bash", "Write", "Edit", "Agent", "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_verify"],
    )
    def test_the_calls_it_already_saw_still_match(self, event, tool):
        assert re.fullmatch(self._matchers(event)[0], tool)


# The inputs below carry the key sets recorded on Claude Code 2.1.292. Inside a
# subagent, these six events' inputs carry ``agent_id`` and ``agent_type``; a
# ``Notification`` carries neither, even when a subagent's permission prompt
# drew it, and in the main thread no event carries either key. A
# ``PermissionRequest`` carries no ``tool_use_id``. No case below puts the agent
# keys on an event they were not recorded on.
_TOOL_CALL = {"tool_name": "Bash", "tool_input": {"command": "echo hi"}, "tool_use_id": "toolu_01"}
_EVENT_FIELDS = {
    "PreToolUse": dict(_TOOL_CALL),
    "PostToolUse": {**_TOOL_CALL, "tool_response": {"stdout": "hi"}},
    "PostToolUseFailure": {**_TOOL_CALL, "error": "exit 1", "is_interrupt": False},
    "PermissionRequest": {"tool_name": "Bash", "tool_input": {"command": "echo hi"}},
    "SubagentStart": {},
    "SubagentStop": {"last_assistant_message": "done", "stop_hook_active": False},
    "SessionStart": {"source": "startup", "model": "m"},
    "UserPromptSubmit": {"prompt": "hi"},
    "Notification": {"notification_type": "permission_prompt", "message": "m"},
    "Stop": {"last_assistant_message": "done", "stop_hook_active": False},
    "SessionEnd": {"reason": "other"},
}
_EVENTS_CARRYING_THE_AGENT = (
    "PreToolUse", "PostToolUse", "PostToolUseFailure",
    "PermissionRequest", "SubagentStart", "SubagentStop",
)
_EVENTS_IN_THE_MAIN_THREAD = (
    "PreToolUse", "PostToolUse", "PostToolUseFailure", "PermissionRequest",
    "SessionStart", "UserPromptSubmit", "Notification", "Stop", "SessionEnd",
)


class TestEveryRowNamesItsAgent:
    """Every row names the agent its event's input names, as carried.

    The id and the type are copied, never resolved, and each is the empty
    string when the input carries none -- so the key is on every row and a
    reader never has to tell "not written" from "no agent".
    """

    UNNAMED = {"agent_id": "a5f3c2e1d0b9a8c7d", "agent_type": "general-purpose"}
    NAMED = {"agent_id": "arow-label-0f1e2d3c4b5a6978", "agent_type": "row-label"}

    @staticmethod
    def _row(tmp_path, event_type: str, fields: dict) -> dict:
        result = _run_observe(
            event_type,
            {"session_id": "test-sess", "hook_event_name": event_type, **fields},
            env={"IVY_OBSERVABILITY_DIR": str(tmp_path)},
        )
        assert result.returncode == 0, result.stderr
        log = tmp_path / "sessions" / "test-sess" / "hook-events.jsonl"
        row = json.loads(log.read_text().strip().split("\n")[-1])
        assert row["event_type"] == event_type
        return row

    @pytest.mark.parametrize("event_type", _EVENTS_CARRYING_THE_AGENT)
    def test_a_subagents_row_names_its_agent(self, tmp_path, event_type):
        row = self._row(tmp_path, event_type, {**_EVENT_FIELDS[event_type], **self.UNNAMED})
        assert row["payload"]["agent_id"] == "a5f3c2e1d0b9a8c7d"
        assert row["payload"]["agent_type"] == "general-purpose"

    @pytest.mark.parametrize("event_type", _EVENTS_IN_THE_MAIN_THREAD)
    def test_a_row_whose_input_names_no_agent_holds_two_empty_strings(
        self, tmp_path, event_type
    ):
        row = self._row(tmp_path, event_type, _EVENT_FIELDS[event_type])
        assert row["payload"]["agent_id"] == ""
        assert row["payload"]["agent_type"] == ""

    def test_a_named_agent_is_named_by_its_label(self, tmp_path):
        row = self._row(tmp_path, "PostToolUse", {**_EVENT_FIELDS["PostToolUse"], **self.NAMED})
        assert row["payload"]["agent_id"] == "arow-label-0f1e2d3c4b5a6978"
        assert row["payload"]["agent_type"] == "row-label"

    def test_a_value_that_is_not_a_string_is_written_empty(self, tmp_path):
        fields = {**_EVENT_FIELDS["PreToolUse"], "agent_id": None, "agent_type": 7}
        row = self._row(tmp_path, "PreToolUse", fields)
        assert row["payload"]["agent_id"] == ""
        assert row["payload"]["agent_type"] == ""

    def test_an_event_with_no_payload_of_its_own_still_names_its_agent(self, tmp_path):
        # PreCompact was not recorded inside a subagent; its own fields are
        # all this case needs, and its row gets the pair like any other.
        row = self._row(tmp_path, "PreCompact", {"trigger": "manual"})
        assert row["payload"]["agent_id"] == ""
        assert row["payload"]["trigger"] == "manual"


class TestAToolCallRowNamesNoWorkspace:
    """A tool call's row carries no ``active_workspace`` key.

    The key was filled from ``IVY_ACTIVE_WORKSPACE``, which the SessionStart
    hook writes to Claude Code's environment file. That file reaches the
    commands of the Bash tool and no hook process, so every row ever recorded
    held an empty string. The active workspace is a scoping setting, not an
    attribution of the call, so the row does not carry it at all. The variable
    is set below so that a revived read would fill the key rather than leave
    it out.
    """

    def test_a_tool_call_row_has_no_active_workspace_key(self, tmp_path):
        result = _run_observe(
            "PreToolUse",
            {
                "session_id": "test-sess",
                "hook_event_name": "PreToolUse",
                **_EVENT_FIELDS["PreToolUse"],
            },
            env={"IVY_OBSERVABILITY_DIR": str(tmp_path), "IVY_ACTIVE_WORKSPACE": "bgp"},
        )
        assert result.returncode == 0, result.stderr
        log = tmp_path / "sessions" / "test-sess" / "hook-events.jsonl"
        row = json.loads(log.read_text().strip().split("\n")[-1])
        assert row["event_type"] == "PreToolUse"
        assert row["payload"]["tool_name"] == "Bash"
        assert "active_workspace" not in row["payload"], row["payload"]


class TestAnUnattributableRunWritesNoRow:
    """Hook-review ticket 44, from research ticket 45.

    An ``observe.py`` run whose input names no session was filed under
    whichever session the ENVIRONMENT named: ``log_event`` handed the store no
    payload, and the store's key chain fell through to ``IVY_SESSION_ID``. That
    is how ``test_invalid_json`` put 176 empty-source SessionStart rows into a
    live session's record. The rule already ruled for the injection ledger and
    side-state (``output-style.md``: "writes nothing for a session it cannot
    attribute") applies here: a row is keyed by the PAYLOAD's session, and an
    unattributable run writes none and says so -- on a line, because every
    exit of this hook emits.
    """

    @pytest.mark.parametrize(
        "payload",
        [
            {"hook_event_name": "SessionStart", "source": "startup"},
            {"session_id": "", "hook_event_name": "SessionStart"},
            {"session_id": "unknown", "hook_event_name": "SessionStart"},
        ],
        ids=["absent", "empty", "literal-unknown"],
    )
    def test_no_payload_session_writes_nothing_under_the_ambient_one(
        self, tmp_path, payload
    ):
        result = _run_observe(
            "SessionStart",
            payload,
            env={
                "IVY_OBSERVABILITY_DIR": str(tmp_path),
                "IVY_SESSION_ID": "sess-ambient",
            },
        )

        assert result.returncode == 0, result.stderr
        assert not (
            tmp_path / "sessions" / "sess-ambient" / "hook-events.jsonl"
        ).exists(), "an unattributable run was filed under the environment's session"
        assert list(tmp_path.rglob("hook-events.jsonl")) == []
        message = json.loads(result.stdout)["systemMessage"]
        assert "[ivy-obs] SessionStart not logged" in message, message

    def test_a_payload_session_is_still_logged_under_its_own_id(self, tmp_path):
        """The same environment, with the payload naming its session: the guard
        refuses the ambient fallback, not the write.
        """
        result = _run_observe(
            "SessionStart",
            {"session_id": "sess-own", "hook_event_name": "SessionStart"},
            env={
                "IVY_OBSERVABILITY_DIR": str(tmp_path),
                "IVY_SESSION_ID": "sess-ambient",
            },
        )

        assert result.returncode == 0, result.stderr
        assert (tmp_path / "sessions" / "sess-own" / "hook-events.jsonl").exists()
        assert not (tmp_path / "sessions" / "sess-ambient").exists()
        message = json.loads(result.stdout)["systemMessage"]
        assert "[ivy-obs] SessionStart logged" in message, message

    @pytest.mark.parametrize(
        "payload",
        [
            {"hook_event_name": "SessionStart", "source": "startup"},
            {"session_id": "", "hook_event_name": "SessionStart"},
            {"session_id": "unknown", "hook_event_name": "SessionStart"},
        ],
        ids=["absent", "empty", "literal-unknown"],
    )
    def test_no_payload_session_writes_no_outcome_row_and_no_anchor_either(
        self, tmp_path, payload
    ):
        """The same rule for the two other rows every run of this hook writes.

        ``run_hook_main``'s outcome record (``hook-outcomes.jsonl``) and the
        reconcile's anchor (``reconcile-anchor.json``) keyed a sessionless run
        on the environment's session after ``log_event`` stopped doing so
        (hook-review ticket 44, landing pass C). Neither may land under the
        ambient id, and the envelope says why rather than going quiet.
        """
        result = _run_observe(
            "SessionStart",
            payload,
            env={
                "IVY_OBSERVABILITY_DIR": str(tmp_path),
                "IVY_SESSION_ID": "sess-ambient",
            },
        )

        assert result.returncode == 0, result.stderr
        assert not (tmp_path / "sessions" / "sess-ambient").exists(), sorted(
            str(p) for p in tmp_path.rglob("*")
        )
        assert list(tmp_path.rglob("hook-outcomes.jsonl")) == []
        assert list(tmp_path.rglob("reconcile-anchor.json")) == []
        message = json.loads(result.stdout)["systemMessage"]
        assert "outcome record not written" in message, message
        assert "reconcile skipped: the hook input names no session" in message, message

    def test_a_payload_session_still_gets_its_outcome_rows_and_anchor(self, tmp_path):
        """The guard refuses the ambient fallback, not the two writes."""
        result = _run_observe(
            "SessionStart",
            {"session_id": "sess-own", "hook_event_name": "SessionStart"},
            env={
                "IVY_OBSERVABILITY_DIR": str(tmp_path),
                "IVY_SESSION_ID": "sess-ambient",
            },
        )

        assert result.returncode == 0, result.stderr
        outcomes = tmp_path / "sessions" / "sess-own" / "hook-outcomes.jsonl"
        phases = [
            json.loads(line)["phase"]
            for line in outcomes.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        assert phases == ["start", "end"], phases
        assert (tmp_path / "sessions" / "sess-own" / "reconcile-anchor.json").exists()
        assert not (tmp_path / "sessions" / "sess-ambient").exists()
        message = json.loads(result.stdout)["systemMessage"]
        assert "outcome record not written" not in message, message
        assert "reconcile skipped" not in message, message


class TestSessionEndToolSummaryIsThisSessions:
    """An unnamed session reports nothing rather than a peer's tool counts.

    Driven in-process rather than through ``_run_observe``: the guard is a
    property of the function, and a SessionEnd payload with no ``session_id``
    is exactly what the subprocess path cannot express distinctly from one
    whose id resolves ambiently.
    """

    def _summary(self, monkeypatch, tmp_path):
        monkeypatch.syspath_prepend(str(OBSERVE_SCRIPT.parent.parent))
        monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "obs"))
        monkeypatch.setenv("IVY_SESSION_ID", "peer")

        from lib.side_state import HOOK_EVENTS, side_state
        from observability.observe import _session_end_tool_summary

        wrote = side_state({"session_id": "peer"}).append_record(
            HOOK_EVENTS,
            {"event_type": "PreToolUse", "payload": {"tool_name": "Bash"}},
        )
        assert wrote, "the peer row must exist, or neither assertion below discriminates"
        return _session_end_tool_summary

    def test_empty_session_id_does_not_read_the_ambient_session(
        self, tmp_path, monkeypatch
    ):
        """``""`` must not fall through to ``IVY_SESSION_ID``'s events file."""
        summary = self._summary(monkeypatch, tmp_path)
        assert summary("") == {}

    @pytest.mark.parametrize("value", ["None", "null", "unknown"])
    def test_an_absent_value_does_not_read_the_ambient_session(
        self, tmp_path, monkeypatch, value
    ):
        """A payload id that names no session must not open ``IVY_SESSION_ID``'s events file."""
        summary = self._summary(monkeypatch, tmp_path)
        assert summary(value) == {}

    def test_the_named_session_still_reads_its_own_events(self, tmp_path, monkeypatch):
        """The same fixture, named: proves the guard, not a broken reader."""
        summary = self._summary(monkeypatch, tmp_path)
        assert summary("peer") == {
            "tool_summary": {"Bash": 1},
            "total_tool_calls": 1,
        }


class TestSessionEndSummaryReadsTheRotatedGenerations:
    """``HOOK_EVENTS`` rotates at 5 MB; the summary read only the live file.

    So the one number that claims to describe the whole session -- "N tool
    calls" -- silently described its tail, and the busier the session the less
    of it was counted. The rotation is the reason the file is bounded and the
    reason the summary has to walk it: oldest generation first, current file
    last, so ``most_common`` sees every call the session made.
    """

    def _setup(self, monkeypatch, tmp_path):
        monkeypatch.syspath_prepend(str(OBSERVE_SCRIPT.parent.parent))
        monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "obs"))

        from lib.side_state import HOOK_EVENTS, side_state
        from observability.observe import _session_end_tool_summary

        store = side_state({"session_id": "rot"})
        path = store.path(HOOK_EVENTS)
        assert path is not None
        path.parent.mkdir(parents=True, exist_ok=True)
        return HOOK_EVENTS, path, _session_end_tool_summary

    @staticmethod
    def _rows(*tools: str) -> str:
        return "".join(
            json.dumps({"event_type": "PreToolUse", "payload": {"tool_name": t}}) + "\n"
            for t in tools
        )

    def test_rotated_generations_are_counted(self, tmp_path, monkeypatch):
        slot, path, summary = self._setup(monkeypatch, tmp_path)
        path.with_name(f"{path.name}.2").write_text(self._rows("Bash", "Bash"))
        path.with_name(f"{path.name}.1").write_text(self._rows("Read"))
        path.write_text(self._rows("Bash"))
        assert summary("rot") == {
            "tool_summary": {"Bash": 3, "Read": 1},
            "total_tool_calls": 4,
        }

    def test_a_generation_count_beyond_the_slot_is_not_invented(
        self, tmp_path, monkeypatch
    ):
        """Only the generations the slot can produce are looked for."""
        slot, path, summary = self._setup(monkeypatch, tmp_path)
        backups = slot.rotate[1]
        path.with_name(f"{path.name}.{backups + 1}").write_text(self._rows("Ghost"))
        path.write_text(self._rows("Bash"))
        assert summary("rot") == {
            "tool_summary": {"Bash": 1},
            "total_tool_calls": 1,
        }

    def test_rotations_alone_still_produce_a_summary(self, tmp_path, monkeypatch):
        """The live file can be empty and the session still have made calls."""
        slot, path, summary = self._setup(monkeypatch, tmp_path)
        path.with_name(f"{path.name}.1").write_text(self._rows("Read", "Read"))
        path.write_text("")
        assert summary("rot") == {
            "tool_summary": {"Read": 2},
            "total_tool_calls": 2,
        }

    def test_an_unreadable_generation_does_not_lose_the_others(
        self, tmp_path, monkeypatch
    ):
        slot, path, summary = self._setup(monkeypatch, tmp_path)
        broken = path.with_name(f"{path.name}.1")
        broken.write_text(self._rows("Read"))
        broken.chmod(0o000)
        try:
            path.write_text(self._rows("Bash"))
            assert summary("rot")["tool_summary"] == {"Bash": 1}
        finally:
            broken.chmod(0o644)


class TestContractBlocksAreCappedLikeEverySiblingCapture:
    """``_capture_contract_fields`` recorded ``outcome`` and ``_context`` uncapped.

    Every sibling capture in this file has a ceiling -- ``_TOOL_RESPONSE_CAP``
    on the verbatim response, ``_TOOL_INPUT_VALUE_CAP`` per parameter value --
    because a JSONL row that no reader will load is a row that was not really
    recorded. These two blocks were exempt, so one oversized ``_context``
    could make a session's whole ledger unwieldy. The replacement keeps the
    fact that the block was there and how big it was, which is what a reader
    investigating the gap actually needs.
    """

    def _capture(self, monkeypatch):
        monkeypatch.syspath_prepend(str(OBSERVE_SCRIPT.parent.parent))
        from observability.observe import _capture_contract_fields

        return _capture_contract_fields

    def test_a_small_block_is_recorded_whole(self, monkeypatch):
        capture = self._capture(monkeypatch)
        payload = {"outcome": {"status": "PASS"}, "_context": {"protocol": "bgp"}}
        assert capture(payload) == payload

    def test_an_oversize_block_is_replaced_by_its_size(self, monkeypatch):
        capture = self._capture(monkeypatch)
        big = {"blob": "x" * 9000}
        captured = capture({"outcome": {"status": "PASS"}, "_context": big})
        assert captured["outcome"] == {"status": "PASS"}
        assert captured["_context"]["_truncated"] is True
        assert captured["_context"]["bytes"] > 9000

    def test_each_block_is_capped_independently(self, monkeypatch):
        capture = self._capture(monkeypatch)
        captured = capture(
            {"outcome": {"blob": "y" * 9000}, "_context": {"protocol": "bgp"}}
        )
        assert captured["outcome"]["_truncated"] is True
        assert captured["_context"] == {"protocol": "bgp"}

    def test_a_non_result_payload_still_captures_nothing(self, monkeypatch):
        capture = self._capture(monkeypatch)
        assert capture("a plain error string") == {}


class TestEveryExitPathEmits:
    """observe.py never exits silently (hook-review ticket 28, site 2).

    Three exits produced nothing a user or the outcome record could see:
    argparse's own ``exit 2`` on a bad registration (the runtime discards a
    hook's output on a non-zero exit), and the two ``return`` statements
    reached in degraded mode -- when ``lib.hook_utils`` did not import and the
    ``_HAS_HOOK_UTILS`` guard skipped the emit.
    """

    def test_missing_event_exits_zero_with_an_error_line(self):
        """A misregistration reports itself instead of dying on exit 2."""
        env = os.environ.copy()
        env["IVY_OBSERVABILITY_ENABLED"] = "1"
        result = subprocess.run(
            ["python3", str(OBSERVE_SCRIPT)],
            input="{}",
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
        )
        assert result.returncode == 0, (
            f"argparse still exits non-zero: {result.stderr!r}"
        )
        assert result.stdout.strip(), "no envelope on the argparse path"
        envelope = json.loads(result.stdout.strip().splitlines()[-1])
        message = envelope["systemMessage"]
        assert "[ivy-hook] ERROR observe:" in message
        # argparse's own wording, so the line names the actual defect.
        assert "--event" in message

    def test_unknown_event_rides_the_envelope(self, tmp_path):
        """An unregistered `--event` warns through the envelope, not stderr."""
        result = _run_observe(
            "Bogus",
            {"session_id": "test-sess", "tool_name": "Bash"},
            env={"IVY_OBSERVABILITY_DIR": str(tmp_path)},
        )
        assert result.returncode == 0
        assert result.stdout.strip(), "unknown event produced no envelope"
        envelope = json.loads(result.stdout.strip().splitlines()[-1])
        message = envelope["systemMessage"]
        assert "unknown event type" in message
        assert "[ivy-hook] ERROR" not in message, (
            "the unknown event crashed the emit instead of warning through it"
        )

    def test_degraded_mode_emits_an_envelope(self, tmp_path):
        """With no `lib.hook_utils`, the disabled path still prints a line."""
        scripts = tmp_path / "hooks" / "scripts"
        (scripts / "observability").mkdir(parents=True)
        (scripts / "lib").mkdir()
        (scripts / "lib" / "__init__.py").write_text("")
        target = scripts / "observability" / "observe.py"
        target.write_text(OBSERVE_SCRIPT.read_text())

        env = os.environ.copy()
        env["IVY_OBSERVABILITY_ENABLED"] = "0"
        env.pop("PYTHONPATH", None)
        result = subprocess.run(
            ["python3", str(target), "--event", "PreToolUse"],
            input="{}",
            capture_output=True,
            text=True,
            timeout=10,
            cwd=str(tmp_path),
            env=env,
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip(), (
            "degraded mode returned silently; a hook that cannot import its "
            "library is exactly when the user needs the line"
        )
        envelope = json.loads(result.stdout.strip().splitlines()[-1])
        assert "systemMessage" in envelope
        assert "hookSpecificOutput" not in envelope, (
            "the degraded emitter must not hand-build a hookSpecificOutput "
            "envelope (tests/test_hook_output_discipline.py)"
        )

    def test_degraded_mode_reports_its_own_crash(self, tmp_path):
        """The third degraded exit: `main()` raises and the branch guards it.

        With observability *enabled*, degraded `main()` reaches
        ``from lib.log_event import log_event`` -- and ``lib/log_event.py``
        imports ``lib.hook_utils`` at module level, the very import that
        failed to get here -- so it raises before writing a row. Measured
        2026-09-21: **degraded mode has never logged anything**, and the
        ``__main__`` comment claiming it did is corrected in the same change.

        What it can do is say so. Before the guard the exception escaped to a
        traceback and a non-zero exit (measured rc=1, empty stdout), and the
        runtime discards a hook's output on a non-zero exit -- so the one
        hook registered on every lifecycle event failed invisibly.
        """
        scripts = tmp_path / "hooks" / "scripts"
        (scripts / "observability").mkdir(parents=True)
        (scripts / "lib").mkdir()
        (scripts / "lib" / "__init__.py").write_text("")
        target = scripts / "observability" / "observe.py"
        target.write_text(OBSERVE_SCRIPT.read_text())

        env = os.environ.copy()
        env["IVY_OBSERVABILITY_ENABLED"] = "1"
        env.pop("PYTHONPATH", None)
        result = subprocess.run(
            ["python3", str(target), "--event", "PreToolUse"],
            input="{}",
            capture_output=True,
            text=True,
            timeout=10,
            cwd=str(tmp_path),
            env=env,
        )
        assert result.returncode == 0, (
            f"a non-zero exit discards the envelope: {result.stderr!r}"
        )
        envelope = json.loads(result.stdout.strip().splitlines()[-1])
        message = envelope["systemMessage"]
        assert "[ivy-hook] ERROR observe (degraded)" in message, message
        assert "Error" in message or "ImportError" in message, message
        assert "hookSpecificOutput" not in envelope


# --- The unfinished-run reconcile (hook-review ticket 38) -------------------

#: A hook name no registration carries, so the runtime's 60 s default is what
#: judges it -- the same shape the acceptance probe's fixture hook takes.
UNREGISTERED_HOOK = "probe/sleepy.py"


def _seed_unfinished(
    obs_dir: Path,
    session_id: str,
    *,
    hook: str = UNREGISTERED_HOOK,
    event: str = "SessionStart",
    ago_s: float = 70.0,
    **extra,
) -> Path:
    """Write a start row with no end row, older than the 60 s default budget.

    Real wall-clock stamps, because the hook subprocess judges against its own
    ``now``. 70 s is past the default budget and inside the reconcile's read
    window (twice the longest registration, which is the 60 s default here).
    """
    record = obs_dir / "sessions" / session_id / "hook-outcomes.jsonl"
    record.parent.mkdir(parents=True, exist_ok=True)
    stamp = (
        (datetime.now(timezone.utc) - timedelta(seconds=ago_s))
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )
    record.write_text(
        json.dumps({
            "ts": stamp,
            "session_id": session_id,
            "inv": "5eed0001",
            "event": event,
            "hook": hook,
            "argv": "",
            "phase": "start",
            **extra,
        })
        + "\n"
    )
    return record


def _overdue(record: Path) -> list[dict]:
    rows = [json.loads(line) for line in record.read_text().splitlines() if line.strip()]
    return [row for row in rows if row.get("phase") == "overdue"]


class TestUnfinishedRunReconcile:
    """observe.py notices a killed hook at the next event of the same session.

    A hook cannot report its own timeout, so the report has to come from
    somewhere else. Ticket 12 ruled that somewhere is the next observer run:
    it writes the ``overdue`` row, says so to the user on every such run, and
    tells the model once per session per ``(hook, argv)``.
    """

    def test_an_overdue_run_rides_the_envelope_on_an_eligible_event(self, tmp_path):
        record = _seed_unfinished(tmp_path, "obs-unf-1")
        result = _run_observe(
            "PreToolUse",
            {"session_id": "obs-unf-1", "tool_name": "Bash", "tool_input": {"command": "ls"}},
            env={"IVY_OBSERVABILITY_DIR": str(tmp_path)},
        )
        assert result.returncode == 0, result.stderr

        envelope = json.loads(result.stdout.strip())
        message = envelope["systemMessage"]
        assert (
            f"[ivy-hook] UNFINISHED {UNREGISTERED_HOOK} SessionStart: "
            "did not finish within its 60 s budget"
        ) in message, message
        assert "[ivy-obs]" in message, "the observer still says what it logged"

        context = envelope["hookSpecificOutput"]["additionalContext"]
        assert f"[ivy-hook] {UNREGISTERED_HOOK} did not finish on PreToolUse" in context
        assert "its gate or effect did not happen" in context

        rows = _overdue(record)
        assert len(rows) == 1
        assert rows[0]["inv"] == "5eed0001"
        assert rows[0]["by"] == "observability/observe.py"
        assert rows[0]["budget_s"] == 60

    def test_a_filtered_event_still_reconciles(self, tmp_path):
        """``Read`` is skipped for logging; the killed hook is not this run's news to skip."""
        record = _seed_unfinished(tmp_path, "obs-unf-2")
        result = _run_observe(
            "PreToolUse",
            {"session_id": "obs-unf-2", "tool_name": "Read"},
            env={"IVY_OBSERVABILITY_DIR": str(tmp_path)},
        )
        assert result.returncode == 0, result.stderr

        assert len(_overdue(record)) == 1
        message = json.loads(result.stdout.strip())["systemMessage"]
        assert "[ivy-hook] UNFINISHED" in message, message
        assert message.index("[ivy-hook]") < message.index("[ivy-noop]"), (
            "the unfilterable line must lead; users filter [ivy-noop]"
        )
        assert not (events := tmp_path / "sessions" / "obs-unf-2" / "hook-events.jsonl").exists(), (
            f"the filtered event is still not logged: {events}"
        )

    def test_stop_carries_the_line_and_no_context(self, tmp_path):
        """Stop has no ``additionalContext`` slot in this plugin's allowlist."""
        record = _seed_unfinished(tmp_path, "obs-unf-3")
        result = _run_observe(
            "Stop",
            {"session_id": "obs-unf-3", "stop_hook_active": False},
            env={"IVY_OBSERVABILITY_DIR": str(tmp_path)},
        )
        assert result.returncode == 0, result.stderr

        envelope = json.loads(result.stdout.strip())
        assert "[ivy-hook] UNFINISHED" in envelope["systemMessage"]
        assert "hookSpecificOutput" not in envelope
        assert len(_overdue(record)) == 1

    def test_a_subagent_payload_is_told_nothing(self, tmp_path):
        """An ``agent_id`` delivers to a subagent, not to the model that will act."""
        record = _seed_unfinished(tmp_path, "obs-unf-4")
        result = _run_observe(
            "PreToolUse",
            {
                "session_id": "obs-unf-4",
                "tool_name": "Bash",
                "agent_id": "agent-7",
                "tool_input": {"command": "ls"},
            },
            env={"IVY_OBSERVABILITY_DIR": str(tmp_path)},
        )
        assert result.returncode == 0, result.stderr

        envelope = json.loads(result.stdout.strip())
        assert "[ivy-hook] UNFINISHED" in envelope["systemMessage"], "the user still hears"
        assert "additionalContext" not in envelope.get("hookSpecificOutput", {})
        assert len(_overdue(record)) == 1

    def test_observability_disabled_reconciles_nothing(self, tmp_path):
        record = _seed_unfinished(tmp_path, "obs-unf-5")
        result = _run_observe(
            "PreToolUse",
            {"session_id": "obs-unf-5", "tool_name": "Bash"},
            env={
                "IVY_OBSERVABILITY_DIR": str(tmp_path),
                "IVY_OBSERVABILITY_ENABLED": "0",
            },
        )
        assert result.returncode == 0, result.stderr

        envelope = json.loads(result.stdout.strip())
        assert "[ivy-hook] UNFINISHED" not in envelope["systemMessage"]
        assert "additionalContext" not in envelope.get("hookSpecificOutput", {})
        assert _overdue(record) == []

    def test_a_run_inside_its_budget_is_not_reported(self, tmp_path):
        record = _seed_unfinished(tmp_path, "obs-unf-6", ago_s=5)
        result = _run_observe(
            "PreToolUse",
            {"session_id": "obs-unf-6", "tool_name": "Bash"},
            env={"IVY_OBSERVABILITY_DIR": str(tmp_path)},
        )
        assert result.returncode == 0, result.stderr

        assert "[ivy-hook] UNFINISHED" not in json.loads(result.stdout.strip())["systemMessage"]
        assert _overdue(record) == []

    def test_a_second_observer_run_repeats_nothing(self, tmp_path):
        record = _seed_unfinished(tmp_path, "obs-unf-7")
        payload = {"session_id": "obs-unf-7", "tool_name": "Bash"}
        env = {"IVY_OBSERVABILITY_DIR": str(tmp_path)}

        first = _run_observe("PreToolUse", payload, env=env)
        second = _run_observe("PreToolUse", payload, env=env)
        assert first.returncode == 0 and second.returncode == 0

        assert len(_overdue(record)) == 1
        assert "[ivy-hook] UNFINISHED" not in json.loads(second.stdout.strip())["systemMessage"]


class TestARunFoundAtStopIsToldAtTheNextEligibleEvent:
    """Ticket 12 ruling 5, end to end through the hook process.

    Stop has no ``additionalContext`` slot, so the run found there is recorded
    and shown to the user only; the next event that can carry a notice --
    UserPromptSubmit here -- tells the model once, without showing the user the
    line a second time or writing a second ``overdue`` row.
    """

    def test_found_at_stop_told_at_user_prompt_submit_once(self, tmp_path):
        record = _seed_unfinished(tmp_path, "obs-unf-5")
        env = {"IVY_OBSERVABILITY_DIR": str(tmp_path)}

        at_stop = _run_observe(
            "Stop", {"session_id": "obs-unf-5", "stop_hook_active": False}, env=env
        )
        assert at_stop.returncode == 0, at_stop.stderr
        stop_envelope = json.loads(at_stop.stdout.strip())
        assert "[ivy-hook] UNFINISHED" in stop_envelope["systemMessage"]
        assert "hookSpecificOutput" not in stop_envelope
        assert len(_overdue(record)) == 1

        later = _run_observe(
            "UserPromptSubmit", {"session_id": "obs-unf-5", "prompt": "hi"}, env=env
        )
        assert later.returncode == 0, later.stderr
        later_envelope = json.loads(later.stdout.strip())
        assert "[ivy-hook] UNFINISHED" not in later_envelope["systemMessage"], (
            "the user line is shown once, when the run is found"
        )
        context = later_envelope["hookSpecificOutput"]["additionalContext"]
        assert f"[ivy-hook] {UNREGISTERED_HOOK} did not finish on UserPromptSubmit" in context
        assert len(_overdue(record)) == 1

        again = _run_observe(
            "UserPromptSubmit", {"session_id": "obs-unf-5", "prompt": "hi"}, env=env
        )
        again_envelope = json.loads(again.stdout.strip())
        again_context = again_envelope.get("hookSpecificOutput", {}).get("additionalContext", "")
        assert "did not finish" not in again_context, "told once per session per (hook, argv)"
