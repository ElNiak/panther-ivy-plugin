#!/usr/bin/env python3
"""Hook I/O: stdin parsing, run_hook_main + its outcome record, the emit helpers."""

from __future__ import annotations

import json
import re
import secrets
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, NoReturn

from lib.hook_utils.workspace import declare_session_end
from lib.plugin_option import plugin_flag


# True once this process has written an envelope to stdout. Read by
# ``run_hook_main`` so a crash guard never adds a second envelope to a stream
# that already carries one.
_emitted = False

# Which *kind* of envelope the first emit was, in the outcome vocabulary
# (``deny`` / ``context`` / ``message`` / ``noop``). First emission wins: a
# hook that denies and then explains itself denied, and that is the fact the
# record has to carry.
_emitted_kind: str | None = None

# Free text a hook wants on its own end row -- the one thing the record cannot
# infer for itself. Set through :func:`set_outcome_detail`; capped by the
# writer, not here, so a caller never has to know the bound.
_outcome_detail: str | None = None


def has_emitted() -> bool:
    """Whether this process has already written a hook envelope to stdout."""
    return _emitted


def set_outcome_detail(text: str) -> None:
    """Record one line of hook-chosen context on this run's end row.

    The outcome vocabulary says *what* a hook did; this says what about. A
    deny records which rule denied, a noop which condition it found. Capped at
    200 bytes by the writer.

    Args:
        text: Free text. Only the last call before the end row survives.
    """
    global _outcome_detail
    _outcome_detail = text


def _reset_emit_state() -> None:
    """Test-only: clear the per-run state between cases in one process."""
    global _emitted, _emitted_kind, _outcome_detail, _last_stdin
    _emitted = False
    _emitted_kind = None
    _outcome_detail = None
    _last_stdin = None


def _utc_now() -> str:
    """The one timestamp format every side-state record row carries."""
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def _cap(value: str, limit: int) -> str:
    """Truncate ``value`` to ``limit`` UTF-8 bytes, never mid-character.

    Byte length rather than character count, because what the cap keeps small
    is the row as written to disk: a value measured in characters can still run
    to several times its limit in bytes.
    """
    raw = value.encode("utf-8")
    if len(raw) <= limit:
        return value
    return raw[:limit].decode("utf-8", errors="ignore")


def run_hook_main(
    event: str | Callable[[], str],
    main: Callable[[], int | None],
) -> NoReturn:
    """Run a hook's ``main`` so that a crash is visible instead of silent.

    Without this, an uncaught exception becomes a traceback on stderr and a
    non-zero exit, and the runtime discards the hook's output — so a hook that
    died is indistinguishable from one that never ran. Only one script guarded
    against that before 2026-09-09 (``workspace/change-notify.py``).

    There is deliberately **no timeout guard**. Measured 2026-09-09 with a hook
    registered at ``"timeout": 1`` that slept 3s: the runtime does fire SIGTERM
    (at ~0.92s), and a handler does get to run, but **neither its stdout nor its
    stderr reaches the user**. A timeout therefore cannot be reported from inside
    the hook by any channel, and adding signal handlers to 34 scripts would be
    dead code. ``mcp/indexing-wait.py``'s ``[ivy-indexing] timed out`` emit has
    never reached anyone for the same reason.

    **The outcome record is how a timeout is observed anyway.** Every run now
    writes a ``start`` row before ``main`` and an ``end`` row after it, to the
    ``HOOK_OUTCOMES`` slot (``.observability/sessions/<sid>/hook-outcomes.jsonl``).
    The end row's ``outcome`` is one of ``context`` / ``message`` / ``noop`` /
    ``deny`` / ``silent`` / ``crash`` / ``exit``, and it carries ``warnings``,
    the number of warnings the run pushed, when there was one: a crash row is
    written before the guard's own line, which is where any still pending
    show. **A start row with no end row,
    past the registration's timeout, is a timeout's evidence** — the runtime
    kills the process before any ``finally`` can run, so the absence is the
    signal, and it is an absence in a file rather than in a transcript. Nothing
    here can raise into the hook: the recorder notes its own failures on
    stderr, and a failure building the record or writing its start row, both
    before ``main``, is also said on the run's own line. It writes nothing at
    all when ``IVY_OBSERVABILITY_ENABLED=0`` or when the payload names no
    session — an ambient id is not this run's, and the run's own line says
    ``outcome record not written`` (hook-review ticket 44).

    **A statusline write result the hook never read rides the end row**
    (Statusline Repair ticket 39, plan-time ruling P1). One read before the
    emit is said on the hook's line by :func:`emit_hook_output`; one written
    after it, or by a hook that never emits, is listed in the end row's
    ``unread_writes`` (``["mcp"]``, ``["mcp+lsp rebuilt"]``), which
    ``/panther-ivy-plugin:hook-outcomes`` lists. A hook that crashed is
    reported by its crash; the guard's own emit names any result left unread.

    **A SessionEnd run names where its workspace-root walk starts, first**
    (:func:`lib.hook_utils.workspace.declare_session_end`). At that event the
    working directory can name another checkout than the session's, and every
    row this function and ``main`` write has to land in the session's own
    record -- the start row included, which is written before ``main`` runs.

    Stdin is read **once**, here, before anything else runs. ``read_stdin``
    returns that stash on every later call, so the three entry scripts that
    never call it are still keyed, and a script that calls it twice no longer
    gets ``{}`` back from a second read that hit EOF.

    Args:
        event: The hook event name to emit under, or a callable returning it —
            the callable form is for scripts that resolve their event from stdin
            (``statusline/sync.py``) and so cannot know it at import time. A
            callable that raises leaves the record's ``event`` as ``unknown``.
        main: The script's entry point. Its return value becomes the exit code,
            which preserves deliberate non-zero exits such as
            ``journaling/contract-check.py``'s ``return 2`` plugin-load block.

    Returns:
        Never; always exits the process.
    """
    payload = read_stdin()
    try:
        resolved = event() if callable(event) else event
    except BaseException:  # noqa: BLE001 - the rows must still name something
        resolved = "unknown"
    if resolved == "SessionEnd":
        # Before the record below is built: its start row is this run's first
        # write, and the rows of one run belong in one session record.
        declare_session_end()
    record = _OutcomeRecord(resolved, payload)
    record.start()
    rc: int | None = None
    try:
        rc = main()
    except SystemExit as exc:
        # argparse's exit-2 on a bad --id/--event, and any explicit sys.exit.
        code, detail = _exit_code(exc.code)
        record.end(
            "exit", code=code, detail=detail, unread_writes=_unread_writes_for_end_row()
        )
        raise
    except BaseException as exc:  # noqa: BLE001 - last line of defence
        record.end("crash", exc=f"{type(exc).__name__}: {exc}", at=_last_frame(exc))
        script = Path(sys.argv[0]).stem or "hook"
        detail = f"{type(exc).__name__}: {exc}"[:200]
        message = f"[ivy-hook] ERROR {script}: {detail}"
        if not has_emitted():
            try:
                emit_hook_output(
                    resolved,
                    system_message=message,
                    additional_context=_crash_notice_context(resolved, exc, payload),
                )
            except Exception:
                # A guard that can itself crash is worse than no guard:
                # emit_hook_output raises on a bad event name or a non-str
                # message by design.
                pass
        # stderr regardless: it is the channel that survives a non-zero exit,
        # and the guard cannot assume its own exit code (see render/project-md.py).
        try:
            sys.stderr.write(message + "\n")
        except Exception:
            pass
        sys.exit(0)
    else:
        code = rc if isinstance(rc, int) else 0
        unread = _unread_writes_for_end_row()
        if code != 0:
            record.end("exit", code=code, unread_writes=unread)
        else:
            record.end(_emitted_kind or "silent", unread_writes=unread)
    finally:
        # A no-op once any branch above has ended, by the idempotency flag.
        # It covers the one case none of them can: a failure inside the crash
        # branch itself, after its own end row was written.
        record.end("exit")
    sys.stdout.flush()
    sys.exit(rc if isinstance(rc, int) else 0)


