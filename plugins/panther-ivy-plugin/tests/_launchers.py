"""Run a launcher to its ``exec`` and read the environment its server was handed.

Each launcher is run through ``bash`` with a stand-in program in place of the server, which
writes the environment it is started with to a file and exits. Every machine-shared path is
redirected into the test's ``tmp_path``.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from tests._hook_run import plugin_python

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
START_IVY_SERVER = PLUGIN_ROOT / "scripts" / "start-ivy-server.sh"
START_SERENA = PLUGIN_ROOT / "scripts" / "start-serena.sh"


def stand_in(path: Path, record: Path) -> None:
    """Write a program that records the environment it is started with, then exits."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'#!/bin/sh\nenv > "{record}"\n')
    path.chmod(0o755)


def names_python(python: str | Path) -> str:
    """The shell line with which a stand-in ``uv`` names *python* to ``start-python.sh``."""
    return f"echo 'python:{python}'\n"


def uv_naming(directory: Path, python: str | Path | None = None) -> Path:
    """Write a ``uv`` that names *python*, which ``scripts/start-python.sh`` then starts.

    A launcher under test has a ``PATH`` without the real ``uv`` and a ``HOME`` without its
    cache.

    Args:
        directory: The folder that gets the program, made when it is missing.
        python: The Python to name, or a stand-in for it. The hooks' own when not given.

    Returns:
        *directory*, to put on ``PATH``.
    """
    directory.mkdir(parents=True, exist_ok=True)
    program = directory / "uv"
    program.write_text(f"#!/bin/sh\n{names_python(python or plugin_python())}")
    program.chmod(0o755)
    return directory


def tools_without_checksums(directory: Path, *kept: str) -> Path:
    """Make a ``PATH`` folder with the system's programs and no checksum program but *kept*.

    Args:
        directory: The folder that gets a link per program, made when it is missing.
        kept: ``shasum``, ``sha256sum`` or ``sha1sum``: each becomes a program that answers as
            the real one does, so the test needs none of them on its own system.

    Returns:
        *directory*, to stand alone on ``PATH``.
    """
    directory.mkdir(parents=True, exist_ok=True)
    for folder in (Path("/usr/bin"), Path("/bin")):
        for program in folder.iterdir():
            link = directory / program.name
            if not re.match(r"g?sha\d*sum", program.name) and not link.is_symlink():
                link.symlink_to(program)
    for name in kept:
        program = directory / name
        program.write_text(
            f"#!{plugin_python()}\n"
            "import hashlib, sys\n"
            f"kind = 'sha' + ({name!r}[3:-3] or sys.argv[sys.argv.index('-a') + 1])\n"
            "print(hashlib.new(kind, sys.stdin.buffer.read()).hexdigest() + '  -')\n"
        )
        program.chmod(0o755)
    return directory


def env_value(environment: str, name: str) -> str | None:
    """The value of *name* in the output of ``env``, or None when it is not set."""
    for line in environment.splitlines():
        key, sep, value = line.partition("=")
        if sep and key == name:
            return value
    return None


def ivy_server_launch(
    tmp_path: Path,
    mode: str,
    extra_env: dict[str, str],
    *,
    workspace: Path | None = None,
    dev_root: bool = True,
) -> tuple[str, str]:
    """Run ``start-ivy-server.sh`` to its ``exec``; return the server's environment and the log.

    With *dev_root*, ``IVY_LSP_DEV_ROOT`` names a tree holding ``ivy_lsp/`` and no ``.venv``,
    so the launcher takes its local-source ``uvx`` branch; without it no engine tree is found
    and the launcher takes its remote branch. Either way the stand-in ``uvx`` is what it
    starts. *workspace* is the ``IVY_WORKSPACE_ROOT`` handed to it (an empty directory when
    not given).
    """
    source = tmp_path / "src"
    (source / "ivy_lsp").mkdir(parents=True)
    record = tmp_path / "server-env"
    stand_in(tmp_path / "bin" / "uvx", record)
    if workspace is None:
        workspace = tmp_path / "ws"
        workspace.mkdir()
    for sub in ("logs", "home", "obs"):
        (tmp_path / sub).mkdir()
    env = {
        "PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin:{uv_naming(tmp_path / 'uv')}",
        "HOME": str(tmp_path / "home"),
        "IVY_WORKSPACE_ROOT": str(workspace),
        "IVY_LSP_LOG_DIR": str(tmp_path / "logs"),
        "IVY_OBSERVABILITY_DIR": str(tmp_path / "obs"),
        "IVY_SESSION_ID": "profile-test-1",
        **extra_env,
    }
    if dev_root:
        env["IVY_LSP_DEV_ROOT"] = str(source)
    result = subprocess.run(
        ["bash", str(START_IVY_SERVER), "--mode", mode],
        capture_output=True,
        text=True,
        timeout=30,
        cwd=str(workspace),
        env=env,
    )
    assert record.is_file(), f"the launcher never reached its exec: {result.stderr}"
    logs = {path.resolve() for path in tmp_path.rglob(f"ivy-{mode}-*.log")}
    return record.read_text(), "".join(path.read_text() for path in sorted(logs))


def serena_launch(
    tmp_path: Path,
    extra_env: dict[str, str],
    *,
    workspace: Path | None = None,
) -> tuple[str, str]:
    """Run ``start-serena.sh`` to its ``exec``; return Serena's environment and the log.

    The script finds ``panther-serena`` by walking up from its working directory, so the temp
    tree holds one at the path it looks for, with a stand-in ``serena-mcp-server`` in its
    ``.venv``. Serena starts only when its own option is on. *workspace* is the
    ``IVY_WORKSPACE_ROOT`` handed to it (an empty directory when not given). The log is read
    wherever the launch put it: in the session's folder under ``IVY_OBSERVABILITY_DIR`` when a
    session resolves, in the launcher's log directory when none does.
    """
    serena = tmp_path.joinpath(
        "panther", "plugins", "services", "testers", "panther_ivy", "submodules", "panther-serena"
    )
    (serena / "src" / "serena").mkdir(parents=True)
    record = tmp_path / "server-env"
    stand_in(serena / ".venv" / "bin" / "serena-mcp-server", record)
    stand_in(serena / ".venv" / "bin" / "ivy_lsp", tmp_path / "engine-env")
    if workspace is None:
        workspace = tmp_path / "ws"
        workspace.mkdir()
    for sub in ("logs", "home", "obs"):
        (tmp_path / sub).mkdir()
    env = {
        "PATH": f"/usr/bin:/bin:{uv_naming(tmp_path / 'uv')}",
        "HOME": str(tmp_path / "home"),
        "IVY_WORKSPACE_ROOT": str(workspace),
        "IVY_LSP_LOG_DIR": str(tmp_path / "logs"),
        "IVY_OBSERVABILITY_DIR": str(tmp_path / "obs"),
        "IVY_SESSION_ID": "profile-test-1",
        "CLAUDE_PLUGIN_OPTION_ENABLE_SERENA": "true",
        **extra_env,
    }
    result = subprocess.run(
        ["bash", str(START_SERENA)],
        capture_output=True,
        text=True,
        timeout=30,
        cwd=str(tmp_path),
        env=env,
    )
    assert record.is_file(), f"start-serena.sh never reached its exec: {result.stderr}"
    logs = {path.resolve() for path in tmp_path.rglob("serena-*.log")}
    return record.read_text(), "".join(path.read_text() for path in sorted(logs))
