"""Journal integrity: corruption, atomicity, and concurrent writers.

Each test here pins a defect measured against the live BGP journal (826
entries across one live file and seven archives), not a hypothetical one.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.hook_utils import drain_warnings  # noqa: E402
from lib.workflow_state.journal import (  # noqa: E402
    append_journal_event,
    get_journal_entries,
    rotate_journal,
)
from lib.workflow_state.schema import (  # noqa: E402
    JournalUnreadableError,
    dump_entries,
    leads_nowhere,
    load_entries,
)

_CORRUPT = "{ this is not: valid: yaml: ["
#: The bytes of a journal that cannot be read: no YAML, not UTF-8, and no such date.
_UNREADABLE = (_CORRUPT.encode(), b"- caf\xe9\n", b"- ts: 2026-99-99\n")


def _journal(protocol_dir: Path) -> Path:
    return protocol_dir / ".panther-ivy" / "workflow-journal.yaml"


def _drain_for(fn) -> list[str]:
    """Drain the warning buffer ``fn``'s own module pushes into.

    For a test that imports its code under test INSIDE the test. ``journal.py``
    and ``context.py`` bind ``push_warning`` at their own import, so the buffer
    a lazily imported function writes to is the one that was live when ITS
    module was imported. After a peer test purges ``lib.*`` from
    ``sys.modules`` (``test_tree_check.py``'s autouse teardown did, before it put
    them back), that lazy import builds fresh modules, while this file's
    module-level ``drain_warnings`` still drains the buffer bound at collection -- which is
    how the serial pair ``test_tree_check.py`` then this file failed two cases
    here, each green alone (hook-review ticket 44; ticket 22 fixed the same
    class in ``test_observability.py``). A call-time
    ``import_module("lib.hook_utils")`` is not enough on its own: some
    test files drop ``lib.hook_utils`` alone, leaving a cached journal
    module bound to the OLD buffer while the import returns a new one. Going
    through the function's own globals meets its ``push_warning`` on the one
    object whichever purger ran first. Tests that use the module-level imports
    above keep the module-level ``drain_warnings``: both were bound together.

    Args:
        fn: The function under test, as the test imported it.

    Returns:
        The drained warnings.
    """
    return fn.__globals__["push_warning"].__globals__["drain_warnings"]()


# ------------------------------------------------ old rows are read and kept as written
#
# Journal map ticket 13 (2026-09-21): `session_end` -> `turn_end`. The rows
# already on disk are a record. Every read door returns them exactly as written,
# the old `session_end` name and a retired type's old `reason` field included,
# and they are left byte-for-byte alone on disk, across a rotation too.

_LEGACY_ROWS = """\
- ts: '2026-09-03T00:00:00+00:00'
  type: session_end
  workflow: refine
  phase: '1'
  payload:
    reason: clean_stop
    clean: true
  event_id: aaaaaaaaaaaa
- ts: '2026-09-03T00:00:01+00:00'
  type: pending_dispatch
  workflow: refine
  phase: '1'
  payload:
    target_workflow: review
    reason: post-G0-SOUND
  event_id: bbbbbbbbbbbb
