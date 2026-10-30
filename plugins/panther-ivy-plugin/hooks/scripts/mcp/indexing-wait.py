#!/usr/bin/env python3
"""SessionStart hook: wait for the ivy-lsp MCP server to be ready.

**This hook is the STARTUP WAIT, and it is deliberately NOT part of the ivy-tools preflight chain**
(ticket 15 of the hook-tool-contract map, 2026-09-12). The chain -- ``mcp/unknown-params.py``
(well-formedness), ``mcp/health.py`` (liveness), ``mcp/indexing-ready.py`` (readiness) -- runs on
PreToolUse and may deny a call. This one runs once on SessionStart and **never denies anything**; it
blocks at entry so the first tool call does not race a starting server. Different event, different
failure semantics, hence a separate name: calling all four "the readiness trio" is what let a layered
contract read as redundancy. The full chain table is in ``mcp/indexing-ready.py``'s docstring.

Bails early on ``[MCP-FATAL]`` or a dead MCP PID. Surfaces a single status line (and a
model-readiness hint) as ``additionalContext`` for Claude.

**What it waits FOR changed in ticket 15 (R14).** It used to return as soon as ``[MCP-READY]``
appeared. That sentinel is written by ``ivy_lsp.mcp.startup`` and means only "server initialized,
tools registered" -- measured 2026-09-12 across six real starts, it precedes the semantic model
being warm by **10.1 s on a cold start** (19-82 ms warm). So the wait finished ~10 s before the
thing a session actually needs. It now treats ``[MCP-READY]`` as a **liveness precondition** and
waits for a genuine readiness signal, consistent with R2 demoting that sentinel out of
``indexing-ready.py``'s readiness signals.

Because it now waits for something real, its budget became load-bearing: see ``_wait_budget``.
At that deadline it records this session's ``lsp`` from one read of its LSP log, and tells the model
the ``mcp`` verdict it records (``_timeout_context``; Statusline Repair ticket 28).

**The budget is 10 s by default**, read at each start by ``_wait_budget``: ``IVY_LSP_INDEX_TIMEOUT``
decides first and may lengthen it up to 25 s, then the plugin option ``startup_wait_seconds``, which
can only shorten it (0 to 10). Every wait in this hook is charged inside it, the LSP's included. At
0 the wait is off: nothing sleeps, the launch's reset still runs, each kind of evidence gets one
look, and every line says ``wait off by <name>=0``. A value not used as written is a ``WARN:`` on
the user's line and one sentence to the model, at every start while it holds.

**Before it waits, it lets this session's server appear** (Statusline Repair tickets 26 and 27,
2026-10-03). Claude Code starts the server and runs the SessionStart hooks at the same moment, and
the server's log and PID file appear 0.8-1.27 s after this hook starts (measured by 26). So a hook
that found neither and concluded "nothing is starting" skipped in every fresh session and after
every ``/clear``. It now polls a grace for either, charged inside the wait's budget, and records
nothing when none appears: a grace without files is not evidence of death. The grace is
``_SERVER_APPEAR_GRACE_S`` on a startup or a ``/clear``, and the whole budget on a resume
(below). It runs only with a **Workspace root**, the one its final write needs; without one it
skips at once.

**On a resumed id it judges only this launch's server** (Statusline Repair ticket 35, plan-time
ruling P1). A ``--resume`` reuses the session id, so the previous launch's PID file and MCP log are
this session's by name. The hook lists them once, before its grace (``server_evidence.mcp_files``);
a listed file whose process is definitely dead neither ends the grace nor makes the wait or the
final verdict say ``died`` (``_this_launch_pids``), while a listed file whose process is alive or
undetermined still counts. Until 35 the previous launch's log ended the grace at once, and a lone
dead PID file ended the wait as ``died`` whenever this hook read it before ``cleanup/stale-pids.py``
unlinked it -- a race nothing orders (ticket 29). The accepted cost: a server of this launch that
dies before the first look reads as a timeout, not ``died``.

**A resume's grace is the whole budget** (Statusline Repair ticket 47, the user's ruling P3). Until
35 the previous launch's log ended a resume's grace at once, so the 20 s readiness wait absorbed a
late launcher. 35 removed that, and the 5 s grace then ended two of three measured resumed launchers
(+4.86 s, +5.11 s and about +10.5 s; ticket 29) with nothing recorded. On ``source == "resume"`` the
grace polls up to the budget's deadline, and the readiness wait gets what remains. A server
that never comes still blocks the whole budget, as it did before 35, but records nothing instead of
``down`` + ``startup-timeout``. Startup and ``/clear`` keep 26's 5 s.

**A new launch starts with no Session section** (Statusline Repair ticket 48, 36's rulings R4 and
R5). A ``--resume`` is a new **Launch** of the same session, and
it inherits the previous launch's ``statusline-session.json`` in its Session folder. At its first look,
after the Workspace-root gate and before the grace, the hook removes every Session section without
the provisional marker (``clear_previous_launch_sections``), keyed on the root its final write keys
on; every line after that names what went (``; cleared the previous launch's mcp+lsp from
<path>``), and a fresh start's line is unchanged. Until 48 a grace that recorded nothing left 29's
stuck ``lsp`` ``merge 462/646`` and, since 35, a previous ``mcp: up`` on the bar. The previous
launch's LSP log is no log of this launch either (plan-time rulings P2 and P3,
``server_evidence.lsp_log_path``): one born before this Claude Code process started is skipped, so a
resume records 61's ``not started``, never the dead log's ``down``.

**A new launch starts with no server slot either.** Two side-state slots describe a launch's
servers: the indexing gate's denial counter and the MCP health strikes (``per_launch`` in
``lib/side_state/slots.py``). A resumed launch keeps the session id, so it would read back a counter
already past the point where the gate stops denying, or strikes already at the deny. As soon as the
payload's session is known, and before the Workspace-root gate -- the slots follow the session, not
the root the final write needs -- the hook deletes both (``SideState.start_launch``), and every line
after that says so, only when one was there (``; cleared the previous launch's denial count and MCP
health strikes``). ``compact`` and ``fork`` never reach it: a compaction continues the same launch,
and a fork has a session id of its own. Every other slot is the conversation's and is read back as
the previous launch left it.

Replaces ``wait-for-indexing.sh``. The bash predecessor sourced
``statusline_update_helper.sh``; the Python rewrite calls
``statusline_cache.update_sections_from_hook`` directly, once, for both sections.

The harness kills this hook with SIGTERM if it exceeds its hooks.json timeout, and nothing the hook
writes after that reaches anyone (measured 2026-09-09). The bash predecessor's ``trap`` handler and
this file's ``signal.signal(SIGTERM, ...)`` port were therefore dead code -- and the port ended in
``sys.exit(0)``, which under ``run_hook_main``'s outcome record would have written a normal-looking
end row for a run that was in fact killed. Both are gone (hook-review ticket 12 ruling 9, landed by
ticket 37, 2026-09-21). The budget is sized so the hook exits normally, and a timeout's evidence is
a start row with no end row in ``.observability/sessions/<sid>/hook-outcomes.jsonl``.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Mapping, NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (  # noqa: E402
    emit_hook_output,
    emit_noop,
    launcher_workspace_root,
    push_warning,
    read_pid_file,
    read_stdin,
    run_hook_main,
    session_selection,
)
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.plugin_option import option_env, parse_number  # noqa: E402
from lib import server_evidence  # noqa: E402
from lib.freshness import count_ivy_files  # noqa: E402
from lib.side_state import INDEXING_DENY, MCP_HEALTH, side_state  # noqa: E402
from lib.statusline_cache import (  # noqa: E402
    NOTHING_TO_CLEAR,
    WriteOutcome,
    clear_previous_launch_sections as _statusline_clear_previous_launch,
    update_session_sections_from_hook as _statusline_update_sections,
    workspace_root_for,
)

# Every read of the MCP log, the LSP log and the PID files -- their paths, the pre-warm sentinels
# and the sanitiser that makes a quoted log line safe -- is owned by ``lib/server_evidence.py``
# since hook-to-tool-contract ticket 21, owner-gated there once, and reads this session's own
# evidence alone since Statusline Repair ticket 20. This hook keeps its own question (has THIS
# session's server become READY since session entry?) and its budget.

# The SessionStart registration in hooks.json caps this hook at 30s;
# clamp to 25 so there is margin for the rest of the hook's own work
# (log tailing, statusline writes) before the harness kills the process.
#
# Default raised 12 -> 20 by ticket 15 R15 (2026-09-12), and the reason is R14: the wait now returns
# on a genuine readiness signal rather than on ``[MCP-READY]``, so it actually waits out the
# cold-start gap it used to skip. That gap measured **10.1 s**. A 12 s budget left under 2 s of
# margin, so the common cold start would have timed out -- and timed out SILENTLY, because a hook
# cannot report its own timeout (the outcome record's start row with no end row is the evidence).
# 20 s is ~2x the measurement, stays 5 s
# under the clamp and 10 s under the registration timeout so the hook always exits normally.
#
# The cost is real and deliberate: a cold session start can now block ~10-20 s where it previously
# returned in about a second. It returned early by reporting readiness it had not established.
#
# Default lowered 20 -> 10. The premise of 20 was a 10.1 s cold-start gap, and that gap is now
# minutes: the semantic model takes minutes to build, so the wait usually ends on its deadline
# having learned only "tools registered, not ready" (81 of 101 recorded waits spent the full 20 s).
# A longer wait bought nothing but a slower start. The plugin option ``startup_wait_seconds`` can
# shorten it further, to 0 for no wait; it cannot lengthen it. ``IVY_LSP_INDEX_TIMEOUT`` decides
# first and may lengthen it up to the 25 s clamp. Since the LSP's wait is charged inside the budget
# too (``_wait_for_lsp_indexed``), the clamp keeps the hook 5 s under its 30 s registration.
#
# The budget is read in ``main`` by ``_wait_budget``, never at import: a ``number`` option may be
# fractional, and a cast that raised at import ran outside ``run_hook_main``'s crash guard.
_WAIT_VARIABLE = "IVY_LSP_INDEX_TIMEOUT"
_WAIT_OPTION = "startup_wait_seconds"
_DEFAULT_WAIT_S = 10
_MIN_WAIT_S = 0
_OPTION_MAX_WAIT_S = 10
_VARIABLE_MAX_WAIT_S = 25
_LSP_GRACE_S = 5

# How long the wait lets this session's server write its log or PID file before giving up on it
# (Statusline Repair ticket 26, R1). About 4x the worst measured gap, 1.27 s. Charged inside
# the wait's budget, never on top: the grace and the readiness wait share one deadline from
# ``_START``, so the budget / 25 s clamp / 30 s registration ladder above is unchanged. Not to
# be confused with ``_LSP_GRACE_S``, which bounds the wait for the LSP's ``Indexed`` line. A resume
# does not use it: its grace is the whole budget (ticket 47, P3; ``_appear_grace_s``).
_SERVER_APPEAR_GRACE_S = 5

_START = time.monotonic()


class WaitBudget(NamedTuple):
    """The startup wait's budget and where it came from."""

    #: The budget in seconds; 0 switches the wait off.
    seconds: float
    #: The name that decided it, as the hook's lines name it; empty when the default stands.
    source: str
    #: One line for each value that was not used as written.
    warnings: list[str]

    @property
    def off(self) -> bool:
        """Whether the wait is switched off: nothing sleeps, and each kind of evidence gets one look."""
        return self.seconds == 0

    def within(self) -> str:
        """The budget as the lines say it: ``within 10s``, or the one look when the wait is off."""
        if self.off:
            return f"at its one look (the startup wait is off by {self.source}=0)"
        return f"within {self.seconds:g}s"

    def after(self) -> str:
        """``after 10s``, or the one look when the wait is off."""
        if self.off:
            return f"at its one look (the startup wait is off by {self.source}=0)"
        return f"after {self.seconds:g}s"

    def model_note(self) -> str:
        """What the model is told when a value was not used as written, else ""."""
        if not self.warnings:
            return ""
        tag = "[ivy-indexing] "
        reasons = "; ".join(w[len(tag) :] if w.startswith(tag) else w for w in self.warnings)
        used = self.source or "the default"
        return (
            f"\n[ivy-indexing] The startup wait used {self.seconds:g} s ({used}), not the value "
            f"set: {reasons}."
        )


