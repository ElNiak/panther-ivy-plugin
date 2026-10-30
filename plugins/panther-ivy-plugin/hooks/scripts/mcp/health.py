#!/usr/bin/env python3
"""PreToolUse hook: circuit breaker for MCP tools.

**This hook owns exactly one question: is the server ALIVE?** It is the second link of the
*ivy-tools preflight chain* -- well-formedness, then liveness (here), then readiness -- whose full
contract table lives in ``mcp/indexing-ready.py``'s docstring (ruled by ticket 15 of the
hook-tool-contract map, 2026-09-12). It is **not** a readiness check, and the distinction is
load-bearing: a live-but-not-ready server is a real state, measured at up to 10.1 s wide on a cold
start, and that is `indexing-ready.py`'s call to make rather than this one's.

**Whose server: this session's own** (Statusline Repair ticket 20, from ticket 10's ruling Q6). The
payload's session id names the PID files read and the log whose errors are counted. Until 20 any
``mcp-*.pid`` alive made every session "up" -- seven sessions' servers were live when that was
measured -- and Tier 2 connected to the first port file of ANY workspace. A payload naming no
session is not judged: the call is allowed and the line says so.

Uses a two-tier check to determine if the MCP server is reachable:
1. PID check (primary): validates this session's MCP process is alive via its
   PID files, ``mcp-<wshash>-<sid>-<pid>.pid``.
   **Tri-state** (hook-tool-contract ticket 20): ``alive`` / ``dead`` /
   ``unknown`` per PID file, by ``pid_state`` under a 2 s timeout. Only a
   definite ``dead`` unlinks a file or counts as a failure; ``unknown`` (a hung
   or unavailable ``ps``) is inconclusive and falls through to Tier 2, saying so.
2. TCP sidecar check (fallback): decides only when Tier 1 was inconclusive --
   no PID files of this session, or none whose liveness could be established --
   by TCP connectivity to **this workspace's** sidecar port,
   ``<IVY_LSP_RUNTIME_DIR>/ivy-mcp-<wshash>.port``. Per workspace, not per
   session, by design (ticket 20's ruling P2): the engine writes one port file
   per workspace, and this session's own MCP server reads that same file to
   find the sidecar it delegates to (``ivy_lsp/mcp/server.py``). A refused port
   there means that sidecar is gone, and the server then runs its calls itself:
   the hook records ``down`` (``tcp-unreachable``) and counts no strike, so a
   refused port neither bumps the breaker nor resets it. When Tier 1 found the
   server alive, the same connect is made only to time it (Statusline Repair
   ticket 19, plan-time ruling P3): an answering port adds ``latency_ms`` to the
   ``up`` this hook records, and a refusing one changes nothing.

When neither tier decides, the hook allows the call and records ``unknown``
(Statusline Repair ticket 10, Q3, landed by 19). It recorded ``up`` until then,
so a session whose server could not be seen read ``mcp:up`` on its bar.

**Which value the two tiers' evidence supports is the rule every writer of** ``mcp``
**reads**, ``server_evidence.mcp_section``, handed this hook's PID evidence, the timed
port and the call itself as registration. What the hook does with the evidence stays
here: it unlinks a definitely-dead PID file and a stale port file, counts a strike
toward the breaker, and composes the line.

**A recorded ``down`` is kept until there is evidence of life.** On that same
branch the write is skipped, under the cache lock, when the section already
reads ``down``: the record keeps its ``last_error`` and its ``last_checked_at``,
and the line ends ``mcp left down (no evidence of life since it was recorded)``.
A server whose relaunch failed leaves no PID file and no port file, so writing
``unknown`` there turned a death the hook had seen into a ``?`` on the bar. The
condition is keep-down, which lives beside the heal in ``lib/mcp_heal.py``; the
heal still clears the kept record once a server newer than it is alive, and any
record other than ``down`` is written ``unknown``.

**What it records is this session's own** ``mcp`` **Session section**, in
``statusline-session.json`` in the session's Session folder (ticket 10, Q1 and Q9,
landed by 19). Until 19 it went to the workspace-wide ``default`` partition, so every
session's bar showed whichever session had called a tool last.

Maintains a failure counter in a state file. A dead server is a strike, and so is a
failed ivy-tools call (``observability/observe.py`` counts those); a refused sidecar
port is not. After 3 consecutive strikes it blocks the tool call with advice, and a
count of 3 or more still blocks a call that meets a refused port.

**A failed check says so on the user's line** (Statusline Repair ticket 60):
``[ivy-health] liveness check FAILED: <cause in words> (<last_error>; strike N of
3)``, and ``(…; N consecutive failures, call denied)`` on the call the breaker
denies. A refused port's line says no strike was taken: ``(tcp-unreachable; no
strike for a refused port, N of 3 recorded)``, or ``(…, N consecutive failures
recorded, call denied)`` at the ceiling. Until 60 that line counted the log's
errors and nothing else, so it read
``0 recent errors`` while the hook recorded ``down``; only the model's hint named
the failure. It is the one user-visible record of a crash Claude Code then heals by
a relaunch (ticket 45's R2).

**This hook blocks hard and stays blocking; `indexing-ready.py` denies then degrades to an advisory
after 6.** The two failure philosophies differ deliberately (ticket 15 R1) and must not be
"reconciled": a dead server will not fix itself, so continuing to block is correct, whereas a slow
index will, so refusing to deadlock the user is correct there. Merging the two hooks would force one
philosophy onto both cases and lose whichever it dropped.

**It reads no log sentinels, by ruling.** ``[MCP-READY]`` was demoted out of readiness by R2, and R18
deliberately gave it no home here: a live PID plus an answering socket is stronger, more direct
evidence than a historical log line, and the sentinel's only unique claim -- "tools are registered" --
is proven by the tool call succeeding. Do not add sentinel parsing to this hot path.

Also categorises recent MCP log errors (folded in from the former
`observability/check_lsp_log.py` hook) and surfaces them via the
top-level `systemMessage` field.

**It counts log records, not lines that contain a word.** A record is a timestamped header line,
``<date> <time>,<ms> <logger> <LEVEL>: <message>`` in the engine's format, and the untimestamped
lines under it, such as a traceback. A record counts once, and only at ERROR or CRITICAL: a
CRITICAL record is a crash, and an ERROR record is a timeout, a connection error or other by its
header message's words, never by its traceback's. DEBUG, INFO and WARNING records count nothing,
whatever they quote -- the MCP client logs the sidecar's whole replies at DEBUG, tool catalog
included -- and neither do lines with no header above them in the tail. Nothing collapses a record
with a copy of itself, so a record the launcher writes twice counts twice.
"""

