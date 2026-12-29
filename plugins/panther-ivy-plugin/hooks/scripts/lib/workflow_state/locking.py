"""Cross-process locking for journal read-modify-write sequences and record writes.

Two independent implementations append to one ``workflow-journal.yaml``:
the plugin's hook processes and the ivy-lsp MCP server, which is a separate
program in a separate process. ``flock`` is advisory, so it serialises only
writers that both take it. ivy-lsp mirrors this module as
``ivy_lsp/mcp/tools/journal_locking.py``; the two copies MUST keep deriving
the same ``<journal>.lock`` sidecar and the same ``records.lock`` in a home's
state directory, because a divergence reopens the hook-versus-server race
silently rather than failing.

Measured before the lock existed: four processes appending 50 events each
left 52 of 200 entries on disk.

Mirrors the sidecar-lock idiom already used by
``lib/statusline_cache/shared.py`` and ``lib/hook_utils/session.py``.

**The lock order.** A writer of a determination, ticket or effort takes the
record lock first and appends its journal row inside that hold;
``append_journal_event`` takes and releases the journal's lock on each call. So
the record lock is never taken while the journal's own lock is held, and
neither lock is re-entrant: a second ``flock`` on a fresh descriptor from the
thread that holds the first waits forever. Each thread keeps a note of the lock
files it holds, and a call that would break either rule raises
:class:`LockOrderError` before it takes anything, so a wrong order fails at once
instead of hanging. The note is keyed by the sidecar's path: ``journal_lock``
is also the side-state store's sidecar lock, and holding a slot's lock around a
record write is legal.
"""

from __future__ import annotations

import fcntl
import os
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator

from lib.workflow_state.record_schema import RECORD_LOCK_NAME

#: The journal's own sidecar; the record lock is never taken while it is held.
_JOURNAL_SIDECAR = "workflow-journal.yaml.lock"

_held = threading.local()


class LockOrderError(RuntimeError):
    """A lock taken out of order, or taken again by the thread that holds it."""


def _held_paths() -> set[str]:
    paths = getattr(_held, "paths", None)
    if paths is None:
        paths = _held.paths = set()
    return paths


@contextmanager
def _flock(
    lock_path: Path, opener: Callable[[str, int], int] | None = None
) -> Iterator[None]:
    """Hold an exclusive ``flock`` on ``lock_path``, noted for this thread."""
    held = _held_paths()
    key = os.path.realpath(lock_path)
    if key in held:
        raise LockOrderError(
            f"lock is not re-entrant: this thread already holds {lock_path}"
        )
    with open(lock_path, "a", opener=opener) as lockf:
        fcntl.flock(lockf.fileno(), fcntl.LOCK_EX)
        held.add(key)
        try:
            yield
        finally:
            held.discard(key)
            fcntl.flock(lockf.fileno(), fcntl.LOCK_UN)


@contextmanager
def journal_lock(
    journal_path: Path, *, opener: Callable[[str, int], int] | None = None
) -> Iterator[None]:
    """Hold an exclusive lock covering one journal read-modify-write.

    Not re-entrant: a second take of the same lock by the thread that holds it
    raises :class:`LockOrderError` instead of deadlocking.

    Args:
        journal_path: The journal file being modified. The lock is taken on a
            sibling ``<name>.lock`` rather than on the journal itself, because
            ``dump_entries`` replaces the journal inode via ``os.replace``; a
            lock held on the old inode would protect nothing.
        opener: What opens the sidecar, as ``open`` takes it. A file of a Session
            folder passes ``private_opener``, so that only its owner can read the
            sidecar; a journal passes none, and its sidecar gets the usual mode.

    Yields:
        None, with the lock held. Released on exit, including on exception.

    Raises:
        LockOrderError: When this thread already holds this lock.
    """
    journal_path = Path(journal_path)
    journal_path.parent.mkdir(parents=True, exist_ok=True)
    with _flock(journal_path.with_name(journal_path.name + ".lock"), opener):
        yield


@contextmanager
def record_lock(state_dir: Path) -> Iterator[None]:
    """Hold a home's record lock, for one write of a determination, ticket or effort.

    Take it before the journal's lock and append the record's journal row
    inside the hold; never take it while holding the journal's lock.

    Args:
        state_dir: The home's state directory, ``<home>/.panther-ivy``. The
            lock is the sidecar ``records.lock`` in it.

    Yields:
        None, with the lock held. Released on exit, including on exception.

    Raises:
        LockOrderError: When this thread holds the journal's lock, or already
            holds this record lock.
    """
    for held in _held_paths():
        if os.path.basename(held) == _JOURNAL_SIDECAR:
            raise LockOrderError(
                "the record lock is taken before the journal lock, never inside "
                f"it: this thread holds {held}"
            )
    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    with _flock(state_dir / RECORD_LOCK_NAME):
        yield
