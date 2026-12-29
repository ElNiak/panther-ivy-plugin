#!/usr/bin/env python3
"""PostToolUse hook: stamp the setting session onto the active-workflow file.

Triggered for ``tool_name`` matching ``mcp__.*ivy_workflow_state``, and only
for ``action="set"``.

The active-workflow file is shared across sessions by design: that sharing is
what lets a later session warm-resume an earlier one's workflow. It therefore
cannot answer "what is THIS session doing", and a consumer that reads it as if
it could shows one session another session's state -- observed live as a
build overlay injected into a plugin-maintenance session, and a triage
overlay injected into another, neither matching what those sessions were doing.

This hook records who set the workflow so such a consumer can tell the two apart
(see ``prompt/style.py``). Warm-resume deliberately ignores the field: outstanding
work in a protocol is resumable by whichever session comes next.

Why a hook rather than the writer itself: on the set path the real writer is the
``ivy_workflow_state`` MCP tool, which runs in a separate server process and is
handed no session identity -- ``_handle_set`` receives only (ctx, protocol,
workflow, phase). A PostToolUse hook does receive ``session_id`` on stdin, and
fires on the same tool call, so it stamps the file the tool has just written.
The alternative -- adding a ``session_id`` parameter for the caller to populate --
was rejected: a caller-side instruction competes with everything else in a model's
context, while a hook fires every time (the same reasoning that moved dispatch
telemetry off caller-written journal entries; see ``.claude/rules/agent-dispatch.md``).

**One session, one flag across all homes** (journal map ticket 06, ruling 7,
landed by 16). This hook is the one writer that knows the session id, so it is
also where the rule is applied: before stamping the flag the ``set`` just wrote,
it ends this session's flag in any *other* home with
``workflow_ended {outcome: superseded}``. That keeps "the flag this session owns"
-- the second and last input of every writer's ``journal_destination`` -- unique,
so a hook that has only the session id never has to choose between two homes.

Never fails the tool call. A missing stamp degrades to "no overlay composed",
which is the safe direction: showing no style guidance is better than showing
another session's.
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
)
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.workflow_state import (  # noqa: E402
    WorkflowContext,
    clear_active_workflow,
    find_active_flags,
    get_active_workflow,
    home_label,
    stamp_workflow_session,
)


def _supersede_other_homes(
    own_home: str, session_id: str, protocol: str
) -> tuple[list[str], list[str]]:
    """End this session's flag in every home but ``own_home``.

    Args:
        own_home: The home the ``set`` just wrote; left alone.
        session_id: The session whose other flags are ended.
        protocol: The name the ``set`` gave its home, for the ``detail``.

    Returns:
        One ``"<workflow> in <home>"`` label per flag ended with its row in the
        journal, and one clause per flag that kept its file or whose row was not
        written, both for the message.
    """
    ended: list[str] = []
    problems: list[str] = []
    for other in find_active_flags():
        if other == own_home:
            continue
        state = get_active_workflow(other) or {}
        if state.get("session_id") != session_id:
            continue
        # The superseded flag IS this session's, so its end row carries this
        # session's id -- unlike the engine's same-home superseded row, which
        # may end a peer's flag and is left null (journal map ticket 14).
        recorded = clear_active_workflow(
            other,
            outcome="superseded",
            detail=(
                f"superseded by set of {protocol} by the same session "
                f"({session_id[:8]}): one session, one flag"
            ),
            session_id=session_id,
        )
        label = f"{state.get('workflow', '?')} in {home_label(other)}"
        # Compared, not only looked for: another session may have set a flag there since.
        if get_active_workflow(other) == state:
            row = "workflow_ended appended to journal there" if recorded else "journal append REJECTED"
            problems.append(
                f"{label} not superseded: its flag could not be removed (see warning); {row}"
            )
        elif not recorded:
            problems.append(f"superseded {label}; journal append REJECTED (see warning)")
        else:
            ended.append(label)
    return ended, problems


def main() -> int:
    payload = read_stdin()
    tool_input = payload.get("tool_input", {}) or {}
    action = tool_input.get("action")
    if action != "set":
        emit_noop("PostToolUse", f"action={action!r}; only 'set' stamps the session")
        return 0

    # Resolved by the `protocol` the `set` call itself named, and by nothing
    # else: this hook is what *writes* the session stamp, so the file it is
    # about to stamp is by definition not yet findable by session id, and the
    # engine refuses a `set` that names no protocol (journal map ticket 16), so
    # a call without one wrote no flag. The workspace-global `active_group` a
    # bare call used to reach could be repointed by a peer session between the
    # `set` and this hook, sending the stamp to another protocol's file and
    # suppressing the overlay in both.
    protocol = tool_input.get("protocol") or None
    if not protocol:
        emit_noop(
            "PostToolUse",
            "set named no protocol; the engine refuses such a set, so no flag was written",
        )
        return 0

    # The payload's session, never the ambient chain (hook-review ticket 47).
    # `resolve_session_id` fell through a sessionless payload to
    # `IVY_SESSION_ID` or the workspace session file -- a PEER's id -- and
    # `_supersede_other_homes` then ended every flag that peer owned in other
    # homes before handing it this one.
    session_id = payload_session_id(payload)
    # WorkflowContext.current() is also what prompt/style.py calls to read this
    # file back. Resolving the home the same way here means the stamper and the
    # reader cannot disagree about which file is "the" active workflow -- a
    # mismatch would silently suppress every overlay.
    ctx = WorkflowContext.current(protocol=protocol)
    if ctx is None:
        emit_noop("PostToolUse", f"no active workflow to stamp in {protocol}")
        return 0

    if session_id is None:
        # Checked after `ctx` so the line can name the home, and before the
        # supersede so no flag is ended. The `set` rewrote the file without a
        # stamp, and an unstamped flag reads "not mine" (§4.3).
        emit_noop(
            "PostToolUse",
            f"the hook input names no session — {ctx.workflow} in "
            f"{home_label(ctx.protocol_dir)} left unstamped; nothing superseded",
        )
        return 0

    superseded, problems = _supersede_other_homes(ctx.protocol_dir, session_id, protocol)

    stamped = stamp_workflow_session(ctx.protocol_dir, session_id)
    message = (
        f"{ctx.workflow} in {ctx.protocol_dir} stamped to this session ({session_id[:8]})"
        if stamped
        else f"session stamp skipped (session_id={session_id!r})"
    )
    if superseded:
        message += (
            f"; superseded {', '.join(superseded)} -- workflow_ended appended "
            "to journal at each of those homes"
        )
    message += "".join(f"; {problem}" for problem in problems)
    # A run that ended another flag, or tried to, is not a no-op.
    if stamped or superseded or problems:
        emit_hook_output("PostToolUse", system_message=f"[ivy-session] {message}")
    else:
        emit_noop("PostToolUse", message)
    return 0


if __name__ == "__main__":
    run_hook_main("PostToolUse", main)
