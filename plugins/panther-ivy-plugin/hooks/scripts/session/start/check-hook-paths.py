#!/usr/bin/env python3
"""SessionStart self-test: does every hook in this tree still exist and load?

Two checks, in order, both advisory and both always exit 0.

1. **Paths.** Every script referenced from ``hooks.json`` via
   ``${CLAUDE_PLUGIN_ROOT}/...`` resolves to a real file. A single
   ``[ivy-meta] N hook script(s) missing`` line surfaces the problem at
   SessionStart rather than mid-turn, when Claude Code's
   ``Failed with non-blocking status code: bash: ...`` lands during a tool call.

2. **The tree.** Every registered script imports, and ``pyflakes`` finds no
   undefined name anywhere under ``hooks/scripts`` -- see
   ``lib/hook_utils/tree_check.py``. Added by hook-review map #11 ticket 10,
   implementing ticket 09's ruling (2026-09-21): a path can resolve perfectly
   while the file behind it raises ``NameError`` on every event, and because
   ``run_hook_main`` exits 0 on a crash, a dead gate reads as a quiet one. The
   library's 6 s budget sits well under this hook's 10 s registration, since a
   hook cannot report its own timeout.

Exiting 0 on a finding is deliberate, not an oversight. The runtime already
tolerates a missing hook path (the failed hook is skipped and the chain
continues), and a crashed gate fails **open** by ruling -- so escalating either
finding to a hard failure would be more disruptive than the problem it reports.
The user is told in ``systemMessage``; the model is told in
``additionalContext``, because the model is who must stop trusting the gates.
Both are told when the budget cut the check short, too. The check's summary
goes on this hook's outcome-record end row.

``lib.hook_utils`` is imported lazily and every failure to import it is
reported with the standard library alone. This hook runs in every session,
including the one whose in-flight edit to ``lib/hook_utils`` is the reason the
tree is broken; a module-level import would make the reporter the second
casualty.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _emit_lib_failure(exc: BaseException) -> None:
    """Report a broken ``lib/hook_utils`` using only the standard library.

    Bypasses ``emit_hook_output`` on purpose: this path runs precisely when
    that helper could not be imported. The envelope shape is the one
    ``emit_hook_output`` would have produced for SessionStart.

    Args:
        exc: Whatever the lazy import raised.
    """
    payload = {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": f"lib/hook_utils does not import: {exc!r}",
        },
        "systemMessage": f"[ivy-tree] BROKEN: lib/hook_utils does not import: {exc}",
    }
    print(json.dumps(payload))


def main() -> int:
    """Run the path check, then the tree check, and report whichever fails.

    Returns:
        Always 0: both checks are advisory, and blocking a session start on
        either would be more disruptive than the problem being reported.
    """
    try:
        from lib.hook_utils import emit_hook_output, emit_noop, set_outcome_detail
        from lib.hook_utils.tree_check import (
            check_tree,
            end_row_summary,
            extract_script_paths,
            for_model,
            one_line,
        )
    except BaseException as exc:  # noqa: BLE001 - the library IS the subject
        _emit_lib_failure(exc)
        return 0

    plugin_root = os.environ.get("CLAUDE_PLUGIN_ROOT", "").strip()
    if not plugin_root:
        emit_noop("SessionStart", "CLAUDE_PLUGIN_ROOT not set")
        return 0

    # `<root>/hooks/hooks.json` is composed, never verified to be inside
    # `<root>`, and a symlink there makes the join land anywhere. Everything
    # downstream -- the registered script paths, the import sweep, the
    # `pyflakes` pass -- would then be a report about a different tree
    # delivered under this plugin's name. Reported before the existence check,
    # because "points out of the tree" is the more alarming of the two facts
    # and `not found` would hide it behind the less alarming one.
    root = Path(plugin_root)
    manifest = root / "hooks" / "hooks.json"
    resolved_manifest = manifest.resolve()
    resolved_root = root.resolve()
    if not resolved_manifest.is_relative_to(resolved_root):
        emit_hook_output(
            "SessionStart",
            system_message=(
                "[ivy-meta] hooks.json resolves outside CLAUDE_PLUGIN_ROOT "
                f"({resolved_manifest}); not read"
            ),
            additional_context=(
                f"{manifest} resolves to {resolved_manifest}, which is not "
                f"under {resolved_root}. The hooks tree was NOT checked this "
                "session: any report built from that manifest would describe "
                "a different plugin's scripts. Restore the file or remove the "
                "link before trusting the SessionStart self-test."
            ),
        )
        return 0

    if not manifest.is_file():
        emit_hook_output(
            "SessionStart",
            system_message=f"[ivy-meta] hooks.json not found at {manifest}",
        )
        return 0

    try:
        data = json.loads(manifest.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        emit_hook_output(
            "SessionStart",
            system_message=f"[ivy-meta] hooks.json unparseable: {exc}",
        )
        return 0

    paths = extract_script_paths(data)
    missing: list[str] = [
        rel for rel in paths if not (Path(plugin_root) / rel).is_file()
    ]

    if missing:
        listing = "\n".join(f"  - {p}" for p in missing)
        emit_hook_output(
            "SessionStart",
            system_message=(
                f"[ivy-meta] {len(missing)} hook script(s) missing — "
                "expect 'Failed with non-blocking status code: bash: ...' on "
                "matching events"
            ),
            additional_context=(
                f"hooks.json references {len(missing)} script(s) that do not "
                f"exist on disk:\n{listing}\n"
                "Either restore the missing files or remove the entries from "
                "hooks.json. The runtime continues without them, but the user "
                "sees a per-event error message until they are reconciled."
            ),
        )
        return 0

    report = check_tree(Path(plugin_root))
    set_outcome_detail(end_row_summary(report, path_count=len(paths)))
    if report.ok and not report.skipped_reason:
        emit_noop(
            "SessionStart",
            f"all {len(paths)} hooks.json command paths verified; "
            f"{report.scripts_checked} scripts import; 0 undefined names",
        )
        return 0

    emit_hook_output(
        "SessionStart",
        system_message=one_line(report),
        additional_context=for_model(report),
    )
    return 0


if __name__ == "__main__":
    try:
        from lib.hook_utils import run_hook_main
    except BaseException as exc:  # noqa: BLE001 - report, never traceback
        _emit_lib_failure(exc)
        sys.exit(0)
    run_hook_main("SessionStart", main)
