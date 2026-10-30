#!/usr/bin/env python3
"""SubagentStop / PostToolUse:Agent hook: read a plugin agent's reply back against its contract.

`journaling-contract.md` §6 declares three canonical return shapes across the
plugin's **ten** agent files, but until now nothing read them back: the
orchestrator consumes the reply as prose, so a specialist that omits
``next_dispatch_hint`` or invents a ``gate_status`` looked exactly like one that
complied. The divergence surfaced later, as the orchestrator failing to chain the
next dispatch, with nothing pointing at the cause.

This docstring said "two canonical return shapes and all nine plugin agent files
repeat them verbatim". Both halves were wrong: there is a third shape (§6.3, the
blind read-back auditor, the tenth agent), and the shapes are not repeated
verbatim -- the §6.2 critic template is advisory, only `g-plan-critic` carries an
``## Output Format`` section, and `ivy-experimenter-agent` cites ``outputs/``
artifacts rather than the spec paths §6.1's exemplar shows. §6 sanctions each
divergence explicitly rather than pretending to a uniformity that never held.

Reports, never blocks. At SubagentStop the agent has already run and its work is
already on disk, so refusing the reply would achieve nothing; the achievable
guarantee is that a violation is visible in the transcript and durable in the
journal instead of being silently absorbed. That is also why this hook never
exits non-zero -- a validator that can fail a dispatch is a liability, and the
`error` event it writes is the record that outlives the turn.

Scope is deliberately narrow. Only the six specialists, three critics and the
auditor have a declared contract; `Explore`, `general-purpose` and `Plan` do
not, and a named dispatch's type is recovered through the same registry
`record/agent-dispatch.py` uses. Everything else is a no-op. An empty reply is
also a no-op for a specialist or the auditor: 184 of 503 archived SubagentStop
records carry no message at all.

**The critic count moved to ``PostToolUse:Agent`` on 2026-09-23 (hook-review
ticket 27, R2; landed by 42).** Two registrations, one script:

* No ``--event`` (or ``--event SubagentStop``): the §6.1 specialist and §6.3
  auditor read-back, unchanged. A critic's stop is a ``[ivy-noop]`` naming where
  its reply is read now.
* ``--event PostToolUse`` / ``--event PostToolUseFailure`` on matcher ``Agent``:
  the §6.2 critic read-back AND the gate tally. That event carries the
  dispatch's ``description``, so each return names its own gate -- SubagentStop
  carries none, and attributing a return to "the one open gate" silenced every
  gate for the rest of the session once two were open or one had stalled. It
  also fires after the critic completes (measured 0.2-0.7 s after its
  SubagentStop) and, unlike SubagentStop, delivers ``additionalContext`` to the
  orchestrator, so the ``[ivy-gate]`` line is now the orchestrator's verdict
  (R6). A reply the tally cannot read -- no verdict token, empty, not
  ``completed``, or an errored critic -- is tallied ``UNREADABLE`` and counts as
  ABSTAIN (R4, R8), so a fan-out always closes on its third return.

**For G1-G5 this hook is also the gate tally writer.** Each return keeps its
verdict line, model and reply in its tally entry, the reply preserved at that
return; after the third return's ``gate_verdict``, ``lib/workflow_state/
gate_records.py`` writes what the vote settled: a gate determination, GAP work
tickets, or an ABSTAIN question ticket.

**A vote files in the home of the dispatch it answers.** For G0b, G1-G5 and G6
the tally was bound, when its first critic was dispatched, to the
``gate_dispatched`` row the fan-out answers (``record/agent-dispatch.py``). Each
preserved reply, the §6.2 violation row, the ``gate_verdict`` and the gate
tally writer's records go to that row's home and carry its ``workflow`` and
``phase``, whatever flag is live when the vote closes: the orchestrator drains a
gate when its specialist returns, after that specialist cleared its flag. A
tally bound to nothing writes nothing, and its lines say why. G0, G7 and G8,
whose dispatch row the opener writes itself, file by the session's flag.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (  # noqa: E402
    AgentIdentity,
    classify_type,
    emit_hook_output,
    emit_noop,
    read_stdin,
    resolve_agent,
    run_hook_main,
    unwrap_tool_response,
)
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.gate_tally import (  # noqa: E402
    BINDABLE_GATES,
    DETERMINATION_GATES,
    UNREADABLE,
    VERDICTS,
    abstain_reason,
    aggregate,
    gate_from_description,
    is_complete,
    tally,
    tally_dispatch,
    tally_entries,
    verdicts_of,
    vote,
    with_entries,
)
from lib.workflow_state.gate_records import write_gate_records  # noqa: E402
from lib.workflow_state.preserved import (  # noqa: E402
    NOT_PRESERVED,
    preserve,
    store_path,
)
from lib.workflow_state.schema import new_event_id  # noqa: E402
from lib.side_state import DELETE, GATE_TALLY, side_state  # noqa: E402
from lib.return_shape import (  # noqa: E402
    VERDICT_RE,
    validate_auditor_return,
    validate_critic_return,
    validate_specialist_return,
)
from lib.workflow_state import (  # noqa: E402
    WorkflowContext,
    append_journal_event,
    journal_destination,
    journal_path,
)

_EVENTS = ("SubagentStop", "PostToolUse", "PostToolUseFailure")
_AGENT_RESULT_EVENTS = ("PostToolUse", "PostToolUseFailure")


class _Home(NamedTuple):
    """Where a row is filed: the home's directory and the envelope it carries."""

    protocol_dir: str
    workflow: str | None
    phase: str | None


