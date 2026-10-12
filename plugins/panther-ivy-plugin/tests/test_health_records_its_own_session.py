"""``mcp/health.py`` records this session's own server in this session's file.

Statusline Repair map, ticket 19, landing ticket 10's rulings for the liveness
writer (W3):

- **Q1/Q9** -- the ``mcp`` Session section is written to
  ``<hash>/sessions/<sid>/session.json``, so two sessions of one workspace keep
  two answers; until 19 it went to the workspace-wide ``default`` partition and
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
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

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
        mod.server_evidence._session(), "pid_state", lambda pid: states[pid]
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
            "last_error": "pid-check-failed",
            "last_checked_at": _mcp(ws, PEER)["last_checked_at"],
        }
        default = sc.cache_path_for(str(ws), "default")
        assert not default.exists(), "a server's status reached the workspace-wide file"


# The model's hint on a failed check. The wire probe case `mcp-pretooluse-after-mcp-death`
# matches its opening words, and `test_wire_probe_kill.py` pins that token, so ticket 60
# leaves it as it was.
FAILED_HINT = (
    "MCP liveness check failed. If this persists, ask the user to run "
    "/mcp to reconnect the Ivy MCP server."
)


class TestAFailedCheckIsNamedOnItsLine:
    """Statusline Repair ticket 60: the user's line says the liveness check failed, and why.

    The deny is driven on the refusing-sidecar path because that is the only one that
    reaches it: a dead PID file is unlinked on its first strike, so the next call finds
    neither tier deciding, records ``unknown`` and resets the breaker. A PID whose
    liveness cannot be read is never unlinked, and its name carries the workspace hash
    the port file is looked up by -- the shape of ticket 42's wire run.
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
            f"{self.DEAD} (pid-check-failed; strike 1 of 3); "
            f"recorded mcp status to {path}"
        )
        assert _mcp(ws)["last_error"] == "pid-check-failed"
        assert out["hookSpecificOutput"]["additionalContext"] == FAILED_HINT
        assert "permissionDecision" not in json.dumps(out)

    def test_a_refusing_sidecar_counts_its_strikes_to_the_deny(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        """Strikes 1 and 2 are allowed and numbered; the third says it is denied, and is."""
        self._refusing_sidecar(run_dir, server_evidence_seeds)
        mod = _load(monkeypatch, {101: "unknown"})

        first = _call(mod, monkeypatch, capsys, SID)
        second = _call(mod, monkeypatch, capsys, SID)
        third = _call(mod, monkeypatch, capsys, SID)

        recorded = f"recorded mcp status to {sc.session_path_for(str(ws), SID)}"
        assert _line(first) == (
            f"{self.REFUSED} (tcp-unreachable; strike 1 of 3); {recorded}"
        )
        assert _line(second) == (
            f"{self.REFUSED} (tcp-unreachable; strike 2 of 3); {recorded}"
        )
        assert _line(third) == (
            f"{self.REFUSED} (tcp-unreachable; 3 consecutive failures, call denied); "
            f"{recorded}"
        )
        assert "permissionDecision" not in json.dumps(first)
        assert "permissionDecision" not in json.dumps(second)
        assert third["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert first["hookSpecificOutput"]["additionalContext"] == FAILED_HINT
        assert _mcp(ws)["last_error"] == "tcp-unreachable"

    def test_the_ceiling_on_the_line_is_the_breakers_own(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        """A raised threshold moves the line and the deny together."""
        self._refusing_sidecar(run_dir, server_evidence_seeds)
        mod = _load(monkeypatch, {101: "unknown"})
        monkeypatch.setattr(mod, "MAX_CONSECUTIVE_MCP_FAILURES", 4)

        outs = [_call(mod, monkeypatch, capsys, SID) for _ in range(3)]

        assert _line(outs[2]).startswith(
            f"{self.REFUSED} (tcp-unreachable; strike 3 of 4); "
        )
        assert "permissionDecision" not in json.dumps(outs[2])

    def test_recent_errors_follow_the_failure_when_there_are_some(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        """Counted after the failure, and still marked when the log's owner is undetermined.

        Only this path can show them: a log whose owner is definitely dead is not read.
        """
        self._refusing_sidecar(run_dir, server_evidence_seeds)
        server_evidence_seeds.log(SID, 101, "ivy ERROR boom\n")
        mod = _load(monkeypatch, {101: "unknown"})

        out = _call(mod, monkeypatch, capsys, SID)

        path = sc.session_path_for(str(ws), SID)
        assert _line(out) == (
            f"{self.REFUSED} (tcp-unreachable; strike 1 of 3); 1 recent errors "
            "(0 crashes / 0 timeouts / 0 connection / 1 other) (log owner undetermined); "
            f"recorded mcp status to {path}"
        )

    def test_a_strike_that_was_not_kept_is_not_numbered(
        self, ws, run_dir, server_evidence_seeds, monkeypatch, capsys
    ):
        """``bump_mcp_failures`` answers 0 when its write was not applied."""
        self._refusing_sidecar(run_dir, server_evidence_seeds)
        mod = _load(monkeypatch, {101: "unknown"})
        monkeypatch.setattr(mod, "bump_mcp_failures", lambda hook_input: 0)

        out = _call(mod, monkeypatch, capsys, SID)

        assert _line(out).startswith(
            f"{self.REFUSED} (tcp-unreachable; strike not counted); "
        )
        assert "permissionDecision" not in json.dumps(out)

    def test_a_token_with_no_words_is_named_by_its_token(
        self, ws, run_dir, server_evidence_seeds, monkeypatch
    ):
        """A token nothing words still yields a line: the breaker must not crash open."""
        mod = _load(monkeypatch, {})

        summary, hint = mod._build_health_summary(
            False, SID, last_error="probe-token", failures=1
        )

        assert summary == "[ivy-health] liveness check FAILED (probe-token; strike 1 of 3)"
        assert hint == FAILED_HINT
