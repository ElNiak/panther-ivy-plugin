"""The shell commands the health check hands a triage agent run where it runs them.

An agent copies a command as it stands in the text. One that works on a single
system, or outside the Bash sandbox only, leaves the agent without the file or
the figure that the next step needs.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

from tests._agent_files import SKILLS

pytestmark = pytest.mark.unit

PLUGIN_ROOT = SKILLS.parent
TRIAGE = SKILLS / "triage-ops" / "SKILL.md"
RUNBOOK = SKILLS / "triage-ops" / "references" / "full-health-check.md"

#: `stat` as each system has it: the option it takes, and what it does with the other one.
_STAT = {
    "gnu": 'case "$1" in -c) cat "$3.age";; *) echo "  File: filesystem"; exit 1;; esac',
    "bsd": 'case "$1" in -f) cat "$3.age";; *) echo "stat: illegal option" >&2; exit 1;; esac',
}


def _run(command: str, **changed: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["/bin/sh", "-c", command],
        capture_output=True,
        text=True,
        timeout=20,
        env={**os.environ, **changed},
        check=False,
    )


def _shipped_texts() -> list[Path]:
    folders = ("agents", "commands", "skills", "styles", "output-styles", ".claude/rules")
    texts = [path for folder in folders for path in sorted((PLUGIN_ROOT / folder).rglob("*.md"))]
    assert len(texts) > 50, len(texts)
    return texts


def test_the_evidence_file_is_made_in_the_temporary_folder_the_shell_may_write(tmp_path):
    """The sandbox names that folder in TMPDIR and lets nothing be written beside it."""
    raw = RUNBOOK.read_text(encoding="utf-8").split("\n## Raw outputs\n", 1)[1].split("\n## ", 1)[0]
    (command,) = re.findall(r"`(mktemp [^`]*)`", raw)
    done = _run(command, TMPDIR=str(tmp_path))
    assert done.returncode == 0, done.stderr
    made = Path(done.stdout.strip())
    assert made.is_file()
    assert made.parent.samefile(tmp_path)


def test_no_shipped_text_makes_a_temporary_file_by_prefix():
    """`mktemp -t` reads its argument as another thing on each system, and on macOS skips TMPDIR."""
    found = [
        f"{path.relative_to(PLUGIN_ROOT)}: {line.strip()[:80]}"
        for path in _shipped_texts()
        for line in path.read_text(encoding="utf-8").splitlines()
        if re.search(r"\bmktemp\b[^`|;&]* -\w*t\b", line)
    ]
    assert found == []


@pytest.mark.parametrize("system", sorted(_STAT))
@pytest.mark.parametrize("path", [TRIAGE, RUNBOOK], ids=["skill", "runbook"])
def test_the_age_of_the_log_is_read_on_each_system(path, system, tmp_path):
    (age,) = re.findall(r"\$\(\( \$\(date \+%s\) - .*\)\)", path.read_text(encoding="utf-8"))
    log = tmp_path / "ivy-lsp-1-2.log"
    log.write_text("", encoding="utf-8")
    # The fake says the log was written at second 0, so its age is the clock itself.
    (tmp_path / "ivy-lsp-1-2.log.age").write_text("0\n", encoding="utf-8")
    fake = tmp_path / "bin" / "stat"
    fake.parent.mkdir()
    fake.write_text(f"#!/bin/sh\n{_STAT[system]}\n", encoding="utf-8")
    fake.chmod(0o755)
    done = _run(f'lsp_log="{log}"; echo {age}', PATH=f"{fake.parent}:{os.environ['PATH']}")
    assert done.returncode == 0, done.stderr
    assert int(done.stdout) > 1_000_000_000
