"""The session-start sweep in ``workspace/detect.py``: three families, one pass.

Session folders, under ``$IVY_OBSERVABILITY_DIR/sessions`` (else
``<root>/.observability/sessions``), go whole and only while they exceed the
folder cap together: the least recently written first, never the calling
session's own, never one written in the last day, never one the ``by-start/``
index does not list. Each removal leaves a row in ``removals.jsonl``.

A statusline per-session directory of the cache lasts as long as its session's
Session folder: it goes when the root stamped in its file holds no folder for
its session and it is a day old, or in the pass that removes its folder. A
cache directory whose recorded workspace root no longer exists goes whole. No
pass touches the calling session's own.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
DETECT = SCRIPTS / "workspace" / "detect.py"
sys.path.insert(0, str(SCRIPTS))

_DAY = 86400
_MINE = "11111111-2222-3333-4444-555555555555"


def _load_detect():
    spec = importlib.util.spec_from_file_location("workspace_detect_under_test", DETECT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _drain_warnings() -> list[str]:
    """Drain the warning buffer of the ``lib.hook_utils`` detect.py just imported.

    Bound at call time, not at import: another test in the same xdist worker
    may purge ``lib.*`` from ``sys.modules`` (``test_workflow_context.py``
    does), after which a module-level ``from lib.hook_utils import
    drain_warnings`` reads a buffer the re-imported module no longer writes
    to -- the "passes alone, fails under xdist" stale-binding shape.
    """
    return importlib.import_module("lib.hook_utils").drain_warnings()


def _session_dir(
    root: Path, name: str, *, age_days: float, file_age_days: float | None = None
) -> Path:
    """A session directory ``age_days`` old, holding one file of the same age.

    ``file_age_days`` sets the file's age apart from the directory's, which is
    how the two keyings -- newest entry versus directory mtime -- are told
    apart.
    """
    path = root / name
    path.mkdir(parents=True)
    events = path / "events.jsonl"
    events.write_text("{}\n")
    now = time.time()
    file_age = age_days if file_age_days is None else file_age_days
    os.utime(events, (now - file_age * _DAY, now - file_age * _DAY))
    os.utime(path, (now - age_days * _DAY, now - age_days * _DAY))
    return path


@pytest.fixture
def roots(tmp_path, monkeypatch):
    """(observability sessions root, one overlay sessions root, workspace root)."""
    obs = tmp_path / "obs"
    cache = tmp_path / "cache"
    monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(obs))
    monkeypatch.setenv("PANTHER_IVY_STATUSLINE_CACHE_ROOT", str(cache))
    monkeypatch.delenv("IVY_SESSION_ID", raising=False)
    return obs / "sessions", cache / "abc123def456" / "bgp" / "sessions", tmp_path


_GB = 1_000_000_000


def _age_tree(folder: Path, age_days: float) -> None:
    """Date a folder and everything in it ``age_days`` back."""
    then = time.time() - age_days * _DAY
    for path in [*folder.rglob("*"), folder]:
        os.utime(path, (then, then))


def _folder(
    sessions: Path, name: str, *, age_days: float, size: int, linked: bool = True
) -> Path:
    """A Session folder whose one file is ``size`` bytes, last written ``age_days`` ago.

    The file is sparse, so a size past the cap's lower bound costs no disk.
    ``linked`` gives the folder the ``by-start/`` link a session start writes.
    """
    path = _session_dir(sessions, name, age_days=age_days)
    os.truncate(path / "events.jsonl", size)
    _age_tree(path, age_days)
    if linked:
        index = sessions / "by-start"
        index.mkdir(exist_ok=True)
        (index / f"2026-01-01T0000-{name}").symlink_to(Path("..") / name)
    return path


def _pass(sessions: Path, cap: int, *, own: set[str] | None = None):
    """Run the Session-folder pass alone, with the cap given in bytes."""
    return _load_detect()._sweep_session_folders(
        sessions, bare=_MINE, own={_MINE} if own is None else own, cap_bytes=cap
    )


def _sweep(root: Path, payload: dict) -> tuple[list[str], list[str]]:
    """The first two families; the dead-cache family has its own class below."""
    folders, statusline, _dead = _load_detect()._sweep_session_residue(payload, root)
    return [name for name, _ in folders.removed], statusline


def _digest(root: Path) -> str:
    """The cache directory name a stamped root keys to."""
    from lib.statusline_cache import _workspace_digest

    return _workspace_digest(str(root))


class TestDeadWorkspaceCaches:
    """Hook-review ticket 39 (R7 of ticket 19): a workspace whose recorded root is gone.

    Since Statusline Repair ticket 18 (09 Q3) the evidence is the top-level
    ``root`` the cache library stamps on every write, read from every partition
    file and overlay of a ``cache/<hash>/`` directory -- not the ``workspace``
    section's ``root`` in ``default/statusline.json``, which only SessionStart
    wrote, so a directory another writer made could never be judged. The
    directory is removed only when at least one file records a root, every
    recorded root is gone, and every recorded root hashes to the directory's
    name. No file, no stamp, a stamp naming another directory, or an unreadable
    file is kept -- absence of evidence is not a dead root -- and the caller's
    own digest is never removed, whatever its files say.
    """

    def _cache_dir(
        self, roots, name: str, payload: dict | None, partition: str = "default"
    ) -> Path:
        _, overlays_root, _ = roots
        cache = overlays_root.parents[2]
        directory = cache / name / partition
        directory.mkdir(parents=True, exist_ok=True)
        if payload is not None:
            (directory / "statusline.json").write_text(json.dumps(payload))
        return cache / name

    def test_a_cache_whose_stamped_root_is_gone_is_removed(self, roots, tmp_path):
        """The stamp names a path that no longer exists, and hashes to its directory."""
        _, _, root = roots
        gone = tmp_path / "gone"
        dead = self._cache_dir(roots, _digest(gone), {"version": 1, "root": str(gone)})

        _, _, dead_caches = _load_detect()._sweep_session_residue({"session_id": _MINE}, root)

        assert dead_caches == [_digest(gone)]
        assert not dead.exists()

    def test_a_directory_only_a_non_session_start_writer_made_is_swept(
        self, roots, tmp_path
    ):
        """09's F5.2: an overlay written in ``bgp/``, then its root removed.

        Before 18 such a directory carried no ``default/`` file, so nothing
        could say its root was gone; the library's stamp does. The library no
        longer writes an overlay in the cache; a session on an older plugin
        snapshot still does, stamped, and the sweep drains it.
        """
        _, _, root = roots
        gone = (tmp_path / "scratch-ws").resolve()
        name = _digest(gone)
        overlay = (
            self._cache_dir(roots, name, None, partition="bgp")
            / "bgp"
            / "sessions"
            / "other-session"
            / "overlay.json"
        )
        overlay.parent.mkdir(parents=True)
        overlay.write_text(
            json.dumps(
                {"version": 1, "root": str(gone), "test_file": {"basename": "a.ivy"}}
            )
        )

        _, _, dead_caches = _load_detect()._sweep_session_residue({"session_id": _MINE}, root)

        assert dead_caches == [name]

    def test_the_workspace_sections_root_alone_no_longer_counts(self, roots, tmp_path):
        """No fallback to ``workspace.root``: an unstamped file is no evidence."""
        _, _, root = roots
        gone = tmp_path / "gone"
        legacy = self._cache_dir(
            roots, _digest(gone), {"version": 1, "workspace": {"root": str(gone)}}
        )

        _, _, dead_caches = _load_detect()._sweep_session_residue({"session_id": _MINE}, root)

        assert dead_caches == []
        assert legacy.exists()

    def test_a_stamp_that_does_not_name_its_directory_is_kept(self, roots, tmp_path):
        """A root whose digest is not the directory's name says nothing about it."""
        _, _, root = roots
        foreign = self._cache_dir(
            roots, "deadbeef0006", {"version": 1, "root": str(tmp_path / "gone")}
        )

        _, _, dead_caches = _load_detect()._sweep_session_residue({"session_id": _MINE}, root)

        assert dead_caches == []
        assert foreign.exists()

    def test_an_unstamped_file_beside_a_dead_stamp_does_not_keep_it(self, roots, tmp_path):
        """Files without a stamp are no evidence either way."""
        _, _, root = roots
        gone = tmp_path / "gone"
        name = _digest(gone)
        self._cache_dir(roots, name, {"version": 1, "root": str(gone)})
        dead = self._cache_dir(roots, name, {"version": 1, "workflow": {}}, partition="bgp")

        _, _, dead_caches = _load_detect()._sweep_session_residue({"session_id": _MINE}, root)

        assert dead_caches == [name]
        assert not dead.exists()

    def test_no_root_no_file_and_an_unreadable_file_are_kept(self, roots):
        _, _, root = roots
        no_root = self._cache_dir(roots, "deadbeef0002", {"version": 1})
        no_file = self._cache_dir(roots, "deadbeef0003", None)
        corrupt = self._cache_dir(roots, "deadbeef0004", None)
        (corrupt / "default" / "statusline.json").write_text("{not json")

        _, _, dead_caches = _load_detect()._sweep_session_residue({"session_id": _MINE}, root)

        assert dead_caches == []
        assert no_root.exists() and no_file.exists() and corrupt.exists()

    def test_a_live_root_and_the_callers_own_digest_are_kept(self, roots, tmp_path):
        """A stamped root that exists keeps its directory; so does the caller's own."""
        _, _, root = roots
        (root / "protocol-testing").mkdir()
        live_root = tmp_path / "live"
        live_root.mkdir()
        live = self._cache_dir(
            roots, _digest(live_root), {"version": 1, "root": str(live_root)}
        )
        own = self._cache_dir(
            roots,
            _digest(root.resolve()),
            {"version": 1, "root": str(tmp_path / "gone")},
        )

        _, _, dead_caches = _load_detect()._sweep_session_residue({"session_id": _MINE}, root)

        assert dead_caches == []
        assert live.exists() and own.exists()


