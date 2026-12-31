#!/usr/bin/env python3
"""The question recorder: log every call of the question tool, answered or dismissed.

Captures the question text, options, and user answer for each
``AskUserQuestion`` tool call so the user can audit which questions were
asked and how they were answered.

**Four events.** Every call's input is kept as issued on PreToolUse (below).
An answered call is recorded on PostToolUse, on the
``AskUserQuestion`` matcher. A call the user dismissed fires no PostToolUse,
so the hook also runs with ``--event UserPromptSubmit`` and ``--event
SessionEnd`` and reconstructs it from the transcript's turn that just ended:
the row it gets is dated when the user dismissed it, marked ``dismissed``,
keyed by the call's ``tool_use_id`` (a call that already has a row is
skipped) and holds no answers, and each question its framing marks as a
determination opens a question ticket, as an unanswered question does. Such
a row gets no journal pointer: each ticket's own open row records it. At a
prompt the model is told which tickets were opened; at a session's end
nobody is listening.

Storage:

  * **The row**: one JSONL row appended to ``questions.jsonl`` in the
    session's Session folder, whatever workflow the session is running. The
    side-state package says where that folder is (the observability
    override, else the workspace root, else the temp fallback); this hook
    owns the file's name, the row's shape and the rotation. The row is
    written whatever the observability switch says.
  * **A payload that names no session**: nothing is written, and the system
    message says so. The row is never filed under an id the environment
    named, which can be another session's.
  * **When a workflow is active**: also append a
    ``progress{kind: "question_answered"}`` event to the workflow journal
    via ``append_journal_event``, and only once the row is written, so the
    journal never points at a row that does not exist. The journal entry
    omits the question text — only counts and the row's id — so the YAML
    stays compact; the full content is the row with that id.

**A framed question settles something.** When the asker attached a framing
in ``tool_input.metadata.source`` (``lib/workflow_state/framing.py`` says
what it holds), each question it frames is recorded once the row is written,
never without the row. Metadata that is not an object, or carries no
``source``, is named on the line.

**An answer that arrives without metadata.** A remote client (Remote Control)
rebuilds the input it hands back from what it rendered, so ``metadata`` is
absent and each question loses ``multiSelect``. So on PreToolUse, before the
tool runs, this hook keeps every call's input as issued -- its ``questions``,
and its ``metadata`` when it has that key -- in the side-state slot
``ISSUED_QUESTIONS`` under the call's ``tool_use_id``, and never decides
whether the question is asked. When ``tool_input`` has no ``metadata`` key at
all, the framing and the questions are read from that kept input first; a
kept input without ``metadata`` is an ordinary unframed question, and no row
is read. With no kept input, or one that cannot be read, they are read from
the call's own row in the transcript when it is there
(``lib/ai_stamp.py::find_call_input``). On a Remote Control answer that row
has been seen not to be readable yet when this hook runs, and the call then
stays unframed. The line names the source, or why the call stays unframed.
A ``metadata`` key that is present, malformed or ``null``, is read as it is.
A dismissed call is read from its row already, never from a kept input.
Nothing removes a kept input: it lasts as long as the Session folder.
Each framed question is recorded as follows:

  * an answer is the user's **determination**, with its ``decision`` pointer
    row, in the home the framing names or else the one whose workflow flag
    the session owns; with neither, the question is skipped and the line
    says so. The recommended mark is the card's ``(Recommended)`` suffix,
    kept on the alternative, and a picked option is recorded without it;
    the rationale is the user's notes, else ``not given``; an answer, or
    the part of one, that matches no option is the user's own text. A
    re-ask's citation of an old row stands only if this question reproduces
    a question of that row.
  * the reserved "Leave open" option, among other picks too, or no answer at
    all opens a **question ticket** instead, opened by the question recorder
    and naming this row as its opener.
  * a question that names determinations amends them: an answer supersedes
    them, the withdraw option withdraws them and opens their question
    again, and the correct option replaces one's subject. "Leave open", or
    any other answer to a correction, changes nothing.

The hook knows its session, so it writes the session id and the AI stamp
itself. All of that work shares one deadline, under the registration's
timeout; what it cuts is written as a gap and named on the line. The line
names every record written and every question skipped, and goes to the
model too, which cites a determination when it closes a ticket.

Subagents do not normally have ``AskUserQuestion`` in their tool allowlist,
so this hook captures essentially every user-facing question without any
subagent-aware special-casing. The hook does check ``tool_name`` exactly
to remain inert for any non-AskUserQuestion invocation.

Always exits 0. The hook is informational; failing the tool call would
discard a user response.

The PostToolUse registration's ``AskUserQuestion`` matcher names a tool the
runtime defines, and no file lists the runtime's tool names, so no test can
check that name against a source. ``tests/test_parity_guard.py`` checks that
registration itself instead.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.ai_stamp import compute_ai_stamp, find_call_input, plugin_root, transcript_file  # noqa: E402
from lib.hook_utils import (  # noqa: E402
    emit_hook_output,
    emit_noop,
    push_warning,
    read_stdin,
    run_hook_main,
)
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.private_files import make_private_folder, private_opener  # noqa: E402
from lib.side_state import ISSUED_QUESTIONS, rotate_log, side_state  # noqa: E402
from lib.transcript_tail import dismissed_questions  # noqa: E402
from lib.workflow_state import (  # noqa: E402
    WorkflowContext,
    append_journal_event,
)
from lib.workflow_state import record_writer  # noqa: E402
from lib.workflow_state.framing import FramedEntry, read_framing  # noqa: E402
from lib.workflow_state.held_claims import ticket_names  # noqa: E402
from lib.workflow_state.workspace_file import place_subject  # noqa: E402

_LOG_FILENAME = "questions.jsonl"

#: The events this hook is registered on: every call's input as issued at PreToolUse; an answered
#: call at PostToolUse; a dismissed one, which fires no PostToolUse, at the next prompt or at the
#: session's end.
_EVENTS = ("PreToolUse", "PostToolUse", "UserPromptSubmit", "SessionEnd")

#: One budget for everything a framed call adds after the row: the read of the call's transcript
#: row when the answer arrived without its metadata, the AI stamp's wait for that row, the git
#: calls of each source stamp and the cited rows' reads. The PostToolUse
#: registration is 15 s, and a hook cannot report its own timeout, so the work stops well short.
#: A dismissed call reaches none of that work: it opens question tickets only, at the next prompt
#: (registered with 5 s) or at the session's end (the 1.5 s those hooks share).
_FRAMED_DEADLINE_S = 10.0

#: How long a read of the question call's transcript row waits for the row, at most: the read of
#: its framing when the answer arrived without one, and the AI stamp's.
_ROW_WAIT_S = 1.0

#: The suffix the question tool's card shows on the recommended option's label.
_RECOMMENDED = "(Recommended)"

#: The bound the record-durability append-logs already carry. The Question
#: record is not a side-state slot -- no hook reads it back as state (this one
#: reads a single row by its id, for a re-ask that cites it), and this hook
#: owns its name, its rows and its rotation -- so no slot bounds it, and the
#: files it replaced reached 2.90 MB across three with nothing bounding them.
#: ``rotate_log`` lends it the one rotation implementation instead of a second
#: copy living here.
_LOG_MAX_BYTES = 5 * 1024 * 1024
_LOG_BACKUPS = 5


def _build_record(
    *,
    session_id: str,
    questions: list[dict[str, Any]],
    answers: dict[str, Any],
    annotations: dict[str, Any] | None,
    ctx: WorkflowContext | None,
    record_id: str,
    ts: str | None = None,
    dismissed_call: str | None = None,
) -> dict[str, Any]:
    """Shape a single JSONL record. Order is stable for diff-friendly output.

    ``session_id`` is the payload's, never an ambient id: a payload that
    names no session writes no row at all.

    Args:
        session_id: The payload's session id.
        questions: The call's questions.
        answers: Its answers, keyed by question text; empty for a dismissed call.
        annotations: Its annotations, or None.
        ctx: The workflow this session runs, or None.
        record_id: The row's id.
        ts: When the user was asked and answered or dismissed; now when None.
        dismissed_call: The ``tool_use_id`` of a call the user dismissed, which the row is
            reconstructed for and keyed by; None for an answered call.

    Returns:
        The row.
    """
    record: dict[str, Any] = {
        "id": record_id,
        "ts": ts or datetime.now(timezone.utc).isoformat(),
        "session_id": session_id,
        "questions": questions,
        "answers": answers,
        "active_workflow": ctx is not None,
    }
    if ctx is not None:
        record["workflow"] = ctx.workflow
        record["phase"] = ctx.phase
        record["protocol_dir"] = ctx.protocol_dir
    if annotations:
        record["annotations"] = annotations
    if dismissed_call is not None:
        record["dismissed"] = True
        record["tool_use_id"] = dismissed_call
    return record


def _append_jsonl(folder: Path, record: dict[str, Any]) -> tuple[Path, str | None]:
    """Append the record to ``<folder>/questions.jsonl``.

    Creates ``folder`` if it does not exist and rotates the log first, so
    the file the record lands in is inside :data:`_LOG_MAX_BYTES`.

    This returned a bare ``Path | None`` until hook-review ticket 29, and the
    caller rendered a ``None`` as ``recorded ... to (no log dir)`` — the same
    words it used when no directory could be resolved. Two unrelated
    outcomes, one message, and the message claimed a record either way. The
    path is therefore returned **whether or not the write succeeded**, so a
    failure can name the file it could not write.

    Args:
        folder: The session's Session folder. Need not exist.
        record: One JSONL record.

    Returns:
        ``(log_path, error)`` — ``error`` is None on success, else the
        ``OSError``'s text. The hook never fails the tool call, so the error
        is reported through the system message rather than raised.
    """
    log_path = folder / _LOG_FILENAME
    try:
        make_private_folder(folder)
        rotate_log(log_path, max_bytes=_LOG_MAX_BYTES, backups=_LOG_BACKUPS)
        line = json.dumps(record, sort_keys=True, ensure_ascii=False)
        with open(log_path, "a", encoding="utf-8", opener=private_opener) as f:
            f.write(line + "\n")
        return log_path, None
    except OSError as exc:
        return log_path, str(exc)


def _journal_question_answered(
    *,
    ctx: WorkflowContext,
    record_id: str,
    question_count: int,
    answer_count: int,
    session_id: str | None = None,
) -> bool:
    """Append a compact ``progress{kind: question_answered}`` journal event.

    Returns:
        True when the event was appended; False when the journal rejected it.
        The caller must not report a write it did not make.
    """
    return append_journal_event(
        ctx.protocol_dir,
        event_type="progress",
        payload={
            "kind": "question_answered",
            "record_id": record_id,
            "question_count": question_count,
            "answer_count": answer_count,
        },
        workflow=ctx.workflow,
        phase=ctx.phase,
        session_id=session_id,
    )


def _unmarked(label: str) -> tuple[str, bool]:
    """A card label without its ``(Recommended)`` suffix, and whether it carried one."""
    stripped = label.rstrip()
    if stripped.endswith(_RECOMMENDED):
        return stripped[: -len(_RECOMMENDED)].rstrip(), True
    return label, False


def _options(question: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        o for o in question.get("options") or [] if isinstance(o, dict) and isinstance(o.get("label"), str)
    ]


def alternatives(entry: FramedEntry, where: str) -> list[dict[str, Any]]:
    """The question's options as the determination keeps them, with one recommended mark.

    Each option's text is its label without the card's ``(Recommended)`` suffix, and its
    argument is its description. The card's mark wins; the framing's ``recommended`` marks an
    option only when the card marks none, and either way a disagreement is warned about.

    Args:
        entry: The framed question.
        where: How the line names the question.

    Returns:
        ``{text[, argument][, recommended]}`` per option, in the card's order.
    """
    built: list[dict[str, Any]] = []
    card_marked: list[int] = []
    for option in _options(entry.question):
        text, marked = _unmarked(option["label"])
        alt: dict[str, Any] = {"text": text}
        if isinstance(option.get("description"), str) and option["description"]:
            alt["argument"] = option["description"]
        if marked:
            card_marked.append(len(built))
        built.append(alt)
    if len(card_marked) > 1:
        push_warning(f"{where}: the card marks {len(card_marked)} options recommended; only the first is kept")
    wanted = entry.recommended
    named = next(
        (i for i, o in enumerate(_options(entry.question)) if wanted in (o["label"], built[i]["text"])),
        None,
    )
    if card_marked:
        built[card_marked[0]]["recommended"] = True
        if wanted is not None and named != card_marked[0]:
            push_warning(
                f"{where}: the card marks '{built[card_marked[0]]['text']}' recommended; the "
                f"framing's '{wanted}' is not kept"
            )
    elif wanted is not None and named is None:
        push_warning(f"{where}: the framing's recommended '{wanted}' names no option; not kept")
    elif named is not None:
        built[named]["recommended"] = True
        push_warning(
            f"{where}: '{built[named]['text']}' is marked recommended from the framing; the user "
            "did not see the mark"
        )
    return built


def answer_parts(answer: str, labels: list[str]) -> tuple[list[str], list[str], str]:
    """Split an answer into the options it picks and the text the user typed.

    A multi-select answer joins its picks with ``", "``, and a label may itself hold one, so the
    longest run of parts that is a label is taken first.

    Args:
        answer: The answer as the tool returned it.
        labels: The question's option labels.

    Returns:
        The labels picked, the parts that match no label, and the answer as a determination
        records it: in the same order, each picked option without the card's ``(Recommended)``
        suffix, so it reads as that alternative's text; typed text is kept as typed.
    """
    parts = answer.split(", ")
    picked: list[str] = []
    own: list[str] = []
    recorded: list[str] = []
    i = 0
    while i < len(parts):
        for j in range(len(parts), i, -1):
            candidate = ", ".join(parts[i:j])
            if candidate in labels:
                picked.append(candidate)
                recorded.append(_unmarked(candidate)[0])
                i = j
                break
        else:
            own.append(parts[i])
            recorded.append(parts[i])
            i += 1
    return picked, own, ", ".join(recorded)


def _rationale(annotations: dict[str, Any], question_text: str) -> str:
    note = annotations.get(question_text)
    notes = note.get("notes") if isinstance(note, dict) else None
    return notes if isinstance(notes, str) and notes.strip() else "not given"


class _Call:
    """What every framed question of one call shares: the row, the session and one deadline."""

    def __init__(
        self, data: dict[str, Any], session_id: str, record_id: str, dismissed: bool = False
    ) -> None:
        self.data = data
        self.session_id = session_id
        self.record_id = record_id
        #: A dismissed call is reconstructed, possibly more than once: its question opens a ticket
        #: only when no ticket names its row and its text yet.
        self.dismissed = dismissed
        self.deadline = record_writer.Deadline(_FRAMED_DEADLINE_S)
        self._ai_stamp: dict[str, Any] | None = None
        #: ``(header, ticket id)`` of each question ticket an unanswered question opened.
        self.opened: list[tuple[str, str]] = []
        #: ``question N: <gap>`` for each source stamp not computed for a subject naming a file:
        #: the asker hears these, not only the user, so it can correct the subject.
        self.gaps: list[str] = []

    def ai_stamp(self) -> dict[str, Any]:
        """The question call's AI stamp, computed once for every determination of the call."""
        if self._ai_stamp is None:
            computed = compute_ai_stamp(
                self.data, plugin_root(), wait_s=min(_ROW_WAIT_S, self.deadline.remaining())
            )
            for gap in computed.gaps:
                push_warning(f"AI stamp partial: {gap}")
            self._ai_stamp = computed.stamp
        return self._ai_stamp

    @property
    def opener(self) -> dict[str, str]:
        """This call's row, as the opener of a ticket it opens."""
        return {"kind": "question_record", "row_id": self.record_id, "log": self.session_id}

    def user_citation(self, hold: record_writer.Hold) -> dict[str, Any]:
        """The user's answer, as an amendment made for the user cites it."""
        return record_writer.citation(
            "question_record",
            {"row_id": self.record_id, "log": self.session_id},
            attached_at=hold.now,
            attached_by="user",
        )


