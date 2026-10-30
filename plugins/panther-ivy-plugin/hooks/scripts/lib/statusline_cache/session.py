"""The session file: this session's own **Session sections**, ``mcp``, ``lsp``, ``model`` and ``claim``.

Statusline Repair map, ticket 19, landing ticket 10's rulings. The file is
``statusline-session.json`` at the top level of the session's Session folder
(:func:`paths.session_path_for`), not under a group partition, so a group
switch does not move it (Q9), and it lasts as long as the folder: no hook
removes it at the session's end.
``mcp`` and ``lsp`` describe this session's own servers (Q1, Q5): seven
per-session MCP servers were live when hook-review ticket 39's R2 filed them as
workspace-wide on the premise "one MCP server per workspace", and 10 reversed
that for these two. ``model``, the MCP server's semantic model, joined them with
Statusline Repair ticket 52. The ``default`` partition keeps ``workspace``; the per-group
current-test file (``current_test.py``) keeps ``test_file``.

**Provisional, then final** (Q2/Q7). SessionStart writes ``mcp`` twice:
``workspace/detect.py`` writes a value marked ``provisional`` from the evidence
it can see without ``ps``, and ``mcp/indexing-wait.py`` writes the verdict. The
two hooks run in parallel, so their order is not fixed; this module's locked
write therefore never lets a provisional value replace one without the marker.
The marker is on the provisional write, not on the final (plan-time ruling P5):
a section write replaces the whole section (ticket 08 Q1, landed by 17), so
every later writer — ``mcp/health.py`` on each ivy-tools call included — drops
the marker without carrying anything, and a SessionStart that re-fires on
``compact`` (where the startup wait does not run) cannot put ``starting`` back
over a live server's ``up``.

``claim`` names the tickets the session holds. It is not a reading of a server, so it carries
no ``last_checked_at`` and no provisional marker, and the start-of-launch clear leaves it: a new
launch of the same session still holds its tickets. :func:`clear_session_section` removes it when
the session holds none.

``specialist`` is the specialist the status bar names and the agents running; its
transforms are in ``specialist.py``. Not a server reading either, so the start-of-launch clear keeps
its name and empties only what runs: no agent of the launch that ended runs in this one.

Writes go through :func:`shared._write_sections`, so ``version`` and
``last_checked_at`` are stamped and an unreadable file is rebuilt and reported,
exactly as for the shared cache. No root is stamped: the Session folder already
lies under one. A root with no Workspace root writes nothing anywhere
(``reason="no workspace root"``). Every write returns a :class:`WriteOutcome`
and none raises.
"""

# pyright: reportMissingTypeArgument=false
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Callable

from lib.statusline_cache.current_test import UNSAFE_SESSION_ID, _validate_session_id
from lib.statusline_cache.paths import session_path_for, workspace_root_for
from lib.statusline_cache.specialist import SECTION as SPECIALIST
from lib.statusline_cache.specialist import without_running
from lib.statusline_cache.shared import (
    CACHE_VERSION,
    NO_WORKSPACE_ROOT,
    NOTHING_TO_CLEAR,
    NOTHING_TO_WRITE,
    SERVER_SECTIONS,
    SESSION_SECTIONS,
    UNCHANGED,
    WriteOutcome,
    _atomic_write,
    _failed,
    _read_cache,
    _resolve_root_or_outcome,
    _tracks_write_outcome,
    _with_cache_lock,
    _write_sections,
)

# The key that marks a provisional value (Q2/Q7, plan-time ruling P5).
PROVISIONAL = "provisional"


def _is_provisional(value: dict | None) -> bool:
    return isinstance(value, dict) and value.get(PROVISIONAL) is True


def _refused(sections: dict) -> WriteOutcome | None:
    """The outcome for a write naming a section that is not a Session section."""
    for section in sections:
        if section not in SESSION_SECTIONS:
            return WriteOutcome(
                path=None, written=False, reason=f"{section} is not a session section"
            )
    return None


