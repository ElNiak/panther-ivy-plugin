#!/usr/bin/env python3
"""PostToolUse: show the typed twin of a prose turn's classification row.

Workflow Navigation Landing 39, from 37's R1, R3 and R4 and 39's plan-time rulings P3 to P5. On
15's second round the model journalled the right twin in its classification row and never printed
it, with every text lever in context, so the twin moved out of the model's text: every prose turn
that uses an ivy tool writes its row first (the backstop in ``pretooluse/orchestrator-entry.py``
and ``record/agent-dispatch.py`` holds every other call until it does), and this hook shows the
twin from that row.

Registered on PostToolUse ``mcp__.*ivy_workflow_state`` (P3: its own script, so its own outcome
rows and line). On an ``append_journal`` of a ``progress`` row of ``kind`` ``classification``
that the engine accepted (the reply header's ``**Success**: true``), it ends the turn's
``CLASSIFICATION_OWED`` slot, which ``prompt/orchestrator-entry.py`` recorded at the prose prompt,
and then:

  * **the turn's first row on a specialist route** (``build``, ``refine``, ``review``,
    ``experiment``, ``triage``), whether or not two typed forms were offered first (P4): the line
    ``[ivy-twin] → /ivy <intent> <protocol>   (say "no" to change it)`` (R4), as ``systemMessage``
    alone. A hook's user line never reaches the model, which already holds the route it wrote.
    A twin that names no protocol takes this session's selected workspace, and goes without when
    none is selected (P5); the row stays as the model wrote it;
  * **a route with no typed form** (``knowledge``, ``workspace``, …): an ``[ivy-entry]`` line that
    says the row was written and the slot cleared, with no ``[ivy-twin]`` line.

A row written in a turn that owed none (a typed turn's correction, or a turn's second row), a
refused append, any other call and a payload naming no session are ``[ivy-noop]`` lines naming
why; a refused append leaves the row owed. The hook never blocks.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (  # noqa: E402
    emit_hook_output,
    emit_noop,
    read_stdin,
    run_hook_main,
    session_selection,
    unwrap_tool_response,
)
from lib.hook_utils.rendered_result import reply_header  # noqa: E402
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.orchestrator_entry import classification_state, twin_line  # noqa: E402
from lib.side_state import CLASSIFICATION_OWED, DELETE, side_state  # noqa: E402

_EVENT = "PostToolUse"


def main() -> None:
    data = read_stdin()
    tool_input = data.get("tool_input") or {}
    state = classification_state(tool_input)
    if state is None:
        action = tool_input.get("action") if isinstance(tool_input, dict) else None
        emit_noop(_EVENT, f"action={action!r}: not a classification row; no typed twin")
        return
    route = str(state.get("route") or "").strip() or "unnamed"

    response = reply_header(unwrap_tool_response(data.get("tool_response", "")))
    if not isinstance(response, dict) or response.get("success") is not True:
        why = (
            str(response.get("message") or "no message")[:200]
            if isinstance(response, dict)
            else "the reply opens with no header"
        )
        emit_noop(
            _EVENT,
            f"the engine did not accept the classification row ({why}); no typed twin, and the "
            "turn's row is still owed",
        )
        return

    if payload_session_id(data) is None:
        emit_noop(_EVENT, "the hook input names no session — no typed twin judged")
        return
    store = side_state(data)
    if store.read(CLASSIFICATION_OWED) is None:
        emit_noop(
            _EVENT,
            f"classification row (route {route}) written in a turn that owed none (a typed turn's "
            "correction, or the turn's second row); no typed twin",
        )
        return
    cleared = store.update(CLASSIFICATION_OWED, lambda _previous: DELETE).applied
    clear_clause = (
        "cleared the classification-owed turn (was: set) from side-state slot CLASSIFICATION_OWED"
        if cleared
        else "classification-owed turn not cleared (side-state write failed)"
    )

    line = twin_line(state, session_selection(data).group)
    if line is None:
        emit_hook_output(
            _EVENT,
            system_message=(
                f"[ivy-entry] classification row written (route {route}): no typed twin; {clear_clause}"
            ),
        )
        return
    # R4's line alone: the twin is the banner of the state this turn reached. Only a failed
    # clear, which leaves the backstop holding the turn, adds a clause.
    emit_hook_output(_EVENT, system_message=line if cleared else f"{line}; {clear_clause}")


if __name__ == "__main__":
    run_hook_main(_EVENT, main)