class TestSessionFolders:
    """The Session-folder pass: whole folders, only over the folder cap."""

    def test_under_the_cap_nothing_is_removed_whatever_its_age(self, roots):
        sessions, _, root = roots
        ancient = _folder(sessions, "foreign-ancient", age_days=30, size=100)

        folders, _, _ = _load_detect()._sweep_session_residue({"session_id": _MINE}, root)

        assert folders.swept
        assert folders.removed == ()
        assert folders.total_before == 100
        assert folders.cap_bytes == 10 * _GB
        assert ancient.exists()

    def test_over_the_cap_the_least_recently_written_goes_first_and_removal_stops(
        self, roots
    ):
        sessions, _, _ = roots
        oldest = _folder(sessions, "foreign-5d", age_days=5, size=100)
        middle = _folder(sessions, "foreign-3d", age_days=3, size=100)
        newest = _folder(sessions, "foreign-2d", age_days=2, size=100)

        result = _pass(sessions, cap=250)

        assert result.removed == (("foreign-5d", 100),)
        assert (result.total_before, result.total_after) == (300, 200)
        assert result.left == 0
        assert not oldest.exists()
        assert middle.exists() and newest.exists()

    def test_removal_stops_when_the_total_equals_the_cap(self, roots):
        sessions, _, _ = roots
        _folder(sessions, "foreign-5d", age_days=5, size=100)
        kept = _folder(sessions, "foreign-3d", age_days=3, size=100)

        result = _pass(sessions, cap=100)

        assert result.removed == (("foreign-5d", 100),)
        assert result.total_after == 100
        assert result.left == 0
        assert kept.exists()

    def test_a_folder_written_in_the_last_day_stays_and_one_just_older_goes(self, roots):
        sessions, _, _ = roots
        recent = _folder(sessions, "foreign-recent", age_days=23 / 24, size=100)
        older = _folder(sessions, "foreign-older", age_days=25 / 24, size=100)

        result = _pass(sessions, cap=10)

        assert result.removed == (("foreign-older", 100),)
        assert recent.exists() and not older.exists()
        assert result.total_after == 100
        assert result.left == 1

    def test_the_callers_own_folders_are_never_removed_and_still_count(self, roots):
        """The bare id, the stamped id in the environment, and any other stamp of it."""
        sessions, _, _ = roots
        stamped = f"2026-09-01T0900-{_MINE}"
        bare = _folder(sessions, _MINE, age_days=9, size=100)
        stamp = _folder(sessions, stamped, age_days=9, size=100)
        other_stamp = _folder(sessions, f"2026-08-01T0900-{_MINE}", age_days=9, size=100)
        foreign = _folder(sessions, "foreign-old", age_days=8, size=100)

        result = _pass(sessions, cap=10, own={_MINE, stamped})

        assert result.removed == (("foreign-old", 100),)
        assert bare.exists() and stamp.exists() and other_stamp.exists()
        assert not foreign.exists()
        assert (result.total_before, result.total_after) == (400, 300)
        assert result.left == 3

    def test_last_written_is_the_newest_entry_anywhere_in_the_tree(self, roots):
        """A write inside a subdirectory changes neither the folder nor its direct entries."""
        sessions, _, _ = roots
        busy = _folder(sessions, "foreign-busy", age_days=8, size=100)
        inner = busy / "agent-dispatch"
        inner.mkdir()
        (inner / "row").write_text("x")
        week_ago = time.time() - 8 * _DAY
        os.utime(inner, (week_ago, week_ago))
        os.utime(busy, (week_ago, week_ago))

        result = _pass(sessions, cap=10)

        assert result.removed == ()
        assert busy.exists()

    def test_size_is_every_file_in_the_tree(self, roots):
        sessions, _, _ = roots
        folder = _folder(sessions, "foreign", age_days=2, size=100)
        (folder / "gate-tally").mkdir()
        (folder / "gate-tally" / "g2").write_text("x" * 40)

        result = _pass(sessions, cap=10**6)

        assert result.total_before == 140

    def test_a_folder_with_no_by_start_link_counts_and_is_never_removed(self, roots):
        sessions, _, _ = roots
        unlinked = _folder(sessions, "foreign-unlinked", age_days=9, size=100, linked=False)
        linked = _folder(sessions, "foreign-linked", age_days=8, size=100)

        result = _pass(sessions, cap=10)

        assert result.removed == (("foreign-linked", 100),)
        assert unlinked.exists() and not linked.exists()
        assert (result.total_before, result.total_after) == (200, 100)
        assert result.left == 1

    def test_a_removed_folder_is_gone_whole_and_its_link_with_it(self, roots):
        sessions, _, _ = roots
        old = _folder(sessions, "foreign-old", age_days=8, size=100)
        (old / "nested").mkdir()
        (old / "nested" / "deep.log").write_text("x")
        _age_tree(old, 8)
        _folder(sessions, "foreign-kept", age_days=2, size=100)
        index = sessions / "by-start"

        result = _pass(sessions, cap=150)

        assert [name for name, _ in result.removed] == ["foreign-old"]
        assert not old.exists()
        assert index.is_dir()
        assert not (index / "2026-01-01T0000-foreign-old").is_symlink()
        assert (index / "2026-01-01T0000-foreign-kept").is_symlink()

    def test_a_symlinked_entry_is_neither_counted_nor_followed(self, roots):
        sessions, _, root = roots
        target = _folder(root / "elsewhere", "target", age_days=8, size=100, linked=False)
        index = sessions / "by-start"
        index.mkdir(parents=True)
        (sessions / "link-old").symlink_to(target)
        (index / "2026-01-01T0000-link-old").symlink_to(Path("..") / "link-old")

        result = _pass(sessions, cap=10)

        assert result.removed == ()
        assert result.total_before == 0
        assert target.exists()

    def test_the_removal_record_and_the_index_do_not_count(self, roots):
        sessions, _, _ = roots
        _folder(sessions, "foreign", age_days=2, size=100)
        (sessions / "removals.jsonl").write_text("x" * 1000)
        (sessions / "removals.jsonl.1").write_text("x" * 1000)

        result = _pass(sessions, cap=10**6)

        assert result.total_before == 100

    def test_one_removal_appends_one_row_with_its_eight_keys(self, roots):
        sessions, _, _ = roots
        old = _folder(sessions, "foreign-old", age_days=8, size=100)
        (old / "questions.jsonl").write_text('{"a":1}\n{"a":2}\n')
        (old / "questions.jsonl.1").write_text('{"a":3}\n{"a":4}\n{"a":5}\n')
        (old / "questions.jsonl.lock").write_text("")
        _age_tree(old, 8)
        _folder(sessions, "foreign-kept", age_days=2, size=100)
        newest = max(p.stat().st_mtime for p in [old, *old.iterdir()])
        started = time.time()

        result = _pass(sessions, cap=150)

        record = sessions / "removals.jsonl"
        rows = [json.loads(line) for line in record.read_text().splitlines()]
        assert len(rows) == 1
        row = rows[0]
        assert set(row) == {
            "ts",
            "session_id",
            "bytes",
            "question_rows",
            "removed_by",
            "newest_entry",
            "cap_bytes",
            "total_before",
        }
        assert row["session_id"] == "foreign-old"
        assert row["bytes"] == 140
        assert row["question_rows"] == 5
        assert row["removed_by"] == _MINE
        assert row["cap_bytes"] == 150
        assert row["total_before"] == 240
        assert datetime.fromisoformat(row["newest_entry"]).timestamp() == pytest.approx(
            newest, abs=1
        )
        assert started - 1 <= datetime.fromisoformat(row["ts"]).timestamp() <= time.time() + 1
        assert result.record_path == record
        assert result.unrecorded == ()

    def test_a_full_removal_record_rotates_before_the_row_is_appended(self, roots):
        """Bounded like the other append records: 5 MiB, five generations."""
        sessions, _, _ = roots
        _folder(sessions, "foreign-old", age_days=8, size=100)
        record = sessions / "removals.jsonl"
        record.write_text("")
        os.truncate(record, 5 * 1024 * 1024)
        (sessions / "removals.jsonl.5").write_text("the oldest generation\n")

        result = _pass(sessions, cap=10)

        assert result.unrecorded == ()
        assert len(record.read_text().splitlines()) == 1
        assert (sessions / "removals.jsonl.1").stat().st_size == 5 * 1024 * 1024
        assert not (sessions / "removals.jsonl.5").exists()
        assert not (sessions / "removals.jsonl.6").exists()

    def test_a_removal_whose_row_cannot_be_written_still_happens_and_is_named(self, roots):
        sessions, _, _ = roots
        old = _folder(sessions, "foreign-old", age_days=8, size=100)
        (sessions / "removals.jsonl").mkdir()

        result = _pass(sessions, cap=10)

        assert [name for name, _ in result.removed] == ["foreign-old"]
        assert not old.exists()
        assert [name for name, _ in result.unrecorded] == ["foreign-old"]
        assert result.unrecorded[0][1]

    def test_a_folder_that_cannot_be_removed_whole_is_not_counted_as_removed(
        self, roots, monkeypatch
    ):
        sessions, _, _ = roots
        old = _folder(sessions, "foreign-old", age_days=8, size=100)
        monkeypatch.setattr(shutil, "rmtree", lambda *args, **kwargs: None)
        _load_detect()
        _drain_warnings()

        result = _pass(sessions, cap=10)

        assert result.removed == ()
        assert result.stuck == ("foreign-old",)
        assert old.exists()
        assert not (sessions / "removals.jsonl").exists()
        assert any("could not remove foreign-old" in w for w in _drain_warnings())

    def test_the_variable_lowers_the_cap_and_the_record_ignores_the_observability_switch(
        self, roots, monkeypatch
    ):
        sessions, _, root = roots
        monkeypatch.setenv("IVY_SESSION_FOLDERS_CAP_GB", "1")
        monkeypatch.setenv("IVY_OBSERVABILITY_ENABLED", "0")
        oldest = _folder(sessions, "foreign-oldest", age_days=9, size=700_000_000)
        newer = _folder(sessions, "foreign-newer", age_days=3, size=700_000_000)

        folders, _, _ = _load_detect()._sweep_session_residue({"session_id": _MINE}, root)

        assert folders.removed == (("foreign-oldest", 700_000_000),)
        assert folders.cap_source == "IVY_SESSION_FOLDERS_CAP_GB"
        assert not oldest.exists() and newer.exists()
        assert len((sessions / "removals.jsonl").read_text().splitlines()) == 1

    def test_a_payload_that_names_no_session_sweeps_nothing_and_says_so(
        self, roots, monkeypatch
    ):
        sessions, _, root = roots
        monkeypatch.setenv("IVY_SESSION_FOLDERS_CAP_GB", "1")
        old = _folder(sessions, "foreign-old", age_days=8, size=1_500_000_000)
        detect = _load_detect()
        _drain_warnings()

        folders, statusline, dead_caches = detect._sweep_session_residue({}, root)

        assert not folders.swept
        assert (folders.removed, statusline, dead_caches) == ((), [], [])
        assert old.exists()
        assert any("session unknown" in w for w in _drain_warnings())

    def test_with_no_redirect_the_detected_roots_folders_are_the_ones_sized(
        self, roots, monkeypatch
    ):
        _, _, root = roots
        monkeypatch.delenv("IVY_OBSERVABILITY_DIR")
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(root))
        _folder(root / ".observability" / "sessions", "foreign", age_days=2, size=100)

        folders, _, _ = _load_detect()._sweep_session_residue({"session_id": _MINE}, root)

        assert folders.swept
        assert folders.total_before == 100