"""


def _legacy_entry(i: int) -> dict:
    if i % 2 == 0:
        payload = {"reason": "clean_stop", "clean": True}
        kind = "session_end"
    else:
        payload = {"target_workflow": "review", "reason": "post-G0-SOUND"}
        kind = "pending_dispatch"
    return {
        "ts": f"2026-09-03T00:{i // 60:02d}:{i % 60:02d}+00:00",
        "type": kind,
        "workflow": "refine",
        "phase": "1",
        "payload": payload,
        "event_id": f"{i:012d}",
    }


def test_legacy_rows_are_read_as_written(tmp_path):
    (tmp_path / ".panther-ivy").mkdir()
    _journal(tmp_path).write_text(_LEGACY_ROWS)

    entries = get_journal_entries(str(tmp_path))

    assert [e["type"] for e in entries] == ["session_end", "pending_dispatch"]
    assert entries[1]["payload"] == {"target_workflow": "review", "reason": "post-G0-SOUND"}
    assert _journal(tmp_path).read_text() == _LEGACY_ROWS, (
        "the journal is a record: the read door never rewrites it"
    )


def test_rotation_keeps_legacy_rows_spelled_as_written(tmp_path):
    """Rotation re-dumps the kept half, and both halves keep every row as written."""
    (tmp_path / ".panther-ivy").mkdir()
    dump_entries(_journal(tmp_path), [_legacy_entry(i) for i in range(201)])

    rotate_journal(str(tmp_path))

    kept = yaml.safe_load(_journal(tmp_path).read_text())
    archive_dir = tmp_path / ".panther-ivy" / "journal-archive"
    archived = [e for p in archive_dir.glob("*.yaml") for e in yaml.safe_load(p.read_text())]
    assert kept and archived, "rotation must have split the journal"
    for entry in kept + archived:
        assert entry["type"] in {"session_end", "pending_dispatch"}, entry
        assert "detail" not in entry["payload"], entry
    assert len(kept) + len(archived) == 201
    # And the read door reports the rotated file's rows as written.
    assert {e["type"] for e in get_journal_entries(str(tmp_path), last_n=500)} == {
        "session_end", "pending_dispatch",
    }


# ------------------------------------------------ skip_if: one critical section
#
# Hook-review ticket 44: an idempotent writer's "already recorded?" check and
# its append must share one critical section, and `journal_lock` is not
# reentrant, so the check runs inside the append. The race itself is pinned by
# tests/test_phase_gates_hook.py with real processes.


def test_skip_if_declines_with_none_and_writes_nothing(tmp_path):
    (tmp_path / ".panther-ivy").mkdir()
    _journal(tmp_path).write_text(_LEGACY_ROWS)
    seen: list[list[dict]] = []

    def decline(entries: list[dict]) -> bool:
        seen.append(entries)
        return True

    result = append_journal_event(
        str(tmp_path), "decision", {"summary": "s"}, "refine", "1", skip_if=decline
    )

    assert result is None
    assert _journal(tmp_path).read_text() == _LEGACY_ROWS
    assert [e["type"] for e in seen[0]] == ["session_end", "pending_dispatch"], (
        "the precondition sees the journal as written"
    )


def test_skip_if_returning_false_appends(tmp_path):
    result = append_journal_event(
        str(tmp_path), "decision", {"summary": "s"}, "refine", "1",
        skip_if=lambda entries: False,
    )

    assert result is True
    assert [e["type"] for e in load_entries(_journal(tmp_path))] == ["decision"]


def test_a_caller_minted_event_id_is_the_rows_id(tmp_path):
    """A writer that must cite its own row mints the id and hands it in."""
    result = append_journal_event(
        str(tmp_path), "decision", {"summary": "s"}, "refine", "1",
        event_id="0123456789ab",
    )

    assert result is True
    assert [e["event_id"] for e in load_entries(_journal(tmp_path))] == ["0123456789ab"]


def test_without_an_event_id_the_writer_mints_one(tmp_path):
    append_journal_event(str(tmp_path), "decision", {"summary": "s"}, "refine", "1")
    append_journal_event(str(tmp_path), "decision", {"summary": "t"}, "refine", "1")

    ids = [e["event_id"] for e in load_entries(_journal(tmp_path))]
    assert len(set(ids)) == 2
    assert all(isinstance(i, str) and len(i) == 12 for i in ids)


def test_load_entries_raises_on_corrupt_file(tmp_path):
    bad = tmp_path / "workflow-journal.yaml"
    bad.write_text(_CORRUPT)
    with pytest.raises(JournalUnreadableError):
        load_entries(bad)


def test_load_entries_raises_when_root_is_not_a_list(tmp_path):
    bad = tmp_path / "workflow-journal.yaml"
    bad.write_text("workflow: refine\nphase: '1'\n")
    with pytest.raises(JournalUnreadableError):
        load_entries(bad)


def test_load_entries_returns_empty_for_missing_file(tmp_path):
    assert load_entries(tmp_path / "absent.yaml") == []


def test_load_entries_returns_empty_in_a_linked_state_folder_with_no_journal(tmp_path):
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / ".panther-ivy").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    assert load_entries(_journal(tmp_path)) == []


@pytest.mark.parametrize("name", [".panther-ivy", ".panther-ivy/workflow-journal.yaml"])
def test_load_entries_raises_on_a_link_that_leads_nowhere(tmp_path, name):
    link = tmp_path / name
    link.parent.mkdir(exist_ok=True)
    link.symlink_to(tmp_path / "gone")
    with pytest.raises(JournalUnreadableError, match="cannot read journal at .*No such file"):
        load_entries(_journal(tmp_path))


def test_load_entries_raises_on_a_link_that_leads_to_itself(tmp_path):
    journal = _journal(tmp_path)
    journal.parent.mkdir(parents=True)
    journal.symlink_to(journal)
    with pytest.raises(JournalUnreadableError, match="cannot read journal at .*symbolic links"):
        load_entries(journal)


def test_load_entries_raises_when_the_state_folder_is_a_file(tmp_path):
    (tmp_path / ".panther-ivy").write_text("a file, where the folder should be")
    with pytest.raises(JournalUnreadableError, match="cannot read journal at .*Not a directory"):
        load_entries(_journal(tmp_path))


def test_load_entries_raises_when_the_state_folder_may_not_be_searched(tmp_path, monkeypatch):
    """What a state folder with no rights gives, staged so that root sees it too."""
    journal = _journal(tmp_path)
    stat = Path.stat

    def refused(path, **kwargs):
        if path == journal:
            raise PermissionError(13, "Permission denied", str(path))
        return stat(path, **kwargs)

    monkeypatch.setattr(Path, "stat", refused)
    with pytest.raises(JournalUnreadableError, match="cannot read journal at .*Permission denied"):
        load_entries(journal)


def test_append_moves_a_journal_link_that_leads_nowhere_aside(tmp_path):
    from lib.workflow_state.journal import append_journal_event

    _drain_for(append_journal_event)
    journal = _journal(tmp_path)
    journal.parent.mkdir(parents=True)
    journal.symlink_to(tmp_path / "gone.yaml")

    assert append_journal_event(str(tmp_path), "turn_end", {"reason": "clean_stop"}, "refine", "1")

    (aside,) = journal.parent.glob("*.corrupt-*")
    assert aside.readlink() == tmp_path / "gone.yaml"
    assert not journal.is_symlink()
    assert [entry["type"] for entry in load_entries(journal)] == ["turn_end"]
    assert any(aside.name in warning for warning in _drain_for(append_journal_event))


@pytest.mark.parametrize("corrupt", _UNREADABLE, ids=["yaml", "utf-8", "date"])
def test_append_quarantines_corrupt_journal_instead_of_overwriting(tmp_path, corrupt):
    """The 826-entry data-loss defect: an unparseable journal must be kept."""
    drain_warnings()
    panther = tmp_path / ".panther-ivy"
    panther.mkdir(parents=True)
    _journal(tmp_path).write_bytes(corrupt)

    ok = append_journal_event(
        str(tmp_path),
        event_type="turn_end",
        payload={"reason": "clean_stop"},
        workflow="refine",
        phase="1",
    )

    assert ok is True
    quarantined = list(panther.glob("workflow-journal.yaml.corrupt-*"))
    assert len(quarantined) == 1, "corrupt bytes must be preserved, not discarded"
    assert quarantined[0].read_bytes() == corrupt

    entries = yaml.safe_load(_journal(tmp_path).read_text())
    assert len(entries) == 1
    assert entries[0]["type"] == "turn_end"

    warnings = drain_warnings()
    assert any(
        "corrupt-" in w for w in warnings
    ), f"the operator must be told where the bytes went; got {warnings}"


#: A payload the C parser reads and the dumper cannot write back. libyaml reads at most
#: 1000 levels from version 0.2.6 on.
_DEEP = "{deep: " + "[" * 900 + "]" * 900 + "}"


def test_append_moves_a_journal_it_cannot_write_back_aside(tmp_path):
    drain_warnings()
    journal = _journal(tmp_path)
    journal.parent.mkdir(parents=True)
    old = f"- {{type: decision, payload: {_DEEP}}}\n".encode()
    journal.write_bytes(old)
    assert [e["type"] for e in get_journal_entries(str(tmp_path))] == ["decision"]

    assert append_journal_event(str(tmp_path), "turn_end", {"reason": "clean_stop"}, "refine", "1")

    (aside,) = journal.parent.glob("workflow-journal.yaml.corrupt-*")
    assert aside.read_bytes() == old
    assert [e["type"] for e in load_entries(journal)] == ["turn_end"]
    (warning,) = drain_warnings()
    assert "nests too deep to be written back" in warning and aside.name in warning


def test_a_new_row_too_deep_to_write_leaves_the_journal_where_it_is(tmp_path):
    """The dumper raises the same error, but the fault is the caller's row."""
    dump_entries(_journal(tmp_path), [_entry(1)])
    before = _journal(tmp_path).read_bytes()
    row = yaml.load(_DEEP, Loader=yaml.CSafeLoader)

    with pytest.raises(RecursionError):
        append_journal_event(str(tmp_path), "progress", row, "refine", "1")

    assert _journal(tmp_path).read_bytes() == before
    assert list(_journal(tmp_path).parent.glob("*.corrupt-*")) == []


