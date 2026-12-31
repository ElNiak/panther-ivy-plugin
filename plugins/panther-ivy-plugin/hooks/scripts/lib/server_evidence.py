#!/usr/bin/env python3
"""Server evidence: everything a hook can read about the MCP server without asking it.

Owned here once for every hook that reads it (hook-to-tool-contract ticket 21, the shape ruled
by ticket 15 on 2026-09-18): ``mcp/health.py`` (*liveness*, part of the preflight chain),
``mcp/indexing-ready.py`` (*readiness*, the chain's last link), ``mcp/indexing-wait.py`` (the
*startup wait*, on SessionStart) and, since ticket 22, ``workspace/detect.py`` (the MCP status on
the SessionStart workspace card). ``CONTEXT.md`` defines each of those words.

**This module reads, and its section functions are readings, not gates.** Every reader returns
evidence typed by *kind* -- a PID says a process is alive, a port says a socket answers, a sentinel
says the server reached one stage (tools registered, a model warm). Each server Session section --
``mcp``, ``lsp``, ``model`` -- takes its value from that evidence by one rule here
(:func:`mcp_section`, :func:`lsp_section`, :func:`model_section`), whichever hook writes it: a
reading of what the evidence shows. Whether a tool call may proceed is never decided here; each hook
decides which kinds satisfy its own question and what to do about the rest. It also never *acts*: it
unlinks no PID file and no port file. ``health.py`` does that, on a definite ``dead`` or ``stale``,
because deciding that a file is garbage is a ruling.

Why one module (ticket 15's rulings 1 and 5): the three MCP hooks each grew their own copy of the same
reads, and the copies drifted. ``health.py`` read the MCP log with no owner gate until
2026-09-13 and ran ``ps`` with no timeout until ticket 20, both guards its siblings already had;
``indexing-ready.py`` read the ``Starting ivy-lsp MCP server`` line ungated until this module; the
model-ready token lived in two hooks, held together by a test asserting that they agreed.

Four rules every reader here keeps:

- **Every read is this session's own** (Statusline Repair ticket 20, from ticket 10's ruling Q6).
  Each reader is handed the payload's session id -- ``payload_session_id(hook_input)``, never the
  ambient chain -- and reads only that session's evidence: its PID files
  ``mcp-<wshash>-<sid>-<pid>.pid`` and its logs ``ivy-{mcp,lsp}-<ts>-<pid>.log``, both in
  :func:`session_log_dir`, the directory
  ``scripts/start-ivy-server.sh`` writes them to through the same ``resolve_log_dir``. Until 20
  every reader took the machine-wide ``/tmp/ivy-*-latest.log`` symlinks and any ``mcp-*.pid``: a
  symlink named whichever server started last on the machine (at 10's resolution a probe's, at 20's
  a peer session's), so every gate judged another session's server. A payload naming no session,
  or an id unsafe as a path component, reads nothing. A server whose launcher could not resolve its
  session (PID file ``mcp-<wshash>-unknown-<pid>.pid``, log in ``/tmp``) belongs to no session and is
  no session's evidence. An LSP log whose launcher took its id from the shared hint file (its head
  says ``(source: session file)``) borrowed that id -- the hint names the newest session, not
  necessarily this one -- and is no evidence either (ticket 20's ruling P1). The Language Server is
  joined to its session by the Claude Code process, not by the folder: a ``/clear`` starts a new
  session in the same process, and the Language Server it started keeps logging into the earlier
  session's folder, so its launcher leaves a pointer keyed by the Claude Code process that names
  the log (:func:`lsp_log_path`). A Language Server Serena started logs into the session's folder
  with no launcher line in its head, and is no ``lsp`` evidence either. **The sidecar port is
  read per workspace, by design** (ruling P2): the engine writes one ``ivy-mcp-<wshash>.port`` per
  workspace, and this session's own MCP server reads that same file to find the sidecar it delegates
  to (``ivy_lsp/mcp/server.py``), so this workspace's port -- hashed as this session's PID file names
  it -- is the one this session's calls go through.
- **Every log read is owner-gated, once, here.** The PID in a log's own name is its *owner*; a line
  in a log whose owner has exited describes a *previous* server (``session.log_owner_state``). The
  gate is tri-state (hook-tool-contract ticket 23, landed by 24): a definitely-dead owner's log is
  not read; an owner ``ps`` cannot see is *undetermined* and its log IS read, with
  ``owner="unknown"`` on the evidence so each hook can say so or decide otherwise. A log's *age* is
  metadata, not a read of what it says, so it is reported for a dead owner's log too; whether a
  caller may use it is the caller's rule (``indexing-ready.py`` refuses a dead owner's age for its
  startup grace).
- **Paths are resolved at call time, never at import.** ``IVY_OBSERVABILITY_DIR`` (through
  ``resolve_log_dir``) and ``IVY_LSP_RUNTIME_DIR`` (the engine's
  own runtime directory, where it writes the port file) are read inside each function. A hook is re-loaded per process but this module is imported once per process, so a
  path frozen at import would pin every later reader to the first caller's environment.
  ``IVY_MCP_LOG_PATH`` / ``IVY_LSP_LOG_PATH`` / ``IVY_MCP_PORT_GLOB`` were read here until
  ticket 20 and are not now: an override that pins a reader to one file skips the session lookup,
  so a test or wire probe using it proved nothing about it. Tests and probes seed a session's own
  files, and ``IVY_LSP_RUNTIME_DIR`` redirects the engine's port file and this reader together.
- **It removes duplicated code, not duplicated I/O.** ``health.py`` and ``indexing-ready.py`` fire in
  parallel, in separate processes, under one matcher; both still read the same files, and no cache
  here could dedupe across that boundary (ruled; do not build one).

``lib/freshness.py`` stays its own module: whether an offline index is usable is graded there, and
which verdicts count as usable is ``indexing-ready.py``'s policy.

**Scope: every hook that reads evidence, and not the two that sweep it.** ``workspace/detect.py``
kept its own path default, owner gate and a bare ``[MCP-READY]`` literal until ticket 22 moved it
here; ``test_no_hook_spells_a_token_inline`` (``tests/test_mcp_indexing.py``) now fails on any
hook that spells a token itself. ``cleanup/stale-pids.py`` / ``cleanup/ivy-lsp.py``
keep their own PID and log path constants -- they sweep those files rather than read evidence from
them. The launcher pointers are the exception: ``cleanup/stale-pids.py`` takes their names and
contents from here (:func:`lsp_pointers`, :func:`read_lsp_pointer`), because it removes a pointer
by what a reader here would trust.
"""
from __future__ import annotations

import json
import os
import re
import socket
import time
from collections import deque
from collections.abc import Mapping
from pathlib import Path
from types import ModuleType
from typing import Literal, NamedTuple

from lib.private_files import read_own_text


def _session() -> ModuleType:
    """``lib.hook_utils.session``, looked up at call time like the paths below.

    A module-level import would bind the ``session`` object that existed when this module was
    first imported. Anything that re-imports ``lib.hook_utils`` afterwards -- the test suite evicts
    it between tests -- would then leave this module calling a stale copy, and a patch on the live
    one (``pid_state``) would silently miss it, passing or failing by test order.
    """
    from lib.hook_utils import session

    return session


