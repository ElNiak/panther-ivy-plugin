#!/usr/bin/env python3
"""The builder's claim check: hold an effort's first work claim until G1 has voted.

PreToolUse on ``ivy_workflow_state`` (Workflow Navigation Landing 46, from 43's R5 and the user's
plan-time rulings P1, P3 and P4). On 15's third round the relaunch's builder opened its effort's
four work tickets, claimed the first and wrote three layers in the same dispatch, with no ``"2"``:
``record/phase-gates.py`` never fired, so G1 never voted on the blueprint.
``skills/scaffold-ops/SKILL.md`` § Phase 2 Step 5 now ends a first blueprint's dispatch at ``"2"``;
this hook holds the claim of a builder that skipped the stop.

**What it denies.** A ``record`` act ``claim`` made by a **builder** (``ivy-builder-agent``) of a
ticket whose file says ``kind: work`` and names an ``effort``, while that effort has no G1 vote:
no ``gate_verdict`` for ``g1``, written by any session, newer than the effort's ``opened_at``. A
vote of any verdict counts, and so does the user's answer to a held G1 (R5): holding a vote that
is not SOUND is the loop's (``skills/ivy/SKILL.md`` § The hold). An earlier effort's vote that a
late reply closes again after ``opened_at`` does not count. Votes are read across sessions
because G1 votes once per effort (R3), and an effort resumed in a later session voted in an
earlier one. The reason says what to do:

* G1 owed to this session -- a ``gate_dispatched`` for ``g1`` it wrote after ``opened_at``, with
  no verdict after it: end this dispatch, and the loop fans G1 out;
* otherwise: record the blueprint phase, ``ivy_workflow_state(action="set", workflow="build",
  phase="2", ...)``, then end this dispatch. This holds whatever the flag's phase: below ``"2"`` as
  R5 rules, and at ``"2"`` or above too (P4), because an accepted ``set`` of ``"2"`` is what makes
  G1's writer record the gate. The flag is read only to name its phase in the reason.

**What it passes**, each on an ``[ivy-noop]`` line that names why:

* every other tool, action and act; plan mode; every caller that is not a builder (the main
  thread, which claims question tickets, and every other agent);
* a ticket that is not ``kind: work``, or names no effort (a loose ticket has no blueprint);
* an effort G1 has voted on;
* a home whose journal has rotated past the effort's opening: an archive exists under
  ``journal-archive/`` and the live journal holds no row from before ``opened_at``, so a vote may
  sit in the archive, which no hook reads (P1). A journal that starts after the opening and has
  never rotated hides nothing, and is read as it stands;
* anything it cannot read: no session in the payload, no ``protocol`` or one naming no home, a
  ``state`` (a JSON string or an object) that names no ticket id, a ticket file missing or
  unreadable, an effort file with no readable ``opened_at``, an unreadable journal. The engine
  then records the claim as asked; a check that cannot read its input refuses nothing.

The home is resolved from the call's own ``protocol``, as the engine resolves it for the act.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (  # noqa: E402
    emit_hook_output,
    emit_noop,
    read_stdin,
    run_hook_main,
)
from lib.hook_utils.agent_identity import resolve_agent  # noqa: E402
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.record_stamp import record_path  # noqa: E402
from lib.workflow_state import (  # noqa: E402
    RECORD_ID_RE,
    get_active_workflow,
    journal_destination,
    journal_path,
)
from lib.workflow_state.context import _JOURNAL_ARCHIVE_DIR, _state_dir  # noqa: E402
from lib.workflow_state.held_claims import load_ticket  # noqa: E402
from lib.workflow_state.owed_gates import _parse  # noqa: E402
from lib.workflow_state.schema import (  # noqa: E402
    UNREADABLE_YAML,
    JournalUnreadableError,
    load_entries,
    readable_rows,
)

_EVENT = "PreToolUse"
_TOOL_SUFFIX = "ivy_workflow_state"
_BUILDER = "ivy-builder-agent"
_GATE = "g1"
_CHECK = "builder claim check"


def _when(value: object) -> datetime | None:
    """A record or row timestamp as an aware datetime, or None.

    Args:
        value: An ISO string as the writers dump it, or a datetime when a hand-written file left
            the timestamp unquoted and YAML read it as one.

    Returns:
        The moment, UTC when it names no zone, or ``None`` for anything else.
    """
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return _parse(value)


def _ticket_id(state: object) -> str | None:
    """The ticket id the claim names.

    Args:
        state: The call's ``state``: a JSON string or an object.

    Returns:
        A ``t-`` record id, or ``None`` when the state names none.
    """
    if isinstance(state, str):
        try:
            state = json.loads(state)
        except ValueError:
            return None
    if not isinstance(state, dict):
        return None
    ticket_id = state.get("ticket_id")
    if (
        isinstance(ticket_id, str)
        and RECORD_ID_RE.fullmatch(ticket_id)
        and ticket_id.startswith("t-")
    ):
        return ticket_id
    return None


def _opened_at(home: str, effort_id: str) -> datetime | None:
    """The effort's opening time, read from its record.

    Args:
        home: The home's directory.
        effort_id: An ``e-`` record id.

    Returns:
        Its ``opened_at``, or ``None`` when the file is missing, unreadable or carries none.
    """
    try:
        effort = yaml.safe_load(
            record_path(_state_dir(home), effort_id).read_text(encoding="utf-8")
        )
    except UNREADABLE_YAML:
        return None
    return _when(effort.get("opened_at")) if isinstance(effort, dict) else None


def _archived(home: str) -> bool:
    """Whether the home's journal has ever rotated: an archive file exists."""
    try:
        return any((_state_dir(home) / _JOURNAL_ARCHIVE_DIR).glob("*.yaml"))
    except OSError:
        return False


