"""Tests for hooks/scripts/mcp/indexing-ready.py and indexing-wait.py.

Part of B1c: both scripts used to read ``IVY_WORKSPACE_ROOT`` directly.
``indexing-ready.py``'s offline-index signal (Signal 2) and
``indexing-wait.py``'s "Active workspace:" suffix therefore never fired in
a real hook subprocess. Both now route through
``lib.workspace_root.launcher_workspace_root()``.

``indexing-ready.py``'s denial counter is the ``INDEXING_DENY`` side-state
slot, isolated by the autouse ``IVY_OBSERVABILITY_DIR`` fixture in
``conftest.py``. ``test_indexing_ready_sees_offline_index_without_env_var``
reaches ``_reset_deny()``, which deletes that slot; the fixture is what keeps
it off a real session's state. The same fixture holds ``indexing-wait.py``'s
PID files, which sit in the session's Session folder under it.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests import _parity
from tests._hook_run import plugin_python, run_hook_script
from tests._selection import write_selection

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
INDEXING_READY = PLUGIN_ROOT / "hooks" / "scripts" / "mcp" / "indexing-ready.py"
INDEXING_WAIT = PLUGIN_ROOT / "hooks" / "scripts" / "mcp" / "indexing-wait.py"

if str(PLUGIN_ROOT / "hooks" / "scripts") not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.freshness import (  # noqa: E402
    ABSENT,
    FRESH,
    INDEX_FORMAT_VERSION,
    STALE_MAJOR,
    STALE_MINOR,
)

#: The session every hook run below is. Since Statusline Repair ticket 20 both hooks read only the
#: payload session's evidence -- its logs under ``$IVY_OBSERVABILITY_DIR/sessions/<sid>/`` and its
#: ``mcp-<wshash>-<sid>-<pid>.pid`` files -- which ``conftest.py``'s ``server_evidence_seeds`` writes.
SID = "mcp-indexing-test"


def _load_indexing_wait_module():
    """Import indexing-wait.py fresh, so the start it reads as it loads is this test's.

    Its log and PID paths are resolved at call time by ``lib/server_evidence.py``.
    """
    spec = importlib.util.spec_from_file_location("b4_indexing_wait", INDEXING_WAIT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _base_env(tmp_path: Path) -> dict[str, str]:
    env = os.environ.copy()
    env.pop("IVY_WORKSPACE_ROOT", None)
    env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
    # The session's logs are looked for under IVY_OBSERVABILITY_DIR, which the
    # autouse fixture points into tmp_path and the copy above carries, so the
    # scripts never read a live session's logs.
    # Both hooks read this session's PID files from its Session folder under
    # the same IVY_OBSERVABILITY_DIR, so a live session's are never seen. The
    # denial counter is the INDEXING_DENY side-state slot, isolated the same way.
    return env


def _seed_workspace_with_offline_index(
    cwd: Path,
    *,
    manifest: str | None = None,
    stored_format: int = INDEX_FORMAT_VERSION,
) -> Path:
    """Seed a workspace whose bgp protocol carries an offline index.

    The manifest describes a real file by default, because ticket 11 R4 made signal 2 grade
    the index rather than merely notice it: an empty ``{}`` manifest -- what this helper wrote
    until then -- now reads as ``absent`` and does not certify readiness. Pass ``manifest`` to
    seed a degenerate one on purpose. The default manifest records ``stored_format``, the
    engine's format unless a test asks for another: an index in any other format reads
    ``stale_major``, since the engine will not load it.
    """
    workspace_root = (
        cwd / "panther" / "plugins" / "services" / "testers" / "panther_ivy"
    )
    protocol_dir = workspace_root / "protocol-testing" / "bgp"
    index_dir = protocol_dir / ".ivy-index"
    index_dir.mkdir(parents=True)

    if manifest is not None:
        (index_dir / "manifest.json").write_text(manifest)
        return workspace_root

    indexed = protocol_dir / "bgp_connection.ivy"
    indexed.write_text("#lang ivy1.7\n")
    stat = indexed.stat()
    (index_dir / "manifest.json").write_text(
        json.dumps(
            {
                "version": stored_format,
                "files": {
                    "bgp_connection.ivy": {
                        "mtime": stat.st_mtime,
                        "sha256": hashlib.sha256(indexed.read_bytes()).hexdigest(),
                    }
                }
            }
        )
    )
    return workspace_root


def test_indexing_ready_sees_offline_index_without_env_var(tmp_path):
    """F1: cwd sits above the workspace, IVY_WORKSPACE_ROOT is deleted --
    before B1c this made Signal 2 always False (``_WORKSPACE_ROOT`` module
    constant read once at import, from the never-set env var), so the hook
    fell through to the "no signal" noop. After B1c it resolves the root
    per-call and Signal 2 fires.
    """
    _seed_workspace_with_offline_index(tmp_path)
    env = _base_env(tmp_path)
    proc = subprocess.run(
        [plugin_python(), str(INDEXING_READY)],
        # A session id, as the runtime always sends: without one the outcome
        # record's "not written" WARN leads the line (hook-review ticket 44).
        input=json.dumps({"session_id": "mcp-indexing-test"}),
        capture_output=True,
        text=True,
        check=False,
        cwd=str(tmp_path),
        env=env,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out.get("systemMessage", "") == "[ivy-ready] offline index present"


def test_indexing_wait_names_the_sessions_own_selection(tmp_path, server_evidence_seeds):
    """The suffix names the group this session chose, kept in its Session folder.

    ``IVY_ACTIVE_WORKSPACE`` is set to another group and must not be read: a
    hook process is never handed the session's selection, and a value exported
    at session start goes stale at the session's next switch.
    """
    workspace_root = (
        tmp_path / "panther" / "plugins" / "services" / "testers" / "panther_ivy"
    )
    (workspace_root / "protocol-testing" / "bgp").mkdir(parents=True)

    env = _base_env(tmp_path)
    write_selection(
        workspace_root, SID, "bgp", observability_dir=Path(env["IVY_OBSERVABILITY_DIR"])
    )
    env["IVY_ACTIVE_WORKSPACE"] = "quic"
    # Both sentinels, since ticket 15 R14: `[MCP-READY]` is only the liveness precondition now, so
    # the wait needs a genuine readiness signal too before it reaches the line this test asserts on.
    # Owned by this test's own process, which a real `ps` finds alive and a sandboxed one cannot
    # see (undetermined, trusted): either way the log is read.
    server_evidence_seeds.log(
        SID,
        os.getpid(),
        "[MCP-READY] Server initialized, tools registered\n"
        "[INDEX-MODEL-READY] SemanticModel pre-warmed\n",
    )

    proc = subprocess.run(
        [plugin_python(), str(INDEXING_WAIT)],
        input=json.dumps({"session_id": SID}),
        capture_output=True,
        text=True,
        check=False,
        cwd=str(tmp_path),
        env=env,
        timeout=20,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    additional_context = out.get("hookSpecificOutput", {}).get("additionalContext", "")
    assert "Active workspace: bgp" in additional_context


#: The two names the budget is read from, in the order they decide.
VARIABLE = "IVY_LSP_INDEX_TIMEOUT"
OPTION = "CLAUDE_PLUGIN_OPTION_STARTUP_WAIT_SECONDS"
OPTION_LABEL = "the plugin option startup_wait_seconds"


@pytest.mark.usefixtures("pinned_workspace_root")
class TestTheWaitBudget:
    """The startup wait's budget: the variable, then the plugin option, then 10 s.

    Read inside ``main``, never at import: a ``number`` option may be fractional, and a cast that
    raises at import runs outside ``run_hook_main``'s crash guard, so the hook would die with a
    traceback the runtime discards. The variable may lengthen the wait up to 25 s, which keeps the
    hook 5 s under its 30 s registration with the LSP's wait charged inside the budget; the option
    can only shorten it. A value not used as written is warned about at every start.

    Each case starts a resume with no server of this session's, whose grace is the whole budget, so
    the time the hook waited is the budget it used.
    """

    def _budget(self, monkeypatch, capsys, environ: dict[str, str]) -> tuple[float, str, str]:
        """Run under ``environ``: how long the hook waited, its user line, and the model's text.

        The user line is the one emitted, so the warnings that lead it are on it.
        """
        for name in (VARIABLE, OPTION):
            monkeypatch.delenv(name, raising=False)
        for name, value in environ.items():
            monkeypatch.setenv(name, value)
        clock = _FakeClock()
        out = _run_the_wait(
            monkeypatch, capsys, clock, payload={"source": "resume", "session_id": SID}
        )
        context = out["hookSpecificOutput"]["additionalContext"]
        return clock.elapsed, out["rawSystemMessage"], context

    @staticmethod
    def _used(seconds: str, name: str, reason: str) -> str:
        """What the model is told when a value was not used as written."""
        return f"[ivy-indexing] The startup wait used {seconds} s ({name}), not the value set: {reason}."

    def test_the_default_is_10_and_says_nothing(self, monkeypatch, capsys):
        """Most starts end on the deadline because the semantic model takes minutes to build."""
        waited, line, context = self._budget(monkeypatch, capsys, {})

        assert waited == 10
        assert "appeared within 10s" in line, line
        assert "[ivy-indexing] " + OPTION_LABEL not in line and VARIABLE not in line, line
        assert "The startup wait used" not in context, context

    def test_a_blank_value_is_unset(self, monkeypatch, capsys):
        waited, line, context = self._budget(monkeypatch, capsys, {VARIABLE: "  ", OPTION: ""})

        assert waited == 10
        assert "is not a wait" not in line, line
        assert "The startup wait used" not in context, context

    def test_the_option_shortens_the_wait_and_may_be_fractional(self, monkeypatch, capsys):
        waited, line, context = self._budget(monkeypatch, capsys, {OPTION: "7.5"})

        assert waited == 7.5
        assert "appeared within 7.5s" in line, line
        assert "The startup wait used" not in context, context

    def test_zero_is_a_value_that_switches_the_wait_off(self, monkeypatch, capsys):
        waited, line, _ = self._budget(monkeypatch, capsys, {OPTION: "0"})

        assert waited == 0
        assert f"[ivy-indexing] wait off by {OPTION_LABEL}=0: one look" in line, line

        waited, line, _ = self._budget(monkeypatch, capsys, {VARIABLE: "0", OPTION: "4"})

        assert waited == 0
        assert f"[ivy-indexing] wait off by {VARIABLE}=0: one look" in line, line

    def test_the_option_cannot_lengthen_the_wait(self, monkeypatch, capsys):
        waited, line, context = self._budget(monkeypatch, capsys, {OPTION: "15"})

        said = f"{OPTION_LABEL}=15 is above 10: the wait is 10 s"
        assert waited == 10
        assert line.startswith("WARN: ") and f"[ivy-indexing] {said}" in line, line
        assert self._used("10", OPTION_LABEL, said) in context, context

    def test_the_variable_decides_first_and_may_exceed_10(self, monkeypatch, capsys):
        waited, line, context = self._budget(monkeypatch, capsys, {VARIABLE: "20", OPTION: "3"})

        assert waited == 20
        assert "appeared within 20s" in line, line
        assert "The startup wait used" not in context, context

    def test_the_variable_is_clamped_to_25(self, monkeypatch, capsys):
        waited, line, context = self._budget(monkeypatch, capsys, {VARIABLE: "100"})

        said = f"{VARIABLE}=100 is above 25: the wait is 25 s"
        assert waited == 25
        assert line.startswith("WARN: ") and f"[ivy-indexing] {said}" in line, line
        assert self._used("25", VARIABLE, said) in context, context

    def test_a_non_number_is_no_opinion_and_is_said(self, monkeypatch, capsys):
        waited, line, context = self._budget(monkeypatch, capsys, {OPTION: "abc"})

        said = f"{OPTION_LABEL}='abc' is not a wait: using the default, 10 s"
        assert waited == 10
        assert line.startswith("WARN: ") and f"[ivy-indexing] {said}" in line, line
        assert self._used("10", "the default", said) in context, context

    def test_a_negative_is_no_opinion_and_the_next_name_decides(self, monkeypatch, capsys):
        waited, line, context = self._budget(monkeypatch, capsys, {VARIABLE: "-3", OPTION: "4"})

        said = f"{VARIABLE}=-3 is not a wait: using the stored option, 4 s"
        assert waited == 4
        assert line.startswith("WARN: ") and f"[ivy-indexing] {said}" in line, line
        assert self._used("4", OPTION_LABEL, said) in context, context

    def test_the_hook_loads_under_an_unparsable_budget(self, monkeypatch, capsys):
        """An unparsable value must not reach a cast outside the crash guard: the budget is read
        when the wait begins, so loading the hook never casts it, and the start says what it made
        of the value.
        """
        waited, line, _ = self._budget(monkeypatch, capsys, {OPTION: "7.5", VARIABLE: "ten"})

        assert waited == 7.5
        assert f"[ivy-indexing] {VARIABLE}='ten' is not a wait: using the stored option" in line


# Where a session's PID files are read (its Session folder) is ``lib/server_evidence.py``'s, and
# is pinned by ``tests/test_server_evidence.py``.


# --- R10: the skip guard consults the PID files, not just the log ----------
#
# The guard used to skip whenever the MCP log was absent, which coupled this
# hook to another SessionStart hook: `cleanup/stale-pids.py` unlinked
# `/tmp/ivy-mcp-latest.log` when its symlink target's PID was dead, and this hook
# then found no log and returned immediately. So on any cold start after the
# previous session's MCP died -- the exact case the wait exists for -- the
# readiness check silently disabled itself.
#
# These tests drive `main()` in-process, its own waits on a clock that moves only when the hook
# sleeps. Since Statusline Repair ticket 20 the guard reads THIS session's log and PID files,
# so the payload names the session and the PID files carry its id.


def _emitted(capsys) -> dict:
    out = capsys.readouterr().out.strip()
    assert out, "the hook must not be silent"
    return json.loads(out)


class _FakeClock:
    """A monotonic clock that moves only when the hook sleeps.

    It starts at ``START``, not at 0, so a deadline the hook counted from anything but its own
    start would miss by ``START``. ``events`` maps an offset from the start to a callable run once
    the clock reaches it, so a test can make this session's server appear at a chosen moment.
    """

    START = 1000.0

    def __init__(self, events: dict | None = None) -> None:
        self.t = self.START
        self.slept: list[float] = []
        self._events = sorted((events or {}).items())

    @property
    def elapsed(self) -> float:
        """How far the clock has moved since it started."""
        return self.t - self.START

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.t += seconds
        while self._events and self._events[0][0] <= self.elapsed:
            self._events.pop(0)[1]()


def _load_indexing_wait_on(monkeypatch, clock: _FakeClock):
    """Load the startup wait with ``clock`` as its clock, and return it.

    The hook reads its start from ``time.monotonic()`` as it loads, so the standard library's clock
    is ``clock`` for that load alone. The hook is loaded once on the real clock first: that puts
    every library it imports in ``sys.modules``, so none of them binds the fake clock at its own
    import and keeps it after this test.
    """
    _load_indexing_wait_module()
    with monkeypatch.context() as patch:
        patch.setattr(time, "monotonic", clock.now)
        patch.setattr(time, "sleep", clock.sleep)
        mod = _load_indexing_wait_module()
    monkeypatch.setattr(mod, "time", SimpleNamespace(monotonic=clock.now, sleep=clock.sleep))
    return mod


def _run_the_wait(
    monkeypatch, capsys, clock: _FakeClock | None = None, *, payload: dict | None = None
) -> dict:
    """Run the startup wait's ``main()`` on ``clock``; return the envelope it emitted.

    The payload is a startup of this test's session unless ``payload`` says otherwise. Liveness
    is whatever the test set on the session module's ``pid_state``. The envelope's
    ``systemMessage`` is the hook's own line: in-process the injection ledger cannot see the
    payload and leads it with its ``WARN: … | ``, and a line with model context ends
    `` -> model <size>``; both are taken off. ``rawSystemMessage`` keeps the line as emitted.
    """
    mod = _load_indexing_wait_on(monkeypatch, clock or _FakeClock())
    stdin = payload if payload is not None else {"source": "startup", "session_id": SID}
    monkeypatch.setattr(mod, "read_stdin", lambda: stdin)
    mod.main()
    envelope = _emitted(capsys)
    message = envelope["rawSystemMessage"] = envelope["systemMessage"]
    if message.startswith("WARN:") and " | " in message:
        message = message.split(" | ", 1)[1]
    envelope["systemMessage"] = re.sub(r" -> model .*$", "", message)
    return envelope


def _session_files() -> list[Path]:
    """Every statusline session file under this test's observability root."""
    return sorted(Path(os.environ["IVY_OBSERVABILITY_DIR"]).rglob("statusline-session.json"))


