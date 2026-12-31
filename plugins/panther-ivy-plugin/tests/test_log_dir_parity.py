"""The two session-directory resolvers agree, and so do the two enabled defaults.

The launcher delegates its session directory to the plugin's
``lib.hook_utils.resolve_log_dir`` because the engine is not importable from
the launcher's Python; the engine resolves its own files through
``resolve_session_log_dir``. No third copy of the precedence is allowed, so
this pins the two existing ones equal on the two levels where they must agree
(an explicit ``IVY_OBSERVABILITY_DIR``; the workspace root), and records the
one level where they differ: with neither set, the engine says ``/tmp`` and the
plugin says the process's tempdir. The folder there has one name on both sides,
which carries the user's id: the temp folder can be shared, and one user cannot
write in the folder another made there. A launcher started outside any workspace
takes the plugin's answer and hands the engine that root as
``IVY_OBSERVABILITY_DIR``, so a server it starts meets the engine's own last
resort on no path.

Where ``.observability`` or a folder in it is a link that the repository holds and that leads out of
the workspace, neither side uses it. The hooks, the launcher's stand-in and the status line are asked
the same cases as the engine, and a launcher hands the engine the folder that the hooks take. One case
is left out, in which the shell differs: a link of the repository's that leads to nothing inside the
workspace.

``IVY_OBSERVABILITY_ENABLED`` defaults ON on both surfaces. The engine's
default is read from its source by path, as the registry parity tests do
(ADR-0002: hooks never import the engine, and neither do their tests) -- with
``ast``, because the regex it replaced pinned a ``_bool_env(`` call the engine
had dropped and failed at the engine's committed HEAD.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from tests import _parity
from tests._launchers import env_value, ivy_server_launch, serena_launch
from tests._listed_files import GIT_ENV
from tests._module_table import drop_modules
from tests._shared_helpers import commit, git

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.hook_utils import resolve_log_dir  # noqa: E402

ENGINE_SESSION = "ivy_lsp/infra/observability/session.py"
ENGINE_CONFIG = "ivy_lsp/infra/config.py"
HOOK_SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"

_SID = "parity-session"


@pytest.fixture
def engine_resolver():
    engine_session = _parity.require_engine(ENGINE_SESSION)
    spec = importlib.util.spec_from_file_location("engine_session_under_test", engine_session)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # The module defines dataclasses, which look their module up in sys.modules.
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
        yield module.resolve_session_log_dir
    finally:
        drop_modules(spec.name)


def test_an_explicit_observability_dir_resolves_the_same(monkeypatch, tmp_path, engine_resolver):
    monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "obs"))
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path / "ws"))

    assert resolve_log_dir(_SID) == str(engine_resolver(_SID))
    assert resolve_log_dir(_SID) == str(tmp_path / "obs" / "sessions" / _SID)


def test_the_workspace_root_level_resolves_the_same(monkeypatch, tmp_path, engine_resolver):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    monkeypatch.delenv("IVY_OBSERVABILITY_DIR", raising=False)
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(workspace))

    assert resolve_log_dir(_SID) == str(engine_resolver(_SID))
    assert resolve_log_dir(_SID) == str(workspace / ".observability" / "sessions" / _SID)


def test_the_last_resort_differs_between_the_engine_and_the_plugin(monkeypatch, engine_resolver):
    monkeypatch.delenv("IVY_OBSERVABILITY_DIR", raising=False)
    monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
    # The suite points the engine's runtime directory under tmp_path; this level
    # reads the engine's default.
    monkeypatch.delenv("IVY_LSP_RUNTIME_DIR", raising=False)
    monkeypatch.chdir(tempfile.gettempdir())

    engine = str(engine_resolver(_SID))
    name = f"ivy-observability-{os.getuid()}"
    assert engine == f"/tmp/{name}/sessions/{_SID}"
    # The plugin's third level is the process's tempdir, which the sandbox
    # reaps between sessions. A launcher that reaches this
    # level hands the engine the plugin's root, so the two never meet in a
    # server it starts.
    assert resolve_log_dir(_SID).endswith(f"/{name}/sessions/{_SID}")


#: Each case, and where the session's files go: the workspace, the temporary folder, the folder in
#: Claude Code's own, or the one that ``IVY_OBSERVABILITY_DIR`` names.
_LINK_CASES = {
    "folder": "workspace",
    "own-link": "workspace",
    "own-link-without-a-repository": "workspace",
    "own-link-in-a-linked-workspace": "workspace",
    "tracked-link-inside": "workspace",
    "tracked-link-out": "temporary",
    "tracked-link-out-of-a-linked-workspace": "temporary",
    "tracked-link-out-to-nothing": "temporary",
    "tracked-link-of-the-sessions": "temporary",
    "tracked-link-of-the-session": "temporary",
    "tracked-link-in-another-letter-case": "temporary",
    "tracked-link-below-a-name-with-a-line-break": "temporary",
    "tracked-link-of-the-place-an-own-link-leads-to": "temporary",
    "tracked-link-inside-the-place-an-own-link-leads-to": "workspace",
    "tracked-link-out-and-another-repository-in-the-environment": "temporary",
    "git-gives-no-answer": "temporary",
    "planted-name": "private",
    "planted-name-but-no-link-out": "workspace",
    "named": "named",
}


def _track(repository: Path) -> None:
    git(repository, "init", "-q")
    (repository / "file").write_text("")
    commit(repository, "all")


def _laid_out(base: Path, case: str) -> tuple[Path, dict[str, str]]:
    """The workspace of *case*, and the environment that every side is asked in."""
    workspace, elsewhere, temp = base / "ws", base / "elsewhere", base / "tmp"
    if "line-break" in case:
        workspace = base / "a\nb" / "ws"
    for folder in (workspace, elsewhere / "sessions", elsewhere / "inner" / _SID, temp):
        folder.mkdir(parents=True)
    env = {
        "IVY_WORKSPACE_ROOT": str(workspace),
        "TMPDIR": str(temp),
        "IVY_LSP_RUNTIME_DIR": str(temp),
        "CLAUDE_CONFIG_DIR": str(base / "claude"),
    }
    link = workspace / ".observability"
    if case.startswith("planted"):
        (temp / f"ivy-observability-{os.getuid()}").symlink_to(elsewhere)
    if case in ("folder", "planted-name-but-no-link-out"):
        (link / "sessions").mkdir(parents=True)
    elif case == "tracked-link-inside":
        (workspace / "kept" / "sessions").mkdir(parents=True)
        (workspace / "kept" / "sessions" / "file").write_text("")
        link.symlink_to("kept")
    elif case == "tracked-link-out-to-nothing":
        link.symlink_to(base / "nothing")
    elif case.startswith("tracked-link-of-the-session"):
        place = link / "sessions" / ("" if case.endswith("sessions") else _SID)
        place.parent.mkdir(parents=True)
        place.symlink_to(elsewhere)
    elif case == "tracked-link-in-another-letter-case":
        (workspace / ".Observability").symlink_to(elsewhere)
        if not link.is_symlink():
            pytest.skip("this file system tells the two names apart")
    elif "the-place-an-own-link-leads-to" in case:
        (elsewhere / "sessions").rmdir()
        inside = case.startswith("tracked-link-inside")
        (elsewhere / "sessions").symlink_to(elsewhere / "inner" if inside else temp)
        (elsewhere / "inner" / "file").write_text("")
        _track(elsewhere)
    elif not case.startswith("own-link"):
        link.symlink_to(elsewhere)
    if case != "own-link-without-a-repository":
        _track(workspace.parent if "line-break" in case else workspace)
    if case.startswith("own-link") or "an-own-link" in case:
        link.symlink_to(elsewhere)
    if case == "git-gives-no-answer":
        (workspace / ".git" / "HEAD").write_text("nonsense")
    if "a-linked-workspace" in case:
        (base / "by-link").symlink_to(workspace)
        env["IVY_WORKSPACE_ROOT"] = str(base / "by-link")
    if case.endswith("another-repository-in-the-environment"):
        (base / "another").mkdir()
        _track(base / "another")
        env |= {"GIT_DIR": str(base / "another" / ".git"), "GIT_WORK_TREE": str(base / "another")}
    if case == "named":
        env["IVY_OBSERVABILITY_DIR"] = str(base / "obs")
    return workspace, env


def _place(base: Path, env: dict[str, str], where: str) -> str:
    below = {
        "workspace": Path(env["IVY_WORKSPACE_ROOT"], ".observability"),
        "temporary": base / "tmp" / f"ivy-observability-{os.getuid()}",
        "private": base / "claude" / "panther-ivy-plugin" / "observability",
        "named": base / "obs",
    }[where]
    return str(below / "sessions" / _SID)


def _in_a_shell(script: str, library: str, env: dict[str, str], cwd: Path) -> str:
    done = subprocess.run(
        ["bash", "-c", f'source "$1"; {script}', "bash", str(PLUGIN_ROOT / "scripts" / library), _SID],
        capture_output=True,
        text=True,
        timeout=30,
        cwd=cwd,
        env={**GIT_ENV, **env},
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


def _hooks(env: dict[str, str], cwd: Path) -> str:
    return resolve_log_dir(_SID)


def _status_line(env: dict[str, str], cwd: Path) -> str:
    script = 'statusline_session_folder "$PWD" "$2" && printf %s "$STATUSLINE_SESSION_FOLDER"'
    return _in_a_shell(script, "statusline/workspace.sh", env, cwd)


def _stand_in(env: dict[str, str], cwd: Path) -> str:
    script = (
        'run_python_call() { return 1; }; resolve_session_log_dir "$2" panther || true; '
        'printf %s "$RESOLVED_SESSION_LOG_DIR"'
    )
    return _in_a_shell(script, "workspace-common.sh", env, cwd)


@pytest.fixture
def laid_out(tmp_path, monkeypatch, request):
    """``(base, workspace, environment)`` of the case the test is given."""
    base = tmp_path.resolve() / "base"
    base.mkdir()
    workspace, env = _laid_out(base, request.param)
    monkeypatch.delenv("IVY_OBSERVABILITY_DIR", raising=False)
    monkeypatch.setattr(tempfile, "tempdir", env["TMPDIR"])
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(workspace)
    return base, workspace, env


#: The stand-in never read ``IVY_OBSERVABILITY_DIR``, so it has no case for it.
_ASKED = [
    pytest.param(case, where, side, id=f"{case}-{side.__name__}")
    for case, where in _LINK_CASES.items()
    for side in (_hooks, _status_line, _stand_in)
    if (case, side) != ("named", _stand_in)
]


@pytest.mark.parametrize(("laid_out", "where", "side"), _ASKED, indirect=["laid_out"])
def test_a_link_that_the_repository_holds_leads_no_folder_out(laid_out, where, side):
    base, workspace, env = laid_out
    assert side(env, workspace) == _place(base, env, where)


@pytest.mark.parametrize(
    ("laid_out", "where"), _LINK_CASES.items(), ids=_LINK_CASES, indirect=["laid_out"]
)
def test_the_engine_names_the_same_folder(laid_out, where, engine_resolver):
    base, _workspace, env = laid_out
    assert str(engine_resolver(_SID)) == resolve_log_dir(_SID) == _place(base, env, where)


def test_git_is_asked_once_and_only_when_a_link_leads_out(tmp_path, monkeypatch):
    from lib import brought_links

    asked = []
    real = brought_links._git
    monkeypatch.setattr(brought_links, "_git", lambda *args: asked.append(args) or real(*args))
    monkeypatch.delenv("IVY_OBSERVABILITY_DIR", raising=False)
    for case, calls in (("folder", 0), ("tracked-link-inside", 0), ("own-link", 2)):
        base = tmp_path / case
        base.mkdir()
        _workspace, env = _laid_out(base, case)
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", env["IVY_WORKSPACE_ROOT"])
        asked.clear()
        for _ in range(3):
            assert resolve_log_dir(_SID) == _place(base, env, "workspace")
        assert len(asked) == calls, case


@pytest.mark.parametrize("laid_out", ["tracked-link-out"], indirect=True)
def test_the_stand_in_is_worked_out_only_when_python_does_not_answer(laid_out):
    _base, workspace, env = laid_out
    script = (
        "repository_leads_out() { echo asked; return 1; }; "
        'resolve_session_log_dir "$2" panther; run_python_call() { PYTHON_CALL_OUTPUT="$SAID"; return "$ENDED"; }; '
        'for ENDED in 0 1; do echo "ended $ENDED"; SAID=""; resolve_session_log_dir "$2" panther || true; done'
    )
    assert _in_a_shell(script, "workspace-common.sh", env, workspace).split("\n") == [
        "ended 0", "asked", "ended 1", "asked", ""
    ]


@pytest.mark.parametrize("laid_out", ["own-link"], indirect=True)
def test_a_launcher_waits_longer_for_git_than_a_hook(laid_out, tmp_path, monkeypatch):
    """Its answer holds for the server's whole life; a hook is ended after five seconds."""
    base, workspace, env = laid_out
    slow = tmp_path / "slow" / "git"
    slow.parent.mkdir()
    real = shutil.which("git")
    slow.write_text(f'#!/bin/sh\ncase "$*" in *--show-toplevel*) sleep 2 ;; esac\nexec "{real}" "$@"\n')
    slow.chmod(0o755)
    monkeypatch.setenv("PATH", f"{slow.parent}:{os.environ['PATH']}")
    script = 'resolve_session_log_dir "$2" panther; printf %s "$RESOLVED_SESSION_LOG_DIR"'
    env = {**env, "PATH": os.environ["PATH"], "HOME": os.environ["HOME"]}

    assert _in_a_shell(script, "workspace-common.sh", env, workspace) == _place(base, env, "workspace")
    assert _hooks(env, workspace) == _place(base, env, "temporary")


