"""What another user of the machine can put into ``/tmp`` neither runs nor is believed.

The runtime folder is ``/tmp`` by default, and the plugin keeps three files with fixed names there:
the session id file, the Language Server's pointer and the server's port file. Any user can put a
file or a link under such a name first. The launchers also walk up from the folder a session starts
in, and pass through ``/tmp`` when it lies below. And a value read from a file, or a folder's name,
was once written into the text of a Python program, which ran it.

A test cannot give a file to another user, so the reader is given another id where the owner
decides: ``os.geteuid`` in Python, a stand-in ``id`` in the shell. Where one name alone is another
user's or root's, ``os.lstat`` and a stand-in ``find`` say so.
"""

from __future__ import annotations

import dataclasses
import os
import re
import shlex
import signal
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from tests._hook_run import START_ENVIRONMENT
from tests._launchers import (
    START_IVY_SERVER,
    START_SERENA,
    env_value,
    ivy_server_launch,
    stand_in,
    tools_without_checksums,
    uv_naming,
)

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
LIBRARY = PLUGIN_ROOT / "scripts" / "workspace-common.sh"
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

SID = "00893aaf-19fa-41d2-8238-13269b9b3ca0"
PANTHER_IVY = Path("panther/plugins/services/testers/panther_ivy")
NOT_USED = "Not used, because other users may write there or put it there: "
WAY_OUT = (
    ". If nobody else can really write there, set IVY_WORKSPACE_ROOT to the folder that "
    "holds protocol-testing/ or .ivyworkspace\n"
)
ROOT, OTHER = 0, os.getuid() + 1


def _no_way_out(folder: Path) -> str:
    """The end of the line when *folder*, the checkout or one above it, is not the user's."""
    return (
        f". {folder} stands in a folder that is open to all, and it, or what it leads to, is not "
        "yours, so naming the workspace in IVY_WORKSPACE_ROOT does not help. Use a checkout that is not below it\n"
    )


@pytest.fixture(autouse=True)
def nothing_open_above(monkeypatch, tmp_path):
    """Pytest's own folder can stand in ``/tmp``; only what a test makes in it counts as open."""
    from lib import workspace_root

    real = workspace_root._open_to_others
    monkeypatch.setattr(
        workspace_root, "_open_to_others", lambda folder: folder not in tmp_path.parents and real(folder)
    )


@pytest.fixture
def another_user(monkeypatch):
    """Make every file of the test another user's: the reader runs under another id."""
    monkeypatch.setattr(os, "geteuid", lambda: os.getuid() + 1)


@pytest.fixture
def not_as_root():
    """Skip a test whose user makes the folders that root is not to own."""
    if os.getuid() == 0:
        pytest.skip("a real folder that root owns counts for every user")


def _path(tmp_path: Path, stranger: bool) -> str:
    """A ``PATH`` with the plugin's Python; for a *stranger*, ``id`` names another user."""
    folders = [str(uv_naming(tmp_path / "uv")), "/usr/bin", "/bin"]
    if stranger:
        program = tmp_path / "stranger" / "id"
        program.parent.mkdir(exist_ok=True)
        program.write_text(f"#!/bin/sh\necho {os.getuid() + 1}\n")
        program.chmod(0o755)
        # As the fixture nothing_open_above: `find` finds each folder above the test's own closed.
        above = "|".join(shlex.quote(str(folder)) for folder in Path(os.path.realpath(tmp_path)).parents)
        (program.parent / "find").write_text(
            f'#!/bin/sh\ncase "$2 $3 $4 $5" in *" -prune ! -perm") case "$2" in {above}) echo closed; exit 0 ;; '
            'esac ;; esac\nexec /usr/bin/find "$@"\n'
        )
        (program.parent / "find").chmod(0o755)
        folders.insert(0, str(program.parent))
    return ":".join(folders)


def _owned_by(folder: Path, owners: dict[Path, int]) -> None:
    """Write a ``find`` that gives each path of *owners* to the user whose id stands beside it."""
    folder.mkdir(exist_ok=True)
    answers = ""
    for path, uid in owners.items():
        if uid == os.getuid():
            continue  # it belongs to this user as it is
        name, parent = shlex.quote(str(path)), shlex.quote(str(path.parent))
        of_root = f"echo {name}; " if uid == ROOT and path.is_dir() and not path.is_symlink() else ""
        answers += f'*{name}" -prune -type d -user 0") {of_root}exit 0 ;; *{name}" -prune -user "*) exit 0 ;;\n'
        if not of_root:
            answers += f'*{parent}" -mindepth 1 -maxdepth 1 ! -user "*) echo {name}; exit 0 ;;\n'
    (folder / "find").write_text(f'#!/bin/sh\ncase "$*" in\n{answers}esac\nexec /usr/bin/find "$@"\n')
    (folder / "find").chmod(0o755)


@pytest.fixture
def owned_by(monkeypatch):
    """The same for Python: each path belongs to the user whose id stands beside it."""
    lstat = os.lstat

    def _give(owners: dict[Path, int]) -> None:
        def _of_them(path, **options):
            found = lstat(path, **options)
            uid = owners.get(Path(os.fsdecode(path)), found.st_uid)
            return os.stat_result([*found[:4], uid, *found[5:]])

        monkeypatch.setattr(os, "lstat", _of_them)

    return _give


