"""Index and result freshness: the STALENESS_RULE iron law, evaluated.

The grading rule is copied from the engine's
``ivy_lsp/core/workspace/context.py``; several tests below pin that copy, so
that a hook and ``ivy_index(status=True)`` can never grade the same tree
differently.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path

import pytest

from tests import _parity

HOOK_SCRIPTS = Path(__file__).resolve().parents[1] / "hooks" / "scripts"
if str(HOOK_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(HOOK_SCRIPTS))

from lib.freshness import (  # noqa: E402
    ABSENT,
    FRESH,
    INDEX_FORMAT_VERSION,
    INDEX_WALK_BUDGET_S,
    IVY_COUNT_BUDGET_S,
    STALE_MAJOR,
    STALE_MINOR,
    grade,
    index_freshness,
    latest_fingerprint,
    load_fingerprints,
    result_freshness,
    walk_ivy_files,
)

_KEY_SEP = "\x00"


# --- grading ----------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    ("changed", "total", "expected"),
    [
        (0, 50, FRESH),
        (1, 50, STALE_MINOR),
        (4, 50, STALE_MINOR),
        (5, 50, STALE_MAJOR),
        (50, 50, STALE_MAJOR),
    ],
)
def test_grade_matches_the_engines_threshold(changed, total, expected):
    """10% is the engine's own boundary, and 5/50 is exactly on it."""
    assert grade(changed, total) == expected


@pytest.mark.unit
def test_a_change_against_no_files_is_major():
    """A record covering nothing cannot certify anything."""
    assert grade(1, 0) == STALE_MAJOR


@pytest.mark.unit
def test_forced_major_overrides_the_ratio():
    assert grade(1, 500, forced_major=True) == STALE_MAJOR


# --- index freshness --------------------------------------------------------


def _manifest_entries(protocol_dir: Path, files: dict[str, str]) -> dict[str, dict]:
    """Write *files*, keyed relative to the protocol dir, and return their records."""
    entries = {}
    for rel, text in files.items():
        path = protocol_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        entries[rel] = {
            "mtime": path.stat().st_mtime,
            "size": len(text),
            "sha256": hashlib.sha256(text.encode()).hexdigest(),
            "completeness": "complete",
            "parse_tier": "ast",
        }
    return entries


def _write_index(
    protocol_dir: Path, files: dict[str, str], foreign: dict[str, str] | None = None
) -> None:
    """Create *files* under the protocol dir and a manifest describing them.

    *foreign* are files outside the protocol dir that its stored include graph
    names, keyed as the engine's builder keys them, by a path relative to the
    protocol dir (``../other/x.ivy``); the manifest lists them under
    ``foreign_files``.
    """
    index_dir = protocol_dir / ".ivy-index"
    index_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "version": INDEX_FORMAT_VERSION,
        "protocol": protocol_dir.name,
        "created_at": "2026-09-10T12:18:22.741453+00:00",
        "default_parse_tier": "ast",
        "files": _manifest_entries(protocol_dir, files),
    }
    if foreign is not None:
        manifest["foreign_files"] = _manifest_entries(protocol_dir, foreign)
    (index_dir / "manifest.json").write_text(json.dumps(manifest))


@pytest.mark.unit
def test_an_untouched_tree_is_fresh(tmp_path):
    _write_index(tmp_path, {"a.ivy": "#lang ivy1.7\n", "b.ivy": "#lang ivy1.7\n"})
    assert index_freshness(tmp_path).verdict == FRESH


@pytest.mark.unit
def test_no_manifest_is_absent_not_fresh(tmp_path):
    """Absence of evidence is the one thing a staleness check must not call fresh.

    ``.ivy-index/`` is gitignored with ``*``, so a ``git clean -fdx`` produces
    exactly this state.
    """
    assert index_freshness(tmp_path).verdict == ABSENT


@pytest.mark.unit
def test_an_empty_manifest_is_absent(tmp_path):
    """An empty manifest describes nothing, whichever format it records."""
    index_dir = tmp_path / ".ivy-index"
    index_dir.mkdir()
    (index_dir / "manifest.json").write_text(json.dumps({"version": 2, "files": {}}))
    assert index_freshness(tmp_path).verdict == ABSENT


