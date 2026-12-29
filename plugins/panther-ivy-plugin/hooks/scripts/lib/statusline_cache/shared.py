"""What a statusline write reports, the must-use check, and how every file is read and written.

The homes of the statusline sections (:class:`Partition` here, ``session.SessionFile`` and
``current_test.CurrentTestFile``) share these: a read that heals an unreadable file, a write
that replaces a file whole, and an ``fcntl`` lock that serialises read-modify-write sequences
across processes. The handle (``handle.py``) is their only caller.

**Every write returns a** :class:`WriteOutcome` and none raises to the hook (the crash guard's
contract): a failure is an outcome with ``written=False`` and a ``reason``, and a file rebuilt
from the skeleton is an outcome with ``rebuilt=True``, so the calling hook's line says what the
write did.

**And the hook has to read it.** Every result a verb of the handle returns is noted, and the
emit layer (``lib/hook_utils/io.py``) asks, at the hook's one emit, for those the hook never
read: :func:`take_unread_writes`. It finds this module by its name in ``sys.modules``.
"""

# pyright: reportMissingTypeArgument=false
from __future__ import annotations

import fcntl
import functools
import inspect
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, NamedTuple, TypeVar

from lib.private_files import make_private_folder, private_opener
from lib.statusline_cache.paths import CACHE_VERSION, _cache_path_for

_T = TypeVar("_T")

# The ``reason`` values a caller can see besides ``write failed: <ExcType>``.
# One reason for no Workspace root, whether the resolver found nothing or found
# a root with no ``protocol-testing/`` at or above it (Statusline Repair ticket
# 18, plan-time ruling P1). It read ``no workspace`` until then, and the
# glossary's **Workspace** is the group selection.
NO_WORKSPACE_ROOT = "no workspace root"
NOTHING_TO_WRITE = "nothing to write"
NOTHING_TO_CLEAR = "nothing to clear"
# A ``skip_if`` write whose predicate held under the lock: nothing was written.
UNCHANGED = "unchanged"
UNSAFE_SESSION_ID = "unsafe session id"


@dataclass(frozen=True)
class WriteOutcome:
    """What one statusline write did, for the calling hook to report.

    The hook composes its ``systemMessage`` from these fields at the emit site:
    ``recorded <x> to <path>`` only when ``written``, otherwise ``<x> not
    recorded (<reason>)``, and :attr:`rebuild_clause` after it. The T1 text
    stays a literal at the emit site because the write-discipline lint follows
    string assignments, not return values; the rebuild clause is not T1, so it
    is composed once, here.

    Attributes:
        path: The file the write targeted, whether or not it landed. ``None``
            when no Workspace root resolved, when nothing was asked of the
            write, or when resolving the path itself failed.
        written: True only when the new content reached ``path``.
        reason: Why nothing was written: ``"no workspace root"``, ``"nothing to
            write"``, ``"nothing to clear"``, ``"unchanged"``, ``"unsafe
            session id"`` (a section of the session's own files), ``"write
            failed: <ExcType>"``, or a refusal that names the section.
            ``None`` when written.
        previous: What was there, as read under the lock: each section the
            write named, or the clear removed, mapped to its prior value
            (``None`` when absent or not a dict). ``None`` when no file was
            looked at. A rebuilt file had no readable prior values, so they
            read ``None``. :meth:`prior` gives one section's.
        rebuilt: True when an EXISTING file was unparseable, not a JSON object,
            or of another ``version``, and was replaced by a fresh skeleton
            carrying this write. A missing file is not a rebuild, and a rebuild
            whose write then failed replaced nothing, so it reads False.
        sections_lost: How many non-``version`` top-level keys the rebuild
            dropped: ``0`` when nothing was rebuilt or the body was not an
            object, the count for another version's object, ``None`` when the
            file was unparseable and its keys cannot be counted.
    """

    path: Path | None
    written: bool
    reason: str | None = None
    previous: dict | None = None
    rebuilt: bool = False
    sections_lost: int | None = 0

    def __getattribute__(self, name: str):
        """Note a read of ``written``, ``reason`` or ``rebuild_clause`` (ticket 39).

        A frozen dataclass's fields are plain attributes, so nothing else can
        observe a read of them; this leaves every constructor and caller as it
        was. ``previous``, ``path``, ``rebuilt`` and ``sections_lost`` mark
        nothing: reading them says nothing about what the line said.
        """
        if name in _READ_FIELDS:
            _mark_read(self, name)
        return object.__getattribute__(self, name)

    def prior(self, section: str) -> dict | None:
        """The value ``section`` had before this write.

        Args:
            section: A section the write or the clear named.

        Returns:
            Its prior value, or ``None`` when there was none to read.
        """
        return (self.previous or {}).get(section)

    @property
    def rebuild_clause(self) -> str:
        """The clause a hook's line gains when this write rebuilt a cache file.

        Ticket 06's rulings Q2 and Q7: the self-heal stays, and the loss is on
        the calling hook's line.

        Returns:
            ``"; replaced unreadable cache at <path>, N section(s) lost"``, or
            ``"…, its contents lost"`` when the file was unparseable and its
            sections cannot be counted; ``""`` when nothing was rebuilt.
        """
        if not self.rebuilt:
            return ""
        lost = (
            f"{self.sections_lost} section(s) lost"
            if self.sections_lost is not None
            else "its contents lost"
        )
        return f"; replaced unreadable cache at {self.path}, {lost}"


