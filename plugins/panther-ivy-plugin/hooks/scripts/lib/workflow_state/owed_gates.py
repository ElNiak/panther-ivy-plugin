#!/usr/bin/env python3
"""Which gates are OWED a fan-out, read off the workflow journal.

Ticket 03 (D9) moved the three-critic dispatch off the PostToolUse hooks and
onto the orchestrator's turn boundary: hooks detect and record, the orchestrator
dispatches. This module is the consumer half of that hand-off, and it exists as
code rather than as prose in `skills/ivy/SKILL.md` for one reason — the drain has
to be *testable*. The map this change comes from is named for mechanisms believed
live on the strength of their own source text, and an idempotency rule that lives
only in an instruction is exactly that.

The drain IS the pairing. A gate is owed while its `gate_dispatched` has no
`gate_verdict` for the same gate with a later timestamp, and
`record/return-shape.py` writes that verdict on the third critic of a fan-out. No
separate consume-marker exists, and none should be added: a second marker would be
a second thing to get out of step.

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

**A gate whose UNSOUND opened GAP tickets cannot run again while one stands**
(`gap_blocked_gates`). The gate tally writer opens one work ticket per finding
an UNSOUND vote cites; until each is closed or the user has deferred it, a
critic dispatched for that gate is refused, so a re-run cannot vote SOUND over
a finding nobody settled. The specialists are not refused by the tickets: the
user's "fix" still sends the repairer. Every such ticket in the home counts,
whichever session's fan-out opened it, and the gate is read from the ticket
file itself (its copy of the verdict's payload) rather than from the journal,
because a journal row is rotated into the archive while a ticket stays open.

Deliberately NOT handled here:

- **G0 and G6** — they have their own branches in the orchestrator's Phase 1.5.
  G0 is keyed on `plan_approved`. G6 is keyed on the `gate_dispatched{g6}` record
  `record/turn-end.py` writes at a turn end with a fresh batch (it was keyed on
  `turn_end` until hook-review ticket 33), and it stays out of this drain: a g6
  record has no expiry and carries no single artifact, so the branch pairs it
  itself (ticket 15's rulings 3 and 4).
- **G7 and G8** — they dispatch inside `triage-ops`, whose host agent holds
  `Agent`, so they never defer to a boundary.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from lib.workflow_state.held_claims import load_ticket, ticket_names

# The gates whose dispatch defers to the orchestrator boundary. Each is recorded
# by a hook: g0b/g2/g3/g5 by `posttooluse/gates/`, g4 by `record/workflow-error.py`,
# and g1 by `record/g1-blueprint-done.py` when a `set` ends the builder's blueprint phase
# (hook-review ticket 33; until then the orchestrator was told to write G1's
# record itself and never once did).
DEFERRED_GATES = frozenset({"g0b", "g1", "g2", "g3", "g4", "g5"})

#: The gates whose UNSOUND vote opens GAP tickets: the ones whose vote the gate
#: tally writer records (``lib.gate_tally.DETERMINATION_GATES``, which imports
#: this module and so cannot be imported here; a test holds the two equal).
#: G0b judges a plan's first action and writes no record.
GAP_GATES = DEFERRED_GATES - {"g0b"}

#: The ``opened_by`` of a ticket the gate tally writer opened.
_GAP_OPENER = "gate_tally_writer"

# Matches `is_workflow_stale` and gate_handlers._G0B_STALE_HOURS. An owed gate
# older than this describes an artifact the session has almost certainly moved
# past; firing a ~90 s fan-out about it would cost the user more than it informs.
OWED_WINDOW_HOURS = 2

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
    """Parse a journal timestamp, tolerating the naive form as UTC.

    A trailing ``Z`` is read as ``+00:00``: the hooks' ``python3`` is 3.10,
    whose ``fromisoformat`` rejects it, so a Z-stamped row returned None here
    and could neither be owed nor pair (hook-review ticket 44). This is the
    shared journal-timestamp reader -- ``gate_handlers`` and
    ``knowledge_capture`` import it -- so a new shape is taught here, once.
    """
    if not isinstance(ts, str) or not ts:
        return None
    if ts.endswith("Z"):
        ts = ts[:-1] + "+00:00"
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
            already have an unpaired record?" (`record/g1-blueprint-done.py`'s
            idempotency check) needs the pairing rule without the drain's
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
        has waited longest and nothing starves. A gate appears at most once,
        represented by its newest unpaired dispatch.

    The caller is expected to dispatch **one per turn**: a fan-out costs ~90 s,
    and `record/return-shape.py` keys its tally on the gate named in the dispatch
    description, so two fan-outs open at once make attribution ambiguous and it
    writes nothing at all.
    """
    now = now or datetime.now(timezone.utc)
    cutoff = None if window_hours is None else now - timedelta(hours=window_hours)

    newest_dispatch, newest_verdict = _newest_rows(entries, session_id, gates)

    owed = []
    for gate, record in newest_dispatch.items():
        verdict = newest_verdict.get(gate)
        if verdict is not None and verdict["_ts"] > record["_ts"]:
            continue  # paired -- the fan-out ran and was tallied
        if cutoff is not None and record["_ts"] < cutoff:
            continue  # stale -- the session has moved on
        owed.append(record)

    owed.sort(key=lambda r: r["_ts"])
    return [{k: v for k, v in r.items() if k != "_ts"} for r in owed]


