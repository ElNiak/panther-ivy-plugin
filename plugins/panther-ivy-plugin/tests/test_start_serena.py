"""Where ``start-serena.sh`` writes its log: one file, in the session's folder when it has one.

The launcher logs before it knows which session it serves. It looks the session up before any
of its early exits, keeps the lines logged until then, and writes them first into the log once
its path is final: a file in the session's Session folder, or one file in the launcher's log
directory when no session resolves. Serena's own error stream goes to the same file.

Every machine-shared path is redirected into the test's ``tmp_path``: the launcher's log
directory, the observability root, ``HOME`` and ``TMPDIR``.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import IO

import pytest

from tests._hook_run import plugin_python
from tests._launchers import START_SERENA, stand_in, uv_naming

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.workspace_root import resolve_workspace_root  # noqa: E402

_SESSION = "serena-test-1"
_SERENA_STDERR = "serena says it started"


def _serena_tree(
    tmp_path: Path, *, server: bool = True, engine: bool = True
) -> tuple[Path, Path]:
    """Lay out the ``panther-serena`` the launcher walks up to find; return it and its record.

    *server* puts a ``serena-mcp-server`` in its ``.venv`` that writes one line to its error
    output and records its environment; *engine* puts an ``ivy_lsp`` beside it.
    """
    serena = tmp_path.joinpath(
        "panther", "plugins", "services", "testers", "panther_ivy", "submodules", "panther-serena"
    )
    (serena / "src" / "serena").mkdir(parents=True)
    record = tmp_path / "server-env"
    if server:
        program = serena / ".venv" / "bin" / "serena-mcp-server"
        stand_in(program, record)
        program.write_text(program.read_text() + f'echo "{_SERENA_STDERR}" >&2\n')
    if engine:
        stand_in(serena / ".venv" / "bin" / "ivy_lsp", tmp_path / "engine-env")
    return serena, record


def _launch(
    tmp_path: Path,
    *,
    session_id: str | None = _SESSION,
    workspace: Path | None = None,
    cwd: Path | None = None,
    enabled: bool = True,
    path: str = "/usr/bin:/bin",
    temp: Path | None = None,
    before: str | None = None,
    stderr: IO[str] | int = subprocess.PIPE,
) -> subprocess.CompletedProcess:
    """Run the launcher with every shared path inside ``tmp_path``.

    *workspace* is handed as ``IVY_WORKSPACE_ROOT`` (an empty directory ``ws`` when not given,
    none when *cwd* is given instead). *temp* is the temporary folder (``tmp`` when not given).
    *before* is shell code run first, in the process that becomes the launcher.
    """
    for sub in ("logs", "home", "obs", "tmp"):
        (tmp_path / sub).mkdir(exist_ok=True)
    env = {
        "PATH": f"{path}:{uv_naming(tmp_path / 'uv')}",
        "HOME": str(tmp_path / "home"),
        "TMPDIR": str(temp or tmp_path / "tmp"),
        "IVY_LSP_LOG_DIR": str(tmp_path / "logs"),
    }
    if cwd is None:
        if workspace is None:
            workspace = tmp_path / "ws"
            workspace.mkdir(exist_ok=True)
        env["IVY_WORKSPACE_ROOT"] = str(workspace)
        env["IVY_OBSERVABILITY_DIR"] = str(tmp_path / "obs")
    if session_id is not None:
        env["IVY_SESSION_ID"] = session_id
    if enabled:
        env["CLAUDE_PLUGIN_OPTION_ENABLE_SERENA"] = "true"
    command = ["bash", str(START_SERENA)]
    if before is not None:
        command = ["bash", "-c", f'{before} && exec "$@"', "bash", *command]
    return subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=stderr,
        text=True,
        timeout=30,
        cwd=str(cwd or tmp_path),
        env=env,
    )


def _only_log(directory: Path) -> Path:
    """The one ``serena-*.log`` in *directory*."""
    logs = sorted(directory.glob("serena-*.log"))
    assert len(logs) == 1, logs
    return logs[0]


def _detected(workspace: Path, kind: str = "standalone") -> str:
    return f"[serena] Detected workspace: {workspace} (type={kind})"


def _folder(tmp_path: Path) -> Path:
    return tmp_path / "obs" / "sessions" / _SESSION


# --- The session's own log ---


def test_a_resolved_session_gets_the_first_lines_and_serenas_error_stream(tmp_path):
    """The log opens with the lines logged before the lookup and ends with Serena's own output."""
    _, record = _serena_tree(tmp_path)

    result = _launch(tmp_path)

    assert record.is_file(), f"precondition: the launcher reached its exec: {result.stderr}"
    lines = _only_log(_folder(tmp_path)).read_text().splitlines()
    assert lines[0] == _detected(tmp_path / "ws")
    assert lines[1].startswith("[serena] Log file in the session dir (python resolver): ")
    assert lines[2] == f"[serena] Session id resolved: {_SESSION} (source: IVY_SESSION_ID)"
    assert lines[-1] == _SERENA_STDERR
    assert list((tmp_path / "logs").iterdir()) == []