# --- The readiness sentinels -------------------------------------------------------------------
#
# The only contract between the engine and these hooks is a handful of strings in a log file, so
# each is written down ONCE, here, and pinned to the engine files that write them --
# ``ivy_lsp/mcp/server.py`` (pre-warm), ``ivy_lsp/mcp/startup.py`` and ``ivy_lsp/__main__.py``
# (``[MCP-READY]``, ``[MCP-FATAL]``), ``ivy_lsp/infra/engine_code.py`` (``[ENGINE]``) -- by
# ``tests/test_mcp_indexing.py::TestReadinessTokensMatchTheEngine``. Each asserts exactly one
# outcome (ticket 19); each closes with ``]``, which is what makes a substring match safe --
# ``[INDEX-PREWARM]`` cannot match inside a longer tag.
#
#   liveness  ``[MCP-READY]``  tools registered -- the server is up, NOT that it can answer
#             ``[MCP-FATAL]``  the server crashed
#   stage     ``[INDEX-MODEL-READY]`` / ``[INDEX-MODEL-FAILED]``  the model stage produced a value /
#             produced nothing, or raised. **Only these two say anything about a model.**
#             ``[INDEX-MODEL-DEADLINE]``  a model build passed its reporting deadline and runs on;
#             READY (after ``[INDEX-MODEL-LATE]``) or FAILED follows it. Read only for the bar's
#             ``model:building !`` (Statusline Repair ticket 52), never as readiness.
#             ``[INDEX-MODEL-SKIPPED]``  the model stage was not requested: logged
#             once, at the thread's start or by a start that defers the stored-index
#             load and starts no thread, so the model reads ``off`` at once and no
#             wait waits for it. It is never evidence that a model exists.
#             ``[INDEX-GRAPH-SKIPPED]`` is its graph twin, held here for the parity
#             pin alone: the bar has no graph segment, so nothing reads it.
#   thread    ``[MCP-PREWARM-SKIPPED]`` / ``-DONE]`` / ``-FAILED]``  exactly one per
#             start: nothing was requested and the stored-index load waits for the
#             first call that needs it / every REQUESTED stage produced a value / one
#             did not. DONE is logged with no model at all when model pre-warm is
#             switched off, so it is never model evidence.
#   start     ``[INDEX-PREWARM]``  a stage, or the thread, is starting -- never an outcome.
#   progress  ``[INDEX-PROGRESS] <phase> k/N``  the LSP's Phase 1 has taken k of N files through
#             ``scan`` (read and lexed) or ``merge`` (in the symbol table) -- written to the *LSP*
#             log by ``ivy_lsp/core/indexer/workspace_indexer.py`` (Statusline Repair ticket 21), at
#             most 21 lines a phase; never readiness, which is ``Indexed N files``.
#   engine    ``[ENGINE]``  which engine code the server runs, logged once at its start through
#             ``log_phase``: a sentence, then `` | `` and a JSON object (:func:`engine_phrase`).
#             Never readiness: it says what runs, not that it can answer.

MCP_READY_TOKEN = "[MCP-READY]"
MCP_FATAL_TOKEN = "[MCP-FATAL]"
MODEL_READY_TOKEN = "[INDEX-MODEL-READY]"
MODEL_FAILED_TOKEN = "[INDEX-MODEL-FAILED]"
MODEL_DEADLINE_TOKEN = "[INDEX-MODEL-DEADLINE]"
MODEL_SKIPPED_TOKEN = "[INDEX-MODEL-SKIPPED]"
GRAPH_SKIPPED_TOKEN = "[INDEX-GRAPH-SKIPPED]"
PREWARM_SKIPPED_TOKEN = "[MCP-PREWARM-SKIPPED]"
PREWARM_DONE_TOKEN = "[MCP-PREWARM-DONE]"
PREWARM_FAILED_TOKEN = "[MCP-PREWARM-FAILED]"
PREWARM_STARTED_TOKEN = "[INDEX-PREWARM]"
INDEX_PROGRESS_TOKEN = "[INDEX-PROGRESS]"
ENGINE_TOKEN = "[ENGINE]"

#: The keys of the engine line's JSON the evidence keeps; ``log_phase``'s ``call_id`` is dropped.
_ENGINE_KEYS = ("told", "mode", "commit", "uncommitted", "snapshot_error")

#: What ``log_phase`` puts between a line's message and its JSON.
_JSON_SEPARATOR = " | "

#: The whole progress line's shape after the token, as the engine logs it: ``<token> <phase>
#: <k>/<N>``, the phase one of the engine's ``SCAN_PHASE`` / ``MERGE_PHASE``.
_PROGRESS_RE = re.compile(re.escape(INDEX_PROGRESS_TOKEN) + r" (scan|merge) (\d+)/(\d+)")

#: Not a bracketed sentinel: the server's first log line, which is prose. It is read only to tell
#: "an MCP server has begun" from "nothing has started", never as readiness.
_STARTING_LINE = "Starting ivy-lsp MCP server"

# --- Paths (resolved at call time; defaults are cross-repo contracts) ---------------------------
#
# Each session's Session folder, its PID files and its logs, is written by
# ``scripts/start-ivy-server.sh``; dead PID files are swept by ``cleanup/stale-pids.py``. Tests and
# wire probes redirect ``IVY_OBSERVABILITY_DIR`` so they never read or touch the live tree's
# sessions.

#: A session id this module will join into a path or a file-name pattern. ``payload_session_id``
#: rejects only the absent spellings, so the rule the statusline's per-session files apply to the id
#: (``statusline_cache/paths.py``'s ``_VALID_PATH_COMPONENT_RE``) is applied here too.
_SAFE_SESSION_ID = re.compile(r"^[A-Za-z0-9_-]+$")

#: A server log as the launcher names it: ``ivy-<mode>-<ts>-<pid>.log``. The timestamp is
#: ``%Y-%m-%dT%H%M%S``, so a name sort is a start-time sort. The PID is the launcher's ``$$`` -- the
#: same number the PID file's NAME carries; the file's CONTENT is overwritten with the engine's own
#: PID when the launcher runs it under ``uvx`` (``ivy_lsp/__main__.py::_overwrite_pid_file``), so a
#: log is joined to its PID file by the name, never by the content.
_LOG_NAME = {
    "mcp": re.compile(r"^ivy-mcp-.+-(\d+)\.log$"),
    "lsp": re.compile(r"^ivy-lsp-.+-(\d+)\.log$"),
}


def _usable(session_id: str | None) -> str | None:
    """``session_id`` when it names a session and is safe as a path component, else None."""
    if session_id and _SAFE_SESSION_ID.match(session_id):
        return session_id
    return None


def session_log_dir(session_id: str | None) -> Path | None:
    """The session's observability directory, where the launcher writes its servers' logs.

    Args:
        session_id: The payload's session id (``payload_session_id``), or None.

    Returns:
        ``<sessions_root>/<session_id>`` -- the directory ``scripts/start-ivy-server.sh`` writes
        to, which it names through ``resolve_log_dir``; ``lib.side_state.sessions_root`` is that
        function's parent, read through the one module allowed to resolve a per-session root
        (``tests/test_side_state_seam.py``) -- or None when the payload named no session, or named
        one that is not a safe path component.
    """
    sid = _usable(session_id)
    if sid is None:
        return None
    from lib.side_state import sessions_root

    return sessions_root() / sid


def _session_logs(session_id: str | None, mode: str) -> list[Path]:
    """This session's ``ivy-<mode>-*-<pid>.log`` files, oldest first by the name's timestamp."""
    directory = session_log_dir(session_id)
    if directory is None:
        return []
    try:
        names = os.listdir(directory)
    except OSError:
        return []
    return sorted(directory / n for n in names if _LOG_NAME[mode].match(n))


def _log_pid(path: Path, mode: str) -> int:
    """The PID in a session log's name (the caller already matched it against ``_LOG_NAME``)."""
    match = _LOG_NAME[mode].match(path.name)
    return int(match.group(1)) if match else -1


def mcp_log_path(session_id: str | None) -> Path | None:
    """This session's MCP log.

    A session holds one log per server it started; a restart leaves the old one beside the new.
    The log read is the newest written by a server one of this session's PID files names -- by the
    PID in the PID file's name -- else the newest by name (a server whose PID file is gone still
    wrote the latest lines).

    Args:
        session_id: The payload's session id, or None.

    Returns:
        The log's path, or None when the session has no MCP log or no usable id was given.
    """
    logs = _session_logs(session_id, "mcp")
    if not logs:
        return None
    named = {pid for _, pid in (_pid_file_parts(pf, session_id) for pf in _mcp_pid_files(session_id))}
    owned = [p for p in logs if _log_pid(p, "mcp") in named]
    return (owned or logs)[-1]


