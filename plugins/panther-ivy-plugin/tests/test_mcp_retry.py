"""Tests for hooks/scripts/mcp/retry.py (PostToolUseFailure).

R6 (ticket 05) rebuilt this hook's allowlist and its wording, and nothing
pinned either: the hook had no test file at all, which is of a piece with the
defect R6 fixed — it had also never *fired*. The four read-only tools it
originally guarded recorded zero failures across 643 PostToolUseFailure events;
the tools that actually failed were ``ivy_index`` (4x) and ``ivy_verify`` (1x).

Two properties are worth pinning, and they pull in opposite directions:

* the allowlist must keep the two tools chosen from observed failures, and must
  keep ``ivy_iut_test`` out (a re-run costs a real IUT against a real network);
* the advice must be **per-tool**. The single shared sentence it replaced said
  every allowlisted tool was "read-only and idempotent, so a single retry is
  safe" — false for ``ivy_verify``, which writes a ``verify_result`` journal
  entry, and misleading for ``ivy_index``, which rebuilds an on-disk index.

``ivy_verify``'s wording carries the most risk of quiet regression. A long BGP
verification is *expected* (its ``this`` isolate hits the 600 s wall on every
entry point) and an empty ``raw_output`` is not evidence of a solver hang, so
the text must never read as "that was spurious, run it again" — which is what
it would read as the moment it falls back to the shared default.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
RETRY = PLUGIN_ROOT / "hooks" / "scripts" / "mcp" / "retry.py"

_PREFIX = "mcp__plugin_panther-ivy-plugin_ivy-tools__"


def _load_retry_module():
    spec = importlib.util.spec_from_file_location("r6_retry", RETRY)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run_hook(
    tmp_path: Path, payload: dict, extra_env: dict | None = None
) -> dict | None:
    """Run the hook as the harness does, with no workflow anywhere above cwd.

    Args:
        tmp_path: Per-test directory used as the workspace root.
        payload: PostToolUseFailure stdin.
        extra_env: Environment overrides merged last, for tests that need to
            defeat the ambient session-id chain.
    """
    env = os.environ.copy()
    env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
    # Pin the workspace root at an empty tmp dir so `WorkflowContext.current()`
    # resolves to None and the hook never appends into a real protocol journal.
    env["IVY_WORKSPACE_ROOT"] = str(tmp_path)
    if extra_env:
        env.update(extra_env)
    proc = subprocess.run(
        [sys.executable, str(RETRY)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=False,
        cwd=str(tmp_path),
        env=env,
        timeout=20,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout) if proc.stdout.strip() else None


class TestAllowlistIsChosenFromObservedFailures:
    def test_the_two_tools_that_actually_failed_are_covered(self):
        mod = _load_retry_module()
        assert f"{_PREFIX}ivy_index" in mod._ALLOWLIST
        assert f"{_PREFIX}ivy_verify" in mod._ALLOWLIST

    def test_the_original_read_only_four_are_kept(self):
        """They have never failed, but nothing is gained by removing them."""
        mod = _load_retry_module()
        for short in ("ivy_status", "ivy_diagnostics", "ivy_model_info", "ivy_coverage"):
            assert f"{_PREFIX}{short}" in mod._ALLOWLIST

    def test_ivy_iut_test_stays_out(self):
        """A re-run costs a real implementation under a real network."""
        mod = _load_retry_module()
        assert f"{_PREFIX}ivy_iut_test" not in mod._ALLOWLIST


class TestAdviceIsPerTool:
    def test_ivy_verify_is_never_called_read_only_and_idempotent(self):
        """The claim the shared sentence made, and the reason it was split.

        `ivy_verify` writes a `verify_result` journal entry. If its entry is
        ever dropped from `_RETRY_ADVICE` it silently falls back to the default,
        and this assertion is what notices.
        """
        mod = _load_retry_module()
        advice = mod._RETRY_ADVICE["ivy_verify"]
        assert "read-only and idempotent" not in advice
        assert "verify_result journal entry" in advice

    def test_ivy_verify_advice_refuses_to_treat_a_timeout_as_a_flake(self):
        mod = _load_retry_module()
        advice = mod._RETRY_ADVICE["ivy_verify"]
        assert "A timeout is NOT such a fault" in advice
        assert "empty raw_output is not evidence of a solver hang" in advice

    def test_ivy_index_advice_does_not_recommend_fast(self):
        mod = _load_retry_module()
        advice = mod._RETRY_ADVICE["ivy_index"]
        assert "Do NOT reach for fast=True" in advice
        assert "refused_tier_downgrade" in advice

    def test_the_shared_default_survives_for_the_read_only_tools(self):
        """It is still true of the four it now exclusively serves."""
        mod = _load_retry_module()
        assert "read-only and idempotent" in mod._DEFAULT_RETRY_ADVICE
        assert set(mod._RETRY_ADVICE) == {"ivy_verify", "ivy_index"}


class TestHookOutput:
    def test_a_verify_failure_carries_the_verify_specific_advice(self, tmp_path):
        out = _run_hook(
            tmp_path,
            {
                "tool_name": f"{_PREFIX}ivy_verify",
                "tool_input": {"relative_path": "bgp/bgp_stack/bgp_connection.ivy"},
                "session_id": "sess-mine",
            },
        )
        assert out is not None
        context = out["hookSpecificOutput"]["additionalContext"]
        assert context.startswith("[ivy-retry] Transient failure on ivy_verify.")
        assert "A timeout is NOT such a fault" in context
        assert "read-only and idempotent" not in context
        assert out["systemMessage"].startswith("[ivy-retry] retry suggested for ivy_verify")

    def test_a_status_failure_carries_the_shared_default(self, tmp_path):
        out = _run_hook(tmp_path, {"tool_name": f"{_PREFIX}ivy_status"})
        assert out is not None
        context = out["hookSpecificOutput"]["additionalContext"]
        assert "read-only and idempotent" in context

    def test_a_tool_outside_the_allowlist_is_a_noop(self, tmp_path):
        # With a session, as the runtime sends it: without one the outcome
        # record's "not written" WARN leads the line (hook-review ticket 44).
        out = _run_hook(
            tmp_path,
            {"session_id": "mcp-retry-test", "tool_name": f"{_PREFIX}ivy_iut_test"},
        )
        assert out is not None, "the hook must not be silent"
        assert out["systemMessage"].startswith("[ivy-noop]")
        assert "not in retry allowlist" in out["systemMessage"]
        assert "additionalContext" not in out.get("hookSpecificOutput", {})


class TestTheCardIsGivenOnceThenRecalled:
    """The ~1.5 KB card is worth its cost once per tool, and not twice.

    ``emit_dedup`` cannot express this shape: it short-circuits to a full
    emission whenever ``additional_context`` is given, because model-facing
    text is never deduplicated. That is the right default and the wrong fit
    here — what changes on a repeat is *which* text, not whether there is any.
    So the branch lives in the hook, keyed into ``emit_dedup``'s own
    ``HOOK_DEDUP`` slot, and the repeat is a short reminder rather than
    silence: a second failure of the same tool is exactly when the reader most
    needs to know the pattern still applies, and ``[ivy-noop]`` is a prefix
    users filter out.
    """

    def _fire(self, tmp_path, short: str = "ivy_verify") -> dict:
        out = _run_hook(
            tmp_path,
            {
                "tool_name": f"{_PREFIX}{short}",
                "tool_input": {"relative_path": "bgp/bgp_stack/bgp_connection.ivy"},
                "session_id": "sess-repeat",
            },
        )
        assert out is not None, "the hook must not be silent"
        return out

    def test_the_first_firing_carries_the_full_card(self, tmp_path):
        out = self._fire(tmp_path)
        context = out["hookSpecificOutput"]["additionalContext"]
        assert context.startswith("[ivy-retry] Transient failure on ivy_verify.")
        assert "AskUserQuestion with exactly three options" in context

    def test_the_repair_option_continues_at_the_current_phase(self, tmp_path):
        """After a triage repair the work goes on at its phase; nothing is queued."""
        out = self._fire(tmp_path)
        context = out["hookSpecificOutput"]["additionalContext"]
        assert "when triage returns, continue at the current phase" in context
        assert "pending_dispatch(" not in context
        assert "post-triage-repair" not in context

    def test_a_repeat_carries_a_short_reminder_and_never_a_noop(self, tmp_path):
        self._fire(tmp_path)
        out = self._fire(tmp_path)
        context = out["hookSpecificOutput"]["additionalContext"]
        assert "AskUserQuestion with exactly three options" not in context, (
            "the repeat must not re-send the card"
        )
        assert len(context.encode("utf-8")) <= 200, (
            f"reminder is {len(context.encode('utf-8'))} B; the budget is 200"
        )
        assert "[ivy-retry]" in context
        assert out["systemMessage"].startswith("[ivy-retry]")
        assert "[ivy-noop]" not in out["systemMessage"]

    def test_every_firing_reaches_the_model(self, tmp_path):
        """Neither firing may be silent — both carry additionalContext."""
        for _ in range(3):
            out = self._fire(tmp_path)
            assert out["hookSpecificOutput"].get("additionalContext")
            assert "[ivy-noop]" not in out["systemMessage"]

    def test_the_key_is_per_tool_so_a_second_tool_gets_its_own_card(self, tmp_path):
        self._fire(tmp_path, "ivy_verify")
        out = self._fire(tmp_path, "ivy_index")
        context = out["hookSpecificOutput"]["additionalContext"]
        assert context.startswith("[ivy-retry] Transient failure on ivy_index.")
        assert "Do NOT reach for fast=True" in context

    def test_an_unresolvable_session_always_gets_the_full_card(self, tmp_path):
        """Fail-open, exactly as ``emit_dedup`` degrades on an unknown session.

        An absent payload ``session_id`` is NOT enough to reach this branch:
        ``resolve_session_id`` falls through to ``IVY_SESSION_ID``, then to
        ``CLAUDE_SESSION_ID`` / ``CLAUDE_CODE_SESSION_ID`` (which a test run
        inside Claude Code inherits), then to the workspace session file. The
        literal ``"unknown"`` is the documented "names no session" value, and
        ``_store`` turns it into a null session key, so the slot has nowhere to
        write, ``decide`` never runs, and the hook re-sends the card rather
        than losing it.
        """
        env = {
            "IVY_SESSION_ID": "unknown",
            "CLAUDE_SESSION_ID": "",
            "CLAUDE_CODE_SESSION_ID": "",
        }
        for _ in range(2):
            out = _run_hook(tmp_path, {"tool_name": f"{_PREFIX}ivy_status"}, env)
            assert out is not None
            context = out["hookSpecificOutput"]["additionalContext"]
            assert "read-only and idempotent" in context
