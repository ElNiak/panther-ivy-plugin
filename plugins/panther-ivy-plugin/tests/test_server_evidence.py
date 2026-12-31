"""Tests for hooks/scripts/lib/server_evidence.py -- the one reader of MCP server evidence.

Hook-to-tool-contract ticket 21 extracted the reads ``mcp/health.py``, ``mcp/indexing-ready.py`` and
``mcp/indexing-wait.py`` each carried. These tests pin the module's own contract: evidence typed by
kind, **every read this session's own** (Statusline Repair ticket 20), every log read owner-gated,
paths resolved at call time, and nothing ever unlinked. What each hook *decides* from that evidence
stays tested against the hook (``test_mcp_indexing.py``, ``test_hook_utils.py``). The section
readings are the module's own: ``mcp_section`` is tested here from evidence the tests construct, as
each of its two writers would hand it.

Evidence is seeded where the launcher writes it: PID files ``mcp-<wshash>-<sid>-<pid>.pid`` and logs
``ivy-{mcp,lsp}-<ts>-<pid>.log``, both in ``$IVY_OBSERVABILITY_DIR/sessions/<sid>/``.

``pid_state`` is patched rather than exercised: under the sandbox ``ps`` is refused and answers
``unknown``, so a test that relied on a real ``ps`` would be measuring the sandbox.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib import server_evidence as se  # noqa: E402

#: This session and a peer on the same workspace. The live directory held seven such peers when
#: ticket 10 ruled.
ME = "11111111-aaaa-4bbb-8ccc-000000000001"
PEER = "22222222-aaaa-4bbb-8ccc-000000000002"


def _session_module():
    """``lib.hook_utils.session`` as the module's readers find it now: looked up at call time.

    The suite evicts ``lib.hook_utils`` between tests, and ``lib/server_evidence.py`` looks the
    module up on each read, so a patch on the copy loaded now (``pid_state``) reaches it.
    """
    return importlib.import_module("lib.hook_utils.session")


@pytest.fixture
def seed(server_evidence_seeds):
    """``conftest.py``'s seeder: evidence written where the launcher writes it."""
    return server_evidence_seeds


#: The workspace hash the seeder puts in a PID file's name.
WS = "468dbde5ba31"


@pytest.fixture
def owner(monkeypatch):
    """Set whether a seeded log's owner is alive (``log_owner_state`` reads ``pid_state``)."""

    def _set(alive: bool) -> None:
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: "alive" if alive else "dead")

    return _set


@pytest.fixture
def states(monkeypatch):
    """Answer ``pid_state`` from a PID -> state table."""

    def _set(table: dict[int, str]) -> None:
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: table[pid])

    return _set


# --- paths ------------------------------------------------------------------------------------


class TestPathsAreResolvedAtCallTime:
    """The module is imported once per process, and a hook is loaded per test. A path frozen at
    import would pin every later reader to the first caller's environment -- ~40 tests that set
    the env and then load a hook would silently test the first test's paths.
    """

    def test_env_set_after_import_is_honoured(self, tmp_path, monkeypatch):
        monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "obs"))
        monkeypatch.setenv("IVY_LSP_RUNTIME_DIR", str(tmp_path / "run"))
        assert se.session_log_dir(ME) == tmp_path / "obs" / "sessions" / ME
        assert se.port_dir() == tmp_path / "run"

    def test_defaults_are_the_cross_repo_contract(self, monkeypatch):
        monkeypatch.delenv("IVY_LSP_RUNTIME_DIR", raising=False)
        # The engine's own runtime_dir default (ivy_lsp/infra/config.py), where it writes the port.
        assert se.port_dir() == Path("/tmp")

    def test_the_session_directory_is_the_launchers(self, tmp_path, monkeypatch):
        """``scripts/start-ivy-server.sh`` writes its log to ``resolve_session_log_dir``, which
        calls ``lib.hook_utils.resolve_log_dir`` -- the function read here. One function, so the
        reader cannot look in a directory the launcher did not write to.
        """
        from lib.hook_utils import resolve_log_dir

        monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "obs"))
        assert se.session_log_dir(ME) == Path(resolve_log_dir(ME))

    def test_the_retired_single_file_overrides_are_not_read(self, tmp_path, seed, owner):
        """Ticket 20's plan-time ruling P1: ``IVY_MCP_LOG_PATH`` / ``IVY_LSP_LOG_PATH`` pinned a
        reader to one file whatever the session, so a test or probe using them never exercised
        the session lookup. Set, they are ignored.
        """
        stray = tmp_path / "ivy-mcp-2026-09-30T120000-4242.log"
        stray.write_text("[MCP-READY]\nIndexed 3 files\n")
        (tmp_path / "ivy-mcp-x.port").write_text("4711")
        os.environ["IVY_MCP_LOG_PATH"] = str(stray)
        os.environ["IVY_LSP_LOG_PATH"] = str(stray)
        os.environ["IVY_MCP_PORT_GLOB"] = str(tmp_path / "ivy-mcp-*.port")
        try:
            owner(True)
            assert se.mcp_log(ME).exists is False
            assert se.lsp_log(ME).exists is False
            assert not hasattr(se, "port_glob")
        finally:
            del os.environ["IVY_MCP_LOG_PATH"]
            del os.environ["IVY_LSP_LOG_PATH"]
            del os.environ["IVY_MCP_PORT_GLOB"]


# --- whose evidence (Statusline Repair ticket 20) ----------------------------------------------


