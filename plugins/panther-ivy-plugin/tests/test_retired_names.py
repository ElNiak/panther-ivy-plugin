"""A name the harness retired does not come back.

Each name in ``_RETIRED`` left the harness: the code that defined or read it is
gone. A later edit that writes it again revives the old behaviour or describes
one that is no longer there, so no file of the repository may hold it: code,
tests, documents and settings alike. Only the places in ``_FILES_THAT_MAY`` and
``_LINES_THAT_MAY`` keep one, each with why it may stay. An exception that no
longer holds a retired name fails too, so neither list outlives its reason.

What is read: every file of the checkout that git tracks, or would track because
no ignore file of the repository covers it, those in hidden folders such as
``.claude/rules`` included. Where git lists none (an export, a copy, no git, a
folder that another repository ignores), only the plugin's own folder is read.
There its hidden folders are left out, the rules with them, and so is Python's
bytecode, which repeats the names of the source it was made from.

A name counts where it stands whole: ``IVY_LSP_WORKSPACE_HINT`` is another name
than ``IVY_LSP_WORKSPACE``.

Limits. A name put together at run time is not seen, and neither is a retired
behaviour under a new name. A name right after an escape such as ``\\n`` in
source text is not seen either: the escape's letter reads as part of the name.

A word that is still in use is not in the list, even where one of its old
meanings is gone. ``NOT_RUN`` is an unknown verify status in a journal row, yet
it is PROJECT.md's own word. No hook writes a ``session_end`` or a
``pending_dispatch`` row, yet old journals hold such rows and the rules say so.
The old reply shape was known by its ``success`` key, which tool replies still
carry and hooks still read.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

import pytest

from tests._listed_files import GIT_ENV, listed_by_git, walked

pytestmark = pytest.mark.unit

_PLUGIN_ROOT = Path(__file__).resolve().parent.parent
_REPOSITORY = _PLUGIN_ROOT.parents[1]
_PLUGIN = _PLUGIN_ROOT.relative_to(_REPOSITORY).as_posix()

#: Every retired name, with what it was.
_RETIRED = {
    "IVY_LSP_WORKSPACE": (
        "a second environment variable for the workspace root, which is "
        "IVY_WORKSPACE_ROOT"
    ),
    "alias_legacy_entry": "the hooks' reading of an old journal row as a new one",
    "_alias_legacy_entry": "the engine's copy of that reading, named in documents",
    "_FALLBACK_RUN_TEMPLATE": "the session summary's template for a missing one",
    "_LEGACY_VERIFY_STATUS": "PROJECT.md's reading of an old verify status",
    "_RENAMED": "the parameter card's table of old parameter names",
}

#: Files that may hold any retired name, each with why.
_FILES_THAT_MAY = {
    f"{_PLUGIN}/tests/test_retired_names.py": "it holds the list",
    f"{_PLUGIN}/CHANGELOG.md": (
        "it records what was removed, under the name a reader knew, and a past "
        "entry is not rewritten"
    ),
}


class Mention(NamedTuple):
    """One line that holds a retired name; ``line`` is its text, stripped."""

    file: str
    name: str
    line: str


#: Single lines that may hold one, each with why. A line is known by its text,
#: so it may move; a line that is reworded is read again.
_LINES_THAT_MAY = {
    Mention(
        f"{_PLUGIN}/tests/test_launcher_workspace_root.py",
        "IVY_LSP_WORKSPACE",
        "server. ``IVY_LSP_WORKSPACE`` is a retired name that no engine reads.",
    ): "it says why the test below it looks for the name",
    Mention(
        f"{_PLUGIN}/tests/test_launcher_workspace_root.py",
        "IVY_LSP_WORKSPACE",
        'assert env_value(environment, "IVY_LSP_WORKSPACE") is None',
    ): "it proves that the launcher no longer hands the variable to its server",
    Mention(
        f"{_PLUGIN}/tests/test_workspace_root_discipline.py",
        "IVY_LSP_WORKSPACE",
        '"hooks/scripts/other_var.py": '
        "'import os\\nos.environ.get(\"IVY_LSP_WORKSPACE\")\\n',",
    ): "sample source that a scan for another variable must leave alone; it never runs",
}


def _files_to_read(root: Path, plugin: str) -> list[Path]:
    """List what is read in ``root``, a repository that holds ``plugin``."""
    listed = listed_by_git(root, (".",))
    if listed is not None:
        return listed
    return [
        file
        for file in walked(root, (plugin,))
        if "__pycache__" not in file.parts and file.suffix != ".pyc"
    ]


_WHOLE_NAME = re.compile(rf"\b(?:{'|'.join(map(re.escape, _RETIRED))})\b")


class _Scan(NamedTuple):
    """One pass over some files: which were read, and the lines found in them."""

    read: set[Path]
    mentions: dict[Mention, list[int]]


def _scan(root: Path, files: Iterable[Path]) -> _Scan:
    """Find the retired names in ``files`` (relative to ``root``), with line numbers.

    A listed file that is not on the disk is passed over, and a byte that is not
    UTF-8 is read as a replacement character.
    """
    read: set[Path] = set()
    found: dict[Mention, list[int]] = {}
    for file in files:
        if not (root / file).is_file():
            continue
        read.add(file)
        text = (root / file).read_bytes().decode("utf-8", "replace")
        for number, line in enumerate(text.split("\n"), start=1):
            for name in set(_WHOLE_NAME.findall(line)):
                mention = Mention(file.as_posix(), name, line.strip())
                found.setdefault(mention, []).append(number)
    return _Scan(read, found)


@pytest.fixture(scope="module")
def scan() -> _Scan:
    """The repository's files and every retired name in them, exceptions included."""
    return _scan(_REPOSITORY, _files_to_read(_REPOSITORY, _PLUGIN))


