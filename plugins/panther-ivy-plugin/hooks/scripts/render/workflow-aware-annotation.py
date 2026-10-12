#!/usr/bin/env python3
"""PostToolUse hook: workflow-aware annotation for Write/Edit and Agent.

For Write/Edit on .ivy files: records the file as this session's
``test_file`` and emits an ``[ivy-state]`` line naming where it went (or why
nothing was written) on both branches. When no workflow is active, the line
also carries the suggestion to use the review workflow or run structural
diagnostics; inside a workflow the suggestion is dropped — the workflow
handles quality checks inline. This paragraph said the in-workflow branch
"exits silently" until hook-review ticket 46; it has emitted the line since
ticket 31.

For Agent dispatches of one of the plugin's agents: emits a `[ivy-state]`
line so the user sees which agent returned and (best-effort) which target
file the prompt referenced. The line says "returned" because PostToolUse of
`Agent` fires after the dispatched agent has finished. What an agent is
comes from the shared classifier (``lib.hook_utils.classify_type``), so a
roster name counts with or without the ``panther-ivy-plugin:`` prefix, and a
prefixed name off the roster is still the plugin's. A non-plugin agent, or a
call that names no type, gets a no-op.

For a specialist the same message carries a second line naming the skills its
agent file preloads. A preloaded skill reaches the specialist inside its own
transcript: no ``Skill`` call is made and no event names it, so the skill hook
never sees one. The record of that path is the SubagentStart row the event log
already writes for the agent, read with the ``skills:`` list of
``agents/<agent>.md``; this hook reads the list when the specialist returns,
which is why the line follows the return and not the start. A line sent at
SubagentStart would reach only the started agent's own transcript, never the
user.

That branch writes no statusline section. It refreshed an `active_agent`
one until hook-review ticket 39 (R6): nothing read it, and because this
branch runs at PostToolUse -- after the dispatched agent has already
returned -- the section named the agent that had just finished rather than
one that was running. The `.ivy` branch's `test_file` write stays; it has a
reader in `scripts/statusline/segments/testfile.sh`.

Registered on PostToolUse for ``Write``, ``Edit`` and ``Agent``. The edit half
leaves out NotebookEdit because it edits only a notebook's cells, never an
``.ivy`` file; which agents the ``Agent`` half answers is the shared
classifier's to say.
"""

import os
import re
import sys
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (
    classify_type,
    emit_hook_output,
    emit_noop,
    mark_session_activity,
    push_warning,
    read_stdin,
    run_hook_main,
    session_selection,
)
from lib.hook_utils.session import payload_session_id
from lib.statusline_cache import WriteOutcome
from lib.statusline_cache import update_current_test_from_hook as _current_test_update
from lib.statusline_cache import update_from_hook as _statusline_update
from lib.style_utils import resolve_plugin_root

from lib.workflow_state import WorkflowContext


_TARGET_RE = re.compile(r"[\w/.\-]+\.(?:ivy|spec)")


def _extract_target_file(prompt: str | None) -> str | None:
    """Best-effort extraction of the .ivy/.spec path mentioned in an Agent prompt."""
    if not prompt:
        return None
    m = _TARGET_RE.search(prompt)
    return m.group(0) if m else None


def _preloaded_skills(short: str) -> tuple[list[str], str | None]:
    """Read the ``skills:`` list from a plugin agent's own file.

    A preloaded skill reaches the agent inside its own transcript; no ``Skill``
    call is made and no hook event names it, so the agent file's frontmatter is
    the only record of which skills it ran with. It is read each time, so no
    list here can fall out of step with the files.

    Args:
        short: The agent's name without the plugin prefix, which is also its
            file's stem under ``agents/``.

    Returns:
        ``(skills, None)`` with the names in the file's order (empty when the
        frontmatter has no ``skills:``), or ``([], reason)`` when the file
        cannot be read or its frontmatter is not the expected shape. Nothing is
        raised.
    """
    path = Path(resolve_plugin_root()) / "agents" / f"{short}.md"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        return [], f"{path} not read: {type(exc).__name__}"
    if not lines or lines[0].strip() != "---":
        return [], f"{path} has no frontmatter"
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        return [], f"{path} has no frontmatter"
    try:
        front = yaml.safe_load("\n".join(lines[1:end]))
    except yaml.YAMLError as exc:
        return [], f"{path} frontmatter is not YAML: {type(exc).__name__}"
    if front is None:
        return [], None
    if not isinstance(front, dict):
        return [], f"{path} frontmatter is not a mapping"
    skills = front.get("skills")
    if skills is None:
        return [], None
    if not isinstance(skills, list) or not all(isinstance(s, str) for s in skills):
        return [], f"{path} skills: is not a list of names"
    return skills, None


