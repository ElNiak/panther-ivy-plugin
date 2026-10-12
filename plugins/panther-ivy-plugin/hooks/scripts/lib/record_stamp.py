"""Fill the session fields the engine leaves null on a determination, ticket or effort.

The engine is handed no session identity, so a session's act on a record writes its author
fields null: a claim's ``session_id``, the ``by`` of a note or history entry, a citation's
``attached_by``, and a determination's ``session_id`` and ``ai_stamp``. The act returns its one
timestamp (``at``), which every field it wrote carries, and the stamping hook fills exactly the
null fields that carry it. A field of another act, a peer's above all, never matches, so it is
never given this session's id; and a field already written is never rewritten, because a stamp
says who wrote the record.

The rewrite runs under the home's record lock (``locking.record_lock``), which is taken before
the journal's lock and never inside it. The engine and this module both dump with
``yaml.safe_dump(..., default_flow_style=False)``, so a rewrite changes only the stamped lines.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, NamedTuple

import yaml

from lib.workflow_state.locking import record_lock
from lib.workflow_state.record_schema import RECORD_ID_RE, RECORD_KINDS
from lib.workflow_state.schema import dump_yaml_atomic

_KIND_BY_PREFIX = {prefix: kind for kind, (prefix, _directory) in RECORD_KINDS.items()}


class RecordStampError(Exception):
    """The record could not be stamped; the message says why, and nothing was written."""


class RecordStamp(NamedTuple):
    """What one stamp did.

    Attributes:
        path: The record's file.
        sites: The fields filled, in the record's order (``claim.session_id``,
            ``notes[2].by``, ...); empty when none matched, and then nothing was written.
        record: The record as it stands after the stamp.
    """

    path: Path
    sites: tuple[str, ...]
    record: dict[str, Any]


def record_path(state_dir: Path, record_id: str) -> Path:
    """The file a record id names in a home's state directory.

    Args:
        state_dir: The home's state directory, ``<home>/.panther-ivy``.
        record_id: A determination, ticket or effort id.

    Returns:
        ``<state_dir>/<kind directory>/<id>.yaml``.

    Raises:
        RecordStampError: When the id is not a record id.
    """
    if not isinstance(record_id, str) or not RECORD_ID_RE.fullmatch(record_id):
        raise RecordStampError(f"{record_id!r} is not a record id")
    directory = RECORD_KINDS[_KIND_BY_PREFIX[record_id[:2]]][1]
    return Path(state_dir) / directory / f"{record_id}.yaml"


def _fill(item: Any, key: str, at_key: str, at: str, value: Any) -> bool:
    """Set ``item[key]`` to ``value`` when it is null and ``item[at_key]`` is the act's time."""
    if isinstance(item, dict) and item.get(at_key) == at and key in item and item[key] is None:
        item[key] = value
        return True
    return False


def _citations(citations: Any, prefix: str, at: str, session_id: str) -> list[str]:
    if not isinstance(citations, list):
        return []
    return [
        f"{prefix}[{index}].attached_by"
        for index, citation in enumerate(citations)
        if _fill(citation, "attached_by", "attached_at", at, session_id)
    ]


def _fill_record(
    record: dict[str, Any], at: str, session_id: str, ai_stamp: dict[str, Any] | None
) -> list[str]:
    """Fill the act's null session fields of one record, and name each one filled."""
    sites: list[str] = []
    if _fill(record, "session_id", "timestamp", at, session_id):
        sites.append("session_id")
    if ai_stamp is not None and _fill(record, "ai_stamp", "timestamp", at, ai_stamp):
        sites.append("ai_stamp")
    if _fill(record.get("claim"), "session_id", "at", at, session_id):
        sites.append("claim.session_id")
    for name in ("notes", "history"):
        entries = record.get(name)
        if not isinstance(entries, list):
            continue
        for index, entry in enumerate(entries):
            if _fill(entry, "by", "at", at, session_id):
                sites.append(f"{name}[{index}].by")
            if isinstance(entry, dict):
                sites += _citations(entry.get("citations"), f"{name}[{index}].citations", at, session_id)
    sites += _citations(record.get("citations"), "citations", at, session_id)
    close = record.get("close")
    if isinstance(close, dict):
        sites += _citations(close.get("citations"), "close.citations", at, session_id)
    return sites


def stamp_record(
    state_dir: Path,
    record_id: str,
    at: str,
    session_id: str,
    ai_stamp: dict[str, Any] | None = None,
) -> RecordStamp:
    """Fill the null session fields one act left on a record, under the home's record lock.

    Args:
        state_dir: The home's state directory, ``<home>/.panther-ivy``.
        record_id: The record the act wrote, as the act's result names it.
        at: The act's timestamp, as the act's result names it.
        session_id: The bare id of the session whose act it was.
        ai_stamp: A determination's AI stamp, written only into a determination whose
            ``ai_stamp`` is null; ``None`` leaves it as it is.

    Returns:
        The file, the fields filled and the record as it now stands.

    Raises:
        RecordStampError: When the id is not a record id, or the record is missing or unreadable.
        LockOrderError: When this thread already holds the journal's lock.
    """
    path = record_path(state_dir, record_id)
    kind = _KIND_BY_PREFIX[record_id[:2]]
    with record_lock(Path(state_dir)):
        try:
            record = yaml.safe_load(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise RecordStampError(f"no {kind} {record_id} at {path}") from None
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
            raise RecordStampError(f"{kind} {record_id} is unreadable: {exc}") from None
        if not isinstance(record, dict):
            raise RecordStampError(f"{kind} {record_id} is unreadable: not a mapping")
        sites = _fill_record(record, at, session_id, ai_stamp)
        if sites:
            dump_yaml_atomic(path, record)
    return RecordStamp(path, tuple(sites), record)


def ended_claim_holder(record: dict[str, Any], act: str, at: str) -> str | None:
    """The session whose claim an act ended, as the record names it.

    A release keeps the ended claim in its history entry (``displaced``); a close leaves the
    claim on the ticket beside the close. A claim the stamp never reached names no session.

    Args:
        record: A ticket, as :func:`stamp_record` returned it.
        act: The record act (``release``, ``close``; any other ends no claim).
        at: The act's timestamp.

    Returns:
        The holder's bare session id, or ``None`` when the act ended no claim or the claim
        named no session.
    """
    claim: Any = None
    if act == "release":
        for entry in record.get("history") or []:
            if isinstance(entry, dict) and entry.get("kind") == "release" and entry.get("at") == at:
                claim = entry.get("displaced")
    elif act == "close":
        close = record.get("close")
        if isinstance(close, dict) and close.get("at") == at:
            claim = record.get("claim")
    holder = claim.get("session_id") if isinstance(claim, dict) else None
    return holder if isinstance(holder, str) and holder else None


def ended_by_user(record: dict[str, Any], act: str, at: str) -> bool:
    """Whether a release or a close was the user's, as the record the act wrote says.

    Args:
        record: A ticket, as :func:`stamp_record` returned it.
        act: The record act.
        at: The act's timestamp.

    Returns:
        True when the act's release history entry, or its close, is written ``by: user``.
    """
    if act == "release":
        return any(
            isinstance(entry, dict)
            and entry.get("kind") == "release"
            and entry.get("at") == at
            and entry.get("by") == "user"
            for entry in record.get("history") or []
        )
    if act == "close":
        close = record.get("close")
        return isinstance(close, dict) and close.get("at") == at and close.get("by") == "user"
    return False