def test_a_rotation_onto_an_archive_it_cannot_write_back_is_skipped(tmp_path):
    drain_warnings()
    dump_entries(_journal(tmp_path), [_entry(i) for i in range(5)])
    before = _journal(tmp_path).read_bytes()
    rotate_journal(str(tmp_path), max_entries=2)
    (archive,) = (tmp_path / ".panther-ivy" / "journal-archive").iterdir()
    old = f"- {{type: decision, payload: {_DEEP}}}\n"
    archive.write_text(old)
    _journal(tmp_path).write_bytes(before)

    rotate_journal(str(tmp_path), max_entries=2)

    assert (archive.read_text(), _journal(tmp_path).read_bytes()) == (old, before)
    (warning,) = drain_warnings()
    assert "skipping rotation: " in warning and "nests too deep" in warning


def test_a_rotation_into_a_folder_link_that_leads_nowhere_is_skipped(tmp_path):
    drain_warnings()
    dump_entries(_journal(tmp_path), [_entry(i) for i in range(5)])
    before = _journal(tmp_path).read_bytes()
    folder = tmp_path / ".panther-ivy" / "journal-archive"
    folder.symlink_to(tmp_path / "gone")

    rotate_journal(str(tmp_path), max_entries=2)

    assert _journal(tmp_path).read_bytes() == before
    assert folder.is_symlink() and not folder.exists()
    (warning,) = drain_warnings()
    assert "skipping rotation: " in warning


def _nested(levels: int) -> dict:
    value: list = []
    for _ in range(levels):
        value = [value]
    return {"kind": "x", "deep": value}


#: Nestings from one the dumper writes to one it does not, whatever the stack a test runs on. Every
#: one is tried: near the limit, a few frames more or less change what can be written.
_LEVELS = range(100, 421)


def test_no_new_row_moves_a_healthy_journal_aside(tmp_path):
    """The new row is at fault at every nesting, up to the last one the dumper writes."""
    refused = set()
    for levels in _LEVELS:
        dump_entries(_journal(tmp_path), [_entry(i) for i in range(5)])
        before = _journal(tmp_path).read_bytes()
        try:
            append_journal_event(str(tmp_path), "progress", _nested(levels), "refine", "1")
        except RecursionError:
            refused.add(levels)
            assert _journal(tmp_path).read_bytes() == before, levels
        else:
            assert len(load_entries(_journal(tmp_path))) == 6, levels
        names = {p.name for p in _journal(tmp_path).parent.iterdir()}
        assert names == {"workflow-journal.yaml", "workflow-journal.yaml.lock"}, levels
    assert refused == set(range(min(refused), _LEVELS.stop)) and min(refused) > _LEVELS.start


def test_an_old_row_never_stops_the_append_whatever_its_nesting(tmp_path):
    """A journal is moved aside at the first nesting it cannot be written back with."""
    moved = set()
    for levels in _LEVELS:
        home = tmp_path / str(levels)
        journal = _journal(home)
        journal.parent.mkdir(parents=True)
        journal.write_text(f"- {{type: decision, payload: {json.dumps(_nested(levels))}}}\n")
        assert append_journal_event(str(home), "turn_end", {"reason": "clean_stop"}, "refine", "1")
        aside = list(journal.parent.glob("*.corrupt-*"))
        types = [e["type"] for e in load_entries(journal)]
        assert types == (["turn_end"] if aside else ["decision", "turn_end"]), levels
        if aside:
            moved.add(levels)
    assert moved == set(range(min(moved), _LEVELS.stop)) and min(moved) > _LEVELS.start


def test_a_new_row_too_deep_to_write_leaves_a_journal_as_deep_where_it_is(tmp_path):
    """Moved aside, the journal would leave nothing behind: the row cannot start a fresh one."""
    refused = set()
    for levels in _LEVELS:
        home = tmp_path / str(levels)
        journal = _journal(home)
        journal.parent.mkdir(parents=True)
        old = f"- {{type: decision, payload: {json.dumps(_nested(levels))}}}\n"
        journal.write_text(old)
        try:
            append_journal_event(str(home), "progress", _nested(levels), "refine", "1")
        except RecursionError:
            refused.add(levels)
            assert journal.read_text() == old, levels
            assert list(journal.parent.glob("*.corrupt-*")) == [], levels
    assert refused == set(range(min(refused), _LEVELS.stop)) and min(refused) > _LEVELS.start


def test_a_journal_another_writer_started_meanwhile_is_kept(tmp_path, monkeypatch):
    """The deep journal is moved aside by a writer that takes no lock; its fresh row stays."""
    journal = _journal(tmp_path)
    journal.parent.mkdir(parents=True)
    journal.write_text(f"- {{type: decision, payload: {_DEEP}}}\n")

    def already_moved(path, target):
        dump_entries(path, [_entry(7)])
        raise FileNotFoundError(2, "No such file or directory", str(path))

    monkeypatch.setattr(Path, "rename", already_moved)
    assert append_journal_event(str(tmp_path), "turn_end", {"reason": "clean_stop"}, "refine", "1")
    first, second = load_entries(journal)
    assert first == _entry(7) and second["type"] == "turn_end"


def test_a_rotation_that_cannot_write_the_kept_half_changes_nothing(tmp_path):
    """At each nesting the journal is rotated whole or not at all."""
    drain_warnings()
    skipped = set()
    for levels in _LEVELS:
        home = tmp_path / str(levels)
        journal = _journal(home)
        journal.parent.mkdir(parents=True)
        flow = json.dumps([_entry(0), _entry(1), _entry(2) | {"payload": _nested(levels)}])
        journal.write_text(flow)

        rotate_journal(str(home), max_entries=2)

        warnings = drain_warnings()
        archives = list((journal.parent / "journal-archive").glob("*"))
        if warnings:
            skipped.add(levels)
            assert "skipping rotation: " in warnings[0] and "nests too deep" in warnings[0]
            assert (journal.read_text(), archives) == (flow, []), levels
        else:
            assert len(load_entries(journal)) == 2, levels
            assert load_entries(archives[0]) == [_entry(0)], levels
        names = {p.name for p in journal.parent.iterdir()} - {"journal-archive"}
        assert names == {"workflow-journal.yaml", "workflow-journal.yaml.lock"}, levels
    assert skipped == set(range(min(skipped), _LEVELS.stop)) and min(skipped) > _LEVELS.start


