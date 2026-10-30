#!/usr/bin/env python3
"""SessionStart hook: mirror active-workflow into statusline cache (also PostToolUse); refresh ``model``, ``lsp`` and ``claim`` and heal ``mcp`` at each prompt and turn end.

The per-workspace statusline cache JSON at
``~/.claude/panther-ivy-plugin/cache/<hash>/<group>/statusline.json`` holds the
``workflow.*`` section that the statusline ``wf:`` segment renders. Cache
writes are event-driven (workflow transitions, MCP probes) and never re-read
from the canonical source-of-truth at session
boundaries. If the cache was last written before the active-workflow YAML
changed (e.g. across a manual edit or a several-day gap with no workflow
transitions), the statusline keeps rendering the stale token indefinitely.

This hook closes that gap by mirroring the active-workflow YAML into the
cache on these events:

* **SessionStart** — runs once per session, after
  ``cleanup/stale-workflow.py`` has had a chance to delete stale
  active-workflow files. The mirror reflects whatever survives.
* **PostToolUse** with matcher ``mcp__.*ivy_workflow_state`` — runs on
  every ``ivy_workflow_state(action="set"|"clear")`` MCP call, so a
  mid-session workflow transition is reflected in the statusline before
  the next turn-boundary render. Without this leg the cache stays at
  its SessionStart value until the next session.
* **PostToolUse** with matcher ``mcp__.*ivy_workspace`` (Statusline Repair
  ticket 08 Q2, landed by 17) — the ``workflow`` section lives in the
  selected group's partition, so a group selected again kept whatever it
  held when it was last left: a workflow that had since ended, with nothing
  to clear it. After an ``ivy_workspace`` call the hook reads the new
  selection from the state file and re-syncs that partition, clearing it when
  no flag is left to mirror.

**UserPromptSubmit and Stop refresh Session sections, not the workflow**
(Statusline Repair ticket 53, landing 51's R3). The ``model`` Session section
-- this session's MCP server's semantic model (52) -- was written only at
SessionStart and on an ivy-tools PreToolUse, so a session that made no
ivy-tools call kept ``model:building`` on its bar long after the model landed.
``lsp`` is refreshed the same way: a ``/clear`` keeps the Claude Code process and
its Language Server, and nothing else rewrites ``lsp`` before an ivy-tools call.
On these two events the hook re-reads each section in
``_TURN_BOUNDARY_READERS`` and writes it to this session's file only when its
value changed (``skip_if`` under the file's lock, ``last_checked_at`` aside).
The line is ``systemMessage`` only (plan-time ruling P1): Stop is outside the
``additionalContext`` allowlist and would re-open the main model's turn, and a
bar refresh is presentation. Every exit still emits, so an unchanged value is an
``[ivy-noop]`` line. The workflow mirror below does not run on these events.

**The same two events heal ``mcp``.** A live server beside a cached ``down`` or
``unknown`` renders ``mcp:?``, and the other writers of ``mcp`` run on an
ivy-tools call, so a session that makes none would keep the ``?``. After the
readers the hook calls the one heal rule (``lib/mcp_heal.py``): ``up`` only when
a live PID file of this session's is newer than the record. That step is not a
reader, because the rule writes for itself under its own check. The line names
``mcp`` on every run, a record that needs no heal included.

**The same two events refresh ``claim``**, the tickets this session holds in a ``.scratch/``
tracker, in a step between the readers and the heal. The rule is ``lib/ticket_claim.py``'s,
shared with ``statusline/claim.py``, which serves session start and the Write or Edit of a
ticket. The step is not a reader either: with the plugin option ``enable_ticket_claim`` off it
removes a value left from when the option was on, and a scan that could not finish says why, so
it writes for itself and names its own reasons. It needs the payload's ``cwd``, where the walk
to the tracker starts. A claim written through Bash is seen here, at the turn's end.

**A typed ``/ivy status`` also gets the hand-run maps**, the one prompt on which this hook hands
the model context. With ``enable_ticket_claim`` on, the claim step reads every ticket header once
and the same scan gives one row per map that has open tickets (``ticket_claim.map_counts``); the
rows reach the model as ``additionalContext`` under ``[ivy-maps]``, and the orchestrator's status
view copies them. The prompt is read from the payload, as typed: ``/ivy status`` or
``/panther-ivy-plugin:ivy status`` and nothing else, so a request for the same view in prose gets
no rows. Only a hook can do this, because a command the model runs never sees the option; and it
is read at the prompt, because a map's frontier is a value other sessions change. With the option
off nothing is listed and the line says so; a tracker that cannot be read is told to the model as
not listed, with the reason. Stop never carries it.

The hook is a *mirror*, not a normalizer: per
``.claude/rules/journaling-contract.md`` §9 and
``feedback_no_backward_compat_shims``, hooks must not silently rewrite
legacy ``workflow-*`` names. If the YAML holds a canonical name (in
``workflow_state._KNOWN_WORKFLOWS``) the cache is updated. If the YAML
holds a legacy or unknown value the cache ``workflow`` section is cleared
so the statusline falls back to its cold-start visual, and the user is
told how to set a canonical workflow or clear the flag.

The hookEventName in the emitted JSON envelope is detected from stdin
so a single script services every delivery path without duplication.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lib.hook_utils import (  # noqa: E402
    VALID_EVENT_NAMES,
    emit_hook_output,
    emit_noop,
    read_stdin,
    run_hook_main,
    session_selection,
)
from lib.statusline_cache import (  # noqa: E402
    UNCHANGED,
    NoWorkspaceRoot,
    cache_path_for,
    clear_section,
    update_section,
    update_session_section_from_hook,
)
from lib import server_evidence, ticket_claim  # noqa: E402
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.mcp_heal import HEALABLE, heal_mcp_section  # noqa: E402
from lib.workflow_state import (  # noqa: E402
    _KNOWN_WORKFLOWS,
    active_workflow_path,
    find_active_flags,
    get_active_workflow,
    home_label,
)
from lib.workspace_root import launcher_workspace_root  # noqa: E402


def _set_protocol(hook_input: dict) -> str | None:
    """The protocol an ``ivy_workflow_state(action="set")`` call names, if any.

    Args:
        hook_input: The parsed hook payload.

    Returns:
        ``tool_input.protocol`` on a PostToolUse ``ivy_workflow_state`` set;
        ``None`` on every other event, tool, action or shape. An
        ``ivy_workspace`` set declares ``group``, not ``protocol``: a
        ``protocol`` key there is undeclared, dropped by the server, and proves
        nothing about which flag was written (ticket 17, when this hook began
        firing on ``ivy_workspace`` too).
    """
    if hook_input.get("hook_event_name") != "PostToolUse":
        return None
    if not str(hook_input.get("tool_name", "")).endswith("ivy_workflow_state"):
        return None
    tool_input = hook_input.get("tool_input")
    if not isinstance(tool_input, dict) or tool_input.get("action") != "set":
        return None
    protocol = tool_input.get("protocol")
    return protocol if isinstance(protocol, str) and protocol else None


def _home_to_mirror(
    homes: list[str],
    session_id: str | None,
    active_group: str,
    set_protocol: str | None = None,
) -> str | None:
    """The one outstanding workflow the statusline shows, or ``None``.

    **A ``set`` names its own home** (hook-review ticket 44).
    ``record/workflow-session.py`` stamps ``session_id`` onto the flag a
    ``set`` just wrote, on the same PostToolUse event as this hook and in
    parallel with it; the engine drops the stamp on every ``set``. When this
    hook runs first the new flag is unstamped, "this session's own flag" finds
    nothing, and the fallbacks below mirrored the active group's flag -- a
    peer's -- or, with two flags and no group match, none. The home the call
    names is therefore preferred, provided its flag is unstamped or stamped
    with this session: a peer's stamp there means the ``set`` did not land in
    it (the engine refused it), and the call then proves nothing.

    Args:
        homes: Every home with a flag, from ``find_active_flags``.
        session_id: This session's id from the payload, when it carries one.
        active_group: The workspace's selected group (the cache partition).
        set_protocol: The protocol a PostToolUse ``set`` names, else ``None``.

    Returns:
        The home a ``set`` just wrote, as above; else this session's own flag
        when it has exactly one; else the flag of the active group's protocol;
        else the only flag there is; else ``None``.
    """
    if not homes:
        return None
    if set_protocol:
        for home in homes:
            if home_label(home) != set_protocol:
                continue
            owner = (get_active_workflow(home) or {}).get("session_id")
            if owner is None or owner == session_id:
                return home
    if session_id:
        mine = [
            home
            for home in homes
            if (get_active_workflow(home) or {}).get("session_id") == session_id
        ]
        if len(mine) == 1:
            return mine[0]
    for home in homes:
        if Path(home).name == active_group:
            return home
    return homes[0] if len(homes) == 1 else None


def _read_cache_workflow(
    workspace_root: str,
    active_group: str,
) -> dict | None:
    """Return the existing cache ``workflow`` section for this active_group.

    The lookup is partition-scoped so a session in ``active_group=quic`` does
    not see ``active_group=bgp``'s prior workflow value when computing the
    ``(was: <prev>)`` chunk of the T3 banner.

    A body that is not a JSON object reads as no section. It raised
    ``AttributeError`` on ``[]`` into the crash guard until ticket 17 (found
    landing 12); ``ValueError`` covers bytes that are not text as well as bad
    JSON. A root with no Workspace root has no section to read (Statusline
    Repair ticket 18): ``cache_path_for`` raises for it, and that must not
    reach the crash guard.
    """
    try:
        path = cache_path_for(workspace_root, active_group)
    except NoWorkspaceRoot:
        return None
    if not path.exists():
        return None
    try:
        with open(path) as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    section = data.get("workflow") if isinstance(data, dict) else None
    return section if isinstance(section, dict) else None


# The events at which this hook refreshes Session sections instead of mirroring the
# workflow (Statusline Repair ticket 53, from 51's R3): every prompt and every turn end.
_TURN_BOUNDARY_EVENTS = frozenset({"UserPromptSubmit", "Stop"})


def _model_reading(session_id: str) -> dict | None:
    """This session's ``model`` Session section by its MCP log, or None when the log was not read.

    The reading 52's two writers record (``server_evidence.model_section``), owner-gated, one pass
    over the whole log (~30 ms on the largest live log, 4 MB, on 2026-10-05). ``unknown`` means the
    log was not read, and 52 records no ``model`` then, so ``model:?`` keeps meaning no evidence.

    Args:
        session_id: The payload's session id.

    Returns:
        The section whole, or None for "no evidence, write nothing".
    """
    section = server_evidence.model_section(server_evidence.mcp_log(session_id))
    return None if section.get("status") == "unknown" else section


def _lsp_reading(session_id: str) -> dict | None:
    """This session's ``lsp`` Session section by its Language Server's log, or None when not read.

    The reading ``mcp/indexing-ready.py`` and ``mcp/indexing-wait.py`` record
    (``server_evidence.lsp_section``), owner-gated, one pass over the log: a median 53 ms on the
    largest live LSP log, 9.3 MB, when it was added. The log is the one this Claude Code process's
    Language Server writes, found through its launcher's pointer after a ``/clear``
    (``server_evidence.lsp_log_path``). ``unknown`` -- only logs whose launcher borrowed the id,
    or one that could not be read -- records nothing, as ``model``'s does.

    Args:
        session_id: The payload's session id.

    Returns:
        The section whole, or None for "no evidence, write nothing".
    """
    section = server_evidence.lsp_section(server_evidence.lsp_log(session_id))
    return None if section.get("status") == "unknown" else section


# Each Session section refreshed at a turn boundary: its name, its reader (the section whole, or
# None for no evidence) and what None means on the line. ``mcp`` is not among them: its heal
# writes for itself under its own check (``_heal_mcp``). A reader returning ``up`` would leave
# the loop's ``_unchanged`` as the only check under the lock, and that replaces a ``starting``.
_TURN_BOUNDARY_READERS: tuple[tuple[str, Callable[[str], dict | None], str], ...] = (
    ("model", _model_reading, "no readable MCP log of this session's"),
    ("lsp", _lsp_reading, "no attributable LSP log of this session's"),
)

# Every Session section a turn boundary considers, as the two gate lines name them.
_TURN_BOUNDARY_SECTIONS = (
    *(name for name, _read, _unread in _TURN_BOUNDARY_READERS),
    "claim",
    "mcp",
)


def _unchanged(value: dict) -> Callable[[dict | None], bool]:
    """A ``skip_if`` holding when the current section equals ``value``, ``last_checked_at`` aside.

    Every write of a section in ``_SECTIONS_WITH_TIMESTAMP`` stamps it, so the stamp would make
    every reading a change. Any other key counts: ``late: true`` appearing or going is one (52's
    Comment on 53). The predicate runs under the session file's lock.
    """

    def holds(current: dict | None) -> bool:
        if not isinstance(current, dict):
            return False
        return {k: v for k, v in current.items() if k != "last_checked_at"} == value

    return holds


def _describe(section: dict | None) -> str:
    """A Session section as its line names it: ``ready``, ``building, late``, or ``<none>``."""
    if not isinstance(section, dict):
        return "<none>"
    status = str(section.get("status") or "?")
    return f"{status}, late" if section.get("late") else status


def _heal_mcp(session_id: str) -> tuple[str, bool]:
    """Attempt the heal of ``mcp`` and say what happened, for this run's line.

    A live server beside a cached ``down`` or ``unknown`` renders ``mcp:?``, and the other writers
    of ``mcp`` run on an ivy-tools call, so a session that makes none would keep the ``?``. The
    rule is ``lib/mcp_heal.py``'s; this hook reads what it hands back. The clause names ``mcp`` on
    every run, a record that needs no heal included, so the line shows the heal was considered.

    Args:
        session_id: The payload's session id.

    Returns:
        The clause, and whether it reports a write or a failed one. A clause that reports
        neither is quiet: it leaves an otherwise idle run an ``[ivy-noop]``.
    """
    heal = heal_mcp_section(session_id)
    outcome = heal.write
    if outcome is None:
        if heal.was in HEALABLE:
            return f"mcp left {heal.was} ({heal.declined})", False
        return f"mcp needs no heal ({heal.declined})", False
    if outcome.written:
        return (
            f"mcp: up (was: {heal.was}) recorded to {outcome.path}{outcome.rebuild_clause}",
            True,
        )
    if outcome.reason == UNCHANGED:
        # The section is no longer the record the heal read: a writer that judged a later
        # moment got there first, and its value stands.
        return f"mcp left {heal.was} (it changed while the heal ran)", False
    return f"mcp: up not recorded ({outcome.reason})", True


def _refresh_claim(session_id: str, hook_input: dict) -> tuple[str, bool]:
    """Bring ``claim`` up to date with the ticket headers and say what happened, for this run's line.

    The rule is ``lib/ticket_claim.py``'s; this hook hands it the payload's session and the
    directory the tracker walk starts at, and reads what it hands back.

    Args:
        session_id: The payload's session id.
        hook_input: The parsed hook payload, for its ``cwd``.

    Returns:
        The clause, and whether it reports a write, a removal or a failed one. A clause that
        reports none is quiet: it leaves an otherwise idle run an ``[ivy-noop]``.
    """
    refresh = ticket_claim.refresh_claim(session_id, ticket_claim.payload_cwd(hook_input))
    return refresh.clause, refresh.spoke


#: The prompt that asks for the status view, as typed; prose that asks for it is not this.
_TYPED_IVY_STATUS = re.compile(r"/(?:panther-ivy-plugin:)?ivy[ \t]+status")

#: The line the model reads before the rows, under the marker the status view names.
_MAPS_LEAD = "[ivy-maps] The /ivy status view ends with these lines, copied verbatim:\n"


def _typed_ivy_status(hook_input: dict) -> bool:
    """Whether the payload's prompt is a typed ``/ivy status``, whitespace around it aside."""
    prompt = hook_input.get("prompt")
    return isinstance(prompt, str) and _TYPED_IVY_STATUS.fullmatch(prompt.strip()) is not None


