"""The wire-probe harness kills this session's own server between turns, and nothing else.

Statusline Repair ticket 40, item 3 (31's ruling R8; plan-time ruling P1). ``KILL:<mcp|lsp>`` is a
message line like ``ARM`` and ``SLEEP:``: it sends nothing and SIGKILLs this session's own server
of that mode, named by its PID file in the run's own Session folders
(``<run>/obs/sessions/<sid>/``). SIGKILL, because no ``atexit`` runs, so a killed LSP's sidecar
port file survives -- what ticket 42(b) needs.

P1: ``KILL:mcp`` reuses ``lib.server_evidence.own_pid_file`` (the rule the readiness readers and the
SessionEnd kill share) on this session's folder; ``KILL:lsp`` takes any
``lsp-<hash>-<tag>-<pid>.pid`` in any folder of the run's sessions directory, because an LSP never
reliably carries the probe's session id and files under whichever id it took. Both skip dead PIDs,
never signal the harness or the ``{live_pid}`` sleeper, and refuse unless exactly one live file
matches -- or when the observability directory is not inside the run directory.

Each "server" here is a real sleeping child, so a kill is observed as its exit by SIGKILL.
"""

from __future__ import annotations

import importlib.util
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "probe" / "wire-probe.py"
SID = "f69c45a5-2ba0-4deb-a162-e778c512fab2"
HASH = "0747508d5caf"


@pytest.fixture
def wp():
    spec = importlib.util.spec_from_file_location("wire_probe_kill", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def children():
    procs: list[subprocess.Popen] = []

    def spawn() -> subprocess.Popen:
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env={"PATH": os.environ.get("PATH", "")},  # a sleeper reads nothing else
        )
        procs.append(proc)
        return proc

    yield spawn
    for proc in procs:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def _case(tmp_path: Path, **extra) -> tuple[dict, Path]:
    # What ``_fill_session`` leaves: the run's ``obs`` directory, which the harness passes as
    # IVY_OBSERVABILITY_DIR to every case, and this run's session id; and, as ``_apply_scratch``
    # makes it, a scratch directory under the temp root, not under the run directory. Returns the
    # sessions directory.
    obs = tmp_path / "run" / "obs"
    scratch = tmp_path / "temp" / "ivy-wire-probe" / "run" / "scratch"
    spec = {"obs_dir": str(obs), "scratch_dir": str(scratch), "session_id": SID, "env": {}}
    spec.update(extra)
    return spec, obs / "sessions"


def _seed(folder: Path, name: str, pid: int) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(f"{pid}\n")
    return path


def _killed(proc: subprocess.Popen) -> bool:
    try:
        return proc.wait(timeout=5) == -signal.SIGKILL
    except subprocess.TimeoutExpired:
        return False


