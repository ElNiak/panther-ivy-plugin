#!/usr/bin/env python3
"""SessionStart hook: record the tickets this session holds in a ``.scratch/`` tracker (also PostToolUse on Write and Edit, where a claim line written without the session's id draws a notice).

The rule is ``lib/ticket_claim.py``'s, shared with the turn-boundary refresh in
``statusline/sync.py``. This hook adds the two moments that refresh cannot serve.

* **SessionStart**, every source. A resumed session shows the ticket it still holds without
  waiting for its first prompt. The startup wait clears the previous launch's server sections
  on the same event, in parallel; that clear leaves ``claim`` alone, so the two meet in either
  order.
* **PostToolUse** on ``Write`` and ``Edit``. A claim is written at the start of what is often
  one long turn, so a refresh at the turn's end alone would show it only after the work. The
  hook acts only when the call wrote a ticket of this session's tracker, and it decides that
  from the path's text before it reads anything, so an edit of any other file costs one
  ``[ivy-noop]``. A claim written through Bash is seen at the turn's end.

On that second event the hook also says when the edit itself wrote a ``Claimed:`` line that
lacks the session's id, to the user and to the model, while the line can still be fixed.

Everything runs behind the plugin option ``enable_ticket_claim``, off by default. A payload
naming no session reads and writes nothing, and with no Workspace root nothing is recorded, as
for every other statusline writer. Every exit emits one envelope.

NotebookEdit is left out of the PostToolUse matcher because it edits only a notebook's cells,
never a ticket file.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lib import ticket_claim  # noqa: E402
from lib.hook_utils import (  # noqa: E402
    emit_hook_output,
    emit_noop,
    read_stdin,
    run_hook_main,
)
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.workspace_root import launcher_workspace_root  # noqa: E402

_EVENTS = frozenset({"SessionStart", "PostToolUse"})

_NO_SESSION = "the hook input names no session — claim not refreshed"
_NO_WORKSPACE = "no panther_ivy workspace detected; claim not refreshed"


def _event_name(hook_input: dict) -> str | None:
    """The event this run serves, or ``None`` for one the hook is not registered on."""
    raw = str(hook_input.get("hook_event_name", "")).strip()
    return raw if raw in _EVENTS else None


def _guard_event() -> str:
    """Event for the outcome record and the crash guard: the payload's, else SessionStart.

    The script is registered on two events and tells them apart from the payload, so it cannot
    name its event at import time. ``run_hook_main`` calls this once, after it has stashed stdin.
    """
    return _event_name(read_stdin()) or "SessionStart"


def _has_workspace_root() -> bool:
    """Whether a Workspace root resolves, by the test the turn-boundary refresh makes."""
    workspace_root = launcher_workspace_root()
    return bool(workspace_root) and (Path(workspace_root) / "protocol-testing").is_dir()


def _at_session_start(hook_input: dict) -> None:
    """Read the claim at the start of a launch, and say what was recorded.

    Args:
        hook_input: The parsed hook payload.
    """
    session_id = payload_session_id(hook_input)
    if session_id is None:
        emit_noop("SessionStart", _NO_SESSION)
        return
    if not _has_workspace_root():
        emit_noop("SessionStart", _NO_WORKSPACE)
        return
    refresh = ticket_claim.refresh_claim(session_id, ticket_claim.payload_cwd(hook_input))
    if refresh.spoke:
        emit_hook_output("SessionStart", system_message=f"[ivy-statusline] {refresh.clause}")
    else:
        emit_noop("SessionStart", refresh.clause)


def _after_a_write(hook_input: dict) -> None:
    """Refresh the claim after a Write or an Edit of a ticket, and emit the notice if one is due.

    The tests run cheapest first: the path's text, the payload's session, the option, the
    Workspace root, and only then the tracker walk and the scan.

    Args:
        hook_input: The parsed hook payload.
    """
    tool_input = hook_input.get("tool_input")
    file_path = tool_input.get("file_path") if isinstance(tool_input, dict) else None
    if not isinstance(file_path, str) or not ticket_claim.looks_like_a_ticket_path(file_path):
        emit_noop("PostToolUse", "not a ticket file")
        return
    session_id = payload_session_id(hook_input)
    if session_id is None:
        emit_noop("PostToolUse", _NO_SESSION)
        return
    if not ticket_claim.claim_enabled():
        emit_noop("PostToolUse", ticket_claim.OFF_CLAUSE)
        return
    if not _has_workspace_root():
        emit_noop("PostToolUse", _NO_WORKSPACE)
        return
    tracker_root = ticket_claim.find_tracker_root(ticket_claim.payload_cwd(hook_input))
    if tracker_root is None or ticket_claim.ticket_of(file_path, tracker_root) is None:
        emit_noop(
            "PostToolUse",
            f"{Path(file_path).name} is not a ticket of this session's tracker; "
            "claim not refreshed",
        )
        return
    refresh = ticket_claim.refresh_claim_at(session_id, tracker_root)
    notice = ticket_claim.claim_line_notice(hook_input, file_path, tracker_root, session_id)
    if notice is not None:
        emit_hook_output(
            "PostToolUse",
            system_message=f"[ivy-statusline] {notice.user}; {refresh.clause}",
            additional_context=notice.model,
        )
    elif refresh.spoke:
        emit_hook_output("PostToolUse", system_message=f"[ivy-statusline] {refresh.clause}")
    else:
        emit_noop("PostToolUse", refresh.clause)


def main() -> None:
    hook_input = read_stdin()
    event_name = _event_name(hook_input)
    if event_name == "SessionStart":
        _at_session_start(hook_input)
    elif event_name == "PostToolUse":
        _after_a_write(hook_input)
    else:
        raw = hook_input.get("hook_event_name", "")
        emit_noop("SessionStart", f"unrecognized hook_event_name {raw!r}; claim not refreshed")


if __name__ == "__main__":
    run_hook_main(_guard_event, main)
