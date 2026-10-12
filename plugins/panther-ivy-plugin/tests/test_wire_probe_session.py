"""The wire probe reaches the ``claude`` process through one port: ``Session`` and ``Conversation``.

``ClaudeCLI`` is the production adapter. It is pinned here at its own seam against a stub
``claude`` first on the child's ``PATH``, in a temporary directory: each turn waits for its
``result``, a wait that runs out or a process that exits says so, ``close`` gives the exit code
(``-1`` for a one-shot process killed at its timeout, ``None`` for a driven one killed at its
close), ``abort`` kills, stderr is truncated on each open, and the environment is passed as given.
"""

from __future__ import annotations

import json
import os
import signal
import sys
import time
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
PROBE = PLUGIN_ROOT / "scripts" / "probe"
if str(PROBE) not in sys.path:
    sys.path.insert(0, str(PROBE))

from wire_probe import ClaudeCLI, Conversation, Session  # noqa: E402

pytestmark = pytest.mark.unit

#: The stub's behaviour is chosen by STUB_MODE:
#:   answer      one ``result`` per line received; exit STUB_EXIT at the end of stdin
#:   die         exit 3 on the first line, without answering
#:   silent      never answer, and outlive the end of stdin
#:   ignore_eof  answer every line, and outlive the end of stdin
#:   oneshot     write an init and a result to stdout and a line to stderr; exit STUB_EXIT
#:   hang        write nothing; sleep
_STUB = r'''#!{python}
import json, os, sys, time

state = os.environ["STUB_STATE"]
with open(os.path.join(state, "pid"), "w") as fh:
    fh.write(str(os.getpid()))
with open(os.path.join(state, "env.json"), "w") as fh:
    json.dump(dict(os.environ), fh)
with open(os.path.join(state, "cwd"), "w") as fh:
    fh.write(os.getcwd())
mode = os.environ["STUB_MODE"]
code = int(os.environ.get("STUB_EXIT") or 0)


def emit(event):
    sys.stdout.write(json.dumps(event) + "\n")
    sys.stdout.flush()


if mode == "hang":
    time.sleep(600)
if mode == "oneshot":
    sys.stderr.write("stub stderr\n")
    emit({{"type": "system", "subtype": "init"}})
    emit({{"type": "result", "subtype": "success"}})
    sys.exit(code)
for line in sys.stdin:
    with open(os.path.join(state, "received.jsonl"), "a") as fh:
        fh.write(line)
    if mode == "die":
        sys.exit(3)
    if mode in ("answer", "ignore_eof"):
        time.sleep(float(os.environ.get("STUB_DELAY") or 0))
        emit({{"type": "result", "subtype": "success"}})
if mode in ("silent", "ignore_eof"):
    time.sleep(600)
sys.exit(code)
'''


class World:
    """A stub ``claude`` first on ``PATH``, and the files one conversation writes."""

    def __init__(self, root: Path) -> None:
        self.bin = root / "bin"
        self.bin.mkdir()
        claude = self.bin / "claude"
        claude.write_text(_STUB.format(python=sys.executable))
        claude.chmod(0o755)
        self.state = root / "state"
        self.state.mkdir()
        self.stream = root / "stream.jsonl"
        self.stderr = root / "stderr.txt"
        self.cwd = root
        self.env = {
            "PATH": f"{self.bin}{os.pathsep}/usr/bin{os.pathsep}/bin",
            "HOME": str(root),
            # Set, so the stub's own Python does not add one by locale coercion (PEP 538).
            "LC_CTYPE": "en_US.UTF-8",
            "STUB_STATE": str(self.state),
        }

    def open(self, mode: str, *, driven: bool, session: Session | None = None, **env: str) -> Conversation:
        return (session or ClaudeCLI()).open(
            ["claude", "-p"],
            cwd=self.cwd,
            env={**self.env, "STUB_MODE": mode, **env},
            stream=self.stream,
            stderr=self.stderr,
            driven=driven,
        )

    def received(self) -> list[str]:
        path = self.state / "received.jsonl"
        if not path.exists():
            return []
        return [json.loads(line)["message"]["content"] for line in path.read_text().splitlines()]

    def results(self) -> int:
        return sum(1 for line in self.stream.read_text().splitlines() if json.loads(line)["type"] == "result")

    def pid(self) -> int:
        deadline = time.time() + 10
        while time.time() < deadline:
            text = (self.state / "pid").read_text() if (self.state / "pid").exists() else ""
            if text:
                return int(text)
            time.sleep(0.05)
        raise AssertionError("the stub never started")


def _reap(pid: int, within: float = 10) -> int:
    """Reap a child the conversation left unreaped and return its wait status."""
    deadline = time.time() + within
    while time.time() < deadline:
        done, status = os.waitpid(pid, os.WNOHANG)
        if done:
            return status
        time.sleep(0.05)
    os.kill(pid, signal.SIGKILL)
    os.waitpid(pid, 0)
    raise AssertionError(f"pid {pid} was still running {within}s later")


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