def _filing_home(
    data: dict, gate: str, dispatch: dict | None, unbound: str | None
) -> _Home | str | None:
    """Where a critic return's rows go: the bound dispatch's home, or the flag's.

    Args:
        data: The return's hook payload.
        gate: The gate its description names.
        dispatch: The dispatch row the tally was bound to, or None.
        unbound: Why the tally was bound to nothing, when it was not.

    Returns:
        The home; for a gate that binds and is bound to nothing, the clause
        saying so, ``no dispatch row bound: <why>``; for a gate that files by
        the flag, None when this session owns no flag.
    """
    if gate not in BINDABLE_GATES:
        ctx = WorkflowContext.current(session_id=payload_session_id(data))
        return None if ctx is None else _Home(ctx.protocol_dir, ctx.workflow, ctx.phase)
    if dispatch is None:
        return f"no dispatch row bound: {unbound or 'the tally holds none'}"
    directory = journal_destination(dispatch.get("home"), payload_session_id(data))
    if directory is None:
        return (
            f"no dispatch row bound: its home {dispatch.get('home')!r} "
            "is not under protocol-testing/"
        )
    return _Home(directory, dispatch.get("workflow"), dispatch.get("phase"))


def _journal_violation(
    data: dict,
    short: str,
    section: str,
    violations: list[str],
    home: _Home | str | None = None,
) -> tuple[str, str | None]:
    """Append ``error{pattern: return_shape_violation}`` for this session.

    Session-scoped: the violating reply belongs to the session that dispatched
    the agent, and ``active_group`` is shared mutable state that may name
    someone else's.

    Args:
        data: The hook payload.
        short: The agent's short name.
        section: The contract section the reply violates.
        violations: What is wrong with the reply.
        home: For a critic, where its fan-out files (:func:`_filing_home`);
            for a specialist or the auditor, None, and the row goes to the
            home of the flag this session owns.

    Returns:
        ``(suffix, path)``: a user-facing clause saying where the row went (or
        why it did not), and the journal path when it was appended.
    """
    if isinstance(home, str):
        return f" -- not journalled ({home})", None
    if home is None:
        ctx = WorkflowContext.current(session_id=data.get("session_id") or None)
        if ctx is None:
            return " -- not journalled (no active workflow)", None
        home = _Home(ctx.protocol_dir, ctx.workflow, ctx.phase)
    # `error` is an open-payload type (contract §3), so the diagnostic keys
    # below are the point of the event rather than schema drift.
    appended = append_journal_event(
        home.protocol_dir,
        "error",
        {
            "pattern": "return_shape_violation",
            "agent": short,
            "contract_section": section,
            "violations": violations,
            "recoverable": True,
        },
        home.workflow,
        home.phase,
        # The envelope stamp hook-review 29 item 6 asked for (amended by the
        # journal map's 02): the payload-derived id, never an ambient fallback.
        session_id=payload_session_id(data),
    )
    if not appended:
        return " -- journal append rejected", None
    path = str(journal_path(home.protocol_dir))
    return f" appended to journal at {path}", path


