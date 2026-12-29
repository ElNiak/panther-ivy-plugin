"""Tests for the cleanup ownership rule (hook-review map #11, ticket 34).

Two rulings, both taken from ticket 26's post-mortem of the
SIGTERM-every-server incident, are pinned here.

**Ruling 1 -- an orphan is a candidate whose parent is dead AND which no PID
file tracks.** ``cleanup/stale-pids.py`` used to signal every process whose
argv carried a word-boundary ``ivy_lsp`` plus a ``--workspace`` naming this
root and which no PID file named. The wire probe redirected
``IVY_LSP_PID_DIR`` into scratch while leaving its cwd in the live tree, so
the tracked set was empty and every live MCP server on the machine matched as
an orphan -- five ended on 2026-09-18, three on 2026-09-11, and **every one of
them had a live parent**. A candidate is now signalled only when its parent is
gone as well: PPID ``"1"``, or a PPID absent from the same ``ps`` snapshot.
Candidates spared for that reason are counted and reported, so the hook's line
still says what it saw.

**Ruling 2 -- never delete foreign state; unlink a PID file only on a definite
``dead``.** ``pid_state`` (tri-state) replaces ``is_pid_alive`` at every
unlink site in both cleanup hooks: ``unknown`` keeps the file and is reported
as undetermined, because "could not look" is not death.
``cleanup/ivy-lsp.py`` no longer touches ``ivy-mcp-*.port`` files or
``ivy-mcp-health-state.json`` at all. A sidecar removes its own port file on
shutdown, and the liveness hook, ``mcp/health.py``, unlinks this workspace's
stale one on TCP-refused-plus-age evidence. The health-state file held that
hook's strike count before the Session folder did, and nothing writes it now.

**Every case in this module runs under the Bash sandbox**, unlike
``test_stale_pids.py`` and ``test_cleanup_ivy_lsp.py``: no decoy process is
spawned and no real ``ps`` is consulted. The process table is injected by
monkeypatching ``_ps_snapshot`` to return a ``{pid: (ppid, command)}``
mapping, and liveness verdicts by monkeypatching ``pid_state``. That is what
makes the ownership rule itself -- rather than the machine's process table --
the thing under test, and it is why these cases never skip for want of a
``ps``.

Both hooks resolve the sessions directory they walk at call time, from
``IVY_OBSERVABILITY_DIR``, which ``conftest.py`` redirects per test. A PID
file there is ``<mode>-<12 hex>-<tag>-<pid>.pid`` in a Session folder, and a
hook reaches another session's file only when the hash is that of the root it
resolves, so every seed below names one (:func:`_seed`) and every case fixes
the root (``launcher_workspace_root`` for ``stale-pids.py``, ``session_root``
for ``ivy-lsp.py``) rather than letting it follow pytest's cwd.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
HOOK_SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
STALE_PIDS_SCRIPT = HOOK_SCRIPTS / "cleanup" / "stale-pids.py"
SESSION_END_SCRIPT = HOOK_SCRIPTS / "cleanup" / "ivy-lsp.py"

# Six digits, above the pid ceiling of every platform this runs on, so an
# injected row can never collide with this test process's own pid -- which
# _kill_orphans excludes by identity and would otherwise silently spare.
CANDIDATE = "900001"
WORKER = "900002"
LIVE_PARENT = "900500"
GONE_PARENT = "900777"


#: Twelve hex characters that are not the hash of any root these cases use.
OTHER_HASH = "0123456789ab"


def _redirect(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point ``IVY_MCP_PORT_DIR`` at ``tmp_path`` and name the sessions directory.

    Args:
        monkeypatch: The case's monkeypatch fixture.
        tmp_path: The case's temporary directory.

    Returns:
        The sessions directory both hooks walk, under the observability root
        ``conftest.py`` redirected; not created.
    """
    monkeypatch.setenv("IVY_MCP_PORT_DIR", str(tmp_path / "ivy-mcp-tmp"))
    return Path(os.environ["IVY_OBSERVABILITY_DIR"]) / "sessions"


def _root_hash(root: Path | str) -> str:
    """The hash the launcher puts in the name of ``root``'s PID files."""
    sys.path.insert(0, str(HOOK_SCRIPTS))
    from lib.server_evidence import root_workspace_hash

    return root_workspace_hash(root)


def _seed(sessions: Path, workspace_hash: str, tag: str, pid: int | str) -> Path:
    """Write ``mcp-<hash>-<tag>-<pid>.pid`` naming ``pid`` in the Session folder ``<tag>``.

    Args:
        sessions: The sessions directory (:func:`_redirect`'s).
        workspace_hash: The twelve hex characters of the root the file serves.
        tag: The session id, which names both the folder and the file.
        pid: The pid the file records.

    Returns:
        The file's path.
    """
    folder = sessions / tag
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"mcp-{workspace_hash}-{tag}-{pid}.pid"
    path.write_text(str(pid))
    return path


def _load(script: Path, name: str) -> Any:
    """Import a hyphenated hook script by path under a synthetic name.

    Args:
        script: Absolute path to the hook script.
        name: Synthetic module name (never inserted into ``sys.modules``).

    Returns:
        The executed module object.
    """
    sys.path.insert(0, str(HOOK_SCRIPTS))
    spec = importlib.util.spec_from_file_location(name, script)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _liveness(mod: Any) -> dict[str, Any]:
    """The namespace a loaded hook's ``ps`` lookups run in.

    Both cleanup hooks look a process up through the shared
    ``pid_state_within``, which reads ``pid_state`` and the deadline's clock
    from its own module. A case that injects a verdict or drives the clock
    therefore patches that namespace, not the hook's.

    Args:
        mod: A hook module returned by :func:`_load`.

    Returns:
        The globals of the module ``pid_state_within`` is defined in.
    """
    return mod.pid_state_within.__globals__


