#!/usr/bin/env python3
"""PostToolUse hook: regenerate PROJECT.md after ivy_workflow_state set/clear.

Triggered for tool_name matching ``mcp__.*ivy_workflow_state``. Runs
``scripts/render-project-md.py`` against ``protocol-testing/<protocol>/``,
where ``<protocol>`` is the home the call names and the workspace root is
found by the launcher's rule.

Skips silently when:

- ``tool_input.action`` is not ``set`` or ``clear`` (get/list/etc. don't
  change journal-derived state).
- The call names no protocol, or names the plugin home.
- No workspace root resolves.
- The protocol-testing/<workspace>/ directory does not exist.

Per output-style.md state-persistence T2 template, the user-facing
``systemMessage`` is the ``[ivy-project-md]`` marker reporting the path
and outcome on the no-op/success paths (exit 0). On a render-project-md.py
failure this exits 1 instead of silently succeeding; per
``hook_utils.emit_hook_output``'s documented contract the JSON
``systemMessage`` is NOT processed by the harness on a non-zero exit, so
the failure reason is also mirrored to stderr, which is the channel that
actually survives.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (  # noqa: E402
    emit_hook_output,
    emit_noop,
    launcher_workspace_root,
    read_stdin,
    run_hook_main,
)
from lib.project_md_state import resolve_protocol_dir  # noqa: E402
from lib.workflow_state import PLUGIN_HOME  # noqa: E402

PLUGIN_ROOT = Path(__file__).resolve().parents[3]


def main() -> int:
    payload = read_stdin()
    tool_input = payload.get("tool_input", {}) or {}
    action = tool_input.get("action")
    if action not in {"set", "clear"}:
        emit_noop(
            "PostToolUse",
            f"action={action!r}; PROJECT.md is only regenerated on set/clear",
        )
        return 0

    # The `set`/`clear` call names the home it wrote, and that is the only
    # input (journal map ticket 06, landed by 16: the engine refuses a write
    # that names no protocol). Until 2026-09-22 a missing name fell back to
    # the workspace-global active group -- `ivy_workflow_state(action="set",
    # protocol="quic")` issued under a `bgp` workspace had the MCP tool write
    # **quic's** active-workflow YAML while this hook regenerated **bgp's**
    # PROJECT.md from it, so bgp's warm-resume view came to describe a
    # workflow bgp never ran while quic's stayed stale. `active_group` is
    # shared mutable state that any session (or a gate fan-out, observed doing
    # it) can repoint; the parameter on the call that triggered this hook
    # cannot be.
    workspace = str(tool_input.get("protocol") or "").strip()
    if not workspace:
        emit_hook_output(
            "PostToolUse",
            system_message=(
                "[ivy-project-md] no-op (the call named no protocol; the engine "
                "refuses such a write, so there is nothing to render)."
            ),
        )
        return 0
    if workspace == PLUGIN_HOME:
        emit_hook_output(
            "PostToolUse",
            system_message=(
                "[ivy-project-md] no-op (the plugin home keeps no PROJECT.md)."
            ),
        )
        return 0

    # The workspace root by the launcher's rule, the one the session's servers
    # write under: from the PANTHER root or a protocol directory alike it is
    # panther_ivy.
    workspace_root = launcher_workspace_root(os.getcwd())
    if workspace_root is None:
        emit_hook_output(
            "PostToolUse",
            system_message=(
                f"[ivy-project-md] no-op (protocol {workspace!r} named but no "
                "workspace root found to resolve it against)."
            ),
        )
        return 0
    protocol_dir = resolve_protocol_dir(workspace_root, workspace)
    if not protocol_dir.is_dir():
        emit_hook_output(
            "PostToolUse",
            system_message=(
                f"[ivy-project-md] no-op (protocol-testing/{workspace}/ "
                "missing)."
            ),
        )
        return 0

    script = PLUGIN_ROOT / "scripts" / "render-project-md.py"
    try:
        proc = subprocess.run(
            [sys.executable, str(script), "--protocol-dir", str(protocol_dir)],
            capture_output=True,
            text=True,
            check=False,
            timeout=4,  # 5s PostToolUse hook budget minus headroom
            env=os.environ.copy(),
        )
    except subprocess.TimeoutExpired:
        emit_noop(
            "PostToolUse",
            f"render-project-md timed out after 4s for {workspace}",
        )
        return 0
    if proc.returncode != 0:
        # The last line of a Python traceback is always the concise
        # `ExceptionType: message` summary; a raw head/tail character slice
        # of the full traceback is dominated by this repo's long absolute
        # paths and can miss the exception entirely.
        stderr_tail = proc.stderr.strip()
        reason = stderr_tail.splitlines()[-1] if stderr_tail else "(no stderr captured)"
        message = (
            f"[ivy-project-md] ERROR: render-project-md failed for {workspace}: "
            f"{reason[:200]}"
        )
        # emit_hook_output's JSON systemMessage is only processed by the
        # harness on exit 0 (see hook_utils.io.emit_hook_output's
        # docstring) -- on this non-zero-exit path it is dropped entirely,
        # so the reason is mirrored to stderr, the channel that survives.
        emit_hook_output("PostToolUse", system_message=message)
        print(message, file=sys.stderr)
        return 1

    system_message = (
        f"[ivy-project-md] PROJECT.md updated for {workspace} "
        f"at protocol-testing/{workspace}/PROJECT.md"
    )
    # render-project-md.py drains its own push_warning buffer to stderr on
    # every exit path (it runs as a subprocess, not an in-process hook
    # module, so nothing else will ever drain it -- see its main()). The
    # success branch here previously discarded that stderr entirely, so a
    # warning from derive_state() (e.g. a corrupt journal) never reached a
    # human even though the render itself "succeeded".
    warning_tail = proc.stderr.strip()
    if warning_tail:
        joined = "; ".join(warning_tail.splitlines())
        system_message = f"{system_message} | WARN: {joined[:200]}"
    emit_hook_output(
        "PostToolUse",
        system_message=system_message,
    )
    return 0


if __name__ == "__main__":
    run_hook_main("PostToolUse", main)
