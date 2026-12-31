#!/usr/bin/env python3
"""SessionStart hook: detect Ivy workspace and inject context for Claude.

Replaces ``detect-ivy-workspace.sh``. Subsumes the bash predecessor's
behavior:

  * Detect the workspace by the launcher's rule: an ``IVY_WORKSPACE_ROOT``
    override, else a PANTHER project root (holding ``protocol-testing/``,
    found as ``scripts/workspace-common.sh::find_panther_ivy`` finds it), else
    a ``.ivyworkspace`` root, typed standalone, else the cwd (Statusline Repair
    ticket 41).
  * Resolve a Claude session id from stdin payload + env vars and stamp
    it with a date prefix for chronological sorting.
  * Write workspace + log + session env vars to ``CLAUDE_ENV_FILE`` for
    consumption by later Bash *tool* commands -- Claude Code sources that
    file before Bash tool invocations only, never before hook
    subprocesses, so no downstream hook can read these vars from its own
    environment; they call ``lib.workspace_root.launcher_workspace_root()``
    in-process instead. Emit a stderr diagnostic when ``CLAUDE_ENV_FILE``
    itself is unset, so a later reader can tell "not exported" from
    "exported but not sourced".
  * Before appending, read back the ``IVY_WORKSPACE_ROOT`` lines earlier
    launches of this session left in that file (Claude Code keeps it across a
    session's launches). A session keeps one Session folder per workspace root
    and a launch reads nothing kept under another, so when an earlier line
    names another root the card lists it and says so, naming the
    ``claude --worktree <name> --resume <id>`` route for a worktree root, and
    the user's line carries a short clause. Not when this launch found no
    workspace root, nor for an existing directory with no workspace marker of
    its own (such a launch wrote its working directory).
  * Persist a per-workspace session-id file under ``/tmp`` so MCP server
    launchers can recover it via the workspace path hash.
  * Sweep what other sessions left behind. Session folders, under
    ``$IVY_OBSERVABILITY_DIR/sessions`` (else the detected root's
    ``.observability/sessions``), go whole and only while they exceed the
    folder cap together: the least recently written first, never the
    calling session's own, never one written in the last day, never one
    the ``by-start/`` index does not list. Each removal leaves a row in
    ``removals.jsonl`` beside them. A statusline per-session directory of
    the cache goes with its session's Session folder, or after a day when
    the root stamped in its file holds none.
    Reported on the status line as ``[ivy-cleanup]``.
  * Report MCP server status from the MCP log, read through
    ``lib/server_evidence.py`` like every other reader of it (hook-to-tool
    contract ticket 22).
  * Report this session's workspace selection: its own choice, kept in its
    Session folder, else the starting workspace.
  * Seed this session's statusline file with its selection and, when its
    server is on its way, a provisional ``mcp``.
  * Emit a single SessionStart envelope with a slim ``systemMessage`` and
    a verbose ``additionalContext`` describing the detected workspace.
  * Append a workflow-state card to that ``additionalContext``: active
    workflow and phase (session-scoped per ``journaling-internals.md``
    §4.3), last verify status with its own timestamp, the open
    counterexample count, and two freshness verdicts -- whether
    ``.ivy-index/`` still describes the tree, and whether the last recorded
    tool result is still about the bytes on disk (``lib/freshness.py``).

The card exists because this hook is one of only **two** plugin
registrations whose injection survives a compaction. Measured on the wire
2026-09-11: of the seven that fire on ``SessionStart`` source ``compact``,
only this one and ``prompt/using-plugin.py`` reach the model at all; the
other five emit ``systemMessage``, which never does. What was missing was
not a pointer -- the re-injected primer is delivered-and-ignored (wayfinder
map ``what-actually-fires`` ticket 02) -- but *state*, which is what the
card carries and all it carries. See :func:`_workflow_state_card`.

Detection is ``workspace_root.launcher_workspace_root``, the launcher's rule,
which every other hook takes its root from too; until Statusline Repair
ticket 41 it was the marker resolver plus a standalone heuristic. It used to
delegate first to ``ivy_lsp.core.workspace.context.WorkspaceContext``; on
the real repo that import-and-detect cost 7.6 s of this hook's 10 s
``timeout`` (ivy_lsp loads every protocol's requirement-graph pickle before
answering), so the hook was killed at every session start and no banner,
env-file export or session-id file was ever produced -- and when it did
finish, ivy_lsp classified the PANTHER layout as ``fallback`` and the banner
read "No Ivy project detected". Observed 2026-09-07. The runtime tripwire
``bdf60cb`` added (a ``push_warning`` when the delegated detection and the
resolver disagreed) went with the delegation in ``a0bbbf8``: with one
detector there is nothing left to disagree.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import sys
import time
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib import server_evidence  # noqa: E402
from lib.hook_utils import (  # noqa: E402
    emit_hook_output,
    launcher_workspace_root,
    push_warning,
    read_stdin,
    SessionSelection,
    resolve_session_id,
    run_hook_main,
    session_selection,
    workspace_sessions_root,
)
from lib.hook_utils.session import (  # noqa: E402
    payload_session_id,
    runtime_dir,
    workspace_hash,
)
from lib.plugin_option import option_env, parse_number  # noqa: E402
from lib.plugin_snapshot import snapshot_identity  # noqa: E402
from lib.private_files import (  # noqa: E402
    close_to_owner,
    make_private_folder,
    no_link_opener,
    replace_file,
)
from lib.side_state import newest_mtime, rotate_log, sessions_root  # noqa: E402
from lib.workspace_root import ENV_DETECTED, load_ivyworkspace, root_named_by_user  # noqa: E402
from lib.freshness import (  # noqa: E402
    ABSENT,
    FRESH,
    count_ivy_files,
    index_freshness,
    latest_fingerprint,
    result_freshness,
)
from lib.project_md_state import (  # noqa: E402
    load_project_md,
    resolve_project_md_path,
    resolve_protocol_dir,
)
from lib.statusline_cache import (  # noqa: E402
    PROVISIONAL,
    Statusline,
    WriteOutcome,
    workspace_root_for,
)
from lib.statusline_cache.paths import (  # noqa: E402
    _SESSIONS_DIR,
    _cache_root,
    _workspace_digest,
)
from lib.workflow_state import (  # noqa: E402
    active_workflow_path,
    get_active_workflow,
    validate_active_workflow,
)


# ---------------------------------------------------------------------------
# Workspace detection (the launcher's rule: override, PANTHER root, marker, cwd)
# ---------------------------------------------------------------------------


def _detect_via_hook_utils(cwd: Path) -> tuple[str, str]:
    """The workspace detection: the launcher's rule, so the card and the launcher name one root.

    The root is :func:`lib.workspace_root.launcher_workspace_root`'s, the one
    every other hook takes, and ``scripts/workspace-common.sh::detect_ivy_workspace``
    asks the same function (``tests/test_workspace_detection.py`` pins the two on
    the same layouts). It is typed as the launchers type an ``IVY_WORKSPACE_ROOT``
    they are handed:

    1. a root holding ``protocol-testing/`` -> ``"panther"``;
    2. any other root -> ``"standalone"``: a ``.ivyworkspace`` root, or an
       override, which is taken verbatim;
    3. no root -> the cwd, ``"fallback"``.

    Until 41, step 2 was a walk adopting the first directory, up to eight
    ancestors up, with three or more ``.ivy`` files within depth 2. Under a
    temp root it adopted the temp root, and inside ``protocol-testing/<p>/``,
    where the resolver returns the protocol's marker, it reported ``<p>`` as
    ``standalone`` while the launcher said ``panther_ivy``.

    This is the only detector. It called itself the "Fallback detection" until
    2026-09-22 (hook-review ticket 21), a name left over from when it ran only
    after the ivy_lsp delegation removed in ``a0bbbf8``. The ``"fallback"`` it
    can return is a project *type* (no PANTHER root, no marker), unrelated to
    that old name.
    """
    root = launcher_workspace_root(cwd)
    if root is None:
        return str(cwd.resolve()), "fallback"
    if (root / "protocol-testing").is_dir():
        return str(root), "panther"
    return str(root), "standalone"


# ---------------------------------------------------------------------------
# Session id + observability cleanup
# ---------------------------------------------------------------------------


def _bare_session_id(hook_input: dict[str, Any]) -> str:
    """The session's id as every consumer compares it, or ``""`` when unresolved.

    Journal map ticket 11, ruling 5 (landed by 19): the id is bare everywhere.
    Until 2026-09-22 this hook published a ``%Y-%m-%dT%H%M-<id>`` form to the
    env file and the session files, so the LSP launcher, which reads the file,
    registered a stamped id no hook payload, flag stamp, journal envelope or
    side-state key ever equalled. The stamp survives only as the
    ``by-start/`` listing aid (:func:`_index_session_dir`).
    """
    base = resolve_session_id(hook_input)
    if not base or base == "unknown":
        return ""
    return base


#: The chronological index ticket 19 adds beside the session directories
#: (``sessions/by-start/<stamp>-<id>`` -> ``../<id>``). Never a session
#: directory itself; its links to a swept directory are removed with it. The plugin makes
#: it as a folder, so one that is a link, as a repository can bring it, is no index.
_BY_START = "by-start"



def _own_session_names(hook_input: dict[str, Any]) -> tuple[str | None, set[str]]:
    """The payload's bare session id and every directory name it may own.

    The hooks name their directory by the bare id; the launcher names the
    engine's by the date-stamped ``IVY_SESSION_ID`` (``<stamp>-<bare>``),
    which a resumed session also carries in its environment.

    Returns:
        ``(bare, names)``; ``(None, set())`` when the payload names no session.
    """
    bare = payload_session_id(hook_input)
    if not bare:
        return None, set()
    names = {bare}
    stamped = os.environ.get("IVY_SESSION_ID", "").strip()
    if stamped:
        names.add(stamped)
    return bare, names


def _observability_sessions_root(workspace_root: Path) -> Path:
    """Where the session directories live: the same precedence as ``resolve_log_dir``.

    ``$IVY_OBSERVABILITY_DIR/sessions`` when set, else the detected root's
    ``.observability/sessions``. The tempdir is the answer only when a link that
    the repository holds leads that folder out of the workspace; for a session
    with no workspace it is the sandbox's, and the sandbox reaps it.
    """
    explicit = os.environ.get("IVY_OBSERVABILITY_DIR", "").strip()
    if explicit:
        return Path(explicit) / "sessions"
    return workspace_sessions_root(workspace_root)


#: A Session folder written this recently is never removed, whatever the total.
_FLOOR_S = 24 * 3600

#: The folder cap: a plugin option and its variable, in decimal gigabytes. The
#: three numbers are literals so that a test can hold them equal to the
#: manifest's ``default``, ``min`` and ``max``.
_CAP_OPTION = "session_folders_cap_gb"
_CAP_VARIABLE = "IVY_SESSION_FOLDERS_CAP_GB"
_CAP_DEFAULT_GB = 10
_CAP_MIN_GB = 1
_CAP_MAX_GB = 1000
_GB = 1_000_000_000

#: The removal record: beside the Session folders and in none of them, because
#: it belongs to no session. Bounded like the other append records.
_REMOVALS = "removals.jsonl"
_REMOVALS_MAX_BYTES = 5 * 1024 * 1024
_REMOVALS_BACKUPS = 5

#: A session's Question record and its rotated generations.
_QUESTIONS_GLOB = "questions.jsonl*"


class FolderSweep(NamedTuple):
    """What the Session-folder pass did under one root.

    Attributes:
        swept: False when the pass did not run: the payload named no session,
            or the root it would read is not where this session's records land.
        cap_bytes: The folder cap in force.
        cap_source: The name that set the cap; empty when the default stands.
        total_before: Bytes in every Session folder under the root, before.
        total_after: The same after the removals.
        removed: ``(name, bytes)`` of each folder removed, oldest first.
        unrecorded: ``(name, error)`` of each removal whose row was not written.
        stuck: Names of the folders the pass tried to remove and could not.
        left: Folders still under the root while it stays over the cap; 0 when
            the total is at or under it.
        record_path: The removal record; ``None`` when the pass did not run.
    """

    swept: bool = False
    cap_bytes: int = 0
    cap_source: str = ""
    total_before: int = 0
    total_after: int = 0
    removed: tuple[tuple[str, int], ...] = ()
    unrecorded: tuple[tuple[str, str], ...] = ()
    stuck: tuple[str, ...] = ()
    left: int = 0
    record_path: Path | None = None


class ResidueSweep(NamedTuple):
    """The session-start sweep's three families, in the order it runs them."""

    folders: FolderSweep
    statusline: list[str]
    dead_caches: list[str]