def _citations(call: _Call, entry: FramedEntry, hold: record_writer.Hold, where: str) -> list[dict[str, Any]]:
    kept, dropped = record_writer.check_citations(
        entry.citations, attached_at=hold.now, attached_by=call.session_id
    )
    for problem in dropped:
        head, _, reason = problem.partition(": ")
        push_warning(f"{where}: {head} dropped: {reason}")
    if entry.reask is not None:
        row_id = entry.reask["row_id"]
        row = record_writer.find_question_row(entry.reask)
        if isinstance(row, str):
            push_warning(f"{where}: the re-ask's citation of row {row_id} refused: {row}")
        elif not record_writer.reproduces(row, entry.question, entry.leave_open):
            push_warning(
                f"{where}: the re-ask's citation of row {row_id} refused: it does not reproduce "
                "a question of that row"
            )
        else:
            kept.append(
                record_writer.citation(
                    "question_record", entry.reask, attached_at=hold.now, attached_by=call.session_id
                )
            )
    return kept


def record_framed_question(
    call: _Call, entry: FramedEntry, answers: dict[str, Any], annotations: dict[str, Any]
) -> str:
    """Record one framed question: a determination, a question ticket, an amendment or nothing.

    Args:
        call: What the call's framed questions share.
        entry: The framed question.
        answers: The call's answers, keyed by question text.
        annotations: The call's annotations, keyed by question text.

    Returns:
        The clause the line carries for this question.
    """
    where = f"question {entry.index + 1}"
    home = record_writer.resolve_home(entry.home, call.session_id)
    if isinstance(home, str):
        return f"{where} not recorded: {home}"
    question_text = entry.question.get("question", "")
    answer = answers.get(question_text)
    labels = [o["label"] for o in _options(entry.question)]
    picked, own, recorded = answer_parts(answer, labels) if isinstance(answer, str) else ([], [], "")
    hold = None
    try:
        with record_writer.record_hold(home, session_id=call.session_id) as hold:
            clause = _write_framed(
                call, entry, hold, where, answer, picked, own, recorded, annotations
            )
    except record_writer.RecordRefused as exc:
        clause = f"{where} not recorded: {exc}"
    except OSError as exc:  # it can come after a first write landed, such as before a gap's ticket
        clause = f"{where} not recorded, or only in part: {type(exc).__name__}: {exc}"
    for warning in hold.warnings if hold else ():
        push_warning(f"{where}: {warning}")
    return clause


