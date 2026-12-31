#!/usr/bin/env python3
"""PreToolUse:Agent / SubagentStart / SubagentStop hook: journal and name specialists.

Replaces the per-skill instructions that asked the model to append
``progress{kind: agent_dispatch_start}`` before every dispatch. Those fired
6 times across a ~2.5 GB session corpus -- it is a request to a language
model, not code, and gets skipped under context pressure. A hook fires
every time. What it records is a stated subset: the dispatch of one of the
six plugin specialists, inside a workflow this session owns. A journal
belongs to a workflow's home, so a dispatch with no such workflow has none to
go into; its line names the agent and says nothing was journalled. Nothing
else is recorded:

  * Critics (``g-plan-critic``, ``g-fidelity-critic``, ``g-knowledge-critic``)
    get no ``agent_dispatch_*`` record. Their fan-out is journalled as
    ``gate_dispatched`` instead: by ``posttooluse/gates/run-gate.py`` for
    g0b/g2/g3/g5, by ``record/phase-gates.py`` for g1, g7 and g8, and by THIS
    hook for g0 on the first critic (``_JOURNALLED_GATES``). The aggregated
    ``gate_verdict`` is ``record/return-shape.py``'s. (Until 2026-09-22,
    hook-review ticket 21, this bullet credited ``run-gate.py`` alone and gave
    ``gate_verdict`` to the orchestrator.) For every gate but G0, whose ``gate_dispatched`` row exists
    before the fan-out opens, the first critic binds the gate's tally to that
    row (``lib.workflow_state.owed_gates.bind_dispatch``: the ``event_id`` the
    ``description`` names, else this session's one unpaired dispatch of the
    gate across every home), so the vote files in that row's home.
  * Non-plugin agents (``Explore``, ``general-purpose``, another plugin's, the
    Workflow tool's) number in the thousands per corpus and would drown the
    journal.

**It also refuses one kind of dispatch.** A gated specialist (refiner, builder,
reviewer, experimenter: ``GATED_SPECIALISTS``) is denied at PreToolUse while
the home of this session's active workflow holds a gate this session owes a
fan-out, or a gate whose fan-out did not vote SOUND and the user has not yet
answered (``lib.workflow_state.owed_gates``, ``REFUSING_GATES``: G7 and G8 judge
triage's own work and refuse nothing). An owed G5 refuses nothing while a GAP
ticket of G5 keeps its critics back, because the repair that ticket waits for
comes first. The orchestrator clears the owed gates and the held ones
before it dispatches; this is the backstop for a turn that did not, and it
writes no start row for a dispatch that does not happen. The deny is decided
here rather than in a hook of its own because hooks on one event run in
parallel: a sibling's deny would still leave this hook's start row behind.
With no active workflow, no session id in the payload, or a journal it cannot
read, nothing is refused.

**And it refuses a gate's next run on a file while that gate's GAP tickets on it
stand.** A critic dispatched for G1-G5 is denied while a GAP ticket of that gate,
neither closed nor deferred, was opened by a vote on the file the critic would
judge (``lib.workflow_state.owed_gates.gap_blocked_gates``): a re-run must not
vote SOUND over a finding nobody settled. The file and the home are those of the
``gate_dispatched`` row its tally binds to, so the deny holds after the
specialist has cleared its flag. With no such row the home is that of this
session's workflow, and any standing ticket of the gate refuses the critic, as
one always does for G5 and for a row that names no file. The deny comes before
the critic's tally opens, so a refused fan-out leaves no tally and no
``gate_dispatched`` behind. The tickets refuse no specialist: the user's "fix"
still sends the repairer.

**It keeps the status bar's specialist**, inside a workflow or not: the ``specialist`` Session section of this session's statusline file, whose
transforms are ``lib.statusline_cache.specialist``. A specialist's dispatch names it there, after
the refusals above, so a dispatch this hook denies names nothing. Its SubagentStart, the one event
that carries both the agent's id and its type or label, adds that id to the running list, and the
SubagentStop carrying the same id removes it, whatever type the stop carries; a stop whose id is
not running writes nothing, a second stop of one agent included. Each write rides the event's
line as ``specialist: <now> (was: <before>) recorded to <path>``, from the library's outcome, and a
line that wrote is an ``[ivy-dispatch]`` line. The journal is not involved: a dispatch outside a
workflow is named on the bar all the same.

Event choice: the start event is ``PreToolUse`` on the ``Agent`` tool, NOT
``SubagentStart``. SubagentStart cannot supply the specialist type for an
``Agent(name=..., subagent_type=...)`` dispatch -- its ``agent_type`` field
carries the NAME, and the type is not recoverable from that event at all (see
``lib.hook_utils.agent_identity``'s F3 note). That is why a real
``ivy-refiner-agent`` dispatch used to be logged as "not a plugin specialist".
PreToolUse carries both values in ``tool_input``, so it is the only place the
type is reliably known.

Recording there also populates ``lib.hook_utils.dispatch_registry``, so
``SubagentStop`` can recover the type by name. The stop writes no row: the
journal records a specialist at its dispatch only. SubagentStop stays
registered, rather than PostToolUse:Agent, for the line naming the specialist
that returned and for the identity diagnostics below, because it marks the
true end even for a ``background: true`` agent (``ivy-triage-agent``), whose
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

The PreToolUse registration's ``Agent`` matcher names a tool the runtime
defines, and no file lists the runtime's tool names, so no test can check
that name against a source. ``tests/test_parity_guard.py`` checks the
registration itself instead.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (  # noqa: E402
    GATED_SPECIALISTS,
    AgentIdentity,
    called_agent_type,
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
from lib.gate_tally import (  # noqa: E402
    BINDABLE_GATES,
    critic_number_from_description,
    dispatch_id_from_description,
    gate_from_description,
    is_complete,
    opened_tally,
    tally_dispatch,
    tally_entries,
)
from lib.orchestrator_entry import CLASSIFICATION_DENY_REASON, classification_pass  # noqa: E402
from lib.side_state import CLASSIFICATION_OWED, GATE_TALLY, side_state  # noqa: E402
from lib.statusline_cache import UNCHANGED, Statusline  # noqa: E402
from lib.statusline_cache import specialist as specialist_entry  # noqa: E402
from lib.workflow_state import (  # noqa: E402
    WorkflowContext,
    append_journal_event,
    journal_path,
)
from lib.workflow_state.context import home_label, journal_destination  # noqa: E402
from lib.workflow_state.owed_gates import (  # noqa: E402
    GAP_GATES,
    REFUSING_GATES,
    bind_dispatch,
    gap_blocked_gates,
    held_gates,
    owed_gates,
)
from lib.workflow_state.schema import (  # noqa: E402
    JournalParserMissingError,
    JournalUnreadableError,
    load_entries,
    readable_rows,
)

#: The events this hook is registered on. Only the dispatch writes a journal
#: row; the stop names the agent that returned. The start and the stop keep the
#: status bar's running list, matched by the agent's id, which only they carry.
_EVENTS = ("PreToolUse", "SubagentStart", "SubagentStop")


#: Gates whose dispatch no other hook records. ``posttooluse/gates/`` writes
#: g0b/g2/g3/g5, ``record/workflow-error.py`` writes g4,
#: ``record/phase-gates.py`` writes g1, g7 and g8 and ``record/turn-end.py`` writes
#: g6, each at its trigger (hook-review ticket 33; this said "the orchestrator
#: writes g6" until then, and it never did). They stay out: this set records a
#: gate at its FAN-OUT, and a second writer per gate is what ticket 15's ruling 2
#: forbids.
_JOURNALLED_GATES = frozenset({"g0"})


def _joins_round(
    tally: object, call: str, number: int | None, answers: str | None
) -> bool:
    """Whether a critic's dispatch belongs to the open round of its gate.

    A round is three critics, each dispatched once. A round that was abandoned can
    still be open: only a prompt of the user discards it, which a notice that Claude
    Code delivers as a prompt is not, and not while a critic of it seems to run in the
    background. So the dispatch joins only where nothing says that a new round begins,
    and it starts one from an empty tally when

    * the open tally names no dispatch, so nobody can say whose its votes are;
    * three critics were dispatched in it, or one with this critic's number;
    * it answers another dispatch row;
    * a prompt came since the round began, or a vote is in, and nothing shows that this
      critic goes on with it: its number does not follow those dispatched, or it or
      one of them has none.

    The limits. A critic whose number does follow joins, also when it is the first
    of a new fan-out that is sent in another order than 1, 2, 3 or numbered on from
    the old one: critic 3, over an abandoned round in which critics 1 and 2 voted,
    closes that round. Critics without a number close a gate only when all three are
    dispatched before one returns and before a prompt comes. And a round with a
    dispatch but no vote is joined, so a fan-out sent over a critic that never
    returned can leave the gate owed. The hooks of one message can also run in another
    order than it was sent in: over a round of critics 1 and 2, the new critic 3 can
    join that round before critic 1 opens the next, and the gate stays owed too.

    Args:
        tally: The gate's open tally, or None.
        call: The dispatch's ``tool_use_id``.
        number: The critic's number in its description, or None.
        answers: The ``event_id`` of the dispatch row it answers, or None.

    Returns:
        False when the dispatch starts a new round.
    """
    dispatched = tally.get("dispatched") if isinstance(tally, dict) else None
    if not dispatched:
        return False
    if call in dispatched:
        # The same call again, as when two copies of the plugin are loaded.
        return True
    if is_complete(list(dispatched)):
        return False
    bound, _ = tally_dispatch(tally)
    if bound and answers and answers != bound.get("event_id"):
        return False
    earlier = list(dispatched.values())
    if number is not None and number in earlier:
        return False
    # The hooks of one message can run in any order, so a lower number still joins while
    # no vote is in. A critic that returns before the hook of one with a lower number
    # ran loses its round to it: the gate then stays owed.
    untouched = not (tally.get("after_notice") or tally_entries(tally))
    numbered = number is not None and None not in earlier
    return untouched or (numbered and number > max(earlier))


def _dropped_round(gate: str, previous: object) -> str:
    """The clause that names the open round a new one replaced, or ``""``."""
    if previous is None:
        return ""
    returned = len(tally_entries(previous))
    return f"; the open {gate.upper()} round ({returned} of 3 returned) is dropped"


def _journal_gate_dispatched(
    gate: str, session_id: str | None = None, dropped: str = ""
) -> None:
    """Append ``gate_dispatched`` for a gate no other hook records.

    G0 decides whether an approved plan may execute. Its dispatch did not reach
    the journal, so a reader auditing "was this reviewed?" found nothing at all.

    Args:
        gate: Gate id, one of :data:`_JOURNALLED_GATES`.
        session_id: The dispatching session. An ``Agent`` dispatch has no file
            artifact, so this is the only event-specific way to reach the right
            protocol; without it the resolution falls through to
            workspace-global ``active_group`` and can file a G0 dispatch against
            a protocol this session is not working in -- while the matching
            ``gate_verdict`` from ``record/return-shape.py`` lands somewhere
            else again, splitting one fan-out across two journals.
        dropped: The clause of :func:`_dropped_round`, for the line.

    Best-effort throughout: a PreToolUse hook must not fail a dispatch to record
    telemetry about it.
    """
    ctx = WorkflowContext.current(session_id=session_id)
    if ctx is None:
        if dropped:
            why = "gate_dispatched not journalled (no active workflow)"
            emit_noop("PreToolUse", f"{gate} {why}{dropped}")
        return
    plan_file = ""
    try:
        entries = readable_rows(load_entries(Path(journal_path(ctx.protocol_dir))))
        for entry in reversed(entries):
            # An empty payload names no plan, and hides no row before it.
            if entry.get("type") == "plan_approved" and entry["payload"]:
                plan_file = str(entry["payload"].get("plan_file") or "")
                break
    except JournalParserMissingError:
        # A broken install, not a missing plan file: the crash guard names it.
        raise
    except Exception as exc:
        # Any other failure keeps the row: the dispatch is still recorded,
        # with no plan file. The warning is what tells a failed read apart
        # from a plan that names none, which reads the same in the row.
        push_warning(
            "[ivy-dispatch] _journal_gate_dispatched: the last plan_approved row "
            f"was not read ({type(exc).__name__}: {exc}); "
            "gate_dispatched g0 written with no plan file"
        )
    trigger = "plan_approved with no paired G0 gate_verdict"
    # The plan is what G0 judges; a `plan_approved` without a `plan_file`
    # leaves the field None rather than a sentinel (journal map ticket 15).
    artifact = plan_file or None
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
                f"{journal_path(ctx.protocol_dir)}{dropped}"
            ),
        )
    else:
        emit_noop("PreToolUse", f"{gate} gate_dispatched append rejected{dropped}")


def _emit_binding(gate: str, opened, first: bool, session_id: str | None) -> None:
    """Say what the opening of a binding gate's tally recorded, or why nothing.

    Args:
        gate: The gate, such as ``"g4"``.
        opened: The ``Change`` the slot's update returned.
        first: Whether this critic's dispatch opened the round.
        session_id: The payload's session id.
    """
    label = gate.upper()
    if not opened.applied:
        why = "the hook input names no session" if not session_id else "the store refused the write"
        emit_noop("PreToolUse", f"{label} tally binding not recorded ({why})")
        return
    dispatch, unbound = tally_dispatch(opened.current)
    if not first:
        held = (
            f"bound to dispatch {dispatch.get('event_id')} in {dispatch.get('home')}"
            if dispatch
            else f"no dispatch row bound: {unbound}"
        )
        emit_noop("PreToolUse", f"{label} tally already open ({held})")
        return
    if dispatch:
        line = (
            f"[ivy-gate] recorded 1 tally binding (dispatch {dispatch.get('event_id')} "
            f"in {dispatch.get('home')}) to side-state slot GATE_TALLY"
        )
    else:
        line = (
            f"[ivy-gate] recorded 1 unbound {label} tally to side-state slot GATE_TALLY "
            f"(no dispatch row bound: {unbound}); its vote will write no record"
        )
    line += _dropped_round(gate, opened.previous)
    emit_hook_output("PreToolUse", system_message=line)


def _record_specialist(
    data: dict,
    transform: Callable[[object], dict],
    skip_if: Callable[[object], bool],
    *,
    quiet_when_unchanged: bool = False,
) -> tuple[str, bool]:
    """Write the status bar's ``specialist`` entry and say what happened, for the event's line.

    Args:
        data: The parsed hook stdin payload; its session is the file's.
        transform: Handed the entry's current value under the file's lock; returns the value to
            write (``lib.statusline_cache.specialist``).
        skip_if: Handed the same value under the lock; True writes nothing.
        quiet_when_unchanged: Say nothing when ``skip_if`` held.

    Returns:
        ``(clause, written)``: ``"; specialist: <now> (was: <before>) recorded to <path>"`` with
        the rebuild clause when the write landed, ``"; specialist unchanged (<value>)"`` (or
        ``""`` when quiet) when ``skip_if`` held, or ``"; specialist not recorded (<reason>)"``.
    """
    session_id = payload_session_id(data)
    if not session_id:
        return "; specialist not recorded (the hook input names no session)", False
    outcome = Statusline(session_id).write(
        {specialist_entry.SECTION: transform}, skip_if=skip_if
    )
    prior = outcome.prior(specialist_entry.SECTION)
    before = specialist_entry.describe(prior)
    if outcome.written:
        now = specialist_entry.describe(transform(prior))
        return (
            f"; specialist: {now} (was: {before}) recorded to {outcome.path}"
            f"{outcome.rebuild_clause}",
            True,
        )
    if outcome.reason == UNCHANGED:
        return (
            "" if quiet_when_unchanged else f"; specialist unchanged ({before})"
        ), False
    return f"; specialist not recorded ({outcome.reason})", False


def _record_stop(data: dict) -> tuple[str, bool]:
    """Remove a stopped agent from the bar's running list, matched by its id alone.

    A stop whose id is not running writes nothing and adds nothing to the line: every agent's
    stop reaches this hook, and a second stop of one agent finds its id gone. The read first
    keeps such a stop off the file's lock; the write re-checks under it.

    Args:
        data: The parsed SubagentStop payload.

    Returns:
        ``(clause, written)`` as :func:`_record_specialist` gives them, or ``("", False)``.
    """
    agent_id = str(data.get("agent_id") or "")
    session_id = payload_session_id(data)
    if not agent_id or not session_id:
        return "", False
    current = Statusline(session_id).read(specialist_entry.SECTION)
    if not specialist_entry.is_running(current, agent_id):
        return "", False
    # Quiet when another run removed the id between the read and the lock.
    return _record_specialist(
        data,
        lambda cur: specialist_entry.stopped(cur, agent_id),
        lambda cur: not specialist_entry.is_running(cur, agent_id),
        quiet_when_unchanged=True,
    )


def _emit(event: str, text: str, written: bool, additional_context: str = "") -> None:
    """Emit an event's line: ``[ivy-dispatch]`` when it records a write, ``[ivy-noop]`` otherwise.

    Args:
        event: The registered event.
        text: The line after its prefix.
        written: Whether the line records a write.
        additional_context: The model's text the line carries, if any.
    """
    if written:
        emit_hook_output(
            event,
            system_message=f"[ivy-dispatch] {text}",
            additional_context=additional_context or None,
        )
    elif additional_context:
        emit_hook_output(
            event,
            system_message=f"[ivy-noop] {text}",
            additional_context=additional_context,
        )
    else:
        emit_noop(event, text)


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
        subagent_type = called_agent_type(tool_input)
        name = str(tool_input.get("name") or "").strip()
        record_dispatch(name, subagent_type, data)
        identity = classify_type(subagent_type)
        if identity.kind == "critic":
            # The gate lives in `description` ("G0 critic 1"). Each return names
            # it again on PostToolUse:Agent, where `record/return-shape.py`
            # counts it (ticket 27, R2), or keeps the launch of a critic in the
            # background, whose stop it counts -- and counts only into a tally
            # opened here, so a return with no open tally is never a verdict.
            #
            # The 2nd and 3rd critic of a fan-out must keep the live tally
            # (ticket 42, site 4): a sequential dispatch finds the 1st critic's
            # verdict already recorded. The third return deletes the tally under
            # its lock, and `prompt/style.py` discards one short of three at a
            # prompt of the user (R5), but not at a delivered notice, nor while
            # one of its critics seems to run in the background. So the
            # tally found here can be a dead one, which a re-fan must not
            # complete with old verdicts (ticket 27, fact 2): `_joins_round`
            # tells the two apart. The tally keeps the `tool_use_id` of each
            # dispatch, and a return is counted only when it carries one of them.
            #
            # A gate whose dispatch row exists before its fan-out opens binds
            # the tally to that row here, so every record of the vote files in
            # that row's home: the binding is computed before the locked update
            # and only the critic that opens the round writes it.
            description = str(tool_input.get("description") or "")
            gate = gate_from_description(description)
            if gate:
                session_id = payload_session_id(data)
                answers = None
                if gate in BINDABLE_GATES:
                    answers = dispatch_id_from_description(description)
                    bound = bind_dispatch(gate, session_id, answers)
                    if isinstance(bound, dict):
                        answers = bound["event_id"]
                    opening = (
                        opened_tally(bound, None)
                        if isinstance(bound, dict)
                        else opened_tally(None, bound)
                    )
                else:
                    opening = opened_tally(None, None)
                call = str(data.get("tool_use_id") or "")
                now = datetime.now(timezone.utc).isoformat()
                number = critic_number_from_description(description)

                def _record(previous):
                    joins = _joins_round(previous, call, number, answers)
                    tally = previous if joins else opening
                    dispatched = {**tally.get("dispatched", {}), call: number}
                    return {**tally, "dispatched": dispatched, "dispatched_at": now}

                opened = side_state(data).update(GATE_TALLY, _record, key=gate)
                first_of_fan_out = opened.applied and not _joins_round(
                    opened.previous, call, number, answers
                )
                if first_of_fan_out and gate in _JOURNALLED_GATES:
                    dropped = _dropped_round(gate, opened.previous)
                    _journal_gate_dispatched(gate, session_id, dropped)
                elif gate in BINDABLE_GATES:
                    _emit_binding(gate, opened, first_of_fan_out, session_id)
        return identity, ""

    identity = resolve_agent(data)
    if identity.label:
        return identity, f" (type recovered from name {identity.label!r})"
    return identity, ""


def _classification_refusal(data: dict) -> tuple[str, str] | None:
    """Hold a plugin specialist's or critic's dispatch until this prose turn's row exists.

    Workflow Navigation Landing 39 (37's R2): a prose turn writes its classification row before
    any plugin agent dispatch, as before any other ivy-tools call, and
    ``pretooluse/orchestrator-entry.py`` holds those. Read from the call alone, before every write
    this hook makes, so a held fan-out opens no tally and registers no dispatch. A subagent's
    dispatch, plan mode, a turn that owes no row and a payload naming no session pass, and so does
    every dispatch while this session certainly has no ivy-tools server running, the triage agent's
    among them: only that server can write the row.

    Args:
        data: The PreToolUse payload of an ``Agent`` call.

    Returns:
        ``(user line, deny reason)``, or None when the dispatch is not held.
    """
    tool_input = data.get("tool_input") or {}
    identity = classify_type(called_agent_type(tool_input if isinstance(tool_input, dict) else {}))
    if identity.kind not in ("specialist", "critic") or "agent_id" in data:
        return None
    if payload_session_id(data) is None:
        return None
    owed = side_state(data).read(CLASSIFICATION_OWED) is not None
    if classification_pass("Agent", data, owed) is not None:
        return None
    return (
        f"[ivy-dispatch] denied {identity.short}: this prose turn's classification row is not "
        "written yet",
        CLASSIFICATION_DENY_REASON,
    )


def _file_name(row: dict) -> str:
    """The judged file's name for the user's line, or what the row says instead."""
    return Path(row["artifact"]).name if row["artifact"] else "no named file"


def _gate_refusal(ctx: WorkflowContext, agent: str) -> tuple[str, str] | None:
    """Why a gated specialist may not be dispatched on this workflow's protocol yet.

    The orchestrator fans out a gate this session owes before it dispatches a
    specialist on the gate's protocol, and asks the user accept or fix when a
    gate's vote was not SOUND. This is the backstop for a turn that skipped
    either. It reads the journal of the workflow's home, the protocol the
    dispatch would work on, and only the gates of the session the workflow's
    flag is stamped with: the payload's own, which is how ``ctx`` resolved. G7
    and G8 judge triage's own work and refuse nothing.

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
    owed = owed_gates(entries, session_id=session_id, gates=REFUSING_GATES)
    held = held_gates(entries, session_id=session_id)
    if any(g["gate"] == "g5" for g in owed):
        # A GAP ticket refuses G5's critics on every run, so an older run's review
        # cannot come before the repair that ticket waits for.
        try:
            tickets = gap_blocked_gates(ctx.protocol_dir).by_gate.get("g5")
        except OSError:
            tickets = None
        if tickets:
            owed = [g for g in owed if g["gate"] != "g5"]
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
        [f"{g['gate']} owed on {_file_name(g)}" for g in owed]
        + [f"{g['gate']} held on {_file_name(g)} (accept or fix)" for g in held]
    )
    return f"[ivy-dispatch] refused {agent} on {protocol}: {summary}", reason