class TestTheFolderCap:
    """The cap's two names, their order, and what a bad value does."""

    VARIABLE = "IVY_SESSION_FOLDERS_CAP_GB"
    OPTION = "CLAUDE_PLUGIN_OPTION_SESSION_FOLDERS_CAP_GB"
    OPTION_NAME = "the plugin option session_folders_cap_gb"

    def _cap(self, env: dict[str, str]) -> tuple[int, str, list[str]]:
        detect = _load_detect()
        _drain_warnings()
        cap, source = detect._folder_cap(env)
        return cap, source, _drain_warnings()

    def test_the_default_is_ten_decimal_gigabytes(self):
        assert self._cap({}) == (10 * _GB, "", [])

    def test_the_variable_decides_before_the_stored_option(self):
        assert self._cap({self.VARIABLE: "2"}) == (2 * _GB, self.VARIABLE, [])
        assert self._cap({self.OPTION: "50"}) == (50 * _GB, self.OPTION_NAME, [])
        assert self._cap({self.VARIABLE: "2", self.OPTION: "50"}) == (
            2 * _GB,
            self.VARIABLE,
            [],
        )

    def test_a_fraction_is_a_cap(self):
        assert self._cap({self.VARIABLE: "2.5"}) == (2_500_000_000, self.VARIABLE, [])

    def test_an_unset_or_blank_value_is_silent(self):
        assert self._cap({self.VARIABLE: "", self.OPTION: "  "}) == (10 * _GB, "", [])

    def test_a_number_outside_the_range_moves_to_the_nearest_bound_and_is_said(self):
        assert self._cap({self.VARIABLE: "0.001"}) == (
            1 * _GB,
            self.VARIABLE,
            ["[ivy-cleanup] IVY_SESSION_FOLDERS_CAP_GB=0.001 is below 1: the folder cap is 1 GB"],
        )
        assert self._cap({self.OPTION: "5000"}) == (
            1000 * _GB,
            self.OPTION_NAME,
            [
                "[ivy-cleanup] the plugin option session_folders_cap_gb=5000 is above 1000: "
                "the folder cap is 1000 GB"
            ],
        )

    def test_the_bounds_themselves_are_caps(self):
        assert self._cap({self.VARIABLE: "1"}) == (1 * _GB, self.VARIABLE, [])
        assert self._cap({self.VARIABLE: "1000"}) == (1000 * _GB, self.VARIABLE, [])

    @pytest.mark.parametrize(("raw", "shown"), [("abc", "'abc'"), ("0", "0"), ("-3", "-3")])
    def test_zero_a_negative_and_a_non_number_are_no_opinion_and_the_next_source_decides(
        self, raw, shown
    ):
        assert self._cap({self.VARIABLE: raw, self.OPTION: "50"}) == (
            50 * _GB,
            self.OPTION_NAME,
            [
                f"[ivy-cleanup] IVY_SESSION_FOLDERS_CAP_GB={shown} is not a folder cap: "
                "using the stored option, 50 GB"
            ],
        )
        assert self._cap({self.OPTION: raw}) == (
            10 * _GB,
            "",
            [
                f"[ivy-cleanup] the plugin option session_folders_cap_gb={shown} is not a "
                "folder cap: using the default, 10 GB"
            ],
        )