class _Unserializable:
    """yaml.safe_dump raises RepresenterError on an arbitrary object."""


def test_dump_entries_leaves_no_partial_file_on_serialization_failure(tmp_path):
    """A dump that raises mid-write must not truncate the existing journal."""
    path = tmp_path / "workflow-journal.yaml"
    good = [
        {
            "ts": "2026-09-03T00:00:00+00:00",
            "type": "turn_end",
            "workflow": None,
            "phase": None,
            "payload": {},
            "event_id": "abc123def456",
        }
    ]
    dump_entries(path, good)

    with pytest.raises(Exception):
        dump_entries(path, good + [{"payload": _Unserializable()}])

    assert load_entries(path) == good, "original journal must survive a failed dump"
    leftovers = [p.name for p in tmp_path.iterdir() if ".tmp" in p.name]
    assert not leftovers, f"no temp file may be left behind; found {leftovers}"


def _entry(i: int) -> dict:
    return {
        "ts": f"2026-09-03T00:00:{i:02d}+00:00",
        "type": "progress",
        "workflow": "refine",
        "phase": "1",
        "payload": {"detail": str(i)},
        "event_id": f"{i:012d}",
    }


def test_rotate_does_not_truncate_the_journal_when_the_journal_write_fails(
    tmp_path, monkeypatch
):
    """The distinguishing atomicity test for rotation.

    Rotation writes the archive, then the truncated journal. With raw
    ``open(path, "w")`` the journal is truncated before the bytes land, so a
    failure there loses the kept half outright. Routed through
    ``dump_entries``, the failure discards a temp file and the journal is
    untouched.

    A "no .tmp files left behind" assertion does NOT discriminate here --
    the unfixed implementation never creates one, so it passes either way.
    Failing the journal write is what separates the two.
    """
    from lib.workflow_state import schema as schema_mod
    from lib.workflow_state.journal import rotate_journal

    panther = tmp_path / ".panther-ivy"
    panther.mkdir(parents=True)
    entries = [_entry(i) for i in range(250)]
    dump_entries(_journal(tmp_path), entries)

    real_replace = schema_mod.os.replace

    def _fail_on_journal(src, dst):
        if str(dst).endswith("workflow-journal.yaml"):
            raise OSError("simulated crash between archive and journal write")
        return real_replace(src, dst)

    monkeypatch.setattr(schema_mod.os, "replace", _fail_on_journal)

    _drain_for(rotate_journal)
    rotate_journal(str(tmp_path))

    (warning,) = _drain_for(rotate_journal)
    assert "not rotated: OSError: simulated crash" in warning
    assert len(load_entries(_journal(tmp_path))) == 250, (
        "a failed journal write must leave the journal intact; the archived "
        "half is recoverable from the archive file"
    )
    leftovers = [p.name for p in panther.rglob("*") if ".tmp" in p.name]
    assert not leftovers, f"the temp file must be cleaned up; found {leftovers}"


def _refuse_writes_of(journal: Path, monkeypatch) -> None:
    """Every later write of *journal* fails; one of any other file is made."""
    real_replace = os.replace

    def refused(src, dst):
        # The real journal alone: the kept half's trial beside it is written.
        if Path(dst) == journal:
            raise OSError("no space left")
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", refused)


def test_a_rotation_tried_again_archives_each_row_once(tmp_path, monkeypatch):
    """The archive was written and the journal was not, so the same half comes round again.

    A row is known by its id, also when it changed after it was archived. Rows with no id of
    their own are compared whole, and two of them that are alike in one half are two rows.
    """
    drain_warnings()
    journal = _journal(tmp_path)
    no_id = {"ts": "2026-05-01T00:00:00+00:00", "type": "decision", "payload": {}}
    older = [_entry(0), no_id, no_id, "bare text", _entry(4) | {"event_id": ["a", "list"]}]
    rows = older + [_entry(i) for i in range(5, 10)]
    dump_entries(journal, rows)
    with monkeypatch.context() as broken:
        _refuse_writes_of(journal, broken)
        for _ in range(3):
            rotate_journal(str(tmp_path), max_entries=5)
        (archive,) = (journal.parent / "journal-archive").iterdir()
        assert load_entries(archive) == rows[:5]
        assert load_entries(journal) == rows

    rows += [_entry(10), _entry(11)]
    dump_entries(journal, [rows[0] | {"session_id": "stamped-later"}, *rows[1:]])
    rotate_journal(str(tmp_path), max_entries=5)
    assert load_entries(archive) == rows[:6]
    assert load_entries(journal) == rows[6:]
    assert len(drain_warnings()) == 3


def _earlier_archive(protocol_dir: Path, day: str, rows: list) -> Path:
    """An archive of an earlier day, as a rotation of that day left it."""
    archive = _journal(protocol_dir).parent / "journal-archive" / f"{day}.yaml"
    dump_entries(archive, rows)
    return archive


def _archive_of_today(folder: Path, *earlier: Path) -> Path:
    (today,) = set(folder.iterdir()) - set(earlier)
    return today


def test_a_rotation_tried_again_on_a_later_day_archives_each_row_once(tmp_path):
    """The archive of the day before holds rows that its rotation could not take out."""
    drain_warnings()
    journal = _journal(tmp_path)
    no_id = {"ts": "2026-05-01T00:00:00+00:00", "type": "decision", "payload": {}}
    rows = [_entry(0), no_id, "bare text", *(_entry(i) for i in range(3, 12))]
    earlier = _earlier_archive(tmp_path, "2026-05-02", rows[:4])
    dump_entries(journal, [rows[0] | {"session_id": "stamped-later"}, *rows[1:]])

    rotate_journal(str(tmp_path), max_entries=5)

    today = _archive_of_today(earlier.parent, earlier)
    assert load_entries(earlier) == rows[:4]
    assert load_entries(today) == rows[4:6]
    assert load_entries(journal) == rows[6:]
    assert drain_warnings() == []


