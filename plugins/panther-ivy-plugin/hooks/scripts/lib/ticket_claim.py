#!/usr/bin/env python3
"""The tickets a session holds, read from the ticket headers of a ``.scratch/`` tracker.

**One rule for every caller**, which is why it lives here and in no hook: the session-start
read, the refresh after a Write or an Edit of a ticket (``statusline/claim.py``) and the
turn-boundary refresh (``statusline/sync.py``) call :func:`refresh_claim` and compose their own
line from the clause it hands back.

    A tracker root is the nearest directory, from the session's own upward, that holds
    ``.scratch/<map>/map.md``. A ticket is ``.scratch/<map>/issues/<digits>-<slug>.md``. It is
    this session's when the first word of its ``Status:`` line is ``open`` or ``claimed`` and
    its ``Claimed:`` line carries the session's full id.

The join is strict on purpose. A session's name changes during its life and can pass to another
live session within minutes, and a short prefix of an id is not the id; the full id does not
change for the life of the session. Only the ``Claimed:`` line itself is read, never a line the
value wraps onto, and only the header counts: the lines before the first ``## `` heading.

The held tickets are cached as the ``claim`` Session section of this session's file, one entry
per ticket, each naming its source (:data:`SOURCE` here). The section is absent when the session
holds none, so a reader that finds no ``claim`` shows none. An entry of another source is left
where it is: this module replaces its own entries and no others.

The reader runs behind the plugin option ``enable_ticket_claim``, off by default. Off, nothing
is scanned, and entries left from when it was on are removed at the next refresh.

**The same scan counts the hand-run maps** for a typed ``/ivy status`` (:func:`map_counts`), so a
turn that wants both reads every header once (:func:`scan_tracker`, then :func:`held_in` and
:func:`map_counts` over its result). A map's row says how many of its tickets are open, how many
are on its frontier, and which this session holds:

    A ticket is open unless the first word of its ``Status:`` is ``resolved`` or ``closed``, so a
    ``landed`` ticket is open, and as a blocker it still holds back the ticket it blocks. It is on
    the frontier when its ``Status:`` is exactly ``open``, its ``Claimed:`` names nobody (absent,
    empty, a dash, or ``none``), and every ticket blocking it is resolved or closed. Its blockers
    are the tickets its ``Blocked by:`` line links to, in this map or another, and the bare numbers
    outside its links and parentheses, each naming the ticket of this map with that number. A
    blocker that is claimed, or a link that names no ticket the scan read, holds it off the
    frontier; a bare number that names no ticket of the map is no blocker.

That is the rule each map's own header states for its frontier, and it reads the tracker beside
any record, never through it.

**A second source.** A ticket of a home's lifecycle record is claimed through the record
action, and the stamping hook (``record/journal-stamp.py``) keeps its entries, of source
:data:`RECORD_SOURCE`, through :func:`record_claim_change`: one entry added at a claim, removed
at a release or a close, from the ticket id the action returns. Those entries are never scanned
for and never gated by the option: a record claim carries a refusal rule, so the bar always
shows it. Each writer replaces its own source's entries and leaves the other's.

What the rule never does: it edits no ticket, and a scan that could not finish (no tracker, a
header that cannot be opened, a scan past its budget) records nothing and leaves the cached
value as it was, because an unfinished scan is not evidence that a ticket was released.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import NamedTuple

from lib.plugin_option import plugin_flag
from lib.statusline_cache import (
    NOTHING_TO_CLEAR,
    UNCHANGED,
    WriteOutcome,
    clear_session_section_from_hook,
    read_session_section_from_hook,
    update_session_section_from_hook,
)

#: The plugin option that turns the reader on, and the environment variable paired with it.
OPTION_KEY = "enable_ticket_claim"
OPTION_ENV = "PANTHER_IVY_TICKET_CLAIM"
OPTION_DEFAULT = False

#: The Session section the held tickets are cached in.
SECTION = "claim"

#: What an entry written here names as its source.
SOURCE = "wayfinder"

#: What an entry the stamping hook writes names as its source: a ticket of a home's record.
RECORD_SOURCE = "record"

#: How long one scan of the ticket headers may take. Every caller runs under a 5 s
#: registration and a hook cannot report its own timeout, so the scan stops well inside it.
SCAN_BUDGET_S = 2.0

_TRACKER_DIR = ".scratch"
_MAP_FILE = "map.md"
_ISSUES_DIR = "issues"
_HELD_STATUSES = frozenset({"open", "claimed"})
_TICKET_FILE = re.compile(r"^(\d+)-.*\.md$")
_OFF = f"the plugin option {OPTION_KEY} is off"

#: What a line says of ``claim`` when the option is off and nothing is cached to remove.
OFF_CLAUSE = f"claim not read ({_OFF})"

# The scan's clock, named so a test can stand in for it without touching ``time``.
_now = time.monotonic


class Ticket(NamedTuple):
    """One ticket of a tracker.

    Attributes:
        where: The map's directory name under ``.scratch/``.
        id: The leading digits of the ticket's file name, as written (``"04"`` stays ``"04"``).
    """

    where: str
    id: str


class Header(NamedTuple):
    """The header lines the join and the frontier read.

    Attributes:
        status: The first word of the ``Status:`` line, lower-cased, without trailing
            punctuation; ``""`` when the header has no such line.
        claimed: The text after ``Claimed:`` on that line, stripped; ``None`` when the header
            has no such line.
        status_line: The whole text after ``Status:``, stripped; ``""`` when there is none.
        blocked_by: The text after ``Blocked by:``, stripped; ``None`` when there is none.
    """

    status: str
    claimed: str | None
    status_line: str = ""
    blocked_by: str | None = None


class Scan(NamedTuple):
    """What one scan of a tracker's ticket headers found.

    Attributes:
        tickets: The tickets the session holds, ordered by map directory name, then by number.
            Empty when ``failed`` is set.
        read: How many headers were read.
        failed: Why the scan produced no result, in the words the caller's line carries;
            ``None`` when it finished.
    """

    tickets: tuple[Ticket, ...]
    read: int
    failed: str | None


class ClaimRefresh(NamedTuple):
    """What one refresh did, for the calling hook's line.

    Attributes:
        clause: The clause, starting with ``claim``.
        spoke: Whether the clause reports a write, a removal or a failed one. A clause that
            reports none is quiet: it leaves an otherwise idle run an ``[ivy-noop]``.
    """

    clause: str
    spoke: bool


class Notice(NamedTuple):
    """The notice for an edit that wrote a claim line without the session's id.

    Attributes:
        user: The clause for the user's line, starting with ``WARN:``.
        model: The text for the model.
    """

    user: str
    model: str


def claim_enabled(environ: Mapping[str, str] | None = None) -> bool:
    """Whether the reader is on, by the option or by its environment variable.

    Args:
        environ: The environment to read; the process environment if omitted.

    Returns:
        True when either name turns the option on.
    """
    return plugin_flag(OPTION_KEY, OPTION_ENV, OPTION_DEFAULT, environ)


def payload_cwd(hook_input: Mapping[str, object]) -> str:
    """The directory the tracker walk starts at: the payload's ``cwd``.

    Args:
        hook_input: The parsed hook payload.

    Returns:
        The payload's ``cwd`` when it names one, else the hook process's own directory.
    """
    cwd = hook_input.get("cwd")
    return cwd if isinstance(cwd, str) and cwd else os.getcwd()


def _holds_a_map(scratch: Path) -> bool:
    """Whether ``scratch`` has a subdirectory that holds a map file."""
    try:
        with os.scandir(scratch) as entries:
            return any(
                entry.is_dir() and os.path.isfile(os.path.join(entry.path, _MAP_FILE))
                for entry in entries
            )
    except OSError:
        return False


def find_tracker_root(start: str | os.PathLike[str]) -> Path | None:
    """The nearest directory, from ``start`` upward, that holds ``.scratch/<map>/map.md``.

    A ``.scratch/`` with no map is not a tracker (a tool's own scratch directory is one such),
    so the walk passes it and goes on.

    Args:
        start: The directory to start at, usually :func:`payload_cwd`.

    Returns:
        The tracker root, resolved, or ``None`` when no ancestor holds one or ``start`` cannot
        be resolved.
    """
    try:
        here = Path(start).resolve()
    except (OSError, RuntimeError):
        return None
    for directory in (here, *here.parents):
        if _holds_a_map(directory / _TRACKER_DIR):
            return directory
    return None


def looks_like_a_ticket_path(file_path: str) -> bool:
    """Whether a path could be a ticket's, judged from its text alone.

    The cheap test a hook that runs after every Write and Edit makes first: it reads no file,
    so an edit of anything else costs nothing more. :func:`ticket_of` decides.

    Args:
        file_path: The path a tool call wrote.

    Returns:
        True when the path sits under an ``issues`` directory below a ``.scratch`` one and ends
        in ``.md``.
    """
    return (
        f"/{_TRACKER_DIR}/" in file_path
        and f"/{_ISSUES_DIR}/" in file_path
        and file_path.endswith(".md")
    )


def ticket_of(path: str | os.PathLike[str], tracker_root: str | os.PathLike[str]) -> Ticket | None:
    """The ticket a path names in a tracker, or ``None`` when it names none.

    Args:
        path: A file path, compared after both sides are resolved.
        tracker_root: The tracker root, from :func:`find_tracker_root`.

    Returns:
        The ticket when the path is ``<root>/.scratch/<map>/issues/<digits>-<slug>.md`` and
        ``<map>`` holds a map file; ``None`` for any other path.
    """
    try:
        scratch = (Path(tracker_root) / _TRACKER_DIR).resolve()
        parts = Path(path).resolve().relative_to(scratch).parts
    except (OSError, RuntimeError, ValueError):
        return None
    if len(parts) != 3 or parts[1] != _ISSUES_DIR:
        return None
    named = _TICKET_FILE.match(parts[2])
    if named is None or not (scratch / parts[0] / _MAP_FILE).is_file():
        return None
    return Ticket(parts[0], named.group(1))


def read_header(path: str | os.PathLike[str]) -> Header:
    """Read the ``Status:``, ``Claimed:`` and ``Blocked by:`` lines of a ticket's header.

    The header is every line before the first ``## `` heading. The first line of each kind
    counts.

    Args:
        path: The ticket file.

    Returns:
        The header's two values.

    Raises:
        OSError: The file cannot be opened or read.
    """
    status = ""
    status_line = ""
    seen_status = False
    claimed: str | None = None
    blocked_by: str | None = None
    with open(path, encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if line.startswith("## "):
                break
            if line.startswith("Status:") and not seen_status:
                seen_status = True
                status_line = line[len("Status:") :].strip()
                words = status_line.split()
                status = words[0].rstrip(",;:.").lower() if words else ""
            elif line.startswith("Claimed:") and claimed is None:
                claimed = line[len("Claimed:") :].strip()
            elif line.startswith("Blocked by:") and blocked_by is None:
                blocked_by = line[len("Blocked by:") :].strip()
    return Header(status, claimed, status_line, blocked_by)


def _held_by(header: Header, session_id: str) -> bool:
    """The join: an open or claimed ticket whose claim line carries the full session id."""
    return (
        bool(session_id)
        and header.status in _HELD_STATUSES
        and header.claimed is not None
        and session_id in header.claimed
    )


class TicketHeader(NamedTuple):
    """One ticket's header, as a scan read it.

    Attributes:
        where: The map's directory name under ``.scratch/``.
        id: The leading digits of the ticket's file name, as written.
        path: The ticket file.
        header: Its header lines.
    """

    where: str
    id: str
    path: Path
    header: Header


class TrackerScan(NamedTuple):
    """Every ticket header of a tracker, read once.

    Attributes:
        headers: Each ticket's header, ordered by map directory name, then by number. Empty when
            ``failed`` is set.
        read: How many headers were read.
        failed: Why the scan produced no result, in the words the caller's line carries;
            ``None`` when it finished.
    """

    headers: tuple[TicketHeader, ...]
    read: int
    failed: str | None


def scan_tracker(
    tracker_root: str | os.PathLike[str],
    *,
    budget_s: float | None = None,
    clock: Callable[[], float] | None = None,
) -> TrackerScan:
    """Read every ticket header of a tracker, once.

    Only directories under ``.scratch/`` that hold a map file are read, and in them only the
    files named like a ticket.

    Args:
        tracker_root: The tracker root, from :func:`find_tracker_root`.
        budget_s: The scan's time budget; :data:`SCAN_BUDGET_S` if omitted.
        clock: A monotonic clock; the module's own if omitted.

    Returns:
        The scan. ``failed`` names the first header that could not be opened, or says the scan
        passed its budget; the headers are then empty, since part of a scan cannot say what the
        rest holds.
    """
    budget = SCAN_BUDGET_S if budget_s is None else budget_s
    now = clock or _now
    deadline = now() + budget
    root = Path(tracker_root)
    scratch = root / _TRACKER_DIR
    found: list[tuple[str, int, TicketHeader]] = []
    read = 0
    try:
        maps = sorted(entry.name for entry in os.scandir(scratch) if entry.is_dir())
    except OSError:
        return TrackerScan((), read, f"{_TRACKER_DIR} could not be listed")
    for where in maps:
        if not (scratch / where / _MAP_FILE).is_file():
            continue
        issues = scratch / where / _ISSUES_DIR
        try:
            names = sorted(os.listdir(issues))
        except FileNotFoundError:
            continue
        except OSError:
            return TrackerScan((), read, f"{issues.relative_to(root).as_posix()} could not be listed")
        for name in names:
            named = _TICKET_FILE.match(name)
            if named is None:
                continue
            if now() > deadline:
                return TrackerScan((), read, f"the scan of {read} ticket headers passed {budget:g} s")
            try:
                header = read_header(issues / name)
            except OSError:
                shown = (issues / name).relative_to(root).as_posix()
                return TrackerScan((), read, f"{shown} could not be opened")
            read += 1
            found.append(
                (where, int(named.group(1)), TicketHeader(where, named.group(1), issues / name, header))
            )
    found.sort(key=lambda item: (item[0], item[1]))
    return TrackerScan(tuple(item[2] for item in found), read, None)


def held_in(scan: TrackerScan, session_id: str) -> Scan:
    """The tickets a session holds, read from a finished scan.

    Args:
        scan: The scan, from :func:`scan_tracker`.
        session_id: The session's full id.

    Returns:
        The held tickets, ordered by map directory name, then by number; none, with the scan's
        reason, when the scan did not finish.
    """
    if scan.failed is not None:
        return Scan((), scan.read, scan.failed)
    held = tuple(
        Ticket(ticket.where, ticket.id)
        for ticket in scan.headers
        if _held_by(ticket.header, session_id)
    )
    return Scan(held, scan.read, None)


def held_tickets(
    tracker_root: str | os.PathLike[str],
    session_id: str,
    *,
    budget_s: float | None = None,
    clock: Callable[[], float] | None = None,
) -> Scan:
    """Scan every ticket header of a tracker for the tickets a session holds.

    Args:
        tracker_root: The tracker root, from :func:`find_tracker_root`.
        session_id: The session's full id.
        budget_s: The scan's time budget; :data:`SCAN_BUDGET_S` if omitted.
        clock: A monotonic clock; the module's own if omitted.

    Returns:
        The scan, as :func:`held_in` reads it from :func:`scan_tracker`'s.
    """
    return held_in(scan_tracker(tracker_root, budget_s=budget_s, clock=clock), session_id)


class MapCount(NamedTuple):
    """One hand-run map's row under ``/ivy status``.

    Attributes:
        where: The map's directory name under ``.scratch/``.
        open: How many of its tickets are open: every one whose ``Status:`` does not start with
            ``resolved`` or ``closed``.
        frontier: How many of them are on its frontier.
        yours: The tickets of the map the session holds, by number, as written.
    """

    where: str
    open: int
    frontier: int
    yours: tuple[str, ...]


#: The heading of the rows, the words the status view shows.
MAPS_HEADING = "Hand-run maps (enable_ticket_claim):"

_CLOSED_STATUSES = frozenset({"resolved", "closed"})
_LINK = re.compile(r"\[[^\]]*\]\(([^)\s]*)\)")
_PARENTHESES = re.compile(r"\([^)]*\)")
# A number of one to three digits standing alone: not a piece of a date, a time, a path or a word.
_BARE_NUMBER = re.compile(r"(?<![\w.:/-])(\d{1,3})(?![\w.:/-])")
_NOBODY = re.compile(r"(?:[—–-]|none\b)", re.IGNORECASE)


def _first_word(header: Header) -> str:
    """The ``Status:`` line's first word, without the bold a hand-written header gives it."""
    return header.status.strip("*")


def _names_nobody(claimed: str | None) -> bool:
    """Whether a ``Claimed:`` line leaves its ticket unclaimed."""
    return claimed is None or not claimed or _NOBODY.match(claimed) is not None


def _blockers(ticket: TicketHeader, numbered: Mapping[int, TicketHeader]) -> list[Path | None]:
    """The ticket files a ``Blocked by:`` line names; ``None`` for a link to no readable ticket."""
    line = ticket.header.blocked_by or ""
    named: list[Path | None] = []
    for target in _LINK.findall(line):
        try:
            named.append((ticket.path.parent / target.split("#", 1)[0]).resolve())
        except (OSError, RuntimeError):
            named.append(None)
    rest = _PARENTHESES.sub(" ", _LINK.sub(" ", line))
    for number in _BARE_NUMBER.findall(rest):
        found = numbered.get(int(number))
        if found is not None:
            named.append(found.path.resolve())
    return named


def map_counts(scan: TrackerScan, session_id: str) -> tuple[MapCount, ...]:
    """Each hand-run map's row, read from a finished scan.

    Args:
        scan: The scan, from :func:`scan_tracker`; a scan that did not finish holds no headers,
            so it has no rows.
        session_id: The session's full id, for the tickets it holds.

    Returns:
        One row per map that has an open ticket, ordered by map directory name.
    """
    by_path: dict[Path, TicketHeader] = {}
    by_map: dict[str, list[TicketHeader]] = {}
    for ticket in scan.headers:
        try:
            by_path[ticket.path.resolve()] = ticket
        except (OSError, RuntimeError):
            pass
        by_map.setdefault(ticket.where, []).append(ticket)

    def _closed(path: Path | None) -> bool:
        found = by_path.get(path) if path is not None else None
        return found is not None and _first_word(found.header) in _CLOSED_STATUSES

    rows: list[MapCount] = []
    for where in sorted(by_map):
        tickets = by_map[where]
        numbered = {int(ticket.id): ticket for ticket in tickets}
        open_ = [ticket for ticket in tickets if _first_word(ticket.header) not in _CLOSED_STATUSES]
        if not open_:
            continue
        frontier = sum(
            1
            for ticket in open_
            if ticket.header.status_line == "open"
            and _names_nobody(ticket.header.claimed)
            and all(_closed(path) for path in _blockers(ticket, numbered))
        )
        yours = tuple(ticket.id for ticket in tickets if _held_by(ticket.header, session_id))
        rows.append(MapCount(where, len(open_), frontier, yours))
    return tuple(rows)


def maps_block(counts: tuple[MapCount, ...]) -> str:
    """The rows as the status view shows them, under :data:`MAPS_HEADING`.

    Args:
        counts: The rows, from :func:`map_counts`.

    Returns:
        The heading and one line per row, or the heading and ``none with open tickets``.
    """
    if not counts:
        return f"{MAPS_HEADING} none with open tickets"
    rows = [
        f"  {count.where} · {count.open} open · frontier {count.frontier} · "
        f"yours: {', '.join(count.yours) or 'none'}"
        for count in counts
    ]
    return "\n".join([MAPS_HEADING, *rows])


def maps_not_listed(why: str) -> str:
    """What the status view shows in place of the rows when they could not be read.

    Args:
        why: The reason, in the words of the scan or the tracker walk.

    Returns:
        The heading followed by ``not listed (<why>)``.
    """
    return f"{MAPS_HEADING} not listed ({why})"


def _entries(section: object) -> list[dict[str, object]]:
    """The entries of a cached ``claim`` value, or none when it is not one."""
    tickets = section.get("tickets") if isinstance(section, dict) else None
    if not isinstance(tickets, list):
        return []
    return [entry for entry in tickets if isinstance(entry, dict)]


def _with_mine(
    current: object, mine: list[dict[str, object]], source: str = SOURCE
) -> list[dict[str, object]]:
    """One source's entries, then every entry of another source in the order it was."""
    return [*mine, *(entry for entry in _entries(current) if entry.get("source") != source)]


def describe(section: object) -> str:
    """A cached ``claim`` value as a line names it: ``<map>/<number>``, `` +N`` for the rest.

    Args:
        section: The section's value, or anything else for none.

    Returns:
        The first entry and a count of the others, or ``<none>``.
    """
    entries = _entries(section)
    if not entries:
        return "<none>"
    first = f"{entries[0].get('where')}/{entries[0].get('id')}"
    return first if len(entries) == 1 else f"{first} +{len(entries) - 1}"


_Entries = list[dict[str, object]]


def _record(
    session_id: str,
    mine: _Entries | Callable[[_Entries], _Entries],
    because: str = "",
    source: str = SOURCE,
) -> ClaimRefresh:
    """Make one source's entries of the cached value equal ``mine``.

    Args:
        session_id: The session whose file is written.
        mine: The source's entries, in order, empty when the session holds none; or a function
            from the source's cached entries to its new ones, applied again to the value read
            under the file's lock, so an entry another writer added meanwhile is kept.
        because: A parenthesis appended to a removal's clause, saying why the entries went.
        source: The source whose entries are replaced; every other source's are kept.

    Returns:
        The clause, and whether it reports a write, a removal or a failed one.
    """

    def _mine(found: object) -> _Entries:
        if callable(mine):
            return mine([entry for entry in _entries(found) if entry.get("source") == source])
        return mine

    current = read_session_section_from_hook(session_id, SECTION)
    wanted = _with_mine(current, _mine(current), source)
    why = f" ({because})" if because else ""
    if not wanted:
        if current is None:
            return ClaimRefresh("claim unchanged (<none>)", False)
        cleared = clear_session_section_from_hook(session_id, SECTION)
        if cleared.written:
            return ClaimRefresh(
                f"claim: <none> (was: {describe(cleared.previous)}) removed from "
                f"{cleared.path}{cleared.rebuild_clause}{why}",
                True,
            )
        if cleared.reason == NOTHING_TO_CLEAR:
            return ClaimRefresh("claim unchanged (<none>)", False)
        return ClaimRefresh(f"claim: <none> not recorded ({cleared.reason})", True)

    def _value(found: dict | None) -> dict:
        return {"tickets": _with_mine(found, _mine(found), source)}

    outcome: WriteOutcome = update_session_section_from_hook(
        session_id, SECTION, _value, skip_if=lambda found: found == _value(found)
    )
    shown = describe({"tickets": wanted})
    if outcome.written:
        return ClaimRefresh(
            f"claim: {shown} (was: {describe(outcome.previous)}) recorded to "
            f"{outcome.path}{outcome.rebuild_clause}{why}",
            True,
        )
    if outcome.reason == UNCHANGED:
        return ClaimRefresh(f"claim unchanged ({shown}); nothing written to {outcome.path}", False)
    return ClaimRefresh(f"claim: {shown} not recorded ({outcome.reason})", True)


def refresh_claim_at(session_id: str, tracker_root: str | os.PathLike[str]) -> ClaimRefresh:
    """Scan a known tracker and record what the session holds in it.

    For a caller that has already found the tracker root and knows the reader is on.

    Args:
        session_id: The payload's session id.
        tracker_root: The tracker root, from :func:`find_tracker_root`.

    Returns:
        The clause, and whether it reports a write, a removal or a failed one. A scan that did
        not finish records nothing and its clause says why.
    """
    return refresh_claim_from(session_id, held_tickets(tracker_root, session_id))


def refresh_claim_from(session_id: str, scan: Scan) -> ClaimRefresh:
    """Record what a scan already made says the session holds.

    For a caller that read the headers for something else too, so one turn reads them once.

    Args:
        session_id: The payload's session id.
        scan: The held tickets, from :func:`held_in` or :func:`held_tickets`.

    Returns:
        The clause, and whether it reports a write, a removal or a failed one. A scan that did
        not finish records nothing and its clause says why.
    """
    if scan.failed is not None:
        return ClaimRefresh(f"claim not read ({scan.failed}); nothing recorded", False)
    return _record(
        session_id,
        [{"source": SOURCE, "where": ticket.where, "id": ticket.id} for ticket in scan.tickets],
    )


def refresh_claim(
    session_id: str, cwd: str, environ: Mapping[str, str] | None = None
) -> ClaimRefresh:
    """Bring the cached ``claim`` of a session up to date with the ticket headers.

    Args:
        session_id: The payload's session id.
        cwd: The directory the tracker walk starts at, from :func:`payload_cwd`.
        environ: The environment the option is read from; the process environment if omitted.

    Returns:
        The clause, and whether it reports a write, a removal or a failed one. With the option
        off nothing is scanned, and this source's entries are removed if any are cached.
    """
    if not claim_enabled(environ):
        cached = read_session_section_from_hook(session_id, SECTION)
        if not any(entry.get("source") == SOURCE for entry in _entries(cached)):
            return ClaimRefresh(OFF_CLAUSE, False)
        return _record(session_id, [], _OFF)
    tracker_root = find_tracker_root(cwd)
    if tracker_root is None:
        return ClaimRefresh(
            f"claim not read (no {_TRACKER_DIR}/<map>/{_MAP_FILE} above {cwd}); nothing recorded",
            False,
        )
    return refresh_claim_at(session_id, tracker_root)


def record_claim_change(session_id: str, home: str, ticket_id: str, held: bool) -> ClaimRefresh:
    """Add or remove one record ticket in a session's cached ``claim``.

    Args:
        session_id: The session whose file is written: the caller, or the former holder of a
            claim another session's act ended.
        home: The ticket's home, a protocol name or ``plugin``; the entry's ``where``.
        ticket_id: The ticket's id, as the record action returned it.
        held: True after a claim; False after a release or a close.

    Returns:
        The clause, and whether it reports a write, a removal or a failed one.
    """

    def _change(cached: _Entries) -> _Entries:
        kept = [e for e in cached if not (e.get("where") == home and e.get("id") == ticket_id)]
        if held:
            kept.append({"source": RECORD_SOURCE, "where": home, "id": ticket_id})
        return kept

    return _record(session_id, _change, source=RECORD_SOURCE)


def _added_lines(patch: object) -> list[str] | None:
    """The lines a tool call's patch adds, or ``None`` when the patch says nothing usable.

    A Write that creates a file has nothing to diff against and can carry an empty patch, so an
    empty one decides nothing: the caller then reads the text the call supplied.
    """
    if not isinstance(patch, list):
        return None
    added: list[str] = []
    usable = False
    for hunk in patch:
        lines = hunk.get("lines") if isinstance(hunk, dict) else None
        if not isinstance(lines, list):
            continue
        usable = True
        added.extend(
            line[1:] for line in lines if isinstance(line, str) and line.startswith("+")
        )
    return added if usable else None


def _wrote_a_claim_line(hook_input: Mapping[str, object]) -> str | None:
    """How the payload shows that the edit itself wrote a ``Claimed:`` line, or ``None``.

    Args:
        hook_input: The parsed PostToolUse payload of a Write or an Edit.

    Returns:
        ``"patch"`` when a line the patch adds starts with ``Claimed:``; ``"text"`` when the
        payload carries no usable patch and the text the call supplied has such a line; ``None``
        when the edit wrote none, so an edit elsewhere in a ticket another session holds never
        draws the notice.
    """
    response = hook_input.get("tool_response")
    added = _added_lines(response.get("structuredPatch") if isinstance(response, dict) else None)
    if added is not None:
        return "patch" if any(line.startswith("Claimed:") for line in added) else None
    tool_input = hook_input.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    for key in ("new_string", "content"):
        text = tool_input.get(key)
        if isinstance(text, str) and any(
            line.startswith("Claimed:") for line in text.splitlines()
        ):
            return "text"
    return None


_SEEN = {
    "patch": "seen in the edit's patch",
    "text": "seen in the text the call wrote; the payload carried no patch",
}


def claim_line_notice(
    hook_input: Mapping[str, object],
    ticket_path: str | os.PathLike[str],
    tracker_root: str | os.PathLike[str],
    session_id: str,
) -> Notice | None:
    """The notice for a Write or an Edit that wrote a claim line without the session's id.

    A ticket counts as a session's only when its claim line carries the full id, and a session
    learns that while the line can still be fixed. The notice is conditional in its wording,
    because the line may be another session's claim that this edit only rewrote.

    Args:
        hook_input: The parsed PostToolUse payload.
        ticket_path: The ticket the call wrote.
        tracker_root: The tracker root the ticket belongs to.
        session_id: The payload's session id.

    Returns:
        The two texts when the edit itself wrote a ``Claimed:`` line, the ticket is open or
        claimed, and its claim line names someone and lacks the id; ``None`` otherwise, an
        unreadable ticket included.
    """
    seen = _wrote_a_claim_line(hook_input)
    if seen is None:
        return None
    try:
        header = read_header(ticket_path)
    except OSError:
        return None
    claimed = header.claimed
    if header.status not in _HELD_STATUSES or claimed is None:
        return None
    if not any(character.isalnum() for character in claimed) or session_id in claimed:
        return None
    try:
        shown = Path(ticket_path).resolve().relative_to(Path(tracker_root).resolve()).as_posix()
    except (OSError, RuntimeError, ValueError):
        shown = str(ticket_path)
    return Notice(
        user=(
            f"WARN: {shown}: the Claimed: line this edit wrote does not carry this session's id; "
            f"add {session_id} for the ticket to count as this session's ({_SEEN[seen]})"
        ),
        model=(
            f"`{shown}`: the `Claimed:` line this edit wrote does not carry this session's id. "
            "A ticket counts as held by this session only when that line carries the full id "
            f"`{session_id}`. If this session is claiming the ticket, add the id to that line."
        ),
    )