def _reply_text(tool_response: object) -> str:
    """The critic's reply from an ``Agent`` ``tool_response``.

    Measured on the wire (ticket 42, Step 0.1): a dict whose ``content`` is a
    LIST of blocks ``[{"type": "text", "text": ...}]``. Only ``text`` blocks
    carry the reply. A plain-string ``content``, or a plain-string response, is
    accepted too, so a runtime that flattens the blocks does not read as empty.

    The flattening is the plugin's shared ``unwrap_tool_response``. Only
    ``content`` is handed to it, never the whole dict: a dict with no
    ``content`` would be serialised as JSON, and its ``prompt`` key -- the
    critic's dispatch prompt -- can quote a ``VERDICT_*`` token, which would
    be tallied as the critic's vote.
    """
    if isinstance(tool_response, dict):
        return unwrap_tool_response(tool_response.get("content"))
    return unwrap_tool_response(tool_response)


def _read_critic_return(data: dict, event: str) -> tuple[str, list[str], str]:
    """Classify one critic return as a verdict token or ``UNREADABLE``.

    Returns:
        ``(value, violations, text)``: the tally value, the reasons it is
        ``UNREADABLE`` (empty when a verdict token was read), and the reply's
        text (empty when the critic returned none).
    """
    if event == "PostToolUseFailure":
        # The failure payload's shape is unmeasured; name the error wherever it
        # is, bounded, so the journal row says why this critic did not vote.
        error = data.get("error") or (data.get("tool_response") or {})
        detail = str(error)[:200] if error else "no error text"
        return UNREADABLE, [f"critic errored (PostToolUseFailure): {detail}"], ""

    response = data.get("tool_response")
    status = response.get("status") if isinstance(response, dict) else None
    if isinstance(response, dict) and status != "completed":
        return UNREADABLE, [f"critic did not complete (status={status!r})"], ""

    text = _reply_text(response)
    if not text.strip():
        # `validate_critic_return` treats an empty reply as conforming (for
        # the SubagentStop path, where 184 of 503 stops carry no message). As
        # a VOTE it is unreadable: it was reported as "conforms to §6.2" and
        # then stalled the gate (ticket 27, fact 3).
        return (
            UNREADABLE,
            ["reply is empty; contract §6.2 requires a VERDICT_* token"],
            "",
        )

    violations = validate_critic_return(text)
    match = VERDICT_RE.search(text)
    if violations or not match or match.group(1) not in VERDICTS:
        return (
            UNREADABLE,
            violations or ["reply carries no readable VERDICT_* token"],
            text,
        )
    return match.group(1), [], text


def _verdict_line(text: str) -> str | None:
    """The line of *text* that carries its verdict token, stripped, or None."""
    match = VERDICT_RE.search(text)
    if match is None:
        return None
    start = text.rfind("\n", 0, match.start()) + 1
    end = text.find("\n", match.end())
    return text[start : end if end != -1 else len(text)].strip()