def test_a_rotation_tried_twice_on_the_later_day_archives_each_row_once(tmp_path, monkeypatch):
    """The day's own archive is there by then, and the one of the day before is still read."""
    drain_warnings()
    journal = _journal(tmp_path)
    rows = [_entry(i) for i in range(10)]
    earlier = _earlier_archive(tmp_path, "2026-05-02", rows[:3])
    dump_entries(journal, rows)
    with monkeypatch.context() as broken:
        _refuse_writes_of(journal, broken)
        rotate_journal(str(tmp_path), max_entries=5)
    today = _archive_of_today(earlier.parent, earlier)
    assert load_entries(today) == rows[3:5]
    assert load_entries(journal) == rows

    rotate_journal(str(tmp_path), max_entries=5)

    assert load_entries(today) == rows[3:5]
    assert load_entries(earlier) == rows[:3]
    assert load_entries(journal) == rows[5:]
    (warning,) = drain_warnings()
    assert "no space left" in warning


def test_a_rotation_whose_rows_an_earlier_day_holds_writes_no_archive(tmp_path):
    """An empty archive would be the newest one, and hide the rows from the next rotation."""
    journal = _journal(tmp_path)
    rows = [_entry(i) for i in range(6)]
    earlier = _earlier_archive(tmp_path, "2026-05-02", rows[:3])
    dump_entries(journal, rows)

    rotate_journal(str(tmp_path), max_entries=5)

    assert list(earlier.parent.iterdir()) == [earlier]
    assert load_entries(earlier) == rows[:3]
    assert load_entries(journal) == rows[3:]


def test_a_rotation_reads_the_newest_earlier_archive_and_no_other(tmp_path):
    """Neither an older archive, nor a later one, nor a file of another name is read."""
    drain_warnings()
    rows = [_entry(i) for i in range(6)]
    newest = _earlier_archive(tmp_path, "2026-05-02", rows[:1])
    others = [
        newest.with_name(name)
        for name in ("2026-05-01.yaml", "2999-01-01.yaml", "2026-05-03-copy.yaml", "notes.yaml")
    ]
    for other in others:
        other.write_text(_CORRUPT)
    dump_entries(_journal(tmp_path), rows)

    rotate_journal(str(tmp_path), max_entries=5)

    today = _archive_of_today(newest.parent, newest, *others)
    assert load_entries(today) == rows[1:3]
    assert drain_warnings() == []


def test_a_journal_that_needs_no_rotation_reads_no_earlier_archive(tmp_path):
    drain_warnings()
    _earlier_archive(tmp_path, "2026-05-02", []).write_text(_CORRUPT)
    dump_entries(_journal(tmp_path), [_entry(i) for i in range(5)])

    rotate_journal(str(tmp_path), max_entries=5)

    assert drain_warnings() == []


def test_an_earlier_archive_that_cannot_be_read_does_not_stop_the_rotation(tmp_path):
    """It stays unreadable on every later day, and the journal must not grow for it."""
    drain_warnings()
    rows = [_entry(i) for i in range(6)]
    earlier = _earlier_archive(tmp_path, "2026-05-02", rows[:3])
    earlier.write_text(_CORRUPT)
    dump_entries(_journal(tmp_path), rows)

    rotate_journal(str(tmp_path), max_entries=5)

    assert earlier.read_text() == _CORRUPT
    assert load_entries(_archive_of_today(earlier.parent, earlier)) == rows[:3]
    assert load_entries(_journal(tmp_path)) == rows[3:]
    (warning,) = drain_warnings()
    assert warning.startswith("[ivy-journal] earlier archive 2026-05-02.yaml not compared: ")


def test_an_archive_folder_that_cannot_be_listed_does_not_stop_the_rotation(tmp_path):
    drain_warnings()
    rows = [_entry(i) for i in range(6)]
    earlier = _earlier_archive(tmp_path, "2026-05-02", rows[:3])
    dump_entries(_journal(tmp_path), rows)
    earlier.parent.chmod(0o333)
    try:
        rotate_journal(str(tmp_path), max_entries=5)
    finally:
        earlier.parent.chmod(0o755)

    assert load_entries(_archive_of_today(earlier.parent, earlier)) == rows[:3]
    assert load_entries(_journal(tmp_path)) == rows[3:]
    (warning,) = drain_warnings()
    assert warning.startswith("[ivy-journal] earlier archives not compared: ")


def test_an_empty_id_is_no_id_in_a_rotation(tmp_path):
    """Two rows with an empty id are two rows, and one equal to an archived row is that row."""
    journal = _journal(tmp_path)
    held, other = (_entry(i) | {"event_id": ""} for i in range(2))
    for rows in ([held, _entry(2), _entry(3), _entry(4)], [held, other, _entry(5), _entry(6)]):
        dump_entries(journal, rows)
        rotate_journal(str(tmp_path), max_entries=3)
    (archive,) = (journal.parent / "journal-archive").iterdir()
    assert load_entries(archive) == [held, _entry(2), other]
    assert load_entries(journal) == [_entry(5), _entry(6)]


def test_rotate_uses_atomic_writes_and_preserves_every_entry(tmp_path):
    """Regression guard on split ordering -- not RED evidence.

    This passes against the unfixed implementation too; it pins that the
    archive/keep split loses nothing and preserves order, which the routing
    change in this task must not break.
    """
    from lib.workflow_state.journal import rotate_journal

    panther = tmp_path / ".panther-ivy"
    panther.mkdir(parents=True)
    entries = [_entry(i) for i in range(250)]
    dump_entries(_journal(tmp_path), entries)

    rotate_journal(str(tmp_path))

    kept = load_entries(_journal(tmp_path))
    archives = list((panther / "journal-archive").glob("*.yaml"))
    assert len(archives) == 1
    archived = load_entries(archives[0])

    assert len(archived) + len(kept) == 250, "rotation must not lose or duplicate"
    assert [e["event_id"] for e in archived + kept] == [
        e["event_id"] for e in entries
    ], "rotation must preserve order across the archive/keep boundary"
    leftovers = [p.name for p in panther.rglob("*") if ".tmp" in p.name]
    assert not leftovers, f"no temp file may be left behind; found {leftovers}"


# Each writer is a fresh interpreter started by command line, as a hook is. It
# imports nothing by this module's name: ivy-lsp's tests hold a file of the same
# name, and a child that met that repository's `tests` package first on its path
# could not load a writer from it.
_JOURNAL_WRITER = """\
import sys

sys.path.insert(0, sys.argv[1])
from lib.workflow_state.journal import append_journal_event

for i in range(int(sys.argv[3])):
    append_journal_event(sys.argv[2], "progress", {"detail": f"w{i}"}, "refine", "1")
"""


