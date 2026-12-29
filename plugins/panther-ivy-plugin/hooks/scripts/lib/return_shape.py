"""Check a returned subagent message against its declared return contract.

`journaling-contract.md` §6 makes three return shapes canonical: a JSON object
for the six workflow specialists (§6.1), a ``VERDICT_*`` line for the three gate
critics (§6.2), and prose for the blind read-back auditor (§6.3). Nothing read
them back. The orchestrator consumes the reply as prose, so an agent that omits
``next_dispatch_hint``, invents a ``gate_status``, or returns nothing at all is
indistinguishable from one that complied, and the divergence surfaces later as
the orchestrator failing to chain a dispatch.

This docstring used to say "two return shapes" and "every one of those nine
agent files repeats the shape verbatim". Both were false, on three counts:
there are **ten** agent files, not nine (`ivy-readback-auditor.md` is the tenth
and fits neither of the two); the critic template is **advisory** rather than
repeated verbatim, and only `g-plan-critic` carries an ``## Output Format``
section at all; and `ivy-experimenter-agent` cites ``outputs/`` artifacts where
the §6.1 exemplar shows spec paths. §6 now sanctions each divergence explicitly.

The auditor's check is the odd one out and deliberately so: §6.1 and §6.2 assert
what must be *present*, while §6.3 asserts what must be **absent** -- no verdict
token, no confidence score, no ``gate_status``. The auditor renders what a
predicate literally asserts and never sees the requirement it implements, so a
verdict from it would be a judgement made without the evidence the judgement
needs. Checking only for presence would let it drift into being a fourth critic
one habitual field at a time.

This module is the read-back. It reports a violation; it does not block one. The
agent has already run and its work is already done, so the achievable guarantee
is that a violation is *visible and journalled* rather than silently absorbed,
which is the difference between a contract and a suggestion.

One violation is asked about before it is reported: a specialist's report that
holds no JSON object. :func:`ask_for_object` words the request and keeps the mark
that makes it the agent's only one.

Deliberately tolerant about framing and strict about content: agents wrap their
JSON in prose or a fence, and rejecting that would produce noise on compliant
replies. An empty message is not a violation either -- 184 of 503 archived
SubagentStop records carry no message at all, so treating absence as failure
would fire constantly on agents that never had a contract.
"""

from __future__ import annotations

import json
import re
from typing import Iterator, NamedTuple

_SPECIALIST_KEYS = {
    "claim",
    "evidence_paths",
    "gate_status",
    "next_dispatch_hint",
    "tool_invocations",
}
_GATE_STATUS = {"SOUND", "UNSOUND", "ABSTAIN", "OWED", "NOT_APPLICABLE"}
_MAX_EVIDENCE_PATHS = 6
_MAX_WORDS = 800

# THE verdict token. `given_verdicts` below and the field parser in
# `lib/gate_tally.py` are both built on this one rather than on copies --
# `record/return-shape.py` used to define an identical regex, and a duplicated
# constant is how the two halves of a contract drift apart.
#
# Accepts BOTH separators. `VERDICT_<value>` is canonical, pinned by
# `agents/g-fidelity-critic.md:43`, contract §6.2, `tests/test_gate_tally.py` and
# `tests/test_critic_rubric_verdict_tokens.py`. The colon form is tolerated
# because the strict version failed CLOSED and SILENTLY.
#
# Measured 2026-09-11 (ticket 09, finding 4): the ten rubrics then printed
# `VERDICT: <value>`, critics copied their own rubric, and THIS regex is the one
# that missed -- `validate_critic_return` reported a violation, so
# `record/return-shape.py` never reached its tally at all. Three of six live
# fan-outs wrote no `gate_verdict`. The worst shape needed only ONE dissenting
# critic of three: the other two were recorded, `is_complete()` never saw a
# third, and nothing was written or reported.
#
# Widening also strengthens `validate_auditor_return` below, which uses this
# pattern to assert the ABSENCE of a verdict: a colon-form verdict smuggled into
# a read-back is now caught too.
#
# Emphasis may touch the token on both sides and surround the colon. Its
# underscore is a word character, so a plain `\b` would not see `_VERDICT_SOUND_`;
# a longer name such as `MY_VERDICT_SOUND` or `VERDICT_SOUND_COUNT` is no token.
VERDICT_RE = re.compile(
    r"\b_*VERDICT(?:_|[*_`]*:[*_`\s]*)(SOUND|UNSOUND|ABSTAIN)(?=_*(?:\W|$))"
)