class TestTheTarget:
    def test_kill_mcp_sigkills_this_sessions_one_live_server(self, wp, tmp_path, children):
        spec, sessions = _case(tmp_path)
        server = children()
        _seed(sessions / SID, f"mcp-{HASH}-{SID}-{server.pid}.pid", server.pid)
        lines = wp._kill_server(spec, "mcp")
        assert _killed(server)
        assert lines[0] == f"KILL:mcp SIGKILLed PID {server.pid} (mcp-{HASH}-{SID}-{server.pid}.pid)"

    def test_kill_lsp_takes_an_lsp_file_whatever_session_its_tag_names(self, wp, tmp_path, children):
        # The 2026-10-03 leak run: the probe's LSP was tagged with the LAUNCHING session's id.
        spec, sessions = _case(tmp_path)
        server = children()
        _seed(sessions / SID, f"lsp-{HASH}-875c83e3-6997-40e8-b408-6188516a3c02-{server.pid}.pid", server.pid)
        wp._kill_server(spec, "lsp")
        assert _killed(server)

    def test_kill_lsp_finds_an_lsp_file_in_another_sessions_folder(self, wp, tmp_path, children):
        # An LSP that borrowed another session's id files its PID file under that id's folder;
        # inside the run's own sessions directory it is still this run's server.
        spec, sessions = _case(tmp_path)
        server = children()
        borrowed = "875c83e3-6997-40e8-b408-6188516a3c02"
        _seed(sessions / borrowed, f"lsp-{HASH}-{borrowed}-{server.pid}.pid", server.pid)
        lines = wp._kill_server(spec, "lsp")
        assert _killed(server)
        assert lines[0] == f"KILL:lsp SIGKILLed PID {server.pid} (lsp-{HASH}-{borrowed}-{server.pid}.pid)"

    def test_kill_mcp_is_anchored_on_this_runs_session(self, wp, tmp_path, children):
        spec, sessions = _case(tmp_path)
        peer = children()
        _seed(sessions / SID, f"mcp-{HASH}-a-peer-session-{peer.pid}.pid", peer.pid)
        with pytest.raises(ValueError, match="found 0"):
            wp._kill_server(spec, "mcp")
        assert peer.poll() is None

    def test_kill_mcp_never_reads_a_peer_sessions_folder(self, wp, tmp_path, children):
        # Even a file tagged with this session's id is not looked at outside its own folder.
        spec, sessions = _case(tmp_path)
        stray = children()
        _seed(sessions / "a-peer-session", f"mcp-{HASH}-{SID}-{stray.pid}.pid", stray.pid)
        with pytest.raises(ValueError, match="found 0"):
            wp._kill_server(spec, "mcp")
        assert stray.poll() is None

    def test_one_mode_never_takes_the_others_file(self, wp, tmp_path, children):
        spec, sessions = _case(tmp_path)
        mcp = children()
        _seed(sessions / SID, f"mcp-{HASH}-{SID}-{mcp.pid}.pid", mcp.pid)
        with pytest.raises(ValueError, match="found 0"):
            wp._kill_server(spec, "lsp")
        assert mcp.poll() is None

    def test_a_cases_own_observability_directory_inside_the_run_is_read(self, wp, tmp_path, children):
        spec, _ = _case(tmp_path)
        own = tmp_path / "run" / "other-obs"
        spec["env"]["IVY_OBSERVABILITY_DIR"] = str(own)
        server = children()
        _seed(own / "sessions" / SID, f"mcp-{HASH}-{SID}-{server.pid}.pid", server.pid)
        wp._kill_server(spec, "mcp")
        assert _killed(server)

    def test_an_observability_directory_in_the_runs_scratch_is_read(self, wp, tmp_path, children):
        # ``{scratch}/obs``, the containment several cases use: scratch is as private to the run
        # as the run directory, though it lives under the temp root.
        spec, _ = _case(tmp_path)
        own = Path(spec["scratch_dir"]) / "obs"
        spec["env"]["IVY_OBSERVABILITY_DIR"] = str(own)
        server = children()
        _seed(own / "sessions" / SID, f"mcp-{HASH}-{SID}-{server.pid}.pid", server.pid)
        wp._kill_server(spec, "mcp")
        assert _killed(server)


class TestTheRefusals:
    def test_zero_matches_is_refused(self, wp, tmp_path):
        spec, _ = _case(tmp_path)
        with pytest.raises(ValueError, match="exactly one live mcp server"):
            wp._kill_server(spec, "mcp")

    def test_several_live_matches_are_refused_and_none_is_signalled(self, wp, tmp_path, children):
        spec, sessions = _case(tmp_path)
        first, second = children(), children()
        _seed(sessions / "unknown", f"lsp-{HASH}-unknown-{first.pid}.pid", first.pid)
        _seed(sessions / SID, f"lsp-{HASH}-{SID}-{second.pid}.pid", second.pid)
        with pytest.raises(ValueError, match="found 2"):
            wp._kill_server(spec, "lsp")
        assert first.poll() is None and second.poll() is None

    @pytest.mark.parametrize("mode", ["mcp", "lsp"])
    def test_an_observability_directory_outside_the_run_is_refused(self, wp, tmp_path, children, mode):
        spec, _ = _case(tmp_path)
        live = tmp_path / "live-obs"
        server = children()
        _seed(live / "sessions" / SID, f"{mode}-{HASH}-{SID}-{server.pid}.pid", server.pid)
        spec["env"]["IVY_OBSERVABILITY_DIR"] = str(live)
        with pytest.raises(ValueError, match="outside the run directory"):
            wp._kill_server(spec, mode)
        assert server.poll() is None

    def test_a_path_that_climbs_out_of_the_run_is_refused(self, wp, tmp_path, children):
        # Judged on the resolved path, so ``<run>/obs/..`` is the run itself, and ``<run>/..`` is
        # neither the run nor its scratch.
        spec, _ = _case(tmp_path)
        server = children()
        _seed(tmp_path / "sessions" / SID, f"mcp-{HASH}-{SID}-{server.pid}.pid", server.pid)
        spec["env"]["IVY_OBSERVABILITY_DIR"] = str(tmp_path / "run" / "..")
        with pytest.raises(ValueError, match="outside the run directory"):
            wp._kill_server(spec, "mcp")
        assert server.poll() is None