#: How the launcher records where its session id came from, in the first lines of its log
#: (``scripts/start-ivy-server.sh``: ``Session id resolved: <id> (source: <source>)``).
_BORROWED_ID_LINE = "(source: session file)"

#: How many leading lines are searched for that record; the launcher writes it within its first few.
_HEAD_LINES = 40


def _borrowed_id(path: Path) -> bool:
    """Whether a log's launcher took its session id from the shared hint file.

    The hint, ``/tmp/ivy-session-<hash>.id``, names the most recently started session. The LSP that
    ``.lsp.json`` launches is handed no Claude session variable, so when it falls back to that hint
    it can file its log in a PEER's session directory (Statusline Repair ticket 20, ruling P1).
    """
    try:
        with open(path, "r", errors="replace") as f:
            for _, line in zip(range(_HEAD_LINES), f):
                if "Session id resolved" in line and _BORROWED_ID_LINE in line:
                    return True
    except OSError:
        return False
    return False


def _born_before(path: Path, instant: float) -> bool:
    """Whether ``path`` was created before ``instant`` (epoch seconds).

    Birth, not modification: a previous launch's LSP that outlived its Claude Code process keeps
    writing its log (Statusline Repair ticket 27's lesson: a file-time check reads
    ``st_birthtime``). ``st_mtime`` stands in where the platform keeps no birth time. An
    unreadable file is not called a previous launch's.
    """
    try:
        stat = path.stat()
    except OSError:
        return False
    born = getattr(stat, "st_birthtime", None)
    return (born if born is not None else stat.st_mtime) < instant


def _this_launch_lsp_logs(session_id: str | None) -> list[Path]:
    """This session's ``ivy-lsp-*`` logs, less any a previous launch of it wrote.

    Statusline Repair ticket 48, plan-time rulings P2 and P3. A ``--resume`` keeps the session id,
    and since 61 joined the ``.lsp.json`` LSP to its session the previous launch's LSP log is this
    session's by name: its owner dead, it read ``down`` until Claude Code relaunched the LSP (61's
    addendum), and a previous launch's orphan that kept running read ``ready``. A log born before
    this Claude Code process started (:func:`lib.hook_utils.session.claude_launch_start`) is that
    launch's and counts as no log. With no start -- no record of the hook's parent naming this
    session -- every log counts, as before 48. The MCP logs are not filtered: 35's first look
    (:func:`mcp_files`) and the PID files already tell a previous launch's MCP server apart.
    """
    logs = _session_logs(session_id, "lsp")
    if not logs:
        return logs
    began = _session().claude_launch_start(session_id)
    if began is None:
        return logs
    return [p for p in logs if not _born_before(p, began)]


#: How the ``.lsp.json`` launcher records the session it serves, in the first lines of its log. A
#: Language Server Serena started writes no such line (its engine logs ``Session id pinned``).
_LAUNCHER_ID_LINE = "[ivy-lsp] Session id resolved: "


def _launcher_written(path: Path) -> bool:
    """Whether the ``.lsp.json`` launcher wrote this log, under an id it did not borrow.

    Its head carries ``[ivy-lsp] Session id resolved: <id> (source: <source>)`` with any source but
    the shared hint file (:func:`_borrowed_id`). A Language Server Serena started logs into the
    session's folder too, under the id Serena hands it, and is not this session's Claude Code
    Language Server.
    """
    try:
        with open(path, "r", errors="replace") as f:
            for _, line in zip(range(_HEAD_LINES), f):
                if _LAUNCHER_ID_LINE in line:
                    return _BORROWED_ID_LINE not in line
    except OSError:
        return False
    return False


#: The pointer the ``.lsp.json`` launcher leaves for the Claude Code process that started it
#: (``write_lsp_pointer`` in ``scripts/workspace-common.sh``): one per process and workspace, in
#: :func:`port_dir`, beside the engine's per-session port files.
LSP_POINTER_NAME = "ivy-lsp-{ws_hash}-{claude_pid}.pointer"
_LSP_POINTER_RE = re.compile(r"^ivy-lsp-[0-9a-f]+-(\d+)\.pointer$")


def lsp_pointer_path(ws_hash: str, claude_pid: int) -> Path:
    """The pointer the launcher leaves for Claude Code process ``claude_pid`` in one workspace.

    Args:
        ws_hash: The workspace hash, as this session's PID files carry it.
        claude_pid: The Claude Code process the Language Server is a child of.

    Returns:
        ``<port_dir>/ivy-lsp-<ws_hash>-<claude_pid>.pointer``, read from the environment per call.
    """
    return port_dir() / LSP_POINTER_NAME.format(ws_hash=ws_hash, claude_pid=claude_pid)


def lsp_pointers() -> list[tuple[Path, int]]:
    """Every launcher pointer in :func:`port_dir`, of any workspace, with the pid in its name.

    Returns:
        ``(path, claude_pid)`` pairs sorted by path; empty when the directory cannot be read.
    """
    directory = port_dir()
    try:
        names = os.listdir(directory)
    except OSError:
        return []
    found: list[tuple[Path, int]] = []
    for name in sorted(names):
        match = _LSP_POINTER_RE.match(name)
        if match:
            found.append((directory / name, int(match.group(1))))
    return found


class LspPointer(NamedTuple):
    """What a launcher pointer says."""

    #: The ``procStart`` of the record of the Claude Code process it was written for.
    started: str
    #: The Language Server's log.
    log: Path


def read_lsp_pointer(path: Path) -> LspPointer | None:
    """Read a launcher pointer's two lines, ``procStart=<start>`` and ``log=<path>``.

    Args:
        path: The pointer.

    Returns:
        The :class:`LspPointer`, or None when the file is missing or unreadable, is not the
        user's own (any user can write to the runtime directory) or lacks a line.
    """
    try:
        text = read_own_text(path)
    except OSError:
        return None
    fields = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    started = " ".join(fields.get("procStart", "").split())
    log = fields.get("log", "").strip()
    if not started or not log:
        return None
    return LspPointer(started, Path(log))


def _pointed_lsp_log(session_id: str | None) -> Path | None:
    """The log this Claude Code process's pointer names, when the pointer is trusted.

    Trusted when it was written for this process: the start it carries is the ``procStart`` of the
    record of the reader's own parent, which is alive by construction, so no ``ps`` is spent. The
    record's session id is not compared, since a ``/clear`` changes it inside the process. The log
    must exist and be named as the launcher names one; whether its owner lives is the caller's gate.
    """
    ws_hash = session_workspace_hash(session_id)
    if ws_hash is None:
        return None
    pid = os.getppid()
    pointer = read_lsp_pointer(lsp_pointer_path(ws_hash, pid))
    if pointer is None or _session().claude_record_start(pid) != pointer.started:
        return None
    if not _LOG_NAME["lsp"].match(pointer.log.name) or not pointer.log.is_file():
        return None
    return pointer.log


def lsp_log_path(session_id: str | None) -> Path | None:
    """This session's LSP log: the log of the Language Server this Claude Code process started.

    Found two ways, in this order:

    1. **The pointer its launcher left** (:func:`lsp_pointer_path`), when it is trusted
       (:func:`_pointed_lsp_log`). A ``/clear`` starts a new session inside the same Claude Code
       process, and the Language Server keeps logging into the earlier session's folder; the
       pointer names that log wherever it sits.
    2. **Else this session's own folder**: this launch's newest ``ivy-lsp-*-<pid>.log`` that the
       ``.lsp.json`` launcher wrote under an id it did not borrow (:func:`_launcher_written`). A
       log a previous launch wrote does not count (:func:`_this_launch_lsp_logs`, Statusline
       Repair ticket 48), and neither does the log of a Language Server Serena started.

    The Claude Code process is this process's parent: every hook is a direct child of it.

    Args:
        session_id: The payload's session id, or None.

    Returns:
        The log's path, or None when no usable id was given or neither way finds a log.
    """
    if _usable(session_id) is None:
        return None
    pointed = _pointed_lsp_log(session_id)
    if pointed is not None:
        return pointed
    own = [p for p in _this_launch_lsp_logs(session_id) if _launcher_written(p)]
    return own[-1] if own else None


