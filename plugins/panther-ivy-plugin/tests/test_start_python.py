"""``scripts/start-python.sh``: what a program sees of it, and what it does when uv fails.

A stand-in ``uv`` answers in place of the real one, so no case needs a network or a full
cache. The real one starts once, in the test of the C parser.
"""

from __future__ import annotations

import json
import os
import select
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

from tests._hook_run import START_ENVIRONMENT, START_PYTHON, plugin_python
from tests._launchers import names_python, uv_naming
from tests._shared_helpers import iter_hook_entries, load_hooks_json

pytestmark = pytest.mark.unit

_ANSWER = "--answer-session-start"
_ANSWER_PROMPT = "--answer-prompt"
#: The event that each answer names, and what its text for the model says of the hooks.
_WHAT_THE_MODEL_READS = {
    _ANSWER: ("SessionStart", "No hook of panther-ivy-plugin runs in this session"),
    _ANSWER_PROMPT: ("UserPromptSubmit", "could not start at this prompt"),
}
_LAST_PYTHON = ".claude/panther-ivy-plugin/hook-python"
#: Shell code after which a file opens and refuses its bytes, as on a full disk.
_FULL_DISK = "trap '' XFSZ && ulimit -f 0"


@pytest.fixture
def environment(tmp_path: Path) -> dict[str, str]:
    """A ``PATH`` whose ``uv`` names the plugin's Python, and a ``HOME`` that is empty."""
    home = tmp_path / "home"
    home.mkdir()
    return {"PATH": f"{uv_naming(tmp_path / 'bin')}:/usr/bin:/bin", "HOME": str(home)}


@pytest.fixture
def hook(tmp_path: Path) -> Path:
    """A hook script that repeats its input, writes to both streams and refuses the call."""
    script = tmp_path / "plugin root" / "hooks" / "scripts" / "refuse.py"
    script.parent.mkdir(parents=True)
    script.write_text(
        "import sys\n"
        "print(sys.argv[1:], sys.stdin.read())\n"
        "print('refused', file=sys.stderr)\n"
        "sys.exit(2)\n"
    )
    return script


@pytest.fixture(params=_WHAT_THE_MODEL_READS)
def answer(request) -> str:
    """The option of each hook command that answers in its hook's place."""
    return request.param


def _uv(tmp_path: Path, body: str) -> None:
    """Replace the stand-in ``uv`` with one that writes to its error output, then runs *body*."""
    program = tmp_path / "bin" / "uv"
    program.write_text(f"#!/bin/sh\necho 'uv says why' >&2\n{body}")
    program.chmod(0o755)


def _start(
    environment: dict[str, str], *arguments: str | Path, timeout: float = 60, **options
) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(START_PYTHON), *map(str, arguments)],
        capture_output=True, text=True, timeout=timeout, env=environment, **options,
    )


def test_a_hooks_streams_arguments_and_exit_code_are_its_own(tmp_path, environment, hook):
    _uv(tmp_path, f'cat >/dev/null\n{names_python(plugin_python())}')  # Leaves the input alone.
    done = _start(environment, hook, "--event", "Stop", input="{}")
    assert (done.stdout, done.stderr) == ("['--event', 'Stop'] {}\n", "refused\n")
    assert done.returncode == 2


def test_the_program_gets_no_open_file_of_the_scripts_own(environment):
    program = (
        "import os\n"
        "for number in range(3, 64):\n"
        "    try: os.fstat(number)\n"
        "    except OSError: continue\n"
        "    print(number)\n"
    )
    done = _start(environment, "-c", program)
    assert (done.returncode, done.stdout) == (0, "")


def _run_as_hooks_json_does(environment: dict[str, str], hook: Path) -> subprocess.CompletedProcess:
    """Start *hook* under its own plugin root, with a command of ``hooks.json`` as it stands."""
    root = hook.parents[2]
    (root / "scripts").mkdir()
    shutil.copy2(START_PYTHON, root / "scripts")
    _matcher, command = next(iter_hook_entries(load_hooks_json(), "Stop"))
    start, path, _script = command.partition('"${CLAUDE_PLUGIN_ROOT}/hooks/scripts/')
    return subprocess.run(
        ["/bin/sh", "-c", f'{start}{path}refuse.py" --id g2'],
        input="", capture_output=True, text=True, timeout=60,
        env={**environment, "CLAUDE_PLUGIN_ROOT": str(root)},
    )


