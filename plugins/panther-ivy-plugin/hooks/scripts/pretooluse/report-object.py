#!/usr/bin/env python3
"""The report check: refuse a specialist's report with no JSON object, once.

PreToolUse on ``SubagentHandback``, the call a subagent ends its run with: its
``message`` is the report the caller receives. After that call the run is over, so
a hook that runs later can only say that the report lacks the object
`journaling-contract.md` §6.1 requires. This one runs before it.

**What it refuses.** The report of one of the six specialists that holds no JSON
object, once for each agent. An empty ``{}``, such as an Ivy stub's body, is no
object. The reason names the object's keys and asks for the same report again. The
next report without one goes through on an ``[ivy-return]`` line, and
``record/return-shape.py`` journals it at the stop, as it does any other
violation. A specialist that ends on plain text, without this call, is asked there
instead; the two hooks share one mark for each agent, the side-state slot
``REPORT_ASKED``.

**What it lets through**, each on a line that says why: every other agent, the
three gate critics and the blind read-back auditor among them; a wrong, partial or
broken object, which the stop reports; an empty report; a payload that names no
agent, no known type or no session; and a report when the mark cannot be saved. A
hook that crashes or runs out of time refuses nothing either, so none of these
costs the caller a report.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (  # noqa: E402
    emit_hook_output,
    emit_noop,
    read_stdin,
    resolve_agent,
    run_hook_main,
)
from lib.return_shape import ask_for_object, lacks_object  # noqa: E402
from lib.transcript_tail import HAND_BACK_TOOL  # noqa: E402

_EVENT = "PreToolUse"


def main() -> int:
    """Judge one hand-back call and emit its refusal or the line that lets it through.

    Returns:
        0 on every path: the decision travels in the emitted envelope.
    """
    data = read_stdin()
    if data.get("tool_name") != HAND_BACK_TOOL:
        emit_noop(_EVENT, f"report check: not a {HAND_BACK_TOOL} call")
        return 0
    identity = resolve_agent(data)
    if identity.kind != "specialist":
        who = identity.short or "an agent of no given type"
        emit_noop(_EVENT, f"report check: {who} is not a known specialist")
        return 0
    tool_input = data.get("tool_input")
    report = tool_input.get("message") if isinstance(tool_input, dict) else None
    if not isinstance(report, str) or not report.strip():
        emit_noop(_EVENT, f"report check: {identity.short}'s call holds no text")
        return 0
    if not lacks_object(report):
        emit_noop(
            _EVENT,
            f"report check: {identity.short}'s report carries an object, whole or not",
        )
        return 0

    request, why = ask_for_object(data)
    if request is None:
        emit_hook_output(
            _EVENT,
            system_message=(
                f"[ivy-return] {identity.short}'s report with no JSON object let "
                f"through: {why}"
            ),
        )
        return 0
    emit_hook_output(
        _EVENT,
        system_message=(
            f"[ivy-return] refused {identity.short}'s report once: it holds no JSON "
            "object; recorded 1 ask to side-state slot REPORT_ASKED"
        ),
        deny_reason=request,
    )
    return 0


if __name__ == "__main__":
    run_hook_main(_EVENT, main)
