#!/usr/bin/env python3
"""PostToolUse hook: stamp this session's id onto the records and journal rows the engine just wrote.

Fires on ``mcp__.*ivy_workflow_state`` and on the ``ivy_(verify|...)`` family
(the two engine tools that write journal rows). The second registration is the
eight-tool matcher it shares with the two hooks that parse those results
(``PARSED_TOOLS``, ``lib/hook_utils/parsed_tools.py``); of the eight, only
``ivy_verify`` writes journal rows, so on the other seven this hook finds no
``event_id`` to stamp and ends on an ``[ivy-noop]`` line. Every journal row carries a
``session_id`` in its envelope (journal map ticket 02, landed by 14): hook
writers fill it from their own payload, but the engine is handed no session
identity -- ``_handle_set`` receives ``(ctx, protocol, workflow, phase)`` and
nothing more -- so it writes ``null`` and **returns the ``event_id``(s) it
wrote** (``journal_event_ids``; ``append_journal`` also ``event_id``;
``ivy_verify`` also ``journal_protocol_dir``). This hook takes those ids off
the tool response and rewrites exactly those rows under ``journal_lock``.

Why this cannot stamp a peer's row: a PostToolUse hook's ``tool_response`` is
the response Claude Code delivered to THIS session's tool call, so every id in
it names a row this session's call wrote. A recovered ``ivy_verify`` answer
(one carrying ``recovered_from``) is no exception: it names the rows of the
earlier run it was answered from, and the engine keeps those ids on it only
when that run's caller had this call's session and ``protocol``, and drops
them otherwise. So the ids still name rows this session wrote: rows the hook
already stamped when that run's reply arrived stay as they are, and rows a
lost reply never named are stamped now, by the session that wrote them. The
one row a call writes on a peer's behalf -- ``workflow_ended {superseded}``,
which ends whatever flag the new ``set`` displaced -- is deliberately never
named by the tool, and a row already carrying a stamp is never overwritten.

Same design as ``record/workflow-session.py``, which stamps the active-workflow
FILE on ``set``: a hook fires every time, whereas a caller-side ``session_id``
parameter would compete with everything else in a model's context. Never fails
the tool call: an unstamped row degrades to ``null`` = "not mine", the
fail-closed reading every consumer (``owed_gates``, the style overlay) already
applies.

The journal to rewrite is the one the tool response NAMES (``protocol_dir`` /
``journal_protocol_dir``), never one this hook resolves for itself -- the
shared workspace setting is not a destination (journal map ticket 06).

**The record, too.** A record act (``ivy_workflow_state(action="record", act=...)``)
writes a determination, ticket or effort file with this session's fields null -- a
claim's session, the author of a note, a history entry or a citation, a
determination's session and AI stamp -- and returns the act's one timestamp
(``at``). The hook fills the null fields carrying that timestamp, under the home's
record lock, before it touches the journal (``lib/record_stamp.py``). The
records a determination act wrote besides its own are stamped in the same hold,
from the ids its result names: each determination a supersession names
(``superseded_ids``) and the question ticket a withdrawal reopened
(``question_ticket_id``; a ticket it opened has no session field). For a
determination it also computes the AI stamp from this session's transcript
(``lib/ai_stamp.py``). A note, an amendment or an effort act returns no journal
row, so the record branch does not wait on one.

**The status bar's claim.** After a claim, a release or a close it writes the
session's held record tickets as the ``claim`` Session section
(``lib/ticket_claim.record_claim_change``), from the ticket id the action returned:
the only writer that knows the session. When the act ended another session's
claim -- the user releasing or closing a ticket a session holds -- that session's
file is rewritten too, so no bar keeps a claim that has ended. The plugin option
``enable_ticket_claim`` never gates this: a record claim carries a refusal rule.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib import ai_stamp, ticket_claim  # noqa: E402
from lib.hook_utils import (  # noqa: E402
    emit_hook_output,
    emit_noop,
    push_warning,
    read_stdin,
    run_hook_main,
    unwrap_tool_response,
)
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.hook_utils.rendered_result import reply_header  # noqa: E402
from lib.record_stamp import (  # noqa: E402
    RecordStamp,
    RecordStampError,
    ended_by_user,
    ended_claim_holder,
    stamp_record,
)
from lib.workflow_state import journal_path  # noqa: E402
from lib.workflow_state.locking import journal_lock  # noqa: E402
from lib.workflow_state.schema import (  # noqa: E402
    JournalUnreadableError,
    dump_entries,
    load_entries,
)

#: The acts that start or end a claim, and so change the status bar's ``claim``.
_CLAIM_ACTS = frozenset({"claim", "release", "close"})


def event_ids_from_response(data: dict | None) -> list[str]:
    """The journal rows a tool response says it wrote, in response order.

    Args:
        data: The reply header's values, or None when the response
            carried none.

    Returns:
        ``journal_event_ids`` when present (the uniform list every engine
        writer returns), else the scalar ``event_id`` as a one-element list,
        else ``[]``. A response with neither -- a read, a clear of nothing, an
        ``ivy_verify`` that journalled nothing -- has nothing to stamp.
    """
    if not isinstance(data, dict):
        return []
    ids = data.get("journal_event_ids")
    if isinstance(ids, list):
        return [str(i) for i in ids if i]
    single = data.get("event_id")
    return [str(single)] if single else []


def stamp_rows(journal: Path, event_ids: list[str], session_id: str) -> list[str]:
    """Set ``session_id`` on the rows whose ``event_id`` is listed and still null.

    One critical section over read-modify-write, on the same ``<journal>.lock``
    sidecar every other writer takes, so a hook appending concurrently is
    serialised rather than clobbered. A row already stamped is left alone: the
    stamp is a statement about who wrote the row, and rewriting it would turn a
    record into an opinion.

    Args:
        journal: The journal file the tool response named.
        event_ids: The ids to stamp.
        session_id: The bare payload id of this session.

    Returns:
        The ids actually stamped, in file order.

    Raises:
        JournalUnreadableError: The journal exists but cannot be parsed. Left
            in place -- the next append quarantines it; this hook writes
            nothing it cannot read.
        OSError: The journal or the lock beside it cannot be written; the rows stay null.
    """
    wanted = set(event_ids)
    stamped: list[str] = []
    with journal_lock(journal):
        entries = load_entries(journal)
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            event_id = entry.get("event_id")
            if event_id in wanted and entry.get("session_id") is None:
                entry["session_id"] = session_id
                stamped.append(str(event_id))
        if stamped:
            dump_entries(journal, entries)
    return stamped


class RecordAct(NamedTuple):
    """A record act the tool response reports done.

    Attributes:
        act: The act's name (``claim``, ``note``, ...).
        record_id: The determination, ticket or effort it wrote.
        at: The act's one timestamp.
        state_dir: The home's state directory, ``<home>/.panther-ivy``.
        home: The home the call named, a protocol or ``plugin``; ``None`` when it named none.
        ticket_id: The ticket, on a ticket act; ``None`` otherwise.
        also: The other records the act wrote, as its result names them: the determinations
            a supersession named, the question ticket a withdrawal reopened or opened.
    """

    act: str
    record_id: str
    at: str
    state_dir: Path
    home: str | None
    ticket_id: str | None
    also: tuple[str, ...] = ()


def _other_records(data: dict, record_id: str) -> tuple[str, ...]:
    """The records besides ``record_id`` a determination act's result names, once each."""
    named = data.get("superseded_ids")
    ids = list(named) if isinstance(named, list) else []
    ids.append(data.get("question_ticket_id"))
    others: list[str] = []
    for other in ids:
        if isinstance(other, str) and other and other != record_id and other not in others:
            others.append(other)
    return tuple(others)


