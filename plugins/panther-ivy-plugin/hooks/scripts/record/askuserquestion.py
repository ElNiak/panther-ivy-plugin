#!/usr/bin/env python3
"""PostToolUse hook on the ``AskUserQuestion`` matcher: log every Q-and-A.

Captures the question text, options, and user answer for each
``AskUserQuestion`` tool call so the user can audit which questions were
asked and how they were answered.

Storage:

  * **The row**: one JSONL row appended to ``questions.jsonl`` in the
    session's Session folder, whatever workflow the session is running. The
    side-state package says where that folder is (the observability
    override, else the workspace root, else the temp fallback); this hook
    owns the file's name, the row's shape and the rotation. The row is
    written whatever the observability switch says.
  * **A payload that names no session**: nothing is written, and the system
    message says so. The row is never filed under an id the environment
    named, which can be another session's.
  * **When a workflow is active**: also append a
    ``progress{kind: "question_answered"}`` event to the workflow journal
    via ``append_journal_event``, and only once the row is written, so the
    journal never points at a row that does not exist. The journal entry
    omits the question text — only counts and the row's id — so the YAML
    stays compact; the full content is the row with that id.

Subagents do not normally have ``AskUserQuestion`` in their tool allowlist,
so this hook captures essentially every user-facing question without any
subagent-aware special-casing. The hook does check ``tool_name`` exactly
to remain inert for any non-AskUserQuestion invocation.

Always exits 0. The hook is informational; failing the tool call would
discard a user response.
"""

from __future__ import annotations

import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (  # noqa: E402
    emit_hook_output,
    emit_noop,
    read_stdin,
    run_hook_main,
)
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.side_state import rotate_log, side_state  # noqa: E402
from lib.workflow_state import (  # noqa: E402
    WorkflowContext,
    append_journal_event,
)

_LOG_FILENAME = "questions.jsonl"

#: The bound the record-durability append-logs already carry. The Question
#: record is not a side-state slot -- no hook reads it back, and this hook
#: owns its name, its rows and its rotation -- so no slot bounds it, and the
#: files it replaced reached 2.90 MB across three with nothing bounding them.
#: ``rotate_log`` lends it the one rotation implementation instead of a second
#: copy living here.
_LOG_MAX_BYTES = 5 * 1024 * 1024
_LOG_BACKUPS = 5


def _build_record(
    *,
    session_id: str,
    questions: list[dict[str, Any]],
    answers: dict[str, Any],
    annotations: dict[str, Any] | None,
    ctx: WorkflowContext | None,
    record_id: str,
) -> dict[str, Any]:
    """Shape a single JSONL record. Order is stable for diff-friendly output.

    ``session_id`` is the payload's, never an ambient id: a payload that
    names no session writes no row at all.
    """
    record: dict[str, Any] = {
        "id": record_id,
        "ts": datetime.now(timezone.utc).isoformat(),
        "session_id": session_id,
        "questions": questions,
        "answers": answers,
        "active_workflow": ctx is not None,
    }
    if ctx is not None:
        record["workflow"] = ctx.workflow
        record["phase"] = ctx.phase
        record["protocol_dir"] = ctx.protocol_dir
    if annotations:
        record["annotations"] = annotations
    return record


def _append_jsonl(folder: Path, record: dict[str, Any]) -> tuple[Path, str | None]:
    """Append the record to ``<folder>/questions.jsonl``.

    Creates ``folder`` if it does not exist and rotates the log first, so
    the file the record lands in is inside :data:`_LOG_MAX_BYTES`.

    This returned a bare ``Path | None`` until hook-review ticket 29, and the
    caller rendered a ``None`` as ``recorded ... to (no log dir)`` — the same
    words it used when no directory could be resolved. Two unrelated
    outcomes, one message, and the message claimed a record either way. The
    path is therefore returned **whether or not the write succeeded**, so a
    failure can name the file it could not write.

    Args:
        folder: The session's Session folder. Need not exist.
        record: One JSONL record.

    Returns:
        ``(log_path, error)`` — ``error`` is None on success, else the
        ``OSError``'s text. The hook never fails the tool call, so the error
        is reported through the system message rather than raised.
    """
    log_path = folder / _LOG_FILENAME
    try:
        folder.mkdir(parents=True, exist_ok=True)
        rotate_log(log_path, max_bytes=_LOG_MAX_BYTES, backups=_LOG_BACKUPS)
        line = json.dumps(record, sort_keys=True, ensure_ascii=False)
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
        return log_path, None
    except OSError as exc:
        return log_path, str(exc)


