#!/usr/bin/env python3
"""PostToolUse hook on the ``mcp__.*ivy_workspace`` matcher: surface workspace changes.

After every ``ivy_workspace(action=...)`` MCP call, read this session's
selection (``session_selection``: its own file in its Session folder, which
the session's MCP server has just written, else the starting workspace),
record it as the ``selection`` Session section of the session's statusline
file, and compare it with the value that write replaced. If they differ, emit
a T3 state-change banner so the user sees the new workspace inline. If they
match (set-with-same-target, get/list calls), no-op.

**The comparison is the write's own.** It runs inside the write's lock
(``skip_if``, the journal's check-and-append pattern): an unchanged selection
writes nothing and is a true ``[ivy-noop]``, and the banner's ``(was: …)`` is
the group the write replaced. A read before the write, outside the lock, could
be stale by the time the write landed.

**Only this session's selection is read and written.** The payload's session
names the file read and the file written; a peer session's switch changes
neither. A payload that names no session reads the starting workspace and has
no statusline file to write, and the banner says the selection was not
recorded.

The hook does not inspect the action field. Suppression of redundant
calls falls out of the comparison; ``clear`` is just a selection with no group
and renders ``(none)``. A write that did not land claims no change (there is no
``(was: …)`` to report), and one that replaced an unreadable file says so.

T3 template per ``output-style.md`` § "State-persistence message
templates": ``[ivy-workspace] active workspace: <new> (was: <prev>)``.

Always exits 0. Hook timeouts must never block user actions.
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
    session_selection,
)
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.hook_utils.workspace import STARTING_WORKSPACE  # noqa: E402
import lib.statusline_cache as statusline_cache  # noqa: E402

#: What a session with no ``selection`` section recorded has selected: no
#: group, never chosen. A first ``get`` in such a session changes nothing.
_NOTHING_RECORDED = {"group": "", "set_by": STARTING_WORKSPACE}


def main() -> None:
    hook_input = read_stdin()
    selection = session_selection(hook_input)
    new_group = selection.group
    new_value = {"group": new_group, "set_by": selection.set_by}

    outcome = statusline_cache.update_session_section_from_hook(
        payload_session_id(hook_input) or "",
        "selection",
        new_value,
        skip_if=lambda current: (current or _NOTHING_RECORDED) == new_value,
    )
    if outcome.reason == statusline_cache.UNCHANGED:
        emit_noop("PostToolUse", "workspace unchanged")
        return

    new_label = new_group or "(none)"
    if not outcome.written:
        emit_hook_output(
            "PostToolUse",
            system_message=(
                f"[ivy-workspace] active workspace: {new_label}; "
                f"selection not recorded ({outcome.reason})"
            ),
        )
        return

    prev_label = _cached_group(outcome.previous) or "(none)"
    emit_hook_output(
        "PostToolUse",
        system_message=(
            f"[ivy-workspace] active workspace: {new_label} "
            f"(was: {prev_label}){outcome.rebuild_clause}"
        ),
    )


def _cached_group(section: dict | None) -> str:
    """The group a cached ``selection`` section records, ``""`` when none."""
    return str((section or {}).get("group", "") or "")


if __name__ == "__main__":
    run_hook_main("PostToolUse", main)
