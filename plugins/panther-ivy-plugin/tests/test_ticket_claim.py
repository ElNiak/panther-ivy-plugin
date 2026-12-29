"""``lib/ticket_claim.py``: the tickets a session holds, read from a ``.scratch/`` tracker.

The rule every caller shares. A tracker is the nearest directory, from the session's own upward,
that holds ``.scratch/<map>/map.md``. A ticket is ``.scratch/<map>/issues/<digits>-<slug>.md``, and
it is this session's when the first word of its ``Status:`` line is ``open`` or ``claimed`` and its
``Claimed:`` line carries the session's full id. The held tickets are cached as the ``claim``
Session section, which is absent when the session holds none.

The reader runs behind a default-off plugin option, so most cases pass the environment in.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from tests._statusline_files import door, session_file

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

# ``tc`` keeps calling the ``lib.statusline_cache`` it was imported with. If another test
# file dropped that package for good, an import inside a test would get a new copy that
# ``tc`` never calls. So that package is imported here, beside ``tc``.
import lib.statusline_cache as sc  # noqa: E402
import lib.ticket_claim as tc  # noqa: E402

SID = "0f3c1d2e-4b5a-4c6d-8e7f-901234567890"
PEER = "11111111-2222-3333-4444-555555555555"
ON = {"PANTHER_IVY_TICKET_CLAIM": "1"}
OFF: dict[str, str] = {}

OFF_CLAUSE = "claim not read (the plugin option enable_ticket_claim is off)"


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A Workspace root, so the session file has a cache directory to live in."""
    root = tmp_path / "panther_ivy"
    (root / "protocol-testing").mkdir(parents=True)
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(root))
    return root


@pytest.fixture
def tracker(tmp_path: Path) -> Path:
    """A checkout root holding an empty ``.scratch/``."""
    root = tmp_path / "checkout"
    (root / ".scratch").mkdir(parents=True)
    return root.resolve()


def _ticket(
    root: Path,
    where: str,
    name: str,
    *,
    status: str = "open",
    claimed: str | None = "—",
    extra: str = "",
    body: str = "## Question\n\nNothing.\n",
    with_map: bool = True,
) -> Path:
    """Write one ticket under ``<root>/.scratch/<where>/issues/`` and return its path."""
    issues = root / ".scratch" / where / "issues"
    issues.mkdir(parents=True, exist_ok=True)
    if with_map:
        (root / ".scratch" / where / "map.md").write_text("# A map\n")
    lines = [f"# {name}", "", "Type: task", f"Status: {status}"]
    if claimed is not None:
        lines.append(f"Claimed: {claimed}")
    lines.append("Blocked by: —")
    path = issues / name
    path.write_text("\n".join(lines) + "\n" + extra + "\n" + body)
    return path


def _mine(note: str = "") -> str:
    return f"ElNiak (session some-name [0a1b2c], full id `{SID}`{note})"


def _claim(ws: Path, sid: str = SID) -> dict | None:
    path = session_file(ws, sid)
    if not path.exists():
        return None
    return json.loads(path.read_text()).get("claim")


def _entry(where: str, ticket_id: str, source: str = "wayfinder") -> dict:
    return {"source": source, "where": where, "id": ticket_id}


class TestTheTrackerRoot:
    def test_the_directory_that_holds_a_map_is_the_root(self, tracker: Path):
        _ticket(tracker, "a-map", "01-x.md")

        assert tc.find_tracker_root(tracker) == tracker

    def test_it_is_found_from_a_directory_below(self, tracker: Path):
        _ticket(tracker, "a-map", "01-x.md")
        below = tracker / "panther" / "plugins" / "deep"
        below.mkdir(parents=True)

        assert tc.find_tracker_root(str(below)) == tracker

    def test_the_nearest_tracker_wins(self, tracker: Path):
        _ticket(tracker, "outer-map", "01-x.md")
        inner = tracker / "worktrees" / "one"
        _ticket(inner, "inner-map", "01-x.md")

        assert tc.find_tracker_root(inner / "src") == inner

    def test_a_scratch_directory_with_no_map_is_passed_over(self, tracker: Path):
        _ticket(tracker, "a-map", "01-x.md")
        inner = tracker / "tests" / "statusline"
        (inner / ".scratch" / "render-output").mkdir(parents=True)
        (inner / ".scratch" / "render-output" / "notes.md").write_text("not a map\n")

        assert tc.find_tracker_root(inner) == tracker

    def test_a_map_file_directly_under_scratch_is_not_a_map_directory(self, tracker: Path):
        (tracker / ".scratch" / "map.md").write_text("# stray\n")

        found = tc.find_tracker_root(tracker)

        assert found != tracker

    def test_no_tracker_at_or_below_the_start_finds_none_there(self, tmp_path: Path):
        """What lies above ``tmp_path`` is the machine's, so only the tree made here is asserted."""
        start = tmp_path / "plain" / "dir"
        start.mkdir(parents=True)

        found = tc.find_tracker_root(start)

        assert found is None or not found.is_relative_to(tmp_path.resolve())