class TestTheCleanupClause:
    """The words of the ``[ivy-cleanup]`` clause, composed from a sweep's result."""

    RECORD = Path("/obs/sessions/removals.jsonl")

    def _clause(self, folders=None, statusline=(), dead_caches=()) -> str:
        detect = _load_detect()
        swept = detect.FolderSweep(swept=True, cap_bytes=10 * _GB, record_path=self.RECORD)
        return detect._cleanup_clause(
            detect.ResidueSweep(
                swept._replace(**(folders or {})), list(statusline), list(dead_caches)
            )
        )

    def test_a_sweep_that_removed_nothing_under_the_cap_has_no_clause(self):
        assert self._clause({"total_before": 5 * _GB, "total_after": 5 * _GB}) == ""

    def test_a_removal_gives_the_total_the_cap_the_sizes_and_the_record(self):
        clause = self._clause(
            {
                "total_before": 10_060_000_000,
                "total_after": 9_998_700_000,
                "removed": (("a", 58_100_000), ("b", 3_200_000)),
            },
            statusline=["a", "b", "c"],
        )
        assert clause == (
            "[ivy-cleanup] Session folders 10.06 GB, folder cap 10 GB: "
            "swept 2 Session folder(s) (61.3 MB), 3 statusline session dir(s); "
            "recorded 2 removal(s) to /obs/sessions/removals.jsonl"
        )

    def test_a_root_still_over_the_cap_says_why_nothing_more_goes(self):
        clause = self._clause(
            {"total_before": 10_400_000_000, "total_after": 10_400_000_000, "left": 91}
        )
        assert clause == (
            "[ivy-cleanup] Session folders 10.40 GB, folder cap 10 GB: "
            "swept 0 Session folder(s); still over the cap: the 91 left are this "
            "session's own, were written in the last 24 hours, or have no by-start link"
        )

    def test_a_root_exactly_at_the_cap_is_not_over_it(self):
        assert self._clause({"total_before": 10 * _GB, "total_after": 10 * _GB}) == ""

    def test_the_caps_source_is_named_when_it_is_not_the_default(self):
        clause = self._clause(
            {
                "cap_bytes": 2 * _GB,
                "cap_source": "the plugin option session_folders_cap_gb",
                "total_before": 3 * _GB,
                "total_after": 3 * _GB,
                "left": 4,
            }
        )
        assert clause.startswith(
            "[ivy-cleanup] Session folders 3.00 GB, folder cap 2 GB "
            "(the plugin option session_folders_cap_gb): swept 0 Session folder(s); "
        )

    def test_removals_some_recorded_and_some_not_while_still_over_the_cap(self):
        clause = self._clause(
            {
                "total_before": 12 * _GB,
                "total_after": 11 * _GB,
                "removed": (("a", 600_000_000), ("b", 300_000_000), ("c", 100_000_000)),
                "unrecorded": (("b", "No space left on device"), ("c", "another error")),
                "left": 7,
            }
        )
        assert clause == (
            "[ivy-cleanup] Session folders 12.00 GB, folder cap 10 GB: "
            "swept 3 Session folder(s) (1.00 GB); still over the cap: the 7 left are "
            "this session's own, were written in the last 24 hours, or have no by-start "
            "link; recorded 1 removal(s) to /obs/sessions/removals.jsonl; "
            "2 removal(s) not recorded (No space left on device): b, c"
        )

    def test_statusline_directories_alone_keep_the_short_form(self):
        assert self._clause(statusline=["a", "b", "c"]) == (
            "[ivy-cleanup] swept 0 Session folder(s), 3 statusline session dir(s)"
        )

    def test_a_pass_that_did_not_run_is_never_over_the_cap(self):
        detect = _load_detect()
        unswept = detect.ResidueSweep(detect.FolderSweep(cap_bytes=0, total_after=5), [], [])
        assert detect._cleanup_clause(unswept) == ""

    @pytest.mark.parametrize(
        ("size", "shown"),
        [
            (999, "999 B"),
            (1_000, "1 kB"),
            (999_999, "1000 kB"),
            (1_000_000, "1.0 MB"),
            (61_300_000, "61.3 MB"),
            (1_000_000_000, "1.00 GB"),
            (10_060_000_000, "10.06 GB"),
        ],
    )
    def test_sizes_are_decimal_like_the_cap(self, size, shown):
        assert _load_detect()._decimal_size(size) == shown


