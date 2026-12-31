#!/usr/bin/env python3
"""PostToolUseFailure hook: prompt a retry for ivy_* MCP tools that actually fail.

A hook can call a tool itself, through a `type: "mcp_tool"` handler. Such a
handler would repeat every failed call its matcher selects, with nobody judging
the cause first, and the model would not see a successful reply: on
PostToolUseFailure that reply reaches the model only as hook JSON, which the ivy
tools do not return. So this hook does not retry anything itself — it emits
additionalContext *asking the model* to retry once, and always appends a
progress{kind: "mcp_retry"} journal entry so the failure is visible in
ivy_workflow_state(action="get_journal").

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

**The card is 2 to 3 KB and is worth that once per tool, not once per failure.**
A repeat firing for the same tool in the same session carries a short reminder
instead -- never silence. A second failure of the same tool is exactly when the
reader most needs to know the recovery pattern still applies, and `[ivy-noop]`
is a prefix users filter out, so suppressing the line outright would hide the
repeat rather than de-duplicate it. The journal append is *not* deduplicated:
every failure is one `progress{kind: mcp_retry}` row, because the journal is
counting failures and the card is answering a question.

**A refused call gets its row and no card.** When the reply's header reads
`invalid_argument`, `file_not_found` or `unknown_action`, the caller named a
parameter or a value the tool does not take, a path that does not exist or an
action Ivy does not export: the same call would be refused again, and the reply
already names what to correct. A `timeout` above the tool's budget is such a
refusal. The card is not used up by it, so a later failure of the tool still
gets it whole.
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
from lib.hook_utils.rendered_result import (  # noqa: E402
    REFUSED_CALL_REASONS,
    parse_rendered_result,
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
# wrong. A long BGP timeout is EXPECTED (its `this` isolate ran out of time on
# every entry point when it was measured), and an empty `raw_output` is not
# evidence of a solver hang. So this text must never read as "the verification was
# spurious, run it again" -- that invites re-running a long job that will fail
# identically, and worse, invites treating a real wall as a flake.
#
# A reply lost in flight is the exception to "narrow the isolate": the engine's
# message for a tool that recovers says that retrying the same call within the
# window returns its result, and a narrowed isolate is another call, a second
# long run while the first may still be running. A second loss is looked up before
# one last call, as the refine procedure has it. A run that died with the engine,
# or before it, left nothing to come back to, so one more call is a whole new run,
# and a second death ends the attempts; a new run whose reply is lost may still
# finish on the living engine, so it is looked up. The text is static: a
# PostToolUseFailure payload carries the failure as an `error` string, and no
# recorded payload shows the reply header in it, so this hook does not read the
# reply's `Recoverable` row; the sentence names the condition instead. A refusal's
# reason is read when the header is there; without one, the card names the case.
_RETRY_ADVICE = {
    "ivy_verify": (
        "Retry ONLY if the failure looks like an infrastructure fault -- the "
        "server was unreachable, the model failed to load, the call never "
        "started. A timeout is NOT such a fault: long verification times are "
        "expected here, and an empty raw_output is not evidence of a solver "
        "hang. If the reply was lost in flight and is recoverable, "
        "retry the same call unchanged, within the window when it names "
        "one: that retry is answered from the run the engine may still be "
        "finishing. If that "
        "reply is lost too, make the call one last time only when "
        "ivy_status(mode=\"progress\") shows it in flight or done. If the reply "
        "reads Recoverable: false, do not retry. If its reason is aborted (the "
        "run died, or the Ivy engine ended), make the same call once more, "
        "unchanged, and stop when that gives no verdict either. Only when the "
        "engine had ended and that second reply is lost but recoverable, look it "
        "up the same way before one last call. "
        "If it timed out, narrow the isolate "
        "or raise the timeout rather than re-running the same call. Note that "
        "ivy_verify writes a verify_result journal entry, so a retry that runs "
        "again adds a second one; a retry answered from the earlier run "
        "(Recovered from) adds none."
    ),
    "ivy_index": (
        "Retry once ONLY if the failure looks like an infrastructure fault -- the "
        "server was unreachable, the call never started. After a timeout, or a "
        "reply that reads still_computing, do NOT build again: the build goes on "
        "as the job index:<protocol> or index:all. ivy_status(mode=\"progress\") "
        "shows how far it is, and ivy_index(protocol=\"<protocol>\", "
        "action=\"stop\") ends it. A server whose ivy_index lists no action builds "
        "instead: /mcp comes first there. Indexing is rebuild-safe -- a repeated run "
        "replaces the index rather than compounding. Do NOT reach for fast=True "
        "to get past a failure: on a protocol that already has a full-parse 'ast' "
        "index the build is refused outright (status: refused_tier_downgrade, "
        "nothing written), and forcing it past that guard replaces the ast index "
        "with a lexer-tier one."
    ),
}
_DEFAULT_RETRY_ADVICE = (
    "Retry the same tool call once before reporting failure: this tool is "
    "read-only and idempotent, so a single retry is safe."
)

#: The repeat-firing reminder, held under 200 B so a tool failing in a loop
#: costs the model a line rather than a page.
_REMINDER = (
    "[ivy-retry] {short} failed again. The pattern given earlier this session "
    "stands: a specialist ends with its `triage:` hint, or as its procedure says; "
    "only the main conversation asks the user."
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

    # The failure's `error` is the reply's text, which opens with its header.
    reason = parse_rendered_result(data.get("error") or "", tool=short_name).reason
    if reason in REFUSED_CALL_REASONS:
        emit_hook_output(
            "PostToolUseFailure",
            system_message=(
                f"[ivy-retry] no retry suggested for {short_name}: the call was "
                f"refused ({reason}){journal_suffix}"
            ),
        )
        return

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
            "- A refused argument (\"validation error\", \"has no parameter "
            "'<parameter>'\", or a message that opens with \"Invalid "
            "'<argument>'\"): the call itself is wrong. Correct the parameter or "
            "the value it names. Do not repeat the same call: it is refused again.\n"
            "- Every ivy tool failing: the MCP server is down. Route to triage "
            "rather than retrying individual tools.\n"
            "- A tool-specific result (ivy_verify status FAIL, ivy_compile errors "
            "with line numbers): that is a verification finding, NOT a "
            "reliability failure. Handle it in the owning workflow; this "
            "recovery pattern does not apply.\n"
            "\n"
            "If the retry also fails, append a progress event with kind "
            "'mcp_tool_unavailable', the tool name, and reason 'retry_failed'. "
            "A specialist agent cannot ask the user: it ends its run with the hint "
            "'triage: <what the tool said>' in next_dispatch_hint, unless its own "
            "procedure names another ending. The main conversation, and nobody "
            "else, calls AskUserQuestion with exactly three options:\n"
            "1. Retry after repair — dispatch ivy-triage-agent to run the 9-step "
            "health-check runbook; when triage returns, continue at the current "
            "phase.\n"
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
