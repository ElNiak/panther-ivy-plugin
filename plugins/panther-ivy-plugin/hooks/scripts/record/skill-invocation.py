#!/usr/bin/env python3
"""name a skill or command of the plugin's when it is called or typed.

The paths it sees:

  * A ``Skill`` tool call, from the main thread or a subagent (PostToolUse,
    matcher ``Skill``). A name is the plugin's when it carries the
    ``panther-ivy-plugin:`` prefix, or when it is bare and the plugin's own
    ``skills/<name>/`` or ``commands/<name>.md`` holds it; a bare call's
    ``tool_response.commandName`` is the name as sent, so it cannot decide.
  * A name of the plugin's the user typed, ``/panther-ivy-plugin:<name>``
    (UserPromptExpansion, matcher ``^panther-ivy-plugin:``, run with
    ``--event UserPromptExpansion``): a typed skill or command fires that
    event and no tool event.

The paths it does not see:

  * A ``context: fork`` skill the user typed: on the runtime measured
    (Claude Code 2.1.296, a typed name sent as a stream-json message) it
    fires no UserPromptExpansion, so no hook sees the name.
  * A skill a specialist's agent file preloads: no event names it. The
    annotation hook names those skills on its ``[ivy-state]`` line when the
    specialist returns.
  * A skill its ``paths:`` frontmatter activates: no hook event fires for it.

Re-introduces the behavior of the previously-removed ``track-workflow-skill.py``
+ ``auto-load-skill-references.py`` in a single, leaner script. For each call
or typed name it sees:

  * Emits a ``[ivy-skill] <name> ...`` system message so the user sees the
    skill ran (strict-literal scope): ``[ivy-skill] command <name> ...`` for
    one of the plugin's commands, ``... typed by the user`` for a typed name.
    For a name of the plugin's it ends in the T1 clause naming the state it
    writes: the per-session activity flag, in the side-state slot
    ``SESSION_ACTIVITY``; and for ``panther-ivy-plugin:ivy`` loaded or typed in
    the main thread, the orchestrator's entry, in ``ORCHESTRATOR_ENTERED``
    (Workflow Navigation Landing 34: the prompt line and the backstop read it).
    It writes no statusline section: nothing in the plugin reads an
    ``active_skill`` section.
  * For a plugin skill called through the ``Skill`` tool, auto-loads the skill's
    ``references/`` directory contents into ``additionalContext`` so the
    model receives them without an extra Read. The payload is capped at
    8000 chars to stay well under the 10 000-char ``additionalContext``
    runtime budget; files that do not fit are listed by name in the same
    envelope so the model can Read the ones it needs.

    Load order is size-ascending. Files are concatenated until either
    ``_REFERENCES_MAX_FILES`` is reached or the next file would exceed
    ``_REFERENCES_BUDGET``; the remainder become a name-only listing in the
    same envelope, **worded by whichever of the two stopped the loop**. On
    overflow a ``[references-cap-hit]`` debug line goes to stderr so
    contributors investigating reference rot can see which skill hit which
    cap and how many files were inlined vs listed.
    A command and a typed name get no reference load.
  * For ``panther-ivy-plugin:ivy`` loaded in the main thread (Workflow
    Navigation Landing 36, 35's R4 to R8), no references are inlined: the
    load line ``LOADED_LINE`` (``lib/orchestrator_entry.py``) takes the
    preload's place in ``additionalContext``, read before the body, telling
    the model its next text is the typed twin when the request routes to a
    specialist. It is not sent when the payload's ``permission_mode`` is
    ``plan``, nor in a turn the user opened by typing another of the plugin's
    commands (the slot ``PLUGIN_COMMAND_TURN``, recorded at UserPromptSubmit
    by ``prompt/orchestrator-entry.py``), and the user's line says which. A
    subagent's load of it keeps the preload: the six ops-skills' completion
    gate rides it (``skills/README.md``).
  * Non-plugin skills get only the status line — no reference load. Another
    plugin's typed name gets an ``[ivy-noop]`` line.

**This hook writes no journal event.** It used to append
``progress{kind: "skill_invoked"}`` for ops-skills inside an active workflow,
described here as something "the orchestrator reads on its next turn for the
warm-resume decision". Measured: **0 occurrences in 1,603 journal lines**, and
``skill_invoked`` appears nowhere in ``skills/ivy/SKILL.md``. Removed with its
five descriptions (ticket 05, H13) rather than kept as an unread write to a
shared, ``flock``-ed file.

The hook never blocks. ``hooks.json`` registers it on PostToolUse with
``matcher: "Skill"`` and on UserPromptExpansion with
``matcher: "^panther-ivy-plugin:"``; the runtime filters other events and
names before this script runs.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import emit_hook_output, emit_noop, mark_session_activity, read_stdin, run_hook_main  # noqa: E402
from lib.hook_utils.session import payload_session_id  # noqa: E402
from lib.orchestrator_entry import LOADED_LINE, is_plugin_command  # noqa: E402

_PLUGIN_PREFIX = "panther-ivy-plugin:"
_EVENTS = ("PostToolUse", "UserPromptExpansion")

# Per the plan: stay well below the 10 000-char additionalContext cap so the
# combined envelope (system message + nested fields + JSON braces) doesn't
# get truncated.
_REFERENCES_BUDGET = 8000
_REFERENCES_MAX_FILES = 5


def _resolve_skill_name(tool_input: dict) -> str:
    """Read the skill name from the canonical ``tool_input.skill`` slot."""
    name = tool_input.get("skill", "")
    if not isinstance(name, str):
        return ""
    return name.strip()


def _short_name(skill: str) -> str:
    """Strip the ``panther-ivy-plugin:`` prefix from a plugin skill name."""
    if skill.startswith(_PLUGIN_PREFIX):
        return skill[len(_PLUGIN_PREFIX):]
    return skill


def _bare_name_is_ours(name: str) -> bool:
    """Whether a name sent without a prefix is one of the plugin's skills or commands.

    The plugin's own tree decides: a ``skills/<name>/`` directory or a
    ``commands/<name>.md`` file under ``CLAUDE_PLUGIN_ROOT``. The runtime is
    no help here: a bare call's ``tool_response.commandName`` is the name as
    sent, with no prefix. A name holding a path separator, or starting with
    a dot, is never ours.
    """
    plugin_root = os.environ.get("CLAUDE_PLUGIN_ROOT", "").strip()
    if not plugin_root or not name:
        return False
    if any(c in name for c in "/\\") or name.startswith("."):
        return False
    root = Path(plugin_root)
    return (root / "skills" / name).is_dir() or (
        root / "commands" / f"{name}.md"
    ).is_file()


def _references_dir(skill: str) -> Path | None:
    """Return the on-disk ``references/`` directory for a plugin skill, if any."""
    plugin_root = os.environ.get("CLAUDE_PLUGIN_ROOT", "").strip()
    if not plugin_root:
        return None
    candidate = Path(plugin_root) / "skills" / _short_name(skill) / "references"
    return candidate if candidate.is_dir() else None


def _load_references(refs_dir: Path) -> tuple[str, int, str | None]:
    """Concatenate up to N reference files, capped at the budget.

    Files load smallest-first. Iteration stops when the file count reaches
    ``_REFERENCES_MAX_FILES`` or the next file would exceed
    ``_REFERENCES_BUDGET``; whatever is left is appended as a name-only
    listing and a ``[references-cap-hit]`` line goes to stderr (see caller).

    Args:
        refs_dir: A skill's ``references/`` directory.

    Returns:
        ``(payload, files_inlined, stopped)``. ``stopped`` is ``"count"``,
        ``"budget"`` or None, naming **which** of the two conditions ended
        the loop; the third element was a bare ``overflowed`` bool until
        hook-review ticket 29, and the listing it fed blamed the char budget
        for both, so six tiny files were reported as having exceeded 8000
        characters. A file that could not be read is listed too and leaves
        ``stopped`` None — no cap is to blame for it, and the listing says so
        rather than inventing one.
    """
    md_files = sorted(refs_dir.glob("*.md"))
    if not md_files:
        return "", 0, None

    # Smallest first, and skip what will not fit rather than abandoning the
    # directory. Until 2026-09-09 this was all-or-nothing: one oversized file
    # made EVERY sibling list-only, which is why 10 of the plugin's 12
    # references/ directories delivered filenames instead of content -- including
    # skills/ivy/, so the orchestrator never received its own 2-of-3 critic-vote
    # reference. Size-ascending maximises how many references arrive in full and
    # lets a genuinely large lookup catalog (verifier_patterns.md is 37 KB) fall
    # to the listing, which is the correct outcome for a catalog.
    by_size = sorted(md_files, key=lambda p: p.stat().st_size)

    chunks: list[str] = []
    inlined: list[Path] = []
    total = 0
    stopped: str | None = None
    for path in by_size:
        if len(inlined) >= _REFERENCES_MAX_FILES:
            stopped = "count"
            break
        try:
            body = path.read_text()
        except OSError:
            continue
        chunk = f"## references/{path.name}\n\n{body}\n"
        if total + len(chunk) > _REFERENCES_BUDGET:
            # Ascending order: nothing after this fits either.
            stopped = "budget"
            break
        chunks.append(chunk)
        inlined.append(path)
        total += len(chunk)

    listed = [p for p in md_files if p not in inlined]
    if not listed:
        return "".join(chunks), len(inlined), None

    listing = "\n".join(f"- references/{p.name}" for p in listed)
    payload = "".join(chunks) + (
        f"\n[ivy-skill] {len(listed)} further reference file(s) "
        f"{_stop_reason(stopped)} and were not inlined:\n"
        f"{listing}\n"
        "Read the ones you need."
    )
    return payload, len(inlined), stopped


def _stop_reason(stopped: str | None) -> str:
    """Why these files were listed rather than inlined, in the reader's terms."""
    if stopped == "count":
        return f"exceeded the {_REFERENCES_MAX_FILES}-file auto-load cap"
    if stopped == "budget":
        return f"exceeded the {_REFERENCES_BUDGET}-char auto-load budget"
    # Neither cap ended the loop, so the remainder is what could not be read.
    # Blaming a cap here would send a reader looking for a file that fits.
    return "could not be read"


