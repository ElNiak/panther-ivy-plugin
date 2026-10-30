"""``mcp/health.py`` records this session's own server in this session's file.

Statusline Repair map, ticket 19, landing ticket 10's rulings for the liveness
writer (W3):

- **Q1/Q9** -- the ``mcp`` Session section is written to this session's
  ``statusline-session.json`` in its Session folder, so two sessions of one
  workspace keep two answers; until 19 it went to the workspace-wide ``default`` partition and
  the last session to call a tool decided every bar.
- **Q3** -- when neither tier decides (no PID file of this session's server whose
  liveness could be read, and no port file for the TCP check) the hook records
  ``unknown``, not ``up``, and its line says so.
- **Q4, plan-time P3** -- whenever this workspace's port file exists the hook
  times one connect to the sidecar and records ``latency_ms`` beside ``up``;
  Tier 1 still decides liveness, and no port file (stdio) means no latency.

Statusline Repair ticket 60 (plan-time ruling P1) adds the failed check's own
line: it names the failure, its cause in words, the ``last_error`` token it
records and the breaker's strike count. Until 60 it read ``0 recent errors``
while the hook recorded ``down``, and only the model's hint said the check failed.

Driven in-process with ``pid_state`` patched, because a sandboxed ``ps`` reads
every PID as undetermined.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import socket
import sys
import time
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import lib.server_evidence as se  # noqa: E402
import lib.statusline_cache as sc  # noqa: E402

HEALTH = SCRIPTS / "mcp" / "health.py"
SID = "health-own-session"
PEER = "health-peer-session"


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "panther_ivy"
    (root / "protocol-testing").mkdir(parents=True)
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(root))
    return root


@pytest.fixture
def run_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The engine's runtime directory, where this workspace's port file lives."""
    run = tmp_path / "run"
    run.mkdir()
    monkeypatch.setenv("IVY_LSP_RUNTIME_DIR", str(run))
    return run


