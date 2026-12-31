#!/usr/bin/env python3
"""Export the plugin's committed ``HEAD`` so a session never runs a mid-edit tree.

Hook-review ticket 36. A session loads the plugin with ``--plugin-dir``; pointed
at the live tree, every hook invocation runs whatever bytes are on disk at that
instant, including another session's half-finished edit. Every crash observed
so far came from uncommitted edits; no committed tree was ever inconsistent. So
the launcher (``scripts/launch/ivy-claude.sh``) calls this helper, which
exports ``HEAD:plugins/panther-ivy-plugin`` into
``<snapshots-dir>/<sha>/`` once per commit and prints that path. The session
then runs that commit for its whole life: committing is promoting.

The export uses ``git archive``, which reads objects, not the index. That
matters here: the ``~/Documents`` sync sometimes renames the index to
``index 2``, and the export must not depend on it.

A snapshot is pruned once it has not been launched for 14 days, unless it is
the current ``HEAD``'s. A snapshot never contains an uncommitted edit.

The engine kind (``--kind engine``) pins the engine package the same way, for a
server instead of a session. Every Language Server and MCP server imports
``ivy_lsp`` from a working tree that other sessions edit, so at its own start a
launcher has this helper export ``HEAD``'s ``ivy_lsp`` into
``<snapshots-dir>/<sha>/ivy_lsp/`` and puts ``<snapshots-dir>/<sha>`` first on
the search path. Nothing else of the engine repository is exported.

A server can outlive the 14 days a launch marker covers, and pruning the
package under it would break its next import. So the launcher names its server
(``--server-pid``), and the helper leaves ``<sha>/.servers/<pid>.json`` holding
the start time ``ps`` gives that process. A stale snapshot then goes only when
no marker under it names a live server: a pid that is gone, or one whose start
time is no longer the recorded one (the pid was reused), is dead. When ``ps``
cannot run, every snapshot that has a marker is kept.

Usage::

    session-snapshot.py --repo <plugin repo> [--snapshots-dir <dir>]
    session-snapshot.py --kind engine --repo <engine tree> [--snapshots-dir <dir>]
        [--server-pid <int>] [--server-mode <text>] [--session-id <text>]

On success, prints the absolute snapshot path on stdout and exits 0. On
refusal, prints exactly one line on stderr and exits 1. A half-made export is
never left behind; a finished one stays for the next launch, with whatever
server marker was written, when a later step is what failed.

The engine kind's line on stdout has three tab-separated fields instead: that
path, the full commit id, and the number of uncommitted changes under
``ivy_lsp`` in the engine tree, which the server is not running (``unknown``
when ``git status`` fails).

The engine kind refuses a folder that is not the top of its own work tree: git
answers there for another repository, or for the checkout the folder was copied
from, so the commit it names need not be the folder's. The launcher then runs
the folder in place. ``rev-parse`` is the judge, so a symlink to a checkout and
a linked worktree pass; so does a copy of a linked worktree, which git takes for
that worktree.

In both kinds an inherited ``GIT_DIR`` or ``GIT_WORK_TREE``, which can name
another repository, is ignored. Git's other variables are not: an inherited
``GIT_INDEX_FILE`` can make the count wrong, and a ``GIT_COMMON_DIR`` or
``GIT_OBJECT_DIRECTORY`` can hide the repository's own ``HEAD`` commit.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

#: The bundle inside the plugin repo; ``hooks.json`` lives under it.
BUNDLE = "plugins/panther-ivy-plugin"
#: The engine package; the engine kind exports nothing else of its repository.
ENGINE_PACKAGE = "ivy_lsp"
MANIFEST = ".session-snapshot.json"
MARKER = ".last-launched"
#: Where a snapshot keeps one marker per server that runs from it.
SERVERS = ".servers"
TMP_PREFIX = ".tmp-"
KEEP_SECONDS = 14 * 86400
TMP_KEEP_SECONDS = 3600
#: Only directories named like a commit id are ever pruned.
_SHA_NAME = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
#: Bounds the superproject walk; real nesting here is two levels.
_MAX_SUPERPROJECT_DEPTH = 16

PLUGIN = "plugin"
ENGINE = "engine"


class _Kind(NamedTuple):
    """What one kind of snapshot exports, and where its snapshots live."""

    #: The file ``HEAD`` must hold for the repo to be one this kind exports.
    required: str
    #: The ``git archive`` arguments after ``--format=tar``; ``{sha}`` is the commit.
    archive: tuple[str, ...]
    #: The snapshots directory's name under the outermost superproject root.
    snapshots_dirname: str


#: The plugin kind archives the bundle's own tree, so the bundle's files sit at
#: the snapshot's root. The engine kind archives one path of the commit, so the
#: package keeps its directory and the snapshot itself goes on the search path.
_KINDS = {
    PLUGIN: _Kind(
        required=f"{BUNDLE}/hooks/hooks.json",
        archive=("{sha}:" + BUNDLE,),
        snapshots_dirname=".plugin-snapshots",
    ),
    ENGINE: _Kind(
        required=f"{ENGINE_PACKAGE}/__init__.py",
        archive=("{sha}", ENGINE_PACKAGE),
        snapshots_dirname=".engine-snapshots",
    ),
}


class SnapshotError(Exception):
    """A refusal; its message is the one-line reason the launcher reports."""


def _git(
    repo: Path,
    *args: str,
    binary: bool = False,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess:
    """Run ``git -C <repo> <args>`` and return the completed process.

    Git runs in this process's environment without ``GIT_DIR`` and
    ``GIT_WORK_TREE``: an inherited one can name another repository. It starts no file system
    monitor, whose command the repository's own configuration names, and it uses no bare
    repository, which can have come along in a clone with a configuration of its own.

    Args:
        repo: Directory to run git in.
        *args: Git arguments.
        binary: Capture stdout as bytes instead of text.
        env: Variables to add to that environment.

    Returns:
        The completed process; the caller checks ``returncode``, which is git's 128 when
        ``repo`` lies in a bare repository.
    """
    bare = _bare_repository_around(repo)
    if bare is not None:
        said = f"fatal: {bare} is a bare repository, which is not used"
        return subprocess.CompletedProcess(
            ["git", *args], 128, b"" if binary else "", said.encode() if binary else said
        )
    inherited = {
        name: value
        for name, value in os.environ.items()
        if name not in ("GIT_DIR", "GIT_WORK_TREE")
    }
    return subprocess.run(
        [
            "git",
            *("-c", "safe.bareRepository=explicit", "-c", "core.fsmonitor=false"),
            *("-C", str(repo)),
            *args,
        ],
        capture_output=True,
        text=not binary,
        env={**inherited, **(env or {})},
    )


def _bare_repository_around(folder: str | Path) -> str | None:
    """The bare repository that git would find from ``folder``, as it goes up.

    ``hooks/scripts/lib/git_env.py`` has the same function. This script runs without the hooks'
    library, so it has its own (``tests/test_git_reads_take_no_lock.py`` asks both the same).
    """
    place = os.path.realpath(folder)
    while not os.path.lexists(os.path.join(place, ".git")):
        held = {
            name
            for name in ("HEAD", "objects", "refs", "commondir")
            if os.path.lexists(os.path.join(place, name))
        }
        if held >= {"HEAD", "objects", "refs"} or held >= {"HEAD", "commondir"}:
            return place
        above = os.path.dirname(place)
        if above == place:
            return None
        place = above
    return None


def _one_line(text: str | bytes) -> str:
    """Collapse a (possibly multi-line) message into one line."""
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    return " ".join(text.split())


def default_snapshots_dir(repo: str | Path, kind: str = PLUGIN) -> Path:
    """Return ``<outermost superproject root>/.plugin-snapshots``.

    Walks ``git rev-parse --show-superproject-working-tree`` until it prints
    nothing. With no superproject, the repo itself is the root. The engine
    kind's directory is ``.engine-snapshots`` under the same root.

    Args:
        repo: The plugin repo, or the engine tree.
        kind: ``"plugin"`` or ``"engine"``.

    Returns:
        The absolute snapshots directory.
    """
    root = Path(repo).resolve()
    for _ in range(_MAX_SUPERPROJECT_DEPTH):
        proc = _git(root, "rev-parse", "--show-superproject-working-tree")
        parent = proc.stdout.strip() if proc.returncode == 0 else ""
        if not parent:
            break
        root = Path(parent).resolve()
    return root / _KINDS[kind].snapshots_dirname


def uncommitted_count(repo: str | Path) -> int | None:
    """Count the uncommitted changes under ``ivy_lsp`` in the engine tree.

    They are what a server pinned to ``HEAD``'s snapshot is not running. The
    count is the number of lines ``git status --porcelain -- ivy_lsp`` prints,
    so an untracked file under the package counts and a change elsewhere in the
    repository does not. Git runs with ``GIT_OPTIONAL_LOCKS=0``: a status must
    not take the index lock of a tree another session may be committing in.

    Args:
        repo: The engine tree.

    Returns:
        The count, or None when git cannot say.
    """
    try:
        proc = _git(
            Path(repo),
            "status",
            "--porcelain",
            "--",
            ENGINE_PACKAGE,
            env={"GIT_OPTIONAL_LOCKS": "0"},
        )
    except OSError:
        return None
    return len(proc.stdout.splitlines()) if proc.returncode == 0 else None


def _head_sha(repo: Path, kind: str = PLUGIN) -> str:
    """Validate the repo and return its ``HEAD`` commit id.

    Raises:
        SnapshotError: The directory is not a git repo, has no ``HEAD``, or
            ``HEAD`` carries no ``hooks.json`` (for the engine kind, no
            ``ivy_lsp/__init__.py``); for the engine kind also, it is not the
            top of its own work tree.
    """
    if not repo.is_dir():
        raise SnapshotError(f"repo {repo} is not a directory")
    if kind == ENGINE:
        # Asked before ``HEAD``, so a refusal names no other repository's commit.
        # "true" and an empty prefix at the top: no path is compared.
        place = _git(repo, "rev-parse", "--is-inside-work-tree", "--show-prefix")
        if place.returncode == 0 and place.stdout.strip() != "true":
            raise SnapshotError(f"{repo} is not the top of its own git work tree")
    proc = _git(repo, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    if proc.returncode != 0:
        inside = _git(repo, "rev-parse", "--is-inside-work-tree")
        if inside.returncode != 0:
            raise SnapshotError(f"{repo} is not a git repository")
        raise SnapshotError(f"{repo} has no HEAD commit")
    sha = proc.stdout.strip()
    required = _KINDS[kind].required
    probe = _git(repo, "cat-file", "-e", f"{sha}:{required}")
    if probe.returncode != 0:
        raise SnapshotError(f"HEAD {sha[:12]} has no {required}")
    return sha


def _safe_members(archive: tarfile.TarFile) -> list[tarfile.TarInfo]:
    """Return the archive's members, refusing any that could escape the target.

    Raises:
        SnapshotError: A member has an absolute path or a ``..`` component, or
            is a link pointing outside the archive.
    """
    members = []
    for member in archive.getmembers():
        if member.type == tarfile.XGLTYPE or member.name in ("", "."):
            continue
        for name in (member.name, member.linkname if member.issym() else ""):
            if name and (os.path.isabs(name) or ".." in Path(name).parts):
                raise SnapshotError(f"unsafe archive member {member.name!r}")
        if member.islnk():
            raise SnapshotError(f"unexpected hard link {member.name!r}")
        members.append(member)
    return members


def _extract(repo: Path, sha: str, target: Path, kind: str = PLUGIN) -> None:
    """Extract ``<sha>:<BUNDLE>`` from the object store into ``target``.

    For the engine kind, extract the path ``ivy_lsp`` of ``sha`` instead, as
    ``<target>/ivy_lsp``.

    Raises:
        SnapshotError: ``git archive`` or the extraction failed.
    """
    what = [argument.format(sha=sha) for argument in _KINDS[kind].archive]
    proc = _git(repo, "archive", "--format=tar", *what, binary=True)
    if proc.returncode != 0:
        raise SnapshotError(f"git archive failed: {_one_line(proc.stderr)}")
    try:
        with tarfile.open(fileobj=io.BytesIO(proc.stdout), mode="r:") as archive:
            members = _safe_members(archive)
            if hasattr(tarfile, "data_filter"):
                archive.extractall(target, members=members, filter="fully_trusted")
            else:  # pragma: no cover - interpreters without PEP 706
                archive.extractall(target, members=members)
    except (tarfile.TarError, OSError) as exc:
        raise SnapshotError(f"extracting the archive failed: {_one_line(str(exc))}")


def _touch(path: Path) -> None:
    """Create ``path`` or set its mtime to now."""
    path.touch()
    os.utime(path, None)


def _age_reference(path: Path) -> float:
    """Return the launch-marker mtime of a snapshot, or the dir's own mtime."""
    marker = path / MARKER
    try:
        return marker.stat().st_mtime
    except OSError:
        return path.stat().st_mtime


