"""A stand-in for the ``claude`` program, and a search path with no other one on it.

The real program can open a paid session, so no test may start it, by accident either.
Three things keep it out:

- A stand-in is a shell script whose first line names ``/bin/sh``, so it starts wherever
  the tests' Python lies. The first line of a script cannot hold a path with a space: a
  stand-in that names such a Python there does not start, and the system then goes on to
  the next ``claude`` on the search path.
- :func:`search_path` holds the stand-in's folder and the system's two, and none that the
  person who runs the tests has.
- ``conftest.py`` puts :func:`write_refusing_claude`'s program first on the search path of
  the test process, for a test that starts ``claude`` without a stand-in of its own. That
  test fails.
"""

from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path

#: What the refusing program exits with.
REFUSED_EXIT = 97
#: The variables a shell can add to the environment it hands on.
ADDED_BY_THE_SHELL = frozenset({"PWD", "OLDPWD", "SHLVL", "_"})


def search_path(folder: Path) -> str:
    """Return a ``PATH`` with *folder* first and the system's programs after it."""
    return os.pathsep.join([str(folder), "/usr/bin", "/bin"])


def write_claude(folder: Path, script: str) -> Path:
    """Write a stand-in in a folder of the test's own.

    Args:
        folder: The folder for the program; it is made when it is missing.
        script: The text of a shell script, its first line included.

    Returns:
        The program's path.
    """
    folder.mkdir(parents=True, exist_ok=True)
    program = folder / "claude"
    program.write_text(script, encoding="utf-8")
    program.chmod(0o755)
    return program


def write_python_claude(folder: Path, source: str) -> Path:
    """Write a stand-in that runs *source* with the Python that runs the tests.

    The shell hands its process over to that Python, so the process that a test signals or
    whose number it reads is the one that runs *source*.

    Args:
        folder: The folder for the program; it is made when it is missing.
        source: The text of a Python program.

    Returns:
        The program's path.
    """
    body = folder / "stand-in-claude.py"
    program = write_claude(
        folder, f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(body))} "$@"\n'
    )
    body.write_text(source, encoding="utf-8")
    return program


def write_refusing_claude(folder: Path) -> Path:
    """Write a ``claude`` that refuses every start and notes it.

    Args:
        folder: The folder for the program; it is made when it is missing.

    Returns:
        The file with one line for each start, its arguments; it is there after the first.
    """
    started = folder / "started"
    write_claude(
        folder, f'#!/bin/sh\nprintf "%s\\n" "claude $*" >> {shlex.quote(str(started))}\nexit {REFUSED_EXIT}\n'
    )
    return started
