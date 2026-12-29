#!/usr/bin/env python3
"""Which gates are OWED a fan-out, read off the workflow journal.

Ticket 03 (D9) moved the three-critic dispatch off the PostToolUse hooks and
onto the orchestrator's turn boundary: hooks detect and record, the orchestrator
dispatches. This module is the consumer half of that hand-off, and it exists as
code rather than as prose in `skills/ivy/SKILL.md` for one reason — the drain has
to be *testable*. The map this change comes from is named for mechanisms believed
live on the strength of their own source text, and an idempotency rule that lives
only in an instruction is exactly that.

The drain IS the pairing. A gate is owed on a file while its `gate_dispatched` has
no `gate_verdict` for the same gate and the same file with a later timestamp, and
`record/return-shape.py` writes that verdict on the third critic of a fan-out. No
separate consume-marker exists, and none should be added: a second marker would be
a second thing to get out of step.

**A verdict pairs by its gate AND the artifact it judged.** Its row names the
dispatch it answers (`dispatch_event_id`), and that row names the artifact; a user's
answer names the held vote (`answers`), and so the artifact that vote judged. Paired
by the gate alone, one G2 vote closed every layer file written before it. Two
dispatches of one file ask one question, so one later vote closes both, and a file
named by an absolute path is the file named from the Workspace root (`_judged_file`).
Rows that name no artifact pair by the gate. A verdict that names neither a dispatch
nor a vote, a row written before votes named their dispatch or one written by hand,
answers its gate's newest dispatch before it, whichever session wrote that dispatch.
One that names a row this journal no longer holds closes nothing: its file cannot be
told.

**The journal is SHARED between concurrent sessions**, so a gate is owed only to
the session that recorded it. Without that filter a peer writing a layer on the
same protocol would have their `gate_dispatched` drained here — three critics
fanned out on someone else's file, and for G0b a plan-fidelity verdict rendered
about a stranger's action, offering this user a `git restore` for work they did
not do. That is the defect 03-A was written to fix, reintroduced at the consumer
end; the hook stamps `session_id` so the drain can refuse it. Two live sessions
reading the same oldest owed gate would also both dispatch, and
`record/return-shape.py` would see six verdicts for one gate.

**A gate whose fan-out did not vote SOUND is HELD** (`held_gates`). The verdict
ends "owed", so without a second read nothing would keep the audited work back
once an ABSTAIN or UNSOUND was written. A held gate holds specialist work on its
protocol until the user answers accept or fix; the orchestrator journals that
answer as a `gate_verdict` whose `vote` is `USER_ANSWER_VOTE`, and either answer
releases the hold. The hold follows the same ownership rule as the drain: only
this session's dispatch can be held for it, and any newer verdict releases it,
whoever wrote that verdict. It has no freshness window: an unanswered question
stays unanswered however old it is.

**A gate whose UNSOUND opened GAP tickets cannot run again on the file it judged
while one stands** (`gap_blocked_gates`). The gate tally writer opens one work
ticket per finding an UNSOUND vote cites; until each is closed or the user has
deferred it, a critic dispatched for that gate on that file is refused, so a
re-run cannot vote SOUND over a finding nobody settled. The same gate runs on
another file. The specialists are not refused by the tickets: the user's "fix"
still sends the repairer. Every such ticket in the home counts, whichever
session's fan-out opened it. The gate is read from the ticket file itself (its
copy of the verdict's payload) and the judged file from the determination the
same vote wrote, rather than from the journal, because a journal row is rotated
into the archive while a ticket stays open. A ticket whose judged file is not
known blocks its gate on every file. So does every G5 ticket: each trace review
judges the folder of a new run, so a block by file would never hold.

**G7 and G8 are drained and refuse nothing** (`REFUSING_GATES` leaves them out).
They judge triage's diagnosis and its repair, and the orchestrator routes their
votes by dispatching triage again, so they hold no protocol and keep no specialist
back.

Deliberately NOT handled here:

- **G0 and G6** — they have their own branches in the orchestrator's Phase 1.5.
  G0 is keyed on `plan_approved`. G6 is keyed on the `gate_dispatched{g6}` record
  `record/turn-end.py` writes at a turn end with a fresh batch (it was keyed on
  `turn_end` until hook-review ticket 33), and it stays out of this drain: a g6
  record has no expiry and carries no single artifact, so the branch pairs it
  itself (ticket 15's rulings 3 and 4).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from lib.workflow_state.context import (
    _find_protocol_testing_root,
    _homes,
    _state_dir,
    home_label,
)
from lib.workflow_state.held_claims import is_closed, load_ticket, ticket_names
from lib.workflow_state.record_schema import RECORD_KINDS, is_record_file_name
from lib.workflow_state.schema import (
    UNREADABLE_YAML,
    JournalUnreadableError,
    load_entries,
    readable_rows,
)
from lib.workflow_state.workspace_file import place, stored_form

# The gates whose dispatch defers to the orchestrator boundary. Each is recorded
# by a hook: g0b/g2/g3/g5 by `posttooluse/gates/`, g4 by `record/workflow-error.py`,
# and g1, g7 and g8 by `record/phase-gates.py` when a `set` ends the phase each judges
# (hook-review ticket 33 for g1; until then the orchestrator was told to write G1's
# record itself and never once did).
DEFERRED_GATES = frozenset({"g0b", "g1", "g2", "g3", "g4", "g5", "g7", "g8"})

#: The drained gates that keep specialist work back while they are owed, and whose
#: vote holds the protocol when it is not SOUND. G7 and G8 judge triage's own
#: diagnosis and repair, and their votes route back to triage.
REFUSING_GATES = DEFERRED_GATES - {"g7", "g8"}

#: The gates whose UNSOUND vote opens GAP tickets: the ones whose vote the gate
#: tally writer records (``lib.gate_tally.DETERMINATION_GATES``, which imports
#: this module and so cannot be imported here; a test holds the two equal).
#: G0b judges a plan's first action and writes no record.
GAP_GATES = REFUSING_GATES - {"g0b"}

#: The gate whose tickets block it on every file: it judges the folder of one run,
#: and the next review judges another.
_RUN_FOLDER_GATE = "g5"

#: The ``opened_by`` of a ticket the gate tally writer opened.
_GAP_OPENER = "gate_tally_writer"

# Matches `is_workflow_stale` and gate_handlers._G0B_STALE_HOURS. An owed gate
# older than this describes an artifact the session has almost certainly moved
# past; firing a ~90 s fan-out about it would cost the user more than it informs.
OWED_WINDOW_HOURS = 2

#: The verdicts of an ``ivy_iut_test`` run that tested the implementation, and those
#: of a run that stopped before it had.
_FINISHED_RUN = frozenset({"pass", "fail"})
_UNFINISHED_RUN = frozenset({"incomplete", "timeout", "error"})

#: The ``vote`` of the ``gate_verdict`` the orchestrator writes for the user's
#: answer to a held gate, beside the critics' ``<n>-of-3`` and the skip's
#: ``inline-1-of-1``. No critic voted: the user answered accept (written
#: ``sound``) or fix (written ``unsound``), and a "fix" read as a critic's
#: UNSOUND would hold the gate it was meant to release.
USER_ANSWER_VOTE = "user"


def is_user_answer(payload: object) -> bool:
    """Whether a ``gate_verdict`` payload records the user's answer to a held gate.

    Args:
        payload: The verdict row's payload.

    Returns:
        True when its ``vote`` is :data:`USER_ANSWER_VOTE`.
    """
    return isinstance(payload, dict) and payload.get("vote") == USER_ANSWER_VOTE


def _parse(ts: object) -> datetime | None:
    """Parse a journal or transcript timestamp, tolerating the naive form as UTC.

    The journal's rows end in ``+00:00``, a Claude Code transcript's in ``Z``. This is
    the shared reader of both, so a new shape is taught here, once.
    """
    if not isinstance(ts, str) or not ts:
        return None
    try:
        parsed = datetime.fromisoformat(ts)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def owed_gates(
    entries,
    now: datetime | None = None,
    window_hours: int | None = OWED_WINDOW_HOURS,
    session_id: str | None = None,
    gates: frozenset[str] = DEFERRED_GATES,
) -> list[dict]:
    """Gates with an unpaired, still-fresh `gate_dispatched` owed to THIS session.

    Args:
        entries: Journal entries, oldest first, as `get_journal_entries` returns
            them. Each is a mapping with ``type``, ``ts`` and ``payload``.
        now: Reference time for the freshness window. Defaults to the current
            UTC time; pass a fixed value in tests.
        window_hours: How old a `gate_dispatched` may be and still be owed.
            ``None`` disables the window: a writer asking "does this session
            already have an unpaired record?" (`record/phase-gates.py`'s
            check for G1) needs the pairing rule without the drain's
            freshness rule, and reusing this function keeps one tested rule
            instead of two.
        session_id: Only gates recorded by this session are owed to it. An entry
            whose envelope ``session_id`` (journal map ticket 02 -- the sixth
            envelope key, beside ``event_id``; until 2026-09-21 the gate writers
            stamped it inside the payload instead) carries a different id, or no
            id at all, is somebody else's — fail closed, because a missed
            fan-out is recoverable on the next turn while a verdict rendered
            about a peer's artifact is not. Pass None to drain regardless of who
            recorded it; that is for offline inspection, never for dispatch.
        gates: The gates to read. The drain reads the deferred gates; binding
            a G6 fan-out to its dispatch row reads G6 alone.

    Returns:
        One dict per owed gate — ``{"gate", "ts", "artifact", "event_id"}`` —
        **oldest first**, so a caller taking the head dispatches the gate that
        has waited longest and nothing starves. A gate appears once per artifact,
        represented by that artifact's newest unpaired dispatch. A G5 row of a run
        that did not finish is left out once a later run of the same test on the
        same implementation finished; a run that finished always gets its review.

    The caller is expected to dispatch **one at a time**: a fan-out costs ~90 s,
    and `record/return-shape.py` keys its tally on the gate named in the dispatch
    description, so two fan-outs open at once make attribution ambiguous and it
    writes nothing at all.
    """
    now = now or datetime.now(timezone.utc)
    cutoff = None if window_hours is None else now - timedelta(hours=window_hours)

    newest_dispatch, newest_verdict = _newest_rows(entries, session_id, gates)
    finished = _finished_runs(entries) if "g5" in gates else {}

    owed = []
    for key, record in newest_dispatch.items():
        verdict = newest_verdict.get(key)
        if verdict is not None and verdict["_ts"] > record["_ts"]:
            continue  # paired -- the fan-out ran and was tallied
        if _outrun(record, finished):
            continue  # the run did not finish, and a later one of that test did
        if cutoff is not None and record["_ts"] < cutoff:
            continue  # stale -- the session has moved on
        owed.append(record)

    owed.sort(key=lambda r: r["_ts"])
    return [_public(r) for r in owed]


def _public(record: dict) -> dict:
    """A record without the keys only this module reads."""
    return {k: v for k, v in record.items() if not k.startswith("_")}


def held_gates(entries, session_id: str | None = None) -> list[dict]:
    """Gates whose fan-out for THIS session did not vote SOUND, still unanswered.

    A gate of :data:`REFUSING_GATES` is held on an artifact when this session's
    newest `gate_dispatched` for the two has a later `gate_verdict`, and the newest
    such verdict is neither ``sound`` nor the user's answer
    (:func:`is_user_answer`). A newer verdict of any kind on the same artifact,
    written by any session, releases it: ownership decides whose work is held,
    not who may close the question. No freshness window applies. A verdict holds
    the one artifact it judged, and nothing once that artifact was asked about
    again.

    Args:
        entries: Journal entries, oldest first, as `get_journal_entries` returns
            them.
        session_id: Only this session's dispatches can be held for it, by the
            same envelope rule as :func:`owed_gates`. Pass None to read every
            session's holds; that is for offline inspection, never for a
            decision.

    Returns:
        One dict per held gate and artifact -- ``{"gate", "artifact", "verdict", "vote",
        "tally", "verdict_event_id", "dispatch_event_id", "ts"}``, ``ts`` being
        the verdict's -- oldest verdict first, so the question that has waited
        longest is asked first.
    """
    newest_dispatch, newest_verdict = _newest_rows(entries, session_id, REFUSING_GATES)

    held = []
    for key, record in newest_dispatch.items():
        gate = record["gate"]
        verdict = newest_verdict.get(key)
        if verdict is None or verdict["_ts"] <= record["_ts"]:
            continue  # unpaired: owed or stale, never held
        payload = verdict["payload"]
        if is_user_answer(payload):
            continue  # the user answered: accept or fix, either releases it
        if str(payload.get("verdict") or "").lower() == "sound":
            continue
        held.append(
            {
                "gate": gate,
                "artifact": record["artifact"],
                "verdict": payload.get("verdict"),
                "vote": payload.get("vote"),
                "tally": payload.get("tally"),
                "verdict_event_id": verdict["event_id"],
                "dispatch_event_id": record["event_id"],
                "ts": verdict["ts"],
                "_ts": verdict["_ts"],
            }
        )

    held.sort(key=lambda r: r["_ts"])
    return [_public(r) for r in held]


def bind_dispatch(
    gate: str,
    session_id: str | None,
    event_id: str | None = None,
    *,
    now: datetime | None = None,
) -> dict | str:
    """The ``gate_dispatched`` row a critic fan-out answers, found across every home.

    A gate tally files in the home of the dispatch it answers, not in the home
    of whatever flag is live when the vote closes: the orchestrator drains a
    gate when its specialist returns, after that specialist cleared its flag.

    By id first: the row whose ``event_id`` the critics' ``description`` names,
    in any home. It binds only when this session wrote it and it is a dispatch
    of *gate*; an id no home holds binds nothing, and never falls back to the
    search. With no id, every home is searched for this session's unpaired,
    still-owed dispatches of *gate* (:func:`owed_gates`, with its window), and a
    row binds only when it is the only one: the oldest would be a guess among two
    files, and the vote would close the wrong one.

    Args:
        gate: The fan-out's gate, such as ``"g4"``.
        session_id: The dispatching session, the payload's.
        event_id: The dispatch row's id the description names, or None.
        now: Reference time for the search's window; defaults to now.

    Returns:
        ``{home, event_id, workflow, phase, artifact, preserved_output}``,
        ``home`` being the home's label (a protocol, or ``plugin``) and
        ``workflow`` and ``phase`` the row's envelope; or a sentence saying why
        nothing was bound.
    """
    if not session_id:
        return "the hook input names no session"
    root = _find_protocol_testing_root()[0]
    if root is None:
        return "no protocol-testing/ under the workspace root"
    journals: list[tuple[str, list]] = []
    unreadable: list[str] = []
    for home in _homes(root):
        path = Path(home) / ".panther-ivy" / "workflow-journal.yaml"
        try:
            journals.append((home, readable_rows(load_entries(path))))
        except JournalUnreadableError:
            unreadable.append(home_label(home))

    if event_id:
        for home, entries in journals:
            for entry in entries:
                if entry.get("event_id") != event_id:
                    continue
                if entry.get("type") != "gate_dispatched":
                    return f"dispatch {event_id} names a {entry.get('type')} row"
                if entry.get("session_id") != session_id:
                    return f"dispatch {event_id} is another session's row"
                named = entry["payload"].get("gate")
                if named != gate:
                    return f"dispatch {event_id} is a {named} row, not {gate}"
                return _binding(home_label(home), entry)
        unread = f" (unreadable: {', '.join(unreadable)})" if unreadable else ""
        return f"no home holds dispatch {event_id}{unread}"

    if unreadable:
        return f"the journal of {', '.join(unreadable)} could not be read"
    found = [
        (home, record["event_id"], entries)
        for home, entries in journals
        for record in owed_gates(
            entries, now=now, session_id=session_id, gates=frozenset({gate})
        )
    ]
    if not found:
        return (
            f"no home holds an unpaired {gate} dispatch of this session from the "
            f"last {OWED_WINDOW_HOURS} h"
        )
    homes = list(dict.fromkeys(home_label(home) for home, _, _ in found))
    if len(homes) > 1:
        names = ", ".join(homes)
        return f"{len(homes)} homes hold an unpaired {gate} dispatch of this session ({names})"
    if len(found) > 1:
        ids = ", ".join(str(found_id) for _, found_id, _ in found)
        return (
            f"{homes[0]} holds {len(found)} unpaired {gate} dispatches of this session, "
            f"and the description names none of them ({ids})"
        )
    home, found_id, entries = found[0]
    row = next(e for e in entries if e.get("event_id") == found_id)
    return _binding(home_label(home), row)


def _binding(home: str, row: dict) -> dict:
    """What a tally keeps of the dispatch row it is bound to."""
    payload = row["payload"]
    return {
        "home": home,
        "event_id": row.get("event_id"),
        "workflow": row.get("workflow"),
        "phase": row.get("phase"),
        "artifact": payload.get("artifact"),
        "preserved_output": payload.get("preserved_output"),
    }


@dataclass
class GapTickets:
    """The GAP tickets that stand in one home, by the gate each blocks.

    Attributes:
        by_gate: Each gate with an open, undeferred GAP ticket, mapped to those
            tickets' ids, in the order of their file names (an id is its file's
            stem, so the ids come sorted).
        judged: The file each of those tickets' votes judged, by ticket id, named
            from the Workspace root. A ticket that is not here blocks its gate on
            every file: its vote's record names no file, or it is a G5 ticket.
        unreadable: Ticket file names that did not parse into a mapping, or whose
            citations have a wrong shape; they block nothing, since no gate can be
            read from them.
        unattributed: Open, undeferred tickets the gate tally writer opened
            whose copied verdict names no gate it opens tickets for; they block
            nothing, since the gate is never guessed from a ticket's text.
    """

    by_gate: dict[str, list[str]] = field(default_factory=dict)
    judged: dict[str, str] = field(default_factory=dict)
    unreadable: list[str] = field(default_factory=list)
    unattributed: list[str] = field(default_factory=list)

    def blocking(self, gate: str, artifact: str | None) -> list[str]:
        """The tickets that keep a gate from running on one file.

        Args:
            gate: The gate, such as ``"g2"``.
            artifact: The file its critics would judge, in any form a dispatch row
                gives it, or None when it is not known.

        Returns:
            The ids, sorted: the gate's tickets whose vote judged this file, and
            those that block it on every file. All of the gate's tickets when
            *artifact* is None.
        """
        ids = self.by_gate.get(gate, [])
        if not artifact:
            return list(ids)
        file = _judged_file(artifact)
        return [tid for tid in ids if self.judged.get(tid, file) == file]


def _judged_file(path: str) -> str:
    """A judged file as two rows about it are compared: named from the Workspace root.

    A dispatch row gives an absolute path and a record gives it relative to the root.
    Either can hold the other form, and the file may have gone since. A text that no
    path can hold, such as one with a NUL, is compared as it stands.
    """
    root = _find_protocol_testing_root()[1]
    try:
        stored = place(path, root).stored
        return stored_form(stored, root) if root else stored
    except ValueError:  # a NUL byte, or a surrogate the file system cannot encode
        return path


def _gap_gate(ticket: dict) -> str | None:
    """The gate named by the verdict a GAP ticket copied when it was opened."""
    for cite in ticket.get("opened_citations") or []:
        if isinstance(cite, dict) and cite.get("kind") == "journal_row":
            gate = (cite.get("payload_copy") or {}).get("gate")
            if isinstance(gate, str) and gate in GAP_GATES:
                return gate
    return None


def _opening_verdict(ticket: dict) -> str | None:
    """The ``event_id`` of the ``gate_verdict`` row a GAP ticket names as its opener."""
    opener = ticket.get("opener")
    event_id = opener.get("event_id") if isinstance(opener, dict) else None
    return event_id if isinstance(event_id, str) and event_id else None


def _judged_by(protocol_dir: str | Path, verdicts: set[str]) -> dict[str, str]:
    """The file each of these votes judged, from the determination the vote wrote.

    One call of the gate tally writer writes the determination and the GAP tickets,
    and both cite the vote's ``gate_verdict`` row. A determination that was
    superseded or withdrawn since still names the file its vote judged.

    Args:
        protocol_dir: The home's directory.
        verdicts: The ``event_id`` of each ``gate_verdict`` row asked about.

    Returns:
        The judged file by ``event_id``. A vote is absent when no determination that
        can be read cites it, when the one that does names no file, or when two do not
        agree on it.
    """
    if not verdicts:
        return {}
    folder = _state_dir(str(protocol_dir)) / RECORD_KINDS["determination"][1]
    try:
        names = [n for n in os.listdir(folder) if is_record_file_name(n)]
    except OSError:
        return {}
    files: dict[str, set[str | None]] = {}
    for name in names:
        try:
            text = (folder / name).read_text(encoding="utf-8")
            # Most of a home's determinations answer another vote, and a parse is slow.
            record = yaml.safe_load(text) if any(v in text for v in verdicts) else None
        except UNREADABLE_YAML:
            continue
        if not isinstance(record, dict) or record.get("decider") != "gate":
            continue
        subject, cites = record.get("subject"), record.get("citations")
        file = subject.get("file") if isinstance(subject, dict) else None
        for cite in cites if isinstance(cites, list) else []:
            pointer = cite.get("pointer") if isinstance(cite, dict) else None
            cited = pointer.get("event_id") if isinstance(pointer, dict) else None
            if isinstance(cited, str):
                known = _judged_file(file) if isinstance(file, str) and file else None
                files.setdefault(cited, set()).add(known)
    judged: dict[str, str] = {}
    for verdict in verdicts & files.keys():
        file, *others = files[verdict]
        if file and not others:
            judged[verdict] = file
    return judged


def gap_blocked_gates(protocol_dir: str | Path) -> GapTickets:
    """The gates of one home that may not run again until their GAP tickets clear.

    A GAP ticket is a ``work`` ticket the gate tally writer opened for a finding
    an UNSOUND vote cited. It blocks its gate's next run on the file that vote
    judged while it is not closed and has no ``deferral``; only the user defers.
    Every such ticket in the home counts, whichever session's fan-out opened it.

    Args:
        protocol_dir: The home's directory, as ``WorkflowContext.protocol_dir``
            gives it.

    Returns:
        What the home's ticket files say. A home with no tickets directory
        blocks nothing.

    Raises:
        OSError: :func:`ticket_names` could not list the tickets directory, so
            which gates it blocks is not known.
    """
    found = GapTickets()
    opened_by: dict[str, str] = {}
    for name in ticket_names(protocol_dir):
        ticket = load_ticket(protocol_dir, name)
        if ticket is None:
            found.unreadable.append(name)
            continue
        if ticket.get("kind") != "work" or ticket.get("opened_by") != _GAP_OPENER:
            continue
        if is_closed(ticket) or ticket.get("deferral"):
            continue
        tid = str(ticket.get("id") or name[: -len(".yaml")])
        try:
            gate = _gap_gate(ticket)
        except (AttributeError, TypeError):  # citations of a wrong shape
            found.unreadable.append(name)
            continue
        if gate is None:
            found.unattributed.append(tid)
            continue
        found.by_gate.setdefault(gate, []).append(tid)
        verdict = _opening_verdict(ticket)
        if verdict is not None and gate != _RUN_FOLDER_GATE:
            opened_by[tid] = verdict
    judged = _judged_by(protocol_dir, set(opened_by.values()))
    found.judged = {tid: judged[v] for tid, v in opened_by.items() if v in judged}
    return found


#: One question a gate is asked: the gate and the artifact it judges, in the form of
#: :func:`_judged_file`, or None when the row names no artifact.
_Key = tuple[str, str | None]


def _run_key(run: object) -> tuple[str, ...] | None:
    """What an ``ivy_iut_test`` run ran, or None when its row does not say it whole."""
    if not isinstance(run, dict):
        return None
    names = [run.get(key) for key in ("protocol", "test_name", "iut_name")]
    if not all(isinstance(name, str) and name for name in names):
        return None
    return tuple(names)


def _finished_runs(entries) -> dict[tuple[str, ...], datetime]:
    """When each test last finished on each implementation, from every session's G5 rows."""
    finished: dict[tuple[str, ...], datetime] = {}
    for entry in readable_rows(entries):
        payload = entry["payload"]
        if payload.get("gate") != "g5":
            continue
        run = payload.get("artifacts")
        key, ts = _run_key(run), _parse(entry.get("ts"))
        if key is None or ts is None or run.get("verdict") not in _FINISHED_RUN:
            continue
        finished[key] = max(ts, finished.get(key, ts))
    return finished