def test_a_command_of_hooks_json_works_under_a_root_with_a_space(environment, hook):
    done = _run_as_hooks_json_does(environment, hook)
    assert (done.returncode, done.stdout) == (2, "['--id', 'g2'] \n")


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("BASH_ENV", "startup.sh"),
        ("POSIXLY_CORRECT", "1"),
        ("PYTHONHOME", "/nowhere"),
        ("SECONDS", str(2**63 - 2)),  # bash counts on from it, and past the last number.
    ],
)
def test_no_shell_setting_of_a_session_stops_a_hook(tmp_path, environment, hook, variable, value):
    """Each is harmless to a ``python3`` that is started directly, or was meant for another."""
    if variable == "BASH_ENV":
        startup = tmp_path / value
        startup.write_text("echo noise\nexit 0\n")
        value = str(startup)
    done = _run_as_hooks_json_does({**environment, variable: value}, hook)
    assert (done.returncode, done.stdout) == (2, "['--id', 'g2'] \n")
    assert done.stderr.splitlines()[-1] == "refused"


@pytest.mark.parametrize("root", ["root", "a root with a space"])
@pytest.mark.parametrize(
    "setting",
    [{"BASH_ENV": "echo noise"}, {"BASH_ENV": "exit 0"}, {"SHELLOPTS": "noexec"}],
    ids=["a file that prints", "a file that ends the shell", "an option that runs nothing"],
)
def test_no_shell_setting_touches_the_answer_of_a_script_started_by_its_path(
    tmp_path, environment, setting, root
):
    """The commands of skills and command files start it so, and the model reads the answer."""
    script = tmp_path / root / START_PYTHON.name
    script.parent.mkdir()
    shutil.copy2(START_PYTHON, script)
    if "BASH_ENV" in setting:
        startup = tmp_path / "startup.sh"
        startup.write_text(f"{setting['BASH_ENV']}\n")
        setting = {"BASH_ENV": str(startup)}
    done = subprocess.run(
        [str(script), "-c", "import sys; print(sys.argv[1:])", "a b"],
        capture_output=True, text=True, timeout=60, env={**environment, **setting},
    )
    assert (done.returncode, done.stdout, done.stderr) == (0, "['a b']\n", "")


@pytest.mark.parametrize(
    ("variable", "value"),
    [("BASH_ENV", "startup.sh"), ("SHELLOPTS", "pipefail")],
)
def test_a_uv_that_is_a_bash_script_answers_with_the_path_alone(
    tmp_path, environment, hook, variable, value
):
    """Where SHELLOPTS is exported, bash hands a shell's own options to each bash it starts."""
    wrapper = tmp_path / "bin" / "uv"
    text = wrapper.read_text()
    assert text.startswith("#!/bin/sh\n")
    reads_an_unset_variable = '#!/bin/bash\n[ -z "$NOT_SET_ANYWHERE" ] || exit 1'
    wrapper.write_text(text.replace("#!/bin/sh", reads_an_unset_variable, 1))
    if variable == "BASH_ENV":
        startup = tmp_path / value
        startup.write_text("echo noise\n")
        value = str(startup)
    done = _run_as_hooks_json_does({**environment, variable: value}, hook)
    assert (done.returncode, done.stdout) == (2, "['--id', 'g2'] \n")


def test_the_script_never_exits_2_in_the_posix_mode_of_bash(environment, remedy):
    """Claude Code reads a hook's exit 2 as the refusal of a tool call, or of a prompt."""
    done = _start({**environment, "POSIXLY_CORRECT": "1"}, "-c", "")
    assert done.returncode == 1


@pytest.mark.parametrize("option", [[], *([option] for option in _WHAT_THE_MODEL_READS)])
def test_a_hook_that_is_gone_refuses_nothing(environment, hook, option):
    """Python itself exits 2 for a file that is not there, and most hooks carry no option."""
    hook.unlink()
    done = _start(environment, *option, hook, input="{}")
    assert (done.returncode, done.stdout) == (1, "")


@pytest.mark.parametrize("second", [_ANSWER, _ANSWER_PROMPT, "--answer-later"])
def test_a_second_option_refuses_no_prompt_and_no_session(environment, hook, answer, second):
    """Python itself exits 2 for an option it does not know."""
    done = _start(environment, answer, second, hook, input="{}")
    assert (done.returncode, done.stdout) == (1, "")


def test_a_script_that_an_update_has_half_written_refuses_nothing(
    tmp_path, environment, hook, answer
):
    """bash exits 2 where a file ends in the middle of a function."""
    text = START_PYTHON.read_text()
    half = tmp_path / START_PYTHON.name
    half.write_text(text[: text.index("explain_failure() {") + 40])
    done = subprocess.run(
        ["bash", "-p", str(half), answer, str(hook)],
        input="{}", capture_output=True, text=True, timeout=60, env=environment,
    )
    assert "syntax error" in done.stderr
    assert (done.returncode, done.stdout) == (1, "")


