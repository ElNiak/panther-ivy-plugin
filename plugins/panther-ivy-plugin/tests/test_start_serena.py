"""Where ``start-serena.sh`` writes its log: one file, in the session's folder when it has one.

The launcher logs before it knows which session it serves. It looks the session up before any
of its early exits, keeps the lines logged until then, and writes them first into the log once
its path is final: a file in the session's Session folder, or one file in the launcher's log
directory when no session resolves. Serena's own error stream goes to the same file.

Every machine-shared path is redirected into the test's ``tmp_path``: the launcher's log
directory, the observability root, ``HOME`` and ``TMPDIR``.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests._launchers import START_SERENA, stand_in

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


def _run(
    tmp_path: Path,
    *,
    session_id: str | None = _SESSION,
    workspace: Path | None = None,
    cwd: Path | None = None,
    enabled: bool = True,
    path: str = "/usr/bin:/bin",
) -> subprocess.CompletedProcess:
    """Run the launcher with every shared path inside ``tmp_path``.

    *workspace* is handed as ``IVY_WORKSPACE_ROOT`` (an empty directory ``ws`` when not given,
    none when *cwd* is given instead).
    """
    for sub in ("logs", "home", "obs", "tmp"):
        (tmp_path / sub).mkdir(exist_ok=True)
    env = {
        "PATH": path,
        "HOME": str(tmp_path / "home"),
        "TMPDIR": str(tmp_path / "tmp"),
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
    return subprocess.run(
        ["bash", str(START_SERENA)],
        capture_output=True,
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

    result = _run(tmp_path)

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
    """Each of the three early exits writes why it stopped, after the session's first lines."""
    if missing == "source":
        src = None
    else:
        src, _ = _serena_tree(tmp_path, server=missing != "server", engine=missing != "engine")

    result = _run(tmp_path)

    assert result.returncode != 0
    lines = _only_log(_folder(tmp_path)).read_text().splitlines()
    assert lines[0] == _detected(tmp_path / "ws")
    assert f"[serena] Session id resolved: {_SESSION} (source: IVY_SESSION_ID)" in lines
    expected = [line.format(src=src) for line in reason]
    start = lines.index(expected[0])
    assert lines[start : start + len(expected)] == expected
    assert list((tmp_path / "logs").iterdir()) == []


# --- No session ---


def test_no_session_leaves_one_file_in_the_launchers_log_directory(tmp_path):
    _, record = _serena_tree(tmp_path)

    _run(tmp_path, session_id=None)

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
    real = shutil.which("python3", path="/usr/bin:/bin")
    assert real, "precondition: a python3 the launcher's resolvers can run"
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

    result = _run(tmp_path, cwd=bare)

    assert (result.returncode == 0) is found, result.stderr
    folder = tmp_path / "tmp" / "ivy-observability" / "sessions" / _SESSION
    text = _only_log(folder).read_text()
    assert "(type=fallback)" in text.splitlines()[0], "precondition: the root was the last resort"
    if not found:
        assert "[serena] ERROR: panther-serena not found" in text.splitlines()
    assert not (bare / ".observability").exists()
    assert list((tmp_path / "logs").iterdir()) == []


# --- The option off ---


def test_the_option_off_writes_no_file(tmp_path):
    _serena_tree(tmp_path)

    result = _run(tmp_path, enabled=False)

    assert result.returncode == 0
    assert "Disabled" in result.stderr
    assert list(tmp_path.rglob("serena-*.log")) == []
    assert list((tmp_path / "obs").iterdir()) == []