class TestEveryReadIsThisSessionsOwn:
    """Ticket 10's ruling Q6, landed by 20: a reader judges the payload session's servers alone.
    Until 20 every reader took the machine-wide ``/tmp/ivy-mcp-latest.log`` symlink and any
    ``mcp-*.pid``; at 20's plan the symlink pointed into a peer session's directory.
    """

    def test_a_peers_live_server_is_not_this_sessions(self, seed, states):
        """The ticket's first named case: a second session's live server and log do not make this
        session's evidence alive or ready.
        """
        seed.pid(PEER, 500)
        seed.log(PEER, 500, "Starting ivy-lsp MCP server\n[MCP-READY]\n[INDEX-MODEL-READY] x\n")
        seed.log(PEER, 501, "Indexed 12 files\n", "lsp")
        states({500: "alive", 501: "alive"})
        assert se.mcp_pids(ME).state == "none"
        mcp = se.mcp_log(ME)
        assert (mcp.exists, mcp.tools_registered, mcp.model) == (False, False, None)
        assert se.lsp_log(ME).indexed_line == ""
        assert se.mcp_log_tail(5, ME).lines == []
        assert se.mcp_pid_start_time(ME) is None

    def test_this_sessions_dead_server_is_dead_while_a_peers_is_up(self, seed, states):
        """The ticket's second named case."""
        mine = seed.pid(ME, 100)
        seed.pid(PEER, 500)
        states({100: "dead", 500: "alive"})
        ev = se.mcp_pids(ME)
        assert ev.state == "dead"
        assert ev.dead == [str(mine)]

    @pytest.mark.parametrize("sid", [None, "../escape", "a/b", ""])
    def test_no_usable_session_reads_nothing(self, seed, monkeypatch, sid):
        """A payload naming no session reads nothing (the hook-review 44/46/47 rule), and an id
        that is not a safe path component is not joined into a path. No ``ps`` is spent.
        """
        seed.pid(ME, 100)
        seed.log(ME, 100, "[MCP-READY]\n")
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: pytest.fail("ps consulted"))
        assert se.session_log_dir(sid) is None
        assert se.mcp_pids(sid).state == "none"
        assert se.mcp_log(sid).exists is False
        assert se.lsp_log(sid).exists is False
        assert se.mcp_log_tail(5, sid).lines == []
        assert se.mcp_log_path(sid) is None and se.lsp_log_path(sid) is None

    def test_a_session_whose_id_prefixes_another_is_not_it(self, seed, states):
        """The match is anchored: a substring glob ``mcp-*-abc-*.pid`` would take session
        ``abc-def``'s file for session ``abc``.
        """
        seed.pid("abc-def", 7)
        states({7: "alive"})
        assert se.mcp_pids("abc").state == "none"

    def test_an_unresolved_launchers_server_is_no_sessions(self, seed, states):
        """A launcher that could not resolve its session tags the file ``unknown`` and logs to
        ``/tmp``; that server belongs to no session, so it is no session's evidence.
        """
        seed.pid("unknown", 7)
        states({7: "alive"})
        assert se.mcp_pids(ME).state == "none"

    def test_the_start_time_is_this_sessions_newest(self, seed):
        mine = seed.pid(ME, 100)
        peer = seed.pid(PEER, 500)
        os.utime(mine, (1_000_000, 1_000_000))
        os.utime(peer, (2_000_000, 2_000_000))
        assert se.mcp_pid_start_time(ME) == 1_000_000

    def test_newest_means_mtime_not_name(self, seed):
        """Until ticket 20 the floor came from a NAME-sorted glob's last file: alphabetically last,
        not newest, as its docstring claimed. A restart can leave a lower PID newer.
        """
        older = seed.pid(ME, 900)
        newer = seed.pid(ME, 100)
        os.utime(older, (1_000_000, 1_000_000))
        os.utime(newer, (2_000_000, 2_000_000))
        assert se.mcp_pid_start_time(ME) == 2_000_000

    def test_a_restarted_server_reads_the_log_its_pid_file_names(self, seed):
        """Two MCP logs in one session (a restart): the one written by the server this session's
        PID file names, even when a later log exists; the newest by name without a PID file.
        """
        named = seed.log(ME, 100, "[MCP-READY]\n", ts="2026-09-30T120000")
        later = seed.log(ME, 200, "", ts="2026-09-30T130000")
        assert se.mcp_log_path(ME) == later
        seed.pid(ME, 100)
        assert se.mcp_log_path(ME) == named

    def test_the_lsp_log_is_the_newest_by_name(self, seed):
        seed.log(ME, 300, "Indexed 1 files\n", "lsp", ts="2026-09-30T120000")
        newest = seed.log(ME, 301, "Indexed 2 files\n", "lsp", ts="2026-09-30T130000")
        assert se.lsp_log_path(ME) == newest

    def test_an_lsp_log_that_borrowed_its_id_is_no_evidence(self, seed, owner):
        """Ruling P1. The LSP ``.lsp.json`` launches is handed no Claude session variable; falling
        back to the shared hint file it takes the newest session's id, so its log can land in a
        peer's directory. Its launcher says so in its head, and such a log is skipped.
        """
        mine = seed.log(
            ME,
            300,
            f"[ivy-lsp] Session id resolved: {ME} (source: IVY_SESSION_ID)\nIndexed 1 files\n",
            "lsp",
            ts="2026-09-30T120000",
        )
        seed.log(
            ME,
            301,
            f"[ivy-lsp] Session id resolved: {ME} (source: session file)\nIndexed 9 files\n",
            "lsp",
            ts="2026-09-30T130000",
        )
        owner(True)
        assert se.lsp_log_path(ME) == mine
        assert se.lsp_log(ME).indexed_line == "Indexed 1 files"

    def test_only_borrowed_lsp_logs_is_no_lsp_log(self, seed):
        seed.log(ME, 301, f"Session id resolved: {ME} (source: session file)\n", "lsp")
        assert se.lsp_log_path(ME) is None

    def test_an_lsp_log_joined_by_its_claude_session_record_is_this_sessions_own(self, seed, owner):
        """Statusline Repair 61: the ``.lsp.json`` LSP's launcher reads Claude Code's own record of
        its parent process, ``<config dir>/sessions/<pid>.json``, so its id is this session's and not
        the shared hint's. That source is not a borrowed one, and the log is the newest here.
        """
        seed.log(ME, 300, "Indexed 1 files\n", "lsp", ts="2026-09-30T120000")
        joined = seed.log(
            ME,
            301,
            f"[ivy-lsp] Session id resolved: {ME} (source: claude session record)\nIndexed 9 files\n",
            "lsp",
            ts="2026-09-30T130000",
        )
        owner(True)
        assert se.lsp_log_path(ME) == joined
        assert se.lsp_log(ME).indexed_line == "Indexed 9 files"

    def test_the_log_is_joined_by_the_pid_file_name_not_its_content(self, seed):
        """Under ``uvx`` the engine overwrites the PID file's content with its own PID
        (``ivy_lsp/__main__.py::_overwrite_pid_file``); the launcher PID survives in the NAME, and
        it is the number the log is named by.
        """
        named = seed.log(ME, 100, "[MCP-READY]\n", ts="2026-09-30T120000")
        seed.log(ME, 200, "", ts="2026-09-30T130000")
        seed.pid(ME, 100).write_text("777")
        assert se.mcp_log_path(ME) == named


# --- PID files --------------------------------------------------------------------------------


class TestMcpPids:
    @pytest.fixture
    def pids(self, seed, states):
        def _seed(table: dict[int, str]) -> None:
            for pid in table:
                seed.pid(ME, pid)
            states(table)

        return _seed

    def test_no_pid_file_is_none(self, pids):
        pids({})
        assert se.mcp_pids(ME).state == "none"

    def test_an_unreadable_pid_file_is_not_evidence(self, seed, pids):
        pids({})
        seed.session_dir(ME).mkdir(parents=True, exist_ok=True)
        (seed.session_dir(ME) / f"mcp-{WS}-{ME}-7.pid").write_text("not a pid")
        assert se.mcp_pids(ME).state == "none"

    def test_any_alive_is_alive(self, pids):
        pids({1000: "dead", 1001: "alive"})
        ev = se.mcp_pids(ME)
        assert ev.state == "alive"
        assert [Path(p).name for p in ev.alive] == [f"mcp-{WS}-{ME}-1001.pid"]

    def test_every_file_dead_is_dead_and_names_the_files(self, pids):
        pids({1000: "dead", 1001: "dead"})
        ev = se.mcp_pids(ME)
        assert ev.state == "dead"
        assert sorted(Path(p).name for p in ev.dead) == [
            f"mcp-{WS}-{ME}-1000.pid",
            f"mcp-{WS}-{ME}-1001.pid",
        ]

    def test_an_undetermined_file_is_never_dead(self, pids):
        """Hook-tool-contract ticket 20: a ``ps`` that hung or could not run says nothing about the
        process. One such file beside a dead one leaves the whole answer undetermined, not dead.
        """
        pids({1000: "dead", 1001: "unknown"})
        assert se.mcp_pids(ME).state == "unknown"

    def test_nothing_is_unlinked(self, seed, pids):
        """Reads, never rules: deciding a PID file is garbage is ``health.py``'s call."""
        pids({1000: "dead"})
        se.mcp_pids(ME)
        assert (seed.session_dir(ME) / f"mcp-{WS}-{ME}-1000.pid").exists()


# --- sidecar port -----------------------------------------------------------------------------


class TestMcpFiles:
    """The startup wait's first look (Statusline Repair ticket 35, plan-time ruling P1): this
    session's PID files and MCP logs as they stand, listed without a ``ps``.
    """

    def test_lists_this_sessions_pid_files_and_mcp_logs_alone(self, seed, monkeypatch):
        mine_pid = seed.pid(ME, 100)
        mine_log = seed.log(ME, 100, "booting\n")
        seed.log(ME, 100, "Indexed 3 files\n", "lsp")
        seed.pid(PEER, 200)
        seed.log(PEER, 200, "booting\n")
        monkeypatch.setattr(
            _session_module(), "pid_state", lambda pid: pytest.fail("the first look spent a ps")
        )

        assert se.mcp_files(ME) == se.McpFiles(
            frozenset({str(mine_pid)}), frozenset({str(mine_log)})
        )

    @pytest.mark.parametrize("sid", [None, "", "../escape"])
    def test_no_usable_id_lists_nothing(self, seed, sid):
        seed.pid(ME, 100)
        seed.log(ME, 100, "booting\n")

        assert se.mcp_files(sid) == se.McpFiles(frozenset(), frozenset())


