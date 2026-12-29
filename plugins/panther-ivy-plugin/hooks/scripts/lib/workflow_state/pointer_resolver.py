"""The hooks' pointer resolver: what a citation's pointer names, read at write time.

Every citation names its store and its home, never a bare id. A record writer resolves each
pointer it cites when it writes it: :func:`resolve` reads what one pointer names and returns its
bytes, or an :class:`Unresolvable` saying why not, and never raises on a pointer, however
malformed. Hooks never import the engine, so this is the hooks' copy of the engine's resolver
(``ivy_lsp/mcp/tools/pointer_resolver.py``): the same five kinds, read the same way, with the same
reason sentences, held equal by ``tests/test_pointer_resolver_parity.py``.

- A journal row, ``{home, event_id}``: the home's live journal, then its archive. Its bytes are
  the row's payload, serialized by :func:`payload_bytes`; :func:`journal_payload` gives the
  payload itself, the copy a writer keeps beside the citation.
- A preserved output, ``{digest, size, sub_kind}``: the citing home's store, checked against both
  its digest and its size.
- A determination, ``{home, id}``: its record file, as stored.
- A file, ``{path[, commit, lines, dirty, digest]}``: the path relative to the workspace root, at
  its commit when it names one, else as it is today; a dirty file resolves only while its bytes
  still match its digest. ``lines`` is ``N`` or ``N-M``, counted from 1.
- A question row, ``{row_id, log}`` in the Question record of the session ``log`` names, or
  ``{row_id, home}`` in that home's Question history. Its bytes are the row as JSON.

Two things differ from the engine, each because a hook is not a server. A hook runs under its
writer's time budget, so a pointer it has no time left to read reads :data:`OUT_OF_TIME`. And a
session's Session folder is found by its id through the side-state package, where the engine
looks beside its own.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import yaml

from lib.side_state import side_state
from lib.workflow_state.context import (
    _JOURNAL_ARCHIVE_DIR,
    _find_protocol_testing_root,
    _state_dir,
    journal_path,
    protocol_dir_for,
)
from lib.workflow_state.record_schema import PRESERVED_DIR, PRESERVED_SUB_KINDS, RECORD_ID_RE, RECORD_KINDS
from lib.workflow_state.schema import JournalParserMissingError, JournalUnreadableError, load_entries

#: The reason a pointer carries when its writer had no time left to read it.
OUT_OF_TIME = "not resolved: the writer's time budget ran out"

_GIT_TIMEOUT_S = 1.5
_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
_LINES_RE = re.compile(r"^(\d+)(?:-(\d+))?$")
_SESSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_NAME_RE = re.compile(r"[A-Za-z0-9_-]+")
_RECORD_GLOB = "questions.jsonl*"
_HISTORY_GLOB = "askuserquestion-log.jsonl*"


class Budget(Protocol):
    """What a resolution needs of its writer's deadline."""

    def remaining(self) -> float:
        """Seconds left, never below zero."""
        ...


@dataclass(frozen=True)
class Unresolvable:
    """Why a pointer does not resolve now.

    Attributes:
        reason: One sentence.
    """

    reason: str


class _OutOfTime(Exception):
    """The writer's time budget ran out before the pointer was read."""


def payload_bytes(payload: Any) -> bytes:
    """A journal row's payload as the bytes a payload copy is compared in.

    Keys are sorted, so a copy and its row compare equal whatever order each was written in.

    Args:
        payload: The row's payload.

    Returns:
        Its YAML, UTF-8 encoded.
    """
    return yaml.safe_dump(payload, sort_keys=True, allow_unicode=True, default_flow_style=False).encode("utf-8")


def resolve(home: str, kind: str, pointer: Any, budget: Budget) -> bytes | Unresolvable:
    """Read what ``pointer`` names.

    Args:
        home: The home of the record that holds the citation; a preserved output's pointer names
            no home and is read there.
        kind: The citation's kind.
        pointer: The citation's pointer.
        budget: The writer's deadline; a pointer read past it is :data:`OUT_OF_TIME`.

    Returns:
        The bytes the pointer names, or why it does not resolve now.
    """
    if not isinstance(pointer, dict):
        return Unresolvable(f"a {kind} pointer must be a mapping; got {pointer!r}")
    try:
        _check_time(budget)
        if kind == "journal_row":
            payload = _journal_payload(pointer)
            return payload if isinstance(payload, Unresolvable) else payload_bytes(payload)
        if kind == "preserved_output":
            return _preserved_output(pointer, home)
        if kind == "determination":
            return _determination(pointer)
        if kind == "file":
            return _file(pointer, budget)
        if kind == "question_record":
            return _question_row(pointer)
    except _OutOfTime:
        return Unresolvable(OUT_OF_TIME)
    except (OSError, subprocess.SubprocessError, ValueError, JournalParserMissingError) as exc:
        if budget.remaining() <= 0:
            return Unresolvable(OUT_OF_TIME)
        return Unresolvable(f"{kind} unreadable: {_unread(exc)}")
    return Unresolvable(f"a {kind} citation names nothing a pointer can be read from")