def _write_session(
    workspace_root: str,
    session_id: str,
    sections: dict[str, dict | Callable[[dict | None], dict]],
    skip_if: Callable[[dict | None], bool] | None,
) -> WriteOutcome:
    """Write ``sections`` into the session's file under its lock.

    Each section is decided on its own, under the lock: ``skip_if`` held, or a
    provisional value over a current value without the marker, keeps the
    current one. The others are written in one :func:`_write_sections`. When
    none is left the outcome is ``written=False, reason="unchanged"`` and the
    file is not touched, an unreadable one included.

    Returns:
        The outcome, with ``previous`` mapping every named section to its prior
        value (``None`` when absent or not a dict).
    """
    key = workspace_root_for(workspace_root)
    if key is None:
        return WriteOutcome(path=None, written=False, reason=NO_WORKSPACE_ROOT)
    if not _validate_session_id(session_id):
        return WriteOutcome(path=None, written=False, reason=UNSAFE_SESSION_ID)
    wanted = {
        section: data
        for section, data in (sections or {}).items()
        if section and (isinstance(data, dict) or callable(data))
    }
    if not wanted:
        return WriteOutcome(path=None, written=False, reason=NOTHING_TO_WRITE)
    refused = _refused(wanted)
    if refused is not None:
        return refused
    path: Path | None = None
    try:
        path = session_path_for(workspace_root, session_id)
        target = path

        def _apply() -> WriteOutcome:
            body = _read_cache(target).data
            previous: dict = {}
            values: dict = {}
            for section, data in wanted.items():
                found = body.get(section)
                current = found if isinstance(found, dict) else None
                previous[section] = current
                if skip_if is not None and skip_if(current):
                    continue
                value = data(current) if callable(data) else data
                if not isinstance(value, dict):
                    raise TypeError(
                        f"section {section!r} must be written as a dict, "
                        f"got {type(value).__name__}"
                    )
                # Q2/Q7: a provisional value never replaces a final one.
                if (
                    _is_provisional(value)
                    and current is not None
                    and not _is_provisional(current)
                ):
                    continue
                values[section] = value
            if not values:
                return WriteOutcome(
                    path=target, written=False, reason=UNCHANGED, previous=previous
                )
            outcome = _write_sections(target, values, None)
            return replace(outcome, previous=previous)

        return _with_cache_lock(target, _apply)
    except Exception as exc:
        # Best-effort presentation cache: never let it break a hook. Reported,
        # not swallowed (ticket 12).
        return _failed(path, exc)


@_tracks_write_outcome
def update_session_section(
    workspace_root: str,
    session_id: str,
    section: str,
    data: dict | Callable[[dict | None], dict],
    *,
    skip_if: Callable[[dict | None], bool] | None = None,
) -> WriteOutcome:
    """Write one Session section of this session's file, replacing it whole.

    Args:
        workspace_root: The root a caller holds, the launcher's; its Session folder holds the
            file, and a root with no Workspace root writes nothing.
        session_id: The payload's session id. Empty or unsafe writes nothing
            (``reason="unsafe session id"``).
        section: A Session section's name (:data:`shared.SESSION_SECTIONS`); any other name
            writes nothing (``reason="<section> is not a session section"``).
        data: The section's whole new value, or a callable handed the current
            value under the lock that returns it, as for
            :func:`shared.update_section`. A value carrying ``provisional: True``
            is written only over nothing, an unreadable file, or another
            provisional value (Q2/Q7).
        skip_if: Optional predicate on the current value, evaluated under the
            lock; True means write nothing.

    Returns:
        The :class:`WriteOutcome`, with ``previous`` the section's prior value.
        ``reason`` is ``"unchanged"`` when ``skip_if`` held or a provisional
        value met a final one, and ``"no workspace root"`` when the root has
        none.
    """
    outcome = _write_session(workspace_root, session_id, {section: data}, skip_if)
    return replace(outcome, previous=(outcome.previous or {}).get(section))


@_tracks_write_outcome
def update_session_sections(
    workspace_root: str,
    session_id: str,
    sections: dict[str, dict | Callable[[dict | None], dict]],
) -> WriteOutcome:
    """Write several Session sections of this session's file in one locked write.

    ``mcp/indexing-wait.py`` writes ``mcp``, ``lsp`` and ``model`` together this
    way, and ``mcp/indexing-ready.py`` ``lsp`` and ``model`` (ticket 52). The
    provisional rule holds per section: a provisional section over a final one
    is kept back and the rest are written.

    Returns:
        The :class:`WriteOutcome`, with ``previous`` mapping each section named
        to its prior value.
    """
    return _write_session(workspace_root, session_id, sections, None)


@_tracks_write_outcome
def update_session_section_from_hook(
    session_id: str,
    section: str,
    data: dict | Callable[[dict | None], dict],
    *,
    skip_if: Callable[[dict | None], bool] | None = None,
) -> WriteOutcome:
    """:func:`update_session_section` for a hook: resolve the workspace root first.

    The session id is checked before the resolver runs, and the resolver runs
    inside :func:`shared._resolve_root_or_outcome`, so neither an unsafe id nor
    a raising resolver reaches the hook's crash guard.
    """
    if not _validate_session_id(session_id):
        return WriteOutcome(path=None, written=False, reason=UNSAFE_SESSION_ID)
    ws_root, unresolved = _resolve_root_or_outcome()
    if unresolved is not None:
        return unresolved
    return update_session_section(
        str(ws_root), session_id, section, data, skip_if=skip_if
    )