class TestADrivenConversation:
    def test_each_line_is_answered_before_the_next_is_sent(self, world):
        conversation = world.open("answer", driven=True, STUB_DELAY="0.3")
        assert conversation.say("turn one") is True
        assert world.results() == 1
        assert conversation.say("turn two") is True
        assert world.results() == 2
        assert conversation.close(timeout=10) == 0
        assert world.received() == ["turn one", "turn two"]

    def test_each_line_is_framed_as_one_user_message(self, world):
        conversation = world.open("answer", driven=True)
        conversation.say("hello")
        conversation.close(timeout=10)
        line = json.loads((world.state / "received.jsonl").read_text())
        assert line == {"type": "user", "message": {"role": "user", "content": "hello"}}

    def test_a_process_that_exits_mid_turn_ends_the_wait(self, world):
        conversation = world.open("die", driven=True)
        started = time.time()
        assert conversation.say("turn one") is False
        assert time.time() - started < 10
        assert conversation.close(timeout=10) == 3

    def test_a_wait_that_runs_out_says_so(self, world):
        conversation = world.open("silent", driven=True)
        world.pid()
        started = time.time()
        assert conversation.say("turn one", within=0.6) is False
        assert 0.5 <= time.time() - started < 5
        conversation.abort()
        assert conversation.close(timeout=10) == -signal.SIGKILL

    def test_close_gives_the_exit_code(self, world):
        conversation = world.open("answer", driven=True, STUB_EXIT="5")
        conversation.say("turn one")
        assert conversation.close(timeout=10) == 5

    def test_a_process_that_outlives_its_close_is_killed_and_gives_none(self, world):
        conversation = world.open("ignore_eof", driven=True)
        pid = world.pid()
        conversation.say("turn one")
        started = time.time()
        assert conversation.close(timeout=0.3) is None
        assert time.time() - started < 8
        status = _reap(pid)
        assert os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL

    def test_abort_kills_the_process(self, world):
        conversation = world.open("silent", driven=True)
        world.pid()
        conversation.abort()
        assert conversation.close(timeout=5) == -signal.SIGKILL

    def test_the_stream_holds_every_line_the_process_wrote(self, world):
        conversation = world.open("answer", driven=True)
        conversation.say("turn one")
        conversation.close(timeout=10)
        assert [json.loads(line) for line in world.stream.read_text().splitlines()] == [
            {"type": "result", "subtype": "success"}
        ]


class TestAOneShotConversation:
    def test_stdout_goes_to_the_stream_and_stderr_to_its_file(self, world):
        conversation = world.open("oneshot", driven=False)
        assert conversation.close(timeout=10) == 0
        assert world.results() == 1
        assert world.stderr.read_text() == "stub stderr\n"

    def test_close_gives_the_exit_code(self, world):
        assert world.open("oneshot", driven=False, STUB_EXIT="4").close(timeout=10) == 4

    def test_a_process_still_running_at_its_timeout_is_killed_and_gives_minus_one(self, world, capsys):
        conversation = world.open("hang", driven=False)
        world.pid()
        started = time.time()
        assert conversation.close(timeout=0.3) == -1
        assert time.time() - started < 8
        assert capsys.readouterr().out == "[wire-probe] killed after 0.3s\n"

    def test_it_takes_no_line(self, world):
        conversation = world.open("oneshot", driven=False)
        with pytest.raises(ValueError, match="one-shot"):
            conversation.say("hello")
        conversation.close(timeout=10)

    def test_abort_kills_the_process(self, world):
        conversation = world.open("hang", driven=False)
        world.pid()
        conversation.abort()
        assert conversation.close(timeout=5) == -signal.SIGKILL


class TestOpening:
    def test_each_open_truncates_stderr(self, world):
        world.stderr.write_text("left by an earlier launch, longer than what follows\n")
        world.open("oneshot", driven=False).close(timeout=10)
        assert world.stderr.read_text() == "stub stderr\n"

    def test_the_environment_is_passed_as_given(self, world):
        world.open("oneshot", driven=False, PROBE_MARK="kept").close(timeout=10)
        seen = json.loads((world.state / "env.json").read_text())
        seen.pop("__CF_USER_TEXT_ENCODING", None)  # macOS's own, added at exec
        assert seen == {**world.env, "STUB_MODE": "oneshot", "PROBE_MARK": "kept"}

    def test_the_process_runs_in_the_given_directory(self, world, tmp_path):
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        world.cwd = elsewhere
        world.open("oneshot", driven=False).close(timeout=10)
        assert Path((world.state / "cwd").read_text()).resolve() == elsewhere.resolve()