@pytest.fixture
def pinned_workspace_root(tmp_path, monkeypatch) -> Path:
    """A Workspace root of the test's own, so the startup wait's root gate passes.

    The gate (Statusline Repair ticket 27, R3) skips a session with no Workspace root before
    the wait. A case that drives ``indexing-wait.py`` past it without pinning one passes only where
    the cwd walk happens to find ``panther_ivy`` -- the live tree -- and fails in any other checkout
    (found by running these files on a ``$TMPDIR`` copy).
    """
    root = tmp_path / "panther_ivy"
    (root / "protocol-testing").mkdir(parents=True)
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(root))
    return root


@pytest.mark.usefixtures("pinned_workspace_root")
class TestSkipGuardConsultsPidFiles:
    def test_a_live_pidfile_with_no_log_still_polls(
        self, monkeypatch, capsys, server_evidence_seeds
    ):
        """The defect, verbatim: a server is up, its log is not there yet.

        This is the cold start after `cleanup/stale-pids.py` removed the log.
        Skipping here is what disabled the readiness check exactly when it was
        needed.
        """
        server_evidence_seeds.pid(SID, os.getpid())
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: "alive")

        message = _run_the_wait(monkeypatch, capsys)["systemMessage"]

        # The readiness wait ran to its deadline: a live MCP pidfile is not skipped over.
        assert message.startswith("[ivy-indexing] timed out after 10s"), message
        assert "skipped" not in message

    def test_a_dead_pidfile_reports_the_dead_pid_instead_of_staying_mute(
        self, monkeypatch, capsys, server_evidence_seeds
    ):
        """The second state: fall through so the dead PID is *reported*.

        The readiness wait runs for real here — with a dead pidfile it returns
        on its first iteration — because the point of not skipping is the
        diagnosis it produces.

        The file appears after the hook's first look, on its first grace sleep, which makes
        it this launch's (Statusline Repair ticket 35, plan-time ruling P1). Until 35 this case
        seeded it before ``main()``: that is a resumed id's leftover, which ticket 29 found
        reported as this launch's death whenever the wait read it before
        ``cleanup/stale-pids.py`` unlinked it. The clock moves only when the hook sleeps, so this
        costs no wall-clock.
        """
        dead_pid = 2**31 - 1  # out of range on every real platform; never alive
        clock = _FakeClock({1.0: lambda: server_evidence_seeds.pid(SID, dead_pid)})
        # Patched rather than asked of a real `ps`: under the sandbox `ps` is refused, which is
        # `unknown` -- and since ruling R-a an unknown liveness is not a death (test below).
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: "dead")

        out = _run_the_wait(monkeypatch, capsys, clock)

        assert "skipped" not in out["systemMessage"]
        context = out["hookSpecificOutput"]["additionalContext"]
        assert f"MCP server process died (PID={dead_pid})" in context

    def test_an_undetermined_pid_is_not_reported_as_died(
        self, monkeypatch, capsys, server_evidence_seeds
    ):
        """User ruling R-a (ticket 21, 2026-09-23): only a definite ``dead`` ends the wait early.

        The wait read liveness through ``is_pid_alive``, which collapses "``ps`` could not run" into
        "dead", so under a sandbox that refuses ``ps`` a LIVE server was reported as
        ``process died`` on the first poll. An ``unknown`` liveness is undetermined: the wait keeps
        polling and, finding no readiness signal, times out -- it never claims a death.
        """
        server_evidence_seeds.pid(SID, 4242)
        monkeypatch.setenv("IVY_LSP_INDEX_TIMEOUT", "1")
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: "unknown")

        out = _run_the_wait(monkeypatch, capsys)

        assert "died" not in out["systemMessage"]
        assert "timed out" in out["systemMessage"]
        assert "process died" not in out["hookSpecificOutput"]["additionalContext"]

    def test_a_dead_file_beside_a_live_one_is_not_a_death(
        self, monkeypatch, capsys, server_evidence_seeds
    ):
        """Accepted by the user on review (2026-09-23): the wait reports ``process died`` only when
        EVERY readable PID file is dead. It used to bail on the first dead file the glob met, even
        beside a live server -- a leftover PID file ended the wait for a server that was up.

        Both files appear after the hook's first look, so both are this launch's: a dead file the
        first look listed would be read past as a previous launch's, and prove nothing here.
        """
        monkeypatch.setenv("IVY_LSP_INDEX_TIMEOUT", "2")
        states = {1111: "dead", 2222: "alive"}
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: states[pid])
        clock = _FakeClock(
            {
                1.0: lambda: (
                    server_evidence_seeds.pid(SID, 1111),
                    server_evidence_seeds.pid(SID, 2222),
                )
            }
        )

        out = _run_the_wait(monkeypatch, capsys, clock)

        assert "died" not in out["systemMessage"]
        assert "process died" not in out["hookSpecificOutput"]["additionalContext"]

    def test_no_pidfile_at_all_expires_the_grace_without_polling(
        self, monkeypatch, capsys, server_evidence_seeds
    ):
        """Nothing of this session's appears: the grace expires and the readiness poll never starts.

        Until Statusline Repair ticket 27 this state skipped at once, on the premise that nothing
        was starting; 26 measured it as a race the server wins 0.8-1.27 s later. A session outside
        any Ivy workspace is no longer this case: the root gate skips it before the grace
        (``test_indexing_wait_final_verdict.py``).
        """
        clock = _FakeClock()

        message = _run_the_wait(monkeypatch, capsys, clock)["systemMessage"]

        assert clock.elapsed == 5, clock.slept
        assert "no server of this session's appeared within 5s" in message
        # The poll never started, so no verdict was written.
        assert _session_files() == [], "nothing appeared; the poll must not start"

    def test_a_peers_live_server_does_not_end_this_sessions_grace(
        self, monkeypatch, capsys, server_evidence_seeds
    ):
        """Statusline Repair ticket 20: a peer session's live PID file and ready log are the peer's.
        Until 20 the guard read any ``mcp-*.pid`` and the machine-wide log, so a peer's server made
        this session poll -- and report ready -- for a server it does not have. Since 27 the same
        holds for the grace: it watches this session's files alone.
        """
        server_evidence_seeds.pid("a-peer-session", os.getpid())
        server_evidence_seeds.log(
            "a-peer-session", os.getpid(), "[MCP-READY] x\n[INDEX-MODEL-READY] x\n"
        )
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: "alive")

        message = _run_the_wait(monkeypatch, capsys)["systemMessage"]

        assert "no server of this session's appeared within 5s" in message

    def test_a_payload_naming_no_session_is_not_judged(
        self, monkeypatch, capsys, server_evidence_seeds
    ):
        """No session, no server of its own: said on the hook's marker, nothing recorded."""
        server_evidence_seeds.pid(SID, os.getpid())

        out = _run_the_wait(monkeypatch, capsys, payload={"source": "startup"})

        assert out["systemMessage"].startswith(
            "[ivy-indexing] readiness not judged: the hook input names no session"
        )
        assert _session_files() == [], "a sessionless run must not write the statusline"