def _outrun(record: dict, finished: Mapping[tuple[str, ...], datetime]) -> bool:
    """Whether a G5 record is an unfinished run that a later finished one replaces."""
    run, key = record["_run"], _run_key(record["_run"])
    if key is None or run.get("verdict") not in _UNFINISHED_RUN:
        return False
    later = finished.get(key)
    return later is not None and later > record["_ts"]


class _Questions:
    """The question each gate row of a journal asks or answers.

    Args:
        entries: The journal's rows, of every session.
        known: The artifact of a dispatch by its ``event_id``, for one that may have
            left the journal.
    """

    def __init__(self, entries, known: Mapping[str, str | None] | None = None):
        self._files: dict[str, str] = {}
        self._dispatched = {
            event_id: self.file(artifact) for event_id, artifact in (known or {}).items()
        }
        self._asked: dict[str, list[tuple[datetime, str | None]]] = {}
        self._verdicts: dict[str, dict] = {}
        for entry in readable_rows(entries):
            payload = entry["payload"]
            event_id, gate = entry.get("event_id"), payload.get("gate")
            if entry.get("type") == "gate_dispatched":
                file, ts = self.file(payload.get("artifact")), _parse(entry.get("ts"))
                if isinstance(event_id, str):
                    self._dispatched[event_id] = file
                if isinstance(gate, str) and ts is not None:
                    self._asked.setdefault(gate, []).append((ts, file))
            elif entry.get("type") == "gate_verdict" and isinstance(event_id, str):
                self._verdicts[event_id] = entry

    def file(self, artifact: object) -> str | None:
        """An artifact as two rows are compared; None when the row names none."""
        if not isinstance(artifact, str) or not artifact:
            return None
        if artifact not in self._files:  # each comparison reads the disk
            self._files[artifact] = _judged_file(artifact)
        return self._files[artifact]

    def answered(self, gate: str, verdict: dict) -> _Key | None:
        """The question a verdict answered.

        Args:
            gate: The verdict's gate.
            verdict: The verdict's row.

        Returns:
            What the dispatch asked that the row names, itself or through the vote it
            answers. When neither names one, what the gate's newest dispatch before
            that vote asked; the gate with no artifact when there is no such dispatch.
            None when a row it names is not in the journal, or the vote has no time.
        """
        seen: set[str] = set()
        while True:
            payload = verdict["payload"]
            named = payload.get("dispatch_event_id")
            if named:
                known = isinstance(named, str) and named in self._dispatched
                return (gate, self._dispatched[named]) if known else None
            earlier = payload.get("answers")
            if not earlier:
                break
            if not isinstance(earlier, str) or earlier in seen:
                return None
            seen.add(earlier)
            if earlier not in self._verdicts:
                return None
            verdict = self._verdicts[earlier]
        voted = _parse(verdict.get("ts"))
        if voted is None:
            return None
        before = [asked for asked in self._asked.get(gate, []) if asked[0] < voted]
        # Reversed, so that the later row wins between two of one instant.
        newest = max(reversed(before), key=lambda asked: asked[0], default=(voted, None))
        return gate, newest[1]