@pytest.mark.unit
def test_a_corrupt_manifest_is_absent(tmp_path):
    index_dir = tmp_path / ".ivy-index"
    index_dir.mkdir()
    (index_dir / "manifest.json").write_text("{not json")
    assert index_freshness(tmp_path).verdict == ABSENT


@pytest.mark.unit
def test_edited_bytes_make_the_index_stale(tmp_path):
    files = {f"f{i}.ivy": "#lang ivy1.7\n" for i in range(20)}
    _write_index(tmp_path, files)
    (tmp_path / "f0.ivy").write_text("#lang ivy1.7\ntype cid\n")
    os.utime(tmp_path / "f0.ivy", (1, 1))
    fresh = index_freshness(tmp_path)
    assert fresh.verdict == STALE_MINOR
    assert (fresh.changed, fresh.total) == (1, 20)


@pytest.mark.unit
def test_a_touch_that_changed_no_bytes_stays_fresh(tmp_path):
    """Mtime moved, bytes did not -- the reason the manifest carries a hash."""
    _write_index(tmp_path, {"a.ivy": "#lang ivy1.7\n"})
    os.utime(tmp_path / "a.ivy", (1, 1))
    assert index_freshness(tmp_path).verdict == FRESH


@pytest.mark.unit
def test_a_removed_file_is_a_change(tmp_path):
    _write_index(tmp_path, {"a.ivy": "#lang ivy1.7\n", "b.ivy": "#lang ivy1.7\n"})
    (tmp_path / "a.ivy").unlink()
    assert index_freshness(tmp_path).verdict == STALE_MAJOR


@pytest.mark.unit
def test_a_file_the_manifest_never_saw_is_a_change(tmp_path):
    """The engine's own check iterates the manifest and misses a new file.

    Measured live on apt: 30 .ivy files on disk that its manifest has never
    seen, which ``ivy_index(status=True)`` reports as ``fresh``.
    """
    _write_index(tmp_path, {"a.ivy": "#lang ivy1.7\n"})
    (tmp_path / "brand_new.ivy").write_text("#lang ivy1.7\n")
    fresh = index_freshness(tmp_path)
    assert fresh.verdict == STALE_MAJOR
    assert "1 not indexed" in fresh.detail


