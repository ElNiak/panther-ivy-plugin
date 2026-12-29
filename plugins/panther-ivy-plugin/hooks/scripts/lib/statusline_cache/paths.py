"""Cache path resolution for the panther-ivy-plugin statusline cache.

Computes the per-workspace group partition paths and the two per-session files
in the session's Session folder, for the homes the catalogue names; a hook asks
for a section, never for a path. Which group a session has selected is not this
package's to resolve: a hook reads it with ``lib.hook_utils.session_selection``
and hands it to the handle.

**One key: the Workspace root** (Statusline Repair map, ticket 18, landing
ticket 09's rulings). Every path here is keyed on :func:`workspace_root_for`
of the root it is handed, never on that root as given, and the renderer's
``scripts/statusline/workspace.sh`` applies the same rule. Until 18 the
library hashed whatever it was handed, so a hook whose root resolved to a
protocol directory (each carries its own ``.ivyworkspace``) wrote to a digest
the renderer never read. The per-session files are the exception: they live in
the session's Session folder, under the root the session's records are under,
and only a root with no Workspace root is refused for them.
"""

# pyright: reportMissingTypeArgument=false
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

CACHE_VERSION = 1

# The two files a session's statusline state is kept in, at the top level of
# its Session folder, each with a sibling ``.lock``.
SESSION_FILE = "statusline-session.json"
CURRENT_TEST_FILE = "statusline-current-test.json"

_DEFAULT_CACHE_ROOT = Path.home() / ".claude" / "panther-ivy-plugin" / "cache"

# Sentinel partition for sessions without an explicit ivy_workspace selection.
_DEFAULT_GROUP = "default"

# The directory beside the group partitions that held one directory per
# session, each with its ``session.json`` (Statusline Repair ticket 19, from
# ticket 10's Q9). Sessions on an older plugin snapshot still write there, and
# the SessionStart sweep still drains it. It shares the partitions' namespace,
# so no group may take its name: :func:`_normalize_active_group` files a
# ``sessions`` selection in :data:`_DEFAULT_GROUP` (plan-time ruling P6), as
# ``workspace.sh`` does.
_SESSIONS_DIR = "sessions"

# Filesystem-safe path-component regex shared by ``active_group`` and
# ``session_id`` validators. Both fields end up as a single path component
# under the cache directory, so the safety rule (no path traversal, no
# slashes, no empty values) is identical. An active group is a workspace
# group's name, as the Workspace root's ``.ivyworkspace`` file defines it.
# Session IDs are UUIDs (e.g. "00893aaf-19fa-41d2-8238-13269b9b3ca0") plus
# broader test-fixture names like ``"sess_alpha"``.
_VALID_PATH_COMPONENT_RE = re.compile(r"^[A-Za-z0-9_-]+$")

# The Workspace root's marker, and the step down a PANTHER checkout takes to
# reach the directory that holds it. The walk's bound is the renderer's
# (``workspace.sh``): the start and nine ancestors.
_MARKER_DIR = "protocol-testing"
_PANTHER_IVY_SUBPATH = Path("panther/plugins/services/testers/panther_ivy")
_MAX_LEVELS = 10


class NoWorkspaceRoot(LookupError):
    """No directory at or above the handed root holds ``protocol-testing/``.

    Raised by :func:`_cache_path_for`, :func:`_session_path_for` and
    :func:`_current_test_path_for`, which have no path to return. The handle
    checks :func:`workspace_root_for` first and reports the case as
    ``reason="no workspace root"``; its read gives nothing.
    """


def workspace_root_for(root: str | os.PathLike[str]) -> Path | None:
    """Return the Workspace root a handed root keys to, or ``None``.

    The **Workspace root** is the directory that holds ``protocol-testing/``
    (in PANTHER, ``panther_ivy/``); its real path keys the statusline cache,
    and a protocol directory is never one, even with its own
    ``.ivyworkspace`` (Statusline Repair ticket 09, Q5, Q2, Q4).

    The handed path is resolved to its real path first, then walked: at each
    level ``<dir>/protocol-testing`` is tested, then the PANTHER step down
    ``<dir>/panther/plugins/services/testers/panther_ivy/protocol-testing``.
    Resolving first is what makes a symlink from outside the tree into a
    protocol directory key to its workspace; walking the link's own path would
    find nothing. ``scripts/statusline/workspace.sh`` does the same, in the
    same order, within the same ten levels, and a path that does not exist has
    no Workspace root on either side (the shell's ``cd`` fails on it).

    Args:
        root: The root a caller holds, typically ``launcher_workspace_root()``'s.

    Returns:
        The Workspace root's real path, or ``None`` when ``root`` is empty,
        does not exist, or nothing within ten levels holds
        ``protocol-testing/``.
    """
    if not root:
        return None
    try:
        start = Path(root).resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    for level in [start, *start.parents][:_MAX_LEVELS]:
        for candidate in (level, level / _PANTHER_IVY_SUBPATH):
            if (candidate / _MARKER_DIR).is_dir():
                return candidate.resolve()
    return None


def _cache_root() -> Path:
    """Resolve the cache root directory, honoring the test override env var.

    Returns:
        Absolute path to the directory holding per-workspace cache folders.
    """
    override = os.environ.get("PANTHER_IVY_STATUSLINE_CACHE_ROOT", "").strip()
    if override:
        return Path(override)
    return _DEFAULT_CACHE_ROOT


def _workspace_digest(workspace_root: str) -> str:
    """Return the 12-character SHA1 digest used as the per-workspace cache bucket.

    A pure hash of the string it is handed: callers hand it a Workspace root
    (:func:`workspace_root_for`), never a root as they found it.
    """
    return hashlib.sha1(workspace_root.encode("utf-8")).hexdigest()[:12]


