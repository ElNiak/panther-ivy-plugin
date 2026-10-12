#!/usr/bin/env python3
"""PreToolUse:Agent / SubagentStop hook: journal specialist-agent dispatches.

Replaces the per-skill instructions that asked the model to append
``progress{kind: agent_dispatch_start}`` before every dispatch. Those fired
6 times across a ~2.5 GB session corpus -- it is a request to a language
model, not code, and gets skipped under context pressure. A hook fires
every time. Only the six plugin specialists are recorded:

  * Critics (``g-plan-critic``, ``g-fidelity-critic``, ``g-knowledge-critic``)
    get no ``agent_dispatch_*`` record. Their fan-out is journalled as
    ``gate_dispatched`` instead: by ``posttooluse/gates/run-gate.py`` for
    g0b/g2/g3/g5, and by THIS hook for g0, g7 and g8 on the first critic
    (``_JOURNALLED_GATES``). The aggregated ``gate_verdict`` is
    ``record/return-shape.py``'s. (Until 2026-09-22, hook-review ticket 21, this
    bullet credited ``run-gate.py`` alone and gave ``gate_verdict`` to the
    orchestrator.)
  * Non-plugin agents (``Explore``, ``general-purpose``, another plugin's, the
    Workflow tool's) number in the thousands per corpus and would drown the
    journal.

**It also refuses one kind of dispatch.** A gated specialist (refiner, builder,
reviewer, experimenter: ``GATED_SPECIALISTS``) is denied at PreToolUse while
the home of this session's active workflow holds a gate this session owes a
fan-out, or a gate whose fan-out did not vote SOUND and the user has not yet
answered (``lib.workflow_state.owed_gates``). The orchestrator clears both
before it dispatches; this is the backstop for a turn that did not, and it
writes no start row for a dispatch that does not happen. The deny is decided
here rather than in a hook of its own because hooks on one event run in
parallel: a sibling's deny would still leave this hook's start row behind.
With no active workflow, no session id in the payload, or a journal it cannot
read, nothing is refused.

Event choice: the start event is ``PreToolUse`` on the ``Agent`` tool, NOT
``SubagentStart``. SubagentStart cannot supply the specialist type for an
``Agent(name=..., subagent_type=...)`` dispatch -- its ``agent_type`` field
carries the NAME, and the type is not recoverable from that event at all (see
``lib.hook_utils.agent_identity``'s F3 note). That is why a real
``ivy-refiner-agent`` dispatch used to be logged as "not a plugin specialist".
PreToolUse carries both values in ``tool_input``, so it is the only place the
type is reliably known.

Recording there also populates ``lib.hook_utils.dispatch_registry``, so
``SubagentStop`` can recover the type by name. SubagentStop is kept for the
completion event rather than PostToolUse:Agent because it marks true
completion even for a ``background: true`` agent (``ivy-triage-agent``), whose
Agent tool call returns at dispatch time.

Format-mismatch visibility: a dispatch whose agent identity is neither on the
plugin's roster nor a non-plugin agent carries a one-line
diagnostic on the envelope -- ``push_warning``, so it drains into this run's
``systemMessage`` as ``WARN: <diagnostic> | [ivy-noop] ...`` -- instead of
silently no-opping. **It used to go to stderr, which is the same as nowhere**
(hook-review ticket 28, 2026-09-21): the runtime surfaces a hook's stderr only
on a non-zero exit, and this hook always exits 0, so all three diagnostics
below had never been read by anyone. Two sub-cases:

  * ``unrecorded`` -- a bare value off the roster that is not the Workflow
    tool's type, carried with an ``agent_id``, for which the dispatch registry
    holds no entry. It is the label of a dispatch whose entry is missing, or a
    type nothing was recorded for; the event cannot tell which, so the
    diagnostic says that no entry exists and does not call the value a label.
  * ``unknown`` -- a type that carries the plugin's prefix and is off its
    roster, at dispatch or once the registry gave it back; or, at a stop, a
    bare value with no ``agent_id`` to suggest a name label. The diagnostic
    names the value and which field it came from.

A type of another plugin, or one of Claude Code's own, is neither sub-case. It
is an ordinary dispatch of an agent the plugin owes nothing, known by rule
(``lib.hook_utils.agent_identity.classify_type``) because which such types
exist depends on what a session has installed; it draws no diagnostic.

A dispatch with **neither** field populated at the top level splits in two.
A ``SubagentStop`` that carries an ``agent_id`` and an empty ``agent_type`` is
an ordinary shape of the runtime, not an anomaly: it gets a plain
``[ivy-noop]`` line saying that no type was carried, and returns. What kind of
agent such a stop belongs to is not in the payload, so neither the line nor
this hook says. Warning on all of them would train the reader to skip the
warning.
Anything else -- no identity and no ``agent_id``, on any event -- is the
anomaly, and warns with the payload's top-level keys (never values; a payload
may carry prompt text). That arm matters as much as the others: an identity
that arrives nested (e.g. under ``tool_input``) or under a third spelling
neither hedged field anticipates is, without it, indistinguishable from an
event that legitimately carries no identity -- exactly the silent-absorption
failure mode this hook exists to avoid reproducing. An ``Agent`` call that
names no ``subagent_type`` is not that anomaly: it starts the default agent,
and is filed and classified as that type. Known-excluded categories
(critics, non-plugin agents) stay silent in every case -- flagging every one of
the thousands of Explore/general-purpose dispatches would itself be noise.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (  # noqa: E402
    DEFAULT_AGENT_TYPE,
    GATED_SPECIALISTS,
    AgentIdentity,
    classify_type,
    emit_hook_output,
    emit_noop,
    has_emitted,
    push_warning,
    read_stdin,
    record_dispatch,
    resolve_agent,
    run_hook_main,
)
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.gate_tally import gate_from_description  # noqa: E402
from lib.side_state import GATE_TALLY, side_state  # noqa: E402
from lib.workflow_state import (  # noqa: E402
    WorkflowContext,
    append_journal_event,
    journal_path,
)
from lib.workflow_state.owed_gates import held_gates, owed_gates  # noqa: E402
from lib.workflow_state.schema import (  # noqa: E402
    JournalParserMissingError,
    JournalUnreadableError,
    load_entries,
)

_KIND_FOR_EVENT = {
    "PreToolUse": "agent_dispatch_start",
    "SubagentStop": "agent_dispatch_complete",
}


#: Gates whose dispatch no other hook records. ``posttooluse/gates/`` writes
#: g0b/g2/g3/g5, ``record/workflow-error.py`` writes g4,
#: ``record/g1-blueprint-done.py`` writes g1 and ``record/turn-end.py`` writes
#: g6, each at its trigger (hook-review ticket 33; this said "the orchestrator
#: writes g6" until then, and it never did); these three appeared in no hook
#: at all. G1 and G6 stay out: this set records a gate at its FAN-OUT, and a
#: second writer per gate is what ticket 15's ruling 2 forbids.
_JOURNALLED_GATES = frozenset({"g0", "g7", "g8"})

#: Two spellings of one field, because the block is model-written and nothing
#: validates its shape: the XML form the agent schema implies, and a plain
#: ``artifact: value`` line.
_ARTIFACT_PATTERNS = (
    re.compile(r"""name=['"]artifact['"][^>]*>\s*([^<\n]+)"""),
    re.compile(r"""\bartifact['"]?\s*[:=]\s*['"]?([^'"<>\n]+)"""),
)


