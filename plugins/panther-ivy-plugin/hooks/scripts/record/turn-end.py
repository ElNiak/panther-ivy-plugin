#!/usr/bin/env python3
"""Stop hook: record a turn_end event in the workflow journal, and keep the Session summary current.

Appends a ``turn_end`` event when Claude's turn ends and a workflow is active.
Non-blocking -- always exits 0.

Named ``session-end.py`` and wrote ``session_end`` until 2026-09-21 (journal
map ticket 13, from 01's ruling 6). Stop fires on every turn end, so the row
landed once per turn -- 306 rows across the journals, bgp alone 29 against 11
starts -- and never meant "the session ended"; the observability stream has
seen ONE ``SessionEnd`` hook event in 13 sessions. Rows already on disk under
the old name are not rewritten: ``lib.workflow_state.schema.alias_legacy_entry``
reads them back as ``turn_end`` at the journal's read door.

**G6 is recorded here** (hook-review ticket 33, landing ticket 15's ruling 1
and the three rulings taken at landing). After the ``turn_end`` append, the
hook counts the knowledge-capture batch --
``apply_dedup(extract_candidates(journal, since, T))`` over the last 200 rows,
where ``T`` is this turn's ``turn_end`` ts and ``since`` the newest g6
``gate_verdict``'s ts, or ``""`` -- and on a non-empty batch appends
``gate_dispatched{g6, candidate_count, since_ts, turn_end_ts}``. It does so at
EVERY such turn end: the newest unpaired record is the batch, and a later g6
verdict pairs them all (ruling 2, the user's, which overrides the cross-map
note that ruled a per-turn record out). An empty batch writes nothing, and the
``[ivy-session]`` line says ``G6: no fresh candidates`` -- until this landing
the orchestrator's instructed append was the only writer, it never executed in
306 turn ends, and the journal could not tell "never ran" from "nothing to
capture". Measured on bgp's live journal: the extraction 0.1 ms; the read is
one parse of the journal, well under this registration's 5 s.

**The user can turn knowledge capture off, and this hook is the switch's only
reader.** The switch has two names, the plugin option
``enable_knowledge_capture`` and the environment variable ``IVY_DISPATCH_G6``;
the gate is on by default and an off from either wins. It is read here, where
the record would be written, because a g6 record has no expiry: a switch read
at dispatch would leave every record written in the meantime owed for good.
While off, the hook reads no journal for the gate and writes no g6 record, and
the ``G6:`` clause names the name that turned the gate off, since that is the
one to change. The ``turn_end`` row is written either way. Off writes no row
for the candidates it skipped, so they are offered again while they stay in
the window, and a record already in the journal stays owed.

**The Session summary is rewritten here.** At each turn end of a session that
touched Ivy, with a workflow or without one, the hook builds the summary
through ``render/summary/build.py`` and writes ``session-summary.md`` whole.
Every SessionEnd hook shares one short budget and a cancelled exit cuts the
summary hook mid-run, so the file is kept current here and SessionEnd writes it
a last time. The write is the last clause of the line this hook already
prints, never a second line. The journal work comes first and the build's
``git`` calls share one deadline, so a summary that cannot be built in time
costs its own clause and leaves the earlier file as it is.
"""

import sys

from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (
    emit_hook_output,
    emit_noop,
    is_session_active,
    read_stdin,
    run_hook_main,
)
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.hook_utils.unfinished import turn_clean  # noqa: E402
from lib.plugin_option import flag_movers, option_env  # noqa: E402
from lib.workflow_state import (
    WorkflowContext,
    append_journal_event,
    is_workflow_stale,
    journal_path,
    rotate_journal,
)
from lib.workflow_state.journal import get_journal_entries  # noqa: E402
from lib.workflow_state.knowledge_capture import (  # noqa: E402
    apply_dedup,
    extract_candidates,
)
from render.summary.build import record_summary  # noqa: E402

#: This script's own ``hooks.json``, for the per-registration timeouts
#: ``turn_clean`` judges an unfinished run against. Derived from ``__file__``
#: the way ``observability/observe.py`` derives it, so a frozen copy of the
#: tree reads its own registrations rather than the installed plugin's.
_MANIFEST = Path(__file__).resolve().parents[2] / "hooks.json"

#: The rows the G6 batch is counted over -- the orchestrator's G6 branch reads
#: the same window, and `rotate_journal` keeps the file near this size.
_G6_WINDOW_ROWS = 200

