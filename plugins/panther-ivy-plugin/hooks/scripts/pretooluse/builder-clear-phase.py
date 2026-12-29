#!/usr/bin/env python3
"""The builder's clear check: hold a builder's completed clear until it records phase 3.

PreToolUse on ``ivy_workflow_state`` (Workflow Navigation Landing 42, from 40's R5 and the user's
plan-time rulings P1 and P2). On 15's third round every build turn's state row read
``build/builder · phase 0`` beside the builder's terminal line: no builder called ``set``, so each
cleared the flag at the phase the loop had established, and the row the user reads said nothing
had been finished. ``skills/scaffold-ops/SKILL.md`` now opens Phase 4 with the ``set`` of ``"3"``;
this hook holds the clear of a builder that skipped it.

**What it denies.** A clear with ``outcome="completed"`` made by a **builder**
(``ivy-builder-agent``), while the build flag it ends reads a phase below ``"3"``, when that
builder dispatch did either of two things:

* closed at least one **work** ticket **done**. A done close cites the layer's compile, so the
  dispatch wrote and compiled a layer and finished Phase 3 (R6);
* claimed a **work** ticket, however that claim ended, **and** wrote a file a G2 or G3 gate now
  owes, its ``gate_dispatched`` row (Workflow Navigation Landing 50: 47's R5 and the user's
  plan-time ruling P-d). An owed gate stopped that dispatch inside Phase 3, which it records
  (47's R1) before it ends on ``[ivy-build] Phase 3 INCOMPLETE (G<n> owed on <file>).``.

The reason names the call to make first, ``ivy_workflow_state(action="set", workflow="build",
phase="3", ...)``, with the call's own protocol, then the clear again and the line to end on.

"That builder dispatch" is bounded by the latest ``progress{kind: agent_dispatch_start}`` row
naming ``ivy-builder-agent`` that this session wrote in the home: a subagent shares its session
id with the main thread, so only the rows after its dispatch are its own. Each ``ticket_closed``
(closed ``done``), ``ticket_claimed`` and G2/G3 ``gate_dispatched`` row after it counts when it
is stamped with this session; a close or claim counts only when its ticket file says
``kind: work`` (the row carries no kind).

**What it passes**, each on an ``[ivy-noop]`` line that names why:

* every other tool and action, and a clear whose outcome is not ``completed`` (``abandoned``, or
  none, which the engine records as ``unspecified``);
* plan mode;
* every caller that is not a builder: the main thread, the other specialists, any other agent;
* a flag at ``"3"`` or above, compared as a number;
* a builder dispatch that closed no work ticket done and claimed none beside a G2 or G3 row: a
  stopped dispatch (``ask the user:``, a claim and no write included, P-d), the targeted-fix
  entry (R9, a write and no claim), a repair of a file whose ticket closed earlier, or one that
  closed its work tickets ``abandoned`` or ``out_of_scope`` with no gate row (P2);
* anything it cannot read: no session in the payload, no ``protocol`` or one naming no home, no
  flag, a flag that is not ``build`` or not this session's, a phase that is not a number, no
  builder dispatch row of this session (the journal may have rotated past it), a ticket file
  missing or unreadable, which the line names. The engine then clears as asked; a check that
  cannot read its input refuses nothing.

The home is resolved from the call's own ``protocol``, as the engine resolves it for the clear.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (  # noqa: E402
    emit_hook_output,
    emit_noop,
    read_stdin,
    run_hook_main,
)
from lib.hook_utils.agent_identity import resolve_agent  # noqa: E402
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.workflow_state import (  # noqa: E402
    RECORD_ID_RE,
    get_active_workflow,
    get_journal_entries,
    journal_destination,
)
from lib.workflow_state.held_claims import load_ticket  # noqa: E402

_EVENT = "PreToolUse"
_TOOL_SUFFIX = "ivy_workflow_state"
_BUILDER = "ivy-builder-agent"
#: The phase a builder that wrote its layers has finished, or that an owed gate stopped it in
#: (40's R2; 47's R1).
_WRITTEN = 3
#: The gates whose owed vote ends a builder dispatch inside Phase 3 (47's F5, F12).
_STOPPING_GATES = frozenset({"g2", "g3"})


def _phase_number(phase: object) -> int | None:
    """The flag's phase as a number, or None when it is not one.

    Args:
        phase: The flag's ``phase`` value, a numeral string as the engine writes it, or an int.

    Returns:
        The phase as an int, or ``None`` for anything else (an empty string, a word, null).
    """
    if isinstance(phase, bool):
        return None
    if isinstance(phase, int):
        return phase
    if isinstance(phase, str) and phase.strip().isdigit():
        return int(phase.strip())
    return None


class _Dispatch(NamedTuple):
    """What this session's latest builder dispatch wrote in the home's journal."""

    #: False when the journal holds no ``agent_dispatch_start`` row of this session naming
    #: the builder.
    found: bool
    #: The work tickets it closed done, in journal order.
    closed: list[str]
    #: The work tickets it claimed, however each claim ended, in journal order.
    claimed: list[str]
    #: ``(gate, artifact)`` of each G2 or G3 ``gate_dispatched`` row, in journal order.
    gates: list[tuple[str, str]]
    #: The ticket files of its closes and claims that are missing or cannot be read, each once.
    unread: list[str]


def _work_ticket(home: str, payload: dict, unread: list[str]) -> str | None:
    """The row's ticket id when its ticket file says ``kind: work``, else None.

    Args:
        home: The home's directory.
        payload: A ``ticket_closed`` or ``ticket_claimed`` row's payload, which carries no kind.
        unread: The file names so far that gave no ticket; this row's is added when it gives none.

    Returns:
        The ticket id, or None for a malformed id, a missing or unreadable file or another kind.
    """
    ticket_id = payload.get("ticket_id")
    if not (isinstance(ticket_id, str) and RECORD_ID_RE.fullmatch(ticket_id)):
        return None
    name = f"{ticket_id}.yaml"
    ticket = load_ticket(home, name)
    if ticket is None:
        if name not in unread:
            unread.append(name)
        return None
    return ticket_id if ticket.get("kind") == "work" else None


def _this_dispatch(home: str, session_id: str) -> _Dispatch:
    """The closes, claims and owed G2/G3 rows of this session's latest builder dispatch.

    Each row counts only when it is stamped with this session and follows the dispatch's
    ``agent_dispatch_start``: a subagent shares its session id with the main thread.

    Args:
        home: The home's directory.
        session_id: The payload's session id.

    Returns:
        The dispatch's rows, or ``found=False`` with nothing when no dispatch row is there.
    """
    entries = get_journal_entries(home, last_n=sys.maxsize)
    start = None
    for index, row in enumerate(entries):
        payload = row["payload"]
        if (
            row.get("type") == "progress"
            and row.get("session_id") == session_id
            and payload.get("kind") == "agent_dispatch_start"
            and payload.get("agent") == _BUILDER
        ):
            start = index
    if start is None:
        return _Dispatch(False, [], [], [], [])
    closed: list[str] = []
    claimed: list[str] = []
    gates: list[tuple[str, str]] = []
    unread: list[str] = []
    for row in entries[start + 1 :]:
        payload = row["payload"]
        if row.get("session_id") != session_id:
            continue
        kind = row.get("type")
        if kind == "ticket_closed" and payload.get("word") == "done":
            ticket_id = _work_ticket(home, payload, unread)
            if ticket_id is not None:
                closed.append(ticket_id)
        elif kind == "ticket_claimed":
            ticket_id = _work_ticket(home, payload, unread)
            if ticket_id is not None:
                claimed.append(ticket_id)
        elif kind == "gate_dispatched" and payload.get("gate") in _STOPPING_GATES:
            artifact = payload.get("artifact")
            gates.append((payload["gate"], artifact if isinstance(artifact, str) else ""))
    return _Dispatch(True, closed, claimed, gates, unread)


def _owed(gates: list[tuple[str, str]]) -> str:
    """Every file the dispatch's gates now owe a vote on, by gate, each named once.

    Args:
        gates: The dispatch's ``(gate, artifact)`` rows, at least one.

    Returns:
        The words of the ``INCOMPLETE`` line, ``G2 owed on a.ivy, b.ivy; G3 owed on c.ivy``.
    """
    names: dict[str, list[str]] = {}
    for gate, artifact in gates:
        files = names.setdefault(gate, [])
        name = os.path.basename(artifact) or "<file>"
        if name not in files:
            files.append(name)
    return "; ".join(f"{gate.upper()} owed on {', '.join(files)}" for gate, files in names.items())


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
        emit_noop(_EVENT, "builder clear check: not an ivy_workflow_state call")
        return 0
    if tool_input.get("action") != "clear":
        emit_noop(_EVENT, "builder clear check: not a clear")
        return 0
    if tool_input.get("outcome") != "completed":
        emit_noop(_EVENT, "builder clear check: the clear's outcome is not completed")
        return 0
    if data.get("permission_mode") == "plan":
        emit_noop(_EVENT, "builder clear check: plan mode")
        return 0
    caller = resolve_agent(data).short if data.get("agent_id") else ""
    if caller != _BUILDER:
        who = caller or "the main thread"
        emit_noop(_EVENT, f"builder clear check: not a builder's call ({who})")
        return 0
    session_id = payload_session_id(data)
    if session_id is None:
        emit_noop(_EVENT, "builder clear check: the hook input names no session")
        return 0

    protocol = tool_input.get("protocol")
    if not isinstance(protocol, str) or not protocol:
        emit_noop(_EVENT, "builder clear check: the call names no protocol")
        return 0
    home = journal_destination(protocol=protocol)
    if home is None:
        emit_noop(_EVENT, f"builder clear check: protocol {protocol!r} names no home")
        return 0
    flag = get_active_workflow(home)
    if flag is None:
        emit_noop(_EVENT, f"builder clear check: no active workflow in {protocol}")
        return 0
    if flag.get("workflow") != "build":
        emit_noop(
            _EVENT,
            f"builder clear check: the flag in {protocol} is not build ({flag.get('workflow')})",
        )
        return 0
    if flag.get("session_id") != session_id:
        emit_noop(
            _EVENT,
            f"builder clear check: the build flag in {protocol} is not this session's",
        )
        return 0
    phase = flag.get("phase")
    number = _phase_number(phase)
    if number is None:
        emit_noop(
            _EVENT, f"builder clear check: the flag's phase {phase!r} is not a number"
        )
        return 0
    if number >= _WRITTEN:
        emit_noop(_EVENT, f"builder clear check: phase {phase} is 3 or above")
        return 0

    dispatch = _this_dispatch(home, session_id)
    if not dispatch.found:
        emit_noop(
            _EVENT,
            f"builder clear check: no builder dispatch row of this session in {protocol}'s journal",
        )
        return 0
    unread = ""
    if dispatch.unread:
        unread = (
            f"; {len(dispatch.unread)} ticket file(s) missing or unreadable, read as no work "
            f"ticket: {', '.join(dispatch.unread)}"
        )
    # 47's R5 with the user's P-d: a work-ticket claim arms the hold only beside a G2 or G3
    # row of the same dispatch, the proof that it wrote a file an owed gate now stops.
    owed = _owed(dispatch.gates) if dispatch.claimed and dispatch.gates else None
    if not dispatch.closed and owed is None:
        why = "this builder dispatch closed no work ticket done"
        if dispatch.claimed:
            why += ", and its work-ticket claim came with no G2 or G3 gate row"
        elif dispatch.gates:
            why += ", and it claimed no work ticket"
        emit_noop(_EVENT, f"builder clear check: {why}{unread}")
        return 0

    set_call = f'ivy_workflow_state(action="set", workflow="build", phase="3", protocol="{protocol}")'
    clear_call = f'ivy_workflow_state(action="clear", protocol="{protocol}", outcome="completed")'
    if owed is not None:
        incomplete = f"`[ivy-build] Phase 3 INCOMPLETE ({owed}).`"
        armed = (
            f"this builder dispatch claimed {len(dispatch.claimed)} work ticket(s) "
            f"({', '.join(dispatch.claimed)}) and wrote what a gate now owes a vote on ({owed}), "
            "so that gate stopped it in Phase 3"
        )
        if dispatch.closed:
            armed += f", after it closed {len(dispatch.closed)} work ticket(s) done"
        ending = (
            f"end on {incomplete} while a work ticket of the effort is open, or as "
            "scaffold-ops § Phase 4 says once none is (scaffold-ops § Phase 3, "
            '"When an owed gate stops this dispatch")'
        )
        summary = f"phase {phase} after an owed gate stopped it ({owed})"
    else:
        armed = (
            f"this builder dispatch closed {len(dispatch.closed)} work ticket(s) done "
            f"({', '.join(dispatch.closed)}), so it wrote and compiled its layers and finished "
            "Phase 3"
        )
        ending = "end on `[ivy-build] Phase 3 PASS.`"
        summary = f"phase {phase} after {len(dispatch.closed)} work ticket(s) closed done"
    reason = (
        f"[ivy-phase] Denied: {armed}, but the build flag still reads phase {phase}. "
        f"Record phase 3 first: {set_call}. Then make the clear again, {clear_call}, and "
        f"{ending}."
    )
    emit_hook_output(
        _EVENT,
        system_message=(
            f"[ivy-phase] denied the builder's completed clear of build in {protocol}: "
            f"{summary}{unread}"
        ),
        deny_reason=reason,
    )
    return 0


if __name__ == "__main__":
    run_hook_main(_EVENT, main)
