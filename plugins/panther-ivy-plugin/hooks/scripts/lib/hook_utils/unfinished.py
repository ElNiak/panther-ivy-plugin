"""Noticing a hook run that never finished, at the next event of the session.

A hook cannot report its own timeout: the runtime sends SIGTERM and neither
stdout nor stderr reaches anyone (measured 2026-09-09, ``io.py::run_hook_main``).
Ticket 37 turned that absence into evidence — a ``start`` row with no ``end``
row in the ``HOOK_OUTCOMES`` slot — but evidence in a file is evidence nobody
looks at. This module is ticket 12's ruling: ``observability/observe.py`` reads
the record back at the next event of the same session, writes an ``overdue``
row for every run past its budget (:func:`run_budget`), tells the user on each one,
and tells the model once per session per ``(hook, argv)``.

It lives here rather than in ``observe.py`` so it is testable without a hook
process, and so the budget table has one owner —
``scripts/render-hook-outcomes.py`` imports :func:`budgets` back from here.

**Every import of the plugin's own libraries is lazy, inside a function.**
``lib.hook_utils.__init__`` re-exports this module, and
``lib.workflow_state``'s package init imports ``lib.hook_utils`` in turn: a
module-level ``from lib.workflow_state.locking import journal_lock`` here would
make that a cycle, and the only symptom would be ``observe.py`` dropping into
degraded mode on every event — silently, because its import guard catches
``ImportError`` by design. ``io.py`` imports ``lib.side_state`` the same way and
says so for the same reason.

**The lock is a sibling of the record, not the record's own.** The steps below
run under ``journal_lock(<record>.reconcile)`` so two observers firing in one
turn write one row per run rather than two. It cannot be the record's own
``<record>.lock``: ``append_record`` takes that lock itself to rotate the slot,
and ``flock`` blocks a process that already holds it on another descriptor
(probed 2026-09-22). Nesting them would hang every observe run — and inside
the 1.5 s the SessionEnd hooks share, the reconciler would become the
unfinished run it exists to report.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from lib.hook_command import registered_script
from lib.plugin_option import parse_number, plugin_flag

#: Never read more of the record than this. The newest bytes are the only ones
#: a scan can act on, and a busy session's record reaches megabytes.
_TAIL_BYTES = 512 * 1024

#: The runtime's timeout when a registration names none.
DEFAULT_BUDGET_S = 60

#: The budget every SessionEnd hook shares when nothing raises it. Claude Code
#: runs those hooks under one deadline, and a plugin registration's ``timeout``
#: does not enter it, so a SessionEnd run is never judged against its own
#: registration (:func:`run_budget`).
SESSION_END_BUDGET_S = 1.5

#: The variable Claude Code reads that shared budget from, in milliseconds,
#: when it is set (:func:`session_end_budget`).
SESSION_END_BUDGET_VARIABLE = "CLAUDE_CODE_SESSIONEND_HOOKS_TIMEOUT_MS"

#: Suffix of the path the reconcile lock's sidecar is derived from, so the
#: sidecar is ``hook-outcomes.jsonl.reconcile.lock`` — never the record's own.
_LOCK_SUFFIX = ".reconcile"

#: What an ``overdue`` row records as its author. The observer is this
#: module's only *writing* caller (``record/turn-end.py`` calls
#: :func:`turn_clean`, which writes nothing); a row says who judged it so a
#: reader never mistakes an observation for something the killed hook wrote.
RECONCILED_BY = "observability/observe.py"

#: The hook whose end rows anchor :func:`turn_clean`'s window — the previous
#: turn's own Stop run. Matched against the record's ``hook`` field, which
#: ``io.py::_hook_identity`` fills with the script's path relative to
#: ``hooks/scripts/``.
_TURN_END_HOOK = "record/turn-end.py"

#: End-row outcomes that make a turn dirty (ticket 11 ruling 7). The other
#: five — ``context``, ``message``, ``noop``, ``deny``, ``exit`` — are a hook
#: that ran and reported.
_DIRTY_OUTCOMES = frozenset({"crash", "silent"})


@dataclass(frozen=True)
class Unfinished:
    """One run that started, never ended, and is past its budget (:func:`run_budget`)."""

    inv: str
    hook: str
    event: str
    argv: str
    budget_s: float
    tool: str | None
    tool_use_id: str | None
    started: str
    #: The agent the judged run's start row names, or None when that row has no
    #: such key: a start row written without them says nothing about its agent.
    agent_id: str | None = None
    agent_type: str | None = None


@dataclass(frozen=True)
class Reconcile:
    """What one pass did.

    Attributes:
        found: The runs judged overdue by this pass, oldest start first.
        skipped: Why the pass stopped early, without the ``[ivy-hook]`` marker
            its caller prefixes — or None when it ran to completion. Never a
            silent failure: the reconcile's own exceptions land here too.
        written: How many ``overdue`` rows reached the record.
        pending: Runs an earlier pass already judged overdue that still
            have no end row — handed to :func:`model_notice` beside
            ``found`` so a run found at an event that cannot carry a
            notice is told at the next one that can (ticket 12 ruling 5).
            Never re-shown to the user and never re-written.
    """

    found: list[Unfinished]
    skipped: str | None
    written: int
    pending: list[Unfinished] = field(default_factory=list)


_NOTHING = Reconcile([], None, 0)


def _iso(moment: datetime) -> str:
    """``io.py::_utc_now``'s format, applied to an instant the caller chose."""
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _parse(value: object) -> datetime | None:
    """Parse a record row's ``Z``-suffixed timestamp; None when it is not one."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def budgets(manifest: Path) -> dict[tuple[str, str, str], int]:
    """Map ``(event, script, argv)`` to each registration's timeout, from ``hooks.json``.

    Keyed the way the record names a run — the script path relative to
    ``hooks/scripts/`` and its argument string — because ``observe.py`` is one
    script under twelve registrations and only its ``--event`` tells them apart.

    Args:
        manifest: Path to a ``hooks.json``.

    Returns:
        The table, or ``{}`` when the manifest cannot be read or parsed.
    """
    try:
        data = json.loads(Path(manifest).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    table: dict[tuple[str, str, str], int] = {}
    for event, groups in (data.get("hooks") or {}).items():
        for group in groups or []:
            for hook in group.get("hooks") or []:
                registered = registered_script(str(hook.get("command", "")))
                if registered is None or not registered[0].startswith("hooks/scripts/"):
                    continue
                script = registered[0].removeprefix("hooks/scripts/")
                try:
                    budget = int(hook.get("timeout", DEFAULT_BUDGET_S))
                except (TypeError, ValueError):
                    budget = DEFAULT_BUDGET_S
                table[(event, script, " ".join(registered[1]))] = budget
    return table


def session_end_budget() -> float:
    """Return the budget the SessionEnd hooks share, in seconds.

    The value of :data:`SESSION_END_BUDGET_VARIABLE` in this process's
    environment, read as milliseconds, when it is a positive number; else
    :data:`SESSION_END_BUDGET_S`. Zero, a negative and a non-number count as
    unset: what Claude Code makes of such a value is not measured, and a
    budget that cannot be positive would judge every run overdue at once.

    Two limits, stated so the number is not read for more than it is. Claude
    Code also raises the budget when a hook in the user's settings files
    declares a longer SessionEnd ``timeout``; that route is not read here, so
    after such a raise this returns the default. And the variable is read
    from the judging process's environment, at the time it judges; whether
    Claude Code hands it to a hook process is not measured. Neither changes
    whether a run is reported, only the budget its line names: a SessionEnd
    run is judged at a later event, long after any budget has passed.

    Returns:
        The shared SessionEnd budget in seconds.
    """
    raised_ms = parse_number(os.environ.get(SESSION_END_BUDGET_VARIABLE))
    if raised_ms is not None and raised_ms > 0:
        return raised_ms / 1000
    return SESSION_END_BUDGET_S


def run_budget(
    table: dict[tuple[str, str, str], int], event: str, hook: str, argv: str
) -> float:
    """Return the budget one hook run is judged against, in seconds.

    Args:
        table: :func:`budgets` output.
        event: The run's hook event.
        hook: The run's script, relative to ``hooks/scripts/``.
        argv: The run's argument string.

    Returns:
        The budget the SessionEnd hooks share for a ``SessionEnd`` run,
        whatever its registration declares; for every other event the
        registration's timeout, or :data:`DEFAULT_BUDGET_S` when the run has
        no registration in ``table``.
    """
    if event == "SessionEnd":
        return session_end_budget()
    return table.get((event, hook, argv), DEFAULT_BUDGET_S)


def _tail(path: Path) -> list[dict]:
    """Read the last :data:`_TAIL_BYTES` of the record as rows.

    The first line of a mid-file read is a fragment of whatever row straddles
    the boundary, so it is dropped rather than parsed. ``open`` is called as a
    module global on purpose: it is the seam a test shadows to count the bytes
    this function actually reads, without wrapping every other opener in the
    process.

    Args:
        path: The record file. It need not exist.

    Returns:
        The rows in file order; ``[]`` when the file is absent or unreadable.
    """
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            start = max(0, size - _TAIL_BYTES)
            handle.seek(start)
            blob = handle.read(_TAIL_BYTES)
    except OSError:
        return []
    text = blob.decode("utf-8", errors="replace")
    if start:
        text = text.partition("\n")[2]
    rows: list[dict] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _carried(row: dict, key: str) -> str | None:
    """A row's agent field as written, or None when the row has no such key."""
    value = row.get(key)
    return value if isinstance(value, str) else None


