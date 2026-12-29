"""The ticket claims a session holds, read from the record in every home.

A claim is held by a session when its ticket file, under any home's
``<state>/tickets/``, carries a ``claim`` whose ``session_id`` is that session's
and is not closed (:func:`is_closed`). Every home is read -- each protocol
directory and the plugin home -- whether or not it has an active-workflow flag,
because a claim outlives the workflow it was made in.

The engine writes a claim with its ``session_id`` null and the PostToolUse stamp
fills it in. A null holder is unknown, which is not this session: such a claim
is counted, never named, so a reader can say that an empty answer is not
"none held".

A read takes no lock: every record write replaces its file atomically, so a
reader sees the old file or the new one. Only id-shaped ``<id>.yaml`` names are
read, so an interrupted write's temporary is never taken for a record; a file
that does not parse into a mapping is counted, never raised. A home whose
tickets folder cannot be listed is named in the result: it is not a home with no
ticket.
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
from lib.workflow_state.schema import UNREADABLE_YAML, leads_nowhere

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
        unlisted: Each home whose tickets folder could not be listed, by name,
            with the error; none of its claims was judged.
        finished: False when the scan stopped at its budget.
    """

    held: list[HeldClaim] = field(default_factory=list)
    unstamped: int = 0
    unreadable: int = 0
    unlisted: dict[str, OSError] = field(default_factory=dict)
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
        has no tickets directory.

    Raises:
        OSError: The tickets directory is there and cannot be listed, or a link
            on its path leads nowhere. Callers must not read that as a home with
            no ticket.
    """
    folder = _state_dir(str(home)) / _TICKETS_DIR
    try:
        names = os.listdir(folder)
    except FileNotFoundError:
        if any(leads_nowhere(p) for p in (folder.parent, folder)):
            raise
        return []
    return sorted(n for n in names if is_record_file_name(n))


def load_ticket(home: str | Path, name: str) -> dict | None:
    """One ticket file of a home, parsed.

    Args:
        home: The home's directory.
        name: A name :func:`ticket_names` returned.

    Returns:
        The ticket's mapping, or ``None`` when the file cannot be read, is not
        UTF-8, holds a value that YAML cannot build (a month 99), is
        nested too deeply or does not parse into a mapping.
    """
    path = _state_dir(str(home)) / _TICKETS_DIR / name
    try:
        ticket = yaml.safe_load(path.read_text(encoding="utf-8"))
    except UNREADABLE_YAML:
        return None
    return ticket if isinstance(ticket, dict) else None


def is_closed(ticket: dict) -> bool:
    """Whether a ticket has been closed.

    Args:
        ticket: The ticket's record.

    Returns:
        True when the record's ``close`` is a mapping, as every writer leaves it. A null one, or
        text written there by hand, closes nothing.
    """
    return isinstance(ticket.get("close"), dict)


def held_claims(session_id: str, budget_s: float = SCAN_BUDGET_S) -> HeldClaims | None:
    """The claims ``session_id`` holds in every home under ``protocol-testing/``.

    Args:
        session_id: The holder to match; a null holder never matches it.
        budget_s: Seconds the scan may run before it stops, unfinished.

    Returns:
        The scan's findings, or ``None`` when no ``protocol-testing/`` resolves.
        A home whose tickets folder cannot be listed is in ``unlisted``, and the
        scan goes on to the next one.
    """
    root, _ = _find_protocol_testing_root()
    if root is None:
        return None
    deadline = time.monotonic() + budget_s
    found = HeldClaims()
    for home in _homes(root):
        try:
            names = ticket_names(home)
        except OSError as exc:
            found.unlisted[home_label(home)] = exc
            continue
        for name in names:
            if time.monotonic() > deadline:
                found.finished = False
                return found
            ticket = load_ticket(home, name)
            if ticket is None:
                found.unreadable += 1
                continue
            claim = ticket.get("claim")
            if not isinstance(claim, dict) or is_closed(ticket):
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