def test_concurrent_appends_from_separate_processes_lose_nothing(tmp_path):
    """Separate OS processes, matching the real hook model.

    Threads would not exercise this: flock serialises processes, and the race
    being closed is one plugin hook process against another (and, once the
    ivy-lsp mirror lands, against the MCP server, which is a different
    program entirely).
    """
    import os
    import subprocess

    panther = tmp_path / ".panther-ivy"
    panther.mkdir(parents=True)
    hooks_scripts = str(PLUGIN_ROOT / "hooks" / "scripts")

    per_proc, procs_n = 50, 4
    procs = [
        subprocess.Popen(
            [
                sys.executable,
                "-c",
                _JOURNAL_WRITER,
                hooks_scripts,
                str(tmp_path),
                str(per_proc),
            ],
            env=dict(os.environ),
        )
        for _ in range(procs_n)
    ]
    for proc in procs:
        assert proc.wait(timeout=120) == 0, (
            "a writer process died; the race test proves nothing"
        )

    entries = load_entries(_journal(tmp_path))
    assert len(entries) == per_proc * procs_n
    assert len({e["event_id"] for e in entries}) == per_proc * procs_n


def test_a_hand_edited_journal_is_kept_by_an_append_under_an_ascii_locale(tmp_path):
    """Read by the locale, its text would pass for a broken file and be moved aside."""
    import os
    import subprocess

    _journal(tmp_path).parent.mkdir(parents=True)
    _journal(tmp_path).write_text("- text: caf\u00e9\n", encoding="utf-8")
    ascii_only = (
        "import codecs, locale\n"
        "assert codecs.lookup(locale.getpreferredencoding(False)).name == 'ascii'\n"
    )
    subprocess.run(
        [
            sys.executable,
            "-c",
            ascii_only + _JOURNAL_WRITER,
            str(PLUGIN_ROOT / "hooks" / "scripts"),
            str(tmp_path),
            "1",
        ],
        env={**os.environ, "LC_ALL": "C", "PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0"},
        check=True,
        timeout=60,
    )

    assert not list(_journal(tmp_path).parent.glob("*.corrupt-*"))
    kept, added = load_entries(_journal(tmp_path))
    assert kept == {"text": "caf\u00e9"} and added["payload"] == {"detail": "w0"}


@pytest.mark.parametrize("corrupt", _UNREADABLE, ids=["yaml", "utf-8", "date"])
def test_get_journal_entries_warns_when_the_journal_is_unreadable(tmp_path, corrupt):
    """Warm-resume reads this; a silent [] makes corrupt look like fresh."""
    from lib.workflow_state.journal import get_journal_entries

    _drain_for(get_journal_entries)

    panther = tmp_path / ".panther-ivy"
    panther.mkdir(parents=True)
    _journal(tmp_path).write_bytes(corrupt)

    assert get_journal_entries(str(tmp_path)) == []
    warnings = _drain_for(get_journal_entries)
    assert any("unreadable" in w for w in warnings), (
        f"a corrupt journal must not read as 'no history' in silence; "
        f"got {warnings}"
    )


def test_no_bare_append_journal_event_calls():
    """Tripwire: a journal write whose return value is thrown away.

    This catches a *discarded* return, not an *unused* one -- assigning to a
    variable and never reading it still passes. It is a lint, not a proof;
    each call site was also read by hand.
    """
    import ast

    hooks = PLUGIN_ROOT / "hooks" / "scripts"
    offenders = []
    for path in sorted(hooks.rglob("*.py")):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            # A bare Expr statement wrapping the call discards the result.
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
                fn = node.value.func
                name = getattr(fn, "id", None) or getattr(fn, "attr", None)
                if name == "append_journal_event":
                    offenders.append(f"{path.name}:{node.lineno}")
    assert not offenders, f"journal writes with a discarded return: {offenders}"


# Remaining subprocess-spawn call sites with no env=, keyed by the path
# relative to PLUGIN_ROOT so two files sharing a basename across the two
# scanned trees cannot share one cap. The original snapshot listed only
# tests/ (all but test_render_mode_phase.py::_run and
# test_post_workflow_render_project_md.py::_run_hook were out of scope for
# that batch -- see followup-batch-report.md for its source); hook-review
# ticket 20 extended the walk to hooks/scripts/ (2026-09-22), drained the
# tests/ backlog in one landing and the eight hook-script sites in the next,
# so the dict is EMPTY: every spawn under either tree passes env=, and the
# first one that does not fails this test outright. The dict stays, empty,
# as the place a deliberately tolerated site would have to be named.
#
# This is a ratchet, not a blanket exemption: it caps the count tolerated
# per file, so it still catches an ADDITIONAL un-isolated call landing in
# one of these files, and catches every offender in any OTHER file
# outright. It does not catch a same-file swap (one call fixed, a new one
# added, count unchanged), and a file's cap must be lowered by hand once
# its backlog is actually fixed -- the cap does not tighten itself. A cap
# can therefore sit above the real count: tests/test_gates_registry.py was
# capped at 1 with 0 live offenders when the walk was extended, so its
# entry had gone stale before the drain even started.
_KNOWN_SUBPROCESS_ENV_OFFENDER_COUNTS: dict[str, int] = {
}

# The subprocess functions that actually spawn a child process and
# therefore inherit (or don't) the ambient environment. Excludes
# subprocess.PIPE/DEVNULL and other non-call attributes.
_SUBPROCESS_SPAWN_NAMES = frozenset(
    {"run", "Popen", "call", "check_call", "check_output"}
)


