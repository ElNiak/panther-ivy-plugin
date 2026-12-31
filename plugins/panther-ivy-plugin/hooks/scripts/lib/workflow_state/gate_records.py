"""The gate tally writer's records: what a G1-G5 fan-out settled.

At the return that completes a G1-G5 critic fan-out, ``record/return-shape.py``
writes ``gate_verdict`` and then, through this module, the records the vote
settles, in the home of the ``gate_dispatched`` row the fan-out answers (the
row its tally was bound to when it opened), whatever flag is live by then:

* a SOUND or UNSOUND vote is a **gate determination** (decider ``gate``). A gate
  has no framing, so its question is a fixed sentence naming the gate and the
  judged file (named from the Workspace root in the subject's file and value,
  the question and the pointer row's summary; the ``gate_dispatched`` row keeps
  its absolute ``artifact``), its alternatives are the three verdicts, each argued by the
  reasons of the critics who voted it, and it marks none recommended. Its
  rationale is the majority critics' reasons, in their own words: the text under
  the rubric's label, else the verdict line's own reason. Its AI stamp names each
  critic's model and the advisors that answered inside it. It cites the
  ``gate_verdict`` row, each critic's preserved reply and dispatch prompt, the
  judged file's content for G2 and G3, and the judged run's preserved output for
  G4 and G5;
* an UNSOUND vote also opens one **GAP work ticket** per distinct ``#NN`` at
  ``file:line`` the UNSOUND replies cite, the file placed from the Workspace root
  before two are compared, its opener the ``gate_verdict`` row;
* an ABSTAIN vote writes no determination and opens one **question ticket**.

**A closed round can close again.** A critic resumed after its round closed can fill its own
unreadable vote, and the round's :class:`RoundRecords` say what its earlier vote left standing. A
new determination supersedes the earlier one, or closes the round's question ticket; a vote that is
no longer decided withdraws the determination, and the withdrawal opens the question; a GAP ticket
or a question ticket the round already opened is not opened again. :func:`settled_since` and
:func:`newer_than_round` say when the earlier vote is no longer this round's to change.

G0, G0b, G6, G7 and G8 settle plan, knowledge and triage questions, which are
routing, and write nothing here. A citation whose target was not kept is kept,
marked ``unresolved`` with the reason, and never dropped.

Every write happens inside one hold of the home's record lock, taken after the
journal lock of the ``gate_verdict`` append has been released.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from lib.ai_stamp import (
    advisors_inside,
    compute_ai_stamp,
    plugin_root,
    transcript_file,
)
from lib.gate_tally import (
    DETERMINATION_GATES,
    GATE_NAMES,
    NOT_GIVEN,
    VERDICTS,
    critic_label,
    distinct_findings,
    given_reason,
    majority_reasons,
)
from lib.hook_utils.session import payload_session_id
from lib.workflow_state.context import _find_protocol_testing_root
from lib.workflow_state.held_claims import is_closed
from lib.workflow_state.locking import LockOrderError
from lib.workflow_state.owed_gates import _judged_file, _newest_rows, is_user_answer
from lib.workflow_state.preserved import NOT_PRESERVED, preserve, store_path
from lib.workflow_state.record_writer import (
    Deadline,
    Hold,
    RecordRefused,
    citation,
    close_question,
    open_ticket,
    read_record,
    record_hold,
    resolve_home,
    source_stamp,
    withdraw,
    workspace_root,
    write_determination,
)
from lib.workflow_state.workspace_file import place

#: The time the whole write may take, the transcript's reads and git included,
#: inside the hook's own registration budget.
_BUDGET_S = 3.0
#: The gates whose critics judge a file the model wrote, and so cite its content.
_AI_OUTPUT_GATES = frozenset({"g2", "g3"})
#: The gates whose critics judge a tool's run, and so cite its preserved output.
_TOOL_OUTPUT_GATES = frozenset({"g4", "g5"})
_NO_ARGUMENT = "no critic voted it"
_POINTER_KEYS = ("digest", "size", "sub_kind")


def _subject(path: str | None) -> dict[str, Any] | None:
    return {"kind": "file_symbol", "value": path, "file": path} if path else None


def _judged(artifact: str | None) -> str | None:
    """The judged file as every site of a gate's records names it: from the Workspace root.

    The ``gate_dispatched`` row keeps its absolute ``artifact``, which the critics open in this
    checkout; the records store it relative to the root under it, absolute outside it (a G5 run
    directory).
    """
    return place(artifact, workspace_root()).stored if artifact else None


def _finding_subject(scope: str) -> dict[str, Any]:
    """A finding's ``file:line`` as a subject: the file placed from the Workspace root, the line kept."""
    head, _, tail = scope.rpartition(":")
    has_line = bool(head) and tail.replace("-", "").isdigit()
    file = place(head if has_line else scope, workspace_root()).stored
    return {"kind": "file_symbol", "value": f"{file}:{tail}" if has_line else file, "file": file}


