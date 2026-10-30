"""The wire probe's port to the ``claude`` process: open it, talk to it, close it.

The ``claude`` command line is the wire probe's one external dependency, so it is reached through
one port. :class:`Session` opens a :class:`Conversation` with a ``claude`` process;
:class:`ClaudeCLI` is the adapter that starts the real one. A test hands the recording a scripted
session of its own instead.

A conversation is **driven** when the case sends its lines one turn at a time
(``--input-format stream-json``) and **one-shot** when the prompt is on the command line. The
caller computes the child's argv and environment; the adapter adds nothing to either.

A driven conversation opened with ``answer_questions`` is the session's **question host**: the
caller has put ``--permission-prompt-tool stdio`` on the command line, so every permission prompt
of the session arrives on stdout as a ``control_request`` and waits for its answer on stdin. The
conversation sends an ``initialize`` request before the first line and answers each prompt in the
shapes the Agent SDK uses: an ``AskUserQuestion`` call is allowed with the option whose label ends
in "(Recommended)", else the first; every other tool is refused as ``-p`` refuses one; a request of
any other kind gets an error. Each question and the answer given is kept for the record.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import IO, Any, Protocol

#: How long :meth:`Conversation.say` waits for its turn's ``result`` by default, in seconds.
TURN_WAIT_S = 480
#: How long the first line of a question host waits for the session to accept its ``initialize``
#: request, in seconds; the Agent SDK waits as long for a control request's answer.
INIT_WAIT_S = 60
#: How often a driven conversation checks for its turn's ``result``, in seconds.
_POLL_S = 0.5
#: How long closing a driven conversation waits for its reader thread, in seconds.
_READER_JOIN_S = 5
#: The ``request_id`` of a question host's ``initialize`` request.
_INITIALIZE_ID = "wire-probe-initialize"
#: The label suffix of the option a question host answers with.
_RECOMMENDED = "(Recommended)"
#: What a question host tells the model when it refuses a tool, when the request gives no reason:
#: the sentence ``-p`` uses for a tool it names. For a file tool ``-p`` names the path instead.
REFUSAL = "Claude requested permissions to use {tool}, but you haven't granted it yet."


class Conversation(Protocol):
    """One ``claude`` process, from its start to its exit."""

    def say(self, message: str, *, within: float = TURN_WAIT_S) -> bool:
        """Send one user line and wait for that turn's ``result`` event.

        Args:
            message: The line to send.
            within: How long to wait for the result, in seconds.

        Returns:
            True when one more ``result`` arrived; False when the process exited or the wait
            ran out first.

        Raises:
            RuntimeError: A question host's first line, when the session refused its
                ``initialize`` request or did not answer it within :data:`INIT_WAIT_S`.
        """
        ...

    def close(self, *, timeout: float) -> int | None:
        """End the conversation and return the process's exit code.

        Args:
            timeout: How long to wait for the process to exit, in seconds.

        Returns:
            The exit code. A one-shot process still running at ``timeout`` is killed and gives
            ``-1``. A driven process still running at ``timeout`` is killed and not waited for,
            so it gives ``None``.
        """
        ...

    def abort(self) -> None:
        """Kill the process at once. :meth:`close` still follows."""
        ...

    def answered(self) -> list[dict[str, Any]]:
        """Return each question a question host answered, in the order it answered them.

        Returns:
            One entry per question: ``message`` (the number of the sent line whose turn asked it,
            from 1), ``tool_use_id``, ``question``, ``answer`` (the option's label, or ``None``
            when it had none to choose) and ``recommended`` (whether that option was marked
            "(Recommended)"). Empty for a conversation that is no question host.
        """
        ...


class Session(Protocol):
    """What opens a :class:`Conversation`."""

    def open(
        self,
        argv: Sequence[str],
        *,
        cwd: str | Path,
        env: Mapping[str, str],
        stream: Path,
        stderr: Path,
        driven: bool,
        answer_questions: bool = False,
    ) -> Conversation:
        """Start the process.

        Args:
            argv: The command line, ``claude`` first.
            cwd: The working directory.
            env: The whole environment the process gets.
            stream: Where the process's stdout (its event stream) is written.
            stderr: Where its stderr is written; truncated on each open.
            driven: True to send lines turn by turn through :meth:`Conversation.say`; False when
                the prompt is on the command line and stdin is left as it is.
            answer_questions: True to make the driven conversation the session's question host;
                ``argv`` must then carry ``--permission-prompt-tool stdio``.

        Returns:
            The conversation with the started process.

        Raises:
            ValueError: ``answer_questions`` on a one-shot conversation, which has no stdin to
                answer on.
        """
        ...


class ClaudeCLI:
    """The production :class:`Session`: starts the real ``claude`` command line."""

    def open(
        self,
        argv: Sequence[str],
        *,
        cwd: str | Path,
        env: Mapping[str, str],
        stream: Path,
        stderr: Path,
        driven: bool,
        answer_questions: bool = False,
    ) -> Conversation:
        if answer_questions and not driven:
            raise ValueError("a one-shot conversation cannot answer questions: it has no stdin to answer on")
        err = stderr.open("w")
        try:
            if driven:
                return _DrivenConversation(argv, cwd, env, stream, err, answer_questions=answer_questions)
            return _OneShotConversation(argv, cwd, env, stream, err)
        except BaseException:
            err.close()
            raise


def _choose(question: Mapping[str, Any]) -> tuple[str | None, bool]:
    """Pick a question's answer: the option marked "(Recommended)", else the first.

    Returns:
        The option's label and whether it was the recommended one; ``(None, False)`` when the
        question has no labelled option.
    """
    labels = [
        option["label"]
        for option in question.get("options") or []
        if isinstance(option, Mapping) and isinstance(option.get("label"), str)
    ]
    for label in labels:
        if label.rstrip().endswith(_RECOMMENDED):
            return label, True
    return (labels[0], False) if labels else (None, False)


def _respond(event: Mapping[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Answer one ``control_request`` as a question host does.

    Args:
        event: The ``control_request`` event the session sent.

    Returns:
        The ``control_response`` to send, and one entry per question an ``AskUserQuestion`` call
        asked (``tool_use_id``, ``question``, ``answer``, ``recommended``); no entry for any other
        request. A call with a question that has no option to choose is refused whole.
    """
    request_id = event.get("request_id")
    request = event.get("request") or {}
    subtype = request.get("subtype")
    if subtype != "can_use_tool":
        error = {
            "subtype": "error",
            "request_id": request_id,
            "error": f"Unsupported control request subtype: {subtype}",
        }
        return {"type": "control_response", "response": error}, []
    tool = request.get("tool_name")
    refusal = request.get("decision_reason")
    if not isinstance(refusal, str) or not refusal:
        refusal = REFUSAL.format(tool=tool)
    asked: list[dict[str, Any]] = []
    data: dict[str, Any] = {"behavior": "deny", "message": refusal}
    if tool == "AskUserQuestion":
        tool_input = request.get("input") or {}
        answers = {}
        for question in tool_input.get("questions") or []:
            answer, recommended = _choose(question)
            asked.append(
                {
                    "tool_use_id": request.get("tool_use_id"),
                    "question": question.get("question"),
                    "answer": answer,
                    "recommended": recommended,
                }
            )
            answers[question.get("question")] = answer
        if asked and all(entry["answer"] is not None for entry in asked):
            data = {"behavior": "allow", "updatedInput": {**tool_input, "answers": answers}}
    response = {"subtype": "success", "request_id": request_id, "response": data}
    return {"type": "control_response", "response": response}, asked