class TestWhatIsNeverSignalled:
    def test_dead_files_are_skipped_and_named(self, wp, tmp_path, children):
        spec, sessions = _case(tmp_path)
        gone = children()
        gone.kill()
        gone.wait(timeout=5)
        _seed(sessions / SID, f"mcp-{HASH}-{SID}-{gone.pid}.pid", gone.pid)
        server = children()
        _seed(sessions / SID, f"mcp-{HASH}-{SID}-{server.pid}.pid", server.pid)
        lines = wp._kill_server(spec, "mcp")
        assert _killed(server)
        assert f"skipped dead: mcp-{HASH}-{SID}-{gone.pid}.pid" in lines

    def test_the_harness_and_the_live_pid_sleeper_are_spared(self, wp, tmp_path, children):
        harness, sleeper = children(), children()
        spec, sessions = _case(tmp_path, live_pid=sleeper.pid)
        _seed(sessions / SID, f"mcp-{HASH}-{SID}-{harness.pid}.pid", harness.pid)
        _seed(sessions / SID, f"mcp-{HASH}-{SID}-{sleeper.pid}.pid", sleeper.pid)
        with pytest.raises(ValueError, match="found 0"):
            wp._kill_server(spec, "mcp", harness_pid=harness.pid)
        assert harness.poll() is None and sleeper.poll() is None

    def test_a_spared_file_does_not_hide_the_real_server(self, wp, tmp_path, children):
        sleeper, server = children(), children()
        spec, sessions = _case(tmp_path, live_pid=sleeper.pid)
        _seed(sessions / SID, f"mcp-{HASH}-{SID}-{sleeper.pid}.pid", sleeper.pid)
        _seed(sessions / SID, f"mcp-{HASH}-{SID}-{server.pid}.pid", server.pid)
        lines = wp._kill_server(spec, "mcp")
        assert _killed(server)
        assert sleeper.poll() is None
        assert f"spared: mcp-{HASH}-{SID}-{sleeper.pid}.pid ({{live_pid}})" in lines


