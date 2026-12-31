"""The asymmetric 2-of-3 critic vote, and the gate-id parser.

``skills/ivy/references/parallel-dispatch.md`` specifies a four-branch
asymmetric vote. This module holds the arithmetic and the parsers; the tally
itself is side-state (``lib.side_state.GATE_TALLY``, one locked value per gate:
the dispatch row the fan-out answers, or why none was bound, beside the
entries and the round's dispatches), opened by ``record/agent-dispatch.py`` on
dispatch and appended to by ``record/return-shape.py --event PostToolUse`` on
each critic's return, once for each dispatch the tally records (a critic that
answers again fills only its own unreadable vote: :func:`with_vote`). That
event carries the dispatch's ``description``, so each return names its own
gate (ticket 27, R2). A critic that runs in the background returns there as it
starts, which is no vote: the tally keeps the launch (:func:`with_launch`) and
the reply is counted at the critic's stop. Until 2026-09-23 the count ran on
SubagentStop, which carries no description, and attribution was by "the one
open gate" -- which two open gates, or one gate stalled by an unreadable reply,
silenced for the rest of the session.

A reply the tally cannot read (no verdict of its own, empty, or an errored critic)
is recorded as the literal ``UNREADABLE`` and counted as ABSTAIN (R4, R8), so a
round whose three dispatches the tally records closes on its third return.

What this can and cannot do: it **cannot enforce** the vote -- two of the four
outcomes require halting to ask the user, or re-dispatching, and only the
orchestrator can do either. What it does is make the tally mechanical and
observable, so an aggregation that is wrong, or that never happened, becomes
visible instead of silent.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any, Callable, Mapping, NamedTuple, Sequence

from lib.return_shape import VERDICT_RE
from lib.workflow_state.owed_gates import DEFERRED_GATES, REFUSING_GATES, _parse

# "G0 critic 1", "G0b plan-fidelity", "g6 knowledge critic" -> g0 / g0b / g6.
# Anchored on a word boundary so "G0" in prose about a file does not match.
_GATE_RE = re.compile(r"\bG(\d[a-z]?)\b", re.IGNORECASE)

VERDICTS = ("SOUND", "UNSOUND", "ABSTAIN")
# Recorded for a critic reply the tally cannot read. Kept literally in
# ``tally`` so the record shows what happened; counted as ABSTAIN by the vote.
UNREADABLE = "UNREADABLE"
_EXPECTED_CRITICS = 3

#: How long a prompt of the user leaves a round open whose critics seem to run in the
#: background, counted from its last dispatch, resumption or vote. A critic in a process
#: of its own never stops here, and one that was killed sends no stop either.
ROUND_KEPT_FOR = timedelta(minutes=10)
#: How far ahead of the clock such a time may lie, as after a small correction of it.
_CLOCK_SLACK = timedelta(minutes=1)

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
# The pattern: ``#212`` or ``#0b1``, a name of parts joined by hyphens that starts
# with a letter (``#G7-03``, ``#contract-divergence``), or two of the first form
# joined by a slash (``#0b1/#0b5``). A range, ``#200-249``, names a group and is none.
_PATTERN = (
    r"#(?:[A-Za-z][0-9A-Za-z]*(?:-[0-9A-Za-z]+)+|[0-9A-Za-z]+(?:/#[0-9A-Za-z]+)?)"
)
_VERDICT_LINE_RE = re.compile(
    VERDICT_RE.pattern
    + rf"(?:\(\s*({_PATTERN})\s*,\s*{_QUOTED}\s*(?:,\s*{_QUOTED}\s*)?\))?"
)
_ESCAPE_RE = re.compile(r"\\(.)")

# The label the rubrics print before a critic's reason, at the start of a line,
# marked up or not: ``JUSTIFICATION:`` with SOUND and UNSOUND, ``REASON:`` with
# ABSTAIN. A block quote's mark is not one of the marks: it quotes.
_REASON_LABEL_RE = re.compile(
    r"^(?:[^\S\n]|[-*_#])*(JUSTIFICATION|REASON)[*_]*:[*_]*", re.MULTILINE
)
# The next part of a report. It ends the reason with no blank line before it. A
# citation is told from a wrapped line of the reason by its parenthesis.
_NEXT_PART_RE = re.compile(
    r"[\s*_#`]*(?:CITATION_[A-Z]+[*_`]*\(|VERDICT[_:]"
    r"|(?:FINDINGS|JUSTIFICATION|REASON|Recommendation)\b[^:]*:)"
)
# A line that is only a code fence, with or without the name of a language.
_FENCE_LINE_RE = re.compile(r"\s*(?:`{3,}|~{3,})[^\S\n]*[\w+-]*\s*$")


class VerdictLine(NamedTuple):
    """What one critic's verdict line says.

    Attributes:
        verdict: SOUND, UNSOUND or ABSTAIN.
        pattern: The catalog pattern as the line writes it, such as ``#212`` or
            ``#G7-03``, or None when the line names none.
        reason: The critic's reason, in its own words, or None.
        scope: The ``file:line`` (or other scope) it cites, or None.
    """

    verdict: str
    pattern: str | None
    reason: str | None
    scope: str | None


class Finding(NamedTuple):
    """One distinct finding an UNSOUND reply cites: a pattern at a place.

    Attributes:
        pattern: The catalog pattern the reply names.
        scope: The place, as the first reply that cites it wrote it.
        reason: That reply's reason.
        subject: The place as a record's subject names it.
    """

    pattern: str
    scope: str
    reason: str
    subject: dict[str, Any]


def _unescape(value: str | None) -> str | None:
    return None if value is None else _ESCAPE_RE.sub(r"\1", value)


def parse_verdict_line(
    line: str | None, start: int = 0, end: int | None = None
) -> VerdictLine | None:
    """Read the verdict, pattern, reason and scope a critic's verdict line gives.

    Args:
        line: The line of the reply that carries the ``VERDICT`` token, or the whole
            reply when *start* and *end* say where that line stands in it.
        start: Where to read from.
        end: Where to stop, or None for the end of *line*.

    Returns:
        The fields, each None that the line does not give, or None when the
        line carries no verdict token, as a verdict in ordinary letters does not.
    """
    if not line:
        return None
    match = _VERDICT_LINE_RE.search(line, start, len(line) if end is None else end)
    if not match:
        return None
    verdict, pattern, reason, scope = match.groups()
    return VerdictLine(verdict, pattern, _unescape(reason), _unescape(scope))


def labelled_reason(text: str, verdict: str) -> str | None:
    """Read the reason a critic gives under its rubric's label.

    The rubrics ask for one paragraph, so the reason is the first paragraph after
    the label, its lines joined; a list right under the label is one paragraph.
    It also ends where the report's next part starts, and at a line that is only a
    code fence; a fence between the label and the reason is passed over. What a critic
    writes after a blank line is not in it: the whole reply is preserved beside the
    record. The label is read in upper case at the start of a line, where only white
    space and the marks ``-``, ``*``, ``_`` and ``#`` may stand before it.

    Args:
        text: The report from the end of its verdict line on.
        verdict: SOUND, UNSOUND or ABSTAIN.

    Returns:
        The text under ``REASON:`` for ABSTAIN and under ``JUSTIFICATION:`` for the
        others, or under the other label when only that one is there. None when no
        label is there or no text follows it.
    """
    labels = list(_REASON_LABEL_RE.finditer(text))
    if not labels:
        return None
    own = "REASON" if verdict == "ABSTAIN" else "JUSTIFICATION"
    label = next((match for match in labels if match.group(1) == own), labels[0])
    said: list[str] = []
    for n, line in enumerate(text[label.end() :].split("\n")):
        fence = _FENCE_LINE_RE.match(line)
        if (n and _NEXT_PART_RE.match(line)) or (said and (fence or not line.strip())):
            break
        if line.strip() and not fence:
            said.append(line.strip())
    return " ".join(said) or None


def given_reason(entry: Mapping[str, Any]) -> str:
    """The reason one critic gave, in its own words.

    Args:
        entry: The critic's tally entry.

    Returns:
        The text under its rubric's label, else the reason inside its verdict
        line, else :data:`NOT_GIVEN`.
    """
    parsed = parse_verdict_line(entry.get("line"))
    return entry.get("reason") or (parsed and parsed.reason) or NOT_GIVEN


def critic_label(entry: Mapping[str, Any], position: int) -> str:
    """Name one critic of a fan-out so that its transcript can be found.

    Args:
        entry: The critic's tally entry.
        position: Its place in the return order, from 1.

    Returns:
        ``critic <n> (agent <agent id>)``: the number its dispatch description
        gives, or *position* when it gives none, and no agent when its result
        named none.
    """
    number = entry.get("number")
    agent = entry.get("agent_id")
    name = f"critic {position if number is None else number}"
    return f"{name} (agent {agent})" if agent else name


def verdicts_of(entries: Sequence[Mapping[str, Any]]) -> list[str]:
    """The tally's verdict values, in return order, as the vote reads them."""
    return [entry["verdict"] for entry in entries]


