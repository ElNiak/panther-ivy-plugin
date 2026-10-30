"""The asymmetric 2-of-3 critic vote, and the gate-id parser.

``skills/ivy/references/parallel-dispatch.md`` specifies a four-branch
asymmetric vote. This module holds the arithmetic and the parsers; the tally
itself is side-state (``lib.side_state.GATE_TALLY``, one locked value per gate:
the dispatch row the fan-out answers, or why none was bound, beside the
entries), opened by ``record/agent-dispatch.py`` on dispatch and appended to by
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
from typing import Any, Mapping, NamedTuple, Sequence

from lib.workflow_state.owed_gates import DEFERRED_GATES

# "G0 critic", "G0b plan-fidelity", "g6 knowledge critic" -> g0 / g0b / g6.
# Anchored on a word boundary so "G0" in prose about a file does not match.
_GATE_RE = re.compile(r"\bG(\d[a-z]?)\b", re.IGNORECASE)

VERDICTS = ("SOUND", "UNSOUND", "ABSTAIN")
# Recorded for a critic reply the tally cannot read. Kept literally in
# ``tally`` so the record shows what happened; counted as ABSTAIN by the vote.
UNREADABLE = "UNREADABLE"
_EXPECTED_CRITICS = 3

#: The gates whose fan-out settles a specification or verification question,
#: and so writes a determination. The others settle plan, knowledge and triage
#: questions, which are routing.
GATE_NAMES = {
    "g1": "exploration",
    "g2": "modeling",
    "g3": "test-spec",
    "g4": "verification",
    "g5": "trace-analysis",
}
DETERMINATION_GATES = frozenset(GATE_NAMES)

#: What a determination's rationale says for a majority critic that gave no reason.
NOT_GIVEN = "not given"

# A verdict line: the token in either accepted form, then optionally
# ``(#NN, "<reason>", "<scope>")``, the scope absent from the knowledge critic's
# per-batch verdict. A quoted field may hold an escaped quote.
_QUOTED = r'"((?:[^"\\]|\\.)*)"'
_VERDICT_LINE_RE = re.compile(
    r"\bVERDICT(?:_|:\s*)(SOUND|UNSOUND|ABSTAIN)\b"
    rf"(?:\(\s*(#[0-9A-Za-z]+)\s*,\s*{_QUOTED}\s*(?:,\s*{_QUOTED}\s*)?\))?"
)
_ESCAPE_RE = re.compile(r"\\(.)")


class VerdictLine(NamedTuple):
    """What one critic's verdict line says.

    Attributes:
        verdict: SOUND, UNSOUND or ABSTAIN.
        pattern: The catalog pattern, ``#NN``, or None when the line names none.
        reason: The critic's reason, in its own words, or None.
        scope: The ``file:line`` (or other scope) it cites, or None.
    """

    verdict: str
    pattern: str | None
    reason: str | None
    scope: str | None


class Finding(NamedTuple):
    """One distinct finding an UNSOUND reply cites: a pattern at a place."""

    pattern: str
    scope: str
    reason: str


def _unescape(value: str | None) -> str | None:
    return None if value is None else _ESCAPE_RE.sub(r"\1", value)


def parse_verdict_line(line: str | None) -> VerdictLine | None:
    """Read the verdict, pattern, reason and scope a critic's verdict line gives.

    Args:
        line: The line of the reply that carries the ``VERDICT`` token.

    Returns:
        The fields, each None that the line does not give, or None when the
        line carries no verdict token.
    """
    if not line:
        return None
    match = _VERDICT_LINE_RE.search(line)
    if not match:
        return None
    verdict, pattern, reason, scope = match.groups()
    return VerdictLine(verdict, pattern, _unescape(reason), _unescape(scope))


def verdicts_of(entries: Sequence[Mapping[str, Any]]) -> list[str]:
    """The tally's verdict values, in return order, as the vote reads them."""
    return [entry["verdict"] for entry in entries]


