"""Tests for ``scripts/session-snapshot.py`` (hook-review ticket 36, step 1).

A session loads the plugin with ``--plugin-dir``. Pointed at the live tree, every
hook invocation runs whatever bytes are on disk at that instant, including a
half-finished edit in another session. The helper exports the committed
``HEAD`` instead, so the property under test is simple: **an uncommitted edit
never reaches a snapshot.** The rest covers reuse (one export per commit), the
14-day prune that never removes ``HEAD``'s snapshot, and refusals, which leave
nothing behind unless the export itself had finished.

The engine kind exports the engine package ``ivy_lsp`` the same way, for a
server instead of a session, and its tests follow the plugin kind's. Two things
are its own: the line it prints (path, commit, uncommitted count) and the marker
a server leaves under its snapshot, which keeps a stale snapshot from the prune
for as long as that server lives. Whether a server lives is read from ``ps``,
which a sandbox may refuse, so the prune tests replace the reader and one test
of the real one skips where ``ps`` cannot run.
"""

from __future__ import annotations

import errno
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests._listed_files import GIT_ENV as _GIT_ENV
from tests._shared_helpers import (
    commit as _commit,
    engine_repo as _engine_repo,
    git as _git,
)

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "scripts" / "session-snapshot.py"
BUNDLE = Path("plugins") / "panther-ivy-plugin"
DAY = 86400

# The hook libraries: the script takes its reader of ``ps`` from them, and so do
# the tests that compare against that reader or replace it.
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))


def _module():
    """Import the hyphenated helper by path."""
    spec = importlib.util.spec_from_file_location("ticket36_session_snapshot", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _plugin_repo(tmp_path: Path, hooks_json: str = '{"hooks": {}}\n') -> Path:
    """A git repo with the exact plugin layout, one commit."""
    repo = tmp_path / "repo"
    bundle = repo / BUNDLE
    (bundle / "hooks" / "scripts").mkdir(parents=True)
    (bundle / "hooks" / "hooks.json").write_text(hooks_json, encoding="utf-8")
    (bundle / "hooks" / "scripts" / "x.py").write_text("print('x')\n", "utf-8")
    _git(tmp_path, "init", "-q", str(repo))
    _commit(repo)
    return repo


def _age(path: Path, days: float, now: float) -> None:
    stamp = now - days * DAY
    os.utime(path, (stamp, stamp))


def test_export_holds_committed_bytes_not_the_uncommitted_edit(tmp_path):
    mod = _module()
    repo = _plugin_repo(tmp_path, hooks_json='{"committed": true}\n')
    sha = _git(repo, "rev-parse", "HEAD")
    (repo / BUNDLE / "hooks" / "hooks.json").write_text('{"MID-EDIT', "utf-8")

    snap = mod.export_snapshot(repo, tmp_path / "snaps")

    assert snap == (tmp_path / "snaps" / sha).resolve()
    assert (snap / "hooks" / "hooks.json").read_text("utf-8") == '{"committed": true}\n'
    assert (snap / "hooks" / "scripts" / "x.py").is_file()
    manifest = json.loads((snap / ".session-snapshot.json").read_text("utf-8"))
    assert manifest["sha"] == sha
    assert Path(manifest["source_repo"]) == repo.resolve()
    assert manifest["exported_at"].endswith("+00:00")
    assert (snap / ".last-launched").is_file()
    assert not list((tmp_path / "snaps").glob(".tmp-*"))


def test_second_export_reuses_the_snapshot_and_touches_the_marker(tmp_path):
    mod = _module()
    repo = _plugin_repo(tmp_path)
    first = mod.export_snapshot(repo, tmp_path / "snaps")
    marker = first / ".last-launched"
    now = time.time()
    _age(marker, 3, now)
    (first / "sentinel").write_text("kept", "utf-8")

    second = mod.export_snapshot(repo, tmp_path / "snaps")

    assert second == first
    assert (second / "sentinel").read_text("utf-8") == "kept"
    assert marker.stat().st_mtime > now - 60


def test_prune_removes_only_stale_non_head_snapshots(tmp_path):
    mod = _module()
    repo = _plugin_repo(tmp_path)
    snaps = tmp_path / "snaps"
    now = time.time()
    head = mod.export_snapshot(repo, snaps)
    old = snaps / ("a" * 40)
    recent = snaps / ("b" * 40)
    unmarked = snaps / ("c" * 40)
    for d in (old, recent):
        d.mkdir()
        (d / ".last-launched").touch()
    unmarked.mkdir()
    _age(old / ".last-launched", 15, now)
    _age(recent / ".last-launched", 13, now)
    _age(unmarked, 15, now)
    _age(head / ".last-launched", 15, now)
    stale_tmp = snaps / ".tmp-deadbeef-1"
    stale_tmp.mkdir()
    _age(stale_tmp, 0.1, now)

    removed = mod.prune(snaps, head.name, now)

    assert sorted(removed) == sorted([old, unmarked, stale_tmp])
    assert not old.exists() and not unmarked.exists() and not stale_tmp.exists()
    assert recent.is_dir()
    assert head.is_dir()


def test_non_git_repo_is_refused_with_one_line_and_nothing_left(tmp_path, capsys):
    mod = _module()
    notrepo = tmp_path / "plain"
    notrepo.mkdir()
    snaps = tmp_path / "snaps"

    code = mod.main(["--repo", str(notrepo), "--snapshots-dir", str(snaps)])

    captured = capsys.readouterr()
    assert code != 0
    assert captured.out == ""
    assert len(captured.err.strip().splitlines()) == 1
    assert not snaps.exists() or not list(snaps.glob(".tmp-*"))


def test_head_without_hooks_json_is_refused(tmp_path, capsys):
    mod = _module()
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(tmp_path, "init", "-q", str(repo))
    (repo / "README").write_text("no plugin here\n", "utf-8")
    _commit(repo)
    snaps = tmp_path / "snaps"

    code = mod.main(["--repo", str(repo), "--snapshots-dir", str(snaps)])

    captured = capsys.readouterr()
    assert code != 0
    assert captured.out == ""
    err = captured.err.strip().splitlines()
    assert len(err) == 1 and "hooks.json" in err[0]
    assert not snaps.exists() or not any(snaps.iterdir())


def test_default_snapshots_dir_without_superproject_is_inside_the_repo(tmp_path):
    mod = _module()
    repo = _plugin_repo(tmp_path)
    sha = _git(repo, "rev-parse", "HEAD")

    assert mod.default_snapshots_dir(repo) == repo.resolve() / ".plugin-snapshots"
    snap = mod.export_snapshot(repo, mod.default_snapshots_dir(repo))
    assert snap == repo.resolve() / ".plugin-snapshots" / sha


def test_cli_prints_exactly_the_snapshot_path(tmp_path):
    repo = _plugin_repo(tmp_path)
    sha = _git(repo, "rev-parse", "HEAD")
    snaps = tmp_path / "snaps"

    proc = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--repo",
            str(repo),
            "--snapshots-dir",
            str(snaps),
        ],
        capture_output=True,
        text=True,
        env=_GIT_ENV,
    )

    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == f"{(snaps / sha).resolve()}\n"
    assert proc.stderr == ""


