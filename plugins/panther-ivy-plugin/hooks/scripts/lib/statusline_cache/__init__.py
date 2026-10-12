"""Public API for the statusline cache package.

Re-exports the complete surface of the statusline_cache module split
across the paths, shared, current_test and session sub-modules. Callers that
previously did ``import statusline_cache as sc`` will do
``from lib.statusline_cache import ...`` after T5 rewrites their imports.

Public surface (confirmed against test_statusline_cache_*.py imports):
  - CACHE_VERSION
  - WORKSPACE_WIDE_SECTIONS
  - WriteOutcome (what every write function below returns; ticket 12)
  - UNCHANGED (the reason of a ``skip_if`` write that wrote nothing; ticket 12)
  - NOTHING_TO_CLEAR (the reason of a clear that found nothing to remove; ticket 48)
  - UNREAD_WRITE_MARK, UnreadWrite, take_unread_writes, forget_write_results
    (the must-use check: a returned result its hook never read; ticket 39)
  - workspace_root_for, NoWorkspaceRoot (the one cache key, the Workspace
    root, and the path functions' "none"; ticket 18)
  - cache_path_for, current_test_path_for
  - update_section, update_sections
  - clear_section
  - update_from_hook, update_sections_from_hook
  - update_current_test, read_current_test, clear_current_test (the session's
    Current test file per group, in its Session folder)
  - update_current_test_from_hook, read_current_test_from_hook
  - SESSION_SECTIONS, PROVISIONAL, session_path_for, update_session_section,
    update_session_sections, update_session_section_from_hook,
    update_session_sections_from_hook (the session file, in its Session folder:
    this session's own ``mcp``, ``lsp`` and, since ticket 52, ``model``; ticket 19),
    clear_previous_launch_sections (the startup wait's reset; ticket 48),
    read_session_section_from_hook (a hook's read of its own Session section; ticket 62),
    SERVER_SECTIONS (the Session sections a launch's servers own),
    clear_session_section, clear_session_section_from_hook (one named Session section removed)
  - statusline_current_test_load
  - _cache_root, _workspace_digest, _normalize_active_group
  - _VALID_PATH_COMPONENT_RE, _DEFAULT_GROUP

The one-shot ``migrate_legacy_cache`` (a ``<hash>/statusline.json`` moved under
``<hash>/default/`` at SessionStart) was retired by hook-review ticket 39 on
2026-09-22: ticket 19 measured zero legacy files across 24 cache directories,
and the migration had run on every SessionStart regardless. A legacy file on
disk is left where it is.
"""

from lib.statusline_cache.current_test import (
    clear_current_test,
    read_current_test,
    read_current_test_from_hook,
    statusline_current_test_load,
    update_current_test,
    update_current_test_from_hook,
)
from lib.statusline_cache.paths import (
    CACHE_VERSION,
    _DEFAULT_GROUP,
    _VALID_PATH_COMPONENT_RE,
    _cache_root,
    _normalize_active_group,
    _workspace_digest,
    NoWorkspaceRoot,
    cache_path_for,
    current_test_path_for,
    session_path_for,
    workspace_root_for,
)
from lib.statusline_cache.session import (
    PROVISIONAL,
    clear_previous_launch_sections,
    clear_session_section,
    clear_session_section_from_hook,
    read_session_section_from_hook,
    update_session_section,
    update_session_section_from_hook,
    update_session_sections,
    update_session_sections_from_hook,
)
from lib.statusline_cache.shared import (
    _SECTIONS_WITH_TIMESTAMP,
    _atomic_write,
    _group_for_section,
    _now_iso,
    _read_cache,
    _with_cache_lock,
    NOTHING_TO_CLEAR,
    UNCHANGED,
    UNREAD_WRITE_MARK,
    SERVER_SECTIONS,
    SESSION_SECTIONS,
    UnreadWrite,
    WORKSPACE_WIDE_SECTIONS,
    WriteOutcome,
    clear_section,
    forget_write_results,
    take_unread_writes,
    update_from_hook,
    update_section,
    update_sections,
    update_sections_from_hook,
)

__all__ = [
    "CACHE_VERSION",
    "UNCHANGED",
    "NOTHING_TO_CLEAR",
    "WORKSPACE_WIDE_SECTIONS",
    "WriteOutcome",
    "UNREAD_WRITE_MARK",
    "UnreadWrite",
    "take_unread_writes",
    "forget_write_results",
    "NoWorkspaceRoot",
    "workspace_root_for",
    "cache_path_for",
    "current_test_path_for",
    "update_section",
    "update_sections",
    "clear_section",
    "update_from_hook",
    "update_sections_from_hook",
    "update_current_test",
    "read_current_test",
    "clear_current_test",
    "update_current_test_from_hook",
    "read_current_test_from_hook",
    "statusline_current_test_load",
    "SESSION_SECTIONS",
    "PROVISIONAL",
    "session_path_for",
    "update_session_section",
    "update_session_sections",
    "update_session_section_from_hook",
    "update_session_sections_from_hook",
    "read_session_section_from_hook",
    "clear_previous_launch_sections",
    "SERVER_SECTIONS",
    "clear_session_section",
    "clear_session_section_from_hook",
    # Private symbols accessed directly by tests in the partitioning and current-test suites
    "_cache_root",
    "_workspace_digest",
    "_normalize_active_group",
    "_VALID_PATH_COMPONENT_RE",
    "_DEFAULT_GROUP",
    "_SECTIONS_WITH_TIMESTAMP",
    "_group_for_section",
    "_read_cache",
    "_atomic_write",
    "_with_cache_lock",
    "_now_iso",
]
