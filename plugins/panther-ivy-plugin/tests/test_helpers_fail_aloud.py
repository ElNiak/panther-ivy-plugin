"""A helper module that cannot do its work fails a test.

``tests/_ps.py`` and ``tests/_listed_files.py`` stand between a test and the
machine: one says whether ``ps`` can be read, the other which files a whole-tree
test reads. ``LAUNCHERS`` in ``tests/_shared_helpers.py`` says which servers the
launcher tests start. An answer that is wrong in silence there skips a test, or
leaves it with less to check or nothing, and the suite stays green.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tests import _ps
from tests._listed_files import GIT_ENV, python_files
from tests._parity import PLUGIN_ROOT
from tests._shared_helpers import LAUNCHERS

pytestmark = pytest.mark.unit


def test_a_ps_that_never_answers_fails_the_test(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A slow machine is not one without a process table, so nothing is skipped."""
    (tmp_path / "ps").write_text("#!/bin/sh\nexec /bin/sleep 5\n", "utf-8")
    (tmp_path / "ps").chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(_ps, "PS_ANSWER_S", 0.2)

    with pytest.raises(subprocess.TimeoutExpired):
        try:
            _ps.require_ps()
        except pytest.skip.Exception:  # let through, it would skip this test too
            pytest.fail("a ps that gave no answer skipped the test")


def _ignored_plugin(tmp_path: Path) -> Path:
    """Lay out a plugin inside a folder that the repository around it ignores."""
    subprocess.run(["git", "init", "-q", tmp_path], check=True, env=GIT_ENV)
    (tmp_path / ".gitignore").write_text("export/\n", "utf-8")
    root = tmp_path / "export" / "plugin"
    (root / "hooks" / ".cache").mkdir(parents=True)
    (root / "hooks" / "hook.py").write_text("", "utf-8")
    (root / "hooks" / ".cache" / "hidden.py").write_text("", "utf-8")
    return root


def test_an_export_in_an_ignored_folder_is_read(tmp_path: Path) -> None:
    """Git runs there and lists nothing, which is no list of what to read."""
    root = _ignored_plugin(tmp_path)

    assert python_files(root, ("hooks",)) == [Path("hooks/hook.py")]


def test_a_listing_with_no_python_file_fails(tmp_path: Path) -> None:
    root = _ignored_plugin(tmp_path)

    with pytest.raises(AssertionError, match="no Python file to read under scripts"):
        python_files(root, ("scripts",))


def test_the_launcher_tests_start_every_server_the_plugin_declares() -> None:
    """A server's last argument is its mode, or the script made for it alone."""
    lsp = json.loads((PLUGIN_ROOT / ".lsp.json").read_text("utf-8"))
    mcp = json.loads((PLUGIN_ROOT / ".mcp.json").read_text("utf-8"))["mcpServers"]
    declared = [
        Path(server["args"][-1]).stem.removeprefix("start-")
        for server in (*lsp.values(), *mcp.values())
    ]

    assert sorted(LAUNCHERS) == sorted(declared)