@pytest.mark.parametrize("shell", [[], ["/bin/sh", "-c", 'bash "$0" "$@"']], ids=["", "shell"])
def test_the_program_takes_the_place_of_the_script(environment, shell):
    """One process: the program's parent is who started the script, and a signal ends it.

    A command of ``hooks.json`` starts in a shell, which gives its place away too.
    """
    program = "import os, time; print(os.getpid(), os.getppid(), flush=True); time.sleep(30)"
    started = subprocess.Popen(
        [*shell, str(START_PYTHON), "-c", program],
        stdout=subprocess.PIPE, text=True, env=environment,
    )
    try:
        assert started.stdout.readline().split() == [str(started.pid), str(os.getpid())]
        started.terminate()
        assert started.wait(timeout=20) == -signal.SIGTERM
    finally:
        started.kill()
        started.communicate()


#: The part of a uv that has a Python 3.11 of its own, and a ``uv.toml`` that says
#: ``python-preference = "only-system"``: it goes on where uv may use that Python. The
#: variable is read before the file. ``UV_NO_MANAGED_PYTHON`` says what the setting
#: says, and is an error beside the variable. So is ``UV_MANAGED_PYTHON``, even with the
#: value ``false``, as in uv 0.7.12.
_ONLY_SYSTEM = """\
[ -z "${UV_NO_MANAGED_PYTHON-}${UV_MANAGED_PYTHON-}" ] || UV_PYTHON_PREFERENCE=${UV_PYTHON_PREFERENCE:+conflict}
case "${UV_PYTHON_PREFERENCE:-only-system}" in
    conflict) echo 'error: the two cannot be used together' >&2; exit 2 ;;
    only-system) echo 'error: No interpreter found for Python 3.11 in search path' >&2; exit 2 ;;
esac
"""

# What a hook start meets, and the command that an answer names for it.
_FAILURES = {
    "no uv": (None, "install.sh"),
    "no Python 3.11": (
        "echo 'error: No interpreter found for Python 3.11' >&2\nexit 2\n",
        "uv python install 3.11",
    ),
    "a Python that a setting forbids": (_ONLY_SYSTEM, "export UV_PYTHON_PREFERENCE=system"),
    "no environment": ("exit 2\n", "uv tool run --isolated"),
    "a wrapper that refuses": ("echo 'licence not accepted'\nexit 1\n", "uv tool run --isolated"),
    "no cache": (names_python("/nowhere/python"), "uv self update"),
}


@pytest.fixture(params=_FAILURES)
def remedy(request, tmp_path, environment) -> str:
    """Make every start fail for one cause; the words of its remedy."""
    body, words = _FAILURES[request.param]
    if body is None:
        (tmp_path / "bin" / "uv").unlink()
    else:
        _uv(tmp_path, body)
    return words


def test_a_hook_that_cannot_start_exits_1_and_says_nothing(environment, hook, remedy):
    done = _start(environment, hook, input="{}")
    assert (done.returncode, done.stdout, done.stderr) == (1, "", "")


def test_an_answer_tells_the_user_and_the_model(environment, hook, answer, remedy):
    done = _start(environment, answer, hook, input="{}")
    assert (done.returncode, done.stderr) == (0, "")
    event, words = _WHAT_THE_MODEL_READS[answer]
    told = json.loads(done.stdout)
    context = told["hookSpecificOutput"]
    assert context["hookEventName"] == event
    assert words in context["additionalContext"]
    assert told["systemMessage"].startswith("[ivy-hook] ERROR start-python.sh: ")
    for text in (told["systemMessage"], context["additionalContext"]):
        assert remedy in text


def test_the_answer_at_a_sessions_start_says_what_follows_the_command(environment, hook, remedy):
    """After the question to uv alone, a new session gives the same line again.

    So does a new session from a shell that still has the variable which is the cause.
    """
    told = json.loads(_start(environment, _ANSWER, hook, input="{}").stdout)
    follows = {
        _FAILURES["a Python that a setting forbids"][1]: (
            "then start a new session from the same shell."
        ),
        _FAILURES["no environment"][1]: (
            "it only shows uv's error: start a new session when that is gone. If a variable of the "
            "shell is the cause, start the session from a shell without that variable."
        ),
    }.get(remedy, "then start a new session.")
    for text in (told["systemMessage"], told["hookSpecificOutput"]["additionalContext"]):
        assert text.endswith(f" -- {follows}")


