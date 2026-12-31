"""A hook that reads a repository leaves its index alone.

``git status`` writes what it learned about unchanged files into the index and takes
``.git/index.lock`` for it, which refuses a ``git add`` of the user at that moment. Every ``git``
of a hook is started by ``lib.git_env``, whose environment says no. ``git diff`` takes the lock
whatever that variable says, so no hook runs one.

The repository's own configuration can name a file system monitor, a command that ``git status``
starts. And a clone can bring a folder that git takes for a bare repository, whose configuration can
name any command. So every such call has ``lib.git_env.NO_COMMANDS`` and asks for such a folder
first, and the launchers' calls do the same.
"""

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests._listed_files import GIT_ENV, python_files
from tests._shared_helpers import bring_as_bare_folder, commit, git

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch) -> Path:
    """A committed Ivy workspace in which one file is newer than the index says, and the same."""
    model = tmp_path / "protocol-testing" / "bgp" / "a.ivy"
    model.parent.mkdir(parents=True)
    model.write_text("#lang ivy1.7\n")
    (tmp_path / ".claude-plugin").mkdir()
    (tmp_path / ".claude-plugin" / "plugin.json").write_text('{"version": "1"}')
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", "-A")
    commit(tmp_path, "first")
    os.utime(model, (1, 1))
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
    return tmp_path


def _identity(root: Path) -> object:
    from lib.ai_stamp import plugin_identity

    identity = plugin_identity(root)
    return identity.dirty, identity.gaps


def _source_stamp(root: Path) -> object:
    from lib.workflow_state.record_writer import Deadline, source_stamp

    subject = {"kind": "file_symbol", "value": "a", "file": "protocol-testing/bgp/a.ivy"}
    stamp, gap = source_stamp(subject, Deadline(5.0))
    return stamp["dirty"], gap


def _changed_files(root: Path) -> object:
    from render.summary.helpers import find_modified_ivy_files

    return find_modified_ivy_files({})


#: What each reader says of a repository in which nothing changed.
_NOTHING_CHANGED = {_identity: (False, ()), _source_stamp: (False, None), _changed_files: []}


@pytest.mark.parametrize("reader", _NOTHING_CHANGED)
def test_a_reader_leaves_the_index_as_it_was(workspace, reader):
    index = workspace / ".git" / "index"
    before = index.read_bytes()

    assert reader(workspace) == _NOTHING_CHANGED[reader]

    assert index.read_bytes() == before
    # A plain status does write it, so the comparison above can fail.
    git(workspace, "status", "--porcelain")
    assert index.read_bytes() != before


def _the_live_engines_state(root: Path) -> object:
    script = 'source "$1"; IVY_LSP_SRC="$2"; _export_live_engine_state; echo "$IVY_ENGINE_UNCOMMITTED"'
    library = str(PLUGIN_ROOT / "scripts" / "workspace-common.sh")
    done = subprocess.run(
        ["bash", "-c", script, "bash", library, str(root)],
        capture_output=True, text=True, timeout=30, env=dict(os.environ),
    )
    return done.stdout


