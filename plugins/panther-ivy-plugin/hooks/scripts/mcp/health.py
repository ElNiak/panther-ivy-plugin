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
   find the sidecar it delegates to (``ivy_lsp/mcp/server.py``), so a closed
   port there means this session's delegated calls fail. When Tier 1 found the
   server alive, the same connect is made only to time it (Statusline Repair
   ticket 19, plan-time ruling P3): an answering port adds ``latency_ms`` to the
   ``up`` this hook records, and a refusing one changes nothing.

When neither tier decides, the hook allows the call and records ``unknown``
(Statusline Repair ticket 10, Q3, landed by 19). It recorded ``up`` until then,
so a session whose server could not be seen read ``mcp:up`` on its bar.

**A recorded ``down`` is kept until there is evidence of life.** On that same
branch the write is skipped, under the cache lock, when the section already
reads ``down``: the record keeps its ``last_error`` and its ``last_checked_at``,
and the line ends ``mcp left down (no evidence of life since it was recorded)``.
A server whose relaunch failed leaves no PID file and no port file, so writing
``unknown`` there turned a death the hook had seen into a ``?`` on the bar. The
heal (``lib/mcp_heal.py``) still clears the kept record once a server newer than
it is alive, and any record other than ``down`` is written ``unknown``.

**What it records is this session's own** ``mcp`` **Session section**, in
``statusline-session.json`` in the session's Session folder (ticket 10, Q1 and Q9,
landed by 19). Until 19 it went to the workspace-wide ``default`` partition, so every
session's bar showed whichever session had called a tool last.

Maintains a failure counter in a state file.  After 3 consecutive
definitive failures, blocks the tool call with advice.

**A failed check says so on the user's line** (Statusline Repair ticket 60):
``[ivy-health] liveness check FAILED: <cause in words> (<last_error>; strike N of
3)``, and ``(…; N consecutive failures, call denied)`` on the call the breaker
denies. Until 60 that line counted the log's errors and nothing else, so it read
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
from lib import server_evidence
from lib.statusline_cache import UNCHANGED, WriteOutcome
from lib.statusline_cache import update_session_section_from_hook as _session_update

# The session's PID files and MCP log (in its Session folder), the port directory -- and
# ``IVY_OBSERVABILITY_DIR`` and ``IVY_LSP_RUNTIME_DIR`` that redirect them -- are owned by
# ``lib/server_evidence.py`` since hook-to-tool-contract ticket 21, resolved there at call time, and
# this session's own since Statusline Repair ticket 20.
_LOG_MAX_LINES = 50
_LOG_MAX_AGE_SECONDS = 60
_ERROR_PATTERNS = ("CRITICAL", "ERROR", "Traceback")
_CRASH_PATTERNS = ("Traceback", "CRITICAL", "FATAL", "segfault", "core dumped")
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

# What each definitive failure means, in words, for the user's line (Statusline Repair ticket 60,
# plan-time ruling P1). The keys are the ``last_error`` tokens ``main`` records beside ``down``.
# ``pid-check-failed`` is what a crash leaves; Claude Code usually relaunches the server on the
# next call, which this hook cannot know yet, so the words claim no relaunch (ticket 45's R2).
_FAILURE_CAUSES = {
    "pid-check-failed": "this session's MCP server process is dead",
    "tcp-unreachable": "this workspace's MCP sidecar port refuses connections",
}

# What the line says when a call that found no evidence either way meets a recorded ``down``
# and keeps it.
_KEPT_DOWN = "mcp left down (no evidence of life since it was recorded)"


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
    continuations, raw output without a logger prefix, etc.). Lines
    without a parseable timestamp pass through downstream filters
    unconditionally — better to over-count one error than to silently
    drop a multi-line traceback's continuation lines.
    """
    match = _LOG_TS_RE.match(line)
    if not match:
        return None
    ts_str = match.group(1).replace(",", ".")
    try:
        return datetime.fromisoformat(ts_str).timestamp()
    except ValueError:
        return None


def _filter_to_current_process(log_tail: list[str], session_id: str) -> list[str]:
    """Drop log lines whose timestamp predates this session's MCP PID's start.

    Lines without a parseable timestamp are kept (multi-line tracebacks,
    raw output) so the categorizer doesn't silently lose context when a
    keyword-bearing continuation line follows a parseable header.
    Returns ``log_tail`` unchanged when no PID file is available — the
    caller's existing 60-second log-mtime gate already approximates
    freshness in that degraded case.
    """
    floor_ts = server_evidence.mcp_pid_start_time(session_id)
    if floor_ts is None:
        return log_tail
    return [
        line for line in log_tail
        if (ts := _line_timestamp(line)) is None or ts >= floor_ts
    ]


def _categorise_recent_errors(log_tail: list[str], session_id: str) -> dict[str, int]:
    """Bucket recent error lines into crashes/timeouts/connection/other."""
    buckets = {"crashes": 0, "timeouts": 0, "connection": 0, "other": 0}
    for line in _filter_to_current_process(log_tail, session_id):
        if not any(pat in line for pat in _ERROR_PATTERNS):
            continue
        lower = line.lower()
        if any(p.lower() in lower for p in _CRASH_PATTERNS):
            buckets["crashes"] += 1
        elif any(p.lower() in lower for p in _TIMEOUT_PATTERNS):
            buckets["timeouts"] += 1
        elif any(p.lower() in lower for p in _CONNECTION_PATTERNS):
            buckets["connection"] += 1
        else:
            buckets["other"] += 1
    return buckets


def _strike_clause(failures: int) -> str:
    """Say where the breaker stands after a failed check, for the user's line.

    Args:
        failures: The consecutive-failure count after this check's bump; 0 when the
            bump was not kept (``bump_mcp_failures`` answers 0 then).

    Returns:
        ``strike N of MAX`` while the call is still allowed, ``N consecutive failures,
        call denied`` once the count reaches the ceiling ``_emit_health`` denies at, and
        ``strike not counted`` for 0.
    """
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
    not read, and after ``pid-check-failed`` that owner is the process that died.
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
        named = "; ".join(part for part in (last_error, _strike_clause(failures)) if part)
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
    if not liveness_ok:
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


class PidCheck(NamedTuple):
    """Tier 1's verdict and what it rests on (ticket 20)."""

    verdict: bool | None  # True: alive / False: all dead / None: inconclusive
    unknown: list[str]  # PID files whose liveness could not be established
    dead: list[str]  # PID files unlinked as definitely dead