@pytest.mark.parametrize("laid_out", ["tracked-link-out"], indirect=True)
@pytest.mark.parametrize("named", ["missing", "file", "read-only", "no-way-in"])
def test_the_shell_passes_over_a_temporary_folder_that_is_none(laid_out, tmp_path, named, monkeypatch):
    """As Python does: no file can be made in what ``TMPDIR`` names, and ``TEMP`` is a folder."""
    if os.geteuid() == 0 and named in ("read-only", "no-way-in"):
        pytest.skip("root writes to every folder")
    base, workspace, env = laid_out
    (tmp_path / "file").write_text("")
    (tmp_path / "read-only").mkdir(mode=0o555)
    (tmp_path / "no-way-in").mkdir(mode=0o666)
    env = {**env, "TMPDIR": str(tmp_path / named), "TEMP": env["TMPDIR"]}
    for name in ("TMPDIR", "TEMP"):
        monkeypatch.setenv(name, env[name])
    monkeypatch.setattr(tempfile, "tempdir", None)

    folder = _place(base, env, "temporary")
    assert [side(env, workspace) for side in (_hooks, _status_line, _stand_in)] == [folder] * 3


@pytest.mark.parametrize("laid_out", ["tracked-link-out"], indirect=True)
def test_the_shell_makes_a_relative_temporary_folder_absolute(laid_out, monkeypatch):
    """As Python does: what is started from another folder has to find the same one."""
    base, workspace, env = laid_out
    monkeypatch.setenv("TMPDIR", "../tmp")
    monkeypatch.setattr(tempfile, "tempdir", None)

    found = [side({**env, "TMPDIR": "../tmp"}, workspace) for side in (_hooks, _status_line, _stand_in)]

    assert all(map(os.path.isabs, found)), found
    assert {os.path.normpath(folder) for folder in found} == {_place(base, env, "temporary")}