def _dispatched_artifact(tool_input: dict) -> str | None:
    """The component a triage critic was pointed at, best-effort.

    G7/G8 differ from every other gate: they are not triggered by a tool
    result carrying a path, so there is nothing to derive an artifact from.
    ``triage-ops/SKILL.md`` requires the dispatcher to pass "the diagnosed
    component as ``artifact``" inside the prompt's ``<dispatch-context>``,
    and that free text is the only place it exists at dispatch time.

    Nothing validates that block and the repository holds no populated
    example, so this reads it tolerantly and returns ``None`` when it cannot.
    It never substitutes the protocol directory: that is the F4 defect, which
    made ``artifact`` meaningless on another gate by always answering the
    same thing. Until journal map ticket 15 (2026-09-21) the unreadable case
    wrote the string ``(component not recorded)`` -- a sentinel in a path
    field is the same class of problem as a heredoc, and 04 ruled the field a
    path or ``null``.

    Args:
        tool_input: The ``Agent`` call's tool input.

    Returns:
        The artifact as written, or ``None``.
    """
    prompt = str(tool_input.get("prompt") or "")
    for pattern in _ARTIFACT_PATTERNS:
        match = pattern.search(prompt)
        if match:
            found = match.group(1).strip().strip("\"'").strip()
            # The agent schema's own line reads name="artifact" required=...
            if found and not found.startswith("required="):
                return found
    return None