def _g1_rows(
    entries: list, opened: datetime, session_id: str
) -> tuple[dict | None, dict | None]:
    """The effort's newest G1 vote, and the G1 dispatch it still owes this session.

    Args:
        entries: The live journal's rows that can be read, oldest first.
        opened: The effort's ``opened_at``; only rows newer than it are the effort's.
        session_id: The payload's session.

    Returns:
        ``(vote, owed)``: the newest ``gate_verdict`` for ``g1`` of any session after ``opened``,
        or None when there is none or each only closes an earlier effort's vote again; and this
        session's newest ``gate_dispatched`` for ``g1`` after ``opened``, or None. The caller
        reads ``owed`` only when ``vote`` is None, so it is then unpaired.
    """
    vote = owed = None
    vote_ts = owed_ts = None
    for row in entries:
        payload = row["payload"]
        if payload.get("gate") != _GATE:
            continue
        ts = _when(row.get("ts"))
        if ts is None or ts <= opened:
            continue
        if row.get("type") == "gate_verdict" and (vote_ts is None or ts >= vote_ts):
            # A vote closed again is the effort's only when its first row was.
            if vote is None and payload.get("supersedes"):
                continue
            vote, vote_ts = row, ts
        elif (
            row.get("type") == "gate_dispatched"
            and row.get("session_id") == session_id
            and (owed_ts is None or ts >= owed_ts)
        ):
            owed, owed_ts = row, ts
    return vote, owed


