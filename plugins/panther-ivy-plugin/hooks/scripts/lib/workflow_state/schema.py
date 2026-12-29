"""Single load/serialize surface for the workflow journal.

Both the plugin hooks and ivy-lsp's MCP tool append to the same
``workflow-journal.yaml``. This module owns the plugin-side entry envelope
so ``journal.py`` (writer) and ``render-project-md.py`` (reader) cannot
drift apart again -- they previously disagreed about the root shape, the
gate field's location, and whether ``event_id`` existed at all.

The on-disk root stays a bare YAML list: 826 live entries and 7 archives
already use it, so the reader adapts to the corpus rather than the reverse.
"""

from __future__ import annotations

import contextlib
import os
import sys
import tempfile
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import yaml


ENTRY_KEYS: frozenset[str] = frozenset(
    {"ts", "type", "workflow", "phase", "payload", "event_id", "session_id"}
)

#: What reading and parsing a YAML file raises when the file cannot be used. The safe loaders raise
#: more than ``YAMLError``: ``ValueError`` for text that is not UTF-8, a month 99 or an ``!!int``
#: that is no number, ``AttributeError``, ``LookupError`` and ``TypeError`` for a tag whose value
#: it cannot take (``!!timestamp x``, ``!!bool x``, an empty ``!!int``, ``!!timestamp {=: 1}``),
#: ``OverflowError`` for a base-60 number too large for a float, and ``RecursionError`` for very
#: deep nesting (the pure-Python parser only; the C parser reads it).
#: A reader that calls such a file unreadable is to catch this list, around the read and the parse
#: alone: around more, it would hide a fault of the code.
UNREADABLE_YAML: tuple[type[Exception], ...] = (
    OSError,
    ValueError,
    yaml.YAMLError,
    AttributeError,
    LookupError,
    TypeError,
    OverflowError,
    RecursionError,
)


class JournalUnreadableError(Exception):
    """The journal file, or a link in its place, exists but could not be read.

    Raised rather than returning ``[]``: a caller that treats an unreadable
    journal as empty overwrites it on the next append. That path silently
    replaced 826 live entries with one.
    """


class JournalParserMissingError(Exception):
    """PyYAML here was built without its C parser, which the reader requires.

    Deliberately not a :class:`JournalUnreadableError` and never caught as one:
    ``append_journal_event`` renames an unreadable journal aside and starts a
    fresh one, so treating a missing parser as a corrupt file would move every
    healthy journal out of the way at its next append. The file is fine; the
    install is not, and the message says how to fix it.
    """


def new_event_id() -> str:
    """Mint a journal event id.

    A random 12-hex-char id rather than a counter or list position: two
    independent processes append to one file with no coordination, and the
    id must survive ``rotate_journal`` renumbering. Mirrors the 12-char
    ``record_id`` convention in journaling-contract.md §3.
    """
    return uuid4().hex[:12]


def build_entry(
    event_type: str,
    payload: dict,
    workflow: str | None,
    phase: str | None,
    session_id: str | None = None,
    *,
    event_id: str | None = None,
) -> dict[str, Any]:
    """Construct one journal entry in the canonical envelope shape.

    Args:
        event_type: One of the registered event types.
        payload: Type-specific event data.
        workflow: The workflow the row belongs to, or None.
        phase: Its phase, or None.
        session_id: The bare Claude Code session id of the session that wrote
            the row -- the hook payload's id via ``payload_session_id``, never
            an ambient fallback -- or None when the writer has none (journal
            map ticket 02). The journal is shared between sessions, so a reader
            treats None as "not mine"; it is never the string ``"unknown"``.
        event_id: The row's id, minted by the caller with :func:`new_event_id`
            when it must cite the row it is writing; None mints one here.

    Returns:
        The entry, carrying exactly :data:`ENTRY_KEYS`.
    """
    return {
        "ts": datetime.now(timezone.utc).isoformat(),
        "type": event_type,
        "workflow": workflow,
        "phase": phase,
        "payload": payload,
        "event_id": event_id or new_event_id(),
        "session_id": session_id,
    }


def leads_nowhere(path: Path) -> bool:
    """Whether *path* is a link that leads nowhere.

    A reader that meets ``FileNotFoundError`` asks it of the file and of the folders above it:
    behind such a link a file cannot be read, and it is not missing.

    Args:
        path: A file or a folder.

    Returns:
        True for a link whose target does not exist, or that leads back to itself; False
        for anything that is there, and for a path where nothing is.
    """
    return path.is_symlink() and not path.exists()