def held_gates(entries, session_id: str | None = None) -> list[dict]:
    """Gates whose fan-out for THIS session did not vote SOUND, still unanswered.

    A gate is held when this session's newest `gate_dispatched` for it has a
    later `gate_verdict`, and the newest such verdict is neither ``sound`` nor
    the user's answer (:func:`is_user_answer`). A newer verdict of any kind,
    written by any session, releases it: ownership decides whose work is held,
    not who may close the question. No freshness window applies.

    Args:
        entries: Journal entries, oldest first, as `get_journal_entries` returns
            them.
        session_id: Only this session's dispatches can be held for it, by the
            same envelope rule as :func:`owed_gates`. Pass None to read every
            session's holds; that is for offline inspection, never for a
            decision.

    Returns:
        One dict per held gate -- ``{"gate", "artifact", "verdict", "vote",
        "tally", "verdict_event_id", "dispatch_event_id", "ts"}``, ``ts`` being
        the verdict's -- oldest verdict first, so the question that has waited
        longest is asked first.
    """
    newest_dispatch, newest_verdict = _newest_rows(entries, session_id)

    held = []
    for gate, record in newest_dispatch.items():
        verdict = newest_verdict.get(gate)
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
    return [{k: v for k, v in r.items() if k != "_ts"} for r in held]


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
    still-owed dispatch of *gate* (:func:`owed_gates`, with its window), and the
    row binds only when exactly one home holds one.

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
    from lib.workflow_state.context import (
        _find_protocol_testing_root,
        _homes,
        home_label,
    )
    from lib.workflow_state.schema import JournalUnreadableError, load_entries

    if not session_id:
        return "the hook input names no session"
    root = _find_protocol_testing_root()[0]
    if root is None:
        return "no protocol-testing/ under the workspace root"
    journals: list[tuple[str, list]] = []
    unreadable: list[str] = []
    for home in _homes(root):
        path = Path(home) / ".panther-ivy" / "workflow-journal.yaml"
        if not path.is_file():
            continue
        try:
            journals.append((home, load_entries(path)))
        except JournalUnreadableError:
            unreadable.append(home_label(home))

    if event_id:
        for home, entries in journals:
            for entry in entries:
                if not isinstance(entry, dict) or entry.get("event_id") != event_id:
                    continue
                if entry.get("type") != "gate_dispatched":
                    return f"dispatch {event_id} names a {entry.get('type')} row"
                if entry.get("session_id") != session_id:
                    return f"dispatch {event_id} is another session's row"
                named = (entry.get("payload") or {}).get("gate")
                if named != gate:
                    return f"dispatch {event_id} is a {named} row, not {gate}"
                return _binding(home_label(home), entry)
        unread = f" (unreadable: {', '.join(unreadable)})" if unreadable else ""
        return f"no home holds dispatch {event_id}{unread}"

    if unreadable:
        return f"the journal of {', '.join(unreadable)} could not be read"
    found = []
    for home, entries in journals:
        owed = owed_gates(
            entries, now=now, session_id=session_id, gates=frozenset({gate})
        )
        if owed:
            found.append((home, owed[-1]["event_id"], entries))
    if not found:
        return (
            f"no home holds an unpaired {gate} dispatch of this session from the "
            f"last {OWED_WINDOW_HOURS} h"
        )
    if len(found) > 1:
        names = ", ".join(home_label(home) for home, _, _ in found)
        return f"{len(found)} homes hold an unpaired {gate} dispatch of this session ({names})"
    home, found_id, entries = found[0]
    row = next(
        e for e in entries if isinstance(e, dict) and e.get("event_id") == found_id
    )
    return _binding(home_label(home), row)


