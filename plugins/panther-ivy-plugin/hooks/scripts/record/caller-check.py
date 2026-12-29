#!/usr/bin/env python3
"""The caller check: refuse a session's act on a ticket another session has claimed.

PreToolUse on ``ivy_workflow_state``. The engine cannot name the session that
calls it: it pins one session id when it starts and is never handed the
caller's. So the record action writes a claim's holder null, the stamping
PostToolUse hook fills it in, and refusing an act on another session's claim
falls to this hook, which sees the caller's session id in its payload.

**What it denies.** A ``release``, ``close``, ``note`` or ``amend_ticket`` act
on a ticket whose claim names a session other than the payload's. Only the user
may release another session's claim, by a question; the model then writes that
release with ``by: "user"`` and the question record's id.

**What it passes**, each on purpose:

* every other tool, action and act. A second claim and a claim of a blocked
  ticket are the engine's refusals, and a deferral is the user's act only;
* an act made for the user (``by: "user"``): it cites the user's answer, and
  the engine refuses one that cites none;
* a ticket no one has claimed: any session may act on it;
* a claim whose holder is null, not yet stamped. An unknown holder is not
  another session;
* the holder's own act;
* anything this hook cannot read: no session id in the payload, a ``state``
  that is not a JSON object, no ``protocol`` or one naming no home, a ticket
  id of the wrong form, a ticket file missing or unreadable. The engine then
  judges the call itself, and a check that cannot read its input refuses
  nothing.

The home is resolved from the call's own ``protocol``, as the engine resolves
it for a write; never from the session's flag or the workspace setting.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (  # noqa: E402
    emit_hook_output,
    emit_noop,
    read_stdin,
    run_hook_main,
)
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.workflow_state import (  # noqa: E402
    RECORD_ID_RE,
    RECORD_KINDS,
    STATE_DIR_NAME,
    journal_destination,
)
from lib.workflow_state.schema import UNREADABLE_YAML, leads_nowhere  # noqa: E402

_EVENT = "PreToolUse"
_TOOL_SUFFIX = "ivy_workflow_state"
#: The acts only a ticket's holder, or the user, may make.
_HOLDER_ACTS = frozenset({"release", "close", "note", "amend_ticket"})


def _fields(state: object) -> dict | None:
    """The act's fields, given as a dict or a JSON object string, else None."""
    if isinstance(state, str):
        try:
            state = json.loads(state) if state.strip() else {}
        except json.JSONDecodeError:
            return None
    return state if isinstance(state, dict) else None


def _holder(protocol: object, ticket_id: object) -> tuple[str | None, str]:
    """The session holding a ticket's claim, and why none was found.

    Returns:
        ``(session_id, "")`` when the ticket's claim names a session;
        ``(None, reason)`` otherwise, the reason saying what was missing.
    """
    if not isinstance(protocol, str) or not protocol:
        return None, "the call names no protocol"
    prefix, directory = RECORD_KINDS["ticket"]
    if not (
        isinstance(ticket_id, str)
        and RECORD_ID_RE.fullmatch(ticket_id)
        and ticket_id.startswith(prefix)
    ):
        return None, f"{ticket_id!r} is not a ticket id"
    home = journal_destination(protocol=protocol)
    if home is None:
        return None, f"protocol {protocol!r} names no home"
    path = Path(home) / STATE_DIR_NAME / directory / f"{ticket_id}.yaml"
    try:
        ticket = yaml.safe_load(path.read_text(encoding="utf-8"))
    except UNREADABLE_YAML as exc:
        # As ``record_writer.read_record`` reads it: a ticket behind a link that leads
        # nowhere cannot be read; it is not missing.
        if isinstance(exc, FileNotFoundError) and not any(
            leads_nowhere(p) for p in (path.parent.parent, path.parent, path)
        ):
            return None, f"no ticket {ticket_id} in {protocol}"
        return None, f"ticket {ticket_id} is unreadable: {type(exc).__name__}: {exc}"
    if not isinstance(ticket, dict):
        return None, f"ticket {ticket_id} is unreadable: not a mapping"
    claim = ticket.get("claim")
    if not isinstance(claim, dict):
        return None, f"ticket {ticket_id} is not claimed"
    holder = claim.get("session_id")
    if not isinstance(holder, str) or not holder.strip():
        return None, f"ticket {ticket_id}'s claim names no session yet"
    return holder.strip(), ""


def main() -> int:
    data = read_stdin()
    tool_input = data.get("tool_input") or {}
    if not str(data.get("tool_name", "")).endswith(_TOOL_SUFFIX) or not isinstance(
        tool_input, dict
    ):
        emit_noop(_EVENT, "[ivy-caller-check] not an ivy_workflow_state call")
        return 0
    act = tool_input.get("act")
    if tool_input.get("action") != "record" or act not in _HOLDER_ACTS:
        emit_noop(_EVENT, "[ivy-caller-check] not a holder's act")
        return 0

    fields = _fields(tool_input.get("state"))
    if fields is None:
        emit_noop(_EVENT, "[ivy-caller-check] the act's fields are unreadable")
        return 0
    if fields.get("by") == "user":
        emit_noop(_EVENT, f"[ivy-caller-check] {act} made for the user")
        return 0
    caller = payload_session_id(data)
    if caller is None:
        emit_noop(_EVENT, "[ivy-caller-check] the payload names no session")
        return 0

    ticket_id = fields.get("ticket_id")
    holder, why = _holder(tool_input.get("protocol"), ticket_id)
    if holder is None:
        emit_noop(_EVENT, f"[ivy-caller-check] {why}")
        return 0
    if holder == caller:
        emit_noop(_EVENT, f"[ivy-caller-check] {act} by the holder of {ticket_id}")
        return 0

    reason = (
        f"{act} refused: ticket {ticket_id} is claimed by another session "
        f"({holder}). Only the holder may {act} it. Only the user may release "
        "another session's claim: ask the user, and on their answer pass "
        "by='user' with the record_id of the question record holding it."
    )
    emit_hook_output(
        _EVENT,
        system_message=f"[ivy-caller-check] {act} on {ticket_id} refused: "
        f"held by {holder}",
        deny_reason=reason,
    )
    return 0


if __name__ == "__main__":
    run_hook_main(_EVENT, main)