class TestWhichPathsAreTickets:
    @pytest.mark.parametrize("name, ticket_id", [("12-land-x.md", "12"), ("04-y.md", "04"), ("100-z.md", "100")])
    def test_a_ticket_file_names_its_map_and_its_number_as_written(
        self, tracker: Path, name: str, ticket_id: str
    ):
        path = _ticket(tracker, "bar-map", name)

        assert tc.ticket_of(path, tracker) == tc.Ticket("bar-map", ticket_id)

    def test_the_two_paths_are_compared_resolved(self, tracker: Path):
        path = _ticket(tracker, "a-map", "01-x.md")
        roundabout = tracker / ".scratch" / "a-map" / ".." / "a-map" / "issues" / "01-x.md"

        assert tc.ticket_of(str(roundabout), tracker) == tc.ticket_of(path, tracker)

    def test_other_files_of_a_tracker_are_not_tickets(self, tracker: Path):
        _ticket(tracker, "a-map", "01-x.md")
        scratch = tracker / ".scratch" / "a-map"
        (scratch / "research").mkdir()
        (scratch / "research" / "02-notes.md").write_text("x\n")
        (scratch / "issues" / "deeper").mkdir()
        (scratch / "issues" / "deeper" / "03-x.md").write_text("x\n")
        (scratch / "issues" / "notes.md").write_text("x\n")
        (scratch / "issues" / "04-x.txt").write_text("x\n")
        (scratch / "issues" / "05-archive.md").mkdir()
        (scratch / "issues" / "05-archive.md" / "06-x.md").write_text("x\n")

        assert tc.ticket_of(scratch / "issues" / "05-archive.md" / "06-x.md", tracker) is None
        assert tc.ticket_of(scratch / "map.md", tracker) is None
        assert tc.ticket_of(scratch / "research" / "02-notes.md", tracker) is None
        assert tc.ticket_of(scratch / "issues" / "deeper" / "03-x.md", tracker) is None
        assert tc.ticket_of(scratch / "issues" / "notes.md", tracker) is None
        assert tc.ticket_of(scratch / "issues" / "04-x.txt", tracker) is None

    def test_a_file_under_a_directory_with_no_map_is_not_a_ticket(self, tracker: Path):
        path = _ticket(tracker, "no-map", "01-x.md", with_map=False)

        assert tc.ticket_of(path, tracker) is None

    def test_a_file_outside_the_tracker_is_not_a_ticket(self, tracker: Path, tmp_path: Path):
        _ticket(tracker, "a-map", "01-x.md")
        other = _ticket(tmp_path / "elsewhere", "a-map", "01-x.md")

        assert tc.ticket_of(other, tracker) is None

    @pytest.mark.parametrize(
        "path, expected",
        [
            ("/w/.scratch/a-map/issues/01-x.md", True),
            ("/w/.scratch/a-map/map.md", False),
            ("/w/protocol-testing/bgp/issues/01-x.md", False),
            ("/w/.scratch/a-map/issues/01-x.ivy", False),
            ("", False),
        ],
    )
    def test_the_cheap_test_reads_the_path_text_alone(self, path: str, expected: bool):
        assert tc.looks_like_a_ticket_path(path) is expected


class TestTheJoin:
    @pytest.mark.parametrize("status", ["open", "claimed", "open — waits on nothing", "claimed;"])
    def test_an_open_or_claimed_ticket_whose_claim_line_has_the_full_id_is_held(
        self, tracker: Path, status: str
    ):
        _ticket(tracker, "a-map", "07-x.md", status=status, claimed=_mine())

        scan = tc.held_tickets(tracker, SID)

        assert scan.failed is None
        assert scan.tickets == (tc.Ticket("a-map", "07"),)

    @pytest.mark.parametrize(
        "status", ["resolved 2026-01-01 — see below", "**resolved**", "closed", "landed", "LANDED"]
    )
    def test_a_ticket_in_any_other_state_is_not_held(self, tracker: Path, status: str):
        _ticket(tracker, "a-map", "07-x.md", status=status, claimed=_mine())

        assert tc.held_tickets(tracker, SID).tickets == ()

    @pytest.mark.parametrize(
        "claimed",
        [
            "—",
            "",
            f"some-name [0a1b2c] (session {SID[:8]})",
            "some-name [0a1b2c]",
            "some-name",
            f"ElNiak (full id `{PEER}`)",
        ],
        ids=["dash", "empty", "eight-characters", "ref", "name", "a-peer"],
    )
    def test_nothing_shorter_than_the_full_id_matches(self, tracker: Path, claimed: str):
        _ticket(tracker, "a-map", "07-x.md", status="claimed", claimed=claimed)

        assert tc.held_tickets(tracker, SID).tickets == ()

    def test_the_id_on_a_wrapped_line_of_the_claim_does_not_match(self, tracker: Path):
        _ticket(
            tracker, "a-map", "07-x.md", status="claimed", claimed="some-name",
            extra=f"  (session {SID})",
        )

        assert tc.held_tickets(tracker, SID).tickets == ()

    def test_the_id_on_another_header_line_does_not_match(self, tracker: Path):
        _ticket(
            tracker, "a-map", "07-x.md", status="open", claimed=None,
            extra=f"Assignee: ElNiak (session {SID})",
        )

        assert tc.held_tickets(tracker, SID).tickets == ()

    def test_a_claim_line_below_the_first_heading_is_not_the_headers(self, tracker: Path):
        """The header has no claim line of its own, so only the body's could match."""
        _ticket(
            tracker, "a-map", "07-x.md", status="open", claimed=None,
            body=f"## Comment\n\nClaimed: {_mine()}\n",
        )

        assert tc.held_tickets(tracker, SID).tickets == ()

    def test_a_status_line_below_the_first_heading_is_not_the_headers(self, tracker: Path):
        path = _ticket(tracker, "a-map", "07-x.md", claimed=_mine())
        text = path.read_text().replace("Status: open\n", "")
        path.write_text(text + "\nStatus: open\n")

        header = tc.read_header(path)
        assert (header.status, header.claimed) == ("", _mine())
        assert tc.held_tickets(tracker, SID).tickets == ()

    def test_the_held_tickets_are_ordered_by_map_then_by_number(self, tracker: Path):
        """``100`` sorts before ``20`` as text and after it as a number."""
        for where, name in [
            ("b-map", "100-x.md"),
            ("b-map", "20-x.md"),
            ("b-map", "04-x.md"),
            ("a-map", "7-x.md"),
        ]:
            _ticket(tracker, where, name, status="claimed", claimed=_mine())
        _ticket(tracker, "a-map", "08-peer.md", status="claimed", claimed=f"x (`{PEER}`)")

        scan = tc.held_tickets(tracker, SID)

        assert scan.tickets == (
            tc.Ticket("a-map", "7"),
            tc.Ticket("b-map", "04"),
            tc.Ticket("b-map", "20"),
            tc.Ticket("b-map", "100"),
        )
        assert scan.read == 5

    def test_only_ticket_files_of_directories_with_a_map_are_read(self, tracker: Path):
        _ticket(tracker, "no-map", "01-x.md", claimed=_mine(), with_map=False)
        _ticket(tracker, "a-map", "02-x.md", claimed=_mine())
        (tracker / ".scratch" / "a-map" / "issues" / "notes.md").write_text(f"Status: open\nClaimed: {SID}\n")
        (tracker / ".scratch" / "empty-map").mkdir()
        (tracker / ".scratch" / "empty-map" / "map.md").write_text("# no issues yet\n")

        scan = tc.held_tickets(tracker, SID)

        assert scan.tickets == (tc.Ticket("a-map", "02"),)
        assert scan.read == 1
        assert scan.failed is None

    def test_a_header_that_cannot_be_opened_ends_the_scan_with_no_result(self, tracker: Path):
        _ticket(tracker, "a-map", "01-x.md", claimed=_mine())
        (tracker / ".scratch" / "a-map" / "issues" / "02-broken.md").mkdir()

        scan = tc.held_tickets(tracker, SID)

        assert scan.tickets == ()
        assert scan.failed == ".scratch/a-map/issues/02-broken.md could not be opened"

    def test_a_scan_past_its_deadline_ends_with_no_result(self, tracker: Path):
        for number in range(1, 6):
            _ticket(tracker, "a-map", f"0{number}-x.md", claimed=_mine())
        ticks = iter([0.0, 0.5, 1.0, 9.0, 9.5, 10.0, 10.5])

        scan = tc.held_tickets(tracker, SID, clock=lambda: next(ticks))

        assert scan.tickets == ()
        assert scan.failed == "the scan of 2 ticket headers passed 2 s"


