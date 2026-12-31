#!/usr/bin/env python3
"""Workspace-root resolution for hook-side code.

Hook code takes its root from :func:`launcher_workspace_root`, the rule the
launchers apply, so a hook and the servers it shares a session with name one
root. :func:`resolve_workspace_root` is the marker walk that rule builds on;
called alone from inside ``protocol-testing/<p>/`` it returns the protocol
directory, whose own ``.ivyworkspace`` it meets first.

Leaf module: stdlib only. Both ``hook_utils`` and ``statusline_cache``
import it, so it must not import either of them.

It also holds the one reader of a workspace's ``.ivyworkspace`` file,
:func:`load_ivyworkspace`.
"""

from __future__ import annotations

import json
import os
import stat
from collections.abc import Mapping
from pathlib import Path
from typing import Any

_ENV_OVERRIDE = "IVY_WORKSPACE_ROOT"
#: Holds the same value when a hook or a launcher worked the root out itself.
ENV_DETECTED = "IVY_WORKSPACE_ROOT_DETECTED"
_PANTHER_IVY_SUBPATH = Path("panther/plugins/services/testers/panther_ivy")
_MAX_ANCESTORS = 10
_MARKER_FILE = ".ivyworkspace"
_MARKER_DIR = "protocol-testing"


def _open_to_others(folder: Path) -> bool:
    """Whether every user of the machine may write to ``folder``, as to ``/tmp``."""
    return bool(os.stat(folder).st_mode & stat.S_IWOTH)


def _is_nobody_elses(path: Path) -> bool:
    """Whether a name in a folder open to all is the user's own, or a folder of root's.

    Of a link, both the link and what it leads to have to be the user's. Of root's only a real
    folder counts: no other user can normally make one, and who is root can change everything anyway.
    On some systems another user can give a link or a file of root's a second name in such a folder.
    """
    found = os.lstat(path)
    if stat.S_ISDIR(found.st_mode) and found.st_uid == 0:
        return True
    return found.st_uid == os.stat(path).st_uid == os.geteuid()


def root_named_by_user(environ: Mapping[str, str] | None = None) -> str:
    """The workspace root the user named in ``IVY_WORKSPACE_ROOT``, or ``""``.

    The SessionStart hook and the launchers hand the root they worked out on in the same
    variable, and a program started from there inherits it. Whatever inherits that value finds it
    in ``IVY_WORKSPACE_ROOT_DETECTED`` too, so an equal value was never the user's.

    Args:
        environ: Environment mapping to consult. Defaults to ``os.environ``.

    Returns:
        The value without its outer blanks; ``""`` when it is unset, blank or worked out.
    """
    env = os.environ if environ is None else environ
    named = env.get(_ENV_OVERRIDE, "").strip()
    return "" if named == env.get(ENV_DETECTED, "").strip() else named


def _in_the_named_checkout(folder: Path, environ: Mapping[str, str] | None) -> bool:
    """Whether ``folder`` is in the workspace the user named, or in the PANTHER around it."""
    named = root_named_by_user(environ)
    if not named:
        return False
    roots = [Path(named)]
    inner = len(_PANTHER_IVY_SUBPATH.parts)
    if roots[0].parts[-inner:] == _PANTHER_IVY_SUBPATH.parts and len(roots[0].parts) > inner:
        roots.append(roots[0].parents[inner - 1])
    real = Path(os.path.realpath(folder))
    return any(
        folder.is_relative_to(root) or real.is_relative_to(os.path.realpath(root))
        for root in roots
    )


def _named_around(folder: Path) -> bool:
    """Whether the user named ``folder``, one below it or one above it as the workspace root.

    The engine's rule for a folder that holds a marker: PANTHER holds the folder of its plugin,
    which is the usual root, and on a drive that shows every folder as open it is as open.
    """
    named = root_named_by_user()
    if not named:
        return False
    root, real = Path(os.path.realpath(named)), Path(os.path.realpath(folder))
    return root.is_relative_to(real) or real.is_relative_to(root)


def _may_be_anothers(ancestor: Path, below: Path) -> bool:
    """Whether a name on the way to ``ancestor``, or from there to ``below``, may be another user's.

    Only a name in a folder that all users may write to is asked. The way to ``ancestor`` is asked
    as it is written and as it really is, because a link on it can be another user's.
    """
    ways = {os.path.abspath(ancestor), os.path.realpath(ancestor)}
    return any(_passes_an_others(Path("/"), Path(way).parts[1:]) for way in ways) or (
        _passes_an_others(ancestor, below.parts)
    )


