"""Active-workflow YAML helpers.

Provides get/clear/stamp/validate/stale helpers that operate on
``<protocol_dir>/.panther-ivy/active-workflow``. The file is written by the
engine's ``ivy_workflow_state(action="set")``, in the MCP server's process.
"""

from collections.abc import Set as AbstractSet
from datetime import datetime, timezone
from pathlib import Path

import yaml

from lib.hook_utils import push_warning
from lib.workflow_state.context import (
    _ACTIVE_WORKFLOW_FILE,
    _EVENT_VALUE_ENUMS,
    _KNOWN_WORKFLOWS,
    _state_dir,
)
from lib.workflow_state.journal import append_journal_event
from lib.workflow_state.schema import UNREADABLE_YAML, dump_yaml_atomic

#: The outcomes a clear may name (journal map ticket 01, ruling 3). One per
#: actor that clears: an ops-skill's terminal gate finishes (`completed`), an
#: abandon path gives up (`abandoned`), a later session expires a silent flag
#: (`expired`), a `set` of a different workflow replaces a live one
#: (`superseded`). `unspecified` is the warn-and-write fallback for a clear
#: that names nothing -- never offered as a choice.
WORKFLOW_OUTCOMES: frozenset[str] = _EVENT_VALUE_ENUMS["workflow_ended"]["outcome"]


def _idle_seconds(active: dict) -> int | None:
    """Seconds since the flag's last activity, or None when it cannot be read."""
    raw = active.get("last_activity") or active.get("started")
    if not raw:
        return None
    try:
        last = datetime.fromisoformat(str(raw))
    except (TypeError, ValueError):
        return None
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return max(0, int((datetime.now(timezone.utc) - last).total_seconds()))


def record_workflow_ended(
    protocol_dir: str,
    active: dict,
    outcome: str | None,
    detail: str | None = None,
    session_id: str | None = None,
) -> bool:
    """Append the terminal ``workflow_ended`` event for ``active``.

    The journal's one terminal event (journal map ticket 01, ruling 1) is
    written HERE, by the clear itself, rather than by each caller -- so no
    caller can end a workflow without recording why. Before it existed the
    only recorded end of any workflow was the stale-clear, and that was
    written as ``session_start {resumed_from, stale_cleared: true}``: a start
    event carrying an end, which is how a workflow sat wedged for four days
    with nothing able to say it was over.

    Args:
        protocol_dir: Path to the protocol directory.
        active: The active-workflow mapping being ended (read before the
            unlink, so the event can name the workflow and its last phase).
        outcome: One of :data:`WORKFLOW_OUTCOMES`. ``None`` or an unknown
            value is recorded as ``unspecified`` with a warning (ticket 01,
            ruling 4): refusing the clear would leave the zombie flag the
            event exists to end, which is the worse failure.
        detail: Optional free text beside the closed outcome; truncated at the
            write boundary, never parsed by any reader.
        session_id: The ending session's bare id for the row's envelope, or
            None when the ender is not the owner -- the stale sweep passes None
            so an ``expired`` end is never attributed to the sweeper.

    Returns:
        Whether the event was appended.
    """
    if outcome is None:
        push_warning(
            "[ivy-journal] clear_active_workflow called without an outcome; "
            "recording workflow_ended{outcome: unspecified} -- pass one of "
            f"{sorted(WORKFLOW_OUTCOMES - {'unspecified'})}"
        )
        outcome = "unspecified"
    elif outcome not in WORKFLOW_OUTCOMES:
        push_warning(
            f"[ivy-journal] unknown workflow outcome {outcome!r}; recording "
            f"workflow_ended{{outcome: unspecified}} -- expected one of "
            f"{sorted(WORKFLOW_OUTCOMES - {'unspecified'})}"
        )
        outcome = "unspecified"
    payload: dict = {
        "outcome": outcome,
        "workflow": active.get("workflow"),
        "last_phase": active.get("phase"),
    }
    if outcome == "expired":
        idle = _idle_seconds(active)
        if idle is not None:
            payload["idle_for_s"] = idle
    if detail:
        payload["detail"] = detail
    return append_journal_event(
        protocol_dir,
        event_type="workflow_ended",
        payload=payload,
        workflow=active.get("workflow"),
        phase=active.get("phase"),
        session_id=session_id,
    )