def majority_reasons(entries: Sequence[Mapping[str, Any]], outcome: str) -> list[str]:
    """The :func:`given_reason` of each critic who voted *outcome*.

    An ``UNREADABLE`` reply voted ABSTAIN, as the vote counts it.
    """
    return [
        given_reason(entry)
        for entry in entries
        if _as_votes([entry["verdict"]])[0] == outcome
    ]


def distinct_findings(
    entries: Sequence[Mapping[str, Any]], subject_of: Callable[[str], dict[str, Any]]
) -> list[Finding]:
    """Each distinct ``#NN`` at ``file:line`` the UNSOUND replies cite.

    Two replies cite one finding when they name the same pattern and *subject_of*
    gives their places the same ``value``, however each wrote its path.

    Args:
        entries: The fan-out's tally entries, in return order.
        subject_of: Turns a cited place into the subject its ticket carries.

    Returns:
        The findings in the order first cited, each with the first citing reply's
        place and reason. An UNSOUND reply that names no pattern or no scope cites
        no finding.
    """
    seen: dict[tuple[str, str], Finding] = {}
    for entry in entries:
        if entry["verdict"] != "UNSOUND":
            continue
        parsed = parse_verdict_line(entry.get("line"))
        if parsed is None or not parsed.pattern or not parsed.scope:
            continue
        subject = subject_of(parsed.scope)
        key = (parsed.pattern, subject["value"])
        if key not in seen:
            reason = parsed.reason or NOT_GIVEN
            seen[key] = Finding(parsed.pattern, parsed.scope, reason, subject)
    return list(seen.values())


