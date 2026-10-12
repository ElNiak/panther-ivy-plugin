"""The wire probe's port to the ``claude`` process: open it, talk to it, close it.

The ``claude`` command line is the wire probe's one external dependency, so it is reached through
one port. :class:`Session` opens a :class:`Conversation` with a ``claude`` process;
:class:`ClaudeCLI` is the adapter that starts the real one. A test hands the recording a scripted
session of its own instead.

A conversation is **driven** when the case sends its lines one turn at a time
(``--input-format stream-json``) and **one-shot** when the prompt is on the command line. The
caller computes the child's argv and environment; the adapter adds nothing to either.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import IO, Protocol

#: How long :meth:`Conversation.say` waits for its turn's ``result`` by default, in seconds.
TURN_WAIT_S = 480
#: How often a driven conversation checks for its turn's ``result``, in seconds.
_POLL_S = 0.5
#: How long closing a driven conversation waits for its reader thread, in seconds.
_READER_JOIN_S = 5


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

        Returns:
            The conversation with the started process.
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
    ) -> Conversation:
        err = stderr.open("w")
        try:
            if driven:
                return _DrivenConversation(argv, cwd, env, stream, err)
            return _OneShotConversation(argv, cwd, env, stream, err)
        except BaseException:
            err.close()
            raise


class _DrivenConversation:
    """A ``claude`` process fed one line per turn on stdin.

    ``--input-format stream-json`` does not wait for a turn to finish: a queued second message
    is dequeued mid-turn as ``queued_command`` and derails the run (measured 2026-09-10). So
    :meth:`say` waits for the turn's ``result`` event before it returns.
    """

    def __init__(
        self, argv: Sequence[str], cwd: str | Path, env: Mapping[str, str], stream: Path, err: IO[str]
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
        self._sink = stream.open("w")
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _read(self) -> None:
        assert self._proc.stdout is not None
        for line in self._proc.stdout:
            self._sink.write(line)
            self._sink.flush()
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event.get("type") == "result":
                self._results.append(event)

    def say(self, message: str, *, within: float = TURN_WAIT_S) -> bool:
        assert self._proc.stdin is not None
        want = len(self._results) + 1
        self._proc.stdin.write(
            json.dumps({"type": "user", "message": {"role": "user", "content": message}}) + "\n"
        )
        self._proc.stdin.flush()
        deadline = time.time() + within
        while len(self._results) < want and self._proc.poll() is None and time.time() < deadline:
            time.sleep(_POLL_S)
        return len(self._results) >= want

    def close(self, *, timeout: float) -> int | None:
        try:
            assert self._proc.stdin is not None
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