def main() -> int:
    """Judge one PreToolUse payload and emit its deny or its ``[ivy-noop]`` line.

    Returns:
        0 on every path: the decision travels in the emitted envelope.
    """
    data = read_stdin()
    tool_input = data.get("tool_input") or {}
    if not str(data.get("tool_name", "")).endswith(_TOOL_SUFFIX) or not isinstance(
        tool_input, dict
    ):
        emit_noop(_EVENT, f"{_CHECK}: not an ivy_workflow_state call")
        return 0
    if tool_input.get("action") != "record" or tool_input.get("act") != "claim":
        emit_noop(_EVENT, f"{_CHECK}: not a record claim")
        return 0
    if data.get("permission_mode") == "plan":
        emit_noop(_EVENT, f"{_CHECK}: plan mode")
        return 0
    caller = resolve_agent(data).short if data.get("agent_id") else ""
    if caller != _BUILDER:
        who = caller or "the main thread"
        emit_noop(_EVENT, f"{_CHECK}: not a builder's call ({who})")
        return 0
    session_id = payload_session_id(data)
    if session_id is None:
        emit_noop(_EVENT, f"{_CHECK}: the hook input names no session")
        return 0

    protocol = tool_input.get("protocol")
    if not isinstance(protocol, str) or not protocol:
        emit_noop(_EVENT, f"{_CHECK}: the call names no protocol")
        return 0
    home = journal_destination(protocol=protocol)
    if home is None:
        emit_noop(_EVENT, f"{_CHECK}: protocol {protocol!r} names no home")
        return 0
    ticket_id = _ticket_id(tool_input.get("state"))
    if ticket_id is None:
        emit_noop(_EVENT, f"{_CHECK}: the call's state names no ticket")
        return 0
    ticket = load_ticket(home, f"{ticket_id}.yaml")
    if ticket is None:
        emit_noop(
            _EVENT, f"{_CHECK}: no ticket file {ticket_id} (missing or unreadable)"
        )
        return 0
    if ticket.get("kind") != "work":
        emit_noop(
            _EVENT, f"{_CHECK}: {ticket_id} is not a work ticket ({ticket.get('kind')})"
        )
        return 0
    effort_id = ticket.get("effort")
    if not (
        isinstance(effort_id, str)
        and RECORD_ID_RE.fullmatch(effort_id)
        and effort_id.startswith("e-")
    ):
        emit_noop(_EVENT, f"{_CHECK}: {ticket_id} names no effort")
        return 0
    opened = _opened_at(home, effort_id)
    if opened is None:
        emit_noop(_EVENT, f"{_CHECK}: effort {effort_id} has no readable opened_at")
        return 0
    try:
        entries = readable_rows(load_entries(Path(journal_path(home))))
    except JournalUnreadableError as exc:
        emit_noop(_EVENT, f"{_CHECK}: {protocol}'s journal unreadable ({exc})")
        return 0

    stamps = [ts for ts in (_when(row.get("ts")) for row in entries) if ts]
    if _archived(home) and not any(ts <= opened for ts in stamps):
        emit_noop(
            _EVENT,
            f"{_CHECK}: {protocol}'s journal rotated past effort {effort_id}'s opening "
            f"({opened.isoformat()}); a G1 vote may be archived",
        )
        return 0
    vote, owed = _g1_rows(entries, opened, session_id)
    if vote is not None:
        payload = vote["payload"]
        emit_noop(
            _EVENT,
            f"{_CHECK}: G1 has voted on effort {effort_id} "
            f"({payload.get('verdict')} by {payload.get('vote')} at {vote.get('ts')})",
        )
        return 0

    clear_call = f'ivy_workflow_state(action="clear", protocol="{protocol}", outcome="completed")'
    stop = (
        f"{clear_call}, and end on `[ivy-build] Phase 2 PASS (G1 owed).`. The loop fans G1 out "
        "and dispatches Phase 3 once it has voted."
    )
    if owed is not None:
        reason = (
            f"[ivy-g1] Denied: G1 is owed on effort {effort_id} (dispatch {owed.get('event_id')} "
            f"at {owed.get('ts')}), and {ticket_id} is one of its work tickets: no layer is "
            "written before G1 votes, so end this dispatch now, as skills/scaffold-ops/SKILL.md "
            f"§ Phase 2 Step 5 says: {stop}"
        )
        line = f"G1 owed since {owed.get('ts')}"
    else:
        flag = get_active_workflow(home)
        if (
            flag
            and flag.get("workflow") == "build"
            and flag.get("session_id") == session_id
        ):
            where = f"the build flag reads phase {flag.get('phase')}"
        else:
            where = f"this session holds no build flag in {protocol}"
        set_call = (
            'ivy_workflow_state(action="set", workflow="build", phase="2", '
            f'protocol="{protocol}")'
        )
        reason = (
            f"[ivy-g1] Denied: effort {effort_id} has no G1 vote yet, and {ticket_id} is one of "
            f"its work tickets: its first blueprint has not stopped for G1 ({where}). Record the "
            f"blueprint phase first, {set_call}, then end this dispatch as "
            f"skills/scaffold-ops/SKILL.md § Phase 2 Step 5 says: {stop}"
        )
        line = "G1 not recorded"
    emit_hook_output(
        _EVENT,
        system_message=(
            f"[ivy-g1] denied the builder's claim of {ticket_id} in {protocol}: "
            f"effort {effort_id} has no G1 vote ({line})"
        ),
        deny_reason=reason,
    )
    return 0


if __name__ == "__main__":
    run_hook_main(_EVENT, main)
