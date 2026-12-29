"""What the plugin's specialist agent files declare, read as data.

A specialist is an ``agents/ivy-*-agent.md`` file. Its frontmatter names the
tools it may call, the tools it is denied and the skills loaded into it at its
start. One of those skills is its own procedure, whose name ends in ``-ops``.
"""

from __future__ import annotations

from pathlib import Path
from typing import NamedTuple

import yaml

from tests._parity import PLUGIN_ROOT

AGENTS = PLUGIN_ROOT / "agents"
SKILLS = PLUGIN_ROOT / "skills"
#: What Claude Code puts before the name of a tool of the ivy-tools server.
IVY_TOOLS_PREFIX = "mcp__plugin_panther-ivy-plugin_ivy-tools__"


class Specialist(NamedTuple):
    """One specialist's frontmatter.

    Attributes:
        name: The agent file's name without its suffix.
        tools: The tools it may call, each ivy-tools name without its prefix.
        denied: The tools it is denied.
        skills: The skills loaded at its start, in the file's order.
        memory: The scope of its own memory directory, or None without one.
        background: Whether it runs in the background, beside the conversation.
    """

    name: str
    tools: frozenset[str]
    denied: frozenset[str]
    skills: tuple[str, ...]
    memory: str | None
    background: bool

    @property
    def procedure(self) -> str:
        """The one preloaded skill that is this specialist's own procedure."""
        own = [skill for skill in self.skills if skill.endswith("-ops")]
        assert len(own) == 1, f"{self.name} must preload exactly one procedure, not {own}"
        return own[0]


def split_frontmatter(path: Path) -> tuple[dict, str]:
    """Split a Markdown file into its frontmatter and the text after it.

    Args:
        path: A file that starts with a ``---`` line.

    Returns:
        The frontmatter as a mapping, and the body.
    """
    opening, front, body = path.read_text(encoding="utf-8").split("---\n", 2)
    assert opening == "", f"{path.name} does not start with frontmatter"
    return yaml.safe_load(front), body


def _names(front: dict, key: str) -> tuple[str, ...]:
    listed = front.get(key, [])
    assert isinstance(listed, list), f"`{key}:` is not a list: {listed!r}"
    return tuple(listed)


def specialists() -> dict[str, Specialist]:
    """Read every specialist's agent file.

    Returns:
        One record per ``agents/ivy-*-agent.md`` file, by agent name.
    """
    found = {}
    for path in sorted(AGENTS.glob("ivy-*-agent.md")):
        front, _ = split_frontmatter(path)
        found[path.stem] = Specialist(
            name=path.stem,
            tools=frozenset(
                tool.removeprefix(IVY_TOOLS_PREFIX) for tool in _names(front, "tools")
            ),
            denied=frozenset(_names(front, "disallowedTools")),
            skills=_names(front, "skills"),
            memory=front.get("memory"),
            background=front.get("background", False),
        )
    return found
