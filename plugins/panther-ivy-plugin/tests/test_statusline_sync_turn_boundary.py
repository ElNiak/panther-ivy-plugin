"""``statusline/sync.py`` at every prompt and turn end: ``model`` refreshed on a change, ``mcp`` healed.

Statusline Repair ticket 53, landing 51's R3. The ``model`` Session section (52) was written only at
SessionStart and on an ivy-tools PreToolUse, so a session that made no ivy-tools call kept
``model:building`` on its bar long after its MCP server's semantic model had landed. ``sync.py`` is
now registered on UserPromptSubmit and Stop too; on those two it re-reads this session's MCP log
through ``server_evidence.model_section`` and writes ``model`` only when the value changed.

Plan-time rulings (user): P1, the line is ``systemMessage`` only on both events (Stop is outside
the ``additionalContext`` allowlist and re-opens the main model's turn). The workflow mirror stays
on SessionStart and PostToolUse: these two events refresh Session sections alone.

The same two events heal ``mcp``. A live server beside a cached ``down`` or ``unknown`` renders
``mcp:?``, and a session that makes no ivy-tools call has no other writer to correct that record.
The rule is ``lib/mcp_heal.py``'s and its own cases are in ``test_mcp_heal.py``; the cases here pin
what this hook adds to it: the two events, the envelope, and a line that names ``mcp`` on every run.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import pytest

from tests._hook_run import plugin_python
from tests._statusline_files import door, group_file, session_file

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import lib.server_evidence as server_evidence  # noqa: E402
import lib.statusline_cache as sc  # noqa: E402
from lib.mcp_heal import McpHeal  # noqa: E402

SYNC = SCRIPTS / "statusline" / "sync.py"
SID = "sync-turn-boundary"
OLD_STAMP = "2026-10-05T17:41:46.638278+00:00"

#: When the cached ``mcp`` record was written. Whole seconds, so a PID file's mtime can equal it.
MCP_STAMP = "2026-10-05T18:00:00+00:00"
MCP_RECORDED_AT = datetime.fromisoformat(MCP_STAMP).timestamp()
LATER_MCP_STAMP = "2026-10-05T18:00:30+00:00"
SERVER_PID = 4242
_DOWN = {"status": "down", "last_error": "died"}

#: What the line says of ``model`` when no MCP log of this session's was seeded.
_MODEL_NOT_READ = "model not read (no readable MCP log of this session's); nothing recorded"

#: What the line says of ``claim`` while the ticket-claim option is off, its default.
_CLAIM_OFF = "claim not read (the plugin option enable_ticket_claim is off)"

#: Tokens verbatim from real 10-05 MCP logs.
_STARTING = "Starting ivy-lsp MCP server (workspace: x)\n"
_READY_MCP = _STARTING + "[INDEX-PREWARM] Starting model pre-warm...\n[INDEX-MODEL-READY] SemanticModel pre-warmed\n"
_BUILDING_MCP = _STARTING + "[INDEX-PREWARM] Starting model pre-warm...\n"
_LATE_MCP = _BUILDING_MCP + (
    "[INDEX-MODEL-DEADLINE] SemanticModel build passed its 600 s reporting deadline; still running\n"
)
_LATE = {"status": "building", "late": True}

_TURN_EVENTS = ("UserPromptSubmit", "Stop")


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A Workspace root whose session has ``lsp`` recorded ``not started``.

    That is what the startup wait records for a session whose Language Server has not started, so
    ``lsp`` reads unchanged at a turn boundary unless a test seeds an LSP log.
    """
    root = tmp_path / "panther_ivy"
    (root / "protocol-testing").mkdir(parents=True)
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(root))
    outcome = door(root, SID).write(
        {"lsp": {"status": "not started", "last_checked_at": OLD_STAMP}}
    )
    assert outcome.written, outcome
    return root


def _lsp_quiet(ws: Path) -> str:
    """What the line says of ``lsp`` when no LSP log of this session's was seeded."""
    return f"lsp unchanged (not started); nothing written to {session_file(ws, SID)}"


@pytest.fixture(autouse=True)
def _owner_alive(monkeypatch: pytest.MonkeyPatch) -> None:
    """A seeded log's owner (this test process) reads alive, whatever ``ps`` the sandbox allows."""
    monkeypatch.setattr(
        importlib.import_module("lib.hook_utils.session"), "pid_state", lambda pid: "alive"
    )


def _run_in_process(monkeypatch: pytest.MonkeyPatch, capsys, payload: dict, *, heal=None) -> dict:
    """Run the real hook in-process and return its envelope.

    ``heal`` stands in for the heal rule, for an outcome no seeded state reaches (a failed write).
    """
    spec = importlib.util.spec_from_file_location("t53_sync", SYNC)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "read_stdin", lambda: payload)
    if heal is not None:
        monkeypatch.setattr(mod, "heal_mcp_section", heal)
    mod.main()
    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    return json.loads(lines[-1])


def _payload(event: str, sid: str | None = SID) -> dict:
    payload: dict = {"hook_event_name": event}
    if sid is not None:
        payload["session_id"] = sid
    return payload


def _session_file(ws: Path) -> Path:
    return session_file(ws, SID)


def _seed_model(ws: Path, section: dict) -> None:
    outcome = door(ws, SID).write({"model": {**section, "last_checked_at": OLD_STAMP}})
    assert outcome.written, outcome