# ---------------------------------------------------------------------------
# hook-to-tool-contract ticket 14 (2026-09-11): a readiness sentinel written by
# a process that has since exited is evidence about a PREVIOUS server.
#
# `indexing-ready.py` gated its LSP-log signal on the writer being alive.
# Its two MCP-log signals, and every log read in `indexing-wait.py`, did not --
# so a stale `/tmp/ivy-mcp-latest.log` reported a dead server as ready, and a
# denied-then-allowed tool call ran against nothing.
#
# Since Statusline Repair ticket 20 the logs read are the session's own per-PID
# files, and the owner is the PID in the file's name.
# ---------------------------------------------------------------------------

INDEXING_READY_PATH = PLUGIN_ROOT / "hooks" / "scripts" / "mcp" / "indexing-ready.py"


def _load_indexing_ready_module():
    """Import indexing-ready.py fresh (its log paths are resolved at call time, by
    ``lib/server_evidence.py``, so a fresh import is for isolation only).
    """
    spec = importlib.util.spec_from_file_location("t14_indexing_ready", INDEXING_READY_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run_the_readiness_hook(monkeypatch, capsys, **stand_ins) -> dict:
    """Run the readiness hook's ``main()`` for ``SID``; return the envelope it emitted.

    Each of ``stand_ins`` replaces the public name of the hook it is given for.
    """
    mod = _load_indexing_ready_module()
    monkeypatch.setattr(mod, "read_stdin", lambda: {"session_id": SID})
    for name, value in stand_ins.items():
        monkeypatch.setattr(mod, name, value)
    mod.main()
    return _emitted(capsys)


#: What the readiness hook says when its MCP signal fires.
_MODEL_WARM_LINE = "[ivy-ready] MCP semantic model pre-warmed"
#: What it says when no signal fires and this session has no log.
_NO_LOG_LINE = "no MCP/LSP logs of this session to evaluate readiness"


def _assert_denied_as_starting(envelope: dict) -> None:
    """The readiness hook denied the call: a fresh log that does not make it ready."""
    assert "[ivy-startup] MCP server starting" in envelope["systemMessage"], envelope
    assert envelope["hookSpecificOutput"]["permissionDecision"] == "deny", envelope


def _session_module():
    """The hook_utils.session module, where ``log_owner_state`` resolves
    ``pid_state`` from module globals at call time.
    """
    sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))
    from lib.hook_utils import session as session_mod

    return session_mod


def _mcp(mod):
    """This session's MCP log evidence, read the way the hook's ``main`` reads it."""
    return mod.server_evidence.mcp_log(SID)


#: Real log lines, verbatim from ``ivy_lsp/mcp/server.py::McpServerState.prewarm``. Since
#: hook-to-tool-contract ticket 19 each line's token asserts exactly one outcome; before it the
#: success/failure pair shared ``[INDEX-MODEL-READY]`` and the hooks discriminated on the prose.
_MODEL_READY_LINE = "[INDEX-MODEL-READY] SemanticModel pre-warmed\n"
_MODEL_FAILED_LINE = "[INDEX-MODEL-FAILED] Model pre-warm returned None\n"
_GRAPH_READY_LINE = "[INDEX-GRAPH-READY] RequirementGraph pre-warmed\n"
_GRAPH_FAILED_LINE = "[INDEX-GRAPH-FAILED] Graph pre-warm returned None\n"
_PREWARM_STARTED_LINE = "[INDEX-PREWARM] Starting model pre-warm...\n"
_PREWARM_SKIPPED_LINE = (
    "[MCP-PREWARM-SKIPPED] Stored indexes checked: they load at the first call that "
    "needs them\n"
)
_PREWARM_DONE_LINE = "[MCP-PREWARM-DONE] Background pre-warming complete\n"
_PREWARM_FAILED_LINE = "[MCP-PREWARM-FAILED] Pre-warming finished without: model\n"
_MODEL_SKIPPED_LINE = "[INDEX-MODEL-SKIPPED] Model pre-warm not requested\n"
_GRAPH_SKIPPED_LINE = "[INDEX-GRAPH-SKIPPED] Graph pre-warm not requested\n"


@pytest.mark.usefixtures("pinned_workspace_root")
class TestIndexingReadySignalsConsultTheGate:
    """The MCP-log signal must not certify readiness from a dead writer's line.

    Rewritten by ticket 15 (2026-09-12): signal 4 (``[MCP-READY]``) no longer exists and signal 3 is
    the warm model's token. The property under test is unchanged and is the one
    that matters -- a line written by a server that has since exited describes a *previous* run.
    """

    def test_model_warm_signal_rejects_a_dead_writers_sentinel(
        self, monkeypatch, capsys, server_evidence_seeds
    ):
        server_evidence_seeds.log(SID, 999999, _MODEL_READY_LINE)
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: "dead")

        message = _run_the_readiness_hook(monkeypatch, capsys)["systemMessage"]

        assert "[ivy-ready] MCP server status uncertain" in message, message

    def test_model_warm_signal_accepts_a_live_writers_sentinel(
        self, monkeypatch, capsys, server_evidence_seeds
    ):
        server_evidence_seeds.log(SID, 4242, _MODEL_READY_LINE)
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: "alive")

        message = _run_the_readiness_hook(monkeypatch, capsys)["systemMessage"]

        assert _MODEL_WARM_LINE in message, message

    def test_mcp_ready_alone_does_not_certify_readiness(
        self, monkeypatch, capsys, server_evidence_seeds
    ):
        """Ticket 15 R2. ``[MCP-READY]`` means "tools registered" and arrives a measured 10.1 s
        before the model is warm on a cold start. It was signal 4 in a flat OR, so it fired first
        and made signals 1-3 unreachable. This is the regression guard for its removal: a live
        server whose log carries ONLY that sentinel is not ready.
        """
        server_evidence_seeds.log(SID, 4242, "[MCP-READY] Server initialized, tools registered\n")
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: "alive")

        _assert_denied_as_starting(_run_the_readiness_hook(monkeypatch, capsys))

    def test_offline_index_prose_marker_no_longer_fires(
        self, monkeypatch, capsys, server_evidence_seeds
    ):
        """Ticket 15 R7. ``Pre-populated from offline index`` is emitted by
        ``ivy_lsp/lsp/offline_index_loader.py`` into the *LSP* log, while this signal reads the
        *MCP* log; it appeared in none of six MCP logs sampled. Signals 1 and 2 cover the condition.
        """
        server_evidence_seeds.log(SID, 4242, "Pre-populated from offline index: 3 files\n")
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: "alive")

        _assert_denied_as_starting(_run_the_readiness_hook(monkeypatch, capsys))


@pytest.fixture
def arm_live_mcp_log(monkeypatch, server_evidence_seeds):
    """Seed this session's MCP log carrying ``text``, written by a writer that is still alive."""

    def _arm(text: str) -> None:
        server_evidence_seeds.log(SID, 4242, text)
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: "alive")

    return _arm