# --- The must-use check (Statusline Repair ticket 39) -----------------------
#
# Ticket 30's rulings (user): a result counts as read once the hook reads
# ``written``, ``reason`` or ``rebuild_clause``, and a result that rebuilt a
# cache file must also have its ``rebuild_clause`` read (ruling 4). The emit
# layer reports one that was not as a ``WARN:`` on the hook's line (ruling 5).
# The dependency stays one-way: this module imports nothing from
# ``lib.hook_utils``, and ``io.py`` finds it through ``sys.modules`` only.

#: The words every report of an unread result carries, so a test can find them.
UNREAD_WRITE_MARK = "write result unread"

_READ_FIELDS = frozenset({"written", "reason", "rebuild_clause"})


class UnreadWrite(NamedTuple):
    """A returned result its hook never read, as the emit layer reports it.

    Attributes:
        sections: The section(s) the call named, joined with ``+`` as the T1
            lines join them (``mcp+lsp``); ``?`` for a call that names none.
        rebuilt: True when the write rebuilt a cache file, so the line owed
            :attr:`WriteOutcome.rebuild_clause`.
        path: The file the write targeted, as :attr:`WriteOutcome.path`.
    """

    sections: str
    rebuilt: bool
    path: Path | None


class _Noted:
    """One returned result, held strongly, with its sections and what was read."""

    __slots__ = ("outcome", "sections", "read", "taken")

    def __init__(self, outcome: WriteOutcome, sections: str) -> None:
        self.outcome = outcome
        self.sections = sections
        self.read: set[str] = set()
        self.taken = False

    def unread(self) -> bool:
        if not self.read:
            return True
        return bool(self.outcome.rebuilt) and "rebuild_clause" not in self.read


# Keyed by ``id()`` because a ``WriteOutcome`` cannot be hashed (``previous``
# is a dict), and holding the result STRONGLY: a hook that discards its result
# drops the last other reference to it, which is the very case to report. A
# hook is one short process, so nothing accumulates; the suite resets it per
# test (``tests/conftest.py``).
_NOTED: dict[int, _Noted] = {}


def _mark_read(outcome: WriteOutcome, name: str) -> None:
    entry = _NOTED.get(id(outcome))
    if entry is not None and entry.outcome is outcome:
        entry.read.add(name)


def _sections_named(signature: inspect.Signature, args: tuple, kwargs: dict) -> str:
    """The section(s) a verb was asked for: its ``section`` or ``sections`` argument."""
    asked = signature.bind(*args, **kwargs).arguments
    if "section" in asked:
        return str(asked["section"])
    return "+".join(str(name) for name in asked.get("sections") or ()) or "?"