class TestSidecarPort:
    """This workspace's port file, ``<IVY_LSP_RUNTIME_DIR>/ivy-mcp-<wshash>.port`` (Statusline
    Repair ticket 20, ruling P2): the hash is the one this session's PID file name carries.
    """

    @pytest.fixture
    def port_file(self, tmp_path, monkeypatch, seed):
        monkeypatch.setenv("IVY_LSP_RUNTIME_DIR", str(tmp_path / "run"))
        (tmp_path / "run").mkdir()
        seed.pid(ME, 4242)
        return tmp_path / "run" / f"ivy-mcp-{WS}.port"

    def test_no_port_file_is_none(self, port_file):
        assert se.sidecar_port(ME) == se.PortEvidence("none", None)

    def test_an_unreadable_port_file_is_none(self, port_file):
        port_file.write_text("nope")
        assert se.sidecar_port(ME).state == "none"

    def test_another_workspaces_port_is_not_read(self, port_file, connect):
        """Until ticket 20 the reader took the first ``/tmp/ivy-mcp-*.port`` of ANY workspace."""
        seen = connect(0)
        (port_file.parent / "ivy-mcp-0123456789ab.port").write_text("4711")
        assert se.sidecar_port(ME) == se.PortEvidence("none", None)
        assert seen == []

    def test_no_session_reads_no_port(self, port_file, connect):
        seen = connect(0)
        port_file.write_text("4711")
        assert se.sidecar_port(None) == se.PortEvidence("none", None)
        assert seen == []

    def test_without_a_pid_file_the_hash_is_the_workspace_roots(
        self, tmp_path, monkeypatch, connect
    ):
        """No PID file of this session yet: the hash is computed as the launcher and the engine
        compute it -- ``workspace_hash`` of the Workspace root's real path, no trailing slash.
        """
        from lib.hook_utils.session import workspace_hash

        root = tmp_path / "ws"
        (root / "protocol-testing").mkdir(parents=True)
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(root))
        monkeypatch.setenv("IVY_LSP_RUNTIME_DIR", str(tmp_path / "run"))
        (tmp_path / "run").mkdir()
        expected = workspace_hash(str(root.resolve()))
        assert se.session_workspace_hash(ME) == expected
        seen = connect(0)
        (tmp_path / "run" / f"ivy-mcp-{expected}.port").write_text("4711")
        assert se.sidecar_port(ME).state == "reachable"
        assert seen == [("127.0.0.1", 4711)]

    @pytest.fixture
    def connect(self, monkeypatch):
        """Stub the socket: the sandbox refuses ``bind``, and the module's logic is under test here,
        not the kernel's. ``connect(0)`` is a port that answers; ``connect(61)`` one that refuses.
        """

        def _set(result: int) -> list[tuple]:
            seen: list[tuple] = []

            class _Sock:
                def __init__(self, *a, **k):
                    pass

                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

                def settimeout(self, t):
                    pass

                def connect_ex(self, addr):
                    seen.append(addr)
                    return result

            monkeypatch.setattr(se.socket, "socket", _Sock)
            return seen

        return _set

    def test_a_listening_port_is_reachable(self, port_file, connect):
        seen = connect(0)
        port_file.write_text("4711")
        assert se.sidecar_port(ME) == se.PortEvidence(
            "reachable", str(port_file), 4711, port_file.stat().st_mtime_ns
        )
        assert seen == [("127.0.0.1", 4711)]

    def test_a_fresh_file_on_a_closed_port_is_closed(self, port_file, connect):
        connect(61)
        port_file.write_text("4711")
        assert se.sidecar_port(ME).state == "closed"

    def test_a_closed_port_carries_the_port_and_the_mtime_it_was_read_with(
        self, port_file, connect
    ):
        """What a caller needs to tell, later, whether the file was rewritten since this read."""
        connect(61)
        port_file.write_text("4711")
        evidence = se.sidecar_port(ME)
        assert (evidence.port_number, evidence.mtime_ns) == (4711, port_file.stat().st_mtime_ns)

    def test_a_stale_file_carries_the_mtime_its_age_was_taken_from(self, port_file, connect):
        """The mtime that made the file stale is the one returned, to the nanosecond."""
        connect(61)
        port_file.write_text("4711")
        old_ns = time.time_ns() - (se.STALE_PORT_AGE_S + 60) * 1_000_000_000
        os.utime(port_file, ns=(old_ns, old_ns))
        evidence = se.sidecar_port(ME)
        assert evidence == se.PortEvidence("stale", str(port_file), 4711, old_ns)

    def test_no_evidence_carries_no_reading(self, port_file):
        """A file holding no port gives neither a port nor an mtime to compare against."""
        port_file.write_text("nope")
        evidence = se.sidecar_port(ME)
        assert (evidence.state, evidence.port_number, evidence.mtime_ns) == ("none", None, None)

    def test_an_out_of_range_port_is_no_evidence(self, port_file, monkeypatch):
        """A port file holding 70000 raised ``OverflowError`` out of ``connect_ex`` and into
        ``health.py``'s crash guard; it carries no port, like an unreadable file. The stub raises
        what ``connect_ex`` raises for such a port, so no real socket is opened.
        """

        class _Sock:
            def __init__(self, *a, **k):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def settimeout(self, t):
                pass

            def connect_ex(self, addr):
                raise OverflowError("connect_ex(): port must be 0-65535.")

        monkeypatch.setattr(se.socket, "socket", _Sock)
        port_file.write_text("70000")
        evidence = se.sidecar_port(ME)
        assert (evidence.state, evidence.port_number, evidence.mtime_ns) == ("none", None, None)

    def test_an_old_file_on_a_closed_port_is_stale_and_kept(self, port_file, connect):
        connect(61)
        port_file.write_text("4711")
        old = time.time() - se.STALE_PORT_AGE_S - 60
        os.utime(port_file, (old, old))
        assert se.sidecar_port(ME).state == "stale"
        assert port_file.exists(), "unlinking a stale port file is health.py's ruling"


# --- MCP log ----------------------------------------------------------------------------------

_STARTING = "Starting ivy-lsp MCP server (workspace: x)\n"
_READY = "[MCP-READY] Server initialized, tools registered\n"
_FATAL = "[MCP-FATAL] \x1b[31mboom\x1b[0m\t\x07details\n"
_MODEL_READY = "[INDEX-MODEL-READY] SemanticModel pre-warmed\n"
_MODEL_FAILED = "[INDEX-MODEL-FAILED] Model pre-warm returned None\n"
_STARTED = "[INDEX-PREWARM] Starting model pre-warm...\n"
_SKIPPED = (
    "[MCP-PREWARM-SKIPPED] Stored indexes checked: they load at the first call that "
    "needs them\n"
)
_DONE = "[MCP-PREWARM-DONE] Background pre-warming complete\n"
_THREAD_FAILED = "[MCP-PREWARM-FAILED] Pre-warming finished without: model\n"
_MODEL_SKIPPED = "[INDEX-MODEL-SKIPPED] Model pre-warm not requested\n"
_GRAPH_SKIPPED = "[INDEX-GRAPH-SKIPPED] Graph pre-warm not requested\n"


class TestMcpLog:
    def test_every_content_field_comes_from_a_live_writer(self, seed, owner):
        seed.log(ME, 4242, _STARTING + _READY + _STARTED + _MODEL_READY + _DONE)
        owner(True)
        ev = se.mcp_log(ME)
        assert (ev.exists, ev.readable, ev.starting, ev.tools_registered) == (True, True, True, True)
        assert (ev.model, ev.prewarm) == ("ready", "done")

    def test_a_dead_writers_log_yields_no_content_but_keeps_its_age(self, seed, owner):
        """Ticket 21 gates the ``Starting ivy-lsp MCP server`` read too -- ``indexing-ready.py`` read
        it ungated until then. The age is file metadata, and the hooks' grace windows still use it.
        """
        seed.log(ME, 999999, _STARTING + _READY + _MODEL_READY + _FATAL)
        owner(False)
        ev = se.mcp_log(ME)
        assert ev.exists and not ev.readable
        assert (ev.starting, ev.tools_registered, ev.fatal_line, ev.model) == (False, False, "", None)
        assert ev.age_s < 60

    def test_a_missing_log(self, seed):
        ev = se.mcp_log(ME)
        assert (ev.exists, ev.readable, ev.age_s) == (False, False, float("inf"))

    def test_the_fatal_line_is_the_last_one_and_sanitised(self, seed, owner):
        seed.log(ME, 4242, "[MCP-FATAL] first\n" + _FATAL)
        owner(True)
        assert se.mcp_log(ME).fatal_line == "[MCP-FATAL] [31mboom[0m details"

    @pytest.mark.parametrize(
        ("text", "model", "prewarm"),
        [
            (_STARTED + _MODEL_READY, "ready", "started"),
            (_STARTED + _MODEL_FAILED + _THREAD_FAILED, "failed", "failed"),
            (_SKIPPED, None, "skipped"),
            (_STARTED + _DONE, None, "done"),
            (_STARTED, None, "started"),
            (_READY, None, None),
        ],
        ids=["model-ready", "model-failed", "skipped", "graph-only-done", "started", "no-prewarm"],
    )
    def test_model_and_prewarm_are_read_from_their_own_tokens(
        self, seed, owner, text, model, prewarm
    ):
        """Only the two stage-level MODEL tokens speak for a model (ticket 19); DONE alone is not
        one. A finished thread supersedes ``started``.
        """
        seed.log(ME, 4242, text)
        owner(True)
        ev = se.mcp_log(ME)
        assert (ev.model, ev.prewarm) == (model, prewarm)


# --- the model Session section (Statusline Repair ticket 52) ----------------------------------

_MODEL_DEADLINE = (
    "[INDEX-MODEL-DEADLINE] SemanticModel build passed its 600 s reporting deadline; still running\n"
)
_MODEL_LATE = "[INDEX-MODEL-LATE] SemanticModel build landed at 871 s (271 s past deadline)\n"
_MODEL_LANDED = "[INDEX-MODEL-READY] SemanticModel build landed\n"
_MODEL_RAISED = "[INDEX-MODEL-FAILED] SemanticModel build raised: boom\n"
_THREAD_FAILED_LATE = (
    "[MCP-PREWARM-FAILED] Pre-warming finished without: model (still running past its reporting"
    " deadline)\n"
)
_GRAPH_DEADLINE = (
    "[INDEX-GRAPH-DEADLINE] RequirementGraph build passed its 600 s reporting deadline; still"
    " running\n"
)