class TestAFailedPrewarmIsNotWarm:
    """Hook-to-tool-contract ticket 19 (2026-09-18): the sequence the engine really writes on a
    failed model build -- the stage failure, then the thread failure.

    **Measured red before the change, on both sides.** The engine then wrote
    ``[INDEX-MODEL-READY] Model pre-warm returned None`` followed by ``[MCP-PREWARM-DONE] Background
    pre-warming complete`` (a build failure reaches pre-warm as ``None``, never as a raise, so the
    ``try``'s ``else`` ran), and both hooks tested DONE *first*: all three assertions below failed,
    with ``_model_status()`` answering ``"ready"``. Ticket 15's failure guard was never reached on
    the sequence the engine actually produces; its cold-start probe passed only because its arms
    never seeded the DONE line.
    """

    _SEQUENCE = _PREWARM_STARTED_LINE + _MODEL_FAILED_LINE + _PREWARM_FAILED_LINE

    @pytest.mark.usefixtures("pinned_workspace_root")
    def test_indexing_ready_does_not_grant_readiness(
        self, arm_live_mcp_log, monkeypatch, capsys
    ):
        arm_live_mcp_log(self._SEQUENCE)

        _assert_denied_as_starting(_run_the_readiness_hook(monkeypatch, capsys))

    @pytest.mark.usefixtures("pinned_workspace_root")
    def test_indexing_wait_does_not_call_the_model_warm(
        self, arm_live_mcp_log, monkeypatch, capsys
    ):
        """With the tools registered, the failed build does not end the wait, and it is said."""
        arm_live_mcp_log("[MCP-READY]\n" + self._SEQUENCE)

        out = _run_the_wait(monkeypatch, capsys)

        assert out["systemMessage"].startswith("[ivy-indexing] timed out after 10s"), out
        assert "PRE-WARM FAILED" in out["hookSpecificOutput"]["additionalContext"], out

    def test_indexing_wait_reports_the_failure(self, arm_live_mcp_log):
        arm_live_mcp_log(self._SEQUENCE)
        mod = _load_indexing_wait_module()
        assert mod.server_evidence.model_status(_mcp(mod)) == "failed"


class TestPrewarmDoneIsNotModelEvidence:
    """``[MCP-PREWARM-DONE]`` means every REQUESTED stage produced a value. With model pre-warm
    switched off (``IVY_LSP_PREWARM_MODEL=0``, graph left on) it is logged with no model at all, so
    it must never grant readiness or report a model -- readiness then comes from signal 1 or 2,
    exactly as it has for fully disabled pre-warm since ticket 15. Not a regression: the ruled design.
    """

    _GRAPH_ONLY = _PREWARM_STARTED_LINE + _GRAPH_READY_LINE + _PREWARM_DONE_LINE

    @pytest.mark.usefixtures("pinned_workspace_root")
    def test_indexing_ready_does_not_grant_on_done_alone(
        self, arm_live_mcp_log, monkeypatch, capsys
    ):
        arm_live_mcp_log(self._GRAPH_ONLY)

        _assert_denied_as_starting(_run_the_readiness_hook(monkeypatch, capsys))

    @pytest.mark.usefixtures("pinned_workspace_root")
    def test_indexing_wait_does_not_call_the_model_warm_on_done_alone(
        self, arm_live_mcp_log, monkeypatch, capsys
    ):
        arm_live_mcp_log("[MCP-READY]\n" + self._GRAPH_ONLY)

        out = _run_the_wait(monkeypatch, capsys)

        assert out["systemMessage"].startswith("[ivy-indexing] timed out after 10s"), out
        assert " Model: ready." not in out["hookSpecificOutput"]["additionalContext"], out

    @pytest.mark.usefixtures("pinned_workspace_root")
    def test_skipped_prewarm_is_not_warm(self, arm_live_mcp_log, monkeypatch, capsys):
        arm_live_mcp_log(_PREWARM_SKIPPED_LINE)

        _assert_denied_as_starting(_run_the_readiness_hook(monkeypatch, capsys))

    @pytest.mark.usefixtures("pinned_workspace_root")
    def test_the_wait_does_not_end_on_a_skipped_prewarm(
        self, arm_live_mcp_log, monkeypatch, capsys
    ):
        arm_live_mcp_log("[MCP-READY]\n" + _PREWARM_SKIPPED_LINE)

        out = _run_the_wait(monkeypatch, capsys)

        assert out["systemMessage"].startswith("[ivy-indexing] timed out after 10s"), out
        assert " Model: ready." not in out["hookSpecificOutput"]["additionalContext"], out

    @pytest.mark.usefixtures("pinned_workspace_root")
    def test_a_model_stage_not_requested_is_not_warm(
        self, arm_live_mcp_log, monkeypatch, capsys
    ):
        """The token says no model is coming; it is never evidence that one exists."""
        arm_live_mcp_log(_MODEL_SKIPPED_LINE + _PREWARM_STARTED_LINE + _GRAPH_READY_LINE)

        _assert_denied_as_starting(_run_the_readiness_hook(monkeypatch, capsys))

    @pytest.mark.usefixtures("pinned_workspace_root")
    def test_the_wait_ends_on_a_model_stage_not_requested_and_says_off(
        self, arm_live_mcp_log, monkeypatch, capsys
    ):
        """No model is coming, so with the tools registered the wait ends, and the line says the
        model is off: the token is never evidence that one exists.
        """
        arm_live_mcp_log(
            "[MCP-READY]\n" + _MODEL_SKIPPED_LINE + _PREWARM_STARTED_LINE + _GRAPH_READY_LINE
        )

        out = _run_the_wait(monkeypatch, capsys)

        context = out["hookSpecificOutput"]["additionalContext"]
        assert out["systemMessage"].startswith("[ivy-indexing] indexed (0s)"), out
        assert " Model: off (" in context and " Model: ready." not in context, context


#: ``server_evidence.model_status()`` (indexing-wait's ``_model_status`` until Statusline Repair
#: ticket 52) row by row, first match wins. Only the two stage-level MODEL tokens speak for
#: the model; a thread-level token with no model token beside it means the model stage was never
#: requested, and its rows exist so a FINISHED thread does not fall through to "building".
_MODEL_STATUS_TABLE = [
    pytest.param(_PREWARM_STARTED_LINE + _MODEL_READY_LINE, "ready", id="model-ready"),
    pytest.param(
        _PREWARM_STARTED_LINE + _MODEL_READY_LINE + _GRAPH_READY_LINE + _PREWARM_DONE_LINE,
        "ready",
        id="all-stages-done",
    ),
    pytest.param(
        _PREWARM_STARTED_LINE + _MODEL_READY_LINE + _GRAPH_FAILED_LINE + _PREWARM_FAILED_LINE,
        "ready",
        id="graph-failed-model-fine",
    ),
    pytest.param(
        _PREWARM_STARTED_LINE + _MODEL_FAILED_LINE + _PREWARM_FAILED_LINE,
        "failed",
        id="model-failed",
    ),
    pytest.param(_PREWARM_SKIPPED_LINE, "", id="prewarm-skipped"),
    pytest.param(
        _PREWARM_STARTED_LINE + _GRAPH_READY_LINE + _PREWARM_DONE_LINE,
        "",
        id="graph-only-done",
    ),
    pytest.param(
        _PREWARM_STARTED_LINE + _GRAPH_FAILED_LINE + _PREWARM_FAILED_LINE,
        "",
        id="graph-only-failed-is-not-building",
    ),
    pytest.param(_PREWARM_STARTED_LINE, "building", id="started-nothing-terminal"),
    pytest.param(
        _MODEL_SKIPPED_LINE + _PREWARM_STARTED_LINE,
        "off",
        id="model-not-requested-graph-running",
    ),
    pytest.param(
        _MODEL_SKIPPED_LINE + _GRAPH_SKIPPED_LINE + _PREWARM_SKIPPED_LINE,
        "off",
        id="both-not-requested",
    ),
    pytest.param(
        _MODEL_SKIPPED_LINE + _PREWARM_STARTED_LINE + _MODEL_READY_LINE,
        "ready",
        id="a-model-built-later-is-ready",
    ),
    pytest.param("[MCP-READY] Server initialized, tools registered\n", "", id="no-prewarm-line"),
]


class TestModelStatusTruthTable:
    @pytest.mark.parametrize(("log_text", "expected"), _MODEL_STATUS_TABLE)
    def test_model_status(self, arm_live_mcp_log, log_text, expected):
        arm_live_mcp_log(log_text)
        mod = _load_indexing_wait_module()
        assert mod.server_evidence.model_status(_mcp(mod)) == expected


#: The engine files that write a sentinel the hooks read: the pre-warm tokens are logged by
#: ``mcp/server.py``; ``[MCP-READY]`` by ``mcp/startup.py`` (and ``__main__.py``); ``[MCP-FATAL]``
#: by ``__main__.py``; ``[INDEX-PROGRESS]`` by ``core/indexer/workspace_indexer.py``, into the LSP
#: log (Statusline Repair ticket 21); ``[ENGINE]`` by ``infra/engine_code.py``, once at start.
_ENGINE_SENTINEL_FILES = (
    "mcp/server.py",
    "mcp/startup.py",
    "__main__.py",
    "core/indexer/workspace_indexer.py",
    "infra/engine_code.py",
)


def _engine_sentinel_source() -> str:
    """Every engine file that writes a sentinel, concatenated, read without importing the engine.

    Each file is found through ``_parity.require_engine``: ``IVY_LSP_DEV_ROOT`` first, then the
    sibling checkout. With no checkout the calling test fails, unless ``IVY_LSP_ABSENT=1``
    states the absence. A checkout WITHOUT one of these files fails whatever the variable says:
    it is a renamed file, not a missing checkout, and the pin must not go quiet exactly when the
    engine moved.
    """
    files = [_parity.require_engine(f"ivy_lsp/{rel}") for rel in _ENGINE_SENTINEL_FILES]
    return "\n".join(f.read_text() for f in files)


def _token_constants(mod) -> dict[str, str]:
    return {
        name: value
        for name, value in vars(mod).items()
        if name.endswith("_TOKEN") and isinstance(value, str)
    }


def _server_evidence_module():
    sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))
    from lib import server_evidence

    return server_evidence


