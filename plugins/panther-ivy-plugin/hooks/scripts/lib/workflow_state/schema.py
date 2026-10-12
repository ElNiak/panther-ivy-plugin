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

import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import yaml


ENTRY_KEYS: frozenset[str] = frozenset(
    {"ts", "type", "workflow", "phase", "payload", "event_id", "session_id"}
)


class JournalUnreadableError(Exception):
    """The journal file exists but could not be parsed.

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

    Returns:
        The entry, carrying exactly :data:`ENTRY_KEYS`.
    """
    return {
        "ts": datetime.now(timezone.utc).isoformat(),
        "type": event_type,
        "workflow": workflow,
        "phase": phase,
        "payload": payload,
        "event_id": new_event_id(),
        "session_id": session_id,
    }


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
        The entry list, or ``[]`` when the file does not exist.

    Raises:
        JournalParserMissingError: The file exists and PyYAML here has no C
            parser. Never caught as :class:`JournalUnreadableError` -- see the
            class docstring.
        JournalUnreadableError: The file exists but is unparseable, or parses
            to something other than a list. Callers must not fall back to
            ``[]`` -- see the class docstring.
    """
    path = Path(path)
    if not path.exists():
        return []
    loader = getattr(yaml, "CSafeLoader", None)
    if loader is None:
        raise JournalParserMissingError(
            f"cannot read the workflow journal at {path}: PyYAML "
            f"{yaml.__version__} on {sys.executable} was built without its C "
            "parser (libyaml), which the hooks require; reinstall it from a "
            f"wheel: {sys.executable} -m pip install --force-reinstall "
            "--only-binary=:all: pyyaml"
        )
    try:
        loaded = yaml.load(path.read_text(), Loader=loader)
    except (OSError, yaml.YAMLError) as exc:
        raise JournalUnreadableError(f"cannot parse journal at {path}: {exc}") from exc
    if not isinstance(loaded, list):
        raise JournalUnreadableError(
            f"journal at {path} parsed to {type(loaded).__name__}, expected a list"
        )
    return loaded


def alias_legacy_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """Read a pre-2026-09-21 journal row under its current type name.

    Journal map ticket 13 renamed the turn-end row (``session_end`` ->
    ``turn_end``: its writer is a Stop hook, so the row lands on every turn
    end and never meant "the session ended"). The existing rows are a record
    and are not rewritten; this maps them at the read door instead. A row of
    a retired type (``pending_dispatch``, ``workflow_resumed``,
    ``context_switch``) is read back exactly as written.

    Deliberately NOT applied in :func:`load_entries`: ``rotate_journal`` reads
    through it and dumps the kept half back, so an alias there would rewrite
    history on the next rotation. Callers are the read doors --
    ``journal.py::get_journal_entries`` here, ``_handle_get_journal`` in the
    engine mirror (``ivy_lsp/mcp/tools/workflow_state.py``).

    Args:
        entry: One journal entry as loaded.

    Returns:
        The entry unchanged when nothing applies; otherwise a shallow copy
        carrying the current names, so the caller's list is never mutated.
    """
    if not isinstance(entry, dict) or entry.get("type") != "session_end":
        return entry
    changed = dict(entry)
    changed["type"] = "turn_end"
    return changed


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
        # the unlinked temp inode.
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
