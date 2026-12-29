#!/usr/bin/env python3
"""SessionEnd hook: terminate the MCP servers this session started, drop
their PID files along with any PID file whose process is *definitely* dead,
and leave the session's side-state where it is: it lasts as long as the
session's folder, and nothing here removes any of it.

**Only ``mcp-*``.** A Session folder holds PID files for both of
``start-ivy-server.sh``'s modes, and ``lsp-*`` is exempt from termination:
``.lsp.json`` registers ivy-lsp as a *language server*, so Claude Code
spawned that process and stops it itself. See the skip in :func:`main` for
the measurement that made the exemption necessary rather than merely tidy.
Dead ``lsp-*`` PID files are still swept — sweeping a dead file is not a kill.

**Nothing here deletes anything on a verdict it cannot trust** (hook-review
map #11 ticket 34, ruling 2). Liveness is ``pid_state``'s tri-state: a PID
file is unlinked on ``dead``, kept on ``alive``, and on ``unknown`` kept and
counted as undetermined — ``ps`` hung, or could not run, and "could not look"
is not death. When ``ps`` cannot see this hook's own process the PID sweep
stands down entirely. An empty PID directory consults no ``ps`` verdict at
all. This session's statusline files are not removed here: they live in its
Session folder and last as long as it does.

**Every ``ps`` here shares one half-second bound.** Claude Code runs every
SessionEnd hook under one budget they share, 1.5 s unless the user raises it,
so a hook cut mid-loop would have unlinked some files and reported none of
it. The probe of this hook's own process and each PID file's lookup are
handed what is left of the bound as their guard. A PID file the pass does not
reach in time is kept and counted as undetermined, and the line says how many
lookups were not made. A probe that uses the whole bound stands the hook down
exactly as an unusable ``ps`` does, and the line says ``ps`` did not answer
in time, which is a different finding from a ``ps`` that cannot run.

**The sidecar port files and the old MCP health-state file are not this hook's,
and it no longer touches either.** It used to glob every
``ivy-mcp-*.port`` in ``IVY_MCP_PORT_DIR`` and unlink
``ivy-mcp-health-state.json`` beside them — unscoped by session and by age, so
against the real ``/tmp`` one session ending deleted every live session's
sidecar discovery file. Neither was ever this hook's to delete: ivy-lsp's
sidecar removes its own port file on shutdown, and the plugin's liveness hook,
``mcp/health.py``, unlinks its workspace's stale one on evidence (the port
takes no connection, *and* the file is older than the staleness window and
unchanged since the hook read it). ``ivy-mcp-health-state.json`` held that
hook's strike count before the Session folder did, and nothing writes it now.
The plugin's health slot is a different file under the side-state root.

**Where it looks, in this order.** This session's own Session folder first,
so the teardown is done before anything else when the shared budget runs out;
then the other Session folders under the same sessions directory, for dead
PID files of this workspace root alone (their name carries its hash; another
root's are left for a session of that root). The root is the session's own,
from ``CLAUDE_PROJECT_DIR`` (``session_root``), the root the sessions directory
follows at this event. ``IVY_OBSERVABILITY_DIR`` redirects both.

Always returns 0 — cleanup hooks must never fail the session.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (  # noqa: E402
    PsDeadline,
    emit_hook_output,
    pid_state_within,
    push_warning,
    read_pid_file,
    read_stdin,
    run_hook_main,
)
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.hook_utils.workspace import session_root  # noqa: E402
from lib.server_evidence import (  # noqa: E402
    own_pid_file,
    pid_files_under,
    root_workspace_hash,
    session_log_dir,
)
from lib.side_state import sessions_root  # noqa: E402

#: Everything this hook may spend on ``ps`` -- the probe of its own process and
#: one lookup per PID file -- counted from the start of :func:`main`. Claude
#: Code runs every SessionEnd hook under one budget they share, 1.5 s unless
#: the user raises it, and this hook's registered timeout does not enter it.
#: ``pid_state``'s own 2 s guard is longer than that whole budget, so each
#: ``ps`` here is handed what is left of this bound instead. A normal
#: ``ps -p`` answers in tens of milliseconds, so the bound is reached only
#: when the process table is already the problem. The name differs from the
#: session-start sweep's ``_PS_BUDGET_S`` on purpose: the two hooks run under
#: different budgets.
_SESSION_END_PS_BOUND_S = 0.5


def _ps_can_see_processes(deadline: PsDeadline) -> bool:
    """Report whether ``ps`` can observe this hook's own process.

    ``pid_state`` answers ``"unknown"`` per PID, which is enough to keep an
    individual file; this probe answers the different question of whether
    ANY verdict this run produces can be trusted, so the caller can decline
    to act at all — including on the side-state reap, which no per-PID
    verdict covers.

    Args:
        deadline: The run's shared ``ps`` deadline. The probe is guarded by
            what is left of it, so a slow ``ps`` ends the probe at the
            deadline.

    Returns:
        True if ``ps -p <own pid>`` succeeds inside the deadline; False if
        ``ps`` is unusable or did not answer in time.
    """
    guard = deadline.lookup_timeout()
    if guard is None:
        return False
    try:
        return subprocess.run(
            ["ps", "-p", str(os.getpid())],
            capture_output=True,
            timeout=guard,
            env=os.environ.copy(),
        ).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _owned_by_session(pidfile: Path, session_id: str) -> bool:
    """Report whether a PID file was written by a given session's MCP server.

    ``scripts/start-ivy-server.sh`` names every PID file
    ``<mode>-<ws_hash>-<session_id>-<pid>.pid``; the whole name is matched
    by ``lib.server_evidence.own_pid_file``, the rule the readiness readers
    use too. Until Statusline Repair ticket 32 (plan-time ruling P1) this
    tested the stem for a ``-<session_id>`` suffix, so a session whose id a
    peer's id extends (``x-sess-A`` for ``sess-A``, or the hyphen-aligned
    tail of a UUID) claimed that peer's file, and the kill below ended the
    peer's server. The suffix test existed for the date-prefixed tag
    (``<%Y-%m-%dT%H%M>-<id>``), which journal map ticket 19 retired on
    2026-09-22; that form is no longer owned by anyone.

    Only ``mcp-`` files can match. ``main`` never asks about an ``lsp-``
    file: :func:`_claude_code_owned` leaves those to Claude Code first.

    Args:
        pidfile: A ``*.pid`` file in a Session folder.
        session_id: Session id from the SessionEnd payload.

    Returns:
        True if the file belongs to ``session_id``. Always False for an
        empty ``session_id``: an unresolved session owns nothing.
    """
    if not session_id:
        return False
    return own_pid_file(session_id).match(pidfile.name) is not None


def _claude_code_owned(pidfile: Path) -> bool:
    """Whether this PID file names a process Claude Code owns, not the plugin.

    A Session folder holds PID files for both of
    ``start-ivy-server.sh``'s modes, named ``<mode>-<ws_hash>-<sid>-<pid>.pid``.
    The ``mcp-`` ones are the plugin's own MCP servers, started through
    ``.mcp.json``. The ``lsp-`` ones are language servers Claude Code spawned
    through ``.lsp.json`` and stops itself, so terminating one here is at best
    a double-kill.

    At worst it is a live peer's outage, which is why this is a rule and not a
    tidiness. Measured 2026-09-10 (hook-tool-contract ticket 09): a probe
    session ``b2281363-…`` started an LSP server that logged
    ``Session registered: fe59b1be-…`` -- a *different*, live session --
    because ``.lsp.json`` passed no ``CLAUDE_SESSION_ID`` and
    ``start-ivy-server.sh:88`` fell back to a WORKSPACE-scoped id file naming
    whichever session wrote it last. That server's PID file was therefore
    ``lsp-<ws>-fe59b1be-<pid>``, which :func:`_owned_by_session` matched for
    the peer until Statusline Repair ticket 32 narrowed it to ``mcp-`` names
    -- the very hazard ``main``'s comment warns about, reached by a route
    that comment did not cover.

    **This predicate is the only defence, not a second one.** Setting
    ``CLAUDE_SESSION_ID`` in ``.lsp.json``'s ``env`` was tried and **measured
    inert**: the runtime populates it for ``mcpServers`` (the ``mcp-*`` files
    are correctly tagged) but **not for ``lspServers``**. With that line added,
    probe session ``e62edb13-…`` still produced a log registering
    ``fe59b1be-…``, so the line was reverted rather than shipped as a fix that
    does not reach its consumer. An LSP server therefore *cannot* know its own
    session under ``.lsp.json``, and its PID file and log directory will keep
    carrying a peer's id until the runtime passes one.

    That makes the mode prefix the only thing that can be trusted here, which
    is why this predicate reads it and nothing else.

    Args:
        pidfile: A ``*.pid`` file in a Session folder.

    Returns:
        True when the file names a Claude-Code-owned language server, which
        this hook must leave running. Dead ``lsp-*`` files are still unlinked
        by the caller's liveness branch, which runs first: sweeping a dead file
        is not a kill.
    """
    return pidfile.name.startswith("lsp-")


def _unlink_quietly(path: Path) -> None:
    """Delete ``path``, tolerating a missing file or an unwritable parent.

    Args:
        path: File to remove.
    """
    try:
        path.unlink()
    except OSError:
        pass


def _pid_files_in_order(session_id: str) -> list[Path]:
    """This session's own PID files first, then this root's in the other folders.

    Args:
        session_id: The payload's session id, or ``""``.

    Returns:
        The files, the session's own folder's first; empty when there is
        neither a session folder nor a workspace root to walk.
    """
    own_folder = session_log_dir(session_id) if session_id else None
    own: list[Path] = []
    if own_folder is not None:
        try:
            own = sorted(own_folder.glob("*.pid"))
        except OSError:
            own = []
    root, _source = session_root()
    others: list[Path] = []
    if root is not None:
        others = [
            f
            for f in pid_files_under(sessions_root(), workspace_hash=root_workspace_hash(root))
            if own_folder is None or f.parent != own_folder
        ]
    return own + others


def main() -> None:
    # Every ps below -- the probe and one lookup per PID file -- fits this one
    # bound, counted from here.
    ps_deadline = PsDeadline(_SESSION_END_PS_BOUND_S)

    hook_input = read_stdin()
    # The payload's own session_id is the only accepted source. This
    # decision is a kill, and resolve_session_id's last fallback reads a
    # workspace-scoped /tmp/ivy-session-<ws_hash>.id file that can hold
    # ANOTHER session's id -- which would kill that session's server. So
    # payload_session_id, not resolve_session_id: it answers "what does THIS
    # payload name", with no ambient fallback behind it.
    # The literal "unknown" is not an id either: start-ivy-server.sh:146
    # tags every session it cannot resolve with it, so accepting it would
    # claim all of them at once. That rule used to be spelled out here as a
    # third private copy, agreeing with the resolver and with side-state's
    # key_from_payload on None and "unknown" but not on the strings "None"
    # and "null"; all three now read the one predicate.
    session_id = payload_session_id(hook_input) or ""

    terminated: list[int] = []
    foreign = 0
    unkillable = 0
    claude_owned = 0
    undetermined = 0
    ps_blind = False
    blind_reason = "ps unavailable"

    pidfiles = _pid_files_in_order(session_id)
    if pidfiles and not _ps_can_see_processes(ps_deadline):
        # Without a usable ps, every per-PID verdict is worthless -- acting
        # on them unlinks live peers' PID files while reporting that nothing
        # was running. Leave every file alone (ticket 34, ruling 2: no
        # delete at all on a blind ps).
        if ps_deadline.remaining() <= 0:
            # The probe used the whole bound: ps is slow, which sends a
            # reader to the machine's load, not to a ps that cannot run.
            blind_reason = (
                f"ps did not answer within {_SESSION_END_PS_BOUND_S:g} s"
            )
        push_warning(f"[ivy-cleanup] {blind_reason}; PID files left in place")
        pidfiles = []
        ps_blind = True

    for pidfile in pidfiles:
        pid = read_pid_file(pidfile)
        if pid is None:
            # Not a liveness verdict: the file names no pid at all, so there
            # is nothing it could be tracking.
            _unlink_quietly(pidfile)
            continue
        state = pid_state_within(pid, ps_deadline)
        if state == "dead":
            _unlink_quietly(pidfile)
            continue
        if state != "alive":
            # "unknown" -- ps hung or could not run for this pid -- or None:
            # the bound had no time left, so the lookup was never made. Keep
            # the file: unlinking it would make a possibly-live server
            # untrackable by every later sweep.
            undetermined += 1
            continue
        if _claude_code_owned(pidfile):
            claude_owned += 1
            continue
        if not _owned_by_session(pidfile, session_id):
            foreign += 1
            continue
        try:
            os.kill(pid, 15)  # SIGTERM
            terminated.append(pid)
        except ProcessLookupError:
            pass  # Exited between the liveness check and the signal.
        except OSError:
            # The server is alive and unsignalled (EPERM, say). Keeping
            # its PID file is what keeps it trackable at all.
            unkillable += 1
            continue
        _unlink_quietly(pidfile)

    # This session's side-state is not touched here: every slot lasts as long
    # as the session's folder, so a resumed launch reads back what this one
    # left.

    # Nor are this session's statusline files: they are kept with its Session
    # folder, like its side-state, and a new launch clears the server sections
    # of the session file itself (mcp/indexing-wait.py).

    if terminated:
        pids = ", ".join(str(p) for p in terminated)
        message = f"[ivy-cleanup] MCP servers terminated (PIDs: {pids})"
    elif session_id:
        message = f"[ivy-cleanup] no MCP server owned by session {session_id}"
    else:
        message = "[ivy-cleanup] session id unresolved; no MCP server terminated"
    if foreign:
        message += f"; left {foreign} foreign session server(s) running"
    if claude_owned:
        message += f"; left {claude_owned} Claude-Code-owned LSP server(s) alone"
    if unkillable:
        message += f"; could not signal {unkillable} server(s)"
    if undetermined:
        message += f"; kept {undetermined} PID file(s): liveness undetermined"
    if ps_deadline.refused and not ps_blind:
        # A lookup the bound refused is a thing the pass did not do.
        message += (
            f"; ps checks stopped at the {_SESSION_END_PS_BOUND_S:g} s bound "
            f"({ps_deadline.refused} lookup(s) not made)"
        )

    emit_hook_output("SessionEnd", system_message=message)


if __name__ == "__main__":
    run_hook_main("SessionEnd", main)