#: Start times as the reader of ``ps`` returns them. Nothing parses these; a
#: marker's recorded start is only compared with the live one.
_STARTED = "Thu Jan 1 00:00:00 1970"
_STARTED_LATER = "Thu Jan 1 00:00:01 1970"
#: Two pids for a replaced reader: one it is told is live, one it never knows.
_SERVER_PID = 4242
_GONE_PID = 4343


def _engine_cli(
    repo: Path, snaps: Path | None, *extra: str, env: dict | None = None
) -> subprocess.CompletedProcess:
    """Run the script for the engine kind in a process of its own, as a launcher does."""
    command = [sys.executable, str(SCRIPT), "--kind", "engine", "--repo", str(repo)]
    if snaps is not None:
        command += ["--snapshots-dir", str(snaps)]
    return subprocess.run(
        [*command, *extra], capture_output=True, text=True, env=env or _GIT_ENV
    )


def _refusal(capsys, code: int) -> str:
    """Check that an in-process run refused as the script promises; return its line."""
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    lines = captured.err.strip().splitlines()
    assert len(lines) == 1 and lines[0].startswith("session-snapshot: ")
    return lines[0]


def _ps_answers(monkeypatch, starts: dict | None) -> None:
    """Replace the reader of ``ps`` that the script imports.

    Args:
        monkeypatch: The test's ``monkeypatch``.
        starts: The start time of each live pid; a pid it lacks is gone. This
            process is always live. ``None`` is a ``ps`` that cannot run: every
            read gives nothing, this process's own included.
    """
    table = None if starts is None else {os.getpid(): _STARTED, **starts}
    # Looked up now, not at import: other test files purge and reload ``lib``.
    session = importlib.import_module("lib.hook_utils.session")
    # ``ps`` is handed the pid as text, so a pid given as text finds its process.
    monkeypatch.setattr(
        session,
        "process_start_utc",
        lambda pid: None if table is None else table.get(int(pid)),
    )


def _reader_fails_for(monkeypatch, failing_pid: int, error: type[Exception]) -> None:
    """Replace the reader with one that raises for one pid; any other is live."""

    def read(pid):
        if int(pid) == failing_pid:
            raise error("the reader is broken")
        return _STARTED

    session = importlib.import_module("lib.hook_utils.session")
    monkeypatch.setattr(session, "process_start_utc", read)


def _library_cannot_be_loaded(monkeypatch, why: str) -> None:
    """Have the next import of the reader's module fail as a broken file would.

    The loader's read of the file is replaced, not the file: this library is the
    one every test here runs from, and root reads a file of any mode.

    Args:
        monkeypatch: The test's ``monkeypatch``.
        why: ``"syntax"`` for a half-written file, ``"unreadable"`` for one the
            process may not read.
    """
    name = "lib.hook_utils.session"
    source = importlib.import_module(name).__file__
    loader = importlib.machinery.SourceFileLoader
    read = loader.get_data

    def get_data(self, path):
        if self.path != source:
            return read(self, path)
        if path != source:
            raise FileNotFoundError(path)  # no bytecode may stand in for the file
        if why == "unreadable":
            raise PermissionError(errno.EACCES, "Permission denied", path)
        return b"def (:\n"

    monkeypatch.setattr(loader, "get_data", get_data)
    monkeypatch.delitem(sys.modules, name)


