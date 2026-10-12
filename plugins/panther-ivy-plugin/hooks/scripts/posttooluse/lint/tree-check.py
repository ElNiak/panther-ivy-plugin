#!/usr/bin/env python3
"""PostToolUse hook: re-check the hooks tree right after an edit that touched it.

Runs ``lib.hook_utils.tree_check.check_tree`` after any Write / Edit /
NotebookEdit whose path resolves under ``<plugin>/hooks/``, and after any Bash
command whose text names ``hooks/``. Import failures, undefined names and a
check the budget cut short are reported to the user (``systemMessage``) and to
the model (``additionalContext``); a clean tree is a ``[ivy-noop]``. The check
runs under the library's 6 s budget, well under this hook's 10 s registration,
and each run of it leaves its summary on this hook's outcome-record end row.

Implements hook-review map #11 ticket 09's ruling (2026-09-21). The
SessionStart half of the same ruling catches a tree that was already broken
when the session opened; this half exists because the session that *breaks* it
is the one that can repair it, and the window between two saves is where all
three measured crashes lived. ``hooks.json`` is read once per session at
SessionStart, so a hook added mid-session does not fire until the next one --
another reason the editing session must be told at once.

**The edit is named as the trigger, never as the cause** (hook-review ticket
44). The check re-examines the whole tree and keeps no pre-edit baseline, so it
cannot know that this call broke anything -- ticket 24 measured a session's
read-only ``grep -n`` naming ``hooks/`` being told "Your edit ... left the hooks
tree broken. Repair it" about a peer's in-flight break. A broken script that IS
the edited file is said to be it; any other is said to be of unproven origin,
and the model is told to repair only a file this session changed and to leave
any other to the user. The wording lives in ``tree_check.for_user`` /
``for_model``; the SessionStart caller's is unchanged.

Two deliberate limits:

* **The Bash branch is a text match, not an analysis.** A command containing
  ``hooks/`` runs the check; a command that rewrites a hook script without
  naming that substring (a ``$VAR`` path, a ``cd`` first) does not. The check
  is cheap and advisory, so over-firing costs ~0.2 s and under-firing costs a
  deferred report at the next SessionStart -- neither is worth parsing shell.
* **It never blocks.** The tool call has already happened; a crashed gate
  keeps failing open by ruling, and this hook always exits 0.

``lib.hook_utils`` is imported lazily, because editing ``lib/hook_utils`` is
exactly the case this hook exists for: when the library is the broken thing, a
module-level import would take the reporter down with it. The fallback below
prints the envelope with the standard library alone.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_COMMAND_SUMMARY_CHARS = 60


def _emit_lib_failure(exc: BaseException) -> None:
    """Report a broken ``lib/hook_utils`` using only the standard library.

    Bypasses ``emit_hook_output`` on purpose: this path runs precisely when
    that helper could not be imported. The envelope shape is the one
    ``emit_hook_output`` would have produced for PostToolUse.

    Args:
        exc: Whatever the lazy import raised.
    """
    payload = {
        "hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "additionalContext": f"lib/hook_utils does not import: {exc!r}",
        },
        "systemMessage": f"[ivy-tree] BROKEN: lib/hook_utils does not import: {exc}",
    }
    print(json.dumps(payload))


def _edited_target(root: Path, data: dict) -> str | None:
    """Name what this tool call touched inside ``hooks/``, or return None.

    Args:
        root: The plugin root from ``CLAUDE_PLUGIN_ROOT``.
        data: The parsed PostToolUse stdin payload.

    Returns:
        A plugin-root-relative path for a file edit, a backticked command
        summary for a Bash call, or ``None`` when the hooks tree was not
        touched. Existence is not required: a file can be deleted or renamed
        by the very call that fires this hook.
    """
    tool_input = data.get("tool_input", {}) or {}
    try:
        hooks_dir = (root / "hooks").resolve()
        resolved_root = root.resolve()
    except OSError:
        return None

    for key in ("file_path", "notebook_path"):
        raw = tool_input.get(key) or ""
        if not isinstance(raw, str) or not raw:
            continue
        try:
            target = Path(raw).resolve()
        except OSError:
            continue
        if target != hooks_dir and hooks_dir not in target.parents:
            continue
        try:
            return target.relative_to(resolved_root).as_posix()
        except ValueError:
            return target.as_posix()

    command = tool_input.get("command") or ""
    if isinstance(command, str) and "hooks/" in command:
        summary = " ".join(command.split())[:_COMMAND_SUMMARY_CHARS]
        return f"`{summary}`"
    return None


def main() -> int:
    """Check the hooks tree when this tool call touched it, then report.

    Returns:
        Always 0: the tool call has already happened and a crashed gate fails
        open, so there is nothing this hook could usefully refuse.
    """
    try:
        from lib.hook_utils import (
            emit_hook_output,
            emit_noop,
            read_stdin,
            set_outcome_detail,
        )
        from lib.hook_utils.tree_check import (
            check_tree,
            end_row_summary,
            for_model,
            for_user,
            one_line,
        )
    except BaseException as exc:  # noqa: BLE001 - the library IS the subject
        _emit_lib_failure(exc)
        return 0

    data = read_stdin()
    plugin_root = os.environ.get("CLAUDE_PLUGIN_ROOT", "").strip()
    if not plugin_root:
        emit_noop("PostToolUse", "CLAUDE_PLUGIN_ROOT not set")
        return 0

    root = Path(plugin_root)
    target = _edited_target(root, data)
    if target is None:
        emit_noop("PostToolUse", "no hook file touched")
        return 0

    report = check_tree(root)
    set_outcome_detail(end_row_summary(report))
    if report.skipped_reason and not report.findings:
        emit_hook_output(
            "PostToolUse",
            system_message=one_line(report),
            additional_context=for_model(report),
        )
        return 0
    if report.ok:
        emit_noop(
            "PostToolUse",
            f"tree check: {report.scripts_checked} scripts import, "
            "0 undefined names",
        )
        return 0

    emit_hook_output(
        "PostToolUse",
        system_message=for_user(report, edited=target),
        additional_context=for_model(report, edited=target),
    )
    return 0


if __name__ == "__main__":
    try:
        from lib.hook_utils import run_hook_main
    except BaseException as exc:  # noqa: BLE001 - report, never traceback
        _emit_lib_failure(exc)
        sys.exit(0)
    run_hook_main("PostToolUse", main)
