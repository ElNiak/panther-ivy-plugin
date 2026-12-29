#!/usr/bin/env python3
"""SessionStart hook: remove PID files for dead processes; reap orphaned ivy_lsp.

Always returns 0 — cleanup hooks must never fail the session.
Scope: this hook carries no ``matcher``, so it fires on every SessionStart
       source including ``compact``. Phase 2 is gated to session starts (see
       :func:`_is_new_session`); Phase 1 runs on every source by design. The
       hook removes no session's side-state: that lasts as long as its
       session's folder.
Phase 1: walk the PID files of this workspace root's servers in every
         Session folder under the sessions directory this session's records
         go to (``lib.side_state.sessions_root``), and drop those whose PID
         is **definitely** dead. A PID file whose name carries another
         root's hash -- several roots can share one ``IVY_OBSERVABILITY_DIR``
         -- is left for a session of that root and counted on the line; with
         no workspace root the walk is not made. An empty PID file goes
         once it is old (:data:`_EMPTY_PID_FILE_AGE_S`), with no look at a
         process: it names none. Liveness is read
         with ``pid_state``, which is tri-state: ``unknown`` (``ps`` hung,
         or could not run at all) keeps the file and is reported as
         undetermined, because "could not look" is not death and unlinking
         on it makes a live server untrackable for every later sweep.
         **The whole liveness pass is bounded** (hook-review ticket 44): it
         stops starting ``ps -p`` lookups once ``_LIVENESS_BUDGET_S`` has
         passed, and a PID file it did not reach is kept and counted as
         undetermined -- the same rule as ``unknown``, since it was never
         looked at. Each lookup is handed what is left of the bound as its
         guard, so one started just before the bound cannot run on past it
         (it did, to ``pid_state``'s own 2 s, until landing pass C).
         **Every ``ps`` the hook runs fits ``_PS_BUDGET_S``**, 1.5 s under
         the 5 s registration: Phase 2's snapshot gets what is left of it.
         The same pass removes the Language Server pointers no reader can
         trust any more (:func:`_clear_stale_lsp_pointers`), in
         ``$IVY_LSP_RUNTIME_DIR`` (default ``/tmp``).
Phase 2: kill ivy_lsp processes that were told to serve this workspace
         root -- their argv carries an explicit ``--workspace <path>`` (or
         ``--workspace=<path>``) whose realpath is the root, resolved
         in-process via ``lib.workspace_root``, not read from the
         environment -- but **only when no PID file tracks them AND their
         parent is gone**: PPID ``1``, or a PPID absent from the same
         ``ps`` snapshot.

         **The parent clause is ticket 34's ruling, and it is there because
         the untracked clause alone is not evidence of abandonment.** The
         wire probe redirected the PID directory into its scratch
         directory while running with its cwd in the live tree, so the
         tracked set was empty and the workspace root resolved: every live
         MCP server on the machine matched as an orphan. Five were
         terminated on 2026-09-18, three on 2026-09-11 (hook-review map #11
         tickets 26 and 34), and **every one of them had a live parent**.
         A server whose Claude Code parent is still running is somebody's,
         whatever the PID directory says; candidates spared for that reason
         are counted and reported so the hook's line still says what it saw.

         **The tracked set reads two sessions directories**: the one this
         session's records go to, and the root's own
         ``<root>/.observability/sessions``. They differ when
         ``IVY_OBSERVABILITY_DIR`` points elsewhere, as it does for every
         wire-probe case; a server whose PID file sits under the root it
         serves is then still tracked. A wider tracked set only spares more.

         The flag, not the presence of the root anywhere in the command
         line, is the match test: an ``ivy_lsp`` binary *installed* under
         the root names it in argv without being told to serve it. Serena's
         LSP-mode child (``<root>/submodules/panther-serena/.venv/bin/
         ivy_lsp``) is exactly that shape -- it is reachable by the
         word-boundary regex, has no PID file, and its parent
         (``serena-mcp-server --project <root>``) carries no ``ivy_lsp``
         token, so only the flag rule keeps it alive. Comparing realpaths
         rather than substrings also stops a sibling root that shares the
         prefix (``<root>-other``) from matching.

         A Language Server whose parent has died is not this phase's to
         find: the engine's parent watchdog ends it a few seconds after it
         is reparented, whatever its argv says, and with its input still
         open. So a server Serena started, which carries no
         ``--workspace`` flag, is left to that watchdog here, not matched
         by a looser test of its command line.

         This phase once gated on a private env-var-only helper
         (``IVY_WORKSPACE_ROOT``); no hook subprocess ever receives that
         variable, so Phase 2 silently no-op'd on every session. The
         launcher, ``scripts/start-ivy-server.sh``, exports the root into
         *its own* descendants (the ivy_lsp server it launches), and this
         hook is invoked directly by Claude Code as a SessionStart
         command -- it is never a descendant of that script and so can
         never inherit what it exports.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (  # noqa: E402
    PsDeadline,
    emit_hook_output,
    emit_noop,
    launcher_workspace_root,
    pid_state_within,
    push_warning,
    read_pid_file,
    read_stdin,
    run_hook_main,
)
from lib import server_evidence  # noqa: E402
from lib.hook_utils.session import claude_record_start  # noqa: E402
from lib.side_state import sessions_root  # noqa: E402

# Word-boundary match: a plain substring check would also match
# "my_ivy_lsp_wrapper" or "ivy_lsp_test" -- identifiers that merely
# contain the token, not the ivy_lsp process itself. "_" is a \w
# character, so \b already fails to match inside "ivy-lsp" path segments
# (no substring "ivy_lsp" exists there at all) without special-casing.
_IVY_LSP_WORD_RE = re.compile(r"\bivy_lsp\b")

#: How long the liveness pass over the PID files may keep starting ``ps -p``
#: lookups (hook-review ticket 44).
#: ``pid_state`` guards each lookup at 2 s and turns every later one into an
#: instant ``unknown`` after a timeout, but a ``ps`` that is slow without
#: hanging paid its full cost once per file, with no aggregate bound, inside
#: this hook's 5 s registration. Each lookup is now handed what is left of
#: this bound as its guard, so the pass ends at the bound, not 2 s after it.
#: A normal ``ps -p`` answers in tens of milliseconds, so the bound is reached
#: only when the process table is already the problem.
_LIVENESS_BUDGET_S = 1.5

#: Everything this hook may spend on ``ps`` -- the liveness pass and the orphan
#: snapshot together -- counted from the start of :func:`main` (hook-review
#: ticket 44, landing pass C). Before it, a lookup started just before the
#: liveness bound ran on to its own 2 s guard and the snapshot had a separate
#: 2 s one: up to 5.5 s of ``ps`` inside the 5 s ``hooks.json`` registration,
#: and a hook cannot report its own timeout. The 1.5 s left over is for
#: everything that is not ``ps`` (interpreter start, imports, the outcome
#: record, the side-state sweep, the emit), measured at ~0.07 s warm.
#: ``tests/test_cleanup_ownership.py`` pins the sum against the registration.
_PS_BUDGET_S = 3.5

#: The orphan snapshot's own guard; it gets less when less of
#: :data:`_PS_BUDGET_S` is left.
_SNAPSHOT_GUARD_S = 2.0

#: Below this much of :data:`_PS_BUDGET_S` left, the snapshot is not started
#: and the line says so: a snapshot cut shorter than this learns nothing, and
#: Phase 2 already stands down on a snapshot it could not take.
_SNAPSHOT_MIN_S = 0.25

#: How old an empty PID file is when it goes. A launcher creates its PID file a moment
#: before the PID is in it, so a young one may belong to a server that starts now; an
#: old one belongs to a launcher that ended in between. The sweep of
#: ``scripts/start-ivy-server.sh`` waits as long (``find -empty -mmin +5``).
_EMPTY_PID_FILE_AGE_S = 300.0


def _is_old_and_empty(pidfile: Path) -> bool:
    """Whether a PID file holds no byte and has done so for longer than a launch needs."""
    try:
        status = pidfile.stat()
    except OSError:
        return False
    return status.st_size == 0 and time.time() - status.st_mtime > _EMPTY_PID_FILE_AGE_S


def _own_root_hash() -> str | None:
    """The hash this workspace root's PID files carry, or None with no workspace root."""
    root = launcher_workspace_root()
    return None if root is None else server_evidence.root_workspace_hash(root)


