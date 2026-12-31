#!/usr/bin/env python3
"""SubagentStop / PostToolUse hook: read a plugin agent's reply back against its contract.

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

Reports a violation, never blocks on it. At SubagentStop the agent has already run
and its work is already on disk; the achievable guarantee is that a violation is
visible in the transcript and durable in the journal instead of being silently
absorbed. That is also why this hook never exits non-zero -- a validator that can
fail a dispatch is a liability, and the `error` event it writes is the record that
outlives the turn.

**One report is asked for again first.** A specialist that ends on plain text with
no JSON object gets one more turn to send it, and that stop is not judged: the next
one is. Only a stop whose ``stop_hook_active`` is false asks, and only for an agent
that ``pretooluse/report-object.py`` has not asked at its hand-back: the two share
one mark for each agent. When the mark cannot be saved the report is judged at once.
An empty ``{}`` is no object. A wrong or partial one, a critic and the auditor get no
such turn. When the next stop never comes, no violation is recorded.

Scope is deliberately narrow. Only the six specialists, three critics and the
auditor have a declared contract; `Explore`, `general-purpose` and `Plan` do
not, and a named dispatch's type is recovered through the same registry
`record/agent-dispatch.py` uses. Everything else is a no-op. A specialist's or
the auditor's stop with no message and no hand-back behind it is also a no-op,
which says that no hand-back was found: 184 of 503 archived SubagentStop records
carry no message at all.

**A subagent that ends by calling ``SubagentHandback`` is read from that
report (hook-review ticket 48).** Its ``Agent`` result keeps the report in
``handbackReport.text`` under ``handback: "send"``, with only a pointer in
``content``, and its stop carries an empty ``last_assistant_message``; so the
critic read takes the report from the result, and the SubagentStop read takes
it from the call's ``input.message`` in the subagent's own transcript: the one
the payload names, which for a workflow's agent lies in a subfolder.

**A stop the runtime sends back is not read.** A subagent that stops on plain
text can be sent back to call ``SubagentHandback``, and then stops again.
Reading both stops journalled one return twice, so the first is a no-op that
says the hand-back is pending, and the stop after it is read. The sign is the
runtime's own row in the subagent's transcript; ``stop_hook_active`` is false
at that first stop, as it is at a stop the runtime lets through.

**The critic count moved to ``PostToolUse:Agent`` on 2026-09-23 (hook-review
ticket 27, R2; landed by 42).** Several registrations, one script:

* No ``--event`` (or ``--event SubagentStop``): the §6.1 specialist and §6.3
  auditor read-back, the vote of a critic that an open round launched in the
  background, and the answer of a resumed critic whose vote is ``UNREADABLE``: see
  below. Any other critic's stop is a ``[ivy-noop]`` naming where its reply is read.
* ``--event PostToolUse`` / ``--event PostToolUseFailure`` on matcher ``Agent``:
  the §6.2 critic read-back AND the gate tally. That event carries the
  dispatch's ``description``, so each return names its own gate -- SubagentStop
  carries none, and attributing a return to "the one open gate" silenced every
  gate for the rest of the session once two were open or one had stalled. It
  also fires after the critic completes (measured 0.2-0.7 s after its
  SubagentStop) and, unlike SubagentStop, delivers ``additionalContext`` to the
  orchestrator, so the ``[ivy-gate]`` line is now the orchestrator's verdict
  (R6). A reply the tally cannot read -- no verdict of its own, empty, not
  ``completed``, or an errored critic -- is tallied ``UNREADABLE`` and counts as
  ABSTAIN (R4, R8), so a round whose three dispatches the open tally records
  closes on its third return, whatever its critics say. A result that came back as
  its critic started is no return: see below.
* ``--event PostToolUse`` on matcher ``SendMessage``: the late reply of a critic
  whose fan-out has closed, when the message waited for it.

**A critic in the background votes at its stop.** Claude Code can run a critic in the
background, asked to or not. Its ``Agent`` result then comes back as it starts, with a
``status`` of ``LAUNCH_STATUSES``: that is no vote and no violation. The open tally
keeps the critic by its agent id, and its SubagentStop, read as a specialist's is,
gives the one vote. A stop that is sent back, or that holds neither text nor a
hand-back, gives none, and the gate stays owed. The tally notes each critic that
stopped, and each that a message has resumed since, because a prompt of the user keeps
a round only while one of its critics seems to run. Nothing a stop prints reaches the
orchestrator, so the line of the launch tells it to read this dispatch's
``gate_verdict`` in the journal, which can still hold an earlier round's, and by its
``event_id`` the records of the vote. A critic in a process or session of its own has
no stop here: its gate stays owed.

**A resumed critic fills its own unreadable vote.** A critic resumed with
``SendMessage`` is the same agent finishing its run, and no ``PostToolUse:Agent``
fires for it. Its next readable answer takes the place of its ``UNREADABLE`` vote,
whether it ran in the background or not, and no other vote is ever replaced. Its
SubagentStop gives that answer, as a specialist's stop gives its reply: a message can
return while the critic still runs, and nothing else tells of the end. While the
round is open the vote is replaced in the tally. In a closed fan-out of this session
the gate closes again with a ``gate_verdict`` that names the one it ``supersedes``;
still three votes. The round can close while the stop is read, or be closing as the
stop comes, so the stop waits up to ``_KEEP_WAIT_S`` for it among the closed ones.

A closed fan-out is asked at the ``SendMessage`` result too, which reads the critic's
hand-back from its own transcript, and whose line, unlike a stop's, reaches the
orchestrator: it says what the answer changed, also when the stop came first and has
counted it, in the closed fan-out or while that was still open. Then the gate's line is
repeated only while nothing newer settles the gate, by the same tests as for a count,
and only until the critic stops with another verdict: that one is not counted, and the
line says that the vote stands. A message to a critic of an open round gets a line too.
Of one that has stopped without a readable verdict it says that the answer is counted at
the critic's stop, and after an unreadable vote the third one can close the gate before
that: then the gate's own line names the critic and tells to wait for it, in place of a
SOUND's next step and before any other. A closed fan-out keeps which critics still run, so
the line of a gate closed again waits for the others in the same way. Of one that has not
stopped it says what its next stop gives, and of one whose vote was read that this vote
stands, and once, when its stop has counted a later answer, that too.

The reply is not counted, and one line says so, when it gives no readable verdict,
when its vote was already read, when a newer round of the gate was requested, when
the user has settled the question, or when the fan-out's ``gate_verdict`` has left the
live journal, where a newer round could no longer be seen. A second fan-out of the
same request writes no row until it closes, so its open tally counts as a newer round.
One that was abandoned does so until ``prompt/style.py`` discards it at a prompt of the
user; a later message to the critic is then counted. The closed fan-outs are the
side-state slot ``CLOSED_ROUNDS``. It and the open tallies are read first: this hook
runs on every ``SendMessage``, most go to another session, and with no fan-out in either
nothing else is read. A target that is no critic of one says nothing.

Limit: no event says when a message reached its critic. When its result comes after the
stop it led to, and that stop gave no readable verdict, the critic counts as running until
its next stop, which may never come. So the wait says that the critic may have finished
already. The other error, a SOUND's next step beside a critic that runs, would send the
work on too early.

A critic whose call failed names no agent in that result. The runtime notes the call
in the agent's meta file, and its vote takes the agent's id from there.

Limits. The message's result reads no answer that ended on plain text, so what a stop
did not count of one is lost. A stop counts nothing when its round takes longer than
that wait to be kept, or is being kept while a critic of another gate's open round
still owes its result: then there is no wait, because the stop can be that critic's
first. The answer of a critic whose failed call no meta file names is not counted:
only the message's line says so, and the round can close as SOUND over it. A
message gives no line, and so no word to wait for the critic, when its result comes
while the critic's fan-out is being kept. While the stop of a critic without a vote
is still being read, that critic counts as one that has not stopped, and its message
gives the line of one. For a critic with an unreadable vote the message gives its line,
but the stop being read then clears the note of the resumption, and the gate's line does
not name the critic. In each case the answer is counted at the critic's
next stop all the same, unless its round is open, no other critic of it runs and a
prompt of the user discards it first. A message that comes back before its critic is
done can still bring the line of an answer that an earlier stop counted. And a fan-out
whose slot was busy or unwritable as it closed is not kept, which its line says.

**For G1-G5 this hook is also the gate tally writer.** Each return keeps its
verdict line, labelled reason, critic number, model and reply in its tally entry,
the reply preserved at that return; after the third return's ``gate_verdict``,
``lib/workflow_state/gate_records.py`` writes what the vote settled: a gate
determination, GAP work tickets, or an ABSTAIN question ticket.

**A vote files in the home of the dispatch it answers.** For every gate but G0
the tally was bound, when its first critic was dispatched, to the
``gate_dispatched`` row the fan-out answers (``record/agent-dispatch.py``). Each
preserved reply, the §6.2 violation row, the ``gate_verdict`` and the gate
tally writer's records go to that row's home and carry its ``workflow`` and
``phase``, whatever flag is live when the vote closes: the orchestrator drains a
gate when its specialist returns, after that specialist cleared its flag. A
tally bound to nothing writes nothing, and its lines say why. G0, whose
dispatch row the opener writes itself, files by the session's flag.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import signal
import sys
import time
from contextlib import contextmanager
from dataclasses import asdict, fields
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable, Iterator, NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (  # noqa: E402
    AgentIdentity,
    called_agent_type,
    classify_type,
    emit_hook_output,
    emit_noop,
    push_warning,
    read_stdin,
    resolve_agent,
    run_hook_main,
    unwrap_tool_response,
)
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.gate_tally import (  # noqa: E402
    BINDABLE_GATES,
    DETERMINATION_GATES,
    LAUNCH_STATUSES,
    UNREADABLE,
    VERDICTS,
    abstain_reason,
    aggregate,
    awaits_result,
    critic_in_open_round,
    critic_label,
    critic_number_from_description,
    dispatch_id_from_description,
    gate_from_description,
    is_complete,
    labelled_reason,
    others_resumed,
    parse_verdict_line,
    rests_without_verdict,
    resumed_critics,
    tally,
    tally_dispatch,
    tally_entries,
    verdicts_of,
    vote,
    with_entries,
    with_launch,
    with_resumption,
    with_stop,
    with_vote,
    without_stop_mark,
)
from lib.ai_stamp import ROW_WAIT_S, transcript_file  # noqa: E402
from lib.transcript_tail import (  # noqa: E402
    HAND_BACK_TOOL,
    TURN_TAIL_START_BYTES,
    hand_back_demanded,
    last_hand_back,
    subagent_metas,
)
from lib.workflow_state.gate_records import (  # noqa: E402
    RoundRecords,
    newer_than_round,
    settled_since,
    write_gate_records,
)
from lib.workflow_state.owed_gates import _parse  # noqa: E402
from lib.workflow_state.preserved import (  # noqa: E402
    NOT_PRESERVED,
    preserve,
    store_path,
)
from lib.workflow_state.schema import (  # noqa: E402
    JournalUnreadableError,
    load_entries,
    new_event_id,
)
from lib.side_state import (  # noqa: E402
    CLOSED_ROUNDS,
    DELETE,
    GATE_TALLY,
    SideState,
    side_state,
)
from lib.return_shape import (  # noqa: E402
    VERDICT_RE,
    GivenVerdict,
    ask_for_object,
    given_verdicts,
    lacks_object,
    unquoted_verdicts,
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

#: The ``handback`` value of an ``Agent`` result whose subagent ended by calling
#: ``SubagentHandback``. That result keeps the report in
#: ``handbackReport.text`` and only a pointer to it in ``content``; the
#: stop that follows carries an empty ``last_assistant_message`` (hook-review
#: ticket 48, measured 2026-10-29 on the nine critic returns of one session).
_HANDED_BACK = "send"

#: How many closed fan-outs a session keeps for a late reply, and for how long.
_ROUNDS_KEPT = 12
_ROUNDS_KEPT_FOR = timedelta(hours=24)

#: How long a closing fan-out waits to be kept. Another critic's recount can hold
#: the slot for seconds, and what a hook prints past its budget reaches nobody. A stop
#: waits as long for the fan-out of a critic that has left the open tallies.
_KEEP_WAIT_S = 1.0

#: Why a vote that holds no time takes no hand-back.
_NO_VOTE_TIME = "its vote holds no time, so its reply cannot be told from the first"

#: Why a stop that the runtime sends back is not read.
_HAND_BACK_PENDING = (
    "it stopped on plain text and its hand-back is pending; the next stop is read"
)

#: Which verdict counts when those of one report disagree: the first of these.
_STRICTEST_FIRST = ("UNSOUND", "ABSTAIN", "SOUND")


class _Verdict(NamedTuple):
    """What one critic's report says: the vote, the line that carries it and why.

    Attributes:
        value: SOUND, UNSOUND or ABSTAIN.
        line: The line kept for *value*, stripped; in a table row, from the cell
            that gives it. :func:`_read_verdict` says which one.
        disagreement: The different verdicts read, strictest first, when there
            was more than one; else None.
        reason: The text under the rubric's label after the first line that starts
            with *value*, else after *line*; with no such line, after the first cell or
            sentence that gives it, else after *line*. None when there is none. A
            later verdict that differs ends the search: its reason is not *value*'s.
    """

    value: str
    line: str
    disagreement: list[str] | None
    reason: str | None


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


def _hand_back_text(tool_response: object) -> str | None:
    """Return the report a subagent handed back, when its ``Agent`` result says so.

    Args:
        tool_response: The ``Agent`` result's ``tool_response``.

    Returns:
        ``handbackReport.text`` when ``handback`` is ``"send"``, or ``""`` when
        that report holds no string; None when the result names no hand-back.
    """
    if not isinstance(tool_response, dict):
        return None
    if tool_response.get("handback") != _HANDED_BACK:
        return None
    report = tool_response.get("handbackReport")
    text = report.get("text") if isinstance(report, dict) else None
    return text if isinstance(text, str) else ""


# What follows a verdict token that names a finding, whether or not its fields parse: a
# pattern with no word before it, or a parenthesis that opens a quoted field or ends the
# line. A remark such as "(one gap)" or ", see #212 below" names none.
_NAMES_FINDING_RE = re.compile(r"[\W_]*#\w|[*_`\s]*\(\s*(?:[\"\u201c]|$)")


def _finding_line(text: str, verdicts: Iterable[GivenVerdict]) -> GivenVerdict | None:
    """Pick the verdict whose line names the critic's finding.

    Args:
        text: The report.
        verdicts: The verdicts to choose from, in the order they stand.

    Returns:
        The first that names a finding, or a later one that repeats its pattern and
        its reason and adds the place. One whose fields cannot be read is kept as it
        is: a later finding may be another round's. None when none names a finding.
    """
    first = None
    for verdict in verdicts:
        line = parse_verdict_line(text, verdict.start, verdict.end)
        if line is None:
            continue
        if first is None:
            token = VERDICT_RE.search(text, verdict.start, verdict.end)
            if not _NAMES_FINDING_RE.match(text, token.end(), verdict.end):
                continue
            first, named = verdict, line
            if line.scope:
                return first
        elif (line.pattern, line.reason) == (named.pattern, named.reason):
            if line.scope:
                return verdict
    return first


def _read_verdict(text: str) -> _Verdict | None:
    """Read a critic's verdict: the vote, the kept line and its reason, from one match.

    A report can quote an earlier verdict before or after its own, so only what
    :func:`lib.return_shape.given_verdicts` reads as its own counts. When those
    verdicts disagree the strictest counts. A disagreement is not an
    abstention: two SOUND votes and an abstention pass a gate, so that would
    drop the one UNSOUND that held it.

    A heading can give the verdict above the line that names its finding, so the kept
    line is the one :func:`_finding_line` picks from the lines a verdict starts. Only
    when none of those holds a token are the others asked, in a table cell or in
    mid-sentence, except a quoted one and an option left unticked: a table or a
    sentence often tells of an earlier round. The first line is kept when nothing
    names a finding, and a report that gives its verdict only in a sentence is read
    from the first such sentence alone.

    Limit: below a verdict that names no finding, a line that starts with an earlier
    round's is taken for the critic's own.

    Args:
        text: The report.

    Returns:
        The verdict, or None when the report gives no verdict of its own.
    """
    found = given_verdicts(text)
    if not found:
        return None
    given = {verdict.value for verdict in found}
    ranked = [value for value in _STRICTEST_FIRST if value in given]
    value = ranked[0]

    def reason_after(verdict: GivenVerdict) -> str | None:
        differs = (v.start for v in found if v.start > verdict.end and v.value != value)
        return labelled_reason(text[verdict.end : next(differs, len(text))], value)

    counted = [verdict for verdict in found if verdict.value == value]
    lines = [verdict for verdict in counted if not verdict.cell]
    first = (lines or counted)[0]
    kept = _finding_line(text, lines)
    if not kept and not any(VERDICT_RE.search(text, v.start, v.end) for v in lines):
        mentions = (
            verdict
            for verdict in unquoted_verdicts(text)
            if verdict.value == value and not verdict.offered
        )
        kept = _finding_line(text, mentions)
    kept = kept or first
    line = text[kept.start : kept.end].strip()
    asked = map(reason_after, (first, kept, counted[0]))
    reason = next(filter(None, asked), None)
    return _Verdict(value, line, ranked if len(ranked) > 1 else None, reason)


def _reply_text(tool_response: object) -> tuple[str, bool]:
    """The critic's reply from an ``Agent`` result, and whether it was handed back.

    A critic that ended by calling ``SubagentHandback`` is read from its
    hand-back report, never from ``content``: that holds only the harness's
    pointer ("This agent's report was delivered to you as a message ..."),
    which tallied every critic of three live G0 fan-outs ``UNREADABLE``
    (hook-review ticket 48). An empty hand-back report stays empty; the pointer
    is not its fallback.

    Otherwise, measured on the wire (ticket 42, Step 0.1): a dict whose
    ``content`` is a LIST of blocks ``[{"type": "text", "text": ...}]``. Only
    ``text`` blocks carry the reply. A plain-string ``content``, or a
    plain-string response, is accepted too, so a runtime that flattens the
    blocks does not read as empty.

    The flattening is the plugin's shared ``unwrap_tool_response``. Only
    ``content`` is handed to it, never the whole dict: a dict with no
    ``content`` would be serialised as JSON, and its ``prompt`` key -- the
    critic's dispatch prompt -- can quote a ``VERDICT_*`` token, which would
    be tallied as the critic's vote.
    """
    handed_back = _hand_back_text(tool_response)
    if handed_back is not None:
        return handed_back, True
    if isinstance(tool_response, dict):
        return unwrap_tool_response(tool_response.get("content")), False
    return unwrap_tool_response(tool_response), False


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

    text, handed_back = _reply_text(response)
    if not text.strip():
        # `validate_critic_return` treats an empty reply as conforming (for
        # the SubagentStop path, where 184 of 503 stops carry no message). As
        # a VOTE it is unreadable: it was reported as "conforms to §6.2" and
        # then stalled the gate (ticket 27, fact 3).
        empty = (
            'the hand-back report is empty (handback is "send", '
            "handbackReport.text holds no text)"
            if handed_back
            else "reply is empty"
        )
        return (
            UNREADABLE,
            [f"{empty}; contract §6.2 requires a VERDICT_* token"],
            "",
        )

    return *_vote_of(text), text


def _vote_of(text: str) -> tuple[str, list[str]]:
    """The tally value of a reply that holds text, and why when it is ``UNREADABLE``."""
    verdict = _read_verdict(text)
    if verdict is None:
        return UNREADABLE, validate_critic_return(text)
    return verdict.value, []


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _said(verdict: _Verdict | None) -> dict:
    """What a tally entry keeps of the verdict read, beside its value."""
    return {
        "line": verdict.line if verdict else None,
        # Kept from this return to the one that writes the ``gate_verdict``.
        "disagreement": verdict.disagreement if verdict else None,
        "reason": verdict.reason if verdict else None,
    }


def _keep_reply(
    gate: str, text: str, home: _Home | str | None
) -> tuple[dict | str | None, Path | None, str | None]:
    """Preserve one critic's whole reply where its fan-out files, for a gate that cites it.

    Args:
        gate: The gate.
        text: The reply's text.
        home: Where the fan-out files, as :func:`_filing_home` gives it.

    Returns:
        ``(reply, kept, why_not)``: what the tally entry keeps as its ``reply``, a
        pointer or the reason there is none; the path it was kept at, or None; and
        the clause for the line when it was not kept. All None for a gate that
        writes no determination.
    """
    if gate not in DETERMINATION_GATES:
        return None, None, None
    if not text.strip():
        reply = f"{NOT_PRESERVED}the reply is empty"
        return reply, None, "reply not preserved (the reply is empty)"
    if not isinstance(home, _Home):
        # Every determination gate binds, so this is the clause saying why not.
        why = home if isinstance(home, str) else "the fan-out has no home"
        return f"{NOT_PRESERVED}{why}", None, f"reply not preserved ({why})"
    pointer = preserve(home.protocol_dir, "agent_reply", text.encode("utf-8"))
    if isinstance(pointer, str):
        return pointer, None, f"reply {pointer}"
    return (
        pointer,
        store_path(home.protocol_dir, "agent_reply", pointer["digest"]),
        None,
    )


def _agent_of_call(data: dict) -> str | None:
    """The agent that an ``Agent`` call started, by what the runtime noted of it.

    A failed call's result names none, and a critic resumed after it is told by nothing
    else.

    Args:
        data: The result's hook payload.

    Returns:
        The agent id, or None when no note names the call.
    """
    call = data.get("tool_use_id")
    own = transcript_file({**data, "agent_id": "any"})
    metas = subagent_metas(own.parent) if own and call else {}
    return next((agent for agent, m in metas.items() if m.get("toolUseId") == call), None)


def _critic_of(data: dict) -> dict:
    """What a tally entry says of the critic that an ``Agent`` result names.

    Args:
        data: The result's hook payload.

    Returns:
        Its ``call``, ``number``, ``model``, ``agent_id`` and ``prompt``.
    """
    response = data.get("tool_response")
    response = response if isinstance(response, dict) else {}
    model = response.get("resolvedModel")
    tool_input = data.get("tool_input") or {}
    prompt = tool_input.get("prompt")
    return {
        # The dispatch this vote answers, which votes once.
        "call": data.get("tool_use_id"),
        # The critic's number in its fan-out; the critics return in any order.
        "number": critic_number_from_description(
            str(tool_input.get("description") or "")
        ),
        # Verbatim, context suffix kept: what the harness ran.
        "model": model if isinstance(model, str) and model else None,
        "agent_id": response.get("agentId") or _agent_of_call(data),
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


def _tally_entry(
    critic: dict, gate: str, value: str, text: str, home: _Home | str | None
) -> tuple[dict, Path | None, str | None]:
    """One critic return as the tally keeps it.

    A gate that writes a determination cites each critic's whole reply, and
    the return that completes the fan-out holds only its own, so each reply is
    preserved here, at its own return, in the home of the dispatch the fan-out
    answers. The store is write-once, so a reply kept twice is kept once.

    Args:
        critic: What the entry says of its critic, as :func:`_critic_of` gives it.
        gate: The gate its description names.
        value: The tally value read from the reply.
        text: The reply's text.
        home: Where the fan-out files, as :func:`_filing_home` gives it.

    Returns:
        ``(entry, kept, why_not)``: the tally entry; the path the reply was
        kept at, or None; and, when a determination gate's reply was not kept,
        the clause saying why.
    """
    reply, kept, why_not = _keep_reply(gate, text, home)
    entry = {
        **critic,
        "verdict": value,
        **_said(_read_verdict(text)),
        # When this vote was cast: a critic resumed later is read from here on.
        "at": _now(),
        "reply": reply,
    }
    return entry, kept, why_not


class _GateLine(NamedTuple):
    """What a closed gate's ``[ivy-gate]`` line says, but for the critics it waits for.

    Those change as critics stop, and the line can be given again after that.

    Attributes:
        outcome: What the vote came to.
        vote: The margin and the split.
        action: The next step that the vote gives.
        filed: Where the ``gate_verdict`` and its records went.
    """

    outcome: str
    vote: str
    action: str
    filed: str


def _kept_line(value: object) -> _GateLine | None:
    """The line that a closed fan-out holds, or None when it holds no whole one."""
    if not isinstance(value, dict) or {*value} != {*_GateLine._fields}:
        return None
    if not all(isinstance(part, str) for part in value.values()):
        return None
    return _GateLine(**value)


def _say_gate(
    label: str, line: _GateLine, waits_for: str = "", *, counted: bool = True
) -> str:
    """The ``[ivy-gate]`` line of a closed gate.

    A resumed critic whose stop came before its message's result counts as running, so
    the wait says that the critic may have finished already.

    Args:
        label: The gate as a line names it, such as ``"G4"``.
        line: What the line says.
        waits_for: The resumed critics to wait for, as :func:`_still_resumed` names them.
            The wait takes the place of the next step after a SOUND, which an answer
            still to come can undo. Any other step stays, to be taken after the wait,
            because the answer may leave the outcome as it is.
        counted: Whether a hook counts that answer. Without a row, or when the fan-out
            was not kept, none does, and the journal gets no newer row.
    """
    action = line.action
    if waits_for:
        then = (
            f"read this round's newest {label} gate_verdict in the journal and "
            "route on it"
            if counted
            else "count the three replies by hand"
        )
        wait = (
            f"wait for {waits_for}, resumed and not seen to stop at this vote: once "
            "reported as finished since the message, which may have happened already, "
            f"{then}"
        )
        action = wait if line.outcome == "SOUND" else f"{action}; before that, {wait}"
    return f"[ivy-gate] {label} {line.outcome} by {line.vote}; {action}{line.filed}"


def _close_round(
    data: dict,
    gate: str,
    entries: list[dict],
    home: _Home | str | None,
    dispatch: dict | None,
    standing: RoundRecords,
    supersedes: str | None = None,
    skip_if: Callable[[list[dict]], bool] | None = None,
) -> tuple[_GateLine, str | None]:
    """Aggregate a fan-out's three votes, file its ``gate_verdict`` and its records.

    Args:
        data: The hook payload.
        gate: The gate.
        entries: The three tally entries, in return order.
        home: Where the fan-out files, as :func:`_filing_home` gives it.
        dispatch: The dispatch row the fan-out answers, or None.
        standing: What an earlier vote of this fan-out left standing, changed in
            place; an empty one when it closes for the first time.
        supersedes: The ``gate_verdict`` row this one replaces, or None.
        skip_if: Asked with the journal's rows while its lock is held; True files
            nothing.

    Returns:
        ``(line, verdict_id)``: what the ``[ivy-gate]`` line says, and the id of the
        row, or None when none was written.
    """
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
    disagreements = [
        f"{critic_label(entry, n)} gave {' and '.join(entry['disagreement'])}; "
        f"{entry['verdict']} counted"
        for n, entry in enumerate(entries, start=1)
        if entry.get("disagreement")
    ]
    if disagreements:
        payload["disagreements"] = disagreements
    if supersedes:
        payload["supersedes"] = supersedes

    # The verdict is filed where every row of this fan-out goes: the home of
    # the dispatch row the tally was bound to, with that row's workflow and
    # phase, whatever flag is live now -- the drain runs after the specialist
    # cleared its flag. G0 files in the home of the flag this session
    # owns, never the workspace's `active_group`.
    where = " -- not journalled (no active workflow)"
    records = (
        "; no record written (the gate_verdict was not journalled)"
        if gate in DETERMINATION_GATES
        else ""
    )
    filed = None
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
            skip_if=skip_if,
            event_id=verdict_id,
        )
        filed = verdict_id if appended else None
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
                standing=standing,
            )
    counts = f"{margin} asymmetric vote ({split})"
    return _GateLine(outcome, counts, action, f"{where}{records}"), filed


def _is_round(kept: object) -> bool:
    """Whether a value holds every part of a closed fan-out that a recount reads.

    Another version of this hook, or a hand edit, may have left one that does not;
    it is dropped, so that it costs neither a fan-out nor a message its line.
    """
    if not isinstance(kept, dict):
        return False
    entries, standing = kept.get("entries"), kept.get("standing")
    home, dispatch = kept.get("home"), kept.get("dispatch")
    said = ("agent_id", "line", "reason")

    def text_or_none(holder: dict, *keys: str) -> bool:
        return all(isinstance(holder.get(key), (str, type(None))) for key in keys)

    return (
        isinstance(kept.get("gate"), str)
        and "verdict_event_id" in kept
        and isinstance(entries, list)
        and len(entries) == 3
        and all(
            isinstance(e, dict)
            and isinstance(e.get("verdict"), str)
            and text_or_none(e, *said)
            # The verdicts of a reply that gave more than one, strictest first.
            and isinstance(e.get("disagreement"), (list, type(None)))
            and all(isinstance(v, str) for v in e.get("disagreement") or ())
            for e in entries
        )
        and (
            home is None
            or (
                isinstance(home, dict)
                and {*home} == {*_Home._fields}
                and isinstance(home["protocol_dir"], str)
            )
        )
        and (
            dispatch is None
            or (
                isinstance(dispatch, dict)
                and isinstance(dispatch.get("event_id"), str)
                and "home" in dispatch
                and text_or_none(dispatch, "home")
            )
        )
        and isinstance(standing, dict)
        and {*standing} == {field.name for field in fields(RoundRecords)}
    )


def _kept_rounds(value: object) -> list[dict]:
    """The usable, young enough closed fan-outs of a ``CLOSED_ROUNDS`` value, in order."""
    rounds = value.get("rounds") if isinstance(value, dict) else None
    oldest = datetime.now(timezone.utc) - _ROUNDS_KEPT_FOR
    return [
        kept
        for kept in (rounds if isinstance(rounds, list) else [])
        if _is_round(kept)
        and (closed := _parse(kept.get("closed_at"))) is not None
        and closed > oldest
    ]


class _KeepWaitOver(Exception):
    """The time to keep a closed fan-out is up.

    Not an ``OSError``: the store reads a slot that raises one as absent, and would
    then write this fan-out over the others.
    """


@contextmanager
def _at_most(seconds: float) -> Iterator[None]:
    """Raise ``_KeepWaitOver`` in the block once ``seconds`` have passed.

    A lock's wait has no limit of its own, and only a signal ends it.
    """

    def expire(*_: object) -> None:
        raise _KeepWaitOver(f"not done within {seconds:g} s")

    before = signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        # An alarm raised just before that line would end the process by default,
        # and the verdict's line with it.
        late = signal.SIG_IGN if before == signal.SIG_DFL else before
        signal.signal(signal.SIGALRM, late)


def _not_kept(why: str) -> str:
    """The clause of a gate's line whose closed fan-out no late reply can change."""
    return f"; not kept for a late reply ({why})"