def record_act(data: dict | None, tool_input: Any) -> RecordAct | None:
    """The record act a successful response reports, or ``None`` for any other response.

    Args:
        data: The reply header's values.
        tool_input: The call's input, for the home.

    Returns:
        The act, when the response is a success naming ``act``, ``record_id``, ``at`` and
        ``protocol_dir``.
    """
    if not isinstance(data, dict) or data.get("success") is not True:
        return None
    act, record_id, at = data.get("act"), data.get("record_id"), data.get("at")
    protocol_dir = data.get("protocol_dir")
    if not (
        isinstance(act, str)
        and isinstance(record_id, str)
        and isinstance(at, str)
        and isinstance(protocol_dir, str)
        and act
        and record_id
        and at
        and protocol_dir
    ):
        return None
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    home = tool_input.get("protocol")
    ticket_id = data.get("ticket_id")
    return RecordAct(
        act=act,
        record_id=record_id,
        at=at,
        state_dir=Path(journal_path(str(protocol_dir))).parent,
        home=home if isinstance(home, str) and home else None,
        ticket_id=ticket_id if isinstance(ticket_id, str) and ticket_id else None,
        also=_other_records(data, record_id),
    )


def _stamp_the_record(
    hook_input: dict, act: RecordAct, session_id: str
) -> tuple[RecordStamp | None, str]:
    """Stamp the act's record; return it and the clause for the line."""
    stamp = None
    gaps: tuple[str, ...] = ()
    if act.record_id.startswith("d-"):
        computed = ai_stamp.compute_ai_stamp(hook_input, ai_stamp.plugin_root())
        stamp, gaps = computed.stamp, computed.gaps
    try:
        result = stamp_record(
            act.state_dir, act.record_id, act.at, session_id, ai_stamp=stamp, also=act.also
        )
    except RecordStampError as exc:
        push_warning(f"[ivy-stamp] {act.act} record {act.record_id} not stamped: {exc}")
        return None, f"{act.record_id} not stamped"
    for entry in result.unresolved:
        push_warning(f"[ivy-stamp] {act.act} record {act.record_id} cites the user's answer unresolved at {entry}")
    for other_id, why in result.skipped:
        push_warning(f"[ivy-stamp] {act.act} record {other_id} not stamped: {why}")
    clauses = [
        f"session_id: {session_id[:8]} (was: null) on {', '.join(record.sites)} "
        f"in {record.path}"
        for record in (result, *result.also)
        if record.sites
    ]
    if "ai_stamp" in result.sites and stamp is not None:
        models = ", ".join(stamp["models"]) or "none read"
        clauses[0] += f"; ai_stamp: models {models} (was: null)"
        if gaps:
            clauses[0] += f", partial: {'; '.join(gaps)}"
    return result, "; ".join(clauses)