class TestTheRootSplit:
    """The sweep reads one root; the session's records may land under another."""

    def _split(self, roots, monkeypatch, tmp_path) -> tuple[Path, Path]:
        _, _, root = roots
        monkeypatch.delenv("IVY_OBSERVABILITY_DIR")
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path / "records-root"))
        monkeypatch.setenv("IVY_SESSION_FOLDERS_CAP_GB", "1")
        return root, root / ".observability" / "sessions"

    def test_no_folder_is_sized_or_removed_and_the_line_names_both_roots(
        self, roots, monkeypatch, tmp_path
    ):
        root, read = self._split(roots, monkeypatch, tmp_path)
        old = _folder(read, "foreign-old", age_days=9, size=1_500_000_000)
        detect = _load_detect()
        _drain_warnings()

        folders, _, _ = detect._sweep_session_residue({"session_id": _MINE}, root)

        assert not folders.swept
        assert folders.removed == ()
        assert old.exists()
        said = [w for w in _drain_warnings() if "folder cap not applied" in w]
        assert len(said) == 1
        assert said[0].startswith(
            "[ivy-cleanup] folder cap not applied: this session's records land under "
        )
        records, _, swept = said[0].partition(" and the sweep reads ")
        assert records.endswith(str(Path("records-root") / ".observability" / "sessions"))
        assert swept.endswith(str(Path(root.name) / ".observability" / "sessions"))

    def test_a_root_that_holds_no_session_folder_draws_no_line(
        self, roots, monkeypatch, tmp_path
    ):
        root, read = self._split(roots, monkeypatch, tmp_path)
        (read / "by-start").mkdir(parents=True)
        detect = _load_detect()
        _drain_warnings()

        folders, _, _ = detect._sweep_session_residue({"session_id": _MINE}, root)

        assert not folders.swept
        assert not any("folder cap not applied" in w for w in _drain_warnings())


