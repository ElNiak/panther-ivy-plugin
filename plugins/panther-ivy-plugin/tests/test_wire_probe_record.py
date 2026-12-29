"""A Probe case is recorded in one call: ``wire_probe.record``.

``record(case, out, ...)`` loads and stages a case, builds and seeds its scratch tree, runs its
``claude`` session through a ``wire_probe.Session`` and leaves the Probe record in ``out``. Every
test here hands it a scripted session that starts no process, so what the recording did is read
from what the session was given, from the files the run left, from ``run.json`` and from what it
printed. The ``KILL`` tests seed PID files that name real sleeping children and watch them end by
SIGKILL.
"""

from __future__ import annotations

import json
import os
import re
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
PROBE = PLUGIN_ROOT / "scripts" / "probe"
if str(PROBE) not in sys.path:
    sys.path.insert(0, str(PROBE))

from wire_probe import CaseRefused, RecordingError, Roots, record, repository_root  # noqa: E402
from wire_probe._session import TURN_WAIT_S  # noqa: E402

HASH = "0747508d5caf"
MANIFEST_PATH = "protocol-testing/demo/demo1_requirements.yaml"
MANIFEST = """\
rfc: DEMO-1
requirements:
  'demo1:2.1':
    text: >-
      A peer that sent a `ping` and got none back MUST stop sending. See demo1:9.9.
    section: '2.1'
    level: MUST
    testable: true
# demo1:3.3 is planned and not written yet.
planned:
  'demo1:4.4': {}
"""
IN_SCRATCH = "{scratch}/" + MANIFEST_PATH

#: Spawns get no IVY_* or GIT_* variables: an inherited GIT_DIR (set whenever the suite runs under a
#: git hook) would point git at the outer repository.
_ENV = {k: v for k, v in os.environ.items() if not k.startswith(("IVY_", "GIT_"))}


class ScriptedSession:
    """A session that starts no process: it keeps what each open was given and answers every line.

    ``on_say(message)``, when given, answers a line instead: it returns whether the turn got its
    result, or raises. ``codes`` are the exit codes the closes return, in order; 0 once they run out.
    A code that is an exception is raised by its close instead. ``answers`` is what ``answered``
    gives: the questions a question host answered.
    """

    def __init__(self, on_open=None, on_say=None, codes=(), answers=()) -> None:
        self.opened: list[dict] = []
        self.sent: list[str] = []
        self.waits: list[float] = []
        self.calls: list[str] = []
        self._on_open = on_open
        self._on_say = on_say
        self._codes = list(codes)
        self._answers = [dict(answer) for answer in answers]

    def open(self, argv, *, cwd, env, stream, stderr, driven, answer_questions=False):
        stream.write_text("")
        stderr.write_text("")
        call = {
            "argv": list(argv),
            "cwd": str(cwd),
            "env": dict(env),
            "driven": driven,
            "answer_questions": answer_questions,
        }
        self.opened.append(call)
        self.calls.append("open")
        if self._on_open is not None:
            self._on_open(call)
        return self

    def say(self, message, *, within=480):
        self.sent.append(message)
        self.waits.append(within)
        self.calls.append("say")
        return self._on_say(message) if self._on_say is not None else True

    def close(self, *, timeout):
        self.calls.append("close")
        code = self._codes.pop(0) if self._codes else 0
        if isinstance(code, BaseException):
            raise code
        return code

    def abort(self):
        self.calls.append("abort")

    def answered(self):
        return [dict(answer) for answer in self._answers]


def _roots(tmp_path: Path, **changes) -> Roots:
    live = tmp_path / "live"
    live.mkdir(exist_ok=True)
    fields = {"plugin": PLUGIN_ROOT, "cwd": live, "launch": live, "temp": tmp_path / "temp"}
    return Roots(**{**fields, **changes})


def _record(tmp_path: Path, case: dict, session=None, *, dry_run: bool = False, **roots) -> Path:
    out = tmp_path / "run"
    record(case, out, roots=_roots(tmp_path, **roots), session=session or ScriptedSession(), timeout=5, dry_run=dry_run)
    return out


def _scratch(tmp_path: Path, temp: Path | None = None) -> Path:
    """Where a run named ``run`` keeps its scratch tree under the temp root, while it runs."""
    return ((temp or tmp_path / "temp") / "ivy-wire-probe" / "run" / "scratch").resolve()


def _run_json(out: Path) -> dict:
    return json.loads((out / "run.json").read_text())


def _sid(call: dict) -> str:
    argv = call["argv"]
    return argv[argv.index("--session-id") + 1]


def _case(**fields) -> dict:
    return {"tokens": ["t"], **fields}


# ------------------------------------------------------------------------------ the run record


class TestTheRunRecord:
    def test_a_refused_case_leaves_nothing_and_opens_no_session(self, tmp_path):
        # An observability directory that climbs out of the run is the run's no longer.
        session = ScriptedSession()
        case = _case(messages=["hi", "KILL:mcp"], env={"IVY_OBSERVABILITY_DIR": "{obs}/../.."})
        with pytest.raises(CaseRefused, match="observability directory"):
            _record(tmp_path, case, session)
        assert session.opened == []
        assert not (tmp_path / "run").exists()
        assert not (tmp_path / "temp").exists()

    def test_the_sent_lines_are_recorded_without_the_harnesss_own_directives(self, tmp_path):
        case = _case(messages=["first", "SLEEP:0", "KILL:mcp", "ARM", "second {sid}"], arm={"files": {"a": "x"}})
        meta = _run_json(_record(tmp_path, case, dry_run=True))
        assert meta["messages"] == ["first", f"second {meta['session_id']}"]

    def test_a_prompt_is_the_one_message_of_its_case(self, tmp_path):
        assert _run_json(_record(tmp_path, _case(prompt="only this"), dry_run=True))["messages"] == ["only this"]

    def test_a_two_phase_run_records_the_seed_prompt_it_also_sent(self, tmp_path):
        session = ScriptedSession()
        case = _case(prompt="then this", seed={"prompt": "plant it in {scratch} for {sid}"})
        meta = _run_json(_record(tmp_path, case, session))
        assert meta["seed_message"] == f"plant it in {_scratch(tmp_path)} for {meta['session_id']}"
        assert meta["messages"] == ["then this"]
        seed, main = session.opened
        assert (seed["driven"], _sid(seed)) == (False, meta["seed_session_id"])
        assert main["argv"][main["argv"].index("--resume") + 1] == meta["seed_session_id"]

    def test_a_dry_run_builds_scratch_writes_the_record_and_launches_nothing(self, tmp_path, capsys):
        session = ScriptedSession()
        case = _case(prompt="go", cwd="{scratch}", setup={"scratch_files": {"a.txt": "seed"}})
        out = _record(tmp_path, case, session, dry_run=True)
        assert session.opened == []
        assert _run_json(out)["scratch_dir"] == str(_scratch(tmp_path))
        assert (_scratch(tmp_path) / "a.txt").read_text() == "seed"
        assert not (out / "scratch").exists(), "a dry run copies nothing back"
        assert "[wire-probe] dry run; nothing executed" in capsys.readouterr().out

    def test_a_run_keeps_its_scratch_and_removes_it_from_the_temp_root(self, tmp_path):
        case = _case(prompt="go", setup={"scratch_files": {"a.txt": "seed"}})
        out = _record(tmp_path, case)
        assert (out / "scratch" / "a.txt").read_text() == "seed"
        assert not (tmp_path / "temp" / "ivy-wire-probe" / "run").exists()
        assert _run_json(out)["returncode"] == 0