def port_dir() -> Path:
    """Where the engine writes its sidecar port file: its runtime directory.

    ``IVY_LSP_RUNTIME_DIR`` is the engine's own variable (``ivy_lsp/infra/config.py``'s
    ``runtime_dir``), so one variable redirects the writer and this reader together.

    Returns:
        The path, read from the environment on every call.
    """
    return _session().runtime_dir()


def _age_s(path: Path) -> float:
    """Seconds since ``path`` was last written, or infinity when it cannot be stat'ed."""
    try:
        return time.time() - path.stat().st_mtime
    except OSError:
        return float("inf")


# --- Quoting a log line ---------------------------------------------------------------------

#: Ceiling on a quoted log line: a log line has no length contract, and a quoted one reaches the
#: model through ``indexing-wait.py``'s status line and ``additionalContext``.
QUOTED_LINE_CAP = 200

#: Every sub-0x20 character that is NOT whitespace (NUL..BS, SO..US -- ``\x1b`` lives there). They
#: carry no reading and several drive a terminal, so they are removed outright. The five whitespace
#: controls are left to ``_WHITESPACE_RUN``, which turns each run into one space: removing them
#: instead would weld the tokens they separate (a ``\r`` between "files" and a second clause once
#: yielded "filesGOTCHA").
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0e-\x1f]")
_WHITESPACE_RUN = re.compile(r"\s+")


def sanitise(line: str) -> str:
    """Render one raw log line safe to interpolate into model-facing text.

    Sanitising at the read is what makes every caller safe at once; sanitising at each call site is
    what once left a raw line reaching the model.

    Args:
        line: One line, as read from a log.

    Returns:
        The line with non-whitespace control characters removed, every whitespace run collapsed to
        one space, stripped, and capped at :data:`QUOTED_LINE_CAP` characters with a trailing ``…``
        when cut -- so at most 201 characters.
    """
    cleaned = _WHITESPACE_RUN.sub(" ", _CONTROL_CHARS.sub("", line)).strip()
    if len(cleaned) > QUOTED_LINE_CAP:
        return cleaned[:QUOTED_LINE_CAP] + "…"
    return cleaned


# --- Kinds ------------------------------------------------------------------------------------

#: A log's owner, as ``session.log_owner_state`` reads it: ``none`` is "no ownership evidence" (a
#: plain file, or a symlink whose target names no PID), not "no owner".
OwnerState = Literal["alive", "dead", "unknown", "none"]

PidState = Literal["alive", "dead", "unknown", "none"]
PortState = Literal["reachable", "closed", "stale", "none"]
ModelState = Literal["ready", "failed", "off"]
PrewarmState = Literal["skipped", "done", "failed", "started"]


class PidEvidence(NamedTuple):
    """What the ``mcp-*.pid`` files say about the MCP process (ticket 20's tri-state, aggregated).

    ``state``:
        ``alive``   -- at least one PID file names a live process (the scan stops there).
        ``dead``    -- every readable PID file names a process ``ps`` found gone.
        ``unknown`` -- none alive and at least one whose liveness ``ps`` could not establish (it hung
                       or could not run). *Undetermined*, never dead.
        ``none``    -- no readable PID file at all.

    The three lists hold full paths, so a hook that rules a file garbage can act on it.
    """

    state: PidState
    alive: list[str]
    dead: list[str]
    unknown: list[str]


class PortEvidence(NamedTuple):
    """What the sidecar port file says (``reachable | closed | stale | none``), and what was read.

    ``closed`` is a port file fresher than :data:`STALE_PORT_AGE_S` whose port refuses a connection
    (its sidecar is gone); ``stale`` is an older one that also refuses. The age is the file's own,
    counted from its mtime, which the sidecar sets when it starts serving. ``none`` is no port
    file, or one that cannot be read -- stdio mode, no evidence.

    ``port_number`` is the port the file held and ``mtime_ns`` the ``st_mtime_ns`` its age was
    taken from, so a caller that acts on the file afterwards can tell whether it was rewritten in
    between. Both are ``None`` on ``none``, and ``mtime_ns`` is ``None`` when the file could not be
    stat'ed.
    """

    state: PortState
    port_file: str | None
    port_number: int | None = None
    mtime_ns: int | None = None


class McpLogEvidence(NamedTuple):
    """What the MCP server's own log says, owner-gated.

    ``exists`` and ``age_s`` are file metadata and are reported whoever wrote the file. Every other
    field is read from the log's *content* and is empty unless ``readable`` -- the content was read:
    the file exists, its ``owner`` is not definitely ``dead`` (an ``unknown`` owner's log IS read,
    ticket 23), and opening it did not fail.

    ``model_late`` is an ``[INDEX-MODEL-DEADLINE]`` with no READY or FAILED after it: a model build
    past its reporting deadline and still running (Statusline Repair ticket 52).

    ``engine`` is the JSON object the server's last ``[ENGINE]`` line ends with, cut to the keys
    ``told``, ``mode``, ``commit``, ``uncommitted`` and ``snapshot_error`` (those it carries), its
    text sanitised; None when the log has no such line, or the last one carries no JSON object with
    a boolean ``told``. :func:`engine_phrase` says it in words.
    """

    exists: bool
    readable: bool
    owner: OwnerState
    age_s: float
    starting: bool
    tools_registered: bool
    fatal_line: str
    model: ModelState | None
    prewarm: PrewarmState | None
    model_late: bool = False
    engine: dict[str, object] | None = None


class LspLogEvidence(NamedTuple):
    """What the LSP server's log says, owner-gated: its last ``Indexed N files`` line, sanitised.

    ``readable`` and ``owner`` mean what they mean on :class:`McpLogEvidence`. ``progress`` is the
    last well-formed ``[INDEX-PROGRESS] <phase> k/N`` as ``(phase, k, N)``, or None (Statusline
    Repair ticket 21).
    """

    exists: bool
    readable: bool
    owner: OwnerState
    age_s: float
    indexed_line: str
    progress: tuple[str, int, int] | None = None
    #: True when the session has no LSP log of its own but holds logs whose launcher borrowed the
    #: id from the shared hint (Statusline Repair 61): an LSP may run that cannot be attributed.
    borrowed: bool = False


class LogTail(NamedTuple):
    """The last lines of the MCP log, owner-gated, with the log's age (callers apply their own).

    ``owner`` is the log's owner state; ``lines`` is empty only when it is ``dead`` (or the file is
    missing or unreadable), so a caller can mark lines whose owner is ``unknown``.
    """

    lines: list[str]
    age_s: float
    owner: OwnerState


# --- Readers ----------------------------------------------------------------------------------


def _mtime(path: str) -> float:
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


def own_pid_file(session_id: str) -> re.Pattern[str]:
    """The name of this session's PID files, ``mcp-<wshash>-<sid>-<pid>.pid``, anchored.

    Anchored on the whole name: a substring glob ``mcp-*-<sid>-*.pid`` -- or a suffix test on the
    stem -- would take a session whose id extends this one's (``abc-def`` for ``def``).

    The one rule for "this PID file is this session's MCP server": the readiness readers here and
    the SessionEnd kill decision (``cleanup/ivy-lsp.py::_owned_by_session``, Statusline Repair
    ticket 32, plan-time ruling P1) both call it, so the two cannot disagree on which server a
    session owns.

    Args:
        session_id: A usable session id (the caller has already refused an absent one).

    Returns:
        The compiled pattern; group 1 is the workspace hash, group 2 the launcher PID.
    """
    return re.compile(rf"^mcp-([0-9a-f]{{12}})-{re.escape(session_id)}-(\d+)\.pid$")


def _pid_file_parts(path: str, session_id: str | None) -> tuple[str, int]:
    """The workspace hash and the launcher PID a PID file's NAME carries (``("", -1)`` if none)."""
    sid = _usable(session_id)
    match = own_pid_file(sid).match(os.path.basename(path)) if sid else None
    return (match.group(1), int(match.group(2))) if match else ("", -1)