def _process_start(pid: int) -> str | None:
    """Return the start time of ``pid``, as the hook library reads it from ``ps``.

    The reader is ``lib.hook_utils.session.process_start_utc``, reused rather
    than written a second time, so that a marker's start and a later reading of
    it are in one form. It is imported here, when first needed, from the
    ``hooks/scripts`` beside this script (this checkout's, or this snapshot's):
    an export that writes no marker and weighs none stays standard-library-only.

    Args:
        pid: The process to read.

    Returns:
        The start time, or None when ``ps`` cannot say: there is no such
        process, ``ps`` cannot run, or the hook library cannot be loaded (an
        import that fails, a syntax error, a file that cannot be read).

    Raises:
        SnapshotError: The reader raised an ``OSError``. It is renamed because
            the callers handle an ``OSError`` as one of their own files'.
        Exception: Any other error of the library. Like the first, it is not read
            as a dead server: the export fails and names it, and the launcher,
            which has a stand-in for a failed export, still starts.
    """
    hooks = str(Path(__file__).resolve().parent.parent / "hooks" / "scripts")
    if hooks not in sys.path:
        sys.path.insert(0, hooks)
    try:
        from lib.hook_utils.session import (  # pyright: ignore[reportMissingImports]
            process_start_utc,
        )
    except (ImportError, SyntaxError, OSError):
        return None
    try:
        return process_start_utc(pid)
    except OSError as exc:
        raise SnapshotError(
            "reading a process start time failed: "
            f"{type(exc).__name__}: {_one_line(str(exc))}"
        ) from exc