def _workspace(tmp_path: Path) -> str:
    """Create a workspace root and return its realpath.

    ``_names_workspace_root`` and ``_kill_orphans`` both realpath their
    arguments, and on macOS ``tmp_path`` sits under a symlinked ``/var``;
    handing both sides the already-resolved string keeps the comparison
    stable.
    """
    root = tmp_path / "panther_ivy"
    root.mkdir(parents=True, exist_ok=True)
    return os.path.realpath(str(root))


def _server_argv(root: str) -> str:
    """An MCP-mode server command line that the orphan predicate matches."""
    return f"/opt/venv/bin/ivy_lsp --mcp --workspace {root}"


def _record_kills(
    monkeypatch: pytest.MonkeyPatch, mod: Any
) -> list[tuple[int, int]]:
    """Replace ``os.kill`` with a recorder; return the list it appends to."""
    kills: list[tuple[int, int]] = []
    monkeypatch.setattr(mod.os, "kill", lambda pid, sig: kills.append((pid, sig)))
    return kills


class TestOrphanIsParentDeadAndUntracked:
    """Ruling 1, over an injected process table.

    Each case differs from its neighbours in exactly one row of that table,
    which is what makes the verdict attributable to the rule rather than to
    the fixture.
    """

    def _prepare(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        table: dict[str, tuple[str, str]] | None,
        tracked: tuple[str, ...] = (),
    ) -> tuple[Any, list[tuple[int, int]]]:
        sessions = _redirect(monkeypatch, tmp_path)
        for pid in tracked:
            _seed(sessions, _root_hash(_workspace(tmp_path)), "sess-A", pid)
        mod = _load(STALE_PIDS_SCRIPT, "ownership_stale_pids")
        monkeypatch.setattr(mod, "_ps_snapshot", lambda *_guard: table)
        return mod, _record_kills(monkeypatch, mod)

    def test_an_untracked_candidate_with_a_live_parent_is_spared(
        self, monkeypatch, tmp_path
    ):
        """The incident case: untracked, but somebody's.

        Every server ended on 2026-09-18 and 2026-09-11 was this shape -- no
        PID file named it because the probe had redirected the PID directory,
        and its Claude Code parent was alive the whole time. It is spared and
        counted, never signalled.
        """
        root = _workspace(tmp_path)
        table = {
            CANDIDATE: (LIVE_PARENT, _server_argv(root)),
            LIVE_PARENT: ("1", "/Applications/Claude.app/Contents/MacOS/claude"),
        }
        mod, kills = self._prepare(monkeypatch, tmp_path, table)

        assert mod._kill_orphans(root) == (0, 1)
        assert kills == []

    def test_a_candidate_reparented_to_pid_one_is_signalled(
        self, monkeypatch, tmp_path
    ):
        """PPID ``"1"`` is the first disjunct, exercised with a live pid-1 row.

        The row for pid ``1`` is deliberately present: without it this case
        would also satisfy "PPID absent from the snapshot" and the two
        disjuncts could not be told apart.
        """
        root = _workspace(tmp_path)
        table = {
            CANDIDATE: ("1", _server_argv(root)),
            "1": ("0", "/sbin/launchd"),
        }
        mod, kills = self._prepare(monkeypatch, tmp_path, table)

        assert mod._kill_orphans(root) == (1, 0)
        assert kills == [(int(CANDIDATE), 15)]

    def test_a_candidate_whose_ppid_is_absent_is_signalled(
        self, monkeypatch, tmp_path
    ):
        """The second disjunct: the parent is gone from the same snapshot.

        Same snapshot, deliberately -- a parent that exited after ``ps``
        sampled would be re-read as alive by a second call, and the rule must
        be decidable from one consistent sample.
        """
        root = _workspace(tmp_path)
        table = {CANDIDATE: (GONE_PARENT, _server_argv(root))}
        mod, kills = self._prepare(monkeypatch, tmp_path, table)

        assert mod._kill_orphans(root) == (1, 0)
        assert kills == [(int(CANDIDATE), 15)]

    def test_a_tracked_candidate_is_spared_even_with_a_dead_parent(
        self, monkeypatch, tmp_path
    ):
        """Both conjuncts are required: tracked wins over a dead parent.

        It is spared *uncounted* -- "untracked but parented" describes the
        candidates the new rule newly saves, and a tracked process was never
        at risk.
        """
        root = _workspace(tmp_path)
        table = {
            CANDIDATE: ("1", _server_argv(root)),
            "1": ("0", "/sbin/launchd"),
        }
        mod, kills = self._prepare(
            monkeypatch, tmp_path, table, tracked=(CANDIDATE,)
        )

        assert mod._kill_orphans(root) == (0, 0)
        assert kills == []

    def test_a_pid_file_under_the_roots_own_sessions_directory_tracks(
        self, monkeypatch, tmp_path
    ):
        """The tracked set also reads ``<root>/.observability/sessions``.

        ``IVY_OBSERVABILITY_DIR`` points outside the root here, as it does for
        every wire-probe run, so the sessions directory the hook's records go to
        holds no PID file at all. The server's own file sits under the root it
        serves, in a folder of that root's sessions directory; reading it there
        is what spares a candidate whose parent is gone. Without the file the
        same table is a kill (``test_a_candidate_reparented_to_pid_one_is_signalled``).
        """
        root = _workspace(tmp_path)
        assert not os.environ["IVY_OBSERVABILITY_DIR"].startswith(root)
        _seed(Path(root) / ".observability" / "sessions", OTHER_HASH, "x", CANDIDATE)
        table = {
            CANDIDATE: ("1", _server_argv(root)),
            "1": ("0", "/sbin/launchd"),
        }
        mod, kills = self._prepare(monkeypatch, tmp_path, table)

        assert mod._kill_orphans(root) == (0, 0)
        assert kills == []

    def test_a_worker_whose_parent_is_a_candidate_is_spared_uncounted(
        self, monkeypatch, tmp_path
    ):
        """The pre-existing worker rule survives, and is checked first.

        A ``ProcessPoolExecutor`` worker inherits its server's argv verbatim
        under ``fork`` and is never individually tracked. Its parent is by
        construction in the matched set, so it is *also* parented -- checking
        the worker rule first and returning uncounted is what keeps the
        reported "untracked but parented" count from double-counting every
        worker.
        """
        root = _workspace(tmp_path)
        argv = _server_argv(root)
        table = {
            CANDIDATE: ("1", argv),
            WORKER: (CANDIDATE, argv),
            "1": ("0", "/sbin/launchd"),
        }
        mod, kills = self._prepare(monkeypatch, tmp_path, table)

        assert mod._kill_orphans(root) == (1, 0)
        assert kills == [(int(CANDIDATE), 15)]

    def test_a_snapshot_that_could_not_be_taken_kills_nothing(
        self, monkeypatch, tmp_path
    ):
        """``None`` from ``_ps_snapshot`` is an early return, with no second warning.

        The warning belongs to ``_ps_snapshot``, which is the only place that
        knows *why* the sample failed; a caller that warned again would put
        two lines in the user's scrollback for one failure.
        """
        mod, kills = self._prepare(monkeypatch, tmp_path, None)
        warnings: list[str] = []
        monkeypatch.setattr(mod, "push_warning", warnings.append)

        assert mod._kill_orphans(_workspace(tmp_path)) == (0, 0)
        assert kills == []
        assert warnings == [], "the warning belongs to _ps_snapshot, not its caller"

    @pytest.mark.parametrize(
        "failure",
        [
            PermissionError(1, "Operation not permitted"),
            OSError(22, "Invalid argument"),
        ],
        ids=["eperm", "oserror"],
    )
    def test_a_failed_signal_rides_the_envelope(self, monkeypatch, tmp_path, failure):
        """Hook-review ticket 44: a kill that failed is reported where it is read.

        It went to stderr only, which the runtime shows nobody on a hook that
        exits 0 -- so an orphan the hook tried and failed to end was reported
        to no one. It rides the envelope through ``push_warning`` now (hook-review
        28's precedent), naming the PID and the cause; the count shape is
        unchanged, because a signal that was refused did not kill anything.
        """
        root = _workspace(tmp_path)
        table = {
            CANDIDATE: ("1", _server_argv(root)),
            "1": ("0", "/sbin/launchd"),
        }
        mod, _kills = self._prepare(monkeypatch, tmp_path, table)

        def _refuse(pid: int, sig: int) -> None:
            raise failure

        monkeypatch.setattr(mod.os, "kill", _refuse)
        warnings: list[str] = []
        monkeypatch.setattr(mod, "push_warning", warnings.append)

        assert mod._kill_orphans(root) == (0, 0)
        assert any(CANDIDATE in w and failure.strerror in w for w in warnings), warnings