class TestACaseThatAnswersQuestions:
    """``answer_questions`` puts a question host on a driven case's command line, and its answers in the record."""

    HOST = ["--permission-prompt-tool", "stdio", "--disallowedTools", "EnterPlanMode,ExitPlanMode"]
    ANSWER = {
        "message": 1,
        "tool_use_id": "toolu_1",
        "question": "Which frame?",
        "answer": "pong (Recommended)",
        "recommended": True,
    }

    @staticmethod
    def _opened(tmp_path: Path, name: str, case: dict) -> dict:
        """Record ``case`` under ``tmp_path/name`` and return its open, with the run's own paths
        and session id taken out of the command line so that two runs compare.
        """
        root = tmp_path / name
        root.mkdir()
        session = ScriptedSession()
        _record(root, case, session)
        call = dict(session.opened[-1])
        argv = [arg.replace(str(root.resolve()), "<root>").replace(str(root), "<root>") for arg in call["argv"]]
        argv[argv.index("--session-id") + 1] = "<sid>"
        call["argv"] = argv
        return call

    def test_a_case_without_the_key_keeps_todays_command_line(self, tmp_path):
        without = self._opened(tmp_path, "a", _case(messages=["hi"]))
        off = self._opened(tmp_path, "b", _case(messages=["hi"], answer_questions=False))
        assert "--permission-prompt-tool" not in without["argv"]
        assert "--disallowedTools" not in without["argv"]
        assert off["argv"] == without["argv"]
        assert (without["answer_questions"], off["answer_questions"]) == (False, False)

    def test_the_key_adds_the_host_and_keeps_the_plan_mode_tools_off(self, tmp_path):
        without = self._opened(tmp_path, "a", _case(messages=["hi"]))
        answering = self._opened(tmp_path, "b", _case(messages=["hi"], answer_questions=True))
        argv = answering["argv"]
        at = argv.index("--permission-prompt-tool")
        assert argv[at : at + 4] == self.HOST
        assert argv[:at] + argv[at + 4 :] == without["argv"]
        assert (answering["driven"], answering["answer_questions"]) == (True, True)

    def test_the_seed_session_never_answers(self, tmp_path):
        session = ScriptedSession()
        case = _case(messages=["then this"], seed={"prompt": "plant it"}, answer_questions=True)
        _record(tmp_path, case, session)
        seed, main = session.opened
        assert "--permission-prompt-tool" not in seed["argv"] and seed["answer_questions"] is False
        assert "--permission-prompt-tool" in main["argv"] and main["answer_questions"] is True

    def test_the_record_keeps_each_question_and_its_answer(self, tmp_path):
        session = ScriptedSession(answers=[self.ANSWER])
        meta = _run_json(_record(tmp_path, _case(messages=["hi"], answer_questions=True), session))
        assert meta["questions"] == [self.ANSWER]

    def test_a_case_that_does_not_answer_has_no_questions_in_its_record(self, tmp_path):
        session = ScriptedSession(answers=[self.ANSWER])
        meta = _run_json(_record(tmp_path, _case(messages=["hi"]), session))
        assert "questions" not in meta


class TestTheMessageBound:
    """``message_wait_s`` is how long each sent line waits for its turn's result."""

    def test_each_sent_line_waits_for_the_cases_bound(self, tmp_path):
        session = ScriptedSession()
        meta = _run_json(_record(tmp_path, _case(messages=["one", "SLEEP:0", "two"], message_wait_s=1800), session))
        assert session.sent == ["one", "two"]
        assert session.waits == [1800, 1800]
        assert meta["message_wait_s"] == 1800

    def test_without_one_each_line_waits_the_default_and_the_record_names_none(self, tmp_path):
        session = ScriptedSession()
        meta = _run_json(_record(tmp_path, _case(messages=["one", "two"]), session))
        assert session.waits == [TURN_WAIT_S, TURN_WAIT_S]
        assert "message_wait_s" not in meta

    def test_a_dry_run_records_the_bound_it_would_wait(self, tmp_path):
        meta = _run_json(_record(tmp_path, _case(messages=["one"], message_wait_s=90), dry_run=True))
        assert meta["message_wait_s"] == 90


class TestTeardownPutsTheTreeBack:
    TIMES = (1_000_000_000, 1_000_000_100)  # atime, mtime

    def test_a_file_the_session_changed_gets_its_bytes_and_times_back(self, tmp_path, capsys):
        target = tmp_path / "live" / "notes" / "a.ivy"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"seeded\n")
        os.utime(target, self.TIMES)

        def opened(call):
            (Path(call["cwd"]) / "notes" / "a.ivy").write_bytes(b"rewritten by the session\n")

        _record(tmp_path, _case(prompt="go", teardown=["notes/a.ivy"]), ScriptedSession(on_open=opened))
        stat_ = target.stat()  # before the read below, which would move the access time
        assert (stat_.st_atime, stat_.st_mtime) == self.TIMES
        assert target.read_bytes() == b"seeded\n"
        assert "[wire-probe] teardown: restored a.ivy\n" in capsys.readouterr().out

    def test_a_file_that_does_not_exist_is_named_and_never_created(self, tmp_path, capsys):
        _record(tmp_path, _case(prompt="go", teardown=["missing.txt"]))
        assert not (tmp_path / "live" / "missing.txt").exists()
        assert "[wire-probe] teardown: missing.txt does not exist, not snapshotted\n" in capsys.readouterr().out


# ----------------------------------------------------------------------- the settings file


@pytest.fixture
def demo_plugin(tmp_path: Path) -> Path:
    manifest = tmp_path / "plugin" / ".claude-plugin" / "plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"name": "demo-plugin"}))
    return manifest.parent.parent


class TestTheSettingsFile:
    def test_a_case_without_settings_passes_none(self, tmp_path, demo_plugin):
        session = ScriptedSession()
        out = _record(tmp_path, _case(prompt="hi"), session, plugin=demo_plugin)
        assert "--settings" not in session.opened[0]["argv"]
        assert not (out / "settings.json").exists()
        assert _run_json(out)["settings_file"] is None

    def test_settings_are_written_with_the_plugin_key_expanded(self, tmp_path, demo_plugin):
        session = ScriptedSession()
        case = _case(prompt="hi", settings={"pluginConfigs": {"{plugin}": {"options": {"injection_mirror": True}}}})
        out = _record(tmp_path, case, session, plugin=demo_plugin)
        path = out / "settings.json"
        assert json.loads(path.read_text()) == {
            "pluginConfigs": {"demo-plugin@inline": {"options": {"injection_mirror": True}}}
        }
        argv = session.opened[0]["argv"]
        assert argv[argv.index("--settings") + 1] == str(path)
        assert _run_json(out)["settings_file"] == str(path)