def _write_server_marker(
    snapshot: Path, pid: int, mode: str | None, session_id: str | None
) -> None:
    """Record under ``snapshot`` that the server ``pid`` runs from it.

    Raises:
        OSError: The marker could not be written.
        Exception: The reader of ``ps`` is broken (see ``_process_start``).
    """
    servers = snapshot / SERVERS
    servers.mkdir(exist_ok=True)
    record = {
        "pid": pid,
        "proc_start": _process_start(pid),
        "mode": mode,
        "session_id": session_id,
        "written_at": datetime.now(timezone.utc).isoformat(),
    }
    (servers / f"{pid}.json").write_text(
        json.dumps(record, indent=2) + "\n", encoding="utf-8"
    )


def _markers(snapshot: Path) -> list[Path]:
    """Return a snapshot's server markers; a plugin snapshot has none."""
    try:
        return [p for p in (snapshot / SERVERS).iterdir() if p.suffix == ".json"]
    except FileNotFoundError:
        return []


def _names_live_server(marker: Path) -> bool:
    """Say whether the server a marker names is still the process that wrote it.

    It is when ``ps`` gives the marker's pid the recorded start time, or any
    start time when none was recorded. A pid that is gone, or one with another
    start time (the pid was reused), is dead; so is a marker that cannot be
    read, or whose ``pid`` is not an integer, or whose ``proc_start`` is neither
    text nor null. Call this only once ``ps`` is known to answer.
    """
    try:
        record = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(record, dict):
        return False
    pid, recorded = record.get("pid"), record.get("proc_start")
    if type(pid) is not int or not (recorded is None or isinstance(recorded, str)):
        return False
    live = _process_start(pid)
    return live is not None and recorded in (None, live)


