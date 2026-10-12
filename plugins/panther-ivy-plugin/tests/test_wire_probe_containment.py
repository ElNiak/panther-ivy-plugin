"""The wire-probe harness must redirect the TARGET of a sweep, not only its evidence.

Hook-review ticket 26 (2026-09-21). Two probe cases set ``IVY_LSP_PID_DIR`` to the per-run
scratch directory so they would not touch the machine-shared ``/tmp/ivy-lsp-pids`` -- and ran
with ``cwd`` in the live worktree. ``cleanup/stale-pids.py``'s SessionStart orphan sweep then read
an EMPTY PID directory (nothing tracked) while ``resolve_workspace_root()`` resolved the LIVE root
(every server's ``--workspace`` matched), so it ended every MCP server on the machine: three on
2026-09-11 (``compact-sweep-scope-20260911-133144``), five on 2026-09-18
(``health-liveness-unknown-20260918-121814``, at 12:18:16 CEST -- not 12:11, the servers' last
log lines; a ``[SIGTERM]`` log line is unstamped). No unit test, no live probe; only the run's own
``stream.jsonl`` recorded it.

PID files no longer have a directory of their own: each lives in its session's Session folder,
under ``IVY_OBSERVABILITY_DIR``, which the harness redirects into the run for every case, and the
sweep's tracked set also reads the root's own Session folders, so a live-cwd case sees the live
servers as tracked. The harness rule these tests pin: a case that still sets ``IVY_LSP_PID_DIR``
would redirect nothing, so it is refused, whatever its cwd, before any ``claude -p`` is launched;
and no shipped case sets it or seeds a PID file outside ``{obs}/sessions/``.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "scripts" / "probe" / "wire-probe.py"
CASES = PLUGIN_ROOT / "scripts" / "probe" / "cases"


def _load():
    spec = importlib.util.spec_from_file_location("wire_probe", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _spec(cwd: Path, env: dict, case_cwd: str | None = None) -> dict:
    return {"env": dict(env), "cwd": str(cwd), "case_cwd": case_cwd, "setup": {}, "expect": {}}


@pytest.fixture
def wp(tmp_path, monkeypatch):
    mod = _load()
    # The scratch directory lives under the system temp root; keep the test's under tmp_path.
    monkeypatch.setattr(mod.tempfile, "gettempdir", lambda: str(tmp_path))
    return mod


class TestTheRetiredPidDirIsVoid:
    @pytest.mark.parametrize("case_cwd", [None, "{scratch}"], ids=["live-cwd", "scratch-cwd"])
    def test_a_case_setting_it_is_refused_whatever_its_cwd(self, wp, tmp_path, case_cwd):
        live = tmp_path / "live-worktree"
        live.mkdir()
        spec = _spec(live, {"IVY_LSP_PID_DIR": "{scratch}"}, case_cwd=case_cwd)
        with pytest.raises(SystemExit) as excinfo:
            wp._apply_scratch(spec, tmp_path / "run-1")
        message = str(excinfo.value)
        assert message.startswith("VOID")
        assert "IVY_LSP_PID_DIR" in message
        assert "{obs}/sessions/{sid}/" in message  # tells the author the fix, not only the fault

    def test_an_empty_value_is_refused_too(self, wp, tmp_path):
        # The key, not its value, is what the harness refuses: no reader is left to honour either.
        spec = _spec(tmp_path, {"IVY_LSP_PID_DIR": ""}, case_cwd="{scratch}")
        with pytest.raises(SystemExit, match="IVY_LSP_PID_DIR"):
            wp._apply_scratch(spec, tmp_path / "run-18")


class TestAScratchCwdHidesTheLiveRoot:
    def test_a_declared_scratch_cwd_moves_the_run_into_scratch(self, wp, tmp_path):
        live = tmp_path / "live-worktree"
        live.mkdir()
        spec = _spec(live, {"PROBE_ROOT": "{scratch}"}, case_cwd="{scratch}")
        wp._apply_scratch(spec, tmp_path / "run-2")
        scratch = Path(spec["scratch_dir"]).resolve()
        assert Path(spec["cwd"]).resolve() == scratch
        assert Path(spec["cwd"]).is_dir()
        assert spec["env"]["PROBE_ROOT"] == str(scratch)

    # Hook-review ticket 13. A scratch cwd hides the live root only if the environment does not
    # name it: a probe launched from a plugin session's Bash tool inherits IVY_WORKSPACE_ROOT (the
    # live panther_ivy root, measured 2026-09-21), and resolve_workspace_root() takes the variable
    # before it walks -- so ticket 26's orphan sweep resolved the live root from scratch anyway.

    # Statusline Repair ticket 40, item 1 (31's ruling R2). The root used to be blanked, and a blank
    # root sent the launcher into its own walk (``start-ivy-server.sh:39``), which adopted a temp
    # root as a standalone workspace through other sessions' residue. Scratch is the root now, and
    # Statusline Repair ticket 41 deleted the walk.

    def test_an_inherited_workspace_root_becomes_scratch_for_a_scratch_cwd_case(
        self, wp, tmp_path, monkeypatch
    ):
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", "/live/panther_ivy")
        live = tmp_path / "live-worktree"
        live.mkdir()
        spec = _spec(live, {}, case_cwd="{scratch}")
        wp._apply_scratch(spec, tmp_path / "run-4")
        env = wp._session_env(spec, tmp_path / "run-4")
        assert env["IVY_WORKSPACE_ROOT"] == spec["scratch_dir"]

    def test_a_scratch_cwd_case_without_an_inherited_root_gets_scratch(self, wp, tmp_path, monkeypatch):
        monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
        spec = _spec(tmp_path, {}, case_cwd="{scratch}")
        wp._apply_scratch(spec, tmp_path / "run-12")
        assert wp._session_env(spec, tmp_path / "run-12")["IVY_WORKSPACE_ROOT"] == spec["scratch_dir"]

    def test_an_explicit_blank_root_in_the_case_still_wins(self, wp, tmp_path, monkeypatch):
        # No shipped case sets a blank root since tickets 42 and 43; the path stays for a case that needs it.
        monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
        spec = _spec(tmp_path, {"IVY_WORKSPACE_ROOT": ""}, case_cwd="{scratch}")
        wp._apply_scratch(spec, tmp_path / "run-13")
        assert wp._session_env(spec, tmp_path / "run-13")["IVY_WORKSPACE_ROOT"] == ""

    def test_an_explicit_workspace_root_in_the_case_wins(self, wp, tmp_path, monkeypatch):
        # workflow-ended-expired points the root at scratch on purpose.
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", "/live/panther_ivy")
        live = tmp_path / "live-worktree"
        live.mkdir()
        spec = _spec(live, {"IVY_WORKSPACE_ROOT": "{scratch}"}, case_cwd="{scratch}")
        wp._apply_scratch(spec, tmp_path / "run-5")
        env = wp._session_env(spec, tmp_path / "run-5")
        assert env["IVY_WORKSPACE_ROOT"] == spec["scratch_dir"]

    def test_a_live_cwd_case_keeps_the_inherited_workspace_root(self, wp, tmp_path, monkeypatch):
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", "/live/panther_ivy")
        live = tmp_path / "live-worktree"
        live.mkdir()
        spec = _spec(live, {"IVY_OBSERVABILITY_DIR": "{scratch}/obs"})
        wp._apply_scratch(spec, tmp_path / "run-6")
        assert wp._session_env(spec, tmp_path / "run-6")["IVY_WORKSPACE_ROOT"] == "/live/panther_ivy"

    def test_a_case_without_the_redirect_keeps_the_cwd_it_was_given(self, wp, tmp_path):
        live = tmp_path / "live-worktree"
        live.mkdir()
        spec = _spec(live, {"IVY_OBSERVABILITY_DIR": "{scratch}/obs"})
        wp._apply_scratch(spec, tmp_path / "run-3")
        assert Path(spec["cwd"]) == live

    def test_a_scratch_cwd_expands_the_cwd_token_to_scratch_too(self, wp, tmp_path):
        # `{cwd}` in a prompt or an expected path must mean the directory the probe really runs
        # in, or a case would assert on files in a tree the session never entered.
        live = tmp_path / "live-worktree"
        live.mkdir()
        spec = _spec(live, {}, case_cwd="{scratch}")
        spec["prompt"] = "write {cwd}/note.txt"
        wp._apply_scratch(spec, tmp_path / "run-4")
        assert spec["prompt"] == f"write {spec['cwd']}/note.txt"


class TestScratchIsAResolvedPath:
    """Statusline Repair ticket 40, item 6. The launcher hashes ``IVY_WORKSPACE_ROOT`` as given
    (``start-ivy-server.sh:115``) while the session's cwd is resolved, so a temp root behind a
    symlink (``/tmp`` -> ``/private/tmp``, ``/var`` -> ``/private/var``) handed the launcher and the
    LSP two strings for one directory, and two workspace hashes. The 2026-10-03 runs agreed only
    because their temp root held no symlink.
    """

    def test_a_temp_root_behind_a_symlink_yields_the_real_path(self, tmp_path, monkeypatch):
        mod = _load()
        real = tmp_path / "real-tmp"
        real.mkdir()
        link = tmp_path / "linked-tmp"
        link.symlink_to(real)
        monkeypatch.setattr(mod.tempfile, "gettempdir", lambda: str(link))
        spec = _spec(tmp_path, {"PROBE_ROOT": "{scratch}"}, case_cwd="{scratch}")
        spec["prompt"] = "look in {scratch}"
        mod._apply_scratch(spec, tmp_path / "run-11")
        scratch = spec["scratch_dir"]
        assert scratch == str(Path(scratch).resolve())
        assert scratch.startswith(str(real.resolve()))
        assert spec["cwd"] == scratch
        assert spec["env"]["PROBE_ROOT"] == scratch
        assert spec["prompt"] == f"look in {scratch}"


class TestEveryCaseGetsItsOwnRuntimeDirectory:
    """Statusline Repair ticket 40, item 2 (31's ruling R6). ``IVY_LSP_RUNTIME_DIR`` is where the
    engine's sidecar writes this workspace's port file. A live-cwd probe left it inherited, and on
    2026-10-03 (``plugin-option-reaches-hook-GREEN-c52cf9d-20261003-080206``) its LSP sidecar wrote
    the LIVE workspace's ``/tmp/ivy-mcp-468dbde5ba31.port`` and removed it at exit, the port in it
    being its own. Every case now gets ``{scratch}/run`` unless it sets the variable itself.
    """

    def test_a_live_cwd_case_gets_a_scratch_runtime_directory(self, wp, tmp_path):
        live = tmp_path / "live-worktree"
        live.mkdir()
        spec = _spec(live, {})
        wp._apply_scratch(spec, tmp_path / "run-14")
        run_dir = Path(spec["scratch_dir"]) / "run"
        assert spec["env"]["IVY_LSP_RUNTIME_DIR"] == str(run_dir)
        # The sidecar open()s its port file in it and writes nothing if it is missing.
        assert run_dir.is_dir()

    def test_a_scratch_cwd_case_gets_one_too(self, wp, tmp_path):
        spec = _spec(tmp_path, {}, case_cwd="{scratch}")
        wp._apply_scratch(spec, tmp_path / "run-15")
        assert spec["env"]["IVY_LSP_RUNTIME_DIR"] == str(Path(spec["scratch_dir"]) / "run")

    def test_a_value_the_case_sets_wins(self, wp, tmp_path):
        spec = _spec(tmp_path, {"IVY_LSP_RUNTIME_DIR": "{scratch}/elsewhere"}, case_cwd="{scratch}")
        wp._apply_scratch(spec, tmp_path / "run-16")
        assert spec["env"]["IVY_LSP_RUNTIME_DIR"] == str(Path(spec["scratch_dir"]) / "elsewhere")
        assert not (Path(spec["scratch_dir"]) / "run").exists()


def _pid_paths(case: dict) -> list[str]:
    """Every seeded or expected path of a case that names a PID file."""
    setup = (case.get("setup") or {}).get("scratch_files") or {}
    arm = (case.get("arm") or {}).get("files") or {}
    expected = [check.get("path", "") for check in (case.get("expect") or {}).get("files") or []]
    return [path for path in [*setup, *arm, *expected] if path.endswith(".pid")]


SHIPPED = sorted(path.stem for path in CASES.glob("*.json"))


class TestTheShippedCasesObeyTheRule:
    def test_every_case_is_free_of_the_retired_pid_dir(self):
        # The rule is enforced at run time too; this makes a future case fail the suite before
        # it ever reaches the wire.
        offenders = []
        for path in sorted(CASES.glob("*.json")):
            case = json.loads(path.read_text(encoding="utf-8"))
            if "IVY_LSP_PID_DIR" in (case.get("env") or {}):
                offenders.append(path.name)
        assert offenders == [], offenders

    def test_every_pid_file_a_case_seeds_or_expects_is_in_a_session_folder(self):
        offenders = {}
        for path in sorted(CASES.glob("*.json")):
            case = json.loads(path.read_text(encoding="utf-8"))
            stray = [p for p in _pid_paths(case) if not p.startswith("{obs}/sessions/")]
            if stray:
                offenders[path.name] = stray
        assert offenders == {}, offenders

    @pytest.mark.parametrize("name", SHIPPED)
    def test_every_case_loads_without_a_void(self, wp, tmp_path, name):
        # As the CLI prepares a case: its own cwd is kept aside and the launch directory put in.
        case = wp.load_case(name)
        case["case_cwd"] = case.pop("cwd", None)
        case["cwd"] = str(tmp_path)
        case.setdefault("env", {})
        wp._apply_scratch(case, tmp_path / "run")
        assert "IVY_LSP_PID_DIR" not in case["env"]


class TestARunIsItsOwnSession:
    """Statusline Repair ticket 20. The readiness hooks read only the payload session's evidence, so
    a probe is useful only if its own servers are filed under its own id and its seeds can name it.
    """

    def test_an_inherited_session_id_is_not_passed_on(self, wp, tmp_path, monkeypatch):
        """``_session_env`` copies the launching shell, and ``start-ivy-server.sh`` takes an
        inherited ``IVY_SESSION_ID`` first: the probe's own servers were filed under the LAUNCHING
        session's id, their logs in its directory, its PID-file prefix theirs.
        """
        monkeypatch.setenv("IVY_SESSION_ID", "the-launching-session")
        spec = _spec(tmp_path, {})
        wp._apply_scratch(spec, tmp_path / "run-7")
        assert "IVY_SESSION_ID" not in wp._session_env(spec, tmp_path / "run-7")

    @pytest.mark.parametrize("var", ["CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID"])
    def test_the_launching_sessions_claude_ids_are_not_passed_on(self, wp, tmp_path, monkeypatch, var):
        """Statusline Repair ticket 40, item 7. Claude Code sets ``CLAUDE_CODE_SESSION_ID`` for its
        ``mcpServers`` children but passes an inherited one through to ``lspServers`` children, so
        on 2026-10-03 (``plugin-option-reaches-hook-GREEN-c52cf9d-20261003-080206``) the probe's LSP
        launcher logged ``Session id resolved: 875c83e3… (source: CLAUDE_CODE_SESSION_ID)`` -- the
        LAUNCHING session's id.
        """
        monkeypatch.setenv(var, "the-launching-session")
        spec = _spec(tmp_path, {})
        wp._apply_scratch(spec, tmp_path / "run-17")
        assert var not in wp._session_env(spec, tmp_path / "run-17")

    def test_a_case_may_still_name_one(self, wp, tmp_path, monkeypatch):
        monkeypatch.setenv("IVY_SESSION_ID", "the-launching-session")
        spec = _spec(tmp_path, {"IVY_SESSION_ID": ""})
        wp._apply_scratch(spec, tmp_path / "run-8")
        assert wp._session_env(spec, tmp_path / "run-8")["IVY_SESSION_ID"] == ""

    def test_obs_expands_in_messages_and_env(self, wp, tmp_path):
        spec = _spec(tmp_path, {"PROBE_LOG": "{obs}/sessions/x.log"})
        spec["messages"] = ["read {obs}/sessions"]
        out = tmp_path / "run-9"
        wp._apply_scratch(spec, out)
        assert spec["messages"] == [f"read {out / 'obs'}/sessions"]
        assert spec["env"]["PROBE_LOG"] == f"{out / 'obs'}/sessions/x.log"

    def test_sid_expands_once_the_run_has_one(self, wp, tmp_path):
        """The id is minted in ``run_case``, after ``_apply_scratch``; ticket 18 expanded the seed
        prompt there for the same reason, and the messages and the prompt now follow.
        """
        spec = {"messages": ["look in sessions/{sid}/"], "prompt": "id {sid}"}
        wp._fill_session(spec, "sid-123", tmp_path / "run-10")
        assert spec["messages"] == ["look in sessions/sid-123/"]
        assert spec["prompt"] == "id sid-123"
        assert spec["session_id"] == "sid-123"
        assert spec["obs_dir"] == str(tmp_path / "run-10" / "obs")


class TestARunsSideStateStaysInTheRun:
    """A probe run's side-state lands inside the run's own ``obs`` directory.

    The harness redirects ``IVY_OBSERVABILITY_DIR`` for every run. A session's transient
    side-state is kept in its Session folder, beside its records, so that one redirect contains
    both: no slot a probed session writes can reach a live session's folder or the machine's temp
    directory.
    """

    def test_a_transient_resolves_inside_the_runs_obs_directory(self, wp, tmp_path, monkeypatch):
        import sys

        sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))
        from lib.side_state import GATE_TALLY, SESSION_ACTIVITY, side_state

        out = tmp_path / "run-11"
        spec = _spec(tmp_path, {})
        wp._apply_scratch(spec, out)
        # What the run's hooks see: the harness's redirect, from the environment it builds.
        monkeypatch.setenv(
            "IVY_OBSERVABILITY_DIR", wp._session_env(spec, out)["IVY_OBSERVABILITY_DIR"]
        )

        store = side_state({"session_id": "probed-session"})
        assert store.touch(SESSION_ACTIVITY).applied
        assert store.append(GATE_TALLY, "g4", "SOUND").applied

        folder = out / "obs" / "sessions" / "probed-session"
        assert (folder / "session-activity").is_file()
        assert (folder / "gate-tally" / "g4.json").is_file()
        kept = [p for p in tmp_path.rglob("*") if p.name in ("session-activity", "g4.json")]
        assert kept and all(out / "obs" in p.parents for p in kept), kept