def _claim_and_maps(
    session_id: str, hook_input: dict
) -> tuple[tuple[str, bool], tuple[str, bool], str | None]:
    """Refresh ``claim`` and read the hand-run maps for a typed ``/ivy status``, from one scan.

    Args:
        session_id: The payload's session id.
        hook_input: The parsed hook payload, for its ``cwd``.

    Returns:
        The claim's clause and whether it speaks, the maps' clause and whether it speaks, and the
        text for the model: the rows, or why they were not listed; ``None`` with the option off.
    """
    if not ticket_claim.claim_enabled():
        off = f"maps not listed (the plugin option {ticket_claim.OPTION_KEY} is off)"
        return _refresh_claim(session_id, hook_input), (off, False), None
    cwd = ticket_claim.payload_cwd(hook_input)
    tracker_root = ticket_claim.find_tracker_root(cwd)
    if tracker_root is None:
        why = f"no .scratch/<map>/map.md above {cwd}"
        return (
            _refresh_claim(session_id, hook_input),
            (f"maps not listed for /ivy status ({why})", True),
            _MAPS_LEAD + ticket_claim.maps_not_listed(why),
        )
    scan = ticket_claim.scan_tracker(tracker_root)
    refresh = ticket_claim.refresh_claim_from(session_id, ticket_claim.held_in(scan, session_id))
    if scan.failed is not None:
        return (
            (refresh.clause, refresh.spoke),
            (f"maps not listed for /ivy status ({scan.failed})", True),
            _MAPS_LEAD + ticket_claim.maps_not_listed(scan.failed),
        )
    counts = ticket_claim.map_counts(scan, session_id)
    return (
        (refresh.clause, refresh.spoke),
        (f"maps: {len(counts)} listed for /ivy status", True),
        _MAPS_LEAD + ticket_claim.maps_block(counts),
    )