def test_the_answer_at_a_prompt_says_when_the_hooks_start_again(environment, hook, remedy):
    """Every start asks uv again. A setting of the session's own shell stays for good.

    The question to uv repairs nothing, so a line that names it promises nothing.
    """
    told = json.loads(_start(environment, _ANSWER_PROMPT, hook, input="{}").stdout)
    in_the_shell = remedy == _FAILURES["a Python that a setting forbids"][1]
    a_question = remedy == _FAILURES["no environment"][1]
    for text in (told["systemMessage"], told["hookSpecificOutput"]["additionalContext"]):
        assert ("start again by themselves" in text) is not (in_the_shell or a_question)
        assert ("it shows uv's error" in text) is a_question
        assert ("start a new session from a shell without it" in text) is a_question
        assert ("then start a new session from the same shell" in text) is in_the_shell


def test_the_answer_at_a_prompt_knows_a_session_whose_start_failed_too(environment, hook, remedy):
    """No hook of that start ran, and none of them runs later. No record says so."""
    told = json.loads(_start(environment, _ANSWER_PROMPT, hook, input="{}").stdout)
    for text in (told["systemMessage"], told["hookSpecificOutput"]["additionalContext"]):
        in_the_shell = "start a new session from the same shell" in text
        assert in_the_shell or "the start of this session gave a line like this" in text


@pytest.mark.parametrize(
    "setting",
    [
        {},
        {"UV_NO_MANAGED_PYTHON": "1"},
        {"UV_MANAGED_PYTHON": "false"},
        {"UV_PYTHON_PREFERENCE": "only-system"},
    ],
    ids=lambda setting: "".join(setting),
)
def test_the_command_lets_uv_use_a_python_of_its_own(tmp_path, environment, setting):
    """Whether a file or a variable forbade it, the next start from that shell works."""
    _uv(tmp_path, f'{_ONLY_SYSTEM}{names_python(plugin_python())}')
    environment |= setting
    line = _start(environment, "-c", "").stderr
    assert "uv may not use its own Python 3.11" in line
    command, _, where = line.partition("Run: ")[2].partition(" -- ")
    assert where == "in the shell call that starts the program, or in the shell that starts the session\n"
    done = subprocess.run(
        ["/bin/sh", "-c", f'{command}\nexec "$0" "$@"', str(START_PYTHON), "-c", "print('ran')"],
        capture_output=True, text=True, timeout=60, env=environment,
    )
    assert (done.returncode, done.stdout) == (0, "ran\n"), done.stderr


def test_a_setting_that_asks_for_uvs_own_pythons_is_no_cause(tmp_path, environment, hook):
    """uv has none of its own, and stops where that setting stands beside a preference."""
    _uv(tmp_path, _ONLY_SYSTEM + _FAILURES["no Python 3.11"][0])
    environment["UV_MANAGED_PYTHON"] = "1"
    done = _start(environment, _ANSWER, hook, input="{}")
    assert "Run: uv python install 3.11 " in json.loads(done.stdout)["systemMessage"]


def test_a_session_gets_the_setting_only_from_the_shell_that_has_it(tmp_path, environment, hook):
    _uv(tmp_path, _ONLY_SYSTEM)
    told = json.loads(_start(environment, _ANSWER, hook, input="{}").stdout)
    for text in (told["systemMessage"], told["hookSpecificOutput"]["additionalContext"]):
        assert "start a new session from the same shell" in text


def test_a_setting_of_the_users_project_is_no_cause(tmp_path, environment, hook):
    """``uv tool run`` reads no ``uv.toml`` of the folder it is in. Other uv commands do."""
    project = tmp_path / "project"
    project.mkdir()
    (project / "uv.toml").write_text('python-preference = "only-system"\n')
    _uv(tmp_path, f'if [ "$1" != tool ] && [ -f uv.toml ]; then\n{_ONLY_SYSTEM}fi\nexit 2\n')
    done = _start(environment, _ANSWER, hook, input="{}", cwd=project)
    assert "uv could not make their environment" in json.loads(done.stdout)["systemMessage"]


def test_a_python_that_uv_takes_away_again_is_not_started(tmp_path, environment, hook):
    """Without a cache uv deletes the environment as it ends, after it has named it."""
    link = tmp_path / "python"
    _uv(
        tmp_path,
        f'ln -s "{plugin_python()}" "{link}"\n{names_python(link)}sleep 0.2\nrm "{link}"\n',
    )
    done = _start(environment, _ANSWER, hook, input="{}")
    assert (done.returncode, done.stderr) == (0, "")
    message = json.loads(done.stdout)["systemMessage"]
    assert "uv self update" in message
    assert "take that line out" in message  # A uv from a package manager updates otherwise.


