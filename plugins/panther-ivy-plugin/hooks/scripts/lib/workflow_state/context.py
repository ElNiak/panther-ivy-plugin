"""WorkflowContext dataclass, event-type constants, and path helpers.

Single source of truth for ``_VALID_EVENT_TYPES`` — parity-checked against
``ivy_lsp/mcp/tools/workflow_state.py`` by ``tests/test_event_types_parity.py``.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from lib.hook_utils import push_warning, session_root

STATE_DIR_NAME = ".panther-ivy"
_PROTOCOL_TESTING_DIR = "protocol-testing"
_ACTIVE_WORKFLOW_FILE = "active-workflow"
_BUILD_STATE_FILE = "build-state.yaml"
_JOURNAL_FILE = "workflow-journal.yaml"
_JOURNAL_ARCHIVE_DIR = "journal-archive"


def journal_path(protocol_dir: str) -> str:
    """Return the absolute path to the workflow journal for a protocol directory.

    Hooks following the T2 (``appended to journal at <path>``) template
    in ``output-style.md`` use this to cite the journal location in
    their ``system_message``. Centralising the path construction keeps
    every retrofit consistent and survives a future rename of the
    journal filename.

    Args:
        protocol_dir: Absolute path to the protocol directory whose
            ``.panther-ivy/`` subdirectory holds the workflow state files.

    Returns:
        Absolute path to ``<protocol_dir>/.panther-ivy/workflow-journal.yaml``.
        The file may not exist yet; callers cite the path regardless
        because it is the canonical location whether or not anything has
        been appended.
    """
    return os.path.join(protocol_dir, STATE_DIR_NAME, _JOURNAL_FILE)


def journal_path_template() -> str:
    """Return the canonical journal path string with a protocol placeholder.

    This helper exists for hook directives that need to reference the
    canonical journal location but do not have a concrete protocol
    directory at runtime.

    Returns:
        Canonical journal location expressed as
        ``<protocol_dir>/.panther-ivy/workflow-journal.yaml``.
    """
    return journal_path("<protocol_dir>")


def active_workflow_path(protocol_dir: str) -> str:
    """Return the absolute path to the active-workflow file for a protocol directory.

    Args:
        protocol_dir: Absolute path to the protocol directory whose
            ``.panther-ivy/`` subdirectory holds the workflow state files.

    Returns:
        Absolute path to ``<protocol_dir>/.panther-ivy/active-workflow``.
    """
    return os.path.join(protocol_dir, STATE_DIR_NAME, _ACTIVE_WORKFLOW_FILE)


def ops_skills(plugin_root: str | Path) -> frozenset[str]:
    """Name the ops skills a plugin ships: its ``skills/*-ops`` directories.

    Args:
        plugin_root: The plugin's root directory, the parent of ``skills/``.

    Returns:
        The directory names. Empty when ``skills/`` is missing or cannot be
        listed: this runs when a hook imports the library, so it neither raises
        nor warns.
    """
    skills_dir = os.path.join(plugin_root, "skills")
    try:
        names = os.listdir(skills_dir)
    except OSError:
        return frozenset()
    return frozenset(
        name
        for name in names
        if name.endswith("-ops") and os.path.isdir(os.path.join(skills_dir, name))
    )


#: This plugin's ops skills, found from this file's own location so that an
#: import with no plugin environment finds them too. Kept for a future reader:
#: nothing reads it today.
OPS_SKILLS = ops_skills(Path(__file__).resolve().parents[4])


_VALID_EVENT_TYPES = frozenset({
    "session_start",
    "turn_end",
    "decision",
    "phase_transition",
    "progress",
    "error",
    "gate_dispatched",
    "gate_verdict",
    "plan_approved",
    "knowledge_captured",
    "verify_result",
    "iut_result",
    "workflow_ended",
    "ticket_opened",
    "ticket_claimed",
    "ticket_released",
    "ticket_closed",
})
# `context_switch` was retired 2026-09-21 (journal map ticket 07, ruling 6): registered on both
# surfaces with NO writer since 2026-04-28, and its 93 archived rows carry a `reason` key the
# schema had stopped allowing. A registered type nothing writes is a promise the journal cannot
# keep. The archived rows stay readable -- this set is consulted only on the write paths.
#
# `pending_dispatch` and `workflow_resumed` were retired the same way, with the orchestrator's
# last instruction to write them: after a SOUND plan gate it sets the plan's workflow and
# dispatches in the same turn, so no hand-off waits for a later turn to consume it. Their
# archived rows stay readable, and are read back exactly as written.
#
# `session_end` became `turn_end` on 2026-09-21 (journal map ticket 13, from 01's ruling 6): the
# writer is a *Stop* hook, so the row lands on every turn end while a workflow is active -- 306
# rows across the journals, bgp alone 29 against 11 starts -- and never meant "the session
# ended". The old rows are not rewritten and are read back exactly as written. Under the same
# ticket `session_start.stale_cleared` was retired (no writer since 12 landed the stale-clear
# as `workflow_ended {expired}`).


# Event types whose payload keys are open-ended evidence rather than a
# closed field list: `progress` was already exempt (contract §3 declares
# it as `detail` OR `kind` + kind-specific fields); `gate_verdict`,
# `decision`, and `error` carry the same shape -- ad-hoc diagnostic keys
# attached per-event (`tally`, `rationale`, `tools_denied`, ...) are the
# point, not drift. The extra-key guard in journal.py only fires for
# event types NOT in this set. Mirrored in
# ivy_lsp/mcp/tools/workflow_state.py; parity is enforced by
# tests/test_event_types_parity.py.
_OPEN_PAYLOAD_TYPES = frozenset({
    "progress",
    "gate_verdict",
    "decision",
    "error",
})


# Payload shape per event type, transcribed from journaling-contract.md §3.
# Kept as a literal beside _VALID_EVENT_TYPES rather than derived from it:
# tests/test_event_types_parity.py AST-parses a literal frozenset, and
# deriving one from the other would break that parser.
_EVENT_PAYLOAD_SCHEMA: dict[str, dict[str, tuple[str, ...]]] = {
    "session_start":     {"required": ("resumed_from",),          "optional": ()},
    "turn_end":          {"required": ("reason",),                "optional": ("clean", "phase_at_exit")},
    "phase_transition":  {"required": ("from", "to"),             "optional": ()},
    # The pointer row of a determination: its one-line gist and its id. Only a
    # determination's writer appends it, and always with the id. Rows written
    # before the pointer existed carry `context` and no id, and read back as
    # free notes.
    "decision":          {"required": ("summary", "determination_id"), "optional": ("context",)},
    "progress":          {"required": (),                         "optional": ("detail", "kind")},
    "error":             {"required": ("pattern",),               "optional": ("file", "line", "tool", "tool_name", "recoverable", "tool_result_excerpt")},
    # `candidate_count`, `since_ts`, `turn_end_ts`: G6's batch, written by
    # record/turn-end.py at the turn end -- its size and the window that
    # rebuilds it (hook-review ticket 33; mirrored in the engine).
    "gate_dispatched":   {"required": ("gate", "trigger", "artifact"), "optional": ("methodology", "artifacts", "tool_name", "plan_approved_ts", "observed_action", "candidate_count", "since_ts", "turn_end_ts", "preserved_output")},
    "gate_verdict":      {"required": ("gate", "verdict", "vote"), "optional": ("patterns", "cycle", "tier", "duration_s", "abstain_reason", "tally", "disagreements", "answer", "answers", "dispatch_event_id", "supersedes", "workflow", "phase")},
    "plan_approved":     {"required": ("workflow", "phase_before_plan", "plan_file"), "optional": ("supersedes",)},
    "knowledge_captured": {"required": ("rule_file", "summary"),  "optional": ("g6_cycle", "kept_count", "dropped_count")},
    # `action` on an action-scoped run, `seed` when non-zero (map #9's 33
    # ruling 3; Engine Landing 41 ruling 3; mirrored in the engine).
    "verify_result":     {"required": ("status", "isolate"),      "optional": ("cycle", "duration_s", "reason", "action", "seed")},
    "iut_result":        {"required": ("iut", "verdict"),         "optional": ("test", "duration_s")},
    "workflow_ended":    {"required": ("outcome", "workflow", "last_phase"), "optional": ("idle_for_s", "detail")},
    # A ticket's four acts. Each row names the ticket, its home (the writer's
    # `protocol` argument verbatim) and the act's closed facts; a release note
    # and a close's detail stay in the ticket file. `record_id` is the cited
    # question record on a `by: user` row; `reopened` is only ever `true`.
    "ticket_opened":     {"required": ("ticket_id", "home", "kind", "effort_id", "by"), "optional": ("record_id", "reopened")},
    "ticket_claimed":    {"required": ("ticket_id", "home"),      "optional": ()},
    "ticket_released":   {"required": ("ticket_id", "home", "by", "holder_session_id"), "optional": ("record_id",)},
    "ticket_closed":     {"required": ("ticket_id", "home", "word", "by", "cites"), "optional": ("record_id",)},
}


# Closed vocabularies, per field (journal map ticket 07, ruling 2). The rule the
# table encodes: a value drawn from a fixed list is closed, whoever picks it --
# a hook, the engine, a model or a person; prose is free, sits beside a closed
# field, and is never the verdict. A ticket's close word is picked by its
# closer and is closed all the same, with no `unspecified` fallback.
# Both append paths warn on a value outside the set and STILL WRITE -- the same
# policy as a missing required key. Refusing the write would break "a known
# type is always written", and on `workflow_ended` a refused clear would leave
# the zombie flag the event exists to end.
#
# Every entry is a string literal: tests/test_journal_value_enums.py AST-parses
# this table against the ivy-lsp mirror. The `verify_result` sets are pinned
# to `lib/outcome_contract.py` (STATUSES, REASONS_BY_STATUS) by a runtime
# test rather than imported, for the same reason.
# `gate_verdict.verdict` is lower-case: that is what
# `record/return-shape.py` writes; the upper-case rows in the archives are the
# orchestrator's, from before the 2026-09-11 vote-form fix.
_EVENT_VALUE_ENUMS: dict[str, dict[str, frozenset[str]]] = {
    "turn_end": {
        "reason": frozenset({"clean_stop", "stale_workflow"}),
    },
    "workflow_ended": {
        "outcome": frozenset({"completed", "abandoned", "expired", "superseded", "unspecified"}),
    },
    "verify_result": {
        "status": frozenset({"PASS", "FAIL", "VACUOUS", "INCOMPLETE", "ERROR"}),
        "reason": frozenset({
            "counterexample", "check_failed", "diagnostic_error", "gate_failed",
            "empty_scope", "no_obligations", "trivial_obligations", "no_evidence",
            "timeout", "cancelled", "queue_timeout", "aborted", "memory_exhausted",
            "still_computing", "index_stale", "index_unknown", "resolver_unavailable",
            "model_not_ready", "invalid_argument", "file_not_found", "environment_missing",
            "ivy_install_mismatch", "permission_denied", "schema_downgrade",
            "lock_contended", "no_files_matched", "no_test_scope", "no_requirements",
            "no_coverage_baseline", "no_stored_index", "unknown_action",
            "model_unavailable", "staging_failed", "ivy_crashed", "internal_error",
        }),
    },
    "gate_verdict": {
        "verdict": frozenset({"sound", "unsound", "abstain"}),
    },
    "gate_dispatched": {
        "gate": frozenset({"g0", "g0b", "g1", "g2", "g3", "g4", "g5", "g6", "g7", "g8"}),
        "methodology": frozenset({"nct", "nact", "nsct"}),
    },
    "iut_result": {
        "verdict": frozenset({
            "NO_VIOLATION_FOUND", "NON_COMPLIANT", "TESTER_CRASH", "IUT_CRASH", "INCONCLUSIVE",
        }),
    },
    "ticket_opened": {
        "kind": frozenset({"question", "research", "work"}),
        "by": frozenset({
            "session", "user", "question_recorder", "gate_tally_writer",
            "determination_writer", "withdrawal_writer",
        }),
    },
    "ticket_released": {
        "by": frozenset({"holder", "user"}),
    },
    "ticket_closed": {
        "word": frozenset({"done", "out_of_scope", "abandoned"}),
        "by": frozenset({"holder", "user"}),
    },
}


# Free-text fields and their write-time caps (ticket 07, ruling 3). A value
# over the cap is TRUNCATED with a visible marker, never dropped: the
# observability ledger's hard 1 KB row drop has already lost 42 rows, and a
# journal entry with a shortened `detail` still says what ended and why.
# Truncation happens at the write boundary on both surfaces; no reader may
# branch on `detail` -- the closed sibling carries the meaning.
_FREE_TEXT_LIMITS: dict[str, dict[str, int]] = {
    "workflow_ended": {"detail": 500},
    "gate_dispatched": {"observed_action": 500},
}
_TRUNCATION_MARKER = " …[truncated]"


# Path-shaped fields and their length caps (journal map ticket 15, from 04's
# rulings 1-2): the value is a filesystem path to the one thing the event
# names -- `gate_dispatched.artifact` is the file the gate judged -- so it is
# newline-free and short. A value that fails is moved into the warning and the
# field is written as None: warn-and-write, never a dropped row, and a reader
# that treats the field as a path never receives a heredoc (five archived G0b
# rows hold one; 24 G4 rows hold the protocol directory, which is a path and
# so passes this check -- the writer, not the registry, stops that one).
# A list-valued field is checked element by element: each element that is not
# a string, holds a newline or runs over the cap is written as None with a
# warning naming its index, and the list itself is never dropped or capped.
# `ticket_closed.cites` is such a list: each element is a record id or a path
# to research findings.
# Mirrored in ivy_lsp/mcp/tools/workflow_state.py; parity is pinned by
# tests/test_journal_value_enums.py, so every entry stays a literal.
_FIELD_SHAPES: dict[str, dict[str, int]] = {
    "gate_dispatched": {"artifact": 1024},
    "ticket_closed": {"cites": 1024},
}


#: The reserved protocol name of the plugin home (journal map ticket 06, ruling
#: 5): work that concerns no protocol -- plugin self-maintenance -- keeps its
#: flag and journal in ``protocol-testing/.panther-ivy/``, the state directory
#: of the ``protocol-testing/`` root itself. Every directory scan below skips
#: dot-names, so the root is the one home a listing never finds on its own.
PLUGIN_HOME = "plugin"


def protocol_dir_for(root: str, protocol: str) -> str | None:
    """The home an explicit protocol name addresses, or ``None``.

    Args:
        root: The ``protocol-testing/`` directory.
        protocol: A protocol name, or :data:`PLUGIN_HOME`.

    Returns:
        ``root`` itself for the plugin home; ``root/<protocol>`` when that is
        a directory; ``None`` otherwise -- a name is never corrected or
        guessed at.
    """
    if protocol == PLUGIN_HOME:
        return root
    candidate = os.path.join(root, protocol)
    return candidate if os.path.isdir(candidate) else None


def protocol_from_path(path: str) -> str | None:
    """The protocol a path under ``protocol-testing/`` belongs to, or ``None``.

    Purely lexical, and deliberately so: it must answer for an artifact that a
    tool has only just written, without consulting any shared state that a
    concurrent session could have changed underneath it.

    **Not a journal destination.** Since journal map ticket 16 (2026-09-22)
    no writer resolves its home from an artifact's path -- a row is filed in
    the home of the workflow it belongs to, never where the file lives
    (:func:`journal_destination`). What this still names is *the protocol a
    call is about*: the drift hooks grade the freshness ledger of the protocol
    an ``ivy_verify`` / ``ivy_compile`` call names, which is a property of
    the call, not of any workflow.

    Args:
        path: Any absolute or relative path. A value that is not a path at all
            (a Bash command line, say) simply yields ``None``.

    Returns:
        The path segment immediately after ``protocol-testing/``, or ``None``.
    """
    if not path:
        return None
    parts = Path(path).parts
    try:
        idx = parts.index(_PROTOCOL_TESTING_DIR)
    except ValueError:
        return None
    if idx + 1 >= len(parts):
        return None
    candidate = parts[idx + 1]
    return candidate if candidate and not candidate.startswith(".") else None


def _find_protocol_testing_root() -> tuple[str | None, str | None]:
    """Locate the ``protocol-testing/`` directory and workspace root.

    The root is :func:`lib.hook_utils.session_root`'s, so a SessionEnd hook
    reads the homes of the checkout the session worked in.

    Returns:
        (protocol_testing_root, workspace_root) or (None, None).
    """
    ws, _source = session_root()
    if ws is None:
        return None, None
    candidate = ws / "protocol-testing"
    if not candidate.is_dir():
        return None, None
    return str(candidate), str(ws)


def home_label(protocol_dir: str) -> str:
    """How a home is named in a message: the protocol, or ``plugin``.

    Args:
        protocol_dir: A home as :func:`journal_destination` or
            :func:`find_active_flags` returns it.

    Returns:
        The directory's basename, or :data:`PLUGIN_HOME` when the home is the
        ``protocol-testing/`` root itself.
    """
    name = os.path.basename(protocol_dir.rstrip("/"))
    return PLUGIN_HOME if name == _PROTOCOL_TESTING_DIR else name


def _has_flag(protocol_dir: str) -> bool:
    return os.path.isfile(
        os.path.join(protocol_dir, STATE_DIR_NAME, _ACTIVE_WORKFLOW_FILE)
    )


def _homes(root: str) -> list[str]:
    """Every protocol directory under ``root``, then the root (the plugin home)."""
    try:
        names = sorted(os.listdir(root))
    except OSError as exc:
        push_warning(f"error scanning for protocol dirs in {root}: {exc}")
        return []
    subdirs = [
        os.path.join(root, name)
        for name in names
        if not name.startswith(".") and os.path.isdir(os.path.join(root, name))
    ]
    return subdirs + [root]


def find_active_flags() -> list[str]:
    """Every home with an active-workflow flag, the plugin home included.

    The READERS' resolver (journal map ticket 06, ruling 8): the stale sweep,
    the statusline mirror and the render hooks want every outstanding
    workflow wherever it lies, and decide per flag. Writers never call this --
    they file by :func:`journal_destination`, and a reader that used the
    writer's resolver got the writer's fallbacks, which is how the sweep
    only ever looked at one home.

    Returns:
        Absolute home directories, sorted, with the ``protocol-testing/``
        root last when its own ``.panther-ivy/active-workflow`` exists.
        Empty when there is no ``protocol-testing/`` at all.
    """
    root, _ = _find_protocol_testing_root()
    if root is None:
        return []
    return [home for home in _homes(root) if _has_flag(home)]


def _protocol_dir_for_session(root: str, session_id: str) -> str | None:
    """The home whose active workflow *this* session set, if exactly one.

    Scans every protocol directory and the plugin home (the root's own
    flag). Two matches mean ruling 7 -- one session, one flag -- was not
    applied, and resolve to nothing rather than to a guess.
    """
    from lib.workflow_state.active import get_active_workflow

    matches = [
        home
        for home in _homes(root)
        if (get_active_workflow(home) or {}).get("session_id") == session_id
    ]
    return matches[0] if len(matches) == 1 else None


def journal_destination(
    protocol: str | None = None,
    session_id: str | None = None,
) -> str | None:
    """The home a journal row is filed in (journal map ticket 06, ruling 1).

    Two inputs and nothing else -- the WRITERS' resolver:

    1. **An explicit ``protocol``** -- the model, or the tool call that fired
       the hook, named the workflow's home. :data:`PLUGIN_HOME` is the plugin
       home.
    2. **The flag this session owns** -- the one home whose active-workflow
       file carries this ``session_id``.

    There is deliberately no third step. Until 2026-09-22 this chain went on
    to the artifact's path (which filed a minip workflow's gate on a bgp file
    in bgp, where minip's ``owed_gates`` never read it), then the workspace's
    ``active_group`` (shared mutable state that any session's ``set``
    rewrites -- six plugin-maintenance G0b rows sit in bgp's journal because
    it said bgp), then a scan of every flag, then the root itself. A write
    that cannot name its workflow's home is not filed by what someone last
    selected: it gets ``None``, and the caller reports rather than writes.
    Readers wanting every outstanding workflow use :func:`find_active_flags`.

    Args:
        protocol: Explicit protocol name, or :data:`PLUGIN_HOME`.
        session_id: The calling session's id -- the hook payload's, via
            ``payload_session_id`` -- matched against the flags' stamp.

    Returns:
        Absolute path to the home, or ``None`` when neither input names one.
    """
    root, _ = _find_protocol_testing_root()
    if root is None:
        return None
    if protocol:
        return protocol_dir_for(root, protocol)
    if session_id:
        return _protocol_dir_for_session(root, session_id)
    return None


def _state_dir(protocol_dir: str) -> Path:
    """Returns the ``.panther-ivy`` state directory inside *protocol_dir*."""
    return Path(protocol_dir) / STATE_DIR_NAME


_WORKFLOW_CONTEXT_FIELDS = frozenset(
    {"workflow", "phase", "started", "last_activity", "session_id"}
)

_WARNED_UNKNOWN_FIELDS: set[str] = set()


# Post-Phase-C canonical workflow names. routing-rules.json was archived in
# Phase D commit 01c9adf; the orchestrator at skills/ivy/SKILL.md and the
# specialised ops-skills (skills/{scaffold,refine,experiment,review,triage,meta}-ops)
# are the authoritative writers, all using the unprefixed names below. The
# builder's skill directory is named `scaffold-ops`; the workflow it writes is
# `build`. `meta` is reserved for plugin maintenance and is not routed; do not
# remove it from `_KNOWN_WORKFLOWS`.
_KNOWN_WORKFLOWS: frozenset[str] = frozenset({
    "build",
    "refine",
    "experiment",
    "review",
    "triage",
    "meta",
})


@dataclass
class WorkflowContext:
    """Active workflow state plus the protocol directory it belongs to.

    The schema has five fields. There is no caller/depth chain: every
    workflow returns to the orchestrator on completion, and the orchestrator
    dispatches the next one.

    Attributes:
        protocol_dir: Absolute path to the protocol directory (parent of
            ``.panther-ivy/``).
        workflow: Name of the active workflow (e.g. ``"build"``, ``"refine"``).
        phase: Current phase within the workflow.
        started: ISO-8601 UTC timestamp when the workflow was set.
        last_activity: ISO-8601 UTC timestamp of the most recent phase
            progress; absent on files written before this field existed.
        session_id: Claude Code session that set this workflow, stamped by
            ``record/workflow-session.py``. The file is deliberately shared
            across sessions so a later session can warm-resume an earlier
            one's workflow, which makes it the wrong basis for "what is THIS
            session doing" -- consumers that need the latter (the style
            overlay) compare this against their own session id, while
            warm-resume ignores it by design. Absent on files written before
            this field existed, and during the brief window after the MCP
            tool rewrites the file and before the hook re-stamps it.
    """

    protocol_dir: str
    workflow: str
    phase: str | None = None
    started: str | None = None
    last_activity: str | None = None
    session_id: str | None = None

    @classmethod
    def current(
        cls,
        protocol: str | None = None,
        session_id: str | None = None,
    ) -> "WorkflowContext | None":
        """Resolve the active workflow context of one home.

        Args:
            protocol: The home's protocol name (or ``plugin``), when the
                event names it -- a tool call's ``protocol`` parameter.
            session_id: The calling session's id, matched against the
                active-workflow ``session_id`` stamp. The two inputs are
                :func:`journal_destination`'s; there is no artifact path and
                no workspace fallback (journal map ticket 06).

        Returns:
            A populated ``WorkflowContext`` when one of the inputs names a
            home whose active-workflow file exists, else ``None``.
        """
        protocol_dir = journal_destination(protocol, session_id)
        if protocol_dir is None:
            return None
        return cls._load(protocol_dir)

    @classmethod
    def visible(cls, session_id: str | None = None) -> "WorkflowContext | None":
        """The one workflow a READER shows: this session's, else the only one.

        For hooks that render or annotate rather than write (journal map
        ticket 06, ruling 8): they sweep every home with
        :func:`find_active_flags` and show this session's own workflow when
        it has one, else the only outstanding workflow there is, else
        nothing -- two foreign flags are not a choice a display should make.
        Never a destination: a writer uses :meth:`current`.

        Args:
            session_id: The payload's session id, when it carries one.

        Returns:
            The context to display, or ``None``.
        """
        own = cls.current(session_id=session_id) if session_id else None
        if own is not None:
            return own
        homes = find_active_flags()
        if len(homes) != 1:
            return None
        return cls._load(homes[0])

    @classmethod
    def _load(cls, protocol_dir: str) -> "WorkflowContext | None":
        from lib.workflow_state.active import get_active_workflow
        state = get_active_workflow(protocol_dir)
        if not state:
            return None
        filtered = {
            k: v for k, v in state.items() if k in _WORKFLOW_CONTEXT_FIELDS
        }
        unknown = set(state.keys()) - _WORKFLOW_CONTEXT_FIELDS
        if new_unknown := unknown - _WARNED_UNKNOWN_FIELDS:
            push_warning(
                f"WorkflowContext dropped unknown fields: {sorted(new_unknown)}"
            )
            _WARNED_UNKNOWN_FIELDS.update(new_unknown)
        if "workflow" not in filtered:
            return None
        return cls(protocol_dir=protocol_dir, **filtered)