def _snapshot_script():
    import importlib.util

    path = PLUGIN_ROOT / "scripts" / "session-snapshot.py"
    spec = importlib.util.spec_from_file_location("snapshot_reads", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _the_snapshots_count(root: Path) -> object:
    return _snapshot_script()._git(root, "status", "--porcelain").stdout


_NOTHING_CHANGED_ANYWHERE = {**_NOTHING_CHANGED, _the_live_engines_state: "0\n", _the_snapshots_count: ""}


@pytest.mark.parametrize("reader", _NOTHING_CHANGED_ANYWHERE)
def test_a_reader_starts_no_file_system_monitor(workspace, tmp_path_factory, reader):
    """The command that a repository's own configuration names for ``core.fsmonitor``."""
    folder = tmp_path_factory.mktemp("monitor")
    monitor = folder / "monitor"
    monitor.write_text(f'#!/bin/sh\necho ran >> "{folder}/ran"\n')
    monitor.chmod(0o755)
    git(workspace, "config", "core.fsmonitor", str(monitor))

    assert reader(workspace) == _NOTHING_CHANGED_ANYWHERE[reader]

    assert not (folder / "ran").exists()
    # A plain status does start it, so the assertion above can fail.
    git(workspace, "status", "--porcelain")
    assert (folder / "ran").exists()


@pytest.mark.parametrize("git_is", ["new", "old"])
@pytest.mark.parametrize("reader", _NOTHING_CHANGED_ANYWHERE)
def test_a_reader_asks_no_bare_repository_that_came_along(
    workspace, tmp_path_factory, monkeypatch, reader, git_is
):
    """It would run the filter that the folder's configuration names.

    A git before 2.38 does not know the option that forbids it: the one here leaves it out.
    """
    folder = tmp_path_factory.mktemp("bare")
    bring_as_bare_folder(workspace, folder / "ran")
    if git_is == "old":
        old = folder / "git"
        old.write_text(
            '#!/bin/bash\nwords=()\nfor word in "$@"; do\n'
            '  [ "$word" = safe.bareRepository=explicit ] && word=x.y=z\n  words+=("$word")\ndone\n'
            f'exec {shutil.which("git")} "${{words[@]}}"\n'
        )
        old.chmod(0o755)
        monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    bare = f"{workspace.resolve()} is a bare repository, which is not used"

    answer = reader(workspace)

    assert not (folder / "ran").exists()
    assert answer == {
        _identity: (None, (f"the plugin's commit not read (git rev-parse: {bare})",)),
        _source_stamp: (
            None, f"source stamp not computed for {workspace}/protocol-testing/bgp/a.ivy: git rev-parse: {bare}"
        ),
        _changed_files: [],
        _the_live_engines_state: "unknown\n",
        _the_snapshots_count: "",
    }[reader]
    # A plain status does run it, so the assertion above can fail.
    git(workspace, "status", "--porcelain")
    assert (folder / "ran").exists()


@pytest.mark.parametrize(
    ("held", "bare"),
    [
        (("HEAD", "objects", "refs"), True),
        (("HEAD", "commondir"), True),
        (("HEAD", "objects"), False),
        (("objects", "refs", "commondir"), False),
        ((".git", "HEAD", "objects", "refs"), False),
    ],
    ids=str,
)
def test_python_the_snapshot_and_the_shell_see_the_same_bare_folder(tmp_path, held, bare):
    """``commondir`` is what a linked working tree's own folder has in place of the other two."""
    from lib.git_env import _bare_repository_around

    folder = tmp_path.resolve() / "bare"
    (folder / "a" / "b").mkdir(parents=True)
    for name in held:
        (folder / name).symlink_to("nothing")  # git reads a link too
    (folder / "a" / ".git").mkdir()  # what lies below is another repository's
    library = str(PLUGIN_ROOT / "scripts" / "statusline" / "session-folder.sh")

    def _shell(place: Path) -> bool:
        script = 'source "$1"; if _in_a_bare_repository "$2"; then echo yes; else echo no; fi'
        done = subprocess.run(
            ["bash", "-c", script, "bash", library, str(place)],
            capture_output=True, text=True, timeout=30, env=dict(os.environ),
        )
        return {"yes\n": True, "no\n": False}[done.stdout]

    (folder / "c").mkdir()
    for place, expected in ((folder, bare), (folder / "c", bare), (folder / "a" / "b", False)):
        found = str(folder) if expected else None
        assert _bare_repository_around(str(place)) == found
        assert _snapshot_script()._bare_repository_around(place) == found
        assert _shell(place) is expected


def test_a_name_that_is_not_utf8_stops_no_reader(workspace):
    """Git prints such a name as it is where the user turned quoting off."""
    git(workspace, "config", "core.quotePath", "false")
    blob = git(workspace, "hash-object", "-w", "protocol-testing/bgp/a.ivy")
    subprocess.run(
        ["git", "update-index", "-z", "--index-info"],
        cwd=workspace,
        input=f"100644 {blob}\t".encode() + b"caf\xe9.ivy\0",
        check=True,
        env=GIT_ENV,
    )
    from lib.ai_stamp import plugin_identity

    assert plugin_identity(workspace).dirty is True
    _changed_files(workspace)


def test_the_listing_names_what_changed_against_the_last_commit(workspace):
    """Changed, staged, renamed and deleted files, and one with a space in its name."""
    from render.summary.helpers import find_modified_ivy_files

    folder = workspace / "protocol-testing" / "bgp"
    (folder / ".panther-ivy").mkdir()
    for name in ("b.ivy", "c.ivy", "d.ivy", "e f.ivy"):
        (folder / name).write_text(f"#lang ivy1.7\n# {name}\n" * 5)
    commit(workspace, "more")
    (folder / "b.ivy").write_text("#lang ivy1.7\n# changed\n")
    git(workspace, "mv", "protocol-testing/bgp/c.ivy", "protocol-testing/bgp/g.ivy")
    (folder / "d.ivy").unlink()
    (folder / "e f.ivy").write_text("#lang ivy1.7\n# staged\n")
    git(workspace, "add", "protocol-testing/bgp/e f.ivy")

    found = find_modified_ivy_files({})

    assert [Path(path).name for path in found] == ["b.ivy", "d.ivy", "e f.ivy", "g.ivy"]


def test_the_environment_says_no_lock_and_names_no_repository(monkeypatch):
    """The user's configuration stays: a container names ``safe.directory`` in it."""
    from lib.git_env import reading_git_env

    kept = {
        "GIT_CEILING_DIRECTORIES": "/above",
        "GIT_DISCOVERY_ACROSS_FILESYSTEM": "1",
        "GIT_CONFIG_PARAMETERS": "'safe.directory'='*'",
        "GIT_CONFIG_GLOBAL": "/mine",
        "GIT_CONFIG_SYSTEM": "/system",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "safe.directory",
        "GIT_CONFIG_VALUE_0": "*",
    }
    elsewhere = ("DIR", "WORK_TREE", "INDEX_FILE", "COMMON_DIR", "OBJECT_DIRECTORY", "NAMESPACE")
    for name in [name for name in os.environ if name.startswith("GIT_")]:
        monkeypatch.delenv(name)
    for name, value in kept.items():
        monkeypatch.setenv(name, value)
    for name in elsewhere:
        monkeypatch.setenv(f"GIT_{name}", "/elsewhere")
    monkeypatch.setenv("GIT_OPTIONAL_LOCKS", "1")

    env = reading_git_env()

    assert {k: v for k, v in env.items() if k.startswith("GIT_")} == {
        "GIT_OPTIONAL_LOCKS": "0",
        **kept,
    }
    assert env["PATH"] == os.environ["PATH"]


def _git_calls_with_another_environment(source: str) -> tuple[int, list[int]]:
    """How many calls start ``git`` in *source*, and the lines of those with another ``env``.

    A call whose list has no ``*NO_COMMANDS`` behind the word ``git`` is one of those too.

    A call starts it when an argument is a list whose first word is ``git``, whatever the
    function is called, or when its command is a name and the file holds such a list.
    """
    tree = ast.parse(source)
    lists = [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.List, ast.Tuple))
        and node.elts
        and ast.unparse(node.elts[0]) == "'git'"
    ]
    known = {id(node) for node in lists}
    raised = {id(node.exc) for node in ast.walk(tree) if isinstance(node, ast.Raise)}
    quoted = {id(inner) for node in ast.walk(tree) if id(node) in raised for inner in ast.walk(node)}
    calls, without = 0, []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or id(node) in raised:
            continue
        command = next(iter(node.args), None) or next(
            (keyword.value for keyword in node.keywords if keyword.arg == "args"), None
        )
        starts = re.fullmatch(r"subprocess\.\w+", ast.unparse(node.func))
        if id(command) in known or (lists and starts and not isinstance(command, ast.List)):
            calls += 1
            env = next((ast.unparse(k.value) for k in node.keywords if k.arg == "env"), None)
            words = [ast.unparse(word) for found in lists for word in found.elts[1:2] if id(found) not in quoted]
            if env != "reading_git_env()" or set(words) != {"*NO_COMMANDS"}:
                without.append(node.lineno)
    return calls, without