def _model(ws: Path) -> dict | None:
    path = _session_file(ws)
    if not path.exists():
        return None
    model = json.loads(path.read_text()).get("model")
    if model is not None:
        model = dict(model)
        model.pop("last_checked_at", None)
    return model


class _Ps:
    """``pid_state`` answered from a table, recording every PID it was asked about."""

    def __init__(self) -> None:
        # A seeded MCP log is owned by this test process, which the ``model`` reader checks.
        self.states: dict[int, str] = {os.getpid(): "alive"}
        self.asked: list[int] = []
        self.before_answer = None

    def __call__(self, pid: int) -> str:
        self.asked.append(pid)
        if self.before_answer is not None:
            self.before_answer()
        return self.states[pid]


@pytest.fixture
def ps(monkeypatch: pytest.MonkeyPatch) -> _Ps:
    """A table in place of ``ps``: a sandbox refuses the real one, and a run must be shown to spend none."""
    table = _Ps()
    monkeypatch.setattr(importlib.import_module("lib.hook_utils.session"), "pid_state", table)
    return table


def _seed_mcp(ws: Path, section: dict, stamp: str = MCP_STAMP) -> None:
    outcome = door(ws, SID).write({"mcp": {**section, "last_checked_at": stamp}})
    assert outcome.written, outcome


def _seed_server(
    seeds, ps: _Ps, *, state: str = "alive", started: float = MCP_RECORDED_AT + 5
) -> Path:
    """This session's PID file, written at ``started`` and naming a process in ``state``."""
    path = seeds.pid(SID, SERVER_PID)
    os.utime(path, (started, started))
    ps.states[SERVER_PID] = state
    return path


def _mcp(ws: Path) -> dict | None:
    path = _session_file(ws)
    if not path.exists():
        return None
    return json.loads(path.read_text()).get("mcp")


# --- The refresh itself -------------------------------------------------------------------------


@pytest.mark.parametrize("event", _TURN_EVENTS)
def test_a_landed_model_is_recorded_with_no_ivy_tools_call(
    ws, server_evidence_seeds, monkeypatch, capsys, event
):
    _seed_model(ws, {"status": "building"})
    server_evidence_seeds.log(SID, os.getpid(), _READY_MCP)

    out = _run_in_process(monkeypatch, capsys, _payload(event))

    assert _model(ws) == {"status": "ready"}
    message = out["systemMessage"]
    assert message.startswith(
        "[ivy-statusline] model: ready (was: building) recorded to "
    ), message
    assert str(_session_file(ws)) in message
    assert "WARN" not in message, message


@pytest.mark.parametrize("event", _TURN_EVENTS)
def test_the_line_never_reaches_the_model(ws, server_evidence_seeds, monkeypatch, capsys, event):
    """P1: ``systemMessage`` only. On Stop an injection would re-open the main model's turn."""
    _seed_model(ws, {"status": "building"})
    server_evidence_seeds.log(SID, os.getpid(), _READY_MCP)

    out = _run_in_process(monkeypatch, capsys, _payload(event))

    assert "model: ready" in out["systemMessage"], out
    assert "additionalContext" not in json.dumps(out), out
    if event == "Stop":
        # Stop has no hook-specific output at all (``io.py``'s allowlist); UserPromptSubmit
        # always carries ``hookEventName`` there, with or without context.
        assert "hookSpecificOutput" not in out, out


def test_a_first_reading_says_there_was_none(ws, server_evidence_seeds, monkeypatch, capsys):
    server_evidence_seeds.log(SID, os.getpid(), _BUILDING_MCP)

    out = _run_in_process(monkeypatch, capsys, _payload("UserPromptSubmit"))

    assert _model(ws) == {"status": "building"}
    assert "[ivy-statusline] model: building (was: <none>) recorded to " in out["systemMessage"]


@pytest.mark.parametrize("event", _TURN_EVENTS)
def test_an_unchanged_value_writes_nothing_and_says_so(
    ws, server_evidence_seeds, monkeypatch, capsys, event
):
    _seed_model(ws, {"status": "ready"})
    before = _session_file(ws).read_bytes()
    server_evidence_seeds.log(SID, os.getpid(), _READY_MCP)

    out = _run_in_process(monkeypatch, capsys, _payload(event))

    assert _session_file(ws).read_bytes() == before
    assert out["systemMessage"].startswith("[ivy-noop] model unchanged (ready); nothing written"), out


@pytest.mark.parametrize(
    ("seeded", "log", "expected", "line"),
    [
        (
            {"status": "building"},
            _LATE_MCP,
            _LATE,
            "[ivy-statusline] model: building, late (was: building) recorded to ",
        ),
        (
            _LATE,
            # A late build that then lands: the order real 10-05 logs carry (52's Facts).
            _LATE_MCP + "[INDEX-MODEL-READY] SemanticModel pre-warmed\n",
            {"status": "ready"},
            "[ivy-statusline] model: ready (was: building, late) recorded to ",
        ),
    ],
    ids=["late-appears", "late-goes"],
)
def test_late_coming_or_going_is_a_change(
    ws, server_evidence_seeds, monkeypatch, capsys, seeded, log, expected, line
):
    """52's Comment on 53: compare the section whole, less ``last_checked_at``; ``late`` counts."""
    _seed_model(ws, seeded)
    server_evidence_seeds.log(SID, os.getpid(), log)

    out = _run_in_process(monkeypatch, capsys, _payload("Stop"))

    assert _model(ws) == expected
    assert out["systemMessage"].startswith(line), out


