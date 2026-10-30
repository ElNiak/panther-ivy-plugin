"""A case the wire probe refuses before it launches anything exits 2, the VOID code.

``scripts/probe/wire-probe.py`` promises exit 2 when "the run says nothing about the
plugin", and a case refused before any session starts says nothing about it. Python
exits 1 for a ``SystemExit`` that carries a string, and 1 is the script's FAIL code, so
the command line turns a ``VOID:`` refusal into exit 2 with the same text on stderr.
Every other ending keeps its code.

Each case runs the script as an operator does, in a child process, from a copy of
``scripts/probe/`` holding its own ``cases/`` folder: ``--case`` reads only that folder,
and no shipped case declares ``setup.copy_tree``. The copy is taken from the files on
disk when the test runs, so it is the code under test. A stub ``claude`` first on
``PATH`` marks any launch; none of these commands may launch one.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PROBE_DIR = Path(__file__).resolve().parent.parent / "scripts" / "probe"

#: The script's exit codes, spelled out: it is run here, never imported.
EXIT_PASS, EXIT_FAIL, EXIT_VOID = 0, 1, 2

_STUB_CLAUDE = '#!/bin/sh\ntouch "$(dirname "$0")/launched"\nexit 1\n'


class Probe:
    """A copy of the probe folder, a stub ``claude``, and where one command runs."""

    def __init__(self, root: Path) -> None:
        self.dir = root / "plugin" / "scripts" / "probe"
        shutil.copytree(
            PROBE_DIR, self.dir, ignore=shutil.ignore_patterns("cases", "__pycache__")
        )
        (self.dir / "cases").mkdir()
        self.bin = root / "bin"
        self.bin.mkdir()
        claude = self.bin / "claude"
        claude.write_text(_STUB_CLAUDE)
        claude.chmod(0o755)
        self.work = root / "work"
        self.work.mkdir()
        self.out = root / "out"
        temp = root / "tmp"
        temp.mkdir()
        # No IVY_* or GIT_* variable reaches the child: an inherited GIT_DIR would
        # point the harness's repository lookup at another tree. Its scratch lands
        # under this test's TMPDIR.
        self.env = {
            k: v for k, v in os.environ.items() if not k.startswith(("IVY_", "GIT_"))
        }
        self.env["PATH"] = f"{self.bin}{os.pathsep}{self.env.get('PATH', '')}"
        self.env["TMPDIR"] = str(temp)

    def case(self, name: str, body: dict) -> None:
        (self.dir / "cases" / f"{name}.json").write_text(json.dumps(body))

    def run(self, *argv: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(self.dir / "wire-probe.py"), *argv],
            cwd=self.work,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    @property
    def launched(self) -> bool:
        return (self.bin / "launched").exists()


@pytest.fixture
def probe(tmp_path: Path) -> Probe:
    return Probe(tmp_path)


def _assert_void(done: subprocess.CompletedProcess[str], reason: str) -> None:
    assert done.returncode == EXIT_VOID, (done.returncode, done.stderr)
    assert reason in done.stderr
    assert done.stderr.count("VOID:") == 1, done.stderr


class TestARefusedCaseExitsVoid:
    def test_a_case_with_no_case_file(self, probe):
        done = probe.run("run", "--case", "no-such-case", "--out-dir", str(probe.out))
        _assert_void(done, "VOID: no case file")
        assert not probe.launched

    def test_a_tree_copy_the_harness_cannot_make(self, probe):
        # Refused as "needs the harness launched inside a git work tree" when the
        # test's temporary directory is in none, as "is not a directory" when it is
        # in one: a refusal either way.
        probe.case(
            "copies",
            {
                "prompt": "go",
                "tokens": ["t"],
                "setup": {"copy_tree": {"tree": "no/such/source"}},
            },
        )
        done = probe.run("run", "--case", "copies", "--out-dir", str(probe.out))
        _assert_void(done, "VOID: setup.copy_tree")
        assert not probe.launched

    def test_an_arm_line_without_its_arm_block(self, probe):
        messages = probe.work / "messages.txt"
        messages.write_text("hello\nARM\n")
        done = probe.run(
            "run",
            "--messages",
            str(messages),
            "--token",
            "t",
            "--out-dir",
            str(probe.out),
        )
        _assert_void(
            done, "VOID: a case needs both an `arm` block and an ARM message line"
        )
        assert not probe.launched


class TestEveryOtherEndingKeepsItsCode:
    def test_listing_the_cases_exits_pass(self, probe):
        done = probe.run("list-cases")
        assert done.returncode == EXIT_PASS, done.stderr

    def test_scoring_a_folder_with_no_run_record_returns_void_on_stdout(
        self, probe, tmp_path
    ):
        empty = tmp_path / "no-run"
        empty.mkdir()
        done = probe.run("score", "--run", str(empty))
        assert done.returncode == EXIT_VOID
        assert "VOID: cannot read" in done.stdout
        assert done.stderr == ""

    def test_a_run_record_missing_its_fields_is_void_and_names_them(
        self, probe, tmp_path
    ):
        run_dir = tmp_path / "bare-run"
        run_dir.mkdir()
        (run_dir / "run.json").write_text("{}")
        done = probe.run("score", "--run", str(run_dir))
        assert done.returncode == EXIT_VOID
        assert done.stdout == (
            f"VOID: {run_dir.resolve() / 'run.json'} lacks 'session_id', 'tokens', 'expect', "
            "'plugin_name', 'cwd', which the judge needs\n"
        )
        assert done.stderr == ""
        assert not (run_dir / "verdict.json").exists()
