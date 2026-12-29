#!/usr/bin/env python3
"""Print a protocol's owed, held and blocked gates, for this session alone.

The loop skill runs this before it dispatches a specialist on a protocol. The
lists are what ``lib.workflow_state.owed_gates`` returns, whole; no rule is
written here.

The journal is shared between sessions, so the answer is for one session: the
one this process's own environment names. There is no option for another id.
When it cannot answer it prints one line, ``no answer: <why>``, and exits 1,
because silence would read as "nothing owed". That covers an id it refuses, a
protocol the workspace does not have, records it cannot read or print, and a
library it cannot import. A wrong command line is not an answer either: it prints the
usage on standard error, nothing on standard output, and exits 2.

A ticket file it cannot read, or whose citations have a wrong shape, does not stop
the answer and does not change the exit code, 0: a line names the file, and where no
other ticket blocks a gate the list says ``blocked: none known``, because that file
may.

A blocked line names the file its tickets block the gate on, from the workspace
root. One that names no file blocks the gate on every file.

Usage:
  scripts/start-python.sh scripts/owed-gates.py <protocol>      # or: plugin, for the plugin home
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))


def _no_answer(reason: str) -> int:
    """Print why there is no answer, as one line, and return the exit code."""
    print(f"no answer: {' '.join(reason.split())}")
    return 1


try:
    from lib.hook_utils.session import session_id_from_own_environment
    from lib.workflow_state.context import journal_destination, journal_path
    from lib.workflow_state.owed_gates import gap_blocked_gates, held_gates, owed_gates
    from lib.workflow_state.schema import load_entries
except Exception as exc:  # an older Python fails on the library's syntax, not its imports
    raise SystemExit(_no_answer(f"{sys.executable} cannot import the plugin's library: {exc}"))


def _lines(home: str, journal: Path, session_id: str) -> list[str]:
    """Return the whole answer, one line per row.

    Args:
        home: The directory that holds the protocol's journal and tickets.
        journal: Its journal file.
        session_id: The session the answer is for.

    Returns:
        The lines to print, in order.

    Raises:
        Exception: Whatever a journal or a tickets folder it cannot read raises.
            A ticket file it cannot read, or whose citations have a wrong shape,
            is named in a line instead.
    """
    entries = load_entries(journal)
    blocked = gap_blocked_gates(home)
    absent = "" if journal.exists() else " (no such file: no gate was recorded here)"
    lines = [f"journal: {journal}{absent}"]
    # JSON keeps every key and holds each row to one line: an observed action
    # can be a script of several lines.
    for label, rows in (
        ("owed", owed_gates(entries, session_id=session_id)),
        ("held", held_gates(entries, session_id=session_id)),
    ):
        lines += [f"{label}: {json.dumps(row, default=str)}" for row in rows]
        if not rows:
            lines.append(f"{label}: none")
    for gate, ids in blocked.by_gate.items():
        for file in dict.fromkeys(blocked.judged.get(tid) for tid in ids):
            on_file = f" on {file}" if file else ""
            named = ", ".join(tid for tid in ids if blocked.judged.get(tid) == file)
            lines.append(f"blocked: {gate}{on_file} by {named}")
    if not blocked.by_gate:
        lines.append("blocked: none known" if blocked.unreadable else "blocked: none")
    lines += [f"unreadable ticket, blocking nothing: {name}" for name in blocked.unreadable]
    lines += [f"GAP ticket naming no gate, blocking nothing: {t}" for t in blocked.unattributed]
    return lines


def main(argv: list[str] | None = None) -> int:
    """Print the three lists of one protocol, or the reason there is no answer.

    Args:
        argv: The command line without the program name; ``sys.argv``'s when None.

    Returns:
        0 when the lists were printed, 1 when they could not be read.
    """
    parser = argparse.ArgumentParser(description="Print a protocol's owed, held and blocked gates.")
    parser.add_argument("protocol", help="a directory under protocol-testing/, or plugin")
    protocol = parser.parse_args(argv).protocol

    session_id, source = session_id_from_own_environment()
    if session_id is None:
        return _no_answer(
            "this session's id did not come from its own environment "
            f"(source: {source}), so it cannot tell its own gate records from a peer's"
        )
    home = journal_destination(protocol=protocol)
    if home is None or protocol in (".", "..") or "/" in protocol:
        return _no_answer(
            f"the workspace this command ran in has no protocol-testing/{protocol}"
        )
    journal = Path(journal_path(home))
    try:
        lines = _lines(home, journal, session_id)
    except Exception as exc:  # any record at fault: half an answer would read as a whole one
        return _no_answer(f"cannot read the records under {home}: {type(exc).__name__}: {exc}")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