@pytest.mark.parametrize(
    "notice",
    ["echo 'a notice'", "echo '/opt/company/uv-wrapper finished'", "printf 'working... '",
     r"printf '\033[0m'"],
    ids=["a line", "a line that begins with a path", "no whole line", "a colour reset"],
)
@pytest.mark.parametrize("stream", ["", " >&2"], ids=["output", "error output"])
def test_a_notice_beside_the_path_stops_no_hook(tmp_path, environment, hook, notice, stream):
    """A wrapper may print one, before uv starts and after it has ended.

    The stand-in runs the command it is given, as uv does, with the hooks' Python on ``PATH``.
    """
    uv = f'for last; do :; done\nPATH="{Path(plugin_python()).parent}:$PATH" sh -c "$last"\n'
    _uv(tmp_path, f"{notice}{stream}\n{uv}{notice}{stream}\n")
    assert _start(environment, hook, input="{}").returncode == 2


@pytest.mark.parametrize(
    "error",
    ["/usr/local/bin/uv: line 3: licence: command not found", "/opt/company/uv-wrapper stopped"],
    ids=["the shell of a wrapper", "a wrapper"],
)
def test_an_error_that_begins_with_a_path_is_no_python(tmp_path, environment, hook, error):
    _uv(tmp_path, f"echo '{error}' >&2\nexit 1\n")
    done = _start(environment, _ANSWER, hook, input="{}")
    message = json.loads(done.stdout)["systemMessage"]
    assert "uv could not make their environment" in message


def test_a_python_whose_path_looks_like_an_error_is_started(tmp_path, environment, hook):
    link = tmp_path / "cache: uv" / "python"
    link.parent.mkdir()
    link.symlink_to(plugin_python())
    _uv(tmp_path, names_python(link))
    assert _start(environment, hook, input="{}").returncode == 2


@pytest.mark.parametrize(
    "rest",
    ["exec sleep 20", "sleep 20 &", "sleep 20 >/dev/null &"],
    ids=["uv", "its child", "its child with the error output"],
)
def test_a_uv_that_stays_after_its_answer_costs_a_second_at_most(
    tmp_path, environment, hook, rest
):
    """Every hook would wait so long, and most of them may last five seconds."""
    _uv(tmp_path, f'{names_python(plugin_python())}{rest}\n')
    before = time.monotonic()
    assert _start(environment, hook, input="{}").returncode == 2
    assert time.monotonic() - before < 3


@pytest.mark.parametrize(
    "writes", ["while sleep 0.2; do echo; done", "yes"], ids=["now and then", "without a pause"]
)
def test_a_child_of_uv_that_keeps_writing_holds_no_hook_up(tmp_path, environment, hook, writes):
    """Its lines come after the answer, and never end. Most hooks may last five seconds."""
    _uv(tmp_path, f'{names_python(plugin_python())}{writes} &\n')
    before = time.monotonic()
    assert _start(environment, hook, input="{}").returncode == 2
    assert time.monotonic() - before < 3


@pytest.mark.parametrize(
    "rest",
    [
        "sleep 20 >/dev/null &",
        'sleep 6 >/dev/null &\ncase "$*" in *--offline*) ;; *) sleep 1.3 ;; esac',
        "while sleep 0.2; do echo; done &",
        "yes &",
    ],
    ids=["silent", "silent, and uv ends in the last second", "writes", "writes without a pause"],
)
def test_a_uv_that_failed_did_answer_whatever_its_child_holds_open(
    tmp_path, environment, hook, rest
):
    """The child keeps the output from ending, and uv itself is gone."""
    _uv(tmp_path, f"{rest}\nexit 2\n")
    # The script counts whole seconds, so its last read is the same one in every run only
    # when it starts at the same place of the clock's second.
    time.sleep((0.1 - time.time()) % 1)
    before = time.monotonic()
    done = _start(environment, _ANSWER, hook, input="{}")
    assert "uv could not make their environment" in json.loads(done.stdout)["systemMessage"]
    assert time.monotonic() - before < 6


def test_an_answering_command_runs_its_hook_when_it_can(environment, hook, answer):
    done = _start(environment, answer, hook, "--x", input="{}")
    assert (done.returncode, done.stdout) == (2, "['--x'] {}\n")


def test_uv_is_not_kept_waiting_by_an_input_that_never_ends(tmp_path, environment):
    _uv(tmp_path, "cat >/dev/null\nexit 2\n")
    read_end, write_end = os.pipe()
    try:
        done = _start(environment, "-c", "", stdin=read_end, timeout=20)
    finally:
        os.close(write_end)
        os.close(read_end)
    assert done.returncode == 1
    assert "uv could not make their environment" in done.stderr


