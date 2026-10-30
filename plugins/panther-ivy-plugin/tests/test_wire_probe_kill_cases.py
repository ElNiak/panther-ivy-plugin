"""The shipped cases that kill this session's MCP server between turns keep their measured shape.

``mcp-pretooluse-after-mcp-death``, ``mcp-relaunch-fails-at-start`` and
``mcp-health-deny-after-failed-relaunch`` put a ``KILL:mcp`` line between turns. Each piece of their
JSON pinned here is load-bearing for what they measure -- the containment, the zombie guard, the
calls and snapshots after the kill, the poison that fails the relaunch, the measured lines -- and a
reader of the JSON would not restore one if it were quietly dropped. The staged checks go through
``wire_probe.load`` and ``wire_probe.stage``; the poison runs under a real Python.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
PROBE = PLUGIN_ROOT / "scripts" / "probe"
CASES = PROBE / "cases"
if str(PROBE) not in sys.path:
    sys.path.insert(0, str(PROBE))

from wire_probe import Roots, StagedCase, load, stage  # noqa: E402

SID = "f69c45a5-2ba0-4deb-a162-e778c512fab2"


def _case(name: str) -> dict:
    return json.loads((CASES / f"{name}.json").read_text())


def _staged(name: str, tmp_path: Path) -> StagedCase:
    """The shipped case as the command line stages it, with the run under ``tmp_path``."""
    live = tmp_path / "live"
    live.mkdir(exist_ok=True)
    roots = Roots(plugin=PLUGIN_ROOT, cwd=live, launch=tmp_path, temp=tmp_path / "temp")
    return stage(load(CASES / f"{name}.json", roots=roots), tmp_path / "run", roots=roots)


class TestMcpPretooluseAfterMcpDeathCase:
    """``mcp-pretooluse-after-mcp-death``: the first case to use ``KILL:mcp`` on the wire.

    Statusline Repair ticket 44. The case is kept in the tree (its plan-time ruling C2), so its
    shape is pinned here: a measurement whose containment, whose zombie guard and whose two
    post-kill calls are each load-bearing, and none of which a reader of the JSON would restore
    if it were quietly dropped.
    """

    CASE = "mcp-pretooluse-after-mcp-death"

    @pytest.fixture
    def case(self):
        return _case(self.CASE)

    def test_containment_redirects_both_machine_shared_directories_into_scratch(self, case, tmp_path):
        # Both come from the harness's defaults, so they are read from the staged case.
        staged = _staged(self.CASE, tmp_path)
        scratch = staged.scratch
        assert staged.env["IVY_LSP_RUNTIME_DIR"] == f"{scratch}/run"
        assert scratch / "run" in staged.run_dirs
        assert staged.env["PANTHER_IVY_STATUSLINE_CACHE_ROOT"] == f"{scratch}/statusline-cache"
        # The PID files sit in the run's own Session folders: the case leaves
        # IVY_OBSERVABILITY_DIR to the harness, which is the one directory KILL:mcp reads.
        env = case.get("env") or {}
        assert "IVY_LSP_PID_DIR" not in env
        assert "IVY_OBSERVABILITY_DIR" not in env
        # A scratch cwd keeps the Workspace root in scratch, so the session's own servers
        # are this run's and no live root resolves.
        assert case["cwd"] == "{scratch}"

    def test_the_workspace_root_is_left_to_the_harness_default(self, case):
        # Ticket 40, R2: the default is {scratch}, so the launcher stops at
        # start-ivy-server.sh:39 and never walks into a temp root. A case that set ""
        # made the launcher adopt one, and mcp-health-deny's ivy-tools never connected.
        assert "IVY_WORKSPACE_ROOT" not in (case.get("env") or {})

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
        # The session file is statusline-session.json at the top of this session's Session
        # folder, which the harness redirects into the run's {obs}; the turn prints it into
        # the stream as it stands after the last call. The statusline cache holds only the
        # workspace's shared sections, so a path under it prints nothing.
        last = case["messages"][-1]
        assert "cat {obs}/sessions/{sid}/statusline-session.json" in last
        assert "statusline-cache" not in last
        assert "Bash" in case["allowed_tools"]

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
                "dead (died; strike 1 of 3); recorded mcp status to "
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
        # Unlike mcp-health-refused-port-no-strike, this case needs the REAL ps to report a
        # dead process.
        assert "arm" not in case
        assert "PATH" not in (case.get("env") or {})

    def test_the_case_loads_through_the_kill_pre_check(self, tmp_path):
        # Staging refuses a KILL line whose observability directory is not the run's. The case
        # leaves that directory to the harness, which gives the session the run's own, the one
        # the pre-check and the kill accept.
        staged = _staged(self.CASE, tmp_path)
        assert "IVY_OBSERVABILITY_DIR" not in staged.env
        # The session really enters scratch.
        assert Path(staged.cwd).is_relative_to(staged.scratch)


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
    LAUNCHER = PLUGIN_ROOT / "scripts" / "start-ivy-server.sh"
    POISON_LINE = "wire probe: this engine start is made to fail at interpreter start"

    @pytest.fixture
    def case(self):
        return _case(self.CASE)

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

    def test_containment_keeps_the_run_in_scratch(self, case, tmp_path):
        env = case.get("env") or {}
        # PID files sit in the run's own Session folders, under the harness's observability
        # directory, which the case leaves alone.
        assert "IVY_LSP_PID_DIR" not in env
        assert "IVY_OBSERVABILITY_DIR" not in env
        # The runtime directory and the statusline cache are the harness's defaults, read
        # from the staged case.
        staged = _staged(self.CASE, tmp_path)
        scratch = staged.scratch
        assert staged.env["IVY_LSP_RUNTIME_DIR"] == f"{scratch}/run"
        assert scratch / "run" in staged.run_dirs
        assert staged.env["PANTHER_IVY_STATUSLINE_CACHE_ROOT"] == f"{scratch}/statusline-cache"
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
        assert "IVY_OBSERVABILITY_DIR" in script
        assert "IVY_LSP_PID_DIR" not in script
        # The PID files are listed from this session's own Session folder.
        assert '"sessions", sid' in script
        # The statusline session file is read from the same folder; the statusline cache
        # holds only the workspace's shared sections.
        assert 'os.path.join(pid_dir, "statusline-session.json")' in script
        assert "PANTHER_IVY_STATUSLINE_CACHE_ROOT" not in script
        assert "mcp-health-state.json" in script
        assert "os.kill(pid, 0)" in script

    def test_the_measured_health_lines_are_asserted(self, case):
        # Strike 1 on the killed server's file; the deny on the failed relaunch's file, the
        # second strike having come from the failed call itself; then no file at all, so the
        # fourth call keeps the recorded down and resets the breaker. Each is a systemMessage,
        # so what the user was told is read in debug.txt.
        dead = "[ivy-health] liveness check FAILED: this session's MCP server process is dead "
        files = case["expect"]["files"]
        for clause in ("strike 1 of 3", "3 consecutive failures, call denied"):
            line = f"{dead}(died; {clause}); recorded mcp status to "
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

    def test_the_case_loads_through_the_kill_pre_check(self, tmp_path):
        staged = _staged(self.CASE, tmp_path)
        assert "IVY_OBSERVABILITY_DIR" not in staged.env
        assert Path(staged.cwd).is_relative_to(staged.scratch)


class TestTheDenyAfterAFailedRelaunchCase:
    """The deny after a failed relaunch: first on a dead server, then over a refused port.

    ``mcp-health-deny-after-failed-relaunch`` kills both servers of the session once its LSP's
    sidecar has written the port file, with the relaunch poisoned as in
    ``mcp-relaunch-fails-at-start``. Call 3 is denied on three strikes, and call 4, finding no PID
    file, meets the fresh refused port with the count at 3 and is denied with no strike taken.
    Pinned here: the order that keeps call 4 inside the port file's 120 s window, the shared
    poison, the containment and the measured lines.
    """

    CASE = "mcp-health-deny-after-failed-relaunch"
    REASON = "consecutive failures). Ask the user to run /mcp"

    @pytest.fixture
    def case(self):
        return _case(self.CASE)

    @staticmethod
    def _write(messages: list[str]) -> int:
        return next(i for i, m in enumerate(messages) if "Write tool exactly once" in m)

    def test_the_first_call_precedes_the_write_and_the_arm(self, case):
        # The first server answers call 1 before the poison exists, and the window the later
        # calls must land in opens only with the Write that starts the LSP.
        messages = case["messages"]
        assert "ivy_workspace tool once" in messages[0]
        write = self._write(messages)
        assert 0 < write < messages.index("ARM") < messages.index("KILL:lsp")
        assert messages.index("KILL:lsp") < messages.index("KILL:mcp")

    def test_the_wait_for_the_port_file_is_short(self, case):
        # Everything from the port file's write to call 4 spends its 120 s window.
        messages = case["messages"]
        wait = messages[self._write(messages) + 1]
        assert wait.startswith("SLEEP:") and int(wait.split(":")[1]) <= 10

    def test_a_sleep_follows_the_kill_so_the_corpse_is_reaped(self, case):
        # ``ps -p`` exits 0 for a zombie, so Tier 1 would read the killed server as alive.
        messages = case["messages"]
        assert messages[messages.index("KILL:mcp") + 1].startswith("SLEEP:")

    def test_three_calls_follow_the_kill_then_one_snapshot(self, case):
        messages = case["messages"]
        after = messages[messages.index("KILL:mcp") + 2:]
        assert len(after) == 4
        assert all("ivy_workspace tool once" in m and "UNAVAILABLE" in m for m in after[:3])
        assert "python3 {scratch}/tools/snap.py" in after[3] and "{sid}" in after[3]
        assert "Bash" in case["allowed_tools"].split(",")

    def test_the_poison_is_the_failed_relaunch_cases(self, case):
        assert case["arm"] == _case("mcp-relaunch-fails-at-start")["arm"]

    def test_the_snapshot_prints_the_port_files_with_their_age(self, case):
        # A call 4 that reads `liveness unknown` is told apart by the port file's age.
        script = case["setup"]["scratch_files"]["tools/snap.py"]
        assert "IVY_LSP_RUNTIME_DIR" in script
        assert '"ivy-mcp-*.port"' in script
        assert "getmtime" in script

    def test_the_snapshot_reads_the_session_file_from_the_session_folder(self, case):
        # Beside this session's PID files; the statusline cache holds only the workspace's
        # shared sections, so a glob under it prints `session-file none` on every run.
        script = case["setup"]["scratch_files"]["tools/snap.py"]
        assert 'os.path.join(pid_dir, "statusline-session.json")' in script
        assert "PANTHER_IVY_STATUSLINE_CACHE_ROOT" not in script

    def test_containment_keeps_the_run_in_scratch(self, case, tmp_path):
        env = case.get("env") or {}
        assert "IVY_OBSERVABILITY_DIR" not in env
        assert "IVY_WORKSPACE_ROOT" not in env
        # The real ps reports the dead processes; no fake one is put first on PATH.
        assert "PATH" not in env
        assert case["cwd"] == "{scratch}"
        assert "protocol-testing/.keep" in case["setup"]["scratch_files"]
        staged = _staged(self.CASE, tmp_path)
        assert staged.env["IVY_LSP_RUNTIME_DIR"] == f"{staged.scratch}/run"
        assert Path(staged.cwd).is_relative_to(staged.scratch)

    def test_both_denies_are_counted(self, case):
        expect = case["expect"]
        assert expect["delivery"] == "none"
        assert case["tokens"] == [self.REASON]
        assert expect["deny"] == [{"tool": "ivy_workspace", "reason": self.REASON, "min": 2}]

    def test_the_measured_health_lines_are_asserted(self, case):
        # Each is a systemMessage, so what the user was told is read in debug.txt.
        dead = "[ivy-health] liveness check FAILED: this session's MCP server process is dead "
        refused = (
            "[ivy-health] liveness check FAILED: this workspace's MCP sidecar port refuses "
            "connections "
        )
        files = case["expect"]["files"]
        for clause in ("strike 1 of 3", "3 consecutive failures, call denied"):
            line = f"{dead}(died; {clause}); recorded mcp status to "
            assert {"path": "{run}/debug.txt", "contains": line} in files
        ceiling = (
            f"{refused}(tcp-unreachable; no strike for a refused port, 3 consecutive failures "
            "recorded, call denied); recorded mcp status to "
        )
        assert {"path": "{run}/debug.txt", "contains": ceiling} in files
