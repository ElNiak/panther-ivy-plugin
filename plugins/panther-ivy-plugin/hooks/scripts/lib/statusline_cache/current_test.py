"""Per-session current-test file APIs.

The file is ``statusline-current-test.json`` in the session's Session folder
(:func:`paths.current_test_path_for`). It holds the session's **Current test
file** for each group it has worked in, as one ``test_file`` section per group:

    {"version": 1, "groups": {"bgp": {"test_file": {...}}, "quic": {...}}}

The groups sit under one ``groups`` key so that no group name can meet a
top-level key. The renderer reads the entry of the session's group, falling back
to the shared cache when it finds none. Two Claude Code windows in the same
workspace and group thus see the same shared segment (workflow) but each its own
test file; their ``mcp``, ``lsp`` and ``model`` are each session's own too, in
the session file beside this one (``session.py``).

Writes use the same fcntl-locked atomic-write discipline as the shared cache,
with their own sibling ``statusline-current-test.json.lock``, so a write here
never waits on the session file's writers. They return a :class:`WriteOutcome`
like the shared ones, rebuild included. :func:`read_current_test` returns
``None`` silently on a corrupt file: that is the renderer's rule, and a reader
has no line to report on.

The file carries ``version`` and nothing else beside ``groups``: its folder
already lies under one root, so it keeps no root stamp. It lasts as long as the
session's Session folder; no hook removes it at the session's end.
"""

# pyright: reportMissingTypeArgument=false
from __future__ import annotations

import json
from pathlib import Path

from lib.statusline_cache.paths import (
    _VALID_PATH_COMPONENT_RE,
    NoWorkspaceRoot,
    _normalize_active_group,
    current_test_path_for,
)
from lib.statusline_cache.shared import (
    NO_WORKSPACE_ROOT,
    NOTHING_TO_WRITE,
    WriteOutcome,
    _atomic_write,
    _CacheRead,
    _failed,
    _tracks_write_outcome,
    _with_cache_lock,
)
from lib.workspace_root import launcher_workspace_root

UNSAFE_SESSION_ID = "unsafe session id"

# The file's own schema version, checked by every reader, the bash renderer's
# included. It is not the shared cache's ``CACHE_VERSION``: the two shapes
# differ and change apart.
CURRENT_TEST_VERSION = 1

_GROUPS = "groups"


def _validate_session_id(session_id: str) -> bool:
    """Reject empty / unsafe session_id values."""
    if not session_id:
        return False
    return bool(_VALID_PATH_COMPONENT_RE.match(session_id))


def _skeleton() -> dict:
    return {"version": CURRENT_TEST_VERSION, _GROUPS: {}}