def _wait_budget(environ: Mapping[str, str]) -> WaitBudget:
    """The startup wait's budget: the variable, then the plugin option, then the default.

    ``IVY_LSP_INDEX_TIMEOUT`` decides first and may lengthen the wait up to
    ``_VARIABLE_MAX_WAIT_S``; the plugin option can only shorten it, to ``_OPTION_MAX_WAIT_S`` at
    most. A value above its bound moves to the bound. A negative and a non-number are no opinion,
    so the next name decides. 0 is a value: it switches the wait off. Each value not used as written
    yields one warning line, said at every start while it holds. An unset or blank value is silent.

    Args:
        environ: The environment to read.

    Returns:
        The budget, the name that decided it (empty for the default) and the warnings.
    """
    names = (
        (_WAIT_VARIABLE, _WAIT_VARIABLE, _VARIABLE_MAX_WAIT_S),
        (option_env(_WAIT_OPTION), f"the plugin option {_WAIT_OPTION}", _OPTION_MAX_WAIT_S),
    )
    seconds: float = _DEFAULT_WAIT_S
    source = ""
    clamped = ""
    passed_over: list[str] = []
    for name, label, bound in names:
        raw = environ.get(name)
        if raw is None or not raw.strip():
            continue
        value = parse_number(raw)
        if value is None or value < _MIN_WAIT_S:
            shown = repr(raw) if value is None else raw.strip()
            passed_over.append(f"{label}={shown}")
            continue
        if value > bound:
            clamped = f"[ivy-indexing] {label}={raw.strip()} is above {bound}: the wait is {bound} s"
            value = bound
        seconds, source = value, label
        break
    # A name is passed over only before the one that decides, and the variable is read first, so
    # what decides after a passed-over name is the stored option or the default.
    used = "the stored option" if source else "the default"
    warnings = [
        f"[ivy-indexing] {said} is not a wait: using {used}, {seconds:g} s" for said in passed_over
    ]
    if clamped:
        warnings.append(clamped)
    return WaitBudget(seconds, source, warnings)


