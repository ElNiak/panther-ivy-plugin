#!/usr/bin/env python3
"""Render a session's injection ledger — what the hooks put in front of the model.

The ledger is written by ``lib/hook_utils/io.py::emit_hook_output`` (one row per
non-empty ``additionalContext``) to
``.observability/sessions/<sid>/injections.jsonl``. It exists because the two
hook output channels never meet: ``systemMessage`` reaches the user's terminal
and never the model, ``additionalContext`` reaches the model and never the user.
This script is the read-back — the only place a user can see what the model was
handed, and what was dropped on the way.

Each row names the agent its hook's input named. A line under the header counts
the injections of each agent group (``lib/hook_utils/agent_groups.py`` owns
the groups and their words), and ``--agent`` narrows the report to the
injections of one agent: its id, its type, or a group's label such as
``main thread``. The line always counts the whole ledger.

Ruled by hook-to-tool-contract ticket 08 (2026-09-10).

Usage:
    scripts/start-python.sh scripts/render-injections.py                  # this session
    scripts/start-python.sh scripts/render-injections.py --session <sid>
    scripts/start-python.sh scripts/render-injections.py --file <path>
    scripts/start-python.sh scripts/render-injections.py --agent <id | type | "main thread">
"""

from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hooks" / "scripts"))

from lib.hook_utils.agent_groups import agent_line, selects, stop_only_ids  # noqa: E402


def _format_bytes(count: int) -> str:
    """Render a byte count the same way the emit suffix does."""
    return f"{count} B" if count < 1024 else f"{count / 1024:.1f} KB"


def resolve_ledger(session: str | None, explicit: str | None) -> Path | None:
    """Locate the ledger file for a session.

    Args:
        session: Session id, or None to resolve the current one.
        explicit: A literal path, which wins over everything else.

    Returns:
        Path to ``injections.jsonl``, or None when it cannot be resolved.
    """
    if explicit:
        return Path(explicit)
    # A person runs this, so there is no hook payload to name the session. The
    # store acts only under a session it is handed by name: with no `--session`
    # the current one is resolved here and handed over. An id nothing resolves
    # reads as no ledger. The guard stays because ``main`` still reports None
    # as "hook_utils not importable" for a run outside the plugin.
    try:
        from lib.hook_utils.session import resolve_session_id
        from lib.side_state import INJECTIONS, side_state
    except ImportError:
        return None

    return side_state({"session_id": session or resolve_session_id()}).path(INJECTIONS)


def load_rows(path: Path) -> list[dict]:
    """Read ledger rows, skipping any line that is not valid JSON.

    A torn line is possible in principle: several hook processes append here
    without a lock (rows are kept small so it does not happen in practice).
    Skipping beats failing — a partial ledger still answers the question.
    """
    rows: list[dict] = []
    try:
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    rows.append(row)
    except OSError:
        return []
    return rows


def render(rows: list[dict], sid: str, agent: str | None = None) -> str:
    """Compose the human-readable report for one session's rows.

    Groups by (event, hook, tag) so a hook firing four times is one line with a
    count, and flags any group whose text did not reach the model.

    Args:
        rows: The ledger's rows in file order.
        sid: The session id the header names.
        agent: Narrow the report to this agent's injections: an id, a type,
            or a group's label. The agent line counts every injection.

    Returns:
        The report's text.
    """
    if not rows:
        return f"session {sid}: no injections recorded."

    stop_only = stop_only_ids(rows)
    line = agent_line(rows, stop_only)
    if agent is not None:
        rows = [row for row in rows if selects(row, agent, stop_only)]
        if not rows:
            return f"session {sid}   no injection names agent {agent}\n{line}"

    groups: dict[tuple, list[dict]] = collections.defaultdict(list)
    for row in rows:
        key = (row.get("event", "?"), row.get("hook", "?"), row.get("tag") or "-")
        groups[key].append(row)

    total_bytes = sum(r.get("bytes", 0) for r in rows)
    delivered = sum(r.get("bytes", 0) for r in rows if r.get("emitted"))
    lines = [
        f"session {sid}   {len(rows)} injections   "
        f"{_format_bytes(delivered)} to the model"
        + (
            f"   ({_format_bytes(total_bytes - delivered)} dropped)"
            if total_bytes != delivered
            else ""
        )
        + (f"   agent: {agent}" if agent is not None else ""),
        line,
        "",
    ]

    ordered = sorted(groups.items(), key=lambda kv: -sum(r.get("bytes", 0) for r in kv[1]))
    for (event, hook, tag), members in ordered:
        size = max(r.get("bytes", 0) for r in members)
        flag = ""
        if not all(r.get("emitted") for r in members):
            target = members[0].get("delivers_to", "none")
            flag = f"   DROPPED ({target})"
        lines.append(
            f"  {event:<20} {hook:<34} [{tag}]".ljust(76)
            + f"{_format_bytes(size):>9}   x{len(members)}{flag}"
        )

    largest = max(rows, key=lambda r: r.get("bytes", 0))
    lines += [
        "",
        f"  largest single injection: {largest.get('hook', '?')}  "
        f"{_format_bytes(largest.get('bytes', 0))}",
    ]
    dropped = [r for r in rows if not r.get("emitted")]
    if dropped:
        lines.append(
            f"  {len(dropped)} injection(s) never reached the model — "
            "see the WARN on that hook's own line."
        )
    return "\n".join(lines)


def main() -> int:
    """Resolve the ledger, render it, and return a shell exit code."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", help="Session id (default: the current one)")
    parser.add_argument("--file", help="Path to an injections.jsonl, overriding lookup")
    parser.add_argument(
        "--agent",
        help='Show one agent\'s injections: its id, its type, or a group such as "main thread"',
    )
    args = parser.parse_args()

    path = resolve_ledger(args.session, args.file)
    if path is None:
        print(
            "Could not resolve the ledger path "
            "(no resolvable session, or hook_utils not importable)."
        )
        return 1
    if not path.exists():
        print(f"No injection ledger at {path}.")
        print("Nothing has injected context in this session yet.")
        return 0

    rows = load_rows(path)
    sid = args.session or (rows[0].get("session_id", "?") if rows else "?")
    print(render(rows, sid, args.agent))
    print(f"\n  ledger: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