class TestTheOption:
    def test_it_is_off_by_default(self):
        assert tc.claim_enabled({}) is False

    @pytest.mark.parametrize(
        "name", ["PANTHER_IVY_TICKET_CLAIM", "CLAUDE_PLUGIN_OPTION_ENABLE_TICKET_CLAIM"]
    )
    def test_either_name_turns_it_on(self, name: str):
        assert tc.claim_enabled({name: "true"}) is True

    def test_an_off_spelling_from_one_name_does_not_undo_an_on_from_the_other(self):
        environ = {"PANTHER_IVY_TICKET_CLAIM": "0", "CLAUDE_PLUGIN_OPTION_ENABLE_TICKET_CLAIM": "1"}

        assert tc.claim_enabled(environ) is True


class TestRefresh:
    """Every row of what a refresh does, and the clause it hands the hook's line."""

    def test_off_with_nothing_recorded_reads_and_writes_nothing(self, ws: Path, tracker: Path):
        _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=_mine())

        refresh = tc.refresh_claim(SID, str(tracker), OFF)

        assert refresh == tc.ClaimRefresh(OFF_CLAUSE, False)
        assert not session_file(ws, SID).exists()

    def test_off_removes_a_value_left_from_when_it_was_on(self, ws: Path, tracker: Path):
        _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=_mine())
        assert tc.refresh_claim(SID, str(tracker), ON).spoke
        path = session_file(ws, SID)

        refresh = tc.refresh_claim(SID, str(tracker), OFF)

        assert refresh.clause == (
            f"claim: <none> (was: a-map/01) removed from {path} "
            "(the plugin option enable_ticket_claim is off)"
        )
        assert refresh.spoke is True
        assert _claim(ws) is None

    def test_on_with_no_tracker_records_nothing_and_says_where_it_looked(
        self, ws: Path, tracker: Path, monkeypatch: pytest.MonkeyPatch
    ):
        _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=_mine())
        assert tc.refresh_claim(SID, str(tracker), ON).spoke
        monkeypatch.setattr(tc, "find_tracker_root", lambda start: None)

        refresh = tc.refresh_claim(SID, "/somewhere/else", ON)

        assert refresh == tc.ClaimRefresh(
            "claim not read (no .scratch/<map>/map.md above /somewhere/else); nothing recorded",
            False,
        )
        assert _claim(ws) == {"tickets": [_entry("a-map", "01")]}

    def test_a_header_that_cannot_be_opened_records_nothing_and_names_the_file(
        self, ws: Path, tracker: Path
    ):
        _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=_mine())
        assert tc.refresh_claim(SID, str(tracker), ON).spoke
        (tracker / ".scratch" / "a-map" / "issues" / "02-broken.md").mkdir()

        refresh = tc.refresh_claim(SID, str(tracker), ON)

        assert refresh == tc.ClaimRefresh(
            "claim not read (.scratch/a-map/issues/02-broken.md could not be opened); "
            "nothing recorded",
            False,
        )
        assert _claim(ws) == {"tickets": [_entry("a-map", "01")]}

    def test_a_scan_past_its_deadline_records_nothing(
        self, ws: Path, tracker: Path, monkeypatch: pytest.MonkeyPatch
    ):
        _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=_mine())
        monkeypatch.setattr(tc, "SCAN_BUDGET_S", -1.0)

        refresh = tc.refresh_claim(SID, str(tracker), ON)

        assert refresh == tc.ClaimRefresh(
            "claim not read (the scan of 0 ticket headers passed -1 s); nothing recorded", False
        )
        assert _claim(ws) is None

    def test_a_held_ticket_is_recorded_as_one_entry_that_names_its_source(
        self, ws: Path, tracker: Path
    ):
        _ticket(tracker, "bar-map", "12-land-x.md", status="claimed", claimed=_mine())
        path = session_file(ws, SID)

        refresh = tc.refresh_claim(SID, str(tracker / "panther"), ON)

        assert refresh == tc.ClaimRefresh(
            f"claim: bar-map/12 (was: <none>) recorded to {path}", True
        )
        assert _claim(ws) == {"tickets": [_entry("bar-map", "12")]}

    def test_an_unchanged_value_is_not_written_again(self, ws: Path, tracker: Path):
        _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=_mine())
        assert tc.refresh_claim(SID, str(tracker), ON).spoke
        path = session_file(ws, SID)
        before = path.read_bytes()

        refresh = tc.refresh_claim(SID, str(tracker), ON)

        assert refresh == tc.ClaimRefresh(
            f"claim unchanged (a-map/01); nothing written to {path}", False
        )
        assert path.read_bytes() == before

    def test_several_held_tickets_are_all_kept_and_the_clause_counts_the_rest(
        self, ws: Path, tracker: Path
    ):
        _ticket(tracker, "a-map", "04-x.md", status="claimed", claimed=_mine())
        _ticket(tracker, "b-map", "02-x.md", status="open", claimed=_mine())
        _ticket(tracker, "b-map", "11-x.md", status="claimed", claimed=_mine())
        path = session_file(ws, SID)

        refresh = tc.refresh_claim(SID, str(tracker), ON)

        assert refresh.clause == f"claim: a-map/04 +2 (was: <none>) recorded to {path}"
        assert _claim(ws) == {
            "tickets": [_entry("a-map", "04"), _entry("b-map", "02"), _entry("b-map", "11")]
        }

    def test_a_ticket_that_closes_leaves_the_value(self, ws: Path, tracker: Path):
        _ticket(tracker, "a-map", "04-x.md", status="claimed", claimed=_mine())
        _ticket(tracker, "b-map", "02-x.md", status="claimed", claimed=_mine())
        assert tc.refresh_claim(SID, str(tracker), ON).spoke
        _ticket(tracker, "a-map", "04-x.md", status="resolved", claimed=_mine())
        path = session_file(ws, SID)

        refresh = tc.refresh_claim(SID, str(tracker), ON)

        assert refresh == tc.ClaimRefresh(
            f"claim: b-map/02 (was: a-map/04 +1) recorded to {path}", True
        )
        assert _claim(ws) == {"tickets": [_entry("b-map", "02")]}

    def test_holding_nothing_any_more_removes_the_section(self, ws: Path, tracker: Path):
        _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=_mine())
        assert tc.refresh_claim(SID, str(tracker), ON).spoke
        _ticket(tracker, "a-map", "01-x.md", status="resolved", claimed=_mine())
        path = session_file(ws, SID)

        refresh = tc.refresh_claim(SID, str(tracker), ON)

        assert refresh == tc.ClaimRefresh(
            f"claim: <none> (was: a-map/01) removed from {path}", True
        )
        assert _claim(ws) is None
        assert "claim" not in json.loads(path.read_text())

    def test_holding_nothing_with_nothing_recorded_writes_nothing(self, ws: Path, tracker: Path):
        _ticket(tracker, "a-map", "01-x.md")

        refresh = tc.refresh_claim(SID, str(tracker), ON)

        assert refresh == tc.ClaimRefresh("claim unchanged (<none>)", False)
        assert not session_file(ws, SID).exists()

    def test_an_entry_of_another_source_is_left_where_it_is(self, ws: Path, tracker: Path):
        theirs = _entry("bgp", "t-12", source="record")
        assert door(ws, SID).write({"claim": {"tickets": [theirs]}}).written
        _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=_mine())

        held = tc.refresh_claim(SID, str(tracker), ON)
        assert _claim(ws) == {"tickets": [_entry("a-map", "01"), theirs]}
        assert held.clause.startswith("claim: a-map/01 +1 (was: bgp/t-12) recorded to ")

        _ticket(tracker, "a-map", "01-x.md", status="resolved", claimed=_mine())
        released = tc.refresh_claim(SID, str(tracker), ON)
        assert _claim(ws) == {"tickets": [theirs]}
        assert released.clause.startswith("claim: bgp/t-12 (was: a-map/01 +1) recorded to ")

        off = tc.refresh_claim(SID, str(tracker), OFF)
        assert _claim(ws) == {"tickets": [theirs]}
        assert off == tc.ClaimRefresh(OFF_CLAUSE, False)

    def test_a_peers_claim_is_not_this_sessions(self, ws: Path, tracker: Path):
        _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=_mine())
        assert tc.refresh_claim(SID, str(tracker), ON).spoke

        refresh = tc.refresh_claim(PEER, str(tracker), ON)

        assert refresh == tc.ClaimRefresh("claim unchanged (<none>)", False)
        assert _claim(ws, PEER) is None
        assert _claim(ws) == {"tickets": [_entry("a-map", "01")]}

    def test_a_failed_write_is_said_and_not_raised(
        self, ws: Path, tracker: Path, monkeypatch: pytest.MonkeyPatch
    ):
        _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=_mine())

        def _refuse(src, dst):
            raise OSError("disk full")

        monkeypatch.setattr(os, "replace", _refuse)

        refresh = tc.refresh_claim(SID, str(tracker), ON)

        assert refresh == tc.ClaimRefresh(
            "claim: a-map/01 not recorded (write failed: OSError)", True
        )

    def test_a_failed_removal_is_said_and_not_raised(
        self, ws: Path, tracker: Path, monkeypatch: pytest.MonkeyPatch
    ):
        _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=_mine())
        assert tc.refresh_claim(SID, str(tracker), ON).spoke

        def _refuse(src, dst):
            raise OSError("disk full")

        monkeypatch.setattr(os, "replace", _refuse)

        refresh = tc.refresh_claim(SID, str(tracker), OFF)

        assert refresh == tc.ClaimRefresh(
            "claim: <none> not recorded (write failed: OSError)", True
        )
        assert _claim(ws) == {"tickets": [_entry("a-map", "01")]}

    def test_with_no_workspace_root_nothing_is_recorded(
        self, tmp_path: Path, tracker: Path, monkeypatch: pytest.MonkeyPatch
    ):
        bare = tmp_path / "bare"
        bare.mkdir()
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(bare))
        monkeypatch.chdir(bare)
        _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=_mine())

        refresh = tc.refresh_claim(SID, str(tracker), ON)

        assert refresh == tc.ClaimRefresh("claim: a-map/01 not recorded (no workspace root)", True)

    @pytest.mark.parametrize("environ", [ON, OFF], ids=["on", "off"])
    def test_every_write_result_is_read(self, ws: Path, tracker: Path, environ: dict):
        """The line is composed from the library's outcome, so no result is left unread."""
        # ``conftest.py`` clears the copy in ``sys.modules``, which need not be this.
        sc.forget_write_results()
        path = _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=_mine())

        tc.refresh_claim(SID, str(tracker), ON)
        tc.refresh_claim(SID, str(tracker), ON)
        tc.refresh_claim(SID, str(tracker), environ)
        path.write_text(path.read_text().replace("Status: claimed", "Status: resolved"))
        tc.refresh_claim(SID, str(tracker), environ)

        assert sc.take_unread_writes() == []