def _code_strings(path: Path) -> list[tuple[int, str]]:
    """Every string constant in ``path``'s code, docstrings excluded, with its line.

    Parsed, not grepped: the tokens are named in docstrings and comments across the MCP hooks, and
    neither is a read. Comments never reach the AST; a docstring is the leading string statement of
    a module, class or function, and is dropped here. An f-string's literal parts are ``Constant``
    nodes too, so an inline token inside one is still seen.
    """
    tree = ast.parse(path.read_text(), filename=str(path))
    docstrings: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            first = node.body[0] if node.body else None
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                docstrings.add(id(first.value))
    return [
        (node.lineno, node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in docstrings
    ]


class TestReadinessTokensMatchTheEngine:
    """The hooks and the engine live in different repositories, and the only contract between them
    is a handful of strings in a log file. A token the hooks match but the engine no longer writes
    fails SILENTLY -- a deny path simply stops firing -- so the pairing is pinned here.

    Since ticket 21 the tokens are owned ONCE, by ``lib/server_evidence.py``. Until then the two
    readiness hooks each kept a copy, and a test asserted the copies agreed; that test is gone with
    the duplication. ``test_no_hook_defines_a_token`` stops a named copy coming back, and since
    ticket 22 ``test_no_hook_spells_a_token_inline`` stops an inline one, in any hook.
    """

    def test_every_token_is_a_literal_in_the_engine_source(self):
        source = _engine_sentinel_source()
        tokens = _token_constants(_server_evidence_module())
        assert tokens, "no *_TOKEN constants found in lib/server_evidence.py"
        missing = {name: tok for name, tok in tokens.items() if tok not in source}
        assert not missing, (
            f"server_evidence matches tokens the engine never writes: {missing}. The engine "
            "keeps each sentinel a string literal precisely so this check can see it."
        )

    def test_the_starting_line_is_the_engines(self, server_evidence_seeds):
        """The engine's start line is prose, not a token, but ``indexing-ready.py``'s not-ready
        branch turns on it, so it is pinned the same way: the engine writes it, and the reader
        reads it.
        """
        line = "Starting ivy-lsp MCP server"
        assert line in _engine_sentinel_source()
        sid = "starting-line-session"
        server_evidence_seeds.log(sid, os.getpid(), f"{line}\n")
        assert _server_evidence_module().mcp_log(sid).starting

    def test_every_token_is_a_closed_bracket_tag(self):
        """The readers match by SUBSTRING. The closing bracket is the only thing that stops
        ``[INDEX-PREWARM]`` matching inside a longer tag, so the whole scheme rests on it.
        """
        for name, token in _token_constants(_server_evidence_module()).items():
            assert token.startswith("[") and token.endswith("]"), f"{name} = {token!r}"

    def test_no_hook_defines_a_token(self):
        """Owned once (ticket 21): a hook that grows its own ``*_TOKEN`` has re-opened the drift the
        extraction closed, whatever value it holds.
        """
        for mod in (_load_indexing_ready_module(), _load_indexing_wait_module()):
            assert not _token_constants(mod), f"{mod.__name__} defines its own sentinel"

    def test_no_hook_spells_a_token_inline(self):
        """Owned once for the whole plugin (hook-to-tool-contract ticket 22), by VALUE.

        The name check above cannot see an inline literal: ``workspace/detect.py`` matched
        ``"[MCP-READY]"`` by hand, outside the engine pin above, until 22. Every hook source and
        library under ``hooks/scripts`` is scanned except ``lib/server_evidence.py``, the owner, for
        a code string containing any token's value -- by value because an unrelated
        ``*_TOKEN`` name exists (``lib/hook_utils/tree_check.py``), and through the AST because the
        tokens are named in docstrings and comments all over the MCP hooks.
        """
        tokens = set(_token_constants(_server_evidence_module()).values())
        scripts = PLUGIN_ROOT / "hooks" / "scripts"
        owner = scripts / "lib" / "server_evidence.py"
        hits = [
            f"{path.relative_to(scripts)}:{line} {token}"
            for path in sorted(scripts.rglob("*.py"))
            if path != owner
            for line, value in _code_strings(path)
            for token in sorted(tokens)
            if token in value
        ]
        assert not hits, (
            "a hook spells a readiness sentinel itself; read it through "
            f"lib/server_evidence.py: {hits}"
        )

    def test_no_token_is_a_substring_of_another(self):
        tokens = set(_token_constants(_server_evidence_module()).values())
        clashes = [(a, b) for a in tokens for b in tokens if a != b and a in b]
        assert not clashes, f"a substring match on the first would also fire on the second: {clashes}"


@pytest.mark.usefixtures("pinned_workspace_root")
class TestIndexingWaitConsultsTheGate:
    """The SessionStart wait composes the line the user reads to decide whether
    the ivy tools are usable.
    """

    def test_wait_does_not_report_ready_on_a_dead_writers_log(
        self, monkeypatch, capsys, server_evidence_seeds
    ):
        """The log appears after the first look, so it ends the grace; its writer is dead."""
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: "dead")
        clock = _FakeClock({1.0: lambda: server_evidence_seeds.log(SID, 999999, "[MCP-READY]\n")})

        out = _run_the_wait(monkeypatch, capsys, clock)

        assert out["systemMessage"].startswith("[ivy-indexing] timed out after 10s"), out
        context = out["hookSpecificOutput"]["additionalContext"]
        assert "MCP server ready" not in context, context
        assert "CRASHED" not in context, "a stale log is no signal, not a reported crash"

    def test_wait_does_not_report_a_dead_writers_crash(
        self, monkeypatch, capsys, server_evidence_seeds
    ):
        """``[MCP-FATAL]`` is gated for the same reason as ``[MCP-READY]``:
        a previous server's crash line must not be reported as this one's.
        """
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: "dead")
        clock = _FakeClock(
            {1.0: lambda: server_evidence_seeds.log(SID, 999999, "[MCP-FATAL] boom\n")}
        )

        out = _run_the_wait(monkeypatch, capsys, clock)

        assert out["systemMessage"].startswith("[ivy-indexing] timed out after 10s"), out
        assert "CRASHED" not in out["hookSpecificOutput"]["additionalContext"], out

    def test_a_peers_ready_server_does_not_end_this_sessions_wait(
        self, monkeypatch, capsys, server_evidence_seeds
    ):
        """Statusline Repair ticket 20: until then the wait read the machine-wide log, so a peer's
        ready server ended this session's wait and the line said ``MCP server ready``.
        """
        server_evidence_seeds.log("a-peer-session", 4242, "[MCP-READY]\n" + _MODEL_READY_LINE)
        server_evidence_seeds.pid(SID, 4343)
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: "alive")

        out = _run_the_wait(monkeypatch, capsys)

        assert out["systemMessage"].startswith("[ivy-indexing] timed out after 10s"), out
        assert out["hookSpecificOutput"]["additionalContext"].startswith(
            "[ivy-indexing] MCP server still starting after 10s"
        ), out

    def test_tools_and_a_model_not_requested_end_the_wait(
        self, monkeypatch, capsys, server_evidence_seeds
    ):
        """No model is coming, so with the tools registered there is nothing left to wait for."""
        server_evidence_seeds.log(
            SID, 4242, "[MCP-READY]\n" + _MODEL_SKIPPED_LINE + _PREWARM_STARTED_LINE
        )
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: "alive")

        out = _run_the_wait(monkeypatch, capsys)

        assert out["systemMessage"].startswith("[ivy-indexing] indexed (0s)"), out
        assert " Model: off (" in out["hookSpecificOutput"]["additionalContext"], out

    def test_tools_registered_alone_do_not_end_the_wait(
        self, monkeypatch, capsys, server_evidence_seeds
    ):
        """Registered tools are only the precondition while a model is still on its way."""
        server_evidence_seeds.log(SID, 4242, "[MCP-READY]\n" + _PREWARM_STARTED_LINE)
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: "alive")

        out = _run_the_wait(monkeypatch, capsys)

        assert out["systemMessage"].startswith("[ivy-indexing] timed out after 10s"), out
        assert out["hookSpecificOutput"]["additionalContext"].startswith(
            "[ivy-indexing] MCP server up (tools registered) but not ready within 10s."
        ), out

    def test_a_model_not_requested_without_tools_does_not_end_the_wait(
        self, monkeypatch, capsys, server_evidence_seeds
    ):
        server_evidence_seeds.log(SID, 4242, _MODEL_SKIPPED_LINE + _PREWARM_STARTED_LINE)
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: "alive")

        out = _run_the_wait(monkeypatch, capsys)

        assert out["systemMessage"].startswith("[ivy-indexing] timed out after 10s"), out

    def test_model_status_is_empty_for_a_dead_writers_log(self, monkeypatch, server_evidence_seeds):
        server_evidence_seeds.log(SID, 999999, "[INDEX-MODEL-READY]\n")
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: "dead")
        mod = _load_indexing_wait_module()

        assert mod.server_evidence.model_status(_mcp(mod)) == ""

    def test_indexed_line_is_empty_for_a_dead_writers_log(
        self, monkeypatch, capsys, server_evidence_seeds
    ):
        """``indexing-ready.py``'s Signal 1 has gated this same file on this same
        condition all along; the wait reported the dead session's count. A dead writer's count
        neither ends the wait nor reaches the line.
        """
        server_evidence_seeds.log(SID, 4242, "[MCP-READY]\n")
        server_evidence_seeds.log(SID, 999999, "Indexed 675 files\n", mode="lsp")
        states = {4242: "alive", 999999: "dead"}
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: states.get(pid, "alive"))

        out = _run_the_wait(monkeypatch, capsys)

        assert out["systemMessage"].startswith("[ivy-indexing] timed out after 10s"), out
        assert "Indexed 675" not in json.dumps(out), out

    def test_indexed_line_is_returned_for_a_live_writers_log(
        self, monkeypatch, capsys, server_evidence_seeds
    ):
        """A live writer's count ends the wait once the tools are registered, and is said."""
        server_evidence_seeds.log(SID, 4242, "[MCP-READY]\n")
        server_evidence_seeds.log(SID, 4243, "Indexed 675 files\n", mode="lsp")
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: "alive")

        out = _run_the_wait(monkeypatch, capsys)

        assert out["systemMessage"].startswith("[ivy-indexing] indexed (0s)"), out
        assert " LSP: Indexed 675 files." in out["hookSpecificOutput"]["additionalContext"], out