def _this_sessions_workspace_root() -> Path | None:
    """The root this session's final write is handed, or ``None`` when that write cannot land.

    The launcher's root (``launcher_workspace_root()``), which the statusline library files the
    session file under, in the session's Session folder; ``None`` when it has no **Workspace
    root** (``workspace_root_for``), because the library writes nothing then. So the gate it
    serves holds exactly when that write could land: a bare ``.ivyworkspace`` with no
    ``protocol-testing/`` within ten levels is no root here either (ticket 27, plan-time ruling
    P1). The root is returned as the launcher found it, not normalised, so the reset and the final
    write name the same folder from a start deep enough to keep a protocol directory's root.
    """
    root = launcher_workspace_root()
    if root is None or workspace_root_for(root) is None:
        return None
    return root


def _this_launch_pids(
    pids: server_evidence.PidEvidence, inherited: server_evidence.McpFiles
) -> server_evidence.PidEvidence:
    """``pids`` without the dead PID files the first look listed: what this launch's server says.

    A ``--resume`` reuses the session id, so the previous launch's PID file is this session's by
    name (Statusline Repair ticket 35, plan-time ruling P1). A listed file whose process is
    definitely dead is that launch's leftover and is dropped; a listed file whose process is alive
    or undetermined is kept, as R-a's tests pin, and so is every file the first look did not hold.

    Args:
        pids: This session's PID evidence, as ``server_evidence.mcp_pids`` read it.
        inherited: The first look, taken before the grace.

    Returns:
        The evidence with its state recomputed: ``alive``, else ``unknown``, else ``dead``, else
        ``none``.
    """
    dead = [pf for pf in pids.dead if pf not in inherited.pid_files]
    if pids.alive:
        state = "alive"
    elif pids.unknown:
        state = "unknown"
    elif dead:
        state = "dead"
    else:
        state = "none"
    return server_evidence.PidEvidence(state, pids.alive, dead, pids.unknown)


def _this_launch_server_appeared(session_id: str, inherited: server_evidence.McpFiles) -> bool:
    """Whether this session's MCP evidence now speaks for this launch's server (ticket 35, P1).

    A PID file or log the first look did not hold is this launch's. A listed PID file counts while
    its process is alive or undetermined, and a listed log while its owner is; a listed file whose
    process is definitely dead is a previous launch's leftover on a resumed id. The listing is read
    first because it spends no ``ps``.
    """
    now = server_evidence.mcp_files(session_id)
    if (now.pid_files - inherited.pid_files) or (now.logs - inherited.logs):
        return True
    if _this_launch_pids(server_evidence.mcp_pids(session_id), inherited).state != "none":
        return True
    return any(server_evidence.log_owner(Path(log)) in ("alive", "unknown") for log in now.logs)


def _appear_grace_s(source: str, budget: float) -> float:
    """How long the grace lets this session's server appear, for the payload's ``source``.

    A resume gets the whole budget (Statusline Repair ticket 47, the user's ruling P3): resumed
    launchers were measured at +4.86 s, +5.11 s and about +10.5 s (ticket 29), while a fresh
    start's server appears within 0.8-1.27 s (ticket 26). Every other source keeps
    ``_SERVER_APPEAR_GRACE_S``, and a budget under it ends the grace at the budget.

    Args:
        source: The SessionStart payload's ``source``.
        budget: The wait's budget in seconds, from ``_wait_budget``.

    Returns:
        The grace in seconds, charged inside the budget from ``_START``.
    """
    if source == "resume":
        return budget
    return min(_SERVER_APPEAR_GRACE_S, budget)


def _await_this_sessions_server(
    session_id: str, *, inherited: server_evidence.McpFiles, grace_s: float
) -> bool:
    """Poll for this launch's MCP log or PID file; whether either appeared within the grace.

    Once a second, like ``_wait_for_mcp_ready``, until ``_START`` plus ``grace_s``. The last sleep
    is cut to what remains, so the deadline is never overshot.

    Args:
        session_id: The payload's session id; a peer's server never ends this session's grace.
        inherited: The first look (Statusline Repair ticket 35). On a resumed id the previous
            launch's log used to end the grace at once, because ``mcp_log_path`` falls back to the
            newest log by name; a listed file whose process is definitely dead no longer does.
        grace_s: The grace for the payload's source, from ``_appear_grace_s``: the whole budget on
            a resume, else 5 s or the budget, whichever is shorter (ticket 47).
    """
    deadline = _START + grace_s
    while True:
        if _this_launch_server_appeared(session_id, inherited):
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(1, remaining))


def _model_warm(mcp: server_evidence.McpLogEvidence) -> bool:
    """Whether the MCP log says the semantic model is warm -- ``[INDEX-MODEL-READY]``, owner-gated.

    ``[MCP-PREWARM-DONE]`` is deliberately NOT consulted (ticket 19): it means every *requested*
    pre-warm stage produced a value, so it is logged with no model at all when model pre-warm is
    switched off, and after ``[INDEX-MODEL-READY]`` whenever a model was warmed. It was tested
    first here, and the engine logged it straight after a failed model build -- so a failed
    pre-warm read as warm. The token and the gate live in ``server_evidence`` (ticket 21).
    """
    return mcp.model == "ready"