def _payload(
    path: Path,
    *,
    tool: str = "Edit",
    added: list[str] | None = None,
    patch: object = "absent",
    new_string: str | None = None,
    content: str | None = None,
) -> dict:
    """A PostToolUse payload of an Edit or a Write of ``path``."""
    tool_input: dict = {"file_path": str(path)}
    if new_string is not None:
        tool_input["new_string"] = new_string
    if content is not None:
        tool_input["content"] = content
    payload: dict = {"hook_event_name": "PostToolUse", "tool_name": tool, "tool_input": tool_input}
    if added is not None:
        patch = [{"oldStart": 3, "oldLines": 2, "newStart": 3, "newLines": 2, "lines": [" Type: task", *added]}]
    if patch != "absent":
        payload["tool_response"] = {"filePath": str(path), "structuredPatch": patch}
    return payload


class TestTheNotice:
    """The notice fires when the edit itself wrote a claim line that lacks the session's id."""

    def test_a_patch_that_adds_a_claim_line_without_the_id_draws_it(self, tracker: Path):
        path = _ticket(tracker, "a-map", "07-x.md", status="claimed", claimed="some-name [0a1b2c]")
        payload = _payload(path, added=["-Claimed: —", "+Claimed: some-name [0a1b2c]"])

        notice = tc.claim_line_notice(payload, path, tracker, SID)

        assert notice is not None
        assert notice.user == (
            "WARN: .scratch/a-map/issues/07-x.md: the Claimed: line this edit wrote does not "
            f"carry this session's id; add {SID} for the ticket to count as this session's "
            "(seen in the edit's patch)"
        )
        assert notice.model == (
            "`.scratch/a-map/issues/07-x.md`: the `Claimed:` line this edit wrote does not carry "
            "this session's id. A ticket counts as held by this session only when that line "
            f"carries the full id `{SID}`. If this session is claiming the ticket, add the id to "
            "that line."
        )

    def test_a_patch_elsewhere_in_a_ticket_a_peer_holds_draws_nothing(self, tracker: Path):
        path = _ticket(tracker, "a-map", "07-x.md", status="claimed", claimed=f"x (`{PEER}`)")
        payload = _payload(
            path, added=["+A comment appended below."], new_string=f"Claimed: x (`{PEER}`)"
        )

        assert tc.claim_line_notice(payload, path, tracker, SID) is None

    def test_a_claim_line_that_carries_the_id_draws_nothing(self, tracker: Path):
        path = _ticket(tracker, "a-map", "07-x.md", status="claimed", claimed=_mine())
        payload = _payload(path, added=[f"+Claimed: {_mine()}"])

        assert tc.claim_line_notice(payload, path, tracker, SID) is None

    @pytest.mark.parametrize("claimed", ["—", "", "-"])
    def test_a_line_that_claims_nothing_draws_nothing(self, tracker: Path, claimed: str):
        path = _ticket(tracker, "a-map", "07-x.md", status="open", claimed=claimed)
        payload = _payload(path, added=[f"+Claimed: {claimed}"])

        assert tc.claim_line_notice(payload, path, tracker, SID) is None

    def test_a_ticket_that_is_neither_open_nor_claimed_draws_nothing(self, tracker: Path):
        path = _ticket(tracker, "a-map", "07-x.md", status="resolved", claimed="some-name")
        payload = _payload(path, added=["+Claimed: some-name"])

        assert tc.claim_line_notice(payload, path, tracker, SID) is None

    @pytest.mark.parametrize("patch", [[], "absent", None, "not a list", [{"lines": "x"}], [7]])
    def test_without_a_usable_patch_the_text_the_call_supplied_decides(
        self, tracker: Path, patch: object
    ):
        path = _ticket(tracker, "a-map", "07-x.md", status="claimed", claimed="some-name")
        payload = _payload(path, patch=patch, new_string="Status: claimed\nClaimed: some-name")

        notice = tc.claim_line_notice(payload, path, tracker, SID)

        assert notice is not None
        assert notice.user.endswith(
            "(seen in the text the call wrote; the payload carried no patch)"
        )

    def test_a_write_of_a_whole_ticket_is_read_from_its_content(self, tracker: Path):
        path = _ticket(tracker, "a-map", "07-x.md", status="open", claimed="some-name")
        payload = _payload(path, tool="Write", content=path.read_text())

        notice = tc.claim_line_notice(payload, path, tracker, SID)

        assert notice is not None
        assert notice.user.endswith(
            "(seen in the text the call wrote; the payload carried no patch)"
        )

    def test_text_that_writes_no_claim_line_draws_nothing(self, tracker: Path):
        path = _ticket(tracker, "a-map", "07-x.md", status="claimed", claimed="some-name")
        payload = _payload(path, new_string="A sentence that mentions Claimed: in passing.")

        assert tc.claim_line_notice(payload, path, tracker, SID) is None

    def test_a_ticket_that_cannot_be_read_draws_nothing(self, tracker: Path):
        _ticket(tracker, "a-map", "01-x.md")
        path = tracker / ".scratch" / "a-map" / "issues" / "07-gone.md"
        payload = _payload(path, added=["+Claimed: some-name"])

        assert tc.claim_line_notice(payload, path, tracker, SID) is None