def _ps_shim(tmp_path: Path, body: str) -> dict:
    """An environment whose ``PATH`` leads with a ``ps`` that runs ``body``."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    shim = bindir / "ps"
    shim.write_text(f"#!/bin/sh\n{body}\n", "utf-8")
    shim.chmod(0o755)
    return {**_GIT_ENV, "PATH": f"{bindir}{os.pathsep}{_GIT_ENV.get('PATH', '')}"}


def _marker(snap: Path, pid: int, proc_start: str | None) -> Path:
    """Write the marker of the server ``pid`` under ``snap``, as the script does."""
    servers = snap / ".servers"
    servers.mkdir(exist_ok=True)
    record = {
        "pid": pid,
        "proc_start": proc_start,
        "mode": "mcp",
        "session_id": None,
        "written_at": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()),
    }
    path = servers / f"{pid}.json"
    path.write_text(json.dumps(record, indent=2) + "\n", "utf-8")
    return path


def _stale_snapshot(snaps: Path, letter: str, now: float, *markers: tuple) -> Path:
    """A snapshot of some other commit, last launched 15 days ago.

    Args:
        snaps: The snapshots directory.
        letter: The hex digit its 40-character name repeats.
        now: The time the prune will be given.
        *markers: One ``(pid, recorded start)`` pair per server marker.

    Returns:
        The snapshot directory.
    """
    snap = snaps / (letter * 40)
    snap.mkdir(parents=True)
    (snap / ".last-launched").touch()
    for pid, proc_start in markers:
        _marker(snap, pid, proc_start)
    _age(snap / ".last-launched", 15, now)
    return snap


def test_engine_export_holds_the_committed_package_and_nothing_else(tmp_path):
    mod = _module()
    repo = _engine_repo(tmp_path, init="WHERE = 'committed'\n")
    sha = _git(repo, "rev-parse", "HEAD")
    (repo / "ivy_lsp" / "__init__.py").write_text("WHERE = 'MID-EDIT", "utf-8")
    (repo / "ivy_lsp" / "half_written.py").write_text("def (", "utf-8")

    snap = mod.export_snapshot(repo, tmp_path / "snaps", kind="engine")

    assert snap == (tmp_path / "snaps" / sha).resolve()
    package = snap / "ivy_lsp"
    assert (package / "__init__.py").read_text("utf-8") == "WHERE = 'committed'\n"
    assert (package / "mcp" / "server.py").is_file()
    assert not (package / "half_written.py").exists()
    assert sorted(p.name for p in snap.iterdir()) == [
        ".last-launched",
        ".session-snapshot.json",
        "ivy_lsp",
    ]
    manifest = json.loads((snap / ".session-snapshot.json").read_text("utf-8"))
    assert manifest["sha"] == sha
    assert Path(manifest["source_repo"]) == repo.resolve()
    assert manifest["exported_at"].endswith("+00:00")
    assert not list((tmp_path / "snaps").glob(".tmp-*"))


def test_import_finds_the_package_of_an_engine_snapshot_on_the_search_path(tmp_path):
    mod = _module()
    repo = _engine_repo(tmp_path, init="WHERE = 'committed'\n")
    (repo / "ivy_lsp" / "__init__.py").write_text("WHERE = 'live tree'\n", "utf-8")
    snap = mod.export_snapshot(repo, tmp_path / "snaps", kind="engine")

    # -S: no site directory, so no installed ivy_lsp can answer instead.
    proc = subprocess.run(
        [sys.executable, "-S", "-c", "import ivy_lsp; print(ivy_lsp.WHERE)"],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env={**_GIT_ENV, "PYTHONPATH": str(snap)},
    )

    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "committed\n"


def test_second_engine_export_reuses_the_snapshot_and_touches_the_marker(tmp_path):
    mod = _module()
    repo = _engine_repo(tmp_path)
    first = mod.export_snapshot(repo, tmp_path / "snaps", kind="engine")
    marker = first / ".last-launched"
    now = time.time()
    _age(marker, 3, now)
    (first / "ivy_lsp" / "sentinel").write_text("kept", "utf-8")

    second = mod.export_snapshot(repo, tmp_path / "snaps", kind="engine")

    assert second == first
    assert (second / "ivy_lsp" / "sentinel").read_text("utf-8") == "kept"
    assert marker.stat().st_mtime > now - 60


def test_engine_export_prunes_a_stale_commit_and_never_the_current_one(tmp_path):
    mod = _module()
    repo = _engine_repo(tmp_path)
    snaps = tmp_path / "snaps"
    now = time.time()
    old = mod.export_snapshot(repo, snaps, kind="engine")
    _age(old / ".last-launched", 15, now)
    (repo / "ivy_lsp" / "__init__.py").write_text("COMMITTED = 'again'\n", "utf-8")
    _commit(repo, "second")

    current = mod.export_snapshot(repo, snaps, now, kind="engine")

    assert current != old and not old.exists()
    _age(current / ".last-launched", 15, now)
    assert mod.prune(snaps, current.name, now) == []
    assert (current / "ivy_lsp" / "__init__.py").is_file()


def test_engine_kind_refuses_a_directory_that_is_not_a_git_repository(tmp_path, capsys):
    mod = _module()
    notrepo = tmp_path / "plain"
    (notrepo / "ivy_lsp").mkdir(parents=True)
    (notrepo / "ivy_lsp" / "__init__.py").write_text("", "utf-8")
    snaps = tmp_path / "snaps"

    code = mod.main(
        ["--kind", "engine", "--repo", str(notrepo), "--snapshots-dir", str(snaps)]
    )

    assert "is not a git repository" in _refusal(capsys, code)
    assert not snaps.exists()


def test_engine_kind_refuses_a_repository_with_no_head(tmp_path, capsys):
    mod = _module()
    repo = tmp_path / "engine"
    (repo / "ivy_lsp").mkdir(parents=True)
    (repo / "ivy_lsp" / "__init__.py").write_text("", "utf-8")
    _git(tmp_path, "init", "-q", str(repo))
    snaps = tmp_path / "snaps"

    code = mod.main(
        ["--kind", "engine", "--repo", str(repo), "--snapshots-dir", str(snaps)]
    )

    assert "no HEAD" in _refusal(capsys, code)
    assert not snaps.exists()


def test_each_kind_refuses_the_other_kinds_repository(tmp_path, capsys):
    mod = _module()
    plugin = _plugin_repo(tmp_path)
    engine = _engine_repo(tmp_path)
    snaps = tmp_path / "snaps"

    code = mod.main(
        ["--kind", "engine", "--repo", str(plugin), "--snapshots-dir", str(snaps)]
    )
    assert "ivy_lsp/__init__.py" in _refusal(capsys, code)

    code = mod.main(["--repo", str(engine), "--snapshots-dir", str(snaps)])
    assert "hooks.json" in _refusal(capsys, code)
    assert not snaps.exists()


def _as_submodule(tmp_path: Path, repo: Path) -> Path:
    """Add ``repo`` to a new repository as a submodule; return its checkout there."""
    outer = tmp_path / "outer"
    _git(tmp_path, "init", "-q", str(outer))
    allow = ("-c", "protocol.file.allow=always")
    _git(outer, *allow, "submodule", "--quiet", "add", str(repo), "submodule")
    return outer / "submodule"


def test_engine_kind_refuses_a_copy_of_a_submodule(tmp_path):
    """Git answers for the submodule, whose commit the copy need not hold."""
    submodule = _as_submodule(tmp_path, _engine_repo(tmp_path))
    copy = submodule.with_name("copy")
    shutil.copytree(submodule, copy)
    (copy / "ivy_lsp" / "__init__.py").write_text("COMMITTED = False\n", "utf-8")
    sha = _git(copy, "rev-parse", "HEAD")
    assert sha == _git(submodule, "rev-parse", "HEAD"), "precondition: git answers"
    snaps = tmp_path / "snaps"

    refused = _engine_cli(copy, snaps)

    assert (refused.returncode, refused.stdout) == (1, "")
    top = f"{copy.resolve()} is not the top of its own git work tree"
    assert refused.stderr == f"session-snapshot: {top}\n"
    assert not snaps.exists()
    pinned = _engine_cli(submodule, snaps)
    assert pinned.stdout == f"{(snaps / sha).resolve()}\t{sha}\t0\n", pinned.stderr


def test_plugin_kind_exports_from_a_copy_of_a_submodule(tmp_path):
    """Only the engine kind asks for the top of a work tree of its own."""
    submodule = _as_submodule(tmp_path, _plugin_repo(tmp_path))
    copy = submodule.with_name("copy")
    shutil.copytree(submodule, copy)
    snaps = tmp_path / "snaps"

    snap = _module().export_snapshot(copy, snaps)

    assert snap == (snaps / _git(submodule, "rev-parse", "HEAD")).resolve()
    assert (snap / "hooks" / "hooks.json").is_file()


def test_engine_kind_names_no_commit_of_the_repository_around_a_folder(tmp_path):
    outer = tmp_path / "outer"
    folder = outer / "vendor" / "ivy-lsp"
    (folder / "ivy_lsp").mkdir(parents=True)
    (folder / "ivy_lsp" / "__init__.py").write_text("", "utf-8")
    _git(tmp_path, "init", "-q", str(outer))
    around = _commit(outer)

    refused = _engine_cli(folder, tmp_path / "snaps")

    assert (refused.returncode, refused.stdout) == (1, "")
    assert "not the top of its own git work tree" in refused.stderr
    assert around[:12] not in refused.stderr


@pytest.mark.parametrize("how", ["symlink", "linked-worktree"])
def test_engine_kind_pins_a_checkout_that_is_not_a_plain_clone(tmp_path, how):
    """Each is the top of its own work tree, even inside another repository."""
    repo = _engine_repo(tmp_path)
    outer = tmp_path / "outer"
    outer.mkdir()
    _git(tmp_path, "init", "-q", str(outer))
    tree = outer / "ivy-lsp"
    if how == "symlink":
        tree.symlink_to(repo)
    else:
        _git(repo, "worktree", "add", "-q", "--detach", str(tree))
        (tree / "ivy_lsp" / "mcp" / "server.py").write_text("print()\n", "utf-8")
        _commit(tree)
    (tree / "ivy_lsp" / "__init__.py").write_text("COMMITTED = False\n", "utf-8")
    sha = _git(tree, "rev-parse", "HEAD")
    snaps = tmp_path / "snaps"

    proc = _engine_cli(tree, snaps)

    assert proc.stdout == f"{(snaps / sha).resolve()}\t{sha}\t1\n", proc.stderr


@pytest.mark.parametrize("names", [("GIT_DIR",), ("GIT_DIR", "GIT_WORK_TREE")])
@pytest.mark.parametrize("kind", ["engine", "plugin"])
def test_an_inherited_git_repository_does_not_answer_for_the_repo(
    tmp_path, kind, names
):
    """The other repository could be exported too: only the commit tells which was."""
    build = {"engine": _engine_repo, "plugin": _plugin_repo}[kind]
    (tmp_path / "other").mkdir()
    other = build(tmp_path / "other")
    (other / "more.txt").write_text("another commit\n", "utf-8")
    _commit(other)
    repo = build(tmp_path)
    sha = _git(repo, "rev-parse", "HEAD")
    assert sha != _git(other, "rev-parse", "HEAD")
    (repo / "ivy_lsp").mkdir(exist_ok=True)
    (repo / "ivy_lsp" / "untracked.py").write_text("\n", "utf-8")
    inherited = {"GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other)}

    # No --snapshots-dir: the default folder is asked of git as well.
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--kind", kind, "--repo", str(repo)],
        capture_output=True,
        text=True,
        env={**_GIT_ENV, **{name: inherited[name] for name in names}},
    )

    snap = repo.resolve() / f".{kind}-snapshots" / sha
    state = f"\t{sha}\t1" if kind == "engine" else ""
    assert proc.stdout == f"{snap}{state}\n", proc.stderr


def test_an_inherited_work_tree_does_not_hide_the_repository_around_a_submodule(
    tmp_path,
):
    """The snapshots go beside the outer repository's files, not the submodule's."""
    submodule = _as_submodule(tmp_path, _plugin_repo(tmp_path))
    sha = _git(submodule, "rev-parse", "HEAD")

    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--repo", str(submodule)],
        capture_output=True,
        text=True,
        env={**_GIT_ENV, "GIT_WORK_TREE": str(tmp_path / "repo")},
    )

    snap = submodule.parent.resolve() / ".plugin-snapshots" / sha
    assert proc.stdout == f"{snap}\n", proc.stderr


def test_engine_cli_prints_path_commit_and_uncommitted_count(tmp_path):
    repo = _engine_repo(tmp_path)
    sha = _git(repo, "rev-parse", "HEAD")
    snaps = tmp_path / "snaps"
    snap = (snaps / sha).resolve()

    clean = _engine_cli(repo, snaps)
    assert clean.returncode == 0, clean.stderr
    assert clean.stdout == f"{snap}\t{sha}\t0\n"
    assert clean.stderr == ""

    (repo / "README.md").write_text("changed outside the package\n", "utf-8")
    (repo / "notes.txt").write_text("untracked outside the package\n", "utf-8")
    assert _engine_cli(repo, snaps).stdout == f"{snap}\t{sha}\t0\n"

    (repo / "ivy_lsp" / "__init__.py").write_text("COMMITTED = False\n", "utf-8")
    assert _engine_cli(repo, snaps).stdout == f"{snap}\t{sha}\t1\n"

    (repo / "ivy_lsp" / "untracked.py").write_text("\n", "utf-8")
    assert _engine_cli(repo, snaps).stdout == f"{snap}\t{sha}\t2\n"


def test_engine_cli_counts_unknown_when_git_status_fails(tmp_path):
    repo = _engine_repo(tmp_path)
    sha = _git(repo, "rev-parse", "HEAD")
    snaps = tmp_path / "snaps"
    # The export reads objects and never the index, so only the count fails.
    (repo / ".git" / "index").write_bytes(b"not an index")

    proc = _engine_cli(repo, snaps)

    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == f"{(snaps / sha).resolve()}\t{sha}\tunknown\n"


def test_uncommitted_count_asks_git_without_optional_locks(tmp_path, monkeypatch):
    mod = _module()
    repo = _engine_repo(tmp_path)
    asked = []
    run = subprocess.run

    def spy(command, **kwargs):
        asked.append((command, kwargs.get("env") or {}))
        return run(command, **kwargs)

    monkeypatch.setattr(mod.subprocess, "run", spy)

    assert mod.uncommitted_count(repo) == 0
    [(command, env)] = asked
    assert command[-4:] == ["status", "--porcelain", "--", "ivy_lsp"]
    assert env.get("GIT_OPTIONAL_LOCKS") == "0"


def test_default_engine_snapshots_dir_is_engine_snapshots_under_the_repo(tmp_path):
    mod = _module()
    repo = _engine_repo(tmp_path)
    sha = _git(repo, "rev-parse", "HEAD")
    default = repo.resolve() / ".engine-snapshots"

    assert mod.default_snapshots_dir(repo, kind="engine") == default
    assert mod.default_snapshots_dir(repo) == repo.resolve() / ".plugin-snapshots"
    proc = _engine_cli(repo, None)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == f"{default / sha}\t{sha}\t0\n"
    assert not (repo / ".plugin-snapshots").exists()


def test_plugin_kind_named_explicitly_still_prints_the_path_alone(tmp_path):
    repo = _plugin_repo(tmp_path)
    sha = _git(repo, "rev-parse", "HEAD")
    snaps = tmp_path / "snaps"

    proc = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--kind",
            "plugin",
            "--repo",
            str(repo),
            "--snapshots-dir",
            str(snaps),
        ],
        capture_output=True,
        text=True,
        env=_GIT_ENV,
    )

    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == f"{(snaps / sha).resolve()}\n"
    assert proc.stderr == ""


def test_engine_cli_writes_a_marker_naming_the_server_and_its_start(tmp_path):
    repo = _engine_repo(tmp_path)
    sha = _git(repo, "rev-parse", "HEAD")
    snaps = tmp_path / "snaps"
    env = _ps_shim(tmp_path, "echo 'Thu Jan  1 00:00:00 1970'")

    proc = _engine_cli(
        repo,
        snaps,
        "--server-pid",
        str(_SERVER_PID),
        "--server-mode",
        "mcp",
        "--session-id",
        "a-session",
        env=env,
    )

    assert proc.returncode == 0, proc.stderr
    snap = (snaps / sha).resolve()
    assert proc.stdout == f"{snap}\t{sha}\t0\n"
    marker = json.loads((snap / ".servers" / f"{_SERVER_PID}.json").read_text("utf-8"))
    assert marker.pop("written_at").endswith("+00:00")
    assert marker == {
        "pid": _SERVER_PID,
        "proc_start": _STARTED,
        "mode": "mcp",
        "session_id": "a-session",
    }
    assert sorted(p.name for p in snap.iterdir()) == [
        ".last-launched",
        ".servers",
        ".session-snapshot.json",
        "ivy_lsp",
    ]


def test_server_marker_holds_null_for_what_is_not_known(tmp_path, monkeypatch):
    mod = _module()
    repo = _engine_repo(tmp_path)
    _ps_answers(monkeypatch, None)

    snap = mod.export_snapshot(
        repo, tmp_path / "snaps", kind="engine", server_pid=_SERVER_PID
    )

    marker = json.loads((snap / ".servers" / f"{_SERVER_PID}.json").read_text("utf-8"))
    assert marker.pop("written_at").endswith("+00:00")
    assert marker == {
        "pid": _SERVER_PID,
        "proc_start": None,
        "mode": None,
        "session_id": None,
    }


def test_engine_cli_marker_holds_the_real_start_of_a_live_process(tmp_path):
    session = importlib.import_module("lib.hook_utils.session")
    started = session.process_start_utc(os.getpid())
    if started is None:
        pytest.skip("ps cannot run here, so there is no start time to compare")
    mod = _module()
    repo = _engine_repo(tmp_path)
    snaps = tmp_path / "snaps"

    proc = _engine_cli(repo, snaps, "--server-pid", str(os.getpid()))

    assert proc.returncode == 0, proc.stderr
    snap = Path(proc.stdout.split("\t")[0])
    marker = json.loads((snap / ".servers" / f"{os.getpid()}.json").read_text("utf-8"))
    assert marker["proc_start"] == started
    # This process is that server and it is alive, so its stale snapshot stays.
    now = time.time()
    _age(snap / ".last-launched", 15, now)
    assert mod.prune(snaps, "f" * 40, now) == []
    assert snap.is_dir()


def test_a_server_marker_that_cannot_be_written_is_a_refusal(tmp_path, capsys):
    mod = _module()
    repo = _engine_repo(tmp_path)
    snaps = tmp_path / "snaps"
    snap = mod.export_snapshot(repo, snaps, kind="engine")
    (snap / ".servers").write_text("a file where the directory belongs", "utf-8")

    code = mod.main(
        [
            "--kind",
            "engine",
            "--repo",
            str(repo),
            "--snapshots-dir",
            str(snaps),
            "--server-pid",
            str(_SERVER_PID),
        ]
    )

    assert "server marker" in _refusal(capsys, code)


@pytest.mark.parametrize("error", [RuntimeError, OSError])
def test_a_broken_reader_of_ps_at_a_launch_is_a_refusal_naming_it(
    tmp_path, monkeypatch, capsys, error
):
    """The export stays for the next launch, without the marker it could not fill."""
    mod = _module()
    repo = _engine_repo(tmp_path)
    snaps = tmp_path / "snaps"
    _reader_fails_for(monkeypatch, _SERVER_PID, error)

    code = mod.main(
        [
            "--kind",
            "engine",
            "--repo",
            str(repo),
            "--snapshots-dir",
            str(snaps),
            "--server-pid",
            str(_SERVER_PID),
        ]
    )

    line = _refusal(capsys, code)
    assert f"{error.__name__}: the reader is broken" in line
    assert "server marker" not in line
    snap = snaps / _git(repo, "rev-parse", "HEAD")
    assert (snap / "ivy_lsp" / "__init__.py").is_file()
    assert list((snap / ".servers").iterdir()) == []


@pytest.mark.parametrize("error", [RuntimeError, OSError])
@pytest.mark.parametrize("read", ["own", "marker"])
def test_a_broken_reader_of_ps_in_a_prune_is_a_refusal_naming_it(
    tmp_path, monkeypatch, capsys, read, error
):
    """Either read of a prune: whether ``ps`` answers, then the marker's server."""
    mod = _module()
    repo = _engine_repo(tmp_path)
    snaps = tmp_path / "snaps"
    stale = _stale_snapshot(snaps, "a", time.time(), (_GONE_PID, _STARTED))
    failing_pid = os.getpid() if read == "own" else _GONE_PID
    _reader_fails_for(monkeypatch, failing_pid, error)

    code = mod.main(
        ["--kind", "engine", "--repo", str(repo), "--snapshots-dir", str(snaps)]
    )

    assert f"{error.__name__}: the reader is broken" in _refusal(capsys, code)
    assert (snaps / _git(repo, "rev-parse", "HEAD") / "ivy_lsp").is_dir()
    assert (stale / ".servers" / f"{_GONE_PID}.json").is_file()