def _tally_entry(
    data: dict, gate: str, value: str, text: str, home: _Home | str | None
) -> tuple[dict, Path | None, str | None]:
    """One critic return as the tally keeps it.

    A gate that writes a determination cites each critic's whole reply, and
    the return that completes the fan-out holds only its own, so each reply is
    preserved here, at its own return, in the home of the dispatch the fan-out
    answers. The store is write-once, so a reply kept twice is kept once.

    Args:
        data: The return's hook payload.
        gate: The gate its description names.
        value: The tally value read from the reply.
        text: The reply's text.
        home: Where the fan-out files, as :func:`_filing_home` gives it.

    Returns:
        ``(entry, kept, why_not)``: the tally entry; the path the reply was
        kept at, or None; and, when a determination gate's reply was not kept,
        the clause saying why.
    """
    response = data.get("tool_response")
    response = response if isinstance(response, dict) else {}
    model = response.get("resolvedModel")
    prompt = (data.get("tool_input") or {}).get("prompt")
    entry = {
        "verdict": value,
        "line": _verdict_line(text) if text else None,
        # Verbatim, context suffix kept: what the harness ran.
        "model": model if isinstance(model, str) and model else None,
        "agent_id": response.get("agentId") or None,
        "reply": None,
        # The pointer the prompt-capture hook kept this critic's dispatch prompt
        # under: its bytes' digest names the file.
        "prompt": (
            {
                "digest": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                "size": len(prompt.encode("utf-8")),
                "sub_kind": "prompt",
            }
            if isinstance(prompt, str) and prompt
            else None
        ),
    }
    if gate not in DETERMINATION_GATES:
        return entry, None, None
    if not text.strip():
        entry["reply"] = f"{NOT_PRESERVED}the reply is empty"
        return entry, None, "reply not preserved (the reply is empty)"
    if not isinstance(home, _Home):
        # Every determination gate binds, so this is the clause saying why not.
        why = home if isinstance(home, str) else "the fan-out has no home"
        entry["reply"] = f"{NOT_PRESERVED}{why}"
        return entry, None, f"reply not preserved ({why})"
    pointer = preserve(home.protocol_dir, "agent_reply", text.encode("utf-8"))
    entry["reply"] = pointer
    if isinstance(pointer, str):
        return entry, None, f"reply {pointer}"
    return entry, store_path(home.protocol_dir, "agent_reply", pointer["digest"]), None