class TestThePayloadsDirectory:
    def test_the_payloads_cwd_is_where_the_walk_starts(self):
        assert tc.payload_cwd({"cwd": "/a/checkout"}) == "/a/checkout"

    @pytest.mark.parametrize("payload", [{}, {"cwd": ""}, {"cwd": None}, {"cwd": 7}])
    def test_a_payload_with_no_cwd_falls_back_to_the_process_directory(
        self, payload: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.chdir(tmp_path)

        assert Path(tc.payload_cwd(payload)).resolve() == tmp_path.resolve()


class TestRecordTickets:
    """The stamping hook's entries: one record ticket added or removed, the other source kept."""

    TID = "t-0123456789ab"

    def _entry(self, tid: str = TID, home: str = "bgp") -> dict:
        return {"source": "record", "where": home, "id": tid}

    def test_a_claim_adds_the_ticket(self, ws: Path):
        refresh = tc.record_claim_change(SID, "bgp", self.TID, held=True)

        path = session_file(ws, SID)
        assert refresh == tc.ClaimRefresh(
            f"claim: bgp/{self.TID} (was: <none>) recorded to {path}", True
        )
        assert _claim(ws) == {"tickets": [self._entry()]}

    def test_a_release_removes_it_and_the_section_goes_with_the_last(self, ws: Path):
        tc.record_claim_change(SID, "bgp", self.TID, held=True)

        refresh = tc.record_claim_change(SID, "bgp", self.TID, held=False)

        assert refresh.spoke and refresh.clause.startswith(f"claim: <none> (was: bgp/{self.TID})")
        assert _claim(ws) is None

    def test_a_second_ticket_is_kept_beside_the_first(self, ws: Path):
        other = "t-ba9876543210"
        tc.record_claim_change(SID, "bgp", self.TID, held=True)
        tc.record_claim_change(SID, "plugin", other, held=True)
        assert _claim(ws) == {"tickets": [self._entry(), self._entry(other, "plugin")]}

        tc.record_claim_change(SID, "bgp", self.TID, held=False)
        assert _claim(ws) == {"tickets": [self._entry(other, "plugin")]}

    def test_a_tracker_entry_is_kept_and_the_tracker_keeps_a_record_entry(
        self, ws: Path, tracker: Path
    ):
        _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=_mine())
        tc.refresh_claim(SID, str(tracker), ON)
        tc.record_claim_change(SID, "bgp", self.TID, held=True)
        wayfinder = {"source": "wayfinder", "where": "a-map", "id": "01"}
        assert _claim(ws) == {"tickets": [self._entry(), wayfinder]}

        tc.refresh_claim(SID, str(tracker), ON)
        assert _claim(ws) == {"tickets": [wayfinder, self._entry()]}

    def test_the_option_off_never_removes_a_record_entry(self, ws: Path, tracker: Path):
        tc.record_claim_change(SID, "bgp", self.TID, held=True)

        refresh = tc.refresh_claim(SID, str(tracker), OFF)

        assert refresh == tc.ClaimRefresh(OFF_CLAUSE, False)
        assert _claim(ws) == {"tickets": [self._entry()]}

    def test_a_claim_is_written_with_the_option_off(self, ws: Path, monkeypatch):
        monkeypatch.delenv("PANTHER_IVY_TICKET_CLAIM", raising=False)
        assert tc.record_claim_change(SID, "bgp", self.TID, held=True).spoke
        assert _claim(ws) == {"tickets": [self._entry()]}

    def test_another_sessions_file_is_written_by_its_id(self, ws: Path):
        tc.record_claim_change(PEER, "bgp", self.TID, held=True)
        tc.record_claim_change(PEER, "bgp", self.TID, held=False)
        assert _claim(ws, PEER) is None
        assert _claim(ws) is None

    def test_an_unchanged_value_is_not_written(self, ws: Path):
        tc.record_claim_change(SID, "bgp", self.TID, held=True)
        refresh = tc.record_claim_change(SID, "bgp", self.TID, held=True)
        assert refresh.spoke is False and refresh.clause.startswith("claim unchanged")

    def test_with_no_workspace_root_nothing_is_recorded(self, monkeypatch, tmp_path: Path):
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path / "nowhere"))
        refresh = tc.record_claim_change(SID, "bgp", self.TID, held=True)
        assert refresh.spoke is True and "not recorded" in refresh.clause