def majority_reasons(entries: Sequence[Mapping[str, Any]], outcome: str) -> list[str]:
    """The reasons of the critics who voted *outcome*, in their own words.

    A critic that voted it and gave no reason reads :data:`NOT_GIVEN`. An
    ``UNREADABLE`` reply voted ABSTAIN, as the vote counts it.
    """
    reasons: list[str] = []
    for entry in entries:
        if _as_votes([entry["verdict"]])[0] != outcome:
            continue
        parsed = parse_verdict_line(entry.get("line"))
        reasons.append(parsed.reason if parsed and parsed.reason else NOT_GIVEN)
    return reasons


def distinct_findings(entries: Sequence[Mapping[str, Any]]) -> list[Finding]:
    """Each distinct ``#NN`` at ``file:line`` the UNSOUND replies cite.

    Distinct exactly as parsed, in the order first cited, with the first
    citing reply's reason. An UNSOUND reply that names no pattern or no scope
    cites no finding.
    """
    seen: dict[tuple[str, str], Finding] = {}
    for entry in entries:
        if entry["verdict"] != "UNSOUND":
            continue
        parsed = parse_verdict_line(entry.get("line"))
        if parsed is None or not parsed.pattern or not parsed.scope:
            continue
        key = (parsed.pattern, parsed.scope)
        if key not in seen:
            seen[key] = Finding(parsed.pattern, parsed.scope, parsed.reason or NOT_GIVEN)
    return list(seen.values())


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


# "G4 critic 2 (dispatch 3f9a1c2b7d4e)": the ``event_id`` of the
# ``gate_dispatched`` row the fan-out answers. Twelve hex digits hold no
# ``G<digit>``, so the id is never read as a gate.
_DISPATCH_ID_RE = re.compile(r"\bdispatch ([0-9a-f]{12})\b")

#: The gates whose fan-out answers a ``gate_dispatched`` row written before it
#: opens, and so binds its tally to that row: every gate the orchestrator
#: drains, and G6. The row of G0, G7 and G8 is written by the opener itself,
#: and those tallies file by the session's flag.
BINDABLE_GATES = DEFERRED_GATES | {"g6"}


def dispatch_id_from_description(description: str) -> str | None:
    """Extract the dispatch row's ``event_id`` from an Agent dispatch's ``description``.

    Args:
        description: The ``Agent(description=...)`` value, e.g.
            ``"G4 critic 2 (dispatch 3f9a1c2b7d4e)"``.

    Returns:
        The twelve-hex ``event_id``, or None when the description names none.
    """
    match = _DISPATCH_ID_RE.search(description or "")
    return match.group(1) if match else None


def opened_tally(dispatch: Mapping[str, Any] | None, unbound: str | None) -> dict[str, Any]:
    """A gate's tally as it opens: the bound dispatch row, or why none, and no entries.

    Args:
        dispatch: The dispatch row the fan-out answers, as
            ``lib.workflow_state.owed_gates.bind_dispatch`` returns it, or None.
        unbound: Why nothing was bound, or None when a row was bound or the
            gate binds none.

    Returns:
        The value the ``GATE_TALLY`` slot keeps for the gate.
    """
    return {"dispatch": dict(dispatch) if dispatch else None, "unbound": unbound, "entries": []}


def tally_entries(value: Any) -> list[Any]:
    """A tally's entries, from its object or from a list kept in the old shape."""
    if isinstance(value, dict):
        return list(value.get("entries") or [])
    return list(value) if isinstance(value, list) else []


def tally_dispatch(value: Any) -> tuple[dict[str, Any] | None, str | None]:
    """The dispatch row a tally is bound to, and why none when it is not.

    Args:
        value: The ``GATE_TALLY`` value for one gate, or None.

    Returns:
        ``(dispatch, unbound)``. A list kept in the old shape is bound to nothing.
    """
    if isinstance(value, dict):
        dispatch = value.get("dispatch")
        return (dispatch if isinstance(dispatch, dict) else None), value.get("unbound")
    if isinstance(value, list):
        return None, "the tally was opened before tallies kept their dispatch row"
    return None, None


def with_entries(value: Any, entries: list[Any]) -> Any:
    """The tally *value* with its entries replaced, in the shape it already has."""
    if isinstance(value, dict):
        return {**value, "entries": entries}
    return entries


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