#: The model and pre-warm token lines of two real MCP logs, verbatim and in order. Their WARNING
#: lines are written twice, so they are here too. ``07:26`` is 51 §7's 871 s build
#: (``.observability/sessions/204be1f5-…/ivy-mcp-2026-10-05T072619-37335.log``, lines 436-670);
#: ``13:55`` a 1,469 s one whose graph stage then missed its own deadline
#: (``06f267d2-…/ivy-mcp-2026-10-05T135501-86773.log``, lines 436-737).
_LOG_0726 = [
    "2026-10-05 07:26:21,407 ivy_lsp.mcp.server INFO: [INDEX-PREWARM] Background workspace load + pre-warming started\n",
    "2026-10-05 07:27:32,176 ivy_lsp.mcp.server INFO: [INDEX-PREWARM] Starting model pre-warm...\n",
    "2026-10-05 07:37:32,262 ivy_lsp.mcp.server WARNING: [INDEX-MODEL-DEADLINE] SemanticModel build passed its 600 s reporting deadline; still running\n",
    "2026-10-05 07:37:32,262 ivy_lsp.mcp.server WARNING: [INDEX-MODEL-DEADLINE] SemanticModel build passed its 600 s reporting deadline; still running\n",
    "2026-10-05 07:37:32,318 ivy_lsp.mcp.server INFO: [INDEX-PREWARM] Starting graph pre-warm...\n",
    "2026-10-05 07:42:03,459 ivy_lsp.mcp.server WARNING: [INDEX-MODEL-LATE] SemanticModel build landed at 871 s (271 s past deadline); stored in memory and on disk\n",
    "2026-10-05 07:42:03,459 ivy_lsp.mcp.server WARNING: [INDEX-MODEL-LATE] SemanticModel build landed at 871 s (271 s past deadline); stored in memory and on disk\n",
    "2026-10-05 07:42:03,459 ivy_lsp.mcp.server INFO: [INDEX-MODEL-READY] SemanticModel build landed\n",
    "2026-10-05 07:42:04,040 ivy_lsp.mcp.server INFO: [INDEX-GRAPH-READY] RequirementGraph pre-warmed\n",
    "2026-10-05 07:42:04,045 ivy_lsp.mcp.server WARNING: [MCP-PREWARM-FAILED] Pre-warming finished without: model (still running past its reporting deadline)\n",
    "2026-10-05 07:42:04,045 ivy_lsp.mcp.server WARNING: [MCP-PREWARM-FAILED] Pre-warming finished without: model (still running past its reporting deadline)\n",
]
_LOG_1355 = [
    "2026-10-05 13:55:05,271 ivy_lsp.mcp.server INFO: [INDEX-PREWARM] Background workspace load + pre-warming started\n",
    "2026-10-05 13:56:41,597 ivy_lsp.mcp.server INFO: [INDEX-PREWARM] Starting model pre-warm...\n",
    "2026-10-05 14:06:41,666 ivy_lsp.mcp.server WARNING: [INDEX-MODEL-DEADLINE] SemanticModel build passed its 600 s reporting deadline; still running\n",
    "2026-10-05 14:06:41,666 ivy_lsp.mcp.server WARNING: [INDEX-MODEL-DEADLINE] SemanticModel build passed its 600 s reporting deadline; still running\n",
    "2026-10-05 14:06:41,825 ivy_lsp.mcp.server INFO: [INDEX-PREWARM] Starting graph pre-warm...\n",
    "2026-10-05 14:21:10,844 ivy_lsp.mcp.server WARNING: [INDEX-MODEL-LATE] SemanticModel build landed at 1469 s (869 s past deadline); stored in memory and on disk\n",
    "2026-10-05 14:21:10,844 ivy_lsp.mcp.server WARNING: [INDEX-MODEL-LATE] SemanticModel build landed at 1469 s (869 s past deadline); stored in memory and on disk\n",
    "2026-10-05 14:21:10,848 ivy_lsp.mcp.server INFO: [INDEX-MODEL-READY] SemanticModel build landed\n",
    "2026-10-05 14:38:40,643 ivy_lsp.mcp.server WARNING: [INDEX-GRAPH-DEADLINE] RequirementGraph build passed its 600 s reporting deadline; still running\n",
    "2026-10-05 14:38:40,643 ivy_lsp.mcp.server WARNING: [INDEX-GRAPH-DEADLINE] RequirementGraph build passed its 600 s reporting deadline; still running\n",
    "2026-10-05 14:38:40,714 ivy_lsp.mcp.server WARNING: [MCP-PREWARM-FAILED] Pre-warming finished without: model (still running past its reporting deadline), graph (still running past its reporting deadline)\n",
    "2026-10-05 14:38:40,714 ivy_lsp.mcp.server WARNING: [MCP-PREWARM-FAILED] Pre-warming finished without: model (still running past its reporting deadline), graph (still running past its reporting deadline)\n",
]

_BUILDING = {"status": "building"}
_LATE = {"status": "building", "late": True}
_READY_SECTION = {"status": "ready"}


class TestModelSection:
    """What this session's MCP log says about its semantic model, read by token alone.

    ``building`` from the first ``[INDEX-PREWARM]`` (P2: the model cannot answer during the
    background load either), ``late`` from an ``[INDEX-MODEL-DEADLINE]`` no outcome has followed
    (P3), and READY over any later thread-level ``[MCP-PREWARM-FAILED]`` (P4).
    """

    @pytest.mark.parametrize(
        ("lines", "expected"),
        [
            (_LOG_0726, [_BUILDING] * 2 + [_LATE] * 5 + [_READY_SECTION] * 4),
            (_LOG_1355, [_BUILDING] * 2 + [_LATE] * 5 + [_READY_SECTION] * 5),
        ],
        ids=["0726-871s", "1355-1469s"],
    )
    def test_a_real_late_build_reads_building_then_late_then_ready(
        self, seed, owner, lines, expected
    ):
        owner(True)
        for k in range(1, len(lines) + 1):
            seed.log(ME, 4242, "".join(lines[:k]))
            ev = se.mcp_log(ME)
            got = se.model_section(ev)
            assert got == expected[k - 1], f"after line {k}: {lines[k - 1].strip()}"
            assert ev.model_late is (got == _LATE), f"model_late after line {k}"

    def test_the_threads_failure_before_the_landing_stays_late(self, seed, owner):
        """``_stage_outcome``'s other order, read from the code: the thread gives up on the model at
        its deadline and says so before the build lands.
        """
        owner(True)
        steps = [_STARTED, _MODEL_DEADLINE, _THREAD_FAILED_LATE, _MODEL_LATE, _MODEL_LANDED]
        expected = [_BUILDING, _LATE, _LATE, _LATE, _READY_SECTION]
        for k in range(1, len(steps) + 1):
            seed.log(ME, 4242, "".join(steps[:k]))
            assert se.model_section(se.mcp_log(ME)) == expected[k - 1], f"after step {k}"

    def test_a_rebuild_past_its_deadline_after_ready_is_late(self, seed, owner):
        """An ``ivy_index`` rebuild invalidates the model; a rebuild that misses its deadline is
        the one rebuild the tokens can show (P4).
        """
        seed.log(ME, 4242, _STARTED + _MODEL_READY + _DONE + _MODEL_DEADLINE)
        owner(True)
        assert se.model_section(se.mcp_log(ME)) == _LATE

    def test_a_late_build_that_fails_is_failed(self, seed, owner):
        seed.log(ME, 4242, _STARTED + _MODEL_DEADLINE + _MODEL_RAISED)
        owner(True)
        ev = se.mcp_log(ME)
        assert ev.model_late is False
        assert se.model_section(ev) == {"status": "failed"}

    def test_a_graph_deadline_is_not_the_models(self, seed, owner):
        seed.log(ME, 4242, _STARTED + _MODEL_READY + _GRAPH_DEADLINE)
        owner(True)
        assert se.model_section(se.mcp_log(ME)) == _READY_SECTION

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            (_STARTED + _MODEL_READY, _READY_SECTION),
            (_STARTED + _MODEL_FAILED + _THREAD_FAILED, {"status": "failed"}),
            (_STARTED, _BUILDING),
            (_SKIPPED, {"status": "off"}),
            (_STARTED + _DONE, {"status": "off"}),
            (_STARTED + _THREAD_FAILED, {"status": "off"}),
            (_STARTING + _READY, {"status": "starting"}),
            (_MODEL_SKIPPED + _STARTED, {"status": "off"}),
            (_STARTED + _MODEL_SKIPPED, {"status": "off"}),
            (_MODEL_SKIPPED + _GRAPH_SKIPPED + _SKIPPED, {"status": "off"}),
            (_MODEL_SKIPPED + _STARTED + _MODEL_LANDED, _READY_SECTION),
        ],
        ids=[
            "ready",
            "failed",
            "started",
            "skipped",
            "done-no-model",
            "thread-failed-no-model",
            "no-prewarm",
            "model-not-requested-graph-running",
            "model-not-requested-after-the-start-line",
            "both-not-requested",
            "a-model-built-later-is-ready",
        ],
    )
    def test_each_reading(self, seed, owner, text, expected):
        seed.log(ME, 4242, text)
        owner(True)
        assert se.model_section(se.mcp_log(ME)) == expected

    def test_a_dead_writers_log_is_unknown(self, seed, owner):
        seed.log(ME, 999999, _STARTED + _MODEL_READY)
        owner(False)
        assert se.model_section(se.mcp_log(ME)) == {"status": "unknown"}

    def test_no_log_is_unknown(self, seed):
        assert se.model_section(se.mcp_log(ME)) == {"status": "unknown"}