@pytest.mark.parametrize("laid_out", ["git-gives-no-answer"], indirect=True)
def test_a_link_of_which_git_gave_no_answer_is_named_with_gits_words(laid_out):
    from lib.brought_links import brought_link_out

    _base, workspace, _env = laid_out

    link, reason = brought_link_out(str(workspace), ".observability/sessions")

    assert link == str(workspace / ".observability")
    # The end of git's line depends on whether the folder is on a mount of its own.
    assert reason.startswith(
        "a link, and git did not say whether the repository holds it (git rev-parse: fatal: not a git repository ("
    )
    assert "\n" not in reason


@pytest.mark.parametrize("launch", ["ivy-server", "serena"])
@pytest.mark.parametrize("python", ["answers", "fails"])
@pytest.mark.parametrize("laid_out", ["tracked-link-out"], indirect=True)
def test_a_launcher_hands_the_engine_the_folder_of_the_hooks(laid_out, tmp_path, launch, python):
    """The engine's own last resort is below another folder than the hooks' on some systems."""
    base, workspace, env = laid_out
    # Not the hooks' temporary folder, so an engine that worked it out itself would differ.
    extra = {**env, "IVY_LSP_RUNTIME_DIR": str(tmp_path / "run"), "IVY_SESSION_ID": _SID, "IVY_OBSERVABILITY_DIR": ""}
    if python == "fails":
        extra["CLAUDE_PLUGIN_ROOT"] = str(tmp_path / "no-plugin")
    if launch == "serena":
        environment, log = serena_launch(tmp_path, extra, workspace=workspace)
    else:
        environment, log = ivy_server_launch(tmp_path, "mcp", extra, workspace=workspace)

    folder = _place(base, env, "temporary")
    assert env_value(environment, "IVY_OBSERVABILITY_DIR") == str(Path(folder).parents[1])
    assert log.count(
        "A link that the repository holds, or of which git gave no answer, leads .observability out of the workspace"
    ) == 1
    assert list(Path(folder).glob("*.log"))
    assert sorted(path.name for path in (base / "elsewhere").iterdir()) == ["inner", "sessions"]
    assert list((base / "elsewhere" / "sessions").iterdir()) == []