def _decimal_size(size: float) -> str:
    """A byte count in decimal units, the unit the folder cap is set in."""
    if size >= _GB:
        return f"{size / _GB:.2f} GB"
    if size >= 1_000_000:
        return f"{size / 1_000_000:.1f} MB"
    if size >= 1_000:
        return f"{size / 1_000:.0f} kB"
    return f"{size:.0f} B"


def _folder_cap(environ: Mapping[str, str]) -> tuple[int, str]:
    """The folder cap in bytes, and the name that set it.

    The variable decides before the stored option, and the option before the
    default. A positive number outside the declared range moves to the nearest
    bound. Zero, a negative and a non-number are no opinion, so the next name
    decides. Both are said as warnings, because the cap in force is then not
    the one somebody wrote. An unset or blank value is silent.

    Args:
        environ: The environment to read.

    Returns:
        ``(bytes, source)``. ``source`` is the variable's name, or a phrase
        naming the option by the key the user set it under, or empty when the
        default stands.
    """
    names = (
        (_CAP_VARIABLE, _CAP_VARIABLE),
        (option_env(_CAP_OPTION), f"the plugin option {_CAP_OPTION}"),
    )
    gigabytes: float = _CAP_DEFAULT_GB
    source = ""
    passed_over: list[str] = []
    for name, label in names:
        raw = environ.get(name)
        if raw is None or not raw.strip():
            continue
        value = parse_number(raw)
        if value is None or value <= 0:
            shown = repr(raw) if value is None else raw.strip()
            passed_over.append(f"{label}={shown}")
            continue
        if value < _CAP_MIN_GB or value > _CAP_MAX_GB:
            below = value < _CAP_MIN_GB
            bound = _CAP_MIN_GB if below else _CAP_MAX_GB
            push_warning(
                f"[ivy-cleanup] {label}={raw.strip()} is {'below' if below else 'above'} "
                f"{bound}: the folder cap is {bound} GB"
            )
            value = bound
        gigabytes, source = value, label
        break
    used = "the stored option" if source else "the default"
    for said in passed_over:
        push_warning(
            f"[ivy-cleanup] {said} is not a folder cap: using {used}, {gigabytes:g} GB"
        )
    return int(gigabytes * _GB), source


def _measure_folder(folder: Path) -> tuple[int, float]:
    """A Session folder's size and the time it was last written.

    Both are read over the whole tree in one walk. The size is the sum of its
    files' sizes, links not followed. The time is the newest entry anywhere in
    the tree: a write inside a subdirectory changes neither the folder nor its
    direct entries, so a shallower reading calls a busy folder idle.

    Args:
        folder: The Session folder.

    Returns:
        ``(bytes, mtime of the newest entry)``.

    Raises:
        OSError: When the folder itself cannot be read.
    """
    newest = folder.lstat().st_mtime
    size = 0
    for parent, dirs, files in os.walk(folder):
        for name in (*dirs, *files):
            try:
                entry = os.lstat(os.path.join(parent, name))
            except OSError:
                continue
            newest = max(newest, entry.st_mtime)
            if stat.S_ISREG(entry.st_mode):
                size += entry.st_size
    return size, newest


def _indexed_folders(index: Path) -> set[str]:
    """The folder names the ``by-start/`` index lists, read from its links' targets."""
    names: set[str] = set()
    if index.is_symlink():
        return names
    try:
        links = list(index.iterdir())
    except OSError:
        return names
    for link in links:
        try:
            names.add(Path(os.readlink(link)).name)
        except OSError:
            continue
    return names


def _unlink_dangling_links(index: Path) -> None:
    """Unlink every link of the index whose folder is gone."""
    if index.is_symlink():
        return
    try:
        links = list(index.iterdir())
    except OSError:
        return
    for link in links:
        if link.is_symlink() and not link.exists():
            try:
                link.unlink()
            except OSError:
                continue


def _question_rows(folder: Path) -> int:
    """The rows of a folder's Question record, its rotated generations included."""
    rows = 0
    for path in folder.glob(_QUESTIONS_GLOB):
        try:
            with open(path, "rb") as handle:
                rows += sum(1 for _ in handle)
        except OSError:
            continue
    return rows


def _record_removal(record: Path, row: dict[str, Any]) -> str | None:
    """Append one row to the removal record, which is not written through a link.

    Returns:
        ``None`` when the row was written, else the error's text. The caller
        has already removed the folder: a record that cannot be written, most
        likely on a full disk, must not switch the cap off.
    """
    try:
        rotate_log(record, max_bytes=_REMOVALS_MAX_BYTES, backups=_REMOVALS_BACKUPS)
        with open(record, "a", encoding="utf-8", opener=no_link_opener) as handle:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    except OSError as exc:
        return str(exc)
    return None