# ---------------------------------------------------------------- the session's directory and env


class TestWhereTheSessionRuns:
    def test_a_declared_scratch_cwd_moves_the_run_into_scratch(self, tmp_path):
        seen: dict = {}
        session = ScriptedSession(on_open=lambda call: seen.update(cwd_exists=Path(call["cwd"]).is_dir()))
        _record(tmp_path, _case(prompt="go", cwd="{scratch}", env={"PROBE_ROOT": "{scratch}"}), session)
        [call] = session.opened
        assert call["cwd"] == str(_scratch(tmp_path))
        assert seen["cwd_exists"]
        assert call["env"]["PROBE_ROOT"] == str(_scratch(tmp_path))

    def test_a_case_without_the_redirect_keeps_the_cwd_it_was_given(self, tmp_path):
        session = ScriptedSession()
        _record(tmp_path, _case(prompt="go", env={"IVY_OBSERVABILITY_DIR": "{scratch}/obs"}), session)
        assert session.opened[0]["cwd"] == str((tmp_path / "live").resolve())

    def test_a_scratch_cwd_expands_the_cwd_token_to_scratch_too(self, tmp_path):
        # `{cwd}` in a prompt or an expected path must mean the directory the probe really runs
        # in, or a case would assert on files in a tree the session never entered.
        session = ScriptedSession()
        _record(tmp_path, _case(prompt="write {cwd}/note.txt", cwd="{scratch}"), session)
        assert f"write {_scratch(tmp_path)}/note.txt" in session.opened[0]["argv"]

    def test_a_temp_root_behind_a_symlink_yields_the_real_path(self, tmp_path):
        real = tmp_path / "real-tmp"
        real.mkdir()
        link = tmp_path / "linked-tmp"
        link.symlink_to(real)
        session = ScriptedSession()
        case = _case(prompt="look in {scratch}", cwd="{scratch}", env={"PROBE_ROOT": "{scratch}"})
        out = _record(tmp_path, case, session, temp=link)
        scratch = _run_json(out)["scratch_dir"]
        assert scratch == str(Path(scratch).resolve())
        assert scratch.startswith(str(real.resolve()))
        [call] = session.opened
        assert call["cwd"] == scratch
        assert call["env"]["PROBE_ROOT"] == scratch
        assert f"look in {scratch}" in call["argv"]


class TestTheWorkspaceRoot:
    def _root(self, tmp_path: Path, case: dict) -> str | None:
        session = ScriptedSession()
        _record(tmp_path, case, session)
        return session.opened[0]["env"].get("IVY_WORKSPACE_ROOT")

    def test_an_inherited_workspace_root_becomes_scratch_for_a_scratch_cwd_case(self, tmp_path, monkeypatch):
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", "/live/panther_ivy")
        assert self._root(tmp_path, _case(prompt="go", cwd="{scratch}")) == str(_scratch(tmp_path))

    def test_a_scratch_cwd_case_without_an_inherited_root_gets_scratch(self, tmp_path, monkeypatch):
        monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
        assert self._root(tmp_path, _case(prompt="go", cwd="{scratch}")) == str(_scratch(tmp_path))

    def test_an_explicit_blank_root_in_the_case_still_wins(self, tmp_path, monkeypatch):
        monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
        assert self._root(tmp_path, _case(prompt="go", cwd="{scratch}", env={"IVY_WORKSPACE_ROOT": ""})) == ""

    def test_an_explicit_workspace_root_in_the_case_wins(self, tmp_path, monkeypatch):
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", "/live/panther_ivy")
        case = _case(prompt="go", cwd="{scratch}", env={"IVY_WORKSPACE_ROOT": "{scratch}"})
        assert self._root(tmp_path, case) == str(_scratch(tmp_path))

    def test_a_live_cwd_case_keeps_the_inherited_workspace_root(self, tmp_path, monkeypatch):
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", "/live/panther_ivy")
        case = _case(prompt="go", env={"IVY_OBSERVABILITY_DIR": "{scratch}/obs"})
        assert self._root(tmp_path, case) == "/live/panther_ivy"


class TestTheRuntimeDirectory:
    def test_a_live_cwd_case_gets_a_scratch_runtime_directory_that_exists(self, tmp_path):
        seen: dict = {}

        def opened(call):
            seen["made"] = Path(call["env"]["IVY_LSP_RUNTIME_DIR"]).is_dir()

        session = ScriptedSession(on_open=opened)
        _record(tmp_path, _case(prompt="go"), session)
        assert session.opened[0]["env"]["IVY_LSP_RUNTIME_DIR"] == f"{_scratch(tmp_path)}/run"
        # The sidecar open()s its port file in it and writes nothing if it is missing.
        assert seen["made"]

    def test_a_scratch_cwd_case_gets_one_too(self, tmp_path):
        session = ScriptedSession()
        _record(tmp_path, _case(prompt="go", cwd="{scratch}"), session)
        assert session.opened[0]["env"]["IVY_LSP_RUNTIME_DIR"] == f"{_scratch(tmp_path)}/run"

    def test_a_value_the_case_sets_wins_and_no_run_directory_is_made(self, tmp_path):
        seen: dict = {}
        session = ScriptedSession(on_open=lambda call: seen.update(made=(_scratch(tmp_path) / "run").exists()))
        case = _case(prompt="go", cwd="{scratch}", env={"IVY_LSP_RUNTIME_DIR": "{scratch}/elsewhere"})
        _record(tmp_path, case, session)
        assert session.opened[0]["env"]["IVY_LSP_RUNTIME_DIR"] == f"{_scratch(tmp_path)}/elsewhere"
        assert seen["made"] is False


class TestTheStatuslineCache:
    def _cache(self, tmp_path: Path, case: dict) -> str:
        session = ScriptedSession()
        _record(tmp_path, case, session)
        return session.opened[0]["env"]["PANTHER_IVY_STATUSLINE_CACHE_ROOT"]

    def test_a_live_cwd_case_gets_a_scratch_statusline_cache(self, tmp_path):
        assert self._cache(tmp_path, _case(prompt="go")) == f"{_scratch(tmp_path)}/statusline-cache"

    def test_a_scratch_cwd_case_gets_one_too(self, tmp_path):
        assert self._cache(tmp_path, _case(prompt="go", cwd="{scratch}")) == f"{_scratch(tmp_path)}/statusline-cache"

    def test_a_value_the_case_sets_wins(self, tmp_path):
        case = _case(prompt="go", cwd="{scratch}", env={"PANTHER_IVY_STATUSLINE_CACHE_ROOT": "{scratch}/elsewhere"})
        assert self._cache(tmp_path, case) == f"{_scratch(tmp_path)}/elsewhere"

    def test_the_default_wins_over_an_inherited_cache_root(self, tmp_path, monkeypatch):
        monkeypatch.setenv("PANTHER_IVY_STATUSLINE_CACHE_ROOT", "/live/statusline-cache")
        assert self._cache(tmp_path, _case(prompt="go")) == f"{_scratch(tmp_path)}/statusline-cache"