def _other_root_pid_files() -> int:
    """How many PID files under the sessions directory name another root's hash."""
    own = _own_root_hash()
    if own is None:
        return 0
    # The name is ``<mode>-<hash>-<tag>-<pid>.pid``; pid_files_under matched that shape.
    return sum(
        1 for f in server_evidence.pid_files_under(sessions_root()) if f.name.split("-")[1] != own
    )


def _clear_dead_pidfiles(
    budget: PsDeadline | None = None,
) -> tuple[int, list[int], int]:
    """Remove this workspace root's PID files whose PID is definitely dead, or never came.

    Ticket 34, ruling 2: the verdict is ``pid_state``'s tri-state, not
    ``is_pid_alive``'s boolean. ``is_pid_alive`` (removed by hook-tool-contract ticket 24)
    reported "not alive" both
    for a process that has exited and for a ``ps`` that hung or could not
    run, and acting on the second reading unlinks the PID file of a server
    that is still running — after which nothing tracks it, and Phase 2's
    tracked-set exclusion can no longer protect it.

    Args:
        budget: The liveness pass's shared deadline (hook-review ticket 44).
            A file reached after it passes gets no lookup: it is kept and
            counted as undetermined, never unlinked. A lookup it allows is
            guarded by what is left of it, so a slow ``ps`` ends the pass at
            the deadline and its file is undetermined too. ``None`` looks at
            every file.

    Returns:
        ``(cleared, surviving_pids, undetermined)`` — files unlinked, PIDs
        confirmed alive, and files kept because liveness could not be
        determined, or was never looked up inside the bound. The last is
        reported by :func:`main`, never silent: a sweep that looked and could
        not tell did something the user may need to know about.
    """
    cleared = 0
    survivors: list[int] = []
    undetermined = 0
    own = _own_root_hash()
    if own is None:
        return cleared, survivors, undetermined
    for pidfile in server_evidence.pid_files_under(sessions_root(), workspace_hash=own):
        pid = read_pid_file(pidfile)
        if pid is None:
            if not _is_old_and_empty(pidfile):
                continue
        else:
            state = pid_state_within(pid, budget)
            if state is None:  # the deadline refused the lookup
                undetermined += 1
                continue
            if state == "alive":
                survivors.append(pid)
                continue
            if state != "dead":
                undetermined += 1
                continue
        try:
            pidfile.unlink()
            cleared += 1
        except OSError:
            pass
    return cleared, survivors, undetermined


