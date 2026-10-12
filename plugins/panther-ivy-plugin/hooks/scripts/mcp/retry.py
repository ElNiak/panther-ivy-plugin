#!/usr/bin/env python3
"""PostToolUseFailure hook: prompt a retry for ivy_* MCP tools that actually fail.

Because the Claude Code hook protocol has no "re-invoke" primitive, this hook
does not retry anything itself — it emits additionalContext *asking the model*
to retry once, and always appends a progress{kind: "mcp_retry"} journal entry so
the failure is visible in ivy_workflow_state(action="get_journal").

**The allowlist was measured wrong and is now chosen from failures, not from
idempotence.** It held exactly the four read-only tools — ivy_status,
ivy_diagnostics, ivy_model_info, ivy_coverage — which recorded **zero** failures
across 643 PostToolUseFailure events, so this hook had never fired once. The
tools that did fail were `ivy_index` (4 times) and `ivy_verify` (once). Both are
now in the allowlist.

That makes the old rationale — "write-side tools are intentionally NOT in the
allowlist, they are not idempotent" — obsolete, and it was reasoning about the
wrong thing anyway. The hook asks a model to reconsider; it does not re-invoke.
The question is therefore not "is a second call safe to make automatically" but
"is a second call the right thing for a person to consider", and for a tool that
failed transiently it usually is. Idempotence still governs the *wording*, which
is why the suggestion below is per-tool rather than one sentence for all six.

`ivy_iut_test` stays out: it runs a real implementation under a real network
environment, so a re-run is expensive and its failures are findings rather than
transients.

**The card is ~1.5 KB and is worth that once per tool, not once per failure.**
A repeat firing for the same tool in the same session carries a short reminder
instead -- never silence. A second failure of the same tool is exactly when the
reader most needs to know the recovery pattern still applies, and `[ivy-noop]`
is a prefix users filter out, so suppressing the line outright would hide the
repeat rather than de-duplicate it. The journal append is *not* deduplicated:
every failure is one `progress{kind: mcp_retry}` row, because the journal is
counting failures and the card is answering a question.
"""

import sys

from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (
    emit_hook_output,
    emit_noop,
    read_stdin,
    run_hook_main,
)
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.side_state import HOOK_DEDUP, side_state
from lib.workflow_state import WorkflowContext, append_journal_event, journal_path

_PREFIX = "mcp__plugin_panther-ivy-plugin_ivy-tools__"

_ALLOWLIST = frozenset({
    f"{_PREFIX}ivy_status",
    f"{_PREFIX}ivy_diagnostics",
    f"{_PREFIX}ivy_model_info",
    f"{_PREFIX}ivy_coverage",
    # The two that have actually failed in production (R6).
    f"{_PREFIX}ivy_index",
    f"{_PREFIX}ivy_verify",
})

# Per-tool retry wording. One shared sentence used to claim every allowlisted
# tool was "read-only and idempotent, so a single retry is safe" -- false for
# `ivy_verify`, which writes a `verify_result` journal entry, and misleading for
# `ivy_index`, which rebuilds an on-disk index.
#
# `ivy_verify`'s wording is the one that matters most and is easiest to get
# wrong. A long BGP timeout is EXPECTED (its `this` isolate hits the 600 s wall
# on every entry point), and an empty `raw_output` is not evidence of a solver
# hang. So this text must never read as "the verification was spurious, run it
# again" -- that invites re-running a 10-minute job that will fail identically,
# and worse, invites treating a real wall as a flake.
_RETRY_ADVICE = {
    "ivy_verify": (
        "Retry ONLY if the failure looks like an infrastructure fault -- the "
        "server was unreachable, the model failed to load, the call never "
        "started. A timeout is NOT such a fault: long verification times are "
        "expected here, and an empty raw_output is not evidence of a solver "
        "hang. If it timed out, narrow the isolate or raise the timeout rather "
        "than re-running the same call. Note that ivy_verify writes a "
        "verify_result journal entry, so a retry adds a second one."
    ),
    "ivy_index": (
        "Retry once. Indexing is rebuild-safe -- a repeated run replaces the "
        "index rather than compounding. Do NOT reach for fast=True to get past "
        "a failure: on a protocol that already has a full-parse 'ast' index the "
        "build is refused outright (status: refused_tier_downgrade, nothing "
        "written), and forcing it past that guard replaces the ast index with a "
        "lexer-tier one."
    ),
}
_DEFAULT_RETRY_ADVICE = (
    "Retry the same tool call once before reporting failure: this tool is "
    "read-only and idempotent, so a single retry is safe."
)

#: The repeat-firing reminder, held under 200 B so a tool failing in a loop
#: costs the model a line rather than a page.
_REMINDER = (
    "[ivy-retry] {short} failed again. The recovery pattern was given earlier "
    "this session and still stands; the three-option question is unchanged."
)