# --- The hand-run maps under `/ivy status` --------------------------------------------------------
#
# One row per map that has open tickets: how many are open, how many are on its frontier, and which
# this session holds. A ticket is open unless its ``Status:`` starts with ``resolved`` or ``closed``,
# so a ``landed`` ticket is open too. It is on the frontier when its ``Status:`` is exactly ``open``, its
# ``Claimed:`` names nobody, and every ticket blocking it is resolved or closed. The blockers are the
# tickets its ``Blocked by:`` line links to, in this map or another, and the bare numbers outside its
# links and parentheses, which name tickets of the same map. A blocker that is claimed, or that cannot
# be read, holds the ticket off the frontier.


def _raw(
    root: Path,
    where: str,
    number: str,
    *,
    status: str = "open",
    claimed: str | None = "—",
    blocked: str | None = "—",
) -> Path:
    """Write one ticket whose header lines are given as written, and return its path."""
    issues = root / ".scratch" / where / "issues"
    issues.mkdir(parents=True, exist_ok=True)
    (root / ".scratch" / where / "map.md").write_text("# A map\n")
    lines = [f"# {number}", "", "Type: task", f"Status: {status}"]
    if claimed is not None:
        lines.append(f"Claimed: {claimed}")
    if blocked is not None:
        lines.append(f"Blocked by: {blocked}")
    path = issues / f"{number}-x.md"
    path.write_text("\n".join(lines) + "\n\n## Question\n\nNothing.\n")
    return path


