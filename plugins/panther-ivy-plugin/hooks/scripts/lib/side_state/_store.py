"""Side-state storage: session key, roots, kinds, locks, TTL, rotation, the launch reset.

Everything a hook must never know lives here. The words (side-state, slot)
are CONTEXT.md's; the contract is this module's docstrings; the decision
that hooks never import the engine is docs/adr/0002. ``lib.hook_utils`` is
imported lazily inside functions: io.py calls side-state (dedup, ledger)
and side-state needs io.push_warning.

Nothing here removes what a session keeps. A slot's value goes when a hook
deletes it, when a new launch clears a per-launch slot, or with the whole
directory it is kept in; the store has no reaper.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from contextlib import ExitStack
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Callable, NamedTuple

from lib.private_files import make_private_folder, private_opener, touch_private


class Kind(Enum):
    """The seven shapes a slot can have; each carries its own locking rule.

    ``TEXT`` is a whole document a person reads (the session summary's
    markdown), stored as written rather than as JSON; added 2026-09-23 by the
    style-composition map, ticket 10, because ``DOCUMENT`` holds only a dict.

    ``TALLY`` is one JSON value per key, a list or an object: a gate's tally
    is an object holding the dispatch row it answers beside its entries, and
    one value keeps the two under one lock.
    """

    FLAG = "flag"
    COUNTER = "counter"
    DOCUMENT = "document"
    APPEND_LOG = "append_log"
    KEYED_SET = "keyed_set"
    TALLY = "tally"
    TEXT = "text"


_KEYED = frozenset({Kind.KEYED_SET, Kind.TALLY})
_LOCKED = frozenset({Kind.COUNTER, Kind.DOCUMENT, Kind.TALLY, Kind.TEXT})
_SAFE = re.compile(r"[^A-Za-z0-9_-]")
_SAFE_NAME = re.compile(r"[A-Za-z0-9_.-]+")
_REGISTRY: dict[str, "Slot"] = {}

_WARNED: set[str] = set()
"""Warn-once keys already emitted, scoped to the PROCESS, not to a handle.

A hook builds a handle per call site, so per-handle dedup let the same
slot warn once per handle and the promise "one line per slot per process"
went unkept whenever a hook held two handles. Tests that assert on a
warning clear this between cases.
"""

_IN_FN = False
"""True while an update fn is running, scoped to the PROCESS, not to a handle.

Per-handle, a nested update through a FRESH handle sailed past the guard
and blocked forever on the second ``LOCK_EX`` of the same slot in the same
process -- ``flock`` is per open file description, so a process does not
re-enter its own lock.
"""

DELETE = object()
"""Return this from an ``update`` fn to delete the slot's value."""


@dataclass(frozen=True)
class Slot:
    """One named piece of side-state and everything the store needs to keep it.

    Args:
        name: On-disk basename. Letters, digits, ``_``, ``-`` and ``.`` only.
        kind: The shape and therefore the locking rule.
        durability: ``"transient"`` (read back and overwritten by the session's
            own later hook runs) or ``"record"`` (kept to be read later).
        per_launch: Transient, un-keyed kinds only; the value describes one
            launch's servers, and ``start_launch`` deletes it.
        read_ttl_s: DOCUMENT only; older than this (by mtime) reads as absent.
        rotate: APPEND_LOG only; ``(max_bytes, backups)``.

    Raises:
        ValueError: On an invalid combination, or a name already declared.
    """

    name: str
    kind: Kind
    durability: str = "transient"
    per_launch: bool = False
    read_ttl_s: float | None = None
    rotate: tuple[int, int] | None = None

    def __post_init__(self) -> None:
        if not _SAFE_NAME.fullmatch(self.name):
            raise ValueError(f"slot name {self.name!r} is not filesystem-safe")
        if self.durability not in ("transient", "record"):
            raise ValueError(f"{self.name}: durability must be transient or record")
        if self.per_launch and (
            self.durability != "transient" or self.kind in _KEYED or self.kind is Kind.APPEND_LOG
        ):
            raise ValueError(f"{self.name}: only an un-keyed transient slot can be per-launch")
        if self.read_ttl_s is not None and self.kind is not Kind.DOCUMENT:
            raise ValueError(f"{self.name}: read_ttl_s is a DOCUMENT attribute")
        if self.rotate is not None and self.kind is not Kind.APPEND_LOG:
            raise ValueError(f"{self.name}: rotate is an APPEND_LOG attribute")
        if self.name in _REGISTRY:
            raise ValueError(f"slot {self.name!r} declared twice")
        _REGISTRY[self.name] = self