#: The knowledge-capture switch: the plugin option's key, the environment
#: variable that also sets it, and the behaviour when neither moves it. The
#: default has to equal the one `plugin.json` declares, because a hook is
#: handed an option only when the user stored a value.
_CAPTURE_OPTION = "enable_knowledge_capture"
_CAPTURE_VARIABLE = "IVY_DISPATCH_G6"
_CAPTURE_DEFAULT = True

#: How long the summary build's ``git`` calls may take together. Claude Code
#: kills this hook at its registration's 5 s, and a killed hook prints no line,
#: so the build is bounded well inside what the journal work leaves of that.
_SUMMARY_GIT_BUDGET_S = 2.5


def _capture_off_clause() -> str | None:
    """Say which name turned knowledge capture off, or None while it is on.

    Returns:
        The ``G6: ...`` clause for the ``[ivy-session]`` line when either name
        of the switch says off, naming each one that does; ``None`` when the
        gate is on.
    """
    movers = flag_movers(_CAPTURE_OPTION, _CAPTURE_VARIABLE, _CAPTURE_DEFAULT)
    if not movers:
        return None
    # The user set the option under its key, not under the name it is exported
    # as, so that is the name the line gives back.
    option_name = option_env(_CAPTURE_OPTION)
    named = [
        f"the plugin option {_CAPTURE_OPTION}" if name == option_name else name
        for name in movers
    ]
    return f"G6: off by {' and '.join(named)}; nothing recorded"


def _record_g6(protocol_dir: str, workflow: str | None, phase: str | None,
               session_id: str | None) -> str:
    """Count this turn's G6 batch and record it when non-empty.

    Args:
        protocol_dir: The home the ``turn_end`` row was just appended to.
        workflow: The active workflow, for the record's envelope.
        phase: The active phase, for the record's envelope.
        session_id: The payload's session id -- what finds this turn's
            ``turn_end`` row, and the record's owner.

    Returns:
        The ``G6: ...`` clause for the ``[ivy-session]`` line. It always says
        which of the outcomes happened: a record appended (T2), no fresh
        candidates, a rejected append, or why the batch was not counted.
    """
    if session_id is None:
        # `None == None` would match a peer's unstamped row as "this turn's".
        # Unreachable today: `main`, the only caller, stops a sessionless Stop
        # before any lookup (hook-review ticket 46). Kept, not deleted -- the
        # parameter stays `str | None` and the guard is what narrows it
        # (hook-review ticket 47).
        return "G6: not counted (no session id in the payload to find this turn's turn_end by)"
    rows = [
        e
        for e in get_journal_entries(protocol_dir, last_n=_G6_WINDOW_ROWS)
        if isinstance(e, dict) and isinstance(e.get("ts"), str) and isinstance(e.get("payload"), dict)
    ]
    turn_end_ts = next(
        (
            e["ts"]
            for e in reversed(rows)
            if e.get("type") == "turn_end" and e.get("session_id") == session_id
        ),
        None,
    )
    if not turn_end_ts:
        return "G6: not counted (this turn's turn_end row is not in the journal)"
    # Ruling 3: the window opens at the newest g6 verdict -- candidates already
    # put to a vote are never re-offered -- or at the window start when G6 has
    # never been voted on.
    since_ts = next(
        (
            e["ts"]
            for e in reversed(rows)
            if e.get("type") == "gate_verdict" and e["payload"].get("gate") == "g6"
        ),
        "",
    )
    batch = apply_dedup(extract_candidates(rows, since_ts, turn_end_ts), rows)
    if not batch:
        return "G6: no fresh candidates"
    appended = append_journal_event(
        protocol_dir,
        event_type="gate_dispatched",
        payload={
            "gate": "g6",
            "trigger": "record/turn-end.py",
            # G6 judges a batch of candidates, not one file (journal map
            # ticket 15: `null` is the ruled value for a gate with no single
            # artifact). The bounds below are what rebuild the batch.
            "artifact": None,
            "candidate_count": len(batch),
            "since_ts": since_ts,
            "turn_end_ts": turn_end_ts,
        },
        workflow=workflow,
        phase=phase,
        session_id=session_id,
    )
    if not appended:
        return "G6: gate_dispatched g6 append REJECTED (see warning)"
    since_label = since_ts or "the window start"
    return (
        f"G6: gate_dispatched g6 ({len(batch)} fresh candidate(s) since {since_label}) "
        f"appended to journal at {journal_path(protocol_dir)}"
    )