def _log_cap_hit(
    skill: str, refs_dir: Path, files_loaded: int, stopped: str | None
) -> None:
    """Emit a stderr debug line when the references auto-load cap is hit.

    Stderr is captured by the harness's hook log; the line lets a
    contributor investigating reference rot see which skill hit the cap
    and how many files were inlined vs listed-only. The line is plain
    text (no additionalContext), so it does not consume model context.

    Args:
        skill: The prefixed skill name.
        refs_dir: The skill's ``references/`` directory.
        files_loaded: How many files were inlined.
        stopped: Which condition ended the loop — ``"count"`` or
            ``"budget"``. Named here for the same reason the listing names
            it: the line carried ``budget=8000`` whatever had stopped the
            loop, so a count-capped skill looked budget-capped in the log too.
    """
    md_files = sorted(refs_dir.glob("*.md"))
    msg = (
        f"[references-cap-hit] skill={_short_name(skill)}"
        f" files_total={len(md_files)} files_inlined={files_loaded}"
        f" stopped={stopped or 'unreadable'}"
        f" max_files={_REFERENCES_MAX_FILES} budget={_REFERENCES_BUDGET}"
    )
    print(msg, file=sys.stderr)


def _activity_clause(data: dict, signal: str) -> str:
    """Set the session-activity flag for ``signal`` and say so, as a line's clause.

    Args:
        data: The hook input; its session is the flag's.
        signal: ``skill:<prefixed name>``.

    Returns:
        The clause that ends the ``[ivy-skill]`` line.
    """
    recorded = mark_session_activity(signal)
    # The one piece of state this hook still writes, cited on the line it
    # emits (the `mcp/activity.py` precedent). The line reports what
    # `mark_session_activity` says it did. Until hook-review ticket 46 it
    # tested the store's key instead, which came through the ambient fallback
    # (`IVY_SESSION_ID`, the workspace session file) -- so a payload naming no
    # session had a peer's flag touched and read "recorded". The flag is the
    # payload's session's now, or it is not touched, and the line says which.
    #
    # It writes no `active_skill` statusline section: nothing in the plugin
    # reads one.
    # One conditional expression, not an if/elif chain: the write-discipline
    # lint reads the LAST assignment to a name, so the T1 citation must sit in
    # the same one. The third branch is a keyed write the store refused or
    # failed; its own warning rides the line.
    activity_clause = (
        f"; recorded 1 activity signal ({signal}) to side-state slot SESSION_ACTIVITY"
        if recorded
        else (
            "; activity not recorded (the hook input names no session)"
            if payload_session_id(data) is None
            else "; activity not recorded (side-state write failed)"
        )
    )
    return activity_clause