class TestTheLivenessPassIsBounded:
    """Hook-review ticket 44: one ``pid_state`` per PID file had no aggregate bound.

    Each lookup is guarded at 2 s, and a lookup that times out turns every later
    one into an instant ``unknown`` -- but a ``ps`` that is slow without hanging
    paid its full cost per file, inside a 5 s registration. The pass now stops
    starting lookups at a bound; a file it did not reach is kept and counted as
    undetermined, never unlinked. The clock is injected, so no case waits on a
    real ``ps`` or a real second.
    """

    def _drive(self, monkeypatch, tmp_path, capsys, pids, *, budget, step, state):
        sessions = _redirect(monkeypatch, tmp_path)
        root = _workspace(tmp_path)
        files = {pid: _seed(sessions, _root_hash(root), "sess-A", pid) for pid in pids}
        mod = _load(STALE_PIDS_SCRIPT, "ownership_stale_pids")
        now = [0.0]
        looked: list[int] = []

        def _slow(pid: int, **_guard) -> str:
            looked.append(pid)
            now[0] += step
            return state

        # raising=False: on a hook without the bound these attributes do not
        # exist yet, and the case must fail on the behaviour, not on the patch.
        monkeypatch.setitem(_liveness(mod), "_clock", lambda: now[0])
        monkeypatch.setattr(mod, "_LIVENESS_BUDGET_S", budget, raising=False)
        monkeypatch.setitem(_liveness(mod), "pid_state", _slow)
        monkeypatch.setattr(
            mod, "read_stdin", lambda: {"source": "compact", "session_id": "own"}
        )
        # A compaction: the root reaches Phase 1, and no orphan sweep runs.
        monkeypatch.setattr(mod, "launcher_workspace_root", lambda: root)

        mod.main()

        message = json.loads(capsys.readouterr().out)["systemMessage"]
        return files, looked, message

    def test_a_file_past_the_bound_is_kept_and_counted_undetermined(
        self, monkeypatch, tmp_path, capsys
    ):
        files, looked, message = self._drive(
            monkeypatch,
            tmp_path,
            capsys,
            (101, 102, 103, 104),
            budget=2.5,
            step=1.0,
            state="dead",
        )

        assert looked == [101, 102, 103], "a lookup was started past the bound"
        for pid in (101, 102, 103):
            assert not files[pid].exists()
        assert files[104].exists(), "a file the pass never looked at was unlinked"
        assert "1 PID file(s) kept: liveness undetermined" in message, message
        assert "3 stale PIDs cleared" in message, message
        assert "[ivy-noop]" not in message, message

    def test_a_pass_inside_the_bound_looks_at_every_file(
        self, monkeypatch, tmp_path, capsys
    ):
        files, looked, message = self._drive(
            monkeypatch,
            tmp_path,
            capsys,
            (101, 102),
            budget=2.5,
            step=0.1,
            state="dead",
        )

        assert looked == [101, 102]
        assert not any(f.exists() for f in files.values())
        assert "liveness undetermined" not in message, message