@pytest.mark.parametrize("laid_out", ["tracked-link-out"], indirect=True)
def test_the_session_start_keeps_the_folders_where_the_records_are(laid_out, run_hook):
    """Its index, its sweep and the status line's file: none goes through the link."""
    base, workspace, env = laid_out
    (workspace / "protocol-testing").mkdir()

    run_hook(HOOK_SCRIPTS / "workspace" / "detect.py", {"session_id": _SID}, env=env, cwd=workspace)

    folder = Path(_place(base, env, "temporary"))
    assert [link.resolve() for link in (folder.parent / "by-start").iterdir()] == [folder]
    assert (folder / "statusline-session.json").is_file()
    assert list((base / "elsewhere" / "sessions").iterdir()) == []


@pytest.fixture
def index_elsewhere(tmp_path):
    """``(sessions, elsewhere)``: the index ``by-start`` is a link to a folder of the user's."""
    sessions, elsewhere = tmp_path / "ws" / ".observability" / "sessions", tmp_path / "elsewhere"
    for folder in (sessions, elsewhere):
        folder.mkdir(parents=True)
    (elsewhere / "to-an-unplugged-drive").symlink_to(tmp_path / "nothing")
    (sessions / "by-start").symlink_to(elsewhere)
    return sessions, elsewhere