@pytest.mark.usefixtures("pinned_workspace_root")
class TestIndexingWaitSourceScoping:
    """Ticket 16: this hook waits on every source except ``compact`` and ``fork``.

    The scoping moved out of ``hooks.json`` -- the registration carried
    ``matcher: "startup|resume"``, and that positive enumeration silently dropped ``fork``
    when Claude Code added it. Unlike its neighbour ``cleanup/stale-workflow.py``, which is
    widened to ``fork``, this hook still skips one: a fork inherits the parent's context, so
    the ``[ivy-indexing]`` line the parent received is already present, and ticket 10 measured
    the wait at **12.80 s against an already-warm server**. The two hooks are ruled separately
    on purpose -- stale-workflow's absence is a correctness problem, this one's is latency.

    Ticket 17 added ``clear`` (and ``""``, which is how ``observability/observe.py`` records an
    absent ``source``) to the *waiting* side, and ruled that deliberate rather than incidental:
    a ``/clear`` wipes the conversation, so unlike a fork it inherits no ``[ivy-indexing]``
    line and the model would come back with no readiness signal at all. The ~12.80 s is the
    accepted price for that. Note this is the source where the skip branch's "context is
    inherited" wording would be false -- which is consistent only because ``clear`` never
    reaches that branch.
    """

    @staticmethod
    def _line(monkeypatch, capsys, payload: dict) -> tuple[str, float]:
        """The hook's line for ``payload``, and how long it waited, with nothing of this session's."""
        clock = _FakeClock()
        message = _run_the_wait(monkeypatch, capsys, clock, payload=payload)["systemMessage"]
        return message, clock.elapsed

    @pytest.mark.parametrize("origin", ["compact", "fork"])
    def test_the_two_inherited_context_sources_do_not_wait(self, origin, monkeypatch, capsys):
        message, waited = self._line(monkeypatch, capsys, {"source": origin, "session_id": SID})

        assert message == f"[ivy-noop] {origin}: no MCP wait (context is inherited)", message
        assert waited == 0

    @pytest.mark.parametrize("origin", ["startup", "resume", "clear", ""])
    def test_a_genuinely_new_context_waits(self, origin, monkeypatch, capsys):
        message, waited = self._line(monkeypatch, capsys, {"source": origin, "session_id": SID})

        assert "no server of this session's appeared within" in message, message
        assert waited > 0

    def test_an_unknown_source_waits_rather_than_going_silent(self, monkeypatch, capsys):
        """The asymmetry with the matcher this replaced, and the point of the change.

        A source value Claude Code adds later is not in the skip set, so it waits -- costing
        latency -- instead of leaving the model with no readiness line at all. For this hook
        that is the safe direction: latency is recoverable, a missing wait is not.
        """
        for payload in ({"source": "teleported", "session_id": SID}, {"session_id": SID}):
            message, waited = self._line(monkeypatch, capsys, payload)

            assert "no server of this session's appeared within 5s" in message, (payload, message)
            assert waited == 5, payload

    @pytest.mark.parametrize(
        ("origin", "skips"),
        [
            ("startup", False),
            ("resume", False),
            ("clear", False),
            ("compact", True),
            ("fork", True),
            ("", False),
            ("teleported", False),
        ],
    )
    def test_the_skip_set_is_exactly_the_two_inherited_context_sources(
        self, origin, skips, monkeypatch, capsys
    ):
        """Every source Claude Code sends, the absent one and an unknown one: only ``compact`` and
        ``fork`` skip, so widening the skip set later is a deliberate edit of this list.
        """
        message, _ = self._line(monkeypatch, capsys, {"source": origin, "session_id": SID})

        assert ("no MCP wait" in message) is skips, message

    def test_a_skipped_source_announces_itself(self, monkeypatch):
        """Never a silent return: a missing ``[ivy-*]`` line is the only observable signature
        of a hook that was SIGTERMed at its budget, so a silent skip would be
        indistinguishable from a timeout (map #4 charter 6).
        """
        mod = _load_indexing_wait_module()
        emitted = []
        monkeypatch.setattr(mod, "read_stdin", lambda: {"source": "fork"})
        monkeypatch.setattr(mod, "emit_noop", lambda event, reason: emitted.append((event, reason)))

        mod.main()

        assert emitted, "a skipped source must still emit"
        event, reason = emitted[0]
        assert event == "SessionStart"
        assert "fork" in reason

    def test_a_waiting_source_does_not_take_the_skip_path(
        self, monkeypatch, capsys, server_evidence_seeds
    ):
        """The negative half: `startup` must fall through to the real wait."""
        # A live PID file of this session, so the skip guard lets control reach the wait.
        server_evidence_seeds.pid(SID, os.getpid())
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: "alive")

        message = _run_the_wait(monkeypatch, capsys)["systemMessage"]

        assert "no MCP wait" not in message, "startup must not take the skip path"
        # The readiness wait ran to its deadline on the live server's PID file.
        assert message.startswith("[ivy-indexing] timed out after 10s"), message


class TestSignalTwoGradesTheIndex:
    """Ticket 11 R4: signal 2 grades the offline index instead of noticing it.

    It used to be ``any(manifest.json is_file())`` -- bare existence, which certified readiness
    from an empty manifest, one left by a build that never finished, or one describing a tree
    edited out from under it. D1 settled which verdicts still count as usable: ``fresh`` and
    ``stale_minor``, the latter because ``STALE_MINOR_RATIO`` is the engine's own 10 % tolerance
    and denying on one edited file in a 300-file protocol is what it exists to prevent.
    """

    def _hook(self, tmp_path, workspace_root):
        env = _base_env(tmp_path)
        return run_hook_script(
            INDEXING_READY,
            # With a session, as the runtime sends it (hook-review ticket 44).
            {"session_id": "mcp-indexing-test"},
            env=env,
            inherit=False,
            cwd=tmp_path,
            timeout=None,
            raw=True,
        )

    def test_an_empty_manifest_no_longer_certifies_readiness(self, tmp_path):
        """The exact regression R4 names: `{}` used to read as "offline index present".

        This is the before/after the ruling is about, so it asserts the *new* behaviour
        directly rather than trusting that the helper changed.
        """
        _seed_workspace_with_offline_index(tmp_path, manifest="{}")
        out = self._hook(tmp_path, None)
        assert out.returncode == 0, out.stderr
        message = json.loads(out.stdout).get("systemMessage", "")
        assert message != "[ivy-ready] offline index present", (
            "an empty manifest describes nothing and must not fire signal 2"
        )

    def test_an_unparseable_manifest_does_not_certify_readiness(self, tmp_path):
        _seed_workspace_with_offline_index(tmp_path, manifest="{not json at all")
        out = self._hook(tmp_path, None)
        assert out.returncode == 0, out.stderr
        assert json.loads(out.stdout).get("systemMessage", "") != "[ivy-ready] offline index present"

    def test_a_manifest_describing_the_tree_still_fires(self, tmp_path):
        """The signal must still work -- R4 tightened it, it did not remove it."""
        _seed_workspace_with_offline_index(tmp_path)
        out = self._hook(tmp_path, None)
        assert out.returncode == 0, out.stderr
        assert json.loads(out.stdout).get("systemMessage", "") == "[ivy-ready] offline index present"

    def test_an_index_stored_in_another_format_does_not_certify_readiness(self, tmp_path):
        """The engine will not load it, so its untouched file cannot vouch for a ready model."""
        _seed_workspace_with_offline_index(tmp_path, stored_format=INDEX_FORMAT_VERSION - 1)
        out = self._hook(tmp_path, None)
        assert out.returncode == 0, out.stderr
        assert json.loads(out.stdout).get("systemMessage", "") != "[ivy-ready] offline index present"


@pytest.mark.usefixtures("pinned_workspace_root")
class TestSignalTwoVerdictBoundary:
    """Which verdicts on an offline index allow the call, each verdict given."""

    @staticmethod
    def _message(monkeypatch, capsys, root: Path, verdict: str) -> str:
        """The hook's line with no log, and one offline index graded ``verdict``."""
        from lib import freshness

        (root / "protocol-testing" / "bgp" / ".ivy-index").mkdir(parents=True)
        graded = freshness.Freshness(verdict)
        monkeypatch.setattr(freshness, "index_freshness", lambda _home: graded)
        return _run_the_readiness_hook(monkeypatch, capsys)["systemMessage"]

    @pytest.mark.parametrize("verdict", [STALE_MAJOR, ABSENT])
    def test_stale_major_and_absent_do_not_count_as_usable(
        self, monkeypatch, capsys, pinned_workspace_root, verdict
    ):
        """The half of R4 that is a behaviour change, not only a bug fix.

        A protocol whose index has drifted past the 10 % threshold no longer satisfies signal 2
        and falls through to the other signals and then to the deny/degrade logic. That is
        intended: the old behaviour was not more permissive, it was wrong -- it allowed a call
        against an index describing a tree that no longer existed.
        """
        message = self._message(monkeypatch, capsys, pinned_workspace_root, verdict)

        assert _NO_LOG_LINE in message, message

    @pytest.mark.parametrize("verdict", [FRESH, STALE_MINOR])
    def test_fresh_and_stale_minor_are_usable(
        self, monkeypatch, capsys, pinned_workspace_root, verdict
    ):
        message = self._message(monkeypatch, capsys, pinned_workspace_root, verdict)

        assert "[ivy-ready] offline index present" in message, message


# ---------------------------------------------------------------------------
# Hook-review map #11 ticket 32 — the indexing-ready sites (1, 2, 3).
# ---------------------------------------------------------------------------


def _run_indexing_ready(tmp_path: Path, env: dict[str, str]) -> dict:
    """Drive the hook as a subprocess and return its envelope."""
    envelope = run_hook_script(
        INDEXING_READY, {"session_id": SID}, env=env, inherit=False, cwd=tmp_path, timeout=None
    )
    assert envelope, "the hook printed nothing"
    return envelope