import math
import os
import re
import sys
import time
from datetime import datetime
from typing import Any, NamedTuple

from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils.session import payload_session_id
from lib.hook_utils import (
    bump_mcp_failures,
    emit_dedup,
    emit_hook_output,
    MAX_CONSECUTIVE_MCP_FAILURES,
    mcp_failure_count,
    read_stdin,
    reset_mcp_failures,
    run_hook_main,
)
from lib import mcp_heal, server_evidence
from lib.statusline_cache import UNCHANGED, WriteOutcome
from lib.statusline_cache import update_session_section_from_hook as _session_update

# The session's PID files and MCP log (in its Session folder), the port directory -- and
# ``IVY_OBSERVABILITY_DIR`` and ``IVY_LSP_RUNTIME_DIR`` that redirect them -- are owned by
# ``lib/server_evidence.py`` since hook-to-tool-contract ticket 21, resolved there at call time, and
# this session's own since Statusline Repair ticket 20.
_LOG_MAX_LINES = 50
_LOG_MAX_AGE_SECONDS = 60
_TIMEOUT_PATTERNS = ("timed out", "timeout", "TimeoutError", "deadline exceeded")
_CONNECTION_PATTERNS = (
    "ConnectionRefused",
    "ConnectionReset",
    "BrokenPipe",
    "connection lost",
    "reconnect",
)

# Leading log timestamp format: ``2026-05-02 09:40:31,850`` (Python logging
# default with comma-separated milliseconds). The capture intentionally
# allows period-separated milliseconds for any future format change.
_LOG_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}[.,]\d+)")

