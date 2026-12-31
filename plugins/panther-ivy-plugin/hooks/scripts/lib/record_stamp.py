"""Fill the session fields the engine leaves null on a determination, ticket or effort.

The engine is handed no session identity, so a session's act on a record writes its author
fields null: a claim's ``session_id``, the ``by`` of a note or history entry, a citation's
``attached_by``, and a determination's ``session_id`` and ``ai_stamp``. The act returns its one
timestamp (``at``), which every field it wrote carries, and the stamping hook fills exactly the
null fields that carry it. A field of another act, a peer's above all, never matches, so it is
never given this session's id; and a field already written is never rewritten, because a stamp
says who wrote the record.

An act cites a question row by its row id alone when it cannot name the session whose Question
record holds it, as a user's act citing the user's answer does: the engine cannot. The stamp
completes such a pointer of this act, one naming neither ``log`` nor ``home``, with ``log``, the
session's id, and resolves it then through the hooks' resolver; a row that is not there is kept,
marked ``unresolved`` with the reason, and named in :attr:`RecordStamp.unresolved`.

An act can write records besides the one its result names: a supersession's entry on each
determination it supersedes, and a withdrawal's reopen entry on the question ticket it reopened.
Those are stamped in the same pass (``also``), by the same rule; one that cannot be read is named
in :attr:`RecordStamp.skipped` and never holds the act's own record back.

The rewrite runs under the home's record lock (``locking.record_lock``), held once for every record
the pass stamps, which is taken before the journal's lock and never inside it. The engine and this module both dump with
``yaml.safe_dump(..., default_flow_style=False)``, so a rewrite changes only the stamped lines.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any, NamedTuple

import yaml

from lib.workflow_state.locking import record_lock
from lib.workflow_state.pointer_resolver import Unresolvable, resolve
from lib.workflow_state.record_schema import RECORD_ID_RE, RECORD_KINDS
from lib.workflow_state.record_writer import Deadline
from lib.workflow_state.schema import UNREADABLE_YAML, dump_yaml_atomic, leads_nowhere

_KIND_BY_PREFIX = {prefix: kind for kind, (prefix, _directory) in RECORD_KINDS.items()}

#: The time one stamp gives the question rows it completes.
_RESOLVE_BUDGET_S = 2.0


class RecordStampError(Exception):
    """The record could not be stamped; the message says why, and nothing was written."""


class RecordStamp(NamedTuple):
    """What one stamp did.

    Attributes:
        path: The record's file.
        sites: The fields filled, in the record's order (``claim.session_id``,
            ``notes[2].by``, ...); empty when none matched, and then nothing was written.
        record: The record as it stands after the stamp.
        unresolved: ``<citation site>: <reason>`` for each question row the stamp completed and
            could not find; each is also marked on its citation.
        also: What the same pass did to each other record the act wrote, in the order named.
        skipped: ``(record id, why)`` for each other record the pass could not stamp.
    """

    path: Path
    sites: tuple[str, ...]
    record: dict[str, Any]
    unresolved: tuple[str, ...] = ()
    also: tuple[RecordStamp, ...] = ()
    skipped: tuple[tuple[str, str], ...] = ()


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


def _completes_question(citation: Any, at: str, session_id: str) -> bool:
    """Write ``log`` into this act's question-record pointer that names no session and no home."""
    if not (
        isinstance(citation, dict)
        and citation.get("attached_at") == at
        and citation.get("kind") == "question_record"
        and "unresolved" not in citation
    ):
        return False
    pointer = citation.get("pointer")
    if not isinstance(pointer, dict) or {"log", "home"} & set(pointer):
        return False
    pointer["log"] = session_id
    return True


class _Pass(NamedTuple):
    """One stamp's walk over a record: its act, its session, its budget and what did not resolve."""

    at: str
    session_id: str
    budget: Deadline
    unresolved: list[str]


def _citations(citations: Any, prefix: str, walk: _Pass) -> list[str]:
    if not isinstance(citations, list):
        return []
    sites: list[str] = []
    for index, citation in enumerate(citations):
        site = f"{prefix}[{index}]"
        if _fill(citation, "attached_by", "attached_at", walk.at, walk.session_id):
            sites.append(f"{site}.attached_by")
        if _completes_question(citation, walk.at, walk.session_id):
            sites.append(f"{site}.pointer.log")
            got = resolve("", "question_record", citation["pointer"], walk.budget)
            if isinstance(got, Unresolvable):
                citation["unresolved"] = got.reason
                walk.unresolved.append(f"{site}: {got.reason}")
    return sites


