"""Every start of the plugin's own Python goes through ``scripts/start-python.sh``.

That script names the Python version and the packages once. These tests keep it so:
every command of ``hooks.json`` starts with it, the packages it names are the ones the
code imports, every registered hook loads when it is started through it, and no shipped
file starts another ``python3``.

``tests/test_start_python.py`` holds how the script itself behaves.
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tests._hook_run import START_ENVIRONMENT, START_PYTHON
from tests._listed_files import listed_by_git, python_files, walked
from tests._parity import PLUGIN_ROOT
from tests._shared_helpers import iter_hook_entries, load_hooks_json

pytestmark = pytest.mark.unit

#: A command of ``hooks.json``: the script that starts Python, then the hook, each in
#: double quotes, because a plugin root may hold a space, and the hook's own arguments.
_HOOK_COMMAND = re.compile(
    r'bash -p "\$\{CLAUDE_PLUGIN_ROOT\}/scripts/start-python\.sh" '
    r"(?P<answers>--answer-(?:session-start|prompt) )?"
    r'"\$\{CLAUDE_PLUGIN_ROOT\}/(?P<script>hooks/scripts/[\w./-]+\.py)"'
    r"(?: --[a-z]+ [\w,-]+)*"
)

#: What a package is called where it is installed from, when its module has another name.
_PACKAGE_OF_MODULE = {"yaml": "pyyaml"}

#: What a session or a user reads or starts. Left out are the tests and the evaluation
#: programs, which run in environments of their own, and the changelog, which keeps what
#: was true of a release.
_SHIPPED = (
    ".claude",
    ".lsp.json",
    ".mcp.json",
    "README.md",
    "agents",
    "commands",
    "docs",
    "hooks",
    "output-styles",
    "scripts",
    "skills",
    "styles",
)
#: The wire probe is the maintainers' own program and starts no part of the plugin.
_MAINTAINERS_OWN = Path("scripts/probe")
_START_PYTHON_PATH = START_PYTHON.relative_to(PLUGIN_ROOT)

#: ``python3``, or a name with a version such as ``python3.11``, with something to run
#: after it: an option, a quoted or variable path, a script. Or the quoted name with a
#: comma after it, the first word of a list that Python code starts. A shebang line has
#: nothing after it, and a sentence has a word.
_BARE_START = re.compile(
    r"""\bpython(?:3(?:\.\d+)?)?"""
    r"""(?:\}?["']?[ \t]+(?:-[A-Za-z]\b|-[ \t]|["'$]|[\w./<>-]+\.py\b)|["'][ \t]*,)"""
)


def _hook_commands() -> list[tuple[str, str]]:
    """Every ``(event, command)`` of ``hooks.json``."""
    config = load_hooks_json()
    return [
        (event, command)
        for event in config["hooks"]
        for _matcher, command in iter_hook_entries(config, event)
    ]


def test_every_hook_command_starts_through_the_plugins_python_script() -> None:
    commands = _hook_commands()
    assert commands
    others = [command for _event, command in commands if not _HOOK_COMMAND.fullmatch(command)]
    assert not others, (
        'start each of these with bash -p "${CLAUDE_PLUGIN_ROOT}/scripts/start-python.sh" and put the '
        "hook's path in double quotes: " + "\n".join(others)
    )


def test_one_hook_command_of_a_session_start_and_one_of_a_prompt_answer() -> None:
    """More would tell the user the same thing several times, fewer would tell nobody.

    Each has ten seconds, because uv may take four for the Python and four for the cause.
    """
    answering = [
        (event, match["answers"], match["script"], hook["timeout"])
        for event, groups in load_hooks_json()["hooks"].items()
        for group in groups
        for hook in group["hooks"]
        if (match := _HOOK_COMMAND.fullmatch(hook["command"])) and match["answers"]
    ]
    start = "hooks/scripts/session/start/check-hook-paths.py"
    assert answering == [
        ("SessionStart", "--answer-session-start ", start, 10),
        ("UserPromptSubmit", "--answer-prompt ", "hooks/scripts/prompt/orchestrator-entry.py", 10),
    ]


def _imported_packages() -> set[str]:
    """The packages that the hooks and the plugin's scripts import, at any depth."""
    files = [
        path
        for path in python_files(PLUGIN_ROOT, ("hooks/scripts", "scripts"))
        if not path.is_relative_to(_MAINTAINERS_OWN)
    ]
    own = {path.stem for path in files} | {part for path in files for part in path.parts[:-1]}
    modules: set[str] = set()
    for path in files:
        for node in ast.walk(ast.parse((PLUGIN_ROOT / path).read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                modules.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                modules.add(node.module.split(".")[0])
    foreign = modules - own - set(sys.stdlib_module_names)
    return {_PACKAGE_OF_MODULE.get(module, module) for module in foreign}


def test_the_script_names_exactly_the_packages_the_hooks_import() -> None:
    source = START_PYTHON.read_text(encoding="utf-8")
    named = re.findall(r'^[A-Z]+_PACKAGE="([a-z0-9-]+)', source, re.MULTILINE)
    assert sorted(named) == sorted(_imported_packages())


def test_every_registered_hook_loads_when_started_through_the_script() -> None:
    """Under the Python the script names, with its packages and no others.

    The check is the one a session start runs over the tree. It needs both packages:
    it reports a hook that does not import, and it reports ``pyflakes`` when that is
    missing.
    """
    program = (
        "import json, sys; sys.path.insert(0, sys.argv[1] + '/hooks/scripts'); "
        "from lib.hook_utils.tree_check import check_tree; "
        "report = check_tree(sys.argv[1]); "
        "print(json.dumps([sys.version_info[:2], report.scripts_checked, "
        "[str(finding) for finding in report.findings]]))"
    )
    done = subprocess.run(
        [str(START_PYTHON), "-c", program, str(PLUGIN_ROOT)],
        capture_output=True,
        text=True,
        timeout=60,
        env=START_ENVIRONMENT,
    )
    assert done.returncode == 0, done.stderr
    version, checked, findings = json.loads(done.stdout)
    registered = {
        match["script"]
        for _event, command in _hook_commands()
        if (match := _HOOK_COMMAND.fullmatch(command))
    }
    assert version == [3, 11]
    assert findings == []
    assert checked == len(registered) > 0


@pytest.mark.parametrize(
    "line",
    [
        "python3 -c 'import os'",
        'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/owed-gates.py"',
        "python3 scripts/render-hooks-index.py",
        '"${TOOL:-python3}" -c "x"',
        'result=$(python3 "$exporter" --kind engine)',
        "python3 - <<'PY'",
        'python3.11 -c "x"',
        'subprocess.run(["python3", path])',
    ],
)
def test_the_scan_sees_a_bare_start(line: str) -> None:
    assert _BARE_START.search(line)


def _lines_that_match(pattern: re.Pattern[str]) -> list[str]:
    """Each line of a shipped file that *pattern* finds, with its place."""
    listed = listed_by_git(PLUGIN_ROOT, _SHIPPED) or walked(PLUGIN_ROOT, _SHIPPED)
    found = []
    read = 0
    for path in sorted(listed):
        file = PLUGIN_ROOT / path
        if path.is_relative_to(_MAINTAINERS_OWN) or path == _START_PYTHON_PATH:
            continue
        if not file.is_file():
            continue
        try:
            text = file.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        read += 1
        found += [
            f"{path}:{number}: {line.strip()[:120]}"
            for number, line in enumerate(text.splitlines(), 1)
            if pattern.search(line)
        ]
    assert read > 100
    return found


def test_no_program_text_takes_a_module_from_the_start_folder() -> None:
    """With ``-c`` alone, a ``json.py`` in the folder a session starts in would be run."""
    alone = re.compile(r"""start-python\.sh["']?[ \t]+-c\b""")
    assert alone.search('"${CLAUDE_PLUGIN_ROOT}/scripts/start-python.sh" -c "import json"')
    found = _lines_that_match(alone)
    assert not found, "write -P before -c in these:\n" + "\n".join(found)


def test_no_shipped_file_starts_another_python() -> None:
    found = _lines_that_match(_BARE_START)
    assert not found, "start these through scripts/start-python.sh:\n" + "\n".join(found)
