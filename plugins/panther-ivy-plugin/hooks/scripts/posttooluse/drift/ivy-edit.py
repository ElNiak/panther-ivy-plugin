#!/usr/bin/env python3
"""PostToolUse hook: say when a `.ivy` edit has just invalidated a recorded verdict.

The second of the three surfaces ticket 11 R2 named (SessionStart card, `.ivy` edit,
verdict-bearing pre-call). The card tells you at session entry whether the last recorded result
still describes the tree; this tells you at the moment you make that untrue.

**Warns, never blocks** (R3). An edit that invalidates a verdict is normal work -- it is what
editing a spec *does* -- and the only failure mode worth preventing is citing the old verdict
afterwards. Exits 0 on every path.

Separate from ``posttooluse/lint/ivy.py``, which fires on the same event and the same matcher,
because the two answer unrelated questions: that one asks whether the file is structurally sound,
this one whether your last verdict still holds. Keeping them apart is what lets the injection
ledger show which of the two actually fired -- one entry per hook, per emission.

**The protocol is derived from the edited path, not from the active workspace.** A file can be
edited outside the active group, and grading the active group's index after editing a different
protocol's file would report freshness about a tree the edit never touched.

Registered on PostToolUse for ``Write`` and ``Edit`` only. NotebookEdit is left out because it
edits only a notebook's cells, never an ``.ivy`` file.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from lib.freshness import ABSENT, result_freshness  # noqa: E402
from lib.hook_utils import (  # noqa: E402
    emit_hook_output,
    emit_noop,
    read_stdin,
    run_hook_main,
)
from lib.ivy_path import resolve_ivy_path  # noqa: E402

#: The directory whose children are protocols. A `.ivy` file's protocol is the first path
#: component below it.
_PROTOCOL_TESTING = "protocol-testing"


def _deepest_protocol_dir(path: Path) -> Path | None:
    parts = path.parts
    try:
        index = len(parts) - 1 - parts[::-1].index(_PROTOCOL_TESTING)
    except ValueError:
        return None
    if index + 1 >= len(parts):
        return None
    return Path(*parts[: index + 2])


def protocol_dir_for(ivy_file: Path) -> Path | None:
    """Return ``protocol-testing/<protocol>/`` containing ``ivy_file``, or None.

    The path is read as the edit named it FIRST, and resolved only when that
    names no protocol (hook-review ticket 30, site 10). Resolving first lost
    the one component the lookup needs whenever a protocol tree is reached
    through a link -- ``protocol-testing/bgp`` pointing at a models directory
    elsewhere -- and the edit's invalidation of bgp's verdict went unsaid. The
    resolved fallback keeps the opposite case: a shortcut outside
    ``protocol-testing/`` that leads into it.

    Args:
        ivy_file: An absolute path to a ``.ivy`` file.

    Returns:
        The protocol directory, or ``None`` when the file lives outside any
        ``protocol-testing/<protocol>/`` tree -- the plugin's own test fixtures do, and a
        fixture edit must not be reported as protocol drift.
    """
    as_named = _deepest_protocol_dir(Path(os.path.abspath(ivy_file)))
    if as_named is not None:
        return as_named
    return _deepest_protocol_dir(ivy_file.resolve())


def main() -> None:
    """Report whether this `.ivy` edit has invalidated the protocol's last recorded verdict."""
    hook_input = read_stdin()
    ivy_file = resolve_ivy_path(hook_input.get("tool_input") or {}, event="PostToolUse")
    if ivy_file is None:
        return  # resolve_ivy_path already emitted the noop; a second would double the envelope

    protocol_dir = protocol_dir_for(ivy_file)
    if protocol_dir is None:
        emit_noop("PostToolUse", f"{ivy_file.name} is outside protocol-testing/")
        return

    fresh = result_freshness(protocol_dir)
    if fresh.verdict == ABSENT:
        # Nothing recorded, or a closure the engine could not fully walk. Either way there is no
        # verdict to invalidate, and inventing a warning here would train the reader to ignore it.
        emit_noop("PostToolUse", f"no recorded verdict for {protocol_dir.name} to invalidate")
        return
    if not fresh.is_stale:
        emit_noop("PostToolUse", f"{protocol_dir.name}: last verdict still fresh")
        return

    why = f" ({fresh.detail})" if fresh.detail else ""
    # Named by scope (Engine Landing 67 R6; controller Ruling 26): a per-action
    # record reads "action A of isolate I in <file>", and a fan-out's merge slot
    # as the fan-out, never by its `*` name.
    emit_hook_output(
        "PostToolUse",
        additional_context=(
            f"[IVY-DRIFT] Editing {ivy_file.name} left {protocol_dir.name}'s last recorded "
            f"result on {fresh.scoped_subject} at {fresh.verdict} -- {fresh.changed} of {fresh.total} "
            f"files in its closure have changed since it was recorded{why}. "
            "That verdict is no longer evidence about the files on disk: re-run before citing "
            "it, and do not carry it into a claim that the spec verifies."
        ),
        system_message=(
            f"[ivy-drift] {protocol_dir.name}: last result on {fresh.scoped_subject} is now "
            f"{fresh.verdict} ({fresh.changed}/{fresh.total} closure files changed)"
        ),
    )


if __name__ == "__main__":
    run_hook_main("PostToolUse", main)
