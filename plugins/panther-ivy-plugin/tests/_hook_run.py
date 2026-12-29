"""One hook script, run in a process of its own with a payload on stdin.

``conftest.py`` hands :func:`run_hook_script` to a test as its ``run_hook``
fixture. A helper at the top level of a test file cannot ask for a fixture, so it
imports the function from here. Both ways run a hook with the same defaults.

A hook runs here under the Python it runs under in a session, which
``scripts/start-python.sh`` names (:func:`plugin_python`), and not under the one that
runs the tests.
"""

from __future__ import annotations

import functools
import json
import os
import subprocess
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Literal, overload

from tests._parity import PLUGIN_ROOT

START_PYTHON = PLUGIN_ROOT / "scripts" / "start-python.sh"
#: The environment this process started with. A test may have moved ``HOME`` since, and
#: uv looks for its cache there. The script finds no folder to note its Python in, so a
#: run of the suite leaves nothing in the user's Claude Code folder.
START_ENVIRONMENT = {**os.environ, "CLAUDE_CONFIG_DIR": os.devnull}


@functools.lru_cache(maxsize=None)
def plugin_python() -> str:
    """Return the Python that ``scripts/start-python.sh`` starts, asked for once.

    Returns:
        The path of the interpreter.

    Raises:
        RuntimeError: The script could start none. The message is its own line, then what
            to do in a sandbox, where the command in that line fails too.
    """
    done = subprocess.run(
        [str(START_PYTHON), "-c", "import sys; print(sys.executable)"],
        capture_output=True,
        text=True,
        timeout=60,
        env=START_ENVIRONMENT,
    )
    if done.returncode != 0:
        raise RuntimeError(
            f"{done.stderr.strip()}\nIn a sandbox, set UV_CACHE_DIR to a folder that uv can "
            'write and that holds the packages: see "Developing the plugin in a shared '
            'checkout" in the README.'
        )
    return done.stdout.strip()


@overload
def run_hook_script(
    script: str | Path,
    payload: dict | None = None,
    *,
    argv: Iterable[str] = (),
    env: Mapping[str, str] | None = None,
    unset: Iterable[str] = (),
    inherit: bool = True,
    cwd: str | Path | None = None,
    timeout: float | None = 20,
    raw: Literal[False] = False,
) -> dict: ...


@overload
def run_hook_script(
    script: str | Path,
    payload: dict | None = None,
    *,
    argv: Iterable[str] = (),
    env: Mapping[str, str] | None = None,
    unset: Iterable[str] = (),
    inherit: bool = True,
    cwd: str | Path | None = None,
    timeout: float | None = 20,
    raw: Literal[True],
) -> subprocess.CompletedProcess[str]: ...


def run_hook_script(
    script: str | Path,
    payload: dict | None = None,
    *,
    argv: Iterable[str] = (),
    env: Mapping[str, str] | None = None,
    unset: Iterable[str] = (),
    inherit: bool = True,
    cwd: str | Path | None = None,
    timeout: float | None = 20,
    raw: bool = False,
) -> dict | subprocess.CompletedProcess[str]:
    """Run a hook script on a payload and return what it printed.

    The hook gets a copy of the current environment, taken at the call, with
    ``CLAUDE_PLUGIN_ROOT`` set to this plugin when it has none.

    Args:
        script: Path to the hook script.
        payload: The hook input, sent as JSON on stdin (``{}`` when not given).
        argv: Arguments after the script's path, such as ``--event`` and its name.
        env: Variables laid over that environment last.
        unset: Variables taken out of it before ``env`` is laid over it.
        inherit: False makes ``env`` the hook's whole environment. Nothing is
            copied then, and ``CLAUDE_PLUGIN_ROOT`` is not added.
        cwd: The hook's working directory, the caller's own when not given.
        timeout: Seconds the hook may take; None sets no limit.
        raw: True returns the completed process, whatever its exit code.

    Returns:
        The JSON object the hook printed, or ``{}`` when it printed nothing.
        With ``raw``, the completed process.

    Raises:
        AssertionError: The hook exited with a code other than 0, without ``raw``.
        subprocess.TimeoutExpired: The hook took longer than ``timeout``.
        json.JSONDecodeError: The hook printed something that is not one JSON value,
            without ``raw``.
    """
    full_env = os.environ.copy() if inherit else {}
    if inherit:
        full_env.setdefault("CLAUDE_PLUGIN_ROOT", str(PLUGIN_ROOT))
    for name in unset:
        full_env.pop(name, None)
    full_env.update(env or {})
    proc = subprocess.run(
        [plugin_python(), str(script), *argv],
        input=json.dumps({} if payload is None else payload),
        capture_output=True,
        text=True,
        timeout=timeout,
        cwd=str(cwd) if cwd else None,
        env=full_env,
    )
    if raw:
        return proc
    assert (
        proc.returncode == 0
    ), f"hook exited {proc.returncode}: stderr={proc.stderr!r}"
    return json.loads(proc.stdout) if proc.stdout.strip() else {}