def test_no_subprocess_spawn_without_explicit_env():
    """Tripwire: a subprocess-spawning call with no env= inherits ambient state.

    Sibling of test_no_bare_append_journal_event_calls above, for a
    different hazard: two test-helper functions independently reached for
    subprocess.run() with no env= in this same plan
    (test_render_mode_phase.py::_run and
    test_post_workflow_render_project_md.py::_run_hook) before either was
    fixed -- a hook or script that reads IVY_WORKSPACE_ROOT can silently
    resolve into a real, live workspace instead of the test's tmp_path.
    This rule is what stops the next file from doing the same.

    Covers run, Popen, call, check_call, and check_output, reached any of
    three ways: subprocess.X(...) after ``import subprocess``, sp.X(...)
    after ``import subprocess as sp``, or a bare X(...) after
    ``from subprocess import X [as Y]``. Module aliasing matters in
    practice, not just in theory: test_mcp_health_state.py has a live
    subprocess.Popen(...) call that a detector recognising only the
    literal name "subprocess" (or only ``run``) would miss entirely --
    that call already passes env=, so it is not a reported offender, but
    an unsafe call in the same shape would have passed unnoticed under a
    narrower detector.

    The walk covers two trees -- tests/ and hooks/scripts/ -- because the
    hazard is the hook's, not the test's: a hook script that spawns a
    child with no env= hands it whatever the ambient session carries.
    Offenders are keyed by the path relative to PLUGIN_ROOT, not by
    basename, so two files sharing a name across the two trees cannot
    share one cap.

    This catches a missing env= keyword, not a wrong value or an env
    assembled via **kwargs -- it is a lint, not a proof. Nor does the
    _KNOWN_SUBPROCESS_ENV_OFFENDER_COUNTS ratchet catch a same-file swap
    (one call fixed, a new one added, count unchanged), and its caps do
    not tighten themselves as backlog entries get fixed. Some flagged
    calls may not actually need isolation (e.g. probing a script's own
    --version); each is a candidate for review, not a confirmed bug.
    _KNOWN_SUBPROCESS_ENV_OFFENDER_COUNTS is a backlog snapshot, not a
    verdict that a listed call is safe -- and since hook-review ticket 20
    (2026-09-22) it is empty: both trees are drained, so a new offender
    under tests/ or hooks/scripts/ fails this test outright.
    """
    import ast

    scan_roots = (PLUGIN_ROOT / "tests", PLUGIN_ROOT / "hooks" / "scripts")
    offenders_by_file: dict[str, list[str]] = {}
    scanned = sorted(p for root in scan_roots for p in root.rglob("*.py"))
    for path in scanned:
        # Keyed by the path relative to PLUGIN_ROOT, not the basename, so
        # two files sharing a basename across the two trees cannot share
        # one cap.
        key = path.relative_to(PLUGIN_ROOT).as_posix()
        tree = ast.parse(path.read_text())
        # Local names bound to the subprocess module itself -- `import
        # subprocess` or `import subprocess as sp` -- so `sp.run(...)` is
        # recognised the same as `subprocess.run(...)`.
        module_aliases = {
            alias.asname or alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
            if alias.name == "subprocess"
        }
        # Local name -> real subprocess name for `from subprocess import X
        # [as Y]`, so a bare `Y(...)` call is recognised the same as
        # `subprocess.X(...)`.
        imported_spawns = {
            alias.asname or alias.name: alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module == "subprocess"
            for alias in node.names
            if alias.name in _SUBPROCESS_SPAWN_NAMES
        }
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            spawn_name = None
            if (
                isinstance(fn, ast.Attribute)
                and fn.attr in _SUBPROCESS_SPAWN_NAMES
                and isinstance(fn.value, ast.Name)
                and fn.value.id in module_aliases
            ):
                spawn_name = fn.attr
            elif isinstance(fn, ast.Name) and fn.id in imported_spawns:
                spawn_name = imported_spawns[fn.id]
            if spawn_name is None:
                continue
            if any(kw.arg == "env" for kw in node.keywords):
                continue
            offenders_by_file.setdefault(key, []).append(
                f"{node.lineno}({spawn_name})"
            )

    newly_failing = []
    for filename, entries in sorted(offenders_by_file.items()):
        cap = _KNOWN_SUBPROCESS_ENV_OFFENDER_COUNTS.get(filename, 0)
        if len(entries) > cap:
            newly_failing.extend(f"{filename}:{e}" for e in entries)

    assert not newly_failing, (
        "subprocess spawn call with no env= beyond the known backlog "
        f"(see _KNOWN_SUBPROCESS_ENV_OFFENDER_COUNTS): {newly_failing}"
    )


def _seed_active_workflow(root: Path, protocol: str) -> None:
    d = root / "protocol-testing" / protocol / ".panther-ivy"
    d.mkdir(parents=True, exist_ok=True)
    (d / "active-workflow").write_text("workflow: refine\nphase: '1'\n")


def test_a_writer_that_names_nothing_is_filed_nowhere(tmp_path, monkeypatch):
    """Journal map ticket 06 (landed by 16): the scan step is gone.

    One flag used to make a bare resolution "unambiguous" and file the row
    there; the writer now names its home or owns a flag, and a lone flag that
    is not this session's is someone else's work.
    """
    from lib.workflow_state.context import journal_destination

    _seed_active_workflow(tmp_path, "bgp")
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))

    assert journal_destination() is None
    assert journal_destination("bgp") == str(tmp_path / "protocol-testing" / "bgp")


def test_readers_sweep_every_home_with_no_ambiguity_to_warn_about(
    tmp_path, monkeypatch
):
    """Two protocols mid-workflow are two homes a reader visits, not a choice.

    The plugin used to scan subdirs and return the alphabetically-first match
    (then, after a fix, warn and fall back to the root); ivy-lsp's
    _resolve_protocol_dir never had that step, so the two writers could target
    different journals for the same nominal protocol. With no scan on either
    surface there is nothing to pick and nothing to warn about.
    """
    from lib.workflow_state.context import find_active_flags, journal_destination

    _drain_for(journal_destination)

    for name in ("apt", "bgp"):
        _seed_active_workflow(tmp_path, name)
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))

    assert find_active_flags() == [
        str(tmp_path / "protocol-testing" / "apt"),
        str(tmp_path / "protocol-testing" / "bgp"),
    ]
    assert journal_destination() is None
    # Drained where context.py pushes: the collection-time buffer would read
    # [] here after a peer's purge whatever was warned, and pass vacuously.
    assert _drain_for(journal_destination) == []


@pytest.mark.parametrize("corrupt", _UNREADABLE, ids=["yaml", "utf-8", "date"])
def test_rotate_leaves_an_unreadable_journal_untouched(tmp_path, corrupt):
    """Rotation is maintenance: it must not consume the quarantine path's input."""
    from lib.workflow_state.journal import rotate_journal

    _drain_for(rotate_journal)

    panther = tmp_path / ".panther-ivy"
    panther.mkdir(parents=True)
    _journal(tmp_path).write_bytes(corrupt)

    rotate_journal(str(tmp_path))

    assert _journal(tmp_path).read_bytes() == corrupt
    assert not (panther / "journal-archive").exists()
    assert any("rotation" in w for w in _drain_for(rotate_journal))


# ------------------------------------------------ a PyYAML with no C parser
#
# The reader requires PyYAML's C parser. Where it is missing, every journal
# operation that reads the file raises the reader's own missing-parser error and
# touches nothing: an append that treated it as a corrupt journal would rename a
# healthy one aside, and a rotation that went on would archive from a file it
# could not read.


