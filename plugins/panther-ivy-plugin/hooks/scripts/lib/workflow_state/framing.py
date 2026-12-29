"""The framing: what an asker attaches to a question so that its answer becomes a determination.

A framing travels in the question tool's ``metadata.source``, a JSON string, because the tool's
schema declares ``metadata`` as ``{source: string}`` and the PostToolUse hook receives it whole in
``tool_input``. Version 1 is one object::

    {"framing_version": 1, "questions": [<entry>, ...]}

with one entry per question of the call that is a determination; a question with no entry makes
none. An entry names its question by ``index`` (its 0-based position in the call), and every other
key takes the determination record's own name (``subject``, ``open_discrepancy``, ``citations``,
``supersedes``, ``summary``, ``gaps``), so one spelling serves the framing, the record action and
the record file:

======================= ===================================================================
``index``               required; the question's position in the call
``subject``             required; ``{kind, value[, file]}``, the file relative to the
                        workspace root (``protocol-testing/...``); the recorder places a
                        file given in another form (``workspace_file.py``)
``home``                a protocol name or ``plugin``; absent, the home whose workflow flag
                        the session owns
``summary``             the pointer row's gist; absent, ``<header>: <answer>``
``open_discrepancy``    a conflict the asker saw and the question also states
``leave_open``          the label of the reserved "Leave open" option
``recommended``         an option label, checked against the card's ``(Recommended)`` mark
``citations``           ``[{kind, pointer[, note]}]``
``gaps``                ``[text, ...]``: one question ticket each
``reask``               ``{row_id, home}`` (a Question history row) or ``{row_id, log}``
                        (another session's Question record row; ``log`` is that session's id)
``supersedes``          determination ids the answer supersedes
``withdraw``            the label of the option that withdraws them instead
``correct``             ``{determination_id, option_label}``: picking that option replaces
                        the target's subject with this entry's
======================= ===================================================================

**What a fault costs.** A source that is not JSON, not an object, or not version 1 means the
call carries no framing. Anything else wrong in an entry leaves only that question unframed, and
the reason is returned for the hook's line. A key the schema does not name is named and dropped,
and the entry is still read. A ``reask`` or ``citations`` value of the wrong shape is dropped and
named; each citation's own shape is the record writer's to check.

This module reads; it writes nothing and knows no home. The question recorder calls it with
``tool_input.metadata.source``, and a later reader of the transcript can call it with a tool-use
row's ``input.metadata.source``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from lib.workflow_state.record_schema import RECORD_ID_RE
from lib.workflow_state.record_writer import subject_problem

#: The one version this reader takes; any other value means the call has no framing.
FRAMING_VERSION = 1

#: The keys of a framing's top level and of one entry. An asker's reference and its parity test
#: read these, so what the asker is taught and what this reader takes cannot drift apart.
FRAMING_TOP_KEYS = frozenset({"framing_version", "questions"})
FRAMING_ENTRY_KEYS = frozenset(
    {
        "index",
        "subject",
        "home",
        "summary",
        "open_discrepancy",
        "leave_open",
        "recommended",
        "citations",
        "gaps",
        "reask",
        "supersedes",
        "withdraw",
        "correct",
    }
)

_REASK_SHAPES = (frozenset({"row_id", "home"}), frozenset({"row_id", "log"}))


class _Malformed(Exception):
    """An entry that cannot be read; its question is unframed."""


@dataclass(frozen=True)
class FramedEntry:
    """One question of the call that the framing makes a determination.

    Attributes:
        index: The question's position in the call.
        question: The call's question object, as the tool received it.
        subject: ``{kind, value[, file]}``.
        home: The named home, or ``None`` for the one whose flag the session owns.
        summary: The pointer row's gist, or ``None`` to derive it.
        open_discrepancy: The conflict left open, or ``None``.
        leave_open: The reserved option's label, or ``None``.
        recommended: The option the framing calls recommended, or ``None``.
        citations: The citations as written; the record writer checks each.
        gaps: One question ticket's text per gap.
        reask: The cited old row's pointer, or ``None``.
        supersedes: The determination ids an answer supersedes.
        withdraw: The label of the option that withdraws them, or ``None``.
        correct: ``{determination_id, option_label}``, or ``None``.
    """

    index: int
    question: dict[str, Any]
    subject: dict[str, str]
    home: str | None = None
    summary: str | None = None
    open_discrepancy: str | None = None
    leave_open: str | None = None
    recommended: str | None = None
    citations: list[Any] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    reask: dict[str, str] | None = None
    supersedes: list[str] = field(default_factory=list)
    withdraw: str | None = None
    correct: dict[str, str] | None = None

    @property
    def targeted(self) -> bool:
        """Whether the question amends determinations it names, rather than settling afresh."""
        return bool(self.supersedes) or self.correct is not None


@dataclass
class FramingRead:
    """What one call's framing says.

    Attributes:
        present: Whether a version-1 framing was read.
        problem: Why the call has no framing although it carried a source; ``None`` otherwise.
        entries: The framed questions, in the framing's order.
        malformed: ``question N: <reason>`` for each entry left unframed.
        unknown_keys: The keys named and dropped, ``<key>`` at the top level and
            ``question N: <key>`` in an entry.
        dropped: ``question N: <reason>`` for each value dropped from an entry still read.
    """

    present: bool = False
    problem: str | None = None
    entries: list[FramedEntry] = field(default_factory=list)
    malformed: list[str] = field(default_factory=list)
    unknown_keys: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)


def read_framing(source: Any, questions: list[Any]) -> FramingRead:
    """Read a question call's framing.

    Args:
        source: The ``metadata.source`` string, or ``None`` when the call carried none.
        questions: The call's questions, in order.

    Returns:
        The framed entries and every fault, in words for the hook's line. A source that is
        absent or blank is no framing and no fault.
    """
    if source is None or (isinstance(source, str) and not source.strip()):
        return FramingRead()
    if not isinstance(source, str):
        return FramingRead(problem="the framing is not a string")
    try:
        body = json.loads(source)
    except json.JSONDecodeError as exc:
        return FramingRead(problem=f"the framing is not JSON: {exc.msg}")
    if not isinstance(body, dict):
        return FramingRead(problem="the framing is not a JSON object")
    version = body.get("framing_version")
    if type(version) is not int or version != FRAMING_VERSION:
        return FramingRead(problem=f"unknown framing version: {version!r}")

    read = FramingRead(present=True)
    read.unknown_keys += sorted(set(body) - FRAMING_TOP_KEYS)
    raw = body.get("questions")
    if not isinstance(raw, list):
        read.malformed.append(f"the framing's 'questions' is not a list: {raw!r}")
        return read

    indexes = [item.get("index") if isinstance(item, dict) else None for item in raw]
    for position, item in enumerate(raw):
        label = _label(item, position)
        try:
            if not isinstance(item, dict):
                raise _Malformed("an entry is a JSON object")
            index = item.get("index")
            if type(index) is not int or not 0 <= index < len(questions):
                raise _Malformed(f"index {index!r} names no question of the call")
            if indexes.count(index) > 1:
                raise _Malformed(f"index {index} is named twice")
            read.unknown_keys += [f"{label}: {key}" for key in sorted(set(item) - FRAMING_ENTRY_KEYS)]
            read.entries.append(_entry(item, index, questions[index], label, read.dropped))
        except _Malformed as exc:
            read.malformed.append(f"{label}: {exc}")
    return read


def _label(item: Any, position: int) -> str:
    """How an entry is named on the line: by its question's 1-based number, else its position."""
    index = item.get("index") if isinstance(item, dict) else None
    if type(index) is int and index >= 0:
        return f"question {index + 1}"
    return f"framing entry {position + 1}"


