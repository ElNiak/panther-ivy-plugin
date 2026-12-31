#!/usr/bin/env python3
"""PreToolUse hook: warn when an ivy-tools call carries a parameter the tool does not declare.

Claude Code does not validate a call against the tool's ``inputSchema`` before
sending it (wire probe ``unknown-key-20260910-124020``), so an undeclared
parameter reaches the server. The server refuses the call, with the declared
names in its answer, and runs nothing. A server keeps the engine it was started
with while this hook is read anew at each call, so one from before the refusal
can still be running: it drops the parameter, and a mistyped ``isolate=`` on
``ivy_verify`` turns a narrowed check into a 900 s whole-file run. Only this
hook speaks up then, so it says what either server does. A server on a newer
engine than this table can have the parameter.

Warn, never deny (ticket 07 of the hook-tool-contract map, ruled 2026-09-10):
the call proceeds unchanged, ``systemMessage`` names the undeclared keys for the
user, and ``additionalContext`` tells the model what the server will actually
do and which declared parameter it probably meant. Nothing is rewritten --
a rewrite would be invisible in the model's own transcript, which keeps the
pre-rewrite input.

The declared-parameter table lives in ``lib/hook_utils/tool_params.py`` and is
pinned to the engine source by ``tests/test_mcp_unknown_params.py``.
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
from lib.hook_utils.tool_params import (  # noqa: E402
    TOOL_PARAMS,
    suggest_parameter,
    unknown_parameters,
)

_SERVER_SUFFIX = "ivy-tools"


def _card(tool: str, unknown: list[str]) -> str:
    """Compose the model-facing correction for one call.

    The ``declared:`` line is the only part that needs the table, so it is the
    only part a tool missing from the table loses. ``main`` happens to guard
    that case one branch earlier, but a guard in the caller is not a property
    of this function: a table regenerated against a renamed engine tool, or a
    second call site, would turn the subscript into a ``KeyError`` raised
    inside a PreToolUse hook.

    Args:
        tool: The bare tool name.
        unknown: The undeclared keys, in the order sent.

    Returns:
        A short card naming the undeclared keys, what the server does with
        such a call, and the declared parameter each one most likely meant.
    """
    lines = [
        f"[ivy-params] {tool} does not declare: {', '.join(unknown)}. "
        "The server refuses such a call: it answers ERROR invalid_argument and runs "
        "nothing. If a result comes back instead, the running engine is another version "
        "than this plugin's: an older one dropped the parameter, and the result does NOT "
        "reflect it; a newer one may have it."
    ]
    for key in unknown:
        hint = suggest_parameter(tool, key)
        if hint:
            lines.append(f"  {key}= -> use {hint}")
    declared = TOOL_PARAMS.get(tool)
    if declared:
        lines.append(f"  declared: {', '.join(declared)}")
    if tool == "ivy_index":
        # A server started on an engine without `action` drops it, whatever its value.
        lines.append(
            "  A server whose ivy_index lists no action builds instead: /mcp comes first there."
        )
    lines.append(
        "  Re-issue the call with the declared parameter that carries the intent, or "
        "without the undeclared one."
    )
    return "\n".join(lines)


def main() -> None:
    """Read one PreToolUse payload and emit the guard's envelope."""
    data = read_stdin()
    tool_name = data.get("tool_name", "")
    server, tool = split_tool_name(tool_name)
    if not server.endswith(_SERVER_SUFFIX):
        emit_noop("PreToolUse", f"{tool_name or 'unknown tool'} is not an ivy-tools call")
        return
    if tool not in TOOL_PARAMS:
        emit_noop(
            "PreToolUse",
            f"{tool} is not in the declared-parameter table -- regenerate it",
        )
        return
    tool_input = data.get("tool_input")
    if not isinstance(tool_input, dict):
        emit_noop("PreToolUse", f"{tool}: no tool_input to check")
        return
    unknown = unknown_parameters(tool, tool_input)
    if not unknown:
        emit_noop("PreToolUse", f"{tool}: every parameter is declared")
        return
    emit_hook_output(
        "PreToolUse",
        system_message=(
            f"[ivy-params] {tool}: undeclared parameter(s) "
            f"{', '.join(unknown)} -- the server refuses such a call"
        ),
        additional_context=_card(tool, unknown),
    )


if __name__ == "__main__":
    run_hook_main("PreToolUse", main)
