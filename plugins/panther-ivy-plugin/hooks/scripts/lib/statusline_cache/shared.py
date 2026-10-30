"""Shared (workspace-scoped) statusline cache writer and readers.

Handles the active_group-keyed ``statusline.json`` file with fcntl locking
for cross-process serialization of read-modify-write sequences.

The partition a section lands in is decided here, by section name, not by the
caller: see :data:`WORKSPACE_WIDE_SECTIONS` and :func:`_group_for_section`.

**Every write function returns a** :class:`WriteOutcome` (Statusline Repair
map, ticket 12, from ticket 06's rulings Q2 and Q7). Until then each returned
``None`` and swallowed every exception, so a hook invented the path it cited
and said ``recorded … to <path>`` whether or not the write landed; and
:func:`_read_cache` rebuilt an unreadable file from ``{"version": 1}`` without
telling anyone, dropping its other sections. None of them raises to the hook
(the crash guard's contract): a failure is an outcome with ``written=False``
and a ``reason``, and a rebuild is an outcome with ``rebuilt=True``.

**And the hook has to read it** (Statusline Repair ticket 39, from ticket 30's
rulings). Every result a public writer returns is noted, and the emit layer
(``lib/hook_utils/io.py``) asks, at the hook's one emit, for those the hook
never read: :func:`take_unread_writes`. Until then nothing checked, per site,
that a line said what its write did.
"""

# pyright: reportMissingTypeArgument=false
from __future__ import annotations

import fcntl
import functools
import inspect
import json
import os
import tempfile
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, NamedTuple, TypeVar