def _model_not_requested(mcp: server_evidence.McpLogEvidence) -> bool:
    """Whether the MCP log says the model stage was not requested -- ``[INDEX-MODEL-SKIPPED]``.

    No model is coming, so once the tools are registered there is nothing left to wait for. It is
    never readiness evidence of a model: ``_model_warm`` stays the only reading of one.
    """
    return mcp.model == "off"


def _died_message(pids: server_evidence.PidEvidence) -> str:
    """The "process died" line for a definitely-dead MCP server, naming the first dead PID.

    The evidence carries file paths, so the PID is re-read from the file; should the file vanish in
    between (a cleanup sweep), the line names the file rather than printing ``PID=None``.
    """
    first = pids.dead[0] if pids.dead else ""
    pid = read_pid_file(first) if first else None
    named = f"PID={pid}" if pid is not None else f"PID file {Path(first).name or '?'}"
    return f"[ivy-indexing] MCP server process died ({named})"


def _wait_for_mcp_ready(
    session_id: str, *, inherited: server_evidence.McpFiles, budget: float
) -> tuple[bool, str]:
    """Poll this session's MCP log until its server is READY. Returns (ready, optional_error_msg).

    **``[MCP-READY]`` is a precondition here, not the finish line** (ticket 15 R14). It means "tools
    registered" and arrives a measured 10.1 s before the semantic model is warm on a cold start, so
    returning on it reported a readiness that did not exist yet. The wait now needs *both*: the
    server up (``[MCP-READY]``) **and** a real readiness signal -- the model warm, or the LSP having
    finished indexing, either of which means an ivy-tools call can be answered.

    Every sentinel is read only from a log whose owner is not definitely gone
    (``server_evidence.mcp_log``). ``[MCP-READY]`` and ``[MCP-FATAL]`` are each written by a
    *running* server, so finding either in a log whose owner has exited is evidence about a
    previous server: such a log yields no signal at all and the poll simply continues -- reporting a
    dead server stays the job of the PID-file branch below, which reads the PID files rather than
    the log and so cannot be fooled the same way. An owner ``ps`` cannot see is *undetermined*: its
    log is trusted (ticket 23, ruling 3), and a crash reported from it says so.

    **Only a definite ``dead`` ends the wait early** (user ruling R-a, ticket 21, 2026-09-23). Until
    then this read liveness through ``is_pid_alive``, which collapses "``ps`` could not run" into
    "dead" -- so under a sandbox that refuses ``ps``, a live server was reported as "process died"
    on the first iteration. An ``unknown`` liveness is *undetermined*, never dead (``CONTEXT.md``),
    and the poll continues; so does one whose scan met a dead file beside a live or undetermined one.

    The log is re-resolved every iteration on purpose: a server starting up writes its PID file and
    its session log partway through this wait, which is exactly the cold-start case the wait exists
    for.

    **A death is this launch's only** (Statusline Repair ticket 35, plan-time ruling P1). A
    ``--resume`` reuses the session id, so a dead PID file the first look listed is the previous
    launch's leftover, and ``_this_launch_pids`` drops it: until 35 a lone one ended the wait as
    ``died`` at the first poll whenever this hook read it before ``cleanup/stale-pids.py`` unlinked
    it, a race nothing orders (ticket 29). The accepted cost: a server of this launch that died
    before the first look reads as a timeout, not ``died``.

    **It looks before it checks the clock**, as the grace does: a budget of 0 still takes one look,
    and the last sleep is cut to what remains, so the deadline is never overshot.

    Args:
        session_id: The payload's session id. Only this session's log and PID files are read
            (Statusline Repair ticket 20); a peer's ready server never ends this session's wait.
        inherited: The first look, taken before the grace (ticket 35).
        budget: The wait's budget in seconds, from ``_wait_budget``; the deadline is ``_START``
            plus it.
    """
    deadline = _START + budget
    while True:
        mcp = server_evidence.mcp_log(session_id)
        if mcp.fatal_line:
            note = " (log owner undetermined)" if mcp.owner == "unknown" else ""
            return False, f"[ivy-indexing] MCP server CRASHED{note}: {mcp.fatal_line}"
        if mcp.tools_registered:
            # Server is up. Now wait for something that means it can actually answer.
            # Registered tools alone finish the wait in one case only: the model stage was not
            # requested, so no model is on its way to wait for. Everywhere else they stay the
            # precondition above, never the finish line.
            if _model_warm(mcp) or _model_not_requested(mcp) or _indexed_line(session_id):
                return True, ""
        pids = _this_launch_pids(server_evidence.mcp_pids(session_id), inherited)
        if pids.state == "dead":
            return False, _died_message(pids)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False, ""
        time.sleep(min(1, remaining))


def _indexed_line(session_id: str) -> str:
    """This session's last ``Indexed N files`` line, or "" when its LSP log carries no usable one.

    Empty for a log whose writing process has exited: that line counts a *previous* session's
    index. ``server_evidence.lsp_log`` owns the read and its gate (ticket 21); until ticket 14 this
    hook reported a dead session's count, while ``indexing-ready.py`` already gated the same file.

    An owner ``ps`` cannot see is *undetermined*: the line is trusted and says so (ticket 23,
    ruling 3, landed by 24).
    """
    lsp = server_evidence.lsp_log(session_id)
    if lsp.indexed_line and lsp.owner == "unknown":
        return f"{lsp.indexed_line} (log owner undetermined)"
    return lsp.indexed_line


def _wait_for_lsp_indexed(session_id: str, *, budget: float) -> tuple[bool, str]:
    """Best-effort wait, once the MCP server is ready, for this session's LSP `Indexed N files`.

    Returns (indexed, status_line). Runs on the ready path alone: at the deadline the budget is spent,
    and ``main`` reads the LSP log once instead (Statusline Repair ticket 28, plan-time ruling P1),
    so the single probe this function made for that case is gone.

    **Charged inside the budget**: it waits up to ``_LSP_GRACE_S`` more, and never past ``_START``
    plus the budget. On top of it, a budget at the 25 s clamp could reach the 30 s registration,
    and a hook cannot report its own timeout.

    Args:
        session_id: The payload's session id.
        budget: The wait's budget in seconds, from ``_wait_budget``.
    """
    if server_evidence.lsp_log_path(session_id) is None:
        return False, ""
    deadline = min(time.monotonic() + _LSP_GRACE_S, _START + budget)
    while True:
        line = _indexed_line(session_id)
        if line:
            return True, line
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False, "still indexing"
        time.sleep(min(1, remaining))