# A log record's header after its timestamp, ``<logger> <LEVEL>: <message>``: the engine formats
# every record as ``%(asctime)s %(name)s %(levelname)s: %(message)s``, on its file handler and on
# standard error alike.
_LOG_HEADER_RE = re.compile(
    _LOG_TS_RE.pattern + r" (?P<logger>\S+) (?P<level>[A-Z]+):(?: (?P<message>.*))?$"
)

# What each definitive failure means, in words, for the user's line (Statusline Repair ticket 60,
# plan-time ruling P1). The keys are the ``last_error`` tokens ``main`` records beside ``down``.
# ``died`` is what a crash leaves; Claude Code usually relaunches the server on the
# next call, which this hook cannot know yet, so the words claim no relaunch (ticket 45's R2).
_FAILURE_CAUSES = {
    "died": "this session's MCP server process is dead",
    "tcp-unreachable": "this workspace's MCP sidecar port refuses connections",
}

# What the line says when a call that found no evidence either way meets a recorded ``down``
# and keeps it.
_KEPT_DOWN = "mcp left down (no evidence of life since it was recorded)"

# The model's hint when this workspace's sidecar port refuses and Tier 1 could not decide: the
# server holds no route to the sidecar then and runs the call locally, so the call proceeds and
# no strike is counted.
_REFUSED_PORT_HINT = (
    "This workspace's MCP sidecar port refuses connections, so this session's MCP server "
    "runs the call itself instead of delegating it. A refused port is not counted as a "
    "strike toward the breaker."
)


def _read_mcp_log_tail(n: int, session_id: str) -> server_evidence.LogTail:
    """Return up to ``n`` recent lines of this session's MCP log if fresh AND its owner is not gone.

    The lines are empty when the log file is missing, unreadable, older than
    ``_LOG_MAX_AGE_SECONDS`` (no recent activity → no actionable signal), or written by a process
    that has since exited. An owner ``ps`` cannot see is *undetermined*, and its lines ARE returned
    with ``owner="unknown"``, so the summary counts them and says so (hook-tool-contract ticket 23,
    ruling 4, landed by 24) instead of going silent.

    The owner gate lives in ``server_evidence.mcp_log_tail`` (ticket 21). **It was missing from this
    hook until 2026-09-13** (ticket 15 ruling 3): a line in a log whose writer is gone describes a
    *previous* server, and this read was gated on mtime alone, which does not distinguish "a live
    server wrote this" from "some other process is still appending to a dead server's log file".
    Keeping the mtime check here as well is deliberate: it catches an idle-but-live server, which
    the owner check does not, and the 60 s window is this hook's policy, not the evidence's.
    """
    tail = server_evidence.mcp_log_tail(n, session_id)
    if tail.age_s > _LOG_MAX_AGE_SECONDS:
        return tail._replace(lines=[])
    return tail


def _line_timestamp(line: str) -> float | None:
    """Parse the leading ``YYYY-MM-DD HH:MM:SS,ms`` timestamp.

    Returns the line's POSIX timestamp interpreted in the local timezone
    (matching Python's logging default), or ``None`` when the line does
    not start with a recognized timestamp (multi-line stack-trace
    continuations, raw output without a logger prefix, etc.). A line that
    starts with one is a log record's header; the lines without one under it
    belong to its record, which is dated by this time.
    """
    match = _LOG_TS_RE.match(line)
    if not match:
        return None
    ts_str = match.group(1).replace(",", ".")
    try:
        return datetime.fromisoformat(ts_str).timestamp()
    except ValueError:
        return None


class _LogRecord(NamedTuple):
    """One record of the MCP log's tail, as its header line gives it."""

    timestamp: float | None
    level: str | None
    message: str