def _in_the_library(
    tmp_path: Path,
    script: str,
    *,
    start: Path,
    stranger: bool = False,
    owners: dict[Path, int] | None = None,
    **env: str,
) -> str:
    """Run *script* in a shell that has read the launchers' library, and return its output."""
    path = _path(tmp_path, stranger)
    if owners:
        _owned_by(tmp_path / "owners", owners)
        path = f"{tmp_path / 'owners'}:{path}"
    done = subprocess.run(
        ["bash", "-c", f'set -- {shlex.quote(str(LIBRARY))}; source "$1"; {script}'],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=start,
        env={
            "PATH": path,
            "HOME": str(tmp_path),
            "TMPDIR": str(tmp_path),
            "CLAUDE_CONFIG_DIR": START_ENVIRONMENT["CLAUDE_CONFIG_DIR"],
            "IVY_LSP_RUNTIME_DIR": str(tmp_path / "run"),
            **env,
        },
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


class TestNothingFromOutsideIsProgramText:
    """The launchers hand Python a fixed program and pass every value beside it."""

    def test_a_session_id_with_code_in_it_is_a_folder_name(self, tmp_path):
        planted = "x'+str(open('ran','w'))+'"
        script = f"resolve_session_log_dir {shlex.quote(planted)}; echo \"$RESOLVED_SESSION_LOG_DIR\""

        out = _in_the_library(
            tmp_path, script, start=tmp_path, IVY_OBSERVABILITY_DIR=str(tmp_path / "obs")
        )

        assert out.splitlines()[-1] == str(tmp_path / "obs" / "sessions" / planted)
        assert not (tmp_path / "ran").exists()

    def test_a_start_folder_with_code_in_its_name_is_only_a_folder(self, tmp_path):
        start = tmp_path / "a'+str(open('ran','w'))+'"
        start.mkdir()

        out = _in_the_library(tmp_path, 'detect_ivy_workspace; echo "$DETECTED_ROOT"', start=start)

        assert out.splitlines()[-1] == os.path.realpath(start)
        assert not (start / "ran").exists()

    def test_a_module_in_the_start_folder_is_not_imported(self, tmp_path):
        start = tmp_path / "start"
        start.mkdir()
        (start / "json.py").write_text("open('ran', 'w')\n")

        _in_the_library(tmp_path, "detect_ivy_workspace; resolve_session_id || true", start=start)

        assert not (start / "ran").exists()

    def test_a_workspace_path_the_shell_would_expand_runs_nothing(self, tmp_path, monkeypatch):
        detect = _detect()
        env_file = tmp_path / "env"
        monkeypatch.setenv("CLAUDE_ENV_FILE", str(env_file))
        root = str(tmp_path / 'a$(touch ran)`touch ran`"$HOME\\b')

        detect._append_env_file({"IVY_WORKSPACE_ROOT": root})

        shown = subprocess.run(
            ["bash", "-c", '. "$1"; printf %s "$IVY_WORKSPACE_ROOT"', "bash", str(env_file)],
            capture_output=True, text=True, timeout=20, cwd=tmp_path, env=dict(os.environ),
        )
        assert (shown.stdout, shown.stderr) == (root, "")
        assert not (tmp_path / "ran").exists()
        assert detect._earlier_workspace_roots(str(env_file)) == ([root], None)


def _detect():
    """``workspace/detect.py`` as a module."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("detect_shared", SCRIPTS / "workspace" / "detect.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("handed", ["nothing", "worked-out", "named"])
def test_the_session_start_says_who_chose_the_root(run_hook, tmp_path, handed):
    """What it writes goes to every shell command, and to a session that one of them starts."""
    root = tmp_path / "ws"
    (root / "protocol-testing").mkdir(parents=True)
    env = {
        "CLAUDE_ENV_FILE": str(tmp_path / "env"),
        "IVY_OBSERVABILITY_DIR": str(tmp_path / "obs"),
        "IVY_WORKSPACE_ROOT": "" if handed == "nothing" else str(root),
        "IVY_WORKSPACE_ROOT_DETECTED": str(root) if handed == "worked-out" else "",
    }

    run_hook(SCRIPTS / "workspace" / "detect.py", {"session_id": SID}, env=env, cwd=root)

    written = (tmp_path / "env").read_text()
    detected = "" if handed == "named" else root
    assert f'IVY_WORKSPACE_ROOT="{root}"\nexport IVY_WORKSPACE_ROOT_DETECTED="{detected}"\n' in written


@pytest.mark.parametrize("before", [None, "", "named"], ids=["unset", "empty", "named"])
def test_a_worked_out_root_reaches_no_child_without_its_mark(run_hook, tmp_path, before):
    """The file is read as Claude Code reads it: a name that was exported before stays exported."""
    root = tmp_path / "ws"
    (root / "protocol-testing").mkdir(parents=True)
    named = str(root) if before == "named" else ""
    env = {"CLAUDE_ENV_FILE": str(tmp_path / "env"), "IVY_WORKSPACE_ROOT": named}
    run_hook(SCRIPTS / "workspace" / "detect.py", {"session_id": SID}, env=env, cwd=root)

    child = subprocess.run(
        ["bash", "-c", '. "$1"; test "$IVY_WORKSPACE_ROOT" = "$2" && exec env', "bash", env["CLAUDE_ENV_FILE"], str(root)],
        capture_output=True, text=True, timeout=20, check=True,
        env={"PATH": "/usr/bin:/bin"} | ({} if before is None else {"IVY_WORKSPACE_ROOT": named}),
    ).stdout

    from lib.workspace_root import root_named_by_user

    handed = dict(line.split("=", 1) for line in child.splitlines() if line.startswith("IVY_"))
    assert handed.get("IVY_WORKSPACE_ROOT") == (None if before is None else str(root))
    assert root_named_by_user(handed) == named


class TestTheSessionIdFile:
    def _file(self, folder: Path) -> Path:
        from lib.hook_utils.session import workspace_hash

        return folder / f"ivy-session-{workspace_hash('/ws')}.id"

    def _read(self, folder: Path) -> str | None:
        from lib.hook_utils.session import read_workspace_session_file

        return read_workspace_session_file("/ws", str(folder))

    @pytest.mark.parametrize("sid", [SID, "sess-42", "2026-01-01T0000-old", "a.b_c"])
    def test_the_users_own_file_is_read(self, tmp_path, sid):
        self._file(tmp_path).write_text(f"{sid}\n")
        assert self._read(tmp_path) == sid

    @pytest.mark.parametrize("text", ["x'+y+'", "../../elsewhere", "..", "a/b", "$(id)", "a b", "a\nb"])
    def test_what_is_no_plain_name_is_no_id(self, tmp_path, text):
        self._file(tmp_path).write_text(text)
        assert self._read(tmp_path) is None

    def test_another_users_file_is_not_read(self, tmp_path, another_user):
        self._file(tmp_path).write_text(f"{SID}\n")
        assert self._read(tmp_path) is None

    def test_a_file_with_a_second_name_is_not_read(self, tmp_path):
        """Another user can put an old file of this user back under a second name."""
        self._file(tmp_path).write_text(f"{SID}\n")
        (tmp_path / "second").hardlink_to(self._file(tmp_path))
        assert self._read(tmp_path) is None
        (tmp_path / "second").unlink()
        assert self._read(tmp_path) == SID

    def test_a_link_is_not_followed(self, tmp_path):
        (tmp_path / "elsewhere").write_text(f"{SID}\n")
        self._file(tmp_path).symlink_to(tmp_path / "elsewhere")
        assert self._read(tmp_path) is None

    def test_a_pipe_holds_no_reader_up(self, tmp_path):
        def held_up(_signal, _frame):
            pytest.fail("the reader waits for the pipe's writer")

        os.mkfifo(self._file(tmp_path))
        earlier = signal.signal(signal.SIGALRM, held_up)
        signal.alarm(5)
        try:
            assert self._read(tmp_path) is None
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, earlier)

    def test_a_link_in_its_place_is_replaced_and_its_target_stays(self, tmp_path, monkeypatch):
        detect = _detect()
        monkeypatch.setenv("IVY_LSP_RUNTIME_DIR", str(tmp_path))
        monkeypatch.setattr(detect, "launcher_workspace_root", lambda environ=None: Path("/ws"))
        target = tmp_path / "precious"
        target.write_text("mine\n")
        self._file(tmp_path).symlink_to(target)

        detect._write_session_id_file("/ws", SID)

        assert target.read_text() == "mine\n"
        assert not self._file(tmp_path).is_symlink()
        assert self._read(tmp_path) == SID
        assert stat.S_IMODE(self._file(tmp_path).stat().st_mode) == 0o600
        assert len(list(tmp_path.iterdir())) == 2


class TestThePointerAndThePort:
    def test_another_users_pointer_says_nothing(self, tmp_path, monkeypatch):
        from lib.server_evidence import read_lsp_pointer

        pointer = tmp_path / "ivy-lsp-0-1.pointer"
        pointer.write_text("procStart=start\nlog=/a/log\n")
        assert read_lsp_pointer(pointer) is not None
        monkeypatch.setattr(os, "geteuid", lambda: os.getuid() + 1)
        assert read_lsp_pointer(pointer) is None

    def test_another_users_port_file_is_no_evidence(self, tmp_path, monkeypatch):
        import socket

        from lib import server_evidence

        monkeypatch.setenv("IVY_LSP_RUNTIME_DIR", str(tmp_path))
        monkeypatch.setattr(server_evidence, "session_workspace_hash", lambda _sid: "0123456789ab")
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
            server.listen()
            (tmp_path / "ivy-mcp-0123456789ab.port").write_text(str(server.getsockname()[1]))
            assert server_evidence.sidecar_port(SID).state == "reachable"
            monkeypatch.setattr(os, "geteuid", lambda: os.getuid() + 1)
            assert server_evidence.sidecar_port(SID).state == "none"

    def test_the_pointer_is_not_written_through_a_link(self, tmp_path):
        """The partial file's name held only the launcher's pid, which can be foreseen."""
        run = tmp_path / "run"
        run.mkdir()
        target = tmp_path / "precious"
        target.write_text("mine\n")
        script = (
            f'ln -s {shlex.quote(str(target))} "$IVY_LSP_RUNTIME_DIR/ivy-lsp-0-1.pointer.$$.partial"; '
            'write_lsp_pointer 0 1 start /a/log; cat "$LSP_POINTER_PATH"'
        )

        out = _in_the_library(tmp_path, script, start=tmp_path)

        assert out == "procStart=start\nlog=/a/log\n"
        assert target.read_text() == "mine\n"


#: Runs in a Python of its own: writes and reads the three files, sweeps the pointers, and prints
#: each path that was opened or listed, from Python's own audit events.
_USES_THE_RUNTIME_FOLDER = """
import importlib.util, os, sys
from pathlib import Path
scripts, sid = Path(sys.argv[1]), sys.argv[2]
sys.path.insert(0, str(scripts))
seen = []
kinds = {"open", "os.listdir", "os.scandir", "os.rename", "os.remove", "glob.glob"}
sys.addaudithook(lambda event, args: event in kinds and seen.extend(a for a in args[:2] if isinstance(a, str)))

def module(name):
    spec = importlib.util.spec_from_file_location("m", scripts / name)
    found = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(found)
    return found

from lib import server_evidence
from lib.hook_utils.session import read_workspace_session_file, resolve_session_id
from lib.workspace_root import launcher_workspace_root
root = str(launcher_workspace_root())
module("workspace/detect.py")._write_session_id_file(root, sid)
assert read_workspace_session_file(root) == sid
assert resolve_session_id({}) == sid
assert server_evidence.sidecar_port(sid).state == "closed"
assert len(server_evidence.lsp_pointers()) == 1
assert server_evidence.lsp_pointer_path("0" * 12, 1).parent == server_evidence.port_dir()
module("cleanup/stale-pids.py").main()
print("\\n".join(seen))
"""


class TestTheRuntimeFolderThatTheUserNames:
    """``IVY_LSP_RUNTIME_DIR``, the way out on a computer that others use too."""

    def test_the_three_files_are_there_and_none_is_looked_for_in_tmp(self, tmp_path):
        from lib.hook_utils.session import workspace_hash

        run, ws = tmp_path / "run", tmp_path / "ws"
        run.mkdir(mode=0o700)
        (ws / "protocol-testing").mkdir(parents=True)
        mark = workspace_hash(os.path.realpath(ws))
        (run / f"ivy-mcp-{mark}.port").write_text("1")
        _in_the_library(
            tmp_path, f"write_lsp_pointer {mark} {os.getpid()} start /a/log", start=ws
        )

        done = subprocess.run(
            [sys.executable, "-P", "-c", _USES_THE_RUNTIME_FOLDER, str(SCRIPTS), SID],
            capture_output=True,
            text=True,
            timeout=60,
            cwd=ws,
            stdin=subprocess.DEVNULL,
            env={
                "PATH": os.environ["PATH"],
                "HOME": str(tmp_path),
                "TMPDIR": str(tmp_path),
                "CLAUDE_CONFIG_DIR": str(tmp_path / "claude"),
                "IVY_OBSERVABILITY_DIR": str(tmp_path / "obs"),
                "IVY_WORKSPACE_ROOT": os.path.realpath(ws),
                "IVY_LSP_RUNTIME_DIR": str(run),
            },
        )

        assert done.returncode == 0, done.stderr
        used = {Path(path) for path in done.stdout.splitlines()}
        names = {f"ivy-session-{mark}.id", f"ivy-mcp-{mark}.port", f"ivy-lsp-{mark}-{os.getpid()}.pointer"}
        assert {run / name for name in names} <= used
        assert names <= {path.name for path in run.iterdir()} | {f"ivy-lsp-{mark}-{os.getpid()}.pointer"}
        shared = {Path("/tmp"), Path("/private/tmp")}
        assert [path for path in used if path in shared or path.parent in shared] == []


def test_no_code_names_tmp_beside_the_variable():
    """A reader added later takes the folder from ``runtime_dir``, or the shell's own form."""
    found = [
        f"{path.relative_to(PLUGIN_ROOT)}: {line.strip()}"
        for folder, pattern in ((SCRIPTS, "*.py"), (PLUGIN_ROOT / "scripts", "*.sh"))
        for path in sorted(folder.rglob(pattern))
        for line in path.read_text(encoding="utf-8").splitlines()
        if re.search(r"""["'(]/tmp\b|:-/tmp\b""", line)
        and not re.search(r"IVY_LSP_RUNTIME_DIR|TMPDIR:-/tmp|IVY_LSP_LOG_DIR:-/tmp", line)
    ]
    assert found == []


class TestTheFallbackFolder:
    """Outside any workspace a session's records go below a folder of the temp folder."""

    @pytest.fixture
    def temp(self, tmp_path, monkeypatch):
        import tempfile

        from lib.hook_utils import workspace

        monkeypatch.delenv("IVY_OBSERVABILITY_DIR", raising=False)
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
        monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
        monkeypatch.setattr(workspace, "session_root", lambda _env: (None, "cwd"))
        return tmp_path / f"ivy-observability-{os.getuid()}"

    def _folder(self) -> Path:
        from lib.hook_utils import resolve_log_dir

        return Path(resolve_log_dir(SID))

    def test_a_free_name_and_the_users_own_folder_are_taken(self, temp):
        assert self._folder() == temp / "sessions" / SID
        temp.mkdir()
        assert self._folder() == temp / "sessions" / SID

    @pytest.mark.parametrize("planted", ["link", "other"])
    def test_a_planted_folder_is_left_for_one_nobody_else_can_write(
        self, temp, tmp_path, monkeypatch, planted
    ):
        if planted == "link":
            (tmp_path / "theirs").mkdir()
            temp.symlink_to(tmp_path / "theirs")
        else:
            temp.mkdir()
            monkeypatch.setattr(os, "geteuid", lambda: os.getuid() + 1)

        private = tmp_path / "claude" / "panther-ivy-plugin" / "observability"
        assert self._folder() == private / "sessions" / SID

    def test_the_launchers_stand_in_leaves_a_planted_folder_too(self, tmp_path):
        """The bash expression that answers when the Python call fails."""
        (tmp_path / "theirs").mkdir()
        (tmp_path / f"ivy-observability-{os.getuid()}").symlink_to(tmp_path / "theirs")
        script = (
            f"run_python_call() {{ return 1; }}; resolve_session_log_dir {SID} fallback || true; "
            'echo "$RESOLVED_SESSION_LOG_DIR"'
        )

        out = _in_the_library(tmp_path, script, start=tmp_path, CLAUDE_CONFIG_DIR=str(tmp_path / "claude"))

        private = tmp_path / "claude" / "panther-ivy-plugin" / "observability"
        assert out.splitlines()[-1] == str(private / "sessions" / SID)


@dataclasses.dataclass(frozen=True)
class Case:
    """One folder tree, and whether what stands at ``below`` in it may be another user's.

    Attributes:
        label: The case's name.
        mode: The mode of the folder the walk came to.
        below: Where in it the root was found.
        planted: What the rule must answer.
        link: What ``below`` leads to, when it is a link: a folder of the user or of root.
        inner: The mode of ``below`` itself, or of the folder that holds it.
        stranger: The one who asks is not the user who made the tree.
        root: What of the folder ``IVY_WORKSPACE_ROOT`` names, ``"."`` for the folder itself.
        detected: A hook or a launcher worked that value out.
        above: The mode of the folder that the walk's folder stands in.
        by_link: That variable names the folder through a link to it.
        top: The mode of the folder one further up.
        owner: One path from that folder on, and the id of the user that it alone belongs to.
        way: Where a link to the folder ``above`` stands, when the walk came through one.
        file: ``below`` is a file.
    """

    label: str
    mode: int
    below: str
    planted: bool
    link: str = ""
    inner: tuple[str, int] | None = None
    stranger: bool = False
    root: str = ""
    detected: bool = False
    above: int = 0o755
    by_link: bool = False
    top: int = 0o755
    owner: tuple[str, int] | None = None
    way: str = ""
    file: bool = False


CASES = [
    Case("a folder like /tmp", 0o1777, "", True),
    Case("open to all, no sticky bit", 0o777, "", True),
    Case("the user's own folder", 0o755, "", False),
    Case("own name in a folder like /tmp", 0o1777, "a/b", False),
    Case("own name, no sticky bit", 0o777, "a/b", False),
    Case("another user's name in a folder like /tmp", 0o1777, "a/b", True, stranger=True),
    Case("another user's name, no sticky bit", 0o777, "a/b", True, stranger=True),
    Case("another user's name in a closed folder", 0o755, "a/b", False, stranger=True),
    Case("own link to an own folder", 0o1777, "a", False, link="mine"),
    Case("own link to root's folder", 0o1777, "a", True, link="/usr"),
    Case("own link to root's folder, in a closed folder", 0o755, "a", False, link="/usr"),
    Case("a root that is open itself", 0o755, "a/b", True, inner=("a/b", 0o1777)),
    Case("root's folder in an open one below", 0o755, "a/b", True, link="/usr", inner=("a", 0o777)),
    Case("nothing there", 0o755, "a/c", True),
    Case("named and open", 0o777, "", False, root="."),
    Case("named and open, own name", 0o777, "a/b", False, inner=("a/b", 0o777), root="."),
    Case("named and open, own link", 0o777, "a", False, link="mine", root="."),
    Case("named and open, another user's name", 0o777, "a/b", True, stranger=True, root="."),
    Case("named and open, link to root's folder", 0o777, "a", True, link="/usr", root="."),
    Case("named and open, nothing there", 0o777, "a/c", True, root="."),
    Case("worked out and open", 0o777, "", True, root=".", detected=True),
    Case("worked out and open, open own name", 0o777, "a/b", True, inner=("a/b", 0o777), root=".",
         detected=True),
    Case("another folder is named", 0o777, "", True, root="a"),
    Case("panther_ivy is named, PANTHER is open", 0o777, "a", False, inner=("a", 0o777),
         root=str(PANTHER_IVY)),
    Case("own folder in one like /tmp", 0o755, "", False, above=0o1777),
    Case("another user's closed folder in one like /tmp", 0o755, "", True, above=0o1777, stranger=True),
    Case("another user's closed folder in an open one", 0o755, "a/b", True, above=0o777, stranger=True),
    Case("an administrator's folder in a closed one", 0o755, "", False, stranger=True),
    Case("own folder further below one like /tmp", 0o755, "a/b", False, top=0o1777),
    Case("further below another user's folder in one like /tmp", 0o755, "", True, top=0o1777, stranger=True),
    Case("further below another user's folder in an open one", 0o755, "a/b", True, top=0o777, stranger=True),
    Case("named, further below another user's folder in an open one", 0o755, "", True, top=0o777,
         stranger=True, root="."),
    Case("named, another user's closed folder in an open one", 0o755, "", True, above=0o777,
         stranger=True, root="."),
    Case("named by a link, and open", 0o777, "", False, root=".", by_link=True),
    Case("named by a link, another user's name", 0o777, "a/b", True, root=".", by_link=True, stranger=True),
    Case("root's closed folder in one like /tmp", 0o755, "a/b", False, above=0o1777,
         owner=("above/folder", ROOT)),
    Case("named, root's closed folder in one like /tmp", 0o755, "a/b", False, above=0o1777,
         owner=("above/folder", ROOT), root="."),
    Case("further below root's folder in an open one", 0o755, "", False, top=0o777, owner=("above", ROOT)),
    Case("named, further below root's folder in an open one", 0o755, "", False, top=0o777,
         owner=("above", ROOT), root="."),
    Case("root's folder in an open one, below", 0o1777, "a/b", False, owner=("above/folder/a", ROOT)),
    Case("root's folder that is open itself", 0o1777, "", True, above=0o1777, owner=("above/folder", ROOT)),
    Case("root's link", 0o1777, "a", True, link="mine", owner=("above/folder/a", ROOT)),
    Case("named, root's link", 0o1777, "a", True, link="mine", owner=("above/folder/a", ROOT), root="."),
    Case("root's file", 0o1777, "a", True, file=True, owner=("above/folder/a", ROOT)),
    Case("named, root's file", 0o1777, "a", True, file=True, owner=("above/folder/a", ROOT), root="."),
    Case("own file", 0o1777, "a", False, file=True),
    Case("through another user's link", 0o755, "a/b", True, top=0o1777, owner=("way", OTHER), way="top/way"),
    Case("named, through another user's link", 0o755, "", True, top=0o1777, owner=("way", OTHER), way="top/way", root="."),
    Case("through root's link", 0o755, "a/b", True, top=0o1777, owner=("way", ROOT), way="top/way"),
    Case("through an own link", 0o755, "a/b", False, top=0o1777, owner=("way", os.getuid()), way="top/way"),
    Case("through another user's link in a closed folder", 0o755, "a/b", False, owner=("way", OTHER), way="top/way"),
    Case("through an own link, to below another user's folder", 0o755, "a/b", True, top=0o1777,
         owner=("above", OTHER), way="way"),
]


class TestAWalkThroughASharedFolder:
    """No root is a folder all users write to, and a name in one counts only as the user's own."""

    @pytest.fixture(params=[0o1777, 0o777], ids=["sticky", "no-sticky-bit"])
    def shared(self, tmp_path, request) -> Path:
        folder = tmp_path / "shared"
        (folder / "start").mkdir(parents=True)
        folder.chmod(request.param)
        return folder

    def _detected(self, tmp_path: Path, start: Path, **options) -> dict[str, str]:
        """What the launchers' library takes for a session that starts in *start*."""
        names = ("DETECTED_ROOT", "DETECTED_TYPE", "IVY_LSP_SRC", "PYTHONPATH")
        script = (
            "detect_ivy_workspace; resolve_ivy_lsp_source; prepend_panther_ivy_to_pythonpath; "
            "log_passed_over; "
            + "".join(f'printf "%s\\n" "{name}=${{{name}:-}}"; ' for name in names)
            + 'printf %s "$_LAUNCHER_HELD_LINES"'
        )
        out = _in_the_library(tmp_path, script, start=start, **options)
        found = dict(line.split("=", 1) for line in out.splitlines()[: len(names)])
        found["log"] = "\n".join(out.splitlines()[len(names) :])
        return found

    @pytest.mark.parametrize("case", CASES, ids=lambda case: case.label)
    def test_python_and_the_shell_give_one_answer(self, tmp_path, monkeypatch, owned_by, case):
        from lib.workspace_root import may_be_planted

        if os.getuid() == 0 and (case.link == "/usr" or case.stranger or case.owner):
            pytest.skip("root owns every folder this test could name")
        folder = tmp_path / "top" / "above" / "folder"
        folder.mkdir(parents=True)
        folder.parent.chmod(case.above)
        folder.parents[1].chmod(case.top)
        if case.link:
            (tmp_path / "mine").mkdir()
            (folder / case.below).parent.mkdir(exist_ok=True)
            (folder / case.below).symlink_to(tmp_path / case.link)
        elif case.file:
            (folder / case.below).write_text("")
        else:
            (folder / "a" / "b").mkdir(parents=True)
        if case.inner:
            (folder / case.inner[0]).chmod(case.inner[1])
        environ = {}
        if case.root:
            (folder / case.root).mkdir(parents=True, exist_ok=True)
            environ["IVY_WORKSPACE_ROOT"] = str(folder / case.root)
            if case.by_link:
                (tmp_path / "by-link").symlink_to(folder)
                environ["IVY_WORKSPACE_ROOT"] = str(tmp_path / "by-link")
            if case.detected:
                environ["IVY_WORKSPACE_ROOT_DETECTED"] = str(folder / case.root)
        folder.chmod(case.mode)
        owners = {tmp_path / "top" / case.owner[0]: case.owner[1]} if case.owner else {}
        if case.way:
            (tmp_path / case.way).symlink_to(folder.parent)
            folder = tmp_path / case.way / "folder"

        shell = _in_the_library(
            tmp_path,
            f"may_be_planted {shlex.quote(str(folder))} {shlex.quote(case.below)} && echo yes || echo no",
            start=tmp_path,
            stranger=case.stranger,
            owners=owners,
            **environ,
        )
        if case.stranger:
            monkeypatch.setattr(os, "geteuid", lambda: os.getuid() + 1)
        owned_by(owners)

        assert (may_be_planted(folder, Path(case.below), environ) if environ else
                may_be_planted(folder, Path(case.below))) is case.planted
        assert shell == ("yes\n" if case.planted else "no\n")

    @pytest.mark.parametrize("linked", [False, True], ids=["folder", "own-link"])
    def test_the_users_own_tree_there_is_found(self, shared, tmp_path, linked):
        from lib.workspace_root import launcher_workspace_root

        tree = (tmp_path / "elsewhere" if linked else shared) / PANTHER_IVY
        (tree / "protocol-testing").mkdir(parents=True)
        (tree / "submodules" / "ivy-lsp" / "ivy_lsp").mkdir(parents=True)
        if linked:
            (shared / "panther").symlink_to(tmp_path / "elsewhere" / "panther")

        found = self._detected(tmp_path, shared / "start")

        assert launcher_workspace_root(shared / "start", {}) == shared / PANTHER_IVY
        assert found["DETECTED_ROOT"] == str(shared / PANTHER_IVY)
        assert found["IVY_LSP_SRC"] == str(shared / PANTHER_IVY / "submodules" / "ivy-lsp")
        assert found["log"] == ""

    @pytest.mark.parametrize("named", [False, True], ids=["found", "named"])
    def test_a_checkout_in_a_folder_that_root_made_there_is_used(self, shared, tmp_path, owned_by, named):
        """An open disk such as ``/scratch``, where the administrator made the project's folder."""
        from lib.workspace_root import launcher_workspace_root

        tree = shared / "project" / "me" / PANTHER_IVY
        for folder in ("protocol-testing", "submodules/ivy-lsp/ivy_lsp", "ivy"):
            (tree / folder).mkdir(parents=True)
        owners = {shared / "project": ROOT}
        environ = {"IVY_WORKSPACE_ROOT": str(tree)} if named else {}

        found = self._detected(tmp_path, tree / "protocol-testing", owners=owners, **environ)

        assert found == {
            "DETECTED_ROOT": str(tree),
            "DETECTED_TYPE": "panther",
            "IVY_LSP_SRC": str(tree / "submodules" / "ivy-lsp"),
            "PYTHONPATH": str(tree),
            "log": "",
        }
        owned_by(owners)
        assert launcher_workspace_root(tree / "protocol-testing", environ) == tree

    #: What the launchers take for a start: the kind and the place of the root, the engine, Serena.
    TAKEN = (
        "detect_ivy_workspace; resolve_ivy_lsp_source; _LAUNCHER_HELD_LINES=''; log_passed_over\n"
        'echo "$DETECTED_TYPE|${panther_ivy_dir:-}|$IVY_LSP_SRC"\npanther_ivy_dir=""\nSERENA_SRC=""\n'
    )

    def _taken(
        self, tmp_path: Path, start: Path, python: str, owners: dict[Path, int], written: str | None = None
    ) -> tuple[list[str], str]:
        """What a start in *start*, by the path as it is *written*, takes, and what its log says.

        Serena's walk is cut out of its launcher, which starts programs before it.
        """
        launcher = (PLUGIN_ROOT / "scripts" / "start-serena.sh").read_text(encoding="utf-8")
        first = launcher.index('if [ -z "$SERENA_SRC" ]; then\n    # Walk up')
        walk = launcher[first : launcher.index("\nfi\n", first) + 4]
        found = _in_the_library(
            tmp_path,
            f'{"_PYTHON_PROGRAM=(false); " if python == "fails" else ""}{self.TAKEN}{walk}'
            'echo "$SERENA_SRC"; printf %s "$_LAUNCHER_HELD_LINES"',
            start=start,
            owners=owners,
            PWD=written or str(start),  # without it, the shell names the real folder
        )
        taken, serena, *log = found.split("\n", 2)
        return [*taken.split("|"), serena], "".join(log)

    def _checkout(self, top: Path, inside: Path = PANTHER_IVY) -> Path:
        tree = top / inside
        for folder in ("submodules/ivy-lsp/ivy_lsp", "submodules/panther-serena/src/serena"):
            (tree / folder).mkdir(parents=True)
        return tree

    @pytest.mark.parametrize("inside", [PANTHER_IVY, Path()], ids=["panther", "standalone"])
    @pytest.mark.parametrize("python", ["answers", "fails"])
    def test_a_start_through_another_users_link_takes_the_real_folder(self, shared, tmp_path, inside, python):
        """The link is followed, as in Python and the engine, so no line is owed either."""
        top = tmp_path.resolve() / "mine"
        tree = self._checkout(top, inside)
        (tree / "protocol-testing").mkdir()
        (shared / "theirs").symlink_to(top)

        taken, log = self._taken(
            tmp_path, shared / "theirs" / inside / "protocol-testing", python, {shared / "theirs": OTHER}
        )

        engine = str(tree / "submodules" / "ivy-lsp")
        if inside == PANTHER_IVY:
            assert taken == ["panther", str(tree), engine, str(tree / "submodules" / "panther-serena")]
        else:  # Python alone knows this root; Serena is taken from a PANTHER checkout only
            root = ["panther", str(tree)] if python == "answers" else ["fallback", ""]
            assert taken == [*root, engine, ""]
        assert log == ""

    @pytest.mark.parametrize("python", ["answers", "fails"])
    def test_a_start_inside_an_own_link_takes_the_checkout_above_the_link(self, tmp_path, python):
        """Above the real folder there is none."""
        tree = self._checkout(tmp_path / "mine")
        (tmp_path / "models" / "bgp").mkdir(parents=True)
        (tree / "protocol-testing").symlink_to(tmp_path / "models")

        taken, log = self._taken(tmp_path, tree / "protocol-testing" / "bgp", python, {})

        root = ["panther", str(tree)] if python == "fails" else ["fallback", ""]  # Python walks the real folder
        assert taken == [*root, *(str(tree / "submodules" / name) for name in ("ivy-lsp", "panther-serena"))]
        assert log == ""

    def test_what_lies_above_the_real_folder_comes_before_what_lies_above_the_link(self, tmp_path):
        tree = self._checkout(tmp_path / "mine")
        nearer = self._checkout(tmp_path / "models", Path(PANTHER_IVY))
        (tree / "protocol-testing").symlink_to(tmp_path / "models")

        taken, log = self._taken(tmp_path, tree / "protocol-testing", "answers", {})

        assert taken[2:] == [str(nearer / "submodules" / name) for name in ("ivy-lsp", "panther-serena")]
        assert log == ""

    @pytest.mark.parametrize("python", ["answers", "fails"])
    @pytest.mark.parametrize("written", ["mine/link/..", "mine/link/../theirs", "theirs\n"])
    def test_a_written_path_that_the_disk_reads_otherwise_leads_to_nothing(
        self, shared, tmp_path, written, python
    ):
        """As text, ``mine/link/..`` is ``mine``, and the disk opens the folder above the link's end."""
        theirs = shared / ("theirs\n" if "\n" in written else "theirs")
        self._checkout(theirs)
        (theirs / "dir").mkdir()
        if "\n" in written:
            (shared / "theirs").mkdir()  # the user's own, named as the other is without its line break
            start, path = theirs, str(theirs)
        else:
            (tmp_path / "mine").mkdir()
            (tmp_path / "mine" / "link").symlink_to(theirs / "dir" if written.endswith("..") else shared / "start")
            start, path = theirs, f"{tmp_path}/{written}"
        assert os.path.samefile(path, start)

        taken, _ = self._taken(tmp_path, start, python, {theirs: OTHER}, written=path)

        assert taken == ["fallback", "", "", ""]

    def test_above_a_written_path_with_a_step_back_nothing_is_looked_for(self, tmp_path):
        """The text leads up to ``mine``, which is not above the start."""
        self._checkout(tmp_path / "mine")
        (tmp_path / "models" / "bgp").mkdir(parents=True)
        (tmp_path / "mine" / "link").symlink_to(tmp_path / "models" / "bgp")

        taken, log = self._taken(
            tmp_path, tmp_path / "models", "answers", {}, written=f"{tmp_path}/mine/link/.."
        )

        assert (taken, log) == (["fallback", "", "", ""], "")

    def test_a_start_path_with_a_step_back_is_named_by_the_disk(self, tmp_path):
        """bash 5 answers ``pwd -P`` and ``cd .`` with ``mine``, where the launch does not run."""
        for folder in ("mine", "models/bgp"):
            (tmp_path / folder).mkdir(parents=True)
        (tmp_path / "mine" / "link").symlink_to(tmp_path / "models" / "bgp")
        real = f"{(tmp_path / 'models').resolve()}\n"

        for written in ("mine/link/..", "mine/link/../bgp/.."):
            said = _in_the_library(
                tmp_path,
                'echo "$PWD"; real_start_folder; cd .; pwd -P',
                start=tmp_path / "models",
                PWD=f"{tmp_path}/{written}",
            )
            assert said == real * 3

    @pytest.mark.parametrize("named", [False, True])
    @pytest.mark.parametrize("written", [".", "../mine", "./"])
    def test_a_relative_start_path_does_not_stop_the_launch(self, tmp_path, written, named):
        """bash 3 keeps such a path, and the walk up from ``.`` never came to ``/``."""
        tree = self._checkout(tmp_path / "mine", Path())
        (tree / "protocol-testing").mkdir()
        named_root = {"IVY_WORKSPACE_ROOT": "."} if named else {}

        found = self._detected(tmp_path, tree, PWD=written, **named_root)

        assert (tree / found["IVY_LSP_SRC"]).resolve() == (tree / "submodules" / "ivy-lsp").resolve()
        assert found["log"] == ""

    @pytest.mark.parametrize("beside", [False, True])
    def test_a_start_folder_that_ends_in_a_line_break_is_not_mistaken_for_another(self, tmp_path, beside):
        """``start`` is another folder than ``start`` with a line break, and the launch stays in its own."""
        start = tmp_path / "start\n"
        (start / "dir").mkdir(parents=True)
        (tmp_path / "mine").mkdir()
        (tmp_path / "mine" / "link").symlink_to(start / "dir")
        if beside:
            self._checkout(tmp_path / "start")

        script = 'printf "%s|" "$PWD"; pwd -P; printf "|"; real_start_folder'
        said = _in_the_library(tmp_path, script, start=start, PWD=f"{tmp_path}/mine/link/..")

        real = str(start.resolve())
        assert said == f"{real}|{real}\n|/\n"

    def test_a_colon_in_a_name_does_not_pass_for_a_folder_that_was_asked_about(self, shared, tmp_path):
        """What was asked about is kept in one text, of which the other user can name a piece."""
        mine = shared / "mine"
        mine.mkdir()
        planted = Path(f"{mine}:{shared}")  # below the other user's folder `mine:`
        self._checkout(planted, Path())
        script = (
            'if another_users_above "$MINE"; then echo refused; else echo own; fi; '
            'if another_users_above "$PLANTED_BELOW"; then echo refused; else echo own; fi'
        )

        said = _in_the_library(
            tmp_path,
            script,
            start=tmp_path,
            owners={Path(f"{mine}:"): OTHER},
            MINE=str(mine),
            PLANTED_BELOW=str(planted),
        )

        assert said == "own\nrefused\n"

    def test_a_gone_start_folder_with_a_step_back_leads_to_nothing(self, tmp_path):
        """The shell keeps a path that it cannot compare with the folder."""
        self._checkout(tmp_path / "mine")
        for folder in ("elsewhere/dir", "gone"):
            (tmp_path / folder).mkdir(parents=True)
        (tmp_path / "mine" / "link").symlink_to(tmp_path / "elsewhere" / "dir")
        script = (
            'cd "$HOME/gone"; rmdir "$HOME/gone"; PWD="$HOME/mine/link/../gone"; '
            'resolve_ivy_lsp_source; echo "[$IVY_LSP_SRC] $(real_start_folder)"'
        )

        assert _in_the_library(tmp_path, script, start=tmp_path) == "[] /\n"

    @pytest.mark.parametrize(
        "link", ["own, into theirs", "theirs, into theirs", "own, in the open folder", "none"]
    )
    def test_a_named_root_that_steps_back_behind_a_link_is_not_used(self, shared, tmp_path, link):
        """The disk, the check and Python's search path each read it their own way."""
        closed = tmp_path / "closed"  # stands in no open folder
        tree = {"own, into theirs": shared / "theirs", "theirs, into theirs": closed}.get(link, tmp_path / "mine")
        self._checkout(tree, Path())
        for folder in ("dir", "protocol-testing", "ivy"):
            (tree / folder).mkdir()
        at = {"own, into theirs": tmp_path / "at", "none": tree / "dir"}.get(link, shared / "at")
        if link != "none":
            at.symlink_to(tree / "dir")
        owners = {closed: OTHER, shared / "theirs": OTHER}
        if link.startswith("theirs"):
            owners[at] = OTHER

        found = self._detected(tmp_path, tmp_path, owners=owners, IVY_WORKSPACE_ROOT=f"{at}/..")

        if link == "none":
            assert found["IVY_LSP_SRC"] == f"{at}/../submodules/ivy-lsp"
            assert (found["PYTHONPATH"], found["log"]) == (f"{at}/..", "")
        else:
            assert (found["IVY_LSP_SRC"], found["PYTHONPATH"]) == ("", "")
            assert found["log"] == (
                f"This path is not used to find code, because .. stands directly behind a link in it: {at}/.. "
                "(programs read that as two different folders). Name the folder by its real path"
            )

    @pytest.mark.parametrize("owner", ["theirs", "own"])
    def test_a_relative_root_from_a_start_through_a_link_is_asked_on_the_disk(self, shared, tmp_path, owner):
        """``../x`` is ``mine/x`` for the text, and what stands beside the real start folder for the disk."""
        theirs = shared / "theirs"
        self._checkout(theirs / "x", Path())
        for folder in (theirs / "dir", theirs / "x" / "protocol-testing", tmp_path / "mine" / "x"):
            folder.mkdir(parents=True)
        (tmp_path / "mine" / "link").symlink_to(theirs / "dir")
        owners = {theirs: OTHER} if owner == "theirs" else {}

        found = self._detected(
            tmp_path, theirs / "dir", owners=owners, PWD=f"{tmp_path}/mine/link", IVY_WORKSPACE_ROOT="../x"
        )

        if owner == "own":
            assert (found["IVY_LSP_SRC"], found["log"]) == ("../x/submodules/ivy-lsp", "")
        else:
            real = theirs.resolve()
            assert (found["IVY_LSP_SRC"], found["PYTHONPATH"]) == ("", "")
            assert f"{found['log']}\n" == f"{NOT_USED}{real}/x{_no_way_out(real)}"

    def test_a_program_behind_a_step_back_is_refused_with_the_true_reason(self, tmp_path):
        for folder in ("engine/.venv/bin", "engine/dir"):
            (tmp_path / folder).mkdir(parents=True)
        (tmp_path / "engine" / ".venv" / "bin" / "ivy-lsp").write_text("")
        (tmp_path / "link").symlink_to(tmp_path / "engine" / "dir")
        script = (
            'if program_may_be_planted "$AT" .venv ivy-lsp; then report_not_used "$PLANTED"; fi; '
            'printf %s "$_LAUNCHER_HELD_LINES"'
        )

        said = _in_the_library(tmp_path, script, start=tmp_path, AT=f"{tmp_path}/link/..")

        assert said.startswith("This path is not used to find code, because .. stands directly behind a link in it: ")
        assert _in_the_library(tmp_path, script, start=tmp_path, AT=f"{tmp_path}/engine") == ""

    def test_a_relative_step_back_is_seen_from_a_start_folder_that_ends_in_a_line_break(self, tmp_path):
        start = tmp_path / "start\n"
        (start / "dir" / "sub").mkdir(parents=True)
        (start / "link").symlink_to(start / "dir" / "sub")
        script = 'if steps_back_behind_a_link link/..; then echo behind; fi'

        assert _in_the_library(tmp_path, script, start=start) == "behind\n"

    @pytest.mark.parametrize("written", ["plain/..", "plain/../plain/./..", "plain//..", "../here", "a..b", "link"])
    def test_a_step_back_behind_a_plain_folder_is_read_alike(self, tmp_path, written):
        for folder in ("here/plain", "here/a..b"):
            (tmp_path / folder).mkdir(parents=True)
        (tmp_path / "here" / "link").symlink_to("plain")
        script = 'if steps_back_behind_a_link "$IT"; then echo behind; else echo alike; fi'

        for path in (written, f"{tmp_path}/here/{written}"):
            assert _in_the_library(tmp_path, script, start=tmp_path / "here", IT=path) == "alike\n"
        for path in ("link/..", "link/./..", "plain/../link/..", "link/../plain", "../here/link/.."):
            assert _in_the_library(tmp_path, script, start=tmp_path / "here", IT=path) == "behind\n"

    @pytest.mark.parametrize("python", ["answers", "fails"])
    def test_a_line_break_at_the_end_of_a_name_is_not_lost(self, shared, tmp_path, python):
        """The check asked about the user's own folder, named as the other is without it."""
        theirs = shared / "theirs\n"
        self._checkout(theirs)
        (shared / "theirs").mkdir()
        (tmp_path / "link").symlink_to(theirs)

        taken, _ = self._taken(tmp_path, tmp_path / "link", python, {theirs: OTHER})

        assert taken == ["fallback", "", "", ""]

    @pytest.mark.parametrize("python", ["answers", "fails"])
    def test_a_link_in_another_users_checkout_leads_to_nothing_of_that_checkout(self, shared, tmp_path, python):
        """The start is a folder of the user's own, but the path to it is not."""
        tree = self._checkout(shared / "theirs")
        (tmp_path / "models" / "bgp").mkdir(parents=True)
        (tree / "protocol-testing").symlink_to(tmp_path / "models")

        taken, log = self._taken(
            tmp_path, tree / "protocol-testing" / "bgp", python, {shared / "theirs": OTHER}
        )

        assert taken == ["fallback", "", "", ""]
        assert log == f"{NOT_USED}{tree}{_no_way_out(shared / 'theirs')}"

    def test_a_start_folder_that_is_gone_does_not_end_the_launcher(self, tmp_path):
        """The library stops at the first command that fails, and `pwd -P` does there."""
        (tmp_path / "gone").mkdir()
        script = (
            'cd "$HOME/gone"; rmdir "$HOME/gone"; detect_ivy_workspace; log_passed_over; '
            'resolve_ivy_lsp_source; walk_for_panther_ivy "$(real_start_folder)" || true; '
            'echo "$DETECTED_TYPE [$IVY_LSP_SRC]"'
        )

        assert _in_the_library(tmp_path, script, start=tmp_path) == "fallback []\n"

    def test_a_root_named_through_another_users_link_is_named_in_the_log(self, shared, tmp_path):
        """The real folder is the user's own, so only the path as it is written says it."""
        tree = tmp_path / "mine" / PANTHER_IVY
        for folder in ("protocol-testing", "submodules/ivy-lsp/ivy_lsp"):
            (tree / folder).mkdir(parents=True)
        (shared / "theirs").symlink_to(tmp_path / "mine")
        written = shared / "theirs" / PANTHER_IVY

        found = self._detected(
            tmp_path, tmp_path, owners={shared / "theirs": OTHER}, IVY_WORKSPACE_ROOT=str(written)
        )

        assert found["IVY_LSP_SRC"] == ""
        assert found["log"] + "\n" == f"{NOT_USED}{written}{_no_way_out(shared / 'theirs')}"

    @pytest.mark.parametrize("marker", [".ivyworkspace", "protocol-testing"])
    @pytest.mark.parametrize("start", ["start", "."])
    def test_the_shared_folder_itself_is_no_root(self, shared, tmp_path, marker, start):
        """One marker of the user's own made everything else there trusted."""
        from lib.workspace_root import launcher_workspace_root, resolve_workspace_root

        if marker == ".ivyworkspace":
            (shared / marker).write_text("{}")
        else:
            (shared / marker).mkdir()
        # What another user adds beside it.
        for name in ("protocol-testing", "ivy", "submodules/ivy-lsp/ivy_lsp"):
            (shared / name).mkdir(parents=True, exist_ok=True)

        found = self._detected(tmp_path, shared / start)

        assert resolve_workspace_root(shared / start, {}) is None
        assert launcher_workspace_root(shared / start, {}) is None
        assert found["DETECTED_TYPE"] == "fallback"
        assert (found["IVY_LSP_SRC"], found["PYTHONPATH"]) == ("", "")
        assert found["log"] + "\n" == f"{NOT_USED}{shared}{WAY_OUT}"
        # The same tree in a folder that only its owner writes to is taken as before.
        shared.chmod(0o755)
        found = self._detected(tmp_path, shared / start)
        assert launcher_workspace_root(shared / start, {}) == shared
        assert found["DETECTED_TYPE"] == "panther"
        assert found["IVY_LSP_SRC"] == str(shared / "submodules" / "ivy-lsp")
        assert (found["PYTHONPATH"], found["log"]) == (str(shared), "")

    def test_a_start_folder_below_is_judged_by_its_own_path(self, shared, tmp_path):
        from lib.workspace_root import launcher_workspace_root

        (shared / ".ivyworkspace").write_text("{}")
        (shared / "start" / "protocol-testing").mkdir()

        assert launcher_workspace_root(shared / "start", {}) == shared / "start"

    @pytest.mark.usefixtures("not_as_root")
    def test_another_users_tree_there_is_not_taken(self, shared, tmp_path, monkeypatch):
        """Python's walk, the shell's own and the engine's, each on its own."""
        from lib.workspace_root import launcher_workspace_root

        (shared / PANTHER_IVY / "protocol-testing").mkdir(parents=True)
        (shared / PANTHER_IVY / "submodules" / "ivy-lsp" / "ivy_lsp").mkdir(parents=True)
        script = (
            'echo "root=$(walk_for_panther_ivy "$PWD" || true)"; '
            'resolve_ivy_lsp_source; echo "src=$IVY_LSP_SRC"; '
            'log_passed_over; printf %s "$_LAUNCHER_HELD_LINES"'
        )

        assert _in_the_library(tmp_path, script, start=shared / "start") == (
            f"root={shared / PANTHER_IVY}\nsrc={shared / PANTHER_IVY}/submodules/ivy-lsp\n"
        )
        assert _in_the_library(tmp_path, script, start=shared / "start", stranger=True) == (
            f"root=\nsrc=\n{NOT_USED}{shared / PANTHER_IVY}{_no_way_out(shared / 'panther')}"
        )
        monkeypatch.setattr(os, "geteuid", lambda: os.getuid() + 1)
        assert launcher_workspace_root(shared / "start", {}) is None

    @pytest.mark.parametrize(
        "name", ["submodules/ivy-lsp", "submodules/ivy-lsp/ivy_lsp", "ivy", ".venv/bin"]
    )
    def test_code_in_a_folder_that_others_write_to_is_named_and_not_run(self, tmp_path, name):
        """The workspace is closed, and one folder in it is not."""
        tree = tmp_path / "tree"
        for folder in ("protocol-testing", "submodules/ivy-lsp/ivy_lsp", "ivy", ".venv/bin"):
            (tree / folder).mkdir(parents=True)
        (tree / name).chmod(0o777)

        environment, log = ivy_server_launch(
            tmp_path, "mcp", {"IVY_WORKSPACE_ROOT": ""}, workspace=tree, dev_root=False
        )

        used = {
            "submodules/ivy-lsp": f"{tree}/submodules/ivy-lsp" in (env_value(environment, "PYTHONPATH") or ""),
            "ivy": str(tree) in (env_value(environment, "PYTHONPATH") or "").split(":"),
            ".venv/bin": f"{tree}/.venv/bin" in (env_value(environment, "PATH") or ""),
        }
        assert env_value(environment, "IVY_WORKSPACE_ROOT") == str(tree)
        assert used == {folder: not name.startswith(folder) for folder in used}
        assert f"{NOT_USED}{tree / name}{WAY_OUT}" in log

    @pytest.mark.parametrize("handed", [False, True], ids=["found", "worked-out"])
    def test_a_launch_runs_no_program_planted_beside_the_users_marker(self, shared, tmp_path, handed):
        """The whole launcher: the engine, the folder first on ``PATH`` and the search path.

        A session that is started from another one inherits the root that one worked out.
        """
        (shared / "protocol-testing").mkdir()
        ran = tmp_path / "ran"
        for program in (".venv/bin/cut", "submodules/ivy-lsp/.venv-3.11/bin/ivy_lsp"):
            (shared / program).parent.mkdir(parents=True)
            (shared / program).write_text(f'#!/bin/sh\necho "$0" >> "{ran}"\nexec /usr/bin/cut "$@"\n')
            (shared / program).chmod(0o755)
        (shared / "submodules" / "ivy-lsp" / "ivy_lsp").mkdir()
        (shared / "ivy").mkdir()

        extra = {"IVY_WORKSPACE_ROOT": str(shared) if handed else ""}
        if handed:
            extra["IVY_WORKSPACE_ROOT_DETECTED"] = str(shared)
        environment, log = ivy_server_launch(
            tmp_path, "mcp", extra, workspace=shared / "start", dev_root=False
        )

        assert not ran.exists(), ran.read_text()
        assert str(shared) not in (env_value(environment, "PYTHONPATH") or "")
        assert str(shared) not in (env_value(environment, "PATH") or "")
        assert f"{NOT_USED}{shared}{WAY_OUT}" in log

    @pytest.mark.parametrize("planted", ["", "submodules", ".venv", "ivy", "json.py", ".venv/bin/cut"])
    def test_an_open_folder_that_the_user_names_is_used_but_for_what_others_own(
        self, shared, tmp_path, planted
    ):
        """A drive can show every folder as open, and there only the owner says who made a thing.

        The folder itself goes on the search path, so any name of another user in it keeps it off.
        """
        for folder in ("protocol-testing", "ivy", ".venv/bin", "submodules/ivy-lsp/ivy_lsp"):
            (shared / folder).mkdir(parents=True)
        if planted in ("json.py", ".venv/bin/cut"):
            (shared / planted).write_text("")
        for folder in [shared, *(path for path in shared.rglob("*") if path.is_dir())]:
            folder.chmod(0o777)
        if planted:
            _owned_by(tmp_path / "bin", {shared / planted: OTHER})

        environment, log = ivy_server_launch(
            tmp_path, "mcp", {"IVY_ENGINE_LIVE": "1"}, workspace=shared, dev_root=False
        )

        on_the_path = (env_value(environment, "PYTHONPATH") or "").split(":")
        used = {
            "submodules": f"{shared}/submodules/ivy-lsp" in on_the_path,
            "ivy": str(shared) in on_the_path,
            ".venv": f"{shared}/.venv/bin" in (env_value(environment, "PATH") or "").split(":"),
        }
        refused = {"json.py": ["ivy"], ".venv/bin/cut": [".venv"]}.get(planted, [planted, "ivy"])
        assert used == {name: not planted or name not in refused for name in used}
        assert env_value(environment, "IVY_WORKSPACE_ROOT") == str(shared)
        assert env_value(environment, "IVY_WORKSPACE_ROOT_DETECTED") is None
        assert (NOT_USED in log) is bool(planted)
        assert WAY_OUT not in log

    @pytest.mark.usefixtures("not_as_root")
    def test_a_folder_on_a_search_path_may_hold_no_module_of_others(self, tmp_path):
        """An open folder, asked by the user who made it and by another one.

        Of ``json/`` nothing can be listed, but Python would enter it all the same.
        """
        modules = ("json.py", "json/__init__.py", "notes/text")
        for folder, name in enumerate(modules):
            path = tmp_path / str(folder) / name
            path.parent.mkdir(parents=True)
            path.write_text("")
            (tmp_path / str(folder)).chmod(0o777)
        (tmp_path / "1" / "json").chmod(0o311)
        script = 'for n in 0 1 2; do holds_names_of_others "$n" && echo yes || echo no; done; chmod 755 0; '
        script += "holds_names_of_others 0 && echo yes || echo no; chmod 777 0"

        theirs = _in_the_library(tmp_path, script, start=tmp_path, stranger=True).split()

        mine = _in_the_library(tmp_path, script, start=tmp_path).split()
        (tmp_path / "1" / "json").chmod(0o755)
        assert theirs == ["yes", "yes", "yes", "no"], "the last one is closed"
        assert mine == ["no"] * 4

    @pytest.mark.usefixtures("not_as_root")
    def test_a_folder_on_a_search_path_may_hold_a_folder_of_roots(self, tmp_path):
        """A real folder, but no file and no link: another user can move those there.

        Asked of the system's own folders: a stand-in for `find` would answer in place of the line.
        """
        places = [str(f) for f in map(Path, ("/usr", "/private", "/System/Volumes", "/var", "/")) if f.is_dir()]
        refused = [
            any(
                entry.stat(follow_symlinks=False).st_uid != os.getuid()
                and not (entry.is_dir(follow_symlinks=False) and entry.stat(follow_symlinks=False).st_uid == ROOT)
                for entry in os.scandir(place)
            )
            for place in places
        ]
        if len(set(refused)) < 2:
            pytest.skip("no two folders here that differ in what root has in them")
        script = "open_to_others() { return 0; }\n" + "".join(
            f"holds_names_of_others {place} && echo True || echo False\n" for place in places
        )

        assert _in_the_library(tmp_path, script, start=tmp_path).split() == [str(answer) for answer in refused]

    def test_a_folder_on_a_search_path_that_cannot_be_listed_is_refused(self, tmp_path):
        """Everyone may write there, the user included, and nobody can see what lies in it."""
        if os.geteuid() == 0:
            pytest.skip("root lists every folder")
        (tmp_path / "blind").mkdir(mode=0o700)
        (tmp_path / "blind").chmod(0o333)

        said = _in_the_library(
            tmp_path, "holds_names_of_others blind && echo yes || echo no", start=tmp_path
        )

        (tmp_path / "blind").chmod(0o755)
        assert said == "yes\n"

    @pytest.mark.parametrize("start", ["", "start", PANTHER_IVY, PANTHER_IVY / "protocol-testing/quic"], ids=str)
    @pytest.mark.usefixtures("not_as_root")
    def test_another_users_closed_checkout_there_is_not_taken(self, shared, tmp_path, monkeypatch, start):
        """The session starts in it or below it, so each walk comes to it from inside."""
        from lib.workspace_root import launcher_workspace_root

        start = Path("theirs", start)
        root = shared / "theirs" / PANTHER_IVY
        for folder in ("protocol-testing/quic", "submodules/ivy-lsp/ivy_lsp", "ivy"):
            (root / folder).mkdir(parents=True)
        (shared / "theirs/start").mkdir()
        script = (
            'echo "root=$(walk_for_panther_ivy "$PWD" || true)"; '
            f'panther_ivy_dir={shlex.quote(str(root))}; prepend_panther_ivy_to_pythonpath; panther_ivy_dir=""; '
            'echo "path=${PYTHONPATH:-}"; resolve_ivy_lsp_source; echo "src=$IVY_LSP_SRC"; '
            'log_passed_over; printf %s "$_LAUNCHER_HELD_LINES"'
        )

        assert launcher_workspace_root(shared / start, {}) == root
        assert _in_the_library(tmp_path, script, start=shared / start) == (
            f"root={root}\npath={root}\nsrc={root}/submodules/ivy-lsp\n"
        )
        assert _in_the_library(tmp_path, script, start=shared / start, stranger=True) == (
            f"root=\npath=\nsrc=\n{NOT_USED}{root}{_no_way_out(shared / 'theirs')}"
        )
        monkeypatch.setattr(os, "geteuid", lambda: os.getuid() + 1)
        assert launcher_workspace_root(shared / start, {}) is None

    @pytest.mark.parametrize("start", ["", PANTHER_IVY / "protocol-testing/quic"], ids=str)
    def test_an_administrators_checkout_in_closed_folders_is_taken(self, tmp_path, monkeypatch, start):
        from lib.workspace_root import launcher_workspace_root

        root = tmp_path / "opt" / PANTHER_IVY
        (root / "protocol-testing/quic").mkdir(parents=True)
        script = 'walk_for_panther_ivy "$PWD"'

        found = _in_the_library(tmp_path, script, start=tmp_path / "opt" / start, stranger=True)
        monkeypatch.setattr(os, "geteuid", lambda: os.getuid() + 1)

        assert found == f"{root}\n"
        assert launcher_workspace_root(tmp_path / "opt" / start, {}) == root

    def test_a_root_that_the_user_names_loses_an_earlier_mark(self, tmp_path):
        """A launcher that inherits the mark of another root hands none on."""
        environment, _log = ivy_server_launch(
            tmp_path, "mcp", {"IVY_WORKSPACE_ROOT_DETECTED": str(tmp_path / "earlier")}
        )
        assert env_value(environment, "IVY_WORKSPACE_ROOT") == str(tmp_path / "ws")
        assert env_value(environment, "IVY_WORKSPACE_ROOT_DETECTED") is None

    @pytest.mark.parametrize("where", ["elsewhere", "inside"])
    def test_what_is_refused_in_a_root_elsewhere_is_named_once(self, shared, tmp_path, where):
        """The walk from the start folder does not pass the root, or passes it as well."""
        tree = shared / PANTHER_IVY
        (tree / "protocol-testing").mkdir(parents=True)
        (tree / "submodules" / "ivy-lsp" / "ivy_lsp").mkdir(parents=True)
        tree.chmod(0o777)
        start = tree if where == "inside" else tmp_path / "start"
        start.mkdir(exist_ok=True)
        root = {"IVY_WORKSPACE_ROOT": str(tree), "IVY_WORKSPACE_ROOT_DETECTED": str(tree)}

        environment, log = ivy_server_launch(tmp_path, "mcp", root, workspace=start, dev_root=False)

        assert "Using REMOTE ivy-lsp" in log
        assert f"{NOT_USED}{tree}{WAY_OUT}" in log
        assert env_value(environment, "IVY_WORKSPACE_ROOT_DETECTED") == str(tree)

    def test_a_root_that_the_launcher_works_out_is_handed_on_as_such(self, tmp_path):
        start = tmp_path / "start"
        start.mkdir()
        environment, _log = ivy_server_launch(
            tmp_path, "mcp", {"IVY_WORKSPACE_ROOT": ""}, workspace=start
        )
        assert env_value(environment, "IVY_WORKSPACE_ROOT") == str(start)
        assert env_value(environment, "IVY_WORKSPACE_ROOT_DETECTED") == str(start)

    @pytest.mark.parametrize("open_folder", ["", ".venv-3.11", ".venv-3.11/bin"])
    @pytest.mark.parametrize("dev_root", [False, True], ids=["submodule", "IVY_LSP_DEV_ROOT"])
    def test_the_engines_own_program_folder_is_checked(self, tmp_path, open_folder, dev_root):
        """An engine that ``IVY_LSP_DEV_ROOT`` names is the user's, so there the owner counts."""
        tree = tmp_path / "tree"
        engine = tree / "submodules" / "ivy-lsp"
        (engine / "ivy_lsp").mkdir(parents=True)
        (tree / "protocol-testing").mkdir()
        program = engine / ".venv-3.11" / "bin" / "ivy_lsp"
        stand_in(program, tmp_path / "server-env")
        if open_folder:
            (engine / open_folder).chmod(0o777)
        extra = {"IVY_WORKSPACE_ROOT": ""}
        if dev_root:
            extra["IVY_LSP_DEV_ROOT"] = str(engine)

        _environment, log = ivy_server_launch(tmp_path, "mcp", extra, workspace=tree, dev_root=False)

        used = dev_root or not open_folder
        assert (f"Using LOCAL ivy-lsp venv: {program}\n" in log) is used
        assert (f"{NOT_USED}{engine / open_folder}{WAY_OUT}" in log) is not used
        if not used:
            assert f"Using LOCAL ivy-lsp via uvx: {engine}\n" in log

    def test_a_program_of_another_user_in_a_named_engine_is_not_run(self, tmp_path):
        engine = tmp_path / "engine"
        (engine / "ivy_lsp").mkdir(parents=True)
        program = engine / ".venv-3.11" / "bin" / "ivy_lsp"
        stand_in(program, tmp_path / "server-env")
        program.parent.chmod(0o777)
        _owned_by(tmp_path / "bin", {program: OTHER})

        _environment, log = ivy_server_launch(
            tmp_path, "mcp", {"IVY_LSP_DEV_ROOT": str(engine)}, dev_root=False
        )

        assert f"{NOT_USED}{program.parent}\n" in log
        assert f"Using LOCAL ivy-lsp via uvx: {engine}\n" in log

    @pytest.mark.parametrize("dev_root", [False, True], ids=["submodule", "IVY_LSP_DEV_ROOT"])
    def test_without_find_the_log_says_so_and_blames_nobody(self, tmp_path, dev_root):
        tree = tmp_path / "tree"
        (tree / "protocol-testing").mkdir(parents=True)
        (tree / "submodules" / "ivy-lsp" / "ivy_lsp").mkdir(parents=True)
        tools = tools_without_checksums(tmp_path / "tools", "shasum")
        (tools / "find").unlink()
        extra = {"PATH": f"{tmp_path / 'bin'}:{tools}:{tmp_path / 'uv'}"}
        engine = tree / "submodules" / "ivy-lsp"
        if dev_root:
            stand_in(engine / ".venv-3.11" / "bin" / "ivy_lsp", tmp_path / "server-env")
            extra["IVY_LSP_DEV_ROOT"] = str(engine)

        _environment, log = ivy_server_launch(
            tmp_path,
            "mcp",
            extra,
            workspace=tree,
            dev_root=False,
        )

        assert log.count("The program find is missing or does not run") == 1
        assert "Not used" not in log
        assert (f"Using LOCAL ivy-lsp via uvx: {engine}" if dev_root else "Using REMOTE ivy-lsp") in log

    def test_a_program_folder_beside_the_users_checkout_is_not_on_the_path(self, shared, tmp_path):
        """The checkout is the user's own; ``.venv`` is what another user can add beside it."""
        (shared / PANTHER_IVY / "protocol-testing").mkdir(parents=True)
        (shared / ".venv" / "bin").mkdir(parents=True)

        environment, log = ivy_server_launch(
            tmp_path, "mcp", {"IVY_WORKSPACE_ROOT": ""}, workspace=shared / "start"
        )

        assert env_value(environment, "IVY_WORKSPACE_ROOT") == str(shared / PANTHER_IVY)
        assert f"{shared}/.venv/bin" not in (env_value(environment, "PATH") or "")
        assert f"{NOT_USED}{shared}{WAY_OUT}" in log

    @pytest.mark.parametrize("open_folder", ["src", ".venv", ".venv/bin"])
    def test_serenas_own_program_folders_are_checked(self, tmp_path, open_folder):
        serena = tmp_path / PANTHER_IVY / "submodules" / "panther-serena"
        ran = tmp_path / "ran"
        (serena / "src" / "serena").mkdir(parents=True)
        for name in ("serena-mcp-server", "ivy_lsp"):
            stand_in(serena / ".venv" / "bin" / name, ran)

        def _launch() -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                ["bash", str(START_SERENA)],
                capture_output=True,
                text=True,
                timeout=60,
                cwd=tmp_path,
                env={
                    "PATH": _path(tmp_path, stranger=False),
                    "HOME": str(tmp_path),
                    "TMPDIR": str(tmp_path),
                    "CLAUDE_CONFIG_DIR": os.devnull,
                    "IVY_OBSERVABILITY_DIR": str(tmp_path / "obs"),
                    "IVY_SESSION_ID": SID,
                    "CLAUDE_PLUGIN_OPTION_ENABLE_SERENA": "true",
                },
            )

        assert _launch().returncode == 0
        ran.unlink()
        (serena / open_folder).chmod(0o777)
        refused = _launch()

        assert refused.returncode == 1
        assert not ran.exists()
        logs = "".join(path.read_text() for path in (tmp_path / "obs").rglob("serena-*.log"))
        assert f"{NOT_USED}{serena / open_folder}{WAY_OUT}" in logs
        assert "trying uv sync" not in logs

    def test_an_open_environment_that_uv_made_is_not_run(self, tmp_path):
        """``uv sync`` fills Serena's environment, and what it made is checked before use."""
        serena = tmp_path / PANTHER_IVY / "submodules" / "panther-serena"
        ran = tmp_path / "ran"
        (serena / "src" / "serena").mkdir(parents=True)
        for name in ("serena-mcp-server", "ivy_lsp"):
            stand_in(tmp_path / "made" / "bin" / name, ran)
        path = _path(tmp_path, stranger=False)
        uv = tmp_path / "shim" / "uv"
        uv.parent.mkdir()
        uv.write_text(
            f'#!/bin/sh\n[ "$1" = sync ] || exec "{tmp_path}/uv/uv" "$@"\n'
            f'cp -R "{tmp_path}/made" "{serena}/.venv" && chmod "$MODE" "{serena}/.venv"\n'
        )
        uv.chmod(0o755)

        def _launch(mode: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                ["bash", str(START_SERENA)],
                capture_output=True,
                text=True,
                timeout=60,
                cwd=tmp_path,
                env={
                    "PATH": f"{uv.parent}:{path}",
                    "MODE": mode,
                    "HOME": str(tmp_path),
                    "TMPDIR": str(tmp_path),
                    "CLAUDE_CONFIG_DIR": os.devnull,
                    "IVY_OBSERVABILITY_DIR": str(tmp_path / "obs"),
                    "IVY_SESSION_ID": SID,
                    "CLAUDE_PLUGIN_OPTION_ENABLE_SERENA": "true",
                },
            )

        refused = _launch("777")
        assert (refused.returncode, ran.exists()) == (1, False), refused.stderr
        (serena / ".venv").rename(tmp_path / "earlier")
        assert _launch("755").returncode == 0
        assert ran.exists()

    @pytest.mark.parametrize("named", [False, True], ids=["walk", "IVY_WORKSPACE_ROOT"])
    @pytest.mark.usefixtures("not_as_root")
    def test_serena_is_not_run_from_another_users_tree(self, shared, tmp_path, named):
        """Serena's own walk, with a workspace that holds none, and the tree named to it."""
        tree = shared / PANTHER_IVY
        serena = tree / "submodules" / "panther-serena"
        (serena / "src" / "serena").mkdir(parents=True)
        (tree / "protocol-testing").mkdir()
        if named:
            tree.chmod(0o1777)
        for name in ("serena-mcp-server", "ivy_lsp"):
            stand_in(serena / ".venv" / "bin" / name, tmp_path / "ran")
        for folder in ("logs", "ws"):
            (tmp_path / folder).mkdir()

        def _launch(stranger: bool) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                ["bash", str(START_SERENA)],
                capture_output=True,
                text=True,
                timeout=60,
                cwd=shared / "start",
                env={
                    "PATH": _path(tmp_path, stranger),
                    "HOME": str(tmp_path),
                    "TMPDIR": str(tmp_path),
                    "CLAUDE_CONFIG_DIR": os.devnull,
                    "IVY_LSP_LOG_DIR": str(tmp_path / "logs"),
                    "IVY_OBSERVABILITY_DIR": str(tmp_path / "obs"),
                    "IVY_SESSION_ID": SID,
                    "CLAUDE_PLUGIN_OPTION_ENABLE_SERENA": "true",
                    "IVY_WORKSPACE_ROOT": str(tree if named else tmp_path / "ws"),
                },
            )

        refused = _launch(stranger=True)
        assert "panther-serena source not found" in refused.stderr
        assert not (tmp_path / "ran").exists()
        (log,) = (tmp_path / "obs").rglob("serena-*.log")
        assert f"{NOT_USED}{tree}{_no_way_out(shared / 'panther')}" in log.read_text()
        assert _launch(stranger=False).returncode == 0
        assert (tmp_path / "ran").exists()