def _newest_rows(
    entries,
    session_id: str | None,
    gates: frozenset[str] = DEFERRED_GATES,
    known: Mapping[str, str | None] | None = None,
) -> tuple[dict[_Key, dict], dict[_Key, dict]]:
    """Each question's newest dispatch owed to ``session_id``, and its newest verdict.

    The one walk of the journal that both :func:`owed_gates` and
    :func:`held_gates` read, so the pairing rule exists once.

    Args:
        entries: Journal entries, oldest first.
        session_id: The dispatching session to keep, or None for every session.
        gates: The gates to read; the deferred gates unless a caller names others.
        known: The artifact of a dispatch by its ``event_id``, for one that may have
            left the journal.

    Returns:
        ``(newest_dispatch, newest_verdict)``, each keyed by gate and artifact. A
        dispatch record carries ``gate``, ``ts``, ``artifact``, ``observed_action``,
        ``preserved_output``, ``event_id``, the parsed ``_ts`` and G5's ``_run``; a
        verdict record carries ``ts``, ``event_id``, ``payload`` and ``_ts``. A
        dispatch record's ``artifact`` is as its row gives it, the key's is in the
        form of :func:`_judged_file`.
    """
    questions = _Questions(entries, known)
    newest_dispatch: dict[_Key, dict] = {}
    newest_verdict: dict[_Key, dict] = {}

    for entry in readable_rows(entries):
        payload = entry["payload"]
        gate = payload.get("gate")
        if not isinstance(gate, str) or gate not in gates:
            continue
        ts = _parse(entry.get("ts"))
        if ts is None:
            # An unparseable timestamp cannot be ordered against a verdict, so it
            # can be neither confidently owed nor confidently paired. Skipping is
            # the safe direction: a missed fan-out is recoverable, a fan-out
            # rendered against the wrong artifact is not.
            continue

        etype = entry.get("type")
        if etype == "gate_dispatched":
            if session_id is not None and entry.get("session_id") != session_id:
                # Not ours. Skipped rather than recorded-and-ignored: a peer's
                # gate is not this session's business to close, and leaving it
                # in the list would only invite a caller to "handle" it.
                continue
            key = (gate, questions.file(payload.get("artifact")))
            prior = newest_dispatch.get(key)
            if prior is None or ts >= prior["_ts"]:
                newest_dispatch[key] = {
                    "gate": gate,
                    "ts": entry.get("ts"),
                    # A path or None (journal map ticket 15): for G0b the plan
                    # file, with the action beside it in `observed_action`.
                    "artifact": payload.get("artifact"),
                    "observed_action": payload.get("observed_action"),
                    # G4 and G5: the judged run's pointer, or why it was not kept.
                    "preserved_output": payload.get("preserved_output"),
                    "event_id": entry.get("event_id"),
                    "_ts": ts,
                    "_run": payload.get("artifacts") if gate == "g5" else None,
                }
        elif etype == "gate_verdict":
            # Verdicts are deliberately NOT session-filtered. A verdict closes
            # the cycle for the artifact whoever ran it: if a peer already
            # audited the same artifact after our dispatch, the question has been
            # answered and asking it again spends three more agents on it.
            # Ownership decides who may DISPATCH, not what counts as done.
            key = questions.answered(gate, entry)
            if key is None:
                continue
            prior_v = newest_verdict.get(key)
            if prior_v is None or ts > prior_v["_ts"]:
                newest_verdict[key] = {
                    "ts": entry.get("ts"),
                    "event_id": entry.get("event_id"),
                    "payload": payload,
                    "_ts": ts,
                }

    return newest_dispatch, newest_verdict