def _exit_code(code: object) -> tuple[int, str | None]:
    """Split a ``SystemExit.code`` into the process's code and any detail.

    ``sys.exit("message")`` is a legal exit that prints its argument and exits
    1; recording that as ``code: 1`` alone would throw away the only thing that
    says why.

    Returns:
        ``(code, detail)`` — ``(0, None)`` for None, ``(int, None)`` for an
        int, and ``(1, str(code)[:200])`` for anything else.
    """
    if code is None:
        return 0, None
    if isinstance(code, int):
        return int(code), None
    return 1, _cap(str(code), 200)


def _last_frame(exc: BaseException) -> str:
    """``<file>:<line>`` of the frame the exception came from, or ``unknown``.

    The file is rendered relative to ``hooks/scripts/`` when the path has a
    ``scripts`` component — the same rule as :func:`_hook_identity`, so a row's
    ``hook`` and its ``at`` read in one vocabulary — and as a basename
    otherwise (a crash inside the standard library or a third-party package).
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


# The two readiness hooks deny or allow a tool call, so their crash has a
# different consequence from every other hook's and the notice says which.
_READINESS_HOOKS = frozenset({"mcp/health.py", "mcp/indexing-ready.py"})


def _crash_notice(hook: str, event: str, exc_type: str) -> str:
    """The one line the model is told when a hook died before doing its job.

    Pure so it can be asserted directly: the wording is the whole point of the
    notice, and reaching it through a subprocess would pin the plumbing instead.

    Args:
        hook: Identity per :func:`_hook_identity` (``mcp/health.py``).
        event: The resolved hook event name.
        exc_type: The exception's type name.

    Returns:
        One line, no trailing newline.
    """
    if hook in _READINESS_HOOKS:
        consequence = "the readiness check did not run; the call was allowed."
    else:
        consequence = "its gate or effect did not happen for this call."
    return (
        f"[ivy-hook] {hook} crashed on {event} ({exc_type}): {consequence} "
        "Repeats this session are recorded only."
    )


def _crash_notice_context(event: str, exc: BaseException, payload: dict | None) -> str | None:
    """The crash notice to attach to this envelope, or None to attach nothing.

    Three reasons to attach nothing, and none of them is "the crash does not
    matter": the event has no ``additionalContext`` slot in its envelope;
    ``SubagentStart`` and any payload carrying an ``agent_id`` deliver to a
    subagent rather than to the model that will act on the missing effect; or
    this hook has already announced this exception type once this session, in
    which case the end row carries the repeat and the model does not need it
    again.

    The dedupe decision is made inside the ``CRASH_NOTICED`` update, under its
    lock, so two hooks crashing in one turn cannot both read "never announced".
    A payload naming no session has no dedupe available and therefore always
    announces — a repeated notice costs a line, a swallowed one costs a
    silently skipped gate. **Its slot is never written under an ambient id**
    (hook-review ticket 44, landing pass D): keyed on ``IVY_SESSION_ID`` or
    the workspace session file, a sessionless crash used to mark that session's
    (hook, exception type) announced and so swallow its own first notice. No
    separate warning says so: the slot is dedupe state nobody reads back, and
    the repeated notice is the observable consequence.
    """
    if event not in _EVENTS_WITH_HOOK_SPECIFIC_OUTPUT or event == "SubagentStart":
        return None
    if isinstance(payload, dict) and "agent_id" in payload:
        return None
    hook = _hook_identity()
    exc_type = type(exc).__name__
    notice = _crash_notice(hook, event, exc_type)
    key = f"{hook}|{exc_type}"
    try:
        from lib.side_state import CRASH_NOTICED, side_state  # lazy: side_state imports this

        store = side_state(payload)
        if not store.key_from_payload:
            return notice
        stamp = _utc_now()

        def remember(announced):
            current = dict(announced or {})
            current[key] = stamp
            return current

        change = store.update(CRASH_NOTICED, remember)
    except BaseException:  # noqa: BLE001 - a dedupe failure must not eat the notice
        return notice
    if not change.applied:
        return notice
    return notice if key not in (change.previous or {}) else None


#: The events whose input carries a tool call: a row written on one of them
#: names the tool and keeps the call's id.
_TOOL_EVENTS = frozenset({"PreToolUse", "PostToolUse", "PostToolUseFailure"})


def payload_agent(payload: dict | None) -> dict[str, str]:
    """The agent a hook's input names, as the input carries it.

    Inside a subagent most events' input carries ``agent_id`` and
    ``agent_type``; in the main thread it carries neither key. On
    ``SubagentStart`` and ``SubagentStop`` the pair names the agent the event
    is about, on every other event the agent the hook fired inside. Each value
    is copied as carried, never resolved against the dispatch registry, and is
    the empty string when the input carries none, so a row written from it
    always holds both keys. The id, not the type, says that a row is a
    subagent's: a session started with ``--agent`` carries a type and no id.

    Args:
        payload: The hook's stdin payload, or None.

    Returns:
        ``{"agent_id": <str>, "agent_type": <str>}``; a value the input
        carries as anything but a string is written as ``""``.
    """
    data = payload if isinstance(payload, dict) else {}
    pair: dict[str, str] = {}
    for key in ("agent_id", "agent_type"):
        value = data.get(key)
        pair[key] = value if isinstance(value, str) else ""
    return pair


class _OutcomeRecord:
    """One run's pair of rows in the ``HOOK_OUTCOMES`` slot.

    Never raises. Every method is wrapped, because this is bookkeeping inside
    the one function whose job is to stop a hook failing loudly: a recorder
    that raised would turn every hook run into the crash it exists to observe.
    A failure writes a single line to stderr, and the run goes on without the
    record, or without the row that failed. A failure building the record or
    writing its start row is also said on the run's own line, as a pushed
    warning: both happen before ``main``, so the run's emit is still ahead,
    and a lost start row is the trace a timeout of this run would have left.
    The end row is written after the emit, so its failure is noted on stderr
    alone.

    Disabled — writing nothing at all, not an empty row — when observability
    is off (``IVY_OBSERVABILITY_ENABLED`` or the ``observability_enabled``
    plugin option, either one, in any off spelling) or when the payload names
    no session.

    **A row is keyed by the payload's session, or it is not written**
    (hook-review ticket 44, landing pass C). A payload naming no session used
    to be keyed on whatever ``IVY_SESSION_ID`` or the workspace session file
    named — a session this run may not belong to, which is how a sessionless
    test run filed its rows in a live session's record. It is the rule
    ``lib/log_event.py`` follows for ``hook-events.jsonl`` (44bab8f), and it is
    said, not silent: the warning rides this run's own envelope, which is why
    it is pushed here, before ``main`` emits, and not at the end row.

    Both rows name the agent the hook's input names (:func:`payload_agent`).
    An ``overdue`` row, written later about a run that never ended, names that
    run's agent from its start row (``unfinished._overdue_row``).

    The end row counts the warnings the run pushed (``warnings``, written only
    when there was one), whether a line carried them or not. Two cannot be
    counted: one pushed while the end row itself is written, and the
    no-session warning above, whose run writes no row at all.
    """

    def __init__(self, event: str, payload: dict | None) -> None:
        self._t0 = time.monotonic()
        self._enabled = False
        self._ended = False
        self._store = None
        self._base: dict = {}
        try:
            if not plugin_flag("observability_enabled", "IVY_OBSERVABILITY_ENABLED", True):
                return
            from lib.side_state import side_state  # lazy: side_state imports this module

            store = side_state(payload)
            if not store.key_from_payload:
                # An ambient id would file this run under a session it may
                # not belong to (see the class docstring).
                push_warning(
                    "[ivy-hook] outcome record not written: the hook input names "
                    "no session, and an ambient id is not this run's"
                )
                return
            data = payload if isinstance(payload, dict) else {}
            base = {
                "session_id": store.session_key,
                "inv": secrets.token_hex(4),
                "event": event,
                "hook": _hook_identity(),
                "argv": _cap(" ".join(sys.argv[1:]), 200),
                **payload_agent(data),
            }
            if event in _TOOL_EVENTS:
                tool = data.get("tool_name")
                if tool:
                    base["tool"] = _cap(str(tool), 120)
                tool_use_id = data.get("tool_use_id")
                if tool_use_id:
                    base["tool_use_id"] = _cap(str(tool_use_id), 64)
            self._store = store
            self._base = base
            self._enabled = True
        except BaseException as exc:  # noqa: BLE001
            push_warning(
                f"[ivy-hook] outcome record failed while being set up "
                f"({self._note(exc)}); this run is not recorded"
            )

    def start(self) -> None:
        """Write the row that says this hook began. Its pair may never come."""
        if not self._enabled:
            return
        try:
            self._write({"ts": _utc_now(), **self._base, "phase": "start"})
        except BaseException as exc:  # noqa: BLE001
            push_warning(
                f"[ivy-hook] outcome record failed at its start row "
                f"({self._note(exc)}); a timeout of this run would leave no trace"
            )

    def end(
        self,
        outcome: str,
        *,
        exc: str | None = None,
        at: str | None = None,
        code: int | None = None,
        detail: str | None = None,
        unread_writes: list[str] | None = None,
    ) -> None:
        """Write the row that says how this hook finished. Idempotent.

        Idempotence is load-bearing: ``run_hook_main``'s ``finally`` runs on the
        ``raise`` path of a ``SystemExit`` too, so the branch that already ended
        must not be ended a second time.

        Args:
            outcome: One of the vocabulary in :func:`run_hook_main`'s docstring.
            exc: ``"<TypeName>: <message>"`` on a crash. Capped at 200 bytes.
            at: ``<file>:<line>`` of the crashing frame.
            code: The process exit code, on an ``exit``.
            detail: Free text; defaults to whatever :func:`set_outcome_detail`
                last stored. Capped at 200 bytes.
            unread_writes: The statusline write results this run left unread
                after its emit (Statusline Repair ticket 39), as
                ``<sections>`` or ``<sections> rebuilt``. Written only when
                non-empty; at most eight, each capped at 120 bytes.
        """
        if self._ended:
            return
        self._ended = True
        if not self._enabled:
            return
        try:
            row = {"ts": _utc_now(), **self._base, "phase": "end", "outcome": outcome}
            row["ms"] = max(0, int((time.monotonic() - self._t0) * 1000))
            if _warnings_pushed:
                row["warnings"] = _warnings_pushed
            if exc is not None:
                row["exc"] = _cap(exc, 200)
            if at is not None:
                row["at"] = at
            if code is not None:
                row["code"] = code
            text = detail if detail is not None else _outcome_detail
            if text is not None:
                row["detail"] = _cap(str(text), 200)
            if unread_writes:
                row["unread_writes"] = [_cap(str(item), 120) for item in unread_writes[:8]]
            self._write(row)
        except BaseException as exc_inner:  # noqa: BLE001
            self._note(exc_inner)

    def _write(self, row: dict) -> None:
        from lib.side_state import HOOK_OUTCOMES  # lazy: side_state imports this module

        self._store.append_record(HOOK_OUTCOMES, row)

    @staticmethod
    def _note(exc: BaseException) -> str:
        """Report the recorder's own failure where it cannot corrupt stdout.

        Args:
            exc: The exception the recorder caught.

        Returns:
            ``<Type>: <text>``, the description written to stderr, for a
            caller that also says it on the run's line; the type name alone
            when the text cannot be formatted. Never raises.
        """
        described = type(exc).__name__
        try:
            described = f"{described}: {exc}"
            sys.stderr.write(f"[ivy-hook] outcome record failed: {described}\n")
        except Exception:
            pass
        return described


# The runtime's hook event names, copied by hand from Claude Code's hooks
# documentation, which is the only list of them. A test
# (``tests/test_hooks_json_contract.py``) checks that every event
# ``hooks.json`` registers is in this set; nothing can check that the set is
# complete.
VALID_EVENT_NAMES = frozenset({
    "PreToolUse",
    "PostToolUse",
    "PostToolBatch",
    "PostToolUseFailure",
    "UserPromptSubmit",
    "UserPromptExpansion",
    "SessionStart",
    "SessionEnd",
    "Stop",
    "StopFailure",
    "SubagentStart",
    "SubagentStop",
    "Notification",
    "PreCompact",
    "PostCompact",
    "PermissionRequest",
    "PermissionDenied",
    "Setup",
    "TaskCreated",
    "TaskCompleted",
    "TeammateIdle",
    "InstructionsLoaded",
    "ConfigChange",
    "CwdChanged",
    "DirectoryAdded",
    "FileChanged",
    "WorktreeCreate",
    "WorktreeRemove",
    "PreModelSwitch",
    "PostModelSwitch",
    "MessageDisplay",
    "Elicitation",
    "ElicitationResult",
})


_EVENTS_WITH_HOOK_SPECIFIC_OUTPUT = frozenset({
    "PreToolUse",
    "PostToolUse",
    "PostToolBatch",
    "PostToolUseFailure",
    "UserPromptSubmit",
    "SessionStart",
    # SubagentStart accepts additionalContext empirically; see
    # feedback_subagent_start_semantics. The "~2KB cap" this comment used to
    # claim describes a truncation that cannot occur (journaling-writers.md §9)
    # -- contract-inject.py builds its directive in code and never reads a file,
    # so nothing is ever near a cap.
    "SubagentStart",
    # ``Notification`` is deliberately ABSENT, and its absence is narrow
    # rather than principled (hook-review ticket 28, doc item). The runtime
    # does deliver there -- ``_RUNTIME_DELIVERY`` below records ``parent``,
    # measured by ticket 01 -- so this is not a limit being respected. It is
    # that this plugin's ONLY Notification registration is
    # ``observability/observe.py``, which has nothing to inject: it records
    # the event and emits a status line. Adding the event here would widen
    # the allowlist for no consumer. A future Notification hook with real
    # context to inject may add it, citing the measurement rather than
    # re-deriving it.
    #
    # ``SubagentStop`` is absent too, because there the text is no message to a
    # reader: it gives an ended subagent another turn. Only a stop that
    # ``_gives_another_turn`` names may carry it; any other keeps the plain envelope.
})


def _gives_another_turn(event_name: str) -> bool:
    """Whether context emitted now may give the subagent that stops another turn.

    Only at a stop whose input names the agent and says ``stop_hook_active``
    false: the first stop of a run. The turn it gives ends in another stop, whose
    input says true, so a hook that does not look cannot keep an agent running.
    An agent resumed later stops for a first time again, so a hook that may ask
    an agent only once keeps a mark of its own.
    """
    payload = _last_stdin or {}
    return (
        event_name == "SubagentStop"
        and bool(payload.get("agent_id"))
        and payload.get("stop_hook_active") is False
    )


# What the Claude Code runtime does with ``additionalContext`` on each event,
# read from the 2.1.267 binary's zod union and confirmed on the wire
# 2026-09-10.
#
# This is a MEASUREMENT OF THE RUNTIME and is deliberately wider than
# ``_EVENTS_WITH_HOOK_SPECIFIC_OUTPUT`` above, which is this *plugin's own*
# emit allowlist. It is read-only and licenses nothing — in particular it does
# NOT license widening the allowlist to match (what may go out on
# ``SubagentStop`` is ``_gives_another_turn``'s to say):
#
#   * ``Stop`` delivers by re-opening the MAIN MODEL's turn, so a hook emitting
#     there loops forever unless every such hook honours ``stop_hook_active``;
#   * ``SubagentStop`` delivers by re-opening the ENDED SUBAGENT's turn, so the
#     parent orchestrator receives nothing either way — which is precisely why
#     the ledger records a delivery *target* rather than a boolean.
#
# Values: ``parent`` (the model whose turn is running), ``subagent`` (the
# subagent the event starts: its first turn receives the context, the model
# that dispatched it never does), ``continuation-main``,
# ``continuation-subagent``, and ``none`` (measured: the runtime delivers the
# context nowhere). An event absent from this mapping also reads as ``none``.
#
# **An entry is a measurement; an absence is not.** ``PermissionRequest``,
# ``PreCompact`` and ``SessionEnd`` are registered in this plugin's
# ``hooks.json``, and on Claude Code 2.1.294 the runtime refuses the
# ``additionalContext`` envelope on each: ``SessionEnd`` and ``PreCompact``
# reject its ``hookEventName``, and ``PermissionRequest`` accepts only a
# ``decision``. Their explicit ``none`` records that. An event absent from the
# mapping has not been measured; it reads ``none`` by default, which is the
# fail-closed direction (a dropped injection is reported as dropped rather
# than claimed as delivered). Measure an absent event on the wire, with an
# envelope that names it, before adding it.
_RUNTIME_DELIVERY = {
    "PreToolUse": "parent",
    "PostToolUse": "parent",
    "PostToolBatch": "parent",
    "PostToolUseFailure": "parent",
    "UserPromptSubmit": "parent",
    "UserPromptExpansion": "parent",
    "SessionStart": "parent",
    "Setup": "parent",
    "SubagentStart": "subagent",
    "PostModelSwitch": "parent",
    "Notification": "parent",
    "Stop": "continuation-main",
    "SubagentStop": "continuation-subagent",
    "PermissionRequest": "none",
    "PreCompact": "none",
    "SessionEnd": "none",
}

MAX_CONSECUTIVE_MCP_FAILURES = 3


# Last payload parsed by :func:`read_stdin`, so :func:`emit_hook_output` can
# resolve a session id for its ledger row without a signature change (it takes
# no ``hook_input``; only :func:`emit_dedup` threads one). ``run_hook_main``
# reads it before every entry script's ``main``. A payload naming no session
# gets no ledger row -- never one keyed on ``resolve_session_id``'s env chain
# (hook-review ticket 44). Per-process state, like ``_PENDING_WARNINGS`` above.
_last_stdin: "dict | None" = None


_PENDING_WARNINGS: list[str] = []

# How many warnings this process has pushed, drained or not. The outcome
# record's end row carries it, because a drain empties the list and an exit or
# a crash can end the run with warnings no line ever carried.
_warnings_pushed = 0


def push_warning(message: str) -> None:
    """Buffer a developer warning to be drained at next emit_hook_output.

    Library-level helpers called from inside a hook lifecycle cannot safely
    write to stdout (multiple JSON lines corrupt the hook protocol) and
    cannot pick a single valid event name (callers span multiple event
    types). They push warnings here; ``emit_hook_output`` drains the buffer
    and prepends the messages to its ``system_message`` so the user sees
    the warning via the normal hook protocol.

    The buffer is per-process state; each hook invocation runs in its own
    Python process so leakage across hooks is impossible. Every push is also
    counted for the run's end row (``warnings``), whether or not an emit
    drains it.
    """
    global _warnings_pushed
    _PENDING_WARNINGS.append(message)
    _warnings_pushed += 1


def _statusline_unread() -> tuple[str, list]:
    """The statusline library's unread write results, if this hook imported it.

    Consulted through ``sys.modules`` only (Statusline Repair ticket 39,
    default 2): the library imports nothing from this package, and a hook that
    never wrote the statusline pays nothing and imports nothing. The key is the
    module that owns the registry, ``lib.statusline_cache.shared``, not the
    package: a test that pops the package key leaves ``shared`` loaded, and a
    re-imported package reuses it, registry included.

    Returns:
        The library's ``UNREAD_WRITE_MARK`` and what ``take_unread_writes``
        handed over, which it hands over once; ``("", [])`` when the library
        is not loaded.
    """
    library = sys.modules.get("lib.statusline_cache.shared")
    if library is None:
        return "", []
    return library.UNREAD_WRITE_MARK, list(library.take_unread_writes())


def _unread_write_warnings() -> list[str]:
    """One warning per statusline write result this hook never read, for its line.

    Ticket 30's rulings 4 and 5 (user): a result is read once the hook reads
    ``written``, ``reason`` or ``rebuild_clause``, a rebuilt one once it reads
    the clause, and one that was not is said on the hook's line. The check
    itself never fails an emit: a fault is a warning of its own.
    """
    try:
        mark, unread = _statusline_unread()
    except Exception as exc:  # noqa: BLE001 - this runs inside every live hook's emit
        return [f"write-result check failed: {type(exc).__name__}"]
    warnings: list[str] = []
    for item in unread:
        if item.rebuilt:
            warnings.append(
                f"{item.sections} {mark}: it rebuilt {item.path} and the line does not say so"
            )
        else:
            warnings.append(
                f"{item.sections} {mark}: the line does not say whether it landed"
            )
    return warnings


def _unread_writes_for_end_row() -> list[str]:
    """The results left unread after the emit, for the end row (plan-time ruling P1)."""
    try:
        _, unread = _statusline_unread()
    except Exception as exc:  # noqa: BLE001 - the recorder never raises into the hook
        return [f"check failed: {type(exc).__name__}"]
    return [f"{item.sections} rebuilt" if item.rebuilt else item.sections for item in unread]


def drain_warnings() -> list[str]:
    """Drain and return the buffered library warnings.

    Called by ``emit_hook_output`` automatically. Tests may call directly
    to assert without going through the emit machinery.
    """
    drained = _PENDING_WARNINGS[:]
    _PENDING_WARNINGS.clear()
    return drained


def read_stdin() -> dict:
    """Return this hook's parsed stdin payload. Empty dict on failure.

    **Stdin is consumed once per process.** ``run_hook_main`` reads it before
    the script's ``main`` runs, and every later call — including the script's
    own — returns that stash rather than reading again. A second
    ``json.load(sys.stdin)`` would hit EOF, raise, and overwrite the stash with
    ``{}``, so a script that called this twice used to lose its session id
    halfway through its own run.

    Side effect on the first call: the parsed payload is stashed in
    ``_last_stdin`` so :func:`emit_hook_output` can resolve this session's id
    for its injection ledger row. ``emit_hook_output`` takes no ``hook_input``
    and is called from 34 scripts, so a stash is what gives it session scope
    without touching every call site.
    """
    global _last_stdin
    if _last_stdin is not None:
        return _last_stdin
    try:
        data = json.load(sys.stdin)
        _last_stdin = data if isinstance(data, dict) else {}
    except (OSError, EOFError, ValueError, TypeError):
        _last_stdin = {}
    return _last_stdin


def split_tool_name(tool_name: str) -> tuple[str, str]:
    """Split a PostToolUse ``tool_name`` into its MCP server and base tool.

    PostToolUse delivers the *full* MCP tool name
    (``mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_verify``), never the
    bare one. Returning the server segment is what lets a watched-tools
    check tell an ivy-tools result from a Serena one: both servers expose
    a tool called ``ivy_diagnostics``, so matching on the base name alone
    would treat a Serena result as an ivy-tools result.

    Args:
        tool_name: Value of the ``tool_name`` stdin field. A built-in tool
            name, a full MCP name, or anything else.

    Returns:
        ``(server, base)``. For a well-formed ``mcp__<server>__<tool>``
        name, ``server`` is the middle segment and ``base`` is everything
        after the second ``__`` (so a tool name containing ``__`` survives
        intact). For a built-in tool, a name that is not MCP-prefixed, or a
        malformed ``mcp__x`` with no second separator, ``server`` is ``""``
        and ``base`` is ``tool_name`` unchanged.
    """
    if not isinstance(tool_name, str):
        return ("", "")
    parts = tool_name.split("__", 2)
    if len(parts) < 3 or parts[0] != "mcp" or not parts[1]:
        return ("", tool_name)
    return (parts[1], parts[2])


def is_ivy_tool(tool_name: str, base_names: "frozenset[str] | set[str]") -> bool:
    """Whether a PostToolUse ``tool_name`` is one of ivy-tools' own tools.

    The single watched-tools predicate for every PostToolUse consumer of an
    MCP result. Two things must hold and neither is sufficient alone: the
    name must resolve to the ivy-tools server (Serena exposes an
    ``ivy_diagnostics`` of its own, and its result is not ivy-lsp markdown),
    and its base must be watched. A *bare* base name never matches —
    PostToolUse delivers the full MCP name, so a bare one did not come from
    the runtime.

    Args:
        tool_name: Value of the ``tool_name`` stdin field.
        base_names: Bare tool names the caller watches, e.g.
            ``{"ivy_verify", "ivy_compile"}``.

    Returns:
        True iff ``tool_name`` names one of ``base_names`` on the ivy-tools
        MCP server.
    """
    server, base = split_tool_name(tool_name)
    return server.endswith("ivy-tools") and base in base_names


def unwrap_tool_response(raw: object) -> str:
    """Flatten a PostToolUse tool result into the text the server rendered.

    The ivy-lsp MCP server renders every tool result to markdown that opens
    with its reply header, and sends no ``structuredContent`` on stdio, so an
    ivy-tools hook receives a list of text blocks (observed on Claude Code
    2.1.312). Built-in tools, ``Agent`` among
    them, deliver dicts, and the runtime has also used a ``{"content": [...]}``
    envelope, so all shapes are accepted and reduced to one string that
    :func:`lib.hook_utils.rendered_result.parse_rendered_result` can read.

    Args:
        raw: The ``tool_response`` value from PostToolUse stdin.

    Returns:
        A single string. A list yields the ``text`` of each
        ``{"type": "text"}`` block joined by newlines (other block types are
        ignored); a dict carrying a ``content`` list is unwrapped
        recursively; a dict carrying a ``content`` string yields that
        string; any other dict is
        serialised as JSON; a string is returned unchanged; anything else
        yields ``""``. Never raises.
    """
    if isinstance(raw, str):
        return raw
    if isinstance(raw, list):
        texts = [
            block["text"]
            for block in raw
            if isinstance(block, dict)
            and block.get("type") == "text"
            and isinstance(block.get("text"), str)
        ]
        return "\n".join(texts)
    if isinstance(raw, dict):
        if isinstance(raw.get("content"), list):
            return unwrap_tool_response(raw["content"])
        if isinstance(raw.get("content"), str):
            return raw["content"]
        try:
            return json.dumps(raw, default=str)
        except (TypeError, ValueError):
            return str(raw)
    return ""


_BRACKET_TAG = re.compile(r"\[([^\]]{1,40})\]")


def _injection_tag(system_message: str) -> str | None:
    """First bracketed marker in a status line, whatever its case.

    Deliberately not anchored on ``ivy-``: ``[ivy-laws]``, ``[IVY-LINT]`` and
    ``[G2 modeling gate]`` are all live prefixes (see
    ``.claude/rules/output-style.md``), and an ``[ivy-*]``-only pattern would
    miss two of the three.
    """
    match = _BRACKET_TAG.search(system_message or "")
    return match.group(1) if match else None


def _format_bytes(count: int) -> str:
    """Render a byte count for the injection suffix (``412 B`` / ``1.6 KB``)."""
    return f"{count} B" if count < 1024 else f"{count / 1024:.1f} KB"


def _mirror_enabled() -> bool:
    """Whether full-mirror mode echoes the injected text to the terminal.

    Off by default. The mirror is the one part of the injection-visibility
    mechanism with a real cost — ``record/skill-invocation.py`` injects up to
    8,000 characters of auto-loaded references — so it is the only part behind
    a switch: the ``injection_mirror`` plugin option, which reaches a hook as
    ``CLAUDE_PLUGIN_OPTION_INJECTION_MIRROR``, or ``IVY_INJECTION_MIRROR``, on
    if either says on (Statusline Repair ticket 16, ruling 7).
    """
    return plugin_flag("injection_mirror", "IVY_INJECTION_MIRROR", False)


def _hook_identity() -> str:
    """This hook's path relative to ``hooks/scripts/``, else its stem."""
    try:
        parts = Path(sys.argv[0]).resolve().parts
    except (OSError, ValueError, IndexError):
        return "unknown"
    if "scripts" in parts:
        return "/".join(parts[parts.index("scripts") + 1:]) or "unknown"
    return Path(sys.argv[0]).stem or "unknown"


