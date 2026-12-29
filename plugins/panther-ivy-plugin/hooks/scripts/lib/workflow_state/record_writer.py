"""The hooks' writer of a home's records: determinations, question tickets and their amendments.

The engine's record action writes the model's and a tool's determinations and every ticket act a
session makes (``ivy_lsp/mcp/tools/record.py``). A user's determination is the question
recorder's, and a gate's the gate tally writer's; both are hooks, and hooks never import the
engine, so this module is the hooks' copy of the same rules: the record shapes of
``record_schema.py``, the same citation pointers, the same heads-only and authority checks for a
supersession, and the same reopen-or-open for a withdrawal. A hook knows its session, so it writes
the session id and the AI stamp itself; no stamping hook runs after it.

**One hold, several records.** :func:`record_hold` takes the home's record lock once and yields a
:class:`Hold`; every writer here takes that hold and never locks for itself, so a caller can write
one determination, a question ticket, or several tickets under one lock. A record is written
through a temporary file and a rename, and the journal row a write owes (a ``decision`` pointer
row, a ``ticket_opened`` or ``ticket_closed`` row) is appended inside the same hold, after the
record file: the record lock is always taken before the journal's, and never while the journal's is
held. A row that fails is a warning on the hold and does not undo the record, which is the record.

**What a cited AI output owes.** A determination that cites a preserved AI output carries all
five certification checks: each check its writer cites, under each check's fixed runners, and
``not verified: not run at settling`` for the rest; beside the AI output, a prompt citation, or
one marked not preserved when none is cited. :func:`check_citations` takes a framed check under
the same rules as the engine's record action, and :func:`write_determination` adds what is owed.

**What is refused.** A writer raises :class:`RecordRefused` before it writes anything that the
act cannot write whole: an unknown decider, a supersession target that is not a head of this home
or that the decider may not supersede, a withdrawal or a correction the authority rule does not
allow, a withdrawal in a home whose tickets folder cannot be listed. The caller says so on its line.

**A subject's file is stored in one form.** Every write of a subject (a determination, its gap
tickets, a ticket, the question a withdrawal opens, a correction) places the subject's ``file``
through :mod:`lib.workflow_state.workspace_file`: relative to the Workspace root under it, absolute
outside it, a file given in another form placed from its candidates, and one no candidate names
written as given. :func:`place_file_citations` does the same for a ``file`` citation's ``path``,
through the resolver. A correction stamps the new subject again and keeps the stamp it displaced.

**Every pointer is resolved when it is written.** :func:`resolve_citations` reads what each
citation names through the hooks' resolver (``pointer_resolver.py``): one that does not resolve,
or that the writer had no time left to read, is kept, marked ``unresolved`` with the reason and
warned about on the hold, and the record is still written; a journal-row citation keeps a copy of
the row's payload as it was when cited.

**Finding a home and a cited row.** :func:`resolve_home` gives the home a write goes to (the one
named, else the one whose workflow flag the session owns, else a reason), and
:func:`find_question_row` reads one question row by its id for a re-ask: a Question history row in
a home, or a row of another session's Question record, that session named by its id.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NamedTuple

import yaml

from lib.ai_stamp import plugin_root
from lib.plugin_snapshot import BUNDLE, snapshot_identity
from lib.side_state import side_state
from lib.workflow_state.active import get_active_workflow
from lib.workflow_state.context import (
    _find_protocol_testing_root,
    _state_dir,
    journal_destination,
    home_label,
    protocol_dir_for,
)
from lib.workflow_state.held_claims import is_closed, ticket_names
from lib.workflow_state.journal import append_journal_event
from lib.workflow_state.locking import record_lock
from lib.workflow_state.pointer_resolver import (
    Unresolvable,
    journal_payload,
    resolve,
    row_in,
    what_to_open,
)
from lib.workflow_state.record_schema import (
    CERTIFICATION_RUNNERS,
    CITATION_POINTER_KEYS,
    FORBIDDEN_RUNNER,
    NOT_RUN_AT_SETTLING,
    NOT_VERIFIED,
    PRESERVED_SUB_KINDS,
    RECORD_ID_RE,
    RECORD_KINDS,
    RECORD_SCHEMA,
    RECORD_VALUE_ENUMS,
    new_record_id,
)
from lib.workflow_state.schema import UNREADABLE_YAML, dump_yaml_atomic, leads_nowhere
from lib.workflow_state.workspace_file import place, place_subject

#: Who opens a ticket, as the ``ticket_opened`` row's closed ``by`` says it.
TICKET_OPENERS = (
    "session",
    "user",
    "question_recorder",
    "gate_tally_writer",
    "determination_writer",
    "withdrawal_writer",
)

#: A home's name and a session id: no path separator, nothing to climb out with.
_NAME_RE = re.compile(r"[A-Za-z0-9_-]+")

#: Each git call's own limit; a call never outlives the caller's deadline either.
_GIT_TIMEOUT_S = 1.5

#: The file names the Question history and a Question record are kept under, rotations included.
_HISTORY_GLOB = "askuserquestion-log.jsonl*"
_RECORD_GLOB = "questions.jsonl*"


class RecordRefused(Exception):
    """An act refused before anything was written; the message says why."""


class Home(NamedTuple):
    """A home a record is written in.

    Attributes:
        label: The protocol's name, or ``plugin`` for the plugin home.
        protocol_dir: The home's directory.
    """

    label: str
    protocol_dir: str

    @property
    def state_dir(self) -> Path:
        """The home's ``.panther-ivy`` state directory."""
        return _state_dir(self.protocol_dir)


class Deadline:
    """One time budget shared by every step that reads the disk or runs git."""

    def __init__(self, seconds: float) -> None:
        self._end = time.monotonic() + seconds

    def remaining(self) -> float:
        """Seconds left, never below zero."""
        return max(0.0, self._end - time.monotonic())

    @property
    def spent(self) -> bool:
        """Whether no time is left."""
        return self.remaining() <= 0.0