_ORCHESTRATOR = _PLUGIN_PREFIX + "ivy"


def _entry_clause(data: dict, skill: str) -> str:
    """Record the orchestrator's entry when the main thread loads it, and say so, as a line's clause.

    The marker is the side-state slot ``ORCHESTRATOR_ENTERED`` (Workflow Navigation Landing 34):
    the prompt line and the backstop read it, and the primer clears it at SessionStart
    ``compact``. Only ``panther-ivy-plugin:ivy`` loaded in the main thread sets it: a subagent's
    load puts the body in that subagent's context, not the session's.

    Args:
        data: The hook input; its session is the marker's.
        skill: The prefixed name loaded or typed.

    Returns:
        The clause for the ``[ivy-skill]`` line, or "" for any other name.
    """
    if skill != _ORCHESTRATOR:
        return ""
    if "agent_id" in data:
        return "; orchestrator entry not recorded (a subagent's load)"
    if payload_session_id(data) is None:
        return "; orchestrator entry not recorded (the hook input names no session)"
    from lib.side_state import ORCHESTRATOR_ENTERED, side_state

    entry_clause = (
        "; recorded 1 orchestrator entry to side-state slot ORCHESTRATOR_ENTERED"
        if side_state(data).touch(ORCHESTRATOR_ENTERED).applied
        else "; orchestrator entry not recorded (side-state write failed)"
    )
    return entry_clause