def _sweep_session_folders(
    root: Path, *, bare: str, own: set[str], cap_bytes: int, cap_source: str = ""
) -> FolderSweep:
    """Remove whole Session folders under ``root`` while they exceed the folder cap.

    Every real directory under the root except the ``by-start/`` index is a
    Session folder and counts toward the total, the ones this pass may not
    remove included. Over the cap the least recently written goes first, and
    removal stops once the total is at or under the cap. Three kinds are never
    removed: the calling session's own (a name in ``own``, or ending in
    ``-<bare>``), one written in the last day, and one the index does not
    list, since only a session start writes a link. Each removal appends a row
    to the removal record. Afterwards every dangling link of the index is
    unlinked, so the index never points at a folder this pass removed.

    A folder the index lists is also closed to other users, whatever the total:
    folders were once made readable by everyone. One the index does not list
    keeps its mode, since a root the user named may hold a folder of another kind.

    Args:
        root: The directory that holds the Session folders.
        bare: The calling session's id.
        own: Every folder name the calling session may own.
        cap_bytes: The folder cap.
        cap_source: The name that set the cap, carried into the result.

    Returns:
        What the pass sized and removed.
    """
    record = root / _REMOVALS
    result = FolderSweep(
        swept=True, cap_bytes=cap_bytes, cap_source=cap_source, record_path=record
    )
    try:
        children = sorted(root.iterdir())
    except OSError:
        return result
    folders: list[tuple[float, str, Path, int]] = []
    for child in children:
        if child.name == _BY_START or child.is_symlink() or not child.is_dir():
            continue
        try:
            size, newest = _measure_folder(child)
        except OSError:
            continue
        folders.append((newest, child.name, child, size))
    total_before = total = sum(size for *_, size in folders)
    indexed = _indexed_folders(root / _BY_START)
    for _, name, folder, _ in folders:
        if name in indexed:
            try:
                close_to_owner(folder)
            except OSError:
                continue
    floor = time.time() - _FLOOR_S
    removed: list[tuple[str, int]] = []
    unrecorded: list[tuple[str, str]] = []
    stuck: list[str] = []
    for newest, name, folder, size in sorted(folders):
        if total <= cap_bytes:
            break
        if name in own or name.endswith(f"-{bare}"):
            continue
        if newest >= floor or name not in indexed:
            continue
        question_rows = _question_rows(folder)
        shutil.rmtree(folder, ignore_errors=True)
        if folder.exists():
            # A folder goes whole or stays whole: one that could not be removed
            # whole is not a removal, and the next session's pass tries again.
            stuck.append(name)
            push_warning(f"[ivy-cleanup] could not remove {name}")
            continue
        total -= size
        removed.append((name, size))
        error = _record_removal(
            record,
            {
                "ts": datetime.now(timezone.utc).isoformat(),
                "session_id": name,
                "bytes": size,
                "question_rows": question_rows,
                "removed_by": bare,
                "newest_entry": datetime.fromtimestamp(newest, timezone.utc).isoformat(),
                "cap_bytes": cap_bytes,
                "total_before": total_before,
            },
        )
        if error is not None:
            unrecorded.append((name, error))
    _unlink_dangling_links(root / _BY_START)
    return result._replace(
        total_before=total_before,
        total_after=total,
        removed=tuple(removed),
        unrecorded=tuple(unrecorded),
        stuck=tuple(stuck),
        left=len(folders) - len(removed) if total > cap_bytes else 0,
    )


def _records_land_under(sessions: Path) -> bool:
    """Whether this session's own records are written under ``sessions``."""
    try:
        return sessions_root().resolve() == sessions.resolve()
    except OSError:
        return False


def _holds_a_session_folder(sessions: Path) -> bool:
    """Whether ``sessions`` holds at least one Session folder."""
    try:
        return any(
            child.name != _BY_START and not child.is_symlink() and child.is_dir()
            for child in sessions.iterdir()
        )
    except OSError:
        return False


def _cleanup_clause(sweep: ResidueSweep) -> str:
    """The sweep's clause for the session-start line.

    A sweep that removed nothing and left the root at or under the cap is the
    ordinary case and earns no clause. Sizes are in decimal units, the cap's
    own. The ids of the removed folders are in the removal record, not here,
    except a folder removed without a row, which only this line can name.

    Args:
        sweep: What the three passes did.

    Returns:
        The ``[ivy-cleanup]`` clause, or the empty string.
    """
    folders, statusline, dead_caches = sweep
    over = folders.swept and folders.total_after > folders.cap_bytes
    if not (folders.removed or over or statusline or dead_caches):
        return ""
    clause = "[ivy-cleanup] "
    if folders.removed or over:
        cap = f"folder cap {folders.cap_bytes / _GB:g} GB"
        if folders.cap_source:
            cap += f" ({folders.cap_source})"
        clause += f"Session folders {_decimal_size(folders.total_before)}, {cap}: "
    clause += f"swept {len(folders.removed)} Session folder(s)"
    if folders.removed:
        clause += f" ({_decimal_size(sum(size for _, size in folders.removed))})"
    if statusline or dead_caches:
        clause += f", {len(statusline)} statusline session dir(s)"
    if dead_caches:
        clause += f", {len(dead_caches)} dead workspace cache(s)"
    if over:
        clause += (
            f"; still over the cap: the {folders.left} left are this session's own, "
            "were written in the last 24 hours, or have no by-start link"
        )
    recorded = len(folders.removed) - len(folders.unrecorded)
    if recorded:
        clause += f"; recorded {recorded} removal(s) to {folders.record_path}"
    if folders.unrecorded:
        names = ", ".join(name for name, _ in folders.unrecorded)
        clause += (
            f"; {len(folders.unrecorded)} removal(s) not recorded "
            f"({folders.unrecorded[0][1]}): {names}"
        )
    return clause


def _stamp(path: Path) -> str | None:
    """The Workspace root a statusline cache file is stamped with, if any.

    A file that does not parse, is not an object or carries no stamp has none:
    it is no evidence about its root.
    """
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    root = data.get("root") if isinstance(data, dict) else None
    return root if isinstance(root, str) and root else None


def _recorded_roots(workspace_dir: Path) -> list[str]:
    """The Workspace roots a cache directory's files are stamped with.

    Every partition file (``<group>/statusline.json``), every overlay
    (``<group>/sessions/<id>/overlay.json``) and every session file
    (``sessions/<id>/session.json``, Statusline Repair ticket 19) is read for
    its top-level ``root``, which the cache library stamps on every write
    (Statusline Repair ticket 09 Q3, landed by 18). Until 18 this read
    ``workspace.root`` from ``default/statusline.json`` alone -- a section only
    this hook wrote -- so a directory another writer made could never be
    judged; that section is no longer consulted.

    Returns:
        The recorded roots, one per stamped file. A file that does not parse,
        is not an object, or carries no stamp adds nothing: no evidence,
        never "dead".
    """
    files = [
        *workspace_dir.glob("*/statusline.json"),
        *workspace_dir.glob("*/sessions/*/overlay.json"),
        *workspace_dir.glob(f"{_SESSIONS_DIR}/*/session.json"),
    ]
    roots: list[str] = []
    for path in files:
        root = _stamp(path)
        if root is not None:
            roots.append(root)
    return roots


def _sweep_dead_workspace_caches(cache: Path, own: set[str]) -> list[str]:
    """Remove cache directories whose recorded workspace root no longer exists.

    Hook-review ticket 39 (R7 of ticket 19), re-keyed by Statusline Repair
    ticket 18: a ``<cache>/<hash>/`` directory is a dead workspace's when at
    least one of its files is stamped with a root, every stamped root is gone,
    and every stamped root hashes to the directory's name -- ticket 19 counted
    24 dead directories, most of them probe or scratch roots. A directory with
    no stamped file, or one whose stamp names another directory, is kept:
    absence of evidence is not a dead root, and a stamp that does not key this
    directory says nothing about it. The caller's own digests are never
    removed, whatever their files say.

    Args:
        cache: The statusline cache root.
        own: The digests of the calling session's Workspace roots.

    Returns:
        The removed directory names.
    """
    removed: list[str] = []
    try:
        candidates = [d for d in sorted(cache.iterdir()) if d.is_dir()]
    except OSError:
        return removed
    for workspace_dir in candidates:
        if workspace_dir.name in own:
            continue
        roots = _recorded_roots(workspace_dir)
        if not roots:
            continue
        if any(_workspace_digest(root) != workspace_dir.name for root in roots):
            continue
        if any(Path(root).exists() for root in roots):
            continue
        try:
            shutil.rmtree(workspace_dir)
        except OSError:
            continue
        removed.append(workspace_dir.name)
    return removed


#: A statusline per-session directory whose session has no Session folder goes
#: once its newest entry is this old.
_FOLDERLESS_AGE_S = 24 * 3600