def _clear_stale_lsp_pointers(budget: PsDeadline | None = None) -> tuple[int, int]:
    """Remove the Language Server pointers no reader can trust any more.

    The ``.lsp.json`` launcher leaves one pointer per Claude Code process
    (``server_evidence.lsp_pointer_path``), and a reader trusts it only while
    its own parent's record carries the start the pointer carries. So a
    pointer goes when the record of the process it names is gone or carries
    another start, read with no ``ps``, or when that process is **definitely**
    dead, by the same tri-state and the same bound as the PID files: an
    ``unknown``, or a lookup the bound refused, keeps the pointer and counts
    it. A live process keeps its pointer, through a ``/clear`` too, which
    keeps the process. A pointer no reader can parse goes as well.

    A crashed Claude Code process leaves its record behind; if another
    process takes its pid, the pointer stays until that one ends.

    Args:
        budget: The liveness pass's shared deadline, as for the PID files.

    Returns:
        ``(removed, undetermined)``.
    """
    removed = 0
    undetermined = 0
    for path, claude_pid in server_evidence.lsp_pointers():
        pointer = server_evidence.read_lsp_pointer(path)
        if pointer is not None and claude_record_start(claude_pid) == pointer.started:
            state = pid_state_within(claude_pid, budget)
            if state == "alive":
                continue
            if state != "dead":  # unknown, or a lookup the bound refused
                undetermined += 1
                continue
        try:
            path.unlink()
            removed += 1
        except OSError:
            pass
    return removed, undetermined


