#!/usr/bin/env python3
"""PostToolUse hook: run ``ruff check --fix`` on edited Python files.

Fires after Write/Edit on ``.py`` files, runs ``ruff check --fix`` once
against the file, and surfaces a status line saying how many issues ruff
reports it fixed (or that it applied none).

**One spawn, budgeted inside the registration** (hook-review ticket 30,
sites 1-2). Until then the hook ran ruff twice -- a ``--no-fix`` JSON pre-pass
to count fixable findings, then ``--fix`` -- each with a 10 s timeout under a
15 s ``hooks.json`` registration, so a slow pair could run 20 s and be
SIGTERMed with nothing emitted (observed once, 2026-09-13). The pre-pass was
also the wrong count: it included unsafe fixes ``--fix`` does not apply and
missed the findings a fix creates, so "N issues auto-fixed" was an estimate.
The count is now the one ruff prints for the pass that applied it
(``Found N errors (X fixed, Y remaining).``), and a rewrite ruff did not count
is still reported, because the file's bytes changing is the evidence.

Scope: by default, only files under ``${CLAUDE_PLUGIN_ROOT}`` are linted —
this keeps the hook scoped to plugin source and avoids surprising users
who edit unrelated Python in the same session. Set
``IVY_RUFF_HOOK_GLOBAL=1`` to disable the prefix check and lint every
``.py`` file.

Graceful degradation:

  * ``ruff`` not installed → ``[ivy-noop] ruff binary not on PATH`` and
    return; the user can still benefit from every other hook on the chain.
  * file outside the plugin scope (when ``IVY_RUFF_HOOK_GLOBAL`` unset)
    → ``[ivy-noop] file outside plugin scope``.
  * file is not ``.py`` → ``[ivy-noop] non-Python file``.
  * ruff exits non-zero AND output is empty → ``[ivy-ruff] check failed``
    surfaced via stderr-derived system message; tool call is not blocked.

Always exits 0. The hook is informational; failing the tool call would
discard user edits.

Registered on PostToolUse for ``Write`` and ``Edit`` only. NotebookEdit is
left out because it edits only a notebook's cells, never a ``.py`` file.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from lib.hook_utils import (  # noqa: E402
    emit_hook_output,
    emit_noop,
    read_stdin,
    run_hook_main,
    set_outcome_detail,
)

#: This hook's ``timeout`` in ``hooks.json``. The runtime SIGTERMs the hook
#: there, and nothing a killed hook prints reaches anyone (``output-style.md``,
#: "A hook cannot report its own timeout"); ``tests/test_post_edit_python_format.py``
#: pins the two numbers together.
_REGISTRATION_S = 15

#: The one ruff spawn's budget: 5 s inside the registration are left for
#: interpreter start-up, the outcome record, and the line that says ruff timed out.
_RUFF_TIMEOUT_S = 10

#: ruff's summary line for a pass that applied fixes, e.g.
#: ``Found 3 errors (2 fixed, 1 remaining).``
_FIXED_RE = re.compile(r"\((\d+) fixed, (\d+) remaining\)")


def _ruff_executable() -> str | None:
    """Return the ruff binary path, preferring the active virtualenv."""
    return shutil.which("ruff")


def _is_in_plugin_scope(file_path: Path) -> bool:
    """True iff ``file_path`` is under ``CLAUDE_PLUGIN_ROOT``.

    Uses ``Path.resolve()`` so symlinked worktrees and the canonical
    plugin source resolve to the same prefix. Falls back to a string
    comparison if either side fails to resolve. ``resolve()`` raises
    ``RuntimeError`` on a symlink loop before Python 3.13 and ``ValueError``
    on a NUL byte, not only ``OSError`` -- catching ``OSError`` alone let a
    looping plugin root crash the hook (hook-review ticket 30, site 3).
    """
    plugin_root = os.environ.get("CLAUDE_PLUGIN_ROOT", "").strip()
    if not plugin_root:
        return False
    try:
        return Path(plugin_root).resolve() in file_path.resolve().parents
    except (OSError, RuntimeError, ValueError):
        return str(file_path).startswith(plugin_root.rstrip("/") + "/")


def _read_bytes(file_path: Path) -> bytes | None:
    try:
        return file_path.read_bytes()
    except OSError:
        return None


def _run_ruff(ruff_bin: str, file_path: Path) -> subprocess.CompletedProcess:
    """Apply ruff's fixes to ``file_path`` in one spawn.

    ``--output-format concise`` is explicit so a project config cannot switch
    the output to JSON, which carries no summary line to count from.

    Raises:
        subprocess.TimeoutExpired: When ruff outlives ``_RUFF_TIMEOUT_S``.
    """
    return subprocess.run(
        [ruff_bin, "check", "--fix", "--output-format", "concise", str(file_path)],
        capture_output=True,
        text=True,
        timeout=_RUFF_TIMEOUT_S,
        env=os.environ.copy(),
    )


def main() -> None:
    data = read_stdin()
    tool_input = data.get("tool_input", {}) or {}
    raw_path = tool_input.get("file_path", "")

    if not raw_path or not raw_path.endswith(".py"):
        emit_noop("PostToolUse", "non-Python file or empty path")
        return

    file_path = Path(raw_path)
    if not file_path.is_file():
        emit_noop("PostToolUse", f"file no longer exists: {file_path.name}")
        return

    if os.environ.get("IVY_RUFF_HOOK_GLOBAL", "").strip() != "1":
        if not _is_in_plugin_scope(file_path):
            emit_noop(
                "PostToolUse",
                "file outside plugin scope (set IVY_RUFF_HOOK_GLOBAL=1 to override)",
            )
            return

    ruff_bin = _ruff_executable()
    if ruff_bin is None:
        emit_noop("PostToolUse", "ruff binary not on PATH")
        return

    before = _read_bytes(file_path)
    started = time.monotonic()
    try:
        result = _run_ruff(ruff_bin, file_path)
    except subprocess.TimeoutExpired:
        set_outcome_detail(f"ruff timed out at its {_RUFF_TIMEOUT_S} s budget")
        emit_hook_output(
            "PostToolUse",
            system_message=(
                f"[ivy-ruff] check timed out after {_RUFF_TIMEOUT_S}s on {file_path.name}; "
                "the file may or may not have been rewritten"
            ),
        )
        return
    rc, stderr = result.returncode, result.stderr
    set_outcome_detail(
        f"ruff rc={rc} in {time.monotonic() - started:.1f} s of its {_RUFF_TIMEOUT_S} s budget"
    )

    if rc not in (0, 1):
        # rc=0: clean, rc=1: issues found (some may have been auto-fixed),
        # any other rc means ruff itself errored.
        emit_hook_output(
            "PostToolUse",
            system_message=f"[ivy-ruff] check failed (rc={rc}) on {file_path.name}",
            additional_context=stderr.strip()[:1500] or None,
        )
        return

    summary = _FIXED_RE.search(result.stdout)
    fixed = int(summary.group(1)) if summary else 0
    rewritten = before is not None and _read_bytes(file_path) != before

    if fixed > 0:
        emit_hook_output(
            "PostToolUse",
            system_message=(
                f"[ivy-ruff] {fixed} issue{'s' if fixed != 1 else ''} "
                f"auto-fixed in {file_path.name}"
            ),
            additional_context=stderr.strip()[:1500] or None,
        )
        return

    if rewritten:
        emit_hook_output(
            "PostToolUse",
            system_message=(
                f"[ivy-ruff] ruff rewrote {file_path.name} but reported no fix count"
            ),
            additional_context=stderr.strip()[:1500] or None,
        )
        return

    if rc == 1:
        emit_noop("PostToolUse", f"{file_path.name}: no ruff fixes applied; issues remain")
        return
    emit_noop("PostToolUse", f"{file_path.name} clean (no ruff fixes)")


if __name__ == "__main__":
    run_hook_main("PostToolUse", main)