def _live_markers(markers: list[Path]) -> list[Path]:
    """Return the markers that name a live server, deleting the dead ones.

    Deleting is best effort: a dead marker that stays is read again next time.
    """
    live = []
    for marker in markers:
        if _names_live_server(marker):
            live.append(marker)
            continue
        try:
            marker.unlink()
        except OSError:
            pass
    return live


def prune(snapshots_dir: str | Path, keep_sha: str, now: float) -> list[Path]:
    """Remove stale snapshots and abandoned temporary exports.

    A snapshot directory (named like a commit id) goes once its launch marker,
    or its own mtime if the marker is missing, is older than 14 days, unless it
    is ``keep_sha``. A ``.tmp-*`` directory goes once older than one hour.
    A file system error is ignored, and so is a hook library that cannot be
    loaded; a broken reader of ``ps`` is not, and fails the export that asked for
    the prune.

    A stale snapshot that holds server markers stays while one of them names a
    live server, and loses its dead markers. Markers are weighed for a stale
    snapshot only, and only if ``ps`` gives this very process a start time: when
    it does not, ``ps`` cannot tell a dead server from a live one, so every
    snapshot that has a marker stays and no marker is deleted.

    Args:
        snapshots_dir: The snapshots directory.
        keep_sha: The current ``HEAD``'s commit id; its snapshot is never removed.
        now: The current time, as seconds since the epoch.

    Returns:
        The directories removed.

    Raises:
        Exception: The reader of ``ps`` is broken (see ``_process_start``).
    """
    removed: list[Path] = []
    try:
        entries = list(Path(snapshots_dir).iterdir())
    except OSError:
        return removed
    # Whether ``ps`` answers; read once, at the first stale snapshot with a marker.
    ps_answers: bool | None = None
    for entry in entries:
        try:
            if not entry.is_dir() or entry.is_symlink():
                continue
            if entry.name.startswith(TMP_PREFIX):
                stale = now - entry.stat().st_mtime > TMP_KEEP_SECONDS
            elif _SHA_NAME.match(entry.name) and entry.name != keep_sha:
                stale = now - _age_reference(entry) > KEEP_SECONDS
                markers = _markers(entry) if stale else []
                if markers:
                    if ps_answers is None:
                        ps_answers = _process_start(os.getpid()) is not None
                    stale = ps_answers and not _live_markers(markers)
            else:
                continue
            if stale:
                shutil.rmtree(entry)
                removed.append(entry)
        except OSError:
            continue
    return removed