def test_another_program_that_cannot_start_says_why(environment, remedy):
    done = _start(environment, "-c", "print('ran')")
    assert (done.returncode, done.stdout) == (1, "")
    (line,) = done.stderr.splitlines()
    assert remedy in line


def test_another_program_runs_under_the_python_uv_last_named(tmp_path, environment, hook):
    """In a sandbox uv cannot write its cache and answers nothing. A hook is never there."""
    _start(environment, "-c", "")
    _uv(tmp_path, "exit 2\n")
    done = _start(environment, "-c", "import os; print(os.getppid())")
    assert (done.stdout, done.stderr) == (f"{os.getpid()}\n", "")
    assert _start(environment, hook, input="{}").returncode == 1

    kept = Path(environment["HOME"]) / _LAST_PYTHON
    kept.write_text(f"python 3.99, others\n{plugin_python()}\n")
    assert _start(environment, "-c", "print('ran')").returncode == 1


def test_a_reason_that_a_full_disk_refuses_never_comes_out_on_standard_output(
    tmp_path, environment
):
    """bash keeps the bytes a file refused, and writes them to its standard output later."""
    _uv(tmp_path, "exit 2\n")
    command = f'{_FULL_DISK} && exec "$0" "$@" 2>"{tmp_path}/standard-error"'
    done = subprocess.run(
        ["/bin/bash", "-c", command, str(START_PYTHON), "-c", ""],
        stdout=subprocess.PIPE, text=True, timeout=60, env=environment,
    )
    assert (done.returncode, done.stdout) == (1, "")


def test_a_full_disk_leaves_no_empty_record_of_the_python(environment, hook):
    """Every start would leave one more, until the disk has room again."""
    done = subprocess.run(
        ["/bin/bash", "-c", f'{_FULL_DISK} && exec "$0" "$@"', str(START_PYTHON), str(hook)],
        input="{}", capture_output=True, text=True, timeout=60, env=environment,
    )
    assert (done.returncode, done.stdout) == (2, "[] {}\n")
    assert list((Path(environment["HOME"]) / _LAST_PYTHON).parent.iterdir()) == []


def test_a_home_that_cannot_be_written_changes_nothing(environment, hook):
    environment["HOME"] = "/dev/null"
    done = _start(environment, hook, input="{}")
    assert (done.returncode, done.stderr) == (2, "refused\n")


def test_uv_is_asked_offline_first_and_never_downloads_python(tmp_path, environment, hook):
    calls = tmp_path / "calls"
    _uv(
        tmp_path,
        f'printf "%s\\n" "${{UV_NO_CACHE-unset}} $*" >> "{calls}"\n'
        f'case "$*" in *--offline*) exit 1 ;; esac\n{names_python(plugin_python())}',
    )
    environment["UV_NO_CACHE"] = "1"  # Its environment would be gone before Python starts.
    assert _start(environment, hook, input="{}").returncode == 2

    first, second = calls.read_text().splitlines()
    assert "--offline" in first
    assert "--offline" not in second
    for call in (first, second):
        assert call.startswith("false tool run ")
        assert "--no-python-downloads" in call
        assert "--python 3.11 " in call


#: What uv sees of the place it works in, one value a line.
_WHERE = (
    'printf "%s\\n" "$(pwd -P)" "${UV_CACHE_DIR-}" "${TMPDIR-none}" "${UV_WORKING_DIR-none}" '
    '"${UV_WORKING_DIRECTORY-none}" "${UV_PROJECT-none}" "${UV_ENV_FILE-none}" '
    '"${UV_CONSTRAINT-none}" "${UV_OVERRIDE-none}" "${UV_BUILD_CONSTRAINT-none}"'
)
#: What stops uv when it names a folder or a file that is not there.
_STOPS_UV = (
    "TMPDIR",
    "UV_WORKING_DIR",
    "UV_WORKING_DIRECTORY",
    "UV_PROJECT",
    "UV_ENV_FILE",
    "UV_CONSTRAINT",
    "UV_OVERRIDE",
    "UV_BUILD_CONSTRAINT",
)


def _tell_where(tmp_path: Path) -> Path:
    """Let the stand-in ``uv`` write what it sees to a file."""
    seen = tmp_path / "seen"
    _uv(tmp_path, f'{_WHERE} > "{seen}"\n{names_python(plugin_python())}')
    return seen