def _mcp_pid_files(session_id: str | None) -> list[str]:
    """This session's ``mcp-<wshash>-<sid>-<pid>.pid`` files, oldest first by mtime."""
    sid = _usable(session_id)
    if sid is None:
        return []
    own = own_pid_file(sid)
    directory = session_log_dir(sid)
    try:
        names = os.listdir(directory)
    except OSError:
        return []
    return sorted((str(directory / n) for n in names if own.match(n)), key=lambda p: (_mtime(p), p))


#: Any PID file the launcher writes, ``<mode>-<wshash>-<tag>-<pid>.pid``; group 1 is the hash.
_ANY_PID_FILE = re.compile(r"^(?:mcp|lsp)-([0-9a-f]{12})-.+-\d+\.pid$")


def root_workspace_hash(root: str | os.PathLike[str]) -> str:
    """The hash the launcher puts in a PID file's name for ``root``: its real path, no trailing slash.

    Args:
        root: A workspace root.

    Returns:
        Twelve hex characters.
    """
    return _session().workspace_hash(str(Path(root).resolve()))


def pid_files_under(sessions: Path, *, workspace_hash: str | None = None) -> list[Path]:
    """Every PID file in the Session folders directly under ``sessions``, sorted by path.

    The walk of a whole-directory reader: each folder's top level, skipping the ``by-start`` index,
    symlinks and plain files, as the folder-cap sweep walks them.

    Args:
        sessions: A sessions directory (``lib.side_state.sessions_root()``, or a root's own
            ``.observability/sessions``); absent or unreadable reads as empty.
        workspace_hash: When given, only files whose name carries this hash.

    Returns:
        The files' paths.
    """
    try:
        folders = sorted(sessions.iterdir())
    except OSError:
        return []
    found: list[Path] = []
    for folder in folders:
        if folder.name == "by-start" or folder.is_symlink() or not folder.is_dir():
            continue
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            continue
        for name in names:
            match = _ANY_PID_FILE.match(name)
            if match and (workspace_hash is None or match.group(1) == workspace_hash):
                found.append(folder / name)
    return found


def mcp_pids(session_id: str | None) -> PidEvidence:
    """Read this session's ``mcp-*.pid`` files' liveness by ``session.pid_state`` (tri-state, 2 s ``ps``).

    Stops at the first live process: one is enough for every reader, and each further ``ps`` can
    cost up to its 2 s guard inside a hook budget of 5.

    Args:
        session_id: The payload's session id, or None (no PID file is then this session's).

    Returns:
        The aggregated :class:`PidEvidence`.
    """
    alive: list[str] = []
    dead: list[str] = []
    unknown: list[str] = []
    for pf in _mcp_pid_files(session_id):
        pid = _session().read_pid_file(pf)
        if pid is None:
            continue
        state = _session().pid_state(pid)
        if state == "alive":
            alive.append(pf)
            return PidEvidence("alive", alive, dead, unknown)
        (dead if state == "dead" else unknown).append(pf)
    if unknown:
        return PidEvidence("unknown", alive, dead, unknown)
    if dead:
        return PidEvidence("dead", alive, dead, unknown)
    return PidEvidence("none", alive, dead, unknown)


#: The command of an ivy-tools server, as its launcher or as what the launcher became.
_MCP_SERVER_COMMAND_RE = re.compile(
    r"start-ivy-server\.sh\s+--mode\s+mcp\b|\bivy_lsp\b.*\s--mcp\b"
)


def _ancestors(rows: Mapping[str, tuple[str, str]], pid: str) -> list[str]:
    """The processes above ``pid`` in a process table, the nearest first; process 0 is none."""
    above: list[str] = []
    while pid in rows:
        pid = rows[pid][0]
        if pid == "0" or pid in above:
            break
        above.append(pid)
    return above


def mcp_server_gone(session_id: str | None) -> bool:
    """Whether it is certain that this session has no ivy-tools server running.

    A session with no live PID file of its own can still have a working server: a
    ``/clear`` starts a new session, and the server keeps the files of the one it was
    started in; a launch that resolved no session id writes none. So the process table is
    asked too. Claude Code starts its servers and every hook, itself or through shells and
    wrappers, so a server that has an ancestor in common with this hook may be this session's.
    The nearest Claude Code above a server started it, and what stands above that one, such as
    a terminal with several sessions, says nothing. Where the chain above a server breaks off
    before one, because a process is missing from the table, that cannot be told. A PID file
    counts by the command its process has in the table, because a server that died leaves its
    number to another program. Process 1 is above everything, and counts
    only where it is Claude Code itself, as in a container. Claude Code is told by the record
    it keeps of each of its processes. One that clears a server must also carry the start of
    the live process, because a process that crashed leaves its record to whoever gets its pid.

    Args:
        session_id: The payload's session id, or None.

    Returns:
        True when no PID file of the session names a running server and no such server of this
        Claude Code runs. False when one does, and whenever that cannot be told: a ``ps`` that
        does not answer or does not show this process's own parent, no Claude Code found above
        this process, or a gap in the chain above a server.
    """
    rows = _session().process_table()
    parent = str(os.getppid())
    if rows is None or parent not in rows:
        return False
    for pid_file in _mcp_pid_files(session_id):
        _ppid, command = rows.get(str(_session().read_pid_file(pid_file)), ("", ""))
        if _MCP_SERVER_COMMAND_RE.search(command):
            return False
    ours = {parent, *_ancestors(rows, parent)}
    claude = {pid for pid in ours if _session().claude_record_start(int(pid))}
    if not claude:
        return False
    if "1" not in claude:
        ours.discard("1")
    for server, (_ppid, command) in rows.items():
        if _MCP_SERVER_COMMAND_RE.search(command):
            above = _ancestors(rows, server)
            for pid in above:
                if pid in ours:
                    return False
                if _session().read_claude_session_record(int(pid)):
                    break
            else:
                if above and above[-1] != "1" and above[-1] not in rows:
                    return False
    return True


class McpFiles(NamedTuple):
    """This session's MCP evidence files as they stood when listed: full paths, no liveness read."""

    pid_files: frozenset[str]
    logs: frozenset[str]


def mcp_files(session_id: str | None) -> McpFiles:
    """List this session's ``mcp-*.pid`` files and ``ivy-mcp-*.log`` logs, spending no ``ps``.

    The startup wait takes this list once, before its grace (Statusline Repair ticket 35, plan-time
    ruling P1). A ``--resume`` reuses the session id, so the previous launch's PID file and log are
    this session's by name; a listed file whose process is definitely dead is that launch's
    leftover, and only a file the list did not hold, or one whose process is alive or undetermined,
    speaks for this launch's server.

    Args:
        session_id: The payload's session id, or None (no file is then this session's).

    Returns:
        The :class:`McpFiles`; both sets empty when no usable id was given.
    """
    return McpFiles(
        frozenset(_mcp_pid_files(session_id)),
        frozenset(str(p) for p in _session_logs(session_id, "mcp")),
    )


def mcp_pid_start_time(session_id: str | None) -> float | None:
    """This session's newest ``mcp-*.pid`` file's mtime: its server's start-time floor, or ``None``.

    The launcher writes the PID file at start-up, so a log line older than this came from a
    previous server.

    Args:
        session_id: The payload's session id, or None.

    Returns:
        The mtime as a POSIX timestamp, or ``None`` when this session has no PID file or it cannot
        be read.
    """
    files = _mcp_pid_files(session_id)
    if not files:
        return None
    try:
        return os.path.getmtime(files[-1])
    except OSError:
        return None


#: A port file older than this whose port refuses a connection is stale. The age counts from the
#: file's mtime, which its sidecar sets when it starts serving.
STALE_PORT_AGE_S = 120

#: One connect attempt, short enough to stay inside a PreToolUse hook's budget.
_CONNECT_TIMEOUT_S = 1.5