def _as_votes(verdicts: list[str]) -> list[str]:
    """The tally as the vote reads it: ``UNREADABLE`` counts as ABSTAIN."""
    return ["ABSTAIN" if v == UNREADABLE else v for v in verdicts]


def gate_from_description(description: str) -> str | None:
    """Extract the gate id from an Agent dispatch's ``description``.

    Args:
        description: The ``Agent(description=...)`` value, e.g. ``"G0 critic 1"``.

    Returns:
        A lowercased gate id such as ``"g0"`` or ``"g0b"``, or None when the
        description names no gate. None is the normal case for a non-gate
        dispatch and is not an error.
    """
    if not description:
        return None
    match = _GATE_RE.search(description)
    return f"g{match.group(1).lower()}" if match else None


# "G4 critic 2 (dispatch 3f9a1c2b7d4e)": the critic's number in its fan-out.
# "critic round 2" counts rounds and names no critic.
_CRITIC_NUMBER_RE = re.compile(r"\bcritic #?(\d+)\b", re.IGNORECASE)


def critic_number_from_description(description: str) -> int | None:
    """Extract the critic's own number from an Agent dispatch's ``description``.

    Args:
        description: The ``Agent(description=...)`` value, e.g. ``"G4 critic 2"``.

    Returns:
        The number that stands right after the word ``critic``, or None.
    """
    match = _CRITIC_NUMBER_RE.search(description or "")
    return int(match.group(1)) if match else None


# "G4 critic 2 (dispatch 3f9a1c2b7d4e)": the ``event_id`` of the
# ``gate_dispatched`` row the fan-out answers. Twelve hex digits hold no
# ``G<digit>``, so the id is never read as a gate.
_DISPATCH_ID_RE = re.compile(r"\bdispatch ([0-9a-f]{12})\b")

#: The gates whose fan-out answers a ``gate_dispatched`` row written before it
#: opens, and so binds its tally to that row: every gate the orchestrator
#: drains, and G6. G0's row is written by the opener itself, and its tally files
#: by the session's flag.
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


def with_vote(entries: Sequence[Any], entry: Mapping[str, Any]) -> list[Any]:
    """The tally's entries with one critic's vote in them.

    Args:
        entries: The open round's entries, in return order.
        entry: The vote; its ``call`` names the dispatch it answers.

    Returns:
        The entries, *entry* in the place of the one its dispatch has already, and
        at the end when it has none, so that no critic ever holds two votes. What is
        no vote, as another version or a hand edit may leave it, is dropped.
    """
    entries = [earlier for earlier in entries if isinstance(earlier, Mapping)]
    for n, earlier in enumerate(entries):
        if earlier.get("call") == entry["call"]:
            return [*entries[:n], entry, *entries[n + 1 :]]
    return [*entries, entry]


