"""What a user must know before an update or a commit stands where the user reads it.

Two facts are easy to add in code and forget in text. A manifest key can need a newer Claude Code,
and an older one then refuses the whole plugin with nothing in the plugin's texts to explain it.
A hook can keep more of what the user typed than the guide says, in a folder that git tracks.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))
from lib.workflow_state import preserved  # noqa: E402

#: Keys of a `userConfig` field that an older Claude Code refuses, with the first version that
#: accepts them, from the plugins reference at code.claude.com.
KEY_NEEDS = {"options": (2, 1, 271)}

_STATED_MINIMUM = re.compile(r"Claude Code (\d+)\.(\d+)\.(\d+) or later")


def _needed_version() -> tuple[int, ...]:
    """The newest Claude Code that a key of the manifest's options asks for."""
    manifest = json.loads((PLUGIN_ROOT / ".claude-plugin" / "plugin.json").read_text())
    used = {key for field in manifest["userConfig"].values() for key in field}
    return max((KEY_NEEDS[key] for key in used & KEY_NEEDS.keys()), default=(0,))


def _section(path: Path, heading: str) -> str:
    """The text under the first *heading* of *path*, up to the next one of its level."""
    text = path.read_text(encoding="utf-8")
    level = heading.split(" ", 1)[0]
    _, found, rest = text.partition(f"\n{heading}\n")
    assert found, f"{path.name} has no heading {heading!r}"
    return re.split(rf"\n#{{1,{len(level)}}} ", rest, maxsplit=1)[0]


@pytest.mark.parametrize(
    "path, heading",
    [
        (PLUGIN_ROOT.parents[1] / "README.md", "## Prerequisites"),
        (PLUGIN_ROOT / "CHANGELOG.md", "### Migration notes"),
    ],
    ids=["readme", "changelog"],
)
def test_the_minimum_claude_code_version_is_stated(path: Path, heading: str) -> None:
    """The version that the manifest's keys need stands before the update, not after its failure."""
    stated = _STATED_MINIMUM.search(_section(path, heading))
    assert stated, f"{path.name} names no minimum version of Claude Code"
    assert tuple(map(int, stated.groups())) == _needed_version()


def test_the_guide_says_that_whole_prompts_are_kept() -> None:
    """Where the prompts lie, that git tracks them, and that they are looked at before a commit."""
    guide = PLUGIN_ROOT / "docs" / "user-guide.md"
    told = " ".join(_section(guide, "### What the plugin records and shows").split())
    kept = preserved.store_path("<protocol>", "prompt", "<digest>")
    assert kept.as_posix() in told
    assert "git does not ignore these files" in told
    assert "before you commit or publish" in told
    assert "| `[ivy-prompt]` |" in guide.read_text(encoding="utf-8")


@pytest.mark.parametrize("name", ["README.md", "CHANGELOG.md", "docs/user-guide.md"])
def test_a_shared_computer_and_an_open_drive_are_told_the_way_out(name: str) -> None:
    """The folder that only the user can open, and the root on a drive that shows all as open."""
    told = " ".join((PLUGIN_ROOT / name).read_text(encoding="utf-8").split())
    assert (
        "On a computer that you share with other users, set `IVY_LSP_RUNTIME_DIR` to a folder "
        "that only you can open."
    ) in told
    assert re.search(
        "[Ss]et `IVY_WORKSPACE_ROOT` to the folder that holds `protocol-testing/` or `.ivyworkspace`", told
    )
    assert "shows every folder as open" in told
    assert "nobody else can really write" in told
    assert "what lies deeper" in told
    assert "On a drive that shows another owner than you for everything, this does not help" in told


def test_the_guide_says_what_the_event_log_keeps() -> None:
    """The start of each prompt and of each shell command, and the option that stops it."""
    guide = PLUGIN_ROOT / "docs" / "user-guide.md"
    told = " ".join(_section(guide, "### What the plugin records and shows").split())
    assert "the first 100 characters of each prompt" in told
    assert "the first 200 of each Bash command" in told
    assert "`observability_enabled`" in told