def _sweep_statusline_dirs(
    cache: Path, *, bare: str, own: set[str], here: set[str], removed_here: set[str]
) -> list[str]:
    """Remove the statusline per-session directories whose Session folder is gone.

    A directory lasts as long as its session's Session folder, and is judged
    against the folders of the root stamped in its own file. One session's
    start walks every workspace's cache and reads only its own root's folders,
    so judging by the caller's root would let a session in one workspace clear
    another's directories after a single quiet day. For the calling session's
    own root the folders are looked up where this session writes its records,
    which honours ``IVY_OBSERVABILITY_DIR``; for any other root, under that
    root's ``.observability/sessions``.

    A directory goes in the pass that removed its folder, or once its newest
    entry is a day old when its root holds no folder for its session. One with
    no stamp names no root to look under, so it goes by the day alone. The
    calling session's own directories are never removed.

    Args:
        cache: The statusline cache root.
        bare: The calling session's id.
        own: Every directory name the calling session may own.
        here: The Workspace roots a file of the calling session is stamped with.
        removed_here: The folders the Session-folder pass removed in this run.

    Returns:
        The names removed, in the order the cache lists them.
    """
    # A workspace's own ``sessions/`` holds the session files and is not a
    # group; every other directory of a workspace is a group, whose overlays
    # are under its own ``sessions/``.
    try:
        parents = [
            entry if entry.name == _SESSIONS_DIR else entry / "sessions"
            for workspace in sorted(cache.iterdir())
            if workspace.is_dir()
            for entry in sorted(workspace.iterdir())
            if entry.is_dir()
        ]
    except OSError:
        return []
    landing = sessions_root()
    floor = time.time() - _FOLDERLESS_AGE_S
    removed: list[str] = []
    for parent in parents:
        try:
            children = sorted(parent.iterdir())
        except OSError:
            continue
        for child in children:
            if child.is_symlink() or not child.is_dir():
                continue
            if child.name in own or child.name.endswith(f"-{bare}"):
                continue
            stamp = _stamp(child / "session.json") or _stamp(child / "overlay.json")
            if stamp in here:
                folders = landing
            elif stamp:
                folders = workspace_sessions_root(Path(stamp))
            else:
                folders = None
            if folders is not None and (folders / child.name).is_dir():
                continue
            if not (stamp in here and child.name in removed_here):
                try:
                    if newest_mtime(child) >= floor:
                        continue
                except OSError:
                    continue
            shutil.rmtree(child, ignore_errors=True)
            removed.append(child.name)
    return removed


def _sweep_session_residue(
    hook_input: dict[str, Any], workspace_root: Path
) -> ResidueSweep:
    """Sweep what other sessions left behind, in three passes.

    The Session folders of the detected root go by the folder cap
    (:func:`_sweep_session_folders`), and only when this session's own records
    land under that same root: a cap applied to a root the session does not
    write to bounds nothing the session can vouch for, so the pass stands down,
    and says so when that root holds a folder. The statusline's per-session
    directories -- the overlay ``sessions/`` directories under every group of
    every workspace of the cache, and each workspace's own ``sessions/``, which
    holds the session files and is not a group -- last as long as their
    session's Session folder (:func:`_sweep_statusline_dirs`). A cache
    directory whose recorded workspace root no longer exists goes whole. A payload that names no session sweeps nothing -- "skip
    my own" needs an own to compare against -- and says so as a warning.

    Args:
        hook_input: The SessionStart payload.
        workspace_root: The detected workspace root.

    Returns:
        What each of the three passes removed.
    """
    bare, own = _own_session_names(hook_input)
    if bare is None:
        push_warning("[ivy-cleanup] residue sweep: session unknown; swept nothing")
        return ResidueSweep(FolderSweep(), [], [])
    cap_bytes, cap_source = _folder_cap(os.environ)
    sessions = _observability_sessions_root(workspace_root)
    folders = FolderSweep(cap_bytes=cap_bytes, cap_source=cap_source)
    if _records_land_under(sessions):
        folders = _sweep_session_folders(
            sessions, bare=bare, own=own, cap_bytes=cap_bytes, cap_source=cap_source
        )
    elif _holds_a_session_folder(sessions):
        push_warning(
            "[ivy-cleanup] folder cap not applied: this session's records land under "
            f"{sessions_root()} and the sweep reads {sessions}"
        )
    statusline: list[str] = []
    dead_caches: list[str] = []
    cache = _cache_root()
    if cache.is_dir():
        # The calling session's own workspace: the Workspace root of the
        # detected root this hook started in, and of the resolved root the
        # statusline writers are handed, which is the one key they hash.
        keys = {
            str(key)
            for key in (
                workspace_root_for(workspace_root),
                workspace_root_for(launcher_workspace_root() or ""),
            )
            if key is not None
        }
        statusline = _sweep_statusline_dirs(
            cache,
            bare=bare,
            own=own,
            here=keys,
            removed_here={name for name, _ in folders.removed},
        )
        dead_caches = _sweep_dead_workspace_caches(
            cache, {_workspace_digest(key) for key in keys}
        )
    return ResidueSweep(folders, statusline, dead_caches)


# ---------------------------------------------------------------------------
# CLAUDE_ENV_FILE writes
# ---------------------------------------------------------------------------


def _append_env_file(updates: dict[str, str]) -> None:
    """Append ``KEY="value"`` lines to the file Claude Code runs before each Bash command.

    A line without ``export`` reaches a program that the command starts only when the name was
    exported before. So the mark of a root that was worked out is exported: it reaches each
    program that the root reaches.

    A character that the shell reads inside double quotes gets a backslash, so a
    folder whose name holds one stays a name and runs nothing.

    Args:
        updates: The variables and their values.
    """
    target = os.environ.get("CLAUDE_ENV_FILE", "").strip()
    if not target:
        sys.stderr.write(
            "[ivy-workspace] CLAUDE_ENV_FILE unset; IVY_WORKSPACE_ROOT not "
            "exported to Bash\n"
        )
        return
    try:
        with open(target, "a") as f:
            for key, value in updates.items():
                quoted = re.sub(r'([\\"$`])', r"\\\1", value)
                export = "export " if key == ENV_DETECTED else ""
                f.write(f'{export}{key}="{quoted}"\n')
    except OSError:
        pass


_ROOT_LINE_PREFIX = 'IVY_WORKSPACE_ROOT="'


def _earlier_workspace_roots(target: str) -> tuple[list[str], str | None]:
    """Read back the workspace roots earlier launches of this session wrote.

    Claude Code keeps a session's env file across its launches, and
    :func:`_append_env_file` adds one ``IVY_WORKSPACE_ROOT="<root>"`` line at
    each, so the file lists the root every earlier launch detected. It is read
    before this launch appends its own line.

    Args:
        target: The env file's path, ``$CLAUDE_ENV_FILE``.

    Returns:
        ``(roots, error)``. ``roots`` holds each distinct root in the order it
        was first written, and ``error`` is ``None``. A file that does not exist
        yet (a session's first launch) gives ``([], None)``; one that exists and
        cannot be read gives ``([], "<ExcType>: <message>")``.
    """
    try:
        text = Path(target).read_text("utf-8")
    except FileNotFoundError:
        return [], None
    except (OSError, UnicodeDecodeError) as exc:
        return [], f"{type(exc).__name__}: {exc}"
    roots: list[str] = []
    for line in text.splitlines():
        if line.startswith(_ROOT_LINE_PREFIX) and line.endswith('"'):
            root = re.sub(r'\\([\\"$`])', r"\1", line[len(_ROOT_LINE_PREFIX) : -1])
            if root and root not in roots:
                roots.append(root)
    return roots, None


def _could_hold_records(root: str) -> bool:
    """Whether an earlier launch's root is one this session's records were kept under.

    A launch that found no workspace root still writes its working directory as
    its root, while its records go to the temp folder; such a directory carries
    no workspace marker of its own (the detection would have found it), so it is
    not one. A root gone from disk is kept: a removed worktree is still where
    that launch's records were. Only the path's own markers are read, never a
    folder under it.

    Args:
        root: A root read back by :func:`_earlier_workspace_roots`.

    Returns:
        True when the path is gone, cannot be checked, or holds
        ``protocol-testing/`` or a ``.ivyworkspace`` file itself.
    """
    path = Path(root)
    try:
        if not path.exists():
            return True
        return (path / "protocol-testing").is_dir() or (
            path / ".ivyworkspace"
        ).is_file()
    except OSError:
        return True


def _worktree_name(root: str) -> str | None:
    """The worktree a root lies in, read from its path (``.claude/worktrees/<name>``)."""
    parts = Path(root).parts
    for i in range(len(parts) - 2):
        if parts[i] == ".claude" and parts[i + 1] == "worktrees":
            return parts[i + 2]
    return None


def _other_roots_text(others: list[str], session_id: str | None) -> tuple[str, str]:
    """What the card and the user's line say about roots this launch does not read.

    A session keeps one Session folder for each workspace root it runs under,
    and a launch reads nothing kept under another root. For a root in a
    worktree, the card also names the resume that returns the session to it:
    ``claude --worktree <name> --resume <id>`` run from the main checkout binds
    the worktree again, where a plain resume from the main checkout stays there.

    Args:
        others: Earlier roots other than this launch's, in first-written order.
        session_id: The id the hook payload names, or ``None``; with none, no
            resume is named.

    Returns:
        ``(card, user)``: the card's sentences and the user's line's clause.
    """
    joined = ", ".join(others)
    if len(others) == 1:
        card = (
            f"Earlier launches of this session ran under another workspace root: "
            f"{joined}. This launch reads none of this session's records or state "
            "kept under it."
        )
    else:
        card = (
            f"Earlier launches of this session ran under other workspace roots: "
            f"{joined}. This launch reads none of this session's records or state "
            "kept under them."
        )
    if session_id:
        names: list[str] = []
        for root in others:
            name = _worktree_name(root)
            if name and name not in names:
                names.append(name)
        for name in names:
            card += (
                f" To return to worktree {name}, exit and run "
                f"`claude --worktree {name} --resume {session_id}` from the main "
                "checkout."
            )
    user = (
        f"This session also ran under {joined}; this launch reads none of its "
        "records there."
    )
    return card, user