@pytest.mark.unit
def test_a_dot_directory_or_pycache_file_is_not_one_the_index_missed(tmp_path):
    """The walk skips what the engine's own source walks skip.

    A dot-directory (``.ivy-index/`` among them) or ``__pycache__`` holds no
    protocol model, so an ``.ivy`` file there is not a change to what the
    index covers.
    """
    _write_index(tmp_path, {"a.ivy": "#lang ivy1.7\n"})
    for rel in (".hidden/x.ivy", "__pycache__/y.ivy"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("#lang ivy1.7\n")
    assert index_freshness(tmp_path).verdict == FRESH


def _foreign_index(tmp_path: Path) -> Path:
    """A protocol with one own file and two files outside it that its graph names.

    The two sit in a sibling directory under *tmp_path*, so no test writes past
    its own temporary directory.
    """
    protocol_dir = tmp_path / "proto"
    _write_index(
        protocol_dir,
        {"a.ivy": "#lang ivy1.7\n"},
        foreign={
            "../other/quic_time.ivy": "#lang ivy1.7\n",
            "../other/order.ivy": "#lang ivy1.7\n",
        },
    )
    return protocol_dir


@pytest.mark.unit
def test_an_untouched_foreign_file_keeps_the_index_fresh_and_counts(tmp_path):
    """The total counts the own and the foreign files, as both engine checks do."""
    fresh = index_freshness(_foreign_index(tmp_path))
    assert fresh.verdict == FRESH
    assert (fresh.changed, fresh.total) == (0, 3)


@pytest.mark.unit
def test_a_removed_foreign_file_is_a_change(tmp_path):
    protocol_dir = _foreign_index(tmp_path)
    (tmp_path / "other" / "order.ivy").unlink()
    fresh = index_freshness(protocol_dir)
    assert fresh.verdict == STALE_MAJOR
    assert (fresh.changed, fresh.total) == (1, 3)


@pytest.mark.unit
def test_edited_foreign_bytes_make_the_index_stale(tmp_path):
    """Another protocol's edit leaves this protocol's stored graph out of date."""
    protocol_dir = _foreign_index(tmp_path)
    edited = tmp_path / "other" / "quic_time.ivy"
    edited.write_text("#lang ivy1.7\ntype time\n")
    os.utime(edited, (1, 1))
    fresh = index_freshness(protocol_dir)
    assert fresh.verdict == STALE_MAJOR
    assert (fresh.changed, fresh.total) == (1, 3)


@pytest.mark.unit
def test_a_foreign_entry_that_is_not_a_record_is_a_change(tmp_path):
    protocol_dir = _foreign_index(tmp_path)
    manifest_path = protocol_dir / ".ivy-index" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["foreign_files"]["../other/order.ivy"] = "not a record"
    manifest_path.write_text(json.dumps(manifest))
    fresh = index_freshness(protocol_dir)
    assert (fresh.changed, fresh.total) == (1, 3)


@pytest.mark.unit
def test_a_foreign_key_resolves_from_where_the_protocol_dir_really_is(tmp_path):
    """A foreign key is joined as the engine joins it, with no lexical normalization.

    The builder writes the key relative to the protocol dir's real path, and the
    engine's ``getmtime`` resolves its ``..`` from there. Reached through a
    symlink, the protocol dir's ``../other`` is still the real sibling;
    ``os.path.normpath`` would look beside the symlink, find nothing, and count
    two removed files.
    """
    real = _foreign_index(tmp_path / "real")
    alias = tmp_path / "alias"
    alias.symlink_to(real, target_is_directory=True)
    fresh = index_freshness(alias)
    assert fresh.verdict == FRESH
    assert (fresh.changed, fresh.total) == (0, 3)


#: Stands for a manifest with no ``version`` key at all.
_NO_FORMAT = object()


def _store_format(protocol_dir: Path, stored: object) -> None:
    """Rewrite the stored manifest's ``version``; `_NO_FORMAT` removes the key."""
    manifest_path = protocol_dir / ".ivy-index" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    if stored is _NO_FORMAT:
        del manifest["version"]
    else:
        manifest["version"] = stored
    manifest_path.write_text(json.dumps(manifest))


@pytest.mark.unit
def test_an_index_stored_in_another_format_is_major_over_every_vouched_file(tmp_path):
    """The engine never loads it and rebuilds it whole, however unchanged its files are.

    Its ``check_status`` counts every file the manifest vouches for, own and
    foreign, as changed and in the total, and walks nothing: a file the
    manifest never saw is not added. The detail says why the counts are what
    they are, since no file changed.
    """
    protocol_dir = _foreign_index(tmp_path)
    (protocol_dir / "brand_new.ivy").write_text("#lang ivy1.7\n")
    _store_format(protocol_dir, INDEX_FORMAT_VERSION - 1)
    fresh = index_freshness(protocol_dir)
    assert fresh.verdict == STALE_MAJOR
    assert (fresh.changed, fresh.total) == (3, 3)
    assert fresh.detail == (
        f"stored in index format {INDEX_FORMAT_VERSION - 1}; "
        f"the engine loads only format {INDEX_FORMAT_VERSION}"
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    ("stored", "named"),
    [
        pytest.param(_NO_FORMAT, "stored with no index format number", id="no-key"),
        pytest.param(None, "stored with no index format number", id="null"),
        pytest.param(
            str(INDEX_FORMAT_VERSION),
            f'stored in index format "{INDEX_FORMAT_VERSION}"',
            id="the-number-as-text",
        ),
    ],
)
def test_a_manifest_without_the_engines_format_number_is_major(tmp_path, stored, named):
    """The engine compares ``version != INDEX_FORMAT_VERSION``: none, and text, both differ."""
    _write_index(tmp_path, {"a.ivy": "#lang ivy1.7\n", "b.ivy": "#lang ivy1.7\n"})
    _store_format(tmp_path, stored)
    fresh = index_freshness(tmp_path)
    assert (fresh.verdict, fresh.changed, fresh.total) == (STALE_MAJOR, 2, 2)
    assert fresh.detail == f"{named}; the engine loads only format {INDEX_FORMAT_VERSION}"


@pytest.mark.unit
@pytest.mark.parametrize(
    "stored",
    [
        pytest.param(INDEX_FORMAT_VERSION, id="int"),
        pytest.param(float(INDEX_FORMAT_VERSION), id="float"),
    ],
)
def test_an_index_at_the_engines_format_is_graded_by_its_files(tmp_path, stored):
    """The number as a float equals it in the engine's comparison too, so both read by their files."""
    _write_index(tmp_path, {"a.ivy": "#lang ivy1.7\n", "b.ivy": "#lang ivy1.7\n"})
    _store_format(tmp_path, stored)
    fresh = index_freshness(tmp_path)
    assert (fresh.verdict, fresh.changed, fresh.total, fresh.detail) == (FRESH, 0, 2, "")


@pytest.mark.unit
def test_the_format_copy_is_the_engines():
    """The copied number is the engine's ``INDEX_FORMAT_VERSION`` line, read as text.

    A hook must not import ``ivy_lsp``, so the number is a copy: a bump of the
    engine's format fails here until the copy follows it.
    """
    source = _parity.require_engine("ivy_lsp/lsp/index_builder.py").read_text()
    found = re.findall(r"^INDEX_FORMAT_VERSION = (\d+)$", source, flags=re.MULTILINE)
    assert len(found) == 1, found
    assert int(found[0]) == INDEX_FORMAT_VERSION


@pytest.mark.unit
def test_every_probe_case_seeds_its_stored_index_at_the_format_copy():
    """A wire-probe case that seeds a stored index seeds it at the copied format.

    The hooks read any other format as ``stale_major``, so a case left behind by
    a format bump would only show itself on a live wire-probe run. Reading each
    seeded ``.ivy-index/manifest.json`` here catches it offline; at least one
    must be found, or the check passes over nothing.
    """
    cases = Path(__file__).resolve().parents[1] / "scripts" / "probe" / "cases"
    seen = {}
    for case_file in sorted(cases.glob("*.json")):
        case = json.loads(case_file.read_text(encoding="utf-8"))
        scratch_files = (case.get("setup") or {}).get("scratch_files") or {}
        for name, text in scratch_files.items():
            if name.endswith(".ivy-index/manifest.json"):
                seen[f"{case_file.name}: {name}"] = json.loads(text).get("version")
    assert seen, f"no probe case under {cases} seeds a .ivy-index/manifest.json"
    stale = {where: version for where, version in seen.items() if version != INDEX_FORMAT_VERSION}
    assert not stale, f"seeded at a format other than {INDEX_FORMAT_VERSION}: {stale}"


def _spend_the_walk_budget(monkeypatch) -> None:
    # The globals the function under test reads: another test file may have
    # reloaded ``lib.*`` since, so ``sys.modules`` can hold a newer copy.
    monkeypatch.setitem(index_freshness.__globals__, "INDEX_WALK_BUDGET_S", 0.0)


@pytest.mark.unit
def test_a_walk_cut_short_is_absent_not_fresh(tmp_path, monkeypatch):
    """Files the walk never reached may be files the index never saw.

    A cut-short walk is a lower bound on what the index missed, so it cannot
    certify ``fresh`` or ``stale_minor``; like an incomplete include closure,
    it says the question could not be decided.
    """
    _write_index(tmp_path, {"a.ivy": "#lang ivy1.7\n"})
    _spend_the_walk_budget(monkeypatch)
    fresh = index_freshness(tmp_path)
    assert fresh.verdict == ABSENT
    assert fresh.detail == (
        "the .ivy walk was cut short by its time budget, so files the index "
        "never saw cannot be counted"
    )


@pytest.mark.unit
def test_a_walk_cut_short_keeps_a_major_it_already_proved(tmp_path, monkeypatch):
    """More files can only add changes, so a ``stale_major`` already proved stands."""
    _write_index(tmp_path, {"a.ivy": "#lang ivy1.7\n", "b.ivy": "#lang ivy1.7\n"})
    (tmp_path / "a.ivy").unlink()
    _spend_the_walk_budget(monkeypatch)
    fresh = index_freshness(tmp_path)
    assert fresh.verdict == STALE_MAJOR
    assert (fresh.changed, fresh.total) == (1, 2)
    assert fresh.detail == "0+ not indexed"


@pytest.mark.unit
def test_the_freshness_walk_has_its_own_budget():
    """A second, not the card count's quarter: this walk feeds a verdict.

    A false ``absent`` here can deny a tool call, which a cut-short count on
    the card cannot. The hooks it runs in are registered for 5 s and 10 s.
    """
    assert INDEX_WALK_BUDGET_S == 1.0
    assert IVY_COUNT_BUDGET_S == 0.25


@pytest.mark.unit
def test_the_walk_yields_every_model_path_and_nothing_else(tmp_path):
    """No dot-directory, no ``__pycache__``, no symlinked directory, no other file."""
    for rel in ("a.ivy", "sub/b.ivy", "notes.txt", ".hidden/c.ivy", "__pycache__/d.ivy"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("#lang ivy1.7\n")
    (tmp_path / "link").symlink_to(tmp_path / "sub", target_is_directory=True)
    paths, cut_short = walk_ivy_files(tmp_path, 1.0)
    assert sorted(p.relative_to(tmp_path).as_posix() for p in paths) == [
        "a.ivy",
        "sub/b.ivy",
    ]
    assert cut_short is False


@pytest.mark.unit
def test_a_spent_budget_stops_the_walk_at_once(tmp_path):
    """The budget is checked before each directory is read, so 0 reads none."""
    (tmp_path / "a.ivy").write_text("#lang ivy1.7\n")
    assert walk_ivy_files(tmp_path, 0.0) == ([], True)


@pytest.mark.unit
def test_a_missing_directory_walks_to_nothing(tmp_path):
    """An unreadable root lists nothing and is not a walk cut short."""
    assert walk_ivy_files(tmp_path / "absent", 1.0) == ([], False)


# --- result freshness -------------------------------------------------------


def _write_fingerprint(protocol_dir: Path, **record) -> None:
    index_dir = protocol_dir / ".ivy-index"
    index_dir.mkdir(parents=True, exist_ok=True)
    with (index_dir / "result_fingerprints.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")


def _fingerprinted(protocol_dir: Path, *, status="PASS", ts="2026-09-11T10:00:00+00:00"):
    """A verified entry file with one include, both recorded as of now."""
    entry = protocol_dir / "test.ivy"
    entry.write_text("#lang ivy1.7\ninclude inc\n")
    inc = protocol_dir / "inc.ivy"
    inc.write_text("#lang ivy1.7\n")
    _write_fingerprint(
        protocol_dir,
        key=f"{entry}{_KEY_SEP}",
        tool="ivy_verify",
        status=status,
        ts=ts,
        file_mtime=entry.stat().st_mtime,
        content_sha=hashlib.sha256(entry.read_bytes()).hexdigest(),
        include_mtimes={str(inc): inc.stat().st_mtime},
        closure_complete=True,
    )
    return entry, inc


@pytest.mark.unit
def test_no_fingerprint_is_absent(tmp_path):
    assert result_freshness(tmp_path).verdict == ABSENT


@pytest.mark.unit
def test_an_untouched_closure_is_fresh(tmp_path):
    _fingerprinted(tmp_path)
    fresh = result_freshness(tmp_path)
    assert fresh.verdict == FRESH
    assert fresh.subject == "test.ivy"


@pytest.mark.unit
def test_editing_the_verified_file_is_always_major(tmp_path):
    """R9: the verdict was proved about bytes that no longer exist.

    One changed file out of two would grade ``stale_major`` on the ratio
    anyway, so the closure here is padded until the ratio would say
    ``stale_minor`` -- that is the case the rule exists for.
    """
    entry, _inc = _fingerprinted(tmp_path)
    record = latest_fingerprint(tmp_path)
    assert record is not None
    padding = {}
    for i in range(50):
        extra = tmp_path / f"pad{i}.ivy"
        extra.write_text("#lang ivy1.7\n")
        padding[str(extra)] = extra.stat().st_mtime
    record["include_mtimes"].update(padding)
    _write_fingerprint(tmp_path, **{**record, "ts": "2026-09-11T11:00:00+00:00"})

    entry.write_text("#lang ivy1.7\ninclude inc\ntype cid\n")
    fresh = result_freshness(tmp_path)
    assert fresh.verdict == STALE_MAJOR
    assert fresh.detail == "the verified file itself changed"


@pytest.mark.unit
def test_an_edited_include_is_graded_by_ratio(tmp_path):
    """The closure is what makes ``stale_minor`` reachable for a result at all."""
    _entry, inc = _fingerprinted(tmp_path)
    os.utime(inc, (1, 1))
    fresh = result_freshness(tmp_path)
    assert fresh.verdict == STALE_MAJOR  # 1 of 2 is over the threshold
    assert fresh.changed == 1
    assert fresh.detail == ""


@pytest.mark.unit
def test_an_incomplete_closure_is_undecidable_not_fresh(tmp_path):
    """Files the engine could not reach are files no edit can invalidate."""
    entry = tmp_path / "test.ivy"
    entry.write_text("#lang ivy1.7\n")
    _write_fingerprint(
        tmp_path,
        key=f"{entry}{_KEY_SEP}",
        tool="ivy_verify",
        status="PASS",
        ts="2026-09-11T10:00:00+00:00",
        file_mtime=entry.stat().st_mtime,
        content_sha=hashlib.sha256(entry.read_bytes()).hexdigest(),
        include_mtimes={},
        closure_complete=False,
    )
    fresh = result_freshness(tmp_path)
    assert fresh.verdict == ABSENT
    assert "incomplete" in fresh.detail


@pytest.mark.unit
def test_a_non_verdict_status_is_still_fingerprinted(tmp_path):
    """R6: freshness and verdict are two axes and must not be crossed.

    bgp's verifies have never completed, so excluding timeouts would leave
    the only protocol in active use with a permanently empty ledger.
    """
    _fingerprinted(tmp_path, status="INCOMPLETE")
    assert result_freshness(tmp_path).verdict == FRESH
    record = latest_fingerprint(tmp_path)
    assert record is not None and record["status"] == "INCOMPLETE"


@pytest.mark.unit
def test_the_latest_record_wins(tmp_path):
    _fingerprinted(tmp_path, status="FAIL", ts="2026-09-11T09:00:00+00:00")
    _fingerprinted(tmp_path, status="PASS", ts="2026-09-11T10:00:00+00:00")
    record = latest_fingerprint(tmp_path)
    assert record is not None and record["status"] == "PASS"


@pytest.mark.unit
def test_a_malformed_ledger_line_is_skipped(tmp_path):
    _fingerprinted(tmp_path)
    with (tmp_path / ".ivy-index" / "result_fingerprints.jsonl").open("a") as fh:
        fh.write("{ not json\n")
    assert len(load_fingerprints(tmp_path)) == 1


@pytest.mark.unit
def test_a_key_without_a_separator_is_skipped(tmp_path):
    _write_fingerprint(tmp_path, key="/a/no-separator.ivy", status="PASS")
    assert load_fingerprints(tmp_path) == {}
    assert result_freshness(tmp_path).verdict == ABSENT


@pytest.mark.unit
def test_a_whole_file_key_decodes_to_none(tmp_path):
    """A legacy two-part key reads as no isolate, no action, seed 0.

    Engine Landing 67 R6: the ledger widened to four parts
    (``<abs_path> NUL <isolate> NUL <action> NUL <seed>``), and a record written
    before the widening, ``<abs_path> NUL <isolate>``, stays readable as
    ``(path, isolate, None, 0)``. ``_fingerprinted`` writes that legacy shape.
    """
    entry, _inc = _fingerprinted(tmp_path)
    assert list(load_fingerprints(tmp_path)) == [(str(entry), None, None, 0)]


# --- the four-part key (Engine Landing 67 R5/R6) ----------------------------


def _scoped(protocol_dir: Path, tail: str, *, ts: str = "2026-09-11T10:00:00+00:00"):
    """A fresh fingerprint whose key is ``<entry>`` plus *tail*, the engine's NUL parts."""
    entry = protocol_dir / "test.ivy"
    entry.write_text("#lang ivy1.7\n")
    _write_fingerprint(
        protocol_dir,
        key=f"{entry}{tail}",
        tool="ivy_verify",
        status="PASS",
        ts=ts,
        file_mtime=entry.stat().st_mtime,
        content_sha=hashlib.sha256(entry.read_bytes()).hexdigest(),
        include_mtimes={},
        closure_complete=True,
    )
    return entry


@pytest.mark.unit
def test_a_four_part_key_decodes_to_its_four_parts(tmp_path):
    """The engine's ``_encode_key``: action ``hit`` of isolate ``c`` under seed 5."""
    entry = _scoped(tmp_path, "\x00c\x00hit\x005")
    assert list(load_fingerprints(tmp_path)) == [(str(entry), "c", "hit", 5)]


@pytest.mark.unit
def test_a_legacy_isolate_key_reads_as_that_isolate_with_no_action(tmp_path):
    entry = _scoped(tmp_path, "\x00c")
    assert list(load_fingerprints(tmp_path)) == [(str(entry), "c", None, 0)]


@pytest.mark.unit
@pytest.mark.parametrize(
    "tail",
    ["\x00c\x00hit", "\x00c\x00hit\x00five", "\x00c\x00hit\x00٥", "\x00a\x00b\x00c\x000"],
    ids=["three-parts", "word-seed", "unicode-digit-seed", "five-parts"],
)
def test_a_key_of_any_other_shape_is_skipped(tmp_path, tail):
    """The engine's decoder trusts two or four parts with an ASCII-digit seed, and nothing else."""
    _scoped(tmp_path, tail)
    assert load_fingerprints(tmp_path) == {}
    assert result_freshness(tmp_path).verdict == ABSENT


@pytest.mark.unit
@pytest.mark.parametrize(
    ("tail", "scope"),
    [
        ("\x00\x00\x000", ""),
        ("\x00c\x00\x000", ""),
        ("\x00c\x00hit\x000", "action hit of isolate c"),
        ("\x00c\x00hit\x007", "action hit of isolate c"),
        ("\x00*fan_out\x00\x000", "the isolate fan-out"),
        ("\x00c\x00*action_fan_out\x000", "the public-action fan-out of isolate c"),
    ],
    ids=["whole-file", "whole-isolate", "action", "seeded-action", "fan-out", "action-fan-out"],
)
def test_the_latest_records_scope_is_labelled(tmp_path, tail, scope):
    """R6: an action-scoped record is "action A of isolate I"; a merge slot is a fan-out.

    A fan-out's merge slot is never shown as an isolate or action name: the
    ``*`` names exist so no real name can collide with them, and are not a
    reader's word. Whole-file and whole-isolate records stay unlabelled, as
    before the widening.
    """
    _scoped(tmp_path, tail)
    fresh = result_freshness(tmp_path)
    assert fresh.verdict == FRESH
    assert fresh.subject == "test.ivy"
    assert fresh.scope == scope
    assert "*" not in fresh.scoped_subject
    expected = f"{scope} in test.ivy" if scope else "test.ivy"
    assert fresh.scoped_subject == expected


@pytest.mark.unit
def test_the_latest_record_is_shown_whatever_its_scope(tmp_path):
    """R6: an action-scoped record is not skipped; the newest record of any scope wins."""
    _scoped(tmp_path, "\x00c\x00\x000", ts="2026-09-11T10:00:00+00:00")
    _scoped(tmp_path, "\x00c\x00hit\x000", ts="2026-09-11T11:00:00+00:00")
    assert result_freshness(tmp_path).scope == "action hit of isolate c"
    _scoped(tmp_path, "\x00c\x00\x000", ts="2026-09-11T12:00:00+00:00")
    assert result_freshness(tmp_path).scope == ""
