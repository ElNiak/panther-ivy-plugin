#!/usr/bin/env python3
"""Observability event logger for panther-ivy-plugin hooks.

Writes structured JSON events to per-session JSONL log files.
Zero external dependencies — stdlib only (plus hook_utils).
"""

# Event schema v1 — aligned with ivy_lsp.observability.session.SessionEventLogger
# Fields: timestamp, session_id, channel, event_type, name, status, cwd
# Optional: duration_ms, call_id, payload

import os
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib.hook_utils import plugin_flag, push_warning, resolve_session_id


def _last_frame(exc: BaseException) -> str:
    """``<file>:<line>`` of the frame the exception came from, or ``unknown``.

    A local twin of ``lib/hook_utils/io.py::_last_frame``, deliberately not
    imported from it: this module is the one that must keep working when the
    observability path is what is broken, and it already imports only two
    names from ``hook_utils``. Same rendering rule, so a warning from here and
    an ``[ivy-hook] ERROR``'s ``at`` field read in one vocabulary — relative
    to ``hooks/scripts/`` when the path has a ``scripts`` component, a
    basename otherwise.
    """
    try:
        frames = traceback.extract_tb(exc.__traceback__)
        if not frames:
            return "unknown"
        frame = frames[-1]
        parts = Path(frame.filename).parts
        if "scripts" in parts:
            rendered = "/".join(parts[parts.index("scripts") + 1:])
        else:
            rendered = Path(frame.filename).name
        return f"{rendered or 'unknown'}:{frame.lineno}"
    except (OSError, ValueError, IndexError, AttributeError):
        return "unknown"


def log_event(
    event_type: str,
    session_id: str,
    payload: dict | None = None,
    *,
    channel: str = "hook",
    name: str | None = None,
    status: str = "ok",
    duration_ms: float | None = None,
    call_id: str | None = None,
) -> Path | None:
    """Append a structured JSON event to the session's hook-events.jsonl file.

    The event goes to the ``HOOK_EVENTS`` slot, which owns the path, the
    append and the rotation (5 MiB, five backups). The file name is
    deliberately not ``events.jsonl``: ivy-lsp writes its own
    ``events.jsonl`` in the same session directories, in a different format
    that this plugin never reads.

    Args:
        event_type: Hook event name (e.g. "PreToolUse", "SessionStart").
        session_id: Claude Code session identifier.
        payload: Event-specific data dict.

    Returns:
        Path to the hook-events.jsonl file, or None if logging failed.

    **A row is keyed by the payload's session, or it is not written**
    (hook-review ticket 44, from research ticket 45). ``session_id`` is what
    the hook's input carried; when that names no session (absent, empty, or
    one of the strings ``payload_session_id`` refuses), the event is filed
    nowhere -- never under the session the environment or the workspace
    session file names, which is how ``test_invalid_json`` put 176 empty-source
    SessionStart rows into a live session's record. The rule is the one
    ``output-style.md`` states for the injection ledger ("writes nothing for a
    session it cannot attribute"), and it is said, not silent: a warning names
    the event.

    Never raises, and never fails silently. A refused append is reported by
    the slot itself, under ``[ivy-side-state]``; anything that escapes the
    store is reported here under ``[ivy-observability]``. Either way the
    path that could not be written is named and the return is ``None``.

    The broad handler additionally names **this function and the frame it
    caught** (hook-review ticket 28, site 6). It is the handler of last
    resort — reached only by a failure nothing above it anticipated, which is
    exactly the kind worth locating — and its old text gave a reader neither
    the swallowing function nor a line to open.
    """
    target = f"the hook-events record for session {session_id!r}"
    try:
        if not plugin_flag("observability_enabled", "IVY_OBSERVABILITY_ENABLED", True):
            return None

        safe_session_id = resolve_session_id({"session_id": session_id} if session_id else None)

        from lib.side_state import HOOK_EVENTS, side_state

        target = f"HOOK_EVENTS for {safe_session_id}"
        # The store is the resolver: hand it the payload this call was given,
        # never the answer `resolve_session_id` already gave for it. Wrapping a
        # resolved id back into a payload shape makes `key_from_payload` True
        # for an id that came from the environment or the workspace session
        # file, and that flag is the only thing standing between this write and
        # a peer session's directory.
        store = side_state({"session_id": session_id} if session_id else None)
        if not store.key_from_payload:
            # The key would come from IVY_SESSION_ID or the workspace session
            # file -- a session this event may not belong to (see Returns).
            push_warning(
                f"[ivy-observability] {event_type} not recorded: the hook input "
                "names no session, and an ambient id is not this run's"
            )
            return None

        event: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "session_id": safe_session_id,
            "channel": channel,
            "event_type": event_type,
            "name": name or event_type,
            "status": status,
            "cwd": os.environ.get("PWD", os.getcwd()),
        }
        if duration_ms is not None:
            event["duration_ms"] = round(duration_ms, 2)
        if call_id:
            event["call_id"] = call_id
        if payload:
            event["payload"] = payload

        if not store.append_record(HOOK_EVENTS, event):
            return None
        return store.path(HOOK_EVENTS)
    except (OSError, TypeError, ValueError) as exc:
        push_warning(f"[ivy-observability] could not write {target}: {exc}")
        return None
    except Exception as exc:
        push_warning(
            f"[ivy-observability] log_event failed writing {target}: "
            f"{type(exc).__name__}: {exc} at {_last_frame(exc)}"
        )
        return None