@dataclass
class Hold:
    """One hold of a home's record lock, and what every write inside it carries.

    Attributes:
        home: The home held.
        session_id: The writing session's id, written into every record and row.
        workflow: The workflow a record and its rows are filed under.
        phase: That workflow's phase.
        now: The hold's one timestamp, carried by everything written in it.
        warnings: What did not land and did not refuse the act, in words for the line.
    """

    home: Home
    session_id: str | None
    workflow: str | None
    phase: str | None
    now: str
    warnings: list[str] = field(default_factory=list)


class Determined(NamedTuple):
    """What a determination write wrote.

    Attributes:
        determination_id: The new determination.
        superseded_ids: The heads it superseded.
        gap_ticket_ids: One question ticket per gap.
    """

    determination_id: str
    superseded_ids: list[str]
    gap_ticket_ids: list[str]


# ---------------------------------------------------------------------------
# The home
# ---------------------------------------------------------------------------


def resolve_home(named: str | None, session_id: str | None) -> Home | str:
    """The home a record goes to: the one named, else the one whose flag the session owns.

    There is no fallback to the plugin home or to the workspace setting.

    Args:
        named: A protocol name or ``plugin``, as the asker wrote it, or ``None``.
        session_id: The payload's session id.

    Returns:
        The home, or a sentence saying why there is none.
    """
    root = _find_protocol_testing_root()[0]
    if root is None:
        return "no protocol-testing/ under the workspace root"
    if named is not None:
        directory = protocol_dir_for(root, named) if _NAME_RE.fullmatch(named) else None
        if directory is None:
            return f"the home {named!r} is not a protocol under protocol-testing/"
        return Home(home_label(directory), directory)
    directory = journal_destination(None, session_id) if session_id else None
    if directory is None:
        return "no home is named and this session owns no workflow flag"
    return Home(home_label(directory), directory)


# ---------------------------------------------------------------------------
# Shapes
# ---------------------------------------------------------------------------


def workspace_root() -> str | None:
    """The Workspace root a subject's file and a cited path are stored from, or ``None``."""
    return _find_protocol_testing_root()[1]


def subject_problem(value: Any) -> str | None:
    """Why a value is not a subject, ``{kind, value[, file]}``, or ``None`` when it is one.

    Args:
        value: The candidate subject.

    Returns:
        The reason in words, or ``None``.
    """
    shape = RECORD_SCHEMA["subject"]
    keys = set(value) if isinstance(value, dict) else set()
    if not (
        isinstance(value, dict)
        and set(shape["required"]) <= keys <= set(shape["required"] + shape["optional"])
        and all(isinstance(v, str) and v.strip() for v in value.values())
    ):
        return f"'subject' is {{kind, value[, file]}} with non-empty strings; got {value!r}"
    kinds = RECORD_VALUE_ENUMS["subject.kind"]
    if value["kind"] not in kinds:
        return f"'subject' kind must be one of {', '.join(kinds)}; got {value['kind']!r}"
    return None


def citation(
    kind: str,
    pointer: dict[str, Any],
    *,
    attached_at: str,
    attached_by: str | None,
    note: str | None = None,
    payload_copy: Any = None,
) -> dict[str, Any]:
    """One citation, attached at the settling moment.

    Args:
        kind: A citation kind.
        pointer: The pointer that names the cited thing's store and home.
        attached_at: When it was attached.
        attached_by: Who attached it: a session id, or ``user``.
        note: A free note beside it.
        payload_copy: For a journal row, a copy of the row's payload taken when cited.

    Returns:
        The citation as a determination stores it.
    """
    built: dict[str, Any] = {
        "kind": kind,
        "pointer": dict(pointer),
        "attached_at": attached_at,
        "attached_by": attached_by,
        "at_settling": True,
    }
    if note is not None:
        built["note"] = note
    if payload_copy is not None:
        built["payload_copy"] = payload_copy
    return built


def _pointer_problem(kind: str, pointer: dict[str, Any]) -> str | None:
    for key, value in pointer.items():
        if key == "size":
            ok = isinstance(value, int) and not isinstance(value, bool) and value >= 0
        elif key == "dirty":
            ok = isinstance(value, bool)
        else:
            ok = isinstance(value, str) and bool(value.strip())
        if not ok:
            return f"a {kind} citation's '{key}' is malformed: {value!r}"
    if kind == "determination" and not (
        RECORD_ID_RE.fullmatch(pointer["id"]) and pointer["id"].startswith("d-")
    ):
        return f"a determination citation names a determination id; got {pointer['id']!r}"
    if kind == "preserved_output" and pointer["sub_kind"] not in PRESERVED_SUB_KINDS:
        return (
            "a preserved_output citation's sub_kind must be one of "
            f"{', '.join(PRESERVED_SUB_KINDS)}; got {pointer['sub_kind']!r}"
        )
    return None


#: What an outcome names beside its check and result; a ``not verified`` reading needs none.
_OUTCOME_KEYS = ("runner", "access", "method", "pointer")
#: A check's free-text fields.
_CHECK_TEXT_KEYS = ("method", "missing", "anomaly", "diagnosis")


def _pointer_shape_problem(kind: str, pointer: Any) -> str | None:
    required, optional = CITATION_POINTER_KEYS[kind]
    if not (isinstance(pointer, dict) and required <= set(pointer) <= required | optional):
        takes = ", ".join(sorted(required))
        if optional:
            takes += f" and optionally {', '.join(sorted(optional))}"
        return f"a {kind} citation's pointer takes {takes}; got {pointer!r}"
    return _pointer_problem(kind, pointer)


def _forbidden(check: dict[str, Any]) -> bool:
    runner = check.get("runner")
    return runner is not None and runner not in CERTIFICATION_RUNNERS[check["check"]]