def _overdue_row(item: Unfinished, session_key: str, moment: datetime) -> dict:
    row = {
        "ts": _iso(moment),
        "session_id": session_key,
        "inv": item.inv,
        "event": item.event,
        "hook": item.hook,
        "argv": item.argv,
        "phase": "overdue",
        "budget_s": item.budget_s,
        "by": RECONCILED_BY,
    }
    if item.tool:
        row["tool"] = item.tool
    if item.tool_use_id:
        row["tool_use_id"] = item.tool_use_id
    # The agent of the run being judged, from its own start row, never the
    # agent of the event that judged it. A start row with no agent key gets an
    # overdue row with none: a missing key means the agent was not recorded.
    for key, value in (("agent_id", item.agent_id), ("agent_type", item.agent_type)):
        if value is not None:
            row[key] = value
    return row


def _judge(
    rows: list[dict], table: dict[tuple[str, str, str], int], window: datetime,
    moment: datetime,
) -> tuple[list[Unfinished], list[Unfinished]]:
    """Pair rows by ``inv`` and return ``(found, pending)``.

    A run is *found* when it has a start row, no end row, no ``overdue`` row
    already, and ``moment`` is past its start plus its budget — no margin
    (ticket 12's ruling 2). The ``overdue`` row is what stops a second pass
    finding the same run twice; the end row is what stops a late finisher
    being reported at all.

    A run is *pending* when an earlier pass already wrote its ``overdue`` row
    and no end row has followed. That is the memory ticket 12's ruling 5
    needs: a run found at an event that cannot carry a model notice (Stop,
    SessionEnd, …) is handed to the next event that can, and the notice's
    own dedupe decides whether the model has heard. A late finisher — an end
    row after the ``overdue`` row — is neither.
    """
    starts: dict[str, dict] = {}
    ended: set[str] = set()
    overdue: dict[str, dict] = {}
    for row in rows:
        stamp = _parse(row.get("ts"))
        inv, phase = row.get("inv"), row.get("phase")
        if stamp is None or stamp < window or not isinstance(inv, str):
            continue
        if phase == "start":
            starts.setdefault(inv, row)
        elif phase == "end":
            ended.add(inv)
        elif phase == "overdue":
            overdue.setdefault(inv, row)

    pending: list[Unfinished] = []
    for inv, row in overdue.items():
        if inv in ended:
            continue
        # The row holds what the run was judged against: whole seconds from a
        # registration, or a fraction for the shared SessionEnd budget, which
        # reading through ``int`` would turn from 1.5 into 1.
        budget = parse_number(str(row.get("budget_s")))
        if budget is None or budget <= 0:
            budget = DEFAULT_BUDGET_S
        pending.append(
            Unfinished(
                inv=inv,
                hook=str(row.get("hook", "")),
                event=str(row.get("event", "")),
                argv=str(row.get("argv", "")),
                budget_s=budget,
                tool=row.get("tool") or None,
                tool_use_id=row.get("tool_use_id") or None,
                started=str(row.get("ts", "")),
                agent_id=_carried(row, "agent_id"),
                agent_type=_carried(row, "agent_type"),
            )
        )
    pending.sort(key=lambda item: item.started)

    found: list[Unfinished] = []
    for inv, row in starts.items():
        if inv in ended or inv in overdue:
            continue
        started = _parse(row.get("ts"))
        if started is None:
            continue
        event = str(row.get("event", ""))
        hook = str(row.get("hook", ""))
        argv = str(row.get("argv", ""))
        budget = run_budget(table, event, hook, argv)
        if moment <= started + timedelta(seconds=budget):
            continue
        found.append(
            Unfinished(
                inv=inv,
                hook=hook,
                event=event,
                argv=argv,
                budget_s=budget,
                tool=row.get("tool") or None,
                tool_use_id=row.get("tool_use_id") or None,
                started=str(row.get("ts", "")),
                agent_id=_carried(row, "agent_id"),
                agent_type=_carried(row, "agent_type"),
            )
        )
    return sorted(found, key=lambda item: item.started), pending