def _journal_gate_dispatched(
    gate: str, tool_input: dict, session_id: str | None = None
) -> None:
    """Append ``gate_dispatched`` for a gate no other hook records.

    G0 decides whether an approved plan may execute; G7 and G8 gate a triage
    diagnosis and the repair that follows it. None of the three reached the
    journal, so a reader auditing "was this reviewed?" found nothing at all
    for any of them.

    Args:
        gate: Gate id, one of :data:`_JOURNALLED_GATES`.
        tool_input: The ``Agent`` call's tool input, source of the artifact.
        session_id: The dispatching session. An ``Agent`` dispatch has no file
            artifact, so this is the only event-specific way to reach the right
            protocol; without it the resolution falls through to
            workspace-global ``active_group`` and can file a G0 dispatch against
            a protocol this session is not working in -- while the matching
            ``gate_verdict`` from ``record/return-shape.py`` lands somewhere
            else again, splitting one fan-out across two journals.

    Best-effort throughout: a PreToolUse hook must not fail a dispatch to record
    telemetry about it.
    """
    ctx = WorkflowContext.current(session_id=session_id)
    if ctx is None:
        return
    if gate == "g0":
        plan_file = ""
        try:
            entries = load_entries(Path(journal_path(ctx.protocol_dir)))
            for entry in reversed(entries):
                if entry.get("type") == "plan_approved":
                    plan_file = str((entry.get("payload") or {}).get("plan_file") or "")
                    break
        except JournalParserMissingError:
            # A broken install, not a missing plan file: the crash guard names it.
            raise
        except Exception:
            pass
        trigger = "plan_approved with no paired G0 gate_verdict"
        # The plan is what G0 judges; a `plan_approved` without a `plan_file`
        # leaves the field None rather than a sentinel (journal map ticket 15).
        artifact = plan_file or None
    else:
        trigger = f"{gate.upper()} critic dispatched with no paired gate_verdict"
        artifact = _dispatched_artifact(tool_input)
    appended = append_journal_event(
        ctx.protocol_dir,
        "gate_dispatched",
        {
            "gate": gate,
            "trigger": trigger,
            "artifact": artifact,
        },
        ctx.workflow,
        ctx.phase,
        session_id=session_id,
    )
    if appended:
        emit_hook_output(
            "PreToolUse",
            system_message=(
                f"[ivy-gate] gate_dispatched appended to journal at "
                f"{journal_path(ctx.protocol_dir)}"
            ),
        )
    else:
        emit_noop("PreToolUse", f"{gate} gate_dispatched append rejected")


