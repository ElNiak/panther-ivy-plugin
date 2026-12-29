"""No hook of the plugin puts text of its own in place of a tool's result.

A ``PostToolUse`` hook may answer with ``updatedToolOutput``, or with the older
``updatedMCPToolOutput``, and Claude Code then shows the model that text instead
of the tool's. The plugin's hooks write beside a result, never over it. The engine
opens its tools' results with their outcome, so no hook has to put one in front.
The few answers that carry none are written down in the engine's own tests.

What is read: every file under ``hooks/`` and ``scripts/``, the two folders whose
code runs in a session. Tests and documents are not read, so they may name the
fields.

Limits. A field name put together at run time is not seen, and neither is a hook
that belongs to another plugin.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests._listed_files import listed_by_git, walked

pytestmark = pytest.mark.unit

_PLUGIN_ROOT = Path(__file__).resolve().parent.parent
_FOLDERS = ("hooks", "scripts")
_REPLACES = re.compile(r"updated(?:MCP)?ToolOutput")


def _replacing_lines(root: Path) -> tuple[set[str], list[str]]:
    """Find the lines that name a field which replaces a tool's result.

    Args:
        root: The plugin root, which holds the folders.

    Returns:
        The folders a file was read from, and each line found as
        ``<file>:<line number>: <field>``.
    """
    read: set[str] = set()
    found: list[str] = []
    for file in sorted(listed_by_git(root, _FOLDERS) or walked(root, _FOLDERS)):
        # Bytecode repeats the names of the source it was made from.
        if file.suffix == ".pyc" or not (root / file).is_file():
            continue
        read.add(file.parts[0])
        text = (root / file).read_text(encoding="utf-8", errors="replace")
        for number, line in enumerate(text.splitlines(), start=1):
            for field in _REPLACES.findall(line):
                found.append(f"{file.as_posix()}:{number}: {field}")
    return read, found


def test_no_hook_replaces_a_tool_result() -> None:
    read, found = _replacing_lines(_PLUGIN_ROOT)

    assert read == set(_FOLDERS), f"files were read under {sorted(read)} only"
    assert not found, (
        "these lines name a field that replaces a tool's result. Hooks on one "
        "event run side by side, and of two that replace a result the last to "
        "finish wins, whatever their order in hooks.json. A result that lost a "
        "part this way can lead the model to proceed on a false assumption. Say "
        "it beside the result instead, with emit_hook_output(additional_context="
        "...):\n  " + "\n  ".join(found)
    )


@pytest.mark.parametrize("field", ["updatedToolOutput", "updatedMCPToolOutput"])
@pytest.mark.parametrize(
    ("file", "line"),
    [
        (
            "hooks/scripts/render/new-hook.py",
            "print(json.dumps({{'hookSpecificOutput': {{'{field}': text}}}}))",
        ),
        ("hooks/scripts/lib/hook_utils/io.py", '    specific["{field}"] = text'),
        ("scripts/note.sh", """echo '{{"hookSpecificOutput":{{"{field}":"x"}}}}'"""),
    ],
    ids=["a-hook", "the-emit-layer", "a-shell-script"],
)
def test_a_planted_replacement_is_found(
    tmp_path: Path, file: str, line: str, field: str
) -> None:
    planted = tmp_path / file
    planted.parent.mkdir(parents=True)
    planted.write_text(f"# first line\n{line.format(field=field)}\n", "utf-8")

    _read, found = _replacing_lines(tmp_path)

    assert found == [f"{file}:2: {field}"]