def question(gate: str, subject_text: str) -> str:
    """The fixed question a gate's fan-out answers."""
    return f"Is {subject_text} sound under {gate.upper()} ({GATE_NAMES[gate]})?"


def alternatives(entries: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The three verdicts, each argued by the reasons of the critics who voted it."""
    alts = []
    for verdict in VERDICTS:
        reasons = majority_reasons(entries, verdict)
        alts.append({"text": verdict, "argument": "; ".join(reasons) or _NO_ARGUMENT})
    return alts


def _unresolved(
    sub_kind: str,
    reason: str,
    *,
    at: str,
    by: str | None,
    note: str,
    known: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """A preserved-output citation whose target was not found, kept with the reason.

    The pointer keeps every key that is known: a prompt whose file is absent is
    still named by its digest and size, while an output nobody kept has only its
    sub-kind, fewer keys than a resolved pointer carries.
    """
    pointer = {k: known[k] for k in _POINTER_KEYS if k in known} if known else {"sub_kind": sub_kind}
    cite = citation("preserved_output", pointer, attached_at=at, attached_by=by, note=note)
    cite["unresolved"] = reason if reason.startswith(NOT_PRESERVED) else f"{NOT_PRESERVED}{reason}"
    return cite


def _kept(pointer: Mapping[str, Any], *, at: str, by: str | None, note: str) -> dict[str, Any]:
    return citation(
        "preserved_output", {k: pointer[k] for k in _POINTER_KEYS}, attached_at=at, attached_by=by, note=note
    )


def _critic_citations(hold: Hold, entries: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Each critic's reply and dispatch prompt, as its return kept them."""
    at, by = hold.now, hold.session_id
    cites: list[dict[str, Any]] = []
    for n, entry in enumerate(entries, start=1):
        label = f"{critic_label(entry, n)} {entry['verdict']}"
        reply = entry.get("reply")
        if isinstance(reply, dict):
            cites.append(_kept(reply, at=at, by=by, note=f"{label} reply"))
        else:
            cites.append(_unresolved("agent_reply", reply or "the reply was not kept", at=at, by=by, note=f"{label} reply"))
        prompt = entry.get("prompt")
        note = f"{label} dispatch prompt"
        if not isinstance(prompt, dict):
            cites.append(_unresolved("prompt", "the dispatch carried no prompt", at=at, by=by, note=note))
        elif store_path(hold.home.protocol_dir, "prompt", prompt["digest"]).exists():
            cites.append(_kept(prompt, at=at, by=by, note=note))
        else:
            cites.append(
                _unresolved(
                    "prompt",
                    "the prompt-capture hook kept no file under its digest in this home",
                    at=at, by=by, note=note, known=prompt,
                )
            )
    return cites


def _judged_citations(hold: Hold, gate: str, dispatch: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """What the critics judged: the file the model wrote (G2, G3) or the tool's run (G4, G5)."""
    at, by = hold.now, hold.session_id
    artifact = (dispatch or {}).get("artifact")
    if gate in _AI_OUTPUT_GATES:
        note = f"the judged file {artifact or '(none recorded)'}"
        # A relative path names a file under the workspace root, as a subject does.
        path = Path(artifact) if artifact else None
        if path is not None and not path.is_absolute():
            workspace = _find_protocol_testing_root()[1]
            path = Path(workspace) / path if workspace else path
        try:
            content = path.read_bytes() if path is not None else None
        except OSError as exc:
            content, why = None, f"{artifact} could not be read: {exc}"
        else:
            why = "the dispatch names no judged file" if content is None else ""
        pointer = preserve(hold.home.protocol_dir, "ai_output", content) if content is not None else why
        cites = [
            _kept(pointer, at=at, by=by, note=note)
            if isinstance(pointer, dict)
            else _unresolved("ai_output", pointer, at=at, by=by, note=note)
        ]
        cites.append(
            _unresolved(
                "prompt",
                f"the gate tally writer does not hold the prompt of the turn that wrote {artifact or 'the file'}",
                at=at, by=by, note="the prompt beside the judged file",
            )
        )
        return cites
    if gate in _TOOL_OUTPUT_GATES:
        pointer = (dispatch or {}).get("preserved_output")
        note = "the judged run's output"
        if isinstance(pointer, dict) and all(k in pointer for k in _POINTER_KEYS):
            return [_kept(pointer, at=at, by=by, note=note)]
        reason = pointer if isinstance(pointer, str) else "the dispatch row carries no preserved output"
        return [_unresolved("tool_output", reason, at=at, by=by, note=note)]
    return []


def _advisors_of(
    data: Mapping[str, Any], entry: Mapping[str, Any]
) -> tuple[tuple[str, ...], str]:
    """The advisors that answered inside one critic, and why some may be missing."""
    agent = entry.get("agent_id")
    if not isinstance(agent, str) or not payload_session_id(data):
        # A path built without both ids is the parent session's transcript.
        return (), "transcript was not read (no agent id or no session id names it)"
    path = transcript_file({**data, "agent_id": agent})
    if path is None:
        # Already a gap of the turn's own read: the payload names no transcript.
        return (), ""
    try:
        advisors, whole = advisors_inside(path)
    except OSError as exc:
        return (), f"transcript was not read ({type(exc).__name__})"
    return advisors, "" if whole else "transcript was read only at its end"


def _ai_stamp(data: dict[str, Any], entries: Sequence[Mapping[str, Any]]) -> tuple[dict[str, Any], list[str]]:
    """The critics' models, verbatim and in return order, each before the advisors that
    answered inside that critic, and the turn's versions."""
    models: list[str] = []
    gaps: list[str] = []
    for n, entry in enumerate(entries, start=1):
        label = critic_label(entry, n)
        model = entry.get("model")
        if not model:
            gaps.append(f"{label}'s model was not read")
        advisors, unread = _advisors_of(data, entry)
        if unread:
            gaps.append(f"{label}'s {unread}")
        for name in (model, *advisors):
            if name and name not in models:
                models.append(name)
    computed = compute_ai_stamp(data, plugin_root(), models=models)
    return computed.stamp, [*computed.gaps, *gaps]


def _abstain_text(gate: str, subject_text: str, entries: Sequence[Mapping[str, Any]], split: str) -> str:
    reasons = []
    for n, entry in enumerate(entries, start=1):
        reasons.append(
            f"{critic_label(entry, n)} {entry['verdict']}: {given_reason(entry)}"
        )
    return f"{question(gate, subject_text)} The fan-out ended ABSTAIN ({split}); " + "; ".join(reasons)


@dataclass
class RoundRecords:
    """What one closed fan-out's vote has left standing in its home.

    Attributes:
        determination_id: The determination of its SOUND or UNSOUND vote, or None.
        ticket_id: The question ticket of its ABSTAIN vote, or None.
        findings: ``[pattern, place]`` of each finding it opened a GAP ticket for.
    """

    determination_id: str | None = None
    ticket_id: str | None = None
    findings: list[list[str]] = field(default_factory=list)


def settled_since(
    home_name: str | None, session_id: str | None, standing: RoundRecords
) -> str | None:
    """Why a round's records are no longer its own to change, or None when they are.

    A determination the user superseded or withdrew, and a question ticket already closed, were
    settled after the vote, and a late reply never replaces that.

    Args:
        home_name: The home the round's records are in, as its dispatch names it.
        session_id: The session whose round it is.
        standing: What the round's vote left standing.

    Returns:
        The reason in words. A record that cannot be read is a reason too.
    """
    if standing.determination_id is None and standing.ticket_id is None:
        return None
    home = resolve_home(home_name, session_id)
    if isinstance(home, str):
        return home
    try:
        with record_hold(home, session_id=session_id) as hold:
            if standing.determination_id is not None:
                record = read_record(hold, "determination", standing.determination_id)
                for entry in record.get("history") or []:
                    if entry.get("kind") in ("supersession", "withdrawal"):
                        return f"{standing.determination_id} has had a {entry['kind']} since"
            if standing.ticket_id is not None:
                if is_closed(read_record(hold, "ticket", standing.ticket_id)):
                    return f"its question ticket {standing.ticket_id} is closed"
    except (RecordRefused, LockOrderError, OSError) as exc:
        return str(exc)
    return None


def newer_than_round(
    entries: Sequence[Any],
    gate: str,
    *,
    verdict_event_id: str,
    dispatch: Mapping[str, Any] | None,
    closed_at: datetime | None,
) -> str | None:
    """What the journal holds that is newer than a closed round, or None when nothing is.

    Rows of every session count. A verdict closes its gate on that artifact for whoever asked, so
    a round closed again after another session's dispatch would read as that dispatch's answer.
    Rows about another artifact are another question and do not count.

    Rotation moves the oldest rows out of the journal. While the round's own verdict is there,
    every row after it is too; once it is gone, a newer one may have gone with it, so that is
    a reason of its own.

    Args:
        entries: The rows of the round's journal, oldest first.
        gate: The round's gate.
        verdict_event_id: The round's own ``gate_verdict`` row.
        dispatch: The ``gate_dispatched`` row it answers, as
            ``lib.workflow_state.owed_gates.bind_dispatch`` returned it, or None for a gate
            that binds none.
        closed_at: When the round first closed; for a gate that binds none, a dispatch written
            after it is newer.

    Returns:
        The reason in words: the user's answer, a newer request, a newer verdict, or the
        round's own verdict no longer in the journal.
    """
    artifact = (dispatch or {}).get("artifact") or None
    known = {dispatch["event_id"]: artifact} if dispatch else None
    dispatches, verdicts = _newest_rows(entries, None, frozenset({gate}), known)
    if dispatch:
        about = (gate, _judged_file(artifact) if artifact else None)
        asked = dispatches.get(about)
        # A vote whose file is not known may be about this one.
        votes = [verdicts[key] for key in {about, (gate, None)} if key in verdicts]
        verdict = max(votes, key=lambda r: r["_ts"], default=None)
    else:
        asked = max(dispatches.values(), key=lambda r: r["_ts"], default=None)
        verdict = max(verdicts.values(), key=lambda r: r["_ts"], default=None)
    superseded = verdict is not None and verdict["event_id"] != verdict_event_id
    if superseded and is_user_answer(verdict["payload"]):
        return f"the user has answered {gate.upper()}"
    if asked is not None and (
        asked["event_id"] != dispatch["event_id"]
        if dispatch
        else closed_at is None or asked["_ts"] > closed_at
    ):
        return f"a newer {gate.upper()} round was requested (dispatch {asked['event_id']})"
    if superseded:
        return f"{gate.upper()} has a newer gate_verdict ({verdict['event_id']})"
    if verdict is None:
        return (
            f"its gate_verdict {verdict_event_id} has left the live journal, "
            "and a newer round could not be seen"
        )
    return None


def _close_standing_question(
    hold: Hold, standing: RoundRecords, determination_id: str, *,
    summary: str, verdict_row: dict[str, Any], deadline: Deadline,
) -> str:
    """Close the question ticket a round's undecided vote opened; the clause saying so."""
    tid = standing.ticket_id
    if tid is None:
        return ""
    settled = citation(
        "determination",
        {"home": hold.home.label, "id": determination_id},
        attached_at=hold.now,
        attached_by=hold.session_id,
        note="the vote with the late reply counted",
    )
    try:
        close_question(
            hold, tid, detail=f"a late critic reply decided the vote: {summary}",
            citations=[settled, verdict_row], deadline=deadline,
        )
    except RecordRefused as exc:
        # The determination stands: only the ticket was left as it was.
        hold.warnings.append(f"question ticket not closed: {exc}")
        return ""
    standing.ticket_id = None
    return f"; closed question ticket {tid}"


def write_gate_records(
    data: dict[str, Any],
    gate: str,
    entries: Sequence[Mapping[str, Any]],
    outcome: str,
    *,
    verdict_event_id: str,
    verdict_payload: Mapping[str, Any],
    dispatch: Mapping[str, Any],
    standing: RoundRecords | None = None,
) -> str:
    """Write what a completed G1-G5 fan-out settled, and say what was written.

    Args:
        data: The completing return's hook payload.
        gate: The gate, such as ``"g2"``.
        entries: The fan-out's tally entries, in return order.
        outcome: SOUND, UNSOUND or ABSTAIN.
        verdict_event_id: The ``event_id`` of the ``gate_verdict`` row just written.
        verdict_payload: That row's payload.
        dispatch: The ``gate_dispatched`` row the tally was bound to, as
            ``lib.workflow_state.owed_gates.bind_dispatch`` returned it: its
            ``home`` is where every record goes, and its ``artifact`` and
            ``preserved_output`` are what the critics judged.
        standing: What an earlier vote of this same round left standing, which this vote
            supersedes, closes or withdraws; changed in place to what stands after it. An
            empty one, or None, is a round that closes for the first time.

    Returns:
        A clause for the hook's line, starting ``; ``, or ``""`` for a gate
        that writes no record.
    """
    if gate not in DETERMINATION_GATES:
        return ""
    if standing is None:
        standing = RoundRecords()
    session = payload_session_id(data)
    home = resolve_home(dispatch.get("home"), session)
    if isinstance(home, str):
        return f"; no record written ({home})"
    deadline = Deadline(_BUDGET_S)
    judged = _judged(dispatch.get("artifact"))
    subject = _subject(judged)
    subject_text = judged or "none recorded"
    split = "/".join(entry["verdict"] for entry in entries)
    opener = {"kind": "journal_row", "home": home.label, "event_id": verdict_event_id}
    gaps: list[str] = []
    try:
        with record_hold(home, session_id=session) as hold:
            row = citation(
                "journal_row",
                {"home": home.label, "event_id": verdict_event_id},
                attached_at=hold.now,
                attached_by=session,
                note=f"the {gate.upper()} gate_verdict",
                payload_copy=dict(verdict_payload),
            )
            if outcome == "ABSTAIN" and standing.determination_id is not None:
                did = standing.determination_id
                tid = withdraw(
                    hold, did, withdrawer="gate", author=session,
                    reason=_abstain_text(gate, subject_text, entries, split),
                    citations=[row], deadline=deadline,
                )
                standing.determination_id, standing.ticket_id = None, tid
                written = f"; withdrew determination {did}; recorded question ticket {tid} to {hold.home.state_dir}"
            elif outcome == "ABSTAIN" and standing.ticket_id is not None:
                written = f"; question ticket {standing.ticket_id} stays open"
            elif outcome == "ABSTAIN":
                tid = open_ticket(
                    hold, kind="question", text=_abstain_text(gate, subject_text, entries, split),
                    by="gate_tally_writer", opener=opener, subject=subject, opened_citations=[row],
                )
                standing.ticket_id = tid
                written = f"; recorded question ticket {tid} to {hold.home.state_dir}"
            else:
                summary = f"{gate.upper()} {outcome} on {subject_text} ({split})"
                earlier = standing.determination_id
                stamp, gaps = _ai_stamp(data, entries)
                source, source_gap = source_stamp(subject, deadline)
                if source_gap:
                    gaps.append(source_gap)
                determined = write_determination(
                    hold,
                    decider="gate",
                    question=question(gate, subject_text),
                    alternatives=alternatives(entries),
                    answer=outcome,
                    rationale="; ".join(majority_reasons(entries, outcome)) or NOT_GIVEN,
                    subject=subject,
                    citations=[row, *_critic_citations(hold, entries), *_judged_citations(hold, gate, dispatch)],
                    ai_stamp=stamp,
                    source_stamp=source,
                    summary=summary,
                    supersedes=[earlier] if earlier else [],
                    author=session if earlier else None,
                    deadline=deadline,
                )
                standing.determination_id = determined.determination_id
                tickets = []
                if outcome == "UNSOUND":
                    for finding in distinct_findings(entries, _finding_subject):
                        cited = [finding.pattern, finding.subject["value"]]
                        if cited in standing.findings:
                            continue
                        tickets.append(
                            open_ticket(
                                hold,
                                kind="work",
                                text=f"[GAP: {finding.pattern}] {finding.reason} at {finding.scope} ({gate.upper()} UNSOUND)",
                                by="gate_tally_writer",
                                opener=opener,
                                subject=finding.subject,
                                opened_citations=[row],
                            )
                        )
                        standing.findings.append(cited)
                # The ids are named: the hold places one in-file locator per GAP ticket.
                named = f" ({', '.join(tickets)})" if tickets else ""
                written = (
                    f"; recorded determination {determined.determination_id}"
                    f" and {len(tickets)} GAP ticket(s){named} to {hold.home.state_dir}"
                )
                if earlier:
                    written += f"; superseded determination {earlier}"
                written += _close_standing_question(
                    hold, standing, determined.determination_id,
                    summary=summary, verdict_row=row, deadline=deadline,
                )
            gaps += hold.warnings
    except (RecordRefused, LockOrderError, OSError) as exc:
        return f"; no record written ({type(exc).__name__}: {exc})"
    return written + (f" ({'; '.join(gaps)})" if gaps else "")