@_tracks_write_outcome
def update_session_sections_from_hook(
    session_id: str, sections: dict[str, dict | Callable[[dict | None], dict]]
) -> WriteOutcome:
    """:func:`update_session_sections` for a hook: resolve the workspace root first."""
    if not _validate_session_id(session_id):
        return WriteOutcome(path=None, written=False, reason=UNSAFE_SESSION_ID)
    ws_root, unresolved = _resolve_root_or_outcome()
    if unresolved is not None:
        return unresolved
    return update_session_sections(str(ws_root), session_id, sections)


def read_session_section_from_hook(session_id: str, section: str) -> dict | None:
    """Read one Session section of this session's file, for a hook deciding whether to act.

    The read beside :func:`update_session_section_from_hook` (Statusline Repair ticket 62).
    A group's file never holds a Session section, because they are filed here, and until 62 no
    hook read one back. The heal of ``mcp`` does (``lib/mcp_heal.py``): it spends a ``ps`` only
    when the cached value is ``down`` or ``unknown``.

    No lock is taken, as for every reader: the atomic replace already prevents a torn read. The
    value can therefore be out of date by the time the caller acts on it, so a caller that then
    writes passes ``skip_if`` and has the write re-check under the lock. An unreadable file is
    never rebuilt here; only a write does that, and reports it.

    Args:
        session_id: The payload's session id. Empty or unsafe reads ``None``.
        section: A Session section's name (:data:`shared.SESSION_SECTIONS`); any other name
            reads ``None``.

    Returns:
        The section dict, or ``None`` when the id is unsafe, the name is not a Session section's,
        no Workspace root resolves, or the file or the section is missing, unreadable or not a
        dict.
    """
    if section not in SESSION_SECTIONS or not _validate_session_id(session_id):
        return None
    ws_root, unresolved = _resolve_root_or_outcome()
    if unresolved is not None:
        return None
    if workspace_root_for(str(ws_root)) is None:
        return None
    try:
        found = _read_cache(session_path_for(str(ws_root), session_id)).data.get(
            section
        )
    except Exception as exc:
        # Best-effort presentation cache: never let a read break the hook, as for
        # :func:`shared.clear_section`. An unreadable file and an absent one are the
        # same thing to a caller that only acts on a value it can see, but the hook's
        # line says the read failed: every caller emits after this read.
        # Imported here, not at the top: neither this package nor hook_utils imports
        # the other at load time (see ``paths.py``).
        from lib.hook_utils import push_warning

        push_warning(
            f"[ivy-statusline] read_session_section_from_hook: the {section} section was not read "
            f"({type(exc).__name__}: {exc}); treated as absent"
        )
        return None
    return found if isinstance(found, dict) else None


def _remove_sections(
    workspace_root: str,
    session_id: str,
    goes: Callable[[str, object], bool],
    trims: dict[str, tuple[str, Callable[[object], object]]] | None = None,
) -> WriteOutcome:
    """Remove the sections ``goes`` selects from this session's file, under its lock.

    The body of both clears: the start-of-launch clear and the clear of one named section.
    A section in ``trims`` is kept, its value replaced by what its function returns.
    ``shared.clear_section`` is the precedent: nothing to remove writes nothing and says so, a
    file :func:`shared._read_cache` rebuilds is written back as the skeleton and reported, and
    nothing raises.

    Args:
        workspace_root: The root a caller holds, the launcher's; its Session folder holds the file.
        session_id: The payload's session id. Empty or unsafe removes nothing
            (``reason="unsafe session id"``).
        goes: Called with each top-level key of the file and its value; True removes it.
        trims: Section name to ``(label, trim)``. ``trim`` is handed the section's value and
            returns the value to keep in its place; one it returns unchanged is left alone, and
            a section ``goes`` removes is not trimmed.

    Returns:
        The :class:`WriteOutcome`, with ``previous`` mapping each removed section to its value
        (``None`` for one that was not a dict), in the file's order, then each trimmed section's
        label to the value it had (``{}`` when only a rebuild happened). ``reason`` is
        ``"nothing to clear"`` when the file is absent or holds nothing to remove or trim, and
        ``"no workspace root"`` when the root has none.
    """
    key = workspace_root_for(workspace_root)
    if key is None:
        return WriteOutcome(path=None, written=False, reason=NO_WORKSPACE_ROOT)
    if not _validate_session_id(session_id):
        return WriteOutcome(path=None, written=False, reason=UNSAFE_SESSION_ID)
    path: Path | None = None
    try:
        path = session_path_for(workspace_root, session_id)
        target = path
        if not target.exists():
            return WriteOutcome(path=target, written=False, reason=NOTHING_TO_CLEAR)

        def _apply() -> WriteOutcome:
            read = _read_cache(target)
            removed = {
                section: value for section, value in read.data.items() if goes(section, value)
            }
            trimmed: dict[str, tuple[str, object, object]] = {}
            for section, (label, trim) in (trims or {}).items():
                if section in removed or section not in read.data:
                    continue
                value = read.data[section]
                kept = trim(value)
                if kept != value:
                    trimmed[section] = (label, value, kept)
            if not removed and not trimmed and not read.rebuilt:
                return WriteOutcome(path=target, written=False, reason=NOTHING_TO_CLEAR)
            for section in removed:
                del read.data[section]
            for section, (_label, _value, kept) in trimmed.items():
                read.data[section] = kept
            read.data["version"] = CACHE_VERSION
            _atomic_write(target, read.data)
            previous = {
                section: value if isinstance(value, dict) else None
                for section, value in removed.items()
            }
            for label, value, _kept in trimmed.values():
                previous[label] = value if isinstance(value, dict) else None
            return read.landed(target, previous)

        return _with_cache_lock(target, _apply)
    except Exception as exc:
        # Best-effort presentation cache: never let it break a hook (ticket 12).
        return _failed(path, exc)