def _gap_refusal(data: dict) -> tuple[str, str] | None:
    """Why a gate's critic may not run yet: GAP tickets of that gate on its file stand.

    A G1-G5 UNSOUND opens one GAP work ticket per finding. Until each is closed
    or the user has deferred it, the gate's next fan-out on the file that vote
    judged is refused, so a re-run cannot vote SOUND over a finding nobody
    settled. The file this critic would judge, and the home whose tickets are
    read, are those of the dispatch row its tally binds to. With no such row, the
    home is that of this session's workflow and every ticket of the gate counts.

    Args:
        data: The PreToolUse payload of an ``Agent`` call.

    Returns:
        ``(user_line, reason)`` when the dispatch is a critic of a gate whose GAP
        tickets stand on its file, else None. A ticket file it cannot read, one
        whose citations have the wrong shape, or one naming no gate, refuses
        nothing and is named in a warning. A tickets folder it cannot list leaves
        the home's tickets not read: nothing is refused, and a warning says so and
        names the folder.
    """
    tool_input = data.get("tool_input") or {}
    subagent_type = called_agent_type(tool_input)
    if classify_type(subagent_type).kind != "critic":
        return None
    description = str(tool_input.get("description") or "")
    gate = gate_from_description(description)
    if gate not in GAP_GATES:
        return None
    session_id = payload_session_id(data)
    if session_id is None:
        return None
    bound = bind_dispatch(gate, session_id, dispatch_id_from_description(description))
    if isinstance(bound, dict):
        protocol_dir = journal_destination(protocol=bound["home"])
        artifact, unknown = bound["artifact"], "its dispatch row names none"
    else:
        ctx = WorkflowContext.current(session_id=session_id)
        protocol_dir = ctx.protocol_dir if ctx is not None else None
        artifact, unknown = None, bound
    if protocol_dir is None:
        return None
    home = home_label(protocol_dir)
    try:
        found = gap_blocked_gates(protocol_dir)
    except OSError as exc:
        push_warning(
            f"[ivy-dispatch] GAP tickets of {home} not read "
            f"({type(exc).__name__}: {exc}); {gate} critic allowed, though a ticket may "
            "still block it"
        )
        return None
    if found.unreadable:
        push_warning(
            f"[ivy-dispatch] {len(found.unreadable)} ticket file(s) unreadable, read as "
            f"blocking no gate: {', '.join(found.unreadable)}"
        )
    if found.unattributed:
        push_warning(
            f"[ivy-dispatch] {len(found.unattributed)} GAP ticket(s) name no gate, read as "
            f"blocking none: {', '.join(found.unattributed)}"
        )
    ids = found.blocking(gate, artifact)
    if not ids:
        return None

    listed = ", ".join(ids)
    first = ids[0]
    # The file is named only when every one of these tickets waits on it alone.
    only_there = artifact and all(t in found.judged for t in ids)
    on_file = f" on {found.judged[first]}" if only_there else ""
    every = (
        f"The file this critic would judge is not known ({unknown}), so every {gate} ticket "
        "counts. "
        if not artifact and any(t in found.judged for t in ids)
        else ""
    )
    user_line = (
        f"[ivy-dispatch] refused {gate} re-run on {home}: {len(ids)} open GAP ticket(s) "
        f"({listed}){on_file}"
    )
    reason = "\n".join(
        [
            f"[ivy-dispatch] {gate} critic refused: {home} holds {len(ids)} GAP ticket(s) "
            f"an UNSOUND {gate} vote{on_file} opened, neither closed nor deferred: {listed}. "
            f"{every}The gate does not run again{on_file} until each is cleared, in one of two ways.",
            "If the repair fixed its finding, claim it and close it done:",
            f'  ivy_workflow_state(action="record", act="claim", protocol="{home}", '
            f'state={{"ticket_id": "{first}"}})',
            f'  ivy_workflow_state(action="record", act="close", protocol="{home}", '
            f'state={{"ticket_id": "{first}", "word": "done", "detail": "<what fixed it>"}})',
            "If it stays unfixed, ask the user whether to defer it. Only the user defers; "
            "on their answer, write:",
            f'  ivy_workflow_state(action="record", act="defer", protocol="{home}", '
            f'state={{"ticket_id": "{first}", "by": "user", '
            '"record_id": "<the id of the question record holding the answer>"})',
            f"Use each ticket's own id. When none is left, fan the {gate} critics out again.",
        ]
    )
    return user_line, reason