def _resolve_identity(data: dict, event: str) -> tuple[AgentIdentity, str]:
    """Resolve which plugin agent this event concerns.

    ``PreToolUse`` on the ``Agent`` tool is the only event that carries the
    dispatched ``subagent_type`` when the caller also passed ``name=`` -- see
    the module docstring. It is therefore both the start-event source and the
    place the name is recorded for the later ``SubagentStop`` to recover.

    Args:
        data: The parsed hook stdin payload.
        event: The ``--event`` value this invocation was registered for.

    Returns:
        A ``(identity, note)`` pair. ``note`` is a short suffix for the
        user-facing message, non-empty only when the type had to be recovered
        from the dispatch registry rather than read off the event.
    """
    if event == "PreToolUse":
        tool_input = data.get("tool_input") or {}
        # A call may name no type. It then starts the default agent, so it is
        # filed and classified as that type.
        subagent_type = (
            str(tool_input.get("subagent_type") or "").strip() or DEFAULT_AGENT_TYPE
        )
        name = str(tool_input.get("name") or "").strip()
        record_dispatch(name, subagent_type, data)
        identity = classify_type(subagent_type)
        if identity.kind == "critic":
            # The gate lives in `description` ("G0 critic"). Each return names
            # it again on PostToolUse:Agent, where `record/return-shape.py`
            # counts it (ticket 27, R2) -- and counts only into a tally opened
            # here, so a return with no open tally is never a verdict.
            #
            # Why `[] if v is None else v` is still right (ticket 42, site 4):
            # it keeps a live list, which the 2nd and 3rd critic of a fan-out
            # must do -- a sequential dispatch finds the 1st critic's verdict
            # already recorded. The stale-list hazard (ticket 27, fact 2: a
            # re-fan completing a dead tally with old verdicts) cannot arise
            # any more: the third return deletes the tally under its lock, and
            # `prompt/style.py` discards every tally short of three at the next
            # user prompt (R5), which fires only after every foreground critic
            # has returned (measured, ticket 42 Step 0.2). So a non-empty list
            # here is always this turn's own fan-out. A second fan-out on the
            # same gate in the same turn is what `skills/ivy/SKILL.md` forbids.
            # No open time is recorded: R5 needs no age guard.
            gate = gate_from_description(str(tool_input.get("description") or ""))
            if gate:
                opened = side_state(data).update(
                    GATE_TALLY, lambda v: [] if v is None else v, key=gate
                )
                first_of_fan_out = opened.applied and opened.previous is None
                if first_of_fan_out and gate in _JOURNALLED_GATES:
                    _journal_gate_dispatched(gate, tool_input, payload_session_id(data))
        return identity, ""

    identity = resolve_agent(data)
    if identity.label:
        return identity, f" (type recovered from name {identity.label!r})"
    return identity, ""


def _gate_refusal(ctx: WorkflowContext, agent: str) -> tuple[str, str] | None:
    """Why a gated specialist may not be dispatched on this workflow's protocol yet.

    The orchestrator fans out a gate this session owes before it dispatches a
    specialist on the gate's protocol, and asks the user accept or fix when a
    gate's vote was not SOUND. This is the backstop for a turn that skipped
    either. It reads the journal of the workflow's home, the protocol the
    dispatch would work on, and only the gates of the session the workflow's
    flag is stamped with: the payload's own, which is how ``ctx`` resolved.

    Args:
        ctx: This session's active workflow.
        agent: The dispatched specialist's short name.

    Returns:
        ``(user_line, reason)`` when the dispatch must be refused, else None. An
        unreadable journal refuses nothing and warns.
    """
    session_id = ctx.session_id
    try:
        entries = load_entries(Path(journal_path(ctx.protocol_dir)))
    except JournalUnreadableError as exc:
        push_warning(
            f"[ivy-dispatch] gate read failed ({type(exc).__name__}: {exc}); "
            f"{agent} dispatch allowed"
        )
        return None
    owed = owed_gates(entries, session_id=session_id)
    held = held_gates(entries, session_id=session_id)
    if not owed and not held:
        return None

    protocol = Path(ctx.protocol_dir).name
    clauses = [
        f"{g['gate']} owed since {g['ts']} on {g['artifact']}: fan it out first, three "
        f"g-fidelity-critic on its rubric"
        for g in owed
    ] + [
        f"{g['gate']} held: {str(g['verdict']).upper()} by {g['vote']} ({g['tally']}) on "
        f"{g['artifact']}: read the dissent, say what it means for the model, and ask "
        f"the user accept or fix"
        for g in held
    ]
    reason = (
        f"[ivy-dispatch] {agent} refused: {protocol} has gates not cleared. "
        + "; ".join(clauses)
        + f". Dispatch no specialist on {protocol} until each is cleared; journal the "
        "user's answer to a held gate as a gate_verdict with vote \"user\"."
    )
    summary = ", ".join(
        [f"{g['gate']} owed" for g in owed]
        + [f"{g['gate']} held (accept or fix)" for g in held]
    )
    return f"[ivy-dispatch] refused {agent} on {protocol}: {summary}", reason