@pytest.mark.parametrize(
    ("missing", "reason"),
    [
        ("source", ["[serena] ERROR: panther-serena not found"]),
        (
            "server",
            ["[serena] ERROR: serena-mcp-server not found. Run: cd {src} && uv sync"],
        ),
        (
            "engine",
            [
                "[serena] ERROR: ivy_lsp not found. Serena requires ivy_lsp on PATH.",
                "[serena] Fix: cd {src} && uv sync",
            ],
        ),
    ],
)
def test_an_early_exit_leaves_its_reason_in_the_sessions_log(tmp_path, missing, reason):
    """Each of the three early exits says why it stopped, in the log and on standard error."""
    if missing == "source":
        src = None
    else:
        src, _ = _serena_tree(tmp_path, server=missing != "server", engine=missing != "engine")

    result = _launch(tmp_path)

    assert result.returncode != 0
    lines = _only_log(_folder(tmp_path)).read_text().splitlines()
    assert lines[0] == _detected(tmp_path / "ws")
    assert f"[serena] Session id resolved: {_SESSION} (source: IVY_SESSION_ID)" in lines
    expected = [line.format(src=src) for line in reason]
    start = lines.index(expected[0])
    assert lines[start : start + len(expected)] == expected
    shown = [line.removeprefix("[serena] ") for line in expected]
    if missing == "source":
        shown = ["Error: panther-serena source not found"]
    assert result.stderr.splitlines()[-len(shown) :] == shown
    assert list((tmp_path / "logs").iterdir()) == []


# --- A log that cannot be written ---


def test_a_log_that_cannot_be_opened_goes_to_the_temporary_folder(tmp_path):
    """Serena starts, and standard error says once where the log is."""
    _, record = _serena_tree(tmp_path)
    date = tmp_path / "shim" / "date"
    date.parent.mkdir()
    date.write_text("#!/bin/sh\necho 2000-01-01T000000\n")
    date.chmod(0o755)
    folder = _folder(tmp_path)
    before = f'mkdir -p "{folder}/serena-2000-01-01T000000-$$.log"'

    result = _launch(tmp_path, path=f"{date.parent}:/usr/bin:/bin", before=before)

    assert record.is_file(), result.stderr
    used = _only_log(tmp_path / "tmp")
    assert [line for line in result.stderr.splitlines() if "cannot be written" in line] == [
        f"[serena] The log {folder / used.name} cannot be written; this launch logs to {used}"
    ]
    text = used.read_text()
    assert text.splitlines()[0] == _detected(tmp_path / "ws")
    assert text.splitlines()[-1] == _SERENA_STDERR
    assert "Log file in the session dir" not in text, "the log is in the temporary folder"
    assert "Could not close" not in text, "the folder is closed"


@pytest.mark.parametrize(
    "folder",
    [
        "cannot-be-made",
        pytest.param(
            "cannot-be-written",
            marks=pytest.mark.skipif(os.geteuid() == 0, reason="root writes to a mode-555 folder"),
        ),
    ],
)
def test_a_session_folder_that_cannot_be_written_sends_the_log_where_no_session_does(
    tmp_path, folder
):
    """The Ivy launcher does the same, so one folder holds both logs of such a session."""
    _, record = _serena_tree(tmp_path)
    if folder == "cannot-be-made":
        (tmp_path / "obs").mkdir()
        (tmp_path / "obs" / "sessions").write_text("a file where a folder should be\n")
    else:
        _folder(tmp_path).mkdir(parents=True)
        _folder(tmp_path).chmod(0o555)

    result = _launch(tmp_path)

    assert record.is_file(), result.stderr
    text = _only_log(tmp_path / "logs").read_text()
    assert text.splitlines()[0] == _detected(tmp_path / "ws")
    assert (
        f"[serena] Session folder {_folder(tmp_path)} cannot be written; "
        "this launch's log is elsewhere\n"
    ) in text
    assert "Log file in the session dir" not in text
    if folder == "cannot-be-made":
        assert "Could not close" not in text, "there is no folder to close"
    assert text.splitlines()[-1] == _SERENA_STDERR
    assert list((tmp_path / "tmp").glob("*.log")) == []


