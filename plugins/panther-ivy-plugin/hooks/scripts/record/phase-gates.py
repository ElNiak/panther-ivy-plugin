#!/usr/bin/env python3
"""PostToolUse hook: record the gate a phase write makes owed.

Triggered for ``tool_name`` matching ``mcp__.*ivy_workflow_state``, and acts
only on an ``action="set"`` whose workflow and phase stand in
:data:`PHASE_GATES`: the builder's ``"2"``, which ends its blueprint, owes G1,
triage's ``"2"``, which ends its diagnosis, owes G7, and triage's ``"3"``,
which ends its repair, owes G8. Every specialist writes the same numerals, so
the workflow is part of the trigger. It appends ``gate_dispatched{gate,
trigger, artifact}`` (plus ``methodology`` when the build state has one), with
this session's id on the envelope, so the orchestrator's Phase 1.4 drains the
gate through ``owed_gates`` like the ones a tool result makes owed. G1's
``artifact`` is ``<home>/.panther-ivy/build-state.yaml``; a phase write names
no component, so G7's and G8's is None and triage's reply names it.

Why a hook (hook-review ticket 33, landing ticket 15's rulings 1 and 2): from
2026-09-11 the orchestrator was told to append G1's record itself, and in 16
blueprint-done sets across the live journals it never once did -- every gate
with a hook writer has records, and both gates whose writer was an instruction
had none. One writer per gate: that instruction is deleted, and this hook is
the writer.

**Home.** ``journal_destination(tool_input.protocol, payload session)`` -- the
protocol the ``set`` named, never the workspace's ``active_group`` and never a
path (journal map ticket 06). **Success.** Read off the tool response the way
``record/journal-stamp.py`` reads it; the engine's refusal is
``{"success": false, "message": ...}`` and writes no flag, so it records
nothing. **A call that failed** (``--event PostToolUseFailure``) records G7 alone: triage
writes its diagnosis while the tool server may be down, and the diagnosis is
due its review all the same. A blueprint's write is made again, and a repair
after which the call still fails did not take. A call the user interrupted
records nothing.

**Idempotent.** While this session already owes the gate in that journal, a
repeat writes nothing and says so; a later ``gate_verdict`` re-arms it. The
check is ``owed_gates`` itself, so the writer and the drain cannot disagree
about "unpaired". G1's check has no time window. That of G7 and G8 keeps the
drain's: past it the drain no longer reads the old row, and the new diagnosis
or repair needs its own.
**The check and the append are one critical section** (hook-review ticket 44):
the check runs as ``append_journal_event``'s ``skip_if``, under the journal
lock, because two parallel ``set`` calls in one message fire this hook twice
and a check made before the append let both find nothing and both write.

A separate script rather than a branch in ``record/workflow-session.py`` or
``render/project-md.py``, which share the matcher: hooks on one event run in
parallel, and one hook per effect is what lets the outcome record say which
one ran (``.claude/rules/postuse-hook-ordering.md``). Never fails the tool
call; every exit path emits a line.
"""

from __future__ import annotations

import argparse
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
    unwrap_tool_response,
)
from lib.hook_utils.rendered_result import reply_header  # noqa: E402
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.workflow_state import (  # noqa: E402
    append_journal_event,
    get_scaffold_state_safe,
    journal_destination,
    journal_path,
)

# The build state's filename lives in one place, pinned to the engine's by
# tests/test_build_state_filename_parity.py; scaffold.py imports it the same way.
from lib.workflow_state.context import _BUILD_STATE_FILE, _state_dir  # noqa: E402
from lib.workflow_state.owed_gates import OWED_WINDOW_HOURS, owed_gates  # noqa: E402

# The same helper every other gate writer uses: `methodology` is closed and is
# OMITTED when the build state has none (journal map ticket 15).
from posttooluse.gates.gate_handlers import with_methodology  # noqa: E402

_EVENTS = ("PostToolUse", "PostToolUseFailure")
_TRIGGER = "record/phase-gates.py"


class PhaseGate(NamedTuple):
    """The gate one phase write makes owed.

    Attributes:
        gate: The gate's id.
        marker: The prefix of the hook's line.
        ends: What the write ends, in words.
        window_hours: How long an unpaired record of the gate stops another, or None
            for as long as it is unpaired.
        on_failure: Whether a call that failed makes the gate owed too.
    """

    gate: str
    marker: str
    ends: str
    window_hours: int | None
    on_failure: bool


#: The gate each ``(workflow, phase)`` write owes. A phase value is the number of the
#: last phase a specialist finished: the builder's second is its blueprint
#: (skills/scaffold-ops/SKILL.md, "Step 5: Update state"), triage's second its
#: diagnosis and its third its repair. tests/test_phase_gates_hook.py holds the skills
#: and this table together.
PHASE_GATES = {
    ("build", "2"): PhaseGate(
        "g1", "[G1 exploration gate]", "the builder's blueprint phase", None, False
    ),
    ("triage", "2"): PhaseGate(
        "g7", "[G7 diagnosis gate]", "triage's diagnosis", OWED_WINDOW_HOURS, True
    ),
    ("triage", "3"): PhaseGate(
        "g8", "[G8 repair gate]", "triage's repair", OWED_WINDOW_HOURS, False
    ),
}