class TestARunIsItsOwnSession:
    def test_an_inherited_session_id_is_not_passed_on(self, tmp_path, monkeypatch):
        monkeypatch.setenv("IVY_SESSION_ID", "the-launching-session")
        session = ScriptedSession()
        _record(tmp_path, _case(prompt="go"), session)
        assert "IVY_SESSION_ID" not in session.opened[0]["env"]

    @pytest.mark.parametrize("var", ["CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID"])
    def test_the_launching_sessions_claude_ids_are_not_passed_on(self, tmp_path, monkeypatch, var):
        monkeypatch.setenv(var, "the-launching-session")
        session = ScriptedSession()
        _record(tmp_path, _case(prompt="go"), session)
        assert var not in session.opened[0]["env"]

    def test_a_case_may_still_name_one(self, tmp_path, monkeypatch):
        monkeypatch.setenv("IVY_SESSION_ID", "the-launching-session")
        session = ScriptedSession()
        _record(tmp_path, _case(prompt="go", env={"IVY_SESSION_ID": ""}), session)
        assert session.opened[0]["env"]["IVY_SESSION_ID"] == ""

    def test_obs_expands_in_messages_and_env(self, tmp_path):
        session = ScriptedSession()
        out = _record(tmp_path, _case(messages=["read {obs}/sessions"], env={"PROBE_LOG": "{obs}/sessions/x.log"}), session)
        assert session.sent == [f"read {out / 'obs'}/sessions"]
        assert session.opened[0]["env"]["PROBE_LOG"] == f"{out / 'obs'}/sessions/x.log"

    def test_sid_expands_once_the_run_has_one_and_obs_is_the_runs(self, tmp_path):
        session = ScriptedSession()
        out = _record(tmp_path, _case(messages=["look in sessions/{sid}/"]), session)
        [call] = session.opened
        sid = _sid(call)
        assert session.sent == [f"look in sessions/{sid}/"]
        assert _run_json(out)["session_id"] == sid
        assert call["env"]["IVY_OBSERVABILITY_DIR"] == str(out / "obs")

    def test_a_transient_of_the_session_resolves_inside_the_runs_obs_directory(self, tmp_path, monkeypatch):
        hooks = str(PLUGIN_ROOT / "hooks" / "scripts")
        if hooks not in sys.path:
            sys.path.insert(0, hooks)
        from lib.side_state import GATE_TALLY, SESSION_ACTIVITY, side_state

        session = ScriptedSession()
        out = _record(tmp_path, _case(prompt="go"), session)
        # What the run's hooks see: the harness's redirect, from the environment it gave the session.
        monkeypatch.setenv("IVY_OBSERVABILITY_DIR", session.opened[0]["env"]["IVY_OBSERVABILITY_DIR"])
        store = side_state({"session_id": "probed-session"})
        assert store.touch(SESSION_ACTIVITY).applied
        assert store.append(GATE_TALLY, "g4", "SOUND").applied
        folder = out / "obs" / "sessions" / "probed-session"
        assert (folder / "session-activity").is_file()
        assert (folder / "gate-tally" / "g4.json").is_file()
        kept = [p for p in tmp_path.rglob("*") if p.name in ("session-activity", "g4.json")]
        assert kept and all(out / "obs" in p.parents for p in kept), kept


# ---------------------------------------------------------------------------- the scratch tree


def _git(*args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.email=probe@example.invalid", "-c", "user.name=probe", *args],
        env=_ENV, check=True, capture_output=True,
    )


def _tree(root: Path) -> Path:
    src = root / "protocol-testing" / "bgp"
    (src / "bgp_stack").mkdir(parents=True)
    (src / "bgp_stack" / "bgp_frame.ivy").write_text("#lang ivy1.7\n")
    (src / "README.md").write_text("bgp\n")
    for excluded in (".ivy-index", ".panther-ivy", ".observability"):
        (src / excluded).mkdir()
        (src / excluded / "state").write_text("x")
        (src / "bgp_stack" / excluded).mkdir()
        (src / "bgp_stack" / excluded / "state").write_text("x")
    return src


class TestTheScratchTree:
    COPY = {"protocol-testing/bgp": "protocol-testing/bgp"}

    def test_the_tree_lands_as_real_files_without_the_three_state_dirs(self, tmp_path, capsys):
        repo = tmp_path / "repo"
        src = _tree(repo)
        (src / "bgp_stack" / "alias.ivy").symlink_to(src / "bgp_stack" / "bgp_frame.ivy")
        _git("init", "-q", str(repo))
        out = _record(tmp_path, _case(prompt="go", setup={"copy_tree": self.COPY}), launch=repo)
        dest = out / "scratch" / "protocol-testing" / "bgp"
        assert (dest / "bgp_stack" / "bgp_frame.ivy").read_text() == "#lang ivy1.7\n"
        alias = dest / "bgp_stack" / "alias.ivy"
        assert alias.is_file() and not alias.is_symlink()
        for excluded in (".ivy-index", ".panther-ivy", ".observability"):
            assert not (dest / excluded).exists()
            assert not (dest / "bgp_stack" / excluded).exists()
        printed = capsys.readouterr().out
        assert "[wire-probe] setup: copied protocol-testing/bgp to protocol-testing/bgp (3 files)\n" in printed

    def test_no_copy_tree_copies_nothing_and_needs_no_repository(self, tmp_path, capsys):
        _record(tmp_path, _case(prompt="go", setup={}))
        assert "setup: copied" not in capsys.readouterr().out

    def test_scratch_files_overlay_the_copied_tree(self, tmp_path):
        repo = tmp_path / "repo"
        _tree(repo)
        _git("init", "-q", str(repo))
        setup = {"copy_tree": self.COPY, "scratch_files": {"protocol-testing/bgp/README.md": "seeded\n"}}
        out = _record(tmp_path, _case(prompt="go", cwd="{scratch}", setup=setup), launch=repo)
        dest = out / "scratch" / "protocol-testing" / "bgp"
        assert (dest / "bgp_stack" / "bgp_frame.ivy").is_file()
        assert (dest / "README.md").read_text() == "seeded\n"