@_tracks_write_outcome
def clear_previous_launch_sections(workspace_root: str, session_id: str) -> WriteOutcome:
    """Remove every server section of this session's file that is not provisional.

    The startup wait's reset at its first look (Statusline Repair ticket 48, landing 36's R4). A
    ``--resume`` begins a new **Launch** of the same session,
    and that launch reads the previous one's file: its ``lsp`` and any final ``mcp`` describe
    servers that died with it. During SessionStart only ``workspace/detect.py`` (a provisional
    ``mcp``) and the startup wait itself write this file, so at the wait's first look every value
    without the marker is the previous launch's. A provisional value stays (36's accepted cost:
    an inherited ``starting`` survives until this launch writes).

    ``claim`` stays whatever its value: it is not a server section, and a new launch of the same
    session still holds its tickets. The session-start read of the claim runs in parallel with
    this clear, so the two meet in either order and neither undoes the other.

    ``specialist`` keeps its name and loses its running list: the name is the specialist
    dispatched last in this session, and no agent of the launch that ended runs in this one. The
    outcome names that part ``running specialists``.

    Args:
        workspace_root: The root a caller holds, the launcher's; its Session folder holds the file.
        session_id: The payload's session id. Empty or unsafe removes nothing
            (``reason="unsafe session id"``).

    Returns:
        The :class:`WriteOutcome`, with ``previous`` mapping each removed section to its value,
        in the file's order, then ``running specialists`` to the ``specialist`` value it trimmed
        (``{}`` when only a rebuild happened). ``reason`` is ``"nothing to clear"`` when the file
        is absent or holds nothing to remove or trim, and ``"no workspace root"`` when the root
        has none.
    """
    return _remove_sections(
        workspace_root,
        session_id,
        lambda section, value: section in SERVER_SECTIONS and not _is_provisional(value),
        trims={SPECIALIST: ("running specialists", without_running)},
    )


@_tracks_write_outcome
def clear_session_section(workspace_root: str, session_id: str, section: str) -> WriteOutcome:
    """Remove one named Session section of this session's file.

    For a section whose absence is itself the value: ``claim`` is removed when the session holds
    no ticket, so a reader that finds no ``claim`` shows none.

    Args:
        workspace_root: The root a caller holds, the launcher's; its Session folder holds the file.
        session_id: The payload's session id. Empty or unsafe removes nothing
            (``reason="unsafe session id"``).
        section: A Session section's name (:data:`shared.SESSION_SECTIONS`); any other name
            removes nothing (``reason="<section> is not a session section"``).

    Returns:
        The :class:`WriteOutcome`, with ``previous`` the removed section's value (``None`` when
        nothing was removed, when it was not a dict, or when only a rebuild happened). ``reason``
        is ``"nothing to clear"`` when the file or the section is absent.
    """
    if section not in SESSION_SECTIONS:
        return WriteOutcome(
            path=None, written=False, reason=f"{section} is not a session section"
        )
    outcome = _remove_sections(workspace_root, session_id, lambda name, _value: name == section)
    return replace(outcome, previous=(outcome.previous or {}).get(section))


@_tracks_write_outcome
def clear_session_section_from_hook(session_id: str, section: str) -> WriteOutcome:
    """:func:`clear_session_section` for a hook: resolve the workspace root first.

    The session id is checked before the resolver runs, as for
    :func:`update_session_section_from_hook`, so neither an unsafe id nor a raising resolver
    reaches the hook's crash guard.
    """
    if not _validate_session_id(session_id):
        return WriteOutcome(path=None, written=False, reason=UNSAFE_SESSION_ID)
    ws_root, unresolved = _resolve_root_or_outcome()
    if unresolved is not None:
        return unresolved
    return clear_session_section(str(ws_root), session_id, section)
