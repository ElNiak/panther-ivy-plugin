"""The ticket claims a session holds, read from the record in every home.

A claim is held by a session when its ticket file, under any home's
``<state>/tickets/``, carries a ``claim`` whose ``session_id`` is that session's
and no ``close``. Every home is read -- each protocol directory and the plugin
home -- whether or not it has an active-workflow flag, because a claim outlives
the workflow it was made in.

The engine writes a claim with its ``session_id`` null and the PostToolUse stamp
fills it in. A null holder is unknown, which is not this session: such a claim
is counted, never named, so a reader can say that an empty answer is not
"none held".

A read takes no lock: every record write replaces its file atomically, so a
reader sees the old file or the new one. Only id-shaped ``<id>.yaml`` names are
read, so an interrupted write's temporary is never taken for a record; a file
that does not parse into a mapping is counted, never raised.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from lib.workflow_state.context import (
    _find_protocol_testing_root,
    _homes,
    _state_dir,
    home_label,
)
from lib.workflow_state.record_schema import RECORD_KINDS, is_record_file_name

_TICKETS_DIR = RECORD_KINDS["ticket"][1]

#: How long a scan may run before it stops and says so; the hook that calls it
#: is registered at 5 s.
SCAN_BUDGET_S = 2.0


@dataclass(frozen=True)
class HeldClaim:
    """One ticket a session holds.

    Attributes:
        home: The home's name, a protocol or ``plugin``, as the record action's
            ``protocol`` takes it.
        ticket_id: The ticket's id, ``t-`` plus 12 hex.
        kind: ``question``, ``research`` or ``work``, as the file says.
        claimed_at: The claim's clock time, as written.
        title: The first non-blank line of the ticket's text.
    """

    home: str
    ticket_id: str
    kind: str
    claimed_at: str
    title: str

    @property
    def token(self) -> str:
        """The ticket's short name, ``tk:<home>/<id>``, as the status bar shows it."""
        return f"tk:{self.home}/{self.ticket_id}"


@dataclass
class HeldClaims:
    """What a scan found.

    Attributes:
        held: The claims the session holds, by home then ticket id.
        unstamped: Open tickets claimed with no recorded holder.
        unreadable: Ticket files that did not parse into a mapping.
        finished: False when the scan stopped at its budget.
    """

    held: list[HeldClaim] = field(default_factory=list)
    unstamped: int = 0
    unreadable: int = 0
    finished: bool = True


def _title(text: object) -> str:
    for line in str(text or "").splitlines():
        if line.strip():
            return line.strip()
    return ""


def ticket_names(home: str | Path) -> list[str]:
    """The ticket files of one home, sorted by name.

    Args:
        home: The home's directory, a protocol directory or the plugin home.

    Returns:
        The id-shaped ``<id>.yaml`` names under ``<state>/tickets/``, so an
        interrupted write's temporary is never among them; ``[]`` when the home
        has no tickets directory or it cannot be listed.
    """
    try:
        names = os.listdir(_state_dir(str(home)) / _TICKETS_DIR)
    except OSError:
        return []
    return sorted(n for n in names if is_record_file_name(n))


def load_ticket(home: str | Path, name: str) -> dict | None:
    """One ticket file of a home, parsed.

    Args:
        home: The home's directory.
        name: A name :func:`ticket_names` returned.

    Returns:
        The ticket's mapping, or ``None`` when the file cannot be read or does
        not parse into a mapping.
    """
    try:
        ticket = yaml.safe_load((_state_dir(str(home)) / _TICKETS_DIR / name).read_text())
    except (OSError, yaml.YAMLError):
        return None
    return ticket if isinstance(ticket, dict) else None


def held_claims(session_id: str, budget_s: float = SCAN_BUDGET_S) -> HeldClaims | None:
    """The claims ``session_id`` holds in every home under ``protocol-testing/``.

    Args:
        session_id: The holder to match; a null holder never matches it.
        budget_s: Seconds the scan may run before it stops, unfinished.

    Returns:
        The scan's findings, or ``None`` when no ``protocol-testing/`` resolves.
    """
    root, _ = _find_protocol_testing_root()
    if root is None:
        return None
    deadline = time.monotonic() + budget_s
    found = HeldClaims()
    for home in _homes(root):
        for name in ticket_names(home):
            if time.monotonic() > deadline:
                found.finished = False
                return found
            ticket = load_ticket(home, name)
            if ticket is None:
                found.unreadable += 1
                continue
            claim = ticket.get("claim")
            if not isinstance(claim, dict) or "close" in ticket:
                continue
            holder = claim.get("session_id")
            if holder is None:
                found.unstamped += 1
            elif holder == session_id:
                found.held.append(
                    HeldClaim(
                        home=home_label(home),
                        ticket_id=str(ticket.get("id") or name[: -len(".yaml")]),
                        kind=str(ticket.get("kind") or "?"),
                        claimed_at=str(claim.get("at") or "?"),
                        title=_title(ticket.get("text")),
                    )
                )
    return found