def _launch_on_a_full_disk(tmp_path: Path, **launch) -> subprocess.CompletedProcess:
    """Launch a stand-in server on a disk that opens the log and refuses its bytes."""
    serena, _ = _serena_tree(tmp_path)
    (serena / ".venv" / "bin" / "serena-mcp-server").write_text("#!/bin/sh\necho served\n")
    return _launch(tmp_path, before="trap '' XFSZ && ulimit -f 0", **launch)


@pytest.mark.parametrize("session_id", [_SESSION, None], ids=["session", "no-session"])
def test_a_full_disk_stops_no_server_and_writes_nothing_on_its_channel(tmp_path, session_id):
    """Serena's standard output is its protocol channel: only the stand-in server writes there."""
    result = _launch_on_a_full_disk(tmp_path, session_id=session_id)

    assert result.stdout == "served\n", result.stderr
    said = [line for line in result.stderr.splitlines() if "cannot be written" in line]
    assert len(said) == 1 and said[0].endswith("this launch logs to /dev/null"), result.stderr
    assert list(tmp_path.rglob("*.log")) == [], "a hook takes an empty log for a server that starts"


def test_a_standard_error_on_the_full_disk_leaves_the_channel_alone_too(tmp_path):
    with (tmp_path / "standard-error").open("w") as said:
        result = _launch_on_a_full_disk(tmp_path, stderr=said)

    assert (result.returncode, result.stdout) == (0, "served\n")


@pytest.mark.parametrize("said", ["on-the-full-disk", "closed"])
@pytest.mark.parametrize(
    ("missing", "code"), [("option", 0), ("source", 1), ("server", 1), ("engine", 1)]
)
def test_an_early_exit_whose_reason_is_lost_keeps_its_code_and_the_channel(
    tmp_path, missing, code, said
):
    """The reason is lost with standard error, and never comes out on standard output."""
    uv = tmp_path / "shim" / "uv"
    uv.parent.mkdir()
    uv.write_text(f'#!/bin/sh\n[ "$1" != sync ] && exec "{tmp_path}/uv/uv" "$@"\nexit 1\n')
    uv.chmod(0o755)
    if missing != "source":
        _serena_tree(tmp_path, server=missing != "server", engine=missing != "engine")
    place = {"on-the-full-disk": f'"{tmp_path}/standard-error"', "closed": "&-"}[said]

    result = _launch(
        tmp_path,
        enabled=missing != "option",
        path=f"{uv.parent}:/usr/bin:/bin",
        before=f"trap '' XFSZ && ulimit -f 0 && exec 2>{place}",
    )

    assert (result.returncode, result.stdout) == (code, "")


def test_a_root_that_names_no_folder_is_said_in_one_line_and_served(tmp_path):
    _, record = _serena_tree(tmp_path)
    mistyped = tmp_path / "no-such-workspace"

    result = _launch(tmp_path, workspace=mistyped)

    assert record.is_file(), result.stderr
    assert _only_log(_folder(tmp_path)).read_text().splitlines()[:2] == [
        f"[serena] IVY_WORKSPACE_ROOT names no existing folder: {mistyped}",
        _detected(mistyped),
    ]


def test_what_uv_prints_is_in_the_log_and_never_on_the_channel(tmp_path):
    """The launcher fills Serena's environment itself where it is not there yet."""
    _serena_tree(tmp_path, server=False)
    uv = tmp_path / "shim" / "uv"
    uv.parent.mkdir()
    uv.write_text(
        f'#!/bin/sh\n[ "$1" != sync ] && exec "{tmp_path}/uv/uv" "$@"\n'
        "read -r line\necho \"uv read: $line\"\necho 'uv warns' >&2\n"
    )
    uv.chmod(0o755)

    result = _launch(
        tmp_path, path=f"{uv.parent}:/usr/bin:/bin", before="exec <<<'a message of the client'"
    )

    assert result.stdout == ""
    log = _only_log(_folder(tmp_path)).read_text().splitlines()
    assert ["uv read: ", "uv warns"] == [line for line in log if line.startswith("uv ")]


# --- No session ---


def test_no_session_leaves_one_file_in_the_launchers_log_directory(tmp_path):
    _, record = _serena_tree(tmp_path)

    _launch(tmp_path, session_id=None)

    assert record.is_file(), "precondition: the launcher reached its exec"
    text = _only_log(tmp_path / "logs").read_text()
    assert text.splitlines()[0] == _detected(tmp_path / "ws")
    assert "[serena] Session id unresolved; the ivy_lsp child runs without one" in text
    assert _SERENA_STDERR in text
    assert list((tmp_path / "obs").iterdir()) == []


