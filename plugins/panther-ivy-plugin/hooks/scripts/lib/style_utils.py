#!/usr/bin/env python3
"""Shared utilities for the workflow-aware output style system.

Loads workflow overlay files from the ``styles/`` directory under the
plugin root and composes the overlay document for injection via hooks.
Base formatting conventions are handled by output styles at the session
level.
"""

import os
import re
from pathlib import Path


def load_style_file(plugin_root: str, relative_path: str) -> str | None:
    """Load a style file from ``{plugin_root}/styles/{relative_path}``.

    Returns the file content as a string, or None if the file does not exist.
    """
    path = Path(plugin_root) / "styles" / relative_path
    if not path.is_file():
        return None
    return path.read_text()


def compose_style(
    plugin_root: str,
    workflow: str | None,
    active_agent: str | None = None,
) -> str:
    """Compose the workflow overlay with the active specialist's section marked.

    The session-wide base is the Ivy Guided output style; this returns only the
    per-workflow overlay composed on top of it, and only while a workflow is
    active (style-composition map, ticket 04: one overlay per workflow, with a
    section per specialist). The section of the most recently dispatched
    specialist is marked, when the overlay has a section for that specialist,
    because the overlay composes at UserPromptSubmit, when no specialist is
    running and "active" can only mean the last one dispatched. With no
    workflow there is no overlay, and nothing is marked.

    Args:
        plugin_root: Path to the plugin root directory.
        workflow: Active workflow name (e.g., "refine"), or None.
        active_agent: Short name of the specialist most recently dispatched in
            this workflow (e.g., "ivy-builder-agent"), or None when none has
            been.

    Returns:
        Workflow overlay markdown, or empty string if no workflow is active or
        the workflow has no overlay.
    """
    if not workflow:
        return ""

    overlay = load_style_file(plugin_root, f"overlays/{workflow}.md")
    if not overlay:
        return ""

    if active_agent:
        overlay = _mark_active_specialist(overlay, active_agent)

    return overlay


def _mark_active_specialist(overlay: str, agent: str) -> str:
    """Mark ``### When <agent> returns`` with ``[ACTIVE SPECIALIST]``.

    Exact match on the agent's short name; an agent with no section in this
    overlay marks nothing, and the body alone applies.
    """
    pattern = re.compile(
        rf"^(###\s+When\s+{re.escape(agent)}\s+returns)\s*$",
        re.MULTILINE,
    )
    return pattern.sub(r"\1 [ACTIVE SPECIALIST]", overlay)


def resolve_plugin_root() -> str:
    """Resolve the plugin root directory.

    Uses CLAUDE_PLUGIN_ROOT when it is set and not blank. Otherwise it is the
    directory three above the one this module sits in (lib/ -> scripts/ ->
    hooks/ -> the plugin root), the one holding ``.claude-plugin/plugin.json``.
    """
    env_root = os.environ.get("CLAUDE_PLUGIN_ROOT", "").strip()
    if env_root:
        return env_root
    return str(Path(__file__).resolve().parents[3])