class TestTheWholeHookFitsItsRegistration:
    """Hook-review ticket 44, landing pass C: every ``ps`` the hook runs, together.

    3b04da9 bounded the liveness pass at 1.5 s, but a lookup already running
    when the bound passed kept ``pid_state``'s own 2 s guard, and the orphan
    snapshot kept a separate 2 s guard -- so a uniformly slow ``ps`` could
    spend ~5.5 s inside a 5 s registration, and a hook cannot report its own
    timeout. Every ``ps`` here is one fake ``subprocess.run`` that advances an
    injected clock by what the call cost, or by its guard when the call would
    have outrun it. No case waits on a real ``ps`` (the sandbox refuses
    ``/bin/ps``) or a real second, and ``pid_state`` itself is not stubbed:
    the guard it is handed is the thing under test.
    """

    #: Interpreter start, imports, the outcome record and the emit -- everything
    #: that is not ``ps``. Measured at ~0.07 s warm (2026-09-29), with a sweep
    #: of side-state the hook no longer makes; the margin is twenty times that.
    _MARGIN_S = 1.5

    @staticmethod
    def _registration_s() -> int:
        from lib.hook_utils.unfinished import budgets

        table = budgets(PLUGIN_ROOT / "hooks" / "hooks.json")
        return table[("SessionStart", "cleanup/stale-pids.py", "")]

    def _drive(self, monkeypatch, tmp_path, capsys, cost_s, *, between_s=0.0):
        sessions = _redirect(monkeypatch, tmp_path)
        for pid in (901001, 901002, 901003):
            _seed(sessions, _root_hash(tmp_path), "sess-A", pid)
        mod = _load(STALE_PIDS_SCRIPT, "ownership_stale_pids")
        now = [0.0]
        calls: list[tuple[list[str], float | None]] = []

        def _fake_run(argv, *args, timeout=None, **kwargs):
            calls.append((list(argv), timeout))
            if timeout is not None and cost_s > timeout:
                now[0] += timeout
                raise subprocess.TimeoutExpired(argv, timeout)
            now[0] += cost_s
            if argv[:2] == ["ps", "-p"]:
                return subprocess.CompletedProcess(argv, 1, stdout=b"", stderr=b"")
            return subprocess.CompletedProcess(
                argv, 0, stdout="  PID  PPID COMMAND\n", stderr=""
            )

        monkeypatch.setattr(subprocess, "run", _fake_run)
        monkeypatch.setitem(_liveness(mod), "_clock", lambda: now[0])
        monkeypatch.setattr(
            mod, "read_stdin", lambda: {"source": "startup", "session_id": "own"}
        )
        monkeypatch.setattr(mod, "launcher_workspace_root", lambda: tmp_path)
        # Time lost between the liveness pass and the snapshot, whatever spent it.
        liveness_pass = mod._clear_dead_pidfiles

        def _then_lose_time(budget):
            result = liveness_pass(budget)
            now[0] += between_s
            return result

        monkeypatch.setattr(mod, "_clear_dead_pidfiles", _then_lose_time)

        mod.main()

        message = json.loads(capsys.readouterr().out)["systemMessage"]
        return now[0], calls, message

    @pytest.mark.parametrize(
        "cost_s", [0.05, 0.5, 0.75, 1.0, 1.49, 1.5, 1.99, 2.5, 30.0]
    )
    def test_a_uniformly_slow_ps_keeps_the_hook_inside_its_registration(
        self, monkeypatch, tmp_path, capsys, cost_s
    ):
        elapsed, calls, message = self._drive(monkeypatch, tmp_path, capsys, cost_s)

        limit = self._registration_s() - self._MARGIN_S
        assert (
            elapsed <= limit + 1e-9
        ), f"ps alone took {elapsed:.2f} s against a {limit:.2f} s allowance: {calls}"
        assert any(argv[:2] == ["ps", "-axo"] for argv, _ in calls), calls

    def test_the_declared_budget_leaves_the_margin(self):
        mod = _load(STALE_PIDS_SCRIPT, "ownership_stale_pids")
        assert mod._PS_BUDGET_S + self._MARGIN_S <= self._registration_s()
        assert mod._LIVENESS_BUDGET_S < mod._PS_BUDGET_S

    def test_time_lost_between_them_shrinks_the_snapshot_guard(
        self, monkeypatch, tmp_path, capsys
    ):
        """The snapshot gets what is left of the hook's ``ps`` budget, not a fresh 2 s."""
        elapsed, calls, _message = self._drive(
            monkeypatch, tmp_path, capsys, 30.0, between_s=1.0
        )

        snapshot = [timeout for argv, timeout in calls if argv[:2] == ["ps", "-axo"]]
        assert snapshot and snapshot[0] <= 1.0 + 1e-9, calls
        assert elapsed <= self._registration_s() - self._MARGIN_S + 1e-9, elapsed

    def test_too_little_left_skips_the_snapshot_and_says_so(
        self, monkeypatch, tmp_path, capsys
    ):
        elapsed, calls, message = self._drive(
            monkeypatch, tmp_path, capsys, 30.0, between_s=1.9
        )

        assert not any(argv[:2] == ["ps", "-axo"] for argv, _ in calls), calls
        assert "orphan sweep skipped" in message, message
        assert "budget" in message, message
        assert "ps unavailable" not in message, message
        assert elapsed <= self._registration_s() - self._MARGIN_S + 1e-9, elapsed