def _count_critic_return(data: dict, event: str) -> int:
    """PostToolUse / PostToolUseFailure on ``Agent``: tally one critic return.

    The tally is keyed by the gate the dispatch's ``description`` names, never
    by "the one open gate". Opening happens at PreToolUse
    (``record/agent-dispatch.py``); a return with no open tally -- a fourth
    return, or a gate never opened -- is a noop and never a verdict.
    """
    tool_input = data.get("tool_input") or {}
    subagent_type = str(tool_input.get("subagent_type") or "").strip()
    identity = classify_type(subagent_type)
    gate = gate_from_description(str(tool_input.get("description") or ""))
    if identity.kind != "critic" or gate is None:
        emit_noop(
            event,
            f"not a gate critic return ({identity.raw or 'unknown'}"
            f"{'' if gate else ', no gate in description'})",
        )
        return 0

    value, violations, text = _read_critic_return(data, event)
    label = gate.upper()
    store = side_state(data)
    # The binding is written once, when the tally opens, and never changes, so
    # reading it before the locked update below is safe; the reply is
    # preserved in its home before that update, as the entry needs the pointer.
    dispatch, unbound = tally_dispatch(store.read(GATE_TALLY, gate))
    home = _filing_home(data, gate, dispatch, unbound)
    entry, kept, why_not = _tally_entry(data, gate, value, text, home)

    def _record(previous):
        # Refuse to create a tally: only an open one counts. DELETE on an
        # absent key is a no-op write that reports `previous is None`.
        if previous is None:
            return DELETE
        entries = tally_entries(previous) + [entry]
        # Closing and deleting under the same lock, so a concurrent return
        # can never append a fourth entry to a tally that has just closed.
        return DELETE if len(entries) >= 3 else with_entries(previous, entries)

    change = store.update(GATE_TALLY, _record, key=gate)
    if not change.applied or change.previous is None:
        emit_noop(
            event,
            f"{label} critic return ({value}) not tallied: no open tally for {label}",
        )
        return 0
    entries = tally_entries(change.previous) + [entry]
    # Where this return's reply went: a T1 clause when it was kept, else why not.
    kept_line = f"[ivy-gate] recorded 1 critic reply to {kept}" if kept else ""
    not_kept = f"; {why_not}" if why_not else ""

    # The §6.2 violation row lives here with the tally, so one hook reads a
    # critic reply (ticket 27, R2 consequence).
    violation_line = ""
    if violations:
        where, _ = _journal_violation(
            data, identity.short, "§6.2", violations, home=home
        )
        detail = (
            f"{identity.short} reply violates contract §6.2: {'; '.join(violations)}"
        )
        violation_line = f"[ivy-return] return_shape_violation{where} -- {detail}"

    if not is_complete(entries):
        progress = f"{label} verdict {len(entries)} of 3 recorded ({value})"
        if len(entries) > 3:
            # Unreachable while `_record` deletes at three; kept so an
            # over-full tally left by an older hook never becomes a verdict.
            progress = (
                f"{label} tally over-full ({len(entries)}); discarded, no verdict"
            )
        progress += not_kept
        written = [line for line in (violation_line, kept_line) if line]
        if written:
            # Not a noop: a journal row or a preserved reply was written (or refused).
            emit_hook_output(event, system_message="; ".join([*written, progress]))
        else:
            emit_noop(event, progress)
        return 0

    verdicts = verdicts_of(entries)
    outcome, action = aggregate(verdicts, gate)
    margin = vote(verdicts, outcome)
    split = tally(verdicts)
    payload: dict[str, object] = {
        "gate": gate,
        "verdict": outcome.lower(),
        "vote": margin,
        "tally": split,
    }
    reason = abstain_reason(verdicts, outcome)
    if reason:
        payload["abstain_reason"] = reason

    # The verdict is filed where every row of this fan-out goes: the home of
    # the dispatch row the tally was bound to, with that row's workflow and
    # phase, whatever flag is live now -- the drain runs after the specialist
    # cleared its flag. G0, G7 and G8 file in the home of the flag this session
    # owns, never the workspace's `active_group`.
    where = " -- not journalled (no active workflow)"
    records = (
        "; no record written (the gate_verdict was not journalled)"
        if gate in DETERMINATION_GATES
        else ""
    )
    if isinstance(home, str):
        if gate in DETERMINATION_GATES:
            where, records = " -- not journalled", f"; no record written ({home})"
        else:
            where = f" -- not journalled ({home})"
    elif home is not None:
        if dispatch is not None:
            payload["dispatch_event_id"] = dispatch.get("event_id")
        # Minted here: the records below cite this row, and the append
        # returns only whether it wrote.
        verdict_id = new_event_id()
        appended = append_journal_event(
            home.protocol_dir,
            "gate_verdict",
            payload,
            home.workflow,
            home.phase,
            session_id=payload_session_id(data),
            event_id=verdict_id,
        )
        where = (
            f" -- appended to journal at {journal_path(home.protocol_dir)}"
            if appended
            else " -- journal append rejected"
        )
        if appended and dispatch is not None:
            # After the append has released the journal lock: the record lock
            # is never taken under it.
            records = write_gate_records(
                data,
                gate,
                entries,
                outcome,
                verdict_event_id=verdict_id,
                verdict_payload=payload,
                dispatch=dispatch,
            )

    gate_line = (
        f"[ivy-gate] {label} {outcome} by {margin} asymmetric vote "
        f"({split}); {action}{where}{records}"
    )
    # BOTH channels (R6). Until this moved off SubagentStop nothing this hook
    # emitted could reach the orchestrator -- SubagentStop takes no
    # hookSpecificOutput here and systemMessage never reaches the model -- so
    # `skills/ivy/SKILL.md` told it to aggregate by hand. PostToolUse delivers
    # additionalContext to the model in the same turn, so the orchestrator
    # routes on this line; its own aggregation is the fallback for a third
    # return that arrives with no `[ivy-gate]` line.
    user_lines = [gate_line + not_kept, kept_line, violation_line]
    emit_hook_output(
        event,
        system_message="\n".join(line for line in user_lines if line),
        additional_context=gate_line,
    )
    return 0