# What may stand before a verdict that starts a line or a table cell: white space,
# list marks (`1.`, `1)` and `(1)` among them), a ticked box, heading, emphasis and
# code marks, and a "Verdict:" or "Final verdict:" label. A block quote's `>` and a
# quotation mark are not among them: they quote. Nor is an unticked box: it holds an
# option the critic did not take.
_LABEL = r"(?i:verdict)[*_`]*:"
_MARK = (
    r"[^\S\n]|[-*+\u2022#_`]|\d+[.)]|\(\d+\)|\[[xX]\]"
    rf"|(?i:final)[*_`]*[^\S\n]+[*_`]*(?={_LABEL})"
)
_LINE_VERDICT_RE = re.compile(rf"(?:{_MARK}|{_LABEL})*{VERDICT_RE.pattern}")
# A verdict in ordinary letters. It counts only as a whole line, because prose
# about a verdict ("Verdict: sound in round 1, since withdrawn") is no vote.
_PLAIN_VERDICT_RE = re.compile(
    rf"^(?:{_MARK})*{_LABEL}(?:[^\S\n]|[*_`])*"
    r"(?i:(sound|unsound|abstain))[*_`.]*[^\S\n]*$",
    re.MULTILINE,
)
_LINE_START_RE = re.compile(r"^", re.MULTILINE)
# A table row starts with `|`; each `|` that no backslash escapes starts a cell.
_TABLE_ROW_RE = re.compile(r"[^\S\n]*\|")
_CELL_START_RE = re.compile(r"(?<!\\)\|")
_BLOCK_QUOTE_RE = re.compile(rf"(?:{_MARK})*>")
# A box, ticked or not. An unticked one holds an option the critic did not take.
_BOX_RE = re.compile(r"\[([^\S\n]+|[xX])\]")

# The quotation marks, each opening one with its closing one. A straight mark opens
# a quotation only where none can end: after a letter, a digit, a closing bracket or
# the end of a sentence it is an inch mark, an apostrophe or a stray closing mark. A
# mark that stands against a verdict opens one all the same, when none is open. An
# emphasis underscore counts as no letter.
_OPENING = r"(?<![^\W_])(?<![)\]}.!?\\])"
_AGAINST = r"(?=[*_`]*VERDICT)"
_SINGLE_AND_VERDICT_RE = re.compile(rf"'{_AGAINST}[*_`]*VERDICT")
_CLOSING_SINGLE_RE = re.compile(r"(?<=\S)'(?![^\W_])")
_QUOTE_MARKS = (
    (re.compile(rf'{_OPENING}"|(?<!\\)"{_AGAINST}'), re.compile(r'(?<!\\)"')),
    (re.compile("\u201c"), re.compile("\u201d")),
    (re.compile("\u2018"), re.compile(r"\u2019(?![^\W_])")),
    (re.compile("\u00ab"), re.compile("\u00bb")),
    (re.compile(rf"{_OPENING}'(?=\S)|'{_AGAINST}"), _CLOSING_SINGLE_RE),
)
# The start of an object that carries a contract key, whether or not the rest of
# it parses: one cut off, or one written in single or curly quotes.
_OBJECT_START_RE = re.compile(
    r"\{[^{}]*?[\"'\u201c\u201d](?:%s)[\"'\u201c\u201d]\s*:"
    % "|".join(sorted(_SPECIALIST_KEYS))
)
_FENCE_RE = re.compile(r"`{3,}(json)?\s*")
_FENCE_CLOSES_RE = re.compile(r"\s*`{3,}")

