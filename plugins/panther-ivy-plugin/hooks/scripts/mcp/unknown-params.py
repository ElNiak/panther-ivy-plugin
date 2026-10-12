#!/usr/bin/env python3
"""PreToolUse hook: warn when an ivy-tools call carries a parameter the tool does not declare.

The engine's argument model ignores unknown keys and Claude Code does not
validate a call against the tool's ``inputSchema`` before sending it, so an
undeclared parameter reaches the server, is dropped, and the tool runs with
its defaults as if the parameter had never been given. Measured on the wire
2026-09-10 (wire probe ``unknown-key-20260910-124020``): an ``ivy_workspace``
call whose input was ``{"action": "get", "protocol": "minip"}`` was sent
intact and answered PASS on the workspace it already had. The cases that
matter are the silent
ones -- a legacy ``target=`` on ``ivy_workspace``, a mistyped ``isolate=`` on
``ivy_verify`` that turns a narrowed check into a 900 s whole-file run.

Warn, never deny (ticket 07 of the hook-tool-contract map, ruled 2026-09-10):
the call proceeds unchanged, ``systemMessage`` names the dropped keys for the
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
        A short card naming the dropped keys, what the server does with
        them, and the declared parameter each one most likely meant.
    """
    lines = [
        f"[ivy-params] {tool} does not declare: {', '.join(unknown)}. "
        "The server dropped it and ran with its defaults, as if the parameter "
        "had never been given -- the result below does NOT reflect it."
    ]
    for key in unknown:
        hint = suggest_parameter(tool, key)
        if hint:
            lines.append(f"  {key}= -> use {hint}")
    declared = TOOL_PARAMS.get(tool)
    if declared:
        lines.append(f"  declared: {', '.join(declared)}")
    lines.append(
        "  Re-issue the call with the declared parameter if the dropped one "
        "carried the intent."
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
            f"{', '.join(unknown)} -- dropped by the server, not applied"
        ),
        additional_context=_card(tool, unknown),
    )


if __name__ == "__main__":
    run_hook_main("PreToolUse", main)