def test_no_mcp_log_records_no_model(ws, server_evidence_seeds, monkeypatch, capsys):
    """52's rule: an unread MCP log records no ``model``, so ``model:?`` keeps meaning no evidence."""
    _seed_model(ws, {"status": "building"})

    out = _run_in_process(monkeypatch, capsys, _payload("UserPromptSubmit"))

    assert _model(ws) == {"status": "building"}
    assert out["systemMessage"].startswith(
        "[ivy-noop] model not read (no readable MCP log of this session's); nothing recorded"
    ), out


# --- The gates ----------------------------------------------------------------------------------


@pytest.mark.parametrize("sid", [None, "unknown", ""], ids=["absent", "unknown", "empty"])
def test_a_payload_naming_no_session_reads_and_writes_nothing(
    ws, server_evidence_seeds, monkeypatch, capsys, sid
):
    """The payload-session rule (hook-review 44/46): an ambient id is another session's."""
    monkeypatch.setenv("IVY_SESSION_ID", SID)
    server_evidence_seeds.log(SID, os.getpid(), _READY_MCP)
    before = _session_file(ws).read_bytes()

    out = _run_in_process(monkeypatch, capsys, _payload("UserPromptSubmit", sid))

    assert _session_file(ws).read_bytes() == before
    assert out["systemMessage"] == (
        "[ivy-noop] the hook input names no session — model+lsp+claim+mcp not refreshed"
    ), out


def test_no_workspace_root_writes_nothing(tmp_path, server_evidence_seeds, monkeypatch, capsys):
    bare = tmp_path / "no_protocols"
    bare.mkdir()
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(bare))
    monkeypatch.chdir(bare)
    server_evidence_seeds.log(SID, os.getpid(), _READY_MCP)

    out = _run_in_process(monkeypatch, capsys, _payload("Stop"))

    assert out["systemMessage"] == (
        "[ivy-noop] no panther_ivy workspace detected; model+lsp+claim+mcp not refreshed"
    ), out
    assert not list((tmp_path / "cache").rglob("session.json"))


@pytest.mark.parametrize("sid", [None, "unknown", ""], ids=["absent", "unknown", "empty"])
def test_a_payload_naming_no_session_heals_nothing(
    ws, server_evidence_seeds, ps, monkeypatch, capsys, sid
):
    """An ambient id is another session's, and its record is not this run's to correct."""
    monkeypatch.setenv("IVY_SESSION_ID", SID)
    _seed_mcp(ws, _DOWN)
    _seed_server(server_evidence_seeds, ps)
    before = _session_file(ws).read_bytes()

    out = _run_in_process(monkeypatch, capsys, _payload("Stop", sid))

    assert _session_file(ws).read_bytes() == before
    assert ps.asked == []
    assert out["systemMessage"] == (
        "[ivy-noop] the hook input names no session — model+lsp+claim+mcp not refreshed"
    ), out


# --- Scope: the workflow mirror stays where it was -----------------------------------------------


@pytest.mark.parametrize("event", _TURN_EVENTS)
def test_the_workflow_mirror_does_not_run_at_a_turn_boundary(
    ws, server_evidence_seeds, monkeypatch, capsys, event
):
    flag_dir = ws / "protocol-testing" / "bgp" / ".panther-ivy"
    flag_dir.mkdir(parents=True)
    (flag_dir / "active-workflow").write_text(
        "workflow: build\nphase: init\nstarted: '2026-05-02T12:00:00+00:00'\n"
    )
    stale = {"name": "refine", "phase": "diagnose", "started": "2026-05-01T00:00:00+00:00"}
    assert door(ws, group="default").write({"workflow": stale}).written
    server_evidence_seeds.log(SID, os.getpid(), _READY_MCP)

    _run_in_process(monkeypatch, capsys, _payload(event))

    cache = json.loads(group_file(ws).read_text())
    assert cache["workflow"] == stale


# --- The heal of mcp ------------------------------------------------------------------------------


@pytest.mark.parametrize("event", _TURN_EVENTS)
def test_a_recorded_down_becomes_up_with_no_ivy_tools_call(
    ws, server_evidence_seeds, ps, monkeypatch, capsys, event
):
    _seed_mcp(ws, _DOWN)
    pid_file = _seed_server(server_evidence_seeds, ps)

    out = _run_in_process(monkeypatch, capsys, _payload(event))

    healed = _mcp(ws)
    assert healed is not None and healed["status"] == "up", healed
    assert healed["last_checked_at"] != MCP_STAMP, healed
    assert "last_error" not in healed, healed
    assert pid_file.exists()
    assert out["systemMessage"] == (
        f"[ivy-statusline] mcp: up (was: down) recorded to {_session_file(ws)}; "
        f"{_MODEL_NOT_READ}; {_lsp_quiet(ws)}; {_CLAIM_OFF}"
    ), out


def test_a_recorded_unknown_heals_the_same_way(ws, server_evidence_seeds, ps, monkeypatch, capsys):
    _seed_mcp(ws, {"status": "unknown"})
    _seed_server(server_evidence_seeds, ps)

    out = _run_in_process(monkeypatch, capsys, _payload("Stop"))

    healed = _mcp(ws)
    assert healed is not None and healed["status"] == "up", healed
    assert f"mcp: up (was: unknown) recorded to {_session_file(ws)}" in out["systemMessage"], out


