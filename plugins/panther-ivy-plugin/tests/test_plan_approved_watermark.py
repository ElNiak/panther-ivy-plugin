"""Every exit path of `mcp/plan-approved-watermark.py` emits (ticket 28, site 1).

The hook was the one measured `outcome: silent` row on the first wire run of
ticket 37's outcome record: all five of its exits returned 0 without an
envelope, so `output-style.md`'s invariant -- an absent `[ivy-*]` line means
the hook did not run -- was false for it. These tests pin the five lines.

Subprocess-driven through the shared ``run_hook`` fixture rather than
in-process, because the claim under test is about what lands on *stdout* of a
real hook process, and the in-process emit latch (`_emitted`) would let a test
pass against a function that never printed.
"""

import os
from pathlib import Path

import pytest


PLAN_APPROVED_TOOL = (
    "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state"
)
SESSION_ID = "11111111-1111-4111-8111-111111111111"


@pytest.fixture
def watermark_hook(hook_scripts_dir):
    """Path to the PreToolUse watermark hook."""
    return hook_scripts_dir / "mcp" / "plan-approved-watermark.py"


def _payload(**overrides) -> dict:
    """A well-formed `plan_approved` append payload, before overrides."""
    payload = {
        "session_id": SESSION_ID,
        "tool_name": PLAN_APPROVED_TOOL,
        "tool_input": {
            "action": "append_journal",
            "event_type": "plan_approved",
            "state": "{}",
        },
    }
    payload.update(overrides)
    return payload


class TestEveryExitPathEmits:
    """No exit of this hook is silent."""

    def test_empty_stdin_emits_noop(self, run_hook, watermark_hook):
        envelope = run_hook(watermark_hook, {})
        assert envelope, "empty-stdin exit printed nothing"
        assert "[ivy-noop]" in envelope["systemMessage"]
        assert "empty stdin" in envelope["systemMessage"]

    def test_other_tool_emits_noop(self, run_hook, watermark_hook):
        envelope = run_hook(
            watermark_hook, _payload(tool_name="Read")
        )
        assert envelope, "tool-mismatch exit printed nothing"
        assert "[ivy-noop]" in envelope["systemMessage"]
        assert "ivy_workflow_state" in envelope["systemMessage"]

    def test_other_action_emits_noop(self, run_hook, watermark_hook):
        envelope = run_hook(
            watermark_hook,
            _payload(tool_input={"action": "get", "protocol": "bgp"}),
        )
        assert envelope, "action-mismatch exit printed nothing"
        assert "[ivy-noop]" in envelope["systemMessage"]
        assert "append_journal" in envelope["systemMessage"]

    def test_other_event_type_emits_noop(self, run_hook, watermark_hook):
        envelope = run_hook(
            watermark_hook,
            _payload(
                tool_input={
                    "action": "append_journal",
                    "event_type": "decision",
                    "state": "{}",
                }
            ),
        )
        assert envelope, "event-type-mismatch exit printed nothing"
        assert "[ivy-noop]" in envelope["systemMessage"]
        assert "plan_approved" in envelope["systemMessage"]

    def test_the_four_noop_reasons_are_distinct(self, run_hook, watermark_hook):
        """A noop line that cannot say which check failed is not a diagnostic."""
        lines = {
            run_hook(watermark_hook, {})["systemMessage"],
            run_hook(watermark_hook, _payload(tool_name="Read"))["systemMessage"],
            run_hook(
                watermark_hook,
                _payload(tool_input={"action": "get", "protocol": "bgp"}),
            )["systemMessage"],
            run_hook(
                watermark_hook,
                _payload(
                    tool_input={
                        "action": "append_journal",
                        "event_type": "decision",
                        "state": "{}",
                    }
                ),
            )["systemMessage"],
        }
        assert len(lines) == 4, f"noop reasons collide: {lines}"


class TestWritePathEmits:
    """The watermark write announces itself as a T1 `recorded` line."""

    def test_append_path_emits_watermark_line(self, run_hook, watermark_hook):
        envelope = run_hook(watermark_hook, _payload())
        assert envelope, "watermark write printed nothing"
        message = envelope["systemMessage"]
        assert "[ivy-watermark] recorded" in message
        assert "plan_approved watermark" in message
        # The slot has no caller-visible path, so T1's `<path>` slot is filled
        # by the side-state slot name.
        assert "PLAN_APPROVED" in message

    def test_watermark_line_is_not_a_noop(self, run_hook, watermark_hook):
        envelope = run_hook(watermark_hook, _payload())
        assert "[ivy-noop]" not in envelope["systemMessage"]


class TestARefusedWriteIsNotCalledRecorded:
    """The line says ``recorded`` only when the watermark was written."""

    def _sessionless(self) -> dict:
        payload = _payload()
        del payload["session_id"]
        return payload

    def test_a_payload_naming_no_session_writes_no_peers_watermark(
        self, run_hook, watermark_hook
    ):
        envelope = run_hook(
            watermark_hook, self._sessionless(), env={"IVY_SESSION_ID": "sess-ambient"}
        )
        message = envelope["systemMessage"]
        assert "[ivy-watermark] plan_approved watermark not recorded" in message
        assert "(the hook input names no session)" in message
        assert "[ivy-watermark] recorded" not in message
        ambient = Path(os.environ["IVY_OBSERVABILITY_DIR"]) / "sessions" / "sess-ambient"
        assert not ambient.exists()

    def test_a_payload_naming_no_session_with_nothing_ambient_is_not_recorded(
        self, run_hook, watermark_hook, tmp_path
    ):
        envelope = run_hook(
            watermark_hook,
            self._sessionless(),
            env={"IVY_SESSION_ID": "", "CLAUDE_SESSION_ID": "", "CLAUDE_CODE_SESSION_ID": ""},
            cwd=tmp_path,
        )
        message = envelope["systemMessage"]
        assert "[ivy-watermark] plan_approved watermark not recorded" in message
        assert "(the hook input names no session)" in message
        assert "[ivy-watermark] recorded" not in message

    def test_a_write_the_store_refuses_for_a_named_session_is_not_recorded(
        self, run_hook, watermark_hook, tmp_path
    ):
        """The refused corner: the session is named and the write is still refused.

        No override, no workspace root, and a temp directory that is the working
        directory: a transient is not kept there.
        """
        corner = {"IVY_OBSERVABILITY_DIR": "", "IVY_WORKSPACE_ROOT": "", "TMPDIR": str(tmp_path)}
        envelope = run_hook(watermark_hook, _payload(), env=corner, cwd=tmp_path)
        message = envelope["systemMessage"]
        assert "[ivy-watermark] plan_approved watermark not recorded" in message
        assert "(the store refused the write)" in message
        assert "[ivy-watermark] recorded" not in message