def get_active_workflow(protocol_dir: str) -> dict | None:
    """Read the active-workflow YAML file.

    Returns:
        Parsed dict, or None if the file does not exist, cannot be reached or
        read, or is corrupt: broken YAML, not UTF-8, nested too deeply, or a
        value that YAML cannot build (a month 99).
    """
    path = _state_dir(protocol_dir) / _ACTIVE_WORKFLOW_FILE
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except UNREADABLE_YAML:
        return None
    return data if isinstance(data, dict) else None


def stamp_workflow_session(protocol_dir: str, session_id: str) -> bool:
    """Record which Claude Code session set the current workflow.

    The active-workflow file is shared across sessions on purpose -- that is
    what lets a later session warm-resume an earlier one's workflow. It is
    therefore the wrong answer to "what is THIS session doing", and a consumer
    that treats it as such shows one session another's state. This stamp lets
    such a consumer tell the two apart; warm-resume ignores it by design.

    The stamp is applied after the write rather than during it because the real
    writer on the set path is the ``ivy_workflow_state`` MCP tool, which runs in
    a separate server process with no knowledge of the calling session. A
    PostToolUse hook does receive ``session_id``, so it stamps the file the tool
    just wrote. The MCP tool rewrites the whole mapping on each set and so drops
    this field; the hook re-adds it on the same tool call, which is why the
    field is documented as absent during that window rather than guaranteed.

    Args:
        protocol_dir: Path to the protocol directory.
        session_id: The stamping session's id. Empty or ``"unknown"`` is a
            no-op, matching the fail-closed convention of the session-activity
            flag (journaling-internals.md §11.1).

    Returns:
        True when the field was written, False on a no-op or any read/write
        failure -- callers are hooks, which must not fail a tool call to
        preserve a metadata stamp. For a file that nests too deep to be
        written back it also gives a warning; the file stays as it is.
    """
    if not session_id or session_id == "unknown":
        return False
    data = get_active_workflow(protocol_dir)
    if data is None:
        return False
    data["session_id"] = session_id
    try:
        dump_yaml_atomic(_state_dir(protocol_dir) / _ACTIVE_WORKFLOW_FILE, data)
    except OSError:
        return False
    except RecursionError as exc:
        # The parser reads nesting that the dumper cannot write back.
        push_warning(f"active-workflow flag not stamped ({type(exc).__name__}: {exc})")
        return False
    return True


def clear_active_workflow(
    protocol_dir: str,
    outcome: str | None = None,
    detail: str | None = None,
    session_id: str | None = None,
) -> bool:
    """End the active workflow: record ``workflow_ended``, then delete the flag.

    Every terminal act passes through here (or through the MCP tool's
    ``clear``, which mirrors it), so this is where the journal learns that a
    workflow is over and why. The event is written FIRST: a crash between the
    two steps then leaves a flag with a recorded end -- visible, and the next
    clear simply records a second end -- rather than a deleted flag with no
    record at all.

    Args:
        protocol_dir: Path to the protocol directory.
        outcome: Why the workflow ended -- see :data:`WORKFLOW_OUTCOMES`.
            ``None`` is recorded as ``unspecified`` with a warning.
        detail: Optional free text beside ``outcome``.
        session_id: The ending session's bare id for the ``workflow_ended``
            row's envelope; None when the caller is not the owner.

    Returns:
        Whether a ``workflow_ended`` event was written. ``False`` when there
        was no active workflow to end (nothing is recorded for a no-op clear,
        nor for a flag that cannot be read), when the append was rejected, or
        when the journal could not be reached or written. A flag that could not
        be deleted is a warning, never an error: a caller that says the
        workflow is over reads the flag again first.
    """
    active = get_active_workflow(protocol_dir)
    recorded = False
    if active:
        recorded = record_workflow_ended(
            protocol_dir, active, outcome, detail, session_id=session_id
        )
    path = _state_dir(protocol_dir) / _ACTIVE_WORKFLOW_FILE
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        push_warning(
            f"active-workflow flag not removed ({type(exc).__name__}: {exc})"
        )
    return recorded