def _write_ledger_row(
    event_name: str,
    tag: str | None,
    additional_context: str,
    emitted: bool,
    delivers_to: str,
) -> None:
    """Append one row to this session's injection ledger.

    This function performs no I/O of its own: ``lib.side_state``'s
    ``append_record`` owns the write and reports a refusal itself, under
    ``[ivy-side-state]``. It no longer carries a blanket ``except (OSError,
    ValueError, ImportError): return`` — the "never raises" claim that used to
    open this docstring described that guard — so an ``ImportError`` from
    ``lib.side_state`` escapes to ``run_hook_main``, which turns it into an
    ``[ivy-hook] ERROR``. Loud beats a silently skipped ledger row.

    The ledger (``.observability/sessions/<sid>/injections.jsonl``) is the
    output-side counterpart to ``observability/observe.py``'s
    ``hook-events.jsonl``, which records hook *input*. The two cannot merge:
    every hook invocation is its own process, so the observer cannot see what
    another hook's ``emit_hook_output`` wrote. Sibling file, same directory.

    A row is written only for a non-empty ``additional_context`` — an emit
    carrying no context is not an injection.

    A row names the agent the hook's input names (:func:`payload_agent`), and
    on a tool event it keeps the call's ``tool_use_id``, capped at 64
    characters as the outcome record caps it, so an injection joins to its
    tool call and, through the event log, to the agent that made the call.

    **A row is keyed by the payload's session, or it is not written**
    (hook-review ticket 44, landing pass D) — the rule :class:`_OutcomeRecord`
    and ``lib/log_event.py`` already follow. A payload naming no session used
    to be ledgered under whatever ``IVY_SESSION_ID`` or the workspace session
    file named, a session this run may not belong to. Such a run now writes no
    row and says so on the line being annotated: this runs before the drain,
    so the warning rides the same envelope.

    Concurrency: PostToolUse hooks fire in parallel, so several hook processes
    append here with no lock. That ``O_APPEND`` discipline lives in the
    append-log kind — ``lib/side_state/_store.py::append_record`` is the one
    writer of an append-log; it checks no row size, and its comment says what
    was measured of concurrent appends. ``first_line`` is still truncated to
    120 characters, so a row stays small to read whatever text was injected.
    (``PIPE_BUF`` is a *pipe* guarantee and does not govern a regular file.)

    Args:
        event_name: The hook event this emit is for.
        tag: Bracketed marker from the status line, or None.
        additional_context: The injected text. Measured, never stored whole.
        emitted: Whether the text reached the envelope, i.e. whether
            ``event_name`` is in ``_EVENTS_WITH_HOOK_SPECIFIC_OUTPUT`` or
            :func:`_gives_another_turn` let it through.
        delivers_to: What the runtime would do with it per
            ``_RUNTIME_DELIVERY`` — ``parent`` / ``subagent`` /
            ``continuation-main`` / ``continuation-subagent`` / ``none``.
    """
    if not plugin_flag("observability_enabled", "IVY_OBSERVABILITY_ENABLED", True):
        return
    from lib.side_state import INJECTIONS, side_state  # lazy: side_state imports this module

    store = side_state(_last_stdin)
    if not store.key_from_payload or store.session_key is None:
        # An ambient id would file this injection under a session it may not
        # belong to (see the docstring).
        push_warning(
            "[ivy-hook] injection ledger row not written: the hook input names "
            "no session, and an ambient id is not this run's"
        )
        return

    lines = additional_context.splitlines()
    row = {
        "ts": _utc_now(),
        "session_id": store.session_key,
        "event": event_name,
        "hook": _hook_identity(),
        "tag": tag,
        "bytes": len(additional_context.encode("utf-8")),
        "first_line": lines[0][:120] if lines else "",
        "emitted": emitted,
        "delivers_to": delivers_to,
        **payload_agent(_last_stdin),
    }
    if event_name in _TOOL_EVENTS and isinstance(_last_stdin, dict):
        tool_use_id = _last_stdin.get("tool_use_id")
        if tool_use_id:
            row["tool_use_id"] = _cap(str(tool_use_id), 64)
    store.append_record(INJECTIONS, row)


