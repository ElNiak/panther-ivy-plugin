"""The session file: this session's own ``mcp`` and ``lsp``, outside the groups.

Statusline Repair map, ticket 19, landing ticket 10's rulings Q9 and Q2/Q7.
``mcp`` and ``lsp`` describe **this session's own** servers (Q1, Q5: seven
per-session MCP servers were live when "one server per workspace" was
believed), so they are **Session sections**, filed in
``statusline-session.json`` in the session's Session folder whatever group is
selected; no partition of the cache holds them. The folder is the
one the session's records are filed in, under the root the caller hands (the
launcher's), and a root with no Workspace root has no file at all.

SessionStart writes twice, provisional then final (Q2/Q7): ``workspace/detect.py``
writes a value marked ``provisional``, and the library's locked write never lets
it replace a value without the marker (plan-time P5: the provisional write is
the marked one, so every later writer replaces it under 17's rule without
carrying anything).

The file carries no root stamp (its folder already lies under one root), and
each write replaces its section whole (ticket 08 Q1, landed by 17).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from tests._statusline_files import door, group_file, session_file

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

import lib.statusline_cache as sc  # noqa: E402
from lib.statusline_cache.shared import NOTHING_TO_CLEAR  # noqa: E402

SESSION = "00893aaf-19fa-41d2-8238-13269b9b3ca0"
PEER = "11111111-2222-3333-4444-555555555555"


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A Workspace root the handle resolves through the env override."""
    root = tmp_path / "panther_ivy"
    (root / "protocol-testing").mkdir(parents=True)
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(root))
    return root


def _session_file(ws: Path, sid: str = SESSION) -> Path:
    return session_file(ws, sid)


def _read(path: Path) -> dict:
    return json.loads(path.read_text())


def _filed_at(root: Path) -> Path | None:
    """The file a write of a Session section names, from a session started in ``root``."""
    return door(root, SESSION).write({"mcp": {"status": "up"}}).path


