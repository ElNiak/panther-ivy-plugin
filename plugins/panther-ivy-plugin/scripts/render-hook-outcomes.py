#!/usr/bin/env python3
"""Render a session's outcome record — how every hook run ended, and how long each hook takes.

The record is written by ``lib/hook_utils/io.py::run_hook_main`` to
``.observability/sessions/<sid>/hook-outcomes.jsonl`` (the ``HOOK_OUTCOMES``
side-state slot): a ``start`` row before a hook's ``main`` and an ``end`` row
after it, paired by ``inv``. It exists because the runtime cannot tell a hook
that died from one that passed — a crashed hook exits 0 by design (a crashed
gate fails open, hook-review ticket 09), and a hook killed at its timeout writes
nothing that reaches anyone. This script is the read-back, answering the two
questions ticket 11 ruled a person asks: which runs failed or never finished,
and how long each hook takes.

A start row with no end row is judged against its registration's ``timeout`` in
``hooks/hooks.json`` (rows deliberately carry no budget); an unregistered hook
gets the runtime's default of 60 s, and a SessionEnd run the one budget the
SessionEnd hooks share, whatever its registration declares
(``lib/hook_utils/unfinished.py::run_budget``). "Now" is the newest row's timestamp unless
``--now`` is given, so the answer does not depend on when this runs. Rows of a
phase this reader does not know are ignored.

``overdue`` rows are written by ``observability/observe.py`` at the next event
of the session (ticket 38), and what follows one decides which of two things it
says. An ``overdue`` row **with** an end row after it is a run that was *late*
and still finished. One **without** is a run the observer found *unfinished* —
the same verdict this reader reaches unaided for a run nobody has noticed yet,
reported differently because that one names who noticed and when. The observer
was there at the time, so its verdict is honoured rather than re-derived: an
observer-found run is unfinished at whatever ``--now`` the reader is given.

An end row may carry ``unread_writes`` (Statusline Repair ticket 39, plan-time
ruling P1): the statusline write results the run left unread after its emit,
or wrote without emitting at all, which its own line could therefore not
mention. Such a run is listed in a section of its own, whatever its outcome.

An end row may also carry ``warnings``: how many warnings the run pushed. The
header's ``warned`` count and the per-hook ``warned`` column count the runs
whose end row carries one, one per run however many it pushed, under the same
agent filter as every other subset; the header names it only when it is not
zero. Three warnings are never counted: one pushed while the end row is being
written; the no-session warning, whose run writes no row at all; and, on a
crash, any warning the crash guard's own line pushes. The record keeps how many
warnings a run pushed, never which: their words are only in the transcript. A
record written before runs counted their warnings shows none.

Each row names the agent its hook's input named. A line under the header counts
the runs of each agent group (``lib/hook_utils/agent_groups.py`` owns the
groups and their words), and ``--agent`` narrows the report to the runs of one
agent: its id, its type, or a group's label such as ``main thread``. Runs are
paired and judged on the whole record before the filter applies, so a run reads
the same with or without it, and the line always counts the whole record.

Ruled by hook-review ticket 11 (2026-09-21); landed by ticket 37, extended by
ticket 38.

Usage:
    scripts/start-python.sh scripts/render-hook-outcomes.py                    # this session
    scripts/start-python.sh scripts/render-hook-outcomes.py --session <sid>
    scripts/start-python.sh scripts/render-hook-outcomes.py --file <path> [--manifest <hooks.json>] [--now <iso>]
    scripts/start-python.sh scripts/render-hook-outcomes.py --agent <id | type | "main thread">
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
MANIFEST = PLUGIN_ROOT / "hooks" / "hooks.json"
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

# One owner for the budget table (ticket 38). The observer judges a run against
# its registration and this reader reports that judgement, so a second copy of
# the table here would eventually disagree with the one that wrote the rows.
from lib.hook_utils.unfinished import DEFAULT_BUDGET_S, budgets, run_budget  # noqa: E402
from lib.hook_utils.agent_groups import agent_line, selects, stop_only_ids  # noqa: E402

#: The end-row outcomes that are failures. A ``deny`` is a normal outcome.
FAILED = frozenset({"crash", "silent", "exit"})
#: The phases this reader understands. Anything else is ignored, not an error.
_PHASES = frozenset({"start", "end", "overdue"})


def parse_ts(value: str) -> datetime:
    """Parse the record's ``Z``-suffixed ISO-8601 millisecond timestamps."""
    return datetime.fromisoformat(value)


def _ts(row: dict) -> datetime | None:
    try:
        return parse_ts(row["ts"])
    except (KeyError, TypeError, ValueError):
        return None


def resolve_record(session: str | None, explicit: str | None) -> Path | None:
    """Locate the record file for a session.

    Args:
        session: Session id, or None to resolve the current one.
        explicit: A literal path, which wins over everything else.

    Returns:
        Path to ``hook-outcomes.jsonl``, or None when it cannot be resolved.
    """
    if explicit:
        return Path(explicit)
    # A person runs this, so there is no hook payload to name the session. The
    # store acts only under a session it is handed by name: with no
    # ``--session`` the current one is resolved here and handed over, as
    # render-injections does. An id nothing resolves reads as no record.
    try:
        from lib.hook_utils.session import resolve_session_id
        from lib.side_state import HOOK_OUTCOMES, side_state
    except ImportError:
        return None
    return side_state({"session_id": session or resolve_session_id()}).path(HOOK_OUTCOMES)