def _card_already_given(short_name: str, hook_input: dict | None) -> bool:
    """Whether this session has already been handed the full card for a tool.

    Keyed into ``emit_dedup``'s own ``HOOK_DEDUP`` slot rather than a second
    store, so this hook's suppression state lives where every other hook's
    does. ``emit_dedup`` itself cannot make this decision: it short-circuits
    to a full emission whenever ``additional_context`` is given, because
    model-facing context is never deduplicated. That default is right in
    general and wrong here -- what a repeat changes is *which* text is sent,
    not whether any is.

    The decision runs inside the slot's ``update``, under its lock, so two
    failures landing in one turn cannot both read "first".

    Args:
        short_name: The bare tool name, e.g. ``ivy_verify``.
        hook_input: The PostToolUseFailure payload, threaded to ``side_state``
            for session keying.

    Returns:
        True when the full card was already emitted for ``short_name`` in this
        session. False when it was not -- and also when the session cannot be
        resolved at all, which fails open onto the full card exactly as
        ``emit_dedup`` degrades.
    """
    marker = f"ivy-retry:{short_name}"
    outcome: dict[str, bool] = {}

    def decide(cache):
        cache = dict(cache or {})
        outcome["seen"] = cache.get(marker) == "card"
        cache[marker] = "card"
        return cache

    side_state(hook_input).update(HOOK_DEDUP, decide)
    return bool(outcome.get("seen"))


def main() -> None:
    data = read_stdin()
    tool_name = data.get("tool_name", "")

    if tool_name not in _ALLOWLIST:
        emit_noop(
            "PostToolUseFailure",
            f"tool '{tool_name or 'unknown'}' not in retry allowlist",
        )
        return

    short_name = tool_name.split("__")[-1] if "__" in tool_name else tool_name

    # The failing tool's own `protocol`, else the flag this session owns --
    # never the tool's `relative_path` (the artifact is data inside the row,
    # not its destination) and never the workspace-global `active_group`,
    # which would file the retry against whichever protocol a peer session
    # last selected (journal map ticket 06, landed by 16).
    tool_input = data.get("tool_input") or {}
    ctx = WorkflowContext.current(
        protocol=tool_input.get("protocol") or None,
        session_id=payload_session_id(data),
    )
    appended = False
    if ctx is not None:
        appended = append_journal_event(
            ctx.protocol_dir,
            event_type="progress",
            payload={"kind": "mcp_retry", "tool": tool_name, "attempt": 1},
            workflow=ctx.workflow,
            phase=ctx.phase,
            session_id=payload_session_id(data),
        )

    # Claim the append only when it happened: the retry itself still ran, so
    # the rest of the message stays true either way.
    journal_suffix = (
        f"; mcp_retry appended to journal at {journal_path(ctx.protocol_dir)}"
        if ctx is not None and appended else ""
    )

    # Checked after the append, never before it: the journal counts failures,
    # the card answers a question, and only the second one repeats itself.
    if _card_already_given(short_name, data):
        emit_hook_output(
            "PostToolUseFailure",
            additional_context=_REMINDER.format(short=short_name),
            system_message=(
                f"[ivy-retry] {short_name} failed again; recovery pattern "
                f"already given this session{journal_suffix}"
            ),
        )
        return

    emit_hook_output(
        "PostToolUseFailure",
        additional_context=(
            f"[ivy-retry] Transient failure on {short_name}. "
            f"{_RETRY_ADVICE.get(short_name, _DEFAULT_RETRY_ADVICE)}\n"
            "\n"
            "Classify the failure first — not every MCP error is a reliability "
            "problem:\n"
            "- InputValidationError: a deferred-tool schema is not loaded. Call "
            "ToolSearch with 'select:<tool_name>', then retry once.\n"
            "- Every ivy tool failing: the MCP server is down. Route to triage "
            "rather than retrying individual tools.\n"
            "- A tool-specific result (ivy_verify status FAIL, ivy_compile errors "
            "with line numbers): that is a verification finding, NOT a "
            "reliability failure. Handle it in the owning workflow; this "
            "recovery pattern does not apply.\n"
            "\n"
            "If the retry also fails, append a progress event with kind "
            "'mcp_tool_unavailable', the tool name, and reason 'retry_failed', "
            "then AskUserQuestion with exactly three options:\n"
            "1. Retry after repair — dispatch ivy-triage-agent to run the 9-step "
            "health-check runbook; it emits pending_dispatch(<caller>, "
            "reason='post-triage-repair') to hand control back.\n"
            "2. Skip this step — proceed without the tool's output and append a "
            "decision event naming the skipped tool and why.\n"
            "3. Abandon phase — clear the active-workflow flag, append the "
            "matching decision, and emit NO pending_dispatch: the orchestrator "
            "validates target_workflow against the six ops workflows, so a cold "
            "start is the intended outcome here.\n"
            "\n"
            "Nothing here is automatic: this hook asks, it does not re-invoke. "
            "ivy_iut_test is not covered at all — it runs a real implementation "
            "against a real network environment, so its failures are findings "
            "rather than transients. Full rule: "
            ".claude/rules/mcp-tool-reliability.md"
        ),
        system_message=(
            f"[ivy-retry] retry suggested for {short_name} after "
            f"failure{journal_suffix}"
        ),
    )


if __name__ == "__main__":
    run_hook_main("PostToolUseFailure", main)