class TestPsSnapshot:
    """The extracted sample: one place that runs ``ps``, one place that warns."""

    @pytest.mark.parametrize(
        "failure",
        [OSError("ps: command not found"), subprocess.TimeoutExpired("ps", 2)],
        ids=["oserror", "timeout"],
    )
    def test_a_failed_sample_warns_and_returns_none(
        self, monkeypatch, tmp_path, failure
    ):
        """Both failure modes are indistinguishable from "nothing to kill" otherwise.

        A ``ps`` that hangs past the guard says nothing about the process
        table, exactly as one that cannot run at all does, so both return
        ``None`` rather than an empty table.
        """
        _redirect(monkeypatch, tmp_path)
        mod = _load(STALE_PIDS_SCRIPT, "ownership_stale_pids")
        warnings: list[str] = []
        monkeypatch.setattr(mod, "push_warning", warnings.append)

        def _raise(*args, **kwargs):
            raise failure

        monkeypatch.setattr(mod.subprocess, "run", _raise)

        assert mod._ps_snapshot() is None
        assert any("ps unavailable" in w for w in warnings), warnings

    def test_the_sample_is_timeout_guarded_and_locale_pinned(
        self, monkeypatch, tmp_path
    ):
        """A hung ``ps`` must not eat the SessionStart budget, and the columns
        must parse: a localised ``ps`` header or separator would make every row
        unparsable and silently empty the table.
        """
        _redirect(monkeypatch, tmp_path)
        mod = _load(STALE_PIDS_SCRIPT, "ownership_stale_pids")
        seen: dict[str, Any] = {}

        def _capture(argv, **kwargs):
            seen.update(kwargs)
            seen["argv"] = argv
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

        monkeypatch.setattr(mod.subprocess, "run", _capture)
        mod._ps_snapshot()

        assert seen["argv"] == ["ps", "-axo", "pid,ppid,command"]
        assert seen.get("timeout") == 2
        assert seen.get("env", {}).get("LC_ALL") == "C"

    def test_the_sample_parses_rows_into_pid_ppid_command(
        self, monkeypatch, tmp_path
    ):
        """The header row and any unparsable line are dropped, not guessed at."""
        _redirect(monkeypatch, tmp_path)
        mod = _load(STALE_PIDS_SCRIPT, "ownership_stale_pids")
        stdout = (
            "  PID  PPID COMMAND\n"
            "  100     1 /sbin/launchd\n"
            "  200   100 /opt/venv/bin/ivy_lsp --mcp --workspace /root\n"
            "garbage\n"
        )

        def _fake(argv, **kwargs):
            return subprocess.CompletedProcess(argv, 0, stdout=stdout, stderr="")

        monkeypatch.setattr(mod.subprocess, "run", _fake)

        assert mod._ps_snapshot() == {
            "100": ("1", "/sbin/launchd"),
            "200": ("100", "/opt/venv/bin/ivy_lsp --mcp --workspace /root"),
        }