def journal_payload(pointer: Any, budget: Budget) -> Any:
    """The payload of the journal row ``pointer`` names, as the mapping it was written.

    Args:
        pointer: A ``journal_row`` pointer, ``{home, event_id}``.
        budget: The writer's deadline.

    Returns:
        The row's payload, or an :class:`Unresolvable` saying why it was not read.
    """
    if not isinstance(pointer, dict):
        return Unresolvable(f"a journal_row pointer must be a mapping; got {pointer!r}")
    try:
        _check_time(budget)
        return _journal_payload(pointer)
    except _OutOfTime:
        return Unresolvable(OUT_OF_TIME)
    except (OSError, ValueError, JournalParserMissingError) as exc:
        return Unresolvable(f"journal_row unreadable: {_unread(exc)}")


def row_in(files: Sequence[Path], row_id: str) -> dict[str, Any] | None:
    """The first row of the JSONL ``files`` whose ``id`` is ``row_id``, or ``None``.

    Args:
        files: A Question record's or a Question history's files, rotations included.
        row_id: The row's id.

    Returns:
        The row, or ``None`` when no readable line carries the id.
    """
    for path in files:
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict) and row.get("id") == row_id:
                return row
    return None


def _unread(exc: Exception) -> str:
    """Why the target was not read; a closed one is named with what to open."""
    return what_to_open(exc) or str(exc).splitlines()[0]


def what_to_open(exc: Exception) -> str | None:
    """The closed folder or file behind an error, and the remedy.

    Args:
        exc: What the read or the listing raised, or an error raised from it.

    Returns:
        Two sentences, or None for an error of another kind.
    """
    cause = exc.__cause__ or exc
    if not (isinstance(cause, PermissionError) and cause.errno == errno.EACCES and cause.filename):
        return None
    real = os.path.realpath(cause.filename)
    # The first folder on the way that may not be entered, else the path itself.
    shut = next((f for f in reversed(Path(real).parents) if not os.access(f, os.X_OK)), real)
    return f"{shut} cannot be read or entered. Change its permissions."


def _check_time(budget: Budget) -> None:
    if budget.remaining() <= 0:
        raise _OutOfTime


def _home_state(home: Any) -> Path | Unresolvable:
    if not isinstance(home, str) or not home:
        return Unresolvable(f"the pointer names no home: {home!r}")
    root = _find_protocol_testing_root()[0]
    protocol_dir = protocol_dir_for(root, home) if root is not None and _NAME_RE.fullmatch(home) else None
    if protocol_dir is None:
        return Unresolvable(f"home {home!r} names no directory under protocol-testing/")
    return _state_dir(protocol_dir)


def _journal_payload(pointer: dict[str, Any]) -> Any:
    state = _home_state(pointer.get("home"))
    if isinstance(state, Unresolvable):
        return state
    event_id = pointer.get("event_id")
    files = [Path(journal_path(str(state.parent)))]
    archive = state / _JOURNAL_ARCHIVE_DIR
    if archive.is_dir():
        files += sorted(archive.iterdir())
    problems = []
    for path in files:
        try:
            entries = load_entries(path)
        except JournalUnreadableError as exc:
            problems.append(what_to_open(exc) or str(exc))
            continue
        for entry in entries:
            if isinstance(entry, dict) and entry.get("event_id") == event_id:
                return entry.get("payload")
    reason = f"no event {event_id} in the {pointer['home']} journal or its archive"
    if problems:
        # One closed folder keeps every file in it from being read: it is named once.
        reason += f" ({'; '.join(dict.fromkeys(problems))})"
    return Unresolvable(reason)


