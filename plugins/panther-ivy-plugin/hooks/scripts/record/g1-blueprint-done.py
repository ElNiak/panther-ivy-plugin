#!/usr/bin/env python3
"""PostToolUse hook: record G1 as owed when a set ends the builder's blueprint phase.

Triggered for ``tool_name`` matching ``mcp__.*ivy_workflow_state``, and acts
only on an ``action="set"`` with ``workflow="build"`` and ``phase="2"`` that the
engine accepted: the write the builder makes on leaving its blueprint phase.
Every specialist writes ``"2"`` at some point, so the workflow is part of the
trigger. It appends ``gate_dispatched{gate: g1, trigger, artifact:
<home>/.panther-ivy/build-state.yaml}`` (plus ``methodology`` when the build
state has one), with this session's id on the envelope, so the orchestrator's
Phase 1.4 drains G1 through ``owed_gates`` exactly like g0b/g2/g3/g4/g5.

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
nothing. **Idempotent, with no time window:** while this session already has an
unpaired g1 in that journal, a repeat writes nothing and says so; a later g1
``gate_verdict`` re-arms it. The check is ``owed_gates`` itself with its window
switched off, so the writer and the drain cannot disagree about "unpaired".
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

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (  # noqa: E402
    emit_hook_output,
    emit_noop,
    read_stdin,
    run_hook_main,
    unwrap_tool_response,
)
from lib.hook_utils.rendered_result import structured_object  # noqa: E402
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
from lib.workflow_state.owed_gates import owed_gates  # noqa: E402

# The same helper every other gate writer uses: `methodology` is closed and is
# OMITTED when the build state has none (journal map ticket 15).
from posttooluse.gates.gate_handlers import with_methodology  # noqa: E402

_GATE = "g1"
# The pair the builder's skill writes on leaving its blueprint phase
# (skills/scaffold-ops/SKILL.md, "Step 5: Update state"). A phase value is the
# number of the last phase a specialist finished, and the builder's blueprint
# phase is its second. tests/test_g1_blueprint_done_hook.py holds the skill and
# these two constants together.
_WORKFLOW = "build"
_PHASE = "2"
_TRIGGER = "record/g1-blueprint-done.py"
_MARKER = "[G1 exploration gate]"


def _already_owed(session_id: str):
    """Build the ``skip_if`` precondition: does this session already owe G1?

    It sees the whole live journal -- the idempotency check has no window, in
    time or in rows -- and rotation keeps that near 200 rows, so it stays cheap
    under the lock.

    Args:
        session_id: The payload session; only its own unpaired g1 blocks.

    Returns:
        A predicate over journal entries, True when an unpaired g1 recorded by
        ``session_id`` is already there.
    """

    def check(entries: list[dict]) -> bool:
        owed = owed_gates(entries, window_hours=None, session_id=session_id)
        return any(record["gate"] == _GATE for record in owed)

    return check


def main() -> int:
    hook_input = read_stdin()
    tool_input = hook_input.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        tool_input = {}

    action = tool_input.get("action")
    if action != "set":
        emit_noop("PostToolUse", f"action={action!r}; G1 is recorded only on a set")
        return 0
    workflow = tool_input.get("workflow")
    phase = tool_input.get("phase")
    if (workflow, phase) != (_WORKFLOW, _PHASE):
        emit_noop(
            "PostToolUse",
            f"set to workflow={workflow!r}, phase={phase!r}; G1 is owed only when the "
            f"builder's blueprint phase ends (workflow={_WORKFLOW!r}, phase={_PHASE!r})",
        )
        return 0

    response = structured_object(
        unwrap_tool_response(hook_input.get("tool_response", ""))
    )
    if not isinstance(response, dict):
        # Fail closed: without the engine's result dict nothing shows the set
        # was accepted, and a record for a refused set would owe a gate on a
        # blueprint the engine never recorded as finished.
        emit_noop(
            "PostToolUse",
            "the set's response is not the engine's result dict; "
            "no accepted set to record G1 for",
        )
        return 0
    if response.get("success") is not True:
        why = str(response.get("message") or "no message")[:200]
        emit_noop("PostToolUse", f"the engine refused the set ({why}); G1 not recorded")
        return 0

    session_id = payload_session_id(hook_input)
    if session_id is None:
        emit_noop(
            "PostToolUse",
            "no session id in the payload; a g1 record with no owner would never "
            "drain (owed_gates fails closed), so none is written",
        )
        return 0

    protocol = str(tool_input.get("protocol") or "").strip()
    if not protocol:
        emit_noop(
            "PostToolUse", "the set named no protocol; G1 has no home to be recorded in"
        )
        return 0
    home = journal_destination(protocol, session_id)
    if home is None:
        emit_noop(
            "PostToolUse",
            f"protocol {protocol!r} names no home under protocol-testing/; G1 not recorded",
        )
        return 0

    artifact = str(_state_dir(home) / _BUILD_STATE_FILE)
    build_state = get_scaffold_state_safe(home) or {}
    appended = append_journal_event(
        home,
        event_type="gate_dispatched",
        payload=with_methodology(
            {"gate": _GATE, "trigger": _TRIGGER, "artifact": artifact},
            build_state.get("methodology"),
        ),
        workflow=_WORKFLOW,
        phase=_PHASE,
        session_id=session_id,
        skip_if=_already_owed(session_id),
    )
    if appended is None:
        emit_noop(
            "PostToolUse",
            f"G1 already owed to this session in {journal_path(home)} "
            "(an unpaired g1 gate_dispatched); not recorded twice",
        )
        return 0
    if not appended:
        emit_hook_output(
            "PostToolUse",
            system_message=(
                f"{_MARKER} gate_dispatched append REJECTED (see warning) for "
                f"protocol={protocol}; G1 is not owed"
            ),
        )
        return 0

    # The path is the ruled artifact whether or not the file is there yet; a
    # missing one is said, so a critic handed it is not the first to find out.
    missing = (
        ""
        if os.path.exists(artifact)
        else f"; its artifact {artifact} does not exist yet"
    )
    emit_hook_output(
        "PostToolUse",
        system_message=(
            f"{_MARKER} owed after the builder's blueprint phase on protocol={protocol}; "
            f"gate_dispatched appended to journal at {journal_path(home)}{missing}"
        ),
    )
    return 0


if __name__ == "__main__":
    run_hook_main("PostToolUse", main)