class TestPidFilesUnlinkOnlyOnADefiniteDead:
    """Ruling 2 at ``cleanup/stale-pids.py``'s Phase 1."""

    def test_unknown_keeps_the_file_and_is_counted_undetermined(
        self, monkeypatch, tmp_path
    ):
        """Three files, one per verdict, in one sweep.

        Asserting the three outcomes together is what pins that ``unknown``
        is a third branch rather than a spelling of ``alive``: a hook that
        collapsed the two would still keep the file, but would report one
        survivor and no undetermined count.
        """
        sessions = _redirect(monkeypatch, tmp_path)
        root = _workspace(tmp_path)
        dead_file = _seed(sessions, _root_hash(root), "sess-A", 111)
        alive_file = _seed(sessions, _root_hash(root), "sess-B", 222)
        unknown_file = _seed(sessions, _root_hash(root), "sess-C", 333)
        mod = _load(STALE_PIDS_SCRIPT, "ownership_stale_pids")
        states = {111: "dead", 222: "alive", 333: "unknown"}
        monkeypatch.setitem(
            _liveness(mod), "pid_state", lambda pid, **_: states[pid]
        )
        monkeypatch.setattr(mod, "launcher_workspace_root", lambda: root)

        cleared, survivors, undetermined = mod._clear_dead_pidfiles()

        assert (cleared, survivors, undetermined) == (1, [222], 1)
        assert not dead_file.exists()
        assert alive_file.exists()
        assert unknown_file.exists(), (
            "a PID file was unlinked on a verdict the hook could not trust"
        )

    def test_main_reports_undetermined_and_parented_counts(
        self, monkeypatch, tmp_path, capsys
    ):
        """Neither count is a no-op condition.

        A sweep that kept a file because it could not look, or spared a
        candidate because its parent was alive, did something the user may
        need to know about -- reporting it as ``[ivy-noop]`` would hide
        exactly the case the rulings exist to make visible.
        """
        sessions = _redirect(monkeypatch, tmp_path)
        _seed(sessions, _root_hash(tmp_path), "sess-A", 333)
        mod = _load(STALE_PIDS_SCRIPT, "ownership_stale_pids")
        monkeypatch.setitem(
            _liveness(mod), "pid_state", lambda pid, **_: "unknown"
        )
        monkeypatch.setattr(
            mod, "read_stdin", lambda: {"source": "startup", "session_id": "own"}
        )
        monkeypatch.setattr(mod, "launcher_workspace_root", lambda: tmp_path)
        monkeypatch.setattr(mod, "_kill_orphans", lambda root, **_: (0, 2))

        mod.main()

        message = json.loads(capsys.readouterr().out)["systemMessage"]
        assert "1 PID file(s) kept: liveness undetermined" in message
        assert "2 untracked but parented" in message
        assert "[ivy-noop]" not in message


def _drive_session_end(
    monkeypatch: pytest.MonkeyPatch, mod: Any, payload: dict
) -> str:
    """Run the SessionEnd hook's ``main()`` and return its systemMessage.

    Args:
        monkeypatch: The case's monkeypatch fixture.
        mod: The imported ``cleanup/ivy-lsp.py`` module.
        payload: The SessionEnd stdin payload.

    Returns:
        The single ``system_message`` the hook emitted.
    """
    messages: list[str] = []
    monkeypatch.setattr(mod, "read_stdin", lambda: payload)
    monkeypatch.setattr(
        mod,
        "emit_hook_output",
        lambda event, *, system_message, **kwargs: messages.append(system_message),
    )
    mod.main()
    assert len(messages) == 1, messages
    return messages[0]


def _fix_session_root(
    monkeypatch: pytest.MonkeyPatch, mod: Any, tmp_path: Path
) -> None:
    """Hand the SessionEnd hook :func:`_workspace`'s root as the session's.

    In a hook process ``run_hook_main`` makes ``session_root`` start at
    ``CLAUDE_PROJECT_DIR``; ``main()`` called here has no such start, and a
    walk from pytest's cwd would make which peer files are read depend on
    where the suite runs.

    Args:
        monkeypatch: The case's monkeypatch fixture.
        mod: The imported ``cleanup/ivy-lsp.py`` module.
        tmp_path: The case's temporary directory.
    """
    root = Path(_workspace(tmp_path))
    monkeypatch.setattr(mod, "session_root", lambda: (root, "CLAUDE_PROJECT_DIR"))