def _workspace_info(hook_input: dict | None) -> str:
    """Compose the "Active workspace: ..." status suffix.

    The group is this session's selection (``session_selection``): its own
    choice, kept in its Session folder, else the starting workspace. No
    variable in the hook's environment is read for it: a hook process is never
    handed the session's selection, and one exported at session start would be
    stale after the session's next switch.

    Args:
        hook_input: The parsed hook payload, whose session names the selection.
    """
    active = session_selection(hook_input).group
    if not active:
        return ""
    workspace_root = launcher_workspace_root()
    if workspace_root is None:
        return f" Active workspace: {active}."
    proto_dir = workspace_root / "protocol-testing" / active
    ivy_count, truncated = count_ivy_files(proto_dir)
    marker = "+" if truncated else ""
    return f" Active workspace: {active} ({ivy_count}{marker} .ivy files)."


def _model_msg(mcp: server_evidence.McpLogEvidence) -> str:
    """The `` Model: …`` phrase for this session's model, said on the ready line and at the deadline.

    The status is ``server_evidence.model_status``, the rule the bar's ``model`` section reads too
    (Statusline Repair ticket 52; this hook's own ``_model_status`` until then), so the line and the
    bar say the same thing: a build past its reporting deadline is said to be one, as the bar's
    ``model:building !`` shows it.

    Args:
        mcp: This session's MCP log evidence.
    """
    model_status = server_evidence.model_status(mcp)
    if model_status == "ready":
        return " Model: ready."
    if model_status == "failed":
        # Ticket 15 R12. Without this branch a failed pre-warm fell through to the "builds lazily"
        # default, which reads as normal -- so the one state the user most needs to know about was
        # the one rendered most reassuringly.
        return (
            " Model: PRE-WARM FAILED. Coverage and traceability tools may return empty or"
            " incomplete results; run /nct-health to diagnose before trusting them."
        )
    if model_status == "building" and mcp.model_late:
        return " Model: building, past its reporting deadline (still running)."
    if model_status == "building":
        return " Model: building (will be ready for coverage/traceability tools shortly)."
    if model_status == "off":
        return " Model: off (pre-warm not requested; it builds at the first tool call that needs it)."
    return " Model builds lazily on first tool call."


def _engine_words(mcp: server_evidence.McpLogEvidence) -> str | None:
    """Which engine code this session's MCP server runs, in words, or None when its log was not read.

    Read from that server's own ``[ENGINE]`` start-up line, and worded by
    ``server_evidence.engine_phrase``, the rule the SessionStart card's ``Engine:`` clause reads
    too. A log that was not read -- none, a dead owner's, an unreadable one -- says nothing.

    Args:
        mcp: This session's MCP log evidence.
    """
    if not mcp.readable:
        return None
    if mcp.engine is None:
        return "unknown (no engine line in this session's MCP log)"
    return server_evidence.engine_phrase(mcp.engine)


def _engine_msg(mcp: server_evidence.McpLogEvidence) -> str:
    """The `` Engine: …`` phrase, said right after the Model phrase: which engine code runs.

    Args:
        mcp: This session's MCP log evidence.
    """
    words = _engine_words(mcp)
    return "" if words is None else f" Engine: {words}."


def _engine_clause(mcp: server_evidence.McpLogEvidence) -> str:
    """The user's ``; engine: …`` clause, on the lines whose model text carries the Engine phrase.

    Args:
        mcp: This session's MCP log evidence.
    """
    words = _engine_words(mcp)
    return "" if words is None else f"; engine: {words}"


def _lsp_clause(lsp: server_evidence.LspLogEvidence, section: dict | None) -> str:
    """The `` LSP: …`` clause for the ``lsp`` section this run records, or "" when it records none.

    Built from the recorded section, so the line and the bar say the same thing (Statusline Repair
    ticket 28); ``still indexing`` carries the scan's ``phase k/N`` when the log has one.

    Args:
        lsp: This session's LSP log evidence, read once by ``main``.
        section: The ``lsp`` section ``main`` records, or None.
    """
    if section is None:
        return ""
    if section["status"] == "not started":
        return (
            " LSP: not started (Claude Code starts it at the first .ivy edit or LSP request)."
        )
    if section["status"] == "ready":
        note = " (log owner undetermined)" if lsp.owner == "unknown" else ""
        return f" LSP: {lsp.indexed_line}{note}."
    counts = section.get("indexing")
    progress = (
        f" ({counts['phase']} {counts['done']}/{counts['total']})" if counts else ""
    )
    return (
        f" LSP: still indexing{progress}. Wait 10 seconds for indexing to finish before"
        " calling MCP tools."
    )


#: The retry sentence for a server that may still come up -- the timeout's whole text until
#: ticket 28, kept where it is still true.
_RETRY_ADVICE = (
    "If an ivy MCP tool call fails with a server error, wait 10 seconds and retry the same call"
    " up to 3 times before reporting failure to the user."
)


def _timeout_context(
    mcp_status: dict, owner_note: str, ready_parts: str, budget: WaitBudget
) -> str:
    """What the deadline tells the model: the ``mcp`` verdict this run records, in words.

    Statusline Repair ticket 28, plan-time ruling P2. Until 28 every deadline said "MCP server did
    not start within Ns", while the final verdict recorded ``up`` whenever the tools had
    registered -- since ticket 15's R14 the wait times out on readiness, not on start -- so the model
    was told the opposite of what the bar showed. Composed from the value the write records, so the
    two cannot disagree again.

    Args:
        mcp_status: The ``mcp`` section the final verdict records (``server_evidence.mcp_section``).
        owner_note: `` (log owner undetermined)`` when the MCP log's owner is undetermined, else "".
        ready_parts: The ready line's Model phrase, Engine phrase, LSP clause, workspace suffix
            and retry note, which the ``up`` case reuses whole.
        budget: The wait's budget, which says how long the wait ran, or that it was off.
    """
    status = mcp_status["status"]
    if status == "up":
        # `up` rests on the MCP log's `[MCP-READY]`, so an undetermined owner is said (ticket 23).
        evidence = "tools registered; log owner undetermined" if owner_note else "tools registered"
        return (
            f"[ivy-indexing] MCP server up ({evidence}) but not ready "
            f"{budget.within()}.{ready_parts}"
        )
    if status == "starting":
        return (
            f"[ivy-indexing] MCP server still starting {budget.after()}: its process is "
            f"alive but has not registered its tools. {_RETRY_ADVICE}"
        )
    if status == "unknown":
        return (
            f"[ivy-indexing] MCP server not judged {budget.after()}: no tools registered and "
            "its liveness could not be read; mcp/health.py checks it at the first ivy-tools "
            f"call. {_RETRY_ADVICE}"
        )
    if mcp_status.get("last_error") == "died":
        return (
            "[ivy-indexing] MCP server process died before it registered its tools. "
            "Run /nct-health before calling ivy-tools."
        )
    return (
        f"[ivy-indexing] WARNING: MCP server did not start {budget.within()}: no tools "
        "registered and no PID file of this session's. Run /nct-health before calling ivy-tools."
    )


