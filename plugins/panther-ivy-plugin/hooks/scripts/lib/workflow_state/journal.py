"""Journal read/write helpers.

``append_journal_event`` and ``rotate_journal`` hold ``journal_lock`` for
their whole read-modify-write sequence. journaling-contract.md §4.2 left
that open on the assumption of a single sequential writer; the assumption
does not hold. ``record/agent-dispatch.py`` fires on parallel specialist
dispatches, ``mcp/retry.py`` writes outside the ops-skill sequencing, and
the ivy-lsp MCP server writes the same file from a separate process.
Measured before the lock: four concurrent writers appending 50 events each
left 52 of 200 entries on disk.

``flock`` is advisory, so the ivy-lsp writer must take the same lock before
the cross-process half of that race is actually closed.
"""

from datetime import datetime, timezone
from typing import Callable


from lib.hook_utils import push_warning
from lib.workflow_state.context import (
    _EVENT_PAYLOAD_SCHEMA,
    _EVENT_VALUE_ENUMS,
    _FIELD_SHAPES,
    _FREE_TEXT_LIMITS,
    _JOURNAL_ARCHIVE_DIR,
    _JOURNAL_FILE,
    _OPEN_PAYLOAD_TYPES,
    _TRUNCATION_MARKER,
    _VALID_EVENT_TYPES,
    _state_dir,
)
from lib.workflow_state.locking import journal_lock
from lib.workflow_state.schema import (
    JournalUnreadableError,
    build_entry,
    dump_entries,
    load_entries,
)


