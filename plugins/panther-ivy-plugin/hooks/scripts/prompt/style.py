#!/usr/bin/env python3
"""UserPromptSubmit hook: compose the workflow overlay for this session's workflow.

The overlay is keyed by workflow, with one section per specialist saying how
that specialist's returns are shown (style-composition map, ticket 04). The
section of the specialist most recently dispatched in this workflow, by this
session, is marked ``[ACTIVE SPECIALIST]`` -- read from the
``progress{kind: agent_dispatch_start}`` rows ``record/agent-dispatch.py``
writes, because at UserPromptSubmit no specialist is running and "active" can
only mean the last one dispatched. The tag marks a subset: a specialist whose
dispatch row is among the last 200 journal rows and no older than the
workflow's start, and only when this workflow's overlay has a
``### When <agent> returns`` section for it. Otherwise no section is tagged,
and the overlay applies untagged. The per-phase modifiers this hook used to
highlight are gone: phases were free labels then (22 distinct in 28 transitions)
and the exact-match highlight fired on about 6% of compositions. Phases are
numeral strings now, and the modifiers were not brought back.

The overlay describes how THIS session should present its work, so it is
composed only from a workflow this session set itself. The active-workflow file
is shared across sessions on purpose -- that is what makes warm-resume possible
-- so reading it unconditionally showed one session another's style: a build
overlay demanding a layer-progress table arrived in a plugin-maintenance
session, and a triage overlay in another, neither matching what those sessions
were doing.

``record/workflow-session.py`` stamps the setting session onto the file; this
hook composes only on a match. No stamp means no overlay, which is the safe
direction -- no style guidance beats another session's.

**Second job, added 2026-09-10 (ticket 05, R3): route unresolved return-shape
violations to the model.** `record/return-shape.py` reads a subagent's reply
back against contract §6 and, on a violation, writes
`error{pattern: "return_shape_violation"}` and emits an `[ivy-return]` line. That
is durable and user-visible, and it reaches the orchestrator *nowhere*:
`additionalContext` at SubagentStop goes to the subagent that stops, never to the
orchestrator, and `systemMessage` was measured not to reach the model either. The
orchestrator -- the only party who could act on a malformed return -- never
learned, and the failure surfaced later as a dispatch that did not chain, with
nothing pointing at the cause.

The gap is **routing, not enforcement**. Keeping "reports, never blocks" is
deliberate and was re-affirmed on evidence: at SubagentStop the agent has already
run and its work is already on disk, so refusing the reply achieves nothing. What
was missing is that the report never arrived anywhere it could be acted on. This
hook is that arrival: UserPromptSubmit is one of the seven events where
`additionalContext` reaches the model, and it fires every turn.

Reported **once per violation**, not every turn. A block that reappears on every
prompt is noise, and noise gets filtered; the event ids already surfaced are
kept in the side-state slot ``RETURN_SHAPE_REPORTED`` -- transient session state
sharing the session-activity flag's location and lifetime, deliberately, rather
than journal state.

And only for **this session's** violations: the journal is shared, so the rows
are filtered on the envelope ``session_id`` that journal ticket 14 stamps. An
unstamped row is "not mine" per §4.3, and a row carrying the id in its payload
instead is a writer that has drifted from ticket 29's pin -- ignored, with a
warning naming it.

**Third job, added 2026-09-23 (hook-review ticket 27, R5; landed by 42):
discard abandoned gate fan-outs.** A gate fan-out is the three critics
dispatched for one gate in one turn; ``record/return-shape.py`` counts each
return into the side-state slot ``GATE_TALLY`` and deletes the tally on the
third. A tally still short of three at a prompt of the user, with no critic of it
running in the background, belongs to a fan-out that was abandoned (an interrupt, a
harness that stopped), and left in place it was completed by the next re-fan with
stale verdicts. Every such tally is discarded here with no ``gate_verdict`` -- the
gate stays owed and the drain re-fans it from empty -- and the user and the model are
told which gate and how many of the three had returned. It runs before every other
path of this hook, needs no workflow (the tally is session state, not journal state),
and rides this hook's one envelope.

A round whose critics run in the background is kept: the turn ends while they run, so
the user is free to type, and what is typed says nothing of the round. It is kept
while one of its critics, launched or resumed with a message, has not been seen to stop
(``running_critics``), and both the user and the model are told, because the gate
reads as owed until the third vote. The round still ends at a prompt that finds no
dispatch, resumption or vote of it in the last ten minutes (``ROUND_KEPT_FOR``),
because not every critic's end reaches this session. Critics in the foreground need no
such time: a prompt queued while they run fires UserPromptSubmit only after all of
them returned.

A notice that Claude Code delivers as a prompt (``is_delivered_notice``) discards
nothing: nobody typed it, and it does not say that the fan-out was abandoned. It
can come from an unrelated background task, or arrive between two critics that
are dispatched one after another. So a dead tally outlives a notice, until a
prompt of the user or the gate's next fan-out. A tally that a notice or a kept round's
prompt leaves is marked ``after_notice``: the next dispatch joins it only when the
critic's number shows that it goes on, and starts a new round otherwise
(``record/agent-dispatch.py``).
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (  # noqa: E402
    emit_hook_output,
    emit_noop,
    push_warning,
    read_stdin,
    run_hook_main,
)
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.orchestrator_entry import is_delivered_notice  # noqa: E402
from lib.style_utils import compose_style, resolve_plugin_root  # noqa: E402
from lib.workflow_state import (  # noqa: E402
    JournalParserMissingError,
    WorkflowContext,
    get_journal_entries,
)

# How far back to look. Matches `_G0B_JOURNAL_WINDOW`: `get_journal_entries`
# parses the whole file and only then slices, so a wide window costs nothing
# while a narrow one is a silent correctness limit.
_JOURNAL_WINDOW = 200


def _reported_store(session_id: str):
    """The side-state handle for this session.

    The cwd-as-tempdir refusal that lived here (a sandbox once put this file
    into the plugin's working tree) is now the store's own rule.
    """
    from lib.side_state import side_state

    return side_state({"session_id": session_id})


def _load_reported(session_id: str) -> set[str]:
    from lib.side_state import RETURN_SHAPE_REPORTED

    store = _reported_store(session_id)
    return set((store.read(RETURN_SHAPE_REPORTED) or {}).get("ids", []))


def _save_reported(session_id: str, ids: set[str]) -> None:
    from lib.side_state import RETURN_SHAPE_REPORTED

    store = _reported_store(session_id)
    store.update(
        RETURN_SHAPE_REPORTED,
        lambda d: {"ids": sorted(set((d or {}).get("ids", [])) | ids)},
    )


def _settle_open_fan_outs(session_id: str) -> str:
    """Discard every gate tally short of three returns that no running critic keeps.

    Args:
        session_id: The calling session; the tally is keyed by it.

    Returns:
        One ``[ivy-gate] ... fan-out abandoned`` or ``... fan-out kept`` line per open
        gate, newline-joined, or "" when nothing was open.
    """
    store = _reported_store(session_id)
    from lib.gate_tally import (
        ROUND_KEPT_FOR,
        is_complete,
        running_critics,
        tally_entries,
    )
    from lib.side_state import DELETE, GATE_TALLY

    now = datetime.now(timezone.utc)

    def settle(tally):
        # Judged under the slot's lock: a return can have come since the read below.
        if tally is None:
            return DELETE
        if is_complete(tally_entries(tally)):
            return tally
        return {**tally, "after_notice": True} if running_critics(tally, now) else DELETE

    lines = []
    for gate in sorted(store.read(GATE_TALLY) or {}):
        change = store.update(GATE_TALLY, settle, key=gate)
        if not change.applied or change.previous is None:
            continue
        returned = f"({len(tally_entries(change.previous))} of 3 returned)"
        running = running_critics(change.current, now)
        if change.current is None:
            lines.append(
                f"[ivy-gate] {gate.upper()} fan-out abandoned {returned}; "
                "tally discarded, gate still owed; a reply of its critics that comes "
                "later is not counted: dispatch three new ones"
            )
        elif running:
            seen, run = ("has", "it runs") if running == 1 else ("have", "they run")
            lines.append(
                f"[ivy-gate] {gate.upper()} fan-out kept {returned}: {running} of its "
                f"critics {seen} not been seen to stop; do not fan the gate out again "
                f"while {run}. A prompt later than {ROUND_KEPT_FOR // timedelta(minutes=1)} minutes "
                "after the round's last dispatch, resumption or vote discards it"
            )
    return "\n".join(lines)


def _mark_notice(session_id: str) -> None:
    """Mark every open gate tally: a delivered notice came since its round began.

    Args:
        session_id: The calling session; the tally is keyed by it.
    """
    store = _reported_store(session_id)
    from lib.side_state import DELETE, GATE_TALLY

    def mark(tally):
        # The last return can have closed the tally since the read below.
        if tally is None:
            return DELETE
        # A list, an older shape, is dropped by the next dispatch as it is.
        return {**tally, "after_notice": True} if isinstance(tally, dict) else tally

    for gate in store.read(GATE_TALLY) or {}:
        store.update(GATE_TALLY, mark, key=gate)


def _unreported_violations(ctx: "WorkflowContext | None", session_id: str) -> str:
    """Return a directive naming return-shape violations not yet surfaced.

    Args:
        ctx: The resolved workflow context, or None when no workflow is active.
        session_id: The calling session, used to scope the already-reported set.

    Returns:
        A model-directed block, or "" when there is nothing new to report --
        including when the journal read fails, which warns on the user's line.
    """
    if ctx is None:
        return ""
    try:
        entries = get_journal_entries(ctx.protocol_dir, last_n=_JOURNAL_WINDOW)
    except JournalParserMissingError:
        # A broken install, not a missed report: the crash guard names it.
        raise
    except Exception as exc:
        # The overlay still composes; the warning is what tells a failed read
        # apart from a turn with no violation to report, which reads the same.
        push_warning(
            "[ivy-style] _unreported_violations: the journal was not read "
            f"({type(exc).__name__}: {exc}); "
            "no return-shape violation surfaced this turn"
        )
        return ""

    already = _load_reported(session_id)
    fresh = []
    for entry in entries:
        if entry.get("type") != "error":
            continue
        payload = entry["payload"]
        if payload.get("pattern") != "return_shape_violation":
            continue
        event_id = str(entry.get("event_id") or "")
        if not event_id or event_id in already:
            continue
        # The ENVELOPE key, which is where journal ticket 14's stamp puts it
        # and where ticket 29's pin asserts this row carries it. An absent
        # stamp reads as "not mine" (§4.3), never as a wildcard, so a peer's
        # violation is no longer surfaced to this session's orchestrator.
        if str(entry.get("session_id") or "") != session_id:
            if payload.get("session_id"):
                push_warning(
                    f"[ivy-style] return_shape_violation {event_id} stamps "
                    "session_id in its payload, not its envelope; ignored"
                )
            continue
        fresh.append((event_id, payload))

    if not fresh:
        return ""

    lines = [
        "[ivy-return] Unresolved subagent return-shape violation(s) recorded "
        "this session. You did not see these when they happened -- the "
        "hook that found them reported them to the user only -- so they are "
        "surfaced here.",
        "",
    ]
    for event_id, payload in fresh:
        agent = payload.get("agent") or "unknown agent"
        section = payload.get("contract_section") or "§6"
        violations = payload.get("violations") or []
        detail = "; ".join(str(v) for v in violations) or "unspecified"
        lines.append(f"- {agent} violated {section}: {detail} (event {event_id})")
    lines += [
        "",
        "This is advisory: the agent has already run and its work is on disk. "
        "Act on it where it matters -- if a reply lacked `next_dispatch_hint`, "
        "decide the next dispatch yourself rather than assuming the chain "
        "ended; if it invented a field, do not treat that field as a verdict.",
    ]
    _save_reported(session_id, already | {event_id for event_id, _ in fresh})
    return "\n".join(lines)


def _active_agent(ctx: "WorkflowContext", session_id: str) -> str | None:
    """Name the specialist this session last dispatched in the active workflow.

    Args:
        ctx: The session's own active workflow.
        session_id: The calling session; a peer's dispatch never counts.

    Returns:
        The ``agent`` of the newest ``agent_dispatch_start`` row whose envelope
        carries this session's id and which is no older than the workflow's
        ``started`` stamp, or None -- also when the journal read fails, which
        warns on the user's line: a missing mark costs only the section
        highlight, never the overlay.
    """
    try:
        entries = get_journal_entries(ctx.protocol_dir, last_n=_JOURNAL_WINDOW)
    except JournalParserMissingError:
        # A broken install, not a missed highlight: the crash guard names it.
        raise
    except Exception as exc:
        # The overlay still composes, untagged; the warning is what tells a
        # failed read apart from a session that dispatched no specialist.
        push_warning(
            "[ivy-style] _active_agent: the journal was not read "
            f"({type(exc).__name__}: {exc}); "
            "no specialist section marked active"
        )
        return None
    started = ctx.started or ""
    for entry in reversed(entries):
        if entry.get("type") != "progress":
            continue
        payload = entry["payload"]
        if payload.get("kind") != "agent_dispatch_start":
            continue
        if str(entry.get("session_id") or "") != session_id:
            continue
        # ISO-8601 UTC strings order lexically; a row from before this
        # workflow was set belongs to an earlier arc.
        if started and str(entry.get("ts") or "") < started:
            return None
        agent = payload.get("agent")
        return str(agent) if agent else None
    return None


def _emit(
    gate_notice: str,
    system_message: str,
    additional_context: str | None = None,
    *,
    noop: bool = False,
) -> None:
    """Emit this hook's one envelope, carrying the lines of the open fan-outs if any.

    Those lines lead both channels: the user's line and the model's
    context. Without them a ``noop`` stays a filterable ``[ivy-noop]`` line;
    with them it is not a no-action any more, so it loses the marker.
    """
    if not gate_notice:
        if noop:
            emit_noop("UserPromptSubmit", system_message)
        else:
            emit_hook_output(
                "UserPromptSubmit",
                system_message=system_message,
                additional_context=additional_context,
            )
        return
    if noop:
        system_message = f"[ivy-style] {system_message}"
    context = (
        f"{gate_notice}\n\n---\n\n{additional_context}"
        if additional_context
        else gate_notice
    )
    emit_hook_output(
        "UserPromptSubmit",
        system_message=f"{gate_notice}\n{system_message}",
        additional_context=context,
    )


def main() -> int:
    payload = read_stdin()

    # The payload's session, never the ambient chain (hook-review ticket 47).
    # `resolve_session_id` fell through a sessionless payload to a PEER's id,
    # so the discard below DELETED the peer's in-flight fan-out and the
    # peer's overlay was composed here. Nothing is lost by stopping: with no
    # session there is no workflow of its own, so no overlay would compose.
    session_id = payload_session_id(payload)
    if session_id is None:
        emit_noop(
            "UserPromptSubmit",
            "the hook input names no session — no fan-out discarded, no overlay composed",
        )
        return 0

    plugin_root = resolve_plugin_root()
    # R5, first: it concerns this session's side state, not its workflow, so
    # it must survive every early exit below (including another session's
    # workflow suppressing the overlay). A delivered notice does not say that a
    # fan-out was abandoned, so it discards none.
    gate_notice = ""
    if is_delivered_notice(payload.get("prompt")):
        _mark_notice(session_id)
    else:
        gate_notice = _settle_open_fan_outs(session_id)
    # Ask for THIS session's workflow, rather than resolving bare and then
    # rejecting what comes back. Bare resolution defeats the check below: it
    # falls through to workspace-global `active_group`, so the moment a peer
    # session repointed the workspace, this returned the *peer's* workflow, the
    # comparison failed, and this session's overlay was suppressed -- even
    # though its own protocol had a workflow stamped with its own id, one
    # resolution step away.
    ctx = WorkflowContext.current(session_id=session_id)

    # Still compared: `journal_destination` resolves here by this session's
    # own flag alone (journal map ticket 06 removed the `active_group` and
    # scan fall-throughs), so a mismatch now means a flag that was set
    # without a stamp. Absence of a stamp lands here, per §4.3 -- "not mine".
    if ctx is not None and ctx.session_id != session_id:
        # Someone else's workflow, or one set before stamping existed. Say so
        # rather than falling silent: a missing overlay that used to appear is
        # otherwise indistinguishable from a broken hook.
        _emit(
            gate_notice,
            f"overlay suppressed: {ctx.workflow} was set by another session",
            noop=True,
        )
        return 0

    workflow = ctx.workflow if ctx else None
    agent = _active_agent(ctx, session_id) if ctx else None

    # R3's read-back, computed before any of the style paths below because it
    # must survive all of them: a return-shape violation is worth routing
    # whether or not an overlay happens to compose. Every `return` from here on
    # carries it.
    return_shape_notice = _unreported_violations(ctx, session_id)

    # These three paths returned silently until 2026-09-09. The first two are
    # failures, not no-actions, so they do not use the [ivy-noop] marker that
    # users filter away. The third is the single highest-frequency silence in
    # the plugin: it fires on EVERY turn outside a workflow.
    try:
        style_doc = compose_style(plugin_root, workflow, agent)
    except FileNotFoundError as exc:
        _emit(
            gate_notice,
            f"[ivy-style] ERROR overlay file missing: {exc}",
            return_shape_notice or None,
        )
        return 0
    except Exception as exc:
        _emit(
            gate_notice,
            f"[ivy-style] ERROR composing overlay: {type(exc).__name__}: {exc}"[:200],
            return_shape_notice or None,
        )
        return 0

    if not style_doc:
        if workflow:
            print(
                f"WARN: compose-style.py: overlay for workflow '{workflow}' not found",
                file=sys.stderr,
            )
            reason = f"no overlay found for workflow '{workflow}'"
        else:
            reason = "no active workflow; no overlay to compose"
        if return_shape_notice:
            # There IS something to say, so this is no longer a no-op. Using
            # emit_noop here would file a real finding under the one marker
            # users filter away.
            _emit(
                gate_notice,
                f"[ivy-return] surfacing unresolved return-shape violation(s); {reason}",
                return_shape_notice,
            )
        else:
            _emit(gate_notice, reason, noop=True)
        return 0

    if return_shape_notice:
        # Prepended, not appended: the overlay is long, and a notice after it
        # is a notice at the bottom of a wall of style guidance.
        style_doc = f"{return_shape_notice}\n\n---\n\n{style_doc}"

    _emit(
        gate_notice,
        f"[ivy-style] composed overlay for {workflow}"
        + (
            f"; active specialist {agent}"
            if agent and "[ACTIVE SPECIALIST]" in style_doc
            else ""
        ),
        style_doc,
    )
    return 0


if __name__ == "__main__":
    run_hook_main("UserPromptSubmit", main)