class TestTheRepositoryRoot:
    def test_a_plain_work_tree_is_its_own_root(self, tmp_path):
        repo = tmp_path / "repo"
        (repo / "a" / "b").mkdir(parents=True)
        _git("init", "-q", str(repo))
        assert repository_root(repo / "a" / "b") == repo.resolve()

    def test_a_submodule_reaches_its_superproject(self, tmp_path):
        inner, outer = tmp_path / "inner", tmp_path / "outer"
        for repo in (inner, outer):
            _git("init", "-q", str(repo))
            (repo / "f").write_text("x")
            _git("-C", str(repo), "add", "f")
            _git("-C", str(repo), "commit", "-q", "-m", "init")
        _git("-C", str(outer), "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(inner), "sub")
        (outer / "sub" / "deep").mkdir()
        assert repository_root(outer / "sub" / "deep") == outer.resolve()

    def test_outside_any_work_tree_there_is_none(self, tmp_path):
        assert repository_root(tmp_path) is None

    def test_a_submodule_checkout_reaches_its_outermost_superproject(self):
        # This checkout: the plugin repo inside panther_ivy inside PANTHER. A standalone clone or an
        # archive has no superproject, and the case has nothing to measure there.
        sup = subprocess.run(
            ["git", "-C", str(PLUGIN_ROOT), "rev-parse", "--show-superproject-working-tree"],
            env=_ENV, capture_output=True, text=True,
        )
        if sup.returncode != 0 or not sup.stdout.strip():
            pytest.skip("the plugin is not checked out as a submodule here")
        root = repository_root(PLUGIN_ROOT)
        assert PLUGIN_ROOT.resolve().is_relative_to(root)
        assert Path(sup.stdout.strip()).resolve().is_relative_to(root)
        outer = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--show-superproject-working-tree"],
            env=_ENV, capture_output=True, text=True,
        )
        assert not outer.stdout.strip()


# ------------------------------------------------------------------------------------------ ARM


class TestArmBetweenTurns:
    def test_arm_sends_nothing_writes_its_files_then_marks_executables(self, tmp_path, capsys):
        session = ScriptedSession()
        arm = {"files": {"bin/ps": "#!/bin/sh\nsleep 10\n", "x.pid": "424242"}, "executable": ["bin/ps"]}
        out = _record(tmp_path, _case(messages=["turn one", "ARM", "turn two"], arm=arm), session)
        assert session.sent == ["turn one", "turn two"]
        ps = out / "scratch" / "bin" / "ps"
        assert ps.read_text() == "#!/bin/sh\nsleep 10\n"
        assert ps.stat().st_mode & stat.S_IXUSR
        assert (out / "scratch" / "x.pid").read_text() == "424242"
        armed = [line for line in capsys.readouterr().out.splitlines() if line.startswith("[wire-probe] armed: ")]
        assert armed == [
            "[wire-probe] armed: wrote bin/ps",
            "[wire-probe] armed: wrote x.pid",
            "[wire-probe] armed: chmod +x bin/ps",
        ]

    def test_an_already_seeded_file_can_be_armed_alone(self, tmp_path):
        """``setup.scratch_files`` writes the seed inert; ``arm`` only flips it, between turns."""
        seen: dict = {}

        def opened(call):
            seen["before"] = (Path(call["cwd"]) / "bin" / "ps").stat().st_mode & stat.S_IXUSR

        case = _case(
            messages=["hi", "ARM"],
            cwd="{scratch}",
            setup={"scratch_files": {"bin/ps": "#!/bin/sh\n"}},
            arm={"executable": ["bin/ps"]},
        )
        out = _record(tmp_path, case, ScriptedSession(on_open=opened))
        assert not seen["before"]
        assert (out / "scratch" / "bin" / "ps").stat().st_mode & stat.S_IXUSR

    def test_an_arm_that_raises_kills_the_child_then_closes_it(self, tmp_path):
        """An ARM that raises must not orphan ``claude``: the session is aborted, then closed."""
        outside = tmp_path / "outside"
        outside.mkdir()

        def opened(call):
            # Staging checked the path before scratch existed; a link the session makes is not.
            (Path(call["cwd"]) / "bin").symlink_to(outside)

        session = ScriptedSession(on_open=opened)
        case = _case(messages=["turn one", "ARM"], cwd="{scratch}", arm={"files": {"bin/ps": "#!/bin/sh\n"}})
        with pytest.raises(RecordingError, match="arm path leaves scratch") as excinfo:
            _record(tmp_path, case, session)
        assert session.calls == ["open", "say", "abort", "close"]
        assert not (outside / "ps").exists(), "nothing is written through the link"
        assert isinstance(excinfo.value.__cause__, ValueError)

    def test_sid_expands_in_a_file_name_and_its_content(self, tmp_path, capsys):
        session = ScriptedSession()
        arm = {"files": {"pids/mcp-000000000000-{sid}-7.pid": "{sid}"}}
        out = _record(tmp_path, _case(messages=["hi", "ARM"], arm=arm), session)
        sid = _sid(session.opened[0])
        assert (out / "scratch" / "pids" / f"mcp-000000000000-{sid}-7.pid").read_text() == sid
        assert f"[wire-probe] armed: wrote pids/mcp-000000000000-{sid}-7.pid\n" in capsys.readouterr().out

    def test_an_obs_path_lands_in_the_runs_observability_directory(self, tmp_path):
        session = ScriptedSession()
        arm = {"files": {"{obs}/sessions/{sid}/ivy-mcp-2099-01-01T000000-1.log": "booting\n"}}
        out = _record(tmp_path, _case(messages=["hi", "ARM"], arm=arm), session)
        log = out / "obs" / "sessions" / _sid(session.opened[0]) / "ivy-mcp-2099-01-01T000000-1.log"
        assert log.read_text() == "booting\n"


class TestTheLivePidSleeper:
    @staticmethod
    def _pid(capsys) -> int:
        return int(re.search(r"\[wire-probe\] live_pid child (\d+)\n", capsys.readouterr().out).group(1))

    def test_live_pid_expands_in_a_file_name_and_its_content(self, tmp_path):
        session = ScriptedSession()
        arm = {"files": {"pids/mcp-000000000000-{sid}-{live_pid}.pid": "{live_pid}"}}
        out = _record(tmp_path, _case(messages=["hi", "ARM"], arm=arm), session)
        meta = _run_json(out)
        target = out / "scratch" / "pids" / f"mcp-000000000000-{meta['session_id']}-{meta['live_pid']}.pid"
        assert target.read_text() == str(meta["live_pid"])

    def test_the_sleeper_is_a_live_child_while_the_session_runs_and_is_reaped(self, tmp_path, capsys):
        seen: dict = {}

        def opened(call):
            seen["pid"] = self._pid(capsys)
            os.kill(seen["pid"], 0)  # alive while the session runs

        out = _record(tmp_path, _case(messages=["hi", "ARM"], arm={"files": {"x.pid": "{live_pid}"}}), ScriptedSession(on_open=opened))
        meta = _run_json(out)
        assert meta["live_pid"] == seen["pid"] != os.getpid()
        assert meta["live_pid_outcome"] == "alive at the end; reaped by the harness"
        with pytest.raises(ProcessLookupError):
            os.kill(seen["pid"], 0)

    def test_a_sleeper_ended_during_the_run_is_reported(self, tmp_path, capsys):
        def opened(call):
            os.kill(self._pid(capsys), signal.SIGTERM)  # what SessionEnd's cleanup does
            time.sleep(1)  # the child exits at once; the harness reaps it when the run ends

        out = _record(tmp_path, _case(messages=["hi", "ARM"], arm={"files": {"x.pid": "{live_pid}"}}), ScriptedSession(on_open=opened))
        assert _run_json(out)["live_pid_outcome"] == f"exited during the run (returncode {-signal.SIGTERM})"

    def test_no_sleeper_when_the_arm_does_not_name_it(self, tmp_path):
        out = _record(tmp_path, _case(messages=["hi", "ARM"], arm={"files": {"x.pid": "{sid}"}}))
        assert "live_pid" not in _run_json(out)


