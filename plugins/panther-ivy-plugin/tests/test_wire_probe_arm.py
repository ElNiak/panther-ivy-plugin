"""The wire-probe harness arms a case's seeds between turns, never through a model.

Hook-to-tool-contract ticket 24 (ruling 8 of 23). ``health-liveness-unknown`` needs a fake ``ps``
made executable and a PID file written AFTER SessionStart: live at SessionStart, a fake ``ps``
makes every SessionStart hook pay its 2 s timeout per call. Until 24 a model turn did the arming,
and on 2026-09-23 both Opus 5 (an AUP safeguard error) and Sonnet 5 ("process masquerading")
refused it, so the case could not run at all. The harness now does it on an ``ARM`` message line.
"""

from __future__ import annotations

import importlib.util
import json
import os
import signal
import stat
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "probe" / "wire-probe.py"


@pytest.fixture
def wp():
    spec = importlib.util.spec_from_file_location("wire_probe_arm", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _case(scratch: Path, arm: dict | None) -> dict:
    return {"scratch_dir": str(scratch), "arm": arm}


class TestArmScratch:
    def test_files_are_written_then_marked_executable(self, wp, tmp_path):
        spec = _case(
            tmp_path,
            {"files": {"bin/ps": "#!/bin/sh\nsleep 10\n", "x.pid": "424242"},
             "executable": ["bin/ps"]},
        )
        done = wp._arm_scratch(spec)
        ps = tmp_path / "bin" / "ps"
        assert ps.read_text() == "#!/bin/sh\nsleep 10\n"
        assert ps.stat().st_mode & stat.S_IXUSR
        assert (tmp_path / "x.pid").read_text() == "424242"
        assert done == ["wrote bin/ps", "wrote x.pid", "chmod +x bin/ps"]

    def test_an_already_seeded_file_can_be_armed_alone(self, wp, tmp_path):
        """``setup.scratch_files`` writes the seed inert (``write_text``); ``arm`` only flips it."""
        (tmp_path / "bin").mkdir()
        (tmp_path / "bin" / "ps").write_text("#!/bin/sh\n")
        wp._arm_scratch(_case(tmp_path, {"executable": ["bin/ps"]}))
        assert (tmp_path / "bin" / "ps").stat().st_mode & stat.S_IXUSR

    @pytest.mark.parametrize("rel", ["../escape.pid", "/etc/passwd-probe"])
    def test_a_path_leaving_scratch_is_refused(self, wp, tmp_path, rel):
        scratch = tmp_path / "scratch"
        scratch.mkdir()
        with pytest.raises(ValueError, match="leaves scratch"):
            wp._arm_scratch(_case(scratch, {"files": {rel: "x"}}))
        assert not (tmp_path / "escape.pid").exists()

    def test_no_arm_block_is_refused(self, wp, tmp_path):
        with pytest.raises(ValueError, match="needs an `arm` block"):
            wp._arm_scratch(_case(tmp_path, None))


class _ScriptedSession:
    """A session that answers every line at once and records what the recording did with it."""

    def __init__(self, on_open=None):
        self.sent: list[str] = []
        self.calls: list[str] = []
        self._on_open = on_open

    def open(self, argv, *, cwd, env, stream, stderr, driven):
        stream.write_text("")
        stderr.write_text("")
        if self._on_open is not None:
            self._on_open()
        return self

    def say(self, message, *, within=480):
        self.sent.append(message)
        self.calls.append("say")
        return True

    def close(self, *, timeout):
        self.calls.append("close")
        return 0

    def abort(self):
        self.calls.append("abort")


def _driven(tmp_path: Path, wp, messages: list[str], arm: dict | None = None) -> dict:
    """A case ``run_case`` can record: scratch under a temp root it removes when it is done."""
    scratch = tmp_path / "probe-tmp" / "scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    return {
        "scratch_dir": str(scratch),
        "arm": arm,
        "cwd": str(tmp_path),
        "plugin_dir": str(wp.PLUGIN_ROOT),
        "tokens": ["t"],
        "expect": {},
        "max_turns": 1,
        "messages": messages,
    }