def _refresh_session_sections(event_name: str, hook_input: dict) -> None:
    """Re-read each turn-boundary Session section, write the ones that changed, refresh ``claim``, then heal ``mcp``.

    The payload's session alone (hook-review 44/46): a payload naming no session reads and writes
    nothing, whatever ``IVY_SESSION_ID`` or the workspace session file names. No Workspace root
    reads nothing either, so a session outside Ivy spends no log read at every prompt. Every
    outcome is read (39's must-use check), and the one line names what was recorded, or why not.

    Args:
        event_name: ``UserPromptSubmit`` or ``Stop``; the line is ``systemMessage`` only on both,
            but for the rows a typed ``/ivy status`` hands the model.
        hook_input: The parsed hook payload.
    """
    names = "+".join(_TURN_BOUNDARY_SECTIONS)
    session_id = payload_session_id(hook_input)
    if session_id is None:
        emit_noop(event_name, f"the hook input names no session — {names} not refreshed")
        return
    workspace_root = launcher_workspace_root()
    if not workspace_root or not (Path(workspace_root) / "protocol-testing").is_dir():
        emit_noop(event_name, f"no panther_ivy workspace detected; {names} not refreshed")
        return

    recorded: list[str] = []
    quiet: list[str] = []
    for name, read, unread in _TURN_BOUNDARY_READERS:
        value = read(session_id)
        if value is None:
            quiet.append(f"{name} not read ({unread}); nothing recorded")
            continue
        outcome = update_session_section_from_hook(
            session_id, name, value, skip_if=_unchanged(value)
        )
        if outcome.written:
            recorded.append(
                f"{name}: {_describe(value)} (was: {_describe(outcome.previous)}) "
                f"recorded to {outcome.path}{outcome.rebuild_clause}"
            )
        elif outcome.reason == UNCHANGED:
            quiet.append(f"{name} unchanged ({_describe(value)}); nothing written to {outcome.path}")
        else:
            recorded.append(f"{name}: {_describe(value)} not recorded ({outcome.reason})")

    # The claim before the heal, for the reason the readers come first: the scan has its own
    # budget, and the heal is the step that can wait on ``ps``. A typed ``/ivy status`` reads the
    # maps from the same scan.
    maps_context: str | None = None
    if event_name == "UserPromptSubmit" and _typed_ivy_status(hook_input):
        claim, maps, maps_context = _claim_and_maps(session_id, hook_input)
        for clause, spoke in (claim, maps):
            (recorded if spoke else quiet).append(clause)
    else:
        clause, spoke = _refresh_claim(session_id, hook_input)
        (recorded if spoke else quiet).append(clause)

    # After the readers: their writes are done before the one step that can wait on ``ps``, so
    # a run killed at its registration's timeout there has already recorded them.
    clause, spoke = _heal_mcp(session_id)
    (recorded if spoke else quiet).append(clause)

    if recorded:
        emit_hook_output(
            event_name,
            system_message="[ivy-statusline] " + "; ".join(recorded + quiet),
            additional_context=maps_context,
        )
    else:
        emit_noop(event_name, "; ".join(quiet))