def _keep_round(store: SideState, closed: dict) -> str:
    """Keep a fan-out that has just closed, for the late reply of one of its critics.

    The fan-out's line is printed after this, because it is the hook's one JSON
    output and says when the fan-out was not kept. So nothing here may cost it: the
    wait is bounded and no failure leaves this function.

    Args:
        store: The session's side-state.
        closed: What a recount reads of the fan-out.

    Returns:
        ``""``, or the clause that says why the fan-out was not kept.
    """
    try:
        with _at_most(_KEEP_WAIT_S):
            change = store.update(
                CLOSED_ROUNDS,
                lambda value: {
                    "rounds": [*_kept_rounds(value), closed][-_ROUNDS_KEPT:]
                },
            )
        why = "" if change.applied else "the closed fan-outs could not be updated"
    except Exception as exc:  # noqa: BLE001 - the verdict's line outranks the slot
        push_warning(f"[ivy-gate] a closed fan-out was not kept: {exc}")
        why = type(exc).__name__
    return _not_kept(why) if why else ""


def _why_no_vote(
    label: str, tally: object, data: dict, value: str | None = None
) -> str | None:
    """Why a return is no vote in the gate's open tally, or None when it is one.

    The ``tool_use_id`` names the return's dispatch on both events. A return of a
    round that was abandoned carries another one than the open round's. A tally
    that an earlier version opened records none, so no return is a vote in it. A dispatch
    votes once: this hook runs twice for one return when two copies of the plugin are
    loaded. Only a readable answer counts beside a vote, in the place of its own
    ``UNREADABLE`` one.

    Args:
        label: The gate as a line names it, such as ``"G4"``.
        tally: The gate's open tally, or None.
        data: The return's hook payload.
        value: The tally value read from the reply, or None for a launch.

    Returns:
        The reason, as the return's line gives it, or None.
    """
    if tally is None:
        return f"no open tally for {label}"
    dispatched = tally.get("dispatched") if isinstance(tally, dict) else None
    if not dispatched:
        return (
            f"the open {label} tally records no dispatch, as one that an earlier "
            "version of the plugin opened"
        )
    call = data.get("tool_use_id")
    if not call or call not in dispatched:
        return f"its dispatch is not one of the open {label} round"
    votes = (
        entry["verdict"]
        for entry in tally_entries(tally)
        if isinstance(entry, dict) and entry.get("call") == call
    )
    voted = next(votes, None)
    if voted and not (voted == UNREADABLE and value in VERDICTS):
        return f"its dispatch has voted in the open {label} round"
    return None