class TestModelStatus:
    """The phrase status the startup wait says on its line, shared with the section (ticket 52)."""

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            (_STARTED + _MODEL_READY, "ready"),
            (_STARTED + _MODEL_FAILED + _THREAD_FAILED, "failed"),
            (_STARTED, "building"),
            (_STARTED + _MODEL_DEADLINE + _THREAD_FAILED_LATE, "building"),
            (_STARTED + _MODEL_READY + _DONE + _MODEL_DEADLINE, "building"),
            (_SKIPPED, ""),
            (_STARTED + _DONE, ""),
            (_MODEL_SKIPPED + _STARTED, "off"),
            (_MODEL_SKIPPED + _GRAPH_SKIPPED + _SKIPPED, "off"),
            (_MODEL_SKIPPED + _STARTED + _MODEL_LANDED, "ready"),
        ],
        ids=[
            "ready",
            "failed",
            "started",
            "late",
            "late-rebuild",
            "skipped",
            "done-no-model",
            "model-not-requested-graph-running",
            "both-not-requested",
            "a-model-built-later-is-ready",
        ],
    )
    def test_model_status(self, seed, owner, text, expected):
        seed.log(ME, 4242, text)
        owner(True)
        assert se.model_status(se.mcp_log(ME)) == expected

    def test_a_dead_writers_log_is_empty(self, seed, owner):
        seed.log(ME, 999999, _MODEL_READY)
        owner(False)
        assert se.model_status(se.mcp_log(ME)) == ""


class TestMcpLogTail:
    def test_a_live_writers_tail(self, seed, owner):
        seed.log(ME, 4242, "".join(f"line {i}\n" for i in range(10)))
        owner(True)
        tail = se.mcp_log_tail(3, ME)
        assert tail.lines == ["line 7", "line 8", "line 9"]

    def test_a_dead_writers_tail_is_empty(self, seed, owner):
        """``health.py`` missed this gate until 2026-09-13: a dead server's errors were reported as
        the live one's.
        """
        seed.log(ME, 999999, "ERROR boom\n")
        owner(False)
        assert se.mcp_log_tail(5, ME).lines == []


# --- LSP log ----------------------------------------------------------------------------------


class TestLspLog:
    def test_the_last_indexed_line_from_a_live_writer(self, seed, owner):
        seed.log(ME, 4242, "Indexed 3 files\nnoise\nIndexed 12 of 12 files, 340 symbols\n", "lsp")
        owner(True)
        assert se.lsp_log(ME).indexed_line == "Indexed 12 of 12 files, 340 symbols"

    def test_both_words_must_be_on_one_line(self, seed, owner):
        """The wait once accepted the two words anywhere in the file; the stricter rule is kept."""
        seed.log(ME, 4242, "Indexed the workspace\n3 files opened\n", "lsp")
        owner(True)
        assert se.lsp_log(ME).indexed_line == ""

    def test_a_dead_writers_count_is_not_reported(self, seed, owner):
        seed.log(ME, 999999, "Indexed 9 files\n", "lsp")
        owner(False)
        ev = se.lsp_log(ME)
        assert ev.exists and not ev.readable and ev.indexed_line == ""


#: Two lines as the engine writes them (``ivy_lsp/core/indexer/workspace_indexer.py``, ticket 21).
_ENGINE_PROGRESS = (
    "2026-10-03 09:00:00,100 ivy_lsp.core.indexer.workspace_indexer INFO: [INDEX-PROGRESS] scan 646/646\n"
    "2026-10-03 09:00:01,200 ivy_lsp.core.indexer.workspace_indexer INFO: [INDEX-PROGRESS] merge 412/646\n"
)


class TestLspProgress:
    """The last ``[INDEX-PROGRESS] <phase> k/N`` of this session's LSP log (Statusline Repair ticket 21)."""

    def test_the_last_progress_line_from_a_live_writer(self, seed, owner):
        seed.log(ME, 4242, "noise\n" + _ENGINE_PROGRESS, "lsp")
        owner(True)
        assert se.lsp_log(ME).progress == ("merge", 412, 646)

    def test_no_progress_line_is_none(self, seed, owner):
        seed.log(ME, 4242, "INFO indexing...\n", "lsp")
        owner(True)
        assert se.lsp_log(ME).progress is None

    @pytest.mark.parametrize(
        "bad",
        [
            "[INDEX-PROGRESS] merge x/646",
            "[INDEX-PROGRESS] merge 700/646",
            "[INDEX-PROGRESS] merge 0/0",
            "[INDEX-PROGRESS] 500/646",
            "[INDEX-PROGRESS] wire 2/4",
        ],
    )
    def test_a_malformed_line_is_skipped_not_believed(self, seed, owner, bad):
        seed.log(ME, 4242, _ENGINE_PROGRESS + bad + "\n", "lsp")
        owner(True)
        assert se.lsp_log(ME).progress == ("merge", 412, 646)

    def test_a_dead_writers_progress_is_not_reported(self, seed, owner):
        seed.log(ME, 999999, _ENGINE_PROGRESS, "lsp")
        owner(False)
        assert se.lsp_log(ME).progress is None


def _ev(**kw) -> se.LspLogEvidence:
    fields = {"exists": True, "readable": True, "owner": "alive", "age_s": 1.0, "indexed_line": ""}
    fields.update(kw)
    return se.LspLogEvidence(**fields)


class TestLspSection:
    """The ``lsp`` Session section the evidence supports (ticket 21's P5), whole: 17's replace rule."""

    def test_no_log_of_this_session_is_not_started(self):
        assert se.lsp_section(_ev(exists=False, readable=False)) == {"status": "not started"}

    def test_only_borrowed_logs_is_unknown_not_not_started(self):
        """A log whose launcher borrowed the id (an LSP started before 61's join, or one whose record
        could not be read) may be a running LSP that cannot be attributed: ``unknown``, never the
        claim that nothing started.
        """
        ev = _ev(exists=False, readable=False, borrowed=True)
        assert se.lsp_section(ev) == {"status": "unknown"}

    def test_the_borrowed_flag_is_read_from_this_sessions_directory(self, seed):
        seed.log(ME, 301, f"[ivy-lsp] Session id resolved: {ME} (source: session file)\n", "lsp")
        assert se.lsp_log(ME).borrowed is True
        assert se.lsp_section(se.lsp_log(ME)) == {"status": "unknown"}

    def test_a_dead_owner_is_down(self):
        assert se.lsp_section(_ev(readable=False, owner="dead")) == {"status": "down"}

    def test_an_unreadable_log_is_unknown(self):
        assert se.lsp_section(_ev(readable=False)) == {"status": "unknown"}

    def test_an_indexed_line_is_ready_and_drops_the_counts(self):
        ev = _ev(indexed_line="Indexed 646 of 646 files", progress=("merge", 646, 646))
        assert se.lsp_section(ev) == {"status": "ready"}

    def test_progress_alone_is_indexing_with_counts(self):
        assert se.lsp_section(_ev(progress=("scan", 412, 646))) == {
            "status": "indexing",
            "indexing": {"phase": "scan", "done": 412, "total": 646},
        }

    def test_a_log_with_neither_is_starting(self):
        assert se.lsp_section(_ev()) == {"status": "starting"}

    def test_an_undetermined_owners_log_is_trusted(self):
        assert se.lsp_section(_ev(owner="unknown", progress=("scan", 1, 2)))["status"] == "indexing"

    def test_through_the_log(self, seed, owner):
        seed.log(ME, 4242, _ENGINE_PROGRESS, "lsp")
        owner(True)
        assert se.lsp_section(se.lsp_log(ME))["indexing"] == {
            "phase": "merge",
            "done": 412,
            "total": 646,
        }


