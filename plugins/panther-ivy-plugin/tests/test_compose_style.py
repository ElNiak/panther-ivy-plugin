"""Tests for prompt/style.py UserPromptSubmit hook."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

SCRIPT = str(
    Path(__file__).resolve().parent.parent / "hooks" / "scripts" / "prompt/style.py"
)
PLUGIN_ROOT = str(Path(__file__).resolve().parent.parent)

_HOOK_SCRIPTS_DIR = str(Path(__file__).resolve().parent.parent / "hooks" / "scripts")
if _HOOK_SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _HOOK_SCRIPTS_DIR)


def run_hook(
    env_overrides: dict | None = None,
    stdin_data: str = "{}",
) -> dict | None:
    """Run the hook script, return parsed JSON output or None."""
    env = os.environ.copy()
    env["CLAUDE_PLUGIN_ROOT"] = PLUGIN_ROOT
    if env_overrides:
        env.update(env_overrides)

    result = subprocess.run(
        [sys.executable, SCRIPT],
        input=stdin_data,
        capture_output=True,
        text=True,
        timeout=5,
        env=env,
    )
    assert result.returncode == 0, f"Hook exited {result.returncode}: {result.stderr}"
    if result.stdout.strip():
        return json.loads(result.stdout)
    return None


class TestNoWorkflowActive:
    def test_composes_no_overlay_when_no_workflow(self, tmp_path):
        """No workflow means no overlay -- the intent this always protected.

        Until 2026-09-09 this asserted no output at all, and that was the single
        highest-frequency silence in the plugin: this hook is UserPromptSubmit,
        so it fired on every turn outside a workflow and said nothing on either
        channel. It now emits an [ivy-noop] line. What must stay true is that no
        style overlay is injected, which the additionalContext check pins.
        """
        proto_dir = tmp_path / "protocol-testing"
        proto_dir.mkdir()
        # A session id, as the runtime always sends: without one the outcome
        # record's "not written" WARN leads the line (hook-review ticket 44).
        output = run_hook(
            env_overrides={"IVY_WORKSPACE_ROOT": str(tmp_path)},
            stdin_data=json.dumps({"session_id": "compose-style-test"}),
        )
        assert output is not None, "the hook must not be silent"
        assert "additionalContext" not in output.get("hookSpecificOutput", {})
        assert output["systemMessage"].startswith("[ivy-noop]")
        assert "no active workflow" in output["systemMessage"]


def _write_workflow(
    tmp_path, session_id=None, workflow="refine", phase="compile", started=None
):
    """Seed an active-workflow file, optionally stamped with a setting session."""
    proto_dir = tmp_path / "protocol-testing"
    proto_dir.mkdir(exist_ok=True)
    state_dir = proto_dir / ".panther-ivy"
    state_dir.mkdir(exist_ok=True)
    state = {"workflow": workflow, "phase": phase}
    if session_id is not None:
        state["session_id"] = session_id
    if started is not None:
        state["started"] = started
    (state_dir / "active-workflow").write_text(yaml.safe_dump(state))
    return state_dir


def _write_dispatch(state_dir, agent, session_id, ts="2026-09-23T10:00:00+00:00"):
    """Append the ``agent_dispatch_start`` row ``record/agent-dispatch.py`` writes."""
    journal = state_dir / "workflow-journal.yaml"
    rows = yaml.safe_load(journal.read_text()) if journal.exists() else []
    rows.append(
        {
            "ts": ts,
            "type": "progress",
            "workflow": "refine",
            "phase": "compile",
            "event_id": f"ev-{agent}-{session_id}-{len(rows)}",
            "session_id": session_id,
            "payload": {
                "kind": "agent_dispatch_start",
                "agent": agent,
                "workflow": "refine",
                "phase": "compile",
            },
        }
    )
    journal.write_text(yaml.safe_dump(rows))


class TestWithActiveWorkflow:
    """The overlay describes THIS session, so it needs this session's stamp.

    The active-workflow file is shared across sessions so warm-resume works, so
    an unstamped or foreign workflow must not compose an overlay -- doing so
    showed a build overlay to a plugin-maintenance session and a triage
    overlay to another.
    """

    def test_injects_overlay(self, tmp_path):
        """A workflow this session set composes its overlay."""
        _write_workflow(tmp_path, session_id="sess-mine")
        output = run_hook(
            env_overrides={"IVY_WORKSPACE_ROOT": str(tmp_path)},
            stdin_data=json.dumps({"session_id": "sess-mine"}),
        )
        if output is None:
            pytest.skip("No styles dir in plugin root yet")
        ctx = output["hookSpecificOutput"]["additionalContext"]
        assert "Refine -- Workflow Overlay" in ctx
        # No dispatch yet in this arc: the body applies, no section is marked.
        assert "[ACTIVE SPECIALIST]" not in ctx

    def test_marks_the_specialist_this_session_last_dispatched(self, tmp_path):
        """The newest own ``agent_dispatch_start`` names the active section."""
        state_dir = _write_workflow(
            tmp_path, session_id="sess-mine", started="2026-09-23T09:00:00+00:00"
        )
        _write_dispatch(state_dir, "ivy-refiner-agent", "sess-mine",
                        ts="2026-09-23T09:10:00+00:00")
        _write_dispatch(state_dir, "ivy-builder-agent", "sess-mine",
                        ts="2026-09-23T09:20:00+00:00")
        output = run_hook(
            env_overrides={"IVY_WORKSPACE_ROOT": str(tmp_path)},
            stdin_data=json.dumps({"session_id": "sess-mine"}),
        )
        ctx = output["hookSpecificOutput"]["additionalContext"]
        assert "### When ivy-builder-agent returns [ACTIVE SPECIALIST]" in ctx
        assert ctx.count("[ACTIVE SPECIALIST]") == 1
        assert "active specialist ivy-builder-agent" in output["systemMessage"]

    def test_a_peers_dispatch_marks_nothing(self, tmp_path):
        state_dir = _write_workflow(tmp_path, session_id="sess-mine")
        _write_dispatch(state_dir, "ivy-builder-agent", "sess-peer")
        output = run_hook(
            env_overrides={"IVY_WORKSPACE_ROOT": str(tmp_path)},
            stdin_data=json.dumps({"session_id": "sess-mine"}),
        )
        ctx = output["hookSpecificOutput"]["additionalContext"]
        assert "[ACTIVE SPECIALIST]" not in ctx

    def test_a_dispatch_from_before_this_workflow_marks_nothing(self, tmp_path):
        """A row older than ``started`` belongs to an earlier arc."""
        state_dir = _write_workflow(
            tmp_path, session_id="sess-mine", started="2026-09-23T11:00:00+00:00"
        )
        _write_dispatch(state_dir, "ivy-builder-agent", "sess-mine",
                        ts="2026-09-23T10:00:00+00:00")
        output = run_hook(
            env_overrides={"IVY_WORKSPACE_ROOT": str(tmp_path)},
            stdin_data=json.dumps({"session_id": "sess-mine"}),
        )
        ctx = output["hookSpecificOutput"]["additionalContext"]
        assert "[ACTIVE SPECIALIST]" not in ctx


class TestForeignWorkflowIsNotStyled:
    """Regression guard for the cross-session overlay leak."""

    def test_another_sessions_workflow_composes_nothing(self, tmp_path):
        _write_workflow(tmp_path, session_id="sess-peer", workflow="build")
        output = run_hook(
            env_overrides={"IVY_WORKSPACE_ROOT": str(tmp_path)},
            stdin_data=json.dumps({"session_id": "sess-mine"}),
        )
        assert output is not None, "the hook should report the suppression, not vanish"
        ctx = output.get("hookSpecificOutput", {}).get("additionalContext")
        assert not ctx, "no overlay may be composed from a foreign workflow"

    def test_unstamped_workflow_composes_nothing(self, tmp_path):
        """A file written before stamping existed has no owner, so no overlay.

        Fail-safe direction: an absent overlay is recoverable on the next `set`
        (which stamps), whereas a wrong overlay silently mis-styles the session.
        """
        _write_workflow(tmp_path, session_id=None, workflow="build")
        output = run_hook(
            env_overrides={"IVY_WORKSPACE_ROOT": str(tmp_path)},
            stdin_data=json.dumps({"session_id": "sess-mine"}),
        )
        assert output is not None
        ctx = output.get("hookSpecificOutput", {}).get("additionalContext")
        assert not ctx


class TestNoProtocolDir:
    def test_exits_cleanly(self, tmp_path, monkeypatch):
        """When no protocol-testing dir exists, hook exits cleanly."""
        monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
        monkeypatch.chdir(tmp_path)
        output = run_hook(env_overrides={"IVY_WORKSPACE_ROOT": ""})
        # Should either output base-only or exit silently
        assert True  # no crash


class TestMalformedState:
    def test_corrupt_workflow_file(self, tmp_path):
        """Corrupt active-workflow file falls back to base only."""
        proto_dir = tmp_path / "protocol-testing"
        proto_dir.mkdir()
        state_dir = proto_dir / ".panther-ivy"
        state_dir.mkdir()
        (state_dir / "active-workflow").write_text("not: [valid: yaml: {{")
        output = run_hook(env_overrides={"IVY_WORKSPACE_ROOT": str(tmp_path)})
        # Should not crash
        assert True


# --- R3: unresolved return-shape violations reach the model ----------------
#
# `record/return-shape.py` writes `error{pattern: "return_shape_violation"}` at
# SubagentStop and emits an `[ivy-return]` line that reaches nobody: SubagentStop
# rejects `hookSpecificOutput`, and its `systemMessage` was measured not to reach
# the model either. So the orchestrator -- the only party who could act on a
# malformed return -- never learned, and the failure surfaced later as a dispatch
# that did not chain. The gap is routing, not enforcement; this is the routing.
#
# These tests used to steer the hook's dedup marker with TMPDIR, and once
# pointed it at a path that did not exist: `tempfile.gettempdir()`'s last
# candidate is the current working directory, so the marker went to the plugin
# root and the repo grew an untracked `claude-ivy/`. That refusal now lives in
# `lib/side_state/_store.py::transient_folder`, and conftest's autouse
# `_isolate_observability_dir` gives each test a private folder, so neither
# the steering nor a helper to make it safe is needed here.


def _seed_violation(
    state_dir,
    event_id="ev-1",
    agent="ivy-refiner-agent",
    session_id=None,
    payload_stamp=None,
):
    """Append one return_shape_violation error to the journal.

    Args:
        state_dir: The ``.panther-ivy`` directory holding the journal.
        event_id: The row's event id.
        agent: The agent the violation is attributed to.
        session_id: The row's ENVELOPE ``session_id`` -- where journal
            ticket 14's stamp puts it, and the only place this reader looks.
            ``None`` writes the row unstamped, which §4.3 reads as "not
            mine".
        payload_stamp: When set, a ``session_id`` written into the payload
            instead. That is the shape ticket 29's pin forbids, so the
            reader must ignore it rather than treat it as a match.
    """
    journal = state_dir / "workflow-journal.yaml"
    entries = yaml.safe_load(journal.read_text()) if journal.exists() else []
    entries = entries or []
    payload = {
        "pattern": "return_shape_violation",
        "agent": agent,
        "contract_section": "§6.1",
        "violations": ["missing required key(s): next_dispatch_hint"],
        "recoverable": True,
    }
    if payload_stamp is not None:
        payload["session_id"] = payload_stamp
    entries.append(
        {
            "ts": "2026-09-10T10:00:00Z",
            "type": "error",
            "workflow": "refine",
            "phase": "compile",
            "event_id": event_id,
            "session_id": session_id,
            "payload": payload,
        }
    )
    journal.write_text(yaml.safe_dump(entries))


class TestReturnShapeReadback:
    def test_an_unresolved_violation_reaches_the_model(self, tmp_path):
        """The whole point: it must land in additionalContext, not systemMessage.

        `systemMessage` does not reach the model (measured 2026-09-09), so
        asserting on it would pass while changing nothing about the defect.
        """
        state_dir = _write_workflow(tmp_path, session_id="sess-mine")
        _seed_violation(state_dir, session_id="sess-mine")
        output = run_hook(
            env_overrides={"IVY_WORKSPACE_ROOT": str(tmp_path)},
            stdin_data=json.dumps({"session_id": "sess-mine"}),
        )
        assert output is not None
        ctx = output["hookSpecificOutput"]["additionalContext"]
        assert "[ivy-return]" in ctx
        assert "ivy-refiner-agent" in ctx
        assert "next_dispatch_hint" in ctx

    def test_a_violation_is_reported_once_not_every_turn(self, tmp_path):
        """A block that reappears every prompt is noise, and noise gets filtered."""
        state_dir = _write_workflow(tmp_path, session_id="sess-mine")
        _seed_violation(state_dir, session_id="sess-mine")
        env = {"IVY_WORKSPACE_ROOT": str(tmp_path)}
        first = run_hook(
            env_overrides=env, stdin_data=json.dumps({"session_id": "sess-mine"})
        )
        second = run_hook(
            env_overrides=env, stdin_data=json.dumps({"session_id": "sess-mine"})
        )
        assert "[ivy-return]" in first["hookSpecificOutput"]["additionalContext"]
        assert "[ivy-return]" not in second["hookSpecificOutput"].get(
            "additionalContext", ""
        )

    def test_a_second_distinct_violation_is_still_reported(self, tmp_path):
        """Reported-once is per violation, not per session.

        Without this, the dedup marker would silence every violation after the
        first -- turning a fix for a swallowed report into a better-hidden one.
        """
        state_dir = _write_workflow(tmp_path, session_id="sess-mine")
        _seed_violation(state_dir, event_id="ev-1", session_id="sess-mine")
        env = {"IVY_WORKSPACE_ROOT": str(tmp_path)}
        run_hook(env_overrides=env, stdin_data=json.dumps({"session_id": "sess-mine"}))
        _seed_violation(
            state_dir,
            event_id="ev-2",
            agent="ivy-builder-agent",
            session_id="sess-mine",
        )
        output = run_hook(
            env_overrides=env, stdin_data=json.dumps({"session_id": "sess-mine"})
        )
        ctx = output["hookSpecificOutput"]["additionalContext"]
        assert "ivy-builder-agent" in ctx
        assert "ev-2" in ctx

    def test_no_violation_leaves_the_noop_path_intact(self, tmp_path):
        """A clean session must not gain an [ivy-return] line."""
        _write_workflow(tmp_path, session_id="sess-mine")
        output = run_hook(
            env_overrides={"IVY_WORKSPACE_ROOT": str(tmp_path)},
            stdin_data=json.dumps({"session_id": "sess-mine"}),
        )
        assert output is not None
        ctx = output["hookSpecificOutput"].get("additionalContext", "")
        assert "[ivy-return]" not in ctx

    def test_a_reported_violation_is_not_reported_twice(self, tmp_path):
        """The already-surfaced ids live in the RETURN_SHAPE_REPORTED slot.

        `test_a_violation_is_reported_once_not_every_turn` pins the behaviour a
        user sees; this pins where the memory of it is kept. Asserting on the
        slot rather than on a path is the point of the migration: the hook no
        longer knows a path, and a later change that stops persisting is caught
        here instead of resurfacing as a violation reported on every prompt.
        """
        from lib.side_state import RETURN_SHAPE_REPORTED, side_state

        session_id = "style-dedup-1"
        state_dir = _write_workflow(tmp_path, session_id=session_id)
        _seed_violation(
            state_dir,
            event_id="ev-dedup",
            agent="ivy-refiner-agent",
            session_id=session_id,
        )
        env = {"IVY_WORKSPACE_ROOT": str(tmp_path)}
        first = run_hook(
            env_overrides=env, stdin_data=json.dumps({"session_id": session_id})
        )
        assert "ev-dedup" in json.dumps(first)
        assert side_state({"session_id": session_id}).read(RETURN_SHAPE_REPORTED) == {
            "ids": ["ev-dedup"]
        }
        second = run_hook(
            env_overrides=env, stdin_data=json.dumps({"session_id": session_id})
        )
        assert "ev-dedup" not in json.dumps(second)


class TestOnlyThisSessionsViolationsAreSurfaced:
    """The predicate is the ENVELOPE ``session_id``, per §4.3 and ticket 29.

    Journal ticket 14 stamps every row's ``session_id`` at the envelope, and
    29's pin asserts the ``return_shape_violation`` row carries it there and
    NOT in the payload. A reader with no session predicate at all surfaced a
    peer's violation to this session's model as though it were its own.
    """

    def test_a_peer_stamped_violation_is_not_surfaced(self, tmp_path):
        state_dir = _write_workflow(tmp_path, session_id="sess-mine")
        _seed_violation(state_dir, session_id="peer-00000000")
        output = run_hook(
            env_overrides={"IVY_WORKSPACE_ROOT": str(tmp_path)},
            stdin_data=json.dumps({"session_id": "sess-mine"}),
        )
        ctx = output["hookSpecificOutput"].get("additionalContext", "")
        assert "[ivy-return]" not in ctx, (
            "a violation stamped by another session is not this session's to act on"
        )

    def test_an_unstamped_violation_is_not_surfaced(self, tmp_path):
        """Absent is "not mine" (§4.3), never a wildcard match."""
        state_dir = _write_workflow(tmp_path, session_id="sess-mine")
        _seed_violation(state_dir, session_id=None)
        output = run_hook(
            env_overrides={"IVY_WORKSPACE_ROOT": str(tmp_path)},
            stdin_data=json.dumps({"session_id": "sess-mine"}),
        )
        ctx = output["hookSpecificOutput"].get("additionalContext", "")
        assert "[ivy-return]" not in ctx

    def test_a_payload_only_stamp_is_ignored_and_warned_about(self, tmp_path):
        """A stamp in the payload is an extra key, never a match.

        Ticket 29 pinned the writer to the envelope; a row carrying the id
        only in its payload was written by something that has drifted, so
        the reader says so instead of silently matching on it.
        """
        state_dir = _write_workflow(tmp_path, session_id="sess-mine")
        _seed_violation(state_dir, session_id=None, payload_stamp="sess-mine")
        output = run_hook(
            env_overrides={"IVY_WORKSPACE_ROOT": str(tmp_path)},
            stdin_data=json.dumps({"session_id": "sess-mine"}),
        )
        ctx = output["hookSpecificOutput"].get("additionalContext", "")
        assert "[ivy-return]" not in ctx
        assert "stamps session_id in its payload, not its envelope" in json.dumps(
            output
        ), f"the drifted writer must be named; got: {json.dumps(output)!r}"


class TestAMissingCParser:
    """The two journal reads let the reader's missing-parser error through.

    Each read fails open on any other error: a lost violation report or a lost
    section highlight costs little. A PyYAML with no C parser is an install
    every read shares, so it reaches the crash guard, which names it.
    """

    @staticmethod
    def _style(monkeypatch):
        import importlib.util

        monkeypatch.syspath_prepend(_HOOK_SCRIPTS_DIR)
        spec = importlib.util.spec_from_file_location("prompt_style_under_test", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    @pytest.mark.parametrize("read", ["_unreported_violations", "_active_agent"])
    def test_the_missing_parser_error_passes_and_another_is_still_caught(
        self, monkeypatch, tmp_path, read
    ):
        import types

        style = self._style(monkeypatch)
        missing = style.JournalParserMissingError
        failure: list[Exception] = [ValueError("torn yaml")]

        def entries(protocol_dir, last_n):
            raise failure[0]

        monkeypatch.setattr(style, "get_journal_entries", entries)
        ctx = types.SimpleNamespace(protocol_dir=str(tmp_path), started="")
        quiet = {"_unreported_violations": "", "_active_agent": None}[read]
        assert getattr(style, read)(ctx, "sess-c-parser") == quiet

        failure[0] = missing("no C parser")
        with pytest.raises(missing):
            getattr(style, read)(ctx, "sess-c-parser")