def _journal_question_answered(
    *,
    ctx: WorkflowContext,
    record_id: str,
    question_count: int,
    answer_count: int,
    session_id: str | None = None,
) -> bool:
    """Append a compact ``progress{kind: question_answered}`` journal event.

    Returns:
        True when the event was appended; False when the journal rejected it.
        The caller must not report a write it did not make.
    """
    return append_journal_event(
        ctx.protocol_dir,
        event_type="progress",
        payload={
            "kind": "question_answered",
            "record_id": record_id,
            "question_count": question_count,
            "answer_count": answer_count,
        },
        workflow=ctx.workflow,
        phase=ctx.phase,
        session_id=session_id,
    )


def main() -> None:
    data = read_stdin()
    tool_name = data.get("tool_name", "")
    if tool_name != "AskUserQuestion":
        emit_noop("PostToolUse", f"non-AskUserQuestion tool ({tool_name or 'unknown'})")
        return

    tool_input = data.get("tool_input", {}) or {}
    tool_response = data.get("tool_response", {}) or {}
    if not isinstance(tool_input, dict) or not isinstance(tool_response, dict):
        emit_noop("PostToolUse", "AskUserQuestion payload shape unexpected")
        return

    questions = tool_input.get("questions") or []
    if not isinstance(questions, list):
        questions = []
    answers = tool_response.get("answers") or {}
    if not isinstance(answers, dict):
        answers = {}
    annotations = tool_response.get("annotations")
    if annotations is not None and not isinstance(annotations, dict):
        annotations = None
    qcount = len(questions)
    acount = len(answers)

    # Session-scoped: the question was asked of, and answered by, THIS session's
    # user. Resolving through workspace-global `active_group` would stamp the
    # row with, and file its journal pointer under, whichever protocol a peer
    # session last selected.
    #
    # The payload's session, computed once (hook-review ticket 47). The record
    # took an ambient id from `resolve_session_id` -- a peer's -- and the lookup
    # took `data.get("session_id") or None`, which keeps a literal "unknown" as
    # an id. With no session nothing is written (the user's ruling), and the
    # line says so. The handle refuses such a payload as well; this is the
    # writer's own check, the one every record writer makes.
    session_id = payload_session_id(data)
    folder = side_state(data).session_folder() if session_id is not None else None
    if session_id is None or folder is None:
        emit_hook_output(
            "PostToolUse",
            system_message=(
                f"[ivy-question] {qcount} question(s), {acount} answer(s) "
                "NOT recorded (the hook input names no session)"
            ),
        )
        return

    ctx = WorkflowContext.current(session_id=session_id)
    record_id = uuid.uuid4().hex[:12]
    record = _build_record(
        session_id=session_id,
        questions=questions,
        answers=answers,
        annotations=annotations,
        ctx=ctx,
        record_id=record_id,
    )

    log_path, write_error = _append_jsonl(folder, record)
    if write_error is not None:
        # NOT the T1 `recorded` template, deliberately: T1 says a record was
        # persisted and cites where. Nothing was persisted here, so the line
        # leads with the failure and names the file it could not write. No
        # pointer is journalled either: it would point at a row that is not
        # there.
        emit_hook_output(
            "PostToolUse",
            system_message=(
                f"[ivy-question] JSONL write FAILED at {log_path}: {write_error} — "
                f"{qcount} question(s), {acount} answer(s) NOT recorded "
                f"(id={record_id})"
            ),
        )
        return

    journalled = True
    if ctx is not None:
        journalled = _journal_question_answered(
            ctx=ctx,
            record_id=record_id,
            question_count=qcount,
            answer_count=acount,
            session_id=session_id,
        )

    # The JSONL record is the claim here; the journal pointer is separate and
    # can fail on its own, so a rejection must not hide behind a success line.
    journal_note = "" if journalled else " -- journal pointer REJECTED"
    emit_hook_output(
        "PostToolUse",
        system_message=(
            f"[ivy-question] recorded {qcount} question(s), {acount} answer(s) "
            f"to {log_path} (id={record_id}){journal_note}"
        ),
    )


if __name__ == "__main__":
    run_hook_main("PostToolUse", main)