_RECOVERY_CARD = """[ivy-dispatch] Specialist dispatch — failure-recovery contract.

Failure modes: timeout | context_exhaustion | partial | malformed | tool_not_found | explicit_error.
Budgets are caller patience, not a wall clock (the Agent tool exposes no timeout): Sonnet-tier 90 s,
Opus-tier 180 s. Monitor your own wait, or run long dispatches in the background.

On failure:
1. Do NOT append agent_dispatch_start / _complete -- this hook writes them for you.
2. DO append progress{kind: "agent_dispatch_failure", agent, reason: <one of the six>} yourself.
   The hook observes only that the agent completed; it cannot classify why one failed.
3. Auto-retry ONCE for timeout / context_exhaustion / partial / malformed. Never auto-retry
   tool_not_found or explicit_error -- those need user input. (ivy-reviewer-agent disables retry on
   context_exhaustion: prefer its partial output to a re-dispatch.)
4. If the retry also fails, or was skipped, AskUserQuestion with exactly three options:
   retry-manually | skip-this-agent | abandon-workflow-phase.
   - skip     -> decision{summary: "Skip agent <name> after dispatch failure", context: <why>}
   - abandon  -> clear the active-workflow flag and append the matching decision: cold start
                 is the intended outcome.

A start with no paired agent_dispatch_complete is normal, not a bug: the ops-skill usually clears the
active workflow before SubagentStop, so the completion event no-ops by design.

Full contract, dispatch-context schema and worked example: .claude/rules/agent-dispatch.md"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--event", required=True, choices=sorted(_KIND_FOR_EVENT))
    args = parser.parse_args()

    data = read_stdin()

    if args.event == "PreToolUse" and data.get("tool_name") != "Agent":
        # The PreToolUse matcher is scoped to Agent, but a broader matcher
        # elsewhere in hooks.json could route another tool here. Recording a
        # dispatch for a Write would corrupt the journal, so bail explicitly.
        emit_noop(args.event, f"not an Agent dispatch ({data.get('tool_name')!r})")
        return 0

    identity, note = _resolve_identity(data, args.event)

    if identity.kind == "specialist":
        # A dispatch can fail whether or not a workflow is active, so the
        # recovery contract rides every PreToolUse exit of this branch.
        card = _RECOVERY_CARD if args.event == "PreToolUse" else None

        # Session-scoped: an `agent_dispatch_start` and its paired `complete`
        # must land in the same journal, and only the session id is stable
        # across the two events -- neither carries a file artifact, and
        # `active_group` can move between them.
        ctx = WorkflowContext.current(session_id=data.get("session_id") or None)
        if ctx is None:
            emit_hook_output(
                args.event,
                system_message="[ivy-noop] no active workflow",
                additional_context=card,
            )
            return 0

        if args.event == "PreToolUse" and identity.short in GATED_SPECIALISTS:
            refusal = _gate_refusal(ctx, identity.short)
            if refusal is not None:
                # No start row: the dispatch does not happen.
                user_line, reason = refusal
                emit_hook_output(args.event, system_message=user_line, deny_reason=reason)
                return 0

        kind = _KIND_FOR_EVENT[args.event]
        appended = append_journal_event(
            ctx.protocol_dir,
            event_type="progress",
            payload={
                "kind": kind,
                "agent": identity.short,
                "workflow": ctx.workflow,
                "phase": ctx.phase,
            },
            workflow=ctx.workflow,
            phase=ctx.phase,
            session_id=payload_session_id(data),
        )
        if not appended:
            # No write happened, so there is no path to cite and the T2
            # template does not apply; push_warning already carries the
            # reason. emit_noop is this codebase's "nothing persisted" form.
            emit_hook_output(
                args.event,
                system_message=(
                    f"[ivy-noop] {identity.short} {kind} journal append rejected"
                ),
                additional_context=card,
            )
            return 0
        emit_hook_output(
            args.event,
            system_message=(
                f"[ivy-dispatch] {identity.short} {kind} appended to journal at "
                f"{journal_path(ctx.protocol_dir)}{note}"
            ),
            additional_context=card,
        )
        return 0

    agent_id = data.get("agent_id") or ""
    if identity.kind == "absent" and args.event == "SubagentStop" and agent_id:
        # An ordinary shape of the runtime, not an anomaly: a stop that carries
        # an `agent_id` and an empty `agent_type`. What kind of agent stopped
        # is not in the payload, so the line says only what the payload shows.
        # A noop line, because a warning on a shape this common stops being
        # read. Returns here, so the "not a plugin specialist" line below
        # never doubles it.
        emit_noop(
            args.event,
            f"SubagentStop of {agent_id[:8]}…: no agent type carried",
        )
        return 0

    if identity.kind == "absent":
        # Neither agent_type nor subagent_type yielded a value, and there is no
        # `agent_id` either (or this is not a stop). This is indistinguishable,
        # from here, between "this event legitimately carries no identity" and
        # "the identity is nested or spelled a third way neither hedged field
        # catches" -- the exact failure mode this hook exists to avoid
        # reproducing silently. Naming the top-level payload keys turns that
        # ambiguity into something the first real dispatch answers for itself.
        # Keys only, never values -- a payload may carry prompt text.
        push_warning(
            f"[ivy-dispatch] no agent identity on {args.event}; "
            f"payload keys: {sorted(data.keys())}"
        )
    elif identity.kind == "unrecorded":
        # Reached on SubagentStop when the dispatch registry holds no entry
        # for the value: the label of a dispatch whose entry is missing, or a
        # type nothing was recorded for. The stop cannot tell which, so the
        # line says that no entry exists and states the rest as a condition.
        push_warning(
            "[ivy-dispatch] no dispatch-registry entry for "
            f"{identity.field}={identity.raw!r}; if it was a specialist "
            "dispatched by name, it ran without its contract"
        )
    elif identity.kind == "unknown":
        push_warning(
            f"[ivy-dispatch] unrecognized {identity.field}={identity.raw!r} "
            "(not on the plugin's roster)"
        )
    # critic, non-plugin: silent by design -- see module docstring.

    if has_emitted():
        # A critic dispatch that opened a gate tally has already emitted
        # `[ivy-gate] gate_dispatched ...` from `_journal_gate_dispatched`, via
        # `_resolve_identity`. Emitting the no-op as well put two envelopes on
        # one stdout stream, which the runtime parser does not expect.
        return 0

    emit_noop(args.event, f"not a plugin specialist ({identity.raw or 'unknown'})")
    return 0


def _event_from_argv() -> str:
    """Resolve the registered event for the crash guard, before argparse runs.

    The guard installs around ``main()``, so argparse has not parsed ``--event``
    yet. Validated against ``_KIND_FOR_EVENT`` so a malformed argv cannot hand
    ``emit_hook_output`` a bad event name from inside the guard; ``PreToolUse``
    is the fallback because it is the registration that carries the dispatch
    card, and it accepts a hookSpecificOutput envelope.
    """
    argv = sys.argv
    for i, arg in enumerate(argv):
        if arg == "--event" and i + 1 < len(argv) and argv[i + 1] in _KIND_FOR_EVENT:
            return argv[i + 1]
        if arg.startswith("--event=") and arg[8:] in _KIND_FOR_EVENT:
            return arg[8:]
    return "PreToolUse"


if __name__ == "__main__":
    run_hook_main(_event_from_argv, main)