def _preserved_output(pointer: dict[str, Any], home: str) -> bytes | Unresolvable:
    sub_kind, digest, size = (pointer.get(k) for k in ("sub_kind", "digest", "size"))
    if sub_kind not in PRESERVED_SUB_KINDS:
        return Unresolvable(f"{sub_kind!r} is not a preserved sub-kind")
    if not (isinstance(digest, str) and _DIGEST_RE.fullmatch(digest)):
        return Unresolvable(f"{digest!r} is not a SHA-256 digest")
    state = _home_state(home)
    if isinstance(state, Unresolvable):
        return state
    path = state / PRESERVED_DIR / sub_kind / digest
    try:
        content = path.read_bytes()
    except FileNotFoundError:
        return Unresolvable(f"no preserved {sub_kind} {digest} in home {home}")
    if hashlib.sha256(content).hexdigest() != digest:
        return Unresolvable(f"the preserved {sub_kind} {digest} no longer matches its digest")
    if size != len(content):
        return Unresolvable(f"the preserved {sub_kind} {digest} holds {len(content)} bytes, its size says {size}")
    return content


def _determination(pointer: dict[str, Any]) -> bytes | Unresolvable:
    did = pointer.get("id")
    if not (isinstance(did, str) and RECORD_ID_RE.fullmatch(did) and did.startswith("d-")):
        return Unresolvable(f"{did!r} is not a determination id")
    state = _home_state(pointer.get("home"))
    if isinstance(state, Unresolvable):
        return state
    path = state / RECORD_KINDS["determination"][1] / f"{did}.yaml"
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return Unresolvable(f"no determination {did} in home {pointer['home']}")


def _git_bytes(cwd: str, budget: Budget, *args: str) -> bytes:
    _check_time(budget)
    # A child must not inherit an index or a repository a calling git process named; the
    # ceiling, which only narrows the search, is kept.
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_") or key == "GIT_CEILING_DIRECTORIES"}
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        check=True,
        timeout=min(_GIT_TIMEOUT_S, budget.remaining()),
        env=env,
    ).stdout


def _file(pointer: dict[str, Any], budget: Budget) -> bytes | Unresolvable:
    rel = pointer.get("path")
    if not isinstance(rel, str) or not rel.strip():
        return Unresolvable("the file pointer names no path")
    workspace = _find_protocol_testing_root()[1]
    target = os.path.join(workspace or "", rel)
    commit = pointer.get("commit")
    if commit:
        folder = os.path.dirname(target)
        while folder and not os.path.isdir(folder):
            folder = os.path.dirname(folder)
        top = _git_bytes(folder or ".", budget, "rev-parse", "--show-toplevel").decode().strip()
        in_repo = os.path.relpath(os.path.realpath(target), os.path.realpath(top))
        try:
            content = _git_bytes(top, budget, "show", f"{commit}:{in_repo}")
        except subprocess.CalledProcessError:
            return Unresolvable(f"no {in_repo} at commit {commit}")
    else:
        try:
            with open(target, "rb") as f:
                content = f.read()
        except FileNotFoundError:
            return Unresolvable(f"no file {rel}")
        if pointer.get("dirty") and pointer.get("digest"):
            if hashlib.sha256(content).hexdigest() != pointer["digest"]:
                return Unresolvable(f"{rel} no longer matches the digest it was cited with")
    lines = pointer.get("lines")
    if lines is None:
        return content
    match = _LINES_RE.fullmatch(str(lines).strip())
    if match is None:
        return Unresolvable(f"lines {lines!r} is not N or N-M")
    first = int(match.group(1))
    last = int(match.group(2) or first)
    every = content.splitlines(keepends=True)
    if first < 1 or last < first or last > len(every):
        return Unresolvable(f"lines {lines} are outside {rel}'s {len(every)} lines")
    return b"".join(every[first - 1 : last])


def _question_row(pointer: dict[str, Any]) -> bytes | Unresolvable:
    row_id = pointer.get("row_id")
    if "log" in pointer:
        log = pointer["log"]
        if not (isinstance(log, str) and _SESSION_RE.fullmatch(log)):
            return Unresolvable(f"{log!r} is not a session id")
        # Where a session's folder is stays the side-state package's to say.
        folder = side_state({"session_id": log}).session_folder()
        if folder is None:
            return Unresolvable(f"no Session folder for session {log}")
        files = sorted(Path(folder).glob(_RECORD_GLOB))
        where = f"the Question record of session {log}"
    else:
        state = _home_state(pointer.get("home"))
        if isinstance(state, Unresolvable):
            return state
        files = sorted(state.glob(_HISTORY_GLOB))
        where = f"the Question history of home {pointer['home']}"
    row = row_in(files, row_id) if isinstance(row_id, str) else None
    if row is None:
        return Unresolvable(f"no row {row_id} in {where}")
    return json.dumps(row, sort_keys=True, ensure_ascii=False).encode("utf-8")