def _ticket_opened_by(hold: record_writer.Hold, opener: dict[str, str], text: str) -> str | None:
    """The id of a ticket in the held home that this opener opened for this question, if any.

    Read under the home's record lock, so two runs reconstructing one dismissed call open one
    ticket between them. When none is found, a ticket file that cannot be read is named in a
    warning on the hold: it may be the one. A tickets folder that cannot be listed refuses the act.
    """
    try:
        names = ticket_names(hold.home.protocol_dir)
    except OSError as exc:
        raise record_writer.RecordRefused(
            f"tickets folder of {hold.home.label} not listed ({type(exc).__name__}: {exc}), so "
            f"whether a ticket already asks this question is not known{record_writer.listing_remedy(exc)}"
        ) from None
    unreadable: list[str] = []
    for name in names:
        try:
            ticket = record_writer.read_record(hold, "ticket", name[: -len(".yaml")])
        except record_writer.RecordRefused:
            unreadable.append(name)
            continue
        if ticket.get("opener") == opener and ticket.get("text") == text:
            return str(ticket.get("id"))
    if unreadable:
        hold.warnings.append(
            f"{len(unreadable)} ticket file(s) unreadable, so whether one already asks this "
            f"question is not known: {', '.join(unreadable)}"
        )
    return None


def _write_framed(
    call: _Call,
    entry: FramedEntry,
    hold: record_writer.Hold,
    where: str,
    answer: Any,
    picked: list[str],
    own: list[str],
    recorded: str,
    annotations: dict[str, Any],
) -> str:
    home = hold.home.label
    question_text = entry.question.get("question", "")
    # The subject's file is stored from the Workspace root, and the asker is told the form.
    subject, placed = place_subject(entry.subject, record_writer.workspace_root())
    placing = f"; subject file {placed.note}" if placed is not None and placed.note else ""
    left_open = entry.leave_open is not None and entry.leave_open in picked
    if not isinstance(answer, str) or left_open:
        how = "unanswered" if not isinstance(answer, str) else "left open"
        if entry.targeted:
            return f"{where}: {how}; its targets are unchanged"
        if call.dismissed:
            existing = _ticket_opened_by(hold, call.opener, question_text)
            if existing is not None:
                return f"{where}: {how}, question ticket {existing} in {home} already open"
        tid = record_writer.open_ticket(
            hold, kind="question", text=question_text, by="question_recorder",
            opener=call.opener, subject=subject,
        )
        call.opened.append((str(entry.question.get("header") or question_text) + placing, tid))
        others = [p for p in picked if p != entry.leave_open] + own
        beside = f" beside {', '.join(repr(p) for p in others)}" if left_open and others else ""
        return f"{where}: {how}, question ticket {tid} in {home}{beside}{placing}"

    if entry.correct is not None:
        target = entry.correct["determination_id"]
        if answer != entry.correct["option_label"]:
            return f"{where}: {answer!r} leaves {target} as it is"
        gap = record_writer.correct_subject(
            hold, target, subject, corrector="user", author="user",
            reason=_rationale(annotations, question_text), citations=[call.user_citation(hold)],
            deadline=call.deadline,
        )
        _stamp_gap(call, where, gap, placed is not None)
        return f"{where}: corrected the subject of {target} in {home}{placing}"

    if entry.withdraw is not None and answer == entry.withdraw:
        done = []
        for target in entry.supersedes:
            tid = record_writer.withdraw(
                hold, target, withdrawer="user", author="user",
                reason=_rationale(annotations, question_text), citations=[call.user_citation(hold)],
            )
            done.append(f"withdrew {target}; question ticket {tid} in {home}")
        return f"{where}: " + "; ".join(done)

    stamp, gap = record_writer.source_stamp(subject, call.deadline)
    _stamp_gap(call, where, gap, placed is not None)
    citations = _citations(call, entry, hold, where)
    cited = record_writer.place_file_citations(hold, citations, call.deadline)
    written = record_writer.write_determination(
        hold,
        decider="user",
        question=question_text,
        alternatives=alternatives(entry, where),
        answer=recorded,
        rationale=_rationale(annotations, question_text),
        subject=subject,
        citations=citations,
        ai_stamp=call.ai_stamp(),
        source_stamp=stamp,
        summary=entry.summary or f"{entry.question.get('header', '')}: {recorded}",
        question_record_id=call.record_id,
        own_answer=", ".join(own) if own else None,
        open_discrepancy=entry.open_discrepancy,
        gaps=entry.gaps,
        supersedes=entry.supersedes,
        author="user",
        author_citations=[call.user_citation(hold)] if entry.supersedes else (),
    )
    clause = f"{where}: determination {written.determination_id} in {home}"
    if written.superseded_ids:
        clause += f", superseding {', '.join(written.superseded_ids)}"
    if written.gap_ticket_ids:
        clause += f", gap question ticket(s) {', '.join(written.gap_ticket_ids)}"
    return clause + placing + "".join(f"; {note}" for note in cited)