class TestTheDriverArmsBetweenTurns:
    def test_arm_sends_nothing_and_calls_the_callback(self, wp, tmp_path, monkeypatch, capsys):
        calls: list[str] = []

        def arm(spec):
            calls.append("armed")
            return ["chmod +x bin/ps"]

        monkeypatch.setattr(wp, "_arm_scratch", arm)
        session = _ScriptedSession()
        wp.run_case(_driven(tmp_path, wp, ["turn one", "ARM", "turn two"]), tmp_path / "run",
                    timeout=5, dry_run=False, session=session)

        assert session.sent == ["turn one", "turn two"]
        assert calls == ["armed"]
        assert "[wire-probe] armed: chmod +x bin/ps\n" in capsys.readouterr().out

    def test_a_raise_kills_the_child_and_closes_the_stream(self, wp, tmp_path, monkeypatch):
        """An ARM that raises must not orphan ``claude`` (review of ticket 24)."""

        def arm(spec):
            raise ValueError("arm path leaves scratch: '../x'")

        monkeypatch.setattr(wp, "_arm_scratch", arm)
        session = _ScriptedSession()
        with pytest.raises(ValueError, match="leaves scratch"):
            wp.run_case(_driven(tmp_path, wp, ["turn one", "ARM"]), tmp_path / "run",
                        timeout=5, dry_run=False, session=session)
        assert session.calls == ["say", "abort", "close"], "the child must be killed, then closed"

    def test_kill_sends_nothing_and_calls_the_callback_with_its_mode(self, wp, tmp_path, monkeypatch):
        """Statusline Repair ticket 40, item 3: ``KILL:<mode>`` is a directive like ``ARM``."""
        modes: list[str] = []

        def kill(spec, mode):
            modes.append(mode)
            return [f"KILL:{mode} SIGKILLed PID 1 (x.pid)"]

        monkeypatch.setattr(wp, "_kill_server", kill)
        session = _ScriptedSession()
        wp.run_case(_driven(tmp_path, wp, ["turn one", "KILL:lsp", "turn two"]), tmp_path / "run",
                    timeout=5, dry_run=False, session=session)

        assert session.sent == ["turn one", "turn two"]
        assert modes == ["lsp"]


class TestTheCaseIsValidatedAtLoad:
    """The ARM line and the arm block are checked before any ``claude`` is launched."""

    def _spec(self, tmp_path, messages, arm):
        return {"env": {}, "cwd": "{scratch}", "case_cwd": "{scratch}", "setup": {}, "expect": {},
                "messages": messages, "arm": arm}

    def test_an_arm_block_without_an_arm_line_is_void(self, wp, tmp_path, monkeypatch):
        monkeypatch.setattr(wp.tempfile, "gettempdir", lambda: str(tmp_path))
        with pytest.raises(SystemExit, match="both an `arm` block and an ARM"):
            wp._apply_scratch(self._spec(tmp_path, ["hi"], {"executable": ["x"]}), tmp_path / "run")

    def test_an_arm_line_as_the_first_message_is_void(self, wp, tmp_path, monkeypatch):
        monkeypatch.setattr(wp.tempfile, "gettempdir", lambda: str(tmp_path))
        with pytest.raises(SystemExit, match="must not be the first message"):
            wp._apply_scratch(
                self._spec(tmp_path, ["ARM", "hi"], {"executable": ["x"]}), tmp_path / "run"
            )

    def test_every_shipped_case_pairs_its_arm_line_and_block(self):
        cases = SCRIPT.parent / "cases"
        for path in cases.glob("*.json"):
            spec = json.loads(path.read_text())
            has_line = "ARM" in (spec.get("messages") or [])
            assert has_line == bool(spec.get("arm")), path.name


class TestArmNamesTheRunsSession:
    """Statusline Repair ticket 20: the readiness hooks read only this session's PID files and its
    logs in ``{obs}/sessions/<sid>/``, so a seed must be able to name the run's session and land in
    its observability directory -- written by the harness, never by a model turn.
    """

    def _spec(self, tmp_path, arm):
        scratch = tmp_path / "scratch"
        scratch.mkdir()
        return {
            "scratch_dir": str(scratch),
            "arm": arm,
            "session_id": "sid-123",
            "obs_dir": str(tmp_path / "obs"),
        }

    def test_sid_expands_in_a_file_name_and_its_content(self, wp, tmp_path):
        spec = self._spec(tmp_path, {"files": {"pids/mcp-000000000000-{sid}-7.pid": "{sid}"}})
        done = wp._arm_scratch(spec)
        target = tmp_path / "scratch" / "pids" / "mcp-000000000000-sid-123-7.pid"
        assert target.read_text() == "sid-123"
        assert done == ["wrote pids/mcp-000000000000-sid-123-7.pid"]

    def test_an_obs_path_lands_in_the_runs_observability_directory(self, wp, tmp_path):
        spec = self._spec(
            tmp_path, {"files": {"{obs}/sessions/{sid}/ivy-mcp-2099-01-01T000000-1.log": "booting\n"}}
        )
        wp._arm_scratch(spec)
        log = tmp_path / "obs" / "sessions" / "sid-123" / "ivy-mcp-2099-01-01T000000-1.log"
        assert log.read_text() == "booting\n"

    def test_an_obs_path_leaving_it_is_refused_and_nothing_is_written(self, wp, tmp_path):
        spec = self._spec(tmp_path, {"files": {"a.pid": "1", "{obs}/../escape.log": "x"}})
        with pytest.raises(ValueError, match="leaves"):
            wp._arm_scratch(spec)
        assert not (tmp_path / "scratch" / "a.pid").exists()
        assert not (tmp_path / "escape.log").exists()