from lib.statusline_cache.paths import (
    CACHE_VERSION,
    _DEFAULT_GROUP,
    _normalize_active_group,
    cache_path_for,
    workspace_root_for,
)
from lib.workspace_root import launcher_workspace_root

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
            write, or when resolving the path itself failed. For a write
            spanning more than one partition, the first partition's file.
        written: True only when the new content reached ``path`` (for a
            multi-partition write, every partition's file).
        reason: Why nothing was written: ``"no workspace root"``, ``"nothing to
            write"``, ``"nothing to clear"``, ``"unsafe session id"``
            (per-session writes), or ``"write failed: <ExcType>"``. ``None`` when written.
        previous: What the write replaced, as read under the lock. A
            single-section write (:func:`update_section`, :func:`clear_section`,
            :func:`update_from_hook`) gives that section's prior value, or
            ``None`` when it was absent or not a dict. A multi-section write
            (:func:`update_sections`, the current-test file) gives a dict mapping each
            section written to its prior value (``None`` when absent). A
            rebuilt file had no readable prior values, so they read ``None``.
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
        sections: The section(s) the write named, joined with ``+`` as the T1
            lines join them (``mcp+lsp``); ``?`` when they could not be read
            from the call.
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

# How many public writers are on the stack. Only the outermost call notes its
# result: the ``_from_hook`` writers call other public writers, and the
# library copies a result with ``replace`` before returning it.
_depth = 0


def _mark_read(outcome: WriteOutcome, name: str) -> None:
    entry = _NOTED.get(id(outcome))
    if entry is not None and entry.outcome is outcome:
        entry.read.add(name)


def _sections_named(signature: inspect.Signature, args: tuple, kwargs: dict) -> str:
    """The section(s) a writer was asked to write: its ``section`` or ``sections`` argument."""
    try:
        bound = signature.bind_partial(*args, **kwargs).arguments
        if "section" in bound:
            return str(bound["section"])
        sections = bound.get("sections")
        if isinstance(sections, dict) and sections:
            return "+".join(str(name) for name in sections)
    except TypeError:
        # The only error expected here: ``bind_partial`` rejecting a call that does
        # not fit the writer's declared signature. Anything else is a defect and
        # reaches the hook's crash guard rather than reading as an unnamed write.
        pass
    return "?"


def _tracks_write_outcome(fn: Callable[..., WriteOutcome]) -> Callable[..., WriteOutcome]:
    """Note the result a public writer returns to its caller.

    Applied to every public function that returns a :class:`WriteOutcome`;
    ``tests/test_statusline_write_result_check.py`` holds every such name in
    ``__all__`` to it, so a writer added later cannot return untracked.
    """
    signature = inspect.signature(fn)

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        global _depth
        _depth += 1
        try:
            outcome = fn(*args, **kwargs)
        finally:
            _depth -= 1
        if _depth == 0 and isinstance(outcome, WriteOutcome):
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
    global _depth
    _NOTED.clear()
    _depth = 0


def _failed(path: Path | None, exc: BaseException) -> WriteOutcome:
    """The outcome of a write that raised: nothing landed, and why."""
    return WriteOutcome(path=path, written=False, reason=f"write failed: {type(exc).__name__}")


class _CacheRead(NamedTuple):
    """What :func:`_read_cache` found: the body to write back, and any rebuild."""

    data: dict
    rebuilt: bool = False
    sections_lost: int | None = 0

    def landed(self, path: Path, previous: dict | None) -> WriteOutcome:
        """The outcome of a write of ``data`` to ``path`` that completed."""
        return WriteOutcome(
            path=path,
            written=True,
            previous=previous,
            rebuilt=self.rebuilt,
            sections_lost=self.sections_lost,
        )


_SECTIONS_WITH_TIMESTAMP = frozenset({"mcp", "lsp", "model"})

# Top-level keys of a cache file that are not sections: the schema version and,
# since Statusline Repair ticket 18 (09 Q3), ``root`` -- the Workspace root the
# file is keyed on, stamped by every write so the SessionStart sweep can tell a
# dead workspace's directory from a live one. A rebuild does not count them as
# sections lost, and 08's replace rule never touches them.
_FILE_KEYS = frozenset({"version", "root"})

# Sections that describe the workspace itself rather than one protocol
# selection: there is one root per workspace, so a session in ``bgp`` and a
# session in ``quic`` are looking at the same fact. It is filed in the
# ``_DEFAULT_GROUP`` partition whatever the selection (hook-review ticket 39,
# R2 of ticket 19). ``workflow`` and ``test_file`` are per-protocol and stay
# in the selected group's partition. ``mcp`` and ``lsp`` were workspace-wide
# too, on the premise of one server per workspace, until Statusline Repair
# ticket 19 made them Session sections (below).
WORKSPACE_WIDE_SECTIONS = frozenset({"workspace"})

# Sections that describe this session's own servers, filed in the session's
# file (``lib/statusline_cache/session.py``) whatever group is selected
# (Statusline Repair ticket 10, Q1, Q5 and Q9, landed by ticket 19). Every
# writer and reader of this module refuses them, so a stray caller cannot file
# a server's status under a group, where the renderer no longer looks.
# ``model`` -- the MCP server's semantic model -- joined them with Statusline
# Repair ticket 52 (51's R1): the model is this session's server's too.
SERVER_SECTIONS = frozenset({"mcp", "lsp", "model"})

# Every section filed in the session's file: the server sections, ``claim``, the
# tickets the session holds, and ``selection``, the workspace the session has
# selected (``group``, ``""`` for none, and ``set_by``), from which the renderer
# takes its partition key. This module's writers and readers refuse all of them.
# ``claim`` and ``selection`` are named apart from the server sections because
# neither is a reading of a launch's servers: a new launch of the same session
# starts with no server section and still holds its tickets and its selection.
# ``specialist`` is the specialist the bar names and the agents running: not a
# server reading either, so a new launch keeps its name and only empties what
# runs (``specialist.py``).
SESSION_SECTIONS = SERVER_SECTIONS | {"claim", "selection", "specialist"}


def _session_section_refused(sections) -> "WriteOutcome | None":
    """The outcome refusing a write that names a Session section, or ``None``.

    Args:
        sections: The section names the caller would write or clear.

    Returns:
        ``written=False, reason="<section> is a session section"`` for the
        first one found; ``None`` when there is none.
    """
    for section in sections:
        if section in SESSION_SECTIONS:
            return WriteOutcome(
                path=None, written=False, reason=f"{section} is a session section"
            )
    return None


def _group_for_section(section: str, active_group: str | None) -> str | None:
    """Return the partition a section's read or write belongs in.

    Args:
        section: Top-level cache key.
        active_group: The caller's ``ivy_workspace`` selection, if any.

    Returns:
        :data:`_DEFAULT_GROUP` for a section in
        :data:`WORKSPACE_WIDE_SECTIONS`, else ``active_group`` unchanged (which
        ``cache_path_for`` normalizes).
    """
    if section in WORKSPACE_WIDE_SECTIONS:
        return _DEFAULT_GROUP
    return active_group


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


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
        return _CacheRead({"version": CACHE_VERSION}, rebuilt=True, sections_lost=lost)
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


def _with_cache_lock(path: Path, fn: Callable[[], _T]) -> _T:
    """Run ``fn()`` while holding an exclusive lock on a sibling lockfile.

    Cross-process serialization of the read-modify-write sequence. Without
    this, two hooks firing in the same Claude turn (e.g. SessionStart +
    PreToolUse) could each read an empty cache, each merge only their own
    section, and each overwrite the other's section via ``os.replace`` —
    silently losing updates.

    Args:
        path: Cache file path. The lock is taken on ``<path>.lock``.
        fn: Zero-arg callable executed while the lock is held.

    Returns:
        Whatever ``fn`` returns.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_suffix(path.suffix + ".lock")
    with open(lock_path, "a") as lockf:
        fcntl.flock(lockf.fileno(), fcntl.LOCK_EX)
        try:
            return fn()
        finally:
            fcntl.flock(lockf.fileno(), fcntl.LOCK_UN)


def _write_sections(path: Path, sections: dict, root: str | None) -> WriteOutcome:
    """Write ``sections`` into the file at ``path``, each replacing its prior value.

    The one write every section writer shares; the lock is held. **A section
    write replaces the whole section** (Statusline Repair ticket 08, Q1, landed
    by 17): the prior section's keys are not kept, so a key one write set
    cannot outlive the state it described — ``mcp.last_error`` beside
    ``status: up`` was the case. Until 17 the fields were laid over the prior
    dict. A writer that must keep part of a section builds the whole value from
    the current one under the lock (:func:`update_section`'s callable ``data``).
    The file's other sections are untouched. A section in
    :data:`_SECTIONS_WITH_TIMESTAMP` is re-stamped unless ``sections`` supplies
    its own ``last_checked_at`` (39 R5).

    **A cache file is stamped with** ``root`` (ticket 09 Q3, landed by 18):
    the Workspace root its directory's name hashes, as a top-level key beside
    ``version`` and never a section. Every cache writer stamps, so every file
    of a cache directory is evidence for the SessionStart sweep; until 18 only
    ``workspace/detect.py``'s ``workspace.root`` was, and a directory another
    writer made could never be judged. The session file, in a Session folder
    that already lies under one root, is written with no stamp.

    Args:
        path: The cache or session file, its lock held.
        sections: Section name to the section's whole new value.
        root: The Workspace root ``path`` is keyed on, stamped into the file;
            ``None`` writes no stamp.

    Returns:
        The landed outcome, with ``previous`` mapping each section written to
        its prior value (``None`` when absent or not a dict).
    """
    read = _read_cache(path)
    cache = read.data
    previous: dict = {}
    for section, data in sections.items():
        existing = cache.get(section)
        previous[section] = existing if isinstance(existing, dict) else None
        written = dict(data)
        if section in _SECTIONS_WITH_TIMESTAMP and "last_checked_at" not in data:
            written["last_checked_at"] = _now_iso()
        cache[section] = written
    cache["version"] = CACHE_VERSION
    if root is not None:
        cache["root"] = root
    _atomic_write(path, cache)
    return read.landed(path, previous)


@_tracks_write_outcome
def update_sections(
    workspace_root: str,
    sections: dict,
    *,
    active_group: str | None = None,
) -> WriteOutcome:
    """Atomically write multiple sections into the cache in one write.

    Each section replaces its prior value whole (ticket 08 Q1; see
    :func:`_write_sections`). Hooks that touch several sections at once (e.g. seeding both
    ``workspace`` and ``mcp`` at SessionStart) should use this rather than
    calling :func:`update_section` repeatedly — it avoids re-reading the cache
    file per section, collapses the work into one lock acquisition, and hands
    back one outcome to report.

    A mapping that mixes workspace-wide and per-protocol sections is split by
    :func:`_group_for_section` into one locked write per partition, so the
    atomicity promise holds per file: two files, two locks, and neither
    partition can see the other's half-written state. The outcome then
    aggregates them: ``path`` is the first partition's file, ``written`` holds
    only when every partition's write landed (a failure stops the rest, as it
    always has, and names the failing file), ``previous`` covers every section
    written, ``rebuilt`` holds when any file was rebuilt, and ``sections_lost``
    sums the rebuilds (``None`` when any was uncountable).

    Args:
        workspace_root: The root a caller holds; the write is keyed on its
            Workspace root (:func:`workspace_root_for`).
        sections: Mapping from section name to the section's whole new value.
            Sections in :data:`_SECTIONS_WITH_TIMESTAMP` receive
            ``last_checked_at`` automatically when not supplied. An empty name
            or a non-dict value is skipped.
        active_group: The current ``ivy_workspace`` selection. When ``None``
            the per-protocol sections go to the :data:`_DEFAULT_GROUP`
            partition; the workspace-wide ones always do.

    Returns:
        The :class:`WriteOutcome`, with ``previous`` a dict of section to prior
        value. ``reason`` is ``"no workspace root"`` when the root has none
        (nothing is written, ticket 09 Q6) and ``"nothing to write"`` when no
        section survives the filter above.
    """
    key = workspace_root_for(workspace_root)
    if key is None:
        return WriteOutcome(path=None, written=False, reason=NO_WORKSPACE_ROOT)
    refused = _session_section_refused(sections or {})
    if refused is not None:
        return refused
    path: Path | None = None
    try:
        # Grouped by resolved path, not by partition name: the
        # ``PANTHER_IVY_STATUSLINE_CACHE_PATH`` override collapses every
        # partition onto one file, and that must stay one write under one lock.
        buckets: dict[Path, dict] = {}
        for section, data in (sections or {}).items():
            if not section or not isinstance(data, dict):
                continue
            bucket_path = cache_path_for(
                str(key), _group_for_section(section, active_group)
            )
            buckets.setdefault(bucket_path, {})[section] = data
        if not buckets:
            return WriteOutcome(path=None, written=False, reason=NOTHING_TO_WRITE)

        landed: list[WriteOutcome] = []
        for path, bucket in buckets.items():
            landed.append(
                _with_cache_lock(
                    path,
                    lambda path=path, bucket=bucket: _write_sections(path, bucket, str(key)),
                )
            )
    except Exception as exc:
        # Best-effort presentation cache: a write that cannot land must never
        # fail the hook whose real work has already happened. It is reported,
        # not swallowed (ticket 12).
        return _failed(path, exc)

    counts = [outcome.sections_lost for outcome in landed]
    lost = None if None in counts else sum(n for n in counts if n is not None)
    return WriteOutcome(
        path=landed[0].path,
        written=True,
        previous={
            section: prior
            for outcome in landed
            for section, prior in (outcome.previous or {}).items()
        },
        rebuilt=any(outcome.rebuilt for outcome in landed),
        sections_lost=lost,
    )


@_tracks_write_outcome
def update_section(
    workspace_root: str,
    section: str,
    data: dict | Callable[[dict | None], dict],
    *,
    active_group: str | None = None,
    skip_if: Callable[[dict | None], bool] | None = None,
) -> WriteOutcome:
    """Write ``section`` of the workspace's statusline cache, replacing it whole.

    The cache file is created on first write. Concurrent writers from
    different hooks serialize on a sibling ``statusline.json.lock`` file so
    that two simultaneous writes to different sections do not silently
    overwrite each other.

    **The write replaces the section** (ticket 08 Q1, landed by 17; see
    :func:`_write_sections`). A writer that keeps part of the section passes
    ``data`` as a callable: it is handed the section's current value under the
    lock and returns the whole new value. ``workspace/change-notify.py`` writes
    ``workspace`` back whole that way, keeping ``root`` and ``detected_at``;
    reading the section before the call instead would race a peer's write, the
    defect ticket 12 closed at its site 2.

    **A writer that decides from the section checks and writes in one critical
    section** (ticket 12, site 2 — the journal's ``append_journal_event(skip_if=…)``
    pattern, ``journaling-internals.md`` §4.2). ``skip_if`` is handed the
    section's current value under the lock; when it returns True nothing is
    written (a callable ``data`` is not called), the outcome is
    ``written=False, reason="unchanged"`` with ``previous`` set, and a file
    that would have been rebuilt is left as it is. A check made before the call
    would race a peer's write.

    Sections in :data:`_SECTIONS_WITH_TIMESTAMP` receive a ``last_checked_at``
    field set to the current UTC time on **every** write, unless this caller's
    own ``data`` supplies one. The field means "since a hook last checked", so
    testing the merged dict instead (as this did until hook-review ticket 39)
    froze the stamp at the first write and made every later check invisible —
    on live disk, ``bgp``'s stamps sat at 2026-05-04.

    Args:
        workspace_root: The root a caller holds; the write is keyed on its
            Workspace root (:func:`workspace_root_for`).
        section: Top-level cache key (``"workspace"``, ``"workflow"``,
            ``"test_file"``). A Session section (``"mcp"``, ``"lsp"``) is
            refused (``reason="<section> is a session section"``): it is
            written to the session's file (Statusline Repair ticket 19).
        data: The section's whole new value, or a callable handed the current
            value (``None`` when absent or not a dict) under the lock that
            returns it. Keys the prior section held and ``data`` does not are
            dropped. A callable that returns anything but a dict is a failed
            write (``write failed: TypeError``).
        active_group: The current ``ivy_workspace`` selection (e.g. ``"bgp"``).
            Honoured for a per-protocol section only: a section in
            :data:`WORKSPACE_WIDE_SECTIONS` is filed in :data:`_DEFAULT_GROUP`
            whatever this argument says. When ``None`` every write goes to
            :data:`_DEFAULT_GROUP`.
        skip_if: Optional predicate on the section's current value (``None``
            when absent or not a dict), evaluated under the lock; True means
            write nothing.

    Returns:
        The :class:`WriteOutcome`, with ``previous`` the section's prior value.
        ``reason`` is ``"no workspace root"`` when the root has none,
        ``"nothing to write"`` for an empty section name, and ``"unchanged"``
        when ``skip_if`` held.
    """
    key = workspace_root_for(workspace_root)
    if key is None:
        return WriteOutcome(path=None, written=False, reason=NO_WORKSPACE_ROOT)
    if not section:
        return WriteOutcome(path=None, written=False, reason=NOTHING_TO_WRITE)
    refused = _session_section_refused([section])
    if refused is not None:
        return refused
    path: Path | None = None
    try:
        path = cache_path_for(str(key), _group_for_section(section, active_group))
        target = path

        def _apply() -> WriteOutcome:
            current: dict | None = None
            if skip_if is not None or callable(data):
                found = _read_cache(target).data.get(section)
                current = found if isinstance(found, dict) else None
            if skip_if is not None and skip_if(current):
                return WriteOutcome(
                    path=target, written=False, reason=UNCHANGED, previous=current
                )
            value = data(current) if callable(data) else data
            if not isinstance(value, dict):
                raise TypeError(
                    f"section {section!r} must be written as a dict, "
                    f"got {type(value).__name__}"
                )
            outcome = _write_sections(target, {section: value}, str(key))
            return replace(outcome, previous=(outcome.previous or {}).get(section))

        return _with_cache_lock(target, _apply)
    except Exception as exc:
        # Best-effort presentation cache: never let it break a hook. Reported,
        # not swallowed (ticket 12).
        return _failed(path, exc)


@_tracks_write_outcome
def clear_section(
    workspace_root: str,
    section: str,
    *,
    active_group: str | None = None,
) -> WriteOutcome:
    """Remove ``section`` from the workspace's statusline cache.

    Hooks use this when they want a section to fall back to the cold-start
    visual (no key set → renderer shows the dim ``?`` or skips the segment)
    without deleting the cache file, which would lose unrelated keys like
    ``workspace`` and ``workflow``.

    Writes nothing when the cache file does not yet exist or already lacks the
    section, and says so (``reason="nothing to clear"``). Acquires the same
    sibling lockfile as :func:`update_section` so a concurrent writer in a
    different hook cannot race a partial read.

    **A file** :func:`_read_cache` **rebuilds is written back as the skeleton**
    and reported ``rebuilt`` (ticket 12). The caller decided to clear from what
    it read in that very file — ``statusline/sync.py`` reads the section without
    checking ``version`` — so leaving the file as it was would keep both the
    caller's "cleared" claim and the renderer's cache-error token false. The
    section is gone either way; the rebuild is what the outcome reports.

    The ``except Exception`` at the end is **deliberate and not an unnarrowed
    catch to tidy away** (hook-review ticket 28, doc item): this is a
    best-effort presentation cache, and a statusline that cannot be updated
    must never fail the hook whose real work has already happened. It was
    silent until ticket 12; it now returns the failure as an outcome, and the
    calling hook's line says the section was not cleared.

    Args:
        workspace_root: The root a caller holds; keyed on its Workspace root.
        section: Top-level cache key to remove.
        active_group: The current ``ivy_workspace`` selection. Routed by
            :func:`_group_for_section`, so a workspace-wide section is cleared
            where it was written. When ``None`` the clear targets the
            :data:`_DEFAULT_GROUP` partition.

    Returns:
        The :class:`WriteOutcome`, with ``previous`` the removed section's value.
        ``reason`` is ``"no workspace root"`` when the root has none.
    """
    key = workspace_root_for(workspace_root)
    if key is None:
        return WriteOutcome(path=None, written=False, reason=NO_WORKSPACE_ROOT)
    if not section:
        return WriteOutcome(path=None, written=False, reason=NOTHING_TO_WRITE)
    refused = _session_section_refused([section])
    if refused is not None:
        return refused
    path: Path | None = None
    try:
        path = cache_path_for(str(key), _group_for_section(section, active_group))
        target = path
        if not target.exists():
            return WriteOutcome(path=target, written=False, reason=NOTHING_TO_CLEAR)

        def _apply() -> WriteOutcome:
            read = _read_cache(target)
            if section not in read.data and not read.rebuilt:
                return WriteOutcome(path=target, written=False, reason=NOTHING_TO_CLEAR)
            existing = read.data.pop(section, None)
            read.data["version"] = CACHE_VERSION
            # A clear rewrites the file, so it stamps it like any write (18).
            read.data["root"] = str(key)
            _atomic_write(target, read.data)
            return read.landed(target, existing if isinstance(existing, dict) else None)

        return _with_cache_lock(target, _apply)
    except Exception as exc:
        # Statusline cache is best-effort; never let it break a hook.
        return _failed(path, exc)


def _resolve_root_or_outcome() -> tuple[Path | None, WriteOutcome | None]:
    """Resolve the workspace root for a ``*_from_hook`` writer, never raising.

    The resolver ran outside every ``try`` until ticket 12, so a raise in it
    reached the hook's crash guard instead of the hook's own line.

    Returns:
        ``(root, None)`` when a root resolved, else ``(None, outcome)`` with
        the outcome to hand back: ``"no workspace root"``, or the failure. A
        root that resolved but holds no ``protocol-testing/`` at or above it
        gets the same reason from the writer it is handed to.
    """
    try:
        ws_root = launcher_workspace_root()
    except Exception as exc:
        return None, _failed(None, exc)
    if ws_root is None:
        return None, WriteOutcome(path=None, written=False, reason=NO_WORKSPACE_ROOT)
    return ws_root, None


@_tracks_write_outcome
def update_from_hook(
    section: str,
    data: dict | Callable[[dict | None], dict],
    *,
    active_group: str | None = None,
    skip_if: Callable[[dict | None], bool] | None = None,
) -> WriteOutcome:
    """Convenience wrapper for hooks: resolve workspace root and update cache.

    Writes nothing when no Workspace root can be resolved, and says so
    (``reason="no workspace root"``, ``path=None``). Hooks that already
    know their workspace root should prefer :func:`update_section` directly;
    hooks that touch multiple sections should use
    :func:`update_sections_from_hook` to avoid redundant reads.

    **Which partition a write lands in is the library's decision, not the
    caller's.** ``workspace`` (:data:`WORKSPACE_WIDE_SECTIONS`) describes the
    one root a workspace has, so it is filed in the :data:`_DEFAULT_GROUP`
    partition whatever ``active_group`` says. ``mcp`` and ``lsp`` are Session
    sections since Statusline Repair ticket 19, ``model`` since ticket 52, and
    all three are refused here; they go to
    the session's file (``session.update_session_section_from_hook``).
    ``workflow`` and ``test_file`` are per-protocol: they follow
    ``active_group``, which a hook takes from its session's selection
    (``lib.hook_utils.session_selection``), and land in :data:`_DEFAULT_GROUP`
    when it is ``None``.

    Args:
        section: Cache section name (e.g. ``"workflow"``, ``"workspace"``).
        data: The section's whole new value, or a callable building it from
            the current one, as for :func:`update_section`.
        active_group: Explicit ``ivy_workspace`` selection. Honoured for a
            per-protocol section; ignored for a workspace-wide one.
        skip_if: As for :func:`update_section`.

    Returns:
        :func:`update_section`'s outcome, or the resolver's (see
        :class:`WriteOutcome`).
    """
    ws_root, unresolved = _resolve_root_or_outcome()
    if unresolved is not None:
        return unresolved
    return update_section(
        str(ws_root), section, data, active_group=active_group, skip_if=skip_if
    )


@_tracks_write_outcome
def update_sections_from_hook(
    sections: dict,
    *,
    active_group: str | None = None,
) -> WriteOutcome:
    """Batched variant of :func:`update_from_hook` for multi-section writes.

    Args:
        sections: Mapping from section name to the section's whole new value.
        active_group: Explicit ``ivy_workspace`` selection, as for
            :func:`update_sections`.

    Returns:
        :func:`update_sections`' outcome (``previous`` maps each section to
        its prior value), or the resolver's.
    """
    ws_root, unresolved = _resolve_root_or_outcome()
    if unresolved is not None:
        return unresolved
    return update_sections(str(ws_root), sections, active_group=active_group)
