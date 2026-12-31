"""No test starts the real ``claude``: the stand-ins start, and any other start is refused."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests._parity import PLUGIN_ROOT
from tests._stand_in_claude import (
    REFUSED_EXIT,
    search_path,
    write_claude,
    write_python_claude,
    write_refusing_claude,
)

pytestmark = pytest.mark.unit


def test_a_stand_in_starts_when_the_path_of_the_tests_python_holds_a_space(tmp_path, monkeypatch):
    """The next ``claude`` on the search path is not started in its place."""
    python = tmp_path / "with a space" / "python"
    python.parent.mkdir()
    python.symlink_to(sys.executable)
    monkeypatch.setattr(sys, "executable", str(python))
    write_python_claude(tmp_path / "bin", "import os, sys\nprint(os.getpid(), sys.argv[1:])\n")
    started = write_refusing_claude(tmp_path / "further along")

    path = f"{search_path(tmp_path / 'bin')}{os.pathsep}{started.parent}"
    child = subprocess.Popen(
        ["claude", "-p", "two words"], env={"PATH": path}, stdout=subprocess.PIPE, text=True
    )
    said, _ = child.communicate(timeout=60)

    assert (child.returncode, said) == (0, f"{child.pid} ['-p', 'two words']\n")
    assert not started.exists()


def test_the_search_path_of_a_stand_in_holds_none_of_the_callers_folders(tmp_path, monkeypatch):
    write_claude(tmp_path / "callers", "#!/bin/sh\nexit 0\n")
    monkeypatch.setenv("PATH", str(tmp_path / "callers"))
    assert search_path(tmp_path / "bin").split(os.pathsep) == [str(tmp_path / "bin"), "/usr/bin", "/bin"]


_STARTS_CLAUDE = """
import os, subprocess

def test_it():
    assert subprocess.run(["claude", "-p", "go"], env=dict(os.environ)).returncode == {code}
"""


def test_a_test_that_starts_claude_without_a_stand_in_meets_the_refusal_and_fails(tmp_path):
    """The body passes, so the failure is the fixture's own, and it names the call."""
    reaches = write_refusing_claude(tmp_path / "callers")
    (tmp_path / "test_it.py").write_text(_STARTS_CLAUDE.format(code=REFUSED_EXIT))
    env = {**os.environ, "PATH": f"{reaches.parent}{os.pathsep}{os.environ['PATH']}"}
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "tests.conftest", "-p", "no:cacheprovider",
         "-c", os.devnull, "--rootdir", str(tmp_path), "--basetemp", str(tmp_path / "base"),
         str(tmp_path / "test_it.py")],
        cwd=PLUGIN_ROOT,
        env={**env, "PYTHONPATH": str(PLUGIN_ROOT)},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert "1 passed, 1 error" in done.stdout, done.stdout + done.stderr
    assert "started `claude`" in done.stdout and "claude -p go" in done.stdout
    assert not reaches.exists(), "the caller's own claude was started"