# The grammar of JSON as ``json.loads`` reads it, one step at a time: the member of
# an object or the item of an array up to the end of a plain value or the bracket
# that opens a nested one, or the bracket that closes them all. A step is chosen by
# the bracket it stands in and by whether it is the first one there.
_WS = r"[ \t\n\r]*"
_STRING = (
    r'"[^"\\\x00-\x1f]*'
    r'(?:\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4})[^"\\\x00-\x1f]*)*"'
)
_VALUE = (
    rf"(?:[{{\[]|{_STRING}|-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?"
    r"|true|false|null|NaN|-?Infinity)"
)
_MEMBER = f"{_STRING}{_WS}:{_WS}{_VALUE}"
_STEP_RES = {
    ("{", True): re.compile(rf"{_WS}(?:{_MEMBER}|\}})"),
    ("{", False): re.compile(rf"{_WS}(?:,{_WS}{_MEMBER}|\}})"),
    ("[", True): re.compile(rf"{_WS}(?:{_VALUE}|\])"),
    ("[", False): re.compile(rf"{_WS}(?:,{_WS}{_VALUE}|\])"),
}

# §6.3's forbidden-field patterns. Both are deliberately narrow: this validator
# runs on free prose about logical predicates, where a loose pattern would fire
# on the subject matter. "confidence" alone is too loose -- a rendering may
# legitimately say a hypothesis holds with no confidence expressed either way --
# so the match requires the score-like framing that turns a word into a rating.
_CONFIDENCE_RE = re.compile(
    r"\bconfidence\b\s*[:=]|\bconfidence\s+(?:score|level)\b|"
    r"\b(?:high|medium|low)\s+confidence\b",
    re.IGNORECASE,
)
# The literal key, not the words "gate status": the failure being caught is a
# §6.1 field pasted in from habit, which arrives spelled as the key.
_GATE_STATUS_RE = re.compile(r"\bgate_status\b")


class GivenVerdict(NamedTuple):
    """One verdict a report gives as its own.

    Attributes:
        value: SOUND, UNSOUND or ABSTAIN.
        start: Where its line starts in the report, or its cell in a table row, or
            the token itself when another stands before it. The first token from
            there on is this one; a verdict in ordinary letters has no token.
        end: Where its line ends.
        offered: Whether it stands after an unticked box, as an option the critic
            did not take.
        cell: Whether it was read at the start of a table cell, not of a line.
    """

    value: str
    start: int
    end: int
    offered: bool = False
    cell: bool = False


def _line_end(text: str, at: int) -> int:
    """Where the line that holds *at* ends."""
    stop = text.find("\n", at)
    return stop if stop != -1 else len(text)


def _quotations(line: str) -> list[tuple[int, int]]:
    """Where the quotations of one line start and end, sorted by their start."""
    spans: list[tuple[int, int]] = []
    for opens, closes in _QUOTE_MARKS:
        opening = opens.search(line)
        while opening:
            closing = closes.search(line, opening.end())
            if closing is None:
                break
            spans.append((opening.start(), closing.end()))
            opening = opens.search(line, closing.end())
        if opening is None:
            continue
        if closes is not _CLOSING_SINGLE_RE:
            spans.append((opening.start(), len(line)))
            continue
        # It may be an apostrophe, so it quotes only a verdict it stands against.
        for match in _SINGLE_AND_VERDICT_RE.finditer(line, opening.start()):
            spans.append((match.start(), match.end()))
    return sorted(spans)


def unquoted_verdicts(text: str) -> Iterator[GivenVerdict]:
    """Read every verdict token of a report that stands in no quotation.

    A quotation is a block quote's line, or a pair of quotation marks on one line:
    straight or curly, double or single, or guillemets («...»). One that is not closed
    runs to the end of its line. A straight mark opens a quotation only where no
    letter, digit, closing bracket or sentence end stands before it, or right before a
    verdict; an escaped one opens nothing. A straight single one is also an
    apostrophe, so it must be closed as well, or it quotes only the verdict right
    after it; between two letters it closes nothing, and opens only before a verdict.

    Its limits: a quotation that opened on a line above is not seen, nor are other
    marks. An apostrophe that starts a word opens a quotation when a later word on the
    line ends in one. A word that ends in an apostrophe ends a quotation in single
    marks, an inch mark one in double marks, and an inner quotation the outer one in
    the same marks.

    Args:
        text: The report.

    Yields:
        The verdicts in the order they stand in the report, those of an unticked box
        among them. Each starts where its line does when it is the first token
        there, else at the token.
    """
    stop = -1
    for match in VERDICT_RE.finditer(text):
        at = match.start()
        if at > stop:
            start, stop = text.rfind("\n", 0, at) + 1, _line_end(text, at)
            line = text[start:stop]
            held = len(line) if _BLOCK_QUOTE_RE.match(line) else 0
            quotations = _quotations(line)[::-1]
            boxes = [(b.start(), b[1].isspace()) for b in _BOX_RE.finditer(line)][::-1]
            offered, first = False, True
        while quotations and quotations[-1][0] <= at - start:
            held = max(held, quotations.pop()[1])
        while boxes and boxes[-1][0] < at - start:
            offered = boxes.pop()[1]
        if held <= at - start:
            end = stop if match.end() <= stop else _line_end(text, match.end())
            yield GivenVerdict(match.group(1), start if first else at, end, offered)
        first = False


