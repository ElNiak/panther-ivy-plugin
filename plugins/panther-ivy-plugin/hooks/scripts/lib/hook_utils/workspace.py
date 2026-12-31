#!/usr/bin/env python3
"""A session's workspace selection, observability log-dir resolution, and plugin-root helpers.

The workspace root itself is resolved by :mod:`lib.workspace_root`.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from lib.brought_links import brought_link_out
from lib.plugin_option import plugin_string
from lib.private_files import is_planted
from lib.workspace_root import launcher_workspace_root, load_ivyworkspace

from .session import claude_config_dir, payload_session_id


_PROJECT_DIR_ENV = "CLAUDE_PROJECT_DIR"

# The directory this process's workspace-root walk starts from, once
# ``declare_session_end`` has named one. Process state on purpose: every record
# path is resolved inside the side-state store, which no hook script can hand
# a start to, and a hook is one process, so a declaration ends with the run
# that made it.
_declared_start: str | None = None


def declare_session_end(environ: Mapping[str, str] | None = None) -> None:
    """Start this process's workspace-root walk at the session's project directory.

    Claude Code's worktree exit dialog returns the process to the directory
    the session was launched from before it runs the SessionEnd hooks. At
    that one event the working directory, and the payload's ``cwd`` with it,
    can therefore name another checkout than the one the session worked in,
    while ``CLAUDE_PROJECT_DIR`` still names the session's project. A
    SessionEnd hook that walks up from the working directory files the
    session's last rows and its summary in the other checkout's record and
    leaves the session's statusline file behind.

    ``run_hook_main`` calls this for a SessionEnd run before it writes
    anything, so the rows of one run all land in one record. No other event
    declares: a session keeps filing where it works.

    Args:
        environ: Environment mapping to consult. Defaults to ``os.environ``.
            An unset or blank ``CLAUDE_PROJECT_DIR`` declares nothing, and
            the walk keeps starting at the working directory.
    """
    global _declared_start
    env = os.environ if environ is None else environ
    _declared_start = env.get(_PROJECT_DIR_ENV, "").strip() or None


def session_root(
    environ: Mapping[str, str] | None = None,
) -> tuple[Path | None, str]:
    """Resolve the workspace root this hook process acts on, and name its start.

    Undeclared, this is :func:`lib.workspace_root.launcher_workspace_root`
    walking up from the working directory. After :func:`declare_session_end`
    the walk starts at the declared project directory and nowhere else: when
    no ancestor of it carries a workspace marker there is no root, and the
    working directory is not asked instead, because at SessionEnd it may name
    a checkout the session never worked in. A project directory that no
    longer exists is walked through its ancestors like any other path.

    The resolver's own ``IVY_WORKSPACE_ROOT`` override still wins over either
    start; a live hook never receives it.

    Args:
        environ: Environment mapping handed to the resolver. Defaults to
            ``os.environ``.

    Returns:
        ``(root, source)``. ``source`` is ``"CLAUDE_PROJECT_DIR"`` when the
        walk started at a declared project directory and ``"cwd"`` otherwise.
        ``root`` is ``None`` when the walk found no workspace, or when the
        declared directory is not a path the resolver can walk.
    """
    env = os.environ if environ is None else environ
    if _declared_start is None:
        return launcher_workspace_root(environ=env), "cwd"
    try:
        return launcher_workspace_root(_declared_start, env), _PROJECT_DIR_ENV
    except (OSError, RuntimeError, ValueError):
        return None, _PROJECT_DIR_ENV


#: Which level of :func:`resolve_log_dir_with_source`'s priority gave a folder.
LOG_DIR_FROM_OVERRIDE = "IVY_OBSERVABILITY_DIR"
LOG_DIR_FROM_WORKSPACE = "workspace root"
LOG_DIR_FROM_TEMPDIR = "tempdir"

#: Where a workspace keeps its Session folders.
_WORKSPACE_SESSIONS = os.path.join(".observability", "sessions")


def _temporary_records_root(environ: Mapping[str, str]) -> Path:
    """The folder of the last level, made or not."""
    folder = Path(tempfile.gettempdir(), f"ivy-observability-{os.getuid()}")
    if is_planted(folder):
        return claude_config_dir(environ) / "panther-ivy-plugin" / "observability"
    return folder


def workspace_sessions_root(workspace: Path) -> Path:
    """The folder that holds the Session folders of a workspace, without the override.

    Args:
        workspace: The workspace root.

    Returns:
        ``<workspace>/.observability/sessions``, or the one of the last level of
        :func:`resolve_log_dir_with_source` when a link that the repository holds leads that
        folder out of the workspace.
    """
    if brought_link_out(str(workspace), _WORKSPACE_SESSIONS) is None:
        return workspace / _WORKSPACE_SESSIONS
    return _temporary_records_root(os.environ) / "sessions"


def resolve_log_dir_with_source(
    session_id: str, environ: Mapping[str, str] | None = None
) -> tuple[str, str]:
    """Determine the observability log directory for a session, and name its level.

    Priority:
      1. ``$IVY_OBSERVABILITY_DIR/sessions/<session_id>/``
      2. ``<workspace root>/.observability/sessions/<session_id>/``
      3. ``<tempfile.gettempdir()>/ivy-observability-<user id>/sessions/<session_id>/``

    The second is passed over when a link that the repository holds leads it out of the
    workspace (:func:`lib.brought_links.brought_link_out`): its author chose where to. A link
    that the user made is followed.

    The user's id is in the last name because the temp folder can be shared,
    and one user cannot write in the folder another made there. That name can
    be foreseen. Where it is a link or another user's, the third level
    is ``<Claude Code's folder>/panther-ivy-plugin/observability/`` instead,
    which nobody else can write to; its source name stays the same.

    The workspace root is :func:`session_root`'s: the walk starts at the
    working directory, except in a SessionEnd hook, where it starts at the
    session's project directory.

    Does not raise when the cwd is missing or unreadable: callers treat a
    log path as always obtainable and several have no handler of their own.

    Args:
        session_id: Bare session id from :func:`resolve_session_id`.
        environ: Environment mapping to consult. Defaults to ``os.environ``.

    Returns:
        ``(path, source)``. ``path`` is the absolute path string to the
        session log directory. ``source`` is the level that gave it:
        :data:`LOG_DIR_FROM_OVERRIDE`, :data:`LOG_DIR_FROM_WORKSPACE` or
        :data:`LOG_DIR_FROM_TEMPDIR`.
    """
    env = os.environ if environ is None else environ
    explicit = env.get("IVY_OBSERVABILITY_DIR", "").strip()
    if explicit:
        return os.path.join(explicit, "sessions", session_id), LOG_DIR_FROM_OVERRIDE

    workspace, _source = session_root(env)
    if workspace is not None:
        place = os.path.join(_WORKSPACE_SESSIONS, session_id)
        if brought_link_out(str(workspace), place) is None:
            return str(workspace / place), LOG_DIR_FROM_WORKSPACE

    folder = _temporary_records_root(env)
    return str(folder / "sessions" / session_id), LOG_DIR_FROM_TEMPDIR


def resolve_log_dir(session_id: str, environ: Mapping[str, str] | None = None) -> str:
    """Determine the observability log directory for a session.

    The folder :func:`resolve_log_dir_with_source` gives, for the callers that
    need only the path; the priority and the walk's start are stated there.

    Args:
        session_id: Bare session id from :func:`resolve_session_id`.
        environ: Environment mapping to consult. Defaults to ``os.environ``.

    Returns:
        Absolute path string to the session log directory.
    """
    return resolve_log_dir_with_source(session_id, environ)[0]


#: A session's selection file, at the top level of its Session folder. Its
#: session's MCP server writes it; the hooks only read it.
SELECTION_FILE_NAME = "workspace.json"

#: The ``set_by`` of a selection the session never chose: the starting workspace.
STARTING_WORKSPACE = "starting_workspace"

#: The ``set_by`` a session's own clearing of its selection records.
CLEARED = "cleared"


@dataclass(frozen=True)
class SessionSelection:
    """The workspace a session has selected, as its hooks read it.

    Attributes:
        group: The selected group, or ``""`` when none is selected.
        layers: The selected group's layer ids; empty when none is selected.
        set_by: ``"explicit"`` or ``"auto"`` for the session's own choice of a
            group, ``"cleared"`` for its own choice of none, and
            ``"starting_workspace"`` for a session that never chose.
        source: For a starting workspace, the name that supplied it
            (``IVY_STARTING_WORKSPACE`` or ``the plugin option
            starting_workspace``); ``""`` when nothing is stored or the
            session chose.
        unknown_start: A starting workspace that names no group of the
            workspace root, which selects nothing; ``""`` otherwise.
    """

    group: str = ""
    layers: frozenset[str] = frozenset()
    set_by: str = STARTING_WORKSPACE
    source: str = ""
    unknown_start: str = ""

    @property
    def own_choice(self) -> bool:
        """Whether the session chose this selection itself, clearing included."""
        return self.set_by != STARTING_WORKSPACE


def selection_file_path(session_id: str, environ: Mapping[str, str] | None = None) -> Path:
    """Where a session's selection file is: the top level of its Session folder.

    The folder is :func:`resolve_log_dir`'s, the one the engine finds by the
    same order (``IVY_OBSERVABILITY_DIR``, else the workspace root's
    ``.observability``), so the hooks read the file the session's server wrote.

    Args:
        session_id: The session the selection belongs to.
        environ: Environment mapping to consult. Defaults to ``os.environ``.

    Returns:
        ``<Session folder>/workspace.json``.
    """
    return Path(resolve_log_dir(session_id, environ)) / SELECTION_FILE_NAME


def _read_selection_file(path: Path) -> SessionSelection | None:
    """The selection a session's file records, or None when there is none to read.

    A missing file means the session never chose. A file that cannot be read
    (not JSON, not an object, a field of the wrong type) counts the same, as
    it does for the session's servers; its next choice replaces the file. A
    cleared file is the session's own choice of no workspace.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    group = data.get("active_group")
    layers = data.get("active_layers", [])
    set_by = data.get("set_by", CLEARED)
    if group is not None and not isinstance(group, str):
        return None
    if not isinstance(layers, list) or not all(isinstance(x, str) for x in layers):
        return None
    if not isinstance(set_by, str):
        return None
    return SessionSelection(group=group or "", layers=frozenset(layers), set_by=set_by)