def _current_tracked_pids(workspace_root: str | None = None) -> set[str]:
    """Fresh read of the PID-file set, not the Phase-1 snapshot.

    Every hash, in the Session folders under ``sessions_root()`` and, when
    ``workspace_root`` is given, under ``<workspace_root>/.observability/sessions``
    too (see the module docstring's Phase 2).

    Must be called AFTER the ``ps`` snapshot in ``_kill_orphans``, not
    before it: anything visible in that ``ps`` snapshot already had its
    argv (and therefore, if it is a live ivy_lsp process, its startup
    sequence) running at the moment ``ps`` sampled it, so a read of the
    PID-file set taken any time at or after that moment is guaranteed to
    see a PID file written before the process exec'd -- closing the
    TOCTOU window completely, not just narrowing it. A read taken before
    the ``ps`` snapshot (as an earlier revision of this function did) is
    NOT equivalent: a server whose bash wrapper writes its PID file and
    then ``exec``s in between the two reads would show up in ``ps`` but
    be absent from a tracked-set read taken beforehand, and get killed.
    """
    tracked: set[str] = set()
    directories = {sessions_root()}
    if workspace_root is not None:
        directories.add(Path(workspace_root) / ".observability" / "sessions")
    pidfiles = [f for d in directories for f in server_evidence.pid_files_under(d)]
    for pidfile in pidfiles:
        pid = read_pid_file(pidfile)
        if pid is not None:
            tracked.add(str(pid))
    return tracked


def _names_workspace_root(command: str, real_root: str) -> bool:
    """Whether a command line was told to serve ``real_root``.

    Only an explicit ``--workspace <path>`` or ``--workspace=<path>``
    argument counts, and only when the path resolves to the same real
    directory. A substring test over the whole command line is not
    equivalent in either direction it matters: it matches a process whose
    *binary* merely lives under the root, and it matches a sibling root
    that shares the root's prefix.

    An empty or relative value is skipped rather than resolved: realpath
    would resolve it against *this hook's* cwd, and relative values cut
    both ways -- in a standalone-Ivy session the cwd is the root, so
    ``--workspace .`` or ``--workspace=`` would false-match, while from any
    other cwd a genuinely relative claim would false-miss. Only an absolute
    value is comparable, and every real launcher passes one.

    Args:
        command: The process's command line as reported by ``ps``.
        real_root: ``os.path.realpath`` of the workspace root.

    Returns:
        True when the argv names ``real_root`` via the ``--workspace`` flag.
    """
    try:
        argv = shlex.split(command)
    except ValueError:
        # An unbalanced quote somewhere else's argv must not abort the
        # sweep; whitespace splitting is the conservative reading.
        argv = command.split()

    for index, token in enumerate(argv):
        if token == "--workspace":
            if index + 1 >= len(argv):
                continue
            arg = argv[index + 1]
        elif token.startswith("--workspace="):
            arg = token.split("=", 1)[1]
        else:
            continue
        if not arg or not os.path.isabs(arg):
            continue
        if os.path.realpath(arg) == real_root:
            return True
    return False