class Change(NamedTuple):
    """What an ``update`` did. ``previous``/``current`` are None when absent.

    When ``applied`` is False, ``previous`` and ``current`` are both what the
    store last read -- or both None when it never got as far as reading. A
    refused or failed write therefore still reports the value that is on
    disk, so a caller cannot mistake "the write did not happen" for "the
    slot is empty".
    """

    applied: bool
    previous: Any
    current: Any


_NOT_APPLIED = Change(False, None, None)


def _warn(message: str) -> None:
    from lib.hook_utils.io import push_warning

    push_warning(f"[ivy-side-state] {message}")


def _warn_once_for(key: str, message: str) -> None:
    """Emit ``message`` the first time ``key`` is seen in this process."""
    if key in _WARNED:
        return
    _WARNED.add(key)
    _warn(message)


def _safe(value: str) -> str:
    return _SAFE.sub("_", value)[:120]


def transient_folder(session_key: str) -> Path | None:
    """Where a session's transients are kept, or None in the one refused corner.

    A transient is kept in the session's Session folder, beside the records:
    the folder ``resolve_log_dir`` gives, so ``IVY_OBSERVABILITY_DIR`` redirects
    both and both last exactly as long as that folder.

    The corner, refused for transients alone: with no override and no workspace
    root the folder falls back to the temp directory, and
    ``tempfile.gettempdir()``'s last resort is the working directory, which
    under a sandbox once put session scratch into the plugin's own working
    tree. A record is still filed there, as it always was.

    Args:
        session_key: The handle's filesystem-safe session key.

    Returns:
        The Session folder, or None when it would sit under a temp directory
        that is the working directory.
    """
    from lib.hook_utils.workspace import LOG_DIR_FROM_TEMPDIR, resolve_log_dir_with_source

    folder, source = resolve_log_dir_with_source(session_key)
    if source == LOG_DIR_FROM_TEMPDIR:
        try:
            if Path(tempfile.gettempdir()).resolve() == Path.cwd().resolve():
                return None
        except OSError:
            return None
    return Path(folder)


def record_root(session_key: str) -> Path:
    from lib.hook_utils.workspace import resolve_log_dir

    return Path(resolve_log_dir(session_key))


def sessions_root() -> Path:
    """Parent of every record directory, for readers that walk all sessions."""
    from lib.hook_utils.workspace import resolve_log_dir

    return Path(resolve_log_dir("_")).parent


def _locked(path: Path):
    """The repo's one sidecar lock: ``lib.workflow_state.locking.journal_lock``.

    Same ``<name>.lock`` sibling, same blocking ``flock(LOCK_EX)`` held across
    the whole read-modify-write, already proven under four-process contention
    by its own tests. Side-state does not define a second copy (the Task 1
    review found four already). Imported lazily: ``lib.workflow_state``'s
    package init pulls in ``lib.hook_utils``, which imports this module lazily
    in turn. A ``.lock`` sidecar must never be unlinked while a holder has it
    open, and nothing in this module unlinks one: a session's side-state is
    never removed piece by piece.
    """
    from lib.workflow_state.locking import journal_lock

    return journal_lock(path, opener=private_opener)