@pytest.mark.parametrize("why", ["syntax", "unreadable"])
def test_a_hook_library_that_cannot_be_loaded_costs_no_launch_its_snapshot(
    tmp_path, monkeypatch, capsys, why
):
    """At the marker: the start time is unknown, and nothing is said."""
    mod = _module()
    repo = _engine_repo(tmp_path)
    sha = _git(repo, "rev-parse", "HEAD")
    snaps = tmp_path / "snaps"
    command = ["--kind", "engine", "--repo", str(repo), "--snapshots-dir", str(snaps)]
    _library_cannot_be_loaded(monkeypatch, why)

    code = mod.main([*command, "--server-pid", str(_SERVER_PID)])

    snap = (snaps / sha).resolve()
    assert (code, *capsys.readouterr()) == (0, f"{snap}\t{sha}\t0\n", "")
    marker = json.loads((snap / ".servers" / f"{_SERVER_PID}.json").read_text("utf-8"))
    assert (marker["pid"], marker["proc_start"]) == (_SERVER_PID, None)


@pytest.mark.parametrize("why", ["syntax", "unreadable"])
def test_a_hook_library_that_cannot_be_loaded_keeps_marked_snapshots_in_a_prune(
    tmp_path, monkeypatch, capsys, why
):
    """In a prune: no server can be called dead, and nothing is said."""
    mod = _module()
    repo = _engine_repo(tmp_path)
    sha = _git(repo, "rev-parse", "HEAD")
    snaps = tmp_path / "snaps"
    now = time.time()
    marked = _stale_snapshot(snaps, "a", now, (_GONE_PID, _STARTED))
    unmarked = _stale_snapshot(snaps, "b", now)
    _library_cannot_be_loaded(monkeypatch, why)

    code = mod.main(
        ["--kind", "engine", "--repo", str(repo), "--snapshots-dir", str(snaps)]
    )

    snap = (snaps / sha).resolve()
    assert (code, *capsys.readouterr()) == (0, f"{snap}\t{sha}\t0\n", "")
    assert (marked / ".servers" / f"{_GONE_PID}.json").is_file()
    assert not unmarked.exists()


