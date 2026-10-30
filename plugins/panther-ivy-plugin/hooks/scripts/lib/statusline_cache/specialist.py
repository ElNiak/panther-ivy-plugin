"""The ``specialist`` Session section: the specialist the status bar names, and which agents run.

The bar names the specialist dispatched last in this window and marks it while it runs, inside a
workflow or not, the meta agent included. The section is ``{"agent": <short name>, "running":
[{"id": <agent id>, "agent": <short name>}, ...]}`` in this session's statusline file
(``session.py``). How it changes:

- ``record/agent-dispatch.py`` writes ``agent`` at a specialist's dispatch (PreToolUse ``Agent``,
  the one event that carries the type a named call dispatched), adds the agent's id to ``running``
  at its SubagentStart, and removes that id at its SubagentStop. The stop is matched by the id
  alone, so a second stop of one agent, which Claude Code's hand-back reminder sends, finds nothing
  to remove. A dispatch the user refuses at the permission dialog never starts, so it is never
  marked running.
- ``agent`` is replaced only by the next dispatch, so it agrees with the dispatch line the
  transcript shows. A new launch of the session keeps it and empties ``running``: no agent of the
  launch that ended runs in this one (:func:`without_running`, applied by
  ``session.clear_previous_launch_sections``).
- The mark follows the named specialist; the other entries of ``running`` are counted, so a
  specialist still at work is never hidden behind the one named.

Every function here is pure: each takes the section's current value, of whatever shape a file held,
and returns the value to write, so the session file's locked write can apply it under its lock. A
value that is not the shape above reads as no section.
"""

# pyright: reportMissingTypeArgument=false
from __future__ import annotations

#: The Session section's name.
SECTION = "specialist"


def _agent(current: object) -> str:
    """The named specialist, or ``""`` when the value names none."""
    if isinstance(current, dict) and isinstance(current.get("agent"), str):
        return current["agent"]
    return ""


def _running(current: object) -> list[dict]:
    """The well-formed entries of ``running``, in order: each a dict with a string id and agent."""
    if not isinstance(current, dict) or not isinstance(current.get("running"), list):
        return []
    return [
        {"id": entry["id"], "agent": entry["agent"]}
        for entry in current["running"]
        if isinstance(entry, dict)
        and isinstance(entry.get("id"), str)
        and isinstance(entry.get("agent"), str)
    ]


def dispatched(current: object, agent: str) -> dict:
    """The section after ``agent`` was dispatched: it is named, and what runs is kept.

    Args:
        current: The section's value as the file holds it, of any shape.
        agent: The dispatched specialist's short name.

    Returns:
        The section to write.
    """
    return {"agent": agent, "running": _running(current)}


def started(current: object, agent_id: str, agent: str) -> dict:
    """The section after the agent ``agent_id`` started: it joins ``running`` once.

    Args:
        current: The section's value as the file holds it, of any shape.
        agent_id: The started agent's id, as its SubagentStart carries it.
        agent: The started specialist's short name.

    Returns:
        The section to write; the name is the one already there, or ``""``.
    """
    running = _running(current)
    if all(entry["id"] != agent_id for entry in running):
        running.append({"id": agent_id, "agent": agent})
    return {"agent": _agent(current), "running": running}


def stopped(current: object, agent_id: str) -> dict:
    """The section after the agent ``agent_id`` stopped: it leaves ``running``; the name stays.

    Args:
        current: The section's value as the file holds it, of any shape.
        agent_id: The stopped agent's id, as its SubagentStop carries it.

    Returns:
        The section to write.
    """
    return {
        "agent": _agent(current),
        "running": [entry for entry in _running(current) if entry["id"] != agent_id],
    }


def is_running(current: object, agent_id: str) -> bool:
    """Whether ``running`` holds the agent ``agent_id``.

    Args:
        current: The section's value as the file holds it, of any shape.
        agent_id: An agent's id.

    Returns:
        True when an entry of ``running`` carries that id.
    """
    return any(entry["id"] == agent_id for entry in _running(current))


def without_running(current: object) -> object:
    """The section a new launch keeps: the name, and nothing running.

    Args:
        current: The section's value as the file holds it, of any shape.

    Returns:
        ``{"agent": <the name>, "running": []}``; a value that is not a dict, or that has
        nothing running, is returned as it is, so the launch's reset leaves it alone.
    """
    if not isinstance(current, dict) or not _running(current):
        return current
    return {"agent": _agent(current), "running": []}


def describe(current: object) -> str:
    """The section in words, for a hook's line: ``<agent>``, `` running`` while it runs, `` +N``.

    ``N`` counts the entries of ``running`` besides one of the named specialist's, as the bar
    does.

    Args:
        current: The section's value as the file holds it, of any shape.

    Returns:
        For example ``ivy-refiner-agent running +1``; ``<none>`` stands for a section that
        names no specialist.
    """
    agent = _agent(current)
    running = _running(current)
    marked = bool(agent) and any(entry["agent"] == agent for entry in running)
    others = len(running) - (1 if marked else 0)
    text = agent or "<none>"
    if marked:
        text += " running"
    if others:
        text += f" +{others}"
    return text
