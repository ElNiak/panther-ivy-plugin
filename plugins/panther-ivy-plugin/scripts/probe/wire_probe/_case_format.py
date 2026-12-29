"""The grammar of a Probe case file: the names its loading, its recording and its judge share.

A case's ``messages`` may hold a directive the harness performs instead of sending it, and its
``expect`` block holds checks and turn entries whose items the judge reads. These names are the
vocabulary of that file, so they live in one place that every reader of a case imports.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

#: The message-line prefix that pauses the run between turns for the seconds that follow it.
SLEEP_DIRECTIVE = "SLEEP:"

#: The message line that arms a case's seeds between turns instead of sending anything.
ARM_DIRECTIVE = "ARM"

#: The message-line prefix that SIGKILLs this session's own server of one mode between turns.
KILL_DIRECTIVE = "KILL:"
KILL_MODES = ("mcp", "lsp")


def is_directive(line: str) -> bool:
    """Return whether a message line is one the harness performs itself and never sends.

    Args:
        line: One entry of a case's ``messages``.

    Returns:
        True for a ``SLEEP:``, ``ARM`` or ``KILL:`` line.
    """
    return line.startswith((SLEEP_DIRECTIVE, KILL_DIRECTIVE)) or line == ARM_DIRECTIVE


#: The ``kind`` of the recording error an operator's Ctrl-C leaves in a Probe record.
INTERRUPTED_BY_THE_OPERATOR = "interrupted by the operator"


def recording_error_text(error: Mapping[str, Any]) -> str:
    """Name a Probe record's ``recording_error`` as the recording and the judge both say it.

    Args:
        error: The record's ``recording_error``: its ``kind``, ``text``, ``message`` (the number
            of the case line it happened at, or ``None``) and ``line`` (that line).

    Returns:
        ``<directive or kind> at message N: <text>``: the line itself when it is a directive
        (``KILL:mcp``), else the error's kind, and no ``at message N`` outside a case line.
    """
    line, number = error.get("line"), error.get("message")
    what = line if isinstance(line, str) and is_directive(line) else error.get("kind")
    where = f" at message {number}" if number is not None else ""
    return f"{what}{where}: {error.get('text')}"


#: The keys of a turn entry, or of one of its ``any_of`` branches, that hold items read in that
#: message's turn. ``hook_says`` and ``hook_lacks`` read what the turn's hooks told the user
#: (Workflow Navigation Landing 39), as ``says`` and ``lacks`` read what the session wrote.
#: ``block`` reads the block the loop closes a turn with, against the turns before it.
TURN_ITEM_KEYS = ("says", "lacks", "calls", "transitions", "hook_says", "hook_lacks", "block")

#: The turn items whose entries are a ``regex`` or a ``contains``.
TEXT_ITEM_KEYS = ("says", "lacks", "hook_says", "hook_lacks")

#: What a ``block`` item checks, named by its ``check``, its one key. ``was_row``: a ``Was`` row is
#: present exactly when the turn's state row differs from the last one an earlier turn showed,
#: and then it names that earlier state. ``state_row``: the turn's state row names the workflow
#: and the phase of the turn's last terminal-state line.
BLOCK_CHECKS = ("was_row", "state_row")

#: The block's rows and the terminal-state line, as ``skills/ivy/SKILL.md`` § The block and the
#: journaling contract's terminal-state format write them. Only the full state row names a state;
#: the cold form, which names the protocol and ``idle`` alone, names no workflow, specialist or
#: phase. The loop's own prefix is spelt here only as a pattern: no hook or script source holds
#: it written out (``tests/test_turn_block.py``).
STATE_ROW = re.compile(
    r"^\[ivy\] [^\s*]+\*? · (?P<workflow>[a-z]+)/(?P<specialist>[a-z][a-z-]*) · phase (?P<phase>\d+)$", re.MULTILINE
)
WAS_LINE = re.compile(r"^Was\b.*$", re.MULTILINE)
WAS_ROW = re.compile(r"Was\s+(?P<workflow>[a-z]+) · (?P<specialist>[a-z][a-z-]*) · phase (?P<phase>\d+)")
TERMINAL_LINE = re.compile(r"^\[ivy-(?P<workflow>[a-z]+)\] Phase (?P<phase>\d+)\b.*$", re.MULTILINE)

#: The keys an ``any_of`` branch may hold besides its turn items: checks of the whole run, judged
#: as at ``expect`` level, which only the branch the turn took has to hold.
RUN_WIDE_KEYS = ("files", "tool_results")

#: The ``expect`` keys that hold checks. A case scored by its checks needs one of them.
CHECK_KEYS = ("files", "obs", "journal", "deny", "turns", "tool_results")

#: The keys a case file may carry, each one the harness reads (``_case.py``, ``_judge.py``,
#: ``wire-probe.py``). Any other key, the run's own included, makes the case VOID: it would run a
#: case other than the one written. ``description`` is the one free-text key. ``answer_questions``
#: (``_record.py``) puts a question host on a driven case's session, and ``message_wait_s``
#: (``_record.py``) is how long each of its sent lines waits for its turn's result.
CASE_KEYS = (
    "description",
    "prompt",
    "messages",
    "tokens",
    "expect",
    "allowed_tools",
    "max_turns",
    "cwd",
    "env",
    "setup",
    "seed",
    "arm",
    "settings",
    "teardown",
    "answer_questions",
    "message_wait_s",
)

#: The keys each checked block may carry, read by the same three files. ``seed.fork`` is read as
#: ``(seed or {}).get("fork", True)``. ``env`` (an environment map) and ``settings`` (a Claude Code
#: settings document passed through) are not checked.
BLOCK_KEYS = {
    "expect": ("event", "hook", "delivery", "scored_by", "ready", *CHECK_KEYS),
    "setup": ("scratch_files", "copy_tree", "manifest_keys"),
    "seed": ("prompt", "fork"),
    "arm": ("files", "executable"),
}


def turn_items(holder: dict) -> list[tuple[str, dict]]:
    """Return ``(key, item)`` for every item a turn entry or a branch holds, in key order."""
    return [(key, item) for key in TURN_ITEM_KEYS for item in holder.get(key) or []]


def run_wide_items(branch: dict) -> list[tuple[str, dict]]:
    """Return ``(key, item)`` for every check of the whole run an ``any_of`` branch holds, in key order."""
    return [(key, item) for key in RUN_WIDE_KEYS for item in branch.get(key) or []]


def compiles(pattern: object) -> str | None:
    """Return why ``pattern`` is not a usable regex, or ``None`` when it is."""
    if not isinstance(pattern, str):
        return f"{pattern!r} is not a string"
    try:
        re.compile(pattern)
    except re.error as exc:
        return f"{pattern!r} does not compile ({exc})"
    return None