class TestSessionEndOwnership:
    """Ruling 2 at ``cleanup/ivy-lsp.py``."""

    def _prepare(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        *,
        seed_pid: str | None = "4242",
        session_tag: str = "sess-A",
    ) -> tuple[Any, Path | None, list[tuple[int, int]]]:
        sessions = _redirect(monkeypatch, tmp_path)
        pidfile: Path | None = None
        if seed_pid is not None:
            # The launcher's real shape: a 12-hex workspace hash. The hook's
            # ownership rule (Statusline Repair ticket 32) matches the whole
            # name, so a placeholder hash would make every "not owned"
            # assertion here pass for the wrong reason.
            pidfile = _seed(
                sessions, _root_hash(_workspace(tmp_path)), session_tag, seed_pid
            )
        mod = _load(SESSION_END_SCRIPT, "ownership_session_end")
        _fix_session_root(monkeypatch, mod, tmp_path)
        return mod, pidfile, _record_kills(monkeypatch, mod)

    def test_another_roots_dead_file_in_a_peer_folder_is_kept(
        self, monkeypatch, tmp_path
    ):
        """A peer folder gives up this root's files alone, a dead one of another root never.

        Several roots can share one sessions directory; a file of another
        root's hash is left for a session of that root, and is not even looked
        up. This root's dead file beside it is unlinked, so the case cannot
        pass on a hook that reads no peer folder at all.
        """
        mod, _pidfile, kills = self._prepare(monkeypatch, tmp_path, seed_pid=None)
        sessions = _redirect(monkeypatch, tmp_path)
        this_root = _seed(sessions, _root_hash(_workspace(tmp_path)), "sess-B", 4243)
        another_root = _seed(sessions, OTHER_HASH, "sess-B", 4244)
        asked: list[int] = []
        monkeypatch.setattr(mod, "_ps_can_see_processes", lambda _deadline: True)
        monkeypatch.setitem(
            _liveness(mod), "pid_state", lambda pid, **_: (asked.append(pid), "dead")[1]
        )

        _drive_session_end(
            monkeypatch, mod, {"session_id": "sess-A", "reason": "other"}
        )

        assert not this_root.exists()
        assert another_root.exists(), "another root's PID file was swept"
        assert asked == [4243], "another root's server was looked up"
        assert kills == []

    def test_no_session_id_still_sweeps_the_roots_dead_files_and_kills_nothing(
        self, monkeypatch, tmp_path
    ):
        """With no session id there is no own folder, and every file is a peer's.

        This root's dead file is still swept, and its live one is left running
        and counted as a foreign session's server: no id owns anything.
        """
        mod, _pidfile, kills = self._prepare(monkeypatch, tmp_path, seed_pid=None)
        sessions = _redirect(monkeypatch, tmp_path)
        root_hash = _root_hash(_workspace(tmp_path))
        dead = _seed(sessions, root_hash, "sess-B", 4243)
        alive = _seed(sessions, root_hash, "sess-B", 4244)
        states = {4243: "dead", 4244: "alive"}
        monkeypatch.setattr(mod, "_ps_can_see_processes", lambda _deadline: True)
        monkeypatch.setitem(_liveness(mod), "pid_state", lambda pid, **_: states[pid])

        message = _drive_session_end(monkeypatch, mod, {"reason": "other"})

        assert not dead.exists()
        assert alive.exists()
        assert kills == []
        assert message == (
            "[ivy-cleanup] session id unresolved; no MCP server terminated"
            "; left 1 foreign session server(s) running"
        ), message

    def test_unknown_keeps_the_pid_file_and_says_so(self, monkeypatch, tmp_path):
        """``ps`` answered, but not about this pid: the file stays.

        Before ticket 34 this branch read ``not is_pid_alive(pid)``, which
        collapses "dead" and "could not look" -- so a PID file whose ``ps``
        probe timed out was unlinked, and the live server it named became
        untrackable for every later sweep.
        """
        mod, pidfile, kills = self._prepare(monkeypatch, tmp_path)
        monkeypatch.setattr(mod, "_ps_can_see_processes", lambda _deadline: True)
        monkeypatch.setitem(
            _liveness(mod), "pid_state", lambda pid, **_: "unknown"
        )

        message = _drive_session_end(
            monkeypatch, mod, {"session_id": "sess-A", "reason": "other"}
        )

        assert pidfile is not None and pidfile.exists()
        assert kills == []
        assert "kept 1 PID file(s): liveness undetermined" in message

    def test_a_definite_dead_still_unlinks(self, monkeypatch, tmp_path):
        """The other half of the tri-state, so "keeps everything" cannot pass.

        ``start-ivy-server.sh``'s ``trap`` never fires (every path ``exec``s),
        so a crashed server's PID file survives until a sweep unlinks it on a
        definite ``dead``. Removing that branch would leak one file per crash.
        """
        mod, pidfile, kills = self._prepare(monkeypatch, tmp_path)
        monkeypatch.setattr(mod, "_ps_can_see_processes", lambda _deadline: True)
        monkeypatch.setitem(_liveness(mod), "pid_state", lambda pid, **_: "dead")

        _drive_session_end(
            monkeypatch, mod, {"session_id": "sess-A", "reason": "other"}
        )

        assert pidfile is not None and not pidfile.exists()
        assert kills == [], "a dead pid must be swept, not signalled"

    def test_alive_still_reaches_the_ownership_branches(self, monkeypatch, tmp_path):
        """``alive`` is unchanged by ticket 34: this session's own server dies."""
        mod, pidfile, kills = self._prepare(monkeypatch, tmp_path)
        monkeypatch.setattr(mod, "_ps_can_see_processes", lambda _deadline: True)
        monkeypatch.setitem(_liveness(mod), "pid_state", lambda pid, **_: "alive")

        message = _drive_session_end(
            monkeypatch, mod, {"session_id": "sess-A", "reason": "other"}
        )

        assert kills == [(4242, 15)]
        assert pidfile is not None and not pidfile.exists()
        assert "4242" in message

    def test_a_blind_ps_keeps_the_pid_file_and_signals_nothing(
        self, monkeypatch, tmp_path
    ):
        """Ruling 2 literally: no delete at all on a ``ps`` the hook cannot trust.

        The PID sweep stands down, and the warning says why. The line itself
        says nothing of side-state: the hook removes none on any verdict.
        """
        mod, pidfile, kills = self._prepare(monkeypatch, tmp_path)
        monkeypatch.setattr(mod, "_ps_can_see_processes", lambda _deadline: False)
        warnings: list[str] = []
        monkeypatch.setattr(mod, "push_warning", warnings.append)

        message = _drive_session_end(
            monkeypatch, mod, {"session_id": "sess-A", "reason": "other"}
        )

        assert "side-state" not in message, message
        assert pidfile is not None and pidfile.exists()
        assert kills == []
        assert any("ps unavailable" in w for w in warnings), warnings

    def test_port_files_and_the_health_state_are_never_touched(
        self, monkeypatch, tmp_path
    ):
        """Neither file is this hook's, so it may delete neither.

        A sidecar removes its own port file on shutdown, and ``mcp/health.py``
        unlinks a stale one on evidence (TCP refused and older than its
        staleness window). ``ivy-mcp-health-state.json`` held that hook's strike
        count before the Session folder did; nothing writes it now. The old
        glob-unlink deleted both for every session on the machine, unscoped by
        session or by age.

        The ``hasattr`` assertions are the durable half: with the constants
        gone the hook cannot reach either file at all, whatever
        ``IVY_MCP_PORT_DIR`` says. The survival assertions are the regression
        half -- against the pre-ticket-34 hook, with that variable pointing
        here, both files were deleted.
        """
        port_dir = tmp_path / "ivy-mcp-tmp"
        port_dir.mkdir(parents=True, exist_ok=True)
        portfile = port_dir / "ivy-mcp-abc123def456.port"
        portfile.write_text("19847")
        health_state = port_dir / "ivy-mcp-health-state.json"
        health_state.write_text("{}")
        mod, _pidfile, _kills = self._prepare(monkeypatch, tmp_path, seed_pid=None)

        assert not hasattr(mod, "_HEALTH_STATE_FILE")
        assert not hasattr(mod, "_PORT_DIR")

        _drive_session_end(
            monkeypatch, mod, {"session_id": "sess-A", "reason": "other"}
        )

        assert portfile.exists(), "the hook unlinked the engine's sidecar port file"
        assert health_state.exists(), "the hook unlinked a health-state file"