def _no_contract_line(identity: AgentIdentity) -> str:
    """Say which agent has no return contract, in what the resolver found.

    Args:
        identity: What the stop's value resolved to.

    Returns:
        The no-op's text. It names the value's kind and the value, with the
        label it was dispatched under when the type came from the dispatch
        registry. With no registry entry it names the value alone, because
        nothing records what was dispatched under it; with no value it says
        so.
    """
    if identity.kind == "absent":
        return "no return contract (no agent type carried)"
    if identity.kind == "unrecorded":
        return (
            f"no return contract for {identity.field}={identity.raw!r} "
            "(no dispatch-registry entry)"
        )
    dispatched_as = f", dispatched as {identity.label!r}" if identity.label else ""
    return (
        f"no return contract for {identity.kind} agent "
        f"({identity.raw}{dispatched_as})"
    )


def _read_subagent_stop(data: dict) -> int:
    """SubagentStop: the §6.1 specialist and §6.3 auditor read-back."""
    # An Agent(name=..., subagent_type=...) dispatch loses its type by the time
    # this event fires, so the resolver reads it back from what the dispatch
    # hook recorded.
    identity = resolve_agent(data)

    if identity.kind == "specialist":
        violations = validate_specialist_return(data.get("last_assistant_message", ""))
        section = "§6.1"
    elif identity.kind == "critic":
        # Read at PostToolUse:Agent now (ticket 27, R2), where the dispatch's
        # description names the gate. Validating here as well would journal a
        # malformed reply twice, and the old "reply conforms" line was emitted
        # for an EMPTY critic reply that then stalled its gate.
        emit_noop(
            "SubagentStop",
            f"{identity.short} critic reply read at PostToolUse:Agent, not here",
        )
        return 0
    elif identity.kind == "auditor":
        # The blind read-back auditor (§6.3). It needs its own branch, not
        # membership in either set above: a VERDICT_* token from an auditor
        # must never be counted into a gate fan-out it takes no part in, which
        # is the precise failure §6.3 exists to prevent. Falling through to the
        # `else` instead would have been quieter and just as wrong: the
        # validator would never run.
        violations = validate_auditor_return(data.get("last_assistant_message", ""))
        section = "§6.3"
    else:
        emit_noop("SubagentStop", _no_contract_line(identity))
        return 0

    if not violations:
        emit_noop("SubagentStop", f"{identity.short} reply conforms to {section}")
        return 0

    summary = "; ".join(violations)
    detail = f"{identity.short} reply violates contract {section}: {summary}"
    where, path = _journal_violation(data, identity.short, section, violations)
    if path is None:
        emit_hook_output("SubagentStop", system_message=f"[ivy-return] {detail}{where}")
        return 0
    emit_hook_output(
        "SubagentStop",
        system_message=f"[ivy-return] return_shape_violation{where} -- {detail}",
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--event", default="SubagentStop", choices=_EVENTS)
    args = parser.parse_args()
    data = read_stdin()
    if args.event in _AGENT_RESULT_EVENTS:
        if data.get("tool_name") not in (None, "Agent"):
            emit_noop(args.event, f"not an Agent result ({data.get('tool_name')!r})")
            return 0
        return _count_critic_return(data, args.event)
    return _read_subagent_stop(data)


def _event_from_argv() -> str:
    """The registered event for the crash guard, resolved before argparse runs."""
    argv = sys.argv
    for i, arg in enumerate(argv):
        if arg == "--event" and i + 1 < len(argv) and argv[i + 1] in _EVENTS:
            return argv[i + 1]
        if arg.startswith("--event=") and arg[8:] in _EVENTS:
            return arg[8:]
    return "SubagentStop"


if __name__ == "__main__":
    run_hook_main(_event_from_argv, main)