#: Sources this hook does **not** wait on.
#:
#: ``compact`` continues the same process, so there is nothing to wait for.
#:
#: ``fork`` is the deliberate exception to ticket 16's general "not ``compact``" rule, and it is
#: an exception rather than an oversight. A fork copies the parent's context, so the
#: ``[ivy-indexing]`` readiness line the parent already received is present in the forked
#: session; re-running buys a re-delivery of text the model can already read, and ticket 10
#: measured this hook at **12.80 s against an already-warm server**. The neighbouring
#: ``cleanup/stale-workflow.py`` *is* widened to ``fork``, because its absence is a correctness
#: problem rather than a latency one -- the two hooks are ruled separately on purpose.
#:
#: Note the asymmetry with the positive enumeration this replaced: a source value Claude Code
#: adds later is **not** in this set, so it waits (costing latency) instead of silently leaving
#: the model with no readiness line. That is the safe direction for this hook.
#:
#: ``clear`` is the first source to arrive through that asymmetry, and ticket 17 ruled its
#: inclusion **deliberate rather than incidental**. ``/clear`` emits a fifth SessionStart
#: source (measured: 697 occurrences across ``~/.claude/debug/``, against ``compact``'s 378
#: and ``resume``'s 53; the 2.1.268 binary carries ``SessionStart hooks after /clear
#: aborted:``). It is the one source where the skip branch's reasoning inverts: a ``/clear``
#: **wipes the conversation**, so unlike a fork it inherits no ``[ivy-indexing]`` line at all,
#: and skipping would leave the model with no readiness signal exactly when it has lost every
#: other piece of context. The ~12.80 s is the accepted price. Before ticket 16 the
#: ``startup|resume`` matcher excluded ``clear`` as a side effect of excluding everything
#: unnamed, so this hook had been silent on every ``/clear`` -- the negative gate closed that
#: without anyone noticing, which is the asymmetry above working as intended.
#:
#: One consequence to keep in view when editing the skip branch: its message says "context is
#: inherited", which is true of ``compact`` and ``fork`` and **false** of ``clear``. That
#: stays consistent only because ``clear`` never reaches that branch. Adding ``clear`` to this
#: set would therefore need the message reworded, not just the set widened.
_SOURCES_WITHOUT_A_WAIT = frozenset({"compact", "fork"})


def _reset_clause(outcome: WriteOutcome) -> str:
    """The clause every line after the start-time reset carries (Statusline Repair ticket 48, R5).

    The reset names what it removed, and the file, only when it removed something: a fresh
    start's outcome is ``nothing to clear`` and its line is unchanged. A file the reset rebuilt
    says so through the outcome's own clause, and a failed removal says so, as every statusline
    writer does (``.claude/rules/output-style.md``, "Statusline writers compose from the
    library's outcome").

    Args:
        outcome: :func:`clear_previous_launch_sections`'s result.

    Returns:
        ``"; cleared the previous launch's <sections> from <path>"`` (plus the rebuild clause),
        ``"; previous launch's session sections not cleared (<reason>)"``, or ``""``.
    """
    if outcome.written:
        removed = "+".join(outcome.previous or {})
        cleared = (
            f"; cleared the previous launch's {removed} from {outcome.path}" if removed else ""
        )
        return cleared + outcome.rebuild_clause
    if outcome.reason == NOTHING_TO_CLEAR:
        return ""
    return f"; previous launch's session sections not cleared ({outcome.reason})"


#: What the launch reset's clause calls each per-launch slot.
_LAUNCH_SLOT_WORDS = {
    INDEXING_DENY.name: "denial count",
    MCP_HEALTH.name: "MCP health strikes",
}


def _launch_clause(cleared: list[str]) -> str:
    """The clause every line carries once the launch reset removed a server slot.

    Args:
        cleared: :meth:`SideState.start_launch`'s result, the slots that held a file.

    Returns:
        ``"; cleared the previous launch's <what> and <what>"``, or ``""`` when nothing was
        there. A slot the table above does not name is called by its file name.
    """
    if not cleared:
        return ""
    words = [_LAUNCH_SLOT_WORDS.get(name, name) for name in cleared]
    return "; cleared the previous launch's " + " and ".join(words)


def _should_wait(hook_input: dict) -> bool:
    """Whether this SessionStart should wait for the MCP server.

    Args:
        hook_input: The parsed SessionStart stdin payload.

    Returns:
        True unless the source is one of :data:`_SOURCES_WITHOUT_A_WAIT`.
    """
    return str(hook_input.get("source", "")) not in _SOURCES_WITHOUT_A_WAIT


def _failure_cause(error_msg: str) -> str:
    """Name a failed wait's cause from its message: ``crashed`` or ``died``.

    ``_wait_for_mcp_ready`` returns a message only for those two causes -- an
    ``[MCP-FATAL]`` line (``MCP server CRASHED``) or a dead PID file of this
    session -- and an empty one at its deadline. One reading, for the line and
    the statusline alike.
    """
    return "crashed" if "CRASHED" in error_msg else "died"