def append_journal_event(
    protocol_dir: str,
    event_type: str,
    payload: dict,
    workflow: str | None,
    phase: str | None,
    session_id: str | None = None,
    *,
    skip_if: Callable[[list[dict]], bool] | None = None,
    event_id: str | None = None,
) -> bool | None:
    """Append a single event to the workflow journal.

    Args:
        protocol_dir: Path to the protocol directory.
        event_type: One of the valid event types.
        payload: Type-specific event data.
        workflow: Current workflow name (can be None for pre-activation events).
        phase: Current phase (can be None).
        session_id: The writing session's bare id for the envelope --
            ``payload_session_id(hook_input)`` at every hook call site, never
            ``resolve_session_id``'s ambient fallbacks (journal map ticket 02,
            hook-review 17). None when the writer has no payload id, or when the
            row is not this session's to claim (the stale sweep's ``expired``).
        skip_if: A precondition for an idempotent writer, called with the
            journal's entries as the read door returns them while the
            journal lock is held; when it returns True
            nothing is written. It exists because a writer's "already
            recorded?" check and its append must be ONE critical section:
            ``journal_lock`` is not reentrant, so a caller cannot wrap this
            function in it, and a check made before the call races a parallel
            run of the same writer (``record/g1-blueprint-done.py``, hook-review
            ticket 44). Keep it pure and quick; it runs under the lock.
        event_id: The row's id, for a writer that cites the row it is writing
            (the gate tally writer cites its ``gate_verdict``): minted by the
            caller with ``schema.new_event_id``, because the return value says
            only whether a row was written. None mints one here.

    Returns:
        True if the event was appended, False if the event type is invalid,
        None if ``skip_if`` declined it (nothing written).
    """
    if event_type not in _VALID_EVENT_TYPES:
        push_warning(
            f"[ivy-journal] rejected unknown event_type {event_type!r}; "
            f"add it to _VALID_EVENT_TYPES, _EVENT_PAYLOAD_SCHEMA, the ivy-lsp "
            f"copy, and journaling-contract.md §3 in one change"
        )
        return False

    schema = _EVENT_PAYLOAD_SCHEMA.get(event_type, {})
    # Presence, not truthiness: contract §3 allows a null `resumed_from`, and
    # every drift this guards against is an absent key rather than a falsy
    # value. Known blind spot: a required field that is present but empty
    # (`artifact: ""`) is not caught.
    missing = [f for f in schema.get("required", ()) if f not in payload]
    if missing:
        # Warn, then write: dropping a real event costs more diagnostically
        # than a flagged incomplete one. Producer conformance is enforced by
        # tests/test_journal_payload_shapes.py (the payload-shape oracle) and
        # the per-producer tests, not by the parity test — that test compares
        # the registry against the contract document, not against producers.
        push_warning(
            f"[ivy-journal] {event_type} payload missing required "
            f"{', '.join(missing)} (journaling-contract.md §3)"
        )

    # Undocumented-key check, layered onto the same warn-and-write treatment.
    # `_OPEN_PAYLOAD_TYPES` exempts events whose payload is deliberately
    # open-ended ad-hoc evidence rather than a closed field list; every
    # other known type is closed and an extra key is a drift signal exactly
    # like a missing required one -- never a dropped entry.
    #
    # No `allowed and` guard: a closed event type registered with an empty
    # required/optional schema (never happens today -- every registered
    # closed type has at least one required field, per journaling-contract.md
    # §3 -- but nothing prevents it) must still flag every payload key as
    # undocumented, not silently exempt itself because `allowed` is falsy.
    allowed = set(schema.get("required", ())) | set(schema.get("optional", ()))
    if event_type not in _OPEN_PAYLOAD_TYPES:
        extra = sorted(set(payload) - allowed)
        if extra:
            push_warning(
                f"[ivy-journal] {event_type} payload has undocumented "
                f"{', '.join(extra)} (journaling-contract.md §3)"
            )

    # Value check for the closed vocabularies (journal map ticket 07, ruling 2):
    # a value outside the field's set is a drift signal exactly like an
    # undocumented key -- a renamed status, a typo, an upper-cased verdict --
    # and gets the same warn-and-write treatment, never a dropped entry.
    for field, members in _EVENT_VALUE_ENUMS.get(event_type, {}).items():
        if field in payload and payload[field] not in members:
            push_warning(
                f"[ivy-journal] {event_type}.{field}={payload[field]!r} is not in "
                f"its closed vocabulary {sorted(members)} (journaling-writers.md §3)"
            )

    # Free-text caps (ticket 07, ruling 3): truncate with a visible marker on a
    # COPY of the payload, so the caller's dict is not rewritten under it.
    for field, limit in _FREE_TEXT_LIMITS.get(event_type, {}).items():
        value = payload.get(field)
        if isinstance(value, str) and len(value) > limit:
            payload = dict(payload)
            payload[field] = (
                value[: limit - len(_TRUNCATION_MARKER)] + _TRUNCATION_MARKER
            )

    # Path-shaped fields (journal map ticket 15, from 04's rulings 1-2): a
    # newline or an over-limit value is not a path. It goes into the warning
    # and the field is written as None, so the row and its gate survive while
    # no reader that treats the field as a path is handed free text.
    for field, limit in _FIELD_SHAPES.get(event_type, {}).items():
        value = payload.get(field)
        # A list-valued field (`ticket_closed.cites`) is checked per element:
        # a malformed element is nulled with a warning naming its index, and
        # the list is kept whole -- never dropped, never capped.
        if isinstance(value, list):
            checked = list(value)
            for index, element in enumerate(value):
                if not isinstance(element, str):
                    why = "not a string"
                elif "\n" in element:
                    why = "contains a newline"
                elif len(element) > limit:
                    why = f"{len(element)} characters, over the {limit} cap"
                else:
                    continue
                push_warning(
                    f"[ivy-journal] {event_type}.{field}[{index}] is malformed "
                    f"({why}) -- written as null (journaling-writers.md §3)"
                )
                checked[index] = None
            if checked != value:
                payload = dict(payload)
                payload[field] = checked
            continue
        if isinstance(value, str) and ("\n" in value or len(value) > limit):
            why = (
                "contains a newline"
                if "\n" in value
                else f"{len(value)} characters, over the {limit} cap"
            )
            push_warning(
                f"[ivy-journal] {event_type}.{field} is not path-shaped ({why}) -- "
                "written as null (journaling-writers.md §3)"
            )
            payload = dict(payload)
            payload[field] = None

    state_path = _state_dir(protocol_dir)
    state_path.mkdir(parents=True, exist_ok=True)

    journal_path = state_path / _JOURNAL_FILE
    with journal_lock(journal_path):
        try:
            entries = load_entries(journal_path)
        except JournalUnreadableError as exc:
            # Preserve the bytes rather than appending onto an assumed-empty
            # list: that path silently replaced 826 live entries with one.
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
            quarantine = journal_path.with_name(f"{journal_path.name}.corrupt-{stamp}")
            try:
                journal_path.rename(quarantine)
            except FileNotFoundError:
                # An unlocked writer (the ivy-lsp MCP server, until it mirrors
                # journal_lock) quarantined it first and started a fresh
                # journal; re-read rather than assuming empty, or this append
                # would discard the entry that writer just made.
                entries = load_entries(journal_path)
            else:
                push_warning(
                    f"[ivy-journal] {exc}; moved to {quarantine.name} and "
                    f"started a fresh journal -- recover it by hand"
                )
                entries = []
        # A quarantined journal reaches here as [], so the precondition sees an
        # empty journal and the append goes ahead -- the fresh file holds nothing.
        if skip_if is not None and skip_if(entries):
            return None
        entries.append(
            build_entry(event_type, payload, workflow, phase, session_id, event_id=event_id)
        )
        dump_entries(journal_path, entries)

    return True