def _counts(root: Path) -> tuple:
    scan = tc.scan_tracker(root)
    assert scan.failed is None, scan.failed
    return tc.map_counts(scan, SID)


def _row(root: Path, where: str = "a-map"):
    rows = [count for count in _counts(root) if count.where == where]
    assert len(rows) == 1, _counts(root)
    return rows[0]


def _link(number: str, where: str | None = None) -> str:
    target = f"{number}-x.md" if where is None else f"../../{where}/issues/{number}-x.md"
    return f"[{number} — a title]({target})"


class TestTheFrontier:
    @pytest.mark.parametrize(
        "blocked",
        ["—", "— (ON THE FRONTIER)", "", None, "-"],
        ids=["dash", "dash-and-note", "empty", "no-line", "hyphen"],
    )
    def test_an_open_unclaimed_ticket_with_no_blocker_is_on_it(self, tracker: Path, blocked):
        _raw(tracker, "a-map", "01", blocked=blocked)

        assert _row(tracker) == tc.MapCount("a-map", 1, 1, ())

    @pytest.mark.parametrize(
        ("blocker_status", "on_frontier"),
        [
            ("resolved 2026-10-09", True),
            ("closed", True),
            ("**resolved 2026-10-09", True),
            ("open", False),
            ("claimed", False),
            ("landed, evidence owed", False),
        ],
    )
    def test_a_bare_number_names_a_blocker_of_the_same_map(
        self, tracker: Path, blocker_status: str, on_frontier: bool
    ):
        _raw(tracker, "a-map", "10", status=blocker_status, claimed="someone")
        _raw(tracker, "a-map", "11", blocked="10 (resolved) — ON THE FRONTIER")

        assert _row(tracker).frontier == (1 if on_frontier else 0)

    @pytest.mark.parametrize(("blocker_status", "on_frontier"), [("resolved", True), ("open", False)])
    def test_a_link_names_a_blocker(self, tracker: Path, blocker_status: str, on_frontier: bool):
        _raw(tracker, "a-map", "02", status=blocker_status, claimed="someone")
        _raw(tracker, "a-map", "03", blocked=_link("02"))

        assert _row(tracker).frontier == (1 if on_frontier else 0)

    @pytest.mark.parametrize(("blocker_status", "on_frontier"), [("resolved", True), ("open", False)])
    def test_a_link_into_another_map_names_that_maps_ticket(
        self, tracker: Path, blocker_status: str, on_frontier: bool
    ):
        _raw(tracker, "b-map", "93", status=blocker_status, claimed="someone")
        _raw(tracker, "a-map", "05", blocked=f"{_link('93', 'b-map')}, and nothing else")

        assert _row(tracker).frontier == (1 if on_frontier else 0)

    def test_a_link_to_a_ticket_that_cannot_be_read_holds_it_off(self, tracker: Path):
        _raw(tracker, "a-map", "05", blocked=_link("44"))

        assert _row(tracker).frontier == 0

    def test_every_blocker_must_be_closed(self, tracker: Path):
        _raw(tracker, "a-map", "01", status="resolved")
        _raw(tracker, "a-map", "02", status="claimed", claimed="someone")
        _raw(tracker, "a-map", "03", blocked=f"{_link('01')}, {_link('02')}")

        assert _row(tracker) == tc.MapCount("a-map", 2, 0, ())

    def test_a_number_inside_parentheses_or_a_links_title_names_no_blocker(self, tracker: Path):
        _raw(tracker, "a-map", "02", status="resolved")
        _raw(tracker, "a-map", "03", claimed="someone")
        _raw(tracker, "a-map", "04", blocked="[03 is the title](02-x.md) (03 is open)")

        assert _row(tracker).frontier == 1

    def test_the_numbers_of_a_date_or_a_time_name_no_blocker(self, tracker: Path):
        _raw(tracker, "a-map", "10", claimed="someone")
        _raw(tracker, "a-map", "09", claimed="someone")
        _raw(tracker, "a-map", "14", claimed="someone")
        _raw(tracker, "a-map", "11", blocked="— released 2026-10-09 after the 14:08:16 read")

        assert _row(tracker).frontier == 1

    def test_a_number_that_names_no_ticket_of_the_map_is_no_blocker(self, tracker: Path):
        _raw(tracker, "a-map", "11", blocked="12, 13 (02 resolved) — ON THE FRONTIER")

        assert _row(tracker).frontier == 1

    @pytest.mark.parametrize(
        "claimed",
        ["someone", f"ElNiak (full id `{SID}`)"],
        ids=["a-peer", "this-session"],
    )
    def test_a_claimed_ticket_is_not_on_it(self, tracker: Path, claimed: str):
        _raw(tracker, "a-map", "01", claimed=claimed)

        assert _row(tracker).frontier == 0

    @pytest.mark.parametrize(
        "claimed",
        [None, "", "—", "— (RELEASED 2026-10-09 by the user's ruling)", "-", "none"],
        ids=["no-line", "empty", "dash", "dash-and-note", "hyphen", "none"],
    )
    def test_a_claim_line_that_names_nobody_leaves_it_unclaimed(self, tracker: Path, claimed):
        _raw(tracker, "a-map", "01", claimed=claimed)

        assert _row(tracker).frontier == 1

    def test_only_a_status_of_exactly_open_is_on_it(self, tracker: Path):
        _raw(tracker, "a-map", "01", status="open — its plan-time rulings owed")
        _raw(tracker, "a-map", "02", status="claimed")

        assert _row(tracker) == tc.MapCount("a-map", 2, 0, ())