def given_verdicts(text: str) -> list[GivenVerdict]:
    """Read the verdicts a critic's report gives, never those it only quotes.

    A verdict is read where it starts a line or a cell of a table row, after the
    marks and labels above: the token in either form, or, in ordinary
    letters, a line that is a "Verdict:" label and its value and nothing else. A
    report with none of these gives the first token no quotation holds, wherever it
    stands, as :func:`unquoted_verdicts` reads them; one in an unticked box only when
    there is no other. A code block is no quotation: critics put their own verdict in
    one.

    Args:
        text: The report.

    Returns:
        The verdicts in the order they stand in the report; empty when it gives
        none.
    """
    given: list[GivenVerdict] = []
    for line in _LINE_START_RE.finditer(text):
        stop = _line_end(text, line.start())
        starts = [line.start()]
        if row := _TABLE_ROW_RE.match(text, line.start()):
            cells = _CELL_START_RE.finditer(text, row.start(), stop)
            starts = [cell.end() for cell in cells]
        for start in starts:
            match = _LINE_VERDICT_RE.match(text, start)
            match = match or _PLAIN_VERDICT_RE.match(text, start)
            if match:
                end = stop if match.end() <= stop else _line_end(text, match.end())
                value = match.group(1).upper()
                given.append(GivenVerdict(value, start, end, cell=bool(row)))
    if given:
        return given
    option: list[GivenVerdict] = []
    for verdict in unquoted_verdicts(text):
        if not verdict.offered:
            return [verdict]
        option = option or [verdict]
    return option


def _object_ends(text: str, start: int, known: dict[int, int | None]) -> None:
    """Note where the object at *start* ends, and every object read on the way.

    The brackets still open are kept in a list, so no depth ends the read. No object
    in *known* is met on the way: the read that found it had *start* in a string, and
    where one of two such reads is in a string the other is not.

    Args:
        text: The report.
        start: Where the object's brace stands.
        known: Where each object read so far ends, by its start; None for one that
            does not parse. The new ones are added.
    """
    opened, first, at = [start], True, start + 1
    while opened:
        step = _STEP_RES[text[opened[-1]], first].match(text, at)
        if step is None:
            break
        at = step.end()
        last, first = text[at - 1], False
        if last in "}]":
            known[opened.pop()] = at
        elif last in "{[":
            opened.append(at - 1)
            first = True
    # What ends the read of one ends it for each that is still open around it.
    known.update(dict.fromkeys(opened))


def _sent_objects(text: str) -> list[str]:
    """Find the objects of a report that hold a key, the one to read first.

    Only the text is checked against JSON's grammar, in a time that grows with its
    length: no brace is read again for an object around it that does not parse. A
    brace inside a string of an object is text. One in an object that does not parse
    is tried as well, because a stray mark can put it in a string.

    Args:
        text: The report.

    Returns:
        The fenced objects in their order, then the outermost ones from the last to
        the first. One inside another of these is left out.
    """
    known: dict[int, int | None] = {}
    outermost: list[int] = []
    at = text.find("{")
    while at != -1:
        if at not in known:
            _object_ends(text, at, known)
        if known[at] is not None:
            outermost.append(at)
        at = text.find("{", known[at] or at + 1)
    fenced: list[int] = []
    in_block, done = False, 0
    for fence in _FENCE_RE.finditer(text):
        start = fence.end()
        if fence.start() < done:
            continue
        if in_block and not fence[1]:
            # It closes the block before it, so it opens none.
            in_block = False
        elif text.startswith("{", start):
            closing = _FENCE_CLOSES_RE.match(text, known.get(start) or len(text))
            in_block = closing is None
            if closing:
                fenced.append(start)
                done = closing.end()
        else:
            in_block = True
    found = (text[start : known[start]] for start in fenced + outermost[::-1])
    return [each for each in found if each[1:-1].strip()]