def get_journal_entries(protocol_dir: str, last_n: int = 20) -> list[dict]:
    """Read the last N entries from the workflow journal.

    Args:
        protocol_dir: Path to the protocol directory.
        last_n: Number of recent entries to return.

    Returns:
        List of journal entry dicts, newest last.
    """
    journal_path = _state_dir(protocol_dir) / _JOURNAL_FILE
    try:
        entries = load_entries(journal_path)
    except JournalUnreadableError as exc:
        # The orchestrator's warm-resume path reads this. Returning [] in
        # silence made a corrupt journal indistinguishable from a fresh one,
        # so a session would cold-start and never learn why.
        push_warning(f"[ivy-journal] journal unreadable, treating as empty: {exc}")
        return []
    return entries[-last_n:] if last_n < len(entries) else entries


def rotate_journal(protocol_dir: str, max_entries: int = 200) -> None:
    """Archive oldest entries when journal exceeds max_entries.

    Moves the oldest half to ``journal-archive/YYYY-MM-DD.yaml``.

    Args:
        protocol_dir: Path to the protocol directory.
        max_entries: Threshold to trigger rotation.
    """
    journal_path = _state_dir(protocol_dir) / _JOURNAL_FILE
    # The whole split is one critical section: an append landing between the
    # read and the truncate would be archived and dropped in the same breath.
    with journal_lock(journal_path):
        try:
            entries = load_entries(journal_path)
        except JournalUnreadableError as exc:
            # Rotation is maintenance, not a write path. Leave an unreadable
            # journal exactly as it is so append_journal_event can quarantine
            # the bytes; rotating it here would consume that input.
            push_warning(f"[ivy-journal] skipping rotation: {exc}")
            return
        if len(entries) <= max_entries:
            return

        split_at = len(entries) // 2
        archive_entries = entries[:split_at]
        keep_entries = entries[split_at:]

        archive_dir = _state_dir(protocol_dir) / _JOURNAL_ARCHIVE_DIR
        archive_dir.mkdir(parents=True, exist_ok=True)
        archive_name = datetime.now(timezone.utc).strftime("%Y-%m-%d") + ".yaml"
        archive_path = archive_dir / archive_name

        try:
            existing_archive = load_entries(archive_path)
        except JournalUnreadableError as exc:
            push_warning(f"[ivy-journal] skipping rotation: {exc}")
            return

        # Archive first, truncate second, both through the atomic writer. A
        # crash between the two leaves the archived half present in both
        # files -- visible and recoverable by hand rather than lost. Nothing
        # detects or de-duplicates that; a length check cannot see it.
        dump_entries(archive_path, existing_archive + archive_entries)
        dump_entries(journal_path, keep_entries)