def _check_problem(check: Any) -> str | None:
    """Why a certification check is malformed, or None; a forbidden runner is not malformed."""
    shape = RECORD_SCHEMA["certification_check"]
    if not (isinstance(check, dict) and set(shape["required"]) <= set(check)):
        return (
            "a certification_check citation's pointer is the check: "
            f"{', '.join(shape['required'])}, and on an outcome {', '.join(_OUTCOME_KEYS)}; got {check!r}"
        )
    surplus = set(check) - set(shape["required"] + shape["optional"])
    if surplus:
        return f"a certification check takes no {', '.join(sorted(surplus))}"
    for key in ("check", "runner", "access"):
        values = RECORD_VALUE_ENUMS[f"certification_check.{key}"]
        if key in check and check[key] not in values:
            return f"a certification check's {key} must be one of {', '.join(values)}; got {check[key]!r}"
    for key in ("result", *_CHECK_TEXT_KEYS):
        if key in check and not (isinstance(check[key], str) and check[key].strip()):
            return f"a certification check's {key} is a non-empty string; got {check[key]!r}"
    names = check.get("names")
    if "names" in check and not (
        isinstance(names, list) and names and all(isinstance(n, str) and n.strip() for n in names)
    ):
        return f"a certification check's names is a non-empty list of strings; got {names!r}"
    if "pointer" in check:
        rests_on = check["pointer"]
        if not (
            isinstance(rests_on, dict)
            and set(rests_on) == {"kind", "pointer"}
            and rests_on["kind"] in CITATION_POINTER_KEYS
        ):
            return (
                "a certification check's pointer is one citation {kind, pointer} of kind "
                f"{', '.join(CITATION_POINTER_KEYS)}; got {rests_on!r}"
            )
        problem = _pointer_shape_problem(rests_on["kind"], rests_on["pointer"])
        if problem is not None:
            return problem
    if not _forbidden(check) and not check["result"].startswith(NOT_VERIFIED):
        missing = [key for key in _OUTCOME_KEYS if key not in check]
        if missing:
            return (
                f"the {check['check']} outcome {check['result']!r} names no {', '.join(missing)}: an "
                "outcome names its runner, access, method and the citation it rests on, or its "
                f"result starts {NOT_VERIFIED.strip()!r}"
            )
    return None


def _citation_problem(item: Any) -> str | None:
    if not (isinstance(item, dict) and {"kind", "pointer"} <= set(item) <= {"kind", "pointer", "note"}):
        return f"a citation is {{kind, pointer[, note]}}; got {item!r}"
    kind, pointer = item["kind"], item["pointer"]
    if kind != "certification_check" and kind not in CITATION_POINTER_KEYS:
        kinds = ", ".join([*CITATION_POINTER_KEYS, "certification_check"])
        return f"a citation's kind must be one of {kinds}; got {kind!r}"
    if "note" in item and not isinstance(item["note"], str):
        return f"a citation's note is a string; got {item['note']!r}"
    if kind == "certification_check":
        return _check_problem(pointer)
    return _pointer_shape_problem(kind, pointer)


def _is_preserved(item: dict[str, Any], sub_kind: str) -> bool:
    pointer = item.get("pointer")
    return item.get("kind") == "preserved_output" and isinstance(pointer, dict) and pointer.get("sub_kind") == sub_kind


def check_citations(
    items: Sequence[Any], *, attached_at: str, attached_by: str | None
) -> tuple[list[dict[str, Any]], list[str]]:
    """Shape-check citations as written, keeping the good ones and naming the rest.

    A malformed citation is dropped, never the record it was meant for. Whether a well-formed
    pointer resolves is checked when the record is written (:func:`resolve_citations`), and one
    that does not is kept, marked. A certification check is taken only beside a cited AI
    output; one claimed by a runner its check does not allow is kept as that runner's ``not
    verified`` reading, its claimed result dropped and named.

    Args:
        items: The citations as an asker wrote them, ``{kind, pointer[, note]}``.
        attached_at: The settling moment.
        attached_by: Who attached them.

    Returns:
        The kept citations, and ``citation N: <reason>`` for each one dropped or whose claimed
        result was not kept.
    """
    kept: list[tuple[int, dict[str, Any]]] = []
    dropped: list[str] = []
    for position, item in enumerate(items, start=1):
        problem = _citation_problem(item)
        if problem is not None:
            dropped.append(f"citation {position}: {problem}")
            continue
        pointer = item["pointer"]
        if item["kind"] == "certification_check" and _forbidden(pointer):
            name, runner = pointer["check"], pointer["runner"]
            pointer = {"check": name, "result": FORBIDDEN_RUNNER.format(runner=runner, check=name), "runner": runner}
            dropped.append(
                f"citation {position}: {pointer['result']}: {name} is run by "
                f"{' or '.join(CERTIFICATION_RUNNERS[name])} only, so the claimed result is not kept"
            )
        built = citation(
            item["kind"], pointer, attached_at=attached_at, attached_by=attached_by, note=item.get("note")
        )
        kept.append((position, built))
    if not any(_is_preserved(c, "ai_output") for _, c in kept):
        for position, c in kept:
            if c["kind"] == "certification_check":
                dropped.append(
                    f"citation {position}: a certification check is carried only by a determination "
                    "that cites a preserved AI output, and none is cited"
                )
        kept = [(position, c) for position, c in kept if c["kind"] != "certification_check"]
    return [c for _, c in kept], dropped