@pytest.mark.parametrize("function", ["run", "check_output", "check_call", "call", "Popen"])
@pytest.mark.parametrize(
    "call",
    [
        "subprocess.{}(['git', 'status'])",
        "subprocess.{}(args=['git', 'status'], env=None)",
        "{}(['git', 'status'])",
        "command = ['git', 'status']; subprocess.{}(command)",
    ],
)
def test_the_scan_sees_every_way_to_start_git(function, call):
    assert _git_calls_with_another_environment(call.format(function)) == (1, [1])


def test_the_scan_sees_a_call_that_may_start_a_command():
    call = "subprocess.run(['git', {}'status'], env=reading_git_env())"
    assert _git_calls_with_another_environment(call.format("")) == (1, [1])
    assert _git_calls_with_another_environment(call.format("*NO_COMMANDS, ")) == (1, [])


def test_every_git_call_of_a_hook_gets_that_environment():
    """A call added later is read here: it belongs to ``lib.git_env``, which asks for a bare folder."""
    calls, without, diffs = {}, [], []
    for name in python_files(PLUGIN_ROOT, ("hooks/scripts",)):
        source = (PLUGIN_ROOT / name).read_text(encoding="utf-8")
        found, lines = _git_calls_with_another_environment(source)
        if found:
            calls[str(name)] = found
        without += [f"{name}:{line}" for line in lines]
        diffs += [
            f"{name}:{node.lineno}"
            for node in ast.walk(ast.parse(source))
            if isinstance(node, (ast.List, ast.Tuple))
            and [ast.unparse(word) for word in node.elts[:1]] == ["'git'"]
            and "'diff'" in ast.unparse(node)
        ]
    assert calls == {"hooks/scripts/lib/git_env.py": 1}
    assert (without, diffs) == ([], [])