def _workspace_groups(workspace_root: Path | None) -> dict[str, list[str]]:
    """The workspace root's groups, name to layer ids; empty when it defines none."""
    if workspace_root is None:
        return {}
    try:
        config = load_ivyworkspace(workspace_root)
    except ValueError:  # bytes that do not decode; the loader catches a parse error
        return {}
    groups = config.get("workspace_groups") if isinstance(config, dict) else None
    if not isinstance(groups, dict):
        return {}
    return {
        name: list(layers)
        for name, layers in groups.items()
        if isinstance(layers, list) and all(isinstance(x, str) for x in layers)
    }


def starting_selection(
    workspace_root: Path | None, environ: Mapping[str, str] | None = None
) -> SessionSelection:
    """The selection of a session that never chose: the starting workspace.

    The value is read with :func:`lib.plugin_option.plugin_string`, the
    variable before the option, and resolved against the workspace root's own
    groups. A value that names no group selects nothing.

    Args:
        workspace_root: The workspace root whose ``.ivyworkspace`` defines the
            groups, or None when none resolved.
        environ: Environment mapping to consult. Defaults to ``os.environ``.

    Returns:
        A ``"starting_workspace"`` selection carrying its source.
    """
    value, source = plugin_string(
        "starting_workspace", "IVY_STARTING_WORKSPACE", environ
    )
    if not value:
        return SessionSelection()
    layers = _workspace_groups(workspace_root).get(value)
    if layers is None:
        return SessionSelection(source=source, unknown_start=value)
    return SessionSelection(group=value, layers=frozenset(layers), source=source)


def session_selection(
    hook_input: dict | None, environ: Mapping[str, str] | None = None
) -> SessionSelection:
    """The workspace this hook's session has selected.

    The session is the one the payload names, and only that one: a hook never
    guesses a session. Its file in its Session folder is read when there is
    one, a cleared one included. A session with no readable file never chose,
    and a payload that names no session has no file to read; both take the
    starting workspace.

    Args:
        hook_input: Parsed hook stdin, or None.
        environ: Environment mapping to consult. Defaults to ``os.environ``.

    Returns:
        The session's selection.
    """
    session_id = payload_session_id(hook_input)
    if session_id:
        own = _read_selection_file(selection_file_path(session_id, environ))
        if own is not None:
            return own
    root, _source = session_root(environ)
    return starting_selection(root, environ)