def _replace_atomic(path: Path, payload: str) -> None:
    """Write ``payload`` to ``path`` via a temp file in the same directory.

    The cleanup catches ``BaseException``, not ``OSError``: a ``TypeError``, a
    ``KeyboardInterrupt`` or a caller's alarm after the temp file is made would
    each leave a ``.slot-name.XXXX`` stray in the session directory that nothing
    ever collects. The name is chosen before the file is made, and not by
    ``mkstemp``: an alarm that fires as that returns takes the name with it.
    """
    tmp = path.with_name(f".{path.name}.{os.urandom(8).hex()}")
    try:
        # As ``mkstemp`` does: a new file, which its owner alone may read.
        with open(tmp, "x", encoding="utf-8", opener=private_opener) as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _maybe_rotate(path: Path, max_bytes: int, backups: int) -> None:
    """Rotate ``path`` into ``.1`` … ``.<backups>`` once it reaches ``max_bytes``.

    **Callers must hold the slot's lock.** ``append_record`` does. This
    function is rename-based, and the sequence is not safe to interleave:
    ``Path.rename`` replaces its destination silently on POSIX, so two
    processes rotating at once both end with ``current -> .1`` and the second
    one -- carrying the handful of rows written since the first rotated --
    overwrites a full generation. The effect cascades down the chain.

    This docstring used to say "lock-free; safe with writers that open per
    append. The worst race is one extra rotation cycle with no data loss."
    Measured under two processes appending 400 rows each to a 2 KB log with
    twelve backups (``tests/test_side_state_rotation.py``): **768 of 800 rows
    were lost**, and every surviving backup held a single row. The claim was
    not a small overstatement; it named the wrong failure.

    Args:
        path: The append-log's current file.
        max_bytes: Size at or above which the file rotates.
        backups: How many generations to keep.
    """
    try:
        size = path.stat().st_size
    except OSError:
        return
    if size < max_bytes:
        return
    for i in range(backups, 0, -1):
        src = path.with_name(f"{path.name}.{i}")
        if i == backups:
            try:
                src.unlink()
            except OSError:
                pass
        else:
            try:
                src.rename(path.with_name(f"{path.name}.{i + 1}"))
            except OSError:
                pass
    try:
        path.rename(path.with_name(f"{path.name}.1"))
    except OSError:
        pass


def rotate_log(path: Path, *, max_bytes: int, backups: int) -> None:
    """Bound one append-log that has no slot behind it, under the same lock.

    ``append_record`` bounds every ``APPEND_LOG`` slot this way. A log that is
    not a slot -- the Question record, ``questions.jsonl`` in a session's
    Session folder, whose writer owns its name, its rows and its rotation --
    has no ``append_record`` behind it, and with nothing bounding them the
    files it replaced reached 2.90 MB across three. This lends such a caller
    the one rotation implementation instead of letting a second one be written.

    **Creates nothing.** An absent file returns before the lock is taken,
    because ``journal_lock`` mkdirs the parent and opens the ``<name>.lock``
    sidecar: rotating unconditionally would leave a sidecar beside a log that
    does not exist. A failure to rotate returns too -- the caller's own append
    is what reports the directory it could not write, and a raise here would
    turn a logging problem into a hook crash.

    Args:
        path: The append-log's current file. It need not exist.
        max_bytes: Size at or above which the file rotates.
        backups: How many generations to keep.
    """
    path = Path(path)
    if not path.exists():
        return
    try:
        with _locked(path):
            _maybe_rotate(path, max_bytes, backups)
    except OSError:
        return


def newest_mtime(path: Path) -> float:
    """The mtime of ``path`` or of its newest direct entry, whichever is later.

    The age a sweep keys on: a session directory's own mtime is its creation
    time (an append changes a file, not its parent), so a long-running session
    would look abandoned by the directory alone. Used by ``workspace/detect.py``
    for a statusline per-session directory whose session has no Session folder.

    Args:
        path: A file or directory.

    Returns:
        The later of the path's mtime and its direct children's mtimes.

    Raises:
        OSError: When ``path`` itself cannot be stat'd.
    """
    newest = path.stat().st_mtime
    if path.is_dir():
        for child in path.iterdir():
            try:
                newest = max(newest, child.stat().st_mtime)
            except OSError:
                continue
    return newest