def main() -> None:
    data = read_stdin()

    if data.get("stop_hook_active"):
        # The harness re-invokes Stop hooks when a prior one asked to
        # continue (transcript-continuation loop). This hook does not
        # block today, but a chained re-invocation would otherwise
        # re-append turn_end -- guard against it now rather than
        # only when something starts blocking.
        emit_noop("Stop", "already continuing")
        return

    # A turn is the payload's session's (hook-review ticket 46). Asked
    # without one, `is_session_active()` answers False, which would read as
    # "no ivy activity" -- a claim about a session nobody named. And the
    # workflow lookup below took `data.get("session_id") or None`, which
    # keeps a literal "unknown" as an id, so a flag stamped `unknown` was
    # closed out as this turn's. Stop here and say why instead.
    session_id = payload_session_id(data)
    if session_id is None:
        emit_noop("Stop", "the hook input names no session — skipping summary")
        return

    if not is_session_active():
        emit_noop("Stop", "no ivy activity this session — skipping summary")
        return

    # Session-scoped: `turn_end` is a statement about THIS session's turn, so
    # resolving through workspace-global `active_group` could close out a
    # protocol this session never touched.
    ctx = WorkflowContext.current(session_id=session_id)
    if ctx is None:
        # No journal work here, so the summary is all this run can write. A
        # run that wrote a file, or tried to and failed, is not a no-op.
        summary = record_summary(data, session_id, git_budget_s=_SUMMARY_GIT_BUDGET_S)
        line = (
            "activity recorded; no orchestrator workflow — skipping journal append; "
            f"{summary.clause}"
        )
        if summary.outcome == "nothing":
            emit_noop("Stop", line)
        else:
            emit_hook_output("Stop", system_message=f"[ivy-session] {line}")
        return

    # `clean` was a literal `True` with a comment saying no turn-level error
    # state is reachable from a Stop hook. That was true when it was written
    # and stopped being true with ticket 37's outcome record and ticket 38's
    # reader: since the previous turn_end, did a hook's end row read `crash`
    # or `silent`, or did a run start and never finish inside its budget
    # (ticket 11's ruling 7)? `turn_clean` answers from the record and never
    # raises — an unreadable record returns clean with its reason said out
    # loud, because unknown is not dirty and this row must still be written.
    #
    # The unfinished half is DERIVED there rather than read off `overdue`
    # rows (ticket 12's amendment): this hook runs at Stop in parallel with
    # `observe.py`, so the row that would name an overdue run may not exist
    # yet. The reasons ride the line below, not the payload — `clean` stays a
    # bool, and a new payload field would need both repos' registries.
    clean, clean_reasons = turn_clean(data, manifest=_MANIFEST)
    reason = "stale_workflow" if is_workflow_stale(ctx.protocol_dir) else "clean_stop"

    appended = append_journal_event(
        ctx.protocol_dir,
        event_type="turn_end",
        payload={
            "reason": reason,
            "clean": clean,
            "phase_at_exit": ctx.phase or "unknown",
        },
        workflow=ctx.workflow,
        phase=ctx.phase,
        session_id=session_id,
    )

    # G6 is counted against the row just written, before rotation, so a
    # record it appends is inside the same size bound as the turn_end.
    # The switch is asked first: with knowledge capture off nothing about the
    # gate is read or written, so no other outcome can be reported for it.
    g6_clause = _capture_off_clause()
    if g6_clause is None:
        g6_clause = (
            _record_g6(ctx.protocol_dir, ctx.workflow, ctx.phase, session_id)
            if appended
            else "G6: not counted (no turn_end row to bound the batch)"
        )

    # `rotate_journal` returns None, so there is no outcome to report and the
    # line says nothing about it. Rotation still runs on a rejected append --
    # it is maintenance on the entries already there -- but the message must
    # not claim the write.
    rotate_journal(ctx.protocol_dir)

    # The summary comes last. Everything above is on disk by now, so a build
    # that runs out of its budget costs this clause and nothing else.
    summary = record_summary(data, session_id, git_budget_s=_SUMMARY_GIT_BUDGET_S)

    journal_clause = (
        f"turn_end appended to journal at {journal_path(ctx.protocol_dir)}"
        if appended
        else "turn_end append REJECTED (see warning)"
    )
    # Shown whenever there is a reason, not only when dirty: the one reason a
    # clean verdict can carry is `clean unknown: …`, and a reader who cannot
    # see that the record was unreadable would read the verdict as measured.
    why = f" ({'; '.join(clean_reasons)})" if clean_reasons else ""
    emit_hook_output(
        "Stop",
        system_message=(
            f"[ivy-session] recorded clean={str(clean).lower()}{why}; {journal_clause}; "
            f"{g6_clause}; {summary.clause}"
        ),
    )


if __name__ == "__main__":
    run_hook_main("Stop", main)