def _resolve_event_name(hook_input: dict) -> str | None:
    """Pick the hookEventName for emit envelopes, or ``None`` if unrecognized.

    Claude Code passes ``hook_event_name`` (snake_case) in the stdin
    payload of every hook fire. This hook is registered under four events
    (SessionStart, PostToolUse, and since Statusline Repair ticket 53
    UserPromptSubmit and Stop), and a value outside ``VALID_EVENT_NAMES``
    -- including a missing/empty field -- signals a registration or delivery mismatch
    between hooks.json and the runtime, not a legitimate call this hook
    should service. Returning ``None`` instead of silently substituting a
    fallback is what lets ``main()`` fail loud (per
    ``feedback_no_backward_compat_shims``: no shim for the old
    ``< /dev/null`` CLI smoke-test invocation).
    """
    raw = str(hook_input.get("hook_event_name", "")).strip()
    return raw if raw in VALID_EVENT_NAMES else None


def _guard_event() -> str:
    """Event for the outcome record and the crash guard: the payload's, else SessionStart.

    This script is registered for SessionStart, PostToolUse, UserPromptSubmit
    and Stop and tells them apart from ``hook_event_name``, so it cannot name
    its event at import time the way the other hooks do. ``run_hook_main``
    calls this once, after it has stashed stdin and before ``main()`` runs, so
    it resolves the event from that stash itself. Until Statusline Repair
    ticket 53 it returned what ``main()`` had published, which did not exist
    yet: every run was recorded as SessionStart, and a crash emitted a
    SessionStart envelope (Multi-lens Review 16, finding 16-078; 254 sync.py
    end rows filed SessionStart in 134 sessions).

    SessionStart is the fallback because it is what ``main()`` itself uses for
    its own unresolved-event no-op below, so the guard and the hook agree.
    """
    return _resolve_event_name(read_stdin()) or "SessionStart"