def _write_session_id_file(detected_root: str, session_id: str) -> None:
    """Persist the bare session id in the runtime directory, keyed on the resolved workspace root.

    One file, one key (journal map ticket 11, ruling 6): the string
    ``launcher_workspace_root()`` returns -- the panther_ivy directory -- hashed
    as ``workspace_hash`` hashes it, which is the key every reader uses (the
    plugin's ``resolve_session_id``, the engine's ``get_session_id``). Until
    2026-09-22 a second file keyed on the detected root was written too; that
    file is unlinked here when the two roots differ, so a reader that still
    hashed the old key finds nothing rather than a stale id. The file is the
    last fallback only, documented as "the most recently started session in
    this workspace". The directory is the engine's runtime directory
    (``IVY_LSP_RUNTIME_DIR``, ``/tmp`` by default), where every reader looks.
    Any user can write there, so the file is replaced and a link in its place is
    not followed.
    """
    if not session_id:
        return
    resolved = launcher_workspace_root()
    key = str(resolved) if resolved is not None else detected_root
    try:
        replace_file(runtime_dir() / f"ivy-session-{workspace_hash(key)}.id", f"{session_id}\n")
    except OSError:
        pass
    if key != detected_root:
        stale = runtime_dir() / f"ivy-session-{workspace_hash(detected_root)}.id"
        try:
            stale.unlink()
        except OSError:
            pass


def _index_session_dir(session_id: str, workspace_root: Path) -> None:
    """Create the session directory and its ``by-start/`` listing link.

    Journal map ticket 11, ruling 7 (landed by 19): the directory stays
    ``sessions/<id>/`` and chronological listing is a symlink
    ``sessions/by-start/<%Y-%m-%dT%H%M>-<id>`` -> ``../<id>``, under the
    same root the sweep reads (:func:`_observability_sessions_root`, which
    is where the engine this hook's ``IVY_WORKSPACE_ROOT`` reaches writes).
    The directory is created first so the link never dangles into the
    window in which another session's sweep (ticket 17's, which unlinks
    dangling links in ``by-start/``) could remove it. Idempotent: a
    ``--resume`` finds its link already there and adds none.

    One guard keeps the index beside the writers and nowhere else: it is
    skipped when this hook's own records would not land under that root
    (``lib.side_state.sessions_root``, the door every hook's durable record
    goes through). With neither ``IVY_OBSERVABILITY_DIR`` nor a PANTHER root
    the hooks write to the tempdir while the detected root is the cwd, and a
    SessionStart in an unrelated directory must not leave an
    ``.observability/`` behind.

    The observability switch does not skip it. The launcher opens a server's
    log in the session's folder whatever that switch says, and the sweep
    removes only a folder the index lists, so a folder with no link would
    count toward the folder cap and never go.
    """
    sessions = _observability_sessions_root(workspace_root)
    if not session_id or not _records_land_under(sessions):
        return
    session_dir = sessions / session_id
    index = sessions / _BY_START
    try:
        make_private_folder(session_dir)
        if index.is_symlink():
            return
        index.mkdir(parents=True, exist_ok=True)
        if any(index.glob(f"*-{session_id}")):
            return
        link = index / f"{time.strftime('%Y-%m-%dT%H%M')}-{session_id}"
        link.symlink_to(Path("..") / session_id)
    except OSError:
        return


# ---------------------------------------------------------------------------
# MCP status + active workspace state
# ---------------------------------------------------------------------------


def _mcp_status(
    session_id: str | None, mcp: server_evidence.McpLogEvidence | None = None
) -> tuple[str, str]:
    """Report this session's MCP server state for the workspace card, from server evidence.

    The log is read through ``server_evidence.mcp_log`` (hook-to-tool
    contract ticket 22), which owns its path, its sentinels and its owner
    gate for every reader. Until 22 this card kept its own copy of all three,
    and its inline ``"[MCP-READY]"`` sat outside the engine pin in
    ``tests/test_mcp_indexing.py``.

    **The server is this session's own** (Statusline Repair ticket 20): its
    log in its observability directory and its PID files, named by the
    payload's session id. Until 20 the card read the machine-wide
    ``/tmp/ivy-mcp-latest.log``, whichever server started last. At
    SessionStart this session's server is often still launching: the
    launcher writes its PID file before the server writes a log, so a PID
    file with no log yet is ``starting``, not ``not started`` -- read from
    the file's mtime, with no ``ps``.

    The owner gate matters most here: a sentinel outlives the server that
    wrote it, and this card is the one injection that survives a
    compaction. A definitely-dead owner's log is a previous server's. An
    owner ``ps`` cannot see is *undetermined* (ticket 23, ruling 5): the
    card trusts its log, as the startup wait does, and says so.

    ``ready`` means ``[MCP-READY]`` -- tools registered, the server is up.
    The card claims liveness only, never a warm model.

    Args:
        session_id: The payload's session id (``payload_session_id``), never
            the ambient chain; None when the payload names none.
        mcp: This session's MCP log evidence when the caller has read it
            already (``main`` reads it once for this and the ``Engine:``
            clause); None reads it here.

    Returns:
        ``(status, owner_note)``. ``status`` is ``"not started"``,
        ``"stale (previous server)"``, ``"ready"``, ``"starting"`` or, for a
        payload naming no session, ``"not judged (the hook input names no
        session)"``, and is what the statusline cache maps. ``owner_note`` is
        ``" (log owner undetermined)"`` when the status was read from a log
        whose owner is undetermined, else ``""``; it goes on the card only,
        so an undetermined owner's ``ready`` seeds the statusline's
        provisional ``starting``, like any other ``ready``.
    """
    if session_id is None:
        return "not judged (the hook input names no session)", ""
    if mcp is None:
        mcp = server_evidence.mcp_log(session_id)
    if not mcp.exists:
        if server_evidence.mcp_pid_start_time(session_id) is not None:
            return "starting", ""
        return "not started", ""
    if mcp.owner == "dead":
        return "stale (previous server)", ""
    status = "ready" if mcp.readable and mcp.tools_registered else "starting"
    return status, (" (log owner undetermined)" if mcp.owner == "unknown" else "")


#: What the card says where it can name no group: how to list them.
_NO_GROUPS = 'List this workspace\'s groups with `ivy_workspace(action="list")`.'


def _plain_name(name: str) -> bool:
    """Whether a name fits the card's one line and can be passed as ``group=``."""
    return bool(name) and name.isprintable() and not any(ch.isspace() for ch in name)


def _groups_clause(detected_root: Path) -> str:
    """The card's closing sentence when no workspace is set: the workspace's groups.

    The names are the keys of ``workspace_groups`` in the detected root's
    ``.ivyworkspace`` file, in the file's order. The hook holds no group name of
    its own: a list written here is a copy of one workspace's data, shown in
    every workspace, and it stays behind when the file changes.

    Anything short of a readable list gives :data:`_NO_GROUPS` instead: no
    file, a file that does not decode or parse, a top level or a
    ``workspace_groups`` that is not an object, no group at all, or a name
    :func:`_plain_name` refuses.

    Args:
        detected_root: The workspace root the card reports.

    Returns:
        ``Available: <names>.`` or the sentence that says how to list the
        groups, with no leading space.
    """
    try:
        config = load_ivyworkspace(detected_root)
    except ValueError:  # bytes that do not decode; the loader catches a parse error
        return _NO_GROUPS
    groups = config.get("workspace_groups") if isinstance(config, dict) else None
    if not isinstance(groups, dict) or not groups:
        return _NO_GROUPS
    if not all(_plain_name(name) for name in groups):
        return _NO_GROUPS
    return f"Available: {', '.join(groups)}."


# ---------------------------------------------------------------------------
# Workflow-state card
# ---------------------------------------------------------------------------


#: A malformed flag's reason is capped so the card's workflow line stays one
#: line: PyYAML's parse errors run to several lines with ``in <file>`` marks.
_MALFORMED_REASON_CAP = 200