def extract_json_object(text: str) -> dict | None:
    """Pull the contract object out of a reply that may also contain prose.

    Args:
        text: The agent's final message.

    Returns:
        The parsed object, or None when the reply contains no parseable JSON
        object that holds a key: an empty ``{}`` is passed over, because it is how
        a report writes an Ivy stub's body. A fenced block wins over a bare one;
        among bare candidates the last ``{...}`` that parses wins, because
        agents that narrate first and answer last are the common case. An object
        inside another that parses is never the one returned. One nested too deep
        for ``json.loads`` does not parse, and nothing inside it is read.
    """
    for candidate in _sent_objects(text):
        try:
            return json.loads(candidate)
        except (ValueError, RecursionError):
            continue
    return None


def lacks_object(text: str) -> bool:
    """Whether a specialist's report was sent without its JSON object.

    An object that is wrong, partial or does not parse was sent, so it is not
    missing: :func:`validate_specialist_return` reports it. An empty ``{}`` is no
    object.

    Args:
        text: The agent's report. It holds text: an empty one is no violation, so
            nothing is missing from it.

    Returns:
        True when the report holds no JSON object that has a key, and no start of
        one that names a contract key.
    """
    return not _sent_objects(text) and _OBJECT_START_RE.search(text) is None


def ask_for_object(data: dict) -> tuple[str | None, str]:
    """Ask a specialist for the object its report lacks, once for each agent.

    The mark is saved before the request is returned, and both hooks that ask read
    it, so a report that follows a request is not asked about. It lasts as long as
    the agent's id: an agent that is resumed after it was asked is not asked again.
    The slot takes no lock, so two calls that one agent makes at the same moment
    can both be asked about.

    Args:
        data: The payload of the hook that holds the report. It names the agent
            and the session.

    Returns:
        ``(request, why)``: the text to give the agent, with an empty *why*; or
        None and the clause that says why nothing is asked.
    """
    # Imported here: a reader that only checks a shape needs no store.
    from lib.side_state import REPORT_ASKED, side_state

    agent_id = data.get("agent_id")
    if not isinstance(agent_id, str) or not agent_id.strip():
        return None, "the hook input names no agent"
    event = str(data.get("hook_event_name") or "unknown event")
    change = side_state(data).update(
        REPORT_ASKED, lambda previous: previous or event, key=agent_id
    )
    if change.previous is not None:
        return None, "it was asked for one before"
    if not change.applied:
        return None, "that it was asked could not be recorded"
    return (
        "[ivy-return] Your report holds no JSON object, and your return contract "
        "requires one. Send the same report again, the same way, with one JSON "
        f"object added. Its keys: {', '.join(sorted(_SPECIALIST_KEYS))}. It is "
        "owed even when the work could not be done: say so in `claim`. This is "
        "asked only once."
    ), ""


