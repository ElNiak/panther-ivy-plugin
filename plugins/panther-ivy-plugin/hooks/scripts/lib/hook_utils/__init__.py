"""hook_utils package — re-exports the full public API.

Split layout:
  agent_identity.py — what kind of agent a hook event is about
  io.py       — stdin parsing, emit_hook_output, emit_noop, emit_dedup
  session.py  — session-ID resolution, activity flag, MCP health state
  workspace.py — workspace state I/O, log-dir resolution

The workspace root itself is resolved by the leaf module
``lib.workspace_root``; ``launcher_workspace_root``, the launcher's rule
every hook takes its root by, is re-exported here so hook scripts keep a
single import site. ``plugin_flag`` (a boolean
plugin option and its environment-variable twin) and ``plugin_string``
(a string option, its variable first) come from the leaf module
``lib.plugin_option`` the same way.
"""

from lib.plugin_option import plugin_flag, plugin_string
from lib.workspace_root import launcher_workspace_root

from .agent_identity import (
    AUDITORS,
    CRITICS,
    DEFAULT_AGENT_TYPE,
    GATED_SPECIALISTS,
    META_AGENTS,
    PLUGIN_PREFIX,
    SPECIALISTS,
    AgentIdentity,
    called_agent_type,
    classify_type,
    resolve_agent,
    resolve_agent_type,
    short_name,
)
from .dispatch_registry import lookup_dispatch, record_dispatch
from .io import (
    MAX_CONSECUTIVE_MCP_FAILURES,
    VALID_EVENT_NAMES,
    _EVENTS_WITH_HOOK_SPECIFIC_OUTPUT,
    drain_warnings,
    emit_dedup,
    emit_hook_output,
    emit_noop,
    has_emitted,
    is_ivy_tool,
    payload_agent,
    push_warning,
    read_stdin,
    run_hook_main,
    set_outcome_detail,
    split_tool_name,
    unwrap_tool_response,
)
from .tool_params import TOOL_PARAMS, suggest_parameter, unknown_parameters
from .unfinished import (
    Reconcile,
    Unfinished,
    budgets,
    model_notice,
    reconcile,
    user_lines,
)
from .session import (
    PsDeadline,
    bump_mcp_failures,
    is_session_active,
    log_owner_state,
    pid_state,
    pid_state_within,
    mark_session_activity,
    mcp_failure_count,
    read_pid_file,
    reset_mcp_failures,
    resolve_session_id,
)
from .workspace import (
    SessionSelection,
    declare_session_end,
    resolve_log_dir,
    selection_file_path,
    session_root,
    session_selection,
    workspace_sessions_root,
)

__all__ = [
    # agent_identity
    "AUDITORS",
    "AgentIdentity",
    "CRITICS",
    "DEFAULT_AGENT_TYPE",
    "GATED_SPECIALISTS",
    "META_AGENTS",
    "PLUGIN_PREFIX",
    "SPECIALISTS",
    "called_agent_type",
    "classify_type",
    "resolve_agent",
    "resolve_agent_type",
    "short_name",
    # dispatch_registry
    "lookup_dispatch",
    "record_dispatch",
    # io
    "MAX_CONSECUTIVE_MCP_FAILURES",
    "VALID_EVENT_NAMES",
    "drain_warnings",
    "emit_dedup",
    "emit_hook_output",
    "emit_noop",
    "has_emitted",
    "is_ivy_tool",
    "payload_agent",
    "push_warning",
    "read_stdin",
    "run_hook_main",
    "set_outcome_detail",
    "split_tool_name",
    "unwrap_tool_response",
    # session
    "PsDeadline",
    "bump_mcp_failures",
    "log_owner_state",
    "is_session_active",
    "pid_state",
    "pid_state_within",
    "mark_session_activity",
    "mcp_failure_count",
    "read_pid_file",
    "reset_mcp_failures",
    "resolve_session_id",
    # tool_params
    "TOOL_PARAMS",
    "suggest_parameter",
    "unknown_parameters",
    # unfinished
    "Reconcile",
    "Unfinished",
    "budgets",
    "model_notice",
    "reconcile",
    "user_lines",
    # plugin_option
    "plugin_flag",
    "plugin_string",
    # workspace
    "SessionSelection",
    "declare_session_end",
    "launcher_workspace_root",
    "resolve_log_dir",
    "workspace_sessions_root",
    "selection_file_path",
    "session_root",
    "session_selection",
]