class TestALaunchReadsOnlyItsOwnLspLogs:
    """Statusline Repair ticket 48, plan-time rulings P2 and P3 (user).

    A ``--resume`` keeps the session id, so since 61 joined the ``.lsp.json`` LSP to its session
    the previous launch's LSP log is this session's by name, and it read ``down`` until Claude
    Code relaunched the LSP (61's addendum, "known edge, not fixed"). A log born before this
    Claude Code process started is a previous launch's and counts as no log. The start is the
    hook's parent's record (``ClaudeLaunch`` files it under the test process's parent); with no
    record naming this session, every log counts, as before. MCP logs are 35's first look's.
    """

    AHEAD = 120.0

    def test_a_previous_launchs_dead_log_is_no_log(self, seed, owner, claude_launch):
        seed.log(ME, 999999, "Indexed 9 files\n", "lsp")
        owner(False)
        claude_launch.record(ME, time.time() + self.AHEAD)

        ev = se.lsp_log(ME)

        assert ev.exists is False
        assert se.lsp_section(ev) == {"status": "not started"}

    def test_a_previous_launchs_live_orphan_no_longer_reads_ready(self, seed, owner, claude_launch):
        seed.log(ME, 4242, "Indexed 9 files\n", "lsp")
        owner(True)
        claude_launch.record(ME, time.time() + self.AHEAD)

        assert se.lsp_section(se.lsp_log(ME)) == {"status": "not started"}

    def test_this_launchs_crashed_lsp_still_reads_down(self, seed, owner, claude_launch):
        seed.log(ME, 999999, "Indexed 9 files\n", "lsp")
        owner(False)
        claude_launch.record(ME, time.time() - self.AHEAD)

        assert se.lsp_section(se.lsp_log(ME)) == {"status": "down"}

    def test_this_launchs_log_is_read_past_the_previous_ones(self, seed, owner, monkeypatch):
        """``procStart`` has one-second resolution, so the start is patched in exactly here."""
        seed.log(ME, 999998, "Indexed 9 files\n", "lsp", ts="2026-10-05T120000")
        time.sleep(0.02)
        began = time.time()
        time.sleep(0.02)
        seed.log(ME, 4242, _ENGINE_PROGRESS, "lsp", ts="2026-10-05T110000")
        owner(True)
        monkeypatch.setattr(_session_module(), "claude_launch_start", lambda sid: began)

        assert se.lsp_log_path(ME).name == "ivy-lsp-2026-10-05T110000-4242.log"
        assert se.lsp_section(se.lsp_log(ME))["status"] == "indexing"

    def test_with_no_record_every_log_counts(self, seed, owner, claude_launch):
        seed.log(ME, 999999, "Indexed 9 files\n", "lsp")
        owner(False)

        assert se.lsp_section(se.lsp_log(ME)) == {"status": "down"}

    def test_a_record_naming_another_session_filters_nothing(self, seed, owner, claude_launch):
        seed.log(ME, 999999, "Indexed 9 files\n", "lsp")
        owner(False)
        claude_launch.record(PEER, time.time() + self.AHEAD)

        assert se.lsp_section(se.lsp_log(ME)) == {"status": "down"}

    def test_a_previous_launchs_borrowed_log_is_not_started_not_unknown(
        self, seed, claude_launch
    ):
        seed.log(ME, 301, f"[ivy-lsp] Session id resolved: {ME} (source: session file)\n", "lsp")
        claude_launch.record(ME, time.time() + self.AHEAD)

        ev = se.lsp_log(ME)

        assert ev.borrowed is False
        assert se.lsp_section(ev) == {"status": "not started"}

    def test_the_mcp_logs_are_not_filtered(self, seed, owner, claude_launch):
        seed.log(ME, 4242, "[MCP-READY] x\n")
        owner(True)
        claude_launch.record(ME, time.time() + self.AHEAD)

        assert se.mcp_log_path(ME) is not None
        assert se.mcp_log(ME).tools_registered is True


class TestSanitise:
    def test_controls_removed_whitespace_collapsed(self):
        assert se.sanitise("a\x1b[31mb\x00\r\n\tc") == "a[31mb c"

    def test_capped_with_an_ellipsis(self):
        out = se.sanitise("x" * 500)
        assert len(out) == se.QUOTED_LINE_CAP + 1 and out.endswith("…")


# --- the owner state (hook-tool-contract ticket 23, landed by 24) -------------------------------


class TestAnUndeterminedOwnersLogIsRead:
    """An owner ``ps`` cannot see is *undetermined*, not dead: the log is read and the evidence
    says ``owner="unknown"``, so each hook can apply its own rule (ticket 23's rulings 2-4).
    Until 24 the gate read such an owner as dead and the log was thrown away. Since Statusline
    Repair ticket 20 the owner is read from the session log's own name.
    """

    @pytest.fixture
    def owner_state(self, monkeypatch):
        def _set(state: str) -> None:
            monkeypatch.setattr(_session_module(), "pid_state", lambda pid: state)

        return _set

    @pytest.mark.parametrize(
        ("state", "readable"), [("alive", True), ("unknown", True), ("dead", False)]
    )
    def test_the_mcp_log_carries_its_owner(self, seed, owner_state, state, readable):
        seed.log(ME, 4242, _READY + _MODEL_READY)
        owner_state(state)
        ev = se.mcp_log(ME)
        assert (ev.owner, ev.readable) == (state, readable)
        assert (ev.model == "ready") is readable

    def test_a_missing_log_has_no_owner(self, seed):
        assert se.mcp_log(ME).owner == "none"

    def test_the_lsp_log_is_read_for_an_undetermined_owner(self, seed, owner_state):
        seed.log(ME, 4242, "Indexed 3 files\n", "lsp")
        owner_state("unknown")
        ev = se.lsp_log(ME)
        assert (ev.owner, ev.indexed_line) == ("unknown", "Indexed 3 files")

    def test_the_tail_keeps_an_undetermined_owners_lines(self, seed, owner_state):
        seed.log(ME, 4242, "ERROR boom\n")
        owner_state("unknown")
        tail = se.mcp_log_tail(5, ME)
        assert (tail.lines, tail.owner) == (["ERROR boom"], "unknown")


# --- Which Language Server is this session's ----------------------------------------------------

#: This session's id after a ``/clear``: a new session in the same Claude Code process.
AFTER_CLEAR = "33333333-aaaa-4bbb-8ccc-000000000003"


def _record_start(claude_launch, sid: str) -> str:
    """Seed this process's parent's record naming ``sid``; return the start it carries."""
    import json

    return json.loads(claude_launch.record(sid, time.time() - 600).read_text())["procStart"]