def _stamp_gap(call: _Call, where: str, gap: str | None, names_a_file: bool) -> None:
    """Report a source stamp not computed: on the user's line, and to the asker when a file was named.

    A subject naming no file has nothing the asker could correct, so its gap stays on the line.
    """
    if gap is None:
        return
    push_warning(f"{where}: {gap}")
    if names_a_file:
        call.gaps.append(f"{where}: {gap}")


def _keep_issued() -> None:
    """Keep a question call's input as issued, on PreToolUse, under its ``tool_use_id``.

    A PreToolUse hook finishes before the tool runs, so what it writes is on disk before any
    answer, which a remote client hands back without the call's ``metadata``. The kept input is
    the call's ``questions``, and its ``metadata`` only when the call has that key, so a kept
    input without the key says the call carried none. The hook never decides whether the
    question is asked: its output is a line for the user alone.
    """
    data = read_stdin()
    tool_name = data.get("tool_name", "")
    if tool_name != "AskUserQuestion":
        emit_noop("PreToolUse", f"non-AskUserQuestion tool ({tool_name or 'unknown'})")
        return
    tool_input = data.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        emit_noop("PreToolUse", "AskUserQuestion payload shape unexpected")
        return
    tool_use_id = data.get("tool_use_id")
    why = None
    if payload_session_id(data) is None:
        why = "the hook input names no session"
    elif not isinstance(tool_use_id, str) or not tool_use_id:
        why = "the hook input names no call id"
    else:
        issued: dict[str, Any] = {"questions": tool_input.get("questions")}
        if "metadata" in tool_input:
            issued["metadata"] = tool_input["metadata"]
        text = json.dumps(issued, ensure_ascii=False, default=str)
        change = side_state(data).update(ISSUED_QUESTIONS, lambda _previous: text, key=tool_use_id)
        if not change.applied:
            why = "the store refused the write"
    if why is not None:
        emit_hook_output("PreToolUse", system_message=f"[ivy-question] issued call input not recorded ({why})")
        return
    emit_hook_output(
        "PreToolUse",
        system_message=(
            f"[ivy-question] recorded 1 issued call input ({tool_use_id}) to side-state slot ISSUED_QUESTIONS"
        ),
    )