def main() -> None:
    hook_input = read_stdin()
    event_name = _resolve_event_name(hook_input)
    if event_name is None:
        raw = hook_input.get("hook_event_name", "")
        emit_noop(
            "SessionStart",
            f"unrecognized hook_event_name {raw!r}; skipping statusline mirror",
        )
        return

    if event_name in _TURN_BOUNDARY_EVENTS:
        _refresh_session_sections(event_name, hook_input)
        return

    workspace_root = launcher_workspace_root()
    if not workspace_root:
        emit_noop(
            event_name,
            "no panther_ivy workspace detected; skipping statusline-cache mirror",
        )
        return
    workspace_root = str(workspace_root)

    # Until hook-review ticket 39 (2026-09-22) a one-shot migration of the
    # pre-partitioning `<wsHash>/statusline.json` ran here on every call;
    # ticket 19 found no such file in any of 24 cache directories, so the
    # migration is gone and a legacy file on disk is left where it is.

    if not (Path(workspace_root) / "protocol-testing").is_dir():
        emit_noop(
            event_name,
            "no protocol directory detected; skipping statusline-cache mirror",
        )
        return

    # Resolve this session's selection once per hook fire so every cache
    # read/write below targets the same partition. A session with no group
    # selected gets None, which the cache files under `_DEFAULT_GROUP`.
    active_group = session_selection(hook_input).group or None

    # A reader (journal map ticket 06, ruling 8): sweep every home for a flag
    # and show one -- this session's own first, else the active group's, else
    # the only one there is. Never a writer's destination resolver, whose
    # fallbacks used to hand this hook the workspace root when nothing else
    # matched.
    protocol_dir = _home_to_mirror(
        find_active_flags(),
        payload_session_id(hook_input),
        active_group,
        _set_protocol(hook_input),
    )
    active = get_active_workflow(protocol_dir) if protocol_dir else None
    cache_workflow = _read_cache_workflow(workspace_root, active_group)

    # Every line below that names a write claims it only when the library's
    # outcome says it landed, and names the file the library targeted
    # (Statusline Repair ticket 12). It used to name a path computed here and
    # claim the write whatever happened to it.
    if not active:
        if cache_workflow:
            prev_name = cache_workflow.get("name") or "<unknown>"
            cleared = clear_section(workspace_root, "workflow", active_group=active_group)
            emit_hook_output(
                event_name,
                additional_context=(
                    (
                        "Cleared stale 'workflow' section from statusline cache "
                        f"({cleared.path}); no active-workflow YAML present."
                    )
                    if cleared.written
                    else (
                        "The stale 'workflow' section was not cleared from the "
                        f"statusline cache ({cleared.reason}); no active-workflow "
                        "YAML present."
                    )
                ),
                system_message=(
                    (
                        f"[ivy-statusline] workflow: <none> (was: {prev_name}) "
                        f"cleared in {cleared.path}{cleared.rebuild_clause}"
                    )
                    if cleared.written
                    else (
                        f"[ivy-statusline] workflow: <none> (was: {prev_name}) "
                        f"not cleared ({cleared.reason})"
                    )
                ),
            )
        else:
            emit_noop(
                event_name,
                "no active-workflow YAML and no cache workflow section to mirror",
            )
        return

    yaml_workflow = str(active.get("workflow", "")).strip()
    if not yaml_workflow:
        emit_noop(
            event_name,
            "active-workflow YAML missing 'workflow' field; nothing to mirror",
        )
        return

    if yaml_workflow not in _KNOWN_WORKFLOWS:
        remedy_hint = (
            'Set a canonical workflow with `ivy_workflow_state(action="set", …)` '
            'or clear the flag with `ivy_workflow_state(action="clear", …)`.'
        )
        non_canonical_prefix = (
            f"Active-workflow YAML at {active_workflow_path(protocol_dir)} "
            f"holds non-canonical name '{yaml_workflow}'."
        )
        if cache_workflow is not None:
            cleared = clear_section(workspace_root, "workflow", active_group=active_group)
            emit_hook_output(
                event_name,
                additional_context=(
                    (
                        f"{non_canonical_prefix} The statusline 'workflow' section was "
                        f"cleared rather than render an unknown name. {remedy_hint}"
                    )
                    if cleared.written
                    else (
                        f"{non_canonical_prefix} The statusline 'workflow' section "
                        f"was not cleared ({cleared.reason}). {remedy_hint}"
                    )
                ),
                system_message=(
                    (
                        f"[ivy-statusline] non-canonical workflow '{yaml_workflow}' "
                        f"detected; cleared cache section in {cleared.path}"
                        f"{cleared.rebuild_clause}"
                    )
                    if cleared.written
                    else (
                        f"[ivy-statusline] non-canonical workflow '{yaml_workflow}' "
                        f"detected; cache section not cleared ({cleared.reason})"
                    )
                ),
            )
        else:
            emit_hook_output(
                event_name,
                additional_context=(
                    f"{non_canonical_prefix} The statusline 'workflow' section is empty "
                    f"so nothing was rendered. {remedy_hint}"
                ),
                system_message=(
                    f"[ivy-statusline] non-canonical workflow '{yaml_workflow}' detected; "
                    "no cache section to clear"
                ),
            )
        return

    new_payload = {
        "name": yaml_workflow,
        "phase": str(active.get("phase", "init")),
        "started": active.get("started"),
    }

    if cache_workflow == new_payload:
        emit_noop(
            event_name,
            f"statusline cache already mirrors active-workflow ({yaml_workflow})",
        )
        return

    synced = update_section(
        workspace_root, "workflow", new_payload, active_group=active_group
    )

    if not cache_workflow:
        emit_hook_output(
            event_name,
            additional_context=(
                f"Seeded statusline cache workflow with '{yaml_workflow}' in {synced.path}."
                if synced.written
                else (
                    f"The statusline cache workflow was not seeded with "
                    f"'{yaml_workflow}' ({synced.reason})."
                )
            ),
            system_message=(
                (
                    f"[ivy-statusline] workflow: {yaml_workflow} (was: <none>) "
                    f"seeded in {synced.path}{synced.rebuild_clause}"
                )
                if synced.written
                else (
                    f"[ivy-statusline] workflow: {yaml_workflow} (was: <none>) "
                    f"not seeded ({synced.reason})"
                )
            ),
        )
    else:
        prev_name = cache_workflow.get("name") or "<unknown>"
        emit_hook_output(
            event_name,
            additional_context=(
                (
                    f"Statusline cache workflow synced "
                    f"'{prev_name}' -> '{yaml_workflow}' in {synced.path}."
                )
                if synced.written
                else (
                    f"Statusline cache workflow not synced "
                    f"'{prev_name}' -> '{yaml_workflow}' ({synced.reason})."
                )
            ),
            system_message=(
                (
                    f"[ivy-statusline] workflow: {yaml_workflow} (was: {prev_name})"
                    f"{synced.rebuild_clause}"
                )
                if synced.written
                else (
                    f"[ivy-statusline] workflow: {yaml_workflow} (was: {prev_name}) "
                    f"not recorded ({synced.reason})"
                )
            ),
        )


if __name__ == "__main__":
    run_hook_main(_guard_event, main)
