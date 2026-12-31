"""A command file says what a user can type, and nothing a reader would trust in vain.

A command's name is its file name. Claude Code does not read a ``name`` key in a
command file's frontmatter, so one can drift from the file name with nothing to
notice, and whoever reads the file then trusts the wrong name.

A command that takes arguments says which in ``argument-hint``. That key is the
only place a user sees what to type before they have typed it; without it the
completion menu shows the command and nothing after it.

A command body is an instruction to the model. A workflow it names has to be one
the plugin defines, or the model is sent somewhere that does not exist and
improvises. The folder's README is read by people choosing a command, so its
introduction names every command file and states no count the folder contradicts.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
COMMANDS = PLUGIN_ROOT / "commands"
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"

sys.path.insert(0, str(SCRIPTS))
from lib.workflow_state.context import _KNOWN_WORKFLOWS  # noqa: E402

# `$ARGUMENTS` is the whole argument string. `$ARGUMENTS[N]`, or `$N` for short, is one
# argument of it, counted from 0: `$0` is the first and `$1` the second. A body that
# reads any of them takes arguments whether or not its frontmatter lists them.
_ARGUMENT_REFERENCE = re.compile(r"\$(?:ARGUMENTS\b(?:\[(\d+)\])?|(\d+)\b)")


def _command_files() -> list[Path]:
    """Every command file. `README.md` documents the folder and is not a command."""
    files = sorted(p for p in COMMANDS.glob("*.md") if p.name != "README.md")
    assert files, f"no command file under {COMMANDS}"
    return files


def _split(path: Path) -> tuple[dict[str, Any], str]:
    """Return a command file's frontmatter as a mapping, and its body.

    Requiring the opening fence is the point: a bare split on ``---`` would
    also split on a horizontal rule in the body and hand back the wrong block.
    """
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n"), f"{path.name} must start with YAML frontmatter"
    parts = text.split("---\n", 2)
    assert len(parts) == 3, f"{path.name}: the frontmatter has no closing '---'"
    frontmatter = yaml.safe_load(parts[1]) or {}
    assert isinstance(frontmatter, dict), f"{path.name}: frontmatter is not a mapping"
    return frontmatter, parts[2]


def test_no_command_file_declares_a_name_key() -> None:
    """A `name:` key that differs from the file name misleads whoever reads the file."""
    offenders = [
        path.name for path in _command_files() if "name" in _split(path)[0]
    ]
    assert not offenders, (
        "a command is named by its file, and a `name:` key is never read:\n  "
        + "\n  ".join(offenders)
    )


def test_a_command_that_takes_arguments_declares_an_argument_hint() -> None:
    """Without the hint, the completion menu shows a command and not what follows it."""
    offenders = []
    for path in _command_files():
        frontmatter, body = _split(path)
        takes_arguments = bool(frontmatter.get("arguments")) or bool(
            _ARGUMENT_REFERENCE.search(body)
        )
        hint = frontmatter.get("argument-hint")
        if takes_arguments and not (isinstance(hint, str) and hint.strip()):
            offenders.append(path.name)
    assert not offenders, (
        "a command that takes arguments shows them in `argument-hint`:\n  "
        + "\n  ".join(offenders)
    )


def _positions(body: str) -> set[int]:
    """The argument positions a body reads, counted from 0 as Claude Code counts them."""
    return {
        int(index or short)
        for index, short in _ARGUMENT_REFERENCE.findall(body)
        if index or short
    }


def test_a_command_that_reads_positions_reads_the_first_one() -> None:
    """`$1` is the second argument: a body that means the first gets the wrong one, or none.

    An unfilled position stays in the text as it is written, so nothing shows the slip.
    """
    assert _positions("a $0, $ARGUMENTS[2] and $ARGUMENTS") == {0, 2}
    offenders = []
    for path in _command_files():
        read = _positions(_split(path)[1])
        if read and read != set(range(len(read))):
            offenders.append(f"{path.name}: reads {sorted(read)}")
    assert not offenders, (
        "positions count from 0, so these leave the first argument out:\n  "
        + "\n  ".join(offenders)
    )


@pytest.mark.parametrize("name", ["injections", "hook-outcomes"])
def test_a_renderer_command_shows_the_model_the_whole_argument_string(name: str) -> None:
    """The first word is a session id or `--agent`, so no fixed position tells what it is."""
    body = _split(COMMANDS / f"{name}.md")[1]
    assert "`$ARGUMENTS`" in body
    assert not _positions(body)


# A workflow named in backticks before the word, as in "the `refine` workflow".
# `\s+` lets the mention wrap over a line break.
_WORKFLOW_MENTION = re.compile(r"`([a-z]+)`\s+workflow")

# "six slash commands" or "6 slash commands": a count a reader takes at its word.
_STATED_COUNT = re.compile(r"\b([a-z]+|\d+) slash commands\b")
_NUMBER_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
}


def _readme_overview() -> str:
    """The README's introduction: everything above its command table."""
    text = (COMMANDS / "README.md").read_text(encoding="utf-8")
    overview, heading, _ = text.partition("\n## Command Reference")
    assert heading, "commands/README.md has no '## Command Reference' heading"
    return overview


