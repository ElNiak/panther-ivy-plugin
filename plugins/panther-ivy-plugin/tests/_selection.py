"""Seed a session's workspace selection the way its MCP server keeps it.

A session's selection is ``workspace.json`` at the top level of its Session
folder, written by the session's own MCP server; the hooks only read it
(``lib.hook_utils.session_selection``). A test that needs a session to have
chosen a group writes that file here, under the session the hook's payload
names. A test that needs a session that never chose sets
``IVY_STARTING_WORKSPACE`` instead, with a ``.ivyworkspace`` defining the group.
"""

from __future__ import annotations

import json
import os
from pathlib import Path


def selection_path(root: Path, session_id: str, observability_dir: Path | None = None) -> Path:
    """Where a session's selection file is.

    Args:
        root: The workspace root, whose ``.observability`` holds the Session
            folders unless an ``IVY_OBSERVABILITY_DIR`` redirects them.
        session_id: The session the hook's payload names.
        observability_dir: The ``IVY_OBSERVABILITY_DIR`` the hook runs with;
            this process's own when omitted, as the hook inherits it.

    Returns:
        ``<Session folder>/workspace.json``.
    """
    if observability_dir is None:
        inherited = os.environ.get("IVY_OBSERVABILITY_DIR", "").strip()
        observability_dir = Path(inherited) if inherited else None
    base = observability_dir if observability_dir is not None else root / ".observability"
    return base / "sessions" / session_id / "workspace.json"


def write_selection(
    root: Path,
    session_id: str,
    group: str | None,
    *,
    layers: list[str] | None = None,
    set_by: str = "explicit",
    observability_dir: Path | None = None,
) -> Path:
    """Write a session's selection file, as its MCP server does on a set or a clear.

    Args:
        root: The workspace root.
        session_id: The session the hook's payload names.
        group: The selected group; None writes a cleared selection.
        layers: The group's layers; ``[group]`` when omitted.
        set_by: ``"explicit"``, ``"auto"`` or, with ``group=None``, ``"cleared"``.
        observability_dir: As for :func:`selection_path`.

    Returns:
        The file written.
    """
    if group is None:
        body = {"active_group": None, "active_layers": [], "set_by": "cleared"}
    else:
        body = {
            "active_group": group,
            "active_layers": layers if layers is not None else [group],
            "set_by": set_by,
        }
    body.update(version=1, active_tests=[], granularity="protocol" if group else "none")
    path = selection_path(root, session_id, observability_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body))
    return path