def _log_records(log_tail: list[str]) -> list[_LogRecord]:
    """Read the tail as log records, one per header line.

    A header is a line that starts with the engine's timestamp. The untimestamped lines under it,
    such as a traceback, belong to its record and are never read; lines with no header above them
    in the tail (a record the window cut, the launcher's ``[ivy-mcp]`` output) belong to none. A
    header whose level field cannot be read starts a record of no level, which counts nothing.

    Args:
        log_tail: The tail's lines, oldest first.

    Returns:
        The records, oldest first: each header's time, level and message.
    """
    records = []
    for line in log_tail:
        if not _LOG_TS_RE.match(line):
            continue
        header = _LOG_HEADER_RE.match(line)
        records.append(
            _LogRecord(
                _line_timestamp(line),
                header["level"] if header else None,
                (header["message"] or "") if header else "",
            )
        )
    return records


def _filter_to_current_process(records: list[_LogRecord], session_id: str) -> list[_LogRecord]:
    """Drop the log records whose header predates this session's MCP PID's start.

    A record is dated by its header, so its untimestamped lines go or stay with it; a header whose
    time cannot be read is kept. Returns ``records`` unchanged when no PID file is available — the
    caller's existing 60-second log-mtime gate already approximates freshness in that degraded
    case.
    """
    floor_ts = server_evidence.mcp_pid_start_time(session_id)
    if floor_ts is None:
        return records
    return [r for r in records if r.timestamp is None or r.timestamp >= floor_ts]


def _categorise_recent_errors(log_tail: list[str], session_id: str) -> dict[str, int]:
    """Bucket this server's ERROR and CRITICAL log records into crashes/timeouts/connection/other.

    A record counts once, at its header's level. A CRITICAL record is a crash. An ERROR record is a
    timeout, a connection error or other by its header message's words; its traceback is never
    read. A record at any other level counts nothing, whatever it quotes.

    Args:
        log_tail: The MCP log tail's lines, oldest first.
        session_id: The payload's session id, whose newest PID file sets the floor.

    Returns:
        The four counts, keyed ``crashes``, ``timeouts``, ``connection`` and ``other``.
    """
    buckets = {"crashes": 0, "timeouts": 0, "connection": 0, "other": 0}
    for record in _filter_to_current_process(_log_records(log_tail), session_id):
        if record.level == "CRITICAL":
            buckets["crashes"] += 1
            continue
        if record.level != "ERROR":
            continue
        message = record.message.lower()
        if any(p.lower() in message for p in _TIMEOUT_PATTERNS):
            buckets["timeouts"] += 1
        elif any(p.lower() in message for p in _CONNECTION_PATTERNS):
            buckets["connection"] += 1
        else:
            buckets["other"] += 1
    return buckets


def _strike_clause(failures: int, *, struck: bool = True) -> str:
    """Say where the breaker stands after a failed check, for the user's line.

    Args:
        failures: The consecutive-failure count after this check's bump; 0 when the
            bump was not kept (``bump_mcp_failures`` answers 0 then). For a check that
            took no strike, the count as it stands.
        struck: False for a refused sidecar port, which takes no strike: the count is
            left as it stands, neither bumped nor reset.

    Returns:
        ``strike N of MAX`` while the call is still allowed, ``N consecutive failures,
        call denied`` once the count reaches the ceiling ``_emit_health`` denies at, and
        ``strike not counted`` for 0. A check that took no strike reads ``no strike for a
        refused port, N of MAX recorded``, or ``no strike for a refused port, N consecutive
        failures recorded, call denied`` at the ceiling.
    """
    if not struck:
        standing = (
            f"{failures} consecutive failures recorded, call denied"
            if failures >= MAX_CONSECUTIVE_MCP_FAILURES
            else f"{failures} of {MAX_CONSECUTIVE_MCP_FAILURES} recorded"
        )
        return f"no strike for a refused port, {standing}"
    if failures >= MAX_CONSECUTIVE_MCP_FAILURES:
        return f"{failures} consecutive failures, call denied"
    if failures > 0:
        return f"strike {failures} of {MAX_CONSECUTIVE_MCP_FAILURES}"
    return "strike not counted"