def _count_critic_return(data: dict, event: str) -> int:
    """PostToolUse / PostToolUseFailure on ``Agent``: tally one critic return.

    The tally is keyed by the gate the dispatch's ``description`` names, never
    by "the one open gate". Opening happens at PreToolUse
    (``record/agent-dispatch.py``); a return with no open tally -- a fourth
    return, or a gate never opened -- is a noop and never a verdict, and so is
    a return whose dispatch the open tally does not record, or has a vote of.
    """
    tool_input = data.get("tool_input") or {}
    identity = classify_type(called_agent_type(tool_input))
    gate = gate_from_description(str(tool_input.get("description") or ""))
    if identity.kind != "critic" or gate is None:
        emit_noop(
            event,
            f"not a gate critic return ({identity.raw}"
            f"{'' if gate else ', no gate in description'})",
        )
        return 0

    response = data.get("tool_response")
    if isinstance(response, dict) and response.get("status") in LAUNCH_STATUSES:
        return _record_launch(data, event, gate)
    read = _read_critic_return(data, event)
    return _count_vote(data, event, gate, identity.short, _critic_of(data), *read)


def _record_launch(data: dict, event: str, gate: str) -> int:
    """Keep a critic that runs in the background in its gate's open tally.

    Its result came back as it started, so there is no reply to read yet.

    Args:
        data: The result's hook payload.
        event: The event it came on.
        gate: The gate its description names.
    """
    label = gate.upper()
    critic = _critic_of(data)
    number = critic["number"]
    who = f"{label} critic" if number is None else f"{label} critic {number}"
    # In the form of a journal row's ``ts``, which the orchestrator compares it with.
    this_launch = f"this launch at {_now()}"

    def _refuse(why: str) -> int:
        # To the model too: a launch looks to it like a reply that gives no verdict,
        # which it would count by hand as ABSTAIN.
        line = (
            f"[ivy-gate] {who} launch not recorded: {why}. A launch is no vote, and "
            "this critic's reply will not be counted: wait for its report, and count by "
            f"hand only when the journal then holds no {label} gate_verdict for this "
            f"dispatch, newer than {this_launch}"
        )
        emit_hook_output(event, system_message=line, additional_context=line)
        return 0

    agent = critic["agent_id"]
    if not (isinstance(agent, str) and agent):
        return _refuse("it names no agent, so no stop can be told to be this critic's")

    def _record(previous):
        if previous is None:
            return DELETE
        if _why_no_vote(label, previous, data):
            return previous
        return with_launch(previous, critic)

    change = side_state(data).update(GATE_TALLY, _record, key=gate)
    why = (
        _why_no_vote(label, change.previous, data)
        if change.applied
        else "the store refused the write"
    )
    if why:
        return _refuse(why)
    # The journal can still hold an earlier round's verdict. The id tells them apart,
    # and the time does for G0, whose verdict names no dispatch, and for a second round
    # on one dispatch, as G6 runs after an ABSTAIN.
    dispatch, _ = tally_dispatch(change.current)
    which = f"dispatch_event_id {dispatch.get('event_id')}, " if dispatch else ""
    line = (
        f"[ivy-gate] recorded 1 critic launch to side-state slot GATE_TALLY: {who} runs "
        "in the background, which is no vote. Its reply is counted when it stops in this "
        "session; one in a process or session of its own does not. No [ivy-gate] line "
        "reaches you then: once all three have been reported as finished, read in the "
        f"journal the {label} gate_verdict for this dispatch ({which}newer than "
        f"{this_launch}), and find what the vote recorded by its event_id; count by "
        "hand only when the journal holds none for this round"
    )
    emit_hook_output(event, system_message=line, additional_context=line)
    return 0