def reconcile(
    payload: dict | None,
    *,
    manifest: Path,
    now: datetime | None = None,
    budget_s: float = 0.5,
) -> Reconcile:
    """Notice this session's unfinished hook runs and record them.

    Writes nothing at all with observability off (``IVY_OBSERVABILITY_ENABLED``
    or the ``observability_enabled`` plugin option) or for a
    payload naming no session — the outcome record's own two rules, honoured
    here so a reconcile can never create a file the writer would not have.
    **The session is the payload's, never an ambient one** (hook-review ticket
    44): a payload naming none used to be keyed on ``IVY_SESSION_ID`` or the
    workspace session file, so the pass judged THAT session's record, wrote
    ``overdue`` rows into it and moved its anchor. Such a run now touches
    nothing and returns the reason as ``skipped``, which the caller prints.

    Never raises. Its own failure becomes ``skipped``, because this runs inside
    a hook whose job is something else.

    Args:
        payload: The hook's stdin payload, for the session key.
        manifest: The ``hooks.json`` whose registrations carry the budgets.
        now: The instant to judge against, and the ``ts`` of any row written.
            Defaults to the wall clock.
        budget_s: This function's own wall-clock ceiling. The tightest budget
            ``observe.py`` runs under is the 1.5 s the SessionEnd hooks share,
            so the reconcile must cost a small fraction of it; overrunning
            returns ``skipped`` rather than continuing.

    Returns:
        A :class:`Reconcile`.
    """
    began = time.monotonic()
    moment = now if now is not None else datetime.now(timezone.utc)

    def over(stage: str) -> str | None:
        if time.monotonic() - began <= budget_s:
            return None
        return f"reconcile skipped: budget {budget_s:g} s exceeded after {stage}"

    if not plugin_flag("observability_enabled", "IVY_OBSERVABILITY_ENABLED", True):
        return _NOTHING
    try:
        from lib.side_state import HOOK_OUTCOMES, RECONCILE_ANCHOR, side_state
        from lib.private_files import private_opener
        from lib.workflow_state.locking import journal_lock

        store = side_state(payload)
        if not store.key_from_payload:
            return Reconcile(
                [], "reconcile skipped: the hook input names no session", 0
            )
        record = store.path(HOOK_OUTCOMES)
        if record is None:
            return _NOTHING

        table = budgets(manifest)
        # The horizon must cover the LONGEST budget, including the default a
        # hook with no registration is judged at -- a 60 s run read through a
        # 30 s window would never be seen at all. ``max`` also needs the
        # default as a seed, for the manifest that could not be read. The
        # shared SessionEnd budget is in no registration, and a user can raise
        # it past all of them.
        horizon = max([DEFAULT_BUDGET_S, session_end_budget(), *table.values()])

        with journal_lock(
            record.with_name(record.name + _LOCK_SUFFIX), opener=private_opener
        ):
            rows = _tail(record)
            skipped = over("the record read")
            if skipped:
                return Reconcile([], skipped, 0)

            anchor = store.read(RECONCILE_ANCHOR) or {}
            since = _parse(anchor.get("ts")) or moment
            # Twice the horizon back from wherever the last pass stopped: one
            # horizon is the oldest budget a start row could still be inside,
            # and the slack absorbs a pass that ran late. The tail already
            # bounds the cost, so widening the window buys coverage cheaply.
            window = min(since, moment) - timedelta(seconds=2 * horizon)

            found, pending = _judge(rows, table, window, moment)
            skipped = over("pairing")
            if skipped:
                return Reconcile([], skipped, 0)

            written = 0
            for item in found:
                if store.append_record(
                    HOOK_OUTCOMES, _overdue_row(item, store.session_key, moment)
                ):
                    written += 1
            stamp = _iso(moment)
            store.update(RECONCILE_ANCHOR, lambda _previous: {"ts": stamp})
            return Reconcile(found, None, written, pending)
    except BaseException as exc:  # noqa: BLE001 - a reconcile must not fail its hook
        return Reconcile([], f"reconcile skipped: {type(exc).__name__}: {exc}"[:200], 0)