def _tracks_write_outcome(fn: Callable[..., WriteOutcome]) -> Callable[..., WriteOutcome]:
    """Note the result a verb of the handle returns to its caller.

    Applied to every verb that returns a :class:`WriteOutcome`, and to nothing a verb
    calls, so that one call leaves one note;
    ``tests/test_statusline_write_result_check.py`` holds each of them to it,
    so a verb added later cannot return untracked.
    """
    signature = inspect.signature(fn)

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        outcome = fn(*args, **kwargs)
        _NOTED[id(outcome)] = _Noted(outcome, _sections_named(signature, args, kwargs))
        return outcome

    wrapper._tracks_write_outcome = True  # type: ignore[attr-defined]
    return wrapper


def take_unread_writes() -> list[UnreadWrite]:
    """Hand over every noted result the hook has not read, each once.

    The emit layer calls this at the hook's emit, and ``run_hook_main`` again
    after ``main`` returns, so a result is reported where it was first found
    unread and never twice.

    Returns:
        One :class:`UnreadWrite` per unread result not taken before, oldest
        first.
    """
    unread: list[UnreadWrite] = []
    for entry in _NOTED.values():
        if entry.taken or not entry.unread():
            continue
        entry.taken = True
        unread.append(
            UnreadWrite(entry.sections, bool(entry.outcome.rebuilt), entry.outcome.path)
        )
    return unread


def forget_write_results() -> None:
    """Drop every noted result. For a test process, which runs many hooks' writes."""
    _NOTED.clear()


def _failed(path: Path | None, exc: BaseException) -> WriteOutcome:
    """The outcome of a write that raised: nothing landed, and why."""
    return WriteOutcome(path=path, written=False, reason=f"write failed: {type(exc).__name__}")


class _CacheRead(NamedTuple):
    """What :func:`_read_cache` found: the body to write back, and any rebuild."""

    data: dict
    rebuilt: bool = False
    sections_lost: int | None = 0
    #: The body of a file of another ``version``, which ``data`` stands in for.
    other_version: dict | None = None

    def landed(self, path: Path, previous: dict | None) -> WriteOutcome:
        """The outcome of a write of ``data`` to ``path`` that completed."""
        return WriteOutcome(
            path=path,
            written=True,
            previous=previous,
            rebuilt=self.rebuilt,
            sections_lost=self.sections_lost,
        )


# Top-level keys of a cache file that are not sections: the schema version and
# ``root``, the Workspace root the file is keyed on, stamped by every write so
# the SessionStart sweep can tell a dead workspace's directory from a live one.
# A rebuild does not count them as sections lost, and no section takes a name
# of theirs.
_FILE_KEYS = frozenset({"version", "root"})


def _read_cache(path: Path) -> _CacheRead:
    """Read the cache JSON, or a fresh skeleton if missing or unreadable as a cache.

    Assumes the caller already holds the sibling ``statusline.json.lock``
    exclusive lock; no per-file lock is taken here because ``os.replace``
    atomicity already prevents torn reads of the JSON body.

    The skeleton self-heal stays (ticket 06 Q2); what changed is that it is
    reported. A file that exists but is unparseable (``ValueError``: a JSON
    error or bytes that are not text), not a JSON object, or of another
    ``version`` (absent included) comes back ``rebuilt``, with the count of the
    sections it held (keys outside :data:`_FILE_KEYS`) — ``None`` for an
    unparseable one, whose keys cannot be counted. A missing file is not a
    rebuild. Any other ``OSError``
    on an existing file (it cannot be read) is raised, not rebuilt over: a
    writer that replaced a file it could not see would destroy it unread.

    Returns:
        A :class:`_CacheRead`; readers use its ``data`` alone.
    """
    try:
        with open(path) as f:
            data = json.load(f)
    except FileNotFoundError:
        return _CacheRead({"version": CACHE_VERSION})
    except ValueError:
        return _CacheRead({"version": CACHE_VERSION}, rebuilt=True, sections_lost=None)
    if not isinstance(data, dict):
        return _CacheRead({"version": CACHE_VERSION}, rebuilt=True)
    if data.get("version") != CACHE_VERSION:
        lost = sum(1 for key in data if key not in _FILE_KEYS)
        return _CacheRead(
            {"version": CACHE_VERSION},
            rebuilt=True,
            sections_lost=lost,
            other_version=data,
        )
    return _CacheRead(data)


