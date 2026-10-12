#!/usr/bin/env python3
"""The heal of ``mcp``: a recorded ``down`` becomes ``up`` once a newer server of this session is alive.

Statusline Repair ticket 62, landing ticket 45's rulings R1 and R5. After this session's MCP server
dies, Claude Code starts a new one for the next ivy-tools call (a *relaunch*; ``CONTEXT.md``).
PreToolUse ``mcp/health.py`` runs before that reconnect, so it meets only the dead PID file,
unlinks it and records ``down``. The call then succeeds on the new server, and nothing wrote ``mcp``
again: the bar read ``mcp:?``, a live process beside a cached ``down``
(``scripts/statusline/segments/mcp.sh``), until some later ivy-tools call, and a session that made
none kept it.

**One rule for every heal writer** (R5), which is why it lives here and in no hook: the PostToolUse
heal (``mcp/activity.py``, ticket 62) and the turn-boundary heal (ticket 63) call
:func:`heal_mcp_section` and compose their own line from what it hands back.

    A cached ``down`` or ``unknown`` with no ``provisional`` marker becomes ``up`` only when a
    live PID file of this session was modified after the record's ``last_checked_at``.

"Modified after" is the proof that the live server started after the record was written, so the
record judged an earlier server. In the relaunch case it always holds, because the hook that wrote
``down`` ran before the reconnect (ticket 44's measurement).

What the rule never does: it unlinks nothing, it never reads or resets the breaker (31's R7), and
it never replaces ``starting`` or a provisional value. ``mcp/health.py`` does not change (R6).

**Why not in** ``lib/server_evidence.py``, beside ``lsp_section`` and ``model_section``: that
module reads and never rules or writes, and this rule reads the session file and writes it. It
takes its evidence from there (:func:`server_evidence.mcp_pids`) and its storage from
``lib/statusline_cache``.
"""
from __future__ import annotations

import os
from datetime import datetime
from typing import NamedTuple

from lib import server_evidence
from lib.statusline_cache import (
    PROVISIONAL,
    WriteOutcome,
    read_session_section_from_hook,
    update_session_section_from_hook,
)

#: The cached statuses a heal may replace (45's R5). ``starting`` is deliberately absent: the
#: startup wait owns it, and a server on its way up is not one the record judged dead.
HEALABLE = frozenset({"down", "unknown"})

# Why no live server was found, in the words the calling hook's line carries.
_NOT_ALIVE = {
    "dead": "every PID file of this session's names a dead process",
    "unknown": "this session's server process could not be checked",
    "none": "this session has no PID file",
}


class McpHeal(NamedTuple):
    """What one heal attempt met and did.

    Attributes:
        was: The cached ``mcp`` status the attempt met, or ``None`` when no section with a
            status was read. A caller that speaks only for a healable record tests
            ``was in HEALABLE``.
        declined: The check that declined, in words for the calling hook's line; ``None`` when
            the write was attempted.
        write: The locked write's outcome when one was attempted, else ``None``. It is handed
            back unread: the calling hook reads ``written``, ``reason`` and ``rebuild_clause``
            and says what happened on its own line (ticket 39's must-use check).
    """

    was: str | None
    declined: str | None
    write: WriteOutcome | None


def _recorded_at(section: dict[str, object]) -> float | None:
    """The section's ``last_checked_at`` as a POSIX timestamp, or ``None`` with no readable one.

    Every writer stamps in UTC with an offset (``statusline_cache.shared._now_iso``). A stamp
    without one would be read as local time, so it counts as unreadable.
    """
    stamp = section.get("last_checked_at")
    if not isinstance(stamp, str):
        return None
    try:
        moment = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    return moment.timestamp() if moment.tzinfo is not None else None


def heal_mcp_section(session_id: str) -> McpHeal:
    """Record ``mcp: up`` for this session when a server newer than its recorded failure is alive.

    The cached section is read first and without the lock, so the healthy path costs one file
    read and no ``ps``. ``ps`` (up to its 2 s guard per PID file) is spent only on a healable
    record, outside the lock. The write then re-checks under the lock that the section is still
    the record this attempt read, so a concurrent ``mcp/health.py`` write wins.

    Args:
        session_id: The payload's session id, never an ambient one. An unsafe id reads nothing.

    Returns:
        The :class:`McpHeal`: the status met, and either the check that declined or the write's
        unread outcome.
    """
    current = read_session_section_from_hook(session_id, "mcp")
    if current is None:
        return McpHeal(None, "no cached mcp of this session's", None)
    status = current.get("status")
    if not isinstance(status, str):
        return McpHeal(None, "cached mcp has no status", None)
    if status not in HEALABLE:
        return McpHeal(status, f"cached mcp is {status}", None)
    if current.get(PROVISIONAL) is True:
        return McpHeal(status, "its value is provisional", None)
    recorded_at = _recorded_at(current)
    if recorded_at is None:
        return McpHeal(status, "the record carries no readable last_checked_at", None)

    pids = server_evidence.mcp_pids(session_id)
    if pids.state != "alive":
        why = _NOT_ALIVE.get(pids.state, f"this session's PID files read {pids.state}")
        return McpHeal(status, why, None)
    try:
        started = os.path.getmtime(pids.alive[0])
    except OSError:
        started = None
    if started is None or started <= recorded_at:
        return McpHeal(status, "this session's live server is not newer than the record", None)

    stamp = current.get("last_checked_at")

    def changed(found: dict[str, object] | None) -> bool:
        """True, under the lock, unless the section is still the record this attempt read.

        Its status and its stamp name the record: every write re-stamps the section, so a
        section that still carries both is the one whose marker was tested above.
        """
        return not (
            isinstance(found, dict)
            and found.get("status") == status
            and found.get("last_checked_at") == stamp
        )

    return McpHeal(
        status,
        None,
        update_session_section_from_hook(session_id, "mcp", {"status": "up"}, skip_if=changed),
    )