def _labels(question: Any) -> list[str]:
    options = question.get("options") if isinstance(question, dict) else None
    return [
        option["label"]
        for option in options or []
        if isinstance(option, dict) and isinstance(option.get("label"), str)
    ]


def _text(item: dict, key: str) -> str | None:
    value = item.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise _Malformed(f"'{key}' must be a non-empty string when given")
    return value


def _option(item: dict, key: str, labels: list[str]) -> str | None:
    value = _text(item, key)
    if value is not None and value not in labels:
        raise _Malformed(f"'{key}' {value!r} matches none of the question's options")
    return value


def _subject(value: Any) -> dict[str, str]:
    if value is None:
        raise _Malformed("'subject' is required: {kind, value[, file]}")
    problem = subject_problem(value)
    if problem is not None:
        raise _Malformed(problem)
    return dict(value)


def _entry(item: dict, index: int, question: Any, label: str, dropped: list[str]) -> FramedEntry:
    labels = _labels(question)
    subject = _subject(item.get("subject"))

    gaps = item.get("gaps", [])
    if not (isinstance(gaps, list) and all(isinstance(g, str) and g.strip() for g in gaps)):
        raise _Malformed(f"'gaps' must be a list of non-empty strings; got {gaps!r}")

    supersedes = item.get("supersedes", [])
    if supersedes != [] and not (
        isinstance(supersedes, list)
        and supersedes
        and all(
            isinstance(s, str) and RECORD_ID_RE.fullmatch(s) and s.startswith("d-")
            for s in supersedes
        )
    ):
        raise _Malformed(f"'supersedes' must be a non-empty list of determination ids; got {supersedes!r}")

    withdraw = _option(item, "withdraw", labels)
    if withdraw is not None and not supersedes:
        raise _Malformed("'withdraw' is allowed only beside 'supersedes'")

    correct = item.get("correct")
    if correct is not None:
        if supersedes or withdraw is not None:
            raise _Malformed("'correct' may not stand beside 'supersedes' or 'withdraw'")
        if not (
            isinstance(correct, dict)
            and set(correct) == {"determination_id", "option_label"}
            and isinstance(correct["determination_id"], str)
            and RECORD_ID_RE.fullmatch(correct["determination_id"])
            and correct["determination_id"].startswith("d-")
        ):
            raise _Malformed(f"'correct' is {{determination_id, option_label}}; got {correct!r}")
        if correct["option_label"] not in labels:
            raise _Malformed(
                f"'correct' option_label {correct['option_label']!r} matches none of the "
                "question's options"
            )

    leave_open = _option(item, "leave_open", labels)
    if leave_open is not None and leave_open in (
        withdraw,
        (correct or {}).get("option_label"),
    ):
        raise _Malformed(f"'leave_open' {leave_open!r} is also the option that amends")

    citations = item.get("citations", [])
    if not isinstance(citations, list):
        dropped.append(f"{label}: 'citations' is not a list")
        citations = []

    reask = item.get("reask")
    if reask is not None and not (
        isinstance(reask, dict)
        and frozenset(reask) in _REASK_SHAPES
        and all(isinstance(v, str) and v.strip() for v in reask.values())
    ):
        dropped.append(f"{label}: 'reask' is {{row_id, home}} or {{row_id, log}}")
        reask = None

    return FramedEntry(
        index=index,
        question=question,
        subject=subject,
        home=_text(item, "home"),
        summary=_text(item, "summary"),
        open_discrepancy=_text(item, "open_discrepancy"),
        leave_open=leave_open,
        recommended=_text(item, "recommended"),
        citations=list(citations),
        gaps=list(gaps),
        reask=dict(reask) if reask is not None else None,
        supersedes=list(supersedes),
        withdraw=withdraw,
        correct=dict(correct) if correct is not None else None,
    )