def _workflow_line(protocol_dir: Path, hook_input: dict[str, Any]) -> str:
    """Return the workflow/phase line, scoped to whoever owns the workflow.

    Ownership follows ``.claude/rules/journaling-internals.md`` §4.3: the
    active-workflow file is workspace-shared *by design* so that a later
    session can warm-resume an earlier one's work, which makes it the right
    answer to "is there outstanding work here?" and the wrong answer to
    "what is THIS session doing?". A ``session_id`` that does not match this
    session's -- including an absent one, which §4.3 requires consumers to
    read as "not mine" -- is therefore reported as *outstanding* and
    attributed, never as this session's own.

    It is reported rather than hidden because the orchestrator's warm-resume
    (Phase 1.5) reads ``mode != idle`` one step later and offers
    Resume / Switch / Idle; a card claiming "none" would contradict it, and
    would also assert a liveness this hook cannot know.

    A flag that exists but is malformed -- unparseable YAML, a missing
    field, or a workflow name outside ``_KNOWN_WORKFLOWS`` -- is validated
    first and reported as such, because :func:`get_active_workflow` returns
    None for a corrupt file exactly as for an absent one, and reading only it
    would render corruption as "none active". An unknown name counts as
    malformed on purpose: the engine rolls it to ``mode: idle`` and
    warm-resume will not offer it, so reporting it as outstanding work would
    promise a resume that never comes.

    Args:
        protocol_dir: ``protocol-testing/<protocol>/`` for the active group.
        hook_input: The SessionStart stdin payload, for this session's id.

    Returns:
        One sentence, always non-empty and never containing a newline:
        ``Workflow flag MALFORMED: <reason> (<path>).`` for a malformed flag,
        with the reason collapsed to one line and capped at
        :data:`_MALFORMED_REASON_CAP` characters.
    """
    flag_ok, reason = validate_active_workflow(str(protocol_dir))
    if not flag_ok:
        one_line = " ".join(str(reason).split())[:_MALFORMED_REASON_CAP]
        path = active_workflow_path(str(protocol_dir))
        return f"Workflow flag MALFORMED: {one_line} ({path})."
    active = get_active_workflow(str(protocol_dir))
    if not active:
        return "Workflow: none active."
    name = str(active.get("workflow", "?"))
    phase = str(active.get("phase", "?"))
    started = str(active.get("started", "") or "")
    when = f", {started}" if started else ""
    owner = str(active.get("session_id", "") or "")
    mine = resolve_session_id(hook_input)
    if owner and mine and owner != "unknown" and owner == mine:
        return f"Workflow: {name} / phase {phase} (this session{when})."
    who = f"session {owner[:8]}" if owner else "owner unrecorded"
    return (
        f"Outstanding workflow: {name} / phase {phase} "
        f"(set by {who}, not this one{when})."
    )


def _selection_sentence(selection: SessionSelection, detected_root: Path) -> str:
    """The card's sentence on this session's selection, and how to change it.

    It says which selection the session has: its own choice, the starting
    workspace it never chose against, or none, and why none. Every sentence
    with no group selected ends on :func:`_groups_clause`.

    Args:
        selection: This session's selection (``session_selection``).
        detected_root: The workspace root the card reports.

    Returns:
        The sentence, with no leading space.
    """
    change = (
        "Use /set-workspace to choose another for this session or "
        "/clear-workspace to have none."
    )
    choose = (
        "Use /set-workspace <protocol> to be warned of edits outside it. "
        + _groups_clause(detected_root)
    )
    if selection.group and selection.own_choice:
        return (
            f"Active workspace restored: {selection.group} (set by: "
            f"{selection.set_by}), this session's own choice. {change}"
        )
    if selection.group:
        return (
            f"Active workspace: {selection.group}, the starting workspace from "
            f"{selection.source}; this session has chosen none. {change}"
        )
    if selection.own_choice:
        return f"No active workspace: this session cleared its selection. {choose}"
    if selection.unknown_start:
        return (
            f"No active workspace set: the starting workspace "
            f"'{selection.unknown_start}' from {selection.source} names no group "
            f"of this workspace. {choose}"
        )
    return (
        "No active workspace set, and no starting workspace is stored: set the "
        "plugin option starting_workspace (or IVY_STARTING_WORKSPACE for one "
        "launch) to start each session in one. " + choose
    )


def _verify_line(protocol_dir: Path, active_group: str) -> str:
    """Return the verification-status line, dated from the verify itself.

    ``PROJECT.md`` regenerates only via the ``render/project-md.py``
    PostToolUse hook on ``ivy_workflow_state`` (``journaling-internals.md``
    §10.2), so an ``ivy_verify`` run alone does not refresh it. The line is
    therefore dated from ``last_verify.timestamp`` -- the verification's own
    time -- and when that is null it carries **no date at all** rather than
    the file's mtime: PROJECT.md is tracked, so its mtime is checkout time
    after any checkout or pull, and dating the line with it would be a lie
    dressed as honesty.

    ``NOT_RUN`` means "no verification recorded" (§10.1 schema), never
    failure, and is rendered verbatim so it cannot be read as one.

    A per-action row reads ``on action X of isolate I`` (Engine Landing 67
    R10): it checked one action's preservation of the invariants, never the
    isolate, so ``on isolate I`` alone would read as the isolate's verdict.

    **The counterexample count is dated too, and from the same clock.** It
    is read from the same snapshot, so an ``ivy_verify`` that opens a
    counterexample mid-workflow leaves it reading ``0`` until the next
    ``ivy_workflow_state`` call. A bare ``0`` there would be the same
    uninformed-to-misinformed conversion this docstring guards against one
    line above, so it carries ``(as of <verify ts>)`` -- or, when there is
    no verify timestamp to borrow, the truthful ``(as of last
    workflow-state change)``.

    Args:
        protocol_dir: ``protocol-testing/<protocol>/`` for the active group.
        active_group: Active workspace name, for the absent-file message.

    Returns:
        One or two sentences, always non-empty.
    """
    path = resolve_project_md_path(protocol_dir)
    if not path.is_file():
        return f"Last verify: (no PROJECT.md for {active_group})."
    state = load_project_md(path)
    verify = state.get("last_verify") or {}
    status = str(verify.get("status") or "NOT_RUN")
    timestamp = verify.get("timestamp")
    isolate = verify.get("isolate")
    action = verify.get("action")
    opens = state.get("open_counterexamples") or []
    if status == "NOT_RUN" or not timestamp:
        verified = "Last verify: NOT_RUN (no verification recorded)."
        as_of = "as of last workflow-state change"
    else:
        if action:
            where = f" on action {action} of isolate {isolate}"
        else:
            where = f" on isolate {isolate}" if isolate else ""
        verified = f"Last verify: {status}{where}, {timestamp}."
        as_of = f"as of {timestamp}"
    return f"{verified} Open counterexamples: {len(opens)} ({as_of})."


def _index_line(protocol_dir: Path) -> str:
    """Return the index-freshness line.

    Computed from ``.ivy-index/manifest.json`` directly rather than from
    ``ivy_index(action="status")``: a hook cannot call an MCP tool, and it must
    not import ``ivy_lsp`` (see this module's docstring on the 7.6 s
    delegation that was removed). The grading rule is copied from the
    engine's, so this line and the tool cannot disagree about the same tree.

    An ``absent`` verdict that carries a detail is not a missing index: the
    walk for files the manifest never saw was cut short by its budget, so
    the line says the question is undecided and why.

    A stale index of which no file differs was built with other excluded folders:
    that comes first then, as the count alone would read as if nothing were wrong.

    Args:
        protocol_dir: ``protocol-testing/<protocol>/`` for the active group.

    Returns:
        One sentence, always non-empty.
    """
    fresh = index_freshness(protocol_dir)
    if fresh.verdict == ABSENT:
        if fresh.detail:
            return f"Index: undecided -- {fresh.detail}."
        return "Index: not built."
    if fresh.verdict == FRESH:
        return f"Index: fresh ({fresh.total} files)."
    count = f"{fresh.changed} of {fresh.total} files differ from the manifest"
    if not fresh.changed:
        return f"Index: {fresh.verdict} -- {fresh.detail}; {count}."
    extra = f" ({fresh.detail})" if fresh.detail else ""
    return f"Index: {fresh.verdict} -- {count}{extra}."


def _result_line(protocol_dir: Path) -> str:
    """Return the result-freshness line for the last fingerprinted tool result.

    This is a *different question* from :func:`_verify_line` above and is
    labelled so. That line reports what the workflow recorded in PROJECT.md;
    this one reports what the engine last actually ran, from the fingerprint
    ledger it writes beside the index. They disagree routinely -- a verify
    outside an active workflow is journalled nowhere, so PROJECT.md can read
    ``NOT_RUN`` while the ledger holds several real results -- and the card
    reports both with their sources named rather than composing one from the
    other.

    Freshness and verdict are two axes. A ``fresh`` line says the bytes have
    not moved since the result was produced; it says nothing about whether
    that result was a pass, and an ``INCOMPLETE`` from a timeout is dated
    here like any other.

    The record is the latest whatever its scope, and a per-action one is
    named as such -- ``on action hit of isolate c in conn.ivy`` -- because a
    per-action check is never the isolate's verdict; a fan-out's merge is named
    as the fan-out (Engine Landing 67 R6, ``Freshness.scoped_subject``).

    Args:
        protocol_dir: ``protocol-testing/<protocol>/`` for the active group.

    Returns:
        One or two sentences, always non-empty.
    """
    record = latest_fingerprint(protocol_dir)
    if record is None:
        return "Last tool result (engine ledger): none recorded."
    fresh = result_freshness(protocol_dir)
    head = (
        f"Last tool result (engine ledger): {record.get('tool', '?')} "
        f"{record.get('status', '?')} on {fresh.scoped_subject}, {record.get('ts', '?')}."
    )
    why = f" ({fresh.detail})" if fresh.detail else ""
    if fresh.verdict == ABSENT:
        return f"{head} Result freshness: undecidable{why}."
    if fresh.verdict == FRESH:
        return f"{head} Result freshness: fresh."
    return (
        f"{head} Result freshness: {fresh.verdict} -- {fresh.changed} of "
        f"{fresh.total} files in its closure changed since{why}. "
        f"Stale results are not evidence: re-run before citing it."
    )


