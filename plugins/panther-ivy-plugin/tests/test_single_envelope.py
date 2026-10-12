"""One hook invocation must put exactly ONE JSON envelope on stdout.

Three scripts violated this, each in the same shape: a helper emitted, then the
tail of ``main()`` emitted again. ``mcp/indexing-wait.py`` states the plugin's
own position on why that matters — "two envelopes on one stdout stream confuse
the runtime parser" — and built a bespoke latch to avoid it, but nothing
generalised the rule.

These are the regression tests for the three, driven end-to-end through the real
scripts rather than by inspecting source, because the bug in each case was a
control-flow fall-through that reads correctly line by line:

* ``record/return-shape.py`` — ``if tallied:`` where the handled branches return
  ``0``, which is falsy. (The tally now runs on ``PostToolUse:Agent``, ticket 27
  R2, and the test drives that path.)
* ``record/agent-dispatch.py`` — ``_journal_gate_dispatched`` emits from inside
  ``_resolve_identity``; ``main()`` then emitted a no-op too.
* ``observability/observe.py`` — the MCP circuit breaker emits ``[ivy-health]``;
  ``main()`` then emitted ``[ivy-obs]``, exactly when the server was dying.
"""

from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_PLUGIN_ROOT = Path(__file__).resolve().parent.parent
_SCRIPTS = _PLUGIN_ROOT / "hooks" / "scripts"


def envelopes(stdout: str) -> list[dict]:
    """Decode every JSON document on a hook's stdout.

    Concatenated documents rather than one-per-line: a second emit is what is
    being detected, and it may not be newline-separated.
    """
    decoder, idx, docs = json.JSONDecoder(), 0, []
    while idx < len(stdout):
        if stdout[idx].isspace():
            idx += 1
            continue
        doc, idx = decoder.raw_decode(stdout, idx)
        docs.append(doc)
    return docs


def _run(
    script: Path, payload: dict, tmp_path: Path, *args: str
) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["CLAUDE_PLUGIN_ROOT"] = str(_PLUGIN_ROOT)
    env["IVY_WORKSPACE_ROOT"] = str(tmp_path)
    env["TMPDIR"] = str(tmp_path)
    return subprocess.run(
        [sys.executable, str(script), *args],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
        cwd=tmp_path,
    )


class TestReturnShape:
    """D2: a tallied critic verdict emitted the tally AND a conformance no-op."""

    def test_third_verdict_emits_exactly_one_envelope(self, tmp_path, monkeypatch):
        monkeypatch.setenv("TMPDIR", str(tmp_path))
        sys.path.insert(0, str(_SCRIPTS))
        try:
            import tempfile

            monkeypatch.setattr(tempfile, "tempdir", str(tmp_path), raising=False)
            side_state_mod = importlib.import_module("lib.side_state")
            workflow_state = importlib.import_module("lib.workflow_state")
            protocol_dir = tmp_path / "protocol-testing"
            protocol_dir.mkdir(exist_ok=True)
            workflow_state.set_active_workflow(str(protocol_dir), "refine", "compile")
            # Opening a gate IS the empty-list update on GATE_TALLY -- the same
            # call `record/agent-dispatch.py` makes on a critic dispatch.
            side_state_mod.side_state({"session_id": "s-env"}).update(
                side_state_mod.GATE_TALLY, lambda v: [] if v is None else v, key="g0"
            )

            # The tally runs on PostToolUse:Agent since ticket 27's R2; the
            # single-envelope property is pinned where the count now happens.
            hook = _SCRIPTS / "record" / "return-shape.py"
            payload = {
                "session_id": "s-env",
                "hook_event_name": "PostToolUse",
                "tool_name": "Agent",
                "tool_input": {
                    "description": "G0 critic",
                    "subagent_type": "panther-ivy-plugin:g-plan-critic",
                },
                "tool_response": {
                    "status": "completed",
                    "content": [
                        {"type": "text", "text": 'VERDICT_SOUND(#01, "ok", "plan")'}
                    ],
                },
            }
            _run(hook, payload, tmp_path, "--event", "PostToolUse")
            _run(hook, payload, tmp_path, "--event", "PostToolUse")
            third = _run(hook, payload, tmp_path, "--event", "PostToolUse")
        finally:
            sys.path.remove(str(_SCRIPTS))
            sys.modules.pop("lib.gate_tally", None)
            # The package goes with every submodule: a submodule left loaded
            # without its parent package cannot be reloaded by the next test
            # that tries.
            for name in list(sys.modules):
                if name == "lib.workflow_state" or name.startswith(
                    "lib.workflow_state."
                ):
                    del sys.modules[name]

        docs = envelopes(third.stdout)
        assert (
            len(docs) == 1
        ), f"expected one envelope, got {len(docs)}: {third.stdout!r}"
        assert "[ivy-gate]" in docs[0].get("systemMessage", "")