def _binding(home: str, row: dict) -> dict:
    """What a tally keeps of the dispatch row it is bound to."""
    payload = row.get("payload") or {}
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
        unreadable: Ticket file names that did not parse into a mapping; they
            block nothing, since no gate can be read from them.
        unattributed: Open, undeferred tickets the gate tally writer opened
            whose copied verdict names no gate it opens tickets for; they block
            nothing, since the gate is never guessed from a ticket's text.
    """

    by_gate: dict[str, list[str]] = field(default_factory=dict)
    unreadable: list[str] = field(default_factory=list)
    unattributed: list[str] = field(default_factory=list)


def _gap_gate(ticket: dict) -> str | None:
    """The gate named by the verdict a GAP ticket copied when it was opened."""
    for cite in ticket.get("opened_citations") or []:
        if isinstance(cite, dict) and cite.get("kind") == "journal_row":
            gate = (cite.get("payload_copy") or {}).get("gate")
            if isinstance(gate, str) and gate in GAP_GATES:
                return gate
    return None


def gap_blocked_gates(protocol_dir: str | Path) -> GapTickets:
    """The gates of one home that may not run again until their GAP tickets clear.

    A GAP ticket is a ``work`` ticket the gate tally writer opened for a finding
    an UNSOUND vote cited. It blocks its gate's next run while it has no
    ``close`` and no ``deferral``; only the user defers. Every such ticket in
    the home counts, whichever session's fan-out opened it.

    Args:
        protocol_dir: The home's directory, as ``WorkflowContext.protocol_dir``
            gives it.

    Returns:
        What the home's ticket files say. A home with no tickets directory
        blocks nothing.
    """
    found = GapTickets()
    for name in ticket_names(protocol_dir):
        ticket = load_ticket(protocol_dir, name)
        if ticket is None:
            found.unreadable.append(name)
            continue
        if ticket.get("kind") != "work" or ticket.get("opened_by") != _GAP_OPENER:
            continue
        if ticket.get("close") or ticket.get("deferral"):
            continue
        tid = str(ticket.get("id") or name[: -len(".yaml")])
        gate = _gap_gate(ticket)
        if gate is None:
            found.unattributed.append(tid)
        else:
            found.by_gate.setdefault(gate, []).append(tid)
    return found


def _newest_rows(
    entries, session_id: str | None, gates: frozenset[str] = DEFERRED_GATES
) -> tuple[dict, dict]:
    """Each deferred gate's newest dispatch owed to ``session_id``, and its newest verdict.

    The one walk of the journal that both :func:`owed_gates` and
    :func:`held_gates` read, so the pairing rule exists once.

    Args:
        entries: Journal entries, oldest first.
        session_id: The dispatching session to keep, or None for every session.
        gates: The gates to read; the deferred gates unless a caller names others.

    Returns:
        ``(newest_dispatch, newest_verdict)``, each keyed by gate id. A dispatch
        record carries ``gate``, ``ts``, ``artifact``, ``observed_action``,
        ``preserved_output``, ``event_id`` and the parsed ``_ts``; a verdict
        record carries ``ts``, ``event_id``, ``payload`` and ``_ts``.
    """
    newest_dispatch: dict[str, dict] = {}
    newest_verdict: dict[str, dict] = {}

    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        payload = entry.get("payload") or {}
        if not isinstance(payload, dict):
            continue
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
            prior = newest_dispatch.get(gate)
            if prior is None or ts >= prior["_ts"]:
                newest_dispatch[gate] = {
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
                }
        elif etype == "gate_verdict":
            # Verdicts are deliberately NOT session-filtered. A verdict closes
            # the cycle for the artifact whoever ran it: if a peer already
            # audited the same gate after our dispatch, the question has been
            # answered and asking it again spends three more agents on it.
            # Ownership decides who may DISPATCH, not what counts as done.
            prior_v = newest_verdict.get(gate)
            if prior_v is None or ts > prior_v["_ts"]:
                newest_verdict[gate] = {
                    "ts": entry.get("ts"),
                    "event_id": entry.get("event_id"),
                    "payload": payload,
                    "_ts": ts,
                }

    return newest_dispatch, newest_verdict