def _withheld_because(data: dict) -> str | None:
    """Why the load line is not sent on this main-thread load, or None when it is.

    Args:
        data: The PostToolUse:``Skill`` hook input.

    Returns:
        ``"plan mode"`` when the payload's ``permission_mode`` is ``plan`` (the body's step 2:
        in plan mode no twin is written); ``"a typed plugin command's turn"`` when this turn's
        prompt was a typed plugin command (35's R8: a typed turn is never echoed); else None.
        A payload naming no session cannot be judged against the slot, so it is not withheld.
    """
    if data.get("permission_mode") == "plan":
        return "plan mode"
    if payload_session_id(data) is None:
        return None
    from lib.side_state import PLUGIN_COMMAND_TURN, side_state

    if side_state(data).read(PLUGIN_COMMAND_TURN):
        return "a typed plugin command's turn"
    return None


def _main_thread_orchestrator_load(
    data: dict, activity_clause: str, entry_clause: str
) -> None:
    """The main thread loaded the orchestrator: the load line in place of the preload.

    Workflow Navigation Landing 36 (35's R4 to R8). No ``references/*.md`` is inlined; the
    ruled line goes to the model unless :func:`_withheld_because` names a reason, and the
    user's line says which.

    Args:
        data: The PostToolUse:``Skill`` hook input.
        activity_clause: The session-activity clause for the line.
        entry_clause: The orchestrator-entry clause for the line.
    """
    head = f"[ivy-skill] {_short_name(_ORCHESTRATOR)} loaded in the main thread (no references preloaded; "
    withheld = _withheld_because(data)
    if withheld is not None:
        emit_hook_output(
            "PostToolUse",
            system_message=(
                f"{head}entry line not sent: {withheld}){activity_clause}{entry_clause}"
            ),
        )
        return
    judged = (
        ""
        if payload_session_id(data) is not None
        else "; typed-command turn not judged (the hook input names no session)"
    )
    emit_hook_output(
        "PostToolUse",
        system_message=f"{head}entry line sent{judged}){activity_clause}{entry_clause}",
        additional_context=LOADED_LINE,
    )