def turn_clean(
    payload: dict | None, *, manifest: Path, now: datetime | None = None
) -> tuple[bool, list[str]]:
    """Was this turn clean, in ticket 11's ruling-7 sense?

    A turn is clean when, **since the previous turn ended**, no hook run of
    this session ended in `crash` or `silent` and none started without
    finishing inside its budget (:func:`run_budget`). `record/turn-end.py` wrote
    ``clean = True`` as a literal until hook-review ticket 29, so all 306
    archived rows say the turn was clean — including the turns in which a
    hook crashed.

    **The anchor is the newest `end` row of `record/turn-end.py` itself**,
    which is the previous turn's own Stop run; with none (a fresh record) the
    whole tail counts. Without it, one crash would mark every remaining turn
    of the session dirty, and the row would stop being about its own turn.

    **The unfinished half is derived here, not read off `overdue` rows
    alone** (ticket 12's amendment): this runs at Stop in parallel with
    `observe.py`, so the row that would have named an overdue run may not
    exist yet. An `overdue` row is honoured when it *is* there, and the
    budget decides otherwise. A run that carried an `overdue` row and then
    ended is finished, exactly as in :func:`_judge`.

    **Read-only: it takes no lock.** `append_record` takes the record's own
    lock to rotate, and `flock` blocks a process that already holds it on
    another descriptor, so taking one here would deadlock the hook against
    its own writes.

    **The record read is the payload's session's, never an ambient one**
    (hook-review ticket 44, landing pass D). A payload naming no session used
    to be keyed on ``IVY_SESSION_ID`` or the workspace session file, so a
    sessionless Stop judged THAT session's turn and could file its crash as
    this one's. A sessionless payload has no turn of its own to judge: it is
    clean-unknown with the reason, and no record is opened.

    Args:
        payload: The hook's stdin payload, for the session key.
        manifest: The ``hooks.json`` whose registrations carry the budgets.
        now: The instant to judge against; defaults to the wall clock.

    Returns:
        ``(clean, reasons)`` — one short reason per offender, oldest start
        first, for the `[ivy-session]` line. **Never raises**: its own failure
        returns ``(True, ["clean unknown: …"])``, because unknown is not dirty
        and a raise would cost the journal row this is computed for. That
        reason is still returned rather than swallowed — a reader that could
        not reach the record must not file a clean verdict silently.
    """
    try:
        from lib.side_state import HOOK_OUTCOMES, side_state

        moment = now if now is not None else datetime.now(timezone.utc)
        store = side_state(payload)
        if not store.key_from_payload or store.session_key is None:
            # Not reached from `record/turn-end.py`, the only production
            # caller: its `main` stops a sessionless Stop before calling this
            # (hook-review ticket 46). Kept for any other caller (hook-review
            # ticket 47).
            return True, ["clean unknown: the hook input names no session"]
        record = store.path(HOOK_OUTCOMES)
        if record is None:
            # Unreachable (a payload key always has a record root). It returned
            # `(True, [])` until hook-review ticket 46 -- a silent clean
            # verdict; the except arm below now says it out loud.
            raise RuntimeError("the outcome record resolved no path")

        rows = _tail(record)
        anchor: datetime | None = None
        for row in rows:
            if row.get("phase") != "end" or row.get("hook") != _TURN_END_HOOK:
                continue
            stamp = _parse(row.get("ts"))
            if stamp is not None and (anchor is None or stamp > anchor):
                anchor = stamp

        starts: dict[str, dict] = {}
        ends: dict[str, dict] = {}
        overdue: set[str] = set()
        for row in rows:
            inv, phase = row.get("inv"), row.get("phase")
            if not isinstance(inv, str):
                continue
            if phase == "start":
                starts.setdefault(inv, row)
            elif phase == "end":
                ends.setdefault(inv, row)
            elif phase == "overdue":
                overdue.add(inv)

        table = budgets(manifest)
        reasons: list[tuple[datetime, str]] = []
        for inv, row in starts.items():
            started = _parse(row.get("ts"))
            if started is None or (anchor is not None and started <= anchor):
                continue
            hook = str(row.get("hook", ""))
            end = ends.get(inv)
            if end is not None:
                outcome = str(end.get("outcome", ""))
                if outcome in _DIRTY_OUTCOMES:
                    reasons.append((started, f"{outcome}: {hook}"))
                continue
            budget = run_budget(
                table, str(row.get("event", "")), hook, str(row.get("argv", ""))
            )
            if inv in overdue or moment > started + timedelta(seconds=budget):
                reasons.append((started, f"unfinished: {hook}"))

        ordered = [text for _started, text in sorted(reasons, key=lambda pair: pair[0])]
        return not ordered, ordered
    except BaseException as exc:  # noqa: BLE001 - a Stop hook must still write its row
        return True, [f"clean unknown: {type(exc).__name__}: {exc}"[:200]]


