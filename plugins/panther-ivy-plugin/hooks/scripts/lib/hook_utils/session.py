#!/usr/bin/env python3
"""Session-ID resolution, session activity, and the MCP circuit-breaker counter."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from lib.private_files import read_own_text
from lib.workspace_root import launcher_workspace_root


def workspace_hash(workspace_root: str) -> str:
    """12-char SHA-256 hex of the workspace-root string — the shell and engine convention.

    Args:
        workspace_root: The root as a string, exactly as the writer hashed it.

    Returns:
        The first twelve hex characters of the digest.
    """
    return hashlib.sha256(workspace_root.encode()).hexdigest()[:12]


def runtime_dir() -> Path:
    """The engine's runtime directory, ``IVY_LSP_RUNTIME_DIR`` (default ``/tmp``).

    The engine's own variable (``ivy_lsp/infra/config.py``'s ``runtime_dir``): its sidecar port
    file and the session-hint file live there, so one variable redirects the engine and the hooks
    together. Read from the environment on every call.

    Returns:
        The directory.
    """
    return Path(os.environ.get("IVY_LSP_RUNTIME_DIR", "/tmp"))


#: The characters of a session id in the session file: it becomes a folder's name.
_FILED_SESSION_ID = re.compile(r"[A-Za-z0-9._-]+")


def read_workspace_session_file(
    workspace_root: str, session_dir: str | None = None
) -> str | None:
    """Read the session id the SessionStart boot wrote for ``workspace_root``.

    Any user can put a file of that name into :func:`runtime_dir`'s default, so only the
    user's own file is read, and only a plain name in it is an id.

    Args:
        workspace_root: String hashed into the file name.
        session_dir: Directory holding ``ivy-session-<hash>.id``; :func:`runtime_dir` when None.

    Returns:
        The stripped id, or None when the file is missing, empty or unreadable, is a link or
        another user's, or holds anything but letters, digits, ``.``, ``_`` and ``-``.
    """
    directory = runtime_dir() if session_dir is None else Path(session_dir)
    path = directory / f"ivy-session-{workspace_hash(workspace_root)}.id"
    try:
        value = read_own_text(path).strip()
    except OSError:
        return None
    if value in {".", ".."} or not _FILED_SESSION_ID.fullmatch(value):
        return None
    return value


#: Payload ``session_id`` values that name no session. ``"None"`` is what a
#: JSON-null stringifies to and ``"null"`` is the same absence spelled by a
#: producer that stringified before serialising; ``"unknown"`` is the
#: resolver's own sentinel, which ``scripts/start-ivy-server.sh:146`` also
#: writes for every session it cannot resolve. Treating any of them as a real
#: id buckets every such session together, so two unrelated sessions would
#: read and overwrite each other's state.
_ABSENT_SESSION_VALUES = frozenset({"", "None", "null", "unknown"})


def payload_session_id(hook_input: dict | None) -> str | None:
    """The session id a hook payload names, or None when it names none.

    The single definition of "this payload carries a session id", shared by
    :func:`resolve_session_id` and ``lib.side_state``'s ``key_from_payload``.
    They disagreed until 2026-09-16: the store tested
    ``str(payload.get("session_id", "")).strip()``, which is truthy for the
    string ``"None"`` that a JSON-null becomes.

    Args:
        hook_input: Parsed hook stdin, or None.

    Returns:
        The stripped id, or None when the payload is absent, carries no
        ``session_id``, or carries one of :data:`_ABSENT_SESSION_VALUES`.
    """
    if not hook_input:
        return None
    value = str(hook_input.get("session_id", "")).strip()
    return None if value in _ABSENT_SESSION_VALUES else value


#: The name :func:`resolve_session_id_with_source` reports when nothing resolved.
UNRESOLVED = "unresolved"

#: The source name of step 5, Claude Code's record of this process's parent.
CLAUDE_SESSION_RECORD = "claude session record"


def claude_config_dir(environ: Mapping[str, str] | None = None) -> Path:
    """Claude Code's folder of the user: ``$CLAUDE_CONFIG_DIR`` when set, else ``~/.claude``.

    Args:
        environ: Environment mapping to consult. Defaults to ``os.environ``.

    Returns:
        The directory; it may not exist.
    """
    env = os.environ if environ is None else environ
    base = env.get("CLAUDE_CONFIG_DIR", "").strip()
    return Path(base) if base else Path.home() / ".claude"


def claude_sessions_dir() -> Path:
    """Where Claude Code keeps one record per live process: ``<config dir>/sessions``.

    Returns:
        The directory; it may not exist.
    """
    return claude_config_dir() / "sessions"


def process_start_utc(pid: int) -> str | None:
    """``ps -o lstart=`` of ``pid`` in UTC and the C locale, whitespace-normalised.

    The form Claude Code records as ``procStart`` (measured on 2.1.289 for two
    live processes, Statusline Repair 61): the month before the day, whatever the
    user's locale. ``ps`` orders ``lstart`` by the locale it is handed, so under
    ``LANG=en_NZ.UTF-8`` it prints ``Wed 21 Oct 12:30:24 2026`` where the record
    holds ``Wed Oct 21 12:30:24 2026``; read that way no record ever matched, and
    every launch fell to the shared hint. ``LC_ALL=C`` fixes the order.

    Args:
        pid: The process to read.

    Returns:
        The start time, or None when ``ps`` cannot say (no such process, a
        refused or missing ``ps``, or a ``ps`` that hung past 2 s).
    """
    try:
        result = subprocess.run(
            ["ps", "-o", "lstart=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=2,
            env={**os.environ, "TZ": "UTC", "LC_ALL": "C"},
        )
    except (OSError, subprocess.SubprocessError):
        return None
    started = " ".join(result.stdout.split())
    return started if result.returncode == 0 and started else None


def read_claude_session_record(pid: int) -> str | None:
    """The session id Claude Code's own record gives the process ``pid``.

    Claude Code writes ``<config dir>/sessions/<pid>.json`` for every live
    process (``pid``, ``sessionId``, ``procStart`` and more). A plugin server is
    a direct child of that process -- the ``.lsp.json`` LSP's launcher, the MCP
    servers and the hooks alike (Statusline Repair 61, Q1 and Q2) -- so the
    record of its parent names its own session, where the shared hint names
    whichever session started last. The record is trusted only when its
    ``procStart`` is the live process's start time: a record a crashed process
    left behind for a PID now reused names nobody.

    Args:
        pid: The Claude Code process to look up.

    Returns:
        The bare id, or None when there is no record, it does not name ``pid``,
        it carries no id or no start time, or the start time is not the live
        process's (including a ``ps`` that cannot say).
    """
    try:
        data = json.loads((claude_sessions_dir() / f"{pid}.json").read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("pid") != pid:
        return None
    session_id = str(data.get("sessionId") or "").strip()
    recorded_start = " ".join(str(data.get("procStart") or "").split())
    if session_id in _ABSENT_SESSION_VALUES or not recorded_start:
        return None
    live_start = process_start_utc(pid)
    if live_start is None or " ".join(live_start.split()) != recorded_start:
        return None
    return session_id


def claude_record_start(pid: int) -> str | None:
    """The start Claude Code's record of the process ``pid`` carries, whitespace-normalised.

    The ``procStart`` of ``<config dir>/sessions/<pid>.json`` when the record names ``pid``, with
    no check of its session id and no ``ps``. A ``/clear`` starts a new session inside the same
    process, so the record's ``sessionId`` changes and its ``procStart`` does not: the start is
    what tells one Claude Code process from a later one that reuses its pid. A caller asking about
    its own parent spends no ``ps``, since that process is alive by construction; a caller asking
    about another process judges its liveness itself.

    Args:
        pid: The Claude Code process to look up.

    Returns:
        The start, or None when there is no readable record, it names another ``pid``, or it
        carries no start.
    """
    try:
        data = json.loads((claude_sessions_dir() / f"{pid}.json").read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("pid") != pid:
        return None
    started = " ".join(str(data.get("procStart") or "").split())
    return started or None


#: ``procStart``'s month names. ``time.strptime``'s ``%b`` follows ``LC_TIME``, so a French locale
#: would read every record as no start; the parser carries the English names Claude Code writes.
_LSTART_MONTHS = {
    name: number
    for number, name in enumerate(
        ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
        start=1,
    )
}


def _lstart_epoch(started: str) -> float | None:
    """``ps -o lstart=`` in UTC (``Mon Oct  5 10:12:49 2026``) as epoch seconds, or None."""
    parts = started.split()
    if len(parts) != 5:
        return None
    _, month, day, clock, year = parts
    try:
        hour, minute, second = (int(field) for field in clock.split(":"))
        moment = datetime(
            int(year), _LSTART_MONTHS[month], int(day), hour, minute, second, tzinfo=timezone.utc
        )
    except (KeyError, ValueError):
        return None
    return moment.timestamp()


def claude_launch_start(session_id: str | None, *, claude_pid: int | None = None) -> float | None:
    """When this launch of ``session_id`` began: its Claude Code process's start, epoch seconds.

    Statusline Repair ticket 48, plan-time ruling P3. A ``--resume`` keeps the session id, so the
    previous launch's LSP log is this session's by name; ``lib/server_evidence.py`` reads a log
    born before this instant as that launch's. A hook is a direct child of its Claude Code process
    (measured by 61, Q1 and Q2), so the start is the ``procStart`` of the parent's record,
    ``<config dir>/sessions/<pid>.json`` -- the record step 5 of :data:`SESSION_ID_ORDER` reads.

    The record's ``sessionId`` is a consistency check, not the lookup: nothing measured shows that
    a resumed process's record carries the resumed id, so a record naming another session gives no
    start (and the caller reads every log, as before 48), never a guess. No ``ps`` is spent: the
    parent is alive by construction, so its record is its own, unlike the stale record of a reused
    PID that :func:`read_claude_session_record` must refuse. A ``/clear`` starts a new session in
    the same process: the record then names the new id, so this gives no start for the earlier
    one, and the Language Server that kept running logs into the earlier session's folder, where
    ``lib/server_evidence.py`` finds it through the pointer its launcher left
    (:func:`claude_record_start`).

    Args:
        session_id: The payload's session id; absent gives None.
        claude_pid: The Claude Code process to read; this process's parent when omitted.

    Returns:
        The start, or None when the session is absent, there is no readable record, it names
        another ``pid`` or another session, or its ``procStart`` does not parse.
    """
    if not session_id or session_id in _ABSENT_SESSION_VALUES:
        return None
    pid = os.getppid() if claude_pid is None else claude_pid
    try:
        data = json.loads((claude_sessions_dir() / f"{pid}.json").read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("pid") != pid:
        return None
    if str(data.get("sessionId") or "").strip() != session_id:
        return None
    return _lstart_epoch(" ".join(str(data.get("procStart") or "").split()))


#: The canonical resolution order (journal map ticket 11, ruling 2; step 5 added
#: by Statusline Repair 61). This text is the one written copy; the engine's
#: ``get_session_id`` docstring mirrors it, and
#: ``tests/test_session_id_order_parity.py`` pins the two equal.
SESSION_ID_ORDER = """\
1. the hook payload's session_id      (explicit; hooks only)
2. IVY_SESSION_ID                       (passed down by the launcher that spawned this process)
3. CLAUDE_SESSION_ID
4. CLAUDE_CODE_SESSION_ID               (Claude Code's own variables, this process's environment)
5. <Claude Code config dir>/sessions/<parent pid>.json   (Claude Code's own record of the process that spawned this one)
6. /tmp/ivy-session-<hash of the resolved workspace root>.id   (bootstrap hint; last fallback)
7. unresolved                           (never the string "unknown" as an id)
"""


def resolve_session_id_with_source(
    hook_input: dict | None = None,
    *,
    claude_pid: int | None = None,
) -> tuple[str, str]:
    """Resolve the Claude session id and say which source supplied it.

    The order (journal map ticket 11, ruling 2; :data:`SESSION_ID_ORDER`)::

        1. the hook payload's session_id      (explicit; hooks only)
        2. IVY_SESSION_ID                       (passed down by the launcher that spawned this process)
        3. CLAUDE_SESSION_ID
        4. CLAUDE_CODE_SESSION_ID               (Claude Code's own variables, this process's environment)
        5. <Claude Code config dir>/sessions/<parent pid>.json   (Claude Code's own record of the process that spawned this one)
        6. /tmp/ivy-session-<hash of the resolved workspace root>.id   (bootstrap hint; last fallback)
        7. unresolved                           (never the string "unknown" as an id)

    Step 5 (Statusline Repair 61) is what joins the LSP ``.lsp.json`` launches
    to its session: Claude Code hands its ``lspServers`` children no session
    variable, so that LSP used to fall to step 6 and take a peer's id. See
    :func:`read_claude_session_record`.

    Explicit before ambient, this process's environment before a shared file.
    A payload value of ``"None"``, ``"null"`` or ``"unknown"`` is ABSENT, not
    an id -- see :func:`payload_session_id` -- so it falls through like a
    missing key would. The session file is keyed on the one string
    ``launcher_workspace_root()`` returns (the panther_ivy directory), which is
    what the SessionStart writer hashes (``workspace/detect.py``) and what the
    engine hashes (its resolved workspace root); until 2026-09-22 a second file
    keyed on the hook's cwd was tried too, and the engine hashed
    ``$IVY_WORKSPACE_ROOT or cwd`` -- three keys for one file. A hook
    subprocess never receives ``$IVY_WORKSPACE_ROOT`` (Claude Code sources
    ``$CLAUDE_ENV_FILE`` before Bash *tool* commands only), and
    ``launcher_workspace_root()`` returns it verbatim when it is set, so this
    deliberately does not read the variable (``tests/test_workspace_root_discipline.py``).
    The id is bare everywhere: no writer date-prefixes it any more.

    Explicit sources come first on purpose: when the ambient chain ran first,
    an outer session's ``CLAUDE_CODE_SESSION_ID`` outranked a deliberate
    ``IVY_SESSION_ID``, the activity flag was written under one id and read
    under another, and every Stop hook silently no-opped.

    Args:
        hook_input: Parsed hook stdin, when the caller has it.
        claude_pid: The Claude Code process whose record step 5 reads; this
            process's parent when omitted. A launcher passes its own ``$PPID``,
            because the Python it runs this in is its child, not Claude's.

    Returns:
        ``(id, source)``: the id and ``"payload"``, the environment variable's
        name, :data:`CLAUDE_SESSION_RECORD`, ``"session file"`` -- or
        ``("unknown", "unresolved")``, the plugin's internal sentinel for no
        session, which every consumer compares against and never treats as an id.
    """
    payload_session = payload_session_id(hook_input)
    if payload_session:
        return payload_session, "payload"

    for var in ("IVY_SESSION_ID", "CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID"):
        value = os.environ.get(var, "").strip()
        if value and value != "unknown":
            return value, var

    recorded = read_claude_session_record(os.getppid() if claude_pid is None else claude_pid)
    if recorded:
        return recorded, CLAUDE_SESSION_RECORD

    ws_root = launcher_workspace_root()
    if ws_root is not None:
        sid = read_workspace_session_file(str(ws_root))
        if sid and sid != "unknown":
            return sid, "session file"

    return "unknown", UNRESOLVED


def resolve_session_id(hook_input: dict | None = None) -> str:
    """Resolve the Claude session id in the canonical order.

    :func:`resolve_session_id_with_source` is the one implementation; this is
    the id alone, for the callers that do not need to know where it came from.

    Args:
        hook_input: Parsed hook stdin, when the caller has it.

    Returns:
        The id, or the literal ``"unknown"`` when nothing resolved.
    """
    return resolve_session_id_with_source(hook_input)[0]


#: The sources :func:`session_id_from_own_environment` accepts: the session variables of
#: this process's own environment. A source the written order gains later is refused
#: until it is added here.
OWN_ENVIRONMENT_SOURCES = frozenset(
    {"IVY_SESSION_ID", "CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID"}
)


def session_id_from_own_environment() -> tuple[str | None, str]:
    """Resolve this session's id, keeping it only when this process's environment supplied it.

    For a reader that must tell this session's records from another session's: the
    orchestrator's owed-gate and knowledge-capture reads, and the triage step that opens
    this session's logs. The written order ends in sources another session can answer
    for. Claude Code's record of the parent process names nobody from a child of the Bash
    tool, whose parent is a shell; and the workspace's session file names whichever
    session started last, which can be a peer. An id from either is refused here, and the
    caller is told which source was refused so that it can say so.

    Returns:
        ``(id, source)`` when :func:`resolve_session_id_with_source` answered from one of
        :data:`OWN_ENVIRONMENT_SOURCES`. ``(None, source)`` otherwise, where ``source``
        names what was refused: :data:`CLAUDE_SESSION_RECORD`, ``"session file"``, or
        :data:`UNRESOLVED` when nothing answered at all.
    """
    session_id, source = resolve_session_id_with_source()
    if source in OWN_ENVIRONMENT_SOURCES:
        return session_id, source
    return None, source


# How far after the watermark a journal `plan_approved` may land and still be
# recognised as the one this session appended. The watermark is written by a
# PreToolUse hook, so the journal entry's own `ts` is stamped a moment LATER --
# the gap is seconds. Two minutes is slack for a slow MCP round-trip, not a
# guess at how long a workflow runs: `t0` is the entry's own timestamp and does
# not drift, so a gate firing an hour later still compares the same two values.
_PLAN_APPROVED_TOLERANCE_S = 120


def mark_plan_approved(hook_input: dict | None = None) -> bool:
    """Record that THIS session is appending a `plan_approved` right now.

    Called from a PreToolUse hook on `ivy_workflow_state`, before the journal
    write happens. Silent on OSError -- this runs on the hook hot path and
    must never fail a session.

    Returns:
        True when the watermark was written under the payload's session. False
        when the store did not apply the write: the payload names no session,
        or the store refused or failed it, which its own warning says.
    """
    from datetime import datetime, timezone

    from lib.side_state import PLAN_APPROVED, side_state

    stamp = {"ts": datetime.now(timezone.utc).isoformat()}
    change = side_state(hook_input).update(PLAN_APPROVED, lambda _previous: stamp)
    return change.applied


def has_plan_approved_watermark(hook_input: dict | None = None) -> bool:
    """True iff this session has a watermark at all.

    Kept separate from :func:`plan_approved_is_ours` so the caller can tell two
    very different situations apart. "No watermark" means either this session
    approved no plan -- ordinary -- or the PreToolUse hook did not run, which
    would leave G0b permanently silent with nothing reporting it. A single
    boolean collapses those into one message, and this plugin has already paid
    for that once: `predicate returned False` read as "no unpaired
    plan_approved" and actually meant "the runner never gave the predicate what
    it needs", which is why the 2026-09-09 ordering bug survived unnoticed.
    """
    from lib.side_state import PLAN_APPROVED, side_state

    return side_state(hook_input).read(PLAN_APPROVED) is not None


def plan_approved_is_ours(entry_ts: str | None,
                          hook_input: dict | None = None) -> bool:
    """True iff the journal `plan_approved` at ``entry_ts`` is one THIS session wrote.

    Why this exists. G0b's predicate used to take the newest `plan_approved`
    in the protocol journal with no ownership test at all. The journal is
    shared, so it anchored on whatever plan was most recent -- including one
    from a session that was not running. Observed twice, both times citing
    `ts=2026-09-09T12:59:07` from session `f657f451`, against sessions that
    had approved no plan.

    Ownership cannot be read off the entry: journal entries carry no
    `session_id` field (measured 2026-09-11 -- the string appears nowhere in
    a live journal), and the writer is an MCP tool in another submodule. So
    ownership is established from THIS side instead, by the watermark a
    PreToolUse hook wrote just before the append.

    Fail-closed. No watermark means this session never approved a plan, so no
    `plan_approved` can be ours and the gate must not fire.

    The watermark lasts as long as the session's folder, like every slot, so a
    plan approved before a `--resume` still fires G0b.
    """
    if not entry_ts:
        return False
    from datetime import datetime, timedelta

    from lib.side_state import PLAN_APPROVED, side_state

    mark = (side_state(hook_input).read(PLAN_APPROVED) or {}).get("ts")
    if not mark:
        return False
    try:
        m = datetime.fromisoformat(mark)
        t = datetime.fromisoformat(entry_ts)
    except (ValueError, TypeError):
        return False
    # Bounded on BOTH sides. A lower bound alone would still match a peer's
    # plan appended after ours -- that entry is newer than our watermark too.
    return m - timedelta(seconds=5) <= t <= m + timedelta(seconds=_PLAN_APPROVED_TOLERANCE_S)


def mcp_failure_count(hook_input: dict | None = None) -> int:
    """Consecutive MCP failures recorded for this session; 0 when absent or expired.

    The circuit breaker auto-resets after 300 s of no activity: that is the
    slot's ``read_ttl_s``, applied by file mtime.

    Args:
        hook_input: Parsed hook stdin, so the slot is keyed by the spawning
            event's session id rather than an ambient one.

    Returns:
        The recorded count, or 0 when the slot is absent, expired or unreadable.
    """
    from lib.side_state import MCP_HEALTH, side_state

    doc = side_state(hook_input).read(MCP_HEALTH) or {}
    return int(doc.get("consecutive_failures", 0))


def bump_mcp_failures(hook_input: dict | None = None) -> int:
    """Add one failure under the lock and return the new count (0 if it could not be kept).

    Two hooks bump this -- ``mcp/health.py`` at PreToolUse and
    ``observability/observe.py`` at PostToolUseFailure -- and they can race;
    the increment happens inside ``update``'s fn.

    Args:
        hook_input: Parsed hook stdin, so the slot is keyed by the spawning
            event's session id rather than an ambient one.

    Returns:
        The incremented count, or 0 when the write was not applied.
    """
    from lib.side_state import MCP_HEALTH, side_state

    change = side_state(hook_input).update(
        MCP_HEALTH,
        lambda d: {"consecutive_failures": int((d or {}).get("consecutive_failures", 0)) + 1},
    )
    return int(change.current["consecutive_failures"]) if change.applied else 0


def reset_mcp_failures(hook_input: dict | None = None) -> None:
    """Close the circuit: delete the slot."""
    from lib.side_state import DELETE, MCP_HEALTH, side_state

    side_state(hook_input).update(MCP_HEALTH, lambda _d: DELETE)


#: Set once ``ps`` has hung or could not run in THIS process; every later :func:`pid_state` then
#: answers ``unknown`` at once (hook-tool-contract ticket 24, user ruling). A hook is one short-lived
#: process, and a process table that could not be read a moment ago will not answer the next call
#: either -- so without this a blind ``ps`` cost 2 s PER CALL: ``mcp/health.py`` makes two (a PID
#: file, then the error tail's log owner) and was killed at its 5 s budget before emitting anything
#: (wire probe ``health-liveness-unknown-20260923-133715``). Safe because ``unknown`` is never read
#: as death: nothing unlinks or denies on it.
_ps_blind = False

#: :func:`pid_state`'s guard on one ``ps -p`` lookup when its caller names none.
PID_STATE_GUARD_S = 2.0


def pid_state(
    pid: int, *, timeout: float = PID_STATE_GUARD_S
) -> Literal["alive", "dead", "unknown"]:
    """Return ``"alive"``, ``"dead"`` or ``"unknown"`` for ``pid``, by ``ps -p <pid>``.

    Tri-state on purpose (hook-tool-contract ticket 20, from ticket 15's ruling 3).
    A ``ps`` that hangs past the 2-second guard, or cannot run at all (``OSError``
    -- the sandbox refuses it with ``PermissionError``), says NOTHING about the
    process. A caller that *acts* on death must be able to tell "dead" from
    "could not look": ``mcp/health.py`` unlinks the PID file and counts toward
    its circuit breaker on ``dead``, and used to do both on a hung ``ps`` -- for
    a server that was alive. ``is_pid_alive`` collapsed the two for yes/no callers
    until hook-tool-contract ticket 24 removed it: its last caller was the log owner
    gate, which ticket 23 ruled must keep ``unknown`` too (:func:`log_owner_state`).

    After the first ``unknown`` the process pays nothing more (:data:`_ps_blind`).

    Args:
        pid: The process to look up.
        timeout: The guard on this one lookup. A caller with a deadline of its own
            passes what is left of it (hook-review ticket 44:
            ``cleanup/stale-pids.py``, whose lookups otherwise ran 2 s past their
            bound). Only the full :data:`PID_STATE_GUARD_S` guard expiring, or an
            ``OSError``, sets :data:`_ps_blind`: a guard the caller shortened says
            only that ``ps`` was slower than that bound, not that the process
            table cannot be read.

    Returns:
        ``"alive"`` when ``ps`` finds the process, ``"dead"`` when it does not,
        ``"unknown"`` when ``ps`` hung past the guard or could not run.
    """
    global _ps_blind
    if _ps_blind:
        return "unknown"
    try:
        rc = subprocess.run(
            ["ps", "-p", str(pid)],
            capture_output=True,
            timeout=timeout,
            env=os.environ.copy(),
        ).returncode
    except OSError:
        _ps_blind = True
        return "unknown"
    except subprocess.TimeoutExpired:
        if timeout >= PID_STATE_GUARD_S:
            _ps_blind = True
        return "unknown"
    return "alive" if rc == 0 else "dead"


#: The clock a :class:`PsDeadline` reads; module-level so a test can drive it
#: without a slow ``ps`` or a real second.
_clock = time.monotonic


class PsDeadline:
    """One deadline for a hook's ``ps`` lookups, and the lookups it refused.

    A hook that looks up one process per PID file has a budget for the whole
    pass. :func:`pid_state` guards one lookup; this bounds them together.

    Args:
        seconds: How long from construction the deadline allows.
    """

    def __init__(self, seconds: float) -> None:
        self.deadline = _clock() + seconds
        self.refused = 0

    def remaining(self) -> float:
        """Seconds left before the deadline; ``0.0`` once it has passed."""
        return max(0.0, self.deadline - _clock())

    def lookup_timeout(self) -> float | None:
        """The guard for one more lookup -- what is left -- or None, counted, once passed.

        One clock read decides both, so a lookup can never be handed a zero
        or negative guard by a check that passed a moment before the deadline.
        """
        left = self.remaining()
        if left > 0:
            return left
        self.refused += 1
        return None


def process_table(timeout: float = PID_STATE_GUARD_S) -> dict[str, tuple[str, str]] | None:
    """Sample every process of the machine with one ``ps``.

    ``LC_ALL=C`` pins the column layout: a localised ``ps`` could render a
    header or separator this parser drops every row for, silently emptying
    the table. ``ww`` asks for whole lines: a command cut at a column could lose the
    argument a caller looks for.

    Args:
        timeout: The guard on the sample, so that a hung ``ps`` does not eat a hook's budget.

    Returns:
        ``{pid: (ppid, command)}``, or ``None`` when ``ps`` could not be run or did
        not finish. ``None`` is not an empty table: it means *nothing was learned*.
    """
    try:
        ps = subprocess.run(
            ["ps", "-axo", "pid,ppid,command", "-ww"],
            capture_output=True,
            text=True,
            errors="replace",  # another program's arguments can be any bytes
            timeout=timeout,
            env={**os.environ, "LC_ALL": "C"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    rows: dict[str, tuple[str, str]] = {}
    for line in ps.stdout.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) != 3:
            continue
        pid_str, ppid_str, command = parts
        if not pid_str.isdigit():
            continue  # the header row, or an unparsable line
        rows[pid_str] = (ppid_str, command)
    return rows


def pid_state_within(
    pid: int, deadline: PsDeadline | None
) -> Literal["alive", "dead", "unknown"] | None:
    """:func:`pid_state` for ``pid`` under a pass's deadline.

    Args:
        pid: The process to look up.
        deadline: The pass's shared deadline. ``None`` looks with the full guard.

    Returns:
        ``pid_state``'s verdict, looked up with what is left of ``deadline`` as
        its guard (capped at ``pid_state``'s own), or None when ``deadline``
        refused the lookup. A caller that acts on death treats None as it
        treats ``"unknown"``: the lookup was never made, which is not death.
    """
    if deadline is None:
        return pid_state(pid, timeout=PID_STATE_GUARD_S)
    guard = deadline.lookup_timeout()
    if guard is None:
        return None
    return pid_state(pid, timeout=min(guard, PID_STATE_GUARD_S))


def read_pid_file(path) -> int | None:
    """Read an integer PID from a file. Returns None on read or parse failure.

    Accepts ``pathlib.Path`` or ``str``.
    """
    try:
        text = Path(path).read_text().strip()
        return int(text) if text else None
    except (OSError, ValueError):
        return None


# Per-PID log files are named ``ivy-{lsp,mcp}-<ISO-timestamp>-<pid>.log``; the
# trailing ``-<pid>.log`` names the process that wrote them. Duplicated from
# ``cleanup/stale-pids.py``'s own copy by intent -- that hook decides whether to
# *unlink* a symlink, this helper decides whether to *believe* a log, and the two
# answers must be derivable independently.
_LOG_PID_RE = re.compile(r"-(\d+)\.log$")


def log_owner_state(path) -> Literal["alive", "dead", "unknown", "none"]:
    """Whose log is this: ``"alive"``, ``"dead"``, ``"unknown"`` or ``"none"``.

    A server's log is a per-PID file, ``ivy-{lsp,mcp}-<ts>-<pid>.log``, and the PID in its name is
    the log's *owner* -- the server that wrote it. A readiness sentinel (``[MCP-READY]``,
    ``Indexed N files``) in a log whose owner has exited describes a *previous* server.

    The name is read from the file the path **resolves to** (Statusline Repair ticket 20). The
    readers in ``lib/server_evidence.py`` now hold a session's own log, a plain per-PID file; until
    20 they held the machine-wide ``-latest.log`` symlink onto one and only a symlink's target was
    parsed, so a plain per-PID file read ``none``. A symlink onto a per-PID file answers as its
    target does.

    **Tri-state, then a fourth value for "no evidence"** (hook-tool-contract ticket 23, landed by
    24). Until then this was ``log_owner_dead``, a bool through ``is_pid_alive``, which read a
    ``ps`` that hung or was refused as a DEAD owner -- so under a blind ``ps`` every symlinked log
    was thrown away, against the glossary's rule that a liveness that cannot be established is
    *undetermined*. Now the gate reports what it saw and each reader states its own rule for
    ``unknown`` (``lib/server_evidence.py`` and the four hooks that read through it).

    Args:
        path: A log path. Accepts ``pathlib.Path`` or ``str``.

    Returns:
        ``"alive"`` / ``"dead"`` / ``"unknown"`` from :func:`pid_state` on the owner's PID, or
        ``"none"`` when ownership cannot be established at all (no file, no parseable PID in the
        resolved file's name, the path cannot be resolved) -- no evidence either way, and no ``ps``
        spent finding that out.
    """
    try:
        resolved = Path(path).resolve()
    except (OSError, RuntimeError):
        return "none"
    if not resolved.is_file():
        return "none"
    match = _LOG_PID_RE.search(resolved.name)
    if not match:
        return "none"
    return pid_state(int(match.group(1)))


def mark_session_activity(signal: str) -> bool:
    """Touch this session's activity flag; idempotent, safe under parallel hooks.

    The flag is the side-state slot ``SESSION_ACTIVITY``; with
    ``IVY_SESSION_ACTIVITY_LOG=1`` the signal is also appended to
    ``ACTIVITY_SIGNALS`` for provenance. The slot's key comes from the payload
    ``read_stdin()`` stashed.

    **The flag is the payload's session's, or it is not touched** (hook-review
    ticket 46, applying ticket 44's rule). A payload naming no session used to
    be keyed on ``IVY_SESSION_ID`` or the workspace session file, so a
    sessionless run marked THAT session active -- and both callers that report
    the write said ``recorded``, because the key they tested came through the
    same fallback. Nothing is written for it now, and no warning is pushed
    here: the callers that report the write say why on their own line, and
    the two that do not (``posttooluse/lint/ivy.py``, the workflow-aware
    annotation) must not have it ride theirs.

    Args:
        signal: What triggered the mark, e.g. ``"skill:panther-ivy-plugin:ivy"``.

    Returns:
        True when the flag is set under the payload's session after this call
        (a repeat mark is True too: the flag stays set). False when the
        payload names no session, or the store refused or failed the write --
        the store's own warning covers the second case.
    """
    import datetime

    from lib.side_state import ACTIVITY_SIGNALS, SESSION_ACTIVITY, side_state_from_stdin

    store = side_state_from_stdin()
    if not store.key_from_payload:
        return False
    wrote = store.touch(SESSION_ACTIVITY).applied
    if os.environ.get("IVY_SESSION_ACTIVITY_LOG") == "1":
        store.append_record(
            ACTIVITY_SIGNALS,
            {"ts": datetime.datetime.now(datetime.timezone.utc).isoformat(), "signal": signal},
        )
    return wrote


def is_session_active() -> bool:
    """True iff the payload's session's activity flag exists.

    False, without reading anything, when the payload names no session
    (hook-review ticket 46): an ambient id's flag is another session's
    activity, not this run's. Fail-closed on an unknown id, as before.
    """
    from lib.side_state import SESSION_ACTIVITY, side_state_from_stdin

    store = side_state_from_stdin()
    if not store.key_from_payload:
        return False
    return store.read(SESSION_ACTIVITY) is True