def _kept_input(data: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """The call's input as the PreToolUse run kept it.

    Args:
        data: The hook payload.

    Returns:
        The kept input and an empty string; else ``None`` and the words that say why there is
        none to read.
    """
    tool_use_id = data.get("tool_use_id")
    text = None
    if isinstance(tool_use_id, str) and tool_use_id:
        text = side_state(data).read(ISSUED_QUESTIONS, key=tool_use_id)
    if text is None:
        return None, "no input was kept at PreToolUse"
    try:
        kept = json.loads(text)
    except ValueError:
        kept = None
    if not isinstance(kept, dict):
        return None, "the input kept at PreToolUse could not be read"
    return kept, ""


def _issued_input(data: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """The call's input as issued, for an answer handed back without ``metadata``.

    A remote client rebuilds the input from what it rendered, dropping ``metadata``. The input
    the PreToolUse run kept is read first; with none, or one that cannot be read, the call's own
    transcript row, which is not always on disk yet when this hook runs. The row's wait is the
    call's first work, at the start of its deadline.

    Args:
        data: The hook payload.

    Returns:
        The issued input when it carries a ``metadata`` key, with the clause naming where it was
        read; else ``None`` and the clause that says why the call stays unframed.
    """
    kept, missing = _kept_input(data)
    if kept is not None:
        if "metadata" not in kept:
            return None, "unframed: the call carried no metadata"
        return kept, "framing read from the call as issued, kept at PreToolUse: the answer arrived without metadata"
    transcript = transcript_file(data)
    tool_use_id = data.get("tool_use_id")
    if transcript is None or not isinstance(tool_use_id, str) or not tool_use_id:
        return None, (
            f"unframed: the answer carried no metadata, {missing}, and the hook input names no transcript row to read"
        )
    issued = find_call_input(transcript, tool_use_id, wait_s=_ROW_WAIT_S)
    if issued is None:
        return None, (
            f"unframed: the answer carried no metadata, {missing}, and the call's transcript row was not found "
            f"within {_ROW_WAIT_S:.1f} s"
        )
    if "metadata" not in issued:
        return None, f"unframed: the call carried no metadata, nor does its transcript row; {missing}"
    return issued, f"framing read from the call's transcript row: the answer arrived without metadata; {missing}"


def record_framing(
    data: dict[str, Any],
    *,
    questions: list[Any],
    answers: dict[str, Any],
    annotations: dict[str, Any],
    session_id: str,
    record_id: str,
    opened: list[tuple[str, str]] | None = None,
    dismissed: bool = False,
    gaps: list[str] | None = None,
) -> tuple[list[str], bool]:
    """Read a call's framing and record each question it frames.

    Args:
        data: The hook payload, or for a dismissed call the payload with the call's own
            ``tool_input`` and ``tool_use_id``.
        questions: The call's questions.
        answers: Its answers, keyed by question text.
        annotations: Its annotations, keyed by question text.
        session_id: The payload's session id.
        record_id: The id of the row this call wrote, which every record cites.
        opened: When given, ``(header, ticket id)`` of each question ticket an unanswered
            question opened is appended to it.
        dismissed: The call was dismissed and is being reconstructed: a question whose ticket
            this row already opened opens no second one.
        gaps: When given, ``question N: <gap>`` of each source stamp not computed for a subject
            naming a file is appended to it, for the asker's context.

    Returns:
        The line's clauses, and whether the call carried a framing at all.
    """
    tool_input = data.get("tool_input") or {}
    # Built first, so the call's one deadline also counts the read of its transcript row below.
    call = _Call(data, session_id, record_id, dismissed=dismissed)
    clauses: list[str] = []
    if dismissed or "metadata" in tool_input:
        metadata = tool_input.get("metadata")
    else:
        issued, source_clause = _issued_input(data)
        clauses.append(source_clause)
        if issued is None:
            return clauses, False
        metadata = issued["metadata"]
        if isinstance(issued.get("questions"), list):
            questions = issued["questions"]
    # Metadata that cannot carry a framing is named, so the asker learns its
    # framing was lost.
    if metadata is not None and not isinstance(metadata, dict):
        clauses.append(f"framing not read: metadata is a {type(metadata).__name__}, not an object")
        return clauses, True
    if isinstance(metadata, dict) and "source" not in metadata:
        clauses.append("framing not read: metadata carries no source")
        return clauses, True
    source = metadata.get("source") if isinstance(metadata, dict) else None
    read = read_framing(source, questions)
    if read.problem is not None:
        clauses.append(f"framing not read: {read.problem}")
    if read.unknown_keys:
        clauses.append(f"framing keys dropped: {', '.join(read.unknown_keys)}")
    for problem in read.malformed:
        head, _, reason = problem.partition(": ")
        clauses.append(f"{head} not framed: {reason}")
    for problem in read.dropped:
        push_warning(f"{problem}; dropped")
    for entry in read.entries:
        clauses.append(record_framed_question(call, entry, answers, annotations))
    if opened is not None:
        opened.extend(call.opened)
    if gaps is not None:
        gaps.extend(call.gaps)
    return clauses, read.present or read.problem is not None


def _dismissed_row_id(tool_use_id: str) -> str:
    """The row id a dismissed call's row gets: the same for every run that reconstructs the call.

    Two runs that read one dismissal (the next prompt's and the session end's, racing) then write
    rows with one id, and the tickets they open, keyed by that row and the question, are one.
    """
    return hashlib.sha256(tool_use_id.encode("utf-8")).hexdigest()[:12]


def _recorded_calls(log_path: Path) -> set[str]:
    """The dismissed calls this session's Question record already holds a row for.

    Only the current file is read, not its rotated generations: the reconstruction reads one turn,
    and the row a turn's dismissal gets is written at that turn's next prompt or at the session's
    end, long before 5 MiB more rows could rotate it away. A damaged line is passed over: it hides
    no other row.
    """
    try:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return set()
    found: set[str] = set()
    for line in lines:
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(row, dict) and isinstance(row.get("tool_use_id"), str):
            found.add(row["tool_use_id"])
    return found


def _reconstruct(event: str) -> None:
    """Record the question calls the user dismissed in the turn that just ended.

    A dismissed call fires no PostToolUse, so this runs at the next prompt and at the session's
    end and reads the turn from the transcript (``lib/transcript_tail.py``). Each dismissed call
    not yet in the Question record gets its row, dated when the user dismissed it, marked
    ``dismissed`` and keyed by its ``tool_use_id``, with no answers; then each question its framing
    makes a determination opens a question ticket, as an unanswered question does, naming that row
    as its opener. A call that already has its row is read again for its tickets alone: a run cut
    short between the row and a ticket leaves that ticket to the next run that reads the turn, and
    a ticket already open is not opened twice. No journal pointer is written: each ticket's own
    open row is the journal's record. At a prompt the model is told which tickets were opened; at
    the session's end nobody is there.

    Args:
        event: ``UserPromptSubmit`` or ``SessionEnd``.
    """
    data = read_stdin()
    session_id = payload_session_id(data)
    folder = side_state(data).session_folder() if session_id is not None else None
    if session_id is None or folder is None:
        emit_noop(event, "the hook input names no session — no dismissed question read")
        return
    transcript = transcript_file(data)
    if transcript is None:
        emit_noop(event, "the hook input names no transcript — no dismissed question read")
        return
    prompt_id = data.get("prompt_id")
    try:
        found = dismissed_questions(transcript, prompt_id if isinstance(prompt_id, str) else None)
    except FileNotFoundError:
        emit_noop(event, "the transcript is not on disk yet — no dismissed question read")
        return
    except OSError as exc:
        emit_hook_output(
            event, system_message=f"[ivy-question] transcript not read ({exc}); no dismissed question read"
        )
        return
    if not found:
        emit_noop(event, "no question dismissed in the turn that ended")
        return

    ctx = WorkflowContext.current(session_id=session_id)
    recorded = _recorded_calls(folder / _LOG_FILENAME)
    parts: list[str] = []
    opened: list[tuple[str, str]] = []
    wrote = failed = False
    for dismissal in found:
        questions = dismissal.input.get("questions")
        questions = questions if isinstance(questions, list) else []
        record_id = _dismissed_row_id(dismissal.tool_use_id)
        if dismissal.tool_use_id in recorded:
            head = f"dismissed call {dismissal.tool_use_id} already recorded (id={record_id})"
        else:
            record = _build_record(
                session_id=session_id,
                questions=questions,
                answers={},
                annotations=None,
                ctx=ctx,
                record_id=record_id,
                ts=dismissal.rejected_at,
                dismissed_call=dismissal.tool_use_id,
            )
            log_path, write_error = _append_jsonl(folder, record)
            if write_error is not None:
                failed = True
                parts.append(
                    f"dismissed call {dismissal.tool_use_id} NOT recorded: JSONL write FAILED at "
                    f"{log_path}: {write_error}"
                )
                continue
            wrote = True
            recorded.add(dismissal.tool_use_id)
            head = (
                f"recorded dismissed call {dismissal.tool_use_id} ({len(questions)} question(s), "
                f"no answer) to {log_path} (id={record_id})"
            )
        clauses, _ = record_framing(
            {**data, "tool_input": dismissal.input, "tool_use_id": dismissal.tool_use_id},
            questions=questions,
            answers={},
            annotations={},
            session_id=session_id,
            record_id=record_id,
            opened=opened,
            dismissed=True,
        )
        parts.append("; ".join([head, *clauses]))

    if not (wrote or failed or opened):
        emit_noop(event, " | ".join(parts))
        return
    context = None
    if opened and event == "UserPromptSubmit":
        context = (
            "[ivy-question] Recorded as open, from a framed question the user dismissed in the "
            "previous turn: " + ", ".join(f"question ticket {tid} ({header})" for header, tid in opened) + "."
        )
    emit_hook_output(event, system_message="[ivy-question] " + " | ".join(parts), additional_context=context)


def _record_answered() -> None:
    """Record an answered call, on PostToolUse."""
    data = read_stdin()
    tool_name = data.get("tool_name", "")
    if tool_name != "AskUserQuestion":
        emit_noop("PostToolUse", f"non-AskUserQuestion tool ({tool_name or 'unknown'})")
        return

    tool_input = data.get("tool_input", {}) or {}
    tool_response = data.get("tool_response", {}) or {}
    if not isinstance(tool_input, dict) or not isinstance(tool_response, dict):
        emit_noop("PostToolUse", "AskUserQuestion payload shape unexpected")
        return

    questions = tool_input.get("questions") or []
    if not isinstance(questions, list):
        questions = []
    answers = tool_response.get("answers") or {}
    if not isinstance(answers, dict):
        answers = {}
    annotations = tool_response.get("annotations")
    if annotations is not None and not isinstance(annotations, dict):
        annotations = None
    qcount = len(questions)
    acount = len(answers)

    # Session-scoped: the question was asked of, and answered by, THIS session's
    # user. Resolving through workspace-global `active_group` would stamp the
    # row with, and file its journal pointer under, whichever protocol a peer
    # session last selected.
    #
    # The payload's session, computed once (hook-review ticket 47). The record
    # took an ambient id from `resolve_session_id` -- a peer's -- and the lookup
    # took `data.get("session_id") or None`, which keeps a literal "unknown" as
    # an id. With no session nothing is written (the user's ruling), and the
    # line says so. The handle refuses such a payload as well; this is the
    # writer's own check, the one every record writer makes.
    session_id = payload_session_id(data)
    folder = side_state(data).session_folder() if session_id is not None else None
    if session_id is None or folder is None:
        emit_hook_output(
            "PostToolUse",
            system_message=(
                f"[ivy-question] {qcount} question(s), {acount} answer(s) "
                "NOT recorded (the hook input names no session)"
            ),
        )
        return

    ctx = WorkflowContext.current(session_id=session_id)
    record_id = uuid.uuid4().hex[:12]
    record = _build_record(
        session_id=session_id,
        questions=questions,
        answers=answers,
        annotations=annotations,
        ctx=ctx,
        record_id=record_id,
    )

    log_path, write_error = _append_jsonl(folder, record)
    if write_error is not None:
        # NOT the T1 `recorded` template, deliberately: T1 says a record was
        # persisted and cites where. Nothing was persisted here, so the line
        # leads with the failure and names the file it could not write. No
        # pointer is journalled either: it would point at a row that is not
        # there.
        emit_hook_output(
            "PostToolUse",
            system_message=(
                f"[ivy-question] JSONL write FAILED at {log_path}: {write_error} — "
                f"{qcount} question(s), {acount} answer(s) NOT recorded "
                f"(id={record_id})"
            ),
        )
        return

    journalled = True
    if ctx is not None:
        journalled = _journal_question_answered(
            ctx=ctx,
            record_id=record_id,
            question_count=qcount,
            answer_count=acount,
            session_id=session_id,
        )

    # Only now, with the row on disk: a determination cites its row, and a
    # question whose row could not be written makes none.
    gaps: list[str] = []
    clauses, framed = record_framing(
        data,
        questions=questions,
        answers=answers,
        annotations=annotations or {},
        session_id=session_id,
        record_id=record_id,
        gaps=gaps,
    )

    # The JSONL record is the claim here; the journal pointer is separate and
    # can fail on its own, so a rejection must not hide behind a success line.
    journal_note = "" if journalled else " -- journal pointer REJECTED"
    line = (
        f"[ivy-question] recorded {qcount} question(s), {acount} answer(s) "
        f"to {log_path} (id={record_id}){journal_note}"
    )
    if clauses:
        line += "; " + "; ".join(clauses)
    # The asker framed this call, so it hears what the framing settled or opened,
    # and what went wrong with it: it cites a determination when it closes a
    # ticket, and it re-asks a question its framing failed to frame.
    context = None
    if framed:
        context = (
            "[ivy-question] The answers to the framed questions of this call: "
            + "; ".join(clauses or ["nothing was framed"])
            + ". A question ticket opened here is settled later by a determination, and is "
            "closed citing it."
        )
        if gaps:
            context += (
                " Not stamped, so a later reader cannot tell whether the subject's file changed: "
                + "; ".join(gaps)
                + ". Correct the subject's file (relative to the Workspace root) to stamp it."
            )
    emit_hook_output("PostToolUse", system_message=line, additional_context=context)


def main() -> None:
    parser = argparse.ArgumentParser(description="Record the question tool's calls, answered or dismissed.")
    parser.add_argument("--event", default="PostToolUse", choices=_EVENTS)
    args = parser.parse_args()
    if args.event == "PreToolUse":
        _keep_issued()
    elif args.event == "PostToolUse":
        _record_answered()
    else:
        _reconstruct(args.event)


def _event_from_argv() -> str:
    """The registered event for the crash guard, resolved before argparse runs.

    PostToolUse when no ``--event`` is given: that registration carries none.
    """
    argv = sys.argv
    for i, arg in enumerate(argv):
        if arg == "--event" and i + 1 < len(argv) and argv[i + 1] in _EVENTS:
            return argv[i + 1]
        if arg.startswith("--event=") and arg[8:] in _EVENTS:
            return arg[8:]
    return "PostToolUse"


if __name__ == "__main__":
    run_hook_main(_event_from_argv, main)
