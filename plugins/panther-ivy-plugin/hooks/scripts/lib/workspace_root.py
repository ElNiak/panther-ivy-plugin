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
from collections.abc import Mapping
from pathlib import Path
from typing import Any

_ENV_OVERRIDE = "IVY_WORKSPACE_ROOT"
_PANTHER_IVY_SUBPATH = Path("panther/plugins/services/testers/panther_ivy")
_MAX_ANCESTORS = 10
_MARKER_FILE = ".ivyworkspace"
_MARKER_DIR = "protocol-testing"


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
    first candidate carrying a workspace marker. Returning ``None`` rather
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
        for candidate in (ancestor, ancestor / _PANTHER_IVY_SUBPATH):
            if (candidate / _MARKER_FILE).is_file() or (
                candidate / _MARKER_DIR
            ).is_dir():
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
    as it is: it walks the logical ``$PWD`` and this walks the resolved start,
    so through a symlinked directory the two can print different paths for one
    directory.

    Args:
        start_dir: Directory to search from. Defaults to the process cwd.
        environ: Environment mapping, passed to :func:`resolve_workspace_root`.

    Returns:
        The PANTHER root, or ``None`` when neither step finds one, including
        when the current directory is missing and no ``start_dir`` was given.
    """
    root = resolve_workspace_root(start_dir, environ)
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
        if (candidate / _MARKER_DIR).is_dir():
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