def _typed(data: dict) -> None:
    """A name the user typed: the line and the flag for one of the plugin's own.

    The registration's matcher already takes the plugin's names only; the
    prefix is checked here too, so another name never sets the flag.
    """
    name = data.get("command_name")
    if not isinstance(name, str) or not name.startswith(_PLUGIN_PREFIX):
        shown = name if isinstance(name, str) and name else "no command name"
        emit_noop(
            "UserPromptExpansion",
            f"typed {shown}: not a {_PLUGIN_PREFIX[:-1]} name; nothing recorded",
        )
        return
    activity_clause = _activity_clause(data, f"skill:{name}")
    entry_clause = _entry_clause(data, name)
    kind = "command " if is_plugin_command(_short_name(name)) else ""
    emit_hook_output(
        "UserPromptExpansion",
        system_message=(
            f"[ivy-skill] {kind}{_short_name(name)} typed by the user"
            f"{activity_clause}{entry_clause}"
        ),
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--event", default="PostToolUse", choices=_EVENTS)
    event = parser.parse_args().event
    data = read_stdin()
    if event == "UserPromptExpansion":
        _typed(data)
        return
    tool_name = data.get("tool_name", "")
    if tool_name != "Skill":
        emit_noop("PostToolUse", f"non-Skill tool ({tool_name or 'unknown'})")
        return

    tool_input = data.get("tool_input", {}) or {}
    if not isinstance(tool_input, dict):
        emit_noop("PostToolUse", "Skill tool_input is not an object")
        return

    skill = _resolve_skill_name(tool_input)
    if not skill:
        emit_noop("PostToolUse", "Skill invocation has no skill name")
        return

    if not skill.startswith(_PLUGIN_PREFIX) and _bare_name_is_ours(skill):
        skill = _PLUGIN_PREFIX + skill

    if not skill.startswith(_PLUGIN_PREFIX):
        # Non-plugin skill: surface visibility only; no journal write,
        # no reference auto-load.
        emit_hook_output(
            "PostToolUse",
            system_message=f"[ivy-skill] non-plugin skill: {skill}",
        )
        return

    activity_clause = _activity_clause(data, f"skill:{skill}")
    entry_clause = _entry_clause(data, skill)

    # This hook no longer writes the journal. It used to append
    # `progress{kind: "skill_invoked"}` for every ops-skill invoked inside an
    # active workflow, on the stated grounds that "the orchestrator reads this
    # on its next turn for warm-resume routing". It does not: the event has
    # **0 occurrences in 1,603 journal lines**, and grepping `skill_invoked` in
    # `skills/ivy/SKILL.md` returns nothing. The producer, the event and its
    # five descriptions were all removed together (ticket 05, H13) rather than
    # left as an unread write on a shared, locked file.
    #
    # What this hook does now is visibility and reference loading only, which is
    # what it was actually used for. The `journal_suffix = ""` that survived
    # that removal, interpolated into all three lines below, went with it in
    # hook-review ticket 29: an empty string spliced into a message three times
    # reads like a suffix that can be non-empty, and none of them could be.

    if is_plugin_command(_short_name(skill)):
        # A command has no references/ of its own, so its line says nothing
        # of them.
        emit_hook_output(
            "PostToolUse",
            system_message=(
                f"[ivy-skill] command {_short_name(skill)} loaded{activity_clause}"
                f"{entry_clause}"
            ),
        )
        return

    if skill == _ORCHESTRATOR and "agent_id" not in data:
        _main_thread_orchestrator_load(data, activity_clause, entry_clause)
        return

    refs_dir = _references_dir(skill)
    if refs_dir is None:
        emit_hook_output(
            "PostToolUse",
            system_message=(
                f"[ivy-skill] {_short_name(skill)} loaded (no references/)"
                f"{activity_clause}{entry_clause}"
            ),
        )
        return

    payload, files_loaded, stopped = _load_references(refs_dir)
    if not payload:
        emit_hook_output(
            "PostToolUse",
            system_message=(
                f"[ivy-skill] {_short_name(skill)} loaded (empty references/)"
                f"{activity_clause}{entry_clause}"
            ),
        )
        return

    if stopped:
        _log_cap_hit(skill, refs_dir, files_loaded, stopped)

    overflow_tag = " + listing" if stopped else ""
    emit_hook_output(
        "PostToolUse",
        system_message=(
            f"[ivy-skill] {_short_name(skill)} loaded "
            f"({files_loaded} ref{'s' if files_loaded != 1 else ''}, "
            f"{len(payload)}B{overflow_tag}){activity_clause}{entry_clause}"
        ),
        additional_context=payload,
    )


def _event_from_argv() -> str:
    """Resolve the registered event for the crash guard, before argparse runs.

    PostToolUse when no ``--event`` is given: that registration carries none.
    Validated against the two registrations so a malformed argv cannot hand
    ``emit_hook_output`` a bad event name from inside the guard.
    """
    argv = sys.argv
    for i, arg in enumerate(argv):
        if arg == "--event" and i + 1 < len(argv) and argv[i + 1] in _EVENTS:
            return argv[i + 1]
        if arg.startswith("--event=") and arg[8:] in _EVENTS:
            return arg[8:]
    return "PostToolUse"


if __name__ == "__main__":
    run_hook_main(_event_from_argv, main)
