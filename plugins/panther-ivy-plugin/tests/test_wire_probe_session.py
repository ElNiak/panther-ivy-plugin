"""The wire probe reaches the ``claude`` process through one port: ``Session`` and ``Conversation``.

``ClaudeCLI`` is the production adapter. It is pinned here at its own seam against a stub
``claude`` first on the child's ``PATH``, in a temporary directory: each turn waits for its
``result``, a wait that runs out or a process that exits says so, ``close`` gives the exit code
(``-1`` for a one-shot process killed at its timeout, ``None`` for a driven one killed at its
close), ``abort`` kills, stderr is truncated on each open, and the environment is passed as given.
A driven conversation opened with ``answer_questions`` is the session's question host; the stub
plays a session that sends it the permission requests a real one sent.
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

from wire_probe import ClaudeCLI, Conversation, Session, _session  # noqa: E402

pytestmark = pytest.mark.unit

#: The stub's behaviour is chosen by STUB_MODE:
#:   answer      one ``result`` per line received; exit STUB_EXIT at the end of stdin
#:   die         exit 3 on the first line, without answering
#:   silent      never answer, and outlive the end of stdin
#:   ignore_eof  answer every line, and outlive the end of stdin
#:   oneshot     write an init and a result to stdout and a line to stderr; exit STUB_EXIT
#:   hang        write nothing; sleep
#:   host        a session with a question host: answer an ``initialize`` request as STUB_INIT says
#:               (``success``, ``error`` or ``none``); on each user line send every request of
#:               STUB_CONTROL (a JSON list) as a ``control_request`` and read its reply, then answer
#:               the line; at the end of stdin, when STUB_AFTER_EOF is set, send one more request
#:               and, after a pause, an ``after`` event; exit STUB_EXIT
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


def keep(line):
    with open(os.path.join(state, "received.jsonl"), "a") as fh:
        fh.write(line)


if mode == "host":
    script = json.loads(os.environ.get("STUB_CONTROL") or "[]")
    init = os.environ.get("STUB_INIT") or "success"
    while True:
        line = sys.stdin.readline()
        if not line:
            break
        keep(line)
        message = json.loads(line)
        if message.get("type") == "control_request":
            rid = message.get("request_id")
            if init == "success":
                emit({{"type": "control_response", "response": {{"subtype": "success", "request_id": rid, "response": {{}}}}}})
            elif init == "error":
                emit({{"type": "control_response", "response": {{"subtype": "error", "request_id": rid, "error": "refused"}}}})
            continue
        for number, request in enumerate(script):
            emit({{"type": "control_request", "request_id": f"r{{number}}", "request": request}})
            keep(sys.stdin.readline())
        emit({{"type": "result", "subtype": "success"}})
    if os.environ.get("STUB_AFTER_EOF"):
        emit({{"type": "control_request", "request_id": "late", "request": script[0]}})
        time.sleep(0.5)
        emit({{"type": "system", "subtype": "after"}})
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

    def open(
        self,
        mode: str,
        *,
        driven: bool,
        session: Session | None = None,
        answer_questions: bool = False,
        **env: str,
    ) -> Conversation:
        return (session or ClaudeCLI()).open(
            ["claude", "-p"],
            cwd=self.cwd,
            env={**self.env, "STUB_MODE": mode, **env},
            stream=self.stream,
            stderr=self.stderr,
            driven=driven,
            answer_questions=answer_questions,
        )

    def received(self) -> list[str]:
        path = self.state / "received.jsonl"
        if not path.exists():
            return []
        return [json.loads(line)["message"]["content"] for line in path.read_text().splitlines()]

    def lines(self) -> list[dict]:
        """Every line the stub read, parsed, in the order it read them."""
        path = self.state / "received.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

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


# ------------------------------------------------------------------------------ the question host

#: The permission requests a ``claude -p --permission-prompt-tool stdio`` session sent, as recorded:
#: an ``AskUserQuestion`` call, and a ``Write`` call the session needs permission for.
_ASK = {
    "subtype": "can_use_tool",
    "tool_name": "AskUserQuestion",
    "display_name": "AskUserQuestion",
    "input": {
        "questions": [
            {
                "question": "Which colour do you prefer?",
                "header": "Colour",
                "options": [
                    {"label": "Red", "description": "Choose red"},
                    {"label": "Blue (Recommended)", "description": "Choose blue"},
                ],
                "multiSelect": False,
            }
        ]
    },
    "tool_use_id": "toolu_019mrN3rfXxw1TKXaijL62Zy",
    "requires_user_interaction": True,
}
_WRITE = {
    "subtype": "can_use_tool",
    "tool_name": "Write",
    "display_name": "Write",
    "input": {"file_path": "/tmp/note.txt", "content": "hi"},
    "description": "note.txt",
    "permission_suggestions": [{"type": "setMode", "mode": "acceptEdits", "destination": "session"}],
    "tool_use_id": "toolu_017sZ36THhWDP3afk65CUzQP",
}


def _question(text: str, *labels: str) -> dict:
    return {"question": text, "header": "Q", "options": [{"label": label} for label in labels], "multiSelect": False}


def _ask(*questions: dict) -> dict:
    return {**_ASK, "input": {"questions": list(questions)}}


def _replies(world: World) -> list[dict]:
    """The stub's received ``control_response`` lines, as the host sent them."""
    return [line for line in world.lines() if line.get("type") == "control_response"]


