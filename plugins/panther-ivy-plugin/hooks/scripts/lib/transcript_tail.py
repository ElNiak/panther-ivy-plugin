"""Reading a Claude Code transcript's end: dismissed questions and hand-backs.

A transcript is one JSON row per line, newest last, and a parent session's runs to hundreds of
megabytes, so every reader here reads the file's end and grows the read only as far as it needs.

**What a dismissed question leaves.** The question tool's call is an assistant row whose
``message.content`` holds a ``tool_use`` block named ``AskUserQuestion``. When the user dismisses
it (Esc, "Chat about this", an empty typed answer, Cancel on the review screen), no PostToolUse
fires; the transcript gets a ``user`` row whose ``tool_result`` block names the call and has
``is_error: true``, and the row's ``toolDenialKind`` is ``user-rejected``. The row's
``toolUseResult`` text differs between those non-answers, so it is not read. An interrupt marker,
a ``user`` row with plain text, follows; it is not a prompt the user typed.

**The turn.** Every row the user's side writes in a turn carries that turn's ``promptId``: the
prompt, each tool result, the interrupt marker. Assistant rows carry none. The turn that just ended
is the one whose ``promptId`` is the last on disk: when the next prompt's hook runs, that prompt's
own row is not yet written, and its id, which the payload carries, is skipped anyway.

**A hand-back.** A subagent can end its run by calling ``SubagentHandback``, whose
``message`` is its report; its stop then carries no message of its own. When it stops on
plain text instead, the runtime may send it back to make that call. It says so in a
``user`` row it writes itself (``isMeta``), after the text and just before the stop's
hooks start, so that row tells a stop that another one will follow. The agent's meta
file does not tell: the same kinds of dispatch are sent back in one run and let through
in another. That file, beside each subagent's transcript, does hold the name, the type and
the description it was dispatched with (:func:`subagent_metas`).
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

#: The first read of a turn's rows, and how far the read may grow. A turn's rows are the newest,
#: and the window is read at every prompt, under a hook budget of a few seconds.
TURN_TAIL_START_BYTES = 256 * 1024
TURN_TAIL_CAP_BYTES = 4 * 1024 * 1024

QUESTION_TOOL = "AskUserQuestion"
USER_REJECTED = "user-rejected"

#: The tool a subagent calls to end its run with a report, and how the runtime's own row
#: begins when it sends a subagent back to call it.
HAND_BACK_TOOL = "SubagentHandback"
HAND_BACK_DEMAND = "[handback-send-enforce]"

#: How often a file is read again while a row is waited for.
_POLL_S = 0.1


class Dismissal(NamedTuple):
    """One question call the user dismissed.

    Attributes:
        tool_use_id: The call's id.
        input: The call's input as the model sent it: ``questions`` and, when framed,
            ``metadata``.
        rejected_at: The rejection row's ``timestamp``, or ``None`` when it has none.
    """

    tool_use_id: str
    input: dict[str, Any]
    rejected_at: str | None


def read_tail(path: Path, nbytes: int) -> tuple[list[dict[str, Any]], bool]:
    """The rows in the last ``nbytes`` of a file, and whether that reached its start.

    Args:
        path: A JSONL file.
        nbytes: How many bytes to read from its end.

    Returns:
        The rows that parse as JSON objects, oldest first (the first, partial line of a read that
        starts mid-file is dropped), and whether the read began at the file's start.

    Raises:
        OSError: When the file cannot be opened or read.
    """
    with path.open("rb") as f:
        size = f.seek(0, os.SEEK_END)
        start = max(0, size - nbytes)
        f.seek(start)
        data = f.read()
    lines = data.split(b"\n")
    if start > 0:
        lines = lines[1:]
    rows: list[dict[str, Any]] = []
    for raw in lines:
        if not raw.strip():
            continue
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows, start == 0


def message(row: Mapping[str, Any]) -> Mapping[str, Any]:
    """A row's ``message``, or an empty mapping when it has none."""
    found = row.get("message")
    return found if isinstance(found, Mapping) else {}