def _ps_snapshot(
    timeout: float = _SNAPSHOT_GUARD_S,
) -> dict[str, tuple[str, str]] | None:
    """Sample the process table once, as ``{pid: (ppid, command)}``.

    One sample, deliberately: ticket 34's parent rule asks whether a
    candidate's PPID is present, and that question is only decidable
    against the *same* sample the candidate came from. A second ``ps``
    call could show a parent that exited in between, or miss one that
    started, and either reading would make the rule non-deterministic.

    Extracted from :func:`_kill_orphans` so a test can inject a table
    without a real ``ps`` — the sandbox refuses ``/bin/ps``, and the
    ownership rule is about the table's *shape*, not about the machine.

    ``LC_ALL=C`` pins the column layout: a localised ``ps`` could render a
    header or separator this parser drops every row for, silently emptying
    the table. The timeout keeps a hung ``ps`` from eating the SessionStart
    budget.

    Args:
        timeout: The guard on the sample: ``_SNAPSHOT_GUARD_S``, or less when
            :func:`main` has less of ``_PS_BUDGET_S`` left (hook-review
            ticket 44).

    Returns:
        The parsed table, or ``None`` when ``ps`` could not be run or did
        not finish. ``None`` is not an empty table: it means *nothing was
        learned*, and the only caller stands down on it. This function is
        the single place that warns about it — a caller that warned again
        would put two lines in the scrollback for one failure.
    """
    try:
        ps = subprocess.run(
            ["ps", "-axo", "pid,ppid,command"],
            capture_output=True,
            text=True,
            timeout=timeout,
            env={**os.environ, "LC_ALL": "C"},
        )
    except (OSError, subprocess.TimeoutExpired):
        # Indistinguishable from "nothing to kill" otherwise -- both
        # return 0. A missing/broken/hung `ps` means Phase 2 silently
        # never ran, not that no orphans exist.
        push_warning("[ivy-cleanup] ps unavailable; orphan sweep skipped")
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


def _kill_orphans(
    workspace_root: str, *, timeout: float = _SNAPSHOT_GUARD_S
) -> tuple[int, int]:
    """Kill untracked, unparented ivy_lsp processes told to serve workspace_root.

    A candidate (word-boundary ``ivy_lsp`` in its argv plus a
    ``--workspace`` naming this root) is signalled only when all of these
    hold: no PID file names it, it is not this hook's own process, its PPID
    is not itself a candidate (the worker rule), and its parent is gone --
    PPID ``"1"``, or a PPID absent from the same ``ps`` snapshot.

    The two spare rules are checked in that order, and the worker rule
    spares *uncounted*. Every worker is also parented (its parent is by
    construction in the matched set), so counting workers as "untracked but
    parented" would report one spared live-parented candidate per worker
    and drown the number that matters.

    Args:
        workspace_root: The resolved workspace root; compared by realpath
            against each candidate's ``--workspace`` argument.
        timeout: The guard handed to :func:`_ps_snapshot`.

    Returns:
        ``(killed, parented)`` — orphans signalled, and candidates spared
        because their parent was alive in the snapshot. The second number
        is the one the incident would have shown: on 2026-09-18 it would
        have read 5 where the hook instead reported 5 killed.
    """
    own_pid = str(os.getpid())
    killed = 0
    parented = 0

    rows = _ps_snapshot(timeout)
    if rows is None:
        # _ps_snapshot already warned; a second warning here would double
        # the scrollback for one failure.
        return 0, 0

    # Matched on argv alone, before the tracked/own-pid/PPID filters below
    # -- a peer session's live ivy_lsp server may itself be tracked (and
    # therefore excluded from killing on its own), but its
    # ProcessPoolExecutor workers inherit its argv verbatim under the fork
    # start method and are never individually tracked. Checking each
    # candidate's PPID against this full matched set (not just the
    # surviving-candidate set) is what keeps those workers alive: a peer
    # session's live workers must never be candidates.
    # The word regex runs first so the argv parse only touches the handful
    # of rows carrying the token, not the whole process table.
    real_root = os.path.realpath(workspace_root)
    matched_pids = {
        pid
        for pid, (_, command) in rows.items()
        if _IVY_LSP_WORD_RE.search(command)
        and _names_workspace_root(command, real_root)
    }

    # Read AFTER the ps snapshot, immediately before killing -- see
    # _current_tracked_pids' docstring for why the order matters.
    tracked_set = _current_tracked_pids(workspace_root)

    for pid_str in matched_pids:
        if pid_str in tracked_set or pid_str == own_pid:
            continue
        ppid_str = rows[pid_str][0]
        if ppid_str in matched_pids:
            continue
        if ppid_str != "1" and ppid_str in rows:
            # Ticket 34: untracked is not abandoned. Its parent is alive in
            # the same snapshot, so this server is somebody's.
            parented += 1
            continue
        pid = int(pid_str)
        sys.stderr.write(f"[cleanup-stale-pids] Killing orphaned ivy_lsp process: PID={pid}\n")
        try:
            os.kill(pid, 15)  # SIGTERM
            killed += 1
        except ProcessLookupError:
            # Process exited between liveness check and kill — benign race.
            pass
        except OSError as exc:
            # PermissionError included. On the envelope, not stderr: the
            # runtime shows stderr only on a non-zero exit and this hook always
            # exits 0, so a refused signal was reported to nobody until
            # hook-review ticket 44 (ticket 28's precedent for the same class).
            push_warning(
                f"[ivy-cleanup] could not signal orphaned ivy_lsp PID={pid}: {exc}"
            )
    return killed, parented


