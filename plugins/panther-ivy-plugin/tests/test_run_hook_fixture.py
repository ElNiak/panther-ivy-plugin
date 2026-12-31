"""The ``run_hook`` fixture: each option, on a script that prints what it was given."""

import inspect
import json
import os
import subprocess
from pathlib import Path

import pytest

from tests._hook_run import START_ENVIRONMENT, START_PYTHON, plugin_python

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def echo(tmp_path: Path) -> Path:
    """A script that prints its arguments, payload, directory, Python and environment.

    Of the environment it prints every name, but a value only for the names these
    tests set: a failed assertion prints what it compared, and the shell that runs
    the suite can hold secrets.
    """
    script = tmp_path / "echo.py"
    script.write_text(
        "import json, os, sys\n"
        "shown = ('HOOK_RUN_', 'CLAUDE_PLUGIN_ROOT')\n"
        "env = {k: v if k.startswith(shown) else '' for k, v in os.environ.items()}\n"
        "print(json.dumps({'argv': sys.argv[1:], 'payload': json.load(sys.stdin),\n"
        "                  'env': env, 'cwd': os.getcwd(), 'python': sys.executable}))\n"
    )
    return script


def _script(tmp_path: Path, body: str) -> Path:
    script = tmp_path / "hook.py"
    script.write_text(body)
    return script


def test_argv_follows_the_script_path(run_hook, echo):
    seen = run_hook(echo, {"a": 1}, argv=["--event", "Stop"])
    assert seen["argv"] == ["--event", "Stop"]
    assert seen["payload"] == {"a": 1}


def test_a_plain_run_gets_no_argument_an_empty_payload_and_this_directory(
    run_hook, echo
):
    seen = run_hook(echo)
    assert (seen["argv"], seen["payload"]) == ([], {})
    assert os.path.samefile(seen["cwd"], os.getcwd())


def test_a_hook_runs_under_the_python_the_start_script_names_for_20_seconds_at_most(
    run_hook, echo
):
    started = subprocess.run(
        [str(START_PYTHON), str(echo)], input="{}", capture_output=True, text=True,
        timeout=60, env=START_ENVIRONMENT,
    )
    assert run_hook(echo)["python"] == json.loads(started.stdout)["python"]
    assert inspect.signature(run_hook).parameters["timeout"].default == 20


def test_without_a_python_the_error_says_why_and_what_to_do_in_a_sandbox(monkeypatch):
    """The remedy in the script's own line fails in a sandbox for the same reason."""
    monkeypatch.setitem(START_ENVIRONMENT, "PATH", "/usr/bin:/bin")
    plugin_python.cache_clear()
    try:
        with pytest.raises(RuntimeError, match=r"^start-python\.sh: .*\nIn a sandbox, set UV_CACHE_DIR"):
            plugin_python()
    finally:
        plugin_python.cache_clear()


@pytest.mark.parametrize("payload", [[], "", 0, False])
def test_an_empty_payload_is_sent_as_given(run_hook, echo, payload):
    assert run_hook(echo, payload)["payload"] == payload


def test_the_plugin_root_is_added_only_when_there_is_none(run_hook, echo, monkeypatch):
    monkeypatch.delenv("CLAUDE_PLUGIN_ROOT", raising=False)
    assert run_hook(echo)["env"]["CLAUDE_PLUGIN_ROOT"] == str(PLUGIN_ROOT)
    assert "CLAUDE_PLUGIN_ROOT" not in os.environ
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", "/elsewhere")
    assert run_hook(echo)["env"]["CLAUDE_PLUGIN_ROOT"] == "/elsewhere"


def test_the_environment_is_read_at_the_call_and_env_is_laid_over_it(
    run_hook, echo, monkeypatch
):
    monkeypatch.setenv("HOOK_RUN_KEPT", "mine")
    monkeypatch.setenv("HOOK_RUN_CHANGED", "mine")
    env = run_hook(echo, env={"HOOK_RUN_CHANGED": "yours"})["env"]
    assert (env["HOOK_RUN_KEPT"], env["HOOK_RUN_CHANGED"]) == ("mine", "yours")


def test_unset_takes_a_variable_out_unless_env_gives_it(run_hook, echo, monkeypatch):
    monkeypatch.setenv("HOOK_RUN_GONE", "mine")
    monkeypatch.setenv("HOOK_RUN_REPLACED", "mine")
    names = ["HOOK_RUN_GONE", "HOOK_RUN_REPLACED", "HOOK_RUN_NEVER_SET"]
    env = run_hook(echo, unset=names, env={"HOOK_RUN_REPLACED": "yours"})["env"]
    assert "HOOK_RUN_GONE" not in env
    assert env["HOOK_RUN_REPLACED"] == "yours"


def test_without_inherit_env_is_the_whole_environment(run_hook, echo, monkeypatch):
    monkeypatch.setenv("HOOK_RUN_OUTSIDE", "mine")
    env = run_hook(echo, env={"HOOK_RUN_GIVEN": "yours"}, inherit=False)["env"]
    assert env["HOOK_RUN_GIVEN"] == "yours"
    assert "HOOK_RUN_OUTSIDE" not in env
    assert "CLAUDE_PLUGIN_ROOT" not in env


def test_cwd_is_the_directory_the_hook_starts_in(run_hook, echo, tmp_path):
    folder = tmp_path / "start"
    folder.mkdir()
    assert os.path.samefile(run_hook(echo, cwd=folder)["cwd"], folder)


def test_a_failed_hook_fails_the_run_unless_raw(run_hook, tmp_path):
    script = _script(
        tmp_path,
        "import sys\nprint('out')\nprint('why', file=sys.stderr)\nsys.exit(3)\n",
    )
    with pytest.raises(AssertionError, match="hook exited 3: .*why"):
        run_hook(script)
    proc = run_hook(script, raw=True)
    assert (proc.returncode, proc.stdout, proc.stderr) == (3, "out\n", "why\n")


def test_a_silent_hook_reads_as_an_empty_object(run_hook, tmp_path):
    assert run_hook(_script(tmp_path, "")) == {}


def test_raw_leaves_the_output_unparsed(run_hook, tmp_path):
    proc = run_hook(_script(tmp_path, f"print({json.dumps('{}')!r})\n"), raw=True)
    assert proc.stdout == '"{}"\n'


@pytest.mark.parametrize("raw", [False, True])
def test_a_hook_past_its_timeout_is_stopped(run_hook, tmp_path, raw):
    script = _script(tmp_path, "import time\ntime.sleep(30)\n")
    with pytest.raises(subprocess.TimeoutExpired):
        run_hook(script, timeout=0.2, raw=raw)
