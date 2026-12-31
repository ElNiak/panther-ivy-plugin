"""Group the rows of a hook record by the agent each one names.

Every row of the outcome record and of the ledger carries ``agent_id`` and
``agent_type`` as the hook's input carried them, each empty when it carried
none; a row written before rows named their agent carries neither key. The two
readers group by those keys, filter on them, and print one line counting each
group. This module is the one owner of the groups' words, so the two reports
cannot drift apart.

The groups:

* ``main thread`` -- an empty id on any event but ``Notification``. A tool
  event inside a subagent carries the subagent's id, so an empty one is the
  main thread's; the session's own events never fire inside a subagent.
* ``no agent named (Notification)`` -- a ``Notification`` row. Its input names
  no agent even when a subagent drew it, so its empty id says nothing.
* the type as written -- a subagent whose input named its type. A named
  agent's type is its label.
* ``no type given`` -- a subagent whose input named no type, with
  `` (stop only)`` when its every row is a ``SubagentStop``: an agent seen only
  at its stop.
* ``not recorded (written before rows named their agent)`` -- a row with no
  ``agent_id`` key. It is never counted as the main thread's.

Values are compared as written and never resolved: nothing here maps a label
to the type it was dispatched as.
"""

from __future__ import annotations

import collections
from collections.abc import Iterable

MAIN_THREAD = "main thread"
NOTIFICATION = "no agent named (Notification)"
NO_TYPE = "no type given"
STOP_ONLY = " (stop only)"
NOT_RECORDED = "not recorded (written before rows named their agent)"

_LEAD = (MAIN_THREAD, NOTIFICATION)
_TAIL = (NO_TYPE, NO_TYPE + STOP_ONLY, NOT_RECORDED)


def _text(row: dict, key: str) -> str:
    value = row.get(key)
    return value if isinstance(value, str) else ""


def stop_only_ids(rows: Iterable[dict]) -> frozenset[str]:
    """Name the agents seen only at their stop.

    Args:
        rows: Every row of one record.

    Returns:
        The ids whose every row is a ``SubagentStop`` naming no type.
    """
    seen: set[str] = set()
    elsewhere: set[str] = set()
    for row in rows:
        agent_id = _text(row, "agent_id")
        if not agent_id:
            continue
        seen.add(agent_id)
        if row.get("event") != "SubagentStop" or _text(row, "agent_type"):
            elsewhere.add(agent_id)
    return frozenset(seen - elsewhere)


def group_of(row: dict, stop_only: frozenset[str]) -> str:
    """Name the group a row is counted in.

    Args:
        row: One row of a record.
        stop_only: ``stop_only_ids`` of the whole record.

    Returns:
        The group's label, as the per-agent line prints it.
    """
    if "agent_id" not in row:
        return NOT_RECORDED
    agent_id = _text(row, "agent_id")
    if not agent_id:
        return NOTIFICATION if row.get("event") == "Notification" else MAIN_THREAD
    agent_type = _text(row, "agent_type")
    if agent_type:
        return agent_type
    return NO_TYPE + STOP_ONLY if agent_id in stop_only else NO_TYPE


def selects(row: dict, value: str, stop_only: frozenset[str]) -> bool:
    """Say whether ``--agent value`` keeps a row.

    Args:
        row: One row of a record.
        value: What the filter was given: an agent's id, its type, or a
            group's label.
        stop_only: ``stop_only_ids`` of the whole record.

    Returns:
        True when the row's id or its type equals ``value``, or the label of
        the group it is counted in does.
    """
    if value and value in (_text(row, "agent_id"), _text(row, "agent_type")):
        return True
    return group_of(row, stop_only) == value


def agent_line(rows: Iterable[dict], stop_only: frozenset[str]) -> str:
    """Count rows per group, in one line.

    The main thread comes first and the Notification group after it, then each
    type by its count (a tie in the order first seen), then the agents that
    named no type, and the rows that predate the field last. A subagent's
    group says how many agents it holds. A group with no row is left out.

    Args:
        rows: The rows to count -- a run's start row, or an injection.
        stop_only: ``stop_only_ids`` of the whole record.

    Returns:
        ``"agents: <group> <n> · ..."``, or ``""`` when there is no row.
    """
    counts: collections.Counter[str] = collections.Counter()
    agents: dict[str, set[str]] = collections.defaultdict(set)
    for row in rows:
        group = group_of(row, stop_only)
        counts[group] += 1
        agent_id = _text(row, "agent_id")
        if agent_id:
            agents[group].add(agent_id)
    if not counts:
        return ""
    types = [g for g in counts if g not in _LEAD and g not in _TAIL]
    types.sort(key=lambda g: -counts[g])
    order = (
        [g for g in _LEAD if g in counts] + types + [g for g in _TAIL if g in counts]
    )

    def entry(group: str) -> str:
        if group not in agents:
            return f"{group} {counts[group]}"
        k = len(agents[group])
        return f"{group} {counts[group]} ({k} agent{'' if k == 1 else 's'})"

    return "agents: " + " · ".join(entry(g) for g in order)