def main() -> None:
    """Wait for the MCP server, unless the session's source says not to.

    Scoping moved out of ``hooks.json`` in ticket 16. The registration carried
    ``matcher: "startup|resume"``, and that positive enumeration is what silently dropped
    ``fork`` when Claude Code added it.
    """
    hook_input = read_stdin()
    if not _should_wait(hook_input):
        source = str(hook_input.get("source", ""))
        # Says so rather than returning silently: charter 6 of this map inherits workflow
        # navigation's ruling that nothing goes quiet, because a missing [ivy-*] line is the
        # only observable signature of a hook that timed out. A silent skip would be
        # indistinguishable from this hook being SIGTERMed at its 30 s budget.
        emit_noop("SessionStart", f"{source}: no MCP wait (context is inherited)")
        return

    # Whose server: this session's own, named by the payload alone (Statusline Repair ticket 20).
    # The runtime always sends a session id, so this is the malformed-input case -- said on the
    # hook's own marker rather than as a filterable no-op, and nothing is written for it.
    session_id = payload_session_id(hook_input)
    if session_id is None:
        emit_hook_output(
            "SessionStart",
            system_message=(
                "[ivy-indexing] readiness not judged: the hook input names no session, "
                "so no server is this session's; nothing recorded"
            ),
        )
        return

    # The first look (Statusline Repair ticket 35, plan-time ruling P1), taken as early as the id
    # allows, so the window in which a launcher could write before it is as short as it can be. A
    # `--resume` reuses the session id, so the previous launch's PID file and MCP log are this
    # session's by name; a file listed here whose process is definitely dead is that launch's
    # leftover, and the grace, the wait and the final verdict all read past it
    # (`_this_launch_pids`).
    inherited = server_evidence.mcp_files(session_id)

    # The launch reset of the two server slots: the denial counter and the MCP health strikes
    # describe the previous launch's servers. They are the session's, not the Workspace root's, so
    # this sits above the gate below -- a session with no root still starts its launch without
    # them. `health.py` and `indexing-ready.py`, their only writers, run on ivy-tools calls, which
    # cannot happen during SessionStart, so nothing races it. Every line below names what went.
    launch_note = _launch_clause(side_state(hook_input).start_launch())

    # Gate: only with a Workspace root (Statusline Repair ticket 26, R3; plan-time ruling P1 of 27).
    # Without one the final write below could not land (18's "no root, no write"), and the launcher
    # still starts a server in such a session, falling back to the cwd -- so a grace there would find
    # it and block the session's start for a readiness nobody can record. No grace, no sleep, no write.
    workspace_root = _this_sessions_workspace_root()
    if workspace_root is None:
        emit_hook_output(
            "SessionStart",
            system_message=(
                f"[ivy-indexing] skipped (no workspace root); nothing recorded{launch_note}"
            ),
            additional_context=(
                "[ivy-indexing] No Ivy workspace root resolved for this session (no directory at or "
                "above it holds protocol-testing/), so the startup readiness check did not run and "
                "nothing was recorded. The ivy-tools preflight chain still checks the server at the "
                "first ivy-tools call."
            ),
        )
        return

    # The reset (Statusline Repair ticket 48, landing 36's R4): a `--resume`, or a `/clear` that
    # keeps the id, begins a new Launch of the same session, which reads the previous launch's
    # session file. During SessionStart only `workspace/detect.py` (a provisional `mcp`) and this
    # hook write that file, and `health.py` / `indexing-ready.py` run on ivy-tools calls, which
    # cannot happen yet -- so every value without the provisional marker is the previous launch's,
    # and this is the race-free point to remove it. It keys the file on the root the final write
    # keys on, and is source-agnostic: a fresh start has nothing to remove. Every line below names
    # what went (R5), and then what the launch reset above removed.
    reset_note = (
        _reset_clause(_statusline_clear_previous_launch(str(workspace_root), session_id))
        + launch_note
    )

    # The budget, read here because this is where the wait begins: the branches above wait for
    # nothing. A value not used as written leads the user's line at every start while it holds, and
    # the model is told the budget used and why (``budget_note``, on every line below). At 0 the
    # wait is off: nothing sleeps, each kind of evidence gets one look, and every line says so.
    budget = _wait_budget(os.environ)
    for warning in budget.warnings:
        push_warning(warning)
    budget_note = budget.model_note()
    wait_off = f"[ivy-indexing] wait off by {budget.source}=0: one look"

    # The grace: let this session's server appear before judging it.
    #
    # This guard used to skip whenever the MCP log was absent, which coupled the
    # readiness wait to another SessionStart hook. `cleanup/stale-pids.py`
    # (position 4) unlinked `/tmp/ivy-mcp-latest.log` when its symlink target's
    # PID was dead; this hook (position 8) then found no log and returned
    # immediately. So on *any* cold start after the previous session's MCP died
    # -- the exact case the wait exists for -- the readiness check silently
    # disabled itself. (Not an ordering to arrange around: the hooks of one
    # event overlap -- measured by Statusline Repair ticket 02, F3.1 -- so
    # `hooks.json` array order fixes no sequence.) R10 removed the coupling: a
    # missing log means "no log yet", not "no server", and this session's
    # `mcp-<wshash>-<sid>-<pid>.pid` in its Session folder -- written
    # by the server's launcher, so nothing else can retract it -- answers what the
    # log cannot (ticket 20; any session's file counted until then). The sidecar
    # port file names the workspace's newest server, never this session's.
    #
    # R10 still skipped when neither file existed, on the premise "no readable
    # PID file at all -> nothing is running and nothing is starting". Ticket 26
    # measured that premise false: Claude Code starts the server and runs this
    # hook at the same moment, and the server's log and PID file appear 0.8-1.27 s
    # after this hook starts -- in every fresh session and after every `/clear`.
    # So with neither on disk the hook now polls a grace for either (R1). Once one
    # appears, the wait below runs unchanged: a live or undetermined PID polls, a
    # dead one is reported by `_wait_for_mcp_ready`. If none appears, nothing is
    # recorded (R2): a grace without files is not evidence of death, since a
    # launcher stalled under load looks the same, and `mcp:?` keeps meaning "no
    # evidence" until the preflight chain decides at the first ivy-tools call.
    # The grace is 5 s, or the whole budget on a resume (ticket 47, P3), whose
    # launcher was measured as late as about +10.5 s. Computed once, so the
    # expiry line names the grace the poll actually used.
    grace_s = _appear_grace_s(str(hook_input.get("source", "")), budget.seconds)
    if not _await_this_sessions_server(session_id, inherited=inherited, grace_s=grace_s):
        not_judged = (
            "That is not evidence the server is down: the ivy-tools preflight chain "
            "(mcp/health.py, mcp/indexing-ready.py) decides at the first ivy-tools call."
        )
        if budget.off:
            system_message = (
                f"{wait_off} found no server of this session's; nothing recorded{reset_note}"
            )
            additional_context = (
                f"[ivy-indexing] The startup wait is off by {budget.source}=0: at its one look "
                "this session's MCP server had written no log and no PID file, so nothing was "
                f"recorded. {not_judged}"
            )
        else:
            system_message = (
                f"[ivy-indexing] no server of this session's appeared within {grace_s:g}s; "
                f"readiness not checked, nothing recorded{reset_note}"
            )
            additional_context = (
                f"[ivy-indexing] This session's MCP server wrote no log and no PID file within "
                f"{grace_s:g}s of session start, so the startup readiness check did not run and "
                f"nothing was recorded. {not_judged}"
            )
        emit_hook_output(
            "SessionStart",
            system_message=system_message,
            additional_context=additional_context + budget_note,
        )
        return

    mcp_ready, error_msg = _wait_for_mcp_ready(
        session_id, inherited=inherited, budget=budget.seconds
    )
    # The LSP's 5 s grace runs only after a ready server, and never past the budget's deadline: at
    # the deadline, or after a crash or a death, the budget is spent and the one read below is all
    # the LSP gets (ticket 28, P1).
    lsp_status = (
        _wait_for_lsp_indexed(session_id, budget=budget.seconds)[1] if mcp_ready else ""
    )
    # Read once for the final verdict below, the model phrase and the owner note. An owner `ps`
    # cannot see is *undetermined*: the wait trusted its log and says so on the ready lines
    # (ticket 23, ruling 3); a crash read from such a log says so in `_wait_for_mcp_ready`.
    mcp = server_evidence.mcp_log(session_id)
    # This session's LSP log, read once for the ``lsp`` section and the line that names it.
    lsp = server_evidence.lsp_log(session_id)

    # Statusline cache update: one write for every section (Statusline Repair
    # ticket 12; it was four single-section writes, none of which reported
    # back). ``mcp`` and ``lsp`` are this session's own servers, and ``model``
    # its MCP server's semantic model (ticket 52), so they are Session sections, filed in this session's file whatever ``ivy_workspace``
    # has selected (ticket 10, Q1, Q5 and Q9, landed by 19; hook-review ticket
    # 39's R2 had filed them in the workspace-wide ``default`` partition). This
    # is SessionStart's **final** verdict and carries no ``provisional`` marker,
    # so it replaces ``workspace/detect.py``'s provisional ``starting`` whichever
    # hook writes first, and a late provisional write cannot replace it (Q2/Q7).
    #
    # Its value is the one rule every writer of ``mcp`` reads, handed what this
    # wait saw. That outcome decides before any PID check, so the PID files are
    # read only when the wait reached none, at its deadline -- and then this
    # launch's alone: a dead file the first look listed is a resumed id's
    # leftover and never makes the deadline read ``died``.
    wait_saw = "ready" if mcp_ready else (_failure_cause(error_msg) if error_msg else None)
    pids = (
        None
        if wait_saw
        else _this_launch_pids(server_evidence.mcp_pids(session_id), inherited)
    )
    mcp_status = server_evidence.mcp_section(pids, log=mcp, wait_saw=wait_saw, waited=True)
    sections: dict[str, dict] = {"mcp": mcp_status}
    # ``lsp`` is what this session's LSP log says (ticket 21's R1, as `mcp/indexing-ready.py`
    # records it), whole since a write replaces the section, whatever the MCP wait's verdict
    # (Statusline Repair ticket 28): until 28 only a ready server's run recorded it, so a deadline
    # reached mid-scan recorded no ``lsp`` at all. The after-ready wait's ``still indexing`` keeps
    # the section ``indexing`` when the log has no count yet (ticket 10 Q3).
    lsp_now = server_evidence.lsp_section(lsp)
    # ``not started`` too since Statusline Repair 61 (the user's R8): Claude Code launches its LSP
    # lazily, so a session's bar says so from its start instead of ``lsp:?``.
    if lsp_now["status"] in ("ready", "indexing", "not started"):
        sections["lsp"] = lsp_now
    elif lsp_status == "still indexing":
        sections["lsp"] = {"status": "indexing"}
    # ``model`` is this session's MCP server's semantic model (Statusline Repair ticket 52, 51's
    # R1), recorded whenever the MCP log was read: an unread log records nothing, so ``model:?``
    # keeps meaning "no evidence", as ``mcp:?`` does.
    model_now = server_evidence.model_section(mcp)
    if model_now["status"] != "unknown":
        sections["model"] = model_now
    written = list(sections)
    outcome = _statusline_update_sections(session_id, sections)

    # The T1 clause every line below carries. Composed once, here, because the
    # write-discipline lint follows string assignments to the emit site; and
    # composed from the write's outcome, so a run whose write did not land —
    # no resolvable workspace, or a failed write — claims nothing, and one that
    # replaced an unreadable cache says so (ticket 06 Q2).
    statusline_note = (
        f"; recorded {'+'.join(written)} status to {outcome.path}"
        f"{outcome.rebuild_clause}"
        if outcome.written
        else f"; {'+'.join(written)} status not recorded ({outcome.reason})"
    )

    elapsed = int(time.monotonic() - _START)
    owner_note = " (log owner undetermined)" if mcp.owner == "unknown" else ""
    retry_hint = (
        " Note: If an ivy MCP tool fails unexpectedly, wait 5 seconds and "
        "retry once — the server may be recovering."
    )
    # The ready line's body after its first sentence; the deadline's ``up`` case reuses it whole.
    ready_parts = (
        _model_msg(mcp)
        + _engine_msg(mcp)
        + _lsp_clause(lsp, sections.get("lsp"))
        + _workspace_info(hook_input)
        + retry_hint
    )

    if error_msg:
        emit_hook_output(
            "SessionStart",
            system_message=(
                f"[ivy-indexing] {_failure_cause(error_msg)} "
                f"after {elapsed}s{reset_note}{statusline_note}"
            ),
            additional_context=error_msg + budget_note,
        )
        return

    if not mcp_ready:
        ended = f"{wait_off}, not ready" if budget.off else f"[ivy-indexing] timed out after {elapsed}s"
        # Only the ``up`` deadline line tells the model the Engine phrase, so only it tells the user.
        engine_clause = _engine_clause(mcp) if mcp_status["status"] == "up" else ""
        emit_hook_output(
            "SessionStart",
            system_message=f"{ended}{engine_clause}{reset_note}{statusline_note}",
            additional_context=_timeout_context(mcp_status, owner_note, ready_parts, budget)
            + budget_note,
        )
        return

    additional = f"[ivy-indexing] MCP server ready{owner_note}.{ready_parts}"
    if budget.off:
        additional += (
            f"\n[ivy-indexing] The startup wait is off by {budget.source}=0: the server was ready "
            "at its one look."
        )
    ready = f"{wait_off}, indexed" if budget.off else f"[ivy-indexing] indexed ({elapsed}s)"

    emit_hook_output(
        "SessionStart",
        system_message=(
            f"{ready}"
            f"{_engine_clause(mcp)}"
            f"{'; MCP log owner undetermined' if owner_note else ''}"
            f"{reset_note}{statusline_note}"
        ),
        additional_context=additional + budget_note,
    )


if __name__ == "__main__":
    run_hook_main("SessionStart", main)