def _as_result_of(data: dict, call: object) -> dict:
    """A critic's stop as the payload of its dispatch's result.

    The records of a vote read the transcript that holds the call, which is the
    dispatching session's, so what names the critic's own goes.

    Args:
        data: The SubagentStop payload.
        call: The dispatch's ``tool_use_id``.
    """
    own = {"agent_id", "agent_type", "agent_transcript_path"}
    kept = {key: value for key, value in data.items() if key not in own}
    return {**kept, "tool_use_id": call}


def _resumed_reply(data: dict, vote: dict) -> tuple[str | None, str]:
    """The reply of a stopping critic that has voted, or why this stop gives none.

    Args:
        data: The SubagentStop payload.
        vote: The critic's entry. What it handed back before that vote is the vote.

    Returns:
        ``(reply, why)``, as :func:`_subagent_reply` gives them.
    """
    since = _parse(vote.get("at"))
    last = data.get("last_assistant_message")
    if since is None and not (isinstance(last, str) and last.strip()):
        return None, _NO_VOTE_TIME
    return _subagent_reply(data, since)


def _gives_another_verdict(entry: dict, reply: str | None) -> bool:
    """Whether a stop gives another verdict line than the readable vote of its critic.

    That answer is not counted, and the next message's result has to say so. The same
    line again is no other answer: two copies of the plugin read one stop twice.

    Args:
        entry: The critic's entry.
        reply: What its stop gives, or None.
    """
    verdict = _read_verdict(reply) if reply else None
    return (
        entry.get("verdict") in VERDICTS
        and verdict is not None
        and verdict.line != entry.get("line")
    )