class TestTheSessionPath:

    def test_the_file_is_in_the_session_folder_under_the_override(self, ws: Path):
        obs = Path(os.environ["IVY_OBSERVABILITY_DIR"])

        assert _filed_at(ws) == (obs / "sessions" / SESSION / "statusline-session.json")

    def test_without_the_override_the_folder_is_under_the_handed_root(
        self, ws: Path, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.delenv("IVY_OBSERVABILITY_DIR")

        assert _filed_at(ws) == (
            ws / ".observability" / "sessions" / SESSION / "statusline-session.json"
        )

    def test_a_protocol_directory_the_launcher_keeps_keeps_its_own_folder(
        self, ws: Path, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.delenv("IVY_OBSERVABILITY_DIR")
        bgp = ws / "protocol-testing" / "bgp"
        bgp.mkdir()
        (bgp / ".ivyworkspace").write_text("{}")

        assert _filed_at(bgp) == (
            bgp / ".observability" / "sessions" / SESSION / "statusline-session.json"
        )

    def test_nothing_is_in_the_cache(self, ws: Path):
        cache_dir = group_file(ws).parent.parent

        assert cache_dir not in _filed_at(ws).parents

    @pytest.mark.parametrize("override", [True, False])
    def test_a_root_with_no_workspace_root_has_no_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, override: bool
    ):
        if not override:
            monkeypatch.delenv("IVY_OBSERVABILITY_DIR")
        bare = tmp_path / "bare"
        bare.mkdir()

        assert _filed_at(bare) is None
        assert not list(bare.iterdir())


class TestTheGroupNameSessionsIsReserved:
    """Plan-time P6: ``sessions/`` sits beside the group partitions."""

    def test_a_selection_of_sessions_is_filed_in_the_default_partition(self, ws: Path):
        outcome = door(ws, group="sessions").write({"workflow": {"name": "build"}})

        assert outcome.path == group_file(ws)


class TestASessionWrite:

    def test_mcp_lands_in_the_session_file_versioned_and_timed(self, ws: Path):
        outcome = door(ws, SESSION).write({"mcp": {"status": "up"}})

        assert outcome.written is True
        assert outcome.reason is None
        assert outcome.path == _session_file(ws)
        body = _read(outcome.path)
        assert body["version"] == 1
        assert "root" not in body
        assert body["mcp"]["status"] == "up"
        assert "last_checked_at" in body["mcp"]

    def test_nothing_lands_in_any_group_partition(self, ws: Path):
        door(ws, SESSION).write({"mcp": {"status": "up"}})

        workspace_dir = group_file(ws).parent.parent
        assert not list(workspace_dir.glob("*/statusline.json"))
        assert not (workspace_dir / "sessions").exists()

    def test_a_write_replaces_the_section(self, ws: Path):
        door(ws, SESSION).write({"mcp": {"status": "down", "last_error": "died"}})

        door(ws, SESSION).write({"mcp": {"status": "up"}})

        mcp = _read(_session_file(ws))["mcp"]
        assert mcp["status"] == "up"
        assert "last_error" not in mcp

    def test_two_sessions_keep_their_own_servers(self, ws: Path):
        door(ws, SESSION).write({"mcp": {"status": "up"}})
        door(ws, PEER).write({"mcp": {"status": "down", "last_error": "died"}})

        assert _read(_session_file(ws))["mcp"]["status"] == "up"
        assert _read(_session_file(ws, PEER))["mcp"]["status"] == "down"

    def test_both_sections_land_in_one_write(self, ws: Path):
        outcome = door(ws, SESSION).write(
            {"mcp": {"status": "up"}, "lsp": {"status": "ready"}}
        )

        assert outcome.written is True
        assert outcome.path == _session_file(ws)
        assert outcome.previous == {"mcp": None, "lsp": None}
        body = _read(outcome.path)
        assert body["mcp"]["status"] == "up"
        assert body["lsp"]["status"] == "ready"

    def test_model_lands_in_the_session_file_stamped_and_timed(self, ws: Path):
        """The MCP server's semantic model is this session's too (Statusline Repair ticket 52)."""
        outcome = door(ws, SESSION).write(
            {"model": {"status": "building", "late": True}}
        )

        assert outcome.written is True
        assert outcome.path == _session_file(ws)
        body = _read(outcome.path)
        assert body["model"]["status"] == "building"
        assert body["model"]["late"] is True
        assert "last_checked_at" in body["model"]

    @pytest.mark.parametrize("section", ["workflow", "test_file"])
    def test_a_section_filed_elsewhere_never_lands_in_the_session_file(
        self, ws: Path, section: str
    ):
        assert door(ws, SESSION).write({section: {"x": 1}}).written

        assert not _session_file(ws).exists()

    @pytest.mark.parametrize("sid", ["", "../escape", "a/b"])
    def test_an_unsafe_session_id_writes_nothing(self, ws: Path, sid: str):
        outcome = door(ws, sid).write({"mcp": {"status": "up"}})

        assert outcome.written is False
        assert outcome.reason == "unsafe session id"
        assert outcome.path is None

    def test_a_root_with_no_workspace_root_writes_nothing(self, tmp_path: Path):
        bare = tmp_path / "bare"
        bare.mkdir()

        outcome = door(bare, SESSION).write({"mcp": {"status": "up"}})

        assert outcome.written is False
        assert outcome.reason == "no workspace root"
        assert outcome.path is None

    def test_an_unreadable_session_file_is_rebuilt_and_said(self, ws: Path):
        path = _session_file(ws)
        path.parent.mkdir(parents=True)
        path.write_text("{not json")

        outcome = door(ws, SESSION).write({"lsp": {"status": "ready"}})

        assert outcome.written is True
        assert outcome.rebuilt is True
        assert outcome.rebuild_clause.startswith(
            f"; replaced unreadable cache at {path}"
        )
        assert _read(path)["lsp"]["status"] == "ready"


class TestProvisionalThenFinal:
    """Q2/Q7: a provisional value never replaces a final one for the same session."""

    PROVISIONAL = {"status": "starting", "provisional": True}

    def test_a_provisional_write_lands_in_an_empty_file(self, ws: Path):
        outcome = door(ws, SESSION).write({"mcp": self.PROVISIONAL})

        assert outcome.written is True
        assert _read(_session_file(ws))["mcp"]["provisional"] is True

    def test_final_first_then_provisional_keeps_the_final(self, ws: Path):
        door(ws, SESSION).write({"mcp": {"status": "up"}})

        outcome = door(ws, SESSION).write({"mcp": self.PROVISIONAL})

        assert outcome.written is False
        assert outcome.reason == sc.UNCHANGED
        assert outcome.prior("mcp")["status"] == "up"
        mcp = _read(_session_file(ws))["mcp"]
        assert mcp["status"] == "up"
        assert "provisional" not in mcp

    def test_a_provisional_write_replaces_a_provisional_one(self, ws: Path):
        door(ws, SESSION).write({"mcp": self.PROVISIONAL})

        outcome = door(ws, SESSION).write(
            {"mcp": {"status": "starting", "provisional": True, "n": 2}}
        )

        assert outcome.written is True
        assert _read(_session_file(ws))["mcp"]["n"] == 2

    def test_a_final_write_replaces_a_provisional_one_and_drops_the_marker(
        self, ws: Path
    ):
        door(ws, SESSION).write({"mcp": self.PROVISIONAL})

        outcome = door(ws, SESSION).write(
            {"mcp": {"status": "up"}, "lsp": {"status": "ready"}}
        )

        assert outcome.written is True
        mcp = _read(_session_file(ws))["mcp"]
        assert mcp["status"] == "up"
        assert "provisional" not in mcp

    def test_the_rule_holds_for_one_section_of_a_two_section_write(self, ws: Path):
        door(ws, SESSION).write({"mcp": {"status": "up"}})

        outcome = door(ws, SESSION).write(
            {"mcp": self.PROVISIONAL, "lsp": {"status": "indexing"}}
        )

        assert outcome.written is True
        body = _read(_session_file(ws))
        assert body["mcp"]["status"] == "up"
        assert body["lsp"]["status"] == "indexing"

    def test_a_provisional_write_rebuilds_over_an_unreadable_file(self, ws: Path):
        path = _session_file(ws)
        path.parent.mkdir(parents=True)
        path.write_text("[]")

        outcome = door(ws, SESSION).write({"mcp": self.PROVISIONAL})

        assert outcome.written is True
        assert outcome.rebuilt is True


class TestOnlyADeclaredSectionIsProvisional:
    @pytest.mark.parametrize("section", ["lsp", "claim"])
    def test_a_marked_value_of_another_section_is_refused(self, ws: Path, section: str):
        """No later writer promises to replace it, so the marker would hold for good."""
        outcome = door(ws, SESSION).write(
            {section: {"status": "starting", sc.PROVISIONAL: True}}
        )

        assert outcome.written is False
        assert outcome.reason == f"{section} is never provisional"
        assert not _session_file(ws).exists()


class TestSkipIfDecidesUnderTheLock:
    def test_a_held_predicate_writes_nothing(self, ws: Path):
        door(ws, SESSION).write({"lsp": {"status": "ready"}})

        outcome = door(ws, SESSION).write(
            {"lsp": {"status": "indexing"}}, skip_if=lambda current: current is not None
        )

        assert outcome.written is False
        assert outcome.reason == sc.UNCHANGED
        assert _read(_session_file(ws))["lsp"]["status"] == "ready"

    def test_a_callable_builds_the_section_from_its_current_value(self, ws: Path):
        door(ws, SESSION).write({"mcp": {"status": "up", "n": 1}})

        door(ws, SESSION).write(
            {"mcp": lambda current: {"status": "up", "n": current["n"] + 1}}
        )

        assert _read(_session_file(ws))["mcp"]["n"] == 2


class TestTheHandleOfAHook:
    def test_the_hook_writer_resolves_the_workspace_and_names_the_file(self, ws: Path):
        outcome = sc.Statusline(SESSION).write({"mcp": {"status": "up"}})

        assert outcome.written is True
        assert outcome.path == _session_file(ws)

    def test_the_two_section_hook_writer_lands_both(self, ws: Path):
        outcome = sc.Statusline(SESSION).write(
            {"mcp": {"status": "up"}, "lsp": {"status": "ready"}}
        )

        assert outcome.written is True
        assert set(_read(_session_file(ws))) >= {"mcp", "lsp"}

    def test_an_unsafe_session_id_is_refused_before_the_resolver_runs(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)

        outcome = sc.Statusline("").write({"mcp": {"status": "up"}})

        assert outcome.reason == "unsafe session id"

    def test_no_resolvable_root_writes_nothing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        bare = tmp_path / "bare"
        bare.mkdir()
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(bare))
        monkeypatch.chdir(bare)

        outcome = sc.Statusline(SESSION).write({"mcp": {"status": "up"}})

        assert outcome.written is False
        assert outcome.reason == "no workspace root"