@pytest.mark.parametrize("event", _TURN_EVENTS)
def test_the_heal_line_never_reaches_the_model(
    ws, server_evidence_seeds, ps, monkeypatch, capsys, event
):
    """``systemMessage`` only. On Stop an injection would re-open the main model's turn."""
    _seed_mcp(ws, _DOWN)
    _seed_server(server_evidence_seeds, ps)

    out = _run_in_process(monkeypatch, capsys, _payload(event))

    assert "mcp: up (was: down)" in out["systemMessage"], out
    assert "additionalContext" not in json.dumps(out), out
    if event == "Stop":
        assert "hookSpecificOutput" not in out, out


@pytest.mark.parametrize("event", _TURN_EVENTS)
@pytest.mark.parametrize(
    ("section", "word"),
    [
        ({"status": "up"}, "up"),
        ({"status": "starting"}, "starting"),
        ({"status": "starting", sc.PROVISIONAL: True}, "starting"),
    ],
    ids=["up", "starting", "provisional-starting"],
)
def test_a_record_that_needs_no_heal_writes_nothing_asks_ps_nothing_and_says_so(
    ws, server_evidence_seeds, ps, monkeypatch, capsys, event, section, word
):
    """A server on its way up is not one the record judged dead, so ``starting`` is never replaced."""
    _seed_mcp(ws, section)
    _seed_server(server_evidence_seeds, ps)
    before = _session_file(ws).read_bytes()

    out = _run_in_process(monkeypatch, capsys, _payload(event))

    assert _session_file(ws).read_bytes() == before
    assert ps.asked == []
    assert out["systemMessage"] == (
        f"[ivy-noop] {_MODEL_NOT_READ}; {_lsp_quiet(ws)}; {_CLAIM_OFF}; mcp needs no heal (cached mcp is {word})"
    ), out


def test_no_cached_mcp_records_no_mcp_and_says_so(
    ws, server_evidence_seeds, ps, monkeypatch, capsys
):
    _seed_server(server_evidence_seeds, ps)
    before = _session_file(ws).read_bytes()

    out = _run_in_process(monkeypatch, capsys, _payload("UserPromptSubmit"))

    assert _session_file(ws).read_bytes() == before
    assert _mcp(ws) is None
    assert ps.asked == []
    assert out["systemMessage"] == (
        f"[ivy-noop] {_MODEL_NOT_READ}; {_lsp_quiet(ws)}; {_CLAIM_OFF}; "
        "mcp needs no heal (no cached mcp of this session's)"
    ), out


@pytest.mark.parametrize(
    ("section", "server", "why"),
    [
        (
            _DOWN,
            {"started": MCP_RECORDED_AT},
            "this session's live server is not newer than the record",
        ),
        (_DOWN, {"state": "dead"}, "every PID file of this session's names a dead process"),
        (_DOWN, None, "this session has no PID file"),
        ({**_DOWN, sc.PROVISIONAL: True}, {}, "its value is provisional"),
    ],
    ids=["no-newer", "dead", "no-pid-file", "provisional"],
)
def test_a_down_that_is_not_healed_is_left_and_names_its_check(
    ws, server_evidence_seeds, ps, monkeypatch, capsys, section, server, why
):
    _seed_mcp(ws, section)
    if server is not None:
        _seed_server(server_evidence_seeds, ps, **server)
    before = _session_file(ws).read_bytes()

    out = _run_in_process(monkeypatch, capsys, _payload("UserPromptSubmit"))

    assert _session_file(ws).read_bytes() == before
    assert out["systemMessage"] == (
        f"[ivy-noop] {_MODEL_NOT_READ}; {_lsp_quiet(ws)}; {_CLAIM_OFF}; mcp left down ({why})"
    ), out


def test_a_record_rewritten_while_ps_ran_is_kept(
    ws, server_evidence_seeds, ps, monkeypatch, capsys
):
    """The rule reads without the lock and ``ps`` can take seconds, so a later writer's record stands."""
    _seed_mcp(ws, _DOWN)
    _seed_server(server_evidence_seeds, ps)
    newer = {"status": "down", "last_error": "tcp-unreachable"}
    ps.before_answer = lambda: _seed_mcp(ws, newer, LATER_MCP_STAMP)

    out = _run_in_process(monkeypatch, capsys, _payload("Stop"))

    assert _mcp(ws) == {**newer, "last_checked_at": LATER_MCP_STAMP}
    assert out["systemMessage"] == (
        f"[ivy-noop] {_MODEL_NOT_READ}; {_lsp_quiet(ws)}; {_CLAIM_OFF}; mcp left down (it changed while the heal ran)"
    ), out


def test_a_heal_that_could_not_be_written_is_not_a_quiet_line(ws, monkeypatch, capsys):
    """The bar keeps a record the hook meant to correct, so the line is not filed as a no-op."""
    refused = McpHeal(
        "down",
        None,
        sc.WriteOutcome(path=_session_file(ws), written=False, reason="write failed: OSError"),
    )

    out = _run_in_process(monkeypatch, capsys, _payload("UserPromptSubmit"), heal=lambda session_id: refused)

    assert out["systemMessage"] == (
        f"[ivy-statusline] mcp: up not recorded (write failed: OSError); "
        f"{_MODEL_NOT_READ}; {_lsp_quiet(ws)}; {_CLAIM_OFF}"
    ), out