def blocks(row: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The content blocks of a row's message.

    Args:
        row: A transcript row.

    Returns:
        The blocks that are mappings, or none when the content is not a list.
    """
    content = message(row).get("content")
    return [b for b in content if isinstance(b, Mapping)] if isinstance(content, list) else []


def _last_turn(rows: list[dict[str, Any]], skip_prompt_id: str | None) -> tuple[str | None, int]:
    """The last ``promptId`` in the rows other than ``skip_prompt_id``, and its first row's index."""
    turn = next(
        (
            r["promptId"]
            for r in reversed(rows)
            if isinstance(r.get("promptId"), str) and r["promptId"] and r["promptId"] != skip_prompt_id
        ),
        None,
    )
    if turn is None:
        return None, 0
    return turn, next(i for i, r in enumerate(rows) if r.get("promptId") == turn)


def _dismissals(rows: list[dict[str, Any]], turn: str, first: int) -> list[Dismissal]:
    # Every call in the read, not the window's alone: a read that reached its cap can start the
    # window at the rejection, after its call. A call's id is unique, so this matches nothing else.
    calls = {
        b.get("id"): b
        for r in rows
        if r.get("type") == "assistant"
        for b in blocks(r)
        if b.get("type") == "tool_use" and b.get("name") == QUESTION_TOOL
    }
    found: list[Dismissal] = []
    for r in rows[first:]:
        if r.get("type") != "user" or r.get("promptId") != turn or r.get("toolDenialKind") != USER_REJECTED:
            continue
        for b in blocks(r):
            call = calls.get(b.get("tool_use_id"))
            if b.get("type") != "tool_result" or b.get("is_error") is not True or call is None:
                continue
            tool_input = call.get("input")
            stamp = r.get("timestamp")
            found.append(
                Dismissal(
                    str(b["tool_use_id"]),
                    dict(tool_input) if isinstance(tool_input, Mapping) else {},
                    stamp if isinstance(stamp, str) and stamp else None,
                )
            )
    return found


def dismissed_questions(path: Path, skip_prompt_id: str | None = None) -> list[Dismissal]:
    """The question calls the user dismissed in the turn that just ended, oldest first.

    The read starts at :data:`TURN_TAIL_START_BYTES` from the end and grows, up to
    :data:`TURN_TAIL_CAP_BYTES`, until it holds a row of an earlier turn before the turn's first row
    (its assistant rows carry no ``promptId``, so only another turn's row bounds it), or the file's
    start. A turn longer than the cap is read from the cap on: a call it cuts off is not found.

    Args:
        path: The session's transcript.
        skip_prompt_id: The prompt id the hook payload names: a turn not yet ended, never read.

    Returns:
        One :class:`Dismissal` per rejected question call of the turn.

    Raises:
        OSError: When the transcript cannot be read.
    """
    nbytes = TURN_TAIL_START_BYTES
    while True:
        rows, whole = read_tail(path, nbytes)
        turn, first = _last_turn(rows, skip_prompt_id)
        bounded = whole or (
            turn is not None
            and any(isinstance(r.get("promptId"), str) and r["promptId"] != turn for r in rows[:first])
        )
        if not bounded and nbytes < TURN_TAIL_CAP_BYTES:
            nbytes = min(nbytes * 4, TURN_TAIL_CAP_BYTES)
            continue
        return [] if turn is None else _dismissals(rows, turn, first)


def _written_after(row: Mapping[str, Any], after: datetime) -> bool:
    # Imported here: this module is read by hooks that never load the journal's readers.
    from lib.workflow_state.owed_gates import _parse

    written = _parse(row.get("timestamp"))
    return written is not None and written > after


def last_hand_back(path: Path, after: datetime | None = None) -> str | None:
    """The report of the last ``SubagentHandback`` call near a transcript's end.

    One read of :data:`TURN_TAIL_START_BYTES` is enough: the call is among the last
    rows of the subagent's run, and on disk before its stop fires.

    Args:
        path: The subagent's own transcript.
        after: Take only a call written after this time, so that a resumed subagent's
            earlier report is not read again; a row whose time cannot be read is not
            taken. ``None`` takes the last call whenever it was written.

    Returns:
        The call's ``message``, ``""`` when it holds no string, or ``None`` when the
        read holds no such call.

    Raises:
        OSError: When the transcript cannot be read.
    """
    rows, _ = read_tail(path, TURN_TAIL_START_BYTES)
    for row in reversed(rows):
        if row.get("type") != "assistant":
            continue
        if after is not None and not _written_after(row, after):
            continue
        for block in reversed(blocks(row)):
            if block.get("type") == "tool_use" and block.get("name") == HAND_BACK_TOOL:
                call_input = block.get("input")
                if not isinstance(call_input, Mapping):
                    return ""
                text = call_input.get("message")
                return text if isinstance(text, str) else ""
    return None


def subagent_metas(folder: Path) -> dict[str, dict[str, Any]]:
    """What the runtime noted of each subagent a session dispatched.

    Args:
        folder: The session's ``subagents`` folder, where the transcripts of its
            subagents lie, each beside the subagent's meta file.

    Returns:
        Each readable ``agent-<id>.meta.json``, by agent id: ``agentType``,
        ``description`` and, for a named dispatch, ``name``. Empty when the folder
        is not there.
    """
    metas = {}
    for path in folder.glob("agent-*.meta.json"):
        try:
            meta = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(meta, dict):
            metas[path.name[len("agent-") : -len(".meta.json")]] = meta
    return metas


def _is_demand(row: Mapping[str, Any]) -> bool:
    content = message(row).get("content")
    return (
        row.get("type") == "user"
        and row.get("isMeta") is True
        and isinstance(content, str)
        and content.startswith(HAND_BACK_DEMAND)
    )


def _demand_follows(rows: list[dict[str, Any]], text: str) -> bool:
    demanded = False
    for row in reversed(rows):
        if row.get("type") == "assistant":
            return demanded and any(
                str(block.get("text")).strip() == text.strip() for block in blocks(row)
            )
        demanded = demanded or _is_demand(row)
    return False


def hand_back_demanded(path: Path, text: str, wait_s: float) -> bool:
    """Whether the runtime sends a subagent back that has just stopped on ``text``.

    Only a demand right after that text counts. An older one was answered, and the
    stop at hand may be the subagent's last, even while its own rows are not on disk
    yet. The runtime writes a row to disk about a tenth of a second after its time
    stamp, so the file is read again until ``wait_s`` has passed.

    Args:
        path: The subagent's own transcript.
        text: The stop's ``last_assistant_message``.
        wait_s: How long to wait for the row to land.

    Returns:
        True when a demand to call ``SubagentHandback`` follows the text; False when
        none landed in time or the transcript cannot be read.
    """
    deadline = time.monotonic() + wait_s
    while True:
        try:
            rows, _ = read_tail(path, TURN_TAIL_START_BYTES)
        except OSError:
            return False
        if _demand_follows(rows, text):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(_POLL_S)