def _workspace(tmp_path: Path, name: str) -> Path:
    """A Workspace root: a directory that holds ``protocol-testing/``."""
    root = tmp_path / name
    (root / "protocol-testing").mkdir(parents=True)
    return root.resolve()


def _statusline_dir(
    parent: Path, name: str, *, age_days: float, stamp: Path | None, kind: str = "overlay"
) -> Path:
    """A statusline per-session directory whose one file is stamped with ``stamp``."""
    path = parent / name
    path.mkdir(parents=True)
    payload = {"version": 1} if stamp is None else {"version": 1, "root": str(stamp)}
    (path / f"{kind}.json").write_text(json.dumps(payload))
    _age_tree(path, age_days)
    return path


class TestStatuslineOverlays:
    """A statusline per-session directory lasts as long as its session's Session folder.

    It is judged against the folders of the root stamped in its own file. One
    session's start walks every workspace's cache and reads only its own
    root's folders, so judging by the caller's root would let a session in one
    workspace clear another's directories after a single quiet day.
    """

    def test_a_directory_stays_while_its_stamped_root_holds_its_folder(self, roots, tmp_path):
        _, overlays_root, root = roots
        other = _workspace(tmp_path, "other-ws")
        _folder(other / ".observability" / "sessions", "peer", age_days=30, size=1)
        kept = _statusline_dir(overlays_root, "peer", age_days=30, stamp=other)

        _, statusline = _sweep(root, {"session_id": _MINE})

        assert statusline == []
        assert kept.exists()

    def test_a_directory_whose_stamped_root_holds_no_folder_goes_after_a_day(
        self, roots, tmp_path
    ):
        _, overlays_root, root = roots
        other = _workspace(tmp_path, "other-ws")
        old = _statusline_dir(overlays_root, "peer-old", age_days=25 / 24, stamp=other)
        recent = _statusline_dir(overlays_root, "peer-recent", age_days=23 / 24, stamp=other)

        _, statusline = _sweep(root, {"session_id": _MINE})

        assert statusline == ["peer-old"]
        assert not old.exists()
        assert recent.exists()

    def test_a_directory_with_no_stamp_goes_after_a_day_whatever_folders_exist(self, roots):
        sessions, overlays_root, root = roots
        _folder(sessions, "peer-old", age_days=2, size=1)
        _folder(sessions, "peer-recent", age_days=2, size=1)
        old = _statusline_dir(overlays_root, "peer-old", age_days=25 / 24, stamp=None)
        recent = _statusline_dir(overlays_root, "peer-recent", age_days=23 / 24, stamp=None)

        _, statusline = _sweep(root, {"session_id": _MINE})

        assert statusline == ["peer-old"]
        assert not old.exists()
        assert recent.exists()

    def test_the_calling_roots_folders_are_looked_up_where_this_session_writes(self, roots):
        """The redirect moves this session's folders, so it moves the lookup too."""
        sessions, overlays_root, root = roots
        here = _workspace(root, ".")
        _folder(sessions, "peer", age_days=30, size=1)
        kept = _statusline_dir(overlays_root, "peer", age_days=30, stamp=here)

        _, statusline = _sweep(root, {"session_id": _MINE})

        assert statusline == []
        assert kept.exists()
        assert not (here / ".observability").exists()

    def test_a_directory_goes_in_the_pass_that_removes_its_folder_however_fresh(
        self, roots, monkeypatch
    ):
        sessions, overlays_root, root = roots
        here = _workspace(root, ".")
        monkeypatch.setenv("IVY_SESSION_FOLDERS_CAP_GB", "1")
        _folder(sessions, "peer-old", age_days=9, size=1_500_000_000)
        fresh = _statusline_dir(overlays_root, "peer-old", age_days=0, stamp=here)

        swept, statusline = _sweep(root, {"session_id": _MINE})

        assert swept == ["peer-old"]
        assert statusline == ["peer-old"]
        assert not fresh.exists()

    def test_a_removal_here_does_not_reach_another_roots_directory_of_that_name(
        self, roots, monkeypatch, tmp_path
    ):
        sessions, overlays_root, root = roots
        _workspace(root, ".")
        other = _workspace(tmp_path, "other-ws")
        monkeypatch.setenv("IVY_SESSION_FOLDERS_CAP_GB", "1")
        _folder(sessions, "peer-old", age_days=9, size=1_500_000_000)
        theirs = _statusline_dir(overlays_root, "peer-old", age_days=0, stamp=other)

        swept, statusline = _sweep(root, {"session_id": _MINE})

        assert swept == ["peer-old"]
        assert statusline == []
        assert theirs.exists()

    @pytest.mark.parametrize("content", ["[]", '"a string"', "{not json"])
    def test_a_file_that_is_no_object_or_does_not_parse_is_no_stamp(self, roots, content):
        _, overlays_root, root = roots
        old = _statusline_dir(overlays_root, "peer-old", age_days=25 / 24, stamp=None)
        recent = _statusline_dir(overlays_root, "peer-recent", age_days=23 / 24, stamp=None)
        for directory, age in ((old, 25 / 24), (recent, 23 / 24)):
            (directory / "overlay.json").write_text(content)
            _age_tree(directory, age)

        _, statusline = _sweep(root, {"session_id": _MINE})

        assert statusline == ["peer-old"]
        assert recent.exists()

    def test_a_symlinked_entry_is_neither_followed_nor_reported(self, roots, tmp_path):
        _, overlays_root, root = roots
        target = _statusline_dir(tmp_path / "elsewhere", "peer", age_days=30, stamp=None)
        overlays_root.mkdir(parents=True)
        (overlays_root / "link-old").symlink_to(target)

        _, statusline = _sweep(root, {"session_id": _MINE})

        assert statusline == []
        assert target.exists()

    def test_the_callers_own_directories_are_never_removed(self, roots):
        _, overlays_root, root = roots
        mine = _statusline_dir(overlays_root, _MINE, age_days=30, stamp=None)
        stamped = _statusline_dir(
            overlays_root, f"2026-09-01T0900-{_MINE}", age_days=30, stamp=None
        )

        _, statusline = _sweep(root, {"session_id": _MINE})

        assert statusline == []
        assert mine.exists() and stamped.exists()