class TestAgentDispatch:
    """D3: a critic dispatch that opened a gate emitted the gate line AND a no-op."""

    def test_critic_dispatch_emits_exactly_one_envelope(self, tmp_path):
        sys.path.insert(0, str(_SCRIPTS))
        try:
            workflow_state = importlib.import_module("lib.workflow_state")
            protocol_dir = tmp_path / "protocol-testing"
            protocol_dir.mkdir(exist_ok=True)
            workflow_state.set_active_workflow(str(protocol_dir), "refine", "compile")
        finally:
            sys.path.remove(str(_SCRIPTS))
            # The package goes with every submodule: a submodule left loaded
            # without its parent package cannot be reloaded by the next test
            # that tries.
            for name in list(sys.modules):
                if name == "lib.workflow_state" or name.startswith(
                    "lib.workflow_state."
                ):
                    del sys.modules[name]

        proc = _run(
            _SCRIPTS / "record" / "agent-dispatch.py",
            {
                "session_id": "s-env-d3",
                "tool_name": "Agent",
                "tool_input": {
                    "subagent_type": "panther-ivy-plugin:g-plan-critic",
                    "description": "G0 plan gate critic",
                },
            },
            tmp_path,
            "--event",
            "PreToolUse",
        )
        docs = envelopes(proc.stdout)
        assert (
            len(docs) <= 1
        ), f"expected at most one envelope, got {len(docs)}: {proc.stdout!r}"


class TestObserve:
    """D4: the MCP circuit breaker emitted [ivy-health] AND main() emitted [ivy-obs]."""

    def test_tripped_breaker_emits_exactly_one_envelope(self, tmp_path):
        hook = _SCRIPTS / "observability" / "observe.py"
        payload = {
            "session_id": "s-env-d4",
            "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_verify",
            "tool_response": {"error": "connection closed"},
        }
        last = None
        # MAX_CONSECUTIVE_MCP_FAILURES is 3; the third trips the breaker.
        for _ in range(3):
            last = _run(hook, payload, tmp_path, "--event", "PostToolUseFailure")

        assert last is not None
        docs = envelopes(last.stdout)
        assert (
            len(docs) == 1
        ), f"expected one envelope, got {len(docs)}: {last.stdout!r}"
        # The health warning is the one worth keeping: it carries the recovery
        # advisory in additionalContext, where the [ivy-obs] line carries nothing.
        assert "[ivy-health]" in docs[0].get("systemMessage", "")

    def test_an_unfinished_run_rides_the_breakers_envelope(self, tmp_path):
        """Ticket 38: the reconcile must not add a SECOND envelope to this stream.

        The breaker is the one path in ``main`` that emits before the tail, so
        it is where a naive "emit the unfinished lines too" would put two JSON
        documents on one stdout — precisely when the MCP server is dying.
        """
        hook = _SCRIPTS / "observability" / "observe.py"
        session = "s-env-unf"
        payload = {
            "session_id": session,
            "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_verify",
            "tool_response": {"error": "connection closed"},
        }
        for _ in range(2):
            _run(hook, payload, tmp_path, "--event", "PostToolUseFailure")

        record = (
            tmp_path / "observability" / "sessions" / session / "hook-outcomes.jsonl"
        )
        record.parent.mkdir(parents=True, exist_ok=True)
        stamp = (
            (datetime.now(timezone.utc) - timedelta(seconds=70))
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )
        with record.open("a", encoding="utf-8") as handle:
            handle.write(
                json.dumps(
                    {
                        "ts": stamp,
                        "session_id": session,
                        "inv": "d1ed0001",
                        "event": "SessionStart",
                        "hook": "probe/sleepy.py",
                        "argv": "",
                        "phase": "start",
                    }
                )
                + "\n"
            )

        last = _run(hook, payload, tmp_path, "--event", "PostToolUseFailure")
        docs = envelopes(last.stdout)
        assert (
            len(docs) == 1
        ), f"expected one envelope, got {len(docs)}: {last.stdout!r}"
        message = docs[0].get("systemMessage", "")
        assert "[ivy-health]" in message, message
        assert "[ivy-hook] UNFINISHED probe/sleepy.py" in message, message
        context = docs[0]["hookSpecificOutput"]["additionalContext"]
        assert "[ivy-health]" in context and "probe/sleepy.py did not finish" in context
