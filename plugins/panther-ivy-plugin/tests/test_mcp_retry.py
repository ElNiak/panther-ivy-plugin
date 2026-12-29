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
verification is *expected* (its ``this`` isolate ran out of time on every entry
point when it was measured) and an empty ``raw_output`` is not evidence of a solver hang, so
the text must never read as "that was spurious, run it again" — which is what
it would read as the moment it falls back to the shared default.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
import yaml

from tests._active_workflow import seed_active_workflow
from tests._hook_run import run_hook_script
from tests._reply import refused_call_text, reply_text

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
RETRY = PLUGIN_ROOT / "hooks" / "scripts" / "mcp" / "retry.py"
RULE = PLUGIN_ROOT / ".claude" / "rules" / "mcp-tool-reliability.md"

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
    env = {
        "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT),
        # Pin the workspace root at an empty tmp dir so `WorkflowContext.current()`
        # resolves to None and the hook never appends into a real protocol journal.
        "IVY_WORKSPACE_ROOT": str(tmp_path),
        **(extra_env or {}),
    }
    proc = run_hook_script(RETRY, payload, env=env, cwd=tmp_path, raw=True)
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

    @pytest.mark.parametrize("reason", ["timeout", "still_computing"])
    def test_an_index_build_that_goes_on_is_looked_at_and_not_built_again(
        self, tmp_path, reason
    ):
        """A build outlives its call, so the card says where it is and how to end it."""
        outcome = {"status": "INCOMPLETE", "reason": reason, "detail": "out of time"}
        out = _run_hook(
            tmp_path,
            {
                "tool_name": f"{_PREFIX}ivy_index",
                "tool_input": {"protocol": "bgp"},
                "session_id": "sess-build",
                "error": reply_text({"success": False, "outcome": outcome}),
            },
        )
        assert out is not None
        card = out["hookSpecificOutput"]["additionalContext"]
        assert (
            "After a timeout, or a reply that reads still_computing, do NOT build "
            "again: the build goes on as the job index:<protocol> or index:all. "
            'ivy_status(mode="progress") shows how far it is, and '
            'ivy_index(protocol="<protocol>", action="stop") ends it. '
            "A server whose ivy_index lists no action builds instead: /mcp comes "
            "first there."
        ) in card
        assert "Retry once." not in card
        assert card.index("After a timeout") < card.index("Do NOT reach for fast=True")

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


class TestALostVerifyIsRetriedUnchanged:
    """A lost ``ivy_verify`` reply is retried unchanged, never narrowed; a second loss is looked up.

    The engine's reply for a lost call of a tool that recovers says that
    retrying the same call within the window returns its result; narrowing the
    isolate changes the call and starts a second long run while the first may
    still be running. A ``PostToolUseFailure`` payload carries the failure as an
    ``error`` string, and no recorded payload shows a reply header in it, so the
    card is one static text: it gives the lost-in-flight instruction before the
    timeout advice, whatever the failure was.
    """

    _UNCHANGED = (
        "If the reply was lost in flight and is recoverable, retry the same "
        "call unchanged, within the window when it names one: that retry is answered "
        "from the run the engine may still be finishing. If that reply is lost too, "
        'make the call one last time only when ivy_status(mode="progress") shows it in '
        "flight or done. If the reply reads Recoverable: false, do not retry."
    )
    #: Such a reply has no Recoverable line: no run is left to come back to.
    _DIED = (
        "If its reason is aborted (the run died, or the Ivy engine ended), make the "
        "same call once more, unchanged, and stop when that gives no verdict either. "
        "Only when the engine had ended and that second reply is lost but recoverable, "
        "look it up the same way before one last call."
    )
    _NARROW = (
        "If it timed out, narrow the isolate or raise the timeout rather than "
        "re-running the same call."
    )
    _JOURNAL = (
        "Note that ivy_verify writes a verify_result journal entry, so a retry that "
        "runs again adds a second one; a retry answered from the earlier run "
        "(Recovered from) adds none."
    )

    def _card(self, tmp_path, error: str) -> str:
        out = _run_hook(
            tmp_path,
            {
                "tool_name": f"{_PREFIX}ivy_verify",
                "tool_input": {"relative_path": "bgp/bgp_stack/bgp_connection.ivy"},
                "session_id": "sess-lost",
                "error": error,
                "is_interrupt": False,
            },
        )
        assert out is not None
        return out["hookSpecificOutput"]["additionalContext"]

    def _assert_lost_then_timeout_advice(self, card: str) -> None:
        assert self._UNCHANGED in card
        assert self._NARROW in card
        assert self._DIED in card
        assert (
            card.index(self._UNCHANGED)
            < card.index(self._DIED)
            < card.index(self._NARROW)
        )
        assert self._JOURNAL in card

    def test_a_lost_verify_that_recovers_is_told_to_retry_the_same_call(self, tmp_path):
        """A lost reply that recovers: the card says to retry it unchanged."""
        from tests._reply import lost_reply_text

        card = self._card(tmp_path, lost_reply_text("ivy_verify", recoverable=True))
        self._assert_lost_then_timeout_advice(card)

    def test_a_lost_verify_that_cannot_recover_keeps_the_timeout_advice(self, tmp_path):
        """A lost reply that cannot recover: the timeout advice is still there."""
        from tests._reply import lost_reply_text

        card = self._card(tmp_path, lost_reply_text("ivy_verify", recoverable=False))
        self._assert_lost_then_timeout_advice(card)

    def test_a_timed_out_verify_keeps_the_timeout_advice(self, tmp_path):
        """A timeout, in the engine's own words: the timeout advice stands."""
        from tests import _parity

        recovery = _parity.import_engine("ivy_lsp.mcp.tools.recovery")
        card = self._card(tmp_path, recovery.timeout_message(TimeoutError(), 900.0))
        self._assert_lost_then_timeout_advice(card)