class SideState:
    """A handle over one session's side-state. Build it with ``side_state``.

    The session is the one the payload names. A handle built from a payload
    that names none reads every slot as absent and writes nothing, whatever
    the environment or the workspace session file would have resolved.
    """

    def __init__(self, hook_input: dict | None) -> None:
        from lib.hook_utils.session import payload_session_id, resolve_session_id

        self._hook_input = hook_input
        # The resolver's own predicate, not a second one: a payload saying
        # "None", "null" or "unknown" names no session, and a key opens the
        # directory every verb reads and writes.
        self.key_from_payload = payload_session_id(hook_input) is not None
        sid = resolve_session_id(hook_input)
        # ``session_key`` can still be an id the environment or the workspace
        # session file named. No verb acts under such a key (``_base`` refuses
        # it). A caller that stamps a row with it checks ``key_from_payload``
        # first, or writes the row through a verb that reaches ``_base``.
        self.session_key: str | None = None if sid == "unknown" else _safe(sid)

    # -- paths ---------------------------------------------------------

    def _warn_once(self, slot: Slot, message: str) -> None:
        _warn_once_for(f"{slot.name}:{message}", f"{slot.name}: {message}")

    def _base(self, slot: Slot) -> Path | None:
        if self.session_key is None:
            self._warn_once(slot, "session unknown; not touched")
            return None
        if not self.key_from_payload:
            # The key came from the environment or the workspace session file,
            # so it can be another session's: its slots are not this run's to
            # read or to write.
            self._warn_once(slot, "the hook input names no session; not touched")
            return None
        if slot.durability == "record":
            return record_root(self.session_key)
        folder = transient_folder(self.session_key)
        if folder is None:
            self._warn_once(
                slot, "the temp directory is the working directory; a transient is not kept there"
            )
        return folder

    def _path(self, slot: Slot, key: str | None = None) -> Path | None:
        base = self._base(slot)
        if base is None:
            return None
        if slot.kind in _KEYED:
            if key is None:
                return base / slot.name
            suffix = ".json" if slot.kind is Kind.TALLY else ""
            return base / slot.name / f"{_safe(key)}{suffix}"
        return base / slot.name

    # -- read ----------------------------------------------------------

    def read(self, slot: Slot, key: str | None = None) -> Any:
        """The slot's value, or None when absent (``{}`` for a keyed kind with no key)."""
        if slot.kind is Kind.APPEND_LOG:
            self._warn_once(slot, "append-log is write-only; use path() to read it")
            return None
        if slot.kind in _KEYED and key is None:
            directory = self._path(slot)
            if directory is None or not directory.is_dir():
                return {}
            out: dict[str, Any] = {}
            for entry in sorted(directory.iterdir()):
                if entry.name.startswith(".") or entry.name.endswith(".lock"):
                    continue
                name = entry.stem if slot.kind is Kind.TALLY else entry.name
                value = self._load(slot, entry)
                if value is not None:
                    out[name] = value
            return out
        path = self._path(slot, key)
        return None if path is None else self._load(slot, path)

    def _load(self, slot: Slot, path: Path) -> Any:
        """Parse one slot file; None when absent, expired, unreadable or corrupt.

        A file whose bytes are no UTF-8 text is corrupt in every kind whose text
        is read; a flag is only looked for.

        ``read_ttl_s`` is applied here and nowhere else. ``_apply`` reads
        through this too, so an expired document is absent inside ``update``
        as well: ``Change.previous`` is None and the write that follows
        refreshes the mtime, which is what makes the circuit breaker's
        auto-reset one rule instead of two.
        """
        try:
            if slot.kind is Kind.FLAG:
                return True if path.exists() else None
            if slot.kind is Kind.DOCUMENT and slot.read_ttl_s is not None:
                if time.time() - path.stat().st_mtime > slot.read_ttl_s:
                    return None
            text = path.read_text(encoding="utf-8")
            if slot.kind is Kind.COUNTER:
                return int(text.strip())
            if slot.kind is Kind.KEYED_SET:
                return text.strip() or None
            if slot.kind is Kind.TEXT:
                return text
            data = json.loads(text)
        except OSError:
            return None
        except ValueError:
            self._warn_once(slot, f"{path} is corrupt; reading as absent")
            return None
        if slot.kind is Kind.DOCUMENT and not isinstance(data, dict):
            return None
        if slot.kind is Kind.TALLY and not isinstance(data, (list, dict)):
            return None
        return data

    # -- write ---------------------------------------------------------

    def update(self, slot: Slot, fn: Callable[[Any], Any], key: str | None = None) -> Change:
        """Run ``fn(previous)`` under the slot's lock and store what it returns.

        ``fn`` must return the new value or ``DELETE``; returning None is refused.
        It runs under the lock, so never call side-state from inside it, and
        keep it pure and quick: every other writer of the slot waits, with no
        limit of its own, until it returns. One caller is neither:
        ``record/return-shape.py`` recounts a closed gate under its slot, with
        the journal row and the records that recount files, because two
        recounts must follow one another whole. The slot's other writer
        bounds its own wait. Exceptions ``fn`` raises propagate.

        Args:
            slot: A catalogue slot (not APPEND_LOG).
            fn: ``previous -> new``; ``previous`` is None when absent.
            key: Required for KEYED_SET and TALLY.

        Returns:
            ``Change(applied, previous, current)``.
        """
        if slot.kind is Kind.APPEND_LOG:
            self._warn_once(slot, "append-log takes append_record, not update")
            return _NOT_APPLIED
        if slot.kind in _KEYED and key is None:
            self._warn_once(slot, "a key is required")
            return _NOT_APPLIED
        if _IN_FN:
            self._warn_once(slot, "re-entrant update inside fn declined")
            return _NOT_APPLIED
        path = self._path(slot, key)
        if path is None:
            return _NOT_APPLIED
        # Only the store's own setup is guarded here. `_apply` runs OUTSIDE
        # this except, because it calls `fn`: a caller's own OSError caught
        # here would be reported as this slot's write failure, naming a path
        # the caller never touched.
        stack = ExitStack()
        try:
            if slot.kind in _KEYED:
                make_private_folder(path.parent.parent)
            make_private_folder(path.parent)
            if slot.kind in _LOCKED:
                stack.enter_context(_locked(path))
        except OSError as exc:
            stack.close()
            self._warn_once(slot, f"{path}: {exc}")
            return _NOT_APPLIED
        try:
            return self._apply(slot, path, fn)
        finally:
            stack.close()

    def _apply(self, slot: Slot, path: Path, fn: Callable[[Any], Any]) -> Change:
        """Read, run ``fn``, write. Called with the slot's lock already held.

        ``fn``'s exceptions propagate: it runs between the two guarded
        regions and is wrapped by neither. ``_load`` absorbs its own read
        errors; the write below absorbs its own write errors and reports the
        value it read, never a false absence.
        """
        global _IN_FN

        previous = self._load(slot, path)
        _IN_FN = True
        try:
            new = fn(previous)
        finally:
            _IN_FN = False
        if new is None:
            self._warn_once(slot, "fn returned None; return DELETE to delete")
            return Change(False, previous, previous)
        if new is DELETE or (slot.kind is Kind.FLAG and new is False):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except OSError as exc:
                self._warn_once(slot, f"{path}: {exc}")
                return Change(False, previous, previous)
            return Change(True, previous, None)
        if not self._well_typed(slot, new):
            self._warn_once(slot, f"fn returned {type(new).__name__}; refused")
            return Change(False, previous, previous)
        try:
            if slot.kind is Kind.FLAG:
                touch_private(path)
                return Change(True, previous, True)
            if slot.kind in (Kind.COUNTER, Kind.KEYED_SET, Kind.TEXT):
                payload = str(new)
            else:
                # `default=str` for the same reason append_record has it: the
                # type gate admits any dict, and a dict holding a datetime or
                # a Path would otherwise raise TypeError out of the hook.
                payload = json.dumps(new, default=str)
            _replace_atomic(path, payload)
        except OSError as exc:
            self._warn_once(slot, f"{path}: {exc}")
            return Change(False, previous, previous)
        return Change(True, previous, new)

    @staticmethod
    def _well_typed(slot: Slot, value: Any) -> bool:
        expected = {
            Kind.FLAG: bool,
            Kind.COUNTER: int,
            Kind.DOCUMENT: dict,
            Kind.KEYED_SET: str,
            Kind.TALLY: (list, dict),
            Kind.TEXT: str,
        }[slot.kind]
        return isinstance(value, expected) and not (expected is int and isinstance(value, bool))

    def append_record(self, slot: Slot, row: dict) -> bool:
        """Append one JSON row to an append-log. The write-discipline marker."""
        if slot.kind is not Kind.APPEND_LOG:
            self._warn_once(slot, "append_record is for append-logs only")
            return False
        path = self._path(slot)
        if path is None:
            return False
        line = json.dumps(row, ensure_ascii=False, default=str)
        try:
            make_private_folder(path.parent)
            if slot.rotate is not None:
                # Only the rotation takes the lock: what is not atomic is the
                # rename chain `_maybe_rotate` walks.
                with _locked(path):
                    _maybe_rotate(path, *slot.rotate)
            # The append is one unlocked write of the whole line to a file
            # opened in append mode (O_APPEND), and no row size is checked.
            # Eight processes appending at once through these two lines, with
            # rows of 1.5 to 70 KB, tore no line and lost no row on macOS on a
            # local disk, and none of about 1.9 million rows recorded there,
            # the largest 9.8 KB, failed to parse. POSIX states an append limit
            # only for pipes, so no guarantee is claimed for another
            # filesystem, such as a network mount.
            with open(path, "a", encoding="utf-8", opener=private_opener) as handle:
                handle.write(line + "\n")
            return True
        except OSError as exc:
            self._warn_once(slot, f"{path}: {exc}")
            return False

    def path(self, slot: Slot) -> Path | None:
        """Where an append-log or a text document lives, for its readers.

        None for every other kind. A text document is read by a person, so its
        writer names the path to them (the session summary's T1 line).
        """
        if slot.kind not in (Kind.APPEND_LOG, Kind.TEXT):
            self._warn_once(slot, "path() is for append-logs and text documents only")
            return None
        return self._path(slot)

    def session_folder(self) -> Path | None:
        """Where this session's records are kept, for a per-session file with no slot.

        The Question record is the one such file: it is not side-state, so no
        slot names its path, and its writer owns the file's name, rows and
        rotation. Where a Session folder is stays this package's to say, for
        that file as for every slot.

        Nothing is created and no warning is pushed: the caller reports a
        payload that names no session in its own words.

        Returns:
            The folder a record is filed in, or None when the hook input names
            no session, whatever the environment or the workspace session file
            would have resolved.
        """
        if self.session_key is None or not self.key_from_payload:
            return None
        return record_root(self.session_key)

    # -- sugar ---------------------------------------------------------

    def touch(self, slot: Slot) -> Change:
        return self.update(slot, lambda _previous: True)

    def increment(self, slot: Slot, by: int = 1) -> Change:
        return self.update(slot, lambda n: (n or 0) + by)

    def append(self, slot: Slot, key: str, item: Any) -> Change:
        return self.update(slot, lambda v: list(v or []) + [item], key=key)

    # -- launch --------------------------------------------------------

    def start_launch(self) -> list[str]:
        """Delete every per-launch slot's value, for a new launch of the session.

        A per-launch slot describes one launch's servers, and a resumed launch
        keeps the session id: without this it would read back what the
        previous launch's servers left. Every other slot is untouched.

        The names returned are of the files that were on disk, whatever their
        age. A document past its ``read_ttl_s`` reads as absent and is still
        what the previous launch left, so ``Change.previous`` cannot say it;
        and ``Change.applied`` is true for a delete that found nothing.

        **Creates nothing.** A slot with no file is skipped before ``update``,
        which would otherwise make the session's directory and a ``.lock``
        sidecar beside a value that does not exist.

        Returns:
            The names of the per-launch slots that held a file and no longer
            do, in catalogue order. Empty when the handle is refused.
        """
        cleared: list[str] = []
        for slot in _REGISTRY.values():
            if not slot.per_launch:
                continue
            path = self._path(slot)
            if path is None or not path.exists():
                continue
            if self.update(slot, lambda _previous: DELETE).applied:
                cleared.append(slot.name)
        return cleared


def side_state(hook_input: dict | None) -> SideState:
    """The handle for this hook process, keyed by ``hook_input["session_id"]``."""
    return SideState(hook_input)


def side_state_from_stdin() -> SideState:
    """For lib helpers whose hook caller already called ``read_stdin()``.

    Reads the payload that call stashed; warns when nothing was read, in which
    case the handle names no session and touches nothing.
    """
    from lib.hook_utils import io

    if io._last_stdin is None:
        _warn_once_for(
            "side_state_from_stdin:before read_stdin",
            "side_state_from_stdin before read_stdin(); no session named, nothing touched",
        )
    return SideState(io._last_stdin)