def load_rows(path: Path) -> list[dict]:
    """Read record rows, skipping any line that is not a JSON object.

    A torn line is possible in principle: hook processes append here without a
    lock, and no row size makes an append atomic on every filesystem. Skipping
    beats failing — a partial record still answers the question.
    """
    rows: list[dict] = []
    try:
        with Path(path).open(encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    rows.append(row)
    except OSError:
        return []
    return rows


@dataclass
class Run:
    """One hook run: its start row, its end row if any, and its budget."""

    inv: str
    start: dict
    end: dict | None = None
    overdue: list[dict] = field(default_factory=list)
    budget_s: float = DEFAULT_BUDGET_S

    @property
    def event(self) -> str:
        return str(self.start.get("event", "?"))

    @property
    def name(self) -> str:
        return f"{self.start.get('hook', '?')} {self.start.get('argv', '')}".strip()

    @property
    def found_at(self) -> str | None:
        """When the observer first called this run overdue, as recorded."""
        return str(self.overdue[0]["ts"]) if self.overdue and "ts" in self.overdue[0] else None

    @property
    def found_by(self) -> str | None:
        """Which surface called it overdue — ``observability/observe.py`` today."""
        return str(self.overdue[0].get("by")) if self.overdue else None

    def past_budget(self, now: datetime) -> bool:
        started = _ts(self.start)
        return started is not None and now > started + timedelta(seconds=self.budget_s)


@dataclass
class Report:
    """What ``analyse`` found: every run, and the six subsets a reader asks about."""

    runs: list[Run]
    failed: list[Run]
    unfinished: list[Run]
    running: list[Run]
    late: list[Run]
    now: datetime | None
    unread: list[Run] = field(default_factory=list)
    warned: list[Run] = field(default_factory=list)


def analyse(rows: list[dict], table: dict, now: datetime | None = None) -> Report:
    """Pair rows into runs and classify them.

    Args:
        rows: Record rows in file order.
        table: ``budgets(...)`` output.
        now: The instant to judge a start-without-end against. Defaults to the
            newest row's timestamp.

    Returns:
        A :class:`Report`. ``failed`` is every ended run whose outcome is in
        :data:`FAILED`; ``unfinished`` every run with no end row that either
        carries an ``overdue`` row or is past its budget by ``now``;
        ``running`` every run with no end row and neither; ``late`` every run
        that carries an ``overdue`` row **and** ended anyway; ``unread`` every
        ended run whose end row lists ``unread_writes`` (ticket 39); ``warned``
        every ended run whose end row carries a ``warnings`` count, one entry
        per run however many it pushed.

    ``late`` used to be every run carrying an ``overdue`` row, ended or not,
    which made the two subsets overlap once ticket 38 started writing those
    rows for runs that never end — and "late" for a run that never arrived
    reads as though it did.
    """
    runs: dict[str, Run] = {}
    for row in rows:
        inv = row.get("inv")
        if row.get("phase") == "start" and isinstance(inv, str) and inv not in runs:
            runs[inv] = Run(inv, row)
    for row in rows:
        inv, phase = row.get("inv"), row.get("phase")
        if phase not in _PHASES or inv not in runs:
            continue
        if phase == "end" and runs[inv].end is None:
            runs[inv].end = row
        elif phase == "overdue":
            runs[inv].overdue.append(row)
    for run in runs.values():
        run.budget_s = run_budget(
            table,
            run.event,
            str(run.start.get("hook", "")),
            str(run.start.get("argv", "")),
        )
    ordered = sorted(runs.values(), key=lambda r: str(r.start.get("ts", "")))
    if now is None:
        stamps = [t for t in (_ts(r) for r in rows) if t is not None]
        now = max(stamps) if stamps else None
    failed = [r for r in ordered if r.end is not None and r.end.get("outcome") in FAILED]
    unfinished = [
        r
        for r in ordered
        if r.end is None and (r.overdue or (now is not None and r.past_budget(now)))
    ]
    running = [r for r in ordered if r.end is None and r not in unfinished]
    late = [r for r in ordered if r.overdue and r.end is not None]
    unread = [r for r in ordered if r.end is not None and r.end.get("unread_writes")]
    warned = [r for r in ordered if r.end is not None and r.end.get("warnings")]
    return Report(
        ordered, failed, unfinished, running, late, now, unread=unread, warned=warned
    )


def _narrow(report: Report, keep: Callable[[Run], bool]) -> Report:
    """Keep the runs ``keep`` selects in every subset, judged as they were."""

    def kept(runs: list[Run]) -> list[Run]:
        return [run for run in runs if keep(run)]

    return Report(
        kept(report.runs),
        kept(report.failed),
        kept(report.unfinished),
        kept(report.running),
        kept(report.late),
        report.now,
        unread=kept(report.unread),
        warned=kept(report.warned),
    )


def render(
    rows: list[dict],
    sid: str,
    table: dict,
    now: datetime | None = None,
    agent: str | None = None,
) -> str:
    """Compose the agent line and the two tables for one session's rows.

    Args:
        rows: The record's rows in file order.
        sid: The session id the header names.
        table: ``budgets(...)`` output.
        now: The instant to judge a start-without-end against.
        agent: Narrow the tables and the header to this agent's runs: an id,
            a type, or a group's label. The agent line counts every run.

    Returns:
        The report's text.
    """
    report = analyse(rows, table, now)
    if not report.runs:
        return f"session {sid}: no hook runs recorded."

    stop_only = stop_only_ids(rows)
    line = agent_line((run.start for run in report.runs), stop_only)
    if agent is not None:
        report = _narrow(report, lambda run: selects(run.start, agent, stop_only))
        if not report.runs:
            return f"session {sid}   no hook run names agent {agent}\n{line}"

    head = (
        f"session {sid}   {len(report.runs)} runs   {len(report.failed)} failed   "
        f"{len(report.unfinished)} unfinished   {len(report.late)} late"
    )
    if report.running:
        head += f"   {len(report.running)} running"
    if report.warned:
        head += f"   {len(report.warned)} warned"
    if agent is not None:
        head += f"   agent: {agent}"
    lines = [head, line, "", "Failed or unfinished runs:"]
    listed = sorted(report.failed + report.unfinished, key=lambda r: str(r.start.get("ts", "")))
    if not listed:
        lines.append("  (none)")
    for run in listed:
        stamp = str(run.start.get("ts", ""))[11:19]
        if run.end is None and run.found_at:
            # Someone was there when it went overdue. Naming them and the
            # moment is the difference between "this reader worked it out from
            # an absence" and "the observer saw it at the time".
            verdict = (
                f"UNFINISHED - found {run.found_at[11:19]} by "
                f"{run.found_by or '?'}, {run.budget_s:g} s budget"
            )
        elif run.end is None:
            verdict = f"UNFINISHED - no end row {run.budget_s:g} s after its start"
        else:
            end = run.end
            extra = end.get("exc") or (f"code {end['code']}" if "code" in end else "")
            verdict = f"{str(end.get('outcome', '?')).upper()} {extra}".rstrip()
        lines.append(f"  {stamp}  {run.event:<12} {run.name:<42} {verdict}")

    if report.unread:
        # Statusline Repair ticket 39 (P1): a write its line could not mention.
        lines += ["", "Runs that left a write result unread:"]
        for run in report.unread:
            stamp = str(run.start.get("ts", ""))[11:19]
            end = run.end or {}
            items = ", ".join(str(item) for item in end.get("unread_writes", []))
            outcome = str(end.get("outcome", "?")).upper()
            lines.append(
                f"  {stamp}  {run.event:<12} {run.name:<42} {outcome} UNREAD WRITE {items}"
            )

    lines += ["", "Per hook (runs, median ms, max ms, warned, outcomes):"]
    by_name: dict[str, list[Run]] = {}
    for run in report.runs:
        by_name.setdefault(run.name, []).append(run)

    def label(run: Run) -> str:
        if run.end is not None:
            return str(run.end.get("outcome", "?"))
        return "unfinished" if run in report.unfinished else "running"

    for name, group in sorted(by_name.items()):
        times = [
            int(r.end["ms"])
            for r in group
            if r.end is not None and isinstance(r.end.get("ms"), int)
        ]
        median = f"{statistics.median(times):.0f}" if times else "-"
        longest = f"{max(times)}" if times else "-"
        outcomes = ",".join(sorted({label(r) for r in group}))
        warned = sum(1 for r in group if r in report.warned)
        lines.append(
            f"  {name:<44} {len(group):>2}  {median:>6}  {longest:>6}  {warned:>5}  {outcomes}"
        )
    return "\n".join(lines)


def main() -> int:
    """Resolve the record, render it, and return a shell exit code."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--session", help="Session id (default: the current one)")
    parser.add_argument("--file", help="Path to a hook-outcomes.jsonl, overriding lookup")
    parser.add_argument(
        "--manifest",
        default=str(MANIFEST),
        help="hooks.json to read registration timeouts from (default: this plugin's)",
    )
    parser.add_argument(
        "--now",
        help="ISO-8601 instant to judge unfinished runs against (default: the newest row)",
    )
    parser.add_argument(
        "--agent",
        help='Show one agent\'s runs: its id, its type, or a group such as "main thread"',
    )
    args = parser.parse_args()

    path = resolve_record(args.session, args.file)
    if path is None:
        print(
            "Could not resolve the record path "
            "(no resolvable session, or hook_utils not importable)."
        )
        return 1
    if not path.exists():
        print(f"No outcome record at {path}.")
        print("No hook run has been recorded in this session yet.")
        return 0

    rows = load_rows(path)
    sid = args.session or (rows[0].get("session_id", "?") if rows else "?")
    now = parse_ts(args.now) if args.now else None
    print(render(rows, sid, budgets(Path(args.manifest)), now, args.agent))
    print(f"\n  record: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