class TestTheCaseIsValidatedAtLoad:
    def _spec(self, messages, env):
        return {"env": env, "cwd": "{scratch}", "case_cwd": "{scratch}", "setup": {}, "expect": {},
                "messages": messages}

    def test_a_kill_line_with_an_observability_directory_outside_the_run_is_void(
        self, wp, tmp_path, monkeypatch
    ):
        # In neither the run directory nor its scratch.
        monkeypatch.setattr(wp.tempfile, "gettempdir", lambda: str(tmp_path / "temp"))
        elsewhere = str(tmp_path / "elsewhere")
        spec = self._spec(["hi", "KILL:mcp"], {"IVY_OBSERVABILITY_DIR": elsewhere})
        with pytest.raises(SystemExit, match="observability directory") as excinfo:
            wp._apply_scratch(spec, tmp_path / "run")
        assert str(excinfo.value).startswith("VOID")

    def test_a_kill_line_with_an_observability_directory_in_scratch_loads(
        self, wp, tmp_path, monkeypatch
    ):
        # Scratch lives under the temp root, not under the run directory, and is the run's all the same.
        monkeypatch.setattr(wp.tempfile, "gettempdir", lambda: str(tmp_path / "temp"))
        spec = self._spec(["hi", "KILL:mcp"], {"IVY_OBSERVABILITY_DIR": "{scratch}/obs"})
        wp._apply_scratch(spec, tmp_path / "run")
        obs = Path(spec["env"]["IVY_OBSERVABILITY_DIR"])
        assert obs == Path(spec["scratch_dir"]) / "obs"
        assert not obs.resolve().is_relative_to((tmp_path / "run").resolve())

    def test_an_unknown_mode_is_void(self, wp, tmp_path, monkeypatch):
        monkeypatch.setattr(wp.tempfile, "gettempdir", lambda: str(tmp_path))
        with pytest.raises(SystemExit, match="KILL:sidecar"):
            wp._apply_scratch(self._spec(["hi", "KILL:sidecar"], {}), tmp_path / "run")

    def test_a_kill_line_with_the_harness_observability_directory_loads(self, wp, tmp_path, monkeypatch):
        monkeypatch.setattr(wp.tempfile, "gettempdir", lambda: str(tmp_path))
        spec = self._spec(["hi", "KILL:lsp"], {})
        wp._apply_scratch(spec, tmp_path / "run")
        assert spec["messages"] == ["hi", "KILL:lsp"]

    def test_a_kill_line_with_its_own_observability_directory_in_the_run_loads(
        self, wp, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(wp.tempfile, "gettempdir", lambda: str(tmp_path / "temp"))
        spec = self._spec(["hi", "KILL:mcp"], {"IVY_OBSERVABILITY_DIR": "{obs}/../own-obs"})
        wp._apply_scratch(spec, tmp_path / "run")
        assert Path(spec["env"]["IVY_OBSERVABILITY_DIR"]).resolve() == (tmp_path / "run" / "own-obs").resolve()


class TestMcpPretooluseAfterMcpDeathCase:
    """``mcp-pretooluse-after-mcp-death``: the first case to use ``KILL:mcp`` on the wire.

    Statusline Repair ticket 44. The case is kept in the tree (its plan-time ruling C2), so its
    shape is pinned here: a measurement whose containment, whose zombie guard and whose two
    post-kill calls are each load-bearing, and none of which a reader of the JSON would restore
    if it were quietly dropped.
    """

    CASE = "mcp-pretooluse-after-mcp-death"

    @pytest.fixture
    def case(self, wp):
        return wp.load_case(self.CASE)

    def test_the_case_is_loadable_and_kills_the_mcp_server(self, case):
        assert "KILL:mcp" in case["messages"]

    def test_containment_redirects_both_machine_shared_directories_into_scratch(self, case):
        env = case["env"]
        assert env["IVY_LSP_RUNTIME_DIR"] == "{scratch}/run"
        assert env["PANTHER_IVY_STATUSLINE_CACHE_ROOT"] == "{scratch}/statusline-cache"
        # The PID files sit in the run's own Session folders: the case leaves
        # IVY_OBSERVABILITY_DIR to the harness, which is the one directory KILL:mcp reads.
        assert "IVY_LSP_PID_DIR" not in env
        assert "IVY_OBSERVABILITY_DIR" not in env
        # A scratch cwd keeps the Workspace root in scratch, so the session's own servers
        # are this run's and no live root resolves.
        assert case["cwd"] == "{scratch}"

    def test_the_workspace_root_is_left_to_the_harness_default(self, case):
        # Ticket 40, R2: the default is {scratch}, so the launcher stops at
        # start-ivy-server.sh:39 and never walks into a temp root. A case that set ""
        # made the launcher adopt one, and mcp-health-deny's ivy-tools never connected.
        assert "IVY_WORKSPACE_ROOT" not in case["env"]

    def test_a_sleep_follows_the_kill_so_the_corpse_is_reaped(self, case):
        # ``ps -p`` exits 0 for a zombie (lib/hook_utils/session.py:353-367), so without
        # this pause Tier 1 reads the SIGKILLed server as alive and call 2 takes
        # healthy() -- the measurement's own zombie reading.
        messages = case["messages"]
        kill = messages.index("KILL:mcp")
        assert any(m.startswith("SLEEP:") for m in messages[kill + 1:])

    def test_two_call_turns_follow_the_kill(self, case):
        # The primary evidence is a COUNT of post-kill PreToolUse rows (two), because
        # expect.obs returns on the first match and supports no `min`.
        messages = case["messages"]
        kill = messages.index("KILL:mcp")
        after = [m for m in messages[kill + 1:] if "ivy_workspace tool once" in m]
        assert len(after) == 2
        # The pruned-tool outcome needs a word of its own, or the model improvises.
        assert all("UNAVAILABLE" in m for m in after)

    def test_a_workspace_root_is_seeded_so_the_status_is_recorded(self, case):
        # Since ticket 18 a root with no protocol-testing/ at or above it is no Workspace
        # root and NOTHING is written: run 1 ended every health line with `mcp status not
        # recorded (no workspace root)` and measured no bar state at all.
        assert "protocol-testing/.keep" in case["setup"]["scratch_files"]

    def test_the_last_turn_prints_the_session_file(self, case):
        # SessionEnd's cleanup/ivy-lsp.py removes this session's own sessions/<sid>/
        # directory, so the recorded mcp status cannot be read after the run and a files
        # check would find nothing -- the route cache-shared-sections also takes.
        last = case["messages"][-1]
        assert "session.json" in last
        assert "{sid}" in last
        assert "Bash" in case["allowed_tools"]

    def test_the_token_is_the_tier_one_dead_hint_and_nothing_else(self, case):
        assert case["tokens"] == ["MCP liveness check failed. If this persists"]
        assert case["expect"]["delivery"] == "parent"
        assert case["expect"]["hook"] == "mcp/health.py"

    def test_the_unlinked_pid_file_is_asserted_absent(self, case):
        # Only Tier 1's unlink empties this session's folder of mcp PID files; a relaunch or
        # a zombie leaves a file there, which is how those two readings are told apart.
        assert {"path": "{obs}/sessions/{sid}/mcp-*.pid", "absent": True} in case["expect"]["files"]

    def test_the_users_line_names_the_dead_process(self, case):
        # Statusline Repair ticket 60 (ruling P3, given after the landing): the hint reaches
        # the model, but the summary is a systemMessage, so what the USER was told is read in
        # debug.txt. Strike 1 exactly: the next call finds the relaunched server and resets
        # the breaker.
        assert {
            "path": "{run}/debug.txt",
            "contains": (
                "[ivy-health] liveness check FAILED: this session's MCP server process is "
                "dead (pid-check-failed; strike 1 of 3); recorded mcp status to "
            ),
        } in case["expect"]["files"]

    def test_the_users_line_records_the_heal_of_the_relaunch(self, case):
        # Statusline Repair ticket 62 (plan-time ruling P3): Claude Code relaunches the server
        # for the call that found it dead, and PostToolUse mcp/activity.py records `up` on that
        # same call, because the new PID file is newer than the `down` health.py wrote. The
        # clause rides the [ivy-activity] line, a systemMessage, so it is read in debug.txt.
        # Until 62 that line ended at SESSION_ACTIVITY and the session file read `down` until
        # the third call.
        assert {
            "path": "{run}/debug.txt",
            "contains": (
                "to side-state slot SESSION_ACTIVITY; recorded mcp up (a server newer than "
                "the recorded down is alive) to "
            ),
        } in case["expect"]["files"]

    def test_no_fake_ps_is_armed(self, case):
        # Unlike mcp-health-deny, this case needs the REAL ps to report a dead process.
        assert "arm" not in case
        assert "PATH" not in case["env"]

    def test_the_case_loads_through_the_kill_pre_check(self, wp, case, tmp_path, monkeypatch):
        monkeypatch.setattr(wp.tempfile, "gettempdir", lambda: str(tmp_path))
        # The CLI keeps a case's own ``cwd`` aside as ``case_cwd`` and puts the launch
        # directory in ``cwd`` (wire-probe.py:1388-1389); ``_apply_scratch`` applies it once
        # the scratch directory exists. Mirrored here, or the pre-check sees the launch cwd.
        case["case_cwd"] = case.pop("cwd")
        case["cwd"] = str(tmp_path)
        out = tmp_path / "run"
        wp._apply_scratch(case, out)
        scratch = Path(case["scratch_dir"])
        # The session's hooks and servers write the run's own observability directory, the one
        # the pre-check and the kill accept.
        assert wp._session_env(case, out)["IVY_OBSERVABILITY_DIR"] == str(out / "obs")
        # The session really enters scratch.
        assert Path(case["cwd"]).is_relative_to(scratch)


class TestTheFailedRelaunchCase:
    """``mcp-relaunch-fails-at-start``: a killed server whose relaunch fails at engine start.

    The case breaks the relaunch through the launcher's dev-mode prepend. An ``ARM`` after the
    first call writes ``ivy/.keep`` and a ``sitecustomize.py`` into scratch, the Workspace root,
    so every Python the launcher starts after the prepend imports the poison, and the poison
    exits only in the engine. Each piece pinned here is load-bearing for that, and a reader of
    the JSON would not restore one if it were quietly dropped: the poison's guard, the arm's
    place after the first call, the calls and snapshots after the kill, and the measured lines.
    """

    CASE = "mcp-relaunch-fails-at-start"
    LAUNCHER = SCRIPT.parent.parent / "start-ivy-server.sh"
    POISON_LINE = "wire probe: this engine start is made to fail at interpreter start"

    @pytest.fixture
    def case(self, wp):
        return wp.load_case(self.CASE)

    @pytest.fixture
    def poison(self, case, tmp_path):
        # The armed file alone on a search-path entry, as the launcher's prepend puts it.
        root = tmp_path / "root"
        root.mkdir()
        (root / "sitecustomize.py").write_text(case["arm"]["files"]["sitecustomize.py"])
        return root

    @staticmethod
    def _python(root: Path, *argv: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, *argv],
            env={"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(root)},
            capture_output=True,
            text=True,
            timeout=30,
        )

    @staticmethod
    def _program(tmp_path: Path, name: str) -> str:
        path = tmp_path / "bin" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text('print("reached")\n')
        return str(path)

    def test_the_arm_follows_the_first_call_and_precedes_the_kill(self, case):
        # The first server starts before the poison exists and answers call 1, so only a
        # relaunch meets it; KILL:mcp then needs that first server alive.
        messages = case["messages"]
        assert "ivy_workspace tool once" in messages[0]
        assert messages.index("ARM") == 1
        assert messages.index("ARM") < messages.index("KILL:mcp")

    def test_the_arm_writes_the_dev_mode_trigger_and_the_poison(self, case):
        # ``ivy/`` at the Workspace root is what makes the launcher prepend that root to
        # PYTHONPATH; without it the poison never reaches the engine's search path.
        assert set(case["arm"]["files"]) == {"ivy/.keep", "sitecustomize.py"}

    def test_the_launcher_prepends_the_root_before_it_execs_the_engine(self):
        text = self.LAUNCHER.read_text()
        prepend = text.index("\nprepend_panther_ivy_to_pythonpath\n")
        engine = text.index('exec "$_IVY_LSP_VENV_BIN" --mcp')
        assert prepend < engine
        # The prepend fires on the Workspace root's ivy/ directory, which the arm writes.
        common = (self.LAUNCHER.parent / "workspace-common.sh").read_text()
        helper = common[common.index("prepend_panther_ivy_to_pythonpath() {") :]
        assert '[ -d "$panther_ivy_dir/ivy" ]' in helper[: helper.index("\n}\n")]

    def test_the_poison_ends_the_engine_at_interpreter_start(self, poison, tmp_path):
        engine = self._program(tmp_path, "ivy_lsp")
        for argv in ([engine, "--mcp", "--workspace", "/nowhere"], [engine]):
            done = self._python(poison, *argv)
            assert done.returncode == 3
            assert self.POISON_LINE in done.stderr
            assert "reached" not in done.stdout

    def test_the_poison_ends_any_program_started_in_mcp_mode(self, poison, tmp_path):
        # A uvx tier runs the engine under another program name; ``--mcp`` alone decides.
        done = self._python(poison, self._program(tmp_path, "server.py"), "--mcp")
        assert done.returncode == 3

    def test_the_poison_spares_the_launchers_own_python(self, poison, tmp_path):
        # After the prepend the launcher still runs ``python3 -c`` helpers and the
        # engine-snapshot export with this argv; were either to exit, the launcher would
        # take a path this case does not measure before it ever reached the exec.
        inline = self._python(poison, "-c", "print('reached')")
        export = self._python(
            poison,
            self._program(tmp_path, "session-snapshot.py"),
            *("--kind", "engine", "--repo", "/nowhere", "--server-pid", "1"),
            *("--server-mode", "pinned", "--session-id", SID),
        )
        for done in (inline, export):
            assert done.returncode == 0
            assert "reached" in done.stdout

    def test_containment_keeps_the_run_in_scratch(self, case):
        env = case["env"]
        # PID files sit in the run's own Session folders, under the harness's observability
        # directory, which the case leaves alone.
        assert "IVY_LSP_PID_DIR" not in env
        assert "IVY_OBSERVABILITY_DIR" not in env
        assert env["IVY_LSP_RUNTIME_DIR"] == "{scratch}/run"
        assert env["PANTHER_IVY_STATUSLINE_CACHE_ROOT"] == "{scratch}/statusline-cache"
        # The scratch cwd with protocol-testing/ seeded makes scratch the Workspace root:
        # where the launcher looks for ivy/, what it prepends, and where the arm writes.
        assert case["cwd"] == "{scratch}"
        assert "protocol-testing/.keep" in case["setup"]["scratch_files"]
        assert "IVY_WORKSPACE_ROOT" not in env
        # The real ps reports the dead processes; no fake one is put first on PATH.
        assert "PATH" not in env

    def test_a_sleep_follows_the_kill_so_the_corpse_is_reaped(self, case):
        # ``ps -p`` exits 0 for a zombie, so Tier 1 would read the killed server as alive.
        messages = case["messages"]
        assert messages[messages.index("KILL:mcp") + 1].startswith("SLEEP:")

    def test_three_calls_follow_the_kill_with_a_snapshot_after_each(self, case):
        # The breaker denies the run's third call and the fourth finds no PID file, so a
        # case cut short reaches neither; each moment's bar is read from the snapshot after it.
        messages = case["messages"]
        after = messages[messages.index("KILL:mcp") + 1:]
        calls = [i for i, m in enumerate(after) if "ivy_workspace tool once" in m]
        snaps = [i for i, m in enumerate(after) if "tools/snap.py" in m]
        assert len(calls) == 3
        assert len(snaps) == 4
        assert snaps[0] < calls[0]
        assert [i + 1 for i in calls] == snaps[1:]
        # The pruned-tool outcome needs a word of its own, or the model improvises.
        assert all("UNAVAILABLE" in after[i] for i in calls)

    def test_the_snapshot_runs_a_seeded_script_outside_the_scratch_root(self, case):
        # Under tools/, never beside the armed file at the scratch root, and run as python3,
        # which the operator's allow rules cover.
        assert "tools/snap.py" in case["setup"]["scratch_files"]
        snaps = [m for m in case["messages"] if "tools/snap.py" in m]
        assert all("python3 {scratch}/tools/snap.py" in m and "{sid}" in m for m in snaps)
        assert "Bash" in case["allowed_tools"].split(",")

    def test_the_snapshot_reads_each_redirected_directory(self, case):
        script = case["setup"]["scratch_files"]["tools/snap.py"]
        redirects = ("PANTHER_IVY_STATUSLINE_CACHE_ROOT", "IVY_OBSERVABILITY_DIR")
        for name in redirects:
            assert name in script
        assert "IVY_LSP_PID_DIR" not in script
        # The PID files are listed from this session's own Session folder.
        assert '"sessions", sid' in script
        assert "mcp-health-state.json" in script
        assert "os.kill(pid, 0)" in script

    def test_the_token_is_the_tier_one_dead_hint(self, case):
        assert case["tokens"] == ["MCP liveness check failed. If this persists"]
        assert case["expect"]["hook"] == "mcp/health.py"
        assert case["expect"]["delivery"] == "parent"

    def test_the_measured_health_lines_are_asserted(self, case):
        # Strike 1 on the killed server's file; the deny on the failed relaunch's file, the
        # second strike having come from the failed call itself; then no file at all, so the
        # fourth call keeps the recorded down and resets the breaker. Each is a systemMessage,
        # so what the user was told is read in debug.txt.
        dead = "[ivy-health] liveness check FAILED: this session's MCP server process is dead "
        files = case["expect"]["files"]
        for clause in ("strike 1 of 3", "3 consecutive failures, call denied"):
            line = f"{dead}(pid-check-failed; {clause}); recorded mcp status to "
            assert {"path": "{run}/debug.txt", "contains": line} in files
        kept = (
            "[ivy-health] liveness unknown (no PID file or port file of this session's server); "
            "mcp left down (no evidence of life since it was recorded)"
        )
        assert {"path": "{run}/debug.txt", "contains": kept} in files

    def test_the_relaunch_is_witnessed_by_the_poisons_own_line(self, case):
        # The line the armed file writes is the line asserted in an MCP log; without it a
        # relaunch that failed for any other reason would pass.
        assert self.POISON_LINE in case["arm"]["files"]["sitecustomize.py"]
        witness = {"path": "{obs}/sessions/*/ivy-mcp-*.log", "contains": self.POISON_LINE}
        assert witness in case["expect"]["files"]

    def test_the_case_loads_through_the_kill_pre_check(self, wp, case, tmp_path, monkeypatch):
        monkeypatch.setattr(wp.tempfile, "gettempdir", lambda: str(tmp_path))
        case["case_cwd"] = case.pop("cwd")
        case["cwd"] = str(tmp_path)
        out = tmp_path / "run"
        wp._apply_scratch(case, out)
        scratch = Path(case["scratch_dir"])
        assert wp._session_env(case, out)["IVY_OBSERVABILITY_DIR"] == str(out / "obs")
        assert Path(case["cwd"]).is_relative_to(scratch)