def emit_hook_output(
    event_name: str,
    *,
    system_message: str,
    additional_context: str | None = None,
    deny_reason: str | None = None,
) -> None:
    """Print a Claude Code advanced-protocol hook JSON decision to stdout.

    Two envelope shapes per the runtime schema. For events in
    ``_EVENTS_WITH_HOOK_SPECIFIC_OUTPUT`` the helper emits::

        {"hookSpecificOutput": {"hookEventName": ..., ...}, "systemMessage": ...}

    For every other event the helper emits only top-level fields, and
    ``additional_context`` has no home in that envelope — so callers targeting
    them should pass ``system_message`` only. One stop is the exception: context
    emitted at the first ``SubagentStop`` of a run takes the first shape,
    and the subagent answers once more (:func:`_gives_another_turn`).

    **That omission is this plugin's own policy, not a runtime limit, and the
    two used to be conflated here.** This paragraph read "the runtime rejects
    ``hookSpecificOutput`` entirely" for ``Stop``, ``SubagentStop`` and
    ``Notification``; measurement (hook-to-tool-contract ticket 01) found the
    runtime *delivers* on all three — ``Notification`` to the running model,
    ``Stop`` and ``SubagentStop`` as same-turn continuations. ``_RUNTIME_DELIVERY``
    below records what the runtime actually does; the allowlist records what this
    plugin chooses to emit, and it stays narrower on purpose (a ``Stop`` hook
    emitting context loops unless every such hook honours ``stop_hook_active``,
    and ``SubagentStop`` reaches only the ended subagent, never the parent).

    Nor is the drop silent any more: see **Injection visibility** below.

    The caller MUST return via a normal exit 0 after calling this function.
    Per the Claude Code hooks protocol (https://code.claude.com/docs/en/hooks),
    JSON output is only processed on exit 0; ``sys.exit(2)`` would cause the
    JSON payload to be ignored entirely and fall back to the legacy
    block-on-exit-2 contract, which discards ``deny_reason`` and
    ``additional_context``.

    For PreToolUse hooks, passing ``deny_reason`` sets
    ``permissionDecision: "deny"`` in the envelope and blocks the tool call.
    This is the authoritative blocking mechanism; do not combine it with
    ``sys.exit(2)``.

    **Injection visibility** (hook-to-tool-contract ticket 08, 2026-09-10).
    ``systemMessage`` reaches the user's terminal and never the model;
    ``additionalContext`` reaches the model and never the user. Nothing used to
    join them, so a user could not see what a hook had put in front of the
    model. Whenever ``additional_context`` is non-empty this function now also:

    * appends a size suffix to ``system_message`` — ``-> model 1.6 KB`` when the
      text reached the envelope, ``-> model DROPPED (<Event>)`` when it did not;
    * writes one row to the session's injection ledger
      (``.observability/sessions/<sid>/injections.jsonl``), recording ``emitted``
      and ``delivers_to``;
    * pushes a warning when the text will not reach its intended reader, with
      different text depending on whether this plugin's allowlist dropped it or
      the runtime rejects the event outright;
    * echoes the whole injected text, ``  | ``-prefixed, when
      ``IVY_INJECTION_MIRROR`` is set.

    The ledger and the suffix are unconditional (the ledger honours
    ``IVY_OBSERVABILITY_ENABLED`` and the payload-session rule in
    :func:`_write_ledger_row`); only the mirror is switched. Read
    ``/panther-ivy-plugin:injections`` renders a session's ledger.

    **A statusline write result the hook never read is said on this line**
    (Statusline Repair ticket 39, from ticket 30's rulings 4 and 5):
    ``WARN: <sections> write result unread: the line does not say whether it
    landed``, or ``…: it rebuilt <path> and the line does not say so`` for a
    rebuild whose clause was not read. Asked of the statusline library through
    ``sys.modules`` only, so a hook that never imported it pays nothing.

    The first call also fixes this run's ``_emitted_kind`` — ``deny`` /
    ``context`` / ``message`` — which is what ``run_hook_main`` records as the
    outcome of a hook that returned cleanly. First emission wins: a hook that
    denies and then explains itself denied.

    Args:
        event_name: Hook event name, e.g. ``"PreToolUse"`` / ``"PostToolUse"``
            / ``"Stop"``. Determines which envelope shape is emitted.
        system_message: REQUIRED top-level ``systemMessage`` shown to the user
            in the Claude Code UI out-of-band from the model. Every hook
            surface must surface what it did, even on no-op paths
            (e.g. ``"[ivy-workspace-scope] no-op (non-.ivy file)"``). Pass
            ``""`` to suppress — empty string skips the JSON field via the
            ``if system_message:`` guard below. ``None`` raises ``TypeError``
            so accidental omission is loud.
        additional_context: Optional string surfaced to the model as
            ``hookSpecificOutput.additionalContext``. Meaningful only for
            events in ``_EVENTS_WITH_HOOK_SPECIFIC_OUTPUT`` and at the first
            ``SubagentStop`` of a run; ignored otherwise.
        deny_reason: Optional string that turns the envelope into a blocking
            deny decision. Sets ``hookSpecificOutput.permissionDecision`` to
            ``"deny"`` and ``permissionDecisionReason`` to this value. Valid
            only for PreToolUse hooks.

    Raises:
        TypeError: If ``system_message`` is not a ``str``. Empty string is
            allowed and suppresses the field.

    Returns:
        None. Output is printed to stdout as a single JSON line.
    """
    if not isinstance(system_message, str):
        raise TypeError(
            "emit_hook_output requires system_message: str (got "
            f"{type(system_message).__name__}). Pass an empty string to "
            "suppress the systemMessage field; None is not allowed because "
            "every hook surface must explicitly state whether it produces "
            "a status line."
        )

    if event_name not in VALID_EVENT_NAMES:
        raise ValueError(
            f"emit_hook_output got unknown event_name {event_name!r}; "
            f"expected one of {sorted(VALID_EVENT_NAMES)}. Typo guard: a "
            "misspelled event name silently falls outside the runtime's "
            "allow-list and the additionalContext field is dropped without "
            "warning, so we raise here instead."
        )

    # --- Injection accounting (hook-to-tool-contract ticket 08) -------------
    # Computed BEFORE the drain below, because a dropped-injection warning has
    # to be in the buffer for ``drain_warnings`` to pick up. The resulting
    # composition order is:
    #     WARN: <cause> | [ivy-tag] <message> -> model <size|DROPPED>
    tag = _injection_tag(system_message)
    delivers_to = _RUNTIME_DELIVERY.get(event_name, "none")
    context_emitted = bool(additional_context) and (
        event_name in _EVENTS_WITH_HOOK_SPECIFIC_OUTPUT
        or _gives_another_turn(event_name)
    )
    if additional_context and not context_emitted:
        if delivers_to == "none":
            # The runtime rejects the envelope outright, so io.py is not the
            # cause and saying "allowlist" here would misattribute it.
            push_warning(
                f"additionalContext passed on {event_name}, which the runtime "
                "rejects - dead channel"
            )
        else:
            push_warning(
                f"additionalContext dropped by io.py's allowlist on "
                f"{event_name} (runtime delivers: {delivers_to})"
            )

    # Latched, then ledgered, then drained — in that order, and the order is
    # the point (hook-review ticket 28, site 4).
    #
    # The latch is set BEFORE either write: a signal landing mid-``print`` then
    # yields one truncated line rather than two envelopes, which is the failure
    # mode ``mcp/indexing-wait.py`` documented as confusing the runtime parser.
    #
    # The ledger row is written BEFORE the drain because writing it can itself
    # push a warning: ``side_state.append_record`` reports a refused write
    # through ``push_warning`` (``[ivy-side-state] <slot>: <path>: <errno>``).
    # With the drain running first, that warning landed in a buffer nothing
    # would read again and died at process exit — so a ledger that had silently
    # stopped recording was indistinguishable from one with nothing to record.
    # It now rides this same line.
    global _emitted, _emitted_kind
    _emitted = True
    if _emitted_kind is None:
        if deny_reason:
            _emitted_kind = "deny"
        elif additional_context:
            _emitted_kind = "context"
        else:
            _emitted_kind = "message"
    if additional_context:
        _write_ledger_row(
            event_name, tag, additional_context, context_emitted, delivers_to
        )

    # Statusline Repair ticket 39: a write result this hook never read is said
    # on its line. Pushed before the drain, for the reason the ledger row is.
    for warning in _unread_write_warnings():
        push_warning(warning)

    if pending := drain_warnings():
        warn_prefix = "WARN: " + "; ".join(pending)
        system_message = (
            f"{warn_prefix} | {system_message}" if system_message else warn_prefix
        )

    if additional_context and tag != "ivy-obs":
        # ``[ivy-obs]`` is exempt from the suffix for the same reason it is
        # exempt from the T1/T2/T3 write discipline: it fires on every event
        # and would flood the scrollback. In practice the exemption is
        # self-enforcing — the observability writers carry no additionalContext
        # under that tag — but it is stated so a future one inherits it.
        suffix = (
            f"-> model {_format_bytes(len(additional_context.encode('utf-8')))}"
            if context_emitted
            else f"-> model DROPPED ({event_name})"
        )
        system_message = f"{system_message} {suffix}" if system_message else suffix
        if _mirror_enabled():
            mirror = "\n".join(f"  | {line}" for line in additional_context.splitlines())
            system_message = f"{system_message}\n{mirror}" if mirror else system_message

    output: dict = {}
    if event_name in _EVENTS_WITH_HOOK_SPECIFIC_OUTPUT or context_emitted:
        hook_output: dict = {"hookEventName": event_name}
        if deny_reason:
            hook_output["permissionDecision"] = "deny"
            hook_output["permissionDecisionReason"] = deny_reason
        if additional_context:
            hook_output["additionalContext"] = additional_context
        output["hookSpecificOutput"] = hook_output
    if system_message:
        output["systemMessage"] = system_message
    # Both the latch and the ledger row are already written, above. Writing
    # them before the print over-reports rather than under-reports,
    # deliberately: if a signal lands mid-``print``, a row recording what this
    # hook attempted is a truer record than silence.
    print(json.dumps(output))