def test_every_file_of_this_repository_is_read(scan: _Scan) -> None:
    """The tests below say nothing of a file the scan leaves out."""
    listed = _files_to_read(_REPOSITORY, _PLUGIN)
    left_out = {file for file in listed if (_REPOSITORY / file).is_file()} - scan.read
    assert scan.read, "no file was read"
    assert not left_out, sorted(map(str, left_out))


def test_no_retired_name_is_back(scan: _Scan) -> None:
    back = [
        f"{mention.file}:{number}: {mention.name} (was {_RETIRED[mention.name]})"
        for mention, numbers in sorted(scan.mentions.items())
        if mention.file not in _FILES_THAT_MAY and mention not in _LINES_THAT_MAY
        for number in numbers
    ]
    assert not back, "these names were removed for good; take them out:\n  " + (
        "\n  ".join(back)
    )


def test_every_exception_still_holds_a_retired_name(scan: _Scan) -> None:
    mentions = scan.mentions
    files = {mention.file for mention in mentions}
    idle = [*(_FILES_THAT_MAY.keys() - files), *(_LINES_THAT_MAY.keys() - mentions)]
    assert not idle, (
        "these exceptions hold no retired name any more; remove or renew them here:"
        "\n  " + "\n  ".join(map(str, idle))
    )


@pytest.mark.parametrize("name", sorted(_RETIRED))
def test_a_retired_name_is_found_in_any_kind_of_file(tmp_path: Path, name: str) -> None:
    lines = {
        "hook.py": f"value = {name}\n",
        "launcher.sh": f'export {name}="$ROOT"\n',
        "guide.md": f"Set `{name}` first.\n",
        "bytes.log": f"\udcff {name}\n",
    }
    for file, line in lines.items():
        text = f"first line\n{line}"
        (tmp_path / file).write_bytes(text.encode("utf-8", "surrogateescape"))

    read, found = _scan(tmp_path, map(Path, [*lines, "deleted.py"]))

    assert {(m.file, m.name): at for m, at in found.items()} == {
        (file, name): [2] for file in lines
    }
    assert read == set(map(Path, lines))


@pytest.mark.parametrize("name", sorted(_RETIRED))
def test_a_longer_name_is_another_name(tmp_path: Path, name: str) -> None:
    (tmp_path / "a.py").write_text(f"{name}_HINT = OLD{name} = {name}2\n", "utf-8")

    assert _scan(tmp_path, [Path("a.py")]).mentions == {}


#: One file of each part of a repository: the hooks, the scripts and the rules of
#: its plugin, and a document at its root.
_PARTS = {
    "plugins/p/hooks/hook.py",
    "plugins/p/scripts/launcher.sh",
    "plugins/p/.claude/rules/rule.md",
    "README.md",
}


def _lay_out(root: Path, *files: str) -> None:
    for file in files:
        (root / file).parent.mkdir(parents=True, exist_ok=True)
        (root / file).write_text("text\n", "utf-8")


def test_every_part_of_a_checkout_is_read(tmp_path: Path) -> None:
    """The hooks, the scripts, the rules and the root documents, staged or not."""
    git = ["git", "-C", str(tmp_path)]
    subprocess.run([*git, "init", "-q"], check=True, env=GIT_ENV)
    _lay_out(tmp_path, *_PARTS)
    subprocess.run([*git, "add", "plugins/p/hooks"], check=True, env=GIT_ENV)

    read = {file.as_posix() for file in _files_to_read(tmp_path, "plugins/p")}

    assert read == _PARTS


@pytest.mark.parametrize("ignored", [False, True], ids=["no-git", "ignored-folder"])
def test_without_a_checkout_the_plugin_is_read_but_no_bytecode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ignored: bool
) -> None:
    """The same in a folder another repository ignores, where git lists no file."""
    if ignored:
        subprocess.run(["git", "init", "-q", tmp_path], check=True, env=GIT_ENV)
        (tmp_path / ".gitignore").write_text("export/\n", "utf-8")
    else:
        # Git looks for no repository above this folder, wherever the suite keeps
        # its temporary files.
        monkeypatch.setitem(GIT_ENV, "GIT_CEILING_DIRECTORIES", str(tmp_path))
    root = tmp_path / "export"
    cached = "plugins/p/hooks/__pycache__/hook.cpython-310.pyc"
    _lay_out(root, *_PARTS, cached, "plugins/p/hooks/legacy.pyc")

    read = {file.as_posix() for file in _files_to_read(root, "plugins/p")}

    assert read == {"plugins/p/hooks/hook.py", "plugins/p/scripts/launcher.sh"}