class TestARefusedCallIsNotRetried:
    """A refused argument or a missing path: the same call would be refused again.

    The payload's ``error`` is the reply's text, so its header names the reason.
    The journal still gets its row: it counts failures, and only the advice changes.
    """

    _OVER_BUDGET = (
        "Invalid 'timeout': 1000 s is above ivy_verify's budget of 900 s. Pass "
        "'timeout' at or below 900, or raise the budget with "
        "tool_timeouts.ivy_verify in .ivy-lsp.yaml."
    )

    def _fire(self, tmp_path, error: str, *, session: str = "sess-refused", **extra) -> dict:
        out = _run_hook(
            tmp_path,
            {
                "tool_name": f"{_PREFIX}ivy_verify",
                "tool_input": {"timeout": 1000, "protocol": "bgp"},
                "session_id": session,
                "error": error,
                "is_interrupt": False,
                **extra,
            },
        )
        assert out is not None, "the hook must not be silent"
        return out

    @pytest.mark.parametrize(
        ("reason", "message"),
        [
            ("invalid_argument", _OVER_BUDGET),
            ("file_not_found", "File not found: protocol-testing/bgp/gone.ivy"),
        ],
    )
    def test_no_retry_is_suggested(self, tmp_path, reason, message):
        out = self._fire(tmp_path, refused_call_text("ivy_verify", reason, message))
        assert "additionalContext" not in out.get("hookSpecificOutput", {})
        assert out["systemMessage"].startswith(
            f"[ivy-retry] no retry suggested for ivy_verify: the call was refused ({reason})"
        )

    def test_no_retry_is_suggested_for_a_misspelt_action(self, tmp_path):
        outcome = {"status": "ERROR", "reason": "unknown_action", "detail": "ghost is not an exported action"}
        reply = reply_text({"success": False, "outcome": outcome})
        out = self._fire(tmp_path, reply)
        assert "additionalContext" not in out.get("hookSpecificOutput", {})
        assert "the call was refused (unknown_action)" in out["systemMessage"]

    def test_the_refusal_is_still_counted_in_the_journal(self, tmp_path):
        home = tmp_path / "protocol-testing" / "bgp"
        seed_active_workflow(home, "refine", "3")
        error = refused_call_text("ivy_verify", "invalid_argument", self._OVER_BUDGET)
        out = self._fire(tmp_path, error)
        journal = home / ".panther-ivy" / "workflow-journal.yaml"
        rows = yaml.safe_load(journal.read_text())
        assert [row["payload"] for row in rows] == [
            {"kind": "mcp_retry", "tool": f"{_PREFIX}ivy_verify", "attempt": 1}
        ]
        assert "mcp_retry appended to journal" in out["systemMessage"]

    def test_a_refusal_does_not_use_up_the_card(self, tmp_path):
        """The next real failure of the tool still gets the whole recovery pattern."""
        from tests import _parity

        error = refused_call_text("ivy_verify", "invalid_argument", self._OVER_BUDGET)
        self._fire(tmp_path, error)
        recovery = _parity.import_engine("ivy_lsp.mcp.tools.recovery")
        out = self._fire(tmp_path, recovery.timeout_message(TimeoutError(), 900.0))
        context = out["hookSpecificOutput"]["additionalContext"]
        assert context.startswith("[ivy-retry] Transient failure on ivy_verify.")

    @pytest.mark.parametrize("reason", ["internal_error", "environment_missing"])
    def test_the_servers_own_fault_keeps_the_card(self, tmp_path, reason):
        result = {
            "success": False,
            "message": "boom",
            "outcome": {"status": "ERROR", "reason": reason, "detail": "boom"},
        }
        out = self._fire(tmp_path, reply_text(result, "**Error** -- boom"))
        assert "Classify the failure first" in out["hookSpecificOutput"]["additionalContext"]

    def test_a_refusal_with_no_header_is_named_on_the_card(self, tmp_path):
        """A refusal by the server's library before the tool runs has no header to read."""
        error = "Error executing tool ivy_coverage: 1 validation error for ivy_coverageArguments"
        context = self._fire(tmp_path, error)["hookSpecificOutput"]["additionalContext"]
        assert "- A refused argument" in context
        assert "Do not repeat the same call" in context
        assert '"has no parameter \'<parameter>\'"' in context
        assert "Correct the parameter or the value it names." in context


class TestTheCardIsGivenOnceThenRecalled:
    """The card, 2 to 3 KB, is worth its cost once per tool, and not twice.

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

    def test_a_specialist_ends_its_run_and_only_the_main_conversation_asks(self, tmp_path):
        """No specialist holds AskUserQuestion, so its question would reach nobody.

        The rule holds the same pattern as the card, and the reminder repeats who
        does what: a specialist can get it when another agent was given the card.
        """
        card = self._fire(tmp_path)["hookSpecificOutput"]["additionalContext"]
        hint = "triage: <what the tool said>"
        ends = card.index("A specialist agent cannot ask the user: it ends its run")
        asks = card.index("The main conversation, and nobody else, calls AskUserQuestion")
        assert ends < card.index(hint) < asks
        rule = " ".join(RULE.read_text(encoding="utf-8").split())
        ends = rule.index("**A specialist agent ends its run.** It cannot ask the user")
        asks = rule.index("**The main conversation, and nobody else,** presents `AskUserQuestion`")
        assert ends < rule.index(f"`{hint}`") < asks
        reminder = self._fire(tmp_path)["hookSpecificOutput"]["additionalContext"]
        assert "a specialist ends with its `triage:` hint, or as its procedure says" in reminder
        assert "only the main conversation asks the user" in reminder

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