def without_stop_mark(entries: Sequence[Any], agent: str) -> list[Any]:
    """The entries with one critic's vote no longer marked ``counted_at_stop``.

    Args:
        entries: A round's entries, in return order.
        agent: The critic's agent id.

    Returns:
        The entries. Without the mark, a message's result says of the critic that its
        vote stands, and no longer that its stop has counted an answer.
    """
    return [
        {key: said for key, said in entry.items() if key != "counted_at_stop"}
        if isinstance(entry, Mapping) and entry.get("agent_id") == agent
        else entry
        for entry in entries
    ]


#: The ``status`` of an ``Agent`` result that came back as its agent started.
LAUNCH_STATUSES = frozenset({"async_launched", "remote_launched", "teammate_spawned"})


def _launched(value: Any) -> dict[str, Any]:
    """The critics that a tally notes as running in the background, by agent id."""
    launched = value.get("launched") if isinstance(value, dict) else None
    return launched if isinstance(launched, dict) else {}


def with_launch(value: Mapping[str, Any], critic: Mapping[str, Any]) -> dict[str, Any]:
    """The tally *value* with one critic noted as running in the background.

    Args:
        value: The gate's open tally.
        critic: What the vote will say of the critic; its ``agent_id`` names it at
            its stop, which carries neither the call nor the gate.

    Returns:
        The tally, its ``launched`` holding *critic* by agent id.
    """
    launched = {**_launched(value), critic["agent_id"]: dict(critic)}
    return {**value, "launched": launched}


def with_stop(value: Any, agent: str) -> Any:
    """The tally *value* with one critic noted as stopped.

    Without a vote it can still give one, when it is resumed.

    Args:
        value: The gate's open tally.
        agent: The critic's agent id.

    Returns:
        The tally, its ``ended`` holding *agent* and its ``resumed`` no longer. A list
        kept in the old shape, which counts no return, is given back as it is.
    """
    if not isinstance(value, dict):
        return value
    ended = sorted({*(value.get("ended") or ()), agent})
    return {**value, "ended": ended, "resumed": others_resumed(value, agent)}


def with_resumption(value: Mapping[str, Any], agent: str, at: str) -> dict[str, Any]:
    """The tally *value* with one critic noted as running again.

    Args:
        value: The gate's open tally, or a closed fan-out.
        agent: The critic's agent id.
        at: When it was resumed, as an ISO time.

    Returns:
        The tally, its ``resumed`` holding that time by agent id.
    """
    return {**value, "resumed": {**resumed_critics(value), agent: at}}


def others_resumed(value: Any, agent: object) -> dict[str, Any]:
    """The :func:`resumed_critics` of a round but for one, which has just been heard.

    Args:
        value: The gate's open tally, or a closed fan-out.
        agent: The agent id of that critic, or None when nothing names it.
    """
    return {a: at for a, at in resumed_critics(value).items() if a != agent}


def resumed_critics(value: Any) -> dict[str, Any]:
    """When each critic that a round notes as running again was resumed, by agent id.

    Args:
        value: The gate's open tally, or a closed fan-out, which keeps the same note.

    Returns:
        The time by agent id, of each critic that has not been seen to stop since. Empty
        for a list kept in the old shape.
    """
    resumed = value.get("resumed") if isinstance(value, dict) else None
    return resumed if isinstance(resumed, dict) else {}


def running_critics(value: Any, now: datetime) -> int:
    """How many critics of an open round have not been seen to stop.

    Args:
        value: The gate's open tally.
        now: The time to judge the round's age at.

    Returns:
        The number of critics that were launched and have neither voted nor stopped, or
        that were resumed and have not stopped since. 0 when the round's last dispatch,
        resumption and vote are all older than :data:`ROUND_KEPT_FOR`, lie ahead of
        *now*, or have no readable time.
    """
    launched, resumed = _launched(value), resumed_critics(value)
    if not (launched or resumed):
        return 0
    votes = [entry for entry in tally_entries(value) if isinstance(entry, dict)]
    said = [value.get("dispatched_at"), *resumed.values(), *(e.get("at") for e in votes)]
    ages = [now - at for at in map(_parse, said) if at is not None]
    if not any(-_CLOCK_SLACK <= age <= ROUND_KEPT_FOR for age in ages):
        return 0
    voted = {entry.get("agent_id") for entry in votes}
    first = {*launched} - voted - {*(value.get("ended") or ())}
    return len(first | {*resumed})