def _already_owed(owes: PhaseGate, session_id: str):
    """Build the ``skip_if`` precondition: does this session already owe the gate?

    It sees the whole live journal, which rotation keeps near 200 rows, so it stays
    cheap under the lock.

    Args:
        owes: The gate the write makes owed.
        session_id: The payload session; only its own unpaired record blocks.

    Returns:
        A predicate over journal entries, True when an unpaired record of the gate by
        ``session_id`` is already there.
    """

    def check(entries: list[dict]) -> bool:
        return bool(
            owed_gates(
                entries,
                window_hours=owes.window_hours,
                session_id=session_id,
                gates=frozenset({owes.gate}),
            )
        )

    return check


def _why_not_accepted(hook_input: dict, event: str, owes: PhaseGate) -> str | None:
    """Why this call makes no gate owed, or None when it does."""
    label = owes.gate.upper()
    if event == "PostToolUseFailure":
        if hook_input.get("is_interrupt"):
            return f"the user interrupted the set; {label} not recorded"
        return None if owes.on_failure else f"the set failed; {label} not recorded"
    response = reply_header(unwrap_tool_response(hook_input.get("tool_response", "")))
    if not isinstance(response, dict):
        # Fail closed: without the engine's reply header nothing shows the set
        # was accepted, and a record for a refused set would owe a gate on a
        # phase the engine never recorded as finished.
        return (
            "the set's response opens with no reply header; "
            f"no accepted set to record {label} for"
        )
    if response.get("success") is not True:
        why = str(response.get("message") or "no message")[:200]
        return f"the engine refused the set ({why}); {label} not recorded"
    return None


def main() -> int:
    """Record the gate this phase write makes owed, or say why it makes none.

    Returns:
        0 on every path.
    """
    parser = argparse.ArgumentParser()
    parser.add_argument("--event", default="PostToolUse", choices=_EVENTS)
    event = parser.parse_args().event
    hook_input = read_stdin()
    tool_input = hook_input.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        tool_input = {}

    action = tool_input.get("action")
    if action != "set":
        emit_noop(event, f"action={action!r}; a phase's gate is recorded only on a set")
        return 0
    workflow = tool_input.get("workflow")
    phase = tool_input.get("phase")
    owes = (
        PHASE_GATES.get((workflow, phase))
        if isinstance(workflow, str) and isinstance(phase, str)
        else None
    )
    if owes is None:
        emit_noop(
            event, f"set to workflow={workflow!r}, phase={phase!r} makes no gate owed"
        )
        return 0
    label = owes.gate.upper()

    why = _why_not_accepted(hook_input, event, owes)
    if why is not None:
        emit_noop(event, why)
        return 0

    session_id = payload_session_id(hook_input)
    if session_id is None:
        emit_noop(
            event,
            f"no session id in the payload; a {owes.gate} record with no owner would "
            "never drain (owed_gates fails closed), so none is written",
        )
        return 0

    protocol = str(tool_input.get("protocol") or "").strip()
    if not protocol:
        emit_noop(
            event, f"the set named no protocol; {label} has no home to be recorded in"
        )
        return 0
    home = journal_destination(protocol, session_id)
    if home is None:
        emit_noop(
            event,
            f"protocol {protocol!r} names no home under protocol-testing/; "
            f"{label} not recorded",
        )
        return 0

    artifact = (
        str(_state_dir(home) / _BUILD_STATE_FILE) if owes.gate == "g1" else None
    )
    build_state = get_scaffold_state_safe(home) or {}
    appended = append_journal_event(
        home,
        event_type="gate_dispatched",
        payload=with_methodology(
            {"gate": owes.gate, "trigger": _TRIGGER, "artifact": artifact},
            build_state.get("methodology"),
        ),
        workflow=workflow,
        phase=phase,
        session_id=session_id,
        skip_if=_already_owed(owes, session_id),
    )
    if appended is None:
        emit_noop(
            event,
            f"{label} already owed to this session in {journal_path(home)} "
            f"(an unpaired {owes.gate} gate_dispatched); not recorded twice",
        )
        return 0
    if not appended:
        emit_hook_output(
            event,
            system_message=(
                f"{owes.marker} gate_dispatched append REJECTED (see warning) for "
                f"protocol={protocol}; {label} is not owed"
            ),
        )
        return 0

    # The path is the ruled artifact whether or not the file is there yet; a
    # missing one is said, so a critic handed it is not the first to find out.
    missing = (
        f"; its artifact {artifact} does not exist yet"
        if artifact is not None and not os.path.exists(artifact)
        else ""
    )
    failed = ", though the write itself failed" if event == "PostToolUseFailure" else ""
    emit_hook_output(
        event,
        system_message=(
            f"{owes.marker} owed after {owes.ends} on protocol={protocol}{failed}; "
            f"gate_dispatched appended to journal at {journal_path(home)}{missing}"
        ),
    )
    return 0


def _event_from_argv() -> str:
    """The registered event for the crash guard, resolved before argparse runs."""
    return next((arg for arg in sys.argv[1:] if arg in _EVENTS), "PostToolUse")


if __name__ == "__main__":
    run_hook_main(_event_from_argv, main)