def test_plugin_kind_refuses_a_server_pid_and_leaves_nothing(tmp_path, capsys):
    mod = _module()
    repo = _plugin_repo(tmp_path)
    snaps = tmp_path / "snaps"

    code = mod.main(
        [
            "--repo",
            str(repo),
            "--snapshots-dir",
            str(snaps),
            "--server-pid",
            str(_SERVER_PID),
        ]
    )

    assert "--server-pid" in _refusal(capsys, code)
    assert not snaps.exists()


def test_prune_keeps_a_stale_snapshot_that_a_live_server_runs_from(
    tmp_path, monkeypatch
):
    mod = _module()
    snaps = tmp_path / "snaps"
    now = time.time()
    _ps_answers(monkeypatch, {_SERVER_PID: _STARTED})
    served = _stale_snapshot(snaps, "a", now, (_SERVER_PID, _STARTED))
    no_recorded_start = _stale_snapshot(snaps, "b", now, (_SERVER_PID, None))
    gone = _stale_snapshot(snaps, "c", now, (_GONE_PID, _STARTED))
    gone_no_recorded_start = _stale_snapshot(snaps, "d", now, (_GONE_PID, None))
    unmarked = _stale_snapshot(snaps, "e", now)

    removed = mod.prune(snaps, "f" * 40, now)

    assert sorted(removed) == sorted([gone, gone_no_recorded_start, unmarked])
    assert (served / ".servers" / f"{_SERVER_PID}.json").is_file()
    assert (no_recorded_start / ".servers" / f"{_SERVER_PID}.json").is_file()
    assert not gone.exists() and not unmarked.exists()
    assert not gone_no_recorded_start.exists()