@pytest.mark.usefixtures("pinned_workspace_root")
class TestDenyCounterReturnsACountAndFailsOpen:
    """Site 1 — DECLINED as stale; this pins the behaviour instead of rewriting it.

    The review read the hook's denial counter as confusing a count with a threshold.
    It is neither confused nor accidental: it counts this session's denials on the
    normal path and reads as one past the threshold on the fail-open path, the second
    by documented design — the anti-deadlock hatch must not itself deadlock a
    session whose counter cannot be kept. Ticket 15 made the counter
    per-session, which is what the finding was really about. These two tests
    are the evidence for the declination, so a later change that quietly makes
    the fail-open path do something else fails here.
    """

    @pytest.fixture(autouse=True)
    def _an_lsp_still_indexing(self, monkeypatch, server_evidence_seeds):
        """A server up, its LSP still indexing: the state the hook counts denials in."""
        server_evidence_seeds.log(SID, 4242, "Starting ivy-lsp MCP server\n")
        server_evidence_seeds.log(SID, 4242, "INFO indexing...\n", mode="lsp")
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: "alive")

    def test_a_keyed_session_counts_from_one(self, monkeypatch, capsys):
        for attempt in (1, 2):
            envelope = _run_the_readiness_hook(monkeypatch, capsys)

            assert envelope["hookSpecificOutput"]["permissionDecision"] == "deny"
            line = f"[ivy-indexing] not ready (attempt {attempt}/6)"
            assert line in envelope["systemMessage"], envelope

    def test_a_counter_that_cannot_be_kept_allows_the_call(self, monkeypatch, capsys):
        """Fail open: allowed through, never denied forever.

        A directory stands where the count is kept, so no denial can be recorded.
        A payload that names no session is allowed earlier, before any count.
        """
        from lib.side_state import INDEXING_DENY, side_state

        folder = side_state({"session_id": SID}).session_folder()
        assert folder is not None
        (folder / INDEXING_DENY.name).mkdir()

        envelope = _run_the_readiness_hook(monkeypatch, capsys)

        assert "permissionDecision" not in json.dumps(envelope), envelope
        line = "[ivy-indexing] allowing after 7 denials"
        assert line in envelope["systemMessage"], envelope
        assert f"[ivy-side-state] {INDEXING_DENY.name}" in envelope["systemMessage"]


class TestSignalTwoDistinguishesItsTwoFalses:
    """Site 2 — an unusable offline index has two causes, and the hook named neither.

    The signal is a yes or a no, so it cannot carry the difference between "there is no
    workspace root, so the offline index was never consulted" and "there is one
    and its index is not usable". A warning beside it is what makes
    the two distinguishable in the envelope the user reads.
    """

    def test_no_workspace_root_warns_that_the_index_was_not_consulted(
        self, monkeypatch, capsys
    ):
        envelope = _run_the_readiness_hook(
            monkeypatch, capsys, launcher_workspace_root=lambda: None
        )

        assert "the offline index was not consulted" in envelope["systemMessage"]

    def test_a_resolved_root_with_no_protocols_does_not_warn(
        self, tmp_path, monkeypatch, capsys
    ):
        """The other cause stays quiet — the index WAS consulted."""
        envelope = _run_the_readiness_hook(
            monkeypatch, capsys, launcher_workspace_root=lambda: tmp_path
        )

        message = envelope["systemMessage"]
        assert _NO_LOG_LINE in message, message
        assert "the offline index was not consulted" not in message


class TestTheTwoAdvisoryLinesCarryTheMarkerTheHookOwns:
    """Site 3 — the two advisories were ``[ivy-health]``; that marker is health.py's.

    ``output-style.md`` gives ``[ivy-health]`` to ``mcp/health.py`` — the
    liveness link of the preflight chain, and the hook that can deny on a
    breaker. These two lines are readiness advisories emitted by
    ``indexing-ready.py``, which already owns ``[ivy-ready]``. Sharing the
    other hook's marker made a grep for an advisory's provenance answer with
    the wrong script.
    """

    def _mcp_log_env(self, tmp_path: Path, seeds, text: str, age_s: float = 0.0) -> dict:
        # This session's log, owned by the test process: alive to a real `ps`, undetermined (and
        # so trusted) to a sandboxed one.
        log = seeds.log(SID, os.getpid(), text)
        if age_s:
            past = time.time() - age_s
            os.utime(log, (past, past))
        return _base_env(tmp_path)

    # `systemMessage` is matched with `in`, not `==`: `emit_hook_output`
    # composes `WARN: <drained warning> | <message> -> model <size>` around it
    # (`output-style.md` § "The injection suffix"), and under this fixture
    # signal 2's own new warning is one of the things drained. The marker and
    # its text are what these tests are about; the envelope's framing is
    # `test_emit_hook_output.py`'s.
    def test_mcp_up_with_a_stale_lsp_log_says_ivy_ready(self, tmp_path, server_evidence_seeds):
        env = self._mcp_log_env(tmp_path, server_evidence_seeds, "Starting ivy-lsp MCP server\n")
        envelope = _run_indexing_ready(tmp_path, env)
        assert "[ivy-ready] MCP up, LSP log stale — allowing" in (
            envelope["systemMessage"]
        )
        assert "[ivy-health]" not in envelope["systemMessage"]

    def test_uncertain_status_says_ivy_ready_in_both_channels(
        self, tmp_path, server_evidence_seeds
    ):
        env = self._mcp_log_env(
            tmp_path, server_evidence_seeds, "nothing useful here\n", age_s=600
        )
        envelope = _run_indexing_ready(tmp_path, env)
        assert "[ivy-ready] MCP server status uncertain" in envelope["systemMessage"]
        assert "[ivy-health]" not in envelope["systemMessage"]
        context = envelope["hookSpecificOutput"]["additionalContext"]
        assert context.startswith("[ivy-ready] MCP server may not be fully started.")

    def test_no_ivy_health_line_is_left_in_the_hook(self):
        """A source pin: the marker's owner is health.py, and only health.py."""
        text = INDEXING_READY.read_text(encoding="utf-8")
        emitted = [
            line
            for line in text.splitlines()
            if "[ivy-health]" in line and not line.lstrip().startswith("#")
        ]
        assert emitted == [], f"indexing-ready.py still emits [ivy-health]: {emitted}"


class TestADeadServersLogIsNotAStartingServer:
    """Hook-to-tool-contract ticket 21: the ``Starting ivy-lsp MCP server`` read is owner-gated.

    It was the one ungated log read left in the three hooks, so a dead server's log sent the call
    down the counted ``[ivy-indexing]`` deny. Gating the read alone was not enough, and review of
    the landing measured why: the log's AGE was still read for a dead owner, so a dead server's log
    that something kept appending to fell into the ``[ivy-startup]`` deny instead -- uncounted and
    never degrading, for as long as the appends went on. A log whose writer is gone is not a server
    starting up; it reaches the "status uncertain" advisory, which allows the call.

    The owner is dead by construction here: a stub ``ps`` that exits 1 ("no such process") is first
    on the subprocess's ``PATH``. The real ``ps`` would do for an out-of-range PID, but a sandbox
    refuses it, and since ticket 24 a refused ``ps`` is *undetermined* -- a TRUSTED owner, the opposite
    case -- so the test pins death rather than inheriting it from the environment.
    """

    def _dead_ps_env(self, tmp_path: Path) -> dict:
        env = _base_env(tmp_path)
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        ps = bin_dir / "ps"
        ps.write_text("#!/bin/sh\nexit 1\n")
        ps.chmod(0o755)
        env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
        return env

    def test_a_fresh_dead_writers_log_is_allowed_with_an_advisory(
        self, tmp_path, server_evidence_seeds
    ):
        env = self._dead_ps_env(tmp_path)
        server_evidence_seeds.log(SID, 2**31 - 1, "Starting ivy-lsp MCP server (workspace: x)\n")

        envelope = _run_indexing_ready(tmp_path, env)

        assert "permissionDecision" not in json.dumps(envelope), envelope
        assert "[ivy-ready] MCP server status uncertain" in envelope["systemMessage"]
        # Not a bare "[ivy-indexing]": Signal 2's drained warning legitimately carries that prefix
        # ("no workspace root; the offline index was not consulted"). The deny lines are what
        # must be absent.
        assert "[ivy-startup]" not in envelope["systemMessage"]
        assert "[ivy-indexing] not ready" not in envelope["systemMessage"]

    def test_a_live_writers_fresh_log_still_takes_the_startup_grace(
        self, tmp_path, server_evidence_seeds
    ):
        """The other side of the line: a fresh log whose owner is not gone, with no ``Starting``
        line, is still a server starting up and is still denied.
        """
        env = _base_env(tmp_path)
        server_evidence_seeds.log(SID, os.getpid(), "booting\n")

        envelope = _run_indexing_ready(tmp_path, env)

        assert "[ivy-startup] MCP server starting" in envelope["systemMessage"]

    def test_a_peers_starting_server_does_not_deny_this_session(
        self, tmp_path, server_evidence_seeds
    ):
        """Statusline Repair ticket 20: a peer session's fresh log is the peer's startup, not this
        session's. Until 20 the machine-wide symlink pointed at whichever server started last, so a
        peer's cold start denied this session's calls.
        """
        env = _base_env(tmp_path)
        server_evidence_seeds.log("a-peer-session", os.getpid(), "booting\n")

        envelope = _run_indexing_ready(tmp_path, env)

        assert "permissionDecision" not in json.dumps(envelope), envelope
        assert "[ivy-startup]" not in json.dumps(envelope)

    def test_a_payload_naming_no_session_is_allowed_and_said(
        self, tmp_path, server_evidence_seeds
    ):
        server_evidence_seeds.log(SID, os.getpid(), "booting\n")
        out = subprocess.run(
            [plugin_python(), str(INDEXING_READY)],
            input=json.dumps({}),
            capture_output=True,
            text=True,
            check=False,
            cwd=str(tmp_path),
            env=_base_env(tmp_path),
        )
        assert out.returncode == 0, out.stderr
        envelope = json.loads(out.stdout)
        assert "permissionDecision" not in json.dumps(envelope), envelope
        assert (
            "[ivy-ready] readiness not judged: the hook input names no session — allowing"
            in envelope["systemMessage"]
        )


# ---------------------------------------------------------------------------
# Hook-review map #11 ticket 32 — the indexing-wait sites (4 and 6).
# ---------------------------------------------------------------------------


