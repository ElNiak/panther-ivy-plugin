#!/usr/bin/env python3
"""PostToolUse hook: mark session activity on any panther-ivy MCP tool call, and heal ``mcp``.

It does two things on this one event. The first is the one it was written for:
confirm the tool_name matches the panther-ivy-plugin MCP namespace and touch
the per-session activity flag. Covers tools that the testing-tool matcher
(ivy_verify|ivy_compile|…) misses — specifically ivy_workspace,
ivy_workflow_state, and ivy_status — as well as any future panther-ivy MCP
tools added without updating other matchers.

The second came with Statusline Repair ticket 62 (plan-time ruling P1, user):
on an **ivy-tools** call it applies the heal of ``mcp`` (``lib/mcp_heal.py``,
ticket 45's R5). After this session's MCP server dies, Claude Code starts a new
one for the next ivy-tools call in a headless session (an interactive one waits
for the user's ``/mcp``); PreToolUse ``mcp/health.py`` runs before that
reconnect and records ``down``, so the bar read ``mcp:?`` over a healthy server
until some later call. This event fires only on a call that succeeded, on the
relaunched server, so it is where the first heal belongs; a relaunch that
failed fires PostToolUseFailure, where this hook is not registered. It was
"single responsibility, no other side effects" until 62: ``mcp/health.py``
could not carry the heal without changing (45's R6), and this hook was already
on the event.

No journal write.

The line it emits is a T1 citation naming the side-state slot, as
``mcp/plan-approved-watermark.py`` does: a slot has no caller-visible path
(the store resolves the session's folder and keeps the slot there),
so the slot name stands in for it. Until hook-review ticket 31 (2026-09-22)
the action path emitted an ``[ivy-noop]`` -- a hook that had just written
state calling itself a no-op -- and ``test_observability_write_discipline.py``
never saw the writer, because the lint matched the called name and not what
the import bound.

**The heal speaks only when it had a failure to judge** (62's P2). The line
gains one clause when the cached ``mcp`` read ``down`` or ``unknown``:
``; recorded mcp up (a server newer than the recorded down is alive) to
<path>`` when the write landed, else ``; mcp left down (<the check that
declined>)``. On any other cached value, on a Serena call, and on a payload
naming no session, the line reads as it did before 62.
"""

from __future__ import annotations

import sys

from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (  # noqa: E402
    emit_hook_output,
    emit_noop,
    mark_session_activity,
    read_stdin,
    run_hook_main,
)
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.mcp_heal import HEALABLE, heal_mcp_section  # noqa: E402
from lib.statusline_cache import UNCHANGED  # noqa: E402

_PREFIX = "mcp__plugin_panther-ivy-plugin_"
# The ivy-tools server's own tools. This hook's matcher takes Serena's too, and a Serena call
# says nothing about this session's MCP server, so it attempts no heal (ticket 62, P1).
_IVY_TOOLS_PREFIX = _PREFIX + "ivy-tools__"


def _heal_clause(data: dict, tool_name: str) -> str:
    """The clause the heal of ``mcp`` adds to this hook's line; ``""`` when it has nothing to say.

    The payload's session alone (hook-review tickets 44 and 46): a payload naming no session
    heals nothing, whatever ``IVY_SESSION_ID`` names.

    Args:
        data: The parsed hook payload.
        tool_name: The payload's tool name, already known to be this plugin's.

    Returns:
        ``""`` for a tool that is not ivy-tools', a payload naming no session, or a cached
        ``mcp`` that is neither ``down`` nor ``unknown``. Otherwise the clause, led by ``"; "``:
        what was recorded and where, or what was left and why.
    """
    session_id = payload_session_id(data)
    if session_id is None or not tool_name.startswith(_IVY_TOOLS_PREFIX):
        return ""
    heal = heal_mcp_section(session_id)
    if heal.was not in HEALABLE:
        return ""
    outcome = heal.write
    if outcome is None:
        return f"; mcp left {heal.was} ({heal.declined})"
    if outcome.written:
        return (
            f"; recorded mcp up (a server newer than the recorded {heal.was} is alive) "
            f"to {outcome.path}{outcome.rebuild_clause}"
        )
    if outcome.reason == UNCHANGED:
        # The section is no longer the record the heal read: a writer that judged a later
        # moment got there first, and its value stands.
        return f"; mcp left {heal.was} (it changed while the heal ran)"
    return f"; mcp up not recorded ({outcome.reason})"


def main() -> None:
    data = read_stdin()
    tool_name = data.get("tool_name", "")
    if not isinstance(tool_name, str) or not tool_name.startswith(_PREFIX):
        emit_noop("PostToolUse", f"non-panther-ivy-plugin MCP tool ({tool_name or 'unknown'})")
        return
    signal = f"mcp:{tool_name}"
    # The line reports what `mark_session_activity` says it did. It tested the
    # store's key until hook-review ticket 46, and that key came through the
    # ambient fallback (`IVY_SESSION_ID`, the workspace session file) -- so a
    # payload naming no session had a peer's flag touched and read
    # "recorded". The flag is the payload's session's now, or it is not
    # touched; a keyed write the store refused carries the store's warning.
    marked = mark_session_activity(signal)
    # The mark comes first: the heal can wait on `ps`, and a run killed at its
    # registration's timeout there would otherwise lose the mark as well.
    heal_clause = _heal_clause(data, tool_name)
    if not marked:
        why = (
            "the hook input names no session"
            if payload_session_id(data) is None
            else "side-state write failed"
        )
        emit_hook_output(
            "PostToolUse",
            system_message=(
                f"[ivy-activity] activity signal {signal} not recorded ({why}){heal_clause}"
            ),
        )
        return
    emit_hook_output(
        "PostToolUse",
        system_message=(
            f"[ivy-activity] recorded 1 activity signal ({signal}) "
            f"to side-state slot SESSION_ACTIVITY{heal_clause}"
        ),
    )


if __name__ == "__main__":
    run_hook_main("PostToolUse", main)
