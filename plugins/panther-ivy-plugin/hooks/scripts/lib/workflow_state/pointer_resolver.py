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

Like the engine, it takes no record through a link that leads out of a protocol's own store, or of
the workspace when the repository brought the link along, and hands git a commit's id only.

Three things differ from the engine, each because a hook is not a server. A hook runs under its
writer's time budget, so a pointer it has no time left to read reads :data:`OUT_OF_TIME`. And a
session's Session folder is found by its id through the side-state package, where the engine
looks beside its own. And a hook resolves only the pointers that its own act names, whose file may
lie anywhere, as it may for a call to the engine; the engine also reads the ones that a stored
record holds, and of those it refuses a file outside the workspace.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, TypeVar

import yaml

from lib.brought_links import brought_link_out
from lib.git_env import GitFailed, read_git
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
_COMMIT_ID = re.compile(r"[0-9A-Fa-f]{4,64}")
_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
_LINES_RE = re.compile(r"^(\d+)(?:-(\d+))?$")
_SESSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_NAME_RE = re.compile(r"[A-Za-z0-9_-]+")
_RECORD_GLOB = "questions.jsonl*"
_HISTORY_GLOB = "askuserquestion-log.jsonl*"

_PROTOCOLS = "protocol-testing"
#: The two folders in which a protocol's own files are kept.
_STORES = frozenset({".ivy-index", ".panther-ivy"})
_Path = TypeVar("_Path", str, Path)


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


class LeadsOut(OSError):
    """A path leads out of the folder that it has to stay in; the text says how."""

    def __init__(self, why: str) -> None:
        """Keep the reason, a clause, as the error's own text."""
        super().__init__(errno.EPERM, why)

    def __str__(self) -> str:
        """Return the reason alone, without the number of the error."""
        return str(self.strerror)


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


def row_in(files: Iterable[Path], row_id: str) -> dict[str, Any] | None:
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


def way_out(path: str) -> str | None:
    """Say how a path below one of a protocol's two stores leaves that store.

    The engine's rule, ``ivy_lsp/infra/utils/protocol_store.py``.

    Args:
        path: The path of a store, or of a file or folder in one. It need not exist.

    Returns:
        A clause that names the link and where it leads. None when the path stays in the store, and
        for a path that lies in no store.
    """
    parts = os.path.abspath(path).split(os.sep)
    below = next((i for i in reversed(range(len(parts))) if parts[i] in _STORES), None)
    if below is None:
        return None
    place = os.sep.join(parts[:below]) or os.sep
    brought = _brought_away(place)
    if brought is not None:
        return brought
    store = os.path.join(os.path.realpath(place), parts[below])
    for name in parts[below:]:
        place = os.path.join(place, name)
        # Asked of each folder on the way, so that the text names the link itself.
        real = os.path.realpath(place)
        if real != store and not real.startswith(os.path.join(store, "")):
            return f"{place} is a link that leads out of the protocol's own {parts[below]}, to {real}"
    return None


def _brought_away(protocol_dir: str) -> str | None:
    """Say how the repository leads a protocol's folder out of the workspace, if so."""
    root, name = os.path.split(protocol_dir)
    if os.path.basename(root) == _PROTOCOLS:
        root, name = os.path.dirname(root), os.path.join(_PROTOCOLS, name)
    found = brought_link_out(root, name)
    if found is None:
        return None
    link, what = found
    return f"{link}, {what}, leads out of the workspace, to {os.path.realpath(link)}"


def in_its_protocol(path: _Path) -> _Path:
    """Give back a path once it is seen to stay in its protocol's store.

    Args:
        path: As :func:`way_out` takes it.

    Returns:
        The path as it was given.

    Raises:
        LeadsOut: The path leaves the store through a link, or the workspace through one that the
            repository brought along.
    """
    why = way_out(str(path))
    if why is not None:
        raise LeadsOut(why)
    return path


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
        files += sorted(in_its_protocol(archive).iterdir())
    problems = []
    for path in files:
        try:
            entries = load_entries(in_its_protocol(path))
        except LeadsOut as exc:
            problems.append(f"cannot read journal at {path}: {exc}")
            continue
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
        content = in_its_protocol(path).read_bytes()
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
        return in_its_protocol(path).read_bytes()
    except FileNotFoundError:
        return Unresolvable(f"no determination {did} in home {pointer['home']}")


def _git_bytes(cwd: str, budget: Budget, *args: str) -> bytes:
    _check_time(budget)
    try:
        return read_git(cwd, *args, timeout=min(_GIT_TIMEOUT_S, budget.remaining()))
    except GitFailed:
        _check_time(budget)
        raise


def commit_fault(commit: object) -> str | None:
    """Say why a value is not the id of a commit; None when git may be asked for it.

    Args:
        commit: What a citation gives as its commit.

    Returns:
        The reason, or None.
    """
    if isinstance(commit, str) and _COMMIT_ID.fullmatch(commit):
        return None
    return f"{commit!r} is not a commit id (4 to 64 hexadecimal digits)"


def _file(pointer: dict[str, Any], budget: Budget) -> bytes | Unresolvable:
    rel = pointer.get("path")
    if not isinstance(rel, str) or not rel.strip():
        return Unresolvable("the file pointer names no path")
    workspace = _find_protocol_testing_root()[1]
    target = os.path.join(workspace or "", rel)
    commit = pointer.get("commit")
    if commit:
        target = os.path.realpath(target)
        fault = commit_fault(commit)
        if fault is not None:
            return Unresolvable(fault)
        folder = os.path.dirname(target)
        while folder and not os.path.isdir(folder):
            folder = os.path.dirname(folder)
        top = _git_bytes(folder or ".", budget, "rev-parse", "--show-toplevel").decode().strip()
        in_repo = os.path.relpath(target, os.path.realpath(top))
        try:
            content = _git_bytes(top, budget, "show", "--end-of-options", f"{commit}:{in_repo}")
        except GitFailed as exc:
            return Unresolvable(f"no {in_repo} at commit {commit} ({exc})")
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


def _led_out_by_the_repository(path: Path, root: str) -> str | None:
    """Say how a link that the repository holds leads a path out of the workspace.

    None when no such link does, and for a path that does not lie in the workspace.
    """
    if not root:
        return None
    real = os.path.realpath(root)
    # The path can name the workspace in another way than *root* does.
    top = next((up for up in path.parents if os.path.realpath(up) == real), None)
    if top is None:
        return None
    found = brought_link_out(str(top), str(path.relative_to(top)))
    if found is None:
        return None
    link, what = found
    return f"it leads out of the workspace through {os.path.relpath(link, top)}, {what}"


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
        for path in (Path(folder), *files):
            why = _led_out_by_the_repository(path, _find_protocol_testing_root()[1] or "")
            if why is not None:
                return Unresolvable(f"{where} is not read: {why}")
    else:
        state = _home_state(pointer.get("home"))
        if isinstance(state, Unresolvable):
            return state
        files = sorted(state.glob(_HISTORY_GLOB))
        where = f"the Question history of home {pointer['home']}"
    row = row_in(map(in_its_protocol, files), row_id) if isinstance(row_id, str) else None
    if row is None:
        return Unresolvable(f"no row {row_id} in {where}")
    return json.dumps(row, sort_keys=True, ensure_ascii=False).encode("utf-8")