def _check_pid_alive(session_id: str) -> PidCheck:
    """Tier 1: this session's MCP process liveness from its PID files -- tri-state, by ``pid_state``.

    Only this session's files are read (Statusline Repair ticket 20), so only this session's dead
    ones are unlinked; a peer's are the launcher's and ``cleanup/stale-pids.py``'s to sweep.

    ``verdict``:
        True  — at least one live MCP PID found.
        False — every readable PID file named a DEAD process (definitive; each
                one unlinked). Counts toward the circuit breaker.
        None  — inconclusive: no readable PID files, or at least one whose
                liveness could not be established (``ps`` hung or could not
                run). Tier 2 decides; the breaker is NOT bumped; an ``unknown``
                file is NEVER unlinked.

    The reading is ``server_evidence.mcp_pids`` (ticket 21); the unlink of a definitely-dead PID
    file is this hook's ruling and stays here. Until hook-tool-contract ticket 20 this ran ``ps``
    inline with no timeout and read any non-zero exit as death. So a hung ``ps`` blocked the hook
    past its 5 s budget, a ``ps`` that could not run (``OSError`` -- the sandbox refuses it) RAISED
    into the crash guard, and where it did return it unlinked a LIVE server's PID file, reported
    definitive failure and tripped the breaker: three consecutive calls denied every ivy-tools call
    for a server that was fine. ``is_pid_alive`` was not the fix: its bare ``bool`` collapses *dead*
    and *cannot determine*, which is exactly the distinction a hook that unlinks on death has to
    keep (ticket 15, the peer's ruling 3).
    """
    pids = server_evidence.mcp_pids(session_id)
    # Every definitely-dead file the scan met is unlinked, whatever the aggregate: a dead file
    # beside a live or an undetermined one is still a dead server's leftover. Only ``dead`` is.
    dead: list[str] = []
    for pf in pids.dead:
        try:
            os.unlink(pf)
        except OSError:
            pass
        dead.append(os.path.basename(pf))
    unknown = [os.path.basename(pf) for pf in pids.unknown]
    verdict = {"alive": True, "dead": False}.get(pids.state)
    return PidCheck(verdict, unknown, dead)


class SidecarCheck(NamedTuple):
    """Tier 2's verdict, and how long an answering port took (Statusline Repair ticket 19)."""

    verdict: bool | None  # True: reachable / False: fresh but closed / None: no evidence
    latency_ms: int | None  # the read and connect, rounded up; None unless reachable


def _check_sidecar_alive(session_id: str) -> SidecarCheck:
    """Tier 2, the TCP fallback: is this workspace's MCP sidecar port reachable?

    The port file is this workspace's ``ivy-mcp-<wshash>.port``, the hash taken from this
    session's own PID file name (Statusline Repair ticket 20, ruling P2); until 20 it was the first
    ``/tmp/ivy-mcp-*.port`` of any workspace.

    The call is timed (ticket 19, plan-time ruling P3): ``latency_ms`` is what the read of the port
    file and the one connect took, rounded up to a whole millisecond. It is the sidecar's, shared
    by every session of the workspace, since this session's server delegates through it. It is
    timed here, around ``sidecar_port``, so ``PortEvidence`` keeps its shape.

    Returns:
        A :class:`SidecarCheck`. ``verdict`` is True when the sidecar port responds, False when
        the port file is fresh but the port is closed (sidecar crashed), None when there is no
        port file, an unreadable one, or a stale one (stdio assumed).

    The reading is ``server_evidence.sidecar_port`` (ticket 21). Unlinking a stale port file --
    one from a previous session, older than 2 min, whose port refuses -- is this hook's ruling.
    """
    started = time.monotonic()
    port = server_evidence.sidecar_port(session_id)
    elapsed_ms = math.ceil((time.monotonic() - started) * 1000)
    if port.state == "reachable":
        return SidecarCheck(True, max(1, elapsed_ms))
    if port.state == "closed":
        return SidecarCheck(False, None)
    if port.state == "stale" and port.port_file:
        try:
            os.unlink(port.port_file)
        except OSError:
            pass
    return SidecarCheck(None, None)