# ----------------------------------------------------------------------------------------- KILL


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


def _killed(proc: subprocess.Popen) -> bool:
    try:
        return proc.wait(timeout=5) == -signal.SIGKILL
    except subprocess.TimeoutExpired:
        return False


def _seeding(seed) -> ScriptedSession:
    """A session that, once open, seeds PID files: ``seed(<observability dir>/sessions, sid)``."""

    def opened(call):
        sessions = Path(os.path.normpath(call["env"]["IVY_OBSERVABILITY_DIR"])) / "sessions"
        seed(sessions, _sid(call))

    return ScriptedSession(on_open=opened)


def _pid_file(folder: Path, name: str, pid: int) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(f"{pid}\n")


def _kill_case(mode: str, **fields) -> dict:
    return _case(messages=["before", f"KILL:{mode}", "after"], **fields)


class TestKillTakesThisRunsServer:
    def test_kill_mcp_sigkills_this_sessions_one_live_server(self, tmp_path, children, capsys):
        server = children()
        session = _seeding(lambda s, sid: _pid_file(s / sid, f"mcp-{HASH}-{sid}-{server.pid}.pid", server.pid))
        _record(tmp_path, _kill_case("mcp"), session)
        assert _killed(server)
        sid = _sid(session.opened[0])
        assert f"[wire-probe] KILL:mcp SIGKILLed PID {server.pid} (mcp-{HASH}-{sid}-{server.pid}.pid)\n" in capsys.readouterr().out
        assert session.sent == ["before", "after"], "a KILL line reaches no session"

    def test_kill_lsp_takes_an_lsp_file_whatever_session_its_tag_names(self, tmp_path, children):
        server = children()
        tag = "01234567-89ab-4cde-8f01-23456789abcd"
        _record(tmp_path, _kill_case("lsp"), _seeding(lambda s, sid: _pid_file(s / sid, f"lsp-{HASH}-{tag}-{server.pid}.pid", server.pid)))
        assert _killed(server)

    def test_kill_lsp_finds_an_lsp_file_in_another_sessions_folder(self, tmp_path, children, capsys):
        # An LSP that borrowed another session's id files its PID file under that id's folder;
        # inside the run's own sessions directory it is still this run's server.
        server = children()
        borrowed = "01234567-89ab-4cde-8f01-23456789abcd"
        _record(tmp_path, _kill_case("lsp"), _seeding(lambda s, sid: _pid_file(s / borrowed, f"lsp-{HASH}-{borrowed}-{server.pid}.pid", server.pid)))
        assert _killed(server)
        assert f"KILL:lsp SIGKILLed PID {server.pid} (lsp-{HASH}-{borrowed}-{server.pid}.pid)" in capsys.readouterr().out

    def test_a_cases_own_observability_directory_inside_the_run_is_read(self, tmp_path, children):
        server = children()
        session = _seeding(lambda s, sid: _pid_file(s / sid, f"mcp-{HASH}-{sid}-{server.pid}.pid", server.pid))
        _record(tmp_path, _kill_case("mcp", env={"IVY_OBSERVABILITY_DIR": "{obs}/../other-obs"}), session)
        assert _killed(server)
        assert (tmp_path / "run" / "other-obs" / "sessions").is_dir()

    def test_an_observability_directory_in_the_runs_scratch_is_read(self, tmp_path, children):
        # ``{scratch}/obs``, the containment several cases use: scratch is as private to the run
        # as the run directory, though it lives under the temp root.
        server = children()
        session = _seeding(lambda s, sid: _pid_file(s / sid, f"mcp-{HASH}-{sid}-{server.pid}.pid", server.pid))
        _record(tmp_path, _kill_case("mcp", env={"IVY_OBSERVABILITY_DIR": "{scratch}/obs"}), session)
        assert _killed(server)


class TestKillRefusesWhatIsNotExactlyOneServer:
    def _refused(self, tmp_path, mode, session, match):
        with pytest.raises(RecordingError, match=match) as excinfo:
            _record(tmp_path, _kill_case(mode), session)
        assert session.calls == ["open", "say", "abort", "close"], "the session is ended first"
        assert isinstance(excinfo.value.__cause__, ValueError)
        assert excinfo.value.error["line"] == f"KILL:{mode}"
        return str(excinfo.value)

    def test_zero_matches_is_refused(self, tmp_path):
        self._refused(tmp_path, "mcp", ScriptedSession(), "exactly one live mcp server")

    def test_kill_mcp_is_anchored_on_this_runs_session(self, tmp_path, children):
        peer = children()
        session = _seeding(lambda s, sid: _pid_file(s / sid, f"mcp-{HASH}-a-peer-session-{peer.pid}.pid", peer.pid))
        self._refused(tmp_path, "mcp", session, "found 0")
        assert peer.poll() is None

    def test_kill_mcp_never_reads_a_peer_sessions_folder(self, tmp_path, children):
        # Even a file tagged with this session's id is not looked at outside its own folder.
        stray = children()
        session = _seeding(lambda s, sid: _pid_file(s / "a-peer-session", f"mcp-{HASH}-{sid}-{stray.pid}.pid", stray.pid))
        self._refused(tmp_path, "mcp", session, "found 0")
        assert stray.poll() is None

    def test_one_mode_never_takes_the_others_file(self, tmp_path, children):
        mcp = children()
        session = _seeding(lambda s, sid: _pid_file(s / sid, f"mcp-{HASH}-{sid}-{mcp.pid}.pid", mcp.pid))
        self._refused(tmp_path, "lsp", session, "found 0")
        assert mcp.poll() is None

    def test_several_live_matches_are_refused_and_none_is_signalled(self, tmp_path, children):
        first, second = children(), children()

        def seed(sessions, sid):
            _pid_file(sessions / "unknown", f"lsp-{HASH}-unknown-{first.pid}.pid", first.pid)
            _pid_file(sessions / sid, f"lsp-{HASH}-{sid}-{second.pid}.pid", second.pid)

        self._refused(tmp_path, "lsp", _seeding(seed), "found 2")
        assert first.poll() is None and second.poll() is None