def _passes_an_others(folder: Path, names: tuple[str, ...]) -> bool:
    for name in names:
        shared = _open_to_others(folder)
        folder = folder / name
        if shared and not _is_nobody_elses(folder):
            return True
    return False


def may_be_planted(
    ancestor: Path, below: Path, environ: Mapping[str, str] | None = None
) -> bool:
    """Whether another user may have put a root, or part of it, where a walk up found it.

    The launchers run code from the root a walk finds, and a walk up from a start below
    ``/tmp`` passes through it. So one rule decides what the walk may take: a folder that all
    users may write to is never a root itself, with or without the sticky bit, and a name in
    such a folder counts only when it is the user's own, or a real folder of root's, ``ancestor``
    and each folder above it included: whoever owns one of those decides what is below.
    ``scripts/workspace-common.sh`` holds the same rule for the launchers' own walks
    (``tests/test_shared_folders.py`` asks both the same cases), and the engine in
    ``ivy_lsp/infra/utils/shared_folder.py``.

    Some drives show every folder as open to all, such as Windows drives under WSL. So in a
    workspace the user named (:func:`root_named_by_user`) an open folder is accepted, and only
    the owner of each name in it counts.

    Args:
        ancestor: A folder the walk came to.
        below: Where below ``ancestor`` the root was found; ``Path()`` for ``ancestor`` itself.
        environ: Environment mapping to consult. Defaults to ``os.environ``.

    Returns:
        True for such a root, and for one that cannot be looked at.
    """
    try:
        if _may_be_anothers(ancestor, below):
            return True
        return _open_to_others(ancestor / below) and not _in_the_named_checkout(ancestor, environ)
    except OSError:
        return True


def marker_may_be_planted(folder: Path, *, of_a_protocol: bool) -> bool:
    """Whether the ``.ivyworkspace`` in ``folder`` is passed over, as the engine does it.

    The workspace is found by now. Of a protocol's marker only the owners of the marker and of the
    folders on the way to it count: the root's own folder may be open to all. The root's marker,
    which can stand above the root, counts in an open folder only when the user named the root.
    ``tests/test_freshness.py`` asks the engine the same.

    Args:
        folder: The folder that holds the marker.
        of_a_protocol: The marker is a protocol's, not the root's.

    Returns:
        True for a marker that another user may have put there, and for one that cannot be looked at.
    """
    try:
        if _may_be_anothers(folder, Path(_MARKER_FILE)):
            return True
        return not of_a_protocol and _open_to_others(folder) and not _named_around(folder)
    except OSError:
        return True


def resolve_workspace_root(
    start_dir: os.PathLike[str] | str | None = None,
    environ: Mapping[str, str] | None = None,
) -> Path | None:
    """Resolve the Ivy workspace root, or ``None`` when there is no workspace.

    ``IVY_WORKSPACE_ROOT`` wins when set: it is the explicit override used
    by tests and by Bash-launched scripts, and is taken verbatim without an
    existence check. Note that a hook subprocess never receives it — Claude
    Code sources ``$CLAUDE_ENV_FILE`` before Bash *tool* commands only — so
    in a live hook the walk below is what actually resolves.

    Otherwise walk up from ``start_dir``, probing each ancestor both
    directly and at the PANTHER submodule path beneath it, and return the
    first candidate carrying a workspace marker. One that another user may
    have planted (:func:`may_be_planted`) is passed over. Returning ``None`` rather
    than the start directory is the point: a caller that silently fell back
    to cwd wrote its state into whatever directory the hook happened to
    start in.

    Args:
        start_dir: Directory to walk up from. Defaults to the process cwd.
        environ: Environment mapping to consult. Defaults to ``os.environ``;
            pass ``{}`` to disable the override entirely.

    Returns:
        Absolute path to the workspace root, or ``None`` when no ancestor
        carries a marker, including when the current directory is missing
        or unreadable and no ``start_dir`` was given -- there is no start
        directory to walk from, so this degrades the same as "no marker
        found" rather than raising. An explicit ``start_dir`` is
        unaffected: ``Path(start_dir).resolve()`` still raises on its own
        terms.
    """
    env = os.environ if environ is None else environ
    override = env.get(_ENV_OVERRIDE, "").strip()
    if override:
        return Path(override)

    if start_dir is not None:
        start = Path(start_dir).resolve()
    else:
        try:
            start = Path(os.getcwd()).resolve()
        except OSError:
            return None
    for ancestor in [start, *start.parents][:_MAX_ANCESTORS]:
        for below in (Path(), _PANTHER_IVY_SUBPATH):
            candidate = ancestor / below
            if (
                (candidate / _MARKER_FILE).is_file() or (candidate / _MARKER_DIR).is_dir()
            ) and not may_be_planted(ancestor, below, env):
                return candidate
    return None