def session_workspace_hash(session_id: str | None) -> str | None:
    """The workspace hash this session's server runs under.

    Read from this session's newest PID file name -- the hash the launcher computed for the root it
    detected -- else computed as the engine and the launcher compute it: ``workspace_hash`` of the
    Workspace root's real path, no trailing slash (ticket 20, ruling P2).

    Args:
        session_id: The payload's session id, or None.

    Returns:
        Twelve hex characters, or None when no usable id was given or no workspace root resolves.
    """
    if _usable(session_id) is None:
        return None
    files = _mcp_pid_files(session_id)
    if files:
        return _pid_file_parts(files[-1], session_id)[0]
    from lib.hook_utils import launcher_workspace_root

    root = launcher_workspace_root()
    if root is None:
        return None
    return root_workspace_hash(root)


def sidecar_port(session_id: str | None) -> PortEvidence:
    """Test this workspace's MCP sidecar TCP port, ``<port_dir>/ivy-mcp-<wshash>.port``.

    **Per workspace, by design** (Statusline Repair ticket 20, ruling P2). The engine writes one port
    file per workspace and every sidecar host of that workspace overwrites it, last writer wins
    (``ivy_lsp/mcp/sidecar.py``); this session's own MCP server reads that same file to find the
    sidecar it delegates to (``ivy_lsp/mcp/server.py``). So it names the sidecar this session's
    calls go through. Until 20 the reader took the first ``/tmp/ivy-mcp-*.port`` of ANY workspace.

    Args:
        session_id: The payload's session id, or None (no workspace is then this session's).

    Returns:
        The :class:`PortEvidence`. Nothing is unlinked here, ``stale`` included.
    """
    ws_hash = session_workspace_hash(session_id)
    if ws_hash is None:
        return PortEvidence("none", None)
    port_file = str(port_dir() / f"ivy-mcp-{ws_hash}.port")
    if not os.path.isfile(port_file):
        return PortEvidence("none", None)
    try:
        port = int(read_own_text(Path(port_file)).strip())
    except (OSError, ValueError):
        return PortEvidence("none", port_file)
    # Aged BEFORE the connect, as health.py always did: the connect can take its whole 1.5 s, and
    # measuring after it would move the stale/closed boundary by that much.
    try:
        mtime_ns: int | None = os.stat(port_file).st_mtime_ns
    except OSError:
        mtime_ns = None
    age_s = float("inf") if mtime_ns is None else time.time() - mtime_ns / 1e9
    reachable = False
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(_CONNECT_TIMEOUT_S)
            reachable = sock.connect_ex(("127.0.0.1", port)) == 0
    except OverflowError:
        # A port file holding a number outside 0-65535 is not a port: no evidence, like an
        # unreadable file. It used to raise into health.py's crash guard.
        return PortEvidence("none", port_file)
    except OSError:
        pass
    if reachable:
        return PortEvidence("reachable", port_file, port, mtime_ns)
    if age_s > STALE_PORT_AGE_S:
        return PortEvidence("stale", port_file, port, mtime_ns)
    return PortEvidence("closed", port_file, port, mtime_ns)


def log_owner(path: Path | None) -> OwnerState:
    """A server log's owner state, or ``none`` for no log (no ``ps`` spent on it).

    The owner is the PID in the log's name (``_LOG_NAME``), read through ``log_owner_state``.
    Public since Statusline Repair ticket 35: the startup wait asks it of a log its first look
    listed, which counts only while its owner is not definitely dead (plan-time ruling P1).

    Args:
        path: A log path, or None.

    Returns:
        ``alive`` / ``dead`` / ``unknown``, or ``none`` when there is no such file.
    """
    if path is None or not path.is_file():
        return "none"
    return _session().log_owner_state(path)


def mcp_log(session_id: str | None) -> McpLogEvidence:
    """Read this session's MCP log once and report every sentinel it carries, owner-gated.

    One pass over the file rather than one scan per token: the log reaches several
    megabytes on a long-lived server, and this runs inside a hook budget.

    Args:
        session_id: The payload's session id, or None (there is then no log to read).

    Returns:
        The :class:`McpLogEvidence`; every content field empty when the log is not readable.
    """
    path = mcp_log_path(session_id)
    exists = path is not None and path.is_file()
    age_s = _age_s(path) if path is not None and exists else float("inf")
    owner = log_owner(path)
    if path is None or not exists or owner == "dead":
        return McpLogEvidence(exists, False, owner, age_s, False, False, "", None, None)

    starting = tools_registered = model_ready = model_failed = model_late = False
    model_skipped = False
    prewarm_started = False
    thread: PrewarmState | None = None
    fatal = ""
    engine_line = ""
    try:
        with open(path, "r", errors="replace") as f:
            for line in f:
                if _STARTING_LINE in line:
                    starting = True
                if MCP_READY_TOKEN in line:
                    tools_registered = True
                if MCP_FATAL_TOKEN in line:
                    fatal = line.rstrip()
                if MODEL_READY_TOKEN in line:
                    model_ready = True
                    model_late = False
                if MODEL_FAILED_TOKEN in line:
                    model_failed = True
                    model_late = False
                if MODEL_DEADLINE_TOKEN in line:
                    model_late = True
                if MODEL_SKIPPED_TOKEN in line:
                    model_skipped = True
                if PREWARM_SKIPPED_TOKEN in line:
                    thread = "skipped"
                elif PREWARM_DONE_TOKEN in line:
                    thread = "done"
                elif PREWARM_FAILED_TOKEN in line:
                    thread = "failed"
                if PREWARM_STARTED_TOKEN in line:
                    prewarm_started = True
                if ENGINE_TOKEN in line:
                    engine_line = line
    except OSError:
        return McpLogEvidence(exists, False, owner, age_s, False, False, "", None, None)

    # A READY token anywhere wins over a FAILED one: a model that exists is the answer to "is there
    # a model", whatever an earlier stage attempt logged. The thread's outcome, when it has one,
    # supersedes "started" -- a thread that has FINISHED is not in progress. The thread-level
    # ``[MCP-PREWARM-FAILED]`` never makes ``model`` "failed": a thread fails when ANY requested
    # stage does (the graph stage included), and only the stage-level MODEL tokens speak for a model.
    # A stage that was not requested reads "off" below both: a tool call may still build the model
    # later, and a build that lands past its deadline logs READY (or FAILED) like any other.
    model: ModelState | None = (
        "ready"
        if model_ready
        else ("failed" if model_failed else ("off" if model_skipped else None))
    )
    prewarm: PrewarmState | None = thread or ("started" if prewarm_started else None)
    return McpLogEvidence(
        exists,
        True,
        owner,
        age_s,
        starting,
        tools_registered,
        sanitise(fatal),
        model,
        prewarm,
        model_late,
        engine=_engine_report(engine_line) if engine_line else None,
    )


def _engine_report(line: str) -> dict[str, object] | None:
    """The JSON object an ``[ENGINE]`` line ends with, cut to :data:`_ENGINE_KEYS`, or None.

    The message before the JSON may itself hold `` | `` -- a snapshot error is quoted in it, and
    the error is free text -- so no single split finds the JSON. The text after each `` | `` is
    tried, left to right, and the first that parses whole as a JSON object is the line's tail: the
    JSON is what the line ends with, so a remainder starting earlier carries the tail as extra text
    and does not parse. Kept only when its ``told`` is a boolean; its text is sanitised, because the
    phrase built from it reaches the model.
    """
    rest = line.split(ENGINE_TOKEN, 1)[1]
    at = rest.find(_JSON_SEPARATOR)
    while at != -1:
        try:
            report = json.loads(rest[at + len(_JSON_SEPARATOR) :])
        except ValueError:
            report = None
        if isinstance(report, dict):
            if not isinstance(report.get("told"), bool):
                return None
            return {
                key: sanitise(value) if isinstance(value, str) else value
                for key, value in report.items()
                if key in _ENGINE_KEYS
            }
        at = rest.find(_JSON_SEPARATOR, at + 1)
    return None