def test_a_hook_runs_in_a_folder_that_was_deleted(tmp_path, environment, hook):
    """uv works from / there, because it refuses to start in a folder that is gone."""
    seen = _tell_where(tmp_path)
    gone = tmp_path / "gone"
    gone.mkdir()
    command = 'cd "$0" && rmdir "$0" && exec "$@"'
    done = subprocess.run(
        ["/bin/sh", "-c", command, str(gone), str(START_PYTHON), str(hook)],
        input="{}", capture_output=True, text=True, timeout=60, env=environment,
    )
    assert (done.returncode, done.stdout) == (2, "[] {}\n")
    assert "chdir" not in done.stderr, "the script adds an error line of its own"
    assert seen.read_text().splitlines()[0] == "/"


def test_uv_reads_a_relative_path_from_the_hooks_own_folder(tmp_path, environment, hook):
    """A cache folder named by a relative path is the one it was before the script."""
    seen = _tell_where(tmp_path)
    project = tmp_path / "project"
    project.mkdir()
    environment["UV_CACHE_DIR"] = "cache"
    assert _start(environment, hook, input="{}", cwd=project).returncode == 2
    assert seen.read_text().splitlines()[:2] == [str(project.resolve()), "cache"]


@pytest.mark.parametrize("question", ["the environment", "the cause"])
def test_uv_gets_nothing_that_would_stop_it_but_the_program_keeps_all(
    tmp_path, environment, question
):
    seen = _tell_where(tmp_path)
    if question == "the cause":
        _uv(
            tmp_path,
            '[ "${UV_PYTHON_PREFERENCE-}" ] || { echo "No interpreter found" >&2; exit 2; }\n'
            f'{_WHERE} > "{seen}"\n',
        )
    environment |= dict.fromkeys(_STOPS_UV, "/nowhere")
    program = f"import os; print({{os.environ[name] for name in {_STOPS_UV}}})"
    done = _start(environment, "-c", program)
    assert seen.read_text().splitlines()[2:] == ["none"] * len(_STOPS_UV)
    assert done.stdout == ("{'/nowhere'}\n" if question == "the environment" else "")


@pytest.mark.parametrize(
    "folder",
    [
        "",
        pytest.param(
            "closed",
            marks=pytest.mark.skipif(os.geteuid() == 0, reason="root writes to a mode-500 folder"),
        ),
    ],
)
def test_uv_gets_no_temporary_folder_that_it_cannot_use(tmp_path, environment, hook, folder):
    seen = _tell_where(tmp_path)
    if folder:
        (tmp_path / folder).mkdir(mode=0o500)
        folder = str(tmp_path / folder)
    environment["TMPDIR"] = folder
    assert _start(environment, hook, input="{}").returncode == 2
    assert seen.read_text().splitlines()[2] == "none"


@pytest.fixture(params=["offline", "with the network"])
def pid_file(request, tmp_path, environment) -> Path:
    """A ``uv`` that hangs, at its first question or at its second; the file with its pid."""
    pid_file = tmp_path / "uv.pid"
    first = "" if request.param == "offline" else 'case "$*" in *--offline*) exit 1 ;; esac\n'
    _uv(
        tmp_path,
        f"{first}"
        f'echo $$ > "{pid_file}.new" && mv "{pid_file}.new" "{pid_file}"\n'
        "exec sleep 120\n",
    )
    return pid_file


def _ends(pid: int) -> bool:
    """Whether the process ends within five seconds; the signal it got takes a moment."""
    for _ in range(100):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def test_a_uv_that_hangs_is_ended(environment, hook, pid_file):
    assert _start(environment, hook, input="{}").returncode == 1
    assert _ends(int(pid_file.read_text()))


def test_the_first_question_can_use_up_the_time_of_both(tmp_path, environment, hook):
    """Two full questions last longer than most hooks may. The answer to the second is not read."""
    _uv(
        tmp_path,
        f'case "$*" in *--offline*) exec sleep 120 ;; esac\n{names_python(plugin_python())}',
    )
    assert _start(environment, hook, input="{}").returncode == 1


def test_a_uv_that_hangs_still_leaves_time_for_an_answer(environment, hook, pid_file, answer):
    """It is not asked for the cause, which would take as long again."""
    done = _start(environment, answer, hook, input="{}")
    assert done.returncode == 0
    line = json.loads(done.stdout)["systemMessage"]
    assert "uv did not answer within 4 seconds" in line
    assert line.endswith("start a new session.")


@pytest.mark.parametrize("first", ["exit 2", "exec sleep 120"], ids=["ends", "hangs too"])
def test_a_uv_that_hangs_when_asked_for_the_cause_leaves_time_too(
    tmp_path, environment, hook, first, answer
):
    """One question is for the Python, one for the cause. The hook may last ten seconds."""
    calls = tmp_path / "calls"
    _uv(
        tmp_path,
        f'echo "$$" >> "{calls}"\n[ "$(grep -c . "{calls}")" -le 1 ] || exec sleep 120\n'
        f"echo 'error: No interpreter found for Python 3.11' >&2\n{first}\n",
    )
    done = _start(environment, answer, hook, input="{}", timeout=9)
    assert "uv tool run --isolated" in json.loads(done.stdout)["systemMessage"]
    pids = calls.read_text().split()
    assert len(pids) == 2
    assert all(_ends(int(pid)) for pid in pids)