def test_the_session_start_writes_and_removes_nothing_in_an_index_that_is_a_link(index_elsewhere, run_hook):
    sessions, elsewhere = index_elsewhere
    root = sessions.parents[1]
    (root / "protocol-testing").mkdir()

    run_hook(
        HOOK_SCRIPTS / "workspace" / "detect.py",
        {"session_id": _SID},
        env={"IVY_WORKSPACE_ROOT": str(root), "IVY_OBSERVABILITY_DIR": ""},
        cwd=root,
    )

    assert (sessions / _SID).is_dir()
    assert [path.name for path in elsewhere.iterdir()] == ["to-an-unplugged-drive"]


def _sweep(sessions: Path):
    """The sweep of a session whose folders exceed the cap: the old folder ``old`` must go."""
    old = sessions / "old"
    old.mkdir()
    (old / "events.jsonl").write_text("x" * 100)
    for path in (old / "events.jsonl", old):
        os.utime(path, (1, 1))
    return _hook("workspace/detect.py")._sweep_session_folders(sessions, bare="me", own={"me"}, cap_bytes=1)


def test_the_sweep_unlinks_nothing_in_an_index_that_is_a_link(index_elsewhere):
    sessions, elsewhere = index_elsewhere
    _sweep(sessions)
    assert [path.name for path in elsewhere.iterdir()] == ["to-an-unplugged-drive"]


def test_the_sweep_reads_no_index_that_is_a_link(index_elsewhere):
    """What it lists may be removed, so a list from elsewhere decides nothing."""
    sessions, elsewhere = index_elsewhere
    (elsewhere / "2026-01-01T0000-old").symlink_to("../old")
    assert _sweep(sessions).removed == ()
    assert (sessions / "old").is_dir()


@pytest.mark.parametrize("name", ["removals.jsonl", "removals.jsonl.lock"])
def test_the_removal_record_is_not_written_through_a_link(tmp_path, name):
    """Neither the record nor the lock beside it, which was made and closed where it led."""
    sessions, precious = tmp_path / "sessions", tmp_path / "precious"
    (sessions / "by-start").mkdir(parents=True)
    (sessions / "by-start" / "2026-01-01T0000-old").symlink_to("../old")
    (sessions / "removals.jsonl").write_text("")
    (sessions / name).unlink(missing_ok=True)
    (sessions / name).symlink_to(precious)
    precious.write_text("mine\n")
    precious.chmod(0o644)

    swept = _sweep(sessions)

    assert [folder for folder, _size in swept.removed] == ["old"]
    assert precious.read_text() == "mine\n"
    assert precious.stat().st_mode & 0o777 == 0o644
    assert len(swept.unrecorded) == (name == "removals.jsonl")