class TestTheLanguageServerIsThisProcesssOwn:
    """The ``lsp`` evidence is the log of the Language Server this Claude Code process started.

    A ``/clear`` starts a new session inside the same process, and that Language Server keeps
    logging into the earlier session's folder; its launcher leaves a pointer, keyed by the Claude
    Code process, that names the log. A Language Server Serena started logs into the session's
    folder too, with no launcher line in its head, and is not this session's.
    """

    def test_a_serena_started_log_is_no_log_of_this_session(self, seed, owner):
        seed.log(
            ME,
            300,
            f"Session id pinned: {ME} (source: IVY_SESSION_ID)\nIndexed 5 files\n",
            "lsp",
            launcher=False,
        )
        owner(True)
        assert se.lsp_log_path(ME) is None
        assert se.lsp_section(se.lsp_log(ME)) == {"status": "not started"}

    def test_a_launcher_written_log_is_read_past_a_newer_serena_one(self, seed, owner):
        mine = seed.log(ME, 300, "Indexed 1 files\n", "lsp", ts="2026-09-30T120000")
        seed.log(ME, 301, "Indexed 9 files\n", "lsp", ts="2026-09-30T130000", launcher=False)
        owner(True)
        assert se.lsp_log_path(ME) == mine
        assert se.lsp_log(ME).indexed_line == "Indexed 1 files"

    def test_borrowed_and_serena_logs_alone_read_unknown(self, seed):
        seed.log(ME, 300, f"[ivy-lsp] Session id resolved: {ME} (source: session file)\n", "lsp")
        seed.log(ME, 301, "Indexed 9 files\n", "lsp", ts="2026-09-30T130000", launcher=False)
        assert se.lsp_section(se.lsp_log(ME)) == {"status": "unknown"}

    def test_after_a_clear_the_pointer_names_the_earlier_sessions_log(
        self, seed, owner, claude_launch
    ):
        started = _record_start(claude_launch, AFTER_CLEAR)
        earlier = seed.log(ME, 300, "Indexed 7 files\n", "lsp")
        seed.pid(AFTER_CLEAR, 400)
        seed.pointer(os.getppid(), started, earlier)
        owner(True)
        assert se.lsp_log_path(AFTER_CLEAR) == earlier
        assert se.lsp_section(se.lsp_log(AFTER_CLEAR)) == {"status": "ready"}

    def test_a_pointer_written_for_another_process_start_is_ignored(
        self, seed, owner, claude_launch
    ):
        _record_start(claude_launch, AFTER_CLEAR)
        earlier = seed.log(ME, 300, "Indexed 7 files\n", "lsp")
        seed.pid(AFTER_CLEAR, 400)
        seed.pointer(os.getppid(), "Mon Jan  5 00:00:00 2026", earlier)
        owner(True)
        assert se.lsp_log_path(AFTER_CLEAR) is None
        assert se.lsp_section(se.lsp_log(AFTER_CLEAR)) == {"status": "not started"}

    def test_with_no_record_a_pointer_is_not_trusted(self, seed, owner, claude_launch):
        earlier = seed.log(ME, 300, "Indexed 7 files\n", "lsp")
        seed.pid(AFTER_CLEAR, 400)
        seed.pointer(os.getppid(), "Mon Oct  5 10:12:49 2026", earlier)
        owner(True)
        assert se.lsp_log_path(AFTER_CLEAR) is None

    def test_a_pointer_whose_log_is_gone_leaves_this_sessions_folder(
        self, seed, owner, claude_launch
    ):
        started = _record_start(claude_launch, AFTER_CLEAR)
        seed.pid(AFTER_CLEAR, 400)
        gone = seed.session_dir(ME) / "ivy-lsp-2026-09-30T120000-300.log"
        seed.pointer(os.getppid(), started, gone)
        mine = seed.log(AFTER_CLEAR, 500, "Indexed 2 files\n", "lsp")
        owner(True)
        assert se.lsp_log_path(AFTER_CLEAR) == mine

    def test_the_pointer_follows_the_runtime_directory(self, tmp_path, monkeypatch):
        monkeypatch.setenv("IVY_LSP_RUNTIME_DIR", str(tmp_path / "run"))
        assert se.lsp_pointer_path(WS, 4242) == tmp_path / "run" / f"ivy-lsp-{WS}-4242.pointer"
        assert se.lsp_pointers() == []
        seed_path = tmp_path / "run" / f"ivy-lsp-{WS}-4242.pointer"
        seed_path.parent.mkdir(parents=True)
        seed_path.write_text("procStart=Mon Oct  5 10:12:49 2026\nlog=/x/ivy-lsp-t-1.log\n")
        assert se.lsp_pointers() == [(seed_path, 4242)]
        # The start is read whitespace-normalised, as Claude Code's record is.
        assert se.read_lsp_pointer(seed_path) == se.LspPointer(
            "Mon Oct 5 10:12:49 2026", Path("/x/ivy-lsp-t-1.log")
        )


# --- The mcp Session section: evidence constructed as each writer hands it --------------------


def _pids(state: str) -> se.PidEvidence:
    """PID evidence in ``state``, its one file in the list that state names (none for ``none``)."""
    path = [f"/s/mcp-{WS}-{ME}-1.pid"]
    return se.PidEvidence(
        state,
        path if state == "alive" else [],
        path if state == "dead" else [],
        path if state == "unknown" else [],
    )


def _port(state: str) -> se.PortEvidence:
    return se.PortEvidence(state, None if state == "none" else f"/r/ivy-mcp-{WS}.port")


def _log(*, registered: bool = False, readable: bool = True, fatal: str = "") -> se.McpLogEvidence:
    """MCP log evidence as ``mcp_log`` builds it: content fields empty unless the log was read."""
    if not readable:
        return se.McpLogEvidence(True, False, "dead", 3.0, False, False, "", None, None)
    return se.McpLogEvidence(True, True, "alive", 3.0, True, registered, fatal, None, None)


class TestTheMcpSectionFromTheStartupWait:
    """What the startup wait hands: this launch's PID evidence, its MCP log, what it saw, a wait."""

    @pytest.mark.parametrize(
        ("saw", "expected"),
        [
            ("crashed", {"status": "down", "last_error": "crashed"}),
            ("died", {"status": "down", "last_error": "died"}),
            ("ready", {"status": "up"}),
        ],
    )
    @pytest.mark.parametrize("pids", [None, "alive", "dead", "unknown", "none"])
    @pytest.mark.parametrize("registered", [False, True])
    def test_what_the_wait_saw_decides_whatever_pid_evidence_is_handed(
        self, saw, expected, pids, registered
    ):
        """A wait that reached an outcome need not read its PID files.

        Checks 1 to 3 come before any PID check, so the value is the same with none handed.
        """
        evidence = None if pids is None else _pids(pids)
        log = _log(registered=registered)
        assert se.mcp_section(evidence, log=log, wait_saw=saw, waited=True) == expected

    def test_a_crash_the_wait_never_saw_is_not_read_from_its_log(self):
        """A ``[MCP-FATAL]`` in the log read after the wait was logged after its last look."""
        log = _log(registered=True, fatal="[MCP-FATAL] boom")
        assert se.mcp_section(None, log=log, waited=True) == {"status": "up"}
        log = _log(fatal="[MCP-FATAL] boom")
        assert se.mcp_section(_pids("alive"), log=log, waited=True) == {"status": "starting"}

    def test_tools_registered_in_a_readable_log_are_up_beside_a_dead_pid(self):
        """Owner-gated registration decides before the PID files: the log's owner is not dead."""
        value = se.mcp_section(_pids("dead"), log=_log(registered=True), waited=True)
        assert value == {"status": "up"}

    def test_an_unreadable_logs_registration_counts_for_nothing(self):
        log = se.McpLogEvidence(True, False, "dead", 3.0, False, True, "", None, None)
        value = se.mcp_section(_pids("dead"), log=log, waited=True)
        assert value == {"status": "down", "last_error": "died"}

    def test_a_live_pid_without_registered_tools_is_starting(self):
        value = se.mcp_section(_pids("alive"), log=_log(), waited=True)
        assert value == {"status": "starting"}

    def test_every_pid_file_dead_is_down_and_died(self):
        value = se.mcp_section(_pids("dead"), log=_log(), waited=True)
        assert value == {"status": "down", "last_error": "died"}

    def test_an_undetermined_liveness_is_unknown(self):
        assert se.mcp_section(_pids("unknown"), log=_log(), waited=True) == {"status": "unknown"}

    def test_nothing_after_a_wait_is_a_startup_timeout(self):
        value = se.mcp_section(_pids("none"), log=_log(readable=False), waited=True)
        assert value == {"status": "down", "last_error": "startup-timeout"}


class TestTheMcpSectionFromTheLivenessCheck:
    """What the liveness check hands: its PID evidence, the timed port, the call's registration."""

    def test_a_live_pid_with_the_calls_registration_is_up_and_timed(self):
        value = se.mcp_section(
            _pids("alive"), port=_port("reachable"), latency_ms=12, call_registered=True
        )
        assert value == {"status": "up", "latency_ms": 12}

    def test_a_live_pid_beside_a_refusing_port_is_up_untimed(self):
        value = se.mcp_section(_pids("alive"), port=_port("closed"), call_registered=True)
        assert value == {"status": "up"}

    def test_every_pid_file_dead_is_died_before_the_port_is_asked(self):
        value = se.mcp_section(
            _pids("dead"), port=_port("reachable"), latency_ms=5, call_registered=True
        )
        assert value == {"status": "down", "last_error": "died"}

    @pytest.mark.parametrize("pids", ["unknown", "none"])
    def test_with_no_pid_verdict_an_answering_port_is_up_and_timed(self, pids):
        value = se.mcp_section(
            _pids(pids), port=_port("reachable"), latency_ms=7, call_registered=True
        )
        assert value == {"status": "up", "latency_ms": 7}

    @pytest.mark.parametrize("pids", ["unknown", "none"])
    def test_the_calls_registration_alone_never_makes_a_refusing_port_up(self, pids):
        """A call over no readable PID file and a fresh refused port is a sidecar that refuses.

        The two kinds of registration: one ``tools_registered`` flag would have read it ``up``.
        """
        value = se.mcp_section(_pids(pids), port=_port("closed"), call_registered=True)
        assert value == {"status": "down", "last_error": "tcp-unreachable"}

    @pytest.mark.parametrize("port", ["stale", "none"])
    def test_an_undetermined_pid_with_no_port_verdict_is_unknown(self, port):
        value = se.mcp_section(_pids("unknown"), port=_port(port), call_registered=True)
        assert value == {"status": "unknown"}

    @pytest.mark.parametrize("port", ["stale", "none"])
    def test_nothing_without_a_wait_is_unknown_not_a_timeout(self, port):
        value = se.mcp_section(_pids("none"), port=_port(port), call_registered=True)
        assert value == {"status": "unknown"}