def _is_new_session(hook_input: dict) -> bool:
    """Whether this SessionStart begins a session, rather than continuing one.

    This hook carries no ``matcher`` -- and since ticket 16 no SessionStart
    registration does: ``cleanup/stale-workflow.py`` and ``mcp/indexing-wait.py``
    also read ``source`` in-process. (This sentence called those two neighbours
    "both scoped ``startup|resume``" until 2026-09-22, hook-review ticket 21.)
    So it also fires on ``compact`` -- a
    mid-session context boundary the user did not choose as a cleanup point.
    **One** of its behaviours must not run there:

    - ``_kill_orphans`` sends SIGTERM. Compacting a transcript is no reason to
      terminate anything.

    It used to be two. The second was a reset of a single machine-shared
    ``indexing-deny-count``, which re-armed ``mcp/indexing-ready.py``'s
    anti-deadlock hatch -- after ``_DENY_THRESHOLD`` denials that hook gives up
    and lets the call through, so resetting it mid-session re-armed the very
    deadlock it exists to break, and because the file was shared, one session's
    compaction did that to every session on the machine.

    **Ticket 15 (2026-09-12) removed the cause rather than the gate**: the
    counter is per-session, so there is no shared file left to reset and a new
    session starts with no counter of its own. The counter's other clearing
    path is unchanged: ``mcp/indexing-ready.py::_reset_deny`` deletes this
    session's own slot on every ``_emit_ready``, mid-session and by design,
    because an observed readiness signal legitimately retires the denial streak.
    A resumed launch keeps the session id, and its counter is cleared by the
    startup wait (``mcp/indexing-wait.py``), never here.

    The PID-file cleanup is deliberately *not* gated: a dead server's PID file
    is still stale at a compaction, and clearing it is what keeps a reader of
    this session's PID files from counting a server that is gone.

    The test is "not compact" rather than a list of session-starting values,
    so ``startup``, ``resume``, ``fork`` -- and any value Claude Code adds
    later -- keep today's full sweep. Enumerating the positives instead is how
    the neighbours' former ``startup|resume`` matcher (retired by ticket 16)
    came to silently skip ``fork``.

    Args:
        hook_input: The parsed SessionStart stdin payload.

    Returns:
        True when the full sweep should run.
    """
    return str(hook_input.get("source", "")) != "compact"