def test_a_term_during_the_session_lookup_leaves_the_first_lines(tmp_path):
    """A launcher ended by a signal while it looks its session up still leaves what it logged.

    A ``python3`` stand-in sends the signal from inside the lookup: it waits for this test to
    hand it the launcher's PID, sends ``TERM``, and answers nothing.
    """
    real = plugin_python()
    pid_file = tmp_path / "launcher.pid"
    shim = tmp_path / "shim"
    shim.mkdir()
    (shim / "python3").write_text(
        "#!/bin/sh\n"
        'case "$*" in *resolve_session_id_with_source*)\n'
        f'    while [ ! -s "{pid_file}" ]; do sleep 0.05; done\n'
        f'    kill -TERM "$(cat "{pid_file}")"\n'
        "    sleep 0.3\n"
        "    exit 1 ;;\n"
        "esac\n"
        f'exec "{real}" "$@"\n'
    )
    (shim / "python3").chmod(0o755)
    uv_naming(shim, shim / "python3")
    for sub in ("logs", "home", "obs", "tmp", "ws"):
        (tmp_path / sub).mkdir()
    env = {
        "PATH": f"{shim}:/usr/bin:/bin",
        "HOME": str(tmp_path / "home"),
        "TMPDIR": str(tmp_path / "tmp"),
        "IVY_LSP_LOG_DIR": str(tmp_path / "logs"),
        "IVY_OBSERVABILITY_DIR": str(tmp_path / "obs"),
        "IVY_WORKSPACE_ROOT": str(tmp_path / "ws"),
        "CLAUDE_PLUGIN_OPTION_ENABLE_SERENA": "true",
    }

    launcher = subprocess.Popen(
        ["bash", str(START_SERENA)],
        cwd=str(tmp_path),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    staged = tmp_path / "launcher.pid.staged"
    staged.write_text(str(launcher.pid))
    staged.rename(pid_file)
    launcher.communicate(timeout=30)

    text = _only_log(tmp_path / "logs").read_text()
    assert text.splitlines() == [_detected(tmp_path / "ws")]
    assert list((tmp_path / "obs").iterdir()) == []


# --- A launch outside any workspace ---
#
# With no workspace above the directory it starts in, the launcher's root is that directory: a
# last resort that marks nothing. The session's hooks start there too, resolve no root, and file
# their records in the temp fallback folder. The launcher files its log in that folder, so the
# start directory gains no ``.observability/`` of its own.


@pytest.mark.parametrize("found", [True, False], ids=["reaches-exec", "no-serena"])
def test_outside_any_workspace_the_log_joins_the_hooks_in_the_temp_folder(tmp_path, found):
    """Also when the launch fails at once because no ``panther-serena`` is found."""
    if found:
        _serena_tree(tmp_path)
    bare = tmp_path / "bare"
    bare.mkdir()
    assert resolve_workspace_root(bare, {}) is None, "precondition: no workspace above the start"

    result = _launch(tmp_path, cwd=bare)

    assert (result.returncode == 0) is found, result.stderr
    folder = tmp_path / "tmp" / f"ivy-observability-{os.getuid()}" / "sessions" / _SESSION
    text = _only_log(folder).read_text()
    assert "(type=fallback)" in text.splitlines()[0], "precondition: the root was the last resort"
    if not found:
        assert "[serena] ERROR: panther-serena not found" in text.splitlines()
    assert not (bare / ".observability").exists()
    assert list((tmp_path / "logs").iterdir()) == []


def test_a_temporary_folder_that_is_the_start_folder_is_said_once(tmp_path):
    _serena_tree(tmp_path)
    bare = tmp_path / "bare"
    bare.mkdir()

    result = _launch(tmp_path, cwd=bare, temp=bare)

    folder = bare / f"ivy-observability-{os.getuid()}" / "sessions" / _SESSION
    assert _only_log(folder).is_file()
    assert [line for line in result.stderr.splitlines() if str(folder) in line] == [
        "start-serena.sh: The temporary folder is the folder this launch started in; "
        f"this session's files are in {folder}"
    ]


# --- The option off ---


def test_the_option_off_writes_no_file(tmp_path):
    _serena_tree(tmp_path)

    result = _launch(tmp_path, enabled=False)

    assert result.returncode == 0
    assert "Disabled" in result.stderr
    assert list(tmp_path.rglob("serena-*.log")) == []
    assert list((tmp_path / "obs").iterdir()) == []