def _claim_clauses(act: RecordAct, record: RecordStamp | None, session_id: str) -> list[str]:
    """Write the status bar's ``claim`` for the caller and any former holder; name each write."""
    if act.act not in _CLAIM_ACTS or act.home is None or act.ticket_id is None:
        return []
    held = act.act == "claim"
    clauses: list[str] = []
    own = ticket_claim.record_claim_change(session_id, act.home, act.ticket_id, held)
    if own.spoke:
        clauses.append(own.clause)
    if held:
        return clauses
    holder = ended_claim_holder(record.record, act.act, act.at) if record else None
    if holder is not None and holder != session_id:
        theirs = ticket_claim.record_claim_change(holder, act.home, act.ticket_id, False)
        clauses.append(f"former holder {holder[:8]}'s {theirs.clause}")
    elif holder is None and record is not None and ended_by_user(record.record, act.act, act.at):
        clauses.append("the former holder's claim not rewritten (the ended claim names no session)")
    return clauses


def main() -> int:
    hook_input = read_stdin()
    session_id = payload_session_id(hook_input)
    if session_id is None:
        # No payload id means nothing can be claimed: the row stays null,
        # which every reader already treats as "not mine".
        emit_noop("PostToolUse", "no session id in the hook payload; rows and records stay null")
        return 0

    data = reply_header(unwrap_tool_response(hook_input.get("tool_response", "")))
    act = record_act(data, hook_input.get("tool_input"))
    clauses: list[str] = []
    quiet: list[str] = []
    record: RecordStamp | None = None
    if act is not None:
        record, clause = _stamp_the_record(hook_input, act, session_id)
        if clause:
            clauses.append(clause)
        else:
            quiet.append(f"no null field of {act.record_id} carries {act.at}")

    event_ids = event_ids_from_response(data)
    protocol_dir = None
    if isinstance(data, dict):
        protocol_dir = data.get("journal_protocol_dir") or data.get("protocol_dir")
    if not event_ids:
        quiet.append("the tool response names no journal rows to stamp")
    elif not protocol_dir:
        quiet.append("the tool response names no journal to stamp in")
    else:
        journal = Path(journal_path(str(protocol_dir)))
        try:
            stamped = stamp_rows(journal, event_ids, session_id)
        except JournalUnreadableError as exc:
            stamped = []
            quiet.append(f"journal unreadable, nothing stamped: {exc}")
        except OSError as exc:
            # The rows are in the journal and stay null, "not mine" to every reader.
            stamped = []
            push_warning(
                f"[ivy-stamp] rows not stamped in {journal}: {type(exc).__name__}: {exc}"
            )
            clauses.append(f"row(s) {', '.join(event_ids)} not stamped")
        else:
            if not stamped:
                quiet.append(f"no null row among {', '.join(event_ids)} to stamp in {journal}")
        if stamped:
            # T3 shape ("<thing>: <new> (was: <prev>)"): this hook REWRITES rows; it
            # appends nothing, so the T2 wording would be false.
            clauses.insert(
                0,
                f"session_id: {session_id[:8]} (was: null) on "
                f"{len(stamped)} row(s) [{', '.join(stamped)}] in journal at {journal}",
            )

    if act is not None:
        clauses += _claim_clauses(act, record, session_id)

    if not clauses:
        emit_noop("PostToolUse", "; ".join(quiet))
        return 0
    emit_hook_output("PostToolUse", system_message="[ivy-stamp] " + "; ".join(clauses))
    return 0


if __name__ == "__main__":
    run_hook_main("PostToolUse", main)