def _owed_beside_ai_output(hold: Hold, decider: str, citations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What a cited AI output, unresolved or not, owes beside it: a prompt citation and five checks.

    A prompt citation is added, marked not preserved, when none stands; a ``not run at settling``
    check for each of b1 to b5 that has none.
    """
    if not any(_is_preserved(c, "ai_output") for c in citations):
        return []
    owed: list[dict[str, Any]] = []
    if not any(_is_preserved(c, "prompt") for c in citations):
        prompt = citation("preserved_output", {"sub_kind": "prompt"}, attached_at=hold.now, attached_by=hold.session_id)
        why = "the framing cites no prompt" if decider == "user" else "the writer holds no prompt"
        prompt["unresolved"] = f"not preserved: {why}"
        owed.append(prompt)
    stored = {
        c["pointer"].get("check")
        for c in citations
        if c.get("kind") == "certification_check" and isinstance(c.get("pointer"), dict)
    }
    for check in RECORD_VALUE_ENUMS["certification_check.check"]:
        if check not in stored:
            owed.append(
                citation(
                    "certification_check",
                    {"check": check, "result": NOT_RUN_AT_SETTLING},
                    attached_at=hold.now,
                    attached_by=hold.session_id,
                )
            )
    return owed


#: The time a writer that names no deadline of its own gives its citations' pointers.
_RESOLVE_BUDGET_S = 3.0


def resolve_citations(
    hold: Hold, citations: Sequence[dict[str, Any]], deadline: Deadline | None = None
) -> list[dict[str, Any]]:
    """Resolve each citation's pointer now, keeping every citation.

    One that does not resolve is marked ``unresolved`` with the reason and warned about on the
    hold; one its writer already marked unresolved, a check that rests on no pointer, and a
    question-record pointer naming neither a session nor a home are left as they are. A
    certification check is resolved through the one citation it rests on, and marked on its own
    citation. A journal row that resolves gains a copy of its payload, unless its writer took one.

    Args:
        hold: The hold the citations are written under; its home is the citing home.
        citations: The citations, already shaped.
        deadline: The writer's time budget; with none, :data:`_RESOLVE_BUDGET_S` from now.

    Returns:
        A copy of each citation, resolved.
    """
    budget = deadline if deadline is not None else Deadline(_RESOLVE_BUDGET_S)
    return [_resolved(hold, dict(c), position, budget) for position, c in enumerate(citations, start=1)]


def place_file_citations(
    hold: Hold, citations: Sequence[dict[str, Any]], deadline: Deadline | None = None
) -> list[str]:
    """Store each ``file`` citation's path from the Workspace root, placing one given otherwise.

    A path is tried through the resolver, as given first, so one that resolves as given is never
    re-rooted and one at a commit is tried at that commit; then from its last
    ``protocol-testing/`` segment, then under ``protocol-testing/``. A path no candidate resolves
    is left as given, for :func:`resolve_citations` to mark. Each pointer is changed in place.

    Args:
        hold: The hold the citations are written under.
        citations: The citations, already shaped (:func:`check_citations`).
        deadline: The writer's time budget; with none, :data:`_RESOLVE_BUDGET_S` from now.

    Returns:
        ``citation N path placed from '<given>' as '<stored>'`` for each path stored otherwise
        than given.
    """
    budget = deadline if deadline is not None else Deadline(_RESOLVE_BUDGET_S)
    root = workspace_root()
    notes: list[str] = []
    for position, item in enumerate(citations, start=1):
        pointer = item.get("pointer")
        if item.get("kind") != "file" or "unresolved" in item or not isinstance(pointer, dict):
            continue
        given = pointer.get("path")
        if not isinstance(given, str) or not given.strip():
            continue

        def resolves(full: str, pointer: dict[str, Any] = pointer) -> bool:
            got = resolve(hold.home.label, "file", {**pointer, "path": full}, budget)
            return not isinstance(got, Unresolvable)

        placed = place(given, root, test=resolves)
        if placed.candidate is None:
            continue
        pointer["path"] = placed.stored
        if placed.note is not None:
            notes.append(f"citation {position} path {placed.note}")
    return notes


def _resolved(hold: Hold, citation: dict[str, Any], position: int, budget: Deadline) -> dict[str, Any]:
    if "unresolved" in citation:
        return citation
    kind, pointer, prefix = citation["kind"], citation["pointer"], ""
    if kind == "certification_check":
        rests_on = pointer.get("pointer")
        if rests_on is None:
            return citation
        kind, pointer, prefix = rests_on["kind"], rests_on["pointer"], "its pointer: "
    if kind == "question_record" and not {"log", "home"} & set(pointer):
        return citation
    if kind == "journal_row" and not prefix:
        got = journal_payload(pointer, budget)
        if not isinstance(got, Unresolvable):
            citation.setdefault("payload_copy", got)
            return citation
    else:
        got = resolve(hold.home.label, kind, pointer, budget)
        if not isinstance(got, Unresolvable):
            return citation
    citation["unresolved"] = prefix + got.reason
    hold.warnings.append(f"citation {position} ({citation['kind']}) is cited unresolved: {citation['unresolved']}")
    return citation


# ---------------------------------------------------------------------------
# The source version stamp
# ---------------------------------------------------------------------------


def _git(cwd: str, deadline: Deadline, *args: str) -> str:
    left = deadline.remaining()
    if left <= 0:
        raise subprocess.TimeoutExpired(["git", *args], 0)
    # A child must not inherit an index or a repository a calling git process named; the
    # ceiling, which only narrows the search, is kept.
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("GIT_") or key == "GIT_CEILING_DIRECTORIES"
    }
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
        timeout=min(_GIT_TIMEOUT_S, left),
        env=env,
    ).stdout.strip()


def source_stamp(subject: dict[str, Any] | None, deadline: Deadline) -> tuple[dict[str, Any], str | None]:
    """The commit and path of the subject's file, and whether it has uncommitted changes.

    A requirement tag or a file and symbol uses the file the subject names, relative to the
    workspace root (the directory holding ``protocol-testing/``); a plugin topic uses the plugin
    root. Under a session snapshot the plugin topic is the snapshot's commit, at the bundle's
    path in the plugin repository, and clean: ``git`` there would name the repository around the
    snapshot (``lib/plugin_snapshot.py``). What cannot be computed is written null, and the gap
    is returned.

    Args:
        subject: The determination's subject, or ``None``.
        deadline: The caller's time budget.

    Returns:
        The ``source_stamp`` mapping, and the gap in words or ``None``.
    """
    stamp: dict[str, Any] = {"commit": None, "path": None, "dirty": None}
    if subject is None:
        return stamp, "source stamp not computed: the determination has no subject"
    if subject["kind"] == "plugin_topic":
        snapshot = snapshot_identity(plugin_root())
        if snapshot.is_snapshot:
            if snapshot.sha is None:
                return stamp, f"source stamp not computed: {snapshot.problem}"
            return {"commit": snapshot.sha, "path": BUNDLE, "dirty": False}, None
        target = str(plugin_root())
        cwd = target
    else:
        name = subject.get("file")
        if not name:
            return stamp, f"source stamp not computed: the subject {subject['value']!r} names no file"
        workspace = _find_protocol_testing_root()[1]
        if workspace is None:
            return stamp, "source stamp not computed: no workspace root"
        target = os.path.join(workspace, name)
        cwd = os.path.dirname(target)
    if deadline.spent:
        return stamp, "source stamp not computed: the hook's deadline was spent"
    try:
        if not os.path.exists(target):
            raise FileNotFoundError(f"no such file: {target}")
        top = _git(cwd, deadline, "rev-parse", "--show-toplevel")
        path = os.path.relpath(os.path.realpath(target), os.path.realpath(top))
        stamp = {
            "commit": _git(top, deadline, "rev-parse", "HEAD"),
            "path": path,
            "dirty": bool(_git(top, deadline, "status", "--porcelain", "--", path)),
        }
    except (OSError, subprocess.SubprocessError) as exc:
        return {"commit": None, "path": None, "dirty": None}, (
            f"source stamp not computed for {target}: {exc}"
        )
    return stamp, None


# ---------------------------------------------------------------------------
# The hold, and reading and writing records inside it
# ---------------------------------------------------------------------------


@contextmanager
def record_hold(
    home: Home,
    *,
    session_id: str | None,
    workflow: str | None = None,
    phase: str | None = None,
) -> Iterator[Hold]:
    """Hold the home's record lock for one or several writes.

    Args:
        home: The home.
        session_id: The writing session's id.
        workflow: The workflow to file under; with ``phase`` both ``None``, the home's own
            workflow flag says, or nothing does.
        phase: That workflow's phase.

    Yields:
        The hold every writer here takes.

    Raises:
        LockOrderError: The calling thread already holds this lock or a journal's.
    """
    if workflow is None and phase is None:
        active = get_active_workflow(home.protocol_dir) or {}
        workflow, phase = active.get("workflow"), active.get("phase")
    with record_lock(home.state_dir):
        yield Hold(
            home=home,
            session_id=session_id,
            workflow=workflow,
            phase=phase,
            now=datetime.now(timezone.utc).isoformat(),
        )


def _record_path(hold: Hold, kind: str, rid: Any) -> Path:
    prefix, directory = RECORD_KINDS[kind]
    if not (isinstance(rid, str) and RECORD_ID_RE.fullmatch(rid) and rid.startswith(prefix)):
        raise RecordRefused(f"{rid!r} is not a {kind} id ({prefix} and 12 hex characters)")
    return hold.home.state_dir / directory / f"{rid}.yaml"


def read_record(hold: Hold, kind: str, rid: Any) -> dict[str, Any]:
    """Read one record of the held home.

    Args:
        hold: The hold.
        kind: ``determination``, ``ticket`` or ``effort``.
        rid: Its id.

    Returns:
        The record.

    Raises:
        RecordRefused: No such record in this home, or it cannot be read. One behind a link
            that leads nowhere, on the file, on its folder or on the home's state folder, cannot
            be read; it is not missing.
    """
    path = _record_path(hold, kind, rid)
    try:
        record = yaml.safe_load(path.read_text(encoding="utf-8"))
    except UNREADABLE_YAML as exc:
        if isinstance(exc, FileNotFoundError) and not any(
            leads_nowhere(p) for p in (path.parent.parent, path.parent, path)
        ):
            raise RecordRefused(f"no {kind} {rid} in this home ({hold.home.label})") from None
        raise RecordRefused(f"{kind} {rid} is unreadable: {type(exc).__name__}: {exc}") from None
    if not isinstance(record, dict):
        raise RecordRefused(f"{kind} {rid} is unreadable: not a mapping")
    return record


def _write(hold: Hold, kind: str, record: dict[str, Any]) -> None:
    dump_yaml_atomic(_record_path(hold, kind, record["id"]), record)


def listing_remedy(exc: OSError) -> str:
    """How to put right a tickets folder that cannot be listed, to end a refusal with.

    Args:
        exc: What ``ticket_names`` raised.

    Returns:
        A full stop and the remedy; empty for an error that has none.
    """
    if isinstance(exc, FileNotFoundError):
        return ". Repair or remove the link."
    if isinstance(exc, NotADirectoryError):
        return ". Move or remove the file in its place."
    closed = what_to_open(exc)
    return f". {closed}" if closed else ""


def _tickets_closed_citing(hold: Hold, did: str) -> list[dict[str, Any]]:
    """The home's question tickets whose close cites ``did``; one it cannot use warns on the hold."""
    home = hold.home.label
    try:
        names = ticket_names(hold.home.protocol_dir)
    except OSError as exc:
        raise RecordRefused(
            f"tickets folder of {home} not listed ({type(exc).__name__}: {exc}), so whether a "
            f"ticket's close cites {did} is not known{listing_remedy(exc)}"
        ) from None
    citing: list[dict[str, Any]] = []
    unreadable: list[str] = []
    for name in names:
        tid = name[: -len(".yaml")]
        try:
            ticket = read_record(hold, "ticket", tid)
            if not _closed_citing(ticket, home, did):
                continue
        except (RecordRefused, AttributeError, TypeError):  # the last two: citations of a wrong shape
            unreadable.append(name)
            continue
        # A reopen adds to the history and writes under the id, so a history that is there
        # must be a list, and the id must be the file's.
        if ticket.get("id") == tid and isinstance(ticket.get("history", []), list):
            citing.append(ticket)
        else:
            unreadable.append(name)
    if unreadable:
        hold.warnings.append(
            f"{len(unreadable)} ticket file(s) unreadable or of a wrong shape, not reopened for {did}: "
            + ", ".join(unreadable)
        )
    return citing


def _row(hold: Hold, event_type: str, payload: dict[str, Any]) -> None:
    """Append a write's journal row inside the hold; a failed row warns and undoes nothing."""
    try:
        appended = append_journal_event(
            hold.home.protocol_dir,
            event_type,
            payload,
            hold.workflow,
            hold.phase,
            hold.session_id,
        )
    except Exception as exc:  # noqa: BLE001 -- the record already landed
        hold.warnings.append(f"{event_type} journal row not written: {exc}")
        return
    if not appended:
        hold.warnings.append(f"{event_type} journal row not written (see warning)")


def _has_entry(record: dict[str, Any], kind: str) -> bool:
    return any(entry.get("kind") == kind for entry in record.get("history") or [])


def _history(
    hold: Hold,
    kind: str,
    *,
    author: str | None,
    reason: str,
    author_citations: Sequence[dict[str, Any]] = (),
    **extra: Any,
) -> dict[str, Any]:
    entry: dict[str, Any] = {"kind": kind, "at": hold.now, "by": author, "reason": reason}
    entry.update(extra)
    if author_citations:
        entry["citations"] = list(author_citations)
    return entry


# ---------------------------------------------------------------------------
# Tickets
# ---------------------------------------------------------------------------


def open_ticket(
    hold: Hold,
    *,
    kind: str,
    text: str,
    by: str,
    opener: dict[str, Any] | None = None,
    subject: dict[str, Any] | None = None,
    opened_citations: Sequence[dict[str, Any]] = (),
) -> str:
    """Open a loose ticket and append its ``ticket_opened`` row.

    Args:
        hold: The hold.
        kind: ``question``, ``research`` or ``work``.
        text: What the ticket asks or is for.
        by: The opener's closed name (:data:`TICKET_OPENERS`).
        opener: What opened it: a determination, a journal row or a question record.
        subject: The opener's subject, when it has one; its file is stored placed.
        opened_citations: Citations the open carries.

    Returns:
        The ticket's id.

    Raises:
        RecordRefused: An unknown kind or opener, or no text.
    """
    if kind not in RECORD_VALUE_ENUMS["ticket.kind"]:
        raise RecordRefused(
            f"a ticket's kind is one of {', '.join(RECORD_VALUE_ENUMS['ticket.kind'])}; got {kind!r}"
        )
    if by not in TICKET_OPENERS:
        raise RecordRefused(f"a ticket's opener is one of {', '.join(TICKET_OPENERS)}; got {by!r}")
    if not isinstance(text, str) or not text.strip():
        raise RecordRefused("a ticket needs its text")
    tid = new_record_id("ticket")
    ticket: dict[str, Any] = {
        "id": tid,
        "kind": kind,
        "text": text,
        "opened_at": hold.now,
        "opened_by": by,
        "blockers": [],
        "notes": [],
        "history": [],
    }
    if opener is not None:
        ticket["opener"] = dict(opener)
    subject = place_subject(subject, workspace_root())[0]
    if subject is not None:
        ticket["subject"] = dict(subject)
    if opened_citations:
        ticket["opened_citations"] = list(opened_citations)
    _write(hold, "ticket", ticket)
    _row(
        hold,
        "ticket_opened",
        {"ticket_id": tid, "home": hold.home.label, "kind": kind, "effort_id": None, "by": by},
    )
    return tid


def close_question(
    hold: Hold,
    tid: str,
    *,
    detail: str,
    citations: Sequence[dict[str, Any]],
    deadline: Deadline | None = None,
) -> None:
    """Close a question ticket as done, citing what settled it, and append its ``ticket_closed`` row.

    The close is written ``by: holder``, as the engine writes every close that is not the user's:
    a close's writer is one of two closed names. A withdrawal of a determination it cites reopens
    the ticket (:func:`withdraw`).

    Args:
        hold: The hold.
        tid: The ticket.
        detail: What settled it, in words.
        citations: What the close cites, the settling determination among them.
        deadline: The writer's time budget for resolving the citations.

    Raises:
        RecordRefused: No such ticket, one that is no question, one already closed, or one whose
            ``close`` holds something else than a close, which is never replaced; nothing is written.
    """
    ticket = read_record(hold, "ticket", tid)
    if ticket.get("kind") != "question":
        raise RecordRefused(f"ticket {tid} is a {ticket.get('kind')} ticket, not a question")
    if is_closed(ticket):
        raise RecordRefused(f"ticket {tid} is already closed")
    if ticket.get("close") is not None:
        raise RecordRefused(f"ticket {tid} holds a 'close' that is not a mapping; correct its file")
    ticket["close"] = {
        "by": "holder",
        "at": hold.now,
        "word": "done",
        "detail": detail,
        "citations": resolve_citations(hold, citations, deadline),
    }
    _write(hold, "ticket", ticket)
    _row(
        hold,
        "ticket_closed",
        {
            "ticket_id": tid,
            "home": hold.home.label,
            "word": "done",
            "by": "holder",
            "cites": [c["pointer"]["id"] for c in citations if c["kind"] == "determination"],
        },
    )


# ---------------------------------------------------------------------------
# Determinations and amendments
# ---------------------------------------------------------------------------


def _heads(hold: Hold, ids: Sequence[str], decider: str) -> list[dict[str, Any]]:
    """The determinations a supersession names, each checked as a head ``decider`` may supersede.

    Only a head is named (one no supersession names yet; a withdrawn one is a head), only in this
    home, and only under the authority rule: the user supersedes any determination, another
    decider its own kind, and the model also an answer the user typed.
    """
    heads: list[dict[str, Any]] = []
    for rid in ids:
        target = read_record(hold, "determination", rid)
        if any(head["id"] == target["id"] for head in heads):
            raise RecordRefused(f"{target['id']} is named twice in 'supersedes'")
        if _has_entry(target, "supersession"):
            raise RecordRefused(f"{target['id']} is not a head: a supersession already names it")
        theirs = target.get("decider")
        typed = theirs == "user" and bool(target.get("own_answer"))
        if decider != "user" and theirs != decider and not (decider == "model" and typed):
            raise RecordRefused(
                f"a {decider} determination may not supersede {target['id']}, whose decider is "
                f"{theirs}: a decider supersedes its own kind, and the model also an answer the "
                "user typed"
            )
        heads.append(target)
    return heads


def write_determination(
    hold: Hold,
    *,
    decider: str,
    question: str,
    alternatives: Sequence[dict[str, Any]],
    answer: str,
    rationale: str,
    subject: dict[str, Any] | None,
    citations: Sequence[dict[str, Any]],
    ai_stamp: dict[str, Any] | None,
    source_stamp: dict[str, Any],
    summary: str,
    question_record_id: str | None = None,
    own_answer: str | None = None,
    open_discrepancy: str | None = None,
    gaps: Sequence[str] = (),
    supersedes: Sequence[str] = (),
    author: str | None = None,
    author_citations: Sequence[dict[str, Any]] = (),
    deadline: Deadline | None = None,
) -> Determined:
    """Write one determination, mark the heads it supersedes, open its gaps, then its pointer row.

    Args:
        hold: The hold.
        decider: ``user``, ``gate``, ``model`` or ``tool``.
        question: The question, verbatim.
        alternatives: ``{text[, argument][, recommended]}`` each.
        answer: The answer.
        rationale: The decider's own reason, or ``not given``.
        subject: ``{kind, value[, file]}``, or ``None`` when there is none; its file is stored
            placed, as the caller's ``source_stamp`` should have read it.
        citations: Citations already shaped (:func:`check_citations`, :func:`citation`), each
            resolved here (:func:`resolve_citations`); where one cites a preserved AI output, a
            prompt citation and the five checks it owes are added.
        ai_stamp: The AI stamp, whole or partial.
        source_stamp: ``{commit, path, dirty}``.
        summary: The pointer row's one-line gist.
        question_record_id: The Question record row the question was asked in.
        own_answer: The decider's own typed text, when the answer is that.
        open_discrepancy: A conflict the decider saw and left open.
        gaps: One question ticket's text per gap the answer leaves.
        supersedes: The heads this determination supersedes.
        author: Who makes the supersession, for each head's history entry.
        author_citations: What that entry cites, such as the user's question record.
        deadline: The writer's time budget for resolving the citations.

    Returns:
        The new id, the heads superseded and the gap tickets opened.

    Raises:
        RecordRefused: An unknown decider, or a target that cannot be superseded; nothing is
            written.
    """
    if decider not in RECORD_VALUE_ENUMS["determination.decider"]:
        raise RecordRefused(
            f"'decider' must be one of {', '.join(RECORD_VALUE_ENUMS['determination.decider'])}; "
            f"got {decider!r}"
        )
    heads = _heads(hold, supersedes, decider)
    subject = place_subject(subject, workspace_root())[0]
    resolved = resolve_citations(hold, citations, deadline)
    authored = resolve_citations(hold, author_citations, deadline) if heads else []

    did = new_record_id("determination")
    determination: dict[str, Any] = {
        "id": did,
        "timestamp": hold.now,
        "session_id": hold.session_id,
        "workflow": hold.workflow,
        "phase": hold.phase,
        "subject": dict(subject) if subject is not None else None,
        "question": question,
        "alternatives": [dict(alt) for alt in alternatives],
        "answer": answer,
        "rationale": rationale,
        "decider": decider,
        "ai_stamp": ai_stamp,
        "source_stamp": dict(source_stamp),
        "citations": [*resolved, *_owed_beside_ai_output(hold, decider, resolved)],
        "history": [],
    }
    if question_record_id is not None:
        determination["question_record_id"] = question_record_id
    if own_answer is not None:
        determination["own_answer"] = own_answer
    if open_discrepancy is not None:
        determination["open_discrepancy"] = open_discrepancy
    _write(hold, "determination", determination)
    for head in heads:
        head.setdefault("history", []).append(
            _history(
                hold,
                "supersession",
                author=author,
                reason=rationale,
                author_citations=authored,
                superseded_by=did,
            )
        )
        _write(hold, "determination", head)
    opener = {"kind": "determination", "home": hold.home.label, "id": did}
    gap_ids = [
        open_ticket(
            hold, kind="question", text=gap, by="determination_writer", opener=opener, subject=subject
        )
        for gap in gaps
    ]
    _row(hold, "decision", {"summary": summary, "determination_id": did})
    return Determined(did, [head["id"] for head in heads], gap_ids)


def _closed_citing(ticket: dict[str, Any], home: str, did: str) -> bool:
    if ticket.get("kind") != "question" or not is_closed(ticket):
        return False
    return any(
        c.get("kind") == "determination" and c.get("pointer") == {"home": home, "id": did}
        for c in ticket["close"].get("citations") or []
    )


def withdraw(
    hold: Hold,
    did: str,
    *,
    withdrawer: str,
    author: str | None,
    reason: str | None = None,
    citations: Sequence[dict[str, Any]] = (),
    deadline: Deadline | None = None,
) -> str:
    """Withdraw a determination and open its question again.

    The question tickets whose done close cited it are reopened, their close kept in their
    history, with what their ``claim`` holds; a null one counts as absent. When none did, a question
    ticket opens. A ticket that cannot be read, or whose id or history has a wrong shape, is not
    reopened, and a warning on the hold names it.

    Args:
        hold: The hold.
        did: The determination withdrawn.
        withdrawer: The decider withdrawing: the user withdraws any, another decider its own kind.
        author: Who the history entry names.
        reason: The withdrawer's reason; ``not given`` when absent.
        citations: What the withdrawal cites, such as the user's question record.
        deadline: The writer's time budget for resolving the citations.

    Returns:
        The question ticket reopened or opened (the first, when several were reopened).

    Raises:
        RecordRefused: The authority rule does not allow it, the target is already withdrawn or
            superseded, or the home's tickets folder cannot be listed; nothing is written.
    """
    target = read_record(hold, "determination", did)
    theirs = target.get("decider")
    if withdrawer != "user" and theirs != withdrawer:
        raise RecordRefused(
            f"a {withdrawer} withdrawal may not withdraw {did}, whose decider is {theirs}"
        )
    if _has_entry(target, "withdrawal"):
        raise RecordRefused(f"{did} is already withdrawn; a withdrawal is final")
    if _has_entry(target, "supersession"):
        raise RecordRefused(f"{did} is superseded; only a determination still standing is withdrawn")
    reopened = _tickets_closed_citing(hold, did)
    target.setdefault("history", []).append(
        _history(
            hold,
            "withdrawal",
            author=author,
            reason=reason or "not given",
            author_citations=resolve_citations(hold, citations, deadline),
        )
    )
    _write(hold, "determination", target)

    home = hold.home.label
    for ticket in reopened:
        displaced = {"close": ticket.pop("close")}
        claim = ticket.pop("claim", None)
        if claim is not None:
            displaced["claim"] = claim
        ticket.setdefault("history", []).append(
            _history(
                hold,
                "reopen",
                author=author,
                reason=f"its answer, {did}, was withdrawn",
                displaced=displaced,
            )
        )
        _write(hold, "ticket", ticket)
        _row(
            hold,
            "ticket_opened",
            {
                "ticket_id": ticket["id"],
                "home": home,
                "kind": "question",
                "effort_id": ticket.get("effort"),
                "by": "withdrawal_writer",
                "reopened": True,
            },
        )
    if len(reopened) > 1:
        hold.warnings.append(
            f"{len(reopened)} closed question tickets cited {did}; all were reopened: "
            + ", ".join(t["id"] for t in reopened)
        )
    if reopened:
        return reopened[0]["id"]
    return open_ticket(
        hold,
        kind="question",
        text=target["question"],
        by="withdrawal_writer",
        opener={"kind": "determination", "home": home, "id": did},
        subject=target.get("subject"),
    )


def correct_subject(
    hold: Hold,
    did: str,
    subject: dict[str, Any],
    *,
    corrector: str,
    author: str | None,
    reason: str | None = None,
    citations: Sequence[dict[str, Any]] = (),
    deadline: Deadline | None = None,
) -> str | None:
    """Replace a determination's subject, stamp it again, and keep what it displaced.

    Only the subject is corrected, because it is the asker's text, and only by the
    determination's own decider; a gate's subject is computed and never corrected. The new
    subject's file is stored placed, its source stamp is computed again, and the ``correction``
    history entry keeps the displaced subject and the stamp it displaced beside it, so a reader
    sees the stamp was taken at the correction's ``at``.

    Args:
        hold: The hold.
        did: The determination corrected.
        subject: The new subject.
        corrector: The decider correcting.
        author: Who the history entry names.
        reason: Why; ``not given`` when absent.
        citations: What the correction cites.
        deadline: The writer's time budget for resolving the citations and the stamp's ``git``.

    Returns:
        The new stamp's gap in words, or ``None`` when it was computed.

    Raises:
        RecordRefused: The subject is malformed, or the corrector is not the target's decider.
    """
    problem = subject_problem(subject)
    if problem is not None:
        raise RecordRefused(problem)
    target = read_record(hold, "determination", did)
    theirs = target.get("decider")
    if theirs == "gate" or theirs != corrector:
        raise RecordRefused(
            f"a {corrector} correction may not correct {did}, whose decider is {theirs}: only "
            "the decider corrects a subject, and a gate's is never corrected"
        )
    budget = deadline if deadline is not None else Deadline(_RESOLVE_BUDGET_S)
    placed_subject = place_subject(dict(subject), workspace_root())[0]
    stamp, gap = source_stamp(placed_subject, budget)
    target.setdefault("history", []).append(
        _history(
            hold,
            "correction",
            author=author,
            reason=reason or "not given",
            author_citations=resolve_citations(hold, citations, budget),
            displaced=target.get("subject"),
            displaced_source_stamp=target.get("source_stamp"),
        )
    )
    target["subject"] = placed_subject
    target["source_stamp"] = stamp
    _write(hold, "determination", target)
    return gap


# ---------------------------------------------------------------------------
# A cited question row
# ---------------------------------------------------------------------------


def find_question_row(pointer: dict[str, str]) -> dict[str, Any] | str:
    """Read one question row by its id, for a re-ask that cites it.

    Args:
        pointer: ``{row_id, home}`` for a row of a home's Question history, or
            ``{row_id, log}`` for a row of the Question record of the session ``log`` names,
            in its Session folder under this workspace root.

    Returns:
        The row, or a sentence saying why it was not found.
    """
    row_id = pointer.get("row_id", "")
    if "log" in pointer:
        log = pointer["log"]
        if not _NAME_RE.fullmatch(log):
            return f"{log!r} is not a session id"
        # Where a session's folder is stays the side-state package's to say.
        folder = side_state({"session_id": log}).session_folder()
        if folder is None:
            return f"no Session folder for session {log}"
        row = row_in(sorted(folder.glob(_RECORD_GLOB)), row_id)
        return row if row is not None else f"no row {row_id} in the Question record of session {log}"
    home = resolve_home(pointer.get("home", ""), None)
    if isinstance(home, str):
        return home
    row = row_in(sorted(home.state_dir.glob(_HISTORY_GLOB)), row_id)
    return row if row is not None else f"no row {row_id} in the Question history of {home.label}"


def _shown(question: Any, leave_open: str | None) -> list[tuple[Any, Any]]:
    options = question.get("options") if isinstance(question, dict) else None
    return [
        (option.get("label"), option.get("description", ""))
        for option in options or []
        if isinstance(option, dict) and option.get("label") != leave_open
    ]


def reproduces(row: dict[str, Any], question: dict[str, Any], leave_open: str | None = None) -> bool:
    """Whether a re-ask reproduces a question of the cited row as the user saw it.

    The alternatives, their arguments and the recommended mark must be the same: each option's
    label (with any ``(Recommended)`` suffix) and description, in order. The question text may
    differ, since a re-ask quotes the user's old notes, and the reserved "Leave open" option is
    not part of the comparison on either side: a re-ask may offer it when the old question did
    not, and an old question that offered it is reproduced with it.

    Args:
        row: The cited Question record or Question history row.
        question: The re-ask's question.
        leave_open: The re-ask's reserved option's label, if any.

    Returns:
        True when some question of the row is reproduced.
    """
    shown = _shown(question, leave_open)
    return any(_shown(old, leave_open) == shown for old in row.get("questions") or [])