def _build_health_summary(
    liveness_ok: bool,
    session_id: str,
    undetermined: list[str] | None = None,
    *,
    unknown: bool = False,
    last_error: str | None = None,
    failures: int = 0,
    kept: bool = False,
    struck: bool = True,
) -> tuple[str, str | None]:
    """Compose the health summary line and (optional) remediation hint.

    ``undetermined`` names the PID files whose liveness Tier 1 could not
    establish (``pid_state`` returned ``"unknown"``: ``ps`` hung or could not
    run). A silent pass-through would read exactly like "no PID files", so the
    hint says what happened -- and it is the discriminator the wire probe
    ``health-liveness-unknown`` looks for (hook-tool-contract ticket 20).

    ``unknown`` marks the branch where neither tier decided (Statusline Repair
    ticket 10, Q3, landed by 19): the call is allowed, but the line no longer
    says ``OK``, and the hint no longer says the TCP check decided -- there was
    no port file for it to check.

    ``kept`` marks that same branch meeting a recorded ``down`` and keeping it: the
    hint then says the statusline keeps the ``down``, not that it records the
    server as unknown.

    ``last_error`` and ``failures`` describe a failed check (``liveness_ok`` False;
    Statusline Repair ticket 60, plan-time ruling P1): the line reads ``liveness check
    FAILED: <cause in words> (<last_error>; <strike clause>)``, and the log's error
    counts follow only when there are some. A token ``_FAILURE_CAUSES`` has no words
    for is named by the token alone. Until 60 a failed check printed the error counts
    and nothing else -- ``0 recent errors`` over a quiet log, while the hook recorded
    ``down`` and counted a strike -- and only the hint, which the user never sees,
    said the check had failed. On this path the counts can follow only a
    ``tcp-unreachable`` failure: the tail of a log whose owner is definitely dead is
    not read, and after ``died`` that owner is the process that died.

    ``struck`` is False for a refused sidecar port, which takes no strike: the strike
    clause says so, and the hint tells the model the call runs without the sidecar.
    """
    tail = _read_mcp_log_tail(_LOG_MAX_LINES, session_id)
    buckets = _categorise_recent_errors(tail.lines, session_id)
    total = sum(buckets.values())
    errors = (
        f"{total} recent errors "
        f"({buckets['crashes']} crashes / {buckets['timeouts']} timeouts / "
        f"{buckets['connection']} connection / {buckets['other']} other)"
    )
    if total and tail.owner == "unknown":
        # Ticket 23, ruling 4: counted, and marked -- these may be a previous server's.
        errors += " (log owner undetermined)"
    if not liveness_ok:
        cause = _FAILURE_CAUSES.get(last_error or "")
        named = "; ".join(
            part for part in (last_error, _strike_clause(failures, struck=struck)) if part
        )
        summary = "[ivy-health] liveness check FAILED"
        summary += f": {cause} ({named})" if cause else f" ({named})"
        if total:
            summary += f"; {errors}"
    elif total == 0 and unknown:
        summary = (
            "[ivy-health] liveness unknown (Tier 1 undetermined; no port file for "
            "the TCP check)"
            if undetermined
            else "[ivy-health] liveness unknown (no PID file or port file of this "
            "session's server)"
        )
    elif total == 0 and not undetermined:
        return "[ivy-health] OK", None
    elif total == 0:
        summary = "[ivy-health] OK (Tier 1 liveness undetermined; the TCP check decided)"
    else:
        summary = f"[ivy-health] {errors}"
    hint = None
    if not liveness_ok and not struck:
        hint = _REFUSED_PORT_HINT
    elif not liveness_ok:
        hint = (
            "MCP liveness check failed. If this persists, ask the user to run "
            "/mcp to reconnect the Ivy MCP server."
        )
    elif undetermined:
        if kept:
            decided = (
                "No port file was there for the TCP check either, so the statusline "
                "keeps the recorded down: no evidence of life since it was recorded"
            )
        elif unknown:
            decided = (
                "No port file was there for the TCP check either, so the statusline "
                "records the server as unknown"
            )
        else:
            decided = "The TCP check decided instead"
        hint = (
            f"[ivy-health] MCP liveness undetermined for {len(undetermined)} PID "
            f"file(s) ({', '.join(undetermined)}): ps timed out or could not run, "
            f"so Tier 1 could not tell a live server from a dead one. {decided}; "
            "this is not counted as a failure and no PID file was removed."
        )
    return summary, hint