class TestStatuslineSessionFiles:
    """``cache/<hash>/sessions/<sid>/session.json``: beside the group partitions.

    The session files sit beside the groups, not under one, so the sweep walks
    ``<hash>/sessions/`` itself and does not take it for a group; and a session
    file's stamp is evidence for the dead-workspace sweep.
    """

    def _sessions_root(self, roots) -> Path:
        _, overlays_root, _ = roots
        return overlays_root.parents[1] / "sessions"

    def test_session_file_directories_follow_the_same_rule(self, roots, tmp_path):
        _, _, root = roots
        files = self._sessions_root(roots)
        other = _workspace(tmp_path, "other-ws")
        _folder(other / ".observability" / "sessions", "peer-kept", age_days=30, size=1)
        kept = _statusline_dir(files, "peer-kept", age_days=30, stamp=other, kind="session")
        old = _statusline_dir(files, "peer-old", age_days=25 / 24, stamp=other, kind="session")
        mine = _statusline_dir(files, _MINE, age_days=30, stamp=None, kind="session")

        _, statusline = _sweep(root, {"session_id": _MINE})

        assert statusline == ["peer-old"]
        assert not old.exists()
        assert kept.exists() and mine.exists()
        assert not (files / "sessions").exists()

    def test_a_session_files_stamp_is_evidence_for_the_dead_cache_sweep(
        self, roots, tmp_path
    ):
        _, overlays_root, root = roots
        gone = tmp_path / "gone"
        workspace = overlays_root.parents[2] / _digest(gone)
        session = workspace / "sessions" / "a-peer" / "session.json"
        session.parent.mkdir(parents=True)
        session.write_text(json.dumps({"version": 1, "root": str(gone)}))

        _, _, dead = _load_detect()._sweep_session_residue({"session_id": _MINE}, root)

        assert dead == [_digest(gone)]
        assert not workspace.exists()