def _hook(name: str):
    """A hook script as a module."""
    path = HOOK_SCRIPTS / name
    spec = importlib.util.spec_from_file_location(path.stem.replace("-", "_") + "_links", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("laid_out", ["tracked-link-out"], indirect=True)
def test_the_stale_process_hook_reads_no_pid_file_through_the_link(laid_out, monkeypatch):
    base, workspace, env = laid_out
    folder = Path(_place(base, env, "temporary"))
    for pid, place in (("11", folder), ("22", base / "elsewhere" / "sessions" / _SID)):
        place.mkdir(parents=True, exist_ok=True)
        (place / f"mcp-{'a' * 12}-{_SID}-{pid}.pid").write_text(pid)
    # The hook also reads the folder where its own records go, so that one is elsewhere.
    monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(base / "obs"))

    assert _hook("cleanup/stale-pids.py")._current_tracked_pids(str(workspace)) == {"11"}


@pytest.mark.parametrize("laid_out", ["tracked-link-out"], indirect=True)
def test_the_sweep_of_the_status_line_asks_for_no_folder_through_the_link(laid_out, tmp_path):
    """Its folder in the cache goes with the Session folder, which is looked up by the same rule."""
    base, workspace, env = laid_out
    cache = tmp_path / "cache"
    old = time.time() - 2 * 86400
    for name, place in (("kept", Path(_place(base, env, "temporary")).parent),
                        ("gone", base / "elsewhere" / "sessions")):
        (place / name).mkdir(parents=True)
        kept = cache / "workspace" / "sessions" / name
        kept.mkdir(parents=True)
        (kept / "session.json").write_text(json.dumps({"version": 1, "root": str(workspace)}))
        os.utime(kept / "session.json", (old, old))
        os.utime(kept, (old, old))

    removed = _hook("workspace/detect.py")._sweep_statusline_dirs(
        cache, bare="me", own=set(), here=set(), removed_here=set()
    )

    assert removed == ["gone"]


def _plugin_observability_reads() -> list[tuple[str, list[object]]]:
    """Every ``plugin_flag("observability_enabled", ...)`` call under hooks/scripts."""
    found = []
    for path in sorted(HOOK_SCRIPTS.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
                continue
            if node.func.id != "plugin_flag" or not node.args:
                continue
            args = [arg.value if isinstance(arg, ast.Constant) else None for arg in node.args]
            if args[0] == "observability_enabled":
                found.append((str(path.relative_to(HOOK_SCRIPTS)), args))
    return found


def _engine_key_row(name: str) -> dict[str, object]:
    """The engine's ``_Key(<name>, ...)`` row, positional and keyword fields alike."""
    fields = ("name", "kind", "env", "default")
    engine_config = _parity.require_engine(ENGINE_CONFIG)
    for node in ast.walk(ast.parse(engine_config.read_text())):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
            continue
        if node.func.id != "_Key" or not node.args:
            continue
        first = node.args[0]
        # Other rows carry names (``_TOOL_TIMEOUT_SCALE_ENV``), so match first.
        if not (isinstance(first, ast.Constant) and first.value == name):
            continue
        row: dict[str, object] = {
            field: ast.literal_eval(arg) for field, arg in zip(fields, node.args)
        }
        for keyword in node.keywords:
            row[str(keyword.arg)] = ast.literal_eval(keyword.value)
        return row
    raise AssertionError(f"no _Key({name!r}, ...) row in {engine_config}")


def test_observability_is_enabled_by_default_on_both_surfaces():
    reads = _plugin_observability_reads()
    assert reads, "no hook reads the observability_enabled option any more"
    for where, args in reads:
        assert args == ["observability_enabled", "IVY_OBSERVABILITY_ENABLED", True], where
    row = _engine_key_row("observability_enabled")
    assert row["kind"] == "bool"
    assert row["env"] == "IVY_OBSERVABILITY_ENABLED"
    assert row["default"] is True
    assert row["option_env"] == "CLAUDE_PLUGIN_OPTION_OBSERVABILITY_ENABLED"