class TestLivePidNamesAThrowawayChild:
    """Statusline Repair ticket 40, item 4 (31's ruling R8). SessionEnd's ``cleanup/ivy-lsp.py``
    SIGTERMs every live process this session's ``mcp-*`` PID files name, and SessionEnd fires in a
    probe, so a seeded ``mcp-…-{sid}-{live_pid}.pid`` is exactly its kill target. ``{live_pid}``
    therefore names a sleeper the harness spawns for the run and reaps after it -- never the
    harness itself.
    """

    def _spec(self, tmp_path, arm):
        scratch = tmp_path / "scratch"
        scratch.mkdir(parents=True, exist_ok=True)
        return {"scratch_dir": str(scratch), "arm": arm, "session_id": "sid-123"}

    def test_live_pid_expands_in_a_file_name_and_its_content(self, wp, tmp_path):
        spec = self._spec(
            tmp_path, {"files": {"pids/mcp-000000000000-{sid}-{live_pid}.pid": "{live_pid}"}}
        )
        spec["live_pid"] = 4242
        done = wp._arm_scratch(spec)
        target = tmp_path / "scratch" / "pids" / "mcp-000000000000-sid-123-4242.pid"
        assert target.read_text() == "4242"
        assert done == ["wrote pids/mcp-000000000000-sid-123-4242.pid"]

    def test_an_arm_naming_live_pid_without_a_sleeper_is_refused(self, wp, tmp_path):
        spec = self._spec(tmp_path, {"files": {"x-{live_pid}.pid": "1"}})
        with pytest.raises(ValueError, match="live_pid"):
            wp._arm_scratch(spec)
        assert not list((tmp_path / "scratch").iterdir())

    def test_no_sleeper_when_the_arm_does_not_name_it(self, wp, tmp_path):
        assert wp._spawn_live_pid(self._spec(tmp_path, {"files": {"x.pid": "{sid}"}})) is None
        assert wp._spawn_live_pid({"arm": None}) is None

    def test_the_sleeper_is_a_live_child_reaped_by_the_harness(self, wp, tmp_path):
        sleeper = wp._spawn_live_pid(self._spec(tmp_path, {"files": {"x.pid": "{live_pid}"}}))
        try:
            assert sleeper.pid != os.getpid()
            assert sleeper.poll() is None
        finally:
            outcome = wp._reap_live_pid(sleeper)
        assert sleeper.poll() is not None
        assert outcome == "alive at the end; reaped by the harness"

    def test_a_sleeper_killed_during_the_run_is_reported(self, wp, tmp_path):
        sleeper = wp._spawn_live_pid(self._spec(tmp_path, {"files": {"x.pid": "{live_pid}"}}))
        os.kill(sleeper.pid, signal.SIGTERM)  # what SessionEnd's cleanup does
        sleeper.wait(timeout=5)
        assert wp._reap_live_pid(sleeper) == f"exited during the run (returncode {-signal.SIGTERM})"

    def test_run_case_spawns_it_for_the_run_and_records_it(self, wp, tmp_path):
        seen: dict = {}
        # run_case removes scratch's PARENT when it is done, as it does under the temp root.
        spec = self._spec(tmp_path / "probe-tmp", {"files": {"x.pid": "{live_pid}"}})
        spec.update(
            {
                "cwd": str(tmp_path),
                "plugin_dir": str(wp.PLUGIN_ROOT),
                "tokens": ["t"],
                "expect": {},
                "max_turns": 1,
                "messages": ["hi", "ARM"],
            }
        )
        def opened():
            seen["pid"] = spec["live_pid"]
            os.kill(seen["pid"], 0)  # alive while the session runs

        out = tmp_path / "run"
        wp.run_case(spec, out, timeout=5, dry_run=False, session=_ScriptedSession(on_open=opened))
        meta = json.loads((out / "run.json").read_text())
        assert meta["live_pid"] == seen["pid"]
        assert meta["live_pid_outcome"] == "alive at the end; reaped by the harness"
        with pytest.raises(ProcessLookupError):
            os.kill(seen["pid"], 0)