def emit_noop(event_name: str, reason: str) -> None:
    """Emit a low-priority status line for hooks that ran but did nothing.

    Convention: status messages emitted via this helper carry the
    ``[ivy-noop]`` prefix so the user can visually filter them from
    action-bearing status lines.

    The outcome recorded for a run whose first emit came through here is
    ``noop`` rather than ``message``: "ran and chose to do nothing" and "ran
    and said something" are the two states an outcome record exists to tell
    apart, and the envelope alone cannot.

    Args:
        event_name: Hook event name (passed through to :func:`emit_hook_output`).
        reason: Short human-readable description of why the hook took no
            action. Combined into a ``"[ivy-noop] <reason>"`` system message.
    """
    global _emitted_kind
    first = _emitted_kind is None
    emit_hook_output(event_name, system_message=f"[ivy-noop] {reason}")
    if first:
        _emitted_kind = "noop"


def emit_dedup(
    event_name: str,
    dedup_key: str,
    *,
    system_message: str,
    hook_input: dict | None = None,
    additional_context: str | None = None,
    deny_reason: str | None = None,
) -> None:
    """Emit ``system_message`` only when it differs from the previous emission for ``dedup_key`` in this session.

    Suppresses chatter when the same hook fires repeatedly with the
    same status line (the canonical case is the panther-ivy MCP
    PreToolUse hooks firing on every ``ivy_workflow_state`` call).
    State is the ``HOOK_DEDUP`` side-state document, so suppression
    survives across hook process boundaries — every hook invocation
    spawns a fresh Python process and would otherwise have no way to
    compare against the previous emission. The duplicate decision runs
    inside that slot's ``update``, under its lock: two hooks firing in
    one turn would otherwise both see "new" and both emit.

    Important: model-facing context (``additional_context``) and
    blocking decisions (``deny_reason``) are NEVER deduplicated. The
    model needs the context every call regardless of repetition, and a
    blocking decision must always reach the runtime. Only the
    ``system_message``-only path is suppressed.

    **The cache is the payload's session's, or it is not touched**
    (hook-review ticket 46, applying ticket 44's rule). A payload naming no
    session used to be keyed on ``IVY_SESSION_ID`` or the workspace session
    file: a sessionless run filed its line in THAT session's slot, and a
    repeat was then swallowed as a duplicate of a line a peer never saw.
    Such a run now takes the path an unknown session always took -- no slot,
    and the line every time. No separate warning says so: the slot is dedupe
    state nobody reads back, and the repeated line is the observable
    consequence (the crash notice's rule, d8f3e8b).

    Args:
        event_name: Hook event name (passed through to :func:`emit_hook_output`).
        dedup_key: Stable per-call-site identifier (typically the bracket
            tag — ``"ivy-ready"`` / ``"ivy-health"``). Two emissions
            sharing this key are duplicates iff their ``system_message``
            is identical.
        system_message: User-visible status line. Compared verbatim
            against the cached value; any change re-fires the emission
            and updates the cache.
        hook_input: Threaded to ``side_state`` for session keying.
        additional_context: Optional model-facing context. Forces
            emission regardless of cache state.
        deny_reason: Optional blocking reason. Forces emission and
            never deduplicates.
    """
    if deny_reason is not None or additional_context is not None:
        emit_hook_output(
            event_name,
            system_message=system_message,
            additional_context=additional_context,
            deny_reason=deny_reason,
        )
        return

    from lib.side_state import HOOK_DEDUP, side_state  # lazy: side_state imports this module

    store = side_state(hook_input)
    if not store.key_from_payload:
        # An ambient id's slot is another session's (see the docstring).
        emit_hook_output(event_name, system_message=system_message)
        return

    outcome: dict[str, bool] = {}

    def decide(cache):
        # Under the slot's lock, so two hooks firing in one turn cannot both
        # see "new" and both emit.
        cache = dict(cache or {})
        outcome["duplicate"] = cache.get(dedup_key) == system_message
        if outcome["duplicate"]:
            return cache
        cache[dedup_key] = system_message
        return cache

    store.update(HOOK_DEDUP, decide)
    if outcome.get("duplicate"):
        emit_noop(event_name, f"deduplicated ({dedup_key})")
        return
    # Unusable root or a failed slot setup: `decide` never ran and `outcome` is
    # empty, so the message is emitted unconditionally -- the same degraded
    # path a payload naming no session takes above.
    emit_hook_output(event_name, system_message=system_message)