def _parser_missing_for(fn):
    """The missing-parser error class, as the reader ``fn`` calls binds it."""
    return fn.__globals__["load_entries"].__globals__["JournalParserMissingError"]


def test_without_the_c_parser_an_append_raises_and_leaves_the_journal_in_place(
    tmp_path, monkeypatch
):
    from lib.workflow_state.journal import append_journal_event

    panther = tmp_path / ".panther-ivy"
    panther.mkdir(parents=True)
    dump_entries(_journal(tmp_path), [_entry(i) for i in range(3)])
    before = _journal(tmp_path).read_bytes()
    monkeypatch.delattr(yaml, "CSafeLoader")

    with pytest.raises(_parser_missing_for(append_journal_event)):
        append_journal_event(
            str(tmp_path),
            event_type="turn_end",
            payload={"reason": "clean_stop"},
            workflow="refine",
            phase="1",
        )

    assert _journal(tmp_path).read_bytes() == before
    assert list(panther.glob("workflow-journal.yaml.corrupt-*")) == []


def test_without_the_c_parser_the_read_door_and_the_rotation_raise(tmp_path, monkeypatch):
    from lib.workflow_state.journal import get_journal_entries, rotate_journal

    panther = tmp_path / ".panther-ivy"
    panther.mkdir(parents=True)
    dump_entries(_journal(tmp_path), [_entry(i) for i in range(5)])
    before = _journal(tmp_path).read_bytes()
    monkeypatch.delattr(yaml, "CSafeLoader")
    missing = _parser_missing_for(get_journal_entries)

    with pytest.raises(missing):
        get_journal_entries(str(tmp_path))
    with pytest.raises(missing):
        rotate_journal(str(tmp_path), max_entries=2)

    assert _journal(tmp_path).read_bytes() == before
    assert not (panther / "journal-archive").exists()


_ROW = ("turn_end", {"reason": "clean_stop"}, "refine", "1")


@pytest.mark.parametrize("lock_there", [False, True])
def test_an_append_in_a_folder_it_may_not_write_warns_and_returns_false(tmp_path, lock_there):
    """Refused at the lock file while there is none, and at the journal's own write beside one."""
    drain_warnings()
    journal = _journal(tmp_path)
    dump_entries(journal, [_entry(1)])
    if lock_there:
        journal.with_name(journal.name + ".lock").touch()
    before = journal.read_bytes()
    journal.parent.chmod(0o555)
    try:
        appended = append_journal_event(str(tmp_path), *_ROW)
    finally:
        journal.parent.chmod(0o755)

    assert appended is False
    assert journal.read_bytes() == before
    (warning,) = drain_warnings()
    assert warning.startswith(f"[ivy-journal] turn_end not written to {journal}: PermissionError: ")


def test_an_append_whose_state_folder_is_a_link_that_leads_nowhere_returns_false(tmp_path):
    drain_warnings()
    folder = tmp_path / ".panther-ivy"
    folder.symlink_to(tmp_path / "gone")

    assert append_journal_event(str(tmp_path), *_ROW) is False

    assert folder.is_symlink() and not folder.exists()
    (warning,) = drain_warnings()
    assert f"turn_end not written to {_journal(tmp_path)}: FileExistsError: " in warning


def test_an_append_that_cannot_move_a_broken_journal_aside_returns_false(tmp_path):
    drain_warnings()
    journal = _journal(tmp_path)
    journal.parent.mkdir(parents=True)
    journal.write_text(_CORRUPT)
    journal.with_name(journal.name + ".lock").touch()
    journal.parent.chmod(0o555)
    try:
        appended = append_journal_event(str(tmp_path), *_ROW)
    finally:
        journal.parent.chmod(0o755)

    assert appended is False
    assert journal.read_text() == _CORRUPT
    (warning,) = drain_warnings()
    assert "turn_end not written to " in warning and "a fresh journal" not in warning


@pytest.mark.parametrize("lock_there", [False, True])
def test_a_rotation_in_a_folder_it_may_not_write_warns_and_changes_nothing(tmp_path, lock_there):
    drain_warnings()
    journal = _journal(tmp_path)
    dump_entries(journal, [_entry(i) for i in range(5)])
    if lock_there:
        journal.with_name(journal.name + ".lock").touch()
    before = journal.read_bytes()
    journal.parent.chmod(0o555)
    try:
        rotate_journal(str(tmp_path), max_entries=2)
    finally:
        journal.parent.chmod(0o755)

    assert journal.read_bytes() == before
    assert not (journal.parent / "journal-archive").exists()
    (warning,) = drain_warnings()
    assert warning.startswith(f"[ivy-journal] {journal} not rotated: PermissionError: ")


@pytest.mark.parametrize(
    "path, answer",
    [("whole", False), ("link", False), ("absent", False), ("dead", True), ("loop", True)],
)
def test_only_a_link_with_nothing_behind_it_leads_nowhere(tmp_path, path, answer):
    (tmp_path / "whole").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "whole")
    (tmp_path / "dead").symlink_to(tmp_path / "gone")
    (tmp_path / "loop").symlink_to(tmp_path / "loop")

    assert leads_nowhere(tmp_path / path) is answer


def test_an_append_in_a_folder_it_may_not_list_is_written_and_says_so(tmp_path):
    """Such a folder takes the rename but cannot be opened to sync it: the row is there."""
    drain_warnings()
    journal = _journal(tmp_path)
    dump_entries(journal, [_entry(1)])
    journal.parent.chmod(0o300)
    try:
        appended = append_journal_event(str(tmp_path), *_ROW)
    finally:
        journal.parent.chmod(0o755)

    assert appended is True
    assert [row["type"] for row in load_entries(journal)][1:] == ["turn_end"]
    assert drain_warnings() == []


def test_a_broken_journal_moved_aside_before_a_failed_write_is_not_said_to_be_replaced(
    tmp_path, monkeypatch
):
    """The disk is full once the broken file is out of the way: there is no journal then."""
    drain_warnings()
    journal = _journal(tmp_path)
    journal.parent.mkdir(parents=True)
    journal.write_text(_CORRUPT)

    def full(*args):
        raise OSError("no space left")

    monkeypatch.setattr("os.replace", full)
    assert append_journal_event(str(tmp_path), *_ROW) is False

    assert not journal.exists()
    moved, refused = drain_warnings()
    assert "moved to workflow-journal.yaml.corrupt-" in moved
    assert ", and the next event starts a fresh journal" in moved
    assert "turn_end not written to " in refused