def _workspace_key(workspace_root: str) -> str:
    """The Workspace root of ``workspace_root`` as a string, or raise.

    Raises:
        NoWorkspaceRoot: When :func:`workspace_root_for` finds none.
    """
    key = workspace_root_for(workspace_root)
    if key is None:
        raise NoWorkspaceRoot(workspace_root)
    return str(key)


def _normalize_active_group(active_group: str | None) -> str:
    """Sanitize ``active_group`` for use as a filesystem path component.

    Empty / unsafe values collapse to :data:`_DEFAULT_GROUP`. The
    validation regex blocks path traversal (``..``), absolute paths, and
    non-printable characters that would let a malformed group name from a
    session's selection write outside the cache directory. So does
    :data:`_SESSIONS_DIR`, the name the session files' directory takes beside
    the partitions (Statusline Repair ticket 19, plan-time ruling P6).
    """
    if not active_group:
        return _DEFAULT_GROUP
    if not _VALID_PATH_COMPONENT_RE.match(active_group):
        return _DEFAULT_GROUP
    if active_group == _SESSIONS_DIR:
        return _DEFAULT_GROUP
    return active_group


def _cache_path_for(workspace_root: str, active_group: str | None = None) -> Path:
    """Return the cache file path for a workspace root + active-group bucket.

    Args:
        workspace_root: The root a caller holds; the path is keyed on its
            Workspace root (:func:`workspace_root_for`), so ``panther_ivy/``,
            a protocol directory under it and a symlink to either give one
            path.
        active_group: The current ``ivy_workspace`` selection (e.g. ``"bgp"``,
            ``"quic"``). When ``None`` or unsafe, falls back to
            :data:`_DEFAULT_GROUP` so a session that never called
            ``ivy_workspace(set)`` still gets a deterministic cache path.

    Returns:
        Absolute path to the bucket's ``statusline.json`` cache file. The
        ``PANTHER_IVY_STATUSLINE_CACHE_PATH`` env override short-circuits
        all path computation and returns the literal override path; tests
        that pre-date partitioning rely on this behaviour. It redirects the
        file only: a writer still asks :func:`workspace_root_for` whether
        there is anything to key before it writes.

    Raises:
        NoWorkspaceRoot: When the handed root has no Workspace root.
    """
    override = os.environ.get("PANTHER_IVY_STATUSLINE_CACHE_PATH", "").strip()
    if override:
        return Path(override)

    digest = _workspace_digest(_workspace_key(workspace_root))
    group = _normalize_active_group(active_group)
    return _cache_root() / digest / group / "statusline.json"


def _session_folder(workspace_root: str, session_id: str) -> Path:
    """Return the session's Session folder, as the session's records are filed.

    The folder is :func:`lib.hook_utils.workspace.resolve_log_dir_with_source`'s,
    asked with ``workspace_root`` as its ``IVY_WORKSPACE_ROOT`` override, so
    the order is that resolver's alone: ``$IVY_OBSERVABILITY_DIR/sessions/<id>``
    when that is set, else ``<workspace_root>/.observability/sessions/<id>``.
    The handed root is the launcher's root (``launcher_workspace_root()``),
    which is the root the session's records are under, a protocol directory
    included where the launcher keeps one; it is not normalised to its
    Workspace root. The resolver's temp level is never reached: a handed root
    with no Workspace root raises first, so a session without one writes
    nothing anywhere.

    Raises:
        NoWorkspaceRoot: When :func:`workspace_root_for` finds none for the
            handed root.
    """
    if workspace_root_for(workspace_root) is None:
        raise NoWorkspaceRoot(workspace_root)
    # Imported here, not at the top: hook_utils imports this package inside
    # its functions too, so neither package imports the other at load time.
    from lib.hook_utils.workspace import (
        LOG_DIR_FROM_TEMPDIR,
        resolve_log_dir_with_source,
    )

    environ = dict(os.environ)
    environ["IVY_WORKSPACE_ROOT"] = str(workspace_root)
    folder, source = resolve_log_dir_with_source(session_id, environ)
    if source == LOG_DIR_FROM_TEMPDIR:
        raise NoWorkspaceRoot(workspace_root)
    return Path(folder)


def _current_test_path_for(workspace_root: str, session_id: str) -> Path:
    """Return this session's current-test file, in its Session folder.

    The file holds the session's **Current test file** for each group it has
    worked in, under one ``groups`` key, so a group switch shows that group's
    own test and no group name can meet a top-level key.

    Args:
        workspace_root: The root a caller holds, the launcher's
            (``launcher_workspace_root()``).
        session_id: The payload's session id. Not validated here: the handle
            refuses an unsafe one before it asks for a path.

    Returns:
        ``<Session folder>/statusline-current-test.json``.

    Raises:
        NoWorkspaceRoot: When the handed root has no Workspace root.
    """
    return _session_folder(workspace_root, session_id) / CURRENT_TEST_FILE


def _session_path_for(workspace_root: str, session_id: str) -> Path:
    """Return this session's file, which holds its **Session sections**.

    ``mcp`` and ``lsp`` describe this session's own servers, ``model`` its MCP
    server's semantic model and ``claim`` the tickets it holds, so they are
    filed in the session's own Session folder: a group switch does not move
    them, and the file lasts as long as the folder.

    Args:
        workspace_root: The root a caller holds, the launcher's
            (``launcher_workspace_root()``).
        session_id: The payload's session id. Not validated here: the handle
            refuses an unsafe one before it asks for a path.

    Returns:
        ``<Session folder>/statusline-session.json``.

    Raises:
        NoWorkspaceRoot: When the handed root has no Workspace root.
    """
    return _session_folder(workspace_root, session_id) / SESSION_FILE