class TestTheStatusLine:
    def _run(self, run_hook, hook_scripts_dir, tmp_path, cap: str | None = None):
        obs = tmp_path / "obs"
        cache = tmp_path / "cache"
        env = {
            "IVY_OBSERVABILITY_DIR": str(obs),
            "PANTHER_IVY_STATUSLINE_CACHE_ROOT": str(cache),
        }
        if cap is not None:
            env["IVY_SESSION_FOLDERS_CAP_GB"] = cap
        return run_hook(
            hook_scripts_dir / "workspace/detect.py",
            {"session_id": _MINE, "hook_event_name": "SessionStart"},
            env=env,
            cwd=tmp_path,
        )

    def test_a_sweep_over_the_cap_says_what_went_and_where_it_is_recorded(
        self, run_hook, hook_scripts_dir, tmp_path
    ):
        sessions = tmp_path / "obs" / "sessions"
        _folder(sessions, "foreign-oldest", age_days=9, size=700_000_000)
        _folder(sessions, "foreign-newer", age_days=3, size=700_000_000)

        out = self._run(run_hook, hook_scripts_dir, tmp_path, cap="1")

        message = out["systemMessage"]
        assert (
            "[ivy-cleanup] Session folders 1.40 GB, folder cap 1 GB "
            "(IVY_SESSION_FOLDERS_CAP_GB): swept 1 Session folder(s) (700.0 MB); "
            f"recorded 1 removal(s) to {sessions / 'removals.jsonl'}"
        ) in message, message
        assert not (sessions / "foreign-oldest").exists()
        assert (sessions / "foreign-newer").exists()

    def test_a_root_that_stays_over_the_cap_says_so_and_why(
        self, run_hook, hook_scripts_dir, tmp_path
    ):
        sessions = tmp_path / "obs" / "sessions"
        _folder(sessions, "foreign-unlinked", age_days=9, size=1_500_000_000, linked=False)

        out = self._run(run_hook, hook_scripts_dir, tmp_path, cap="1")

        message = out["systemMessage"]
        assert (
            "[ivy-cleanup] Session folders 1.50 GB, folder cap 1 GB "
            "(IVY_SESSION_FOLDERS_CAP_GB): swept 0 Session folder(s); "
            "still over the cap: the "
        ) in message, message
        assert (
            " left are this session's own, were written in the last 24 hours, "
            "or have no by-start link"
        ) in message, message
        assert "recorded" not in message.split("[ivy-cleanup]", 1)[1]
        assert (sessions / "foreign-unlinked").exists()

    def test_a_removal_the_record_could_not_take_is_named_on_the_line(
        self, run_hook, hook_scripts_dir, tmp_path
    ):
        sessions = tmp_path / "obs" / "sessions"
        _folder(sessions, "foreign-oldest", age_days=9, size=700_000_000)
        _folder(sessions, "foreign-newer", age_days=3, size=700_000_000)
        (sessions / "removals.jsonl").mkdir()

        out = self._run(run_hook, hook_scripts_dir, tmp_path, cap="1")

        cleanup = out["systemMessage"].split("[ivy-cleanup]", 1)[1]
        assert "swept 1 Session folder(s) (700.0 MB); 1 removal(s) not recorded (" in cleanup
        assert "): foreign-oldest" in cleanup
        assert "recorded 1 removal(s) to" not in cleanup
        assert not (sessions / "foreign-oldest").exists()

    def test_a_removed_dead_cache_is_counted_on_the_line(
        self, run_hook, hook_scripts_dir, tmp_path
    ):
        gone = tmp_path / "gone"
        dead = tmp_path / "cache" / _digest(gone) / "default"
        dead.mkdir(parents=True)
        (dead / "statusline.json").write_text(json.dumps({"version": 1, "root": str(gone)}))

        out = self._run(run_hook, hook_scripts_dir, tmp_path)

        assert (
            "[ivy-cleanup] swept 0 Session folder(s), "
            "0 statusline session dir(s), 1 dead workspace cache(s)"
        ) in out["systemMessage"], out["systemMessage"]
        assert not (tmp_path / "cache" / _digest(gone)).exists()

    def test_statusline_directories_alone_are_reported(
        self, run_hook, hook_scripts_dir, tmp_path
    ):
        overlays = tmp_path / "cache" / "abc123def456" / "bgp" / "sessions"
        old = _statusline_dir(overlays, "peer-old", age_days=25 / 24, stamp=None)

        out = self._run(run_hook, hook_scripts_dir, tmp_path)

        assert (
            "[ivy-cleanup] swept 0 Session folder(s), 1 statusline session dir(s)"
        ) in out["systemMessage"], out["systemMessage"]
        assert not old.exists()

    def test_a_sweep_under_the_cap_says_nothing(self, run_hook, hook_scripts_dir, tmp_path):
        sessions = tmp_path / "obs" / "sessions"
        ancient = _folder(sessions, "foreign-ancient", age_days=30, size=100)

        out = self._run(run_hook, hook_scripts_dir, tmp_path)

        assert "[ivy-cleanup]" not in out["systemMessage"]
        assert ancient.exists()

    def test_a_clamped_cap_is_a_warning_on_the_line(self, run_hook, hook_scripts_dir, tmp_path):
        out = self._run(run_hook, hook_scripts_dir, tmp_path, cap="0.001")

        message = out["systemMessage"]
        assert message.startswith("WARN: "), message
        assert (
            "[ivy-cleanup] IVY_SESSION_FOLDERS_CAP_GB=0.001 is below 1: the folder cap is 1 GB"
        ) in message.split(" | ", 1)[0]
