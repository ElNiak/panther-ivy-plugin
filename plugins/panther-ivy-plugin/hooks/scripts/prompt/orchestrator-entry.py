#!/usr/bin/env python3
"""UserPromptSubmit: ask for the orchestrator before a session's first move on Ivy.

The prompt line of the entry promise (Workflow Navigation Landing 34, from 33's R3): at each
prompt, while this session has not loaded ``panther-ivy-plugin:ivy`` (the side-state slot
``ORCHESTRATOR_ENTERED``, which ``record/skill-invocation.py`` writes), one line reaches the model
as ``additionalContext``, before its first move. It is the half that can put the typed twin first:
the backstop (``pretooluse/orchestrator-entry.py``) only turns a miss into a late load, and never
sees a ``ToolSearch`` for an ivy-tools schema, which was route-probe row 1's first move.

Each prompt is one of:

  * **a typed scope command** (``/set-workspace`` or ``/clear-workspace``, either spelling): not an
    entry (33's R6). No line, and the turn is recorded in ``SCOPE_COMMAND_TURN``, which lifts the
    backstop until the next prompt that is no delivered notice (below). Read from the typed text
    here, never at UserPromptExpansion: the two events fire in no fixed order.
  * **a typed ``/ivy``**: the command loads the orchestrator itself, so no line.
  * **anything else**: the scope-command turn, if one was recorded, ends; then the line, unless the
    orchestrator is loaded. A typed ``/nct-iut-test`` is such a prompt (34's P5: no lift).

**The plugin-command turn** (Workflow Navigation Landing 36, 35's R8): a prompt the user opened
by typing another of the plugin's commands (``/nct-iut-test``, either spelling) is recorded in
``PLUGIN_COMMAND_TURN``, so ``record/skill-invocation.py`` sends no twin line when that command
loads the orchestrator; every other prompt but a delivered notice ends a turn recorded
before it. The slot lifts no backstop.

**The classification-owed turn** (Workflow Navigation Landing 39, 37's R2): a prose prompt, any
prompt that is not a typed ``/ivy``, scope command or plugin command, is recorded in
``CLASSIFICATION_OWED``, so the backstop holds that turn's other ivy-tools calls, ``.ivy`` writes
and plugin agent dispatches until ``record/typed-twin.py`` sees its classification row land; a
typed prompt ends a turn recorded before it, and owes none.

**A delivered notice** (a background task that ended, an agent's work handed back, another session
that went idle or will send no idle signal, a message to another session that was held, denied or
dropped) fires this event too, often in the middle of a turn. It opens no turn and ends none: the
three slots above stay as they are, and only the entry line is judged.

A payload naming no session gets no line and says so. The hook never blocks.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import emit_hook_output, emit_noop, read_stdin, run_hook_main  # noqa: E402
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.orchestrator_entry import ENTRY_LINE, is_delivered_notice, typed_command  # noqa: E402
from lib.side_state import (  # noqa: E402
    CLASSIFICATION_OWED,
    DELETE,
    ORCHESTRATOR_ENTERED,
    PLUGIN_COMMAND_TURN,
    SCOPE_COMMAND_TURN,
    SideState,
    Slot,
    side_state,
)

_EVENT = "UserPromptSubmit"
_LOADED = "orchestrator loaded this session; no entry line"


def _end_turn(store: SideState, slot: Slot, label: str, slot_name: str) -> str:
    """End a typed command's turn, if one is recorded, and say so, as a line's clause.

    Args:
        store: The side-state handle of the payload's session.
        slot: ``SCOPE_COMMAND_TURN``, ``PLUGIN_COMMAND_TURN`` or ``CLASSIFICATION_OWED``.
        label: The turn's name on the line: ``scope-command``, ``plugin-command`` or
            ``classification-owed``.
        slot_name: The slot's name on the line.

    Returns:
        "" when no such turn was recorded, else the clause naming the slot.
    """
    if store.read(slot) is None:
        return ""
    end_clause = (
        f"; cleared the {label} turn (was: set) from side-state slot {slot_name}"
        if store.update(slot, lambda _previous: DELETE).applied
        else f"; {label} turn not cleared (side-state write failed)"
    )
    return end_clause


def _record_command_turn(store: SideState, shown: str) -> str:
    """Record a typed plugin command's turn and say so, as a line's clause.

    Args:
        store: The side-state handle of the payload's session.
        shown: The command as typed, without its prefix (``/nct-iut-test``).

    Returns:
        The clause naming the slot, or saying the write failed.
    """
    command_clause = (
        f"; recorded 1 plugin-command turn ({shown}) to side-state slot PLUGIN_COMMAND_TURN"
        if store.touch(PLUGIN_COMMAND_TURN).applied
        else f"; plugin-command turn ({shown}) not recorded (side-state write failed)"
    )
    return command_clause


def _record_owed(store: SideState) -> str:
    """Record that this prose turn owes its classification row, and say so, as a line's clause.

    Args:
        store: The side-state handle of the payload's session.

    Returns:
        The clause naming the slot, or saying the write failed.
    """
    return (
        "; recorded 1 classification-owed turn to side-state slot CLASSIFICATION_OWED"
        if store.touch(CLASSIFICATION_OWED).applied
        else "; classification-owed turn not recorded (side-state write failed)"
    )


def _judge_entry(store: SideState, clauses: str) -> None:
    """Send the entry line, unless this session has loaded the orchestrator.

    Args:
        store: The side-state handle of the payload's session.
        clauses: What this run wrote to the turn slots, as a line's clauses, or "".
    """
    if store.read(ORCHESTRATOR_ENTERED):
        _say(_LOADED, clauses)
        return
    emit_hook_output(
        _EVENT,
        system_message=f"[ivy-entry] orchestrator not loaded: entry line sent{clauses}",
        additional_context=ENTRY_LINE,
    )


def _say(reason: str, clauses: str) -> None:
    """Say why no entry line is sent; a run that wrote a slot says so under the hook's own marker.

    Args:
        reason: Why the model gets no line.
        clauses: What this run wrote to the turn slots, as a line's clauses, or "".
    """
    if clauses:
        emit_hook_output(_EVENT, system_message=f"[ivy-entry] {reason}{clauses}")
    else:
        emit_noop(_EVENT, reason)


def main() -> None:
    data = read_stdin()
    if payload_session_id(data) is None:
        emit_noop(_EVENT, "the hook input names no session — no entry line judged")
        return
    store = side_state(data)
    if is_delivered_notice(data.get("prompt")):
        _judge_entry(store, "")
        return
    typed = typed_command(data.get("prompt"))
    # Every prompt ends the plugin-command turn before it, unless it opens a new one (36's R8).
    command_clause = (
        _record_command_turn(store, typed[1])
        if typed is not None and typed[0] == "command"
        else _end_turn(store, PLUGIN_COMMAND_TURN, "plugin-command", "PLUGIN_COMMAND_TURN")
    )
    # A prose prompt owes its classification row; a typed one owes none and ends the last (39).
    command_clause += (
        _record_owed(store)
        if typed is None
        else _end_turn(store, CLASSIFICATION_OWED, "classification-owed", "CLASSIFICATION_OWED")
    )

    if typed is not None and typed[0] == "scope":
        scope_line = (
            f"[ivy-entry] typed {typed[1]}: a scope command, not an entry; recorded 1"
            " scope-command turn to side-state slot SCOPE_COMMAND_TURN"
            if store.touch(SCOPE_COMMAND_TURN).applied
            else f"[ivy-entry] typed {typed[1]}: a scope command, not an entry;"
            " scope-command turn not recorded (side-state write failed)"
        )
        emit_hook_output(_EVENT, system_message=f"{scope_line}{command_clause}")
        return

    clauses = _end_turn(store, SCOPE_COMMAND_TURN, "scope-command", "SCOPE_COMMAND_TURN") + command_clause
    if typed is not None and typed[0] == "ivy":
        _say("typed /ivy: the command loads the orchestrator; no entry line", clauses)
    else:
        _judge_entry(store, clauses)


if __name__ == "__main__":
    run_hook_main(_EVENT, main)