def _host(world: World, *requests: dict, lines: int = 1, **env: str) -> Conversation:
    conversation = world.open(
        "host", driven=True, answer_questions=True, STUB_CONTROL=json.dumps(list(requests)), **env
    )
    for number in range(1, lines + 1):
        assert conversation.say(f"turn {number}") is True
    return conversation


class TestTheQuestionHost:
    """With ``answer_questions`` a driven conversation is the session's permission host.

    It opens with an ``initialize`` control request, answers each ``AskUserQuestion`` with the
    option marked "(Recommended)", else the first, refuses every other tool as ``-p`` refuses one,
    answers any other request with an error, and keeps each question and its answer.
    """

    def test_initialize_is_sent_and_answered_before_the_first_line(self, world):
        _host(world).close(timeout=10)
        first, second = world.lines()[:2]
        assert first["type"] == "control_request"
        assert first["request"] == {"subtype": "initialize", "hooks": None}
        assert second == {"type": "user", "message": {"role": "user", "content": "turn 1"}}

    def test_without_it_no_initialize_is_sent(self, world):
        conversation = world.open("host", driven=True)
        assert conversation.say("turn 1") is True
        conversation.close(timeout=10)
        assert world.lines() == [{"type": "user", "message": {"role": "user", "content": "turn 1"}}]

    def test_the_recommended_option_is_the_answer(self, world):
        _host(world, _ASK).close(timeout=10)
        assert _replies(world) == [
            {
                "type": "control_response",
                "response": {
                    "subtype": "success",
                    "request_id": "r0",
                    "response": {
                        "behavior": "allow",
                        "updatedInput": {
                            **_ASK["input"],
                            "answers": {"Which colour do you prefer?": "Blue (Recommended)"},
                        },
                    },
                },
            }
        ]

    def test_without_a_recommended_option_the_first_is_the_answer_for_each_question(self, world):
        call = _ask(_question("Which frame?", "ping", "pong (Recommended)"), _question("Which layer?", "packet", "frame"))
        _host(world, call).close(timeout=10)
        (reply,) = _replies(world)
        answers = reply["response"]["response"]["updatedInput"]["answers"]
        assert answers == {"Which frame?": "pong (Recommended)", "Which layer?": "packet"}

    def test_every_other_tool_is_refused_as_p_refuses_it(self, world):
        _host(world, _WRITE).close(timeout=10)
        assert _replies(world) == [
            {
                "type": "control_response",
                "response": {
                    "subtype": "success",
                    "request_id": "r0",
                    "response": {
                        "behavior": "deny",
                        "message": "Claude requested permissions to use Write, but you haven't granted it yet.",
                    },
                },
            }
        ]

    def test_a_refusal_carries_the_requests_own_reason_when_it_has_one(self, world):
        reason = "Claude requested permissions to edit /tmp/x which is a sensitive file."
        _host(world, {**_WRITE, "decision_reason": reason}).close(timeout=10)
        (reply,) = _replies(world)
        assert reply["response"]["response"] == {"behavior": "deny", "message": reason}

    def test_a_question_with_no_option_to_choose_is_refused(self, world):
        conversation = _host(world, _ask({"question": "Anything?", "header": "Q", "options": []}))
        conversation.close(timeout=10)
        (reply,) = _replies(world)
        assert reply["response"]["response"]["behavior"] == "deny"
        assert conversation.answered()[0]["answer"] is None

    def test_another_kind_of_request_gets_an_error(self, world):
        _host(world, {"subtype": "hook_callback", "callback_id": "hook_0"}).close(timeout=10)
        (reply,) = _replies(world)
        assert reply["response"]["subtype"] == "error"
        assert reply["response"]["request_id"] == "r0"
        assert "hook_callback" in reply["response"]["error"]

    def test_each_question_is_kept_with_the_line_that_asked_it(self, world, capsys):
        conversation = _host(world, _ASK, lines=2)
        conversation.close(timeout=10)
        entry = {
            "tool_use_id": "toolu_019mrN3rfXxw1TKXaijL62Zy",
            "question": "Which colour do you prefer?",
            "answer": "Blue (Recommended)",
            "recommended": True,
        }
        assert conversation.answered() == [{"message": 1, **entry}, {"message": 2, **entry}]
        assert capsys.readouterr().out.count("[wire-probe] answered 'Which colour do you prefer?'") == 2

    def test_a_first_option_answer_is_kept_as_not_recommended(self, world):
        conversation = _host(world, _ask(_question("Which layer?", "packet", "frame")))
        conversation.close(timeout=10)
        assert [(e["answer"], e["recommended"]) for e in conversation.answered()] == [("packet", False)]

    def test_a_refused_tool_is_no_question(self, world):
        conversation = _host(world, _WRITE)
        conversation.close(timeout=10)
        assert conversation.answered() == []

    def test_an_initialize_the_session_refuses_fails_the_first_line(self, world):
        conversation = world.open("host", driven=True, answer_questions=True, STUB_INIT="error")
        with pytest.raises(RuntimeError, match="question host"):
            conversation.say("turn 1")
        conversation.abort()
        conversation.close(timeout=10)
        assert [line["type"] for line in world.lines()] == ["control_request"]

    def test_an_initialize_never_answered_fails_the_first_line_in_time(self, world, monkeypatch):
        monkeypatch.setattr(_session, "INIT_WAIT_S", 0.6)
        conversation = world.open("host", driven=True, answer_questions=True, STUB_INIT="none")
        started = time.time()
        with pytest.raises(RuntimeError, match="question host"):
            conversation.say("turn 1")
        assert time.time() - started < 5
        conversation.abort()
        conversation.close(timeout=10)

    def test_a_request_after_stdin_closed_leaves_the_stream_whole(self, world):
        conversation = _host(world, _ASK, STUB_AFTER_EOF="1")
        assert conversation.close(timeout=10) == 0
        events = [json.loads(line) for line in world.stream.read_text().splitlines()]
        assert events[-1] == {"type": "system", "subtype": "after"}

    def test_a_one_shot_conversation_answers_nothing(self, world):
        conversation = world.open("oneshot", driven=False)
        conversation.close(timeout=10)
        assert conversation.answered() == []

    def test_a_one_shot_conversation_cannot_be_a_host_and_starts_nothing(self, world):
        with pytest.raises(ValueError, match="cannot answer questions"):
            world.open("oneshot", driven=False, answer_questions=True)
        assert not (world.state / "pid").exists()