def load_entries(path: Path) -> list[dict[str, Any]]:
    """Read journal entries.

    Entries predating ``event_id`` load unchanged; callers must tolerate a
    missing key rather than backfilling, which would rewrite history.

    The file is parsed with PyYAML's C parser, with no fallback: the
    pure-Python parser takes about twenty times as long on a journal near its
    rotation size, and a turn end reads the active journal several times. The
    parser is looked up here, at the read, never at import: hook scripts import
    this package before their crash guard is in place, so a missing parser
    found at import would end the script with nothing reported.

    Args:
        path: Path to the journal file.

    Returns:
        The entry list, or ``[]`` when the file does not exist. A link that
        leads nowhere, on the file or on its folder, is not a missing file.

    Raises:
        JournalParserMissingError: The file exists and PyYAML here has no C
            parser. Never caught as :class:`JournalUnreadableError` -- see the
            class docstring.
        JournalUnreadableError: The file cannot be reached or read, a link on
            it or on its folder leads nowhere, or the file is not UTF-8, is
            unparseable, holds a value that YAML cannot build (a month 99),
            or parses to something other than a list. Callers must not fall
            back to ``[]`` -- see the class docstring.
    """
    path = Path(path)
    try:
        path.stat()
    except OSError as exc:
        if isinstance(exc, FileNotFoundError) and not any(
            leads_nowhere(p) for p in (path.parent, path)
        ):
            return []
        raise JournalUnreadableError(f"cannot read journal at {path}: {exc}") from exc
    loader = getattr(yaml, "CSafeLoader", None)
    if loader is None:
        raise JournalParserMissingError(
            f"cannot read the workflow journal at {path}: PyYAML "
            f"{yaml.__version__} at {yaml.__file__} on {sys.executable} was built without its C "
            "parser (libyaml), which the hooks require. The wheels on PyPI have "
            "it; to make uv fetch PyYAML again: uv cache clean pyyaml"
        )
    try:
        loaded = yaml.load(path.read_text(encoding="utf-8"), Loader=loader)
    except UNREADABLE_YAML as exc:
        raise JournalUnreadableError(
            f"cannot parse journal at {path}: {type(exc).__name__}: {exc}"
        ) from exc
    if not isinstance(loaded, list):
        raise JournalUnreadableError(
            f"journal at {path} parsed to {type(loaded).__name__}, expected a list"
        )
    return loaded


def readable_rows(entries: Iterable[Any] | None) -> list[dict[str, Any]]:
    """The rows of a journal that a reader can use, each with a payload to read.

    A journal that was edited by hand can hold any value as a row, and any value as a
    payload. A row that is no mapping, or whose payload is another value than a mapping, is
    left out, and nothing is said of it. A null or absent payload is an empty one: the row is
    given, as a copy, with ``{}``. A reader that wants what the newest row of a type says
    passes over an empty payload, so that such a row hides no good one before it.

    The hooks and scripts that read the journal take their rows through this. What writes or
    archives the journal does not, nor what follows a citation to one row: those keep each
    row as it stands.

    Args:
        entries: The rows as :func:`load_entries` returned them, or None for no rows. They
            are not changed.

    Returns:
        The rows that can be read, in their order.
    """
    rows = []
    for row in entries or ():
        if not isinstance(row, dict):
            continue
        payload = row.get("payload")
        if payload is None:
            rows.append({**row, "payload": {}})
        elif isinstance(payload, dict):
            rows.append(row)
    return rows


def dump_entries(path: Path, entries: list[dict[str, Any]]) -> None:
    """Write journal entries as a bare YAML list, atomically.

    Thin wrapper over :func:`dump_yaml_atomic`; see that function for why the
    write must not go through ``open(path, "w")``.

    Args:
        path: Destination journal path.
        entries: Entries to write.
    """
    dump_yaml_atomic(path, entries)


def dump_yaml_atomic(path: Path, data: Any) -> None:
    """Serialize ``data`` to ``path`` as YAML, atomically.

    Serializes to a temp file in the same directory and ``os.replace``s it
    into position. ``open(path, "w")`` truncates before the bytes land, so a
    crash, a full disk, or a serialization error leaves the file empty -- and
    any concurrent reader in that window sees an empty file rather than the
    previous contents. Same-directory placement keeps the rename on one
    filesystem, which is what makes it atomic.

    The window is not theoretical for either caller. The journal's readers
    treat an empty file as unreadable. The active-workflow file is written by
    a PostToolUse hook that fires in the same parallel batch as
    ``render/project-md.py``, which reads that file to derive PROJECT.md's
    ``mode``/``phase`` -- a truncated read there renders ``mode: idle`` while a
    workflow is active, and the next session's Phase 1 scan then cold-starts
    instead of warm-resuming.

    Args:
        path: Destination path.
        data: Any YAML-serializable value (the journal writes a list, the
            active-workflow file a mapping).

    Raises:
        OSError: The file was not written; what stood at *path* is as it was.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=path.name + ".", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w") as f:
            yaml.safe_dump(data, f, default_flow_style=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
        # Syncing the file is not enough: the rename lives in the directory,
        # so without this a crash can leave the directory entry pointing at
        # the unlinked temp inode. The file is in place by now, so a directory
        # that cannot be opened (write and search permission only) or synced
        # is no failed write.
        with contextlib.suppress(OSError):
            dir_fd = os.open(str(path.parent), os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
