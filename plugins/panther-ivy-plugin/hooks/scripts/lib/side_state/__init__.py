"""Side-state: the per-session files hooks share between processes.

A hook names a slot and a verb; it never names a path, a lock or a root.
One per-session file is not side-state, the Question record: its writer asks
the handle for the Session folder and owns the file's name, rows and rotation.
Words: CONTEXT.md, "What the hooks keep between processes". Contract:
the docstrings in ``_store``. Decision record: docs/adr/0002.
"""

from ._store import (
    DELETE,
    Change,
    Kind,
    SideState,
    Slot,
    newest_mtime,
    rotate_log,
    sessions_root,
    side_state,
    side_state_from_stdin,
)
from .slots import (
    ACTIVITY_SIGNALS,
    ALL_SLOTS,
    CRASH_NOTICED,
    DISPATCH_REGISTRY,
    DRIFT_ANNOUNCED,
    GATE_TALLY,
    HOOK_DEDUP,
    HOOK_EVENTS,
    HOOK_OUTCOMES,
    INDEXING_DENY,
    INFERRED_PROTOCOL,
    INJECTIONS,
    ISSUED_QUESTIONS,
    MCP_HEALTH,
    PLAN_APPROVED,
    RECONCILE_ANCHOR,
    RETURN_SHAPE_REPORTED,
    SESSION_ACTIVITY,
    SESSION_SUMMARY,
)

__all__ = [
    "ACTIVITY_SIGNALS",
    "ALL_SLOTS",
    "CRASH_NOTICED",
    "Change",
    "DELETE",
    "DISPATCH_REGISTRY",
    "DRIFT_ANNOUNCED",
    "GATE_TALLY",
    "HOOK_DEDUP",
    "HOOK_EVENTS",
    "HOOK_OUTCOMES",
    "INDEXING_DENY",
    "INFERRED_PROTOCOL",
    "INJECTIONS",
    "ISSUED_QUESTIONS",
    "Kind",
    "MCP_HEALTH",
    "PLAN_APPROVED",
    "RECONCILE_ANCHOR",
    "RETURN_SHAPE_REPORTED",
    "SESSION_ACTIVITY",
    "SESSION_SUMMARY",
    "SideState",
    "newest_mtime",
    "Slot",
    "rotate_log",
    "sessions_root",
    "side_state",
    "side_state_from_stdin",
]