def _fill_record(record: dict[str, Any], walk: _Pass, ai_stamp: dict[str, Any] | None) -> list[str]:
    """Fill the act's null session fields of one record, and name each one filled."""
    at, session_id = walk.at, walk.session_id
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
                sites += _citations(entry.get("citations"), f"{name}[{index}].citations", walk)
    sites += _citations(record.get("citations"), "citations", walk)
    sites += _citations(record.get("opened_citations"), "opened_citations", walk)
    sites += _citations(record.get("closed_citations"), "closed_citations", walk)
    deferral = record.get("deferral")
    if isinstance(deferral, dict):
        sites += _citations(deferral.get("citations"), "deferral.citations", walk)
    close = record.get("close")
    if isinstance(close, dict):
        sites += _citations(close.get("citations"), "close.citations", walk)
    return sites


def _stamp_one(
    state_dir: Path, record_id: str, walk: _Pass, ai_stamp: dict[str, Any] | None
) -> RecordStamp:
    """Stamp one record with a walk of its own; the caller holds the record lock."""
    path = record_path(state_dir, record_id)
    kind = _KIND_BY_PREFIX[record_id[:2]]
    try:
        record = yaml.safe_load(path.read_text(encoding="utf-8"))
    except UNREADABLE_YAML as exc:
        # As ``record_writer.read_record`` reads it: a record behind a link that leads
        # nowhere cannot be read; it is not missing. Such a link in the state folder's own
        # place never gets here: the record lock, taken before, fails on it.
        if isinstance(exc, FileNotFoundError) and not any(
            leads_nowhere(p) for p in (path.parent, path)
        ):
            raise RecordStampError(f"no {kind} {record_id} at {path}") from None
        raise RecordStampError(
            f"{kind} {record_id} is unreadable: {type(exc).__name__}: {exc}"
        ) from None
    if not isinstance(record, dict):
        raise RecordStampError(f"{kind} {record_id} is unreadable: not a mapping")
    sites = _fill_record(record, walk, ai_stamp)
    if sites:
        try:
            dump_yaml_atomic(path, record)
        except OSError as exc:
            raise RecordStampError(
                f"{kind} {record_id} cannot be written: {type(exc).__name__}: {exc}"
            ) from None
    return RecordStamp(path, tuple(sites), record, tuple(walk.unresolved))


def stamp_record(
    state_dir: Path,
    record_id: str,
    at: str,
    session_id: str,
    ai_stamp: dict[str, Any] | None = None,
    also: Sequence[str] = (),
) -> RecordStamp:
    """Fill the null session fields one act left on its records, under the home's record lock.

    Args:
        state_dir: The home's state directory, ``<home>/.panther-ivy``.
        record_id: The record the act wrote, as the act's result names it.
        at: The act's timestamp, as the act's result names it.
        session_id: The bare id of the session whose act it was.
        ai_stamp: A determination's AI stamp, written only into the record ``record_id`` names
            and only when its ``ai_stamp`` is null; ``None`` leaves it as it is.
        also: The other records the act wrote, as its result names them: the determinations
            it superseded, the question ticket it reopened. Each is stamped in the same hold.

    Returns:
        The file, the fields filled and the record as it now stands, with the same for each
        record in ``also`` the pass could read, and the reason for each it could not.

    Raises:
        RecordStampError: When ``record_id`` is not a record id, its record is missing or
            unreadable, or it or the lock beside it cannot be written; the records in ``also``
            are then left as they are.
        LockOrderError: When this thread already holds the journal's lock.
    """
    budget = Deadline(_RESOLVE_BUDGET_S)
    others: list[RecordStamp] = []
    skipped: list[tuple[str, str]] = []
    try:
        with record_lock(Path(state_dir)):
            primary = _stamp_one(
                Path(state_dir), record_id, _Pass(at, session_id, budget, []), ai_stamp
            )
            for other_id in also:
                try:
                    walk = _Pass(at, session_id, budget, [])
                    others.append(_stamp_one(Path(state_dir), other_id, walk, None))
                except RecordStampError as exc:
                    skipped.append((other_id, str(exc)))
    except OSError as exc:
        # The lock's own: a record's read or write that fails is a RecordStampError already.
        raise RecordStampError(
            f"the record lock of {state_dir} cannot be taken: {type(exc).__name__}: {exc}"
        ) from None
    return primary._replace(also=tuple(others), skipped=tuple(skipped))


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
