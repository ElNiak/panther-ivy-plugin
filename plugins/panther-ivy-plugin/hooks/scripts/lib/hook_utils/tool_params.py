"""The parameter names every ivy-tools MCP tool declares, for the pre-call guard.

The engine's tool handlers take keyword parameters, and FastMCP builds each
tool's ``inputSchema`` from that signature. But the argument model it builds
ignores unknown keys, and Claude Code sends whatever the model wrote without
checking it against the schema: measured on the wire 2026-09-10 (wire probe
``unknown-key-20260910-124020``), an ``ivy_workspace`` call whose input was
``{"action": "get", "protocol": "minip"}`` reached the server with the
undeclared key intact, the server dropped it silently, and the tool answered
PASS on the workspace it already had. A stale
``target=`` on ``ivy_workspace`` or a mistyped ``isolate=`` on ``ivy_verify``
therefore runs the tool with defaults -- for ``ivy_verify`` that is a 900 s
un-narrowed run -- and nothing tells the model.

This table is the hook side's copy of those signatures. Hooks are stdlib
only and cannot import the engine, so the copy is pinned by
``tests/test_mcp_unknown_params.py``, which parses the engine source under
``IVY_LSP_DEV_ROOT`` (or the sibling ``ivy-lsp`` submodule) with ``ast`` and
fails when a tool gains, loses or renames a parameter without this file
following. Regenerate the table with::

    python3 scripts/probe/extract_tool_params.py <ivy-lsp>/ivy_lsp/mcp/tools
"""

from __future__ import annotations

import difflib
from typing import Mapping

#: ``tool base name -> declared parameter names`` for every ivy-tools tool,
#: in signature order. Read from ``ivy_lsp/mcp/tools/*.py`` on 2026-09-10.
TOOL_PARAMS: Mapping[str, tuple[str, ...]] = {
    "ivy_analysis": ("mode", "relative_path", "detail", "limit", "scope"),
    "ivy_assumptions": ("relative_path", "mode"),
    "ivy_compile": ("relative_path", "target", "isolate", "scope", "protocol"),
    "ivy_coverage": (
        "mode",
        "relative_path",
        "protocol",
        "compact",
        "max_items",
        "scope",
    ),
    "ivy_diagnostics": ("relative_path", "mode", "layers", "min_severity", "scope"),
    "ivy_extract_requirements": (
        "rfc_text",
        "mode",
        "rfc_name",
        "protocol",
        "base_section",
        "rfc_source",
        "sections",
    ),
    "ivy_index": ("protocol", "fast", "status", "force"),
    "ivy_iut_test": (
        "protocol",
        "test_name",
        "iut_name",
        "version",
        "timeout",
        "extra_params",
        "config_path",
    ),
    "ivy_manifest": ("mode", "protocol", "rfc_source", "check_online"),
    "ivy_model_info": ("relative_path", "isolate"),
    "ivy_patterns": (
        "protocol",
        "mode",
        "pattern",
        "reference_protocol",
        "wire_format",
        "role_type",
        "variant_names",
        "roles",
    ),
    "ivy_propagation": ("type_name", "mode", "change_type", "protocol"),
    "ivy_quality": (
        "mode",
        "relative_path",
        "line",
        "context",
        "protocol",
        "gate_level",
        "max_items",
    ),
    "ivy_readback": (
        "mode",
        "relative_path",
        "line",
        "formula_text",
        "kind",
        "rendering",
        "model",
        "req_ids",
        "protocol",
    ),
    "ivy_rfc": ("mode", "number", "query", "format", "section", "analyze", "limit"),
    "ivy_search": ("q", "protocol", "limit"),
    "ivy_status": ("mode",),
    "ivy_verify": (
        "relative_path",
        "isolate",
        "use_cache",
        "compact",
        "scope",
        "timeout",
        "fan_out",
        "protocol",
        "action",
        "seed",
    ),
    "ivy_visualize": (
        "mode",
        "relative_path",
        "protocol",
        "include_state_vars",
        "state_var_filter",
        "group_by",
        "max_items",
        "sort_by",
        "action_name",
        "action_file",
        "offset",
        "limit",
    ),
    "ivy_workflow_state": (
        "action",
        "workflow",
        "phase",
        "protocol",
        "state",
        "act",
        "event_type",
        "last_n",
        "outcome",
        "detail",
    ),
    "ivy_workspace": ("action", "group", "relative_path", "roles"),
}

def unknown_parameters(tool: str, tool_input: Mapping[str, object]) -> list[str]:
    """Name the keys of ``tool_input`` that ``tool`` does not declare.

    Args:
        tool: The bare tool name, e.g. ``"ivy_workspace"``.
        tool_input: The call's ``tool_input`` mapping from the hook payload.

    Returns:
        The undeclared keys in the order they were sent; empty when every key
        is declared, and empty for a tool absent from :data:`TOOL_PARAMS`,
        because a guard that does not know the tool has nothing to say.
    """
    declared = TOOL_PARAMS.get(tool)
    if declared is None:
        return []
    return [key for key in tool_input if key not in declared]


def suggest_parameter(tool: str, key: str) -> str | None:
    """Suggest the declared parameter an undeclared ``key`` most likely meant.

    Args:
        tool: The bare tool name.
        key: An undeclared key from the call.

    Returns:
        A short replacement phrase (``"relative_path="``) or ``None`` when
        nothing is close enough to be worth saying.
    """
    declared = TOOL_PARAMS.get(tool, ())
    close = difflib.get_close_matches(key, declared, n=1, cutoff=0.6)
    return f"{close[0]}=" if close else None