def user_lines(found: list[Unfinished]) -> list[str]:
    """One unfilterable line per unfinished run, for the user's scrollback.

    Deliberately not ``[ivy-noop]``: users filter that prefix, and a hook whose
    gate never ran must not be filterable. The tool is named when the run
    carries one, because on a tool event the question a reader has is which
    call went through unguarded.
    """
    lines = []
    for item in found:
        line = (
            f"[ivy-hook] UNFINISHED {item.hook} {item.event}: "
            f"did not finish within its {item.budget_s:g} s budget"
        )
        if item.tool:
            line += f" (tool {item.tool})"
        lines.append(line)
    return lines


def _notice_text(item: Unfinished, event: str, readiness: frozenset[str]) -> str:
    head = (
        f"[ivy-hook] {item.hook} did not finish on {event} "
        f"within its {item.budget_s:g} s budget: "
    )
    if item.hook in readiness:
        return head + (
            "the readiness check did not run; the call was allowed "
            f"(tool {item.tool}, tool_use_id {item.tool_use_id})"
        )
    return head + "its gate or effect did not happen"


def model_notice(
    found: list[Unfinished], payload: dict | None, event: str
) -> str | None:
    """What to attach to this envelope, or None to attach nothing.

    Mirrors ``io.py::_crash_notice_context`` exactly, and for the same reasons:
    an event with no ``additionalContext`` slot cannot carry it, and
    ``SubagentStart`` or a payload with an ``agent_id`` delivers to a subagent
    rather than to the model that will act on the missing effect. The dedupe
    decision is made inside the ``CRASH_NOTICED`` update, under its lock, so two
    observers in one turn cannot both read "never told"; a payload naming no
    session has no dedupe available and therefore always tells.

    **Its slot is never written under an ambient id** (hook-review ticket 46,
    the rule d8f3e8b applied to the crash notice). Keyed on ``IVY_SESSION_ID``
    or the workspace session file, a sessionless observer marked THAT
    session's (hook, argv) told -- swallowing the peer's own first notice --
    and then deduplicated its own repeat against it. No separate warning says
    so: the slot is dedupe state nobody reads back, and the repeated notice is
    the observable consequence.

    **A run whose first observer event is ineligible is told at the next eligible
    one** (ticket 12 ruling 5): its ``overdue`` row stops :func:`reconcile`
    finding it again, but the same pass returns it as ``pending``, and the
    caller hands ``found + pending`` here. The dedupe key is ``(hook, argv)``,
    not ``inv``, so a registration that overruns twice in one session is told
    once; the record keeps every run either way.

    Args:
        found: This pass's overdue runs, plus the pending ones it carried.
        payload: The hook's stdin payload.
        event: The hook event this envelope is being emitted under.

    Returns:
        One paragraph per run not yet told this session, joined by blank
        lines — or None when there is nothing to say or no one to say it to.
    """
    if not found:
        return None
    try:
        from lib.hook_utils.io import (
            _EVENTS_WITH_HOOK_SPECIFIC_OUTPUT,
            _READINESS_HOOKS,
            _utc_now,
            push_warning,
        )
    except ImportError:  # no notice is better than no hook; anything else is a crash
        return None
    if event not in _EVENTS_WITH_HOOK_SPECIFIC_OUTPUT or event == "SubagentStart":
        return None
    if isinstance(payload, dict) and "agent_id" in payload:
        return None

    paragraphs: list[str] = []
    for item in found:
        text = _notice_text(item, event, _READINESS_HOOKS)
        key = f"unfinished|{item.hook}|{item.argv}"
        try:
            from lib.side_state import CRASH_NOTICED, side_state

            store = side_state(payload)
            if not store.key_from_payload:
                # An ambient id's slot is another session's (see the docstring).
                paragraphs.append(text)
                continue
            stamp = _utc_now()

            def remember(told, _key=key, _stamp=stamp):
                current = dict(told or {})
                current[_key] = _stamp
                return current

            change = store.update(CRASH_NOTICED, remember)
        except BaseException as exc:  # noqa: BLE001 - a dedupe failure must not eat it
            push_warning(
                f"[ivy-hook] model_notice: the notice's de-duplication failed "
                f"({type(exc).__name__}: {exc}); told anyway"
            )
            paragraphs.append(text)
            continue
        if not change.applied or key not in (change.previous or {}):
            paragraphs.append(text)
    return "\n\n".join(paragraphs) or None