class TestTheSessionEndPsWorkIsBounded:
    """Every ``ps`` the SessionEnd cleanup runs, together, fits half a second.

    Claude Code runs every SessionEnd hook under one budget they share, 1.5 s
    unless the user raises it. The cleanup used to give its probe a 2 s guard
    and each PID file's lookup another 2 s, so a slow ``ps`` alone could
    outlast the whole event, and a hook cut mid-loop has unlinked some files
    and reported none of it. Every ``ps`` here is one fake ``subprocess.run``
    that advances an injected clock by what the call cost, or by its guard
    when the call would have outrun it; ``pid_state`` itself is not stubbed,
    because the guard it is handed is the thing under test.
    """

    #: Three PID files of another session, of this root. The fake ``ps`` says
    #: each is dead, so a file the pass reaches is unlinked and one it does not
    #: is kept.
    _PIDS = (901001, 901002, 901003)

    def _drive(self, monkeypatch, tmp_path, cost_s):
        sessions = _redirect(monkeypatch, tmp_path)
        root_hash = _root_hash(_workspace(tmp_path))
        files = {pid: _seed(sessions, root_hash, "sess-B", pid) for pid in self._PIDS}
        mod = _load(SESSION_END_SCRIPT, "ownership_session_end")
        _fix_session_root(monkeypatch, mod, tmp_path)
        now = [0.0]
        calls: list[tuple[list[str], float | None]] = []

        def _fake_run(argv, *args, timeout=None, **kwargs):
            calls.append((list(argv), timeout))
            if timeout is not None and cost_s > timeout:
                now[0] += timeout
                raise subprocess.TimeoutExpired(argv, timeout)
            now[0] += cost_s
            # The hook's own process is there; every PID file names a dead one.
            seen = argv[-1] == str(os.getpid())
            return subprocess.CompletedProcess(argv, 0 if seen else 1)

        warnings: list[str] = []
        monkeypatch.setattr(subprocess, "run", _fake_run)
        monkeypatch.setitem(_liveness(mod), "_clock", lambda: now[0])
        monkeypatch.setattr(mod, "push_warning", warnings.append)

        message = _drive_session_end(
            monkeypatch, mod, {"session_id": "sess-A", "reason": "other"}
        )
        return now[0], calls, message, files, warnings

    @pytest.mark.parametrize("cost_s", [0.05, 0.2, 0.49, 0.5, 0.75, 2.5, 30.0])
    def test_a_uniformly_slow_ps_spends_no_more_than_half_a_second(
        self, monkeypatch, tmp_path, cost_s
    ):
        """Whatever one ``ps`` costs, the probe and the lookups end at the bound."""
        elapsed, calls, _message, _files, _warnings = self._drive(
            monkeypatch, tmp_path, cost_s
        )

        assert elapsed <= 0.5 + 1e-9, f"ps alone took {elapsed:.2f} s: {calls}"

    def test_files_not_reached_are_kept_counted_and_the_line_says_so(
        self, monkeypatch, tmp_path
    ):
        """A 0.2 s ``ps``: the probe and one lookup fit, the next is cut, the last is not made."""
        _elapsed, calls, message, files, _warnings = self._drive(
            monkeypatch, tmp_path, 0.2
        )

        assert not files[901001].exists()
        assert files[901002].exists()
        assert files[901003].exists()
        assert len(calls) == 3, calls
        assert "kept 2 PID file(s): liveness undetermined" in message, message
        assert (
            "ps checks stopped at the 0.5 s bound (1 lookup(s) not made)" in message
        ), message

    def test_a_probe_slower_than_the_bound_deletes_nothing_and_names_the_bound(
        self, monkeypatch, tmp_path
    ):
        """A slow ``ps`` is not a missing ``ps``, and the warning tells them apart."""
        _elapsed, calls, message, files, warnings = self._drive(
            monkeypatch, tmp_path, 30.0
        )

        assert len(calls) == 1, f"a lookup ran after the probe used the bound: {calls}"
        assert all(f.exists() for f in files.values())
        assert "side-state" not in message, message
        assert "ps unavailable" not in message, message
        assert not any("ps unavailable" in w for w in warnings), warnings
        assert any(
            "ps did not answer within 0.5 s; PID files left in place" in w
            for w in warnings
        ), warnings

    def test_a_fast_ps_looks_at_every_file_and_names_no_bound(
        self, monkeypatch, tmp_path
    ):
        """The ordinary case: nothing is kept, and the line stays as it was."""
        _elapsed, calls, message, files, warnings = self._drive(
            monkeypatch, tmp_path, 0.01
        )

        assert len(calls) == 4, f"the probe and three lookups were expected: {calls}"
        assert not any(f.exists() for f in files.values())
        assert "bound" not in message, message
        assert "undetermined" not in message, message
        assert warnings == []
