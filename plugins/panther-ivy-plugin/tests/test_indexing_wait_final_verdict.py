"""``mcp/indexing-wait.py`` writes SessionStart's final ``mcp`` verdict, and names it.

Statusline Repair map, ticket 19, landing ticket 10's rulings for the startup
wait (W2):

- **Q2/Q7** -- its write is the final one, unmarked, in this session's file
  (Q9); it replaces ``workspace/detect.py``'s provisional ``starting``.
- **Q3, plan-time ruling P2** -- the verdict names what the evidence shows.
  Until 19 everything not ready was ``down`` with ``last_error:
  startup-timeout``: a crash, a death, and a live server whose model was still
  warming all read the same.

Driven in-process through ``main()``: the hook's own waits run on a fake clock,
against this session's evidence seeded where its launcher writes it, so nothing
waits for real and no case tells the hook what a wait found.

``TestTheStartupGrace`` lands ticket 26's rulings (ticket 27): with no log and no
PID file of this session's server yet, the wait polls a short grace for one to
appear, charged inside the wait's budget, and runs only with a
Workspace root.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import lib.statusline_cache as sc  # noqa: E402

INDEXING_WAIT = SCRIPTS / "mcp" / "indexing-wait.py"
SID = "wait-final-session"
SERVER_PID = 4242


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "panther_ivy"
    (root / "protocol-testing").mkdir(parents=True)
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(root))
    return root


#: What a PID's liveness reads: one state for every PID, or a callable given the PID.
PidState = str | Callable[[int], str]


class _FakeClock:
    """A monotonic clock that moves only when the hook sleeps.

    It starts at ``START``, not at 0, so a deadline the hook counted from anything but its own
    start would miss by ``START``. ``events`` maps an offset from the start to a callable run once
    the clock reaches it, so a test can make this session's server appear, or die, at a chosen
    moment of the wait. ``last_read`` is the offset at which the hook last read the clock.
    """

    START = 1000.0

    def __init__(self, events: dict | None = None) -> None:
        self.t = self.START
        self.last_read = 0.0
        self.slept: list[float] = []
        self._events = sorted((events or {}).items())

    @property
    def elapsed(self) -> float:
        """How far the clock has moved since it started."""
        return self.t - self.START

    def now(self) -> float:
        self.last_read = self.elapsed
        return self.t

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.t += seconds
        while self._events and self._events[0][0] <= self.elapsed:
            self._events.pop(0)[1]()


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, INDEXING_WAIT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_on(monkeypatch: pytest.MonkeyPatch, clock: _FakeClock):
    """Load the startup wait with ``clock`` as its clock, and return it.

    The hook reads its start from ``time.monotonic()`` as it loads, so the standard library's clock
    is ``clock`` for that load alone. The hook is loaded once on the real clock first: that puts
    every library it imports in ``sys.modules``, so none of them binds the fake clock at its own
    import and keeps it after this test.
    """
    _load("t19_indexing_wait_imports")
    with monkeypatch.context() as patch:
        patch.setattr(time, "monotonic", clock.now)
        patch.setattr(time, "sleep", clock.sleep)
        mod = _load("t19_indexing_wait")
    monkeypatch.setattr(mod, "time", SimpleNamespace(monotonic=clock.now, sleep=clock.sleep))
    return mod


def _graced_run(
    monkeypatch,
    capsys,
    clock: _FakeClock,
    pid_states: dict[int, str] | None = None,
    *,
    source: str = "startup",
    pid_state: PidState = "alive",
) -> dict:
    """Run the hook's ``main()`` with its real waits on ``clock``; return the envelope, message cleaned.

    A PID reads its value in ``pid_states``, looked up at each lookup so a clock event can change a
    process's liveness mid-run, else ``pid_state``: a state, or a callable given the PID.
    ``source`` is the payload's, and it sets the grace: the whole budget on a resume, 5 s
    otherwise.
    """
    mod = _load_on(monkeypatch, clock)
    monkeypatch.setattr(mod, "read_stdin", lambda: {"source": source, "session_id": SID})
    states = pid_states if pid_states is not None else {}
    fallback = pid_state if callable(pid_state) else (lambda pid: pid_state)
    monkeypatch.setattr(
        importlib.import_module("lib.hook_utils.session"),
        "pid_state",
        lambda pid: states[pid] if pid in states else fallback(pid),
    )
    mod.main()
    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    envelope = json.loads(lines[-1])
    envelope["rawSystemMessage"] = envelope["systemMessage"]
    envelope["systemMessage"] = _strip(envelope["systemMessage"])
    return envelope


def _run(
    monkeypatch: pytest.MonkeyPatch,
    capsys,
    *,
    pid_state: PidState = "alive",
    clock: _FakeClock | None = None,
) -> dict:
    """Run the hook from a startup on this session's seeded evidence; return its envelope.

    Every PID reads ``pid_state``. A file seeded before the run is listed at the first look and
    counts for this launch while its process is alive or undetermined; a file seeded by a
    ``clock`` event appears after the first look, so it is this launch's whatever its process.
    ``TestTheStartupGrace`` and ``TestAResumeJudgesOnlyThisLaunchsServer`` test the grace and the
    first look themselves; these cases test the verdict that follows them.
    """
    return _graced_run(monkeypatch, capsys, clock or _FakeClock(), pid_state=pid_state)


def _main(monkeypatch: pytest.MonkeyPatch, capsys, **kwargs) -> str:
    return _run(monkeypatch, capsys, **kwargs)["systemMessage"]


def _context(envelope: dict) -> str:
    return envelope.get("hookSpecificOutput", {}).get("additionalContext", "")


def _dies_at_the_deadline(clock: _FakeClock, budget: float = 10.0):
    """A process alive until the hook reads its deadline on ``clock``, dead from then on.

    The wait looks at the PID files before it reads the clock, so its last look finds the process
    alive and only the final verdict's read finds it dead.
    """
    return lambda pid: "dead" if clock.last_read >= budget else "alive"


def _strip(message: str) -> str:
    """The hook's own line, without what ``emit_hook_output`` wraps around it.

    In-process, the injection ledger cannot see the payload and leads with its
    ``WARN: … | ``; a line with model context ends `` -> model <size>``. The
    write-result check's warning is never stripped (Statusline Repair ticket 39,
    plan-time ruling P2): a case whose line carries it fails here.
    """
    if message.startswith("WARN:") and " | " in message:
        block, message = message.split(" | ", 1)
        assert sc.UNREAD_WRITE_MARK not in block, block
    return re.sub(r" -> model .*$", "", message)


def _mcp(ws: Path) -> dict:
    mcp = json.loads(sc.session_path_for(str(ws), SID).read_text())["mcp"]
    mcp.pop("last_checked_at")
    return mcp


class TestTheVerdictNamesTheEvidence:
    def test_a_ready_server_is_up(self, ws, server_evidence_seeds, monkeypatch, capsys):
        server_evidence_seeds.log(SID, SERVER_PID, READY_AND_WARM)

        _main(monkeypatch, capsys)

        assert _mcp(ws) == {"status": "up"}

    def test_a_crash_is_down_and_crashed(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        server_evidence_seeds.log(SID, SERVER_PID, "booting\n[MCP-FATAL] boom\n")

        msg = _main(monkeypatch, capsys)

        assert _mcp(ws) == {"status": "down", "last_error": "crashed"}
        assert "[ivy-indexing] crashed after" in msg

    def test_a_death_is_down_and_died(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """The PID file appears after the first look, so it is this launch's, and its process is
        dead: the wait ends on it.
        """
        server_evidence_seeds.log(SID, SERVER_PID, "booting\n")
        clock = _FakeClock({1.0: lambda: server_evidence_seeds.pid(SID, SERVER_PID)})

        msg = _main(monkeypatch, capsys, pid_state="dead", clock=clock)

        assert _mcp(ws) == {"status": "down", "last_error": "died"}
        assert "[ivy-indexing] died after" in msg

    def test_tools_registered_at_the_deadline_is_up(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """Live, its model still warming: liveness is up; readiness is the lsp segment's."""
        server_evidence_seeds.log(SID, SERVER_PID, "[MCP-READY] x\n")

        _main(monkeypatch, capsys)

        assert _mcp(ws) == {"status": "up"}

    def test_a_live_pid_and_no_tools_at_the_deadline_is_starting(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        server_evidence_seeds.log(SID, SERVER_PID, "booting\n")
        server_evidence_seeds.pid(SID, SERVER_PID)

        _main(monkeypatch, capsys, pid_state="alive")

        assert _mcp(ws) == {"status": "starting"}

    def test_an_unreadable_pid_at_the_deadline_is_unknown(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        server_evidence_seeds.log(SID, SERVER_PID, "booting\n")
        server_evidence_seeds.pid(SID, SERVER_PID)

        _main(monkeypatch, capsys, pid_state="unknown")

        assert _mcp(ws) == {"status": "unknown"}

    def test_a_pid_dead_by_the_deadline_is_down_and_died(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """Alive at every look of the wait, dead when the final verdict reads it."""
        server_evidence_seeds.log(SID, SERVER_PID, "booting\n")
        clock = _FakeClock({1.0: lambda: server_evidence_seeds.pid(SID, SERVER_PID)})

        _main(monkeypatch, capsys, pid_state=_dies_at_the_deadline(clock), clock=clock)

        assert _mcp(ws) == {"status": "down", "last_error": "died"}

    def test_nothing_of_this_sessions_at_the_deadline_is_a_startup_timeout(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """A log with no tools registered and no PID file: the server never came up."""
        server_evidence_seeds.log(SID, SERVER_PID, "booting\n")

        msg = _main(monkeypatch, capsys)

        assert _mcp(ws) == {"status": "down", "last_error": "startup-timeout"}
        assert "[ivy-indexing] timed out after" in msg


class TestTheFinalReplacesTheProvisional:
    def test_the_final_write_replaces_a_provisional_starting(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        server_evidence_seeds.log(SID, SERVER_PID, READY_AND_WARM)
        # Read, so the seed's own result is not reported on the hook's line (ticket 39).
        assert sc.update_session_section(
            str(ws), SID, "mcp", {"status": "starting", sc.PROVISIONAL: True}
        ).written

        msg = _main(monkeypatch, capsys)

        assert _mcp(ws) == {"status": "up"}
        # ``+lsp``: no LSP log of this session records ``not started`` (Statusline Repair 61).
        assert msg.endswith(
            f"; recorded mcp+lsp+model status to {sc.session_path_for(str(ws), SID)}"
        ), msg
        assert not sc.cache_path_for(str(ws), "default").exists()


class TestTheLspSectionCarriesTheScan:
    """Ticket 21: a deadline reached mid-scan records how far the scan got."""

    def _lsp(self, ws: Path) -> dict:
        lsp = json.loads(sc.session_path_for(str(ws), SID).read_text())["lsp"]
        lsp.pop("last_checked_at")
        return lsp

    def test_still_indexing_at_the_deadline_records_the_counts(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        server_evidence_seeds.log(SID, SERVER_PID, READY_AND_WARM)
        server_evidence_seeds.log(
            SID, SERVER_PID, "x INFO: [INDEX-PROGRESS] merge 412/646\n", mode="lsp"
        )

        msg = _main(monkeypatch, capsys, pid_state="alive")

        assert self._lsp(ws) == {
            "status": "indexing",
            "indexing": {"phase": "merge", "done": 412, "total": 646},
        }
        assert "; recorded mcp+lsp+model status to" in msg, msg

    def test_still_indexing_with_no_progress_line_is_a_bare_indexing(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        server_evidence_seeds.log(SID, SERVER_PID, READY_AND_WARM)
        server_evidence_seeds.log(SID, SERVER_PID, "INFO indexing...\n", mode="lsp")

        _main(monkeypatch, capsys, pid_state="alive")

        assert self._lsp(ws) == {"status": "indexing"}

    def test_the_ready_lines_still_indexing_clause_carries_the_counts(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """Ticket 28: one LSP clause for the ready line and the timeout, with ``phase k/N``."""
        server_evidence_seeds.log(SID, SERVER_PID, READY_AND_WARM)
        server_evidence_seeds.log(
            SID, SERVER_PID, "x INFO: [INDEX-PROGRESS] merge 412/646\n", mode="lsp"
        )

        out = _run(monkeypatch, capsys, pid_state="alive")

        assert (
            " LSP: still indexing (merge 412/646). Wait 10 seconds for indexing to finish"
            in _context(out)
        ), _context(out)


#: This session's LSP log at 12:39:48.80 on 2026-10-03, two seconds before its startup wait's
#: deadline (ticket 28's second live instance; 27's evidence session read ``merge 264/646``).
MID_SCAN = "x INFO: [INDEX-PROGRESS] scan 646/646\nx INFO: [INDEX-PROGRESS] merge 594/646\n"
RETRY = "wait 10 seconds and retry the same call up to 3 times"


class TestTheDeadlineSaysAndRecordsTheEvidence:
    """Ticket 28: at the deadline the wait records this session's ``lsp`` and says what it recorded.

    Two live sessions reached the deadline mid-scan, recorded ``mcp: up`` with no ``lsp``, and told
    the model "MCP server did not start within 20s". ``lsp`` is now what this session's LSP log says
    (ticket 21's R1), read once, whatever the MCP wait's verdict; the model text names the ``mcp``
    verdict the same write records (plan-time rulings P1 and P2).
    """

    def _session(self, ws: Path) -> dict:
        return json.loads(sc.session_path_for(str(ws), SID).read_text())

    def _lsp(self, ws: Path) -> dict:
        lsp = self._session(ws)["lsp"]
        lsp.pop("last_checked_at")
        return lsp

    def test_tools_registered_mid_scan_records_the_counts(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        server_evidence_seeds.log(SID, SERVER_PID, "[MCP-READY] x\n")
        server_evidence_seeds.log(SID, SERVER_PID, MID_SCAN, mode="lsp")

        out = _run(monkeypatch, capsys, pid_state="alive")

        assert _mcp(ws) == {"status": "up"}
        assert self._lsp(ws) == {
            "status": "indexing",
            "indexing": {"phase": "merge", "done": 594, "total": 646},
        }
        assert out["systemMessage"].startswith("[ivy-indexing] timed out after"), out
        assert "; recorded mcp+lsp+model status to" in out["systemMessage"], out

    def test_no_tools_and_an_indexed_lsp_records_ready(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """The Question's edge: tools never registered, the LSP finished -- ``lsp: ready``."""
        server_evidence_seeds.log(SID, SERVER_PID, "booting\n")
        server_evidence_seeds.pid(SID, SERVER_PID)
        server_evidence_seeds.log(
            SID, SERVER_PID, "x INFO: Indexed 646 files in 9.2s\n", mode="lsp"
        )

        _run(monkeypatch, capsys, pid_state="alive")

        assert _mcp(ws) == {"status": "starting"}
        assert self._lsp(ws) == {"status": "ready"}

    def test_no_lsp_log_records_lsp_not_started(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """Statusline Repair 61 (R8): Claude Code launches its LSP at the first ``.ivy`` edit or
        LSP request, so at session start there is no LSP log of this session, and the bar says
        ``not started``. Until 61 nothing was recorded, which rendered ``lsp:?``.
        """
        server_evidence_seeds.log(SID, SERVER_PID, "[MCP-READY] x\n")

        out = _run(monkeypatch, capsys, pid_state="alive")

        assert self._lsp(ws) == {"status": "not started"}
        assert out["systemMessage"].endswith(
            f"; recorded mcp+lsp+model status to {sc.session_path_for(str(ws), SID)}"
        ), out
        assert " LSP: not started" in out["hookSpecificOutput"]["additionalContext"], out

    def test_a_starting_lsp_is_not_recorded(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """A log with neither an ``Indexed`` line nor progress reads ``starting``: ``mcp`` alone."""
        server_evidence_seeds.log(SID, SERVER_PID, "[MCP-READY] x\n")
        server_evidence_seeds.log(SID, SERVER_PID, "INFO booting\n", mode="lsp")

        _run(monkeypatch, capsys, pid_state="alive")

        assert "lsp" not in self._session(ws)

    def test_a_crash_still_records_the_lsp_it_reached(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        server_evidence_seeds.log(SID, SERVER_PID, "booting\n[MCP-FATAL] boom\n")
        server_evidence_seeds.log(SID, SERVER_PID, MID_SCAN, mode="lsp")

        _run(monkeypatch, capsys, pid_state="alive")

        assert _mcp(ws) == {"status": "down", "last_error": "crashed"}
        assert self._lsp(ws)["indexing"] == {"phase": "merge", "done": 594, "total": 646}

    # --- What the model is told (P2) ---------------------------------------------------------

    def test_tools_registered_is_up_and_not_ready_never_did_not_start(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        server_evidence_seeds.log(
            SID, SERVER_PID, "[MCP-READY] x\n[INDEX-PREWARM] Background load started\n"
        )
        server_evidence_seeds.log(SID, SERVER_PID, MID_SCAN, mode="lsp")

        context = _context(_run(monkeypatch, capsys, pid_state="alive"))

        assert "did not start" not in context, context
        assert context.startswith(
            "[ivy-indexing] MCP server up (tools registered) but not ready within 10s."
        ), context
        assert " Model: building" in context, context
        assert " LSP: still indexing (merge 594/646)." in context, context

    def test_an_undetermined_owner_is_said_on_the_up_line(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """Ticket 23's rule: a line built on a log whose owner ``ps`` cannot see says so."""
        server_evidence_seeds.log(SID, SERVER_PID, "[MCP-READY] x\n")

        context = _context(
            _run(monkeypatch, capsys, pid_state="unknown")
        )

        assert context.startswith(
            "[ivy-indexing] MCP server up (tools registered; log owner undetermined) "
            "but not ready within 10s."
        ), context

    def test_a_failed_prewarm_at_the_deadline_stays_loud(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """Ticket 15's R12: a failed pre-warm must never read as normal, here either."""
        server_evidence_seeds.log(
            SID, SERVER_PID, "[MCP-READY] x\n[INDEX-MODEL-FAILED] boom\n"
        )

        context = _context(_run(monkeypatch, capsys, pid_state="alive"))

        assert "PRE-WARM FAILED" in context, context

    def test_a_live_pid_with_no_tools_is_still_starting(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        server_evidence_seeds.log(SID, SERVER_PID, "booting\n")
        server_evidence_seeds.pid(SID, SERVER_PID)

        context = _context(_run(monkeypatch, capsys, pid_state="alive"))

        assert context.startswith(
            "[ivy-indexing] MCP server still starting after 10s"
        ), context
        assert RETRY in context, context

    def test_undetermined_liveness_is_not_judged(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        server_evidence_seeds.log(SID, SERVER_PID, "booting\n")
        server_evidence_seeds.pid(SID, SERVER_PID)

        context = _context(
            _run(monkeypatch, capsys, pid_state="unknown")
        )

        assert context.startswith("[ivy-indexing] MCP server not judged after 10s"), context
        assert "mcp/health.py" in context and RETRY in context, context

    def test_a_pid_dead_by_the_deadline_points_at_nct_health(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        server_evidence_seeds.log(SID, SERVER_PID, "booting\n")
        clock = _FakeClock({1.0: lambda: server_evidence_seeds.pid(SID, SERVER_PID)})

        context = _context(
            _run(monkeypatch, capsys, pid_state=_dies_at_the_deadline(clock), clock=clock)
        )

        assert context.startswith(
            "[ivy-indexing] MCP server process died before it registered its tools."
        ), context
        assert "/nct-health" in context and "retry" not in context, context

    def test_nothing_of_this_sessions_did_not_start(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """The one case where "did not start" is true: no tools, no PID file of this session's."""
        server_evidence_seeds.log(SID, SERVER_PID, "booting\n")

        context = _context(_run(monkeypatch, capsys, pid_state="alive"))

        assert context.startswith(
            "[ivy-indexing] WARNING: MCP server did not start within 10s"
        ), context
        assert "/nct-health" in context and "retry" not in context, context


# --- The startup grace (ticket 26's rulings R1-R3, landed by 27) -------------------------------


class TestTheStartupGrace:
    """With neither this session's MCP log nor its PID file on disk, the wait polls a grace.

    26 measured the skip this replaces as a race: the server takes its id from
    ``CLAUDE_CODE_SESSION_ID`` and its log and PID file appear 0.8-1.27 s after the
    21-43 ms hook had already decided "nothing is starting".
    """

    def test_a_log_that_appears_in_the_grace_runs_the_normal_wait(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        clock = _FakeClock(
            {
                1.0: lambda: server_evidence_seeds.log(
                    SID, os.getpid(), "[MCP-READY] x\n[INDEX-MODEL-READY] x\n"
                )
            }
        )

        out = _graced_run(monkeypatch, capsys, clock)

        assert clock.elapsed ==1.0, clock.slept
        assert _mcp(ws) == {"status": "up"}
        assert out["systemMessage"].startswith("[ivy-indexing] indexed (1s)"), out

    def test_a_pid_file_that_appears_in_the_grace_ends_it_too(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """The PID file alone ends the grace: the wait then times out on a live server
        with no tools yet, and records ``starting`` -- an expired grace records nothing.
        """
        clock = _FakeClock({1.0: lambda: server_evidence_seeds.pid(SID, SERVER_PID)})

        out = _graced_run(monkeypatch, capsys, clock)

        assert _mcp(ws) == {"status": "starting"}
        assert out["systemMessage"].startswith("[ivy-indexing] timed out after 10s"), out

    @pytest.mark.parametrize("source", ["startup", "clear"])
    def test_nothing_in_the_grace_records_nothing_and_says_so(
        self, source, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """Startup and ``/clear`` keep 26's 5 s; only a resume's grace is the budget (47, P3)."""
        clock = _FakeClock()

        out = _graced_run(monkeypatch, capsys, clock, source=source)

        assert clock.elapsed ==5.0, clock.slept
        assert not sc.session_path_for(str(ws), SID).exists()
        assert out["systemMessage"] == (
            "[ivy-indexing] no server of this session's appeared within 5s; "
            "readiness not checked, nothing recorded"
        ), out
        context = _context(out)
        assert "did not run" in context and "first ivy-tools call" in context, context
        assert "running or starting" not in context

    @pytest.mark.parametrize("shape", ["marker_only", "no_marker"])
    def test_no_workspace_root_skips_at_once(
        self, shape, tmp_path, server_evidence_seeds, monkeypatch, capsys
    ):
        """R3, plan-time ruling P1: the gate is the Workspace root the final write needs.

        ``marker_only`` holds a bare ``.ivyworkspace`` -- ``resolve_workspace_root()`` accepts it,
        ``workspace_root_for`` does not, so a gate on the first alone would grace and sleep.
        """
        from lib.workspace_root import resolve_workspace_root

        bare = tmp_path / "no-protocol-testing-here"
        bare.mkdir()
        if shape == "marker_only":
            (bare / ".ivyworkspace").write_text("")
            monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(bare))
        else:
            monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
            monkeypatch.chdir(bare)
            assert resolve_workspace_root() is None, "precondition: no marker above tmp_path"
        assert sc.workspace_root_for(str(bare)) is None, "precondition: no protocol-testing/"
        clock = _FakeClock()

        out = _graced_run(monkeypatch, capsys, clock)

        assert clock.slept == [], "no grace and no wait without a Workspace root"
        assert out["systemMessage"] == (
            "[ivy-indexing] skipped (no workspace root); nothing recorded"
        ), out
        assert "did not run" in _context(out), _context(out)

    def test_the_grace_is_charged_inside_the_budget(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """A grace that ends at 4 s leaves the wait 6 s, not 10: the 10 s budget, 25 s clamp
        and 30 s registration ladder stands (R1).
        """
        clock = _FakeClock(
            {4.0: lambda: server_evidence_seeds.log(SID, os.getpid(), "[MCP-READY] x\n")}
        )

        out = _graced_run(monkeypatch, capsys, clock)

        assert clock.elapsed ==10.0, clock.slept
        assert out["systemMessage"].startswith("[ivy-indexing] timed out after 10s"), out

    def test_the_deadline_spends_nothing_more_on_the_lsp(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """Ticket 28's P1: at the deadline the LSP gets one read, not the after-ready 5 s grace,
        which would put the hook at the 25 s clamp -- and a hook cannot report its own timeout.
        """
        server_evidence_seeds.log(SID, os.getpid(), "[MCP-READY] x\n")
        server_evidence_seeds.log(SID, os.getpid(), MID_SCAN, mode="lsp")
        clock = _FakeClock()

        out = _graced_run(monkeypatch, capsys, clock)

        assert clock.elapsed ==10.0, clock.slept
        assert out["systemMessage"].startswith(
            "[ivy-indexing] timed out after 10s"
            "; engine: unknown (no engine line in this session's MCP log)"
            "; recorded mcp+lsp+model status to"
        ), out

    def test_a_budget_under_the_grace_ends_the_grace_at_the_budget(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """The 11:27 Comment on 27: ``IVY_LSP_INDEX_TIMEOUT`` below 5 makes the budget the limit."""
        monkeypatch.setenv("IVY_LSP_INDEX_TIMEOUT", "2")
        clock = _FakeClock()

        out = _graced_run(monkeypatch, capsys, clock)

        assert clock.elapsed ==2.0, clock.slept
        assert "appeared within 2s" in out["systemMessage"], out


#: The previous launch's launcher PID and log stamp, and this launch's: a ``--resume`` keeps the id.
PREVIOUS_PID, PREVIOUS_TS = 31001, "2026-10-04T070000"
THIS_LAUNCH_PID, THIS_LAUNCH_TS = 31002, "2026-10-04T080000"
READY_AND_WARM = "[MCP-READY] x\n[INDEX-MODEL-READY] x\n"
NOTHING_APPEARED_ON_A_RESUME = (
    "[ivy-indexing] no server of this session's appeared within 10s; "
    "readiness not checked, nothing recorded"
)


class TestAResumeJudgesOnlyThisLaunchsServer:
    """Statusline Repair ticket 35, plan-time ruling P1 ("present at first look").

    A ``--resume`` reuses the session id, so the previous launch's PID file and MCP log are this
    session's by name. The hook lists them once, before its grace; a listed file whose process is
    definitely dead is the previous launch's -- it never ends the grace and is never this launch's
    ``died``. Ticket 29 saw ``cleanup/stale-pids.py`` remove such a file first twice, by a race
    nothing orders; a hook run without the sweeper is the race lost. Each case seeds the previous
    launch's files before ``main()``, which is what makes them present at the first look.

    Every case runs with ``source: resume``, the only source that reuses an id, so the grace is
    the whole budget (ticket 47, P3). They ran as ``startup`` until 47, harmless while the grace
    ignored the source; re-sourced by 47's plan-time ruling P1.
    """

    def test_a_previous_launchs_dead_leftovers_neither_end_the_grace_nor_say_died(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """Nothing of this launch's appears: the grace runs to the 10 s deadline and records
        nothing, where the readiness wait would have recorded ``down`` + ``startup-timeout`` (47,
        P3).
        """
        server_evidence_seeds.pid(SID, PREVIOUS_PID)
        server_evidence_seeds.log(SID, PREVIOUS_PID, READY_AND_WARM, ts=PREVIOUS_TS)
        clock = _FakeClock()

        out = _graced_run(monkeypatch, capsys, clock, {PREVIOUS_PID: "dead"}, source="resume")

        assert clock.elapsed ==10.0, clock.slept
        assert out["systemMessage"] == NOTHING_APPEARED_ON_A_RESUME, out
        assert not sc.session_path_for(str(ws), SID).exists()
        context = _context(out)
        assert "died" not in context, context
        assert "within 10s of session start" in context, context

    def test_a_previous_launchs_log_alone_does_not_skip_the_grace(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """Site 2: ``mcp_log_path`` falls back to the newest log by name, so a previous launch's log
        ended the grace at once and the wait ran its 20 s against nothing of this launch's.
        """
        server_evidence_seeds.log(SID, PREVIOUS_PID, READY_AND_WARM, ts=PREVIOUS_TS)
        clock = _FakeClock()

        out = _graced_run(monkeypatch, capsys, clock, {PREVIOUS_PID: "dead"}, source="resume")

        assert clock.elapsed ==10.0, clock.slept
        assert out["systemMessage"] == NOTHING_APPEARED_ON_A_RESUME, out
        assert not sc.session_path_for(str(ws), SID).exists()

    def test_the_resumed_launchs_own_server_is_judged(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        server_evidence_seeds.pid(SID, PREVIOUS_PID)
        server_evidence_seeds.log(SID, PREVIOUS_PID, "booting\n", ts=PREVIOUS_TS)
        clock = _FakeClock(
            {
                1.0: lambda: server_evidence_seeds.pid(SID, THIS_LAUNCH_PID),
                2.0: lambda: server_evidence_seeds.log(
                    SID, THIS_LAUNCH_PID, READY_AND_WARM, ts=THIS_LAUNCH_TS
                ),
            }
        )

        out = _graced_run(
            monkeypatch,
            capsys,
            clock,
            {PREVIOUS_PID: "dead", THIS_LAUNCH_PID: "alive"},
            source="resume",
        )

        assert _mcp(ws) == {"status": "up"}
        assert out["systemMessage"].startswith("[ivy-indexing] indexed (2s)"), out
        assert "died" not in _context(out), _context(out)

    def test_a_launcher_late_behind_the_previous_launchs_leftovers_reaches_the_wait(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """Ticket 47, P3: a resume's grace lasts the whole budget. 29 measured resumed launchers
        at +4.86 s, +5.11 s and about +10.5 s, and 35's 5 s grace ended two of those three on the
        expiry line with nothing recorded. This launcher writes its PID file at +7 s, behind the
        previous launch's dead leftovers, and its ready log at +8 s.
        """
        server_evidence_seeds.pid(SID, PREVIOUS_PID)
        server_evidence_seeds.log(SID, PREVIOUS_PID, READY_AND_WARM, ts=PREVIOUS_TS)
        clock = _FakeClock(
            {
                7.0: lambda: server_evidence_seeds.pid(SID, THIS_LAUNCH_PID),
                8.0: lambda: server_evidence_seeds.log(
                    SID, THIS_LAUNCH_PID, READY_AND_WARM, ts=THIS_LAUNCH_TS
                ),
            }
        )

        out = _graced_run(
            monkeypatch,
            capsys,
            clock,
            {PREVIOUS_PID: "dead", THIS_LAUNCH_PID: "alive"},
            source="resume",
        )

        assert "appeared within" not in out["systemMessage"], out
        assert _mcp(ws) == {"status": "up"}
        assert out["systemMessage"].startswith("[ivy-indexing] indexed (8s)"), out

    def test_this_launchs_death_is_still_reported_and_named(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """A file the first look did not see is this launch's: its death ends the wait as ``died``,
        and the line names its PID, not the previous launch's beside it.
        """
        server_evidence_seeds.pid(SID, PREVIOUS_PID)
        states = {PREVIOUS_PID: "dead", THIS_LAUNCH_PID: "alive"}
        clock = _FakeClock(
            {
                1.0: lambda: server_evidence_seeds.pid(SID, THIS_LAUNCH_PID),
                2.0: lambda: states.__setitem__(THIS_LAUNCH_PID, "dead"),
            }
        )

        out = _graced_run(monkeypatch, capsys, clock, states, source="resume")

        assert _mcp(ws) == {"status": "down", "last_error": "died"}
        assert out["systemMessage"].startswith("[ivy-indexing] died after 2s"), out
        context = _context(out)
        assert f"MCP server process died (PID={THIS_LAUNCH_PID})" in context, context
        assert str(PREVIOUS_PID) not in context, context

    def test_the_deadline_does_not_read_a_previous_launchs_death(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """The final verdict reads the PID files again at the deadline; the previous launch's
        dead file must not turn a server that never registered its tools into ``died``.
        """
        server_evidence_seeds.pid(SID, PREVIOUS_PID)
        clock = _FakeClock(
            {
                1.0: lambda: server_evidence_seeds.log(
                    SID, THIS_LAUNCH_PID, "booting\n", ts=THIS_LAUNCH_TS
                )
            }
        )

        out = _graced_run(
            monkeypatch,
            capsys,
            clock,
            {PREVIOUS_PID: "dead", THIS_LAUNCH_PID: "alive"},
            source="resume",
        )

        assert clock.elapsed ==10.0, clock.slept
        assert _mcp(ws) == {"status": "down", "last_error": "startup-timeout"}
        assert "died" not in _context(out), _context(out)

    def test_a_file_the_first_look_did_not_hold_ends_the_grace_whatever_its_owner(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """P1: a file that appears after the first look is this launch's, so it ends the grace even
        when its process is already gone. A launcher that exits before its ``exec`` has its
        ``trap`` remove its PID file (``scripts/start-ivy-server.sh``) and leaves its log behind:
        the wait then runs to its deadline and says the server did not start, rather than that
        nothing appeared.
        """
        clock = _FakeClock(
            {
                1.0: lambda: server_evidence_seeds.log(
                    SID, THIS_LAUNCH_PID, "booting\n", ts=THIS_LAUNCH_TS
                )
            }
        )

        out = _graced_run(monkeypatch, capsys, clock, {THIS_LAUNCH_PID: "dead"}, source="resume")

        assert clock.elapsed ==10.0, clock.slept
        assert _mcp(ws) == {"status": "down", "last_error": "startup-timeout"}
        assert out["systemMessage"].startswith("[ivy-indexing] timed out after 10s"), out

    def test_a_listed_file_whose_process_is_alive_still_ends_the_grace(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """P1's other half, as R-a's tests pin for the PID file: a listed log whose owner is
        alive is not a previous launch's leftover by its age alone.
        """
        server_evidence_seeds.log(SID, THIS_LAUNCH_PID, READY_AND_WARM, ts=THIS_LAUNCH_TS)
        clock = _FakeClock()

        out = _graced_run(monkeypatch, capsys, clock, {THIS_LAUNCH_PID: "alive"}, source="resume")

        assert clock.elapsed ==0.0, clock.slept
        assert _mcp(ws) == {"status": "up"}
        assert out["systemMessage"].startswith("[ivy-indexing] indexed (0s)"), out


class TestANewLaunchStartsWithNoSessionSection:
    """Statusline Repair ticket 48, landing 36's R4 and R5.

    A ``--resume`` keeps the session id, so a new **Launch** reads the previous launch's session
    file. At its first look, after the Workspace-root gate and before the grace, the wait removes
    every Session section that is not provisional, and every line it emits after that names what
    went. A fresh start removes nothing and its line is unchanged. Each case seeds the previous
    launch's file through the library and reads the seed's result (ticket 39's rule).
    """

    INDEXING = {"status": "indexing", "indexing": {"phase": "merge", "done": 462, "total": 646}}

    def _seed(self, ws: Path, sections: dict) -> None:
        assert sc.update_session_sections(str(ws), SID, sections).written

    def _body(self, ws: Path) -> dict:
        return json.loads(sc.session_path_for(str(ws), SID).read_text())

    def _cleared(self, ws: Path, what: str = "mcp+lsp") -> str:
        return f"; cleared the previous launch's {what} from {sc.session_path_for(str(ws), SID)}"

    def test_an_expired_resume_grace_leaves_no_inherited_section(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """29's stuck ``merge 462/646`` and, since 35, a previous ``mcp: up`` survived a grace that
        records nothing; the reset is the only remover in practice (37's Comment on 36).
        """
        self._seed(ws, {"mcp": {"status": "up"}, "lsp": self.INDEXING})
        clock = _FakeClock()

        out = _graced_run(monkeypatch, capsys, clock, source="resume")

        assert clock.elapsed ==10.0, clock.slept
        body = self._body(ws)
        assert "mcp" not in body and "lsp" not in body, body
        assert out["systemMessage"] == NOTHING_APPEARED_ON_A_RESUME + self._cleared(ws), out

    def test_an_up_launch_writes_its_own_mcp_and_drops_the_inherited_lsp(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """This launch's LSP log reads ``starting``, which the final write does not record, so
        only the reset removes the previous launch's ``lsp``; the file cleared is the one the final
        write keys on (37's Comment on 48). The server registered its tools and is not ready by the
        deadline: a ready one would have waited on that LSP log and recorded it ``indexing``.
        """
        self._seed(ws, {"mcp": {"status": "down", "last_error": "died"}, "lsp": self.INDEXING})
        server_evidence_seeds.log(SID, SERVER_PID, "[MCP-READY] x\n")
        server_evidence_seeds.log(SID, SERVER_PID, "INFO booting\n", mode="lsp")

        out = _run(monkeypatch, capsys, pid_state="alive")

        body = self._body(ws)
        assert body["mcp"]["status"] == "up", body
        assert "lsp" not in body, body
        message = out["systemMessage"]
        assert message.startswith("[ivy-indexing] timed out after 10s"), message
        path = sc.session_path_for(str(ws), SID)
        # ``+model``: this launch's MCP log is read, and reads ``starting`` (ticket 52).
        assert message.endswith(f"{self._cleared(ws)}; recorded mcp+model status to {path}"), message

    def test_a_provisional_mcp_survives_and_the_line_names_lsp_alone(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """36's accepted cost: an inherited provisional ``starting`` stays until this launch
        writes.
        """
        provisional = {"status": "starting", "provisional": True}
        self._seed(ws, {"mcp": provisional, "lsp": {"status": "ready"}})
        clock = _FakeClock()

        out = _graced_run(monkeypatch, capsys, clock, source="resume")

        body = self._body(ws)
        assert {k: body["mcp"][k] for k in provisional} == provisional, body
        assert "lsp" not in body, body
        assert out["systemMessage"] == NOTHING_APPEARED_ON_A_RESUME + self._cleared(ws, "lsp"), out

    def test_a_fresh_start_clears_nothing_and_its_line_is_unchanged(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        server_evidence_seeds.log(SID, SERVER_PID, READY_AND_WARM)

        out = _run(monkeypatch, capsys, pid_state="alive")

        message = out["systemMessage"]
        assert "cleared" not in message, message
        assert message.endswith(
            f"; recorded mcp+lsp+model status to {sc.session_path_for(str(ws), SID)}"
        ), message

    def test_a_resumed_launch_records_lsp_not_started_over_the_previous_launchs_log(
        self, ws, server_evidence_seeds, monkeypatch, capsys, claude_launch
    ):
        """Plan-time rulings P2/P3: the previous launch's LSP log is this session's by name, and its
        dead owner read ``down``, which the final write does not record -- so after the reset the
        bar would read ``lsp:?``. A log born before this Claude Code process started is no log, so
        this launch records 61's ``not started``.
        """
        self._seed(ws, {"mcp": {"status": "up"}, "lsp": {"status": "ready"}})
        server_evidence_seeds.log(
            SID, PREVIOUS_PID, "x INFO: Indexed 646 of 646 files\n", mode="lsp", ts=PREVIOUS_TS
        )
        server_evidence_seeds.log(SID, SERVER_PID, READY_AND_WARM)
        claude_launch.record(SID, time.time() + 120)

        out = _run(
            monkeypatch, capsys, pid_state=lambda pid: "dead" if pid == PREVIOUS_PID else "alive"
        )

        lsp = self._body(ws)["lsp"]
        assert lsp["status"] == "not started", lsp
        assert out["systemMessage"].endswith(
            f"; recorded mcp+lsp+model status to {sc.session_path_for(str(ws), SID)}"
        ), out
        assert " LSP: not started" in out["hookSpecificOutput"]["additionalContext"], out

    def test_a_reset_that_fails_says_so(self, ws, server_evidence_seeds, monkeypatch, capsys):
        """R5's last sentence: a failed removal says so, as every statusline writer does."""
        self._seed(ws, {"mcp": {"status": "up"}})
        import lib.statusline_cache.session as session_mod

        def _refuse(path, data):
            raise OSError("disk full")

        monkeypatch.setattr(session_mod, "_atomic_write", _refuse)
        clock = _FakeClock()

        out = _graced_run(monkeypatch, capsys, clock, source="resume")

        assert self._body(ws)["mcp"]["status"] == "up"
        assert out["systemMessage"] == (
            NOTHING_APPEARED_ON_A_RESUME
            + "; previous launch's session sections not cleared (write failed: OSError)"
        ), out


class TestANewLaunchStartsWithNoServerSlots:
    """The denial counter and the MCP health strikes describe a launch's servers.

    A ``--resume`` keeps the session id, so a new launch would read what the previous one left: a
    counter already past the point where the gate stops denying, strikes already at the deny. The
    wait clears both as soon as it knows the session, before the Workspace-root gate, and every
    line it emits after that says so, only when one was there. Every other slot is the
    conversation's and stays. A ``compact`` continues the same launch, so it clears nothing.
    """

    BOTH = "; cleared the previous launch's denial count and MCP health strikes"

    @staticmethod
    def _store():
        from lib.side_state import side_state

        return side_state({"session_id": SID})

    def _seed(self, *, denials: bool = True, strikes: bool = True) -> None:
        from lib.side_state import INDEXING_DENY, MCP_HEALTH

        store = self._store()
        if denials:
            assert store.increment(INDEXING_DENY).applied
        if strikes:
            assert store.update(MCP_HEALTH, lambda _: {"consecutive_failures": 2}).applied

    def _left(self) -> tuple:
        from lib.side_state import INDEXING_DENY, MCP_HEALTH

        store = self._store()
        return store.read(INDEXING_DENY), store.read(MCP_HEALTH)

    def test_a_resumed_launch_clears_both_and_its_line_names_them(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        self._seed()

        out = _graced_run(monkeypatch, capsys, _FakeClock(), source="resume")

        assert self._left() == (None, None)
        assert out["systemMessage"] == NOTHING_APPEARED_ON_A_RESUME + self.BOTH, out

    @pytest.mark.parametrize(
        ("seeded", "named"),
        [
            ({"strikes": False}, "denial count"),
            ({"denials": False}, "MCP health strikes"),
        ],
    )
    def test_only_what_was_there_is_named(
        self, seeded, named, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        self._seed(**seeded)

        out = _graced_run(monkeypatch, capsys, _FakeClock(), source="resume")

        assert self._left() == (None, None)
        assert out["systemMessage"] == (
            NOTHING_APPEARED_ON_A_RESUME + f"; cleared the previous launch's {named}"
        ), out

    def test_the_clause_follows_the_session_sections_clause(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        assert sc.update_session_sections(str(ws), SID, {"mcp": {"status": "up"}}).written
        self._seed()

        out = _graced_run(monkeypatch, capsys, _FakeClock(), source="resume")

        sections = f"; cleared the previous launch's mcp from {sc.session_path_for(str(ws), SID)}"
        assert out["systemMessage"] == NOTHING_APPEARED_ON_A_RESUME + sections + self.BOTH, out

    def test_a_ready_launchs_line_carries_it_too(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        self._seed()
        server_evidence_seeds.log(SID, SERVER_PID, READY_AND_WARM)

        out = _run(monkeypatch, capsys, pid_state="alive")

        message = out["systemMessage"]
        assert message.startswith("[ivy-indexing] indexed ("), message
        assert f"{self.BOTH}; recorded " in message, message
        assert self._left() == (None, None)

    def test_no_workspace_root_still_clears_and_says_so(
        self, tmp_path, server_evidence_seeds, monkeypatch, capsys
    ):
        """The slots follow the session, not the Workspace root the final write needs."""
        bare = tmp_path / "no-protocol-testing-here"
        bare.mkdir()
        monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
        monkeypatch.chdir(bare)
        self._seed()
        clock = _FakeClock()

        out = _graced_run(monkeypatch, capsys, clock, source="resume")

        assert clock.slept == []
        assert self._left() == (None, None)
        assert out["systemMessage"] == (
            "[ivy-indexing] skipped (no workspace root); nothing recorded" + self.BOTH
        ), out

    @pytest.mark.parametrize("source", ["compact", "fork"])
    def test_a_source_the_wait_skips_clears_nothing(
        self, source, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        self._seed()

        out = _graced_run(monkeypatch, capsys, _FakeClock(), source=source)

        assert self._left() == (1, {"consecutive_failures": 2})
        assert "cleared" not in out["systemMessage"], out

    def test_the_conversations_slots_are_read_back_as_left(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        from lib.side_state import GATE_TALLY, HOOK_DEDUP, SESSION_ACTIVITY

        store = self._store()
        store.touch(SESSION_ACTIVITY)
        store.update(HOOK_DEDUP, lambda _: {"key": "last line"})
        store.append(GATE_TALLY, "g4", "SOUND")
        self._seed()

        _graced_run(monkeypatch, capsys, _FakeClock(), source="resume")

        store = self._store()
        assert store.read(SESSION_ACTIVITY) is True
        assert store.read(HOOK_DEDUP) == {"key": "last line"}
        assert store.read(GATE_TALLY) == {"g4": ["SOUND"]}


def test_the_compaction_wire_case_arms_the_denial_count_where_the_wait_keeps_it():
    # compact-sweep-scope is the wire twin of the compact case above: it arms this session's
    # denial count between its first message and the compaction, and checks the count after it.
    # A path that is not the slot's own file reads a file no hook keeps or clears, so the check
    # could not fail; an arm before the first message would race the startup wait's reset.
    from lib.side_state import INDEXING_DENY

    case_file = PLUGIN_ROOT / "scripts" / "probe" / "cases" / "compact-sweep-scope.json"
    case = json.loads(case_file.read_text())
    slot_file = f"{{obs}}/sessions/{{sid}}/{INDEXING_DENY.name}"
    assert case["arm"]["files"] == {slot_file: "4"}
    assert {"path": slot_file, "contains": "4"} in case["expect"]["files"]
    messages = case["messages"]
    assert 0 < messages.index("ARM") < messages.index("/compact")


#: A model build past its 600 s reporting deadline, as the engine logs it (tokens verbatim from
#: ``ivy-mcp-2026-10-05T072619-37335.log``), after the server registered its tools.
MODEL_NOT_REQUESTED = (
    "[MCP-READY] x\n[INDEX-MODEL-SKIPPED] x\n[INDEX-PREWARM] Starting graph pre-warm...\n"
)
LATE_BUILD = (
    "[MCP-READY] x\n"
    "[INDEX-PREWARM] Starting model pre-warm...\n"
    "[INDEX-MODEL-DEADLINE] SemanticModel build passed its 600 s reporting deadline; still running\n"
    "[MCP-PREWARM-FAILED] Pre-warming finished without: model (still running past its reporting"
    " deadline)\n"
)


class TestTheModelSection:
    """Statusline Repair ticket 52: the final write records this session's MCP server's semantic
    model, ``server_evidence.model_section``, beside ``mcp``, whenever the MCP log was read -- so
    ``model:?`` keeps meaning no evidence -- and the ``Model:`` phrase says what the bar shows.
    """

    @staticmethod
    def _model(ws: Path) -> dict | None:
        model = json.loads(sc.session_path_for(str(ws), SID).read_text()).get("model")
        if model is not None:
            model.pop("last_checked_at")
        return model

    def test_a_ready_model_is_recorded_ready(self, ws, server_evidence_seeds, monkeypatch, capsys):
        server_evidence_seeds.log(SID, SERVER_PID, READY_AND_WARM)

        out = _run(monkeypatch, capsys, pid_state="alive")

        assert self._model(ws) == {"status": "ready"}
        assert "+model status to" in out["systemMessage"], out
        assert " Model: ready." in out["hookSpecificOutput"]["additionalContext"], out

    def test_a_late_build_is_recorded_late_and_said(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """Until 52 the thread's ``[MCP-PREWARM-FAILED] … without: model`` made this state read
        ``Model builds lazily on first tool call``, the default for a model nobody asked for.
        """
        server_evidence_seeds.log(SID, SERVER_PID, LATE_BUILD)

        out = _run(monkeypatch, capsys, pid_state="alive")

        assert self._model(ws) == {"status": "building", "late": True}
        context = out["hookSpecificOutput"]["additionalContext"]
        assert " Model: building, past its reporting deadline (still running)." in context, out
        assert "builds lazily" not in context, out

    def test_a_model_not_requested_is_recorded_off_and_said(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """Its own phrase: the lazy sentence is for a log that does not say why there is no model."""
        server_evidence_seeds.log(SID, SERVER_PID, MODEL_NOT_REQUESTED)

        out = _run(monkeypatch, capsys, pid_state="alive")

        assert self._model(ws) == {"status": "off"}
        context = out["hookSpecificOutput"]["additionalContext"]
        assert (
            " Model: off (pre-warm not requested; it builds at the first tool call that needs it)."
            in context
        ), out
        assert "builds lazily" not in context, out

    def test_no_mcp_log_records_no_model(self, ws, server_evidence_seeds, monkeypatch, capsys):
        """A live server that has written its PID file and no log yet."""
        server_evidence_seeds.pid(SID, SERVER_PID)

        out = _run(monkeypatch, capsys, pid_state="alive")

        assert self._model(ws) is None
        assert "; recorded mcp+lsp status to" in out["systemMessage"], out


#: The plugin option's variable, and how the hook's lines name it.
OPTION = "CLAUDE_PLUGIN_OPTION_STARTUP_WAIT_SECONDS"
OPTION_LABEL = "the plugin option startup_wait_seconds"
WAIT_OFF = f"[ivy-indexing] wait off by {OPTION_LABEL}=0: one look"


class TestTheWaitUsesItsBudget:
    """The budget read in ``main``: the option shortens the wait, and a value not used as written
    is said to the user and to the model at every start while it holds.
    """

    def test_the_option_shortens_the_wait_and_may_be_fractional(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        monkeypatch.delenv("IVY_LSP_INDEX_TIMEOUT", raising=False)
        monkeypatch.setenv(OPTION, "7.5")
        clock = _FakeClock(
            {1.0: lambda: server_evidence_seeds.log(SID, os.getpid(), "[MCP-READY] x\n")}
        )

        out = _graced_run(monkeypatch, capsys, clock)

        assert clock.elapsed ==7.5, clock.slept
        assert out["systemMessage"].startswith("[ivy-indexing] timed out after 7s"), out
        assert "but not ready within 7.5s." in _context(out), _context(out)

    def test_a_value_not_used_as_written_is_said_to_both(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        monkeypatch.delenv("IVY_LSP_INDEX_TIMEOUT", raising=False)
        monkeypatch.setenv(OPTION, "abc")
        server_evidence_seeds.log(SID, os.getpid(), READY_AND_WARM)

        out = _graced_run(monkeypatch, capsys, _FakeClock())

        said = f"{OPTION_LABEL}='abc' is not a wait: using the default, 10 s"
        assert out["rawSystemMessage"].startswith("WARN: "), out
        assert said in out["rawSystemMessage"].split(" | ", 1)[0], out
        assert (
            f"[ivy-indexing] The startup wait used 10 s (the default), not the value set: {said}."
        ) in _context(out), _context(out)

    def test_a_value_used_as_written_tells_the_model_nothing(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        monkeypatch.delenv("IVY_LSP_INDEX_TIMEOUT", raising=False)
        monkeypatch.setenv(OPTION, "4")
        server_evidence_seeds.log(SID, os.getpid(), READY_AND_WARM)

        out = _graced_run(monkeypatch, capsys, _FakeClock())

        assert "The startup wait used" not in _context(out), _context(out)
        assert "is not a wait" not in out["rawSystemMessage"], out


class TestAZeroBudgetSwitchesTheWaitOff:
    """At 0 nothing sleeps. The launch's reset, one look at each kind of evidence and the final
    write still run, and the line names what switched the wait off.
    """

    def test_no_server_yet_records_nothing_and_says_the_wait_is_off(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        monkeypatch.delenv("IVY_LSP_INDEX_TIMEOUT", raising=False)
        monkeypatch.setenv(OPTION, "0")
        clock = _FakeClock()

        out = _graced_run(monkeypatch, capsys, clock)

        assert clock.slept == [], "a wait that is off sleeps nowhere"
        assert not sc.session_path_for(str(ws), SID).exists()
        assert out["systemMessage"] == (
            f"{WAIT_OFF} found no server of this session's; nothing recorded"
        ), out
        context = _context(out)
        assert f"The startup wait is off by {OPTION_LABEL}=0" in context, context
        assert "first ivy-tools call" in context, context

    def test_the_previous_launchs_sections_are_still_cleared(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        monkeypatch.delenv("IVY_LSP_INDEX_TIMEOUT", raising=False)
        monkeypatch.setenv(OPTION, "0")
        assert sc.update_session_sections(str(ws), SID, {"mcp": {"status": "up"}}).written

        out = _graced_run(monkeypatch, capsys, _FakeClock(), source="resume")

        assert out["systemMessage"] == (
            f"{WAIT_OFF} found no server of this session's; nothing recorded"
            f"; cleared the previous launch's mcp from {sc.session_path_for(str(ws), SID)}"
        ), out

    def test_a_ready_server_is_recorded_from_the_one_look(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        monkeypatch.delenv("IVY_LSP_INDEX_TIMEOUT", raising=False)
        monkeypatch.setenv(OPTION, "0")
        server_evidence_seeds.log(SID, os.getpid(), READY_AND_WARM)
        clock = _FakeClock()

        out = _graced_run(monkeypatch, capsys, clock)

        assert clock.slept == [], clock.slept
        assert _mcp(ws) == {"status": "up"}
        assert out["systemMessage"].startswith(
            f"{WAIT_OFF}, indexed"
            "; engine: unknown (no engine line in this session's MCP log); recorded mcp"
        ), out
        assert f"The startup wait is off by {OPTION_LABEL}=0" in _context(out), _context(out)

    def test_a_server_not_ready_at_the_look_is_recorded_and_said(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        monkeypatch.delenv("IVY_LSP_INDEX_TIMEOUT", raising=False)
        monkeypatch.setenv(OPTION, "0")
        server_evidence_seeds.log(SID, os.getpid(), "[MCP-READY] x\n")
        clock = _FakeClock()

        out = _graced_run(monkeypatch, capsys, clock)

        assert clock.slept == [], clock.slept
        assert _mcp(ws) == {"status": "up"}
        assert out["systemMessage"].startswith(
            f"{WAIT_OFF}, not ready"
            "; engine: unknown (no engine line in this session's MCP log); recorded mcp"
        ), out
        assert (
            f"but not ready at its one look (the startup wait is off by {OPTION_LABEL}=0)."
        ) in _context(out), _context(out)

    def test_the_variable_at_zero_is_named(self, ws, server_evidence_seeds, monkeypatch, capsys):
        monkeypatch.setenv("IVY_LSP_INDEX_TIMEOUT", "0")
        monkeypatch.setenv(OPTION, "4")

        out = _graced_run(monkeypatch, capsys, _FakeClock())

        assert out["systemMessage"].startswith(
            "[ivy-indexing] wait off by IVY_LSP_INDEX_TIMEOUT=0: one look"
        ), out


class TestTheLspWaitIsChargedInsideTheBudget:
    """After a ready server the hook waits for the LSP's ``Indexed`` line only until the budget
    ends, so the budget, the 25 s clamp and the 30 s registration keep their margin.
    """

    def test_a_server_ready_near_the_deadline_ends_at_the_deadline(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        monkeypatch.delenv("IVY_LSP_INDEX_TIMEOUT", raising=False)
        monkeypatch.delenv(OPTION, raising=False)
        server_evidence_seeds.pid(SID, SERVER_PID)
        server_evidence_seeds.log(SID, os.getpid(), MID_SCAN, mode="lsp")
        clock = _FakeClock(
            {8.0: lambda: server_evidence_seeds.log(SID, os.getpid(), READY_AND_WARM)}
        )

        out = _graced_run(monkeypatch, capsys, clock)

        assert clock.elapsed ==10.0, clock.slept
        assert out["systemMessage"].startswith("[ivy-indexing] indexed (10s)"), out


# --- Which engine code the server runs ---------------------------------------------------------

#: A made-up engine commit; the phrase names its first seven characters.
ENGINE_COMMIT = "a1b2c3d" + "0" * 33


def _engine_log_line(report: dict) -> str:
    """The server's ``[ENGINE]`` start-up line as ``log_phase`` writes it to the MCP log."""
    tail = json.dumps({**report, "call_id": "startup-1"})
    return f"x INFO: [MIL:startup] [ENGINE] This server runs some engine code | {tail}\n"


PINNED_ENGINE = _engine_log_line(
    {"told": True, "mode": "pinned", "commit": ENGINE_COMMIT, "uncommitted": 14}
)
LIVE_ENGINE = _engine_log_line(
    {"told": True, "mode": "live-optin", "commit": ENGINE_COMMIT, "uncommitted": 3}
)
PINNED_PHRASE = " Engine: pinned a1b2c3d (14 uncommitted engine file(s) not running)."
LIVE_PHRASE = " Engine: LIVE by choice at a1b2c3d (3 uncommitted engine file(s) running)."
NO_ENGINE_PHRASE = " Engine: unknown (no engine line in this session's MCP log)."


def _ready_then_the_mcp_owner_dies(seeds, engine_line: str) -> tuple[_FakeClock, dict[int, str]]:
    """Seed a server that is ready, then dies; return the run's clock and its PID states.

    The wait finds the MCP log ready at its first look, then waits on an LSP log with no
    ``Indexed`` line. The MCP log's owner dies at that wait's first sleep, so the final verdict
    reads a definitely-dead owner's log.
    """
    seeds.log(SID, SERVER_PID, engine_line + READY_AND_WARM)
    seeds.log(SID, os.getpid(), "INFO booting\n", mode="lsp")
    states = {SERVER_PID: "alive"}
    return _FakeClock({1.0: lambda: states.__setitem__(SERVER_PID, "dead")}), states


class TestTheEngineCodeIsSaid:
    """The lines that read this session's MCP log and say its ``Model:`` also say which engine code
    that server runs, read from its own ``[ENGINE]`` start-up line, right after the Model phrase.
    A line that read no MCP log says nothing about it.
    """

    def test_the_ready_line_names_the_engine(self, ws, server_evidence_seeds, monkeypatch, capsys):
        server_evidence_seeds.log(SID, SERVER_PID, PINNED_ENGINE + READY_AND_WARM)

        context = _context(_run(monkeypatch, capsys, pid_state="alive"))

        assert context.startswith("[ivy-indexing] MCP server ready."), context
        assert f" Model: ready.{PINNED_PHRASE} LSP: not started" in context, context

    def test_the_ready_line_says_when_the_log_has_no_engine_line(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        server_evidence_seeds.log(SID, SERVER_PID, READY_AND_WARM)

        context = _context(_run(monkeypatch, capsys, pid_state="alive"))

        assert f" Model: ready.{NO_ENGINE_PHRASE}" in context, context

    def test_the_deadline_up_line_names_the_engine(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        server_evidence_seeds.log(
            SID,
            SERVER_PID,
            LIVE_ENGINE + "[MCP-READY] x\n[INDEX-PREWARM] Background load started\n",
        )

        context = _context(_run(monkeypatch, capsys, pid_state="alive"))

        assert context.startswith(
            "[ivy-indexing] MCP server up (tools registered) but not ready within 10s."
        ), context
        assert (
            " Model: building (will be ready for coverage/traceability tools shortly)."
            f"{LIVE_PHRASE} LSP:"
        ) in context, context

    def test_the_deadline_up_line_says_when_the_log_has_no_engine_line(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        server_evidence_seeds.log(SID, SERVER_PID, "[MCP-READY] x\n[INDEX-MODEL-FAILED] boom\n")

        context = _context(_run(monkeypatch, capsys, pid_state="alive"))

        assert "PRE-WARM FAILED" in context, context
        assert (
            f"run /nct-health to diagnose before trusting them.{NO_ENGINE_PHRASE}" in context
        ), context

    def test_a_deadline_line_with_no_model_phrase_says_nothing_of_the_engine(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """A live server that has registered no tools: the line says it is still starting."""
        server_evidence_seeds.log(SID, SERVER_PID, PINNED_ENGINE + "booting\n")
        server_evidence_seeds.pid(SID, SERVER_PID)

        context = _context(_run(monkeypatch, capsys, pid_state="alive"))

        assert context.startswith("[ivy-indexing] MCP server still starting after 10s"), context
        assert "Engine:" not in context, context

    def test_a_line_that_read_no_mcp_log_says_nothing_of_the_engine(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        """A definitely-dead owner's log is not read: its engine line is a previous server's."""
        clock, states = _ready_then_the_mcp_owner_dies(server_evidence_seeds, PINNED_ENGINE)

        context = _context(_graced_run(monkeypatch, capsys, clock, states))

        assert context.startswith("[ivy-indexing] MCP server ready."), context
        assert "Engine:" not in context, context


PINNED_CLAUSE = "; engine: pinned a1b2c3d (14 uncommitted engine file(s) not running)"
LIVE_CLAUSE = "; engine: LIVE by choice at a1b2c3d (3 uncommitted engine file(s) running)"
NO_ENGINE_CLAUSE = "; engine: unknown (no engine line in this session's MCP log)"


class TestTheUserLineNamesTheEngine:
    """The user's line names the engine code on exactly the lines whose model text does: the ready
    line and the deadline line whose verdict is ``up``. The clause follows ``indexed (Ns)`` or
    ``timed out after Ns`` directly; a line that read no MCP log keeps its words.
    """

    @pytest.mark.parametrize(
        ("log", "clause"),
        [(PINNED_ENGINE + READY_AND_WARM, PINNED_CLAUSE), (READY_AND_WARM, NO_ENGINE_CLAUSE)],
        ids=["engine-line", "no-engine-line"],
    )
    def test_the_ready_line(self, log, clause, ws, server_evidence_seeds, monkeypatch, capsys):
        server_evidence_seeds.log(SID, SERVER_PID, log)

        message = _run(monkeypatch, capsys, pid_state="alive")["systemMessage"]

        assert re.match(
            r"\[ivy-indexing\] indexed \(\d+s\)" + re.escape(clause) + "; recorded ", message
        ), message

    @pytest.mark.parametrize(
        ("log", "clause"),
        [
            (LIVE_ENGINE + "[MCP-READY] x\n[INDEX-PREWARM] Background load started\n", LIVE_CLAUSE),
            ("[MCP-READY] x\n[INDEX-MODEL-FAILED] boom\n", NO_ENGINE_CLAUSE),
        ],
        ids=["engine-line", "no-engine-line"],
    )
    def test_the_deadline_up_line(
        self, log, clause, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        server_evidence_seeds.log(SID, SERVER_PID, log)

        out = _run(monkeypatch, capsys, pid_state="alive")

        assert _mcp(ws)["status"] == "up", _mcp(ws)
        assert re.match(
            r"\[ivy-indexing\] timed out after \d+s" + re.escape(clause) + "; recorded ",
            out["systemMessage"],
        ), out["systemMessage"]

    def test_the_clause_comes_before_the_owner_note(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        server_evidence_seeds.log(SID, SERVER_PID, PINNED_ENGINE + READY_AND_WARM)

        message = _run(monkeypatch, capsys, pid_state="unknown")["systemMessage"]

        assert re.match(
            r"\[ivy-indexing\] indexed \(\d+s\)"
            + re.escape(PINNED_CLAUSE + "; MCP log owner undetermined; recorded "),
            message,
        ), message

    def test_a_deadline_line_that_is_not_up_says_nothing_of_the_engine(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        server_evidence_seeds.log(SID, SERVER_PID, PINNED_ENGINE + "booting\n")
        server_evidence_seeds.pid(SID, SERVER_PID)

        out = _run(monkeypatch, capsys, pid_state="alive")

        assert _mcp(ws)["status"] == "starting", _mcp(ws)
        assert re.match(r"\[ivy-indexing\] timed out after \d+s; recorded ", out["systemMessage"])
        assert "engine:" not in out["systemMessage"], out["systemMessage"]

    def test_a_line_that_read_no_mcp_log_keeps_its_words(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        clock, states = _ready_then_the_mcp_owner_dies(server_evidence_seeds, PINNED_ENGINE)

        message = _graced_run(monkeypatch, capsys, clock, states)["systemMessage"]

        assert re.match(r"\[ivy-indexing\] indexed \(\d+s\); recorded ", message), message
        assert "engine:" not in message, message

    def test_a_wait_that_is_off_names_it_after_indexed(
        self, ws, server_evidence_seeds, monkeypatch, capsys
    ):
        monkeypatch.delenv("IVY_LSP_INDEX_TIMEOUT", raising=False)
        monkeypatch.setenv(OPTION, "0")
        server_evidence_seeds.log(SID, os.getpid(), PINNED_ENGINE + READY_AND_WARM)

        out = _graced_run(monkeypatch, capsys, _FakeClock())

        assert out["systemMessage"].startswith(
            f"{WAIT_OFF}, indexed{PINNED_CLAUSE}; recorded mcp"
        ), out