class TestStartLaunch:
    """Statusline Repair ticket 48, landing 36's R4: a new **Launch** starts with no Session section.

    A ``--resume`` keeps the session id, so the startup wait's first look finds the previous
    launch's file. It removes every Session section whose value is not provisional, under the
    file's lock; an inherited provisional ``starting`` stays (36's accepted cost), and the outcome
    names what went. The contract is ``clear``'s: nothing to remove writes nothing
    and says so, a rebuilt file is reported, and nothing raises.
    """

    PROVISIONAL = {"status": "starting", "provisional": True}

    def test_a_final_mcp_and_an_lsp_are_both_removed(self, ws: Path):
        seeded = door(ws, SESSION).write(
            {"mcp": {"status": "up"}, "lsp": {"status": "indexing"}}
        )
        assert seeded.written

        outcome = door(ws, SESSION).start_launch()

        assert outcome.written is True
        assert outcome.path == _session_file(ws)
        assert list(outcome.previous) == ["mcp", "lsp"]
        assert outcome.previous["mcp"]["status"] == "up"
        assert outcome.previous["lsp"]["status"] == "indexing"
        body = _read(_session_file(ws))
        assert "mcp" not in body and "lsp" not in body
        assert "root" not in body
        assert "version" in body

    def test_a_previous_launchs_model_is_removed_too(self, ws: Path):
        """``model`` is a Session section (ticket 52), so a new launch starts without it."""
        door(ws, SESSION).write({"mcp": {"status": "up"}, "model": {"status": "ready"}})

        outcome = door(ws, SESSION).start_launch()

        assert outcome.written is True
        assert sorted(outcome.previous) == ["mcp", "model"]
        assert "model" not in _read(_session_file(ws))

    def test_a_provisional_mcp_stays(self, ws: Path):
        assert door(ws, SESSION).write({"mcp": self.PROVISIONAL}).written
        assert door(ws, SESSION).write({"lsp": {"status": "ready"}}).written

        outcome = door(ws, SESSION).start_launch()

        assert outcome.written is True
        assert list(outcome.previous) == ["lsp"]
        body = _read(_session_file(ws))
        assert body["mcp"]["provisional"] is True
        assert "lsp" not in body

    def test_only_a_provisional_value_clears_nothing_and_leaves_the_file(self, ws: Path):
        assert door(ws, SESSION).write({"mcp": self.PROVISIONAL}).written
        before = _session_file(ws).read_bytes()

        outcome = door(ws, SESSION).start_launch()

        assert outcome.written is False
        assert outcome.reason == NOTHING_TO_CLEAR
        assert _session_file(ws).read_bytes() == before

    def test_a_fresh_start_has_nothing_to_clear(self, ws: Path):
        outcome = door(ws, SESSION).start_launch()

        assert outcome.written is False
        assert outcome.reason == NOTHING_TO_CLEAR
        assert not _session_file(ws).exists()

    def test_an_unreadable_file_is_rebuilt_and_reported(self, ws: Path):
        path = _session_file(ws)
        path.parent.mkdir(parents=True)
        path.write_text("[]")

        outcome = door(ws, SESSION).start_launch()

        assert outcome.written is True
        assert outcome.rebuilt is True
        assert outcome.previous == {}
        assert outcome.rebuild_clause
        assert isinstance(_read(path), dict)

    def test_a_peers_file_is_untouched(self, ws: Path):
        assert door(ws, PEER).write({"mcp": {"status": "up"}}).written
        before = _session_file(ws, PEER).read_bytes()

        assert door(ws, SESSION).start_launch().reason == NOTHING_TO_CLEAR

        assert _session_file(ws, PEER).read_bytes() == before

    @pytest.mark.parametrize("sid", ["", "../escape"])
    def test_an_unsafe_session_id_removes_nothing(self, ws: Path, sid: str):
        outcome = door(ws, sid).start_launch()

        assert outcome.written is False
        assert outcome.reason == "unsafe session id"

    def test_a_root_with_no_protocol_testing_removes_nothing(self, tmp_path: Path):
        outcome = door(tmp_path / "nowhere", SESSION).start_launch()

        assert outcome.written is False
        assert outcome.reason == "no workspace root"

    def test_a_failed_write_is_an_outcome_not_a_raise(
        self, ws: Path, monkeypatch: pytest.MonkeyPatch
    ):
        assert door(ws, SESSION).write({"lsp": {"status": "ready"}}).written

        def _refuse(src, dst):
            raise OSError("disk full")

        monkeypatch.setattr(os, "replace", _refuse)

        outcome = door(ws, SESSION).start_launch()

        assert outcome.written is False
        assert outcome.reason == "write failed: OSError"
        assert _read(_session_file(ws))["lsp"]["status"] == "ready"

    def test_a_specialist_keeps_its_name_and_loses_its_running_list(self, ws: Path):
        """No agent of the previous launch runs in this one.

        The name is the specialist dispatched last in this session and stays; the running list
        names agents of the launch that ended, so the reset empties it. The outcome names it
        apart from the sections it removed.
        """
        running = {
            "agent": "ivy-refiner-agent",
            "running": [{"id": "a1", "agent": "ivy-refiner-agent"}],
        }
        assert (
            door(ws, SESSION)
            .write({"mcp": {"status": "up"}, "specialist": running})
            .written
        )

        outcome = door(ws, SESSION).start_launch()

        assert outcome.written is True
        assert list(outcome.previous) == ["mcp", "running specialists"]
        assert outcome.previous["running specialists"] == running
        assert _read(_session_file(ws))["specialist"] == {
            "agent": "ivy-refiner-agent",
            "running": [],
        }

    def test_a_specialist_with_nothing_running_is_left_alone(self, ws: Path):
        stopped = {"agent": "ivy-meta-agent", "running": []}
        assert door(ws, SESSION).write({"specialist": stopped}).written

        outcome = door(ws, SESSION).start_launch()

        assert outcome.written is False
        assert outcome.reason == NOTHING_TO_CLEAR
        assert _read(_session_file(ws))["specialist"] == stopped