def _unlink_dead(pids: server_evidence.PidEvidence) -> None:
    """Tier 1's act: unlink every PID file the scan found naming a definitely-dead process.

    Whatever the aggregate: a dead file beside a live or an undetermined one is still a dead
    server's leftover. Only ``dead`` is unlinked, never an ``unknown`` (``ps`` hung or could not
    run), and only this session's files are read (Statusline Repair ticket 20), so a peer's stay
    the launcher's and ``cleanup/stale-pids.py``'s to sweep.

    The reading is ``server_evidence.mcp_pids`` (ticket 21); the unlink of a definitely-dead PID
    file is this hook's ruling and stays here. Until hook-tool-contract ticket 20 this ran ``ps``
    inline with no timeout and read any non-zero exit as death. So a hung ``ps`` blocked the hook
    past its 5 s budget, a ``ps`` that could not run (``OSError`` -- the sandbox refuses it) RAISED
    into the crash guard, and where it did return it unlinked a LIVE server's PID file, reported
    definitive failure and tripped the breaker: three consecutive calls denied every ivy-tools call
    for a server that was fine. ``is_pid_alive`` was not the fix: its bare ``bool`` collapses *dead*
    and *cannot determine*, which is exactly the distinction a hook that unlinks on death has to
    keep (ticket 15, the peer's ruling 3).

    Args:
        pids: This session's PID evidence, as ``server_evidence.mcp_pids`` read it.
    """
    for pf in pids.dead:
        try:
            os.unlink(pf)
        except OSError:
            pass


def _read_port(session_id: str) -> tuple[server_evidence.PortEvidence, int | None]:
    """Tier 2: this workspace's MCP sidecar port, timed, with a stale port file unlinked.

    The port file is this workspace's ``ivy-mcp-<wshash>.port``, the hash taken from this
    session's own PID file name (Statusline Repair ticket 20, ruling P2); until 20 it was the first
    ``/tmp/ivy-mcp-*.port`` of any workspace.

    The read is timed (ticket 19, plan-time ruling P3): the time is what the read of the port file
    and the one connect took, rounded up to a whole millisecond. It is the sidecar's, shared by
    every session of the workspace, since this session's server delegates through it. It is timed
    here, around ``sidecar_port``, so ``PortEvidence`` carries what the file held and no time.

    The reading is ``server_evidence.sidecar_port`` (ticket 21). Unlinking a stale port file --
    older than ``STALE_PORT_AGE_S`` by its own mtime, which its sidecar set when it started
    serving, and whose port refuses -- is this hook's ruling, and the file goes only while it is
    as it was read (:func:`_unchanged_since_read`). The connect can take 1.5 s, and a new host of
    the workspace that rewrote the file meanwhile keeps it.

    Args:
        session_id: The payload's session id.

    Returns:
        The port evidence, and the time in milliseconds when the port answered, else None.
    """
    started = time.monotonic()
    port = server_evidence.sidecar_port(session_id)
    elapsed_ms = math.ceil((time.monotonic() - started) * 1000)
    if port.state == "reachable":
        return port, max(1, elapsed_ms)
    if port.state == "stale" and port.port_file and _unchanged_since_read(port):
        try:
            os.unlink(port.port_file)
        except OSError:
            pass
    return port, None


def _unchanged_since_read(port: server_evidence.PortEvidence) -> bool:
    """True when the port file still holds the port it was read with, at the mtime it was aged by.

    A new host of the workspace rewrites the file when it starts serving, and often with the very
    port that refused, since ports are handed out lowest-free; the mtime tells that rewrite
    apart. This is the engine's own rule for removing its port file, that the file still names
    its port, widened by the mtime. A rewrite landing between this check and the unlink is still
    lost, as it is on the engine's side.

    Args:
        port: The evidence ``sidecar_port`` returned, carrying the port and the mtime it read.

    Returns:
        False when either differs, or when the file can no longer be stat'ed or read.
    """
    if port.port_file is None or port.port_number is None or port.mtime_ns is None:
        return False
    try:
        if os.stat(port.port_file).st_mtime_ns != port.mtime_ns:
            return False
        with open(port.port_file) as f:
            return int(f.read().strip()) == port.port_number
    except (OSError, ValueError):
        return False