def _preload_line(short: str) -> str:
    """The line naming a specialist's preloaded skills, with its leading newline.

    Empty when the agent file lists none. When the file cannot be read the
    reason rides the message as a ``WARN:`` and nothing is named.
    """
    skills, reason = _preloaded_skills(short)
    if reason:
        push_warning(
            f"[ivy-state] {short}'s agent file not read ({reason}); "
            "its preloaded skills are not named"
        )
        return ""
    if not skills:
        return ""
    return f"\n[ivy-state] {short}'s agent file preloads: {', '.join(skills)}"


def _record_test_file(
    file_path: str, session_id: str, cwd: str, group: str | None
) -> WriteOutcome:
    """Record the last-edited ``.ivy`` in this session's statusline state.

    The section names the **Current test file** (Statusline Repair ticket 08,
    Q4/Q5, landed by 17): its ``basename``, which the renderer shows, and its
    absolute ``path``, which the renderer tests with one ``[ -f ]`` to mark a
    file that no longer exists (``test:old.ivy✗``). A relative ``file_path`` is
    resolved against the payload's ``cwd``, since the renderer runs from
    whatever directory Claude Code starts it in.

    Track the most recently written ``.ivy`` file in this session's
    current-test file (``statusline-current-test.json`` in its Session
    folder, under the session's group) rather than the workspace-shared
    cache. Two Claude Code windows editing different ``.ivy`` files in the
    same workspace previously overwrote each other's ``test_file`` segment
    because they wrote to one shared file; the per-session write is keyed by
    ``session_id`` from stdin so each window keeps its own view. Falls back to
    the shared cache when the payload names no session (offline smoke-test
    invocation, or a ``"unknown"``-style value; hook-review ticket 46) — the
    renderer's testfile segment falls through to the shared cache value when
    the session has no entry for its group.

    The no-root and unsafe-id cases are ``update_current_test_from_hook``'s own
    refusals, reported in its outcome, so the returned line never cites a path
    that was not written. Until Statusline Repair ticket 12 this function
    mirrored those checks and computed the path itself, and cited it whether or
    not the write it named had landed.

    Args:
        file_path: The ``.ivy`` path the Write/Edit touched.
        session_id: The session id from the hook payload; ``""`` when the
            payload names none (omitted, or one of ``payload_session_id``'s
            absent values such as ``"unknown"``).
        cwd: The payload's ``cwd`` (else the process's), against which a
            relative ``file_path`` is resolved.
        group: The group this session has selected (``session_selection``),
            under which the entry is filed; ``None`` when none is selected.

    Returns:
        The write's outcome: the file the library targeted, whether the write
        landed and why not, and any rebuild. The caller composes the
        ``systemMessage`` from it, at the emit site, so the write-discipline
        lint (which follows string assignments, not return values) can see
        the T1 citation.
    """
    from os.path import abspath, basename, join

    payload = {
        "test_file": {
            "basename": basename(file_path),
            "path": abspath(join(cwd, file_path)),
            "source": "last-edited",
        }
    }
    if session_id:
        return _current_test_update(session_id, payload, group)
    return _statusline_update("test_file", payload["test_file"], active_group=group)