def engine_phrase(engine: Mapping[str, object]) -> str:
    """The words both SessionStart hooks say for the engine code this session's MCP server runs.

    The one owner of that wording: ``workspace/detect.py``'s ``Engine:`` clause and
    ``mcp/indexing-wait.py``'s `` Engine:`` phrase both call it, with what :func:`mcp_log` read
    from the server's own start-up line -- never from a hook's environment, and never from the
    launcher's own lines.

    Args:
        engine: The ``engine`` of :class:`McpLogEvidence`.

    Returns:
        ``pinned <commit7> (<n> uncommitted engine file(s) not running)``; ``LIVE by choice at
        <commit7> (<n> uncommitted engine file(s) running)``; ``LIVE (snapshot failed: <error>) at
        <commit7> (<n> uncommitted engine file(s) running)``; ``told an unrecognised mode
        '<mode>'``; ``told without a mode``; or ``not told (started without the launcher's engine
        variables)``. A count that is not a whole number reads ``(uncommitted engine files:
        unknown)``, a missing commit ``an unknown commit``, and a missing error ``reason not
        reported``.
    """
    if not engine.get("told"):
        return "not told (started without the launcher's engine variables)"
    mode = engine.get("mode")
    if mode is None:
        return "told without a mode"
    commit = engine.get("commit")
    commit7 = commit[:7] if isinstance(commit, str) and commit else None
    count = engine.get("uncommitted")
    known = isinstance(count, int) and not isinstance(count, bool)

    def files(state: str) -> str:
        if known:
            return f"{count} uncommitted engine file(s) {state}"
        return "uncommitted engine files: unknown"

    if mode == "pinned":
        return f"pinned {commit7 or 'at an unknown commit'} ({files('not running')})"
    at = commit7 or "an unknown commit"
    if mode == "live-optin":
        return f"LIVE by choice at {at} ({files('running')})"
    if mode == "live-fallback":
        reason = engine.get("snapshot_error") or "reason not reported"
        return f"LIVE (snapshot failed: {reason}) at {at} ({files('running')})"
    return f"told an unrecognised mode '{mode}'"


def model_status(mcp: McpLogEvidence) -> str:
    """``"ready"`` / ``"failed"`` / ``"building"`` / ``"off"`` / ``""`` for this session's model.

    Moved here from ``mcp/indexing-wait.py``'s ``_model_status`` (Statusline Repair ticket 52), so
    the startup wait's ``Model:`` phrase and the bar's ``model`` section read one rule. Owner-gated
    through :func:`mcp_log`: a dead server's ``[INDEX-MODEL-READY]`` advertises a model no running
    process holds.

    Only the two stage-level MODEL tokens speak for the model (ticket 19), and READY anywhere wins
    over FAILED. ``"failed"`` fixed a misreport (ticket 15 R12): the engine once logged READY on
    both outcomes, and later ``[MCP-PREWARM-DONE]`` straight after a failure, and each was read
    first, so a failed pre-warm was reported as ready. A build past its reporting deadline is ``"building"`` before either: the model it
    builds is not there yet, and until 52 that state read ``""`` (the thread had already logged
    ``[MCP-PREWARM-FAILED] … without: model (still running …)``). ``[INDEX-MODEL-SKIPPED]`` is
    ``"off"``: the model stage was not requested, so nothing is building, whatever the graph stage
    is doing. A finished thread with no model token at all means the model stage was not reached,
    or a server older than that token did not say it was not requested, which is ``""``;
    ``[INDEX-PREWARM]`` is a start token, read last, as ``"building"``.

    Args:
        mcp: This session's MCP log evidence (:func:`mcp_log`).
    """
    if mcp.model_late:
        return "building"
    if mcp.model is not None:
        return mcp.model
    return "building" if mcp.prewarm == "started" else ""


def model_section(mcp: McpLogEvidence) -> dict[str, object]:
    """The statusline ``model`` Session section this MCP log evidence supports, whole.

    A reading, not a gate (Statusline Repair ticket 52, from 51's R1): what this session's MCP
    server's semantic model is doing, by the server's own log, read by token alone (ticket 15 R3).
    Whether a call may proceed stays ``indexing-ready.py``'s Signal 3. Returned whole because a
    section write replaces the section (ticket 08 Q1), so ``ready`` drops a stale ``late``.

    The tokens cannot show everything (52's plan-time rulings P2 and P4): no token marks a build's
    start, and a build that lands inside its deadline logs no READY of its own. So ``building`` runs
    from the background workspace load, and a rebuild after ``ready`` -- only an ``ivy_index``
    rebuild invalidates the model -- keeps reading ``ready`` unless it misses its deadline.

    Args:
        mcp: This session's MCP log evidence (:func:`mcp_log`).

    Returns:
        ``{"status": "unknown"}`` when the log was not read (none, a dead owner's, unreadable);
        ``{"status": "building", "late": True}`` past the deadline (P3, the bar's ``!``);
        ``{"status": "ready"}`` / ``{"status": "failed"}`` on a MODEL token; ``{"status": "off"}``
        on ``[INDEX-MODEL-SKIPPED]``, from the thread's start, or when the pre-warm thread finished
        with no model token (the model stage was not reached, or the server did not say it was not
        requested): either way the model builds on first use; ``{"status": "building"}`` once
        ``[INDEX-PREWARM]`` is logged; else ``{"status": "starting"}``.
    """
    if not mcp.readable:
        return {"status": "unknown"}
    status = model_status(mcp)
    if status == "building" and mcp.model_late:
        return {"status": "building", "late": True}
    if status:
        return {"status": status}
    if mcp.prewarm is not None:
        return {"status": "off"}
    return {"status": "starting"}


def mcp_log_tail(n: int, session_id: str | None) -> LogTail:
    """Up to ``n`` of this session's MCP log's last lines, owner-gated, and the log's age.

    Args:
        n: How many trailing lines to keep.
        session_id: The payload's session id, or None (there is then no log to read).

    Returns:
        The :class:`LogTail`; ``lines`` is empty for a missing, unreadable or owner-dead log, and
        filled for an ``unknown`` owner (the caller marks them).
    """
    path = mcp_log_path(session_id)
    if path is None or not path.is_file():
        return LogTail([], float("inf"), "none")
    age_s = _age_s(path)
    owner = log_owner(path)
    if owner == "dead":
        return LogTail([], age_s, owner)
    try:
        with open(path, "r", errors="replace") as f:
            tail = deque(f, maxlen=n)
    except OSError:
        return LogTail([], age_s, owner)
    return LogTail([line.rstrip() for line in tail], age_s, owner)


def lsp_log(session_id: str | None) -> LspLogEvidence:
    """Read this session's LSP log's last ``Indexed N files`` line, owner-gated and sanitised.

    A line counts when it carries both ``Indexed `` and `` files``. The hooks once read this line two
    ways -- one required both substrings on one line, the other anywhere in the file -- and this is
    the stricter of the two.

    The same pass keeps the last ``[INDEX-PROGRESS] <phase> k/N`` whose phase is ``scan`` or
    ``merge`` and whose numbers make sense (``0 < k <= N``); a line that does not parse is skipped,
    not believed (Statusline Repair ticket 21).

    Args:
        session_id: The payload's session id, or None (there is then no log to read).

    Returns:
        The :class:`LspLogEvidence`; ``indexed_line`` is ``""`` when there is no usable line, and
        ``progress`` None when there is no usable progress line.
    """
    path = lsp_log_path(session_id)
    exists = path is not None and path.is_file()
    age_s = _age_s(path) if path is not None and exists else float("inf")
    owner = log_owner(path)
    if path is None:
        borrowed = any(_borrowed_id(p) for p in _this_launch_lsp_logs(session_id))
        return LspLogEvidence(exists, False, owner, age_s, "", borrowed=borrowed)
    if not exists or owner == "dead":
        return LspLogEvidence(exists, False, owner, age_s, "")
    last = ""
    progress: tuple[str, int, int] | None = None
    try:
        with open(path, "r", errors="replace") as f:
            for line in f:
                if "Indexed " in line and " files" in line:
                    last = line.rstrip()
                elif INDEX_PROGRESS_TOKEN in line:
                    match = _PROGRESS_RE.search(line)
                    if match and 0 < int(match.group(2)) <= int(match.group(3)):
                        progress = (match.group(1), int(match.group(2)), int(match.group(3)))
    except OSError:
        return LspLogEvidence(exists, False, owner, age_s, "")
    return LspLogEvidence(
        exists, True, owner, age_s, sanitise(last) if last else "", progress
    )