def test_prune_reads_a_different_recorded_start_as_a_reused_pid(tmp_path, monkeypatch):
    mod = _module()
    snaps = tmp_path / "snaps"
    now = time.time()
    _ps_answers(monkeypatch, {_SERVER_PID: _STARTED_LATER})
    same_process = _stale_snapshot(snaps, "a", now, (_SERVER_PID, _STARTED_LATER))
    reused_pid = _stale_snapshot(snaps, "b", now, (_SERVER_PID, _STARTED))

    removed = mod.prune(snaps, "f" * 40, now)

    assert removed == [reused_pid]
    assert same_process.is_dir()


def test_prune_deletes_dead_markers_only_of_a_stale_snapshot_it_keeps(
    tmp_path, monkeypatch
):
    mod = _module()
    snaps = tmp_path / "snaps"
    now = time.time()
    _ps_answers(monkeypatch, {_SERVER_PID: _STARTED})
    kept = _stale_snapshot(
        snaps, "a", now, (_SERVER_PID, _STARTED), (_GONE_PID, _STARTED)
    )
    (kept / ".servers" / "torn.json").write_text('{"pid": 4', "utf-8")
    malformed = _stale_snapshot(snaps, "b", now)
    (malformed / ".servers").mkdir()
    (malformed / ".servers" / "torn.json").write_text('{"pid": 4', "utf-8")
    (malformed / ".servers" / "text-pid.json").write_text(
        json.dumps({"pid": str(_SERVER_PID), "proc_start": None}), "utf-8"
    )
    (malformed / ".servers" / "list.json").write_text("[]", "utf-8")
    fresh = _stale_snapshot(snaps, "c", now, (_GONE_PID, _STARTED))
    _age(fresh / ".last-launched", 13, now)
    current = _stale_snapshot(snaps, "d", now, (_GONE_PID, _STARTED))

    removed = mod.prune(snaps, current.name, now)

    assert removed == [malformed]
    assert [p.name for p in (kept / ".servers").iterdir()] == [f"{_SERVER_PID}.json"]
    assert (fresh / ".servers" / f"{_GONE_PID}.json").is_file()
    assert (current / ".servers" / f"{_GONE_PID}.json").is_file()


