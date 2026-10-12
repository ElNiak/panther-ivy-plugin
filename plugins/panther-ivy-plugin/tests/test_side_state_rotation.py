"""Rotation under real multi-process contention, and the INJECTIONS bound.

``_maybe_rotate`` ran outside the slot's lock, with a docstring saying the
worst race was "one extra rotation cycle with no data loss". That is a claim
about a rename sequence two processes can interleave in several ways, and the
review that filed it could not run the case. This file runs it: two processes
appending 400 rows each to an append-log small enough to rotate about nine
times, then every ``(w, i)`` pair looked for exactly once across the current
file and its backups.

**The generation count is chosen so the test can discriminate.** 800 rows of
~23 bytes is ~18 KB; at ``max_bytes=2048`` that is about nine rotations, and
``_maybe_rotate`` unlinks the oldest backup on every cycle. With three
backups, ~450 rows would be deleted *by design* and "found exactly once" could
never hold whatever the lock did — a red that proves nothing. Twelve backups
puts total capacity above total volume, so a row that is missing went missing
in a race.

Subprocesses rather than ``multiprocessing``: hooks are separate interpreter
processes and ``flock`` is per open file description, so a spawned child is
the faithful writer. It is also what ``test_side_state_contention.py``
already does, and on macOS the default ``spawn`` start method cannot re-import
a pytest test module reliably.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_HOOK_SCRIPTS_DIR = str(Path(__file__).resolve().parents[1] / "hooks" / "scripts")
if _HOOK_SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _HOOK_SCRIPTS_DIR)

from lib.side_state import INJECTIONS, side_state  # noqa: E402
from lib.side_state._store import Kind, Slot  # noqa: E402

WORKERS = 2
ROWS = 400
MAX_BYTES = 2048
BACKUPS = 12
PAYLOAD = {"session_id": "rotate-contend"}

#: Declared here rather than in ``slots.py`` on purpose: the catalogue is for
#: slots the plugin ships, and the seam guard scans ``hooks/scripts`` and
#: ``scripts``, not ``tests``.
ROTATING = Slot(
    "rotation-contention.jsonl",
    Kind.APPEND_LOG,
    durability="record",
    rotate=(MAX_BYTES, BACKUPS),
)

_WORKER = (
    "import sys; sys.path.insert(0, sys.argv[1]);"
    "from lib.side_state import side_state;"
    "from lib.side_state._store import Kind, Slot;"
    f"S = Slot('rotation-contention.jsonl', Kind.APPEND_LOG, durability='record',"
    f" rotate=({MAX_BYTES}, {BACKUPS}));"
    "st = side_state({'session_id': 'rotate-contend'});"
    "w = int(sys.argv[2]); n = int(sys.argv[3]);"
    "[st.append_record(S, {'i': i, 'w': w}) for i in range(n)]"
)


def _generations(path: Path) -> list[Path]:
    """The current file and every surviving backup, newest generation first."""
    found = [path] if path.exists() else []
    for i in range(1, BACKUPS + 1):
        backup = path.with_name(f"{path.name}.{i}")
        if backup.exists():
            found.append(backup)
    return found


def _rows_on_disk(path: Path) -> list[tuple[int, int]]:
    pairs: list[tuple[int, int]] = []
    for generation in _generations(path):
        for line in generation.read_text().splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            pairs.append((row["w"], row["i"]))
    return pairs


def test_concurrent_appends_survive_rotation_exactly_once():
    """Every row written is on disk once: not lost, and not duplicated."""
    path = side_state(PAYLOAD).path(ROTATING)
    assert path is not None, "the slot must resolve, or this test proves nothing"
    path.parent.mkdir(parents=True, exist_ok=True)

    procs = [
        subprocess.Popen(
            [sys.executable, "-c", _WORKER, _HOOK_SCRIPTS_DIR, str(w), str(ROWS)],
            env=dict(os.environ),
        )
        for w in range(WORKERS)
    ]
    for proc in procs:
        assert proc.wait(timeout=180) == 0

    pairs = _rows_on_disk(path)
    expected = {(w, i) for w in range(WORKERS) for i in range(ROWS)}

    assert len(_generations(path)) > 1, (
        "the fixture did not rotate at all; the test would pass vacuously"
    )
    missing = sorted(expected - set(pairs))
    duplicated = sorted({p for p in pairs if pairs.count(p) > 1})
    assert not missing, f"{len(missing)} rows lost across rotation, e.g. {missing[:5]}"
    assert not duplicated, f"{len(duplicated)} rows duplicated, e.g. {duplicated[:5]}"
    assert len(pairs) == WORKERS * ROWS


def test_the_injection_ledger_is_bounded():
    """``INJECTIONS`` grows on every emit carrying model-facing context.

    It was the only ``record``-durability append-log with no ``rotate``, so
    the one file that grows fastest was the one nothing bounded. Same budget
    as ``HOOK_EVENTS`` beside it: 5 MB, five generations.
    """
    assert INJECTIONS.rotate == (5 * 1024 * 1024, 5)


def test_the_two_record_append_logs_share_one_bound():
    from lib.side_state import HOOK_EVENTS

    assert INJECTIONS.rotate == HOOK_EVENTS.rotate


class TestRotateLog:
    """``rotate_log``: the one rotation implementation, for a log with no slot.

    The Question record, ``questions.jsonl`` in a session's Session folder, is
    not side-state, so no ``Slot`` describes it and ``append_record`` never
    sees it -- the files it replaced grew to 2.90 MB across three with nothing
    bounding them. The fix is to lend that hook this module's rotation rather
    than to write a second one.

    ``rotate_log`` is imported inside each case on purpose: a module-level
    import of a symbol that does not exist yet fails the file at COLLECTION,
    which would take the contention case above red with it and hide what the
    new cases actually prove.
    """

    def test_a_log_at_its_bound_rotates_into_the_first_generation(self, tmp_path):
        from lib.side_state import rotate_log

        log = tmp_path / "questions.jsonl"
        log.write_text("row\n" * 40)  # 160 B

        rotate_log(log, max_bytes=128, backups=5)

        assert not log.exists(), "the current file is renamed, not copied"
        assert log.with_name(log.name + ".1").read_text() == "row\n" * 40

    def test_a_log_under_its_bound_is_left_alone(self, tmp_path):
        from lib.side_state import rotate_log

        log = tmp_path / "questions.jsonl"
        log.write_text("row\n")

        rotate_log(log, max_bytes=4096, backups=5)

        assert log.read_text() == "row\n"
        assert not log.with_name(log.name + ".1").exists()

    def test_only_the_declared_generations_are_kept(self, tmp_path):
        from lib.side_state import rotate_log

        log = tmp_path / "questions.jsonl"
        for generation in ("first", "second", "third"):
            log.write_text(f"{generation}\n" * 40)
            rotate_log(log, max_bytes=128, backups=2)

        assert log.with_name(log.name + ".1").read_text().startswith("third")
        assert log.with_name(log.name + ".2").read_text().startswith("second")
        assert not log.with_name(log.name + ".3").exists(), (
            "backups=2 must bound the chain; the oldest generation is dropped"
        )

    def test_an_absent_log_creates_nothing_not_even_a_lock_sidecar(self, tmp_path):
        """The caller rotates BEFORE its first append, when there is no file yet.

        ``journal_lock`` mkdirs the parent and opens ``<name>.lock`` with mode
        ``a``, so taking the lock unconditionally would leave a sidecar beside
        a log that does not exist -- and would create the directory tree of a
        protocol the hook may have resolved wrongly.
        """
        from lib.side_state import rotate_log

        room = tmp_path / "empty"
        room.mkdir()

        rotate_log(room / "questions.jsonl", max_bytes=128, backups=5)

        assert list(room.iterdir()) == []

    def test_an_unwritable_directory_is_reported_by_returning_not_by_raising(
        self, tmp_path
    ):
        """A rotation failure must never fail the hook that asked for it.

        The caller's own append will fail right after and *that* is what the
        user is told about; a raise here would turn a logging problem into a
        hook crash.
        """
        from lib.side_state import rotate_log

        room = tmp_path / "read-only"
        room.mkdir()
        log = room / "questions.jsonl"
        log.write_text("row\n" * 40)
        room.chmod(0o500)
        try:
            rotate_log(log, max_bytes=128, backups=5)
        finally:
            room.chmod(0o700)

        assert log.exists(), "nothing could be renamed, and nothing was lost"