def lsp_section(lsp: LspLogEvidence) -> dict[str, object]:
    """The statusline ``lsp`` Session section this LSP log evidence supports, whole.

    A reading, not a gate: what this session's LSP is doing, by its own log (Statusline Repair
    ticket 10 Q5; ticket 21's plan-time ruling P5). Whether a tool call may proceed stays each
    hook's decision -- ``indexing-ready.py`` allows on an offline index or a warm model while this
    says the scan is still running. Returned whole because a section write replaces the section
    (ticket 08 Q1), so ``ready`` drops a stale ``indexing`` count.

    Args:
        lsp: This session's LSP log evidence (:func:`lsp_log`).

    Returns:
        ``{"status": "not started"}`` with no log of this session's -- Claude Code launches its
        LSP at the first ``.ivy`` edit or LSP request, and since Statusline Repair 61 that LSP's
        log is this session's own, so its absence means no launch yet (the user's R8; it read
        ``unknown`` until then); ``{"status": "unknown"}`` with only borrowed logs or an unreadable one;
        ``{"status": "down"}`` when the log's owner has definitely exited; ``{"status": "ready"}``
        on an ``Indexed N files`` line; ``{"status": "indexing", "indexing": {"phase": p,
        "done": k, "total": N}}`` on a progress line alone; else ``{"status": "starting"}``. An owner ``ps``
        cannot see is undetermined, and its log is trusted (hook-tool-contract ticket 23). A
        Language Server Serena started is not this session's (:func:`lsp_log_path`), so with
        Serena on and no Language Server of Claude Code's own this reads ``not started``.
    """
    if not lsp.exists:
        # Only borrowed logs: an LSP may be running that cannot be attributed (one started before
        # 61's join, or one whose record could not be read) -- never the claim that none started.
        return {"status": "unknown"} if lsp.borrowed else {"status": "not started"}
    if lsp.owner == "dead":
        return {"status": "down"}
    if not lsp.readable:
        return {"status": "unknown"}
    if lsp.indexed_line:
        return {"status": "ready"}
    if lsp.progress is not None:
        phase, done, total = lsp.progress
        return {
            "status": "indexing",
            "indexing": {"phase": phase, "done": done, "total": total},
        }
    return {"status": "starting"}


# --- The mcp Session section ------------------------------------------------------------------

#: Every status :func:`mcp_section` returns. ``scripts/statusline/segments/mcp.sh`` handles each,
#: and shows ``unknown`` as ``?`` on purpose.
MCP_STATUSES = ("up", "starting", "down", "unknown")

#: The causes a ``down`` carries as ``last_error``: a closed set. The words a hook's line says for
#: each stay the hook's.
MCP_DOWN_CAUSES = frozenset({"crashed", "died", "startup-timeout", "tcp-unreachable"})

#: What the startup wait saw while it waited for this launch's server: ``ready`` (tools registered
#: and a readiness signal), ``crashed`` (``[MCP-FATAL]`` in a log it read) or ``died`` (a PID file of
#: this launch naming a dead process).
WaitOutcome = Literal["ready", "crashed", "died"]


def mcp_section(
    pids: PidEvidence | None,
    *,
    port: PortEvidence | None = None,
    latency_ms: int | None = None,
    log: McpLogEvidence | None = None,
    wait_saw: WaitOutcome | None = None,
    waited: bool = False,
    call_registered: bool = False,
) -> dict[str, object]:
    """The statusline ``mcp`` Session section this server evidence supports, whole.

    A reading, not a gate, like :func:`lsp_section` and :func:`model_section`: what this session's
    MCP server is doing, by what a hook read about it. Whether a tool call may proceed stays each
    hook's decision, and so does every act on the evidence: unlinking a dead PID file or a stale
    port file, counting a strike toward the breaker. It does no I/O. Returned whole because a
    section write replaces the section, so ``up`` drops a stale ``last_error``.

    Its two writers hand it what they read. The startup wait (``mcp/indexing-wait.py``) hands the
    PID evidence of this launch, its MCP log and what it saw while waiting; the liveness check
    (``mcp/health.py``) hands its PID evidence, this workspace's sidecar port with the time the
    read took, and the call's own registration. ``None`` is evidence not read.

    Registered tools come in two kinds, never one flag. Owner-gated registration -- what the wait
    saw, or ``[MCP-READY]`` in a readable log -- carries liveness with it and decides alone. The
    call's own (an ivy-tools call names a tool its server listed) counts only beside a live PID: a
    call over no readable PID file and a fresh refused port is a sidecar that refuses, ``down`` with
    ``tcp-unreachable``, never ``up``.

    The checks, in order; the first that holds decides:

    1. the wait saw a crash: ``down``, ``crashed``;
    2. the wait saw this launch's server die: ``down``, ``died``;
    3. owner-gated registration: ``up``;
    4. a live PID: ``up`` with the call's registration, else ``starting``;
    5. every PID file names a dead process: ``down``, ``died``;
    6. the port answers: ``up``;
    7. the port refuses while its file is fresh: ``down``, ``tcp-unreachable``;
    8. liveness undetermined: ``unknown``;
    9. nothing: ``down``, ``startup-timeout`` after a wait, else ``unknown``.

    Checks 1 to 3 decide every outcome the wait reports, whatever PID evidence is handed, so a wait
    that reached one need not read its PID files. A crash is one the wait saw: the liveness check
    reads no log, and a ``[MCP-FATAL]`` the wait never saw was logged after its last look. Every
    ``up`` carries ``latency_ms`` when the port answered and its time was handed.

    Args:
        pids: This session's MCP PID evidence as the caller read it (the startup wait's of this
            launch only), or None when not read.
        port: This workspace's sidecar port evidence, or None when not read.
        latency_ms: How long reading and connecting to an answering port took, in whole
            milliseconds.
        log: This session's MCP log evidence (:func:`mcp_log`), or None when not read.
        wait_saw: What the startup wait saw, or None when it reached no outcome or no wait ran.
        waited: Whether a startup wait ran, so that finding nothing at its deadline is a timeout.
        call_registered: Whether an ivy-tools call is the evidence: the call names a tool its
            server listed.

    Returns:
        ``{"status": s}`` with ``s`` one of :data:`MCP_STATUSES`; a ``down`` adds ``last_error``,
        one of :data:`MCP_DOWN_CAUSES`, and an ``up`` may add ``latency_ms``.
    """
    if wait_saw == "crashed":
        return {"status": "down", "last_error": "crashed"}
    if wait_saw == "died":
        return {"status": "down", "last_error": "died"}

    def up() -> dict[str, object]:
        value: dict[str, object] = {"status": "up"}
        if port is not None and port.state == "reachable" and latency_ms is not None:
            value["latency_ms"] = latency_ms
        return value

    if wait_saw == "ready" or (log is not None and log.readable and log.tools_registered):
        return up()
    pid_state = pids.state if pids is not None else "none"
    if pid_state == "alive":
        return up() if call_registered else {"status": "starting"}
    if pid_state == "dead":
        return {"status": "down", "last_error": "died"}
    port_state = port.state if port is not None else "none"
    if port_state == "reachable":
        return up()
    if port_state == "closed":
        return {"status": "down", "last_error": "tcp-unreachable"}
    if pid_state == "unknown":
        return {"status": "unknown"}
    if waited:
        return {"status": "down", "last_error": "startup-timeout"}
    return {"status": "unknown"}
