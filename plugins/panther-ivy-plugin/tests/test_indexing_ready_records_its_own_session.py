"""``mcp/indexing-ready.py`` records this session's own ``lsp``, and says unknown honestly.

Statusline Repair map, ticket 19, landing ticket 10's rulings for the readiness
writer (W4):

- **Q5/Q9** -- the ``lsp`` Session section is written to this session's file,
  ``statusline-session.json`` in its Session folder, never the shared
  ``default`` partition.
- **Q3** -- the six-denial escape allows the call but records ``indexing``: the
  hook let the call through because it stopped waiting, not because the LSP
  finished, and it recorded ``ready`` until 19.

The escape's wire probe (owed by plan-time ruling P4) is
``mcp-indexing-ready-indexing-deny`` since Statusline Repair ticket 43, on a
seeded LSP log: no real route exists in a probe (43's plan-time ruling P1).
It replaced ``mcp-indexing-ready-deny``. These in-process cases stay the
escape's unit evidence.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import time
from pathlib import Path

import pytest

from tests._statusline_files import group_file, session_file

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from lib.side_state import INDEXING_DENY, side_state  # noqa: E402

INDEXING_READY = SCRIPTS / "mcp" / "indexing-ready.py"
SID = "ready-own-session"


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "panther_ivy"
    (root / "protocol-testing").mkdir(parents=True)
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(root))
    return root


@pytest.fixture
def starting_server(server_evidence_seeds) -> None:
    """This session's MCP server starting up, its LSP log fresh and not yet indexed."""
    server_evidence_seeds.log(
        SID, os.getpid(), "Starting ivy-lsp MCP server (workspace: x)\n"
    )
    server_evidence_seeds.log(SID, os.getpid(), "INFO indexing...\n", mode="lsp")


def _run_in_process(
    monkeypatch: pytest.MonkeyPatch,
    capsys,
    denials: int = 0,
    *,
    offline: bool = False,
    pid_state: str | None = None,
) -> dict:
    """Run the hook's ``main`` for this session, and return the envelope it printed.

    Args:
        denials: Which denial in a row this call is if the hook counts one; 0 leaves
            the count as it is.
        offline: Whether the workspace has an offline index, graded fresh.
        pid_state: What every process id reads as; the real reading if omitted.
    """
    spec = importlib.util.spec_from_file_location("t19_indexing_ready", INDEXING_READY)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    payload = {"session_id": SID}
    monkeypatch.setattr(mod, "read_stdin", lambda: payload)
    if offline:
        bgp = Path(os.environ["IVY_WORKSPACE_ROOT"]) / "protocol-testing" / "bgp"
        (bgp / ".ivy-index").mkdir(parents=True, exist_ok=True)
        fresh = mod.freshness.Freshness(mod.freshness.FRESH)
        monkeypatch.setattr(mod.freshness, "index_freshness", lambda _home: fresh)
    if denials:
        counted = side_state(payload).update(INDEXING_DENY, lambda _count: denials - 1)
        assert counted.applied
    if pid_state is not None:
        monkeypatch.setattr(
            importlib.import_module("lib.hook_utils.session"), "pid_state", lambda pid: pid_state
        )
    mod.main()
    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    return json.loads(lines[-1])


def _lsp(ws: Path) -> dict:
    return json.loads(session_file(ws, SID).read_text())["lsp"]


def test_the_escape_after_six_denials_records_indexing_not_ready(
    ws, starting_server, monkeypatch, capsys
):
    out = _run_in_process(monkeypatch, capsys, denials=7)

    assert "permissionDecision" not in json.dumps(out), out
    assert "[ivy-indexing] allowing after 7 denials" in out["systemMessage"]
    assert _lsp(ws)["status"] == "indexing"


def test_a_counted_deny_records_indexing_in_this_sessions_file(
    ws, starting_server, monkeypatch, capsys
):
    out = _run_in_process(monkeypatch, capsys, denials=3)

    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert _lsp(ws)["status"] == "indexing"
    assert not group_file(ws).exists()


# --- Ticket 21: the ``lsp`` write follows this session's LSP log --------------
#
# Plan-time ruling R1: the gate's decisions are unchanged, but what it records
# is what the LSP log says. Until 21 Signal 2 ("offline index present") and
# Signal 3 (a warm MCP model) recorded ``ready`` -- the steady state, true while
# this session's LSP was still scanning -- so ``lsp:idx k/N`` could not appear.

_PROGRESS = (
    "x INFO: [INDEX-PROGRESS] scan 646/646\nx INFO: [INDEX-PROGRESS] merge 412/646\n"
)
_COUNTS = {
    "status": "indexing",
    "indexing": {"phase": "merge", "done": 412, "total": 646},
}


def _section(ws: Path) -> dict:
    section = _lsp(ws)
    section.pop("last_checked_at", None)
    return section


def test_an_offline_index_mid_scan_allows_and_records_the_scans_progress(
    ws, server_evidence_seeds, monkeypatch, capsys
):
    server_evidence_seeds.log(SID, os.getpid(), _PROGRESS, mode="lsp")

    out = _run_in_process(monkeypatch, capsys, offline=True, pid_state="alive")

    assert "[ivy-ready] offline index present" in out["systemMessage"], out
    assert "permissionDecision" not in json.dumps(out)
    assert _section(ws) == _COUNTS