class TestTheHookSideReader:
    """Statusline Repair ticket 62: a hook reads its own Session section before deciding to act.

    A group's file never holds a Session section, by design: they are filed in the session's
    file, and until 62 no hook read one back. The heal of ``mcp`` has to:
    it spends a ``ps`` only when the cached value is ``down`` or ``unknown``.
    """

    def test_it_reads_this_sessions_section_whole(self, ws: Path):
        assert (
            door(ws, SESSION)
            .write({"mcp": {"status": "down", "last_error": "died"}})
            .written
        )

        section = sc.Statusline(SESSION).read("mcp")

        assert section == _read(_session_file(ws))["mcp"]
        assert section["status"] == "down"
        assert section["last_error"] == "died"
        assert "last_checked_at" in section

    def test_another_sessions_section_is_not_this_ones(self, ws: Path):
        assert door(ws, PEER).write({"mcp": {"status": "up"}}).written

        assert sc.Statusline(SESSION).read("mcp") is None

    def test_an_absent_file_reads_none_and_is_not_created(self, ws: Path):
        assert sc.Statusline(SESSION).read("mcp") is None
        assert not _session_file(ws).exists()

    def test_a_section_never_written_reads_none(self, ws: Path):
        assert door(ws, SESSION).write({"lsp": {"status": "ready"}}).written

        assert sc.Statusline(SESSION).read("mcp") is None

    @pytest.mark.parametrize("session_id", ["", "../escape", "a/b"])
    def test_an_unsafe_session_id_reads_none(self, ws: Path, session_id: str):
        """A readable file is planted where an unguarded reader would look for this id."""
        planted = session_file(ws, session_id)
        planted.parent.mkdir(parents=True, exist_ok=True)
        planted.write_text(json.dumps({"version": 1, "mcp": {"status": "down"}}))

        assert sc.Statusline(session_id).read("mcp") is None

    def test_a_section_filed_elsewhere_reads_none(self, ws: Path):
        """Even from a session file that holds the key: no catalogue entry files it there, a hand edit may."""
        path = _session_file(ws)
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"version": 1, "workspace": {"protocol": "bgp"}}))

        assert sc.Statusline(SESSION).read("workspace") is None

    def test_a_section_that_is_not_a_dict_reads_none(self, ws: Path):
        path = _session_file(ws)
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"version": 1, "mcp": "up"}))

        assert sc.Statusline(SESSION).read("mcp") is None

    def test_a_file_that_cannot_be_opened_reads_none(self, ws: Path):
        """The cache reader raises for a file it cannot open; a hook's read must not."""
        _session_file(ws).mkdir(parents=True)

        assert sc.Statusline(SESSION).read("mcp") is None

    def test_a_failed_read_pushes_one_warning_naming_the_section_and_the_error(
        self, ws: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """The read still falls back to ``None``; the warning says why, word for word."""
        import lib.hook_utils

        warned: list[str] = []
        monkeypatch.setattr(lib.hook_utils, "push_warning", warned.append)
        path = _session_file(ws)
        path.mkdir(parents=True)

        assert sc.Statusline(SESSION).read("mcp") is None

        assert warned == [
            "[ivy-statusline] the mcp section was not read "
            f"(IsADirectoryError: [Errno 21] Is a directory: '{path}'); treated as absent"
        ]

    def test_the_failed_read_warning_reaches_the_runs_emitted_line(
        self, ws: Path, capsys: pytest.CaptureFixture[str]
    ):
        """Every caller emits after the read, so the warning rides that line."""
        from lib.hook_utils import emit_hook_output

        _session_file(ws).mkdir(parents=True)
        sc.Statusline(SESSION).read("mcp")
        emit_hook_output(
            "PostToolUse", system_message="[ivy-activity] the caller's line"
        )

        line = json.loads(capsys.readouterr().out)["systemMessage"]
        assert "[ivy-statusline] the mcp section was not read" in line
        assert "IsADirectoryError" in line
        assert line.endswith("[ivy-activity] the caller's line")

    def test_a_read_that_succeeds_pushes_no_warning(
        self, ws: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """A section read, and one absent, are not failures: neither warns."""
        import lib.hook_utils

        warned: list[str] = []
        monkeypatch.setattr(lib.hook_utils, "push_warning", warned.append)
        assert door(ws, SESSION).write({"mcp": {"status": "up"}}).written

        assert sc.Statusline(SESSION).read("mcp")["status"] == "up"
        assert sc.Statusline(SESSION).read("lsp") is None
        assert warned == []

    def test_no_resolvable_root_reads_none(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        bare = tmp_path / "bare"
        bare.mkdir()
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(bare))
        monkeypatch.chdir(bare)

        assert sc.Statusline(SESSION).read("mcp") is None

    def test_an_unreadable_file_reads_none_and_is_left_as_it_was(self, ws: Path):
        """A read never rebuilds: only a write replaces an unreadable cache, and reports it."""
        path = _session_file(ws)
        path.parent.mkdir(parents=True)
        path.write_text("{not json")

        assert sc.Statusline(SESSION).read("mcp") is None
        assert path.read_text() == "{not json"


CLAIM = {"tickets": [{"source": "wayfinder", "where": "bar-map", "id": "12"}]}


class TestTheClaimSection:
    """``claim`` names the tickets this session holds: a Session section, and not a server's.

    It is filed in the session's file beside ``mcp``, ``lsp`` and ``model``. Those three are
    readings of a launch's servers; ``claim`` is not, so it carries no ``last_checked_at``, and
    a new launch of the same session still holds its tickets.
    """

    def test_only_a_reading_of_a_server_is_stamped_and_removed_at_a_launch(
        self, ws: Path
    ):
        """``claim``, ``selection`` and ``specialist`` are no readings of a server."""
        servers = {"mcp": {"n": 1}, "lsp": {"n": 2}, "model": {"n": 3}}
        others = {"claim": {"n": 4}, "selection": {"n": 5}, "specialist": {"n": 6}}
        statusline = door(ws, SESSION)
        assert statusline.write({**servers, **others}).written

        body = _read(_session_file(ws))
        assert {
            name
            for name in body
            if name != "version" and "last_checked_at" in body[name]
        } == set(servers)

        assert list(statusline.start_launch().previous) == list(servers)
        assert _read(_session_file(ws)) == {"version": 1, **others}

    def test_a_claim_lands_in_the_session_file_as_written(self, ws: Path):
        outcome = door(ws, SESSION).write({"claim": CLAIM})

        assert outcome.written is True
        assert outcome.path == _session_file(ws)
        assert _read(_session_file(ws))["claim"] == CLAIM

    def test_the_hook_side_reader_reads_it(self, ws: Path):
        assert door(ws, SESSION).write({"claim": CLAIM}).written

        assert sc.Statusline(SESSION).read("claim") == CLAIM

    def test_a_new_launch_clears_the_servers_and_keeps_the_claim(self, ws: Path):
        assert (
            door(ws, SESSION)
            .write(
                {"mcp": {"status": "up"}, "claim": CLAIM, "model": {"status": "ready"}}
            )
            .written
        )

        outcome = door(ws, SESSION).start_launch()

        assert outcome.written is True
        assert sorted(outcome.previous) == ["mcp", "model"]
        body = _read(_session_file(ws))
        assert body["claim"] == CLAIM
        assert "mcp" not in body and "model" not in body

    def test_a_claim_recorded_after_the_launch_clear_stands_beside_it(self, ws: Path):
        """The start-of-launch clear and the session-start read of the claim run in either order."""
        assert door(ws, SESSION).write({"lsp": {"status": "ready"}}).written

        assert door(ws, SESSION).start_launch().written
        assert door(ws, SESSION).write({"claim": CLAIM}).written

        body = _read(_session_file(ws))
        assert body["claim"] == CLAIM
        assert "lsp" not in body

    def test_a_file_holding_only_a_claim_gives_the_launch_clear_nothing_to_do(self, ws: Path):
        assert door(ws, SESSION).write({"claim": CLAIM}).written
        before = _session_file(ws).read_bytes()

        outcome = door(ws, SESSION).start_launch()

        assert outcome.written is False
        assert outcome.reason == NOTHING_TO_CLEAR
        assert _session_file(ws).read_bytes() == before


class TestClear:
    """One named Session section is removed under the file's lock, and the outcome names it.

    Nothing to remove writes nothing and says so, a file the reader rebuilds is written back and
    reported, and nothing raises: the same contract as the start-of-launch clear.
    """

    def test_the_named_section_goes_and_the_others_stay(self, ws: Path):
        assert (
            door(ws, SESSION).write({"mcp": {"status": "up"}, "claim": CLAIM}).written
        )

        outcome = door(ws, SESSION).clear("claim")

        assert outcome.written is True
        assert outcome.path == _session_file(ws)
        assert outcome.prior("claim") == CLAIM
        body = _read(_session_file(ws))
        assert "claim" not in body
        assert body["mcp"]["status"] == "up"
        assert "root" not in body
        assert "version" in body

    def test_an_absent_section_has_nothing_to_clear_and_leaves_the_file(self, ws: Path):
        assert door(ws, SESSION).write({"mcp": {"status": "up"}}).written
        before = _session_file(ws).read_bytes()

        outcome = door(ws, SESSION).clear("claim")

        assert outcome.written is False
        assert outcome.reason == NOTHING_TO_CLEAR
        assert outcome.previous is None
        assert _session_file(ws).read_bytes() == before

    def test_an_absent_file_has_nothing_to_clear_and_is_not_created(self, ws: Path):
        outcome = door(ws, SESSION).clear("claim")

        assert outcome.written is False
        assert outcome.reason == NOTHING_TO_CLEAR
        assert not _session_file(ws).exists()

    @pytest.mark.parametrize("section", ["workspace", "workflow", "test_file"])
    def test_a_clear_of_a_section_filed_elsewhere_leaves_the_session_file(
        self, ws: Path, section: str
    ):
        """Even one that holds the key: a hand edit may have put it there."""
        path = _session_file(ws)
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"version": 1, "claim": CLAIM, section: {"x": 1}}))
        before = path.read_bytes()

        outcome = door(ws, SESSION).clear(section)

        assert outcome.written is False
        assert path.read_bytes() == before

    @pytest.mark.parametrize("sid", ["", "../escape", "a/b"])
    def test_an_unsafe_session_id_removes_nothing(self, ws: Path, sid: str):
        outcome = door(ws, sid).clear("claim")

        assert outcome.written is False
        assert outcome.reason == "unsafe session id"

    def test_a_root_with_no_workspace_root_removes_nothing(self, tmp_path: Path):
        outcome = door(tmp_path / "nowhere", SESSION).clear("claim")

        assert outcome.written is False
        assert outcome.reason == "no workspace root"

    def test_a_peers_file_is_untouched(self, ws: Path):
        assert door(ws, PEER).write({"claim": CLAIM}).written
        before = _session_file(ws, PEER).read_bytes()

        assert door(ws, SESSION).clear("claim").reason == NOTHING_TO_CLEAR

        assert _session_file(ws, PEER).read_bytes() == before

    def test_an_unreadable_file_is_rebuilt_and_reported(self, ws: Path):
        path = _session_file(ws)
        path.parent.mkdir(parents=True)
        path.write_text("[]")

        outcome = door(ws, SESSION).clear("claim")

        assert outcome.written is True
        assert outcome.rebuilt is True
        assert outcome.previous == {}
        assert outcome.rebuild_clause
        assert isinstance(_read(path), dict)

    def test_a_failed_write_is_an_outcome_not_a_raise(
        self, ws: Path, monkeypatch: pytest.MonkeyPatch
    ):
        assert door(ws, SESSION).write({"claim": CLAIM}).written

        def _refuse(src, dst):
            raise OSError("disk full")

        monkeypatch.setattr(os, "replace", _refuse)

        outcome = door(ws, SESSION).clear("claim")

        assert outcome.written is False
        assert outcome.reason == "write failed: OSError"
        assert _read(_session_file(ws))["claim"] == CLAIM

    def test_the_hook_side_clear_resolves_the_workspace_and_names_the_file(self, ws: Path):
        assert door(ws, SESSION).write({"claim": CLAIM}).written

        outcome = sc.Statusline(SESSION).clear("claim")

        assert outcome.written is True
        assert outcome.path == _session_file(ws)
        assert outcome.prior("claim") == CLAIM
        assert "claim" not in _read(_session_file(ws))

    def test_an_unsafe_id_is_the_reason_even_where_the_resolver_fails(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        import lib.statusline_cache.handle as handle_mod

        def _boom():
            raise RuntimeError("resolver broke")

        monkeypatch.setattr(handle_mod, "launcher_workspace_root", _boom)

        outcome = sc.Statusline("../escape").clear("claim")

        assert outcome.written is False
        assert outcome.reason == "unsafe session id"