def validate_specialist_return(text: str) -> list[str]:
    """Check a workflow specialist's reply against contract §6.1.

    Args:
        text: The agent's final message.

    Returns:
        Human-readable violations, empty when the reply conforms. An empty or
        whitespace-only message returns no violations -- see the module
        docstring on why absence is not failure here.
    """
    if not text or not text.strip():
        return []

    obj = extract_json_object(text)
    if obj is None:
        return ["reply contains no JSON object; contract §6.1 requires one"]

    violations = []
    missing = sorted(_SPECIALIST_KEYS - set(obj))
    if missing:
        violations.append(f"missing required key(s): {', '.join(missing)}")

    extra = sorted(set(obj) - _SPECIALIST_KEYS)
    if extra:
        violations.append(f"key(s) outside the contract: {', '.join(extra)}")

    status = obj.get("gate_status")
    if "gate_status" in obj and not isinstance(status, str):
        # Named by its type: ``repr`` raises on an object nested too deep.
        violations.append(f"gate_status must be a string, got {type(status).__name__}")
    elif "gate_status" in obj and status not in _GATE_STATUS:
        violations.append(
            f"gate_status {status!r} is not one of {sorted(_GATE_STATUS)}"
        )

    paths = obj.get("evidence_paths")
    if "evidence_paths" in obj:
        if not isinstance(paths, list):
            violations.append(
                f"evidence_paths must be a list, got {type(paths).__name__}"
            )
        elif len(paths) > _MAX_EVIDENCE_PATHS:
            violations.append(
                f"evidence_paths has {len(paths)} entries, contract caps it at "
                f"{_MAX_EVIDENCE_PATHS}"
            )

    invocations = obj.get("tool_invocations")
    # bool is an int subclass, and True would silently pass an integer check.
    if "tool_invocations" in obj and (
        isinstance(invocations, bool) or not isinstance(invocations, int)
    ):
        violations.append(
            f"tool_invocations must be an integer, got "
            f"{type(invocations).__name__}"
        )

    hint = obj.get("next_dispatch_hint")
    if "next_dispatch_hint" in obj and hint is not None and not isinstance(hint, str):
        violations.append(
            f"next_dispatch_hint must be a string or null, got "
            f"{type(hint).__name__}"
        )

    words = len(text.split())
    if words > _MAX_WORDS:
        violations.append(f"reply is {words} words, contract caps it at {_MAX_WORDS}")

    return violations


def validate_critic_return(text: str) -> list[str]:
    """Check a gate critic's reply against contract §6.2.

    Only the per-batch verdict is checked, in every form :func:`given_verdicts`
    reads, so a reply that holds text conforms exactly when the tally can count it;
    an empty one is no violation here, and the tally counts it as unreadable.
    ``g-knowledge-critic``
    additionally emits a per-candidate KEEP/DROP/DEFER list, which is its own
    addition to the shape rather than part of the shared contract, so its
    absence is not a violation of §6.2.

    Args:
        text: The critic's final message.

    Returns:
        Human-readable violations, empty when the reply conforms.
    """
    if not text or not text.strip():
        return []
    if not given_verdicts(text):
        return [
            "reply gives no VERDICT_SOUND / VERDICT_UNSOUND / VERDICT_ABSTAIN "
            "token of its own (a quoted one does not count); contract §6.2 "
            "requires one"
        ]
    return []


def validate_auditor_return(text: str) -> list[str]:
    """Check the blind read-back auditor's reply against contract §6.3.

    The only check that asserts **absence**. §6.1 and §6.2 ask whether the
    required parts are there; §6.3 asks whether forbidden ones crept in, because
    the auditor's failure mode is not omitting a field but *adding* one. It
    renders what a predicate literally asserts while never seeing the
    requirement that predicate implements, so any judgement it offers is made
    without the evidence a judgement needs -- and a `VERDICT_*` token would also
    be tallied by ``record/return-shape.py`` as if a fourth critic had voted.

    Args:
        text: The auditor's final message.

    Returns:
        Human-readable violations, empty when the reply conforms. An empty
        message is not a violation, matching the two siblings above.
    """
    if not text or not text.strip():
        return []

    violations = []
    # Wider than what a critic's reader counts: a quoted token is a violation too,
    # because an auditor has no verdict to quote.
    if VERDICT_RE.search(text) or _PLAIN_VERDICT_RE.search(text):
        violations.append(
            "reply carries a VERDICT_* token; contract §6.3 forbids one -- the "
            "auditor renders, it does not judge, and a verdict here would be "
            "tallied into a gate vote it takes no part in"
        )

    if _CONFIDENCE_RE.search(text):
        violations.append(
            "reply carries a confidence score; contract §6.3 forbids one -- "
            "confidence in a rendering made without sight of the requirement "
            "invites the reader to treat it as a judgement"
        )

    if _GATE_STATUS_RE.search(text):
        violations.append(
            "reply carries a gate_status field; contract §6.3 forbids one -- "
            "that key belongs to the §6.1 specialist shape"
        )

    return violations
