#!/usr/bin/env python3
"""PostToolUse hook: at the clear, name the ticket claims this session still holds.

Triggered for ``tool_name`` matching ``mcp__.*ivy_workflow_state``, and acts
only on ``action="clear"`` -- every clear, whatever the engine answered: the
clear is a workflow's terminal step, and the turn is ending either way.

A claim never expires: it ends only at the ticket's close or an explicit
release. A session that leaves work unfinished releases its claim with a note
saying what landed and what is left; one that finishes it closes the ticket. So
at the clear the hook lists every ticket this session still holds, in every
home (``lib/workflow_state/held_claims.py``), with the two calls that settle
it, in ``additionalContext``, so the model can release or close each before its
turn ends. When the clear runs inside a specialist, the text reaches that
specialist, which can still act on it; its payload carries the session's id.

The clear is never refused for it, and the hook writes nothing: it reads ticket
files and reports. A claim whose holder the stamp has not filled is not this
session's; such claims are counted on the line, and a home whose tickets folder
cannot be listed is named there with its remedy, so an empty answer is not read as
"none held".

A separate script rather than a branch in a hook sharing the matcher: hooks on
one event run in parallel, and one hook per effect is what lets the outcome
record say which one ran (``.claude/rules/postuse-hook-ordering.md``). Never
fails the tool call; every exit path emits a line.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (  # noqa: E402
    emit_hook_output,
    emit_noop,
    read_stdin,
    run_hook_main,
)
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.workflow_state.held_claims import HeldClaims, held_claims  # noqa: E402

_MARKER = "[ivy-claims]"
_CITED_ON_DONE = ("question", "research")


def _quiet_clauses(found: HeldClaims) -> str:
    """What qualifies the answer: unstamped, unreadable, unlisted, unfinished."""
    clauses = []
    if found.unstamped:
        clauses.append(
            f"{found.unstamped} claim(s) with no recorded holder not judged"
        )
    if found.unreadable:
        clauses.append(f"{found.unreadable} ticket file(s) unreadable")
    if found.unlisted:
        # Imported here, so that a clear whose folders were all listed does not wait for it.
        from lib.workflow_state.record_writer import listing_remedy
    for home, error in found.unlisted.items():
        remedy = listing_remedy(error).rstrip(".")
        clauses.append(
            f"tickets folder of {home} not listed ({type(error).__name__}: {error}), "
            f"no claim there was judged{remedy}"
        )
    if not found.finished:
        clauses.append("the scan stopped at its time budget")
    return "".join(f"; {c}" for c in clauses)


def _instructions(found: HeldClaims) -> str:
    """The model's text: each held ticket, then the calls that settle it."""
    first = found.held[0]
    lines = [
        f"{_MARKER} The workflow was just cleared, and this session still holds "
        f"{len(found.held)} ticket claim(s). A claim never expires, so settle each "
        "one before this turn ends:",
    ]
    for claim in found.held:
        title = f": {claim.title}" if claim.title else ""
        lines.append(
            f"- {claim.token} ({claim.kind}, claimed at {claim.claimed_at}){title}"
            f' [protocol="{claim.home}", "ticket_id": "{claim.ticket_id}"]'
        )
    lines += [
        "If its work is unfinished, release it with a note saying what landed and "
        "what is left (a release with no note is refused):",
        f'  ivy_workflow_state(action="record", act="release", protocol="{first.home}", '
        f'state={{"ticket_id": "{first.ticket_id}", "note": "<what landed; what is left>"}})',
        'If it is finished, or will not be done, close it with "word" set to "done", '
        '"out of scope" or "abandoned":',
        f'  ivy_workflow_state(action="record", act="close", protocol="{first.home}", '
        f'state={{"ticket_id": "{first.ticket_id}", "word": "done", '
        '"cites": [<what settled it>], "detail": "<one line>"})',
        "Use each ticket's own home as `protocol` and its own id. A done close of a "
        f"{' or '.join(_CITED_ON_DONE)} ticket must cite what settled it (the "
        'determination id, or the findings path) in "cites"; a work ticket may cite '
        "its evidence. The clear stands whatever you decide.",
    ]
    return "\n".join(lines)


def main() -> int:
    payload = read_stdin()
    tool_input = payload.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        tool_input = {}
    action = tool_input.get("action")
    if action != "clear":
        emit_noop(
            "PostToolUse", f"action={action!r}; held claims are named only at a clear"
        )
        return 0

    session_id = payload_session_id(payload)
    if session_id is None:
        emit_noop(
            "PostToolUse",
            "the hook input names no session — no held claims named",
        )
        return 0

    found = held_claims(session_id)
    if found is None:
        emit_noop(
            "PostToolUse",
            "no protocol-testing/ directory under the workspace root; "
            "no held claims named",
        )
        return 0

    quiet = _quiet_clauses(found)
    if not found.held:
        emit_noop("PostToolUse", f"this session holds no ticket claim{quiet}")
        return 0

    tokens = ", ".join(claim.token for claim in found.held)
    emit_hook_output(
        "PostToolUse",
        system_message=(
            f"{_MARKER} this session still holds {len(found.held)} ticket claim(s): "
            f"{tokens}; release or close each before the turn ends{quiet}"
        ),
        additional_context=_instructions(found),
    )
    return 0


if __name__ == "__main__":
    run_hook_main("PostToolUse", main)