def rests_without_verdict(value: Any, critic: Mapping[str, Any]) -> bool:
    """Whether a critic of an open round has stopped and still owes a readable verdict.

    Args:
        value: The gate's open tally.
        critic: What :func:`critic_in_open_round` gives of the critic.

    Returns:
        True when its vote is unreadable, or when it stopped without one. False for a
        list kept in the old shape, which counts no return.
    """
    if not isinstance(value, dict):
        return False
    if "verdict" in critic:
        return critic["verdict"] == UNREADABLE
    return critic.get("agent_id") in (value.get("ended") or ())


def critic_in_open_round(
    tallies: Mapping[str, Any], agent: object
) -> tuple[str, dict[str, Any]] | None:
    """Find the open round that a stopping critic belongs to.

    Args:
        tallies: The session's open tallies, by gate.
        agent: The agent id a stop carries.

    Returns:
        ``(gate, critic)``: the critic's vote in the round when it has one, else what
        :func:`with_launch` kept of it. None when no open round launched that agent in
        the background or holds a vote of it, as at the first stop of a critic whose
        call waits for it. An entry without its critic's call, as another version may
        leave one, is neither.
    """
    if not isinstance(agent, str):
        return None
    for gate, value in tallies.items():
        votes = (
            entry
            for entry in tally_entries(value)
            if isinstance(entry, dict) and entry.get("agent_id") == agent
        )
        critic = next(votes, None) or _launched(value).get(agent)
        if isinstance(critic, dict) and isinstance(critic.get("call"), str):
            return gate, critic
    return None


def awaits_result(tallies: Mapping[str, Any]) -> bool:
    """Whether a critic of an open round has given neither a vote nor a launch.

    Such a critic seems to run in the foreground: its call has not returned yet.

    Args:
        tallies: The session's open tallies, by gate.
    """
    for value in tallies.values():
        heard = [*tally_entries(value), *_launched(value).values()]
        calls = [critic.get("call") for critic in heard if isinstance(critic, dict)]
        dispatched = value.get("dispatched") if isinstance(value, dict) else None
        if any(call not in calls for call in dispatched or ()):
            return True
    return False


#: The next step after a refusing gate's vote that is not SOUND. Whether the
#: audited work models the protocol faithfully is a modelling call, so it goes
#: to the user, once; no second round of critics.
HELD_ACTION = (
    "the gate is held: read the dissent, say what it means for the model, and ask "
    "the user accept or fix; dispatch no specialist on this protocol until answered"
)

#: The next step after a vote on triage's own diagnosis (G7) or repair (G8) that is
#: not SOUND. Whether a server is down is not a modelling call: triage looks again.
TRIAGE_ACTIONS = {
    ("g7", "UNSOUND"): (
        "dispatch triage again to diagnose from the critics' evidence, and do not ask "
        "the restart question"
    ),
    ("g7", "ABSTAIN"): (
        "dispatch triage again to diagnose with broader log capture; after two ABSTAIN "
        "votes in a row, ask the restart question, saying the diagnosis is unverified"
    ),
    ("g8", "UNSOUND"): (
        "the repair did not take: dispatch triage again at its Reflection Gate with the "
        "critics' evidence"
    ),
    ("g8", "ABSTAIN"): (
        "dispatch triage again to run its recovery check three times; the majority "
        "stands, else relay the result with what could not be verified"
    ),
}


def aggregate(verdicts: list[str], gate: str | None = None) -> tuple[str, str]:
    """Apply the asymmetric 2-of-3 vote.

    The rule is `parallel-dispatch.md` § Aggregation, verbatim and in its order.
    It is asymmetric on purpose: a single UNSOUND citing a concrete file:line is
    informative, so it blocks a quiet majority rather than being outvoted.

    An ``UNREADABLE`` entry counts as ABSTAIN (ticket 27, R4).

    The outcome never depends on the gate; the next step does. For a gate that
    judges the model or the plan (``REFUSING_GATES``), every outcome that is not
    SOUND holds the gate and asks the user (:data:`HELD_ACTION`). G7 and G8 send
    triage out again (:data:`TRIAGE_ACTIONS`), and G0 and G6 keep their re-dispatch.

    Args:
        verdicts: The three recorded tally values.
        gate: The gate the fan-out audited, e.g. ``"g2"``; None for a tally
            with no gate.

    Returns:
        ``(outcome, action)`` where outcome is SOUND / UNSOUND / ABSTAIN and
        action is the orchestrator's required next step in one clause.
    """
    outcome, action = _vote(verdicts)
    if outcome != "SOUND" and gate in REFUSING_GATES:
        return outcome, HELD_ACTION
    return outcome, TRIAGE_ACTIONS.get((gate, outcome), action)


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