def _count_stopped_critic(
    data: dict, short: str, opened: object, gate: str, critic: dict
) -> int:
    """SubagentStop: count the reply of a critic of an open round.

    Args:
        data: The SubagentStop payload.
        short: The critic's short name.
        opened: The tally of the open round.
        gate: The gate of that round.
        critic: Its vote in that round, or what the tally kept of its launch.
    """
    event = "SubagentStop"
    voted = "verdict" in critic
    reply, why = _resumed_reply(data, critic) if voted else _subagent_reply(data)
    changes_its_mind = _gives_another_verdict(critic, reply)
    if reply is None:
        emit_noop(event, f"{gate.upper()} critic reply not tallied: {why}")
        if why == _HAND_BACK_PENDING:
            return 0
    else:
        result = _as_result_of(data, critic["call"])
        if rests_without_verdict(opened, critic):
            # It was resumed, so the result of a message can still ask for this answer.
            critic = {**critic, "counted_at_stop": True}
        _count_vote(result, event, gate, short, critic, *_vote_of(reply), reply)

    def stopped(value: object) -> object:
        if value is None:
            return DELETE
        agent = critic["agent_id"]
        if changes_its_mind:
            entries = without_stop_mark(tally_entries(value), agent)
            value = with_entries(value, entries)
        return with_stop(value, agent)

    # After the vote: a prompt that finds no critic running discards the round.
    side_state(data).update(GATE_TALLY, stopped, key=gate)
    return 0


def _still_resumed(running: dict, entries: list[dict]) -> str:
    """Name the critics that still run on a message while their gate is closed.

    Args:
        running: The resumed critics by agent id, as :func:`others_resumed` gives them.
        entries: The three votes, in return order.

    Returns:
        The :func:`critic_label` of each, or "" when every resumed critic has stopped.
    """
    return " and ".join(
        critic_label(entry, n)
        for n, entry in enumerate(entries, start=1)
        if entry["verdict"] == UNREADABLE and entry.get("agent_id") in running
    )


