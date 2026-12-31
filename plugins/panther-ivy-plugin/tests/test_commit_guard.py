"""The commit guard is the engine's, and its settings name every rule test here.

``.githooks/commit_guard.py`` and the two git hooks beside it are the same files, byte
for byte, in ivy-lsp, whose suite tests what they do. What is this repository's own is
``commit_guard.json``. A rule test reads every Python file of a source or test folder, or
every text of a skill or of the plugin, and holds each to one rule, so any commit can
break it; the guard runs these at each commit, by name. A file counts as one when it
searches a folder for ``*.py`` files or a folder tree for ``*.md`` files, uses the shared
lister of source files, or holds a hand-kept list to its source ("parity" in its name).
The search knows the usual ways to write the first two, not every one.
"""

from __future__ import annotations

import ast
import json
import subprocess
import tomllib

import pytest

from tests._parity import PLUGIN_ROOT, assert_members, require_engine

pytestmark = pytest.mark.unit

_ROOT = PLUGIN_ROOT.parents[1]
_GUARD = _ROOT / ".githooks"
_SETTINGS = json.loads((_GUARD / "commit_guard.json").read_text(encoding="utf-8"))
_LISTER = "tests._listed_files"
_LISTER_READS = {"python_files", "listed_by_git", "walked"}


def _is_a_rule_test(name: str, source: str) -> bool:
    if "parity" in name:
        return True
    nodes = list(ast.walk(ast.parse(source)))
    texts = [node.value for node in nodes if isinstance(node, ast.Constant)]
    if "*.py" in texts or "**/*.py" in texts:
        return True
    for node in nodes:
        if isinstance(node, ast.ImportFrom) and node.module == _LISTER:
            if _LISTER_READS & {alias.name for alias in node.names}:
                return True
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            pattern = getattr(node.args[0], "value", "") if node.args else ""
            if node.func.attr in ("glob", "rglob") and str(pattern).endswith(".py"):
                return True
            if node.func.attr == "rglob" and pattern == "*.md":
                return True
            if node.func.attr == "rglob" and pattern == "*" and {".py", ".md"} & set(texts):
                return True
    return False


@pytest.mark.parametrize(
    ("name", "source", "expected"),
    [
        ("test_a.py", "for path in HOOKS.rglob('*.py'): pass", True),
        ("test_a.py", f"from {_LISTER} import GIT_ENV, python_files", True),
        ("test_a_parity.py", "", True),
        ("test_a.py", "SHIPPED = {HOOKS: '*.py'}", True),
        ("test_a.py", "for pattern in ('*.md', '**/*.py'): pass", True),
        ("test_a.py", "[p for p in SKILLS.rglob('*') if p.suffix == '.py']", True),
        ("test_a.py", "[p for p in SKILLS.rglob('*') if p.suffix == '.md']", True),
        ("test_a.py", "for path in PLUGIN_ROOT.rglob('*.md'): pass", True),
        ("test_a.py", "for path in COMMANDS.glob('*.md'): pass", False),
        ("test_a.py", "[p for p in SKILLS.rglob('*') if p.suffix == '.yaml']", False),
        ("test_a.py", f"from {_LISTER} import GIT_ENV", False),
        ("test_a.py", "for path in folder.rglob('*.yaml'): pass", False),
    ],
)
def test_a_rule_test_is_known_by_what_it_reads(name, source, expected):
    assert _is_a_rule_test(name, source) is expected


def test_every_rule_test_is_run_at_each_commit():
    """A new file with a rule test must be listed, and so must one that is renamed.

    The search cannot see a new rule test in a file of which only single tests are
    listed, nor one that finds its files in yet another way, such as through a script or
    ``git ls-files``: add those by hand.
    """
    found = {
        f"tests/{path.name}"
        for path in (PLUGIN_ROOT / "tests").glob("test_*.py")
        if _is_a_rule_test(path.name, path.read_text(encoding="utf-8"))
    }
    assert_members(
        "the rule tests found",
        "tests/",
        found,
        {entry.partition("::")[0] for entry in _SETTINGS["rule_tests"]},
        source="the files under rule_tests",
        relation="subset",
        edit=".githooks/commit_guard.json at the repository's root",
    )


def test_every_listed_rule_test_is_there():
    for entry in _SETTINGS["rule_tests"]:
        name, _, member = entry.partition("::")
        body = ast.parse((PLUGIN_ROOT / name).read_text(encoding="utf-8")).body
        held = {getattr(node, "name", None) for node in body}
        assert not member or member in held, f"{entry} is in no file"


def test_the_guards_tests_find_the_uv_cache_that_a_run_names():
    """Tests start hooks through uv, whose own cache folder a sandbox may close."""
    assert "UV_CACHE_DIR" in _SETTINGS["pass"]


@pytest.mark.parametrize(
    "name", ["commit_guard.py", "pre-commit", "reference-transaction"]
)
def test_the_scripts_are_the_engines(name):
    here, there = _GUARD / name, require_engine(f".githooks/{name}")
    assert here.read_bytes() == there.read_bytes(), (
        f".githooks/{name} differs from the engine's, whose tests are the only ones "
        f"it has: change it there, then copy it here ({there})"
    )
    assert here.stat().st_mode & 0o111, f".githooks/{name} is not executable"


@pytest.mark.parametrize(
    ("programs", "missing"),
    [
        ({"timeout": ""}, []),
        ({"gtimeout": ""}, []),
        ({}, ["timeout"]),
    ],
)
def test_the_needs_of_the_tests_are_looked_for_on_the_search_path(
    tmp_path, programs, missing
):
    for name, text in programs.items():
        (tmp_path / name).write_text(f"#!/bin/sh\n{text}\n")
        (tmp_path / name).chmod(0o755)
    lacking = [
        need["otherwise"]
        for need in _SETTINGS["needs"]
        if subprocess.run(
            ["/bin/sh", "-c", need["try"]],
            env={"PATH": str(tmp_path)},
            capture_output=True,
        ).returncode
    ]
    assert len(lacking) == len(missing)
    assert all(name in said for name, said in zip(missing, lacking))


def test_the_environment_is_pinned_and_built_from_the_same_group():
    """A build command that installs another group could never meet the pins."""
    project = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    [environment] = _SETTINGS["environments"].values()
    [pinned] = environment["pins"]
    group = pinned.partition(":")[2]
    assert all("==" in pin for pin in project["dependency-groups"][group])
    folder, install = environment["folder"], environment["install"]
    # "uv venv" could empty a folder that is there, so the line tests for it.
    assert environment["create"].startswith(f"test ! -e {folder} && uv venv ")
    assert environment["create"].endswith(f" {folder}")
    assert f"--python {folder}/bin/python --group {group}" in install
    ignored = (_ROOT / ".gitignore").read_text(encoding="utf-8").split()
    assert folder in ignored