def _is_down(section: dict | None) -> bool:
    """True when ``section``, an ``mcp`` Session section, records ``down``."""
    return isinstance(section, dict) and section.get("status") == "down"


def _kept_down(recorded: WriteOutcome) -> bool:
    """True when ``recorded`` is a skipped write that left a recorded ``down`` in place.

    A one-section write's ``previous`` is that section's value as read under the lock.
    """
    return (
        not recorded.written
        and recorded.reason == UNCHANGED
        and _is_down(recorded.previous)
    )


def _record_mcp_status(
    session_id: str, data: dict, *, keep_down: bool = False
) -> WriteOutcome:
    """Write ``data`` as this session's ``mcp`` Session section, replacing it.

    A write replaces the whole section (Statusline Repair ticket 08 Q1, landed
    by 17), so an ``up`` write drops the ``last_error`` a ``down`` one left, and
    a ``latency_ms`` an earlier probe measured.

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
        keep_down: Write nothing when the section already records ``down``,
            checked under the cache lock. The outcome is then
            ``written=False, reason=UNCHANGED`` with the kept section as
            ``previous``.

    Returns:
        The library's outcome: the file it targeted, whether the write landed
        and why not, and whether it rebuilt an unreadable cache. Until
        Statusline Repair ticket 12 this returned the path the hook computed
        for itself, so a write that failed was cited as recorded.
    """
    return _session_update(
        session_id, "mcp", data, skip_if=_is_down if keep_down else None
    )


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

    def allowed(
        data: dict,
        undetermined: list[str] | None = None,
        *,
        unknown: bool = False,
    ) -> None:
        if state["consecutive_failures"] > 0:
            reset_mcp_failures(hook_input)
            state["consecutive_failures"] = 0
        _emit_health(
            liveness_ok=True,
            session_id=session_id,
            state=state,
            hook_input=hook_input,
            undetermined=undetermined,
            unknown=unknown,
            # No evidence either way is not evidence of life: a recorded ``down`` stays.
            recorded=_record_mcp_status(session_id, data, keep_down=unknown),
        )

    def healthy(latency_ms: int | None, undetermined: list[str] | None = None) -> None:
        data: dict[str, Any] = {"status": "up"}
        if latency_ms is not None:
            data["latency_ms"] = latency_ms
        allowed(data, undetermined)

    def failed(last_error: str) -> None:
        state["consecutive_failures"] = bump_mcp_failures(hook_input)
        _emit_health(
            liveness_ok=False,
            session_id=session_id,
            state=state,
            hook_input=hook_input,
            last_error=last_error,
            recorded=_record_mcp_status(
                session_id, {"status": "down", "last_error": last_error}
            ),
        )

    # --- Tier 1: PID check (fast, no network) ---
    pid_check = _check_pid_alive(session_id)
    if pid_check.verdict is True:
        # Alive by Tier 1; the sidecar is connected to only to time it (P3).
        healthy(_check_sidecar_alive(session_id).latency_ms)
        return
    if pid_check.verdict is False:
        failed("pid-check-failed")  # every PID file named a dead process -- definitive
        return

    # --- Tier 2: TCP sidecar fallback (no PID files, or liveness undetermined) ---
    # An ``unknown`` from Tier 1 lands here on purpose (ticket 20): it is not
    # evidence of death, so it neither bumps the breaker nor unlinks anything.
    tcp_result = _check_sidecar_alive(session_id)
    if tcp_result.verdict is True:
        healthy(tcp_result.latency_ms, undetermined=pid_check.unknown)
        return
    if tcp_result.verdict is False:
        failed("tcp-unreachable")  # fresh port file but sidecar not responding
        return

    # Neither tier decided -- no sidecar expected (stdio mode) or a stale port cleaned. Allow
    # the tool call; if the MCP server is truly down, Claude Code reports the error on the tool
    # result. Record what is known, which is nothing (ticket 10 Q3, landed by 19: it was `up`).
    allowed({"status": "unknown"}, pid_check.unknown, unknown=True)


def _emit_health(
    *,
    liveness_ok: bool,
    session_id: str,
    state: dict[str, Any],
    hook_input: dict | None = None,
    undetermined: list[str] | None = None,
    unknown: bool = False,
    last_error: str | None = None,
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
    60); with the strike count it lets the summary name the failure.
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