def _count_vote(
    data: dict,
    event: str,
    gate: str,
    short: str,
    critic: dict,
    value: str,
    violations: list[str],
    text: str,
) -> int:
    """Count one critic's vote in its gate's open round, and close it on the third.

    Args:
        data: The hook payload, its ``tool_use_id`` the critic's dispatch.
        event: The event the reply was read at.
        gate: The gate.
        short: The critic's short name.
        critic: What the vote says of its critic, as :func:`_critic_of` gives it.
        value: The tally value read from the reply.
        violations: Why the reply is ``UNREADABLE``, empty when it is not.
        text: The reply's text.
    """
    label = gate.upper()
    store = side_state(data)

    def refuse(why: str) -> int:
        """Say that the return is no vote, unless its round closed as it was read."""
        slot = None
        if critic.get("verdict") == UNREADABLE and value in VERDICTS:
            agent = critic["agent_id"]
            if critic_in_open_round(store.read(GATE_TALLY) or {}, agent) is None:
                slot = _closed_slot(store, agent, _KEEP_WAIT_S)
        if slot:
            return _count_late_stop(data, *slot, (text, ""))
        emit_noop(event, f"{label} critic return ({value}) not tallied: {why}")
        return 0

    # A round's binding is written once, when the round opens, and a return is
    # of one round only, so reading it before the locked update below is safe: a
    # round that has replaced this one by then does not know the return. The
    # reply is preserved in the round's home before that update, as the entry
    # needs the pointer.
    opened = store.read(GATE_TALLY, gate)
    why = _why_no_vote(label, opened, data, value)
    if why:
        return refuse(why)
    dispatch, unbound = tally_dispatch(opened)
    home = _filing_home(data, gate, dispatch, unbound)
    entry, kept, why_not = _tally_entry(critic, gate, value, text, home)

    def _record(previous):
        # Refuse to create a tally: only an open one counts. DELETE on an
        # absent key is a no-op write that reports `previous is None`.
        if previous is None:
            return DELETE
        # Since the read above a new round can have replaced this return's own, or
        # another run of this hook can have counted it.
        if _why_no_vote(label, previous, data, value):
            return previous
        entries = with_vote(tally_entries(previous), entry)
        # Closing and deleting under the same lock, so a concurrent return
        # can never append a fourth entry to a tally that has just closed.
        return DELETE if len(entries) >= 3 else with_entries(previous, entries)

    change = store.update(GATE_TALLY, _record, key=gate)
    why = (
        _why_no_vote(label, change.previous, data, value)
        if change.applied
        else "the store refused the write"
    )
    if why:
        return refuse(why)
    entries = with_vote(tally_entries(change.previous), entry)
    # Where this return's reply went: a T1 clause when it was kept, else why not.
    kept_line = f"[ivy-gate] recorded 1 critic reply to {kept}" if kept else ""
    not_kept = f"; {why_not}" if why_not else ""

    # The §6.2 violation row lives here with the tally, so one hook reads a
    # critic reply (ticket 27, R2 consequence).
    violation_line = ""
    if violations:
        where, _ = _journal_violation(data, short, "§6.2", violations, home=home)
        detail = f"{short} reply violates contract §6.2: {'; '.join(violations)}"
        violation_line = f"[ivy-return] return_shape_violation{where} -- {detail}"

    if not is_complete(entries):
        progress = f"{label} verdict {len(entries)} of 3 recorded ({value})"
        if critic.get("verdict") == UNREADABLE:
            progress += f", in place of its {UNREADABLE} one"
        progress += not_kept
        written = [line for line in (violation_line, kept_line) if line]
        if written:
            # Not a noop: a journal row or a preserved reply was written (or refused).
            emit_hook_output(event, system_message="; ".join([*written, progress]))
        else:
            emit_noop(event, progress)
        return 0

    standing = RoundRecords()
    said, verdict_id = _close_round(data, gate, entries, home, dispatch, standing)
    # The stop of the critic that gives this vote is being read.
    running = others_resumed(change.previous, critic["agent_id"])
    unkept = _keep_round(
        store,
        {
            "gate": gate,
            "closed_at": _now(),
            "entries": entries,
            "dispatch": dispatch,
            "home": home._asdict() if isinstance(home, _Home) else None,
            "verdict_event_id": verdict_id,
            "standing": asdict(standing),
            "resumed": running,
            "gate_line": said._asdict(),
        },
    )
    gate_line = _say_gate(
        label,
        said,
        _still_resumed(running, entries),
        counted=verdict_id is not None and not unkept,
    )
    gate_line += unkept
    # BOTH channels (R6). Until this moved off SubagentStop nothing this hook
    # emitted could reach the orchestrator -- context on SubagentStop goes to the
    # subagent that stops and systemMessage never reaches the model -- so
    # `skills/ivy/SKILL.md` told it to aggregate by hand. PostToolUse delivers
    # additionalContext to the model in the same turn, so the orchestrator
    # routes on this line; its own aggregation is the fallback for a third
    # return that arrives with no `[ivy-gate]` line. At SubagentStop context would
    # give the critic that stopped another turn, so there the line is the user's.
    user_lines = [gate_line + not_kept, kept_line, violation_line]
    emit_hook_output(
        event,
        system_message="\n".join(line for line in user_lines if line),
        additional_context=gate_line if event in _AGENT_RESULT_EVENTS else None,
    )
    return 0


def _critic_slot(rounds: list[dict], agent: str) -> tuple[dict, int] | None:
    """The closed fan-out one agent voted in, and its place there, or None."""
    for closed in reversed(rounds):
        for n, entry in enumerate(closed["entries"]):
            if entry.get("agent_id") == agent:
                return closed, n
    return None


def _closed_slot(
    store: SideState, agent: object, wait_s: float
) -> tuple[dict, int] | None:
    """The closed fan-out a stopping critic voted in, and its place there, or None.

    Args:
        store: The session's side-state.
        agent: The agent id the stop carries.
        wait_s: How long to wait for a fan-out that has left the open tallies and is
            not kept yet: its row and its records are filed in between.
    """
    if not (isinstance(agent, str) and agent):
        return None
    deadline = time.monotonic() + wait_s
    while True:
        slot = _critic_slot(_kept_rounds(store.read(CLOSED_ROUNDS)), agent)
        if slot or time.monotonic() >= deadline:
            return slot
        time.sleep(0.05)


def _without_agent_id(rounds: list[dict], meta: dict) -> str | None:
    """The gate of a fan-out holding an unreadable vote that named no agent.

    Args:
        rounds: The ``gate``, ``entries`` and ``dispatch`` of each fan-out.
        meta: What the runtime noted of the subagent a message went to.

    Returns:
        The gate, when that subagent is a critic of it, else None. A critic whose
        description names another dispatch than the fan-out's is not of that fan-out.
    """
    description = str(meta.get("description") or "")
    gate = gate_from_description(description)
    asked = dispatch_id_from_description(description)
    if classify_type(str(meta.get("agentType") or "")).kind != "critic":
        return None
    unnamed = any(
        closed["gate"] == gate
        and entry.get("verdict") == UNREADABLE
        and not entry.get("agent_id")
        for closed in rounds
        if not (asked and closed["dispatch"])
        or closed["dispatch"].get("event_id") == asked
        for entry in closed["entries"]
        if isinstance(entry, dict)
    )
    return gate if unnamed else None


def _open_round_line(gate: str, value: dict, critic: dict) -> str:
    """What the orchestrator is told of a message to a critic whose round is open.

    Args:
        gate: The gate.
        value: The gate's open tally.
        critic: The critic's vote in it, or what the tally kept of its launch when it
            has none.
    """
    label = gate.upper()
    entries = tally_entries(value)
    voted = critic in entries
    who = critic_label(critic, (entries.index(critic) if voted else len(entries)) + 1)
    returned = f"({len(entries)} of 3 returned)"
    if not rests_without_verdict(value, critic):
        if critic.get("counted_at_stop"):
            return (
                f"[ivy-gate] {label} {who} was counted when it stopped "
                f"({critic['verdict']}, {len(entries)} of 3 returned) and stands; "
                "another answer changes nothing"
            )
        if voted:
            return (
                f"[ivy-gate] {label} {who}: its vote {critic['verdict']} was already "
                f"read and stands {returned}; another answer changes nothing"
            )
        return (
            f"[ivy-gate] {label} {who} has not been seen to stop {returned}: its vote is "
            "counted when it stops in this session, and a later answer replaces only an "
            f"{UNREADABLE} vote. Wait until it and the round's other critics are "
            f"reported as finished, then route on this round's newest {label} "
            "gate_verdict in the journal"
        )
    counted = (
        f"a readable answer takes the place of its {UNREADABLE} vote"
        if voted
        else "its reply is counted"
    )
    line = (
        f"[ivy-gate] {label} {who} was resumed while its round is open "
        f"{returned}: {counted} when it stops in this session. No "
        "line reaches you at that stop, so wait until it is reported as finished before "
        f"you route on {label}"
    )
    if voted:
        line += (
            ": when the third vote closes the round first, the answer closes the gate "
            f"again, so read this round's newest {label} gate_verdict in the journal "
            "then"
        )
    return line


def _note_resumption(data: dict, gate: str, agent: str) -> None:
    """Note in its open round that a critic runs again, so that a prompt keeps the round.

    A message can also come back after the stop it led to. Its critic then counts as
    running although it stopped with no readable verdict again: until its next stop, or
    until the round has been quiet for ``ROUND_KEPT_FOR``.

    Args:
        data: The message's hook payload.
        gate: The gate.
        agent: The critic's agent id.
    """

    def note(value: object) -> object:
        # The round can have closed, or the stop can have come, since the read.
        found = critic_in_open_round({gate: value}, agent) if value else None
        if found is None or not rests_without_verdict(value, found[1]):
            return DELETE if value is None else value
        return with_resumption(value, agent, _now())

    side_state(data).update(GATE_TALLY, note, key=gate)


def _unmark_in_open_round(data: dict, gate: str, agent: str) -> None:
    """Drop the mark of an answer that a stop counted, once a message's line gives it.

    Args:
        data: The message's hook payload.
        gate: The gate.
        agent: The critic's agent id.
    """

    def unmark(value: object) -> object:
        if value is None:
            return DELETE
        return with_entries(value, without_stop_mark(tally_entries(value), agent))

    side_state(data).update(GATE_TALLY, unmark, key=gate)