class _DrivenConversation:
    """A ``claude`` process fed one line per turn on stdin.

    ``--input-format stream-json`` does not wait for a turn to finish: a queued second message
    is dequeued mid-turn as ``queued_command`` and derails the run (measured 2026-09-10). So
    :meth:`say` waits for the turn's ``result`` event before it returns.

    A question host also writes to stdin from its reader thread, mid-turn, so every write to
    stdin holds one lock.
    """

    def __init__(
        self,
        argv: Sequence[str],
        cwd: str | Path,
        env: Mapping[str, str],
        stream: Path,
        err: IO[str],
        *,
        answer_questions: bool = False,
    ) -> None:
        self._err = err
        self._proc = subprocess.Popen(
            list(argv),
            cwd=cwd,
            env=dict(env),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=err,
            text=True,
        )
        self._results: list[dict[str, object]] = []
        self._stdin_lock = threading.Lock()
        self._host = answer_questions
        self._accepted = not answer_questions
        self._init_reply: dict[str, Any] | None = None
        self._init_seen = threading.Event()
        self._answered: list[dict[str, Any]] = []
        self._said = 0
        self._sink = stream.open("w")
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()
        if self._host:
            initialize = {"subtype": "initialize", "hooks": None}
            self._write({"type": "control_request", "request_id": _INITIALIZE_ID, "request": initialize})

    def _write(self, event: Mapping[str, Any]) -> None:
        assert self._proc.stdin is not None
        with self._stdin_lock:
            self._proc.stdin.write(json.dumps(event) + "\n")
            self._proc.stdin.flush()

    def _read(self) -> None:
        assert self._proc.stdout is not None
        for line in self._proc.stdout:
            self._sink.write(line)
            self._sink.flush()
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            kind = event.get("type")
            if kind == "result":
                self._results.append(event)
            elif self._host and kind == "control_response":
                response = event.get("response") or {}
                if response.get("request_id") == _INITIALIZE_ID:
                    self._init_reply = response
                    self._init_seen.set()
            elif self._host and kind == "control_request":
                self._answer(event)

    def _answer(self, event: Mapping[str, Any]) -> None:
        reply, asked = _respond(event)
        for entry in asked:
            self._answered.append({"message": self._said, **entry})
            print(f"[wire-probe] answered {entry['question']!r} with {entry['answer']!r}", flush=True)
        try:
            self._write(reply)
        except (OSError, ValueError):
            # The conversation closed stdin first: the session gets no answer, and the reader keeps
            # draining stdout so the stream stays whole.
            print(f"[wire-probe] could not answer request {event.get('request_id')}: stdin is closed", flush=True)

    def _await_init(self) -> None:
        deadline = time.time() + INIT_WAIT_S
        while not self._init_seen.is_set() and self._proc.poll() is None and time.time() < deadline:
            self._init_seen.wait(_POLL_S)
        reply = self._init_reply
        if reply is None or reply.get("subtype") != "success":
            why = "it got no answer" if reply is None else f"it got {reply.get('subtype')}: {reply.get('error')}"
            raise RuntimeError(f"the session did not accept the question host's initialize request; {why}")
        self._accepted = True

    def say(self, message: str, *, within: float = TURN_WAIT_S) -> bool:
        if not self._accepted:
            self._await_init()
        want = len(self._results) + 1
        self._said += 1
        self._write({"type": "user", "message": {"role": "user", "content": message}})
        deadline = time.time() + within
        while len(self._results) < want and self._proc.poll() is None and time.time() < deadline:
            time.sleep(_POLL_S)
        return len(self._results) >= want

    def close(self, *, timeout: float) -> int | None:
        try:
            assert self._proc.stdin is not None
            with self._stdin_lock:
                self._proc.stdin.close()
            try:
                self._proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                self._proc.kill()
            self._reader.join(timeout=_READER_JOIN_S)
        finally:
            self._sink.close()
            self._err.close()
        return self._proc.returncode

    def abort(self) -> None:
        self._proc.kill()

    def answered(self) -> list[dict[str, Any]]:
        return [dict(entry) for entry in self._answered]


class _OneShotConversation:
    """A ``claude`` process whose prompt is on its command line; stdout goes straight to the stream."""

    def __init__(
        self, argv: Sequence[str], cwd: str | Path, env: Mapping[str, str], stream: Path, err: IO[str]
    ) -> None:
        self._err = err
        self._sink = stream.open("w")
        try:
            self._proc = subprocess.Popen(list(argv), cwd=cwd, env=dict(env), stdout=self._sink, stderr=err)
        except BaseException:
            self._sink.close()
            raise

    def say(self, message: str, *, within: float = TURN_WAIT_S) -> bool:
        raise ValueError(
            f"a one-shot conversation takes its prompt on its command line, not {message!r}"
            f" within {within}s"
        )

    def close(self, *, timeout: float) -> int | None:
        try:
            try:
                return self._proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait()
                print(f"[wire-probe] killed after {timeout}s", flush=True)
                return -1
            except BaseException:
                self._proc.kill()
                self._proc.wait()
                raise
        finally:
            self._sink.close()
            self._err.close()

    def abort(self) -> None:
        self._proc.kill()

    def answered(self) -> list[dict[str, Any]]:
        return []
