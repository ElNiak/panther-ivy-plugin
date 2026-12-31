#!/usr/bin/env python3
"""PreToolUse: deny a main-thread ivy-tools call or ``.ivy`` write until the orchestrator is loaded.

The backstop of the entry promise (Workflow Navigation Landing 34, from 33's R3 and R4). Registered
on ``mcp__plugin_panther-ivy-plugin_ivy-tools__.*`` and on ``Write|Edit``. It reads the side-state
slot ``ORCHESTRATOR_ENTERED`` (written by ``record/skill-invocation.py`` when the main thread loads
``panther-ivy-plugin:ivy``) and denies, with a reason naming ``Skill(skill="panther-ivy-plugin:ivy")``,
until it is set.

It passes, and says why on an ``[ivy-noop]`` line:

  * **a subagent's call** (the payload carries an ``agent_id``): specialists never load the
    orchestrator, and the promise is the session's;
  * **a ``Write`` or ``Edit`` of a file that is not ``.ivy``**;
  * **a typed scope command's turn** (``SCOPE_COMMAND_TURN``, recorded by
    ``prompt/orchestrator-entry.py``): a scope command the user typed is not an entry (R6);
  * **a loaded session**.

A payload naming no session is not judged: the call passes and the line says so, as every hook
here does. 34's backstop turns a miss into a late load; the prompt line is the half read before
the first move.

**The classification backstop** (Workflow Navigation Landing 39, 37's R2). Once the orchestrator
is loaded, a prose turn (the slot ``CLASSIFICATION_OWED``, recorded by
``prompt/orchestrator-entry.py``) writes its classification row before any other ivy-tools call or
``.ivy`` write: until ``record/typed-twin.py`` sees the row land, every other such call is denied
with ``CLASSIFICATION_DENY_REASON`` (39's P1), which names the append. The append itself passes,
and so does every call in plan mode (read from the payload at each call, so a turn that leaves
plan mode meets the backstop at its next call). A ``.ivy`` write passes too while this session
certainly has no ivy-tools server running, since only that server can write the row.
``record/agent-dispatch.py`` holds a plugin agent's dispatch the same way. Both denies start
``[ivy-entry] Denied:``, which is how a route probe's judge skips a held call rather than ending
its window there (37's R8).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import emit_hook_output, emit_noop, read_stdin, run_hook_main  # noqa: E402
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.orchestrator_entry import (  # noqa: E402
    CLASSIFICATION_DENY_REASON,
    DENY_REASON,
    IVY_TOOLS_PREFIX,
    classification_pass,
    ivy_edit_path,
)
from lib.side_state import (  # noqa: E402
    CLASSIFICATION_OWED,
    ORCHESTRATOR_ENTERED,
    SCOPE_COMMAND_TURN,
    side_state,
)

_EVENT = "PreToolUse"


def main() -> None:
    data = read_stdin()
    tool = data.get("tool_name") or "unknown tool"
    if tool in ("Write", "Edit"):
        path = ivy_edit_path(data.get("tool_input"))
        if path is None:
            emit_noop(_EVENT, f"{tool}: not a .ivy edit")
            return
        subject = os.path.basename(path)
    else:
        subject = tool[len(IVY_TOOLS_PREFIX):] if tool.startswith(IVY_TOOLS_PREFIX) else tool

    if "agent_id" in data:
        emit_noop(_EVENT, f"{subject}: a subagent's call; the entry backstop judges the main thread only")
        return
    if payload_session_id(data) is None:
        emit_hook_output(
            _EVENT, system_message="[ivy-entry] entry not judged (the hook input names no session)"
        )
        return
    store = side_state(data)
    if store.read(SCOPE_COMMAND_TURN):
        emit_noop(_EVENT, f"{subject}: a typed scope command's turn; the backstop is lifted")
        return
    if not store.read(ORCHESTRATOR_ENTERED):
        emit_hook_output(
            _EVENT,
            system_message=f"[ivy-entry] denied {subject}: orchestrator not loaded",
            deny_reason=DENY_REASON,
        )
        return
    passes = classification_pass(tool, data, store.read(CLASSIFICATION_OWED) is not None)
    if passes is not None:
        emit_noop(_EVENT, f"{subject}: orchestrator loaded this session; {passes}")
        return
    emit_hook_output(
        _EVENT,
        system_message=(
            f"[ivy-entry] denied {subject}: this prose turn's classification row is not written yet"
        ),
        deny_reason=CLASSIFICATION_DENY_REASON,
    )


if __name__ == "__main__":
    run_hook_main(_EVENT, main)