_RECOVERY_CARD = """[ivy-dispatch] Specialist dispatch — failure-recovery contract.

Failure modes: timeout | context_exhaustion | partial | malformed | tool_not_found | explicit_error.
Budgets are caller patience, not a wall clock (the Agent tool exposes no timeout): Sonnet-tier 90 s,
Opus-tier 180 s. Monitor your own wait, or run long dispatches in the background.

On failure:
1. This hook appends agent_dispatch_start at a specialist's dispatch; append none yourself.
2. DO append progress{kind: "agent_dispatch_failure", agent, reason: <one of the six>} yourself.
   The hook cannot classify why an agent failed.
3. Auto-retry ONCE for timeout / context_exhaustion / partial / malformed. Never auto-retry
   tool_not_found or explicit_error -- those need user input. (ivy-reviewer-agent disables retry on
   context_exhaustion: prefer its partial output to a re-dispatch.)
4. If the retry also fails, or was skipped, AskUserQuestion with exactly three options:
   retry-manually | skip-this-agent | abandon-workflow-phase.
   - skip     -> progress{kind: "escalation", summary: "Skip agent <name> after dispatch failure",
                 context: <why>}
   - abandon  -> clear the active-workflow flag and append the matching progress{kind:
                 "escalation"}: cold start is the intended outcome.

Full contract, dispatch-context schema and worked example: .claude/rules/agent-dispatch.md"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--event", required=True, choices=_EVENTS)
    args = parser.parse_args()

    data = read_stdin()

    if args.event == "PreToolUse" and data.get("tool_name") != "Agent":
        # The PreToolUse matcher is scoped to Agent, but a broader matcher
        # elsewhere in hooks.json could route another tool here. Recording a
        # dispatch for a Write would corrupt the journal, so bail explicitly.
        emit_noop(args.event, f"not an Agent dispatch ({data.get('tool_name')!r})")
        return 0

    if args.event == "PreToolUse":
        # Before `_resolve_identity`, which opens a critic's tally: a refused
        # fan-out must leave no tally for its next run to inherit.
        owed = _classification_refusal(data)
        if owed is not None:
            user_line, reason = owed
            emit_hook_output(args.event, system_message=user_line, deny_reason=reason)
            return 0
        gap = _gap_refusal(data)
        if gap is not None:
            user_line, reason = gap
            emit_hook_output(args.event, system_message=user_line, deny_reason=reason)
            return 0

    identity, note = _resolve_identity(data, args.event)

    if args.event == "SubagentStart":
        # Only the bar's running list is kept here; the identity diagnostics
        # stay with the stop, and the contract injection names an unknown
        # plugin agent at this same event.
        if identity.kind != "specialist":
            emit_noop(
                args.event,
                f"{identity.raw or 'unknown'} started: not a plugin specialist",
            )
            return 0
        agent_id = str(data.get("agent_id") or "")
        if not agent_id:
            clause, written = (
                "; specialist not recorded (the start carries no agent id)",
                False,
            )
        else:
            clause, written = _record_specialist(
                data,
                lambda cur: specialist_entry.started(cur, agent_id, identity.short),
                lambda cur: specialist_entry.is_running(cur, agent_id),
            )
        _emit(args.event, f"{identity.short} started{note}{clause}", written)
        return 0

    # Every stop is matched by its id against the bar's running list, whatever
    # type it carries; a stop whose id is not running adds nothing.
    stop_clause, stop_written = (
        _record_stop(data) if args.event == "SubagentStop" else ("", False)
    )

    if identity.kind == "specialist":
        if args.event == "SubagentStop":
            # The journal records a specialist at its dispatch only. A row
            # here could be written only while a workflow was still active at
            # the stop, which an ops-skill's own terminal clear usually
            # prevents, and nothing read it; so the stop reads no workflow.
            _emit(
                args.event,
                f"{identity.short} returned{note}; the journal records a "
                f"specialist at its dispatch only{stop_clause}",
                stop_written,
            )
            return 0

        # A dispatch can fail whether or not a workflow is active, so the
        # recovery contract rides every exit of this branch.
        card = _RECOVERY_CARD

        # Session-scoped: the row goes to the home of the workflow this
        # session owns, found by the session id alone -- a dispatch carries
        # no file artifact, and `active_group` is workspace-wide.
        ctx = WorkflowContext.current(session_id=data.get("session_id") or None)

        def _name_on_the_bar() -> tuple[str, bool]:
            # After every refusal: a dispatch this hook denies names nothing.
            return _record_specialist(
                data,
                lambda cur: specialist_entry.dispatched(cur, identity.short),
                lambda cur: specialist_entry.dispatched(cur, identity.short) == cur,
            )

        if ctx is None:
            clause, written = _name_on_the_bar()
            _emit(
                args.event,
                f"{identity.short} dispatched outside a workflow; nothing journalled{clause}",
                written,
                additional_context=card,
            )
            return 0

        if identity.short in GATED_SPECIALISTS:
            refusal = _gate_refusal(ctx, identity.short)
            if refusal is not None:
                # No start row: the dispatch does not happen.
                user_line, reason = refusal
                emit_hook_output(args.event, system_message=user_line, deny_reason=reason)
                return 0

        clause, written = _name_on_the_bar()
        kind = "agent_dispatch_start"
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
            # No row was appended, so there is no journal path to cite and the
            # T2 template does not apply; push_warning already carries the
            # reason. The line is a no-op unless the bar's entry was written.
            _emit(
                args.event,
                f"{identity.short} {kind} journal append rejected{clause}",
                written,
                additional_context=card,
            )
            return 0
        emit_hook_output(
            args.event,
            system_message=(
                f"[ivy-dispatch] {identity.short} {kind} appended to journal at "
                f"{journal_path(ctx.protocol_dir)}{note}{clause}"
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
        _emit(
            args.event,
            f"SubagentStop of {agent_id[:8]}…: no agent type carried{stop_clause}",
            stop_written,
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

    _emit(
        args.event,
        f"not a plugin specialist ({identity.raw or 'unknown'}){stop_clause}",
        stop_written,
    )
    return 0


def _event_from_argv() -> str:
    """Resolve the registered event for the crash guard, before argparse runs.

    The guard installs around ``main()``, so argparse has not parsed ``--event``
    yet. Validated against ``_EVENTS`` so a malformed argv cannot hand
    ``emit_hook_output`` a bad event name from inside the guard; ``PreToolUse``
    is the fallback because it is the registration that carries the dispatch
    card, and it accepts a hookSpecificOutput envelope.
    """
    argv = sys.argv
    for i, arg in enumerate(argv):
        if arg == "--event" and i + 1 < len(argv) and argv[i + 1] in _EVENTS:
            return argv[i + 1]
        if arg.startswith("--event=") and arg[8:] in _EVENTS:
            return arg[8:]
    return "PreToolUse"


if __name__ == "__main__":
    run_hook_main(_event_from_argv, main)