def test_a_command_names_only_workflows_that_exist() -> None:
    """A command that sends the model to an undefined workflow leaves it to improvise."""
    offenders = []
    for path in _command_files():
        named = set(_WORKFLOW_MENTION.findall(path.read_text(encoding="utf-8")))
        for name in sorted(named - _KNOWN_WORKFLOWS):
            offenders.append(f"{path.name}: `{name}`")
    assert not offenders, (
        "a command names a workflow the plugin does not define (it defines "
        + ", ".join(sorted(_KNOWN_WORKFLOWS))
        + "):\n  "
        + "\n  ".join(offenders)
    )


def test_the_readme_overview_introduces_every_command() -> None:
    """A command the introduction leaves out is one its reader never learns exists."""
    overview = _readme_overview()
    missing = [
        f"/{path.stem}"
        for path in _command_files()
        if f"`/{path.stem}`" not in overview
    ]
    assert not missing, (
        "commands/README.md's overview does not name:\n  " + "\n  ".join(missing)
    )


def test_the_count_the_readme_states_is_the_number_of_command_files() -> None:
    """A count kept by hand goes stale the day a command file is added."""
    actual = len(_command_files())
    wrong = []
    for word in _STATED_COUNT.findall(_readme_overview()):
        stated = int(word) if word.isdigit() else _NUMBER_WORDS.get(word)
        if stated is not None and stated != actual:
            wrong.append(f"'{word} slash commands', and the folder holds {actual}")
    assert not wrong, "commands/README.md states " + "; ".join(wrong)


#: Protocol names a list of groups would hold. A workspace keeps its own groups in its
#: ``.ivyworkspace`` file, so this is a sample of names, never the list of them.
_GROUP_NAMES = {
    "quic", "apt", "apt_quic", "minip", "bgp", "coap", "new_prot", "mqtt", "ble"
}
_LIST_THE_GROUPS = 'ivy_workspace(action="list")'


def test_no_group_is_named_where_set_workspace_describes_its_target() -> None:
    """The groups are the workspace's own data, so a list written here goes stale."""
    frontmatter, _ = _split(COMMANDS / "set-workspace.md")
    (target,) = [
        argument["description"]
        for argument in frontmatter["arguments"]
        if argument["name"] == "target"
    ]
    readme = (COMMANDS / "README.md").read_text(encoding="utf-8")
    (row,) = [
        line
        for line in readme.splitlines()
        if line.startswith("| `/set-workspace` |") and "`target`" in line
    ]
    for text in (target, row):
        assert not _GROUP_NAMES & set(re.findall(r"\w+", text)), text
        assert _LIST_THE_GROUPS in text, text