def _count_late_reply(data: dict) -> int:
    """PostToolUse on ``SendMessage``: count a resumed critic's reply in its own vote.

    Its line goes to both channels, also when the critic's stop came first and has
    counted the reply: that stop reached the user alone, so the gate's line then goes to
    the model and a short one to the user. While the critic's round is open its stop
    counts it, and the line says how to learn of it.
    """
    event = "PostToolUse"
    store = side_state(data)
    rounds = _kept_rounds(store.read(CLOSED_ROUNDS))
    tallies = store.read(GATE_TALLY) or {}
    agent = (data.get("tool_input") or {}).get("to")
    response = data.get("tool_response")
    failed = isinstance(response, dict) and response.get("success") is False
    slot = found = None
    if (rounds or tallies) and isinstance(agent, str) and agent:
        slot, found = _critic_slot(rounds, agent), critic_in_open_round(tallies, agent)
        if slot is None and found is None:
            own = transcript_file({**data, "agent_id": "any"})
            metas = subagent_metas(own.parent) if own else {}
            if agent not in metas:
                named = [key for key, meta in metas.items() if meta.get("name") == agent]
                agent = named[0] if len(named) == 1 else ""
            slot, found = _critic_slot(rounds, agent), critic_in_open_round(tallies, agent)
            known = slot or found
            opened = [
                {
                    "gate": key,
                    "entries": tally_entries(value),
                    "dispatch": tally_dispatch(value)[0],
                }
                for key, value in tallies.items()
            ]
            meta = metas.get(agent, {})
            # A message that failed asked for no answer, so none goes uncounted.
            gate = (
                None
                if known or failed
                else _without_agent_id([*rounds, *opened], meta)
            )
            if gate:
                line = (
                    f"[ivy-gate] {gate.upper()} late reply of agent {agent} not counted: "
                    "a critic of that fan-out failed without naming its agent, so no "
                    "vote can be told to be this one's"
                )
                emit_hook_output(event, system_message=line, additional_context=line)
                return 0
    # A list kept in the old shape counts no return, so nothing is said of its critics.
    if found and not failed and isinstance(tallies[found[0]], dict):
        gate, critic = found
        if rests_without_verdict(tallies[gate], critic):
            _note_resumption(data, gate, agent)
        elif critic.get("counted_at_stop"):
            _unmark_in_open_round(data, gate, agent)
        line = _open_round_line(gate, tallies[gate], critic)
        emit_hook_output(event, system_message=line, additional_context=line)
        return 0
    if slot is None:
        # An envelope with no line: neither the user nor the model is told, and the
        # run is not recorded as one that ended without a word.
        emit_hook_output(event, system_message="")
        return 0

    def hand_back(entry: dict) -> tuple[str | None, str]:
        path = transcript_file({**data, "agent_id": agent})
        since = _parse(entry.get("at"))
        if path is None:
            return None, "the hook input names no transcript"
        if since is None:
            return None, _NO_VOTE_TIME
        try:
            return last_hand_back(path, since) or "", ""
        except OSError as exc:
            return None, (
                f"its transcript could not be read ({type(exc).__name__}: {path})"
            )

    recount = _recount(data, event, agent, *slot, hand_back, resumes=not failed)
    emit_hook_output(
        event,
        system_message="\n".join(
            filter(None, (recount.short or recount.line, recount.kept))
        ),
        additional_context=recount.line,
    )
    return 0


def _count_late_stop(
    data: dict, closed: dict, n: int, reply: tuple[str | None, str] | None = None
) -> int:
    """SubagentStop: count the answer of a critic whose fan-out has closed.

    Args:
        data: The SubagentStop payload.
        closed: The closed fan-out the critic voted in.
        n: The place of its vote there.
        reply: What the stop gives, as :func:`_resumed_reply` does, when it was read
            already.
    """
    event = "SubagentStop"
    entry = closed["entries"][n]
    # Before the slot is locked, because a stop on plain text can wait a second here.
    reply = reply or _resumed_reply(data, entry)
    recount = _recount(
        _as_result_of(data, entry.get("call")),
        event,
        entry["agent_id"],
        closed,
        n,
        lambda _: reply,
    )
    if not recount.counted and not recount.kept:
        emit_noop(event, recount.line.removeprefix("[ivy-gate] "))
        return 0
    lines = filter(None, (recount.line, recount.kept))
    emit_hook_output(event, system_message="\n".join(lines))
    return 0


class _Recount(NamedTuple):
    """What came of a late reply.

    Attributes:
        line: The ``[ivy-gate]`` line that says it.
        short: What the user gets in its place, who has read the gate's line at the vote
            that a stop gave, or ``""`` for the line itself.
        kept: The line that says where the reply was preserved, or ``""``.
        counted: Whether the gate closed again with the reply.
    """

    line: str
    short: str
    kept: str
    counted: bool


def _recount(
    data: dict,
    event: str,
    agent: str,
    closed: dict,
    n: int,
    read: Callable[[dict], tuple[str | None, str]],
    resumes: bool = False,
) -> _Recount:
    """Count a critic's late reply in its own vote of a closed fan-out.

    It runs whole under the slot's lock, so the replies of two critics resumed
    together are counted one after the other, and one reply that a stop and a
    message's result both bring is counted once. Every reason not to count is asked
    before the first write, and the journal is asked again under its own lock as the
    row is written. What the reply is not counted for changes no vote.

    Args:
        data: The payload that the records of the vote are written from.
        event: The event the reply came on.
        agent: The critic's agent id.
        closed: The fan-out, as the slot held it before the lock.
        n: The place of the critic's vote in it.
        read: Handed the critic's entry; gives the reply's text, or None and why
            there is none.
        resumes: Whether the event is a message that reached the critic. When it brings
            no answer the critic counts as running until its next stop, and the gate's
            line tells to wait for it.

    Returns:
        What came of it, for the event's line.
    """
    gate = closed["gate"]
    label = gate.upper()
    who = f"{label} {critic_label(closed['entries'][n], n + 1)}"
    home = _Home(**closed["home"]) if closed["home"] else None
    said = {"line": "", "short": "", "kept": "", "counted": False}
    # The line of a gate closed again whose fan-out the store then did not take.
    unkept = ""
    # A second fan-out of the same request has written no row yet: only its open
    # tally shows it. Read here, because a slot's update reads no other slot.
    opened = side_state(data).read(GATE_TALLY, gate)
    in_flight = (
        f"a newer {label} fan-out is open "
        f"({len(tally_entries(opened))} of 3 returned)"
        if opened is not None
        else None
    )

    def refuse(why: str) -> None:
        said["line"] = f"[ivy-gate] {who} replied late; not counted: {why}"

    def recount(value: object) -> object:
        """The rounds with this critic's reply counted, or as they are."""
        nonlocal unkept
        rounds = _kept_rounds(value)
        found = _critic_slot(rounds, agent)
        if found is None:
            refuse("its fan-out is no longer kept")
            return value if value is not None else DELETE
        closed, n = found
        entry = closed["entries"][n]
        earlier, dispatch = closed["verdict_event_id"], closed["dispatch"]
        standing = RoundRecords(**closed["standing"])

        def newer(rows: list[dict]) -> str | None:
            return newer_than_round(
                rows,
                gate,
                verdict_event_id=earlier,
                dispatch=dispatch,
                closed_at=_parse(closed["closed_at"]),
            )

        def overtaken() -> str | None:
            """Why the fan-out's newest verdict is no longer the gate's own, or None."""
            why = in_flight
            if home is None or earlier is None:
                return why or "its fan-out wrote no gate_verdict"
            try:
                why = why or newer(load_entries(Path(journal_path(home.protocol_dir))))
            except JournalUnreadableError as exc:
                why = str(exc)
            if why is None and dispatch:
                why = settled_since(dispatch["home"], payload_session_id(data), standing)
            return why

        def unmarked() -> dict:
            """The rounds with this critic's vote no longer marked as news of a stop."""
            closed["entries"] = without_stop_mark(closed["entries"], agent)
            return {"rounds": rounds}

        if entry["verdict"] != UNREADABLE:
            newest = _kept_line(closed.get("gate_line"))
            if event != "SubagentStop" and newest and entry.get("counted_at_stop"):
                # "From it": the gate's line can wait for another critic's answer.
                stands = "and stands; another answer from it changes nothing"
                if why := overtaken():
                    said["line"] = (
                        f"[ivy-gate] {who} was counted when it stopped "
                        f"({entry['verdict']}) {stands}; its gate line is not "
                        f"repeated: {why}"
                    )
                    return unmarked()
                counted = f"{critic_label(entry, n + 1)} was counted when it stopped"
                waits_for = _still_resumed(resumed_critics(closed), closed["entries"])
                gate_line = _say_gate(label, newest, waits_for)
                said["line"] = f"{gate_line}; {counted} {stands}"
                said["short"] = f"[ivy-gate] {label} {counted}"
                return unmarked()
            refuse(f"its vote {entry['verdict']} was already read and stands")
            if event == "SubagentStop" and _gives_another_verdict(entry, read(entry)[0]):
                return unmarked()
            return value
        text, why = read(entry)
        verdict = None if text is None else _read_verdict(text)
        if verdict or (event == "SubagentStop" and why != _HAND_BACK_PENDING):
            closed["resumed"] = others_resumed(closed, agent)
        elif resumes:
            closed["resumed"] = with_resumption(closed, agent, _now())["resumed"]
        # Of the rounds in `value` too: they are the same objects.
        if text is None:
            refuse(why)
            return value
        if verdict is None:
            why = (
                f"it has handed back no readable verdict; its {UNREADABLE} vote stands"
            )
            if event != "SubagentStop" and home and earlier:
                # The round's newest row, and not the one that supersedes `earlier`:
                # the answer of another resumed critic can supersede that one in turn.
                why += (
                    ". A critic that still runs is counted when it stops in this "
                    "session: once it and any other resumed critic of the round are "
                    "reported as finished, read in the journal this round's newest "
                    f"{label} gate_verdict; when none is newer than {earlier}, the vote "
                    "stands"
                )
            refuse(why)
            return value

        reply, kept, _ = _keep_reply(gate, text, home)
        if kept:
            said["kept"] = f"[ivy-gate] recorded 1 critic reply to {kept}"
        if home is None or earlier is None:
            refuse(f"its fan-out wrote no gate_verdict ({verdict.value} read)")
            return value
        if why := overtaken():
            refuse(f"{why}, so the earlier vote stands ({verdict.value} read)")
            return value

        entries = list(closed["entries"])
        entries[n] = {
            **entry,
            "verdict": verdict.value,
            **_said(verdict),
            "reply": reply,
            "at": _now(),
            "counted_at_stop": event == "SubagentStop",
        }
        line, verdict_id = _close_round(
            data,
            gate,
            entries,
            home,
            dispatch,
            standing,
            supersedes=earlier,
            skip_if=lambda rows: newer(rows) is not None,
        )
        if verdict_id is None:
            refuse(f"the journal took no new gate_verdict ({verdict.value} read)")
            return value
        said["counted"] = True
        line = line._replace(
            filed=f"{line.filed}; counts the late {verdict.value} of "
            f"{critic_label(entry, n + 1)}, superseding gate_verdict {earlier}"
        )
        waits_for = _still_resumed(closed["resumed"], entries)
        said["line"] = _say_gate(label, line, waits_for)
        unkept = _say_gate(label, line, waits_for, counted=False)
        closed.update(
            entries=entries,
            verdict_event_id=verdict_id,
            standing=asdict(standing),
            gate_line=line._asdict(),
        )
        return {"rounds": rounds}

    # What is said when the store cannot take the update, and so never runs it.
    refuse("the closed fan-outs could not be updated")
    # Slow for a function run under a slot's lock: it reads the transcript and the
    # journal, and files the row and the records. All of it has to come before the
    # next recount reads the slot, or two critics resumed together would each count
    # over the same votes.
    change = side_state(data).update(CLOSED_ROUNDS, recount)
    if unkept and not change.applied:
        # The kept fan-out does not know the row just filed, which reads as a newer
        # round's to the next recount.
        said["line"] = f"{unkept}{_not_kept('the closed fan-outs could not be updated')}"
    return _Recount(**said)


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