def find_panther_ivy(
    start_dir: os.PathLike[str] | str | None = None,
    environ: Mapping[str, str] | None = None,
) -> Path | None:
    """Find the PANTHER root the launcher's ``find_panther_ivy`` finds, or ``None``.

    The Python copy of ``scripts/workspace-common.sh::find_panther_ivy``, so that
    ``workspace/detect.py``'s card and the launcher name one root (Statusline
    Repair ticket 41; ``tests/test_workspace_detection.py`` runs both on the
    same layouts). The same two steps:

    1. :func:`resolve_workspace_root`'s root, when it holds ``protocol-testing/``;
    2. else the first of ten levels, from the start up, whose PANTHER submodule
       path holds ``protocol-testing/``.

    A ``protocol-testing/`` met directly counts only through step 1, which is
    41's plan-time ruling P1 (user): in a ``panther_ivy`` checkout outside
    PANTHER, a start inside ``protocol-testing/<p>/``, whose ``.ivyworkspace`` the
    resolver meets first, finds nothing. One difference from the shell is left
    as it is: this walks the resolved start alone, and the shell walks the
    logical ``$PWD`` too when that finds nothing.

    Args:
        start_dir: Directory to search from. Defaults to the process cwd.
        environ: Environment mapping, passed to :func:`resolve_workspace_root`.

    Returns:
        The PANTHER root, or ``None`` when neither step finds one, including
        when the current directory is missing and no ``start_dir`` was given.
    """
    env = os.environ if environ is None else environ
    root = resolve_workspace_root(start_dir, env)
    if root is not None and (root / _MARKER_DIR).is_dir():
        return root
    if start_dir is not None:
        start = Path(start_dir).resolve()
    else:
        try:
            start = Path(os.getcwd()).resolve()
        except OSError:
            return None
    for level in [start, *start.parents][:_MAX_ANCESTORS]:
        candidate = level / _PANTHER_IVY_SUBPATH
        if (candidate / _MARKER_DIR).is_dir() and not may_be_planted(
            level, _PANTHER_IVY_SUBPATH, env
        ):
            return candidate
    return None


def launcher_workspace_root(
    start_dir: os.PathLike[str] | str | None = None,
    environ: Mapping[str, str] | None = None,
) -> Path | None:
    """Resolve the workspace root by the launcher's rule, or ``None``.

    The rule ``scripts/start-ivy-server.sh`` and ``scripts/start-serena.sh``
    apply before they export ``IVY_WORKSPACE_ROOT`` to the servers, in order:

    1. an ``IVY_WORKSPACE_ROOT`` override, verbatim and unchecked, as
       :func:`resolve_workspace_root` takes it;
    2. else :func:`find_panther_ivy`'s PANTHER root;
    3. else :func:`resolve_workspace_root`'s root when it holds a
       ``.ivyworkspace`` file.

    So from inside ``protocol-testing/<p>/`` in PANTHER this is ``panther_ivy``,
    where the servers log, and not the protocol directory. The protocol
    directory is the root only where the launcher keeps it too: in a
    ``panther_ivy`` checkout outside PANTHER, and from a start too deep for
    :func:`find_panther_ivy`'s ten-level window.

    Args:
        start_dir: Directory to walk up from. Defaults to the process cwd.
        environ: Environment mapping to consult. Defaults to ``os.environ``;
            pass ``{}`` to disable the override entirely.

    Returns:
        The workspace root, or ``None`` when no step finds one, including when
        the current directory is missing and no ``start_dir`` was given. An
        explicit ``start_dir`` that cannot be resolved raises on
        ``Path.resolve``'s own terms.
    """
    env = os.environ if environ is None else environ
    override = env.get(_ENV_OVERRIDE, "").strip()
    if override:
        return Path(override)
    panther = find_panther_ivy(start_dir, env)
    if panther is not None:
        return panther
    root = resolve_workspace_root(start_dir, env)
    if root is not None and (root / _MARKER_FILE).is_file():
        return root
    return None


def load_ivyworkspace(workspace_root: os.PathLike[str] | str) -> Any:
    """Load a workspace's ``.ivyworkspace`` file.

    Args:
        workspace_root: The directory that holds the file.

    Returns:
        The file's parsed JSON value, an object in a well-formed file, or an
        empty dict when the file is absent, cannot be opened or is not JSON.
    """
    try:
        with open(os.path.join(workspace_root, _MARKER_FILE)) as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}