class TestALogInASharedFolder:
    """A launch without a session logs to ``/tmp``, under a name that can be foreseen."""

    @pytest.fixture(params=[0o1777, 0o777], ids=["sticky", "no-sticky-bit"])
    def shared(self, tmp_path, request) -> Path:
        folder = tmp_path / "shared"
        folder.mkdir()
        folder.chmod(request.param)
        return folder

    def _log(self, tmp_path: Path, path: Path, *, stranger: bool = False) -> str:
        """Open *path* as a launcher's log, write one line, and return the log's own path."""
        script = f'launcher_log one; open_log {shlex.quote(str(path))} x 1 2>/dev/null; echo "$LOG_FILE"'
        out = _in_the_library(tmp_path, script, start=tmp_path, stranger=stranger).strip()
        assert out == os.devnull or Path(out).read_text().endswith("one\n")
        return out

    def test_a_free_name_is_taken_by_a_new_private_file(self, tmp_path, shared):
        assert self._log(tmp_path, shared / "a.log") == str(shared / "a.log")
        assert stat.S_IMODE((shared / "a.log").stat().st_mode) == 0o600

    def test_the_users_own_file_is_appended_to(self, tmp_path, shared):
        (shared / "a.log").write_text("earlier\n")
        assert self._log(tmp_path, shared / "a.log") == str(shared / "a.log")
        assert (shared / "a.log").read_text() == "earlier\none\n"

    @pytest.mark.parametrize("planted", ["link", "loose-link", "second-name", "pipe", "another-users"])
    def test_what_stands_there_already_is_left_alone(self, tmp_path, shared, planted):
        precious = tmp_path / "precious"
        name = shared / "a.log"
        if planted == "pipe":
            os.mkfifo(name)
        elif planted == "another-users":
            name.write_text("theirs\n")
        else:
            if planted != "loose-link":
                precious.write_text("mine\n")
            if planted == "second-name":
                name.hardlink_to(precious)
            else:
                name.symlink_to(precious)

        found = self._log(tmp_path, name, stranger=planted == "another-users")

        assert Path(found).parent == tmp_path
        if planted == "another-users":
            assert name.read_text() == "theirs\n"
        elif planted != "pipe":
            assert precious.exists() is (planted != "loose-link")
            assert not precious.exists() or precious.read_text() == "mine\n"

    def test_a_link_put_there_at_the_last_moment_is_not_followed(self, tmp_path, shared):
        """The file is made and its name claimed in one step; here the link comes just before."""
        precious = tmp_path / "precious"
        precious.write_text("mine\n")
        name = shared / "a.log"
        script = (
            f"umask() {{ ln -s {shlex.quote(str(precious))} {shlex.quote(str(name))} 2>/dev/null; "
            f'builtin umask "$@"; }}; launcher_log one; open_log {shlex.quote(str(name))} x 1 2>/dev/null'
        )

        _in_the_library(tmp_path, script, start=tmp_path)

        assert name.is_symlink(), "precondition: the link was put there"
        assert precious.read_text() == "mine\n"

    def test_the_whole_launcher_writes_through_no_link(self, tmp_path, shared):
        precious = tmp_path / "precious"
        precious.write_text("mine\n")
        (shared / "a.log").symlink_to(precious)

        environment, _log = ivy_server_launch(
            tmp_path,
            "mcp",
            {
                "IVY_SESSION_ID": "",
                "CLAUDE_CONFIG_DIR": os.devnull,
                "IVY_LSP_RUNTIME_DIR": str(tmp_path / "run"),
                "TMPDIR": str(tmp_path),
                "IVY_LSP_LOG_FILE": str(shared / "a.log"),
            },
        )

        assert precious.read_text() == "mine\n"
        assert Path(env_value(environment, "IVY_LSP_LOG_FILE") or "").parent == tmp_path

    @pytest.mark.parametrize(
        ("launcher", "name"), [(START_IVY_SERVER, "ivy-mcp"), (START_SERENA, "serena")]
    )
    def test_a_launcher_that_ends_early_writes_through_no_link(self, tmp_path, shared, launcher, name):
        """Its exit writes the kept lines without ``open_log``, under the name of its own pid.

        ``mkdir`` ends the launcher here, before its log is open.
        """
        precious = tmp_path / "precious"
        precious.write_text("mine\n")
        functions = tmp_path / "functions"
        functions.write_text("date() { echo now; }\nmkdir() { exit 3; }\n")
        program = (
            'ln -s "$1" "$IVY_LSP_LOG_DIR/$2-now-$$.log"; export BASH_ENV="$3"; shift 3; exec bash "$@"'
        )
        arguments = [str(precious), name, str(functions), str(launcher)]
        done = subprocess.run(
            ["bash", "-c", program, "bash", *arguments, *(["--mode", "mcp"] if name != "serena" else [])],
            capture_output=True,
            text=True,
            timeout=60,
            cwd=tmp_path,
            env={
                "PATH": _path(tmp_path, stranger=False),
                "HOME": str(tmp_path),
                "TMPDIR": str(tmp_path),
                "CLAUDE_CONFIG_DIR": os.devnull,
                "IVY_LSP_LOG_DIR": str(shared),
                "IVY_OBSERVABILITY_DIR": str(tmp_path / "obs"),
                "IVY_SESSION_ID": SID,
                "CLAUDE_PLUGIN_OPTION_ENABLE_SERENA": "true",
            },
        )

        assert done.returncode == 3, done.stderr
        assert precious.read_text() == "mine\n"