def _subagent_reply(
    data: dict, since: datetime | None = None
) -> tuple[str | None, str]:
    """Return a stopping subagent's reply, or why this stop gives none to read.

    A subagent that ends by calling ``SubagentHandback`` stops with an empty
    ``last_assistant_message`` (hook-review ticket 48: ``message_length`` 0 on
    every hand-back stop measured), so §6.1 and §6.3 read "" and called the
    reply conforming. Its report is that call's ``input.message`` in the
    subagent's own transcript, written over a second before the stop fires and
    some 30-40 KB from the file's end, so one tail read finds it unwaited.

    One that stops on plain text and is sent back to make that call stops again
    after it, so the text is not its reply. A text the runtime lets through is.

    Args:
        data: The SubagentStop payload.
        since: Take only a hand-back written after this time; None takes any.

    Returns:
        ``(reply, why)``: ``last_assistant_message`` when it holds text and no
        hand-back is demanded, else the ``message`` of the last
        ``SubagentHandback`` call in the tail of the subagent's own transcript,
        with an empty *why*; or None and the clause that says why there is no
        reply to read.
    """
    # Unless the payload names both an agent id and a session id,
    # transcript_file names the parent session's transcript, and a hand-back
    # found there is not this subagent's reply.
    ids = (data.get("agent_id"), data.get("session_id"))
    named = all(isinstance(value, str) and value for value in ids)
    path = transcript_file(data) if named else None
    # The path built from those ids misses a workflow's agent, whose transcript
    # lies in the workflow's subfolder; the stop names the file itself.
    own = data.get("agent_transcript_path")
    if isinstance(own, str) and own:
        path = Path(own)

    last = data.get("last_assistant_message")
    if isinstance(last, str) and last.strip():
        if path is not None and hand_back_demanded(path, last, ROW_WAIT_S):
            return None, _HAND_BACK_PENDING
        return last, ""

    not_found = "its stop carries no message and no hand-back was found"
    if path is None:
        what = "transcript" if named else "agent or no session"
        return None, f"{not_found} (the stop names no {what})"
    try:
        text = last_hand_back(path, since)
    except OSError as exc:
        return None, f"{not_found} ({path}: {type(exc).__name__})"
    if text is None:
        return None, (
            f"{not_found} (no {HAND_BACK_TOOL} call "
            f"{'since its vote ' if since else ''}in the last "
            f"{TURN_TAIL_START_BYTES // 1024} KiB of {path})"
        )
    if not text.strip():
        return None, "its stop carries no message and its hand-back holds no text"
    return text, ""


def _first_stop_on_text(data: dict) -> bool:
    """Whether a subagent ended on plain text at a stop that no stop came before.

    One that handed its report over stops with no text. Its run is over, so
    another turn would reach neither it nor its caller.
    """
    last = data.get("last_assistant_message")
    return (
        data.get("stop_hook_active") is False
        and isinstance(last, str)
        and bool(last.strip())
    )


def _read_subagent_stop(data: dict) -> int:
    """SubagentStop: the §6.1 specialist and §6.3 auditor read-back, and the vote of a
    critic that ran in the background or was resumed."""
    # An Agent(name=..., subagent_type=...) dispatch loses its type by the time
    # this event fires, so the resolver reads it back from what the dispatch
    # hook recorded.
    identity = resolve_agent(data)

    if identity.kind == "specialist":
        section, validate = "§6.1", validate_specialist_return
    elif identity.kind == "critic":
        store, agent = side_state(data), data.get("agent_id")
        tallies = store.read(GATE_TALLY) or {}
        found = critic_in_open_round(tallies, agent)
        if found:
            return _count_stopped_critic(
                data, identity.short, tallies[found[0]], *found
            )
        # A round that is just closing is in neither slot. No wait while a critic's own
        # result is still to come: this can be the first stop of that critic.
        wait_s = 0.0 if awaits_result(tallies) else _KEEP_WAIT_S
        slot = _closed_slot(store, agent, wait_s)
        if slot:
            return _count_late_stop(data, *slot)
        # Read at PostToolUse:Agent (ticket 27, R2), where the dispatch's
        # description names the gate. Validating here as well would journal a
        # malformed reply twice, and the old "reply conforms" line was emitted
        # for an EMPTY critic reply that then stalled its gate.
        emit_noop(
            "SubagentStop",
            f"{identity.short} critic reply read where it was returned, not here: at "
            "PostToolUse:Agent, or at PostToolUse:SendMessage for a resumption; no "
            "round of this session launched it in the background or holds its vote",
        )
        return 0
    elif identity.kind == "auditor":
        # The blind read-back auditor (§6.3). It needs its own branch, not
        # membership in either set above: a VERDICT_* token from an auditor
        # must never be counted into a gate fan-out it takes no part in, which
        # is the precise failure §6.3 exists to prevent. Falling through to the
        # `else` instead would have been quieter and just as wrong: the
        # validator would never run.
        section, validate = "§6.3", validate_auditor_return
    else:
        emit_noop("SubagentStop", _no_contract_line(identity))
        return 0

    reply, why = _subagent_reply(data)
    if reply is None:
        emit_noop(
            "SubagentStop",
            f"{identity.short} reply not read against {section}: {why}",
        )
        return 0
    if identity.kind == "specialist" and _first_stop_on_text(data):
        request = ask_for_object(data)[0] if lacks_object(reply) else None
        if request is not None:
            # Not judged: the turn this gives ends in another stop, and that one
            # is read.
            emit_hook_output(
                "SubagentStop",
                system_message=(
                    f"[ivy-return] {identity.short} stopped on a report with no JSON "
                    "object and gets one more turn; recorded 1 ask to side-state "
                    "slot REPORT_ASKED"
                ),
                additional_context=request,
            )
            return 0
    violations = validate(reply)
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
        if args.event == "PostToolUse" and data.get("tool_name") == "SendMessage":
            return _count_late_reply(data)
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