def test_an_offline_index_with_no_lsp_log_of_this_session_records_not_started(
    ws, server_evidence_seeds, monkeypatch, capsys
):
    """Statusline Repair 61 (R8): with the ``.lsp.json`` LSP joined to its session, no LSP log of
    this session means Claude Code has not launched it yet -- no ``.ivy`` file touched -- so the
    bar says ``not started``. It said ``unknown`` (``lsp:?``) while that LSP's log was refused.
    """
    out = _run_in_process(monkeypatch, capsys, offline=True, pid_state="alive")

    assert "[ivy-ready] offline index present" in out["systemMessage"], out
    assert _section(ws) == {"status": "not started"}


def test_a_resumed_launch_records_not_started_over_the_previous_launchs_log(
    ws, server_evidence_seeds, monkeypatch, capsys, claude_launch
):
    """Statusline Repair 48 (plan-time rulings P2/P3): on a ``--resume`` the previous launch's LSP
    log is this session's by name, and its dead owner read ``down`` at every ivy-tools call until
    Claude Code relaunched the LSP (61's addendum). A log born before this Claude Code process
    started is no log, so the call records ``not started``, as a fresh start does.
    """
    server_evidence_seeds.log(SID, 999999, "x INFO: Indexed 646 of 646 files\n", mode="lsp")
    claude_launch.record(SID, time.time() + 120)

    out = _run_in_process(monkeypatch, capsys, offline=True, pid_state="dead")

    assert "[ivy-ready] offline index present" in out["systemMessage"], out
    assert _section(ws) == {"status": "not started"}


# --- Statusline Repair 61: the two advisories record the LSP too -------------
#
# Until 61 neither advisory wrote ``lsp``, so a session whose offline index was stale and whose
# model was not yet warm kept ``lsp: null`` -- ``lsp:?`` -- with its LSP indexed (measured
# 2026-10-05 on bgp, ``stale_major``). Each now records what the LSP log says, as every other
# path does (ticket 21's R1).


def test_mcp_starting_with_no_lsp_log_records_not_started(
    ws, server_evidence_seeds, monkeypatch, capsys
):
    server_evidence_seeds.log(
        SID, os.getpid(), "Starting ivy-lsp MCP server (workspace: x)\n"
    )

    out = _run_in_process(monkeypatch, capsys, pid_state="alive")

    assert "[ivy-ready] MCP up, LSP log stale — allowing" in out["systemMessage"], out
    assert _section(ws) == {"status": "not started"}
    # Ticket 52: a read MCP log with no pre-warm token yet is a model ``starting``.
    assert _model(ws) == {"status": "starting"}


def test_an_uncertain_status_records_what_the_lsp_log_says(
    ws, server_evidence_seeds, monkeypatch, capsys
):
    mcp_log = server_evidence_seeds.log(SID, os.getpid(), "nothing useful here\n")
    past = mcp_log.stat().st_mtime - 600
    os.utime(mcp_log, (past, past))
    server_evidence_seeds.log(SID, os.getpid(), _PROGRESS, mode="lsp")

    out = _run_in_process(monkeypatch, capsys, pid_state="alive")

    assert "[ivy-ready] MCP server status uncertain" in out["systemMessage"], out
    assert _section(ws) == _COUNTS


@pytest.mark.parametrize("denials", [3, 7], ids=["deny", "escape"])
def test_the_deny_and_the_escape_carry_the_scans_progress(
    ws, server_evidence_seeds, monkeypatch, capsys, denials
):
    server_evidence_seeds.log(
        SID, os.getpid(), "Starting ivy-lsp MCP server (workspace: x)\n"
    )
    server_evidence_seeds.log(SID, os.getpid(), _PROGRESS, mode="lsp")

    _run_in_process(monkeypatch, capsys, denials, pid_state="alive")

    assert _section(ws) == _COUNTS


def test_the_indexed_line_replaces_the_progress_with_a_bare_ready(
    ws, server_evidence_seeds, monkeypatch, capsys
):
    """17's replace rule: ``ready`` drops ``indexing`` rather than keeping a stale count."""
    server_evidence_seeds.log(
        SID, os.getpid(), "Starting ivy-lsp MCP server (workspace: x)\n"
    )
    log = server_evidence_seeds.log(SID, os.getpid(), _PROGRESS, mode="lsp")
    _run_in_process(monkeypatch, capsys, 3, pid_state="alive")
    assert _section(ws) == _COUNTS

    log.write_text(log.read_text() + "x INFO: Indexed 646 of 646 files, 10086 symbols\n")
    out = _run_in_process(monkeypatch, capsys, pid_state="alive")

    assert "[ivy-ready] LSP Phase 1 indexing finished" in out["systemMessage"], out
    assert _section(ws) == {"status": "ready"}