def _handle_agent(tool_input: dict[str, Any], session_id: str | None) -> None:
    """PostToolUse branch for Agent dispatches.

    Emits a no-op status line for a non-plugin agent (general-purpose,
    Explore, etc.) and for a call that names no type. For one of the plugin's
    agents, as the shared classifier reads the type, surfaces a `[ivy-state]`
    systemMessage naming the agent that returned and its target file, and
    flips the session-activity flag for a specialist. The line says
    "returned", never "active": this branch runs after the agent has finished.

    It wrote a statusline `active_agent` section here until hook-review
    ticket 39 (R6 of ticket 19). Nothing read that section, and this branch
    runs at PostToolUse — after the dispatched agent has returned — so it
    named the agent that had just finished rather than one that was running.
    The line below already says which agent was dispatched, so the write was
    deleted rather than moved to SubagentStart.

    Args:
        tool_input: The ``Agent`` call's input.
        session_id: The payload's session id; the workflow this hook reads is
            the one this session owns (journal map ticket 06).
    """
    subagent_type = tool_input.get("subagent_type", "") or ""
    identity = classify_type(subagent_type)
    if identity.kind in ("non-plugin", "absent"):
        emit_noop(
            "PostToolUse",
            f"non-plugin agent dispatch ({subagent_type or 'unspecified'})",
        )
        return

    # Specialist agents flip the session-activity flag; critic agents do not —
    # they are gate machinery, not user-initiated ivy work.
    if identity.kind == "specialist":
        mark_session_activity(f"agent:{subagent_type}")

    prompt = tool_input.get("prompt", "") or ""
    target_file = _extract_target_file(prompt)
    preload = _preload_line(identity.short) if identity.kind == "specialist" else ""

    if WorkflowContext.visible(session_id) is None:
        emit_hook_output(
            "PostToolUse",
            system_message=(
                f"[ivy-state] agent returned outside workflow: {subagent_type}"
                f"{preload}"
            ),
            additional_context=(
                "Consider invoking the orchestrator first to establish "
                "workflow context."
            ),
        )
        return

    emit_hook_output(
        "PostToolUse",
        system_message=(
            f"[ivy-state] agent returned: {subagent_type}, "
            f"target_file={target_file or '<n/a>'}{preload}"
        ),
    )


def main():
    hook_input = read_stdin()
    if not hook_input:
        emit_noop("PostToolUse", "no hook input")
        return

    tool_name = hook_input.get("tool_name", "")
    tool_input = hook_input.get("tool_input", {})

    if tool_name == "Agent":
        _handle_agent(tool_input, payload_session_id(hook_input))
        return

    file_path = tool_input.get("file_path", "")

    if not file_path or not file_path.endswith(".ivy"):
        emit_noop("PostToolUse", "non-.ivy file or empty path")
        return

    from os.path import basename

    # The shared predicate, not a second one (hook-review ticket 46): a raw
    # `.strip()` kept the resolver's "unknown" sentinel as an id, and every
    # such payload wrote one per-session directory named `unknown`.
    session_id = payload_session_id(hook_input) or ""
    name = basename(file_path)
    cwd = hook_input.get("cwd")
    recorded = _record_test_file(
        file_path,
        session_id,
        cwd if isinstance(cwd, str) and cwd else os.getcwd(),
        session_selection(hook_input).group or None,
    )
    # A T1 line naming the file written, or a plain statement that nothing
    # was; the two never cite a path that was not written. A write that
    # replaced an unreadable per-session file or cache says so (ticket 06 Q2/Q7).
    state_line = (
        f"[ivy-state] recorded test_file {name} to {recorded.path}"
        f"{recorded.rebuild_clause}"
        if recorded.written
        else f"[ivy-state] test_file {name} not recorded ({recorded.reason})"
    )

    if WorkflowContext.visible(payload_session_id(hook_input)) is not None:
        # Inside a workflow the orientation hint is redundant (the workflow
        # checks quality inline), but the test-file write above still happened
        # — an [ivy-noop] here would deny a write that did occur.
        emit_hook_output("PostToolUse", system_message=state_line)
        return

    emit_hook_output(
        "PostToolUse",
        system_message=state_line,
        additional_context=(
            "You edited an .ivy file outside of a workflow. Consider using the "
            "review workflow for quality checks, or run "
            'ivy_diagnostics(mode="structural") for a quick check.'
        ),
    )


if __name__ == "__main__":
    run_hook_main("PostToolUse", main)