class TestTheRows:
    @pytest.mark.parametrize("status", ["resolved 2026-10-09", "closed", "**resolved", "**closed"])
    def test_a_resolved_or_closed_ticket_is_not_counted(self, tracker: Path, status: str):
        _raw(tracker, "a-map", "01", status=status)
        _raw(tracker, "a-map", "02")

        assert _row(tracker).open == 1

    @pytest.mark.parametrize(
        "status", ["landed", "**LANDED 2026-10-05**", "landed — see ## Resolution", "claimed"]
    )
    def test_any_other_ticket_counts_as_open_but_only_an_open_one_can_be_on_the_frontier(
        self, tracker: Path, status: str
    ):
        _raw(tracker, "a-map", "01", status=status)
        _raw(tracker, "a-map", "02")

        assert _row(tracker) == tc.MapCount("a-map", 2, 1, ())

    def test_a_landed_ticket_still_holds_the_ticket_it_blocks_off_the_frontier(self, tracker: Path):
        _raw(tracker, "a-map", "26", status="**LANDED 2026-10-05**")
        _raw(tracker, "a-map", "30", blocked="26 (its reading is owed)")

        assert _row(tracker) == tc.MapCount("a-map", 2, 0, ())

    def test_a_map_with_no_open_ticket_has_no_row(self, tracker: Path):
        _raw(tracker, "done-map", "01", status="resolved")
        _raw(tracker, "a-map", "01")

        assert [count.where for count in _counts(tracker)] == ["a-map"]

    def test_the_rows_are_ordered_by_map(self, tracker: Path):
        for where in ("c-map", "a-map", "b-map"):
            _raw(tracker, where, "01")

        assert [count.where for count in _counts(tracker)] == ["a-map", "b-map", "c-map"]

    def test_yours_names_the_tickets_this_session_holds_in_number_order(self, tracker: Path):
        _raw(tracker, "a-map", "100", status="claimed", claimed=_mine())
        _raw(tracker, "a-map", "20", status="claimed", claimed=_mine())
        _raw(tracker, "a-map", "21", status="claimed", claimed=f"x (`{PEER}`)")
        _raw(tracker, "a-map", "22", status="resolved", claimed=_mine())

        assert _row(tracker).yours == ("20", "100")

    def test_a_tracker_with_no_map_directory_has_no_rows(self, tracker: Path):
        assert _counts(tracker) == ()


class TestTheBlock:
    def test_each_row_says_open_frontier_and_yours(self):
        block = tc.maps_block(
            (
                tc.MapCount("first-map", 115, 10, ()),
                tc.MapCount("second-map", 2, 1, ("07",)),
                tc.MapCount("third-map", 26, 0, ("04", "101")),
            )
        )

        assert block == (
            "Hand-run maps (enable_ticket_claim):\n"
            "  first-map · 115 open · frontier 10 · yours: none\n"
            "  second-map · 2 open · frontier 1 · yours: 07\n"
            "  third-map · 26 open · frontier 0 · yours: 04, 101"
        )

    def test_no_row_says_so(self):
        assert tc.maps_block(()) == "Hand-run maps (enable_ticket_claim): none with open tickets"

    def test_the_block_never_uses_status_as_a_word(self):
        block = tc.maps_block((tc.MapCount("a-map", 1, 1, ("01",)),)) + tc.maps_block(())

        assert "status" not in block.lower()


class TestOneScanServesBoth:
    def test_the_held_tickets_of_a_scan_equal_those_of_their_own_scan(self, tracker: Path):
        _raw(tracker, "a-map", "01", status="claimed", claimed=_mine())
        _raw(tracker, "b-map", "02", claimed=_mine())
        _raw(tracker, "b-map", "03", claimed=f"x (`{PEER}`)")

        held = tc.held_in(tc.scan_tracker(tracker), SID)

        assert held == tc.held_tickets(tracker, SID)
        assert held.tickets == (tc.Ticket("a-map", "01"), tc.Ticket("b-map", "02"))

    def test_a_scan_that_did_not_finish_holds_nothing_and_says_why(self, tracker: Path):
        _raw(tracker, "a-map", "01", claimed=_mine())
        (tracker / ".scratch" / "a-map" / "issues" / "02-broken.md").mkdir()

        scan = tc.scan_tracker(tracker)

        assert scan.failed == ".scratch/a-map/issues/02-broken.md could not be opened"
        assert tc.held_in(scan, SID) == tc.Scan((), 1, scan.failed)

    def test_a_scan_past_its_deadline_says_so(self, tracker: Path):
        for number in range(1, 6):
            _raw(tracker, "a-map", f"0{number}")
        ticks = iter([0.0, 0.5, 1.0, 9.0, 9.5, 10.0, 10.5])

        scan = tc.scan_tracker(tracker, clock=lambda: next(ticks))

        assert scan.failed == "the scan of 2 ticket headers passed 2 s"

    def test_a_claim_refreshed_from_a_scan_records_what_it_holds(self, ws: Path, tracker: Path):
        _raw(tracker, "a-map", "01", status="claimed", claimed=_mine())

        refresh = tc.refresh_claim_from(SID, tc.held_in(tc.scan_tracker(tracker), SID))

        assert refresh.spoke
        assert refresh.clause.startswith("claim: a-map/01 (was: <none>) recorded to ")
        assert _claim(ws) == {"tickets": [_entry("a-map", "01")]}

    def test_a_claim_refreshed_from_an_unfinished_scan_records_nothing(
        self, ws: Path, tracker: Path
    ):
        _raw(tracker, "a-map", "01", status="claimed", claimed=_mine())
        (tracker / ".scratch" / "a-map" / "issues" / "02-broken.md").mkdir()

        refresh = tc.refresh_claim_from(SID, tc.held_in(tc.scan_tracker(tracker), SID))

        assert refresh == tc.ClaimRefresh(
            "claim not read (.scratch/a-map/issues/02-broken.md could not be opened); "
            "nothing recorded",
            False,
        )
        assert _claim(ws) is None