def _workflow_state_card(
    hook_input: dict[str, Any],
    detected_root: Path,
    active_group: str,
) -> str:
    """Compose the workflow-state lines appended to the SessionStart context.

    This carries **state the model cannot recover by looking** -- which
    workflow is mid-flight, in what phase, and whether verification has run
    -- and deliberately nothing else. Re-injected *prose* is measurably
    delivered-and-ignored after a compaction (wayfinder map
    ``what-actually-fires`` ticket 02), so adding routing or exhortation
    here would add ignored text; adding state does not.

    It ships on **every** SessionStart source, not only ``compact``. This
    hook carries no matcher, the state is as useful at startup and resume as
    it is after a compaction, and keeping it matcher-free avoids introducing
    the first ``source`` branch in the SessionStart layer. The wording is
    consequently source-neutral -- never "after compact", which would be
    false three times in four.

    Args:
        hook_input: The SessionStart stdin payload.
        detected_root: Workspace root from :func:`_detect_via_hook_utils`.
        active_group: Active workspace name, or "" when none is set.

    Returns:
        The card text, always non-empty so that a missing line means the
        hook did not run rather than that there was nothing to say.
    """
    if not active_group:
        return "Workflow: none active. Last verify: (no workspace set)."
    try:
        protocol_dir = resolve_protocol_dir(detected_root, active_group)
    except Exception as exc:  # noqa: BLE001 - must never cost the workspace banner
        # Fails open, and says so to the user too (Engine Landing 22's P3):
        # the card line reaches only the model.
        push_warning(
            f"[ivy-workspace] workflow-state card unavailable for {active_group}: "
            f"{type(exc).__name__}: {exc}"
        )
        return f"Workflow state unavailable: {type(exc).__name__}: {exc}."

    # Each line is guarded separately, because they read different files and
    # one unreadable file must not silence the other three. Measured on apt,
    # whose PROJECT.md carries ``phase: 0`` and raises a schema error: under a
    # single shared guard that one defect also suppressed the index line --
    # which had a genuine `stale_minor` to report, 30 .ivy files the manifest
    # has never seen.
    parts = []
    for name, render in (
        ("workflow", lambda: _workflow_line(protocol_dir, hook_input)),
        ("last-verify", lambda: _verify_line(protocol_dir, active_group)),
        ("index", lambda: _index_line(protocol_dir)),
        ("last-tool-result", lambda: _result_line(protocol_dir)),
    ):
        try:
            parts.append(render())
        except Exception as exc:  # noqa: BLE001 - one bad file, one lost line
            # The card keeps its one-line stand-in; the warning tells the user
            # which line was lost (Engine Landing 22's P3).
            push_warning(
                f"[ivy-workspace] card's {name} line lost for {active_group}: "
                f"{type(exc).__name__}: {exc}"
            )
            parts.append(f"({type(exc).__name__}: {exc})")
    return " ".join(parts)


def _plugin_line(plugin_root: Path, env: Mapping[str, str]) -> str:
    """Return the card's ``Plugin:`` line: which plugin bytes this session runs.

    Hook-review ticket 36, ruling 5. A session launched by
    ``scripts/launch/ivy-claude`` runs a **session snapshot** -- one committed
    HEAD, exported once -- and never sees an uncommitted edit; any other
    session runs the **live tree**, and is exposed to every mid-edit state.
    The line says which, so the user does not have to infer it.

    Which case applies is decided by ``plugin_root``'s path, because the path
    is what the runtime actually loaded; the launcher's ``IVY_PLUGIN_*``
    variables only supply the mode, the failure reason and the count. An
    **installed** copy (Claude Code's versioned plugin cache) is neither a
    snapshot nor a checkout and gets no line: someone who installed the plugin
    never meets the launcher, and "not launched through the wrapper" would be
    false for them (the user's ruling, 2026-09-23).

    Args:
        plugin_root: The directory this hook's plugin was loaded from.
        env: The hook's environment.

    Returns:
        One sentence, or ``""`` for an installed copy.
    """
    snapshot = snapshot_identity(plugin_root)
    if snapshot.is_snapshot:
        count = env.get("IVY_PLUGIN_UNCOMMITTED", "").strip()
        if count.isdigit():
            running = (
                f"{count} uncommitted plugin change(s) in the live tree not running"
            )
        else:
            running = "uncommitted plugin changes in the live tree: unknown"
        if snapshot.sha is None:
            return f"Plugin: snapshot (identity not read: {snapshot.problem}) ({running})."
        return f"Plugin: snapshot {snapshot.sha[:7]} ({running})."
    is_checkout = (
        plugin_root.parent.name == "plugins"
        and (plugin_root.parent.parent / ".git").exists()
    )
    if not is_checkout:
        return ""
    mode = env.get("IVY_PLUGIN_MODE", "")
    if mode == "live-optin":
        return "Plugin: LIVE (opt-in)."
    if mode == "live-fallback":
        reason = env.get("IVY_PLUGIN_SNAPSHOT_ERROR", "").strip() or "unknown"
        return f"Plugin: LIVE (snapshot failed: {reason})."
    return "Plugin: LIVE (not launched through the wrapper)."


def _engine_line(session_id: str | None, mcp: server_evidence.McpLogEvidence) -> str:
    """Return the card's ``Engine:`` clause: which engine code this session's MCP server runs.

    Read from that server's own ``[ENGINE]`` start-up line in this session's
    MCP log (``server_evidence.mcp_log``, owner-gated like every other read
    of it), and worded by ``server_evidence.engine_phrase``. Never from the
    hook's own ``IVY_ENGINE_*`` variables: those say what a launcher would
    hand a server, not what this session's server was handed. The card is
    usually built before the server has logged anything, so at a fresh start
    the clause often says unknown; on a resume or after a compaction the log
    is there.

    Args:
        session_id: The payload's session id, or None when it names none.
        mcp: This session's MCP log evidence.

    Returns:
        One sentence starting ``Engine:``.
    """
    if session_id is None:
        return "Engine: not judged (the hook input names no session)."
    if not mcp.exists:
        return (
            "Engine: unknown (this session's MCP server had not logged its start "
            "when this card was built)."
        )
    if mcp.owner == "dead":
        return "Engine: unknown (this session's MCP log is a previous server's)."
    if not mcp.readable:
        return "Engine: unknown (this session's MCP log could not be read)."
    if mcp.engine is None:
        return "Engine: unknown (this session's MCP log carries no engine line)."
    return f"Engine: {server_evidence.engine_phrase(mcp.engine)}."


#: The plugin's output style, as a settings file names it.
_IVY_GUIDED = frozenset({"panther-ivy-plugin:Ivy Guided", "Ivy Guided"})

#: Where managed (enterprise) settings live, by platform.
_MANAGED_SETTINGS = (
    Path("/Library/Application Support/ClaudeCode/managed-settings.json")
    if sys.platform == "darwin"
    else Path("/etc/claude-code/managed-settings.json")
)


def _output_style_line(
    env: Mapping[str, str],
    home: Path,
    cwd: Path,
    managed: Path = _MANAGED_SETTINGS,
) -> str:
    """Return the card's output-style line: said only when Ivy Guided is not active.

    Style-composition map, ticket 05. The style stays user-selectable (it does
    not force itself), so a session can run the plugin under another style,
    where the teaching floor and the citation rules it carries are not in
    force. This names that, once, at session start.

    The active style is resolved the way Claude Code resolves settings, highest
    scope first: managed, project local, project, user. The first file that
    sets ``outputStyle`` decides. A missing, unreadable or unparseable file is
    skipped, never fatal. Two things are invisible to a hook, and the line says
    the one a user can do: a ``/output-style`` switch made mid-session (and a
    command-line ``--settings``).

    Args:
        env: The hook's environment; ``CLAUDE_PROJECT_DIR`` names the project.
        home: The user's home directory.
        cwd: Fallback project directory when ``CLAUDE_PROJECT_DIR`` is unset.
        managed: The managed-settings file (a parameter so tests never read
            the machine's real one).

    Returns:
        One sentence, or ``""`` when Ivy Guided is the resolved style.
    """
    project = Path(env.get("CLAUDE_PROJECT_DIR", "").strip() or cwd)
    scopes = (
        ("managed", managed),
        ("project local", project / ".claude" / "settings.local.json"),
        ("project", project / ".claude" / "settings.json"),
        ("user", home / ".claude" / "settings.json"),
    )
    value, scope = "default", "no settings file"
    for name, path in scopes:
        try:
            settings = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(settings, dict) and settings.get("outputStyle"):
            value, scope = str(settings["outputStyle"]), name
            break
    if value in _IVY_GUIDED:
        return ""
    return (
        f"Output style: Ivy Guided is not active ({value}, from {scope}); its "
        "teaching floor and citation rules are not in force. /output-style "
        "selects it; a switch made during this session is not seen here."
    )


# ---------------------------------------------------------------------------
# Statusline cache
# ---------------------------------------------------------------------------


# The card's statuses that seed SessionStart's provisional ``mcp``: a server of this session is on
# its way (Statusline Repair ticket 19, plan-time ruling P1).
_PROVISIONAL_SEEDS = frozenset({"ready", "starting"})


