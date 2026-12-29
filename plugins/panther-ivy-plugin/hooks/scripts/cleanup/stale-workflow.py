#!/usr/bin/env python3
"""SessionStart hook: clear stale active-workflow flags from interrupted sessions.

Scoping is resolved here, from the stdin ``source``, rather than by a ``matcher`` in
``hooks.json`` (ticket 16). This hook used to carry ``matcher: "startup|resume"``, which does
not match ``fork`` -- so a forked session kept rendering a workflow abandoned hours earlier as
resumable. Enumerating the session-starting values positively is what cost that; the test here
is the negative one ticket 14 established for ``cleanup/stale-pids.py``.
"""

import os
import subprocess
import sys
from dataclasses import dataclass

from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (
    emit_hook_output,
    emit_noop,
    push_warning,
    read_stdin,
    resolve_session_id,
    run_hook_main,
)
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.workflow_state import (
    PLUGIN_HOME,
    append_journal_event,
    clear_active_workflow,
    find_active_flags,
    get_active_workflow,
    home_label,
    is_workflow_stale,
    journal_path,
)

PLUGIN_ROOT = Path(__file__).resolve().parents[3]


# The regeneration hook is registered on the MCP tool matcher only
# (hooks.json:162-174), and this hook's clear_active_workflow never goes
# through that tool. Without this, PROJECT.md keeps advertising the workflow
# we just cleared, and warm-resume offers to resume it.
def _regenerate_project_md(protocol_dir: str) -> bool:
    """Re-derive PROJECT.md from the journal after a hook-side clear.

    Args:
        protocol_dir: The protocol directory whose view is now stale.

    Returns:
        True when the renderer succeeded. False on any failure -- a stale
        derived view is worse than a loud one, but SessionStart must not be
        blocked by it, so the caller reports rather than raises.
    """
    renderer = PLUGIN_ROOT / "scripts" / "render-project-md.py"
    try:
        proc = subprocess.run(
            [sys.executable, str(renderer), "--protocol-dir", protocol_dir],
            capture_output=True,
            text=True,
            timeout=4,  # 5s SessionStart hook budget minus headroom
            check=False,
            env=os.environ.copy(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        push_warning(f"[ivy-cleanup] PROJECT.md regeneration failed: {exc}")
        return False
    if proc.returncode != 0:
        push_warning(
            f"[ivy-cleanup] PROJECT.md regeneration failed: {proc.stderr.strip()}"
        )
        return False
    return True


def _is_new_session(hook_input: dict) -> bool:
    """Whether this SessionStart begins a session, rather than continuing one.

    The test is "not ``compact``" rather than a list of session-starting values, so
    ``startup``, ``resume``, ``fork``, ``clear`` -- and any value Claude Code adds later --
    all clear a stale flag.

    **What makes ``compact`` the exception is SESSION identity, not process identity**, and
    this docstring said the latter until ticket 17. It claimed ``compact`` was "the only
    source on which the *process* continues", which is false: ``/clear`` emits a **fifth**
    source, ``clear``, and it is a *new session in a continuing process* -- it mints a fresh
    session id, transcript and debug file (229 of 230 ``clear``-bearing debug files carry no
    ``startup`` row; one traced handoff shows the new session's first line 185 ms after the
    old session's last, ``parentUuid: null``) while the OS process carries on (a vendor
    ``@internal`` comment in the 2.1.268 binary describes "two sessions in one process ... a
    mid-session /clear"). That is a fourth category the continuation/new-session split cannot
    express, so process identity was never the right axis.

    On the right axis the rule is simple and covers all five: ``compact`` is skipped because
    the flag it would clear belongs to the **same session that is still working it**, so
    nothing can have gone stale. Every other source arrives as a different session, for which
    a >2 h flag is someone else's abandoned work -- ``clear`` included, since the flag it
    finds carries the *pre-clear* session's id.

    So this predicate is a **proxy for an ownership test**, and reading it that way is the
    point: the flag records a ``session_id`` and :func:`clear_active_workflow` ignores it
    entirely. Whether the clear path should test ownership directly is deliberately NOT
    decided here, because it would change behaviour on
    ``startup``/``resume``/``fork`` and narrow the deliberate 2 h expiry policy
    (``journaling-internals.md`` sections 4.3 and 10.5).

    Ticket 16 moved this out of ``hooks.json``. The matcher was ``startup|resume``, and that
    positive enumeration is exactly what silently dropped ``fork`` -- and would have dropped
    ``clear`` too, which is the negative test earning its keep a second time. The same
    reasoning is spelled out at :func:`cleanup.stale_pids._is_new_session`, the precedent this
    follows.

    Args:
        hook_input: The parsed SessionStart stdin payload.

    Returns:
        True when the staleness check should run.
    """
    return str(hook_input.get("source", "")) != "compact"


def flag_is_ours(active: dict, hook_input: dict) -> bool:
    """Whether the active-workflow flag records *this* session as its owner.

    Ticket 18. The flag is shared across sessions **by design**
    (``journaling-internals.md`` §4.3) — that sharing is what lets a later session warm-resume an
    earlier one's work — so the clear path deliberately ignored ownership and unlinked outright.
    The case that exposes: a ``--resume`` **reuses** the session id, so a session resuming its own
    work past the 2 h window had its own flag deleted by its own hook and cold-started instead.
    Measured: 20 of 23 multi-SessionStart sessions span more than that window, one by 69.8 h.

    Three conditions, and each rules out a way of being wrong:

    - **The flag must carry an id.** Absence reads as *not ours*, never as a match. The field is
      stamped by ``record/workflow-session.py`` *after* the MCP tool writes the file, and the tool
      rewrites the whole mapping on each ``set``, so it is **absent, never stale**, in that window
      and on any file written before the field existed (§4.3). Reading absence as ownership would
      strand every flag written in it.
    - **We must know our own id.** ``resolve_session_id`` returns ``"unknown"`` when it cannot,
      and a flag never carries that value (``stamp_workflow_session`` refuses it), but the guard
      is explicit rather than incidental: an unresolvable caller owns nothing.
    - **The ids must be equal.** Anything else is another session's work, and expires at 2 h
      exactly as before.

    Args:
        active: The parsed active-workflow mapping.
        hook_input: The parsed SessionStart stdin payload.

    Returns:
        True only when this session is the recorded owner.
    """
    owner = str(active.get("session_id") or "")
    mine = resolve_session_id(hook_input)
    return bool(owner) and mine != "unknown" and owner == mine


def main() -> None:
    """Clear an active-workflow flag left behind by a session that never finished.

    Appends a ``session_start`` journal event on the **deferred** branch only -- that is how the
    journal records that a session began at all, so widening this hook to ``fork`` adds one such
    event per fork. The **cleared** branch writes ``workflow_ended {outcome: expired}`` instead,
    inside ``clear_active_workflow`` (journal map tickets 01 and 12, 2026-09-21): a cleared
    workflow was not resumed, and until then this branch recorded the end as a start.

    A workflow is cleared only when it is **stale** (``is_workflow_stale``, 2 h) **and not this
    session's own** (:func:`flag_is_ours`, ticket 18). So there are three ways through and only
    one of them deletes anything: a fresh workflow defers, an owned stale one defers *and says
    the expiry was declined*, and a foreign stale one is cleared exactly as before.
    """
    hook_input = read_stdin()
    if not _is_new_session(hook_input):
        emit_noop("SessionStart", "compact: the session is still running, nothing can be stale")
        return

    # Every home, the plugin home included (journal map ticket 06, ruling 8):
    # this hook is a reader that decides per flag, so it sweeps with the
    # readers' finder rather than a writer's resolver -- which, until
    # 2026-09-22, handed it the workspace's active group or a single scanned
    # flag, so a stale flag in any other home was never even looked at.
    homes = find_active_flags()
    if not homes:
        emit_noop("SessionStart", "no active workflow in any home")
        return
    swept = [_sweep_home(home, hook_input) for home in homes]
    expired = [s for s in swept if s.expired]
    if not expired:
        emit_noop("SessionStart", "; ".join(s.message for s in swept))
        return
    deferred = [s for s in swept if not s.expired]
    lines = "; ".join(s.message for s in expired + deferred)
    # One T2 clause for the whole sweep, naming every journal an end row
    # reached (output-style.md's write discipline); a home whose append was
    # rejected says so in its own line and is absent here.
    journals = ", ".join(s.journal for s in expired if s.journal)
    journal_clause = (
        f"; workflow_ended appended to journal at {journals}" if journals else ""
    )
    system_message = f"[ivy-cleanup] {lines}{journal_clause}"
    emit_hook_output(
        "SessionStart",
        additional_context=" ".join(s.context for s in expired),
        system_message=system_message,
    )


@dataclass
class _Swept:
    """One home's outcome: what to say, and whether its flag was due to expire."""

    message: str
    context: str = ""
    #: True when the flag was past the window and cleared, or could not be removed.
    expired: bool = False
    #: The journal the ``workflow_ended`` row reached, on an expiry that
    #: appended; ``None`` when nothing was expired or the append was rejected.
    journal: str | None = None


def _sweep_home(protocol_dir: str, hook_input: dict) -> _Swept:
    """Resume-or-expire one home's flag, and say which.

    Args:
        protocol_dir: A home from :func:`find_active_flags`.
        hook_input: The SessionStart payload, for the ownership test.

    Returns:
        The line for this home; ``expired`` when its flag was due to be cleared,
        with the ``additional_context`` sentence the model should see. Both say
        so when the flag could not be removed.
    """
    home = home_label(protocol_dir)
    active = get_active_workflow(protocol_dir)
    if not active:
        return _Swept(message=f"unreadable active-workflow flag in {home}; left alone")

    # Ticket 18: staleness alone no longer licenses the clear. A session resuming its OWN work
    # is the clearest signal the work was not abandoned, and a resume reuses the session id, so
    # this hook was deleting its caller's own flag and forcing a cold start. Ownership is folded
    # into the condition rather than returning early, so an owned stale flag takes the SAME
    # defer path as a fresh one -- it still appends `session_start`, which is how the journal
    # records that a session began at all.
    ours = flag_is_ours(active, hook_input)
    stale = is_workflow_stale(protocol_dir)
    if stale and not ours:
        workflow_name = active.get("workflow", "?")
        phase_name = active.get("phase", "?")
        owner = active.get("session_id") or "an unstamped session"
        # The expiry is recorded as an END, by the clear itself (journal map ticket 01, rulings
        # 1 and 5). Until 2026-09-21 this branch appended `session_start {resumed_from: <phase>,
        # stale_cleared: true}` -- a START event carrying an end, and the founding bug of that
        # map: the bgp journal read as "resumed holdtimer-6.5-enforce" on the very row that had
        # just cleared it, so four consecutive INCOMPLETE timeouts never looked like an ending.
        # A cleared workflow was not resumed, so no session_start is written here; the defer
        # branch below still writes one, because a session that resumes did begin.
        # session_id stays None on purpose (journal map ticket 14): this row ends
        # a workflow that was NOT this session's -- that is the condition for
        # reaching this branch -- so stamping it with the sweeper's id would
        # attribute the expiry to a session that merely noticed it. The
        # sweeper is named in `detail`, as prose, where it belongs.
        appended = clear_active_workflow(
            protocol_dir,
            outcome="expired",
            detail=f"last activity by {owner}; expired by session {resolve_session_id(hook_input)}",
            session_id=None,
        )
        # Only claim the append when it happened; push_warning has already
        # explained the rejection. The journal path rides `journal`, for the
        # envelope's one T2 clause.
        rejected_suffix = "" if appended else "; journal append REJECTED (see warning)"
        # The plugin home keeps no PROJECT.md (journal map ticket 16).
        regen_suffix = (
            ""
            if home == PLUGIN_HOME or _regenerate_project_md(protocol_dir)
            else "; PROJECT.md regeneration FAILED (see warning)"
        )
        named = f"'{workflow_name}' (phase: {phase_name}) in {home}"
        # Compared, not only looked for: another session may have set a flag here since.
        if get_active_workflow(protocol_dir) == active:
            message = f"workflow {named} not expired: its flag could not be removed (see warning)"
            context = (
                f"Workflow {named} is silent for more than 2h and not this session's own, but its "
                "flag could not be removed, so it still reads as active."
            )
        else:
            message = f"expired workflow {named}"
            context = (
                f"Workflow {named} EXPIRED: silent for more than 2h and not this session's own. "
                f"{'Recorded as workflow_ended, not resumed.' if appended else 'Not resumed.'}"
            )
        return _Swept(
            message=f"{message}{rejected_suffix}{regen_suffix}",
            journal=journal_path(protocol_dir) if appended else None,
            context=context,
            expired=True,
        )
    else:
        appended = append_journal_event(
            protocol_dir,
            event_type="session_start",
            payload={"resumed_from": active.get("phase")},
            workflow=active.get("workflow"),
            phase=active.get("phase"),
            # The resuming session's own row: the payload id is the right stamp.
            session_id=payload_session_id(hook_input),
        )
        workflow_name = active.get("workflow", "?")
        phase_name = active.get("phase", "?")
        # Two ways to reach here now, and they are not the same event. A fresh workflow is the
        # ordinary defer; an OWNED STALE one is the 2h expiry being declined, which the reader
        # may not expect -- so it says so rather than reading as business as usual.
        why = (
            f"this session's own in {home}, past the 2h window but resuming it is not "
            "abandoning it"
            if stale
            else f"active workflow {workflow_name} (phase {phase_name}) in {home}"
        )
        reason = f"{why}; deferring to orchestrator [ivy-resume]"
        if not appended:
            reason += " -- session_start append REJECTED (see warning)"
        return _Swept(message=reason)


if __name__ == "__main__":
    run_hook_main("SessionStart", main)