def test_one_line_carries_a_changed_model_and_a_healed_mcp(
    ws, server_evidence_seeds, ps, monkeypatch, capsys
):
    _seed_model(ws, {"status": "building"})
    _seed_mcp(ws, _DOWN)
    _seed_server(server_evidence_seeds, ps)
    server_evidence_seeds.log(SID, os.getpid(), _READY_MCP)

    out = _run_in_process(monkeypatch, capsys, _payload("Stop"))

    assert _model(ws) == {"status": "ready"}
    healed = _mcp(ws)
    assert healed is not None and healed["status"] == "up", healed
    path = _session_file(ws)
    assert out["systemMessage"] == (
        f"[ivy-statusline] model: ready (was: building) recorded to {path}; "
        f"mcp: up (was: down) recorded to {path}; {_lsp_quiet(ws)}; {_CLAIM_OFF}"
    ), out


def test_a_changed_model_beside_a_healthy_mcp_is_one_statusline_line(
    ws, server_evidence_seeds, monkeypatch, capsys
):
    _seed_model(ws, {"status": "building"})
    _seed_mcp(ws, {"status": "up"})
    server_evidence_seeds.log(SID, os.getpid(), _READY_MCP)

    out = _run_in_process(monkeypatch, capsys, _payload("UserPromptSubmit"))

    assert out["systemMessage"] == (
        f"[ivy-statusline] model: ready (was: building) recorded to {_session_file(ws)}; "
        f"{_lsp_quiet(ws)}; {_CLAIM_OFF}; mcp needs no heal (cached mcp is up)"
    ), out


# --- The claim ----------------------------------------------------------------------------------

_NO_CACHED_MCP = "mcp needs no heal (no cached mcp of this session's)"
_HELD = {"tickets": [{"source": "wayfinder", "where": "a-map", "id": "01"}]}


def _held_ticket(root: Path, status: str = "claimed") -> Path:
    """A tracker at ``root`` whose one ticket this session holds."""
    issues = root / ".scratch" / "a-map" / "issues"
    issues.mkdir(parents=True, exist_ok=True)
    (root / ".scratch" / "a-map" / "map.md").write_text("# A map\n")
    path = issues / "01-x.md"
    path.write_text(
        f"# 01\n\nStatus: {status}\nClaimed: ElNiak (full id `{SID}`)\n\n## Question\n"
    )
    return path


def _claim(ws: Path) -> dict | None:
    path = _session_file(ws)
    if not path.exists():
        return None
    return json.loads(path.read_text()).get("claim")


def _at(event: str, checkout: Path) -> dict:
    return {**_payload(event), "cwd": str(checkout)}


@pytest.mark.parametrize("event", _TURN_EVENTS)
def test_a_held_ticket_is_recorded_at_a_turn_boundary(ws, tmp_path, monkeypatch, capsys, event):
    """The walk starts at the payload's ``cwd``, which is not this process's directory."""
    monkeypatch.setenv("PANTHER_IVY_TICKET_CLAIM", "1")
    checkout = tmp_path / "checkout"
    _held_ticket(checkout)

    out = _run_in_process(monkeypatch, capsys, _at(event, checkout / "below"))

    assert out["systemMessage"] == (
        f"[ivy-statusline] claim: a-map/01 (was: <none>) recorded to {_session_file(ws)}; "
        f"{_MODEL_NOT_READ}; {_lsp_quiet(ws)}; {_NO_CACHED_MCP}"
    ), out
    assert _claim(ws) == _HELD
    assert "additionalContext" not in json.dumps(out), out