def main() -> None:
    # Every ps below -- both liveness passes and the orphan snapshot -- fits
    # this one budget, counted from here (hook-review ticket 44).
    ps_budget = PsDeadline(_PS_BUDGET_S)

    # read_stdin() consumes stdin; the payload carries the source the gate reads.
    hook_input = read_stdin()
    new_session = _is_new_session(hook_input)

    # The deadline of the liveness pass (hook-review ticket 44).
    budget = PsDeadline(_LIVENESS_BUDGET_S)
    cleared, survivors, undetermined = _clear_dead_pidfiles(budget)
    other_root = _other_root_pid_files()
    pointers_removed, pointers_undetermined = _clear_stale_lsp_pointers(budget)

    orphans_killed = 0
    orphans_parented = 0
    if new_session:
        workspace_root = launcher_workspace_root()
        if workspace_root is not None:
            # The snapshot gets what is left of the hook's ps budget, whatever
            # the pass above cost (ticket 44).
            left = ps_budget.remaining()
            if left < _SNAPSHOT_MIN_S:
                push_warning(
                    f"[ivy-cleanup] orphan sweep skipped: {left:.2f} s left of "
                    f"the {_PS_BUDGET_S:g} s ps budget"
                )
            else:
                orphans_killed, orphans_parented = _kill_orphans(
                    str(workspace_root), timeout=min(left, _SNAPSHOT_GUARD_S)
                )

    scope = "" if new_session else " (compact: sweep only)"
    # Neither of the two ticket-34 counts is a no-op condition: a file kept
    # because liveness could not be read, and a candidate spared because its
    # parent was alive, are both things the sweep did and saw.
    reportable = (
        cleared > 0
        or undetermined > 0
        or orphans_parented > 0
        # A kill is the loudest thing this hook does, and it was absent from
        # this disjunction while appearing in the no-op text below -- so a
        # sweep whose only act was ending an orphaned server reported
        # `[ivy-noop]`, the one prefix users filter out (ticket 34 finding (2)).
        or orphans_killed > 0
        # A lookup the bound refused is a thing the sweep did not do.
        or budget.refused > 0
        or pointers_removed > 0
        or pointers_undetermined > 0
    )
    if reportable:
        parts = []
        if cleared > 0:
            parts.append(f"{cleared} stale PIDs cleared")
        if orphans_killed > 0:
            parts.append(f"{orphans_killed} orphans killed")
        if orphans_parented > 0:
            parts.append(f"{orphans_parented} untracked but parented")
        if undetermined > 0:
            parts.append(f"{undetermined} PID file(s) kept: liveness undetermined")
        if pointers_removed > 0:
            parts.append(f"{pointers_removed} stale Language Server pointer(s) removed")
        if pointers_undetermined > 0:
            parts.append(
                f"{pointers_undetermined} Language Server pointer(s) kept: liveness undetermined"
            )
        if budget.refused > 0:
            parts.append(
                f"liveness pass stopped at its {_LIVENESS_BUDGET_S:g} s bound "
                f"({budget.refused} lookup(s) not made)"
            )
        if other_root > 0:
            parts.append(f"{other_root} PID file(s) of another workspace root left")
        emit_hook_output(
            "SessionStart",
            system_message=f"[ivy-cleanup] {', '.join(parts)}{scope}",
        )
    else:
        # Another root's files are not this sweep's to judge, so they make
        # no run reportable; the count still says why some were not looked at.
        others = f"; {other_root} of another workspace root left" if other_root else ""
        if _own_root_hash() is None:
            # Nothing was looked at, which is not the same as nothing stale.
            emit_noop(
                "SessionStart",
                f"no workspace root, so no PID file was walked "
                f"({orphans_killed} orphans killed){scope}",
            )
        else:
            emit_noop(
                "SessionStart",
                f"no stale PIDs ({len(survivors)} live, "
                f"{orphans_killed} orphans killed{others}){scope}",
            )


if __name__ == "__main__":
    run_hook_main("SessionStart", main)