class TestTheMcpSectionsVocabulary:
    """The rule owns the statuses and the closed set of causes; every input reaches only those."""

    def test_the_rules_statuses_and_causes_are_closed(self):
        seen_status, seen_cause = set(), set()
        for pids in (None, "alive", "dead", "unknown", "none"):
            for port in (None, "reachable", "closed", "stale", "none"):
                for saw in (None, "ready", "crashed", "died"):
                    for registered in (False, True):
                        for flag in (False, True):
                            value = se.mcp_section(
                                None if pids is None else _pids(pids),
                                port=None if port is None else _port(port),
                                latency_ms=3,
                                log=_log(registered=registered),
                                wait_saw=saw,
                                waited=flag,
                                call_registered=flag,
                            )
                            seen_status.add(value["status"])
                            if "last_error" in value:
                                seen_cause.add(value["last_error"])
        assert seen_status == set(se.MCP_STATUSES)
        assert seen_cause == se.MCP_DOWN_CAUSES


# --- the engine line: which engine code this session's MCP server runs ------------------------

#: A made-up engine commit; the phrases name its first seven characters.
_COMMIT = "a1b2c3d" + "0" * 33

_PINNED = {"told": True, "mode": "pinned", "commit": _COMMIT, "uncommitted": 14}
_LIVE_OPTIN = {"told": True, "mode": "live-optin", "commit": _COMMIT, "uncommitted": 3}
_LIVE_FALLBACK = {
    "told": True,
    "mode": "live-fallback",
    "commit": _COMMIT,
    "uncommitted": 0,
    "snapshot_error": "git archive failed",
}
_UNRECOGNISED = {"told": True, "mode": "frozen", "commit": None, "uncommitted": None}
_NOT_TOLD = {"told": False}


def _engine_log_line(report: dict, message: str = "This server runs some engine code") -> str:
    """One ``[ENGINE]`` start-up line as the engine logs it through ``log_phase``.

    ``log_phase`` adds the ``call_id`` to the JSON tail; the reader drops it.
    """
    tail = json.dumps({**report, "call_id": "startup-1"})
    return f"2026-10-21 17:22:11,773 ivy_lsp INFO: [MIL:startup] [ENGINE] {message} | {tail}\n"


class TestTheEngineLine:
    """``mcp_log`` reads the engine's start-up line, in the same pass and behind the same owner gate
    as every other field: the last ``[ENGINE]`` line, its JSON tail cut to the five keys the
    phrase needs, and only when that JSON has a boolean ``told``.
    """

    @pytest.mark.parametrize(
        "report",
        [_PINNED, _LIVE_OPTIN, _LIVE_FALLBACK, _UNRECOGNISED, _NOT_TOLD],
        ids=["pinned", "live-optin", "live-fallback", "unrecognised", "not-told"],
    )
    def test_each_state_is_read_without_the_call_id(self, seed, owner, report):
        seed.log(ME, 4242, _STARTING + _engine_log_line(report) + _READY)
        owner(True)
        assert se.mcp_log(ME).engine == report

    def test_the_last_engine_line_is_the_one_read(self, seed, owner):
        seed.log(ME, 4242, _engine_log_line(_PINNED) + _READY + _engine_log_line(_LIVE_OPTIN))
        owner(True)
        assert se.mcp_log(ME).engine == _LIVE_OPTIN

    def test_a_bar_inside_the_snapshot_error_does_not_cut_the_json(self, seed, owner):
        """The error is quoted in the message too, so the line holds `` | `` before its JSON."""
        error = 'export | {"told": false} | exit 2'
        report = {**_LIVE_FALLBACK, "snapshot_error": error}
        message = f"This server runs the live engine tree after a failed snapshot export ({error})"
        seed.log(ME, 4242, _engine_log_line(report, message))
        owner(True)
        assert se.mcp_log(ME).engine == report

    def test_a_broken_json_tail_reads_no_engine(self, seed, owner):
        seed.log(ME, 4242, '[ENGINE] This server runs engine commit x | {"told": true, "mode": \n')
        owner(True)
        ev = se.mcp_log(ME)
        assert ev.readable and ev.engine is None

    def test_a_broken_last_line_is_not_replaced_by_an_earlier_one(self, seed, owner):
        seed.log(ME, 4242, _engine_log_line(_PINNED) + "[ENGINE] cut short | {\n")
        owner(True)
        assert se.mcp_log(ME).engine is None

    @pytest.mark.parametrize(
        "report", [{"told": "yes", "mode": "pinned"}, {"mode": "pinned", "commit": _COMMIT}]
    )
    def test_a_json_without_a_boolean_told_reads_no_engine(self, seed, owner, report):
        seed.log(ME, 4242, _engine_log_line(report))
        owner(True)
        assert se.mcp_log(ME).engine is None

    def test_a_log_with_no_engine_line_reads_none(self, seed, owner):
        seed.log(ME, 4242, _STARTING + _READY)
        owner(True)
        ev = se.mcp_log(ME)
        assert ev.readable and ev.engine is None

    def test_a_dead_owners_engine_line_is_not_read(self, seed, owner):
        seed.log(ME, 999999, _engine_log_line(_PINNED))
        owner(False)
        ev = se.mcp_log(ME)
        assert ev.exists and not ev.readable and ev.engine is None

    def test_an_undetermined_owners_engine_line_is_read(self, seed, monkeypatch):
        seed.log(ME, 4242, _engine_log_line(_PINNED))
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: "unknown")
        ev = se.mcp_log(ME)
        assert (ev.owner, ev.engine) == ("unknown", _PINNED)

    def test_its_text_is_sanitised(self, seed, owner):
        """The error reaches the model through both SessionStart hooks, like a quoted log line."""
        report = {**_LIVE_FALLBACK, "snapshot_error": "\x1b[31mdisk\r\nfull\x1b[0m"}
        seed.log(ME, 4242, _engine_log_line(report))
        owner(True)
        assert se.mcp_log(ME).engine["snapshot_error"] == "[31mdisk full[0m"


class TestEnginePhrase:
    """``engine_phrase`` owns the words both SessionStart hooks say about the engine code."""

    @pytest.mark.parametrize(
        ("engine", "phrase"),
        [
            (_PINNED, "pinned a1b2c3d (14 uncommitted engine file(s) not running)"),
            (
                {**_PINNED, "uncommitted": "unknown"},
                "pinned a1b2c3d (uncommitted engine files: unknown)",
            ),
            (
                {"told": True, "mode": "pinned", "commit": _COMMIT},
                "pinned a1b2c3d (uncommitted engine files: unknown)",
            ),
            (
                {**_PINNED, "uncommitted": True},
                "pinned a1b2c3d (uncommitted engine files: unknown)",
            ),
            (
                {**_PINNED, "commit": None},
                "pinned at an unknown commit (14 uncommitted engine file(s) not running)",
            ),
            (_LIVE_OPTIN, "LIVE by choice at a1b2c3d (3 uncommitted engine file(s) running)"),
            (
                {"told": True, "mode": "live-optin", "commit": None, "uncommitted": "unknown"},
                "LIVE by choice at an unknown commit (uncommitted engine files: unknown)",
            ),
            (
                _LIVE_FALLBACK,
                (
                    "LIVE (snapshot failed: git archive failed) at a1b2c3d "
                    "(0 uncommitted engine file(s) running)"
                ),
            ),
            (
                {"told": True, "mode": "live-fallback", "commit": None},
                (
                    "LIVE (snapshot failed: reason not reported) at an unknown commit "
                    "(uncommitted engine files: unknown)"
                ),
            ),
            (_UNRECOGNISED, "told an unrecognised mode 'frozen'"),
            ({"told": True, "commit": _COMMIT, "uncommitted": 1}, "told without a mode"),
            ({"told": True, "mode": None, "commit": _COMMIT}, "told without a mode"),
            (_NOT_TOLD, "not told (started without the launcher's engine variables)"),
        ],
        ids=[
            "pinned",
            "pinned-count-unknown",
            "pinned-count-missing",
            "pinned-count-not-a-number",
            "pinned-commit-missing",
            "live-optin",
            "live-optin-nothing-known",
            "live-fallback",
            "live-fallback-no-reason",
            "unrecognised",
            "told-mode-missing",
            "told-mode-null",
            "not-told",
        ],
    )
    def test_each_state_has_its_words(self, engine, phrase):
        assert se.engine_phrase(engine) == phrase