def _kept_down(recorded: WriteOutcome) -> bool:
    """True when ``recorded`` is a skipped write that left a recorded ``down`` in place.

    A one-section write's ``previous`` is that section's value as read under the lock.
    """
    return (
        not recorded.written
        and recorded.reason == UNCHANGED
        and mcp_heal.records_down(recorded.previous)
    )


def _record_mcp_status(session_id: str, data: dict) -> WriteOutcome:
    """Write ``data`` as this session's ``mcp`` Session section, replacing it.

    A write replaces the whole section (Statusline Repair ticket 08 Q1, landed
    by 17), so an ``up`` write drops the ``last_error`` a ``down`` one left, and
    a ``latency_ms`` an earlier probe measured. An ``unknown`` never replaces a
    recorded ``down``: keep-down (``lib/mcp_heal.py``) is the write's condition,
    checked under the cache lock, and a skipped write's outcome is
    ``written=False, reason=UNCHANGED`` with the kept section as ``previous``.

    ``mcp`` describes **this session's own server** (Statusline Repair ticket 10,
    Q1 and Q9, landed by 19), so it is filed in the session's file,
    ``statusline-session.json`` in its Session folder, whatever group is selected. Until 19
    it was a workspace-wide section in the ``default`` partition, on the premise
    of one MCP server per workspace (hook-review ticket 39, R2 of ticket 19);
    ticket 10 measured seven per-session servers live, so every session's bar
    showed whichever session had called a tool last.

    Args:
        session_id: The payload's session id.
        data: The ``mcp`` section's whole new value.

    Returns:
        The library's outcome: the file it targeted, whether the write landed
        and why not, and whether it rebuilt an unreadable cache. Until
        Statusline Repair ticket 12 this returned the path the hook computed
        for itself, so a write that failed was cited as recorded.
    """
    return _session_update(session_id, "mcp", data, skip_if=mcp_heal.keep_down(data))


def main():
    hook_input = read_stdin()

    # Whose server: this session's own, named by the payload alone (Statusline Repair ticket 20).
    # The runtime always sends a session id, so this is the malformed-input case: the call is
    # allowed, the breaker untouched, and the line says so on this hook's marker rather than as a
    # filterable no-op.
    session_id = payload_session_id(hook_input)
    if session_id is None:
        emit_hook_output(
            "PreToolUse",
            system_message=(
                "[ivy-health] liveness not judged: the hook input names no session — allowing"
            ),
        )
        return

    state = {"consecutive_failures": mcp_failure_count(hook_input)}

    # --- Tier 1: this session's PID files (fast, no network) ---
    pids = server_evidence.mcp_pids(session_id)
    _unlink_dead(pids)
    # --- Tier 2: this workspace's sidecar port ---
    # Not asked when every PID file named a dead process: that is definitive. When Tier 1 found
    # the server alive, the connect only times it (P3). An ``unknown`` from Tier 1 is not evidence
    # of death (ticket 20): it neither bumps the breaker nor unlinks anything, and the port decides.
    port, latency_ms = (None, None) if pids.state == "dead" else _read_port(session_id)
    # The value is the one rule every writer of ``mcp`` reads. This hook runs only before an
    # ivy-tools call, so the call itself is the server's registration.
    value = server_evidence.mcp_section(
        pids, port=port, latency_ms=latency_ms, call_registered=True
    )

    if value["status"] == "down":
        # A failed check: every PID file named a dead process, or, with Tier 1 undecided, a fresh
        # port file's sidecar refuses. Only the first is a strike. Over a refused port this
        # session's server runs the call itself, so the count is left as it stands, neither
        # bumped nor reset, and a count already at the ceiling still denies.
        struck = value["last_error"] != "tcp-unreachable"
        if struck:
            state["consecutive_failures"] = bump_mcp_failures(hook_input)
        _emit_health(
            liveness_ok=False,
            session_id=session_id,
            state=state,
            hook_input=hook_input,
            last_error=str(value["last_error"]),
            struck=struck,
            recorded=_record_mcp_status(session_id, value),
        )
        return

    if state["consecutive_failures"] > 0:
        reset_mcp_failures(hook_input)
        state["consecutive_failures"] = 0
    # Tier 1's undetermined PID files are named only when it reached no verdict of its own: the
    # TCP check decided, or nothing did. Neither tier deciding -- no sidecar expected (stdio mode)
    # or a stale port cleaned -- reads ``unknown``; the call is allowed, and if the MCP server is
    # truly down, Claude Code reports the error on the tool result (ticket 10 Q3, landed by 19: it
    # was `up`). No evidence either way is not evidence of life: a recorded ``down`` stays.
    undetermined = (
        None if pids.state == "alive" else [os.path.basename(pf) for pf in pids.unknown]
    )
    _emit_health(
        liveness_ok=True,
        session_id=session_id,
        state=state,
        hook_input=hook_input,
        undetermined=undetermined,
        unknown=value["status"] == "unknown",
        recorded=_record_mcp_status(session_id, value),
    )