class TestWhatKillNeverSignals:
    def test_dead_files_are_skipped_and_named(self, tmp_path, children, capsys):
        gone = children()
        gone.kill()
        gone.wait(timeout=5)
        server = children()

        def seed(sessions, sid):
            _pid_file(sessions / sid, f"mcp-{HASH}-{sid}-{gone.pid}.pid", gone.pid)
            _pid_file(sessions / sid, f"mcp-{HASH}-{sid}-{server.pid}.pid", server.pid)

        session = _seeding(seed)
        _record(tmp_path, _kill_case("mcp"), session)
        assert _killed(server)
        sid = _sid(session.opened[0])
        assert f"[wire-probe] skipped dead: mcp-{HASH}-{sid}-{gone.pid}.pid\n" in capsys.readouterr().out

    def test_the_harness_is_spared(self, tmp_path):
        harness = os.getpid()
        session = _seeding(lambda s, sid: _pid_file(s / sid, f"mcp-{HASH}-{sid}-{harness}.pid", harness))
        with pytest.raises(RecordingError, match="found 0") as excinfo:
            _record(tmp_path, _kill_case("mcp"), session)
        assert f"-{harness}.pid (the harness)" in str(excinfo.value)

    def test_the_live_pid_sleeper_is_spared_and_does_not_hide_the_real_server(self, tmp_path, children, capsys):
        server = children()
        case = _case(
            messages=["before", "ARM", "KILL:mcp", "after"],
            arm={"files": {f"{{obs}}/sessions/{{sid}}/mcp-{HASH}-{{sid}}-{{live_pid}}.pid": "{live_pid}"}},
        )
        session = _seeding(lambda s, sid: _pid_file(s / sid, f"mcp-{HASH}-{sid}-{server.pid}.pid", server.pid))
        out = _record(tmp_path, case, session)
        assert _killed(server)
        meta = _run_json(out)
        assert meta["live_pid_outcome"] == "alive at the end; reaped by the harness"
        spared = f"spared: mcp-{HASH}-{meta['session_id']}-{meta['live_pid']}.pid ({{live_pid}})"
        assert f"[wire-probe] {spared}\n" in capsys.readouterr().out


# ------------------------------------------------------------------- how a recording ends


class TestARecordingErrorCompletesTheRecord:
    """An error in the harness's own work after the session started leaves a complete record."""

    def _failed(self, tmp_path, case, session):
        with pytest.raises(RecordingError) as excinfo:
            _record(tmp_path, case, session)
        return excinfo.value, _run_json(tmp_path / "run")

    def test_a_kill_with_no_server_completes_the_record_then_raises(self, tmp_path):
        error, meta = self._failed(tmp_path, _kill_case("mcp"), ScriptedSession())
        assert meta["returncode"] == 0
        assert isinstance(meta["seconds"], float) and meta["ended_at"]
        recorded = meta["recording_error"]
        assert (recorded["kind"], recorded["message"], recorded["line"]) == ("ValueError", 2, "KILL:mcp")
        assert "exactly one live mcp server" in recorded["text"]
        assert "_kill_server" in recorded["traceback"] and recorded["traceback"].startswith("Traceback")
        assert error.error == recorded
        assert error.out == tmp_path / "run"
        assert str(error).startswith("KILL:mcp at message 2: KILL:mcp needs exactly one live mcp server")

    def test_only_the_messages_sent_are_kept_once_it_ends(self, tmp_path):
        _, meta = self._failed(tmp_path, _kill_case("mcp"), ScriptedSession())
        assert meta["messages"] == ["before"], "the line after the KILL was never sent"

    def test_scratch_is_copied_into_the_record_and_removed_from_the_temp_root(self, tmp_path):
        case = _kill_case("mcp", setup={"scratch_files": {"a.txt": "seed"}})
        self._failed(tmp_path, case, ScriptedSession())
        assert (tmp_path / "run" / "scratch" / "a.txt").read_text() == "seed"
        assert not (tmp_path / "temp" / "ivy-wire-probe" / "run").exists()

    def test_the_ended_sessions_exit_code_is_kept(self, tmp_path):
        _, meta = self._failed(tmp_path, _kill_case("mcp"), ScriptedSession(codes=[-9]))
        assert meta["returncode"] == -9

    def test_an_error_in_the_session_port_is_one_too(self, tmp_path):
        def say(message):
            if message == "after":
                raise RuntimeError("the port broke")
            return True

        session = ScriptedSession(on_say=say)
        error, meta = self._failed(tmp_path, _case(messages=["before", "SLEEP:0", "after"]), session)
        recorded = meta["recording_error"]
        assert (recorded["kind"], recorded["message"], recorded["line"]) == ("RuntimeError", 3, "after")
        assert str(error) == "RuntimeError at message 3: the port broke"
        assert session.calls == ["open", "say", "say", "abort", "close"]

    def test_an_error_after_the_drive_ended_names_no_line(self, tmp_path):
        session = ScriptedSession(codes=[RuntimeError("the close broke")])
        error, meta = self._failed(tmp_path, _case(messages=["first"]), session)
        recorded = meta["recording_error"]
        assert (recorded["kind"], recorded["message"], recorded["line"]) == ("RuntimeError", None, None)
        assert str(error) == "RuntimeError: the close broke"
        assert "returncode" not in meta, "the close that would give it failed"

    def test_teardown_and_the_sleeper_are_still_put_right(self, tmp_path):
        target = tmp_path / "live" / "a.ivy"
        target.parent.mkdir()
        target.write_bytes(b"seeded\n")

        def opened(call):
            (Path(call["cwd"]) / "a.ivy").write_bytes(b"rewritten\n")

        case = _case(
            messages=["before", "ARM", "KILL:mcp"],
            teardown=["a.ivy"],
            arm={"files": {"x.pid": "{live_pid}"}},
        )
        _, meta = self._failed(tmp_path, case, ScriptedSession(on_open=opened))
        assert target.read_bytes() == b"seeded\n"
        assert meta["live_pid_outcome"] == "alive at the end; reaped by the harness"
        with pytest.raises(ProcessLookupError):
            os.kill(meta["live_pid"], 0)

    def test_a_kill_whose_observability_folder_became_a_link_out_of_the_run_is_refused(self, tmp_path, children):
        # Staging resolved ``{scratch}/obs`` before scratch existed; the session replacing it with a
        # link to another folder is caught when the line is performed, and nothing is signalled.
        elsewhere = tmp_path / "elsewhere"
        stray = children()

        def opened(call):
            _pid_file(elsewhere / "sessions" / _sid(call), f"mcp-{HASH}-{_sid(call)}-{stray.pid}.pid", stray.pid)
            Path(call["env"]["IVY_OBSERVABILITY_DIR"]).symlink_to(elsewhere)

        case = _kill_case("mcp", env={"IVY_OBSERVABILITY_DIR": "{scratch}/obs"})
        _, meta = self._failed(tmp_path, case, ScriptedSession(on_open=opened))
        assert "outside the run directory and its scratch" in meta["recording_error"]["text"]
        assert stray.poll() is None


class TestAnOperatorInterrupt:
    def test_the_record_is_completed_and_the_interrupt_raised_again(self, tmp_path):
        def say(message):
            raise KeyboardInterrupt

        session = ScriptedSession(on_say=say)
        with pytest.raises(KeyboardInterrupt):
            _record(tmp_path, _case(messages=["first"], setup={"scratch_files": {"a.txt": "seed"}}), session)
        meta = _run_json(tmp_path / "run")
        recorded = meta["recording_error"]
        assert (recorded["kind"], recorded["message"], recorded["line"]) == ("interrupted by the operator", 1, "first")
        assert meta["ended_at"]
        assert (tmp_path / "run" / "scratch" / "a.txt").read_text() == "seed"
        assert session.calls == ["open", "say", "abort", "close"]