# --- Statusline Repair 52: every ivy-tools call records ``model`` beside ``lsp`` --------------
#
# Plan-time ruling P5: the MCP log is read before Signal 1, so the allows that never needed it --
# an indexed LSP, an offline index -- record this session's semantic model too, and one ivy-tools
# call after the model lands records ``ready``. The gate's decisions are unchanged.

#: A model build past its reporting deadline (tokens verbatim from a real 10-05 MCP log).
_LATE_MCP = (
    "Starting ivy-lsp MCP server (workspace: x)\n"
    "[INDEX-PREWARM] Starting model pre-warm...\n"
    "[INDEX-MODEL-DEADLINE] SemanticModel build passed its 600 s reporting deadline; still running\n"
)
_LATE = {"status": "building", "late": True}
_INDEXED = "x INFO: Indexed 646 of 646 files, 10086 symbols\n"


def _model(ws: Path) -> dict | None:
    model = json.loads(session_file(ws, SID).read_text()).get("model")
    if model is not None:
        model.pop("last_checked_at", None)
    return model


@pytest.mark.parametrize(
    ("lsp_log", "offline", "line"),
    [
        (_INDEXED, False, "[ivy-ready] LSP Phase 1 indexing finished"),
        (_PROGRESS, True, "[ivy-ready] offline index present"),
    ],
    ids=["signal-1-lsp-indexed", "signal-2-offline-index"],
)
def test_an_allow_that_needed_no_mcp_log_records_the_model(
    ws, server_evidence_seeds, monkeypatch, capsys, lsp_log, offline, line
):
    server_evidence_seeds.log(SID, os.getpid(), _LATE_MCP)
    server_evidence_seeds.log(SID, os.getpid(), lsp_log, mode="lsp")

    out = _run_in_process(monkeypatch, capsys, offline=offline, pid_state="alive")

    assert line in out["systemMessage"], out
    assert "permissionDecision" not in json.dumps(out)
    assert _model(ws) == _LATE


def test_a_warm_model_allows_and_records_ready(ws, server_evidence_seeds, monkeypatch, capsys):
    server_evidence_seeds.log(
        SID,
        os.getpid(),
        "Starting ivy-lsp MCP server (workspace: x)\n[INDEX-MODEL-READY] SemanticModel pre-warmed\n",
    )
    server_evidence_seeds.log(SID, os.getpid(), _PROGRESS, mode="lsp")

    out = _run_in_process(monkeypatch, capsys, pid_state="alive")

    assert "[ivy-ready] MCP semantic model pre-warmed" in out["systemMessage"], out
    assert _model(ws) == {"status": "ready"}
    assert _section(ws) == _COUNTS


@pytest.mark.parametrize("denials", [3, 7], ids=["deny", "escape"])
def test_the_deny_and_the_escape_record_the_model(
    ws, server_evidence_seeds, monkeypatch, capsys, denials
):
    server_evidence_seeds.log(SID, os.getpid(), _LATE_MCP)
    server_evidence_seeds.log(SID, os.getpid(), _PROGRESS, mode="lsp")

    _run_in_process(monkeypatch, capsys, denials, pid_state="alive")

    assert _model(ws) == _LATE
    assert _section(ws) == _COUNTS


def test_an_uncertain_status_records_the_model_too(ws, server_evidence_seeds, monkeypatch, capsys):
    mcp_log = server_evidence_seeds.log(SID, os.getpid(), "nothing useful here\n")
    past = mcp_log.stat().st_mtime - 600
    os.utime(mcp_log, (past, past))
    server_evidence_seeds.log(SID, os.getpid(), _PROGRESS, mode="lsp")

    out = _run_in_process(monkeypatch, capsys, pid_state="alive")

    assert "[ivy-ready] MCP server status uncertain" in out["systemMessage"], out
    assert _model(ws) == {"status": "starting"}


def test_no_mcp_log_records_no_model(ws, server_evidence_seeds, monkeypatch, capsys):
    server_evidence_seeds.log(SID, os.getpid(), _INDEXED, mode="lsp")

    _run_in_process(monkeypatch, capsys, pid_state="alive")

    assert _model(ws) is None
    assert _section(ws) == {"status": "ready"}


def test_the_escapes_wire_case_prints_this_sessions_file_from_its_session_folder():
    # The wire case reads the escape's record from the stream: its last turn prints this
    # session's statusline file, and its stream check is that file's `lsp` record with the
    # quotes stripped. The statusline cache holds only the workspace's shared sections, so a
    # path under it prints nothing and the check can only miss.
    case_file = PLUGIN_ROOT / "scripts" / "probe" / "cases" / "mcp-indexing-ready-indexing-deny.json"
    case = json.loads(case_file.read_text())
    last = case["messages"][-1]
    assert "cat {obs}/sessions/{sid}/statusline-session.json | tr -d '\"'" in last
    assert "statusline-cache" not in last
    needle = "lsp:{status:indexing,indexing:{phase:scan,done:33,total:646}"
    stream = [f for f in case["expect"]["files"] if f["path"] == "{run}/stream.jsonl"]
    assert stream == [{"path": "{run}/stream.jsonl", "contains": needle}]