def _seed_statusline(
    detected_type: str,
    selection: SessionSelection,
    mcp_status_text: str,
    session_id: str | None,
) -> list[WriteOutcome]:
    """Seed this session's statusline file: its ``selection`` and provisional ``mcp``.

    ``selection`` is a Session section in this session's file: the group
    it has selected and how, from which the renderer takes its partition key.
    A payload naming no session seeds nothing. ``mcp`` is this session's
    own server (Statusline Repair ticket 10, Q1 and Q9, landed by 19), a Session section in this
    session's file, and this hook writes only SessionStart's **provisional** value (Q2/Q7):
    ``starting``, marked ``provisional``, when the card read ``ready`` or ``starting``.
    ``mcp/indexing-wait.py`` writes the final verdict, and the library never lets this value
    replace it. The card reads mtimes only, never ``ps``, so it holds no hard evidence of death:
    ``not started`` (the launcher may not have run yet), a previous server's log and a payload
    naming no session seed no ``mcp`` at all (plan-time ruling P1). Until 19 this hook wrote
    ``up``, ``starting``, ``down`` or ``unknown`` into the ``default`` partition, last writer
    wins against the startup wait.

    Args:
        detected_type: The project type; only ``"panther"`` is seeded.
        selection: This session's selection, recorded as its ``selection``
            section.
        mcp_status_text: The card's MCP status.
        session_id: The payload's session id, or None.

    Returns:
        The outcomes of the writes made, in order; empty when nothing was seeded.
    """
    if detected_type != "panther" or session_id is None:
        return []
    statusline = Statusline(session_id)
    outcomes = [
        statusline.write(
            {"selection": {"group": selection.group, "set_by": selection.set_by}}
        )
    ]
    if mcp_status_text in _PROVISIONAL_SEEDS:
        outcomes.append(
            statusline.write({"mcp": {"status": "starting", PROVISIONAL: True}})
        )
    return outcomes


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def _models_clause(proto: Path) -> str:
    """The card's `` | Models: N .ivy files`` clause for a PANTHER tree.

    The count is ``count_ivy_files``', the one the startup wait's line uses:
    bounded by its wall-clock budget, so a large or network-backed tree costs
    this hook a quarter of a second and not its whole registration, and blind
    to dot-directories and ``__pycache__``. A walk the budget cut short reads
    ``N+``, a lower bound.

    Args:
        proto: The ``protocol-testing/`` directory of the detected root.

    Returns:
        The clause, leading space and bar included.
    """
    ivy_count, truncated = count_ivy_files(proto)
    marker = "+" if truncated else ""
    return f" | Models: {ivy_count}{marker} .ivy files"


def main() -> None:
    hook_input = read_stdin()
    cwd = Path.cwd()

    detected_root, detected_type = _detect_via_hook_utils(cwd)
    detected_path = Path(detected_root)
    session_id = _bare_session_id(hook_input)

    # IVY_LSP_LOG_PATH / IVY_MCP_LOG_PATH were exported here until Statusline
    # Repair ticket 20: they named the machine-wide -latest.log symlinks, and
    # no reader follows those any more (plan-time ruling P1). IVY_MCP_PID_FILE
    # went with Statusline Repair ticket 32: it named /tmp/ivy-mcp-<this
    # hook's pid>.pid, which nothing wrote or read. The server's PID file is
    # IVY_PID_FILE, set by the launcher (scripts/start-ivy-server.sh).
    env_updates: dict[str, str] = {
        "IVY_WORKSPACE_ROOT": detected_root,
        # A launcher that inherits the root sees that the user did not name it. Empty when
        # the user did; it is written then too, because this file keeps earlier launches' lines.
        ENV_DETECTED: "" if root_named_by_user() else detected_root,
    }
    if session_id:
        env_updates["IVY_SESSION_ID"] = session_id

    selection = session_selection(hook_input)
    active_group = selection.group
    if active_group and selection.set_by == "explicit":
        env_updates["IVY_ACTIVE_WORKSPACE"] = active_group

    payload_sid = payload_session_id(hook_input)

    # Read before this launch appends its own root line. With no workspace root
    # this launch's records go to the temp folder, so there is nothing to say.
    env_file_target = os.environ.get("CLAUDE_ENV_FILE", "").strip()
    other_roots: list[str] = []
    if env_file_target and detected_type != "fallback":
        earlier, read_error = _earlier_workspace_roots(env_file_target)
        if read_error:
            push_warning(
                f"[ivy-workspace] earlier workspace roots not read from "
                f"{env_file_target}: {read_error}"
            )
        other_roots = [
            root
            for root in earlier
            if root != detected_root and _could_hold_records(root)
        ]
    roots_card, roots_user = (
        _other_roots_text(other_roots, payload_sid) if other_roots else ("", "")
    )

    _append_env_file(env_updates)
    _write_session_id_file(detected_root, session_id)
    sweep = _sweep_session_residue(hook_input, detected_path)
    _index_session_dir(session_id, detected_path)

    # This session's MCP log, read once for the MCP status and the Engine: clause.
    mcp_evidence = server_evidence.mcp_log(payload_sid)
    mcp_status_text, mcp_owner_note = _mcp_status(payload_sid, mcp_evidence)
    model_info = ""
    if detected_type == "panther":
        proto = detected_path / "protocol-testing"
        if proto.is_dir():
            model_info = _models_clause(proto)

    if detected_type == "panther":
        context = (
            f"[ivy-workspace] Detected PANTHER project at: {detected_root}. "
            "Ivy models are in protocol-testing/. The ivy-tools MCP server "
            "and LSP are scoped to this directory. "
            f"MCP: {mcp_status_text}{mcp_owner_note}{model_info}."
        )
    elif detected_type == "standalone":
        context = (
            f"[ivy-workspace] Detected standalone Ivy project at: "
            f"{detected_root}. MCP: {mcp_status_text}{mcp_owner_note}."
        )
    else:
        context = (
            f"[ivy-workspace] No Ivy project detected. "
            f"Using CWD as workspace: {detected_root}."
        )
    if roots_card:
        context += " " + roots_card

    context += " " + _selection_sentence(selection, detected_path)

    context += " " + _workflow_state_card(hook_input, detected_path, active_group)

    # Guarded like each card line: an unreadable snapshot manifest costs this
    # line, never the banner.
    try:
        plugin_line = _plugin_line(Path(__file__).resolve().parents[3], os.environ)
    except Exception as exc:  # noqa: BLE001 - one bad file, one lost line
        push_warning(
            f"[ivy-workspace] Plugin: line lost: {type(exc).__name__}: {exc}"
        )
        plugin_line = f"Plugin: ({type(exc).__name__}: {exc})."
    if plugin_line:
        context += " " + plugin_line

    # Guarded the same way: a bad engine phrase costs this clause, never the banner.
    # Said for a detected PANTHER or standalone project, never the no-project fallback.
    engine_line = ""
    # The no-project card carries no MCP status either, so it names no server state.
    if detected_type != "fallback":
        try:
            engine_line = _engine_line(payload_sid, mcp_evidence)
        except Exception as exc:  # noqa: BLE001 - one bad read, one lost clause
            push_warning(
                f"[ivy-workspace] Engine: line lost: {type(exc).__name__}: {exc}"
            )
            engine_line = f"Engine: ({type(exc).__name__}: {exc})."
    if engine_line:
        context += " " + engine_line

    # Guarded the same way: an odd settings file costs this line, never the banner.
    try:
        style_line = _output_style_line(os.environ, Path.home(), cwd)
    except Exception as exc:  # noqa: BLE001 - one bad file, one lost line
        push_warning(
            f"[ivy-workspace] Output style: line lost: {type(exc).__name__}: {exc}"
        )
        style_line = f"Output style: ({type(exc).__name__}: {exc})."
    if style_line:
        context += " " + style_line

    status_protocol = active_group or "none"
    env_suffix = f" Env file: {env_file_target}." if env_file_target else ""
    roots_clause = f" {roots_user}" if roots_user else ""
    status_line = (
        f"[ivy-workspace] detected: {detected_root}.{roots_clause} Active "
        f"workspace: {status_protocol}.{env_suffix} Invoke /panther-ivy-plugin:ivy "
        "or describe your task in plain text."
    )
    if plugin_line:
        status_line += " " + plugin_line
    if engine_line:
        status_line += " " + engine_line
    if style_line:
        status_line += " " + style_line
    cleanup = _cleanup_clause(sweep)
    if cleanup:
        status_line += " " + cleanup

    seeded = _seed_statusline(detected_type, selection, mcp_status_text, payload_sid)
    # The seed's one clause per write: a self-heal that dropped a cache file's
    # other sections is said, and only that (ticket 06 Q2). The line claims no
    # write of its own, so a plain, refused or failed seed adds nothing to it.
    for outcome in seeded:
        status_line += outcome.rebuild_clause

    emit_hook_output(
        "SessionStart",
        system_message=status_line,
        additional_context=context,
    )


if __name__ == "__main__":
    run_hook_main("SessionStart", main)