@pytest.mark.parametrize(("arguments", "questions"), [([], 1), ([_ANSWER], 2)], ids=["", "answer"])
def test_a_uv_that_finds_no_python_is_not_asked_again_with_the_network(
    tmp_path, environment, hook, arguments, questions
):
    """uv never downloads one here. The answer asks once more, for a Python a setting forbids."""
    calls = tmp_path / "calls"
    _uv(tmp_path, f'printf "%s\\n" "$*" >> "{calls}"\n{_FAILURES["no Python 3.11"][0]}')
    _start(environment, *arguments, hook, input="{}")
    asked = calls.read_text().splitlines()
    assert len(asked) == questions
    assert all("--offline" in call for call in asked)


def test_the_cause_of_a_failure_that_uv_already_told_is_not_asked_for_again(
    tmp_path, environment, hook
):
    calls = tmp_path / "calls"
    _uv(tmp_path, f'printf "%s\\n" "$*" >> "{calls}"\nexit 2\n')
    done = _start(environment, _ANSWER, hook, input="{}")
    assert "uv could not make their environment" in json.loads(done.stdout)["systemMessage"]
    assert len(calls.read_text().splitlines()) == 2


def test_the_command_that_shows_uvs_error_survives_a_shell(tmp_path, environment):
    """Without its quotes a shell would read ``>`` and ``<`` as redirections."""
    _uv(tmp_path, 'printf "%s\\n" "$@" >&2\nexit 2\n')
    command = _start(environment, "-c", "").stderr.partition("Run: ")[2]
    done = subprocess.run(
        ["/bin/sh", "-c", command], capture_output=True, text=True, timeout=60,
        env=environment, cwd=tmp_path,
    )
    assert {"--isolated", "pyyaml>=6.0,<7.0", "pyflakes>=3.0"} < set(done.stderr.splitlines())


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGINT, signal.SIGHUP])
def test_a_signal_while_uv_works_ends_uv_too(environment, hook, pid_file, number):
    # A shell cannot trap a signal that was ignored when it started, as under nohup. One
    # that has a handler here is back at its default in the shell.
    before = signal.signal(number, lambda *_: None)
    try:
        started = subprocess.Popen(
            [str(START_PYTHON), str(hook)], stdin=subprocess.DEVNULL, env=environment
        )
    finally:
        signal.signal(number, before)
    try:
        while not pid_file.is_file():
            assert started.poll() is None, "the script ended before uv hung"
        started.send_signal(number)
        assert started.wait(timeout=20) == 128 + signal.SIGTERM
    finally:
        started.kill()
        started.wait()
    assert _ends(int(pid_file.read_text()))


def test_a_signal_before_the_script_knows_uvs_pid_ends_uv_too(tmp_path, environment, hook):
    """The signal comes just before the line that reads the pid, from a DEBUG trap there.

    A BASH_ENV file sets the trap. The script's own first line keeps such a file out, so
    bash starts the script here.

    uv may be ended before it runs a line of its own, so its pid is not asked for. Every
    process of the start holds the write end of a pipe: its end means that all are gone.
    """
    _uv(tmp_path, "exec sleep 60\n")
    startup = tmp_path / "startup.sh"
    startup.write_text(
        "set -T\ntrap 'case $BASH_COMMAND in read\\ -r\\ uv_pid*) "
        "trap - DEBUG; kill -TERM $$ ;; esac' DEBUG\n"
    )
    read_end, write_end = os.pipe()
    try:
        done = subprocess.run(
            ["bash", str(START_PYTHON), str(hook)], stdin=subprocess.DEVNULL, timeout=60,
            env={**environment, "BASH_ENV": str(startup)}, pass_fds=(write_end,),
        )
        os.close(write_end)
        assert done.returncode == 128 + signal.SIGTERM
        assert select.select([read_end], [], [], 20)[0], "uv was left running"
    finally:
        os.close(read_end)


def test_the_real_uv_names_a_python_3_11_with_yamls_c_parser():
    """The journal's reader needs the C parser, which only a compiled PyYAML has."""
    program = "import sys, yaml; print(*sys.version_info[:2], yaml.__with_libyaml__)"
    assert _start(START_ENVIRONMENT, "-c", program).stdout == "3 11 True\n"