def _read_file(path: Path) -> _CacheRead:
    """Read the file, or a fresh skeleton if missing or unreadable as one.

    The lock is held. A file that exists but is unparseable, not a JSON object,
    of another ``version`` (absent included), or whose ``groups`` is not an
    object comes back ``rebuilt``, with the count of the groups it held
    (``None`` when they cannot be counted). Any other ``OSError`` on an
    existing file is raised, not rebuilt over.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return _CacheRead(_skeleton())
    except ValueError:
        return _CacheRead(_skeleton(), rebuilt=True, sections_lost=None)
    if not isinstance(data, dict):
        return _CacheRead(_skeleton(), rebuilt=True)
    groups = data.get(_GROUPS)
    if data.get("version") != CURRENT_TEST_VERSION or not isinstance(groups, dict):
        lost = len(groups) if isinstance(groups, dict) else None
        return _CacheRead(_skeleton(), rebuilt=True, sections_lost=lost)
    return _CacheRead(data)


def _write_group(path: Path, group: str, sections: dict) -> WriteOutcome:
    """Write ``sections`` into ``group``'s entry, each replacing its prior value.

    The lock is held. The group's other sections and the other groups are
    untouched. ``sections_lost`` on a rebuild counts groups, not sections.
    """
    read = _read_file(path)
    body = read.data
    entry = body[_GROUPS].get(group)
    if not isinstance(entry, dict):
        entry = {}
    previous: dict = {}
    for section, data in sections.items():
        existing = entry.get(section)
        previous[section] = existing if isinstance(existing, dict) else None
        entry[section] = dict(data)
    body[_GROUPS][group] = entry
    body["version"] = CURRENT_TEST_VERSION
    _atomic_write(path, body)
    return read.landed(path, previous)


@_tracks_write_outcome
def update_current_test(
    workspace_root: str,
    session_id: str,
    sections: dict,
    *,
    active_group: str | None = None,
) -> WriteOutcome:
    """Atomically write sections into this session's entry for one group.

    Each section replaces its prior value whole. Unsafe ``session_id`` values
    are refused (``reason="unsafe session id"``) so a malformed Claude Code
    stdin payload cannot escape the Session folder's directory.

    Args:
        workspace_root: The root a caller holds, the launcher's.
        session_id: Stable Claude Code session identifier.
        sections: Mapping from section name to the section's whole new value.
            An empty name or a non-dict value is skipped.
        active_group: The current ``ivy_workspace`` selection, normalised as
            for the group partitions; ``None`` or unsafe is ``default``.

    Returns:
        The :class:`WriteOutcome`, with ``previous`` mapping each section
        written to its prior value, and ``rebuilt`` when an existing file was
        unreadable as one. ``reason`` is ``"no workspace root"`` when the root
        has none: nothing is written anywhere.
    """
    if not _validate_session_id(session_id):
        return WriteOutcome(path=None, written=False, reason=UNSAFE_SESSION_ID)
    wanted = {
        section: data
        for section, data in (sections or {}).items()
        if section and isinstance(data, dict)
    }
    if not wanted:
        return WriteOutcome(path=None, written=False, reason=NOTHING_TO_WRITE)
    group = _normalize_active_group(active_group)
    path: Path | None = None
    try:
        try:
            target = current_test_path_for(workspace_root, session_id)
        except NoWorkspaceRoot:
            return WriteOutcome(path=None, written=False, reason=NO_WORKSPACE_ROOT)
        path = target
        return _with_cache_lock(target, lambda: _write_group(target, group, wanted))
    except Exception as exc:
        # Best-effort like the shared cache; never break a hook. Reported, not
        # swallowed.
        return _failed(path, exc)


def read_current_test(
    workspace_root: str,
    session_id: str,
    *,
    active_group: str | None = None,
) -> dict | None:
    """Return this session's entry for one group, or ``None``.

    Missing file, unsafe ``session_id``, a root with no Workspace root, JSON
    decode error, version mismatch, a non-object body or ``groups``, or no
    entry for the group all return ``None``, so the caller falls through to
    the shared cache.
    """
    if not workspace_root or not _validate_session_id(session_id):
        return None
    try:
        path = current_test_path_for(workspace_root, session_id)
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError, NoWorkspaceRoot):
        return None
    if not isinstance(data, dict) or data.get("version") != CURRENT_TEST_VERSION:
        return None
    groups = data.get(_GROUPS)
    if not isinstance(groups, dict):
        return None
    entry = groups.get(_normalize_active_group(active_group))
    return entry if isinstance(entry, dict) else None


def clear_current_test(workspace_root: str, session_id: str) -> None:
    """Delete this session's current-test file. Used by tests.

    No live hook removes it: it lasts as long as the session's Session folder.
    No-op when the file is missing, the session_id is unsafe, or the root has
    no Workspace root.
    """
    if not workspace_root or not _validate_session_id(session_id):
        return
    try:
        current_test_path_for(workspace_root, session_id).unlink(missing_ok=True)
    except (OSError, NoWorkspaceRoot):
        pass


@_tracks_write_outcome
def update_current_test_from_hook(
    session_id: str, sections: dict, active_group: str | None
) -> WriteOutcome:
    """Convenience wrapper: resolve the launcher's root, then write.

    Hooks that have a ``session_id`` from stdin should prefer this over
    calling :func:`update_current_test` with a manually resolved root. The
    resolver runs inside the ``try``, so a raise reaches the hook's own line
    rather than its crash guard.

    Args:
        session_id: The payload's session id.
        sections: Mapping from section name to the section's whole new value.
        active_group: The session's selected group (``session_selection``);
            ``None`` or ``""`` files the entry under the ``default`` group.

    Returns:
        :func:`update_current_test`'s outcome, whose ``path`` is the file the
        write targeted; ``reason`` is ``"unsafe session id"`` or ``"no
        workspace root"`` (with ``path=None``) when nothing was attempted, or
        ``"write failed: <ExcType>"`` when a resolver raised.
    """
    if not _validate_session_id(session_id):
        return WriteOutcome(path=None, written=False, reason=UNSAFE_SESSION_ID)
    try:
        ws_root = launcher_workspace_root()
        if ws_root is None:
            return WriteOutcome(path=None, written=False, reason=NO_WORKSPACE_ROOT)
        ws_root_str = str(ws_root)
    except Exception as exc:
        return _failed(None, exc)
    return update_current_test(
        ws_root_str, session_id, sections, active_group=active_group
    )


def read_current_test_from_hook(session_id: str, active_group: str | None) -> dict | None:
    """Convenience reader: resolve the launcher's root, then read the group's entry.

    Args:
        session_id: The payload's session id.
        active_group: The session's selected group (``session_selection``).
    """
    if not _validate_session_id(session_id):
        return None
    ws_root = launcher_workspace_root()
    if ws_root is None:
        return None
    return read_current_test(str(ws_root), session_id, active_group=active_group)


# The name the bash renderer's loader carries (``cache.sh``).
statusline_current_test_load = read_current_test
