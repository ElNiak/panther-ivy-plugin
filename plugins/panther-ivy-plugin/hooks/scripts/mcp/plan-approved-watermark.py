#!/usr/bin/env python3
"""PreToolUse hook: record that THIS session is appending a `plan_approved`.

Why this exists (map #3 "what actually fires", ticket 03 item 03-A).
--------------------------------------------------------------------
G0b's predicate took the most recent ``plan_approved`` in the protocol journal
and rendered a plan-fidelity verdict against it. The journal is SHARED between
concurrent sessions, and the predicate had no ownership test, so the gate fired
against plans belonging to sessions that were not running. Observed twice --
2026-09-09 and again 2026-09-11 -- both times citing
``ts=2026-09-09T12:59:07`` from session ``f657f451``, against sessions that had
approved no plan at all.

Why the fix lives HERE and not in the journal entry.
----------------------------------------------------
The obvious repair is to stamp ``session_id`` on the entry and filter on it.
Measured 2026-09-11: **journal entries carry no session_id** -- the string
appears nowhere in a live protocol journal -- and the writer is the
``ivy_workflow_state`` MCP tool, which lives in the ivy-lsp submodule, not
here. Rewriting the call's input from a hook was considered and rejected: this
plugin emits no ``updatedInput`` anywhere, ``tests/test_mcp_unknown_params.py``
pins that this very hook path rewrites nothing, and a rewrite is invisible in
the model's own transcript.

So ownership is established from this side instead. This hook fires just
BEFORE the append and drops a timestamp watermark in the side-state slot
``PLAN_APPROVED``. Like every slot it lasts as long as the session's folder, so
a plan approved before a ``--resume`` still fires G0b, and nothing removes it
sooner. ``plan_approved_is_ours()`` then bounds the journal
entry's ``ts`` against that watermark on both sides -- a lower bound alone
would still match a peer's plan appended after ours.

Contract: observe only. It never denies and never rewrites. Every failure mode
is swallowed -- ``ivy_workflow_state`` is on the critical path of every workflow
write, and a watermark that fails to appear only costs a gate that declines to
fire, which is the safe direction.

**Every exit emits** (hook-review ticket 28, 2026-09-21). Until then this hook
returned 0 from all five of its exits without printing an envelope, and
``output-style.md``'s invariant -- an absent ``[ivy-*]`` line means the hook did
not run -- was false for exactly this script: ticket 37's outcome record scored
its first wire run ``outcome: silent``. The four skip paths now name the check
that declined, and the write path emits a T1 ``recorded`` line, so a silent run
is once again evidence of a hook that never fired.

**A write that was not applied is not called recorded.** The line then reads
``plan_approved watermark not recorded (<reason>)``: the hook input names no
session, so there is no watermark of its own to drop, or the store refused the
write and its own warning in the same envelope says why.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (  # noqa: E402
    emit_hook_output,
    emit_noop,
    read_stdin,
    run_hook_main,
    split_tool_name,
)
from lib.hook_utils.session import mark_plan_approved, payload_session_id  # noqa: E402

_SERVER_SUFFIX = "ivy-tools"
_TOOL = "ivy_workflow_state"
_EVENT = "PreToolUse"


def main() -> int:
    """Write the watermark when this call is a `plan_approved` append."""
    hook_input = read_stdin()
    if not hook_input:
        emit_noop(_EVENT, "empty stdin payload; no tool call to inspect")
        return 0

    server, tool = split_tool_name(hook_input.get("tool_name") or "")
    if not server.endswith(_SERVER_SUFFIX) or tool != _TOOL:
        emit_noop(_EVENT, f"not an ivy_workflow_state call ({tool or 'unnamed'})")
        return 0

    tool_input = hook_input.get("tool_input") or {}
    if tool_input.get("action") != "append_journal":
        emit_noop(
            _EVENT,
            "action is not append_journal "
            f"({tool_input.get('action') or 'unset'})",
        )
        return 0

    # `event_type` is a declared top-level parameter of ivy_workflow_state, so
    # it is read from tool_input directly rather than from the `state` blob.
    if tool_input.get("event_type") != "plan_approved":
        emit_noop(
            _EVENT,
            "event_type is not plan_approved "
            f"({tool_input.get('event_type') or 'unset'})",
        )
        return 0

    if not mark_plan_approved(hook_input):
        reason = (
            "the hook input names no session"
            if payload_session_id(hook_input) is None
            else "the store refused the write"
        )
        emit_hook_output(
            _EVENT,
            system_message=(
                f"[ivy-watermark] plan_approved watermark not recorded ({reason})"
            ),
        )
        return 0
    # T1 (`recorded`) per output-style.md. The template's `<path>` slot names a
    # file the user can open; a side-state slot has no caller-visible path (the
    # store resolves the session's folder and keeps the slot there), so the
    # slot name stands in for it.
    emit_hook_output(
        _EVENT,
        system_message=(
            "[ivy-watermark] recorded 1 plan_approved watermark to "
            "side-state slot PLAN_APPROVED"
        ),
    )
    return 0


if __name__ == "__main__":
    run_hook_main("PreToolUse", main)
