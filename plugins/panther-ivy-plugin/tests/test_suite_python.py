"""The suite runs under the Python the hooks run under, and says so where it cannot.

Many tests call a hook library in the test process. Under another Python such a test
proves nothing about the hook: Python 3.10, for one, refuses times that 3.11 reads.
"""

from __future__ import annotations

import json
import re
import runpy
import sys
import tomllib

import pytest

from tests._hook_run import START_PYTHON
from tests._parity import PLUGIN_ROOT

pytestmark = pytest.mark.unit

_ROOT = PLUGIN_ROOT.parents[1]
_PACKAGE = PLUGIN_ROOT / "tests" / "__init__.py"


def _hooks_python() -> str:
    """The version that ``scripts/start-python.sh`` names, such as ``3.11``."""
    source = START_PYTHON.read_text(encoding="utf-8")
    (version,) = re.findall(r'^PYTHON_VERSION="([0-9.]+)"$', source, re.MULTILINE)
    return version


def test_every_place_that_names_the_suites_python_names_the_hooks_one():
    version = _hooks_python()
    project = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    guard = json.loads((_ROOT / ".githooks" / "commit_guard.json").read_text(encoding="utf-8"))
    create = guard["environments"]["tools"]["create"]
    checker = json.loads((PLUGIN_ROOT / "pyrightconfig.json").read_text(encoding="utf-8"))
    assert project["requires-python"] == f">={version}"
    assert f"--python {version} " in create
    assert checker["pythonVersion"] == version
    assert create in (PLUGIN_ROOT / "README.md").read_text(encoding="utf-8")


def test_an_older_python_stops_the_run_with_one_line(monkeypatch):
    major, minor = map(int, _hooks_python().split("."))
    monkeypatch.setattr(sys, "version_info", (major, minor - 1, 12, "final", 0))
    with pytest.raises(SystemExit) as stop:
        runpy.run_path(str(_PACKAGE))
    (line,) = str(stop.value).splitlines()
    assert f"Python {major}.{minor} or newer" in line
    assert f"this is Python {major}.{minor - 1}:" in line
    named = re.search(r"under \"(.+?)\" in (\S+)", line)
    assert named, line
    assert f"**{named[1]}" in (_ROOT / named[2]).read_text(encoding="utf-8")


def test_the_hooks_python_and_a_newer_one_run_the_suite(monkeypatch):
    major, minor = map(int, _hooks_python().split("."))
    for newer in (0, 1):
        monkeypatch.setattr(sys, "version_info", (major, minor + newer, 0, "final", 0))
        runpy.run_path(str(_PACKAGE))
