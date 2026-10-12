"""Journal integrity: corruption, atomicity, and concurrent writers.

Each test here pins a defect measured against the live BGP journal (826
entries across one live file and seven archives), not a hypothetical one.
"""
from __future__ import annotations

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
    alias_legacy_entry,
    dump_entries,
    load_entries,
)

_CORRUPT = "{ this is not: valid: yaml: ["


def _journal(protocol_dir: Path) -> Path:
    return protocol_dir / ".panther-ivy" / "workflow-journal.yaml"


def _drain_for(fn) -> list[str]:
    """Drain the warning buffer ``fn``'s own module pushes into.

    For a test that imports its code under test INSIDE the test. ``journal.py``
    and ``context.py`` bind ``push_warning`` at their own import, so the buffer
    a lazily imported function writes to is the one that was live when ITS
    module was imported. After a peer test purges ``lib.*`` from
    ``sys.modules`` (``test_tree_check.py``'s autouse teardown does), that lazy
    import builds fresh modules, while this file's module-level
    ``drain_warnings`` still drains the buffer bound at collection -- which is
    how the serial pair ``test_tree_check.py`` then this file failed two cases
    here, each green alone (hook-review ticket 44; ticket 22 fixed the same
    class in ``test_observability.py``). A call-time
    ``import_module("lib.hook_utils")`` is not enough on its own: the suite's
    other purgers remove ``lib.hook_utils*`` only, leaving a cached journal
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


# ------------------------------------------------ legacy names are read, never rewritten
#
# Journal map ticket 13 (2026-09-21): `session_end` -> `turn_end`. The rows
# already on disk are a record. They come back under the current name at the
# read door and are left byte-for-byte alone on disk -- including across a
# rotation, which is exactly why the alias is not in `load_entries`. A row of a
# retired type, here a `pending_dispatch` written under its old `reason` field,
# is read back exactly as written.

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


def test_alias_maps_session_end_and_nothing_else():
    old = {"type": "session_end", "payload": {"reason": "clean_stop"}}
    new = alias_legacy_entry(old)
    assert new["type"] == "turn_end"
    assert old["type"] == "session_end", "the caller's dict is not mutated"

    retired = {"type": "pending_dispatch", "payload": {"target_workflow": "review", "reason": "why"}}
    assert alias_legacy_entry(retired) is retired, "a retired type is read back as written"

    current = {"type": "turn_end", "payload": {"reason": "clean_stop"}}
    assert alias_legacy_entry(current) is current, "a current row passes through untouched"
    other = {"type": "verify_result", "payload": {"status": "FAIL", "reason": "timeout"}}
    assert alias_legacy_entry(other) is other, "verify_result.reason is a different, closed field"


def test_legacy_rows_are_read_under_their_current_names(tmp_path):
    (tmp_path / ".panther-ivy").mkdir()
    _journal(tmp_path).write_text(_LEGACY_ROWS)

    entries = get_journal_entries(str(tmp_path))

    assert [e["type"] for e in entries] == ["turn_end", "pending_dispatch"]
    assert entries[1]["payload"] == {"target_workflow": "review", "reason": "post-G0-SOUND"}
    assert _journal(tmp_path).read_text() == _LEGACY_ROWS, (
        "the journal is a record: the read door never rewrites it"
    )


def test_rotation_keeps_legacy_rows_spelled_as_written(tmp_path):
    """The reason the alias is NOT in load_entries: rotation re-dumps the kept half."""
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
    # And the read door still reports the current names over the rotated file.
    assert {e["type"] for e in get_journal_entries(str(tmp_path), last_n=500)} == {
        "turn_end", "pending_dispatch",
    }


# ------------------------------------------------ skip_if: one critical section
#
# Hook-review ticket 44: an idempotent writer's "already recorded?" check and
# its append must share one critical section, and `journal_lock` is not
# reentrant, so the check runs inside the append. The race itself is pinned by
# tests/test_g1_blueprint_done_hook.py with real processes.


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
    assert [e["type"] for e in seen[0]] == ["turn_end", "pending_dispatch"], (
        "the precondition sees the journal as the read door shows it"
    )


def test_skip_if_returning_false_appends(tmp_path):
    result = append_journal_event(
        str(tmp_path), "decision", {"summary": "s"}, "refine", "1",
        skip_if=lambda entries: False,
    )

    assert result is True
    assert [e["type"] for e in load_entries(_journal(tmp_path))] == ["decision"]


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


def test_append_quarantines_corrupt_journal_instead_of_overwriting(tmp_path):
    """The 826-entry data-loss defect: an unparseable journal must be kept."""
    drain_warnings()
    panther = tmp_path / ".panther-ivy"
    panther.mkdir(parents=True)
    _journal(tmp_path).write_text(_CORRUPT)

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
    assert quarantined[0].read_text() == _CORRUPT

    entries = yaml.safe_load(_journal(tmp_path).read_text())
    assert len(entries) == 1
    assert entries[0]["type"] == "turn_end"

    warnings = drain_warnings()
    assert any(
        "corrupt-" in w for w in warnings
    ), f"the operator must be told where the bytes went; got {warnings}"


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

    with pytest.raises(OSError):
        rotate_journal(str(tmp_path))

    assert len(load_entries(_journal(tmp_path))) == 250, (
        "a failed journal write must leave the journal intact; the archived "
        "half is recoverable from the archive file"
    )
    leftovers = [p.name for p in panther.rglob("*") if ".tmp" in p.name]
    assert not leftovers, f"the temp file must be cleaned up; found {leftovers}"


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


# Module scope, not nested: macOS defaults to the `spawn` start method, which
# pickles the target by qualified name. A nested function is unpicklable and
# would fail for a reason unrelated to the race under test.
def _journal_writer(protocol_dir: str, hooks_path: str, n: int) -> None:
    import sys as _sys

    _sys.path.insert(0, hooks_path)
    from lib.workflow_state.journal import append_journal_event

    for i in range(n):
        append_journal_event(
            protocol_dir, "progress", {"detail": f"w{i}"}, "refine", "1"
        )


def test_concurrent_appends_from_separate_processes_lose_nothing(tmp_path):
    """Separate OS processes, matching the real hook model.

    Threads would not exercise this: flock serialises processes, and the race
    being closed is one plugin hook process against another (and, once the
    ivy-lsp mirror lands, against the MCP server, which is a different
    program entirely).
    """
    import multiprocessing as mp

    panther = tmp_path / ".panther-ivy"
    panther.mkdir(parents=True)
    hooks_scripts = str(PLUGIN_ROOT / "hooks" / "scripts")

    per_proc, procs_n = 50, 4
    procs = [
        mp.Process(
            target=_journal_writer, args=(str(tmp_path), hooks_scripts, per_proc)
        )
        for _ in range(procs_n)
    ]
    for p in procs:
        p.start()
    for p in procs:
        p.join(timeout=120)
        assert p.exitcode == 0, "a writer process died; the race test proves nothing"

    entries = load_entries(_journal(tmp_path))
    assert len(entries) == per_proc * procs_n
    assert len({e["event_id"] for e in entries}) == per_proc * procs_n


def test_get_journal_entries_warns_when_the_journal_is_unreadable(tmp_path):
    """Warm-resume reads this; a silent [] makes corrupt look like fresh."""
    from lib.workflow_state.journal import get_journal_entries

    _drain_for(get_journal_entries)

    panther = tmp_path / ".panther-ivy"
    panther.mkdir(parents=True)
    _journal(tmp_path).write_text(_CORRUPT)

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


def test_rotate_leaves_an_unreadable_journal_untouched(tmp_path):
    """Rotation is maintenance: it must not consume the quarantine path's input."""
    from lib.workflow_state.journal import rotate_journal

    _drain_for(rotate_journal)

    panther = tmp_path / ".panther-ivy"
    panther.mkdir(parents=True)
    _journal(tmp_path).write_text(_CORRUPT)

    rotate_journal(str(tmp_path))

    assert _journal(tmp_path).read_text() == _CORRUPT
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
