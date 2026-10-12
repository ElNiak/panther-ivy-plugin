"""The asymmetric 2-of-3 critic vote, and the gate-id parser.

``skills/ivy/references/parallel-dispatch.md`` specifies a four-branch
asymmetric vote. This module holds the arithmetic and the parser; the tally
itself is side-state (``lib.side_state.GATE_TALLY``, one list per gate,
locked), opened by ``record/agent-dispatch.py`` on dispatch and appended to by
``record/return-shape.py --event PostToolUse`` on each critic's return. That
event carries the dispatch's ``description``, so each return names its own
gate (ticket 27, R2); until 2026-09-23 the count ran on SubagentStop, which
carries no description, and attribution was by "the one open gate" -- which
two open gates, or one gate stalled by an unreadable reply, silenced for the
rest of the session.

A reply the tally cannot read (no verdict token, empty, or an errored critic)
is recorded as the literal ``UNREADABLE`` and counted as ABSTAIN (R4, R8), so a
gate fan-out always closes on its third return.

What this can and cannot do: it **cannot enforce** the vote -- two of the four
outcomes require halting to ask the user, or re-dispatching, and only the
orchestrator can do either. What it does is make the tally mechanical and
observable, so an aggregation that is wrong, or that never happened, becomes
visible instead of silent.
"""

from __future__ import annotations

import re

from lib.workflow_state.owed_gates import DEFERRED_GATES

# "G0 critic", "G0b plan-fidelity", "g6 knowledge critic" -> g0 / g0b / g6.
# Anchored on a word boundary so "G0" in prose about a file does not match.
_GATE_RE = re.compile(r"\bG(\d[a-z]?)\b", re.IGNORECASE)

VERDICTS = ("SOUND", "UNSOUND", "ABSTAIN")
# Recorded for a critic reply the tally cannot read. Kept literally in
# ``tally`` so the record shows what happened; counted as ABSTAIN by the vote.
UNREADABLE = "UNREADABLE"
_EXPECTED_CRITICS = 3


def _as_votes(verdicts: list[str]) -> list[str]:
    """The tally as the vote reads it: ``UNREADABLE`` counts as ABSTAIN."""
    return ["ABSTAIN" if v == UNREADABLE else v for v in verdicts]


def gate_from_description(description: str) -> str | None:
    """Extract the gate id from an Agent dispatch's ``description``.

    Args:
        description: The ``Agent(description=...)`` value, e.g. ``"G0 critic"``.

    Returns:
        A lowercased gate id such as ``"g0"`` or ``"g0b"``, or None when the
        description names no gate. None is the normal case for a non-gate
        dispatch and is not an error.
    """
    if not description:
        return None
    match = _GATE_RE.search(description)
    return f"g{match.group(1).lower()}" if match else None


#: The next step after a deferred gate's vote that is not SOUND. Whether the
#: audited work models the protocol faithfully is a modelling call, so it goes
#: to the user, once; no second round of critics.
HELD_ACTION = (
    "the gate is held: read the dissent, say what it means for the model, and ask "
    "the user accept or fix; dispatch no specialist on this protocol until answered"
)


def aggregate(verdicts: list[str], gate: str | None = None) -> tuple[str, str]:
    """Apply the asymmetric 2-of-3 vote.

    The rule is `parallel-dispatch.md` § Aggregation, verbatim and in its order.
    It is asymmetric on purpose: a single UNSOUND citing a concrete file:line is
    informative, so it blocks a quiet majority rather than being outvoted.

    An ``UNREADABLE`` entry counts as ABSTAIN (ticket 27, R4).

    The outcome never depends on the gate; the next step does. For a gate the
    orchestrator drains (``DEFERRED_GATES``), every outcome that is not SOUND
    holds the gate and asks the user (:data:`HELD_ACTION`). G0 and G6 keep
    their re-dispatch, and G7 and G8 route inside triage.

    Args:
        verdicts: The three recorded tally values.
        gate: The gate the fan-out audited, e.g. ``"g2"``; None for a tally
            with no gate.

    Returns:
        ``(outcome, action)`` where outcome is SOUND / UNSOUND / ABSTAIN and
        action is the orchestrator's required next step in one clause.
    """
    outcome, action = _vote(verdicts)
    if outcome != "SOUND" and gate in DEFERRED_GATES:
        return outcome, HELD_ACTION
    return outcome, action


def _vote(verdicts: list[str]) -> tuple[str, str]:
    """The four branches of the vote, with each one's gate-independent action."""
    votes = _as_votes(verdicts)
    counts = {name: votes.count(name) for name in VERDICTS}
    if counts["UNSOUND"] >= 2:
        return "UNSOUND", "halt and surface to the user via AskUserQuestion"
    if counts["SOUND"] >= 2 and counts["UNSOUND"] == 0:
        return "SOUND", "proceed"
    if counts["ABSTAIN"] >= 2:
        return "ABSTAIN", "gather more evidence and re-dispatch"
    # Notably 2 SOUND + 1 UNSOUND: the dissent must be reconciled, not outvoted.
    return "ABSTAIN", "reconcile the dissenting UNSOUND before proceeding"


def is_complete(verdicts: list[str]) -> bool:
    """Whether enough verdicts are in to aggregate.

    Exactly three, never more: a fourth would mean the tally captured a
    re-dispatch or an interleaved gate, and aggregating that would write an
    authoritative record from ambiguous input -- worse than writing none.
    """
    return len(verdicts) == _EXPECTED_CRITICS


def vote(verdicts: list[str], outcome: str) -> str:
    """The rule-and-margin label ``<n>-of-<total>`` for a closed tally.

    ``n`` counts the entries that voted for ``outcome``, with ``UNREADABLE``
    counted as ABSTAIN (R8). The field is never the full split -- that is
    ``tally``'s job -- because the orchestrator's inline path writes the sibling
    value ``inline-1-of-1`` into the same field and ``score_arm.py`` reads that
    exact string to detect a SKIP.

    Args:
        verdicts: The recorded tally values.
        outcome: The outcome ``aggregate`` returned for them.

    Returns:
        E.g. ``"2-of-3"``.
    """
    return f"{_as_votes(verdicts).count(outcome)}-of-{len(verdicts)}"


def tally(verdicts: list[str]) -> str:
    """The full split as recorded, ``UNREADABLE`` kept literally (R8)."""
    return "/".join(verdicts)


def abstain_reason(verdicts: list[str], outcome: str) -> str | None:
    """``"unreadable_reply"`` when an ABSTAIN outcome had an unreadable entry.

    Args:
        verdicts: The recorded tally values.
        outcome: The outcome ``aggregate`` returned for them.

    Returns:
        The reason, or None when the outcome is not ABSTAIN or every reply was
        readable.
    """
    if outcome == "ABSTAIN" and UNREADABLE in verdicts:
        return "unreadable_reply"
    return None