class TestAFailedSeed:
    def test_the_main_session_is_not_launched_and_the_record_is_completed(self, tmp_path, capsys):
        session = ScriptedSession(codes=[1])
        out = _record(tmp_path, _case(prompt="then this", seed={"prompt": "plant it"}), session)
        meta = _run_json(out)
        assert len(session.opened) == 1, "only the seed ran"
        assert meta["seed_returncode"] == 1
        assert "returncode" not in meta, "no main process existed"
        assert meta["ended_at"]
        assert meta["messages"] == []
        assert "recording_error" not in meta
        assert "seed session failed (rc=1); the main session is not launched" in capsys.readouterr().out

    def test_a_seed_that_succeeds_leaves_the_main_session_its_own_code(self, tmp_path):
        meta = _run_json(_record(tmp_path, _case(prompt="then this", seed={"prompt": "plant it"}), ScriptedSession(codes=[0, 3])))
        assert (meta["seed_returncode"], meta["returncode"]) == (0, 3)


class TestATurnWithNoResult:
    def test_it_ends_the_drive_and_is_named_with_only_the_messages_sent(self, tmp_path):
        session = ScriptedSession(on_say=lambda message: message != "second")
        out = _record(tmp_path, _case(messages=["first", "SLEEP:0", "second", "third"]), session)
        meta = _run_json(out)
        assert session.sent == ["first", "second"]
        assert meta["messages"] == ["first", "second"]
        assert meta["no_result"] == {"message": 3, "line": "second"}
        assert "recording_error" not in meta

    def test_a_run_whose_every_turn_got_its_result_names_none(self, tmp_path):
        meta = _run_json(_record(tmp_path, _case(messages=["first", "second"])))
        assert meta["messages"] == ["first", "second"]
        assert "no_result" not in meta and "recording_error" not in meta
        assert meta["returncode"] == 0


# ----------------------------------------------------------------- the manifest check, before launch


def _manifest_case(keys: list[dict], manifest: str | None = MANIFEST) -> dict:
    setup: dict = {"manifest_keys": keys}
    if manifest is not None:
        setup["scratch_files"] = {MANIFEST_PATH: manifest}
    return _case(prompt="go", expect={"delivery": "none"}, cwd="{scratch}", setup=setup)


def _pre_launch(out: Path) -> list:
    return _run_json(out)["pre_launch"]


class TestARequirementTheManifestHolds:
    def test_the_session_is_launched_and_the_record_keeps_the_passing_check(self, tmp_path):
        session = ScriptedSession()
        out = _record(tmp_path, _manifest_case([{"path": IN_SCRATCH, "key": "demo1:2.1"}]), session)
        assert len(session.opened) == 1
        [[ok, label]] = _pre_launch(out)
        assert ok
        assert IN_SCRATCH in label and "'demo1:2.1'" in label


class TestARequirementTheManifestLacks:
    def test_nothing_is_launched_and_the_check_is_kept(self, tmp_path, capsys):
        session = ScriptedSession()
        out = _record(tmp_path, _manifest_case([{"path": IN_SCRATCH, "key": "demo1:7.7"}]), session)
        assert session.opened == []
        assert [ok for ok, _ in _pre_launch(out)] == [False]
        assert "[wire-probe] a pre-launch check failed; nothing is launched" in capsys.readouterr().out

    def test_the_run_directory_keeps_the_manifest_that_was_read(self, tmp_path):
        out = _record(tmp_path, _manifest_case([{"path": IN_SCRATCH, "key": "demo1:7.7"}]))
        assert (out / "scratch" / MANIFEST_PATH).read_text() == MANIFEST
        assert not (tmp_path / "temp" / "ivy-wire-probe" / "run").exists(), "the scratch tree under the temp root is removed"

    def test_one_missing_requirement_among_several_is_enough(self, tmp_path):
        session = ScriptedSession()
        keys = [{"path": IN_SCRATCH, "key": "demo1:2.1"}, {"path": IN_SCRATCH, "key": "demo1:7.7"}]
        out = _record(tmp_path, _manifest_case(keys), session)
        assert [ok for ok, _ in _pre_launch(out)] == [True, False]
        assert session.opened == []


class TestOnlyTheRequirementsMappingIsRead:
    @pytest.mark.parametrize(
        "key",
        ["demo1:9.9", "demo1:3.3", "demo1:4.4", "rfc"],
        ids=["an id in a requirement's text", "an id in a comment", "an id under another mapping", "a top-level key"],
    )
    def test_a_key_that_is_elsewhere_in_the_file_is_not_a_requirement(self, tmp_path, key):
        session = ScriptedSession()
        out = _record(tmp_path, _manifest_case([{"path": IN_SCRATCH, "key": key}]), session)
        assert [ok for ok, _ in _pre_launch(out)] == [False]
        assert session.opened == []


class TestAManifestThatCannotBeRead:
    def test_a_missing_manifest_fails_and_says_so(self, tmp_path):
        out = _record(tmp_path, _manifest_case([{"path": IN_SCRATCH, "key": "demo1:2.1"}], manifest=None))
        [[ok, label]] = _pre_launch(out)
        assert not ok and "missing" in label

    def test_malformed_yaml_fails_and_says_so(self, tmp_path):
        session = ScriptedSession()
        out = _record(tmp_path, _manifest_case([{"path": IN_SCRATCH, "key": "demo1:2.1"}], manifest="requirements: [unclosed\n"), session)
        [[ok, label]] = _pre_launch(out)
        assert not ok and "malformed YAML" in label
        assert session.opened == []

    @pytest.mark.parametrize(
        "manifest, why",
        [
            ("requirements: {demo1:2.1: 2026-99-99}\n", "ValueError: month must be in 1..12"),
            ("requirements: " + "[" * 5000 + "]" * 5000, "RecursionError: maximum recursion"),
        ],
        ids=["no-such-date", "nested-too-deep"],
    )
    def test_yaml_that_cannot_be_built_fails_and_says_so(self, tmp_path, manifest, why):
        session = ScriptedSession()
        case = _manifest_case([{"path": IN_SCRATCH, "key": "demo1:2.1"}], manifest=manifest)
        [[ok, label]] = _pre_launch(_record(tmp_path, case, session))
        assert not ok and f"malformed YAML ({why}" in label
        assert session.opened == []

    def test_a_manifest_with_no_requirements_mapping_fails(self, tmp_path):
        out = _record(tmp_path, _manifest_case([{"path": IN_SCRATCH, "key": "demo1:2.1"}], manifest="- demo1:2.1\n"))
        [[ok, label]] = _pre_launch(out)
        assert not ok and "no requirements mapping" in label


class TestACaseWithNoSuchCheck:
    def test_it_is_launched_and_records_an_empty_list(self, tmp_path):
        session = ScriptedSession()
        out = _record(tmp_path, _manifest_case([]), session)
        assert _pre_launch(out) == []
        assert len(session.opened) == 1

    def test_a_dry_run_reads_the_manifest_and_launches_nothing(self, tmp_path):
        session = ScriptedSession()
        out = _record(tmp_path, _manifest_case([{"path": IN_SCRATCH, "key": "demo1:7.7"}]), session, dry_run=True)
        assert [ok for ok, _ in _pre_launch(out)] == [False]
        assert session.opened == []