def _atomic_write(path: Path, data: dict) -> None:
    """Write ``data`` to ``path`` atomically via tempfile + rename.

    Assumes the caller holds the sibling ``statusline.json.lock`` exclusive
    lock. The ``os.replace`` at the end is itself atomic, so readers without
    the lock still observe either the pre-write or post-write file — never a
    partial write.

    Raises whatever the write raised, after unlinking the temp file. It caught
    ``OSError`` alone and swallowed it until ticket 12, so a ``TypeError`` from
    ``json.dump`` left a ``.statusline-*.json.tmp`` beside the cache and a
    failed write looked, to every caller, like one that landed.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=".statusline-", suffix=".json.tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        # Any exception, not only OSError: the temp file is garbage whatever
        # interrupted it. Re-raised, so the caller reports the failure.
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _with_cache_lock(
    path: Path, fn: Callable[[], _T], *, opener: Callable[[str, int], int] | None = None
) -> _T:
    """Run ``fn()`` while holding an exclusive lock on a sibling lockfile.

    Cross-process serialization of the read-modify-write sequence. Without
    this, two hooks firing in the same Claude turn (e.g. SessionStart +
    PreToolUse) could each read an empty cache, each merge only their own
    section, and each overwrite the other's section via ``os.replace`` —
    silently losing updates.

    Args:
        path: Cache file path. The lock is taken on ``<path>.lock``.
        fn: Zero-arg callable executed while the lock is held.
        opener: What opens the lockfile, as ``open`` takes it.

    Returns:
        Whatever ``fn`` returns.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_suffix(path.suffix + ".lock")
    with open(lock_path, "a", opener=opener) as lockf:
        fcntl.flock(lockf.fileno(), fcntl.LOCK_EX)
        try:
            return fn()
        finally:
            fcntl.flock(lockf.fileno(), fcntl.LOCK_UN)


def _with_session_file_lock(path: Path, fn: Callable[[], _T]) -> _T:
    """:func:`_with_cache_lock` for a file in a Session folder, which only its owner reads.

    Args:
        path: The session's file, at the top level of its Session folder.
        fn: Zero-arg callable executed while the lock is held.

    Returns:
        Whatever ``fn`` returns.
    """
    make_private_folder(path.parent)
    return _with_cache_lock(path, fn, opener=private_opener)


class Partition:
    """The home of a per-protocol section: the workspace's cache file for the group.

    Two sessions of one workspace that selected the same group share the file, so it is keyed on
    the Workspace root and the group, and no session is named. The renderer's
    ``statusline_cache_path`` computes the same path.
    """

    per_session = False
    #: The hook that clears a section decides by what it read in the file, and a clear is also
    #: what heals a file of another version, so its read must see such a file's sections.
    reads_other_versions = True
    locked = staticmethod(_with_cache_lock)
    load = staticmethod(_read_cache)

    @staticmethod
    def path(root: str, session_id: str, group: str) -> Path:
        """The group's cache file under ``root``'s Workspace root."""
        return _cache_path_for(root, group)

    @staticmethod
    def sections(body: dict, group: str) -> dict:
        """The part of ``body`` that maps section names to values: all of it."""
        return body

    @staticmethod
    def stamp(body: dict, key: str) -> None:
        """Mark ``body`` with its version and the Workspace root its directory's name hashes."""
        body["version"] = CACHE_VERSION
        body["root"] = key