def test_prune_keeps_every_marked_snapshot_when_ps_cannot_answer(tmp_path, monkeypatch):
    mod = _module()
    snaps = tmp_path / "snaps"
    now = time.time()
    _ps_answers(monkeypatch, None)
    marked = [
        _stale_snapshot(snaps, "a", now, (_SERVER_PID, _STARTED)),
        _stale_snapshot(snaps, "b", now, (_GONE_PID, None)),
        _stale_snapshot(snaps, "c", now),
    ]
    (marked[2] / ".servers").mkdir()
    (marked[2] / ".servers" / "torn.json").write_text('{"pid": 4', "utf-8")
    unmarked = _stale_snapshot(snaps, "d", now)

    removed = mod.prune(snaps, "f" * 40, now)

    assert removed == [unmarked]
    for snap in marked:
        assert len(list((snap / ".servers").iterdir())) == 1, snap.name


def test_a_copy_with_no_hook_library_prunes_unmarked_snapshots_only(tmp_path):
    script = tmp_path / "copy" / "scripts" / "session-snapshot.py"
    script.parent.mkdir(parents=True)
    shutil.copy2(SCRIPT, script)
    repo = _plugin_repo(tmp_path)
    sha = _git(repo, "rev-parse", "HEAD")
    snaps = tmp_path / "snaps"
    now = time.time()
    unmarked = _stale_snapshot(snaps, "a", now)
    marked = _stale_snapshot(snaps, "b", now, (_GONE_PID, _STARTED))

    # No PYTHONPATH either: nothing may lend the copy the library it lacks.
    proc = subprocess.run(
        [
            sys.executable,
            str(script),
            "--repo",
            str(repo),
            "--snapshots-dir",
            str(snaps),
        ],
        capture_output=True,
        text=True,
        env={k: v for k, v in _GIT_ENV.items() if k != "PYTHONPATH"},
    )

    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == f"{(snaps / sha).resolve()}\n"
    assert proc.stderr == ""
    assert not unmarked.exists()
    assert (marked / ".servers" / f"{_GONE_PID}.json").is_file()