def export_snapshot(
    repo: str | Path,
    snapshots_dir: str | Path,
    now: float | None = None,
    *,
    kind: str = PLUGIN,
    server_pid: int | None = None,
    server_mode: str | None = None,
    session_id: str | None = None,
) -> Path:
    """Export ``HEAD``'s plugin bundle once, mark it launched, and prune.

    With ``kind="engine"`` the export is ``HEAD``'s ``ivy_lsp`` package instead,
    and ``server_pid`` names the server that will run from it: its marker is
    written before the prune, so a launch that cannot leave one prunes nothing.

    Args:
        repo: The plugin repo, or the engine tree.
        snapshots_dir: Where snapshots live.
        now: The time used for pruning, as seconds since the epoch; defaults
            to the current time.
        kind: ``"plugin"`` or ``"engine"``.
        server_pid: The server that runs from the snapshot; engine kind only.
        server_mode: That server's mode, recorded in its marker.
        session_id: That server's session, recorded in its marker.

    Returns:
        The absolute path of ``HEAD``'s snapshot.

    Raises:
        SnapshotError: The repo, its ``HEAD``, the export or a marker was
            refused. No temporary directory is left behind.
        Exception: The reader of ``ps`` is broken (see ``_process_start``). The
            finished export stays, and so does a server marker already written.
    """
    if server_pid is not None and kind != ENGINE:
        raise SnapshotError("a server marker (--server-pid) needs --kind engine")
    repo_path = Path(repo).resolve()
    sha = _head_sha(repo_path, kind)
    root = Path(snapshots_dir).resolve()
    final = root / sha

    if not final.is_dir():
        root.mkdir(parents=True, exist_ok=True)
        tmp = root / f"{TMP_PREFIX}{sha}-{os.getpid()}"
        try:
            tmp.mkdir()
            _extract(repo_path, sha, tmp, kind)
            manifest = {
                "sha": sha,
                "source_repo": str(repo_path),
                "exported_at": datetime.now(timezone.utc).isoformat(),
            }
            (tmp / MANIFEST).write_text(
                json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
            )
            try:
                os.rename(tmp, final)
            except OSError:
                if not final.is_dir():
                    raise
                # A concurrent launch won the race; use its snapshot.
                shutil.rmtree(tmp, ignore_errors=True)
        except SnapshotError:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        except OSError as exc:
            shutil.rmtree(tmp, ignore_errors=True)
            raise SnapshotError(f"writing the snapshot failed: {_one_line(str(exc))}")

    try:
        _touch(final / MARKER)
    except OSError as exc:
        raise SnapshotError(f"touching the launch marker failed: {exc}")
    if server_pid is not None:
        try:
            _write_server_marker(final, server_pid, server_mode, session_id)
        except OSError as exc:
            raise SnapshotError(
                f"writing the server marker failed: {_one_line(str(exc))}"
            )
    prune(root, sha, time.time() if now is None else now)
    return final


