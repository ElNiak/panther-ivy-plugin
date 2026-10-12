"""Public API re-exports for lib.workflow_state.

Import from this package instead of the sub-modules. Underscore-prefixed
symbols are re-exported intentionally — tests/test_event_types_parity.py
and tests/test_workflow_context.py import them.
"""

from lib.workflow_state.context import (
    OPS_SKILLS,
    PLUGIN_HOME,
    STATE_DIR_NAME,
    WorkflowContext,
    _KNOWN_WORKFLOWS,
    _VALID_EVENT_TYPES,
    active_workflow_path,
    find_active_flags,
    home_label,
    journal_destination,
    journal_path,
    journal_path_template,
    protocol_dir_for,
    protocol_from_path,
)
from lib.workflow_state.active import (
    clear_active_workflow,
    get_active_workflow,
    is_workflow_stale,
    set_active_workflow,
    stamp_workflow_session,
    update_workflow_phase,
    validate_active_workflow,
)
from lib.workflow_state.journal import (
    append_journal_event,
    get_journal_entries,
    rotate_journal,
)
from lib.workflow_state.locking import LockOrderError, record_lock
from lib.workflow_state.record_schema import (
    RECORD_ID_RE,
    RECORD_KINDS,
    RECORD_LOCK_NAME,
    RECORD_SCHEMA,
    RECORD_VALUE_ENUMS,
    is_record_file_name,
    new_record_id,
)
from lib.workflow_state.scaffold import (
    ScaffoldStateParseError,
    get_scaffold_state,
    get_scaffold_state_safe,
    set_scaffold_state,
)
from lib.workflow_state.schema import JournalParserMissingError

__all__ = [
    # context
    "OPS_SKILLS",
    "PLUGIN_HOME",
    "STATE_DIR_NAME",
    "WorkflowContext",
    "_KNOWN_WORKFLOWS",
    "_VALID_EVENT_TYPES",
    "active_workflow_path",
    "find_active_flags",
    "home_label",
    "journal_destination",
    "journal_path",
    "journal_path_template",
    "protocol_dir_for",
    "protocol_from_path",
    # active
    "clear_active_workflow",
    "get_active_workflow",
    "is_workflow_stale",
    "set_active_workflow",
    "stamp_workflow_session",
    "update_workflow_phase",
    "validate_active_workflow",
    # journal
    "append_journal_event",
    "get_journal_entries",
    "rotate_journal",
    # locking
    "LockOrderError",
    "record_lock",
    # record_schema
    "RECORD_ID_RE",
    "RECORD_KINDS",
    "RECORD_LOCK_NAME",
    "RECORD_SCHEMA",
    "RECORD_VALUE_ENUMS",
    "is_record_file_name",
    "new_record_id",
    # scaffold
    "ScaffoldStateParseError",
    "get_scaffold_state",
    "get_scaffold_state_safe",
    "set_scaffold_state",
    # schema
    "JournalParserMissingError",
]
