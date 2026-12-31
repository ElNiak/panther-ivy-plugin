#!/usr/bin/env python3
"""SessionStart: at a compaction, clear the orchestrator's recorded entry.

The entry promise's re-fire clause (Workflow Navigation Landing 34): a session loads the
orchestrator once, at entry, and again when the SessionStart primer re-fires after a context loss.
After a compaction the orchestrator's body is gone from context, so this hook deletes the side-state
slot ``ORCHESTRATOR_ENTERED`` (written by ``record/skill-invocation.py``); the prompt line
(``prompt/orchestrator-entry.py``) and the backstop (``pretooluse/orchestrator-entry.py``) then
ask for the orchestrator again.

Only ``source: compact`` clears, and every other source is announced, so a skip is never silence:

  * ``clear`` starts a new session, whose slots are its own and empty;
  * ``resume`` restores the transcript, the orchestrator's body included, so the entry stands;
  * ``startup``, ``fork`` and any source Claude Code adds later keep it too.

A payload naming no session clears nothing and says so. The hook never blocks.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import emit_hook_output, emit_noop, read_stdin, run_hook_main  # noqa: E402
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.side_state import DELETE, ORCHESTRATOR_ENTERED, side_state  # noqa: E402

_EVENT = "SessionStart"


def main() -> None:
    data = read_stdin()
    source = data.get("source")
    if source != "compact":
        emit_noop(
            _EVENT,
            f"source {source or 'not given'}: the orchestrator's entry stands (only a compaction clears it)",
        )
        return
    if payload_session_id(data) is None:
        emit_noop(_EVENT, "the hook input names no session — orchestrator entry not cleared")
        return
    store = side_state(data)
    if store.read(ORCHESTRATOR_ENTERED) is None:
        emit_noop(_EVENT, "compaction: no orchestrator entry to clear")
        return
    entry_line = (
        "[ivy-entry] compaction: cleared the orchestrator entry (was: recorded) from side-state"
        " slot ORCHESTRATOR_ENTERED"
        if store.update(ORCHESTRATOR_ENTERED, lambda _previous: DELETE).applied
        else "[ivy-entry] compaction: orchestrator entry not cleared (side-state write failed)"
    )
    emit_hook_output(_EVENT, system_message=entry_line)


if __name__ == "__main__":
    run_hook_main(_EVENT, main)