@pytest.fixture
def listening_port() -> Iterator[int]:
    """A localhost port that accepts connections for the test's length."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen(8)
        yield server.getsockname()[1]


def _closed_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _load(monkeypatch: pytest.MonkeyPatch, states: dict[int, str]):
    monkeypatch.delitem(sys.modules, "cmh_session", raising=False)
    spec = importlib.util.spec_from_file_location("cmh_session", str(HEALTH))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(
        importlib.import_module("lib.hook_utils.session"), "pid_state", lambda pid: states[pid]
    )
    return mod


def _call(mod, monkeypatch: pytest.MonkeyPatch, capsys, sid: str) -> dict:
    payload = {"session_id": sid, "hook_event_name": "PreToolUse"}
    monkeypatch.setattr(mod, "read_stdin", lambda: payload)
    mod.main()
    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    return json.loads(lines[-1])


def _line(out: dict) -> str:
    """The hook's own line, without the in-process ledger warning or the size suffix.

    Driven in-process, the injection ledger cannot see the payload (``read_stdin``
    is patched), so its ``WARN: … | `` leads the line; a line whose envelope also
    carries model context ends `` -> model <size>``. Neither is the hook's wording.
    The write-result check's warning is never stripped (Statusline Repair ticket 39,
    plan-time ruling P2): a case whose line carries it fails here.
    """
    message = out["systemMessage"]
    if message.startswith("WARN:") and " | " in message:
        block, message = message.split(" | ", 1)
        assert sc.UNREAD_WRITE_MARK not in block, block
    return re.sub(r" -> model .*$", "", message)


def _mcp(ws: Path, sid: str = SID) -> dict:
    return json.loads(sc.session_path_for(str(ws), sid).read_text())["mcp"]


class TestLatency:
    def test_a_live_server_with_an_answering_sidecar_records_its_latency(
        self, ws, run_dir, listening_port, server_evidence_seeds, monkeypatch, capsys
    ):
        server_evidence_seeds.pid(SID, 101)
        port_file = run_dir / f"ivy-mcp-{server_evidence_seeds.WS_HASH}.port"
        port_file.write_text(str(listening_port))
        mod = _load(monkeypatch, {101: "alive"})

        out = _call(mod, monkeypatch, capsys, SID)

        mcp = _mcp(ws)
        assert mcp["status"] == "up"
        assert isinstance(mcp["latency_ms"], int) and mcp["latency_ms"] >= 1
        path = sc.session_path_for(str(ws), SID)
        assert _line(out) == f"[ivy-health] OK; recorded mcp status to {path}"

    def test_a_live_server_with_no_port_file_records_no_latency(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        server_evidence_seeds.pid(SID, 101)
        mod = _load(monkeypatch, {101: "alive"})

        _call(mod, monkeypatch, capsys, SID)

        assert _mcp(ws) == {
            "status": "up",
            "last_checked_at": _mcp(ws)["last_checked_at"],
        }

    def test_a_refusing_sidecar_leaves_a_live_server_up_without_latency(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        """Tier 1 decides liveness; the port is consulted only for the time."""
        server_evidence_seeds.pid(SID, 101)
        port_file = run_dir / f"ivy-mcp-{server_evidence_seeds.WS_HASH}.port"
        port_file.write_text(str(_closed_port()))
        mod = _load(monkeypatch, {101: "alive"})

        _call(mod, monkeypatch, capsys, SID)

        mcp = _mcp(ws)
        assert mcp["status"] == "up"
        assert "latency_ms" not in mcp

    def test_a_reachable_sidecar_after_an_undetermined_tier_one_records_latency(
        self, ws, run_dir, listening_port, server_evidence_seeds, monkeypatch, capsys
    ):
        server_evidence_seeds.pid(SID, 101)
        port_file = run_dir / f"ivy-mcp-{server_evidence_seeds.WS_HASH}.port"
        port_file.write_text(str(listening_port))
        mod = _load(monkeypatch, {101: "unknown"})

        _call(mod, monkeypatch, capsys, SID)

        mcp = _mcp(ws)
        assert mcp["status"] == "up"
        assert mcp["latency_ms"] >= 1


class TestUnknownWhenNeitherTierDecides:
    def test_no_pid_file_and_no_port_file_records_unknown(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        mod = _load(monkeypatch, {})

        out = _call(mod, monkeypatch, capsys, SID)

        assert _mcp(ws)["status"] == "unknown"
        path = sc.session_path_for(str(ws), SID)
        assert _line(out) == (
            "[ivy-health] liveness unknown (no PID file or port file of this "
            f"session's server); recorded mcp status to {path}"
        )

    def test_a_blind_ps_and_no_port_file_records_unknown_and_says_why(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        server_evidence_seeds.pid(SID, 101)
        mod = _load(monkeypatch, {101: "unknown"})

        out = _call(mod, monkeypatch, capsys, SID)

        assert _mcp(ws)["status"] == "unknown"
        assert _line(out).startswith(
            "[ivy-health] liveness unknown (Tier 1 undetermined; no port file "
            "for the TCP check); recorded mcp status to "
        )
        context = out["hookSpecificOutput"]["additionalContext"]
        # The wire probe health-liveness-unknown matches this phrase.
        assert "liveness undetermined" in context
        assert "The TCP check decided" not in context
        # The PID file whose liveness could not be read is kept.
        assert (
            server_evidence_seeds.session_dir(SID)
            / f"mcp-{server_evidence_seeds.WS_HASH}-{SID}-101.pid"
        ).exists()


# What the line says when the call meets a recorded ``down`` and keeps it.
KEPT = "mcp left down (no evidence of life since it was recorded)"


def _seed_down(ws: Path) -> dict:
    outcome = sc.update_session_section(
        str(ws), SID, "mcp", {"status": "down", "last_error": "tcp-unreachable"}
    )
    assert outcome.written, outcome
    return _mcp(ws)


class TestARecordedDownIsKept:
    """A recorded ``down`` stays until there is evidence of life.

    When neither tier decides, the hook writes nothing over a ``down``: the record keeps
    its ``last_error`` and its time, so the heal can still tell a newer server from the
    one that died. Any other record is written ``unknown``. The call is allowed and the
    breaker is reset, as on any allowed call.
    """

    def test_a_dead_server_then_no_evidence_keeps_the_down_and_resets_the_breaker(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        """A failed relaunch's shape: a dead PID file, then a call that finds no file at all."""
        server_evidence_seeds.pid(SID, 101)
        mod = _load(monkeypatch, {101: "dead"})
        _call(mod, monkeypatch, capsys, SID)
        recorded = _mcp(ws)
        assert recorded["status"] == "down"
        payload = {"session_id": SID, "hook_event_name": "PreToolUse"}
        assert mod.mcp_failure_count(payload) == 1

        out = _call(mod, monkeypatch, capsys, SID)

        assert _mcp(ws) == recorded
        assert _line(out) == (
            "[ivy-health] liveness unknown (no PID file or port file of this "
            f"session's server); {KEPT}"
        )
        assert mod.mcp_failure_count(payload) == 0
        assert "permissionDecision" not in json.dumps(out)

    def test_an_undetermined_pid_file_keeps_a_recorded_down_and_the_hint_says_so(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        recorded = _seed_down(ws)
        server_evidence_seeds.pid(SID, 101)
        mod = _load(monkeypatch, {101: "unknown"})

        out = _call(mod, monkeypatch, capsys, SID)

        assert _mcp(ws) == recorded
        assert _line(out) == (
            "[ivy-health] liveness unknown (Tier 1 undetermined; no port file for the "
            f"TCP check); {KEPT}"
        )
        context = out["hookSpecificOutput"]["additionalContext"]
        # The wire probe health-liveness-unknown matches this phrase.
        assert "liveness undetermined" in context
        assert "keeps the recorded down" in context
        assert "records the server as unknown" not in context

    def test_a_live_pid_file_replaces_a_recorded_down_with_up(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        """Evidence of life is what ends a kept ``down``: the first tier finds it here."""
        _seed_down(ws)
        server_evidence_seeds.pid(SID, 101)
        mod = _load(monkeypatch, {101: "alive"})

        out = _call(mod, monkeypatch, capsys, SID)

        assert _mcp(ws) == {
            "status": "up",
            "last_checked_at": _mcp(ws)["last_checked_at"],
        }
        path = sc.session_path_for(str(ws), SID)
        assert _line(out) == f"[ivy-health] OK; recorded mcp status to {path}"

    def test_an_answering_sidecar_replaces_a_recorded_down_with_up(
        self, ws, run_dir, listening_port, server_evidence_seeds, monkeypatch, capsys
    ):
        """The TCP check is evidence of life too, when ``ps`` could not judge the PID file."""
        _seed_down(ws)
        server_evidence_seeds.pid(SID, 101)
        port_file = run_dir / f"ivy-mcp-{server_evidence_seeds.WS_HASH}.port"
        port_file.write_text(str(listening_port))
        mod = _load(monkeypatch, {101: "unknown"})

        _call(mod, monkeypatch, capsys, SID)

        assert _mcp(ws)["status"] == "up"
        assert "last_error" not in _mcp(ws)

    @pytest.mark.parametrize(
        "section",
        [
            {"status": "up"},
            {"status": "unknown"},
            {"status": "starting", sc.PROVISIONAL: True},
        ],
        ids=["up", "unknown", "provisional-starting"],
    )
    def test_any_other_record_is_written_unknown(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys, section
    ):
        assert sc.update_session_section(str(ws), SID, "mcp", section).written
        mod = _load(monkeypatch, {})

        out = _call(mod, monkeypatch, capsys, SID)

        written = _mcp(ws)
        assert written["status"] == "unknown"
        assert sc.PROVISIONAL not in written
        path = sc.session_path_for(str(ws), SID)
        assert _line(out) == (
            "[ivy-health] liveness unknown (no PID file or port file of this "
            f"session's server); recorded mcp status to {path}"
        )

    def test_the_heal_still_clears_a_kept_down_once_a_newer_server_lives(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        """The kept record keeps its time, so a relaunched server is newer than it."""
        from lib.mcp_heal import heal_mcp_section

        recorded = _seed_down(ws)
        states: dict[int, str] = {}
        mod = _load(monkeypatch, states)
        _call(mod, monkeypatch, capsys, SID)
        assert _mcp(ws) == recorded
        recorded_at = datetime.fromisoformat(recorded["last_checked_at"]).timestamp()
        relaunched = server_evidence_seeds.pid(SID, 202)
        os.utime(relaunched, (recorded_at + 5, recorded_at + 5))
        states[202] = "alive"

        heal = heal_mcp_section(SID)

        assert heal.declined is None
        assert heal.write is not None and heal.write.written
        assert _mcp(ws)["status"] == "up"


class TestEachSessionRecordsItsOwnServer:
    def test_two_sessions_one_server_dead_each_file_holds_its_own(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        """The ticket's two-session case: one workspace, two sessions, two answers."""
        server_evidence_seeds.pid(SID, 101)
        server_evidence_seeds.pid(PEER, 202)
        mod = _load(monkeypatch, {101: "alive", 202: "dead"})

        _call(mod, monkeypatch, capsys, SID)
        _call(mod, monkeypatch, capsys, PEER)

        assert _mcp(ws, SID)["status"] == "up"
        assert _mcp(ws, PEER) == {
            "status": "down",
            "last_error": "died",
            "last_checked_at": _mcp(ws, PEER)["last_checked_at"],
        }
        default = sc.cache_path_for(str(ws), "default")
        assert not default.exists(), "a server's status reached the workspace-wide file"


# The model's hint on a failed check. The wire probe case `mcp-pretooluse-after-mcp-death`
# matches its opening words, and `test_wire_probe_cli.py` pins that token, so ticket 60
# leaves it as it was.
FAILED_HINT = (
    "MCP liveness check failed. If this persists, ask the user to run "
    "/mcp to reconnect the Ivy MCP server."
)

# The model's hint over a refused sidecar port, which takes no strike: the server runs the call
# without the sidecar. The wire probe case `mcp-health-refused-port-no-strike` matches its words.
REFUSED_PORT_HINT = (
    "This workspace's MCP sidecar port refuses connections, so this session's MCP server "
    "runs the call itself instead of delegating it. A refused port is not counted as a "
    "strike toward the breaker."
)


class TestAFailedCheckIsNamedOnItsLine:
    """Statusline Repair ticket 60: the user's line says the liveness check failed, and why.

    A refusing sidecar is driven beside a PID file whose liveness cannot be read: such a
    file is never unlinked, and its name carries the workspace hash the port file is
    looked up by. That check records ``down`` and takes no strike. The strikes to the
    deny are driven on the dead-server path, with a fresh dead PID file before each
    call, because each strike unlinks the file it found; a refused port meets a count
    already at the ceiling and is still denied.
    """

    DEAD = "[ivy-health] liveness check FAILED: this session's MCP server process is dead"
    REFUSED = (
        "[ivy-health] liveness check FAILED: this workspace's MCP sidecar port "
        "refuses connections"
    )

    @staticmethod
    def _refusing_sidecar(run_dir: Path, seeds) -> None:
        seeds.pid(SID, 101)
        (run_dir / f"ivy-mcp-{seeds.WS_HASH}.port").write_text(str(_closed_port()))

    def test_a_dead_server_process_is_named_with_its_strike(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        """What a crash leaves: the line names the dead process, and the hint is unchanged."""
        server_evidence_seeds.pid(SID, 101)
        mod = _load(monkeypatch, {101: "dead"})

        out = _call(mod, monkeypatch, capsys, SID)

        path = sc.session_path_for(str(ws), SID)
        assert _line(out) == (
            f"{self.DEAD} (died; strike 1 of 3); "
            f"recorded mcp status to {path}"
        )
        assert _mcp(ws)["last_error"] == "died"
        assert out["hookSpecificOutput"]["additionalContext"] == FAILED_HINT
        assert "permissionDecision" not in json.dumps(out)

    PAYLOAD = {"session_id": SID, "hook_event_name": "PreToolUse"}

    def _dead_server_calls(self, mod, monkeypatch, capsys, seeds, n: int) -> list[dict]:
        """``n`` calls, each meeting a fresh dead PID file of this session."""
        outs = []
        for pid in range(201, 201 + n):
            seeds.pid(SID, pid)
            outs.append(_call(mod, monkeypatch, capsys, SID))
        return outs

    def test_a_dead_server_counts_its_strikes_to_the_deny(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        """Strikes 1 and 2 are allowed and numbered; the third says it is denied, and is."""
        mod = _load(monkeypatch, {201: "dead", 202: "dead", 203: "dead"})

        first, second, third = self._dead_server_calls(
            mod, monkeypatch, capsys, server_evidence_seeds, 3
        )

        recorded = f"recorded mcp status to {sc.session_path_for(str(ws), SID)}"
        assert _line(first) == f"{self.DEAD} (died; strike 1 of 3); {recorded}"
        assert _line(second) == f"{self.DEAD} (died; strike 2 of 3); {recorded}"
        assert _line(third) == (
            f"{self.DEAD} (died; 3 consecutive failures, call denied); {recorded}"
        )
        assert "permissionDecision" not in json.dumps(first)
        assert "permissionDecision" not in json.dumps(second)
        assert third["hookSpecificOutput"]["permissionDecision"] == "deny"

    def test_a_refusing_sidecar_takes_no_strike(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        """Three calls over a refused port are allowed, and none takes a strike.

        Each records ``down`` and says why no strike was taken, and the model is told the
        call runs without the sidecar.
        """
        self._refusing_sidecar(run_dir, server_evidence_seeds)
        mod = _load(monkeypatch, {101: "unknown"})

        outs = [_call(mod, monkeypatch, capsys, SID) for _ in range(3)]

        recorded = f"recorded mcp status to {sc.session_path_for(str(ws), SID)}"
        for out in outs:
            assert _line(out) == (
                f"{self.REFUSED} (tcp-unreachable; no strike for a refused port, "
                f"0 of 3 recorded); {recorded}"
            )
            assert "permissionDecision" not in json.dumps(out)
            assert out["hookSpecificOutput"]["additionalContext"] == REFUSED_PORT_HINT
        assert mod.mcp_failure_count(self.PAYLOAD) == 0
        assert _mcp(ws)["last_error"] == "tcp-unreachable"

    def test_a_refused_port_leaves_the_count_as_it_stands(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        """Two strikes from a dead server stay two: a refused port neither adds nor resets."""
        self._refusing_sidecar(run_dir, server_evidence_seeds)
        mod = _load(monkeypatch, {101: "unknown"})
        mod.bump_mcp_failures(self.PAYLOAD)
        mod.bump_mcp_failures(self.PAYLOAD)

        out = _call(mod, monkeypatch, capsys, SID)

        assert _line(out).startswith(
            f"{self.REFUSED} (tcp-unreachable; no strike for a refused port, "
            "2 of 3 recorded); "
        )
        assert mod.mcp_failure_count(self.PAYLOAD) == 2
        assert "permissionDecision" not in json.dumps(out)

    def test_a_count_at_the_ceiling_still_denies_over_a_refused_port(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        """No strike is taken, and the count already standing at the ceiling still denies."""
        self._refusing_sidecar(run_dir, server_evidence_seeds)
        mod = _load(monkeypatch, {101: "unknown"})
        for _ in range(3):
            mod.bump_mcp_failures(self.PAYLOAD)

        out = _call(mod, monkeypatch, capsys, SID)

        recorded = f"recorded mcp status to {sc.session_path_for(str(ws), SID)}"
        assert _line(out) == (
            f"{self.REFUSED} (tcp-unreachable; no strike for a refused port, "
            f"3 consecutive failures recorded, call denied); {recorded}"
        )
        assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert mod.mcp_failure_count(self.PAYLOAD) == 3

    def test_the_ceiling_on_the_line_is_the_breakers_own(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        """A raised threshold moves the line and the deny together."""
        mod = _load(monkeypatch, {201: "dead", 202: "dead", 203: "dead"})
        monkeypatch.setattr(mod, "MAX_CONSECUTIVE_MCP_FAILURES", 4)

        outs = self._dead_server_calls(mod, monkeypatch, capsys, server_evidence_seeds, 3)

        assert _line(outs[2]).startswith(f"{self.DEAD} (died; strike 3 of 4); ")
        assert "permissionDecision" not in json.dumps(outs[2])

    def test_recent_errors_follow_the_failure_when_there_are_some(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        """Counted after the failure, and still marked when the log's owner is undetermined.

        Only this path can show them: a log whose owner is definitely dead is not read.
        """
        self._refusing_sidecar(run_dir, server_evidence_seeds)
        floor = se.mcp_pid_start_time(SID)
        assert floor is not None
        after = datetime.fromtimestamp(floor + 60).strftime("%Y-%m-%d %H:%M:%S,000")
        server_evidence_seeds.log(SID, 101, f"{after} ivy_lsp.mcp.tools ERROR: boom\n")
        mod = _load(monkeypatch, {101: "unknown"})

        out = _call(mod, monkeypatch, capsys, SID)

        path = sc.session_path_for(str(ws), SID)
        assert _line(out) == (
            f"{self.REFUSED} (tcp-unreachable; no strike for a refused port, 0 of 3 recorded); "
            "1 recent errors (0 crashes / 0 timeouts / 0 connection / 1 other) "
            f"(log owner undetermined); recorded mcp status to {path}"
        )

    def test_a_strike_that_was_not_kept_is_not_numbered(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        """``bump_mcp_failures`` answers 0 when its write was not applied."""
        server_evidence_seeds.pid(SID, 201)
        mod = _load(monkeypatch, {201: "dead"})
        monkeypatch.setattr(mod, "bump_mcp_failures", lambda hook_input: 0)

        out = _call(mod, monkeypatch, capsys, SID)

        assert _line(out).startswith(f"{self.DEAD} (died; strike not counted); ")
        assert "permissionDecision" not in json.dumps(out)

    def test_a_token_with_no_words_is_named_by_its_token(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        """A token nothing words still yields a line: the breaker must not crash open.

        The rule's value is the hook's input, so a cause the rule might come to return is handed
        through it.
        """
        mod = _load(monkeypatch, {})
        monkeypatch.setattr(
            mod.server_evidence,
            "mcp_section",
            lambda *args, **kwargs: {"status": "down", "last_error": "probe-token"},
        )

        out = _call(mod, monkeypatch, capsys, SID)

        path = sc.session_path_for(str(ws), SID)
        assert _line(out) == (
            "[ivy-health] liveness check FAILED (probe-token; strike 1 of 3); "
            f"recorded mcp status to {path}"
        )
        assert out["hookSpecificOutput"]["additionalContext"] == FAILED_HINT


class TestTheStalePortUnlink:
    """The liveness check's removal of a stale port file.

    Stale is older than ``STALE_PORT_AGE_S`` by the file's own mtime, its port refusing. The
    check reads the port when Tier 1 is undetermined.
    """

    @staticmethod
    def _stale_port_file(run_dir: Path, seeds) -> Path:
        seeds.pid(SID, 101)
        port_file = run_dir / f"ivy-mcp-{seeds.WS_HASH}.port"
        port_file.write_text(str(_closed_port()))
        old_ns = time.time_ns() - (se.STALE_PORT_AGE_S + 60) * 1_000_000_000
        os.utime(port_file, ns=(old_ns, old_ns))
        return port_file

    def test_an_unchanged_stale_port_file_is_removed(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        """Nothing rewrote it after the read, so it goes."""
        port_file = self._stale_port_file(run_dir, server_evidence_seeds)
        mod = _load(monkeypatch, {101: "unknown"})

        _call(mod, monkeypatch, capsys, SID)

        assert not port_file.exists()

    @staticmethod
    def _rewrite_after_the_read(mod, monkeypatch: pytest.MonkeyPatch, rewrite) -> None:
        """Run ``rewrite`` on the port file between the reading and the hook's unlink."""
        read = mod.server_evidence.sidecar_port

        def read_then_rewrite(session_id: str):
            evidence = read(session_id)
            rewrite(Path(evidence.port_file))
            return evidence

        monkeypatch.setattr(mod.server_evidence, "sidecar_port", read_then_rewrite)

    def test_a_port_file_rewritten_with_another_port_is_kept(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        """A new host wrote its own port. Its mtime is put back, so only the port tells."""
        port_file = self._stale_port_file(run_dir, server_evidence_seeds)
        other = "1" if port_file.read_text() != "1" else "2"
        mod = _load(monkeypatch, {101: "unknown"})

        def rewrite(path: Path) -> None:
            before = path.stat()
            path.write_text(other)
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))

        self._rewrite_after_the_read(mod, monkeypatch, rewrite)
        _call(mod, monkeypatch, capsys, SID)

        assert port_file.read_text() == other

    def test_a_port_file_rewritten_with_the_same_port_is_kept(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        """The new host got the very port that refused; its write moved the mtime."""
        port_file = self._stale_port_file(run_dir, server_evidence_seeds)
        written = port_file.read_text()
        mod = _load(monkeypatch, {101: "unknown"})

        def rewrite(path: Path) -> None:
            path.write_text(written)
            now = time.time_ns()
            os.utime(path, ns=(now, now))

        self._rewrite_after_the_read(mod, monkeypatch, rewrite)
        _call(mod, monkeypatch, capsys, SID)

        assert port_file.read_text() == written


_RECORDS = PLUGIN_ROOT / "tests" / "fixtures" / "mcp_log_records"
_HEADER_TIME = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3}")


class TestRecentErrorsAreLogRecords:
    """The line counts log records at ERROR or CRITICAL, never a line that quotes the words.

    A record of the engine's log is a timestamped header line, ``<date> <time>,<ms> <logger>
    <LEVEL>: <message>``, and the untimestamped lines under it, such as a traceback. A record
    counts once, and only when its level is ERROR or CRITICAL: a CRITICAL record is a crash, and
    an ERROR record is a timeout, a connection error or other by its header message's words
    alone. Lines with no header above them in the tail count nothing, and the PID-start floor
    keeps or drops a record whole, by its header's time.

    Each case's tail is a fixture under ``fixtures/mcp_log_records/``, copied byte for byte from a
    real log (one copy of a record the launcher wrote twice):

    - ``dump_catalog_reply.log``: ``ivy-mcp-2026-10-24T095030-81152.log:559``, the MCP client's
      DEBUG dump of the sidecar's tool catalog, which quotes ``ERROR`` and ``traceback``. The
      client logs the sidecar's whole replies at DEBUG, so the line read such a dump as a crash
      over a healthy server;
    - ``dump_status_error.log``: the same log's ``:1057``, a DEBUG dump of a reply carrying
      ``'status': 'ERROR'``;
    - ``warning_sidecar_error.log``: ``ivy-mcp-2026-10-05T132559-92580.log:925``, a WARNING
      ``[SIDECAR-ERROR]``, after which the call ran locally;
    - ``warning_with_traceback.log``: ``ivy-mcp-2026-10-06T072735-46404.log:1640-1654``, a WARNING
      with its traceback;
    - ``error_timed_out.log``: ``ivy-mcp-2026-10-23T155149-94554.log:1104``, an ERROR ``MCP tool …
      timed out``;
    - ``error_chained_from_a_timeout_staged.log``: staged, not observed. No real ERROR record
      carries a timeout or connection word only below its header, so this one was produced by
      the engine's own ``safe_tool`` handler ("Unhandled exception in MCP tool …", logged with its
      traceback by the engine's file handler) on a tool whose error is chained from the
      TimeoutError that ``asyncio.timeout`` raises: its traceback names asyncio's ``timeouts.py``,
      its header does not;
    - ``critical_mcp_fatal.log``: lines 8-16 of the log ivy-lsp's
      ``tests/test_mcp_mode_restarts.py::test_a_group_of_other_errors_ends_the_process_at_once``
      writes, the engine's ``[MCP-FATAL] Ivy MCP server crashed`` record with its traceback (no
      production log holds a CRITICAL record);
    - ``tail_starting_mid_record.log``: ``ivy-mcp-2026-10-28T102643-22450.log:533-582``, a 50-line
      window whose first lines are the traceback of an ERROR record whose header falls outside it;
    - ``launcher_traceback.log``: ``ivy-mcp-2026-10-08T145132-59875.log:1-3``, the launcher's own
      ``[ivy-mcp] Traceback`` output, written before the engine's first record.
    """

    @staticmethod
    def _seed(seeds, text: str, floor_offset: float = -60.0) -> None:
        """Seed this session's live server with ``text`` as its log.

        The PID file is dated ``floor_offset`` seconds from the log's first header, so by default
        the floor falls before every record of the tail; a log with no header keeps the file's
        own time, as nothing in it is a record.
        """
        pid_file = seeds.pid(SID, 101)
        for line in text.splitlines():
            stamp = _HEADER_TIME.match(line)
            if stamp:
                floor = (
                    datetime.strptime(stamp.group(0), "%Y-%m-%d %H:%M:%S,%f").timestamp()
                    + floor_offset
                )
                os.utime(pid_file, (floor, floor))
                break
        seeds.log(SID, 101, text)

    @pytest.mark.parametrize(
        ("fixture", "errors"),
        [
            ("dump_catalog_reply.log", None),
            ("dump_status_error.log", None),
            ("warning_sidecar_error.log", None),
            ("warning_with_traceback.log", None),
            (
                "error_timed_out.log",
                "1 recent errors (0 crashes / 1 timeouts / 0 connection / 0 other)",
            ),
            (
                "error_chained_from_a_timeout_staged.log",
                "1 recent errors (0 crashes / 0 timeouts / 0 connection / 1 other)",
            ),
            (
                "critical_mcp_fatal.log",
                "1 recent errors (1 crashes / 0 timeouts / 0 connection / 0 other)",
            ),
            ("tail_starting_mid_record.log", None),
            ("launcher_traceback.log", None),
        ],
    )
    def test_a_record_counts_once_at_its_headers_level(
        self, fixture, errors, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        """Every record of the tail is judged: the floor falls before the first header."""
        self._seed(server_evidence_seeds, (_RECORDS / fixture).read_text())
        mod = _load(monkeypatch, {101: "alive"})

        out = _call(mod, monkeypatch, capsys, SID)

        path = sc.session_path_for(str(ws), SID)
        assert _line(out) == f"[ivy-health] {errors or 'OK'}; recorded mcp status to {path}"

    def test_a_record_written_twice_counts_twice(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        """The launcher writes each WARNING-or-above record twice (the log's lines 1104 and 1105).

        Nothing collapses a record with its copy, so one ERROR counts 2 until that double write
        stops.
        """
        self._seed(server_evidence_seeds, (_RECORDS / "error_timed_out.log").read_text() * 2)
        mod = _load(monkeypatch, {101: "alive"})

        out = _call(mod, monkeypatch, capsys, SID)

        path = sc.session_path_for(str(ws), SID)
        assert _line(out) == (
            "[ivy-health] 2 recent errors (0 crashes / 2 timeouts / 0 connection / 0 other); "
            f"recorded mcp status to {path}"
        )

    @pytest.mark.parametrize(
        ("floor_offset", "errors"),
        [(60.0, None), (-60.0, "1 recent errors (0 crashes / 0 timeouts / 0 connection / 1 other)")],
        ids=["floor-after-header-drops-the-whole-record", "floor-before-header-keeps-it"],
    )
    def test_the_floor_keeps_or_drops_a_record_whole_by_its_headers_time(
        self, floor_offset, errors, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        """A record is dated by its header: its traceback lines go or stay with it."""
        text = (_RECORDS / "error_chained_from_a_timeout_staged.log").read_text()
        self._seed(server_evidence_seeds, text, floor_offset)
        mod = _load(monkeypatch, {101: "alive"})

        out = _call(mod, monkeypatch, capsys, SID)

        path = sc.session_path_for(str(ws), SID)
        assert _line(out) == f"[ivy-health] {errors or 'OK'}; recorded mcp status to {path}"


def test_the_location_wire_case_names_this_sessions_file_in_its_session_folder():
    # cache-shared-sections asserts where the line files `mcp`: its debug.txt check is the
    # session file the line names. The statusline cache's old per-session layout is written
    # by nothing, so a check naming it could only miss.
    case_file = PLUGIN_ROOT / "scripts" / "probe" / "cases" / "cache-shared-sections.json"
    files = json.loads(case_file.read_text())["expect"]["files"]
    debug = [f for f in files if f["path"] == "{run}/debug.txt"]
    assert debug == [{"path": "{run}/debug.txt", "contains": "sessions/{sid}/statusline-session.json"}]
    old_layout = {"path": "{scratch}/statusline-cache/*/sessions/{sid}", "absent": True}
    assert old_layout in files