def test_an_unchanged_claim_leaves_an_idle_run_idle(ws, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PANTHER_IVY_TICKET_CLAIM", "1")
    checkout = tmp_path / "checkout"
    _held_ticket(checkout)
    _run_in_process(monkeypatch, capsys, _at("UserPromptSubmit", checkout))
    before = _session_file(ws).read_bytes()

    out = _run_in_process(monkeypatch, capsys, _at("Stop", checkout))

    assert _session_file(ws).read_bytes() == before
    assert out["systemMessage"] == (
        f"[ivy-noop] {_MODEL_NOT_READ}; {_lsp_quiet(ws)}; "
        f"claim unchanged (a-map/01); nothing written to {_session_file(ws)}; {_NO_CACHED_MCP}"
    ), out


def test_a_ticket_resolved_during_the_turn_leaves_the_file_at_its_end(
    ws, tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("PANTHER_IVY_TICKET_CLAIM", "1")
    checkout = tmp_path / "checkout"
    _held_ticket(checkout)
    _run_in_process(monkeypatch, capsys, _at("UserPromptSubmit", checkout))
    _held_ticket(checkout, status="resolved")

    out = _run_in_process(monkeypatch, capsys, _at("Stop", checkout))

    assert out["systemMessage"] == (
        f"[ivy-statusline] claim: <none> (was: a-map/01) removed from {_session_file(ws)}; "
        f"{_MODEL_NOT_READ}; {_lsp_quiet(ws)}; {_NO_CACHED_MCP}"
    ), out
    assert _claim(ws) is None


def test_with_the_option_off_a_claim_left_from_before_is_removed(ws, tmp_path, monkeypatch, capsys):
    checkout = tmp_path / "checkout"
    _held_ticket(checkout)
    assert door(ws, SID).write({"claim": _HELD}).written

    out = _run_in_process(monkeypatch, capsys, _at("UserPromptSubmit", checkout))

    assert out["systemMessage"] == (
        f"[ivy-statusline] claim: <none> (was: a-map/01) removed from {_session_file(ws)} "
        f"(the plugin option enable_ticket_claim is off); {_MODEL_NOT_READ}; {_lsp_quiet(ws)}; {_NO_CACHED_MCP}"
    ), out
    assert _claim(ws) is None


def test_the_claim_is_recorded_before_the_heal_runs(ws, tmp_path, monkeypatch, capsys):
    """The heal is the one step that can wait on ``ps``; a run killed there has recorded the claim."""
    monkeypatch.setenv("PANTHER_IVY_TICKET_CLAIM", "1")
    checkout = tmp_path / "checkout"
    _held_ticket(checkout)

    def _killed(session_id):
        raise RuntimeError("the run ended in the heal")

    with pytest.raises(RuntimeError):
        _run_in_process(monkeypatch, capsys, _at("Stop", checkout), heal=_killed)

    assert _claim(ws) == _HELD


@pytest.mark.parametrize("sid", [None, "unknown", ""], ids=["absent", "unknown", "empty"])
def test_a_payload_naming_no_session_reads_no_ticket(ws, tmp_path, monkeypatch, capsys, sid):
    import lib.ticket_claim as ticket_claim

    monkeypatch.setenv("PANTHER_IVY_TICKET_CLAIM", "1")
    monkeypatch.setenv("IVY_SESSION_ID", SID)
    checkout = tmp_path / "checkout"
    _held_ticket(checkout)
    monkeypatch.setattr(
        ticket_claim, "refresh_claim", lambda *a, **k: pytest.fail("read the tickets")
    )

    before = _session_file(ws).read_bytes()

    out = _run_in_process(monkeypatch, capsys, {**_payload("Stop", sid), "cwd": str(checkout)})

    assert out["systemMessage"] == (
        "[ivy-noop] the hook input names no session — model+lsp+claim+mcp not refreshed"
    ), out
    assert _session_file(ws).read_bytes() == before


# --- The hand-run maps, on a typed `/ivy status` -------------------------------------------------
#
# With the ticket-claim option on, the status view adds one row per hand-run map. Only a hook can read the option, so the rows are read
# from the headers at the prompt that typed the command and handed to the model as context; the
# status view copies them. A request for the same view in prose gets no rows.

_MAPS_LEAD = "[ivy-maps] The /ivy status view ends with these lines, copied verbatim:\n"
_MAPS_OFF = "maps not listed (the plugin option enable_ticket_claim is off)"


def _typed(prompt: str, checkout: Path, event: str = "UserPromptSubmit") -> dict:
    return {**_at(event, checkout), "prompt": prompt}


def _context(out: dict) -> str | None:
    return out.get("hookSpecificOutput", {}).get("additionalContext")


def _message(out: dict) -> str:
    """The line without the size of what it handed the model, which ``emit_hook_output`` appends."""
    return out["systemMessage"].split(" -> model ", 1)[0]


# A run that hands the model context goes through a real process: the injection ledger keys its row
# on the session of the stdin the process read, which an in-process run patches around.


@pytest.mark.parametrize(
    "prompt", ["/ivy status", "/panther-ivy-plugin:ivy status", "  /ivy status \n"]
)
def test_a_typed_ivy_status_hands_the_model_one_row_per_map(
    ws, tmp_path, monkeypatch, run_hook, prompt
):
    monkeypatch.setenv("PANTHER_IVY_TICKET_CLAIM", "1")
    checkout = tmp_path / "checkout"
    _held_ticket(checkout)

    out = run_hook(SYNC, payload=_typed(prompt, checkout))

    assert _context(out) == (
        _MAPS_LEAD + "Hand-run maps (enable_ticket_claim):\n  a-map · 1 open · frontier 0 · yours: 01"
    ), out
    assert _message(out) == (
        f"[ivy-statusline] claim: a-map/01 (was: <none>) recorded to {_session_file(ws)}; "
        f"maps: 1 listed for /ivy status; {_MODEL_NOT_READ}; {_lsp_quiet(ws)}; {_NO_CACHED_MCP}"
    ), out
    assert out["systemMessage"].startswith(_message(out) + " -> model "), out
    assert _claim(ws) == _HELD


def test_with_the_option_off_a_typed_ivy_status_hands_the_model_nothing(
    ws, tmp_path, monkeypatch, capsys
):
    checkout = tmp_path / "checkout"
    _held_ticket(checkout)

    out = _run_in_process(monkeypatch, capsys, _typed("/ivy status", checkout))

    assert _context(out) is None, out
    assert out["systemMessage"] == (
        f"[ivy-noop] {_MODEL_NOT_READ}; {_lsp_quiet(ws)}; {_CLAIM_OFF}; {_MAPS_OFF}; "
        f"{_NO_CACHED_MCP}"
    ), out


@pytest.mark.parametrize(
    "prompt",
    [
        "what's the status?",
        "/ivy review bgp",
        "/ivy status bgp",
        "please run /ivy status",
        "/ivystatus",
        "/ivy stop",
        "",
    ],
)
def test_any_other_prompt_hands_the_model_nothing(ws, tmp_path, monkeypatch, capsys, prompt):
    monkeypatch.setenv("PANTHER_IVY_TICKET_CLAIM", "1")
    checkout = tmp_path / "checkout"
    _held_ticket(checkout)

    out = _run_in_process(monkeypatch, capsys, _typed(prompt, checkout))

    assert _context(out) is None, out
    assert "maps" not in out["systemMessage"], out
    assert _claim(ws) == _HELD


def test_a_turn_end_never_lists_the_maps(ws, tmp_path, monkeypatch, capsys):
    """Stop is outside the ``additionalContext`` allowlist: context there re-opens the turn."""
    monkeypatch.setenv("PANTHER_IVY_TICKET_CLAIM", "1")
    checkout = tmp_path / "checkout"
    _held_ticket(checkout)

    out = _run_in_process(monkeypatch, capsys, _typed("/ivy status", checkout, event="Stop"))

    assert _context(out) is None, out
    assert "maps" not in out["systemMessage"], out


def test_with_no_tracker_the_model_is_told_the_maps_were_not_listed(
    ws, tmp_path, monkeypatch, run_hook
):
    monkeypatch.setenv("PANTHER_IVY_TICKET_CLAIM", "1")
    outside = tmp_path / "no-tracker"
    outside.mkdir()
    why = f"no .scratch/<map>/map.md above {outside}"

    out = run_hook(SYNC, payload=_typed("/ivy status", outside))

    assert _context(out) == (
        _MAPS_LEAD + f"Hand-run maps (enable_ticket_claim): not listed ({why})"
    ), out
    assert _message(out) == (
        f"[ivy-statusline] maps not listed for /ivy status ({why}); {_MODEL_NOT_READ}; "
        f"{_lsp_quiet(ws)}; claim not read ({why}); nothing recorded; {_NO_CACHED_MCP}"
    ), out


def test_a_scan_that_did_not_finish_lists_nothing_and_records_nothing(
    ws, tmp_path, monkeypatch, run_hook
):
    monkeypatch.setenv("PANTHER_IVY_TICKET_CLAIM", "1")
    checkout = tmp_path / "checkout"
    _held_ticket(checkout)
    (checkout / ".scratch" / "a-map" / "issues" / "02-broken.md").mkdir()
    why = ".scratch/a-map/issues/02-broken.md could not be opened"

    out = run_hook(SYNC, payload=_typed("/ivy status", checkout))

    assert _context(out) == (
        _MAPS_LEAD + f"Hand-run maps (enable_ticket_claim): not listed ({why})"
    ), out
    assert _message(out) == (
        f"[ivy-statusline] maps not listed for /ivy status ({why}); {_MODEL_NOT_READ}; "
        f"{_lsp_quiet(ws)}; claim not read ({why}); nothing recorded; {_NO_CACHED_MCP}"
    ), out
    assert _claim(ws) is None


def test_a_typed_ivy_status_reads_the_headers_once(ws, tmp_path, monkeypatch, capsys):
    """The claim and the rows come from one scan: two would each spend the scan's budget."""
    import lib.ticket_claim as ticket_claim

    monkeypatch.setenv("PANTHER_IVY_TICKET_CLAIM", "1")
    checkout = tmp_path / "checkout"
    _held_ticket(checkout)
    calls: list[Path] = []
    real = ticket_claim.scan_tracker

    def _counted(root, **kwargs):
        calls.append(root)
        return real(root, **kwargs)

    monkeypatch.setattr(ticket_claim, "scan_tracker", _counted)
    monkeypatch.setattr(
        ticket_claim, "held_tickets", lambda *a, **k: pytest.fail("a second scan")
    )

    out = _run_in_process(monkeypatch, capsys, _typed("/ivy status", checkout))

    assert len(calls) == 1, calls
    assert _claim(ws) == _HELD
    assert "yours: 01" in (_context(out) or ""), out


# --- Registration and budget ------------------------------------------------------------------


def test_sync_is_registered_on_both_turn_boundary_events():
    hooks = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text())["hooks"]
    for event in _TURN_EVENTS:
        entries = [
            hook
            for group in hooks[event]
            for hook in group["hooks"]
            if hook["command"].endswith('/hooks/scripts/statusline/sync.py"')
        ]
        assert len(entries) == 1, (event, entries)
        assert entries[0]["timeout"] == 5, entries


def test_a_several_megabyte_mcp_log_stays_inside_the_budget(ws, server_evidence_seeds, run_hook):
    """The ticket's budget clause: the read is the whole log, one pass, as in ``indexing-ready.py``.

    The largest live MCP log on 2026-10-05 was 4 MB; one token pass over it took ~30 ms. The hook
    runs under a 5 s registration, and a hook cannot report its own timeout, so the whole process
    (interpreter start and imports included) is timed from outside.
    """
    filler = "2026-10-05 10:35:48 INFO ivy_lsp.mcp: tool call served in 12 ms (padding line)\n"
    body = _BUILDING_MCP + filler * (4 * 1024 * 1024 // len(filler)) + "[INDEX-MODEL-READY] x\n"
    server_evidence_seeds.log(SID, os.getpid(), body)

    started = time.perf_counter()
    out = run_hook(SYNC, payload=_payload("UserPromptSubmit"))
    elapsed = time.perf_counter() - started

    assert "model: ready" in out["systemMessage"], out
    assert elapsed < 3.0, f"sync.py took {elapsed:.2f} s on a 4 MB MCP log (registration: 5 s)"


def test_a_heal_attempt_beside_a_model_read_stays_inside_the_budget(
    ws, server_evidence_seeds, run_hook
):
    """Both steps of one run share the 5 s registration, and the heal can wait on ``ps``.

    The PID file names this test's own process. Where ``ps`` runs, the heal lands; where a sandbox
    refuses it, the heal declines on an undetermined process. Either is an attempt.
    """
    _seed_mcp(ws, _DOWN)
    pid_file = server_evidence_seeds.pid(SID, os.getpid())
    os.utime(pid_file, (MCP_RECORDED_AT + 5, MCP_RECORDED_AT + 5))
    server_evidence_seeds.log(SID, os.getpid(), _READY_MCP)

    started = time.perf_counter()
    out = run_hook(SYNC, payload=_payload("Stop"))
    elapsed = time.perf_counter() - started

    message = out["systemMessage"]
    assert "mcp: up (was: down) recorded to " in message or "mcp left down (" in message, message
    assert elapsed < 3.0, (
        f"sync.py took {elapsed:.2f} s on a heal attempt beside a model read (registration: 5 s)"
    )


# --- The guard's event: the run's own, not SessionStart --------------------------------------------
#
# Multi-lens Review 16, finding 16-078, folded into 53 by the user's ruling: ``run_hook_main`` calls
# the event callable once, after reading stdin and before ``main()`` (``lib/hook_utils/io.py``), and
# ``_guard_event`` returned what ``main()`` had not yet published. So every run was recorded as
# SessionStart, and a crash emitted a SessionStart envelope -- on Stop, an injection the event does
# not take.


def _outcome_rows(sid: str = SID) -> list[dict]:
    path = Path(os.environ["IVY_OBSERVABILITY_DIR"]) / "sessions" / sid / "hook-outcomes.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


@pytest.mark.parametrize("event", ["UserPromptSubmit", "Stop", "PostToolUse", "SessionStart"])
def test_the_outcome_record_names_the_event_the_run_served(ws, run_hook, event):
    payload = _payload(event)
    if event == "PostToolUse":
        payload["tool_name"] = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workspace"

    run_hook(SYNC, payload=payload)

    rows = [row for row in _outcome_rows() if row.get("hook") == "statusline/sync.py"]
    assert [row["phase"] for row in rows] == ["start", "end"], rows
    assert {row["event"] for row in rows} == {event}, rows


@pytest.mark.parametrize("event", ["Stop", "UserPromptSubmit"])
def test_a_crash_is_reported_under_the_event_the_run_served(ws, tmp_path, event):
    """The crash guard emits under the resolved event: on Stop, no hook-specific output at all."""
    wrapper = tmp_path / "crashing-sync.py"
    wrapper.write_text(
        "\n".join(
            [
                "import importlib.util, sys",
                f"sys.path.insert(0, {str(SCRIPTS)!r})",
                f"spec = importlib.util.spec_from_file_location('sync_under_test', {str(SYNC)!r})",
                "mod = importlib.util.module_from_spec(spec)",
                "spec.loader.exec_module(mod)",
                "from lib.hook_utils import run_hook_main",
                "def boom():",
                "    raise RuntimeError('boom')",
                "run_hook_main(mod._guard_event, boom)",
                "",
            ]
        )
    )
    proc = subprocess.run(
        [plugin_python(), str(wrapper)],
        input=json.dumps(_payload(event)),
        capture_output=True,
        text=True,
        timeout=20,
        env=dict(os.environ),
    )

    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert "[ivy-hook] ERROR" in out["systemMessage"], out
    if event == "Stop":
        assert "hookSpecificOutput" not in out, out
    else:
        assert out["hookSpecificOutput"]["hookEventName"] == event, out
    crash_rows = [row for row in _outcome_rows() if row.get("outcome") == "crash"]
    assert [row["event"] for row in crash_rows] == [event], crash_rows


# --- lsp ----------------------------------------------------------------------------------------


def _lsp(ws: Path) -> dict | None:
    path = _session_file(ws)
    if not path.exists():
        return None
    section = json.loads(path.read_text()).get("lsp")
    if section is not None:
        section = dict(section)
        section.pop("last_checked_at", None)
    return section


@pytest.mark.parametrize("event", _TURN_EVENTS)
def test_a_running_language_server_is_recorded_with_no_ivy_tools_call(
    ws, server_evidence_seeds, monkeypatch, capsys, event
):
    """After a ``/clear`` nothing else rewrites ``lsp`` until an ivy-tools call; a turn boundary does."""
    server_evidence_seeds.log(SID, os.getpid(), "Indexed 5 files\n", mode="lsp")
    out = _run_in_process(monkeypatch, capsys, _payload(event))
    assert _lsp(ws) == {"status": "ready"}
    assert "lsp: ready (was: not started) recorded to " in out["systemMessage"], out


def test_an_unchanged_lsp_writes_nothing(ws, server_evidence_seeds, monkeypatch, capsys):
    server_evidence_seeds.log(SID, os.getpid(), "Indexed 5 files\n", mode="lsp")
    outcome = door(ws, SID).write(
        {"lsp": {"status": "ready", "last_checked_at": OLD_STAMP}}
    )
    assert outcome.written, outcome
    out = _run_in_process(monkeypatch, capsys, _payload("Stop"))
    assert "lsp unchanged (ready); nothing written to " in out["systemMessage"], out
    stored = json.loads(_session_file(ws).read_text())["lsp"]
    assert stored["last_checked_at"] == OLD_STAMP


def test_borrowed_lsp_logs_alone_record_nothing(ws, server_evidence_seeds, monkeypatch, capsys):
    server_evidence_seeds.log(
        SID, os.getpid(), f"[ivy-lsp] Session id resolved: {SID} (source: session file)\n", mode="lsp"
    )
    out = _run_in_process(monkeypatch, capsys, _payload("Stop"))
    assert _lsp(ws) == {"status": "not started"}
    assert "lsp not read (no attributable LSP log of this session's); nothing recorded" in (
        out["systemMessage"]
    ), out