def _emit_health(
    *,
    liveness_ok: bool,
    session_id: str,
    state: dict[str, Any],
    hook_input: dict | None = None,
    undetermined: list[str] | None = None,
    unknown: bool = False,
    last_error: str | None = None,
    struck: bool = True,
    recorded: WriteOutcome,
) -> None:
    """Emit the canonical hook envelope for the current health snapshot.

    Uses :func:`emit_dedup` for the non-blocking path so identical
    summary lines emitted on consecutive ``mcp__.*ivy`` tool calls are
    suppressed (the user's complaint about chatter). The blocking path
    (consecutive failures threshold reached) bypasses dedup — a deny
    decision must always reach the runtime, and a degraded-state hint
    must always reach the model.

    ``undetermined`` (ticket 20) names the PID files Tier 1 could not
    read a liveness for; it changes the summary and adds a hint, so an
    undetermined pass never looks like a clean one.

    ``recorded`` is :func:`_record_mcp_status`'s outcome. The T1 citation is
    composed here rather than inside the writer so the write-discipline lint —
    which follows string assignments to the emit site, not return values — can
    see it. It claims the write only when the outcome says it landed, names the
    file the library targeted, and says when that write replaced an unreadable
    cache (Statusline Repair ticket 12, from ticket 06 Q2). A write skipped to keep
    a recorded ``down`` says ``mcp left down`` and why, and claims no write.

    ``last_error`` is the token a failed check records (Statusline Repair ticket
    60); with the strike count it lets the summary name the failure. ``struck`` is
    False when that check took no strike (a refused sidecar port); the count is then
    the one standing, and it still denies at the ceiling.
    """
    failures = state.get("consecutive_failures", 0)
    kept = _kept_down(recorded)
    summary, hint = _build_health_summary(
        liveness_ok,
        session_id,
        undetermined,
        unknown=unknown,
        last_error=last_error,
        failures=failures,
        kept=kept,
        struck=struck,
    )
    cited = (
        f"{summary}; recorded mcp status to {recorded.path}{recorded.rebuild_clause}"
        if recorded.written
        else (
            f"{summary}; {_KEPT_DOWN}"
            if kept
            else f"{summary}; mcp status not recorded ({recorded.reason})"
        )
    )

    if not liveness_ok and failures >= MAX_CONSECUTIVE_MCP_FAILURES:
        emit_hook_output(
            "PreToolUse",
            system_message=cited,
            deny_reason=(
                f"MCP server appears crashed ({failures} "
                "consecutive failures). Ask the user to run /mcp to "
                "reconnect the server. If that fails, run the triage "
                "workflow to diagnose."
            ),
        )
        return

    emit_dedup(
        "PreToolUse",
        "ivy-health",
        system_message=cited,
        hook_input=hook_input,
        additional_context=hint,
    )


if __name__ == "__main__":
    run_hook_main("PreToolUse", main)