def validate_active_workflow(
    protocol_dir: str,
    known_workflows: AbstractSet[str] | None = None,
) -> tuple[bool, str | None]:
    """Validate the ``active-workflow`` YAML file against its schema.

    The on-disk schema is five fields -- ``workflow``, ``phase``,
    ``started``, ``last_activity`` (added in commit 379dd89; the engine's
    ``set`` writes it), and ``session_id`` (added by
    :func:`stamp_workflow_session`) -- but this validator checks only the
    first three. ``last_activity`` is optional here because
    :func:`is_workflow_stale` already tolerates its absence, falling back to
    ``started`` for files written before ``last_activity`` existed;
    ``session_id`` is optional because it is absent by construction between
    the MCP tool's write and the stamping hook, and consumers are required to
    read its absence as "not mine" rather than as an error
    (journaling-contract.md §4.3). This validator has no closed field set, so
    neither addition can make a well-formed file fail validation.

    Consumer: ``hooks/scripts/workspace/detect.py`` (``_workflow_line``, the
    SessionStart workflow-state card) calls this before
    :func:`get_active_workflow`, whose None does not distinguish a corrupt
    flag from an absent one. A malformed flag therefore renders
    ``Workflow flag MALFORMED: <reason>`` instead of reading as "none
    active". An unknown workflow name counts as malformed on purpose: the
    engine warns on it too -- ``ivy_lsp/mcp/tools/workflow_state.py``
    renders it ``mode: idle``, and warm-resume will not offer it.

    Reads ``<protocol_dir>/.panther-ivy/active-workflow`` and checks:

    - File is valid YAML (``yaml.safe_load`` succeeds and yields a dict).
    - ``workflow`` is a non-empty string in the ``known_workflows`` set.
    - ``phase`` is a non-empty string.
    - ``started`` parses as ISO-8601.

    Args:
        protocol_dir: Path to the protocol directory.
        known_workflows: Optional set of accepted workflow names. When None,
            defaults to :data:`_KNOWN_WORKFLOWS` — the post-Phase-C canonical
            set of workflow names hardcoded in this module. The workflow-name
            check is skipped when the resolved set is empty.

    Returns:
        (True, None) if the file is absent (absence is valid; no active
            workflow is a normal state) or present and well-formed.
        (False, reason) if the file is malformed. ``reason`` is a
            human-readable short explanation suitable for surfacing to the
            user via AskUserQuestion.
    """
    path = _state_dir(protocol_dir) / _ACTIVE_WORKFLOW_FILE
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, NotADirectoryError):
        return True, None
    except yaml.MarkedYAMLError as exc:
        # PyYAML's own message embeds the file path; the caller already names
        # the file, and on the SessionStart card the path pushed the problem
        # itself past the line cap. Report the problem and where it is.
        mark = exc.problem_mark
        where = f" at line {mark.line + 1}, column {mark.column + 1}" if mark else ""
        return False, f"YAML parse error: {exc.problem or exc.context}{where}"
    except yaml.YAMLError as exc:
        return False, f"YAML parse error: {exc}"
    except UNREADABLE_YAML as exc:
        return False, f"could not read active-workflow file: {type(exc).__name__}: {exc}"

    if not isinstance(data, dict):
        return False, f"expected a YAML dict, got {type(data).__name__}"

    workflow = data.get("workflow")
    if not isinstance(workflow, str) or not workflow:
        return False, "missing or empty 'workflow' field"

    if known_workflows is None:
        known_workflows = _KNOWN_WORKFLOWS
    if known_workflows and workflow not in known_workflows:
        reason = (
            f"unknown workflow '{workflow}' (expected one of {sorted(known_workflows)})"
        )
        return False, reason

    phase = data.get("phase")
    if not isinstance(phase, str) or not phase:
        return False, "missing or empty 'phase' field"

    started = data.get("started")
    if not isinstance(started, str) or not started:
        return False, "missing or empty 'started' field"
    try:
        datetime.fromisoformat(started)
    except (TypeError, ValueError):
        return False, f"'started' is not a valid ISO-8601 timestamp: {started!r}"

    return True, None


def is_workflow_stale(protocol_dir: str, max_age_hours: int = 2) -> bool:
    """Check if the active workflow's last-activity timestamp exceeds *max_age_hours*.

    Returns:
        True if the workflow is stale or the timestamp cannot be parsed.
        False if within the allowed age or no active workflow exists. A
        timestamp without an offset is read as UTC.
    """
    data = get_active_workflow(protocol_dir)
    if data is None:
        return False
    # Falls back to `started` for files written before last_activity existed;
    # those age out exactly as they did before.
    idle = _idle_seconds(data)
    return idle is None or idle > max_age_hours * 3600