def main(argv: list[str] | None = None) -> int:
    """Run the CLI.

    Args:
        argv: Arguments, excluding the program name; defaults to ``sys.argv``.

    Returns:
        0 on success (the snapshot path is on stdout; for the engine kind, the
        path, the commit id and the uncommitted count), 1 on refusal (one line
        on stderr).
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--kind",
        choices=sorted(_KINDS),
        default=PLUGIN,
        help="what to export: the plugin bundle (default) or the engine package",
    )
    parser.add_argument(
        "--repo", required=True, help="the plugin repo, or the engine tree"
    )
    parser.add_argument(
        "--snapshots-dir",
        help="default: <outermost superproject root>/.plugin-snapshots"
        " (.engine-snapshots for the engine kind)",
    )
    parser.add_argument(
        "--server-pid",
        type=int,
        help="engine kind: the server that will run from the snapshot;"
        " a marker under the snapshot's .servers/ keeps it from the prune",
    )
    parser.add_argument(
        "--server-mode", help="engine kind: that server's mode, for its marker"
    )
    parser.add_argument(
        "--session-id", help="engine kind: that server's session, for its marker"
    )
    args = parser.parse_args(argv)
    try:
        repo = Path(args.repo)
        _head_sha(repo.resolve(), args.kind)
        snaps = args.snapshots_dir or default_snapshots_dir(repo, args.kind)
        path = export_snapshot(
            repo,
            snaps,
            kind=args.kind,
            server_pid=args.server_pid,
            server_mode=args.server_mode,
            session_id=args.session_id,
        )
        line = str(path)
        if args.kind == ENGINE:
            count = uncommitted_count(repo)
            line += f"\t{path.name}\t{'unknown' if count is None else count}"
    except SnapshotError as exc:
        print(f"session-snapshot: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - the launcher needs one line
        print(
            f"session-snapshot: {type(exc).__name__}: {_one_line(str(exc))}",
            file=sys.stderr,
        )
        return 1
    print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