class TestTheLastMatchingLineIsSanitisedBeforeItIsQuoted:
    """Site 4 — a raw engine log line was interpolated verbatim into model text.

    Both lines the startup wait quotes -- the ``[MCP-FATAL]`` report and the ``Indexed`` report --
    go straight into the user's status line and the model's ``additionalContext``. A log line is
    not a message: it can carry ANSI escapes, a carriage return that rewrites the line in a
    terminal, or several kilobytes of a stack dump. None of those are the engine lying -- they are
    what a log looks like -- so the fix belongs at the read, not at the write. Since ticket 21 the
    read is ``lib/server_evidence.py``'s, and so is the sanitiser; the logs below are this session's
    own, written by a live owner.
    """

    @pytest.fixture
    def live(self, monkeypatch, server_evidence_seeds):
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: "alive")
        return server_evidence_seeds

    def _evidence(self):
        return _server_evidence_module()

    def test_a_huge_line_with_control_characters_comes_back_short_and_printable(self, live):
        se = self._evidence()
        noisy = "[MCP-FATAL] \x1b[31mboom\x1b[0m " + ("x" * 5000)
        live.log(SID, 4242, f"irrelevant\n{noisy}\n")
        line = se.mcp_log(SID).fatal_line
        assert len(line) <= 201, f"{len(line)} chars survived the cap"
        assert line.isprintable(), repr(line)
        assert line.endswith("…")
        assert "\x1b" not in line

    def test_a_carriage_return_is_stripped_by_the_sanitiser_itself(self, live):
        """``\\r`` never reaches the reader, and the guard still earns its place.

        ``open(path, "r")`` uses universal newlines, so a bare ``\\r`` in the
        file is translated to a line break before any line is matched — the
        reader splits on it rather than carrying it. The guard is therefore
        asserted on ``sanitise`` directly, which is also where a future
        caller passing an untranslated string would hit it.
        """
        se = self._evidence()
        assert se.sanitise("Indexed 17 files\rGOTCHA") == "Indexed 17 files GOTCHA"
        log = live.log(SID, 4242, "", mode="lsp")
        log.write_bytes(log.read_bytes() + b"Indexed 17 files\rGOTCHA\n")
        assert se.lsp_log(SID).indexed_line == "Indexed 17 files"

    def test_whitespace_runs_collapse_to_one_space(self, live):
        se = self._evidence()
        # A run of spaces and tabs; the line still carries "Indexed " and " files", which is what
        # makes it an indexed line at all (a tab directly before "files" would not).
        live.log(SID, 4242, "Indexed    17\t\t files\n", mode="lsp")
        assert se.lsp_log(SID).indexed_line == "Indexed 17 files"

    def test_a_short_clean_line_is_returned_unchanged(self, live):
        se = self._evidence()
        live.log(SID, 4242, "Indexed 17 files\n", mode="lsp")
        assert se.lsp_log(SID).indexed_line == "Indexed 17 files"

    def test_the_last_match_still_wins_and_a_miss_is_empty(self, live):
        se = self._evidence()
        log = live.log(SID, 4242, "Indexed 1 files\nIndexed 2 files\n", mode="lsp")
        assert se.lsp_log(SID).indexed_line == "Indexed 2 files"
        log.write_text("nothing here\n")
        assert se.lsp_log(SID).indexed_line == ""
        assert se.lsp_log("a-session-with-no-logs").indexed_line == ""


class TestTheIvyCountIsBounded:
    """Site 6 — an unbounded ``rglob`` inside a hook with a seconds-long budget.

    The count is a cosmetic suffix on a status line; the walk that produced it
    was not. ``rglob("*.ivy")`` descends everything under the protocol
    directory, and a hook cannot report its own timeout — so on a large or
    network-backed tree the whole readiness wait would vanish silently rather
    than degrade. A bounded walk that renders ``N+`` when it is cut keeps the
    suffix honest about being partial.
    """

    def _seed(
        self, pinned_workspace_root, server_evidence_seeds, monkeypatch,
        files=("a.ivy", "b.ivy", "sub/c.ivy"),
    ) -> Path:
        """A ready server of this session, whose selection is ``bgp``; return the protocol dir."""
        proto = pinned_workspace_root / "protocol-testing" / "bgp"
        for rel in files:
            target = proto / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("#lang ivy1.7\n")
        proto.mkdir(parents=True, exist_ok=True)
        write_selection(
            pinned_workspace_root,
            SID,
            "bgp",
            observability_dir=Path(os.environ["IVY_OBSERVABILITY_DIR"]),
        )
        server_evidence_seeds.log(SID, 4242, "[MCP-READY] x\n" + _MODEL_READY_LINE)
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: "alive")
        return proto

    @staticmethod
    def _ready_line(monkeypatch, capsys) -> str:
        """What the ready line tells the model, workspace suffix included."""
        return _run_the_wait(monkeypatch, capsys)["hookSpecificOutput"]["additionalContext"]

    def test_a_small_tree_counts_exactly_and_carries_no_plus(
        self, pinned_workspace_root, server_evidence_seeds, monkeypatch, capsys
    ):
        self._seed(pinned_workspace_root, server_evidence_seeds, monkeypatch)

        context = self._ready_line(monkeypatch, capsys)

        assert " Active workspace: bgp (3 .ivy files)." in context, context

    def test_an_exhausted_budget_renders_a_plus(
        self, pinned_workspace_root, server_evidence_seeds, monkeypatch, capsys
    ):
        self._seed(pinned_workspace_root, server_evidence_seeds, monkeypatch)
        # Set on the copy in ``sys.modules`` before the hook loads, which is the copy its binding
        # reads: another test file may have reloaded ``lib.*`` since this file was imported.
        monkeypatch.setattr(importlib.import_module("lib.freshness"), "IVY_COUNT_BUDGET_S", 0.0)

        context = self._ready_line(monkeypatch, capsys)

        assert "+ .ivy files)." in context, context

    def test_pycache_and_dot_directories_are_not_walked(
        self, pinned_workspace_root, server_evidence_seeds, monkeypatch, capsys
    ):
        proto = self._seed(pinned_workspace_root, server_evidence_seeds, monkeypatch)
        for noise in ("__pycache__/ghost.ivy", ".ivy-index/cached.ivy"):
            target = proto / noise
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("#lang ivy1.7\n")

        context = self._ready_line(monkeypatch, capsys)

        assert " Active workspace: bgp (3 .ivy files)." in context, context

    def test_an_unreadable_protocol_dir_still_renders_the_suffix(
        self, pinned_workspace_root, server_evidence_seeds, monkeypatch, capsys
    ):
        """The count degrades to 0; the workspace name must not be lost."""
        self._seed(pinned_workspace_root, server_evidence_seeds, monkeypatch, files=())

        context = self._ready_line(monkeypatch, capsys)

        assert " Active workspace: bgp (0 .ivy files)." in context, context


class TestNoSignalHandler:
    """Ticket 12 ruling 9, landed by hook-review ticket 37: no SIGTERM handler.

    ``indexing-wait.py`` used to install ``_emit_termination`` on SIGTERM and
    SIGINT. Its emit was measured never to reach anyone, and it ended with
    ``sys.exit(0)`` -- so under ``run_hook_main``'s outcome record a hook killed
    at its timeout would have written a normal-looking ``exit`` end row. A start
    row with no end row is the timeout's evidence, and this pins that the
    plugin's likeliest timeout still leaves one.
    """

    def test_indexing_wait_installs_no_signal_handler(self):
        import ast

        source = INDEXING_WAIT.read_text(encoding="utf-8")
        tree = ast.parse(source)
        handler_installs = [
            node.lineno
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "signal"
        ]
        assert handler_installs == [], handler_installs
        assert "signal" not in {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        assert "_emit_termination" not in source
        assert "already_emitted" not in source


class TestAnUndeterminedOwnerIsTrustedAndSaidSo:
    """Hook-tool-contract ticket 23's reader rules, landed by 24: an owner ``ps`` cannot see is
    *undetermined* (``pid_state`` -> ``unknown``), never dead.

    - indexing-ready trusts the log (ruling 2): readiness is not liveness, health.py owns liveness;
    - the startup wait trusts it and says so (ruling 3): "(log owner undetermined)".

    Before 24 the gate collapsed ``unknown`` into dead, so under a blind ``ps`` readiness came only
    from the advisory and the wait timed out on a server that was up.
    """

    @pytest.fixture
    def arm(self, monkeypatch, server_evidence_seeds):
        def _arm(text: str) -> None:
            server_evidence_seeds.log(SID, 4242, text)
            monkeypatch.setattr(_session_module(), "pid_state", lambda pid: "unknown")

        return _arm

    @pytest.mark.usefixtures("pinned_workspace_root")
    def test_indexing_ready_grants_on_an_undetermined_owners_model_line(
        self, arm, monkeypatch, capsys
    ):
        arm(_MODEL_READY_LINE)

        message = _run_the_readiness_hook(monkeypatch, capsys)["systemMessage"]

        assert _MODEL_WARM_LINE in message, message

    @pytest.mark.usefixtures("pinned_workspace_root")
    def test_the_wait_reports_ready_and_names_the_doubt(self, arm, monkeypatch, capsys):
        arm("[MCP-READY] tools registered\n" + _MODEL_READY_LINE)

        out = _run_the_wait(monkeypatch, capsys)

        context = out["hookSpecificOutput"]["additionalContext"]
        assert context.startswith("[ivy-indexing] MCP server ready (log owner undetermined).")
        assert "; MCP log owner undetermined" in out["systemMessage"]

    @pytest.mark.usefixtures("pinned_workspace_root")
    def test_a_live_owner_carries_no_note(self, arm, monkeypatch, capsys):
        arm("[MCP-READY] tools registered\n" + _MODEL_READY_LINE)
        monkeypatch.setattr(_session_module(), "pid_state", lambda pid: "alive")

        out = _run_the_wait(monkeypatch, capsys)

        # Positive first: until ticket 20's rewrite this stub named no session, the hook stopped
        # at the no-session line, and "no note" held without the wait ever running.
        assert out["hookSpecificOutput"]["additionalContext"].startswith(
            "[ivy-indexing] MCP server ready."
        )
        assert "undetermined" not in json.dumps(out)


@pytest.mark.usefixtures("pinned_workspace_root")
@pytest.mark.parametrize(
    ("launcher", "line"),
    [
        (True, "[ivy-ready] LSP Phase 1 indexing finished"),
        (False, _NO_LOG_LINE),
    ],
    ids=["True", "False"],
)
def test_signal_one_reads_only_the_language_server_claude_code_started(
    monkeypatch, capsys, server_evidence_seeds, launcher, line
):
    """A Language Server Serena started logs ``Indexed N files`` into the session's folder too,
    with no launcher line in its head. It is not this session's, so Signal 1 does not fire on it.
    """
    server_evidence_seeds.log(SID, 4242, "Indexed 675 files\n", mode="lsp", launcher=launcher)
    monkeypatch.setattr(_session_module(), "pid_state", lambda pid: "alive")

    message = _run_the_readiness_hook(monkeypatch, capsys)["systemMessage"]

    assert line in message, message
