"""The launcher takes its session directory from the Python resolver (journal map ticket 18).

``scripts/start-ivy-server.sh`` used to compute
``${IVY_WORKSPACE_ROOT}/.observability/sessions/${IVY_SESSION_ID}`` for its
own log and the debug trace while the engine it launched resolved its events
directory through ``IVY_OBSERVABILITY_DIR`` -- one session, two roots (10's
measurement: four probe sessions with a launcher half under the workspace
root and an engine half under the probe's directory). Ticket 10's ruling 1:
bash delegates the directory as it delegates the id, and the old expression
survives only as a logged fallback.

The launcher ends in ``exec``; with a PATH that holds no ``uvx`` the exec
fails (exit 127) *after* the directory was chosen and the log line written,
which is all these tests read. Every machine-shared path the script touches
is redirected into the test's temp directory.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = PLUGIN_ROOT / "scripts" / "start-ivy-server.sh"
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.server_evidence import lsp_pointer_path, own_pid_file, root_workspace_hash  # noqa: E402
from lib.workspace_root import resolve_workspace_root  # noqa: E402

from tests.test_session_snapshot import _commit, _engine_repo, _git  # noqa: E402

_SESSION = "launcher-test-1"


def _environment(
    tmp_path: Path,
    *,
    path: str,
    observability_dir: Path | None,
    session_id: str | None = _SESSION,
    extra_env: dict[str, str] | None = None,
) -> tuple[Path, dict[str, str]]:
    """The workspace a run starts in and its environment, every shared path inside ``tmp_path``."""
    workspace = tmp_path / "ws"
    workspace.mkdir(exist_ok=True)
    for sub in ("logs", "home", "tmp"):
        (tmp_path / sub).mkdir(exist_ok=True)
    env = {
        "PATH": path,
        "HOME": str(tmp_path / "home"),
        "TMPDIR": str(tmp_path / "tmp"),
        "IVY_WORKSPACE_ROOT": str(workspace),
        "IVY_LSP_LOG_DIR": str(tmp_path / "logs"),
        "IVY_LSP_RUNTIME_DIR": str(tmp_path / "run"),
    }
    if session_id is not None:
        env["IVY_SESSION_ID"] = session_id
    if observability_dir is not None:
        env["IVY_OBSERVABILITY_DIR"] = str(observability_dir)
    if extra_env:
        env.update(extra_env)
    return workspace, env


def _run(
    tmp_path: Path,
    *,
    path: str,
    observability_dir: Path | None,
    session_id: str | None = _SESSION,
    extra_env: dict[str, str] | None = None,
    mode: str = "mcp",
) -> subprocess.CompletedProcess:
    workspace, env = _environment(
        tmp_path,
        path=path,
        observability_dir=observability_dir,
        session_id=session_id,
        extra_env=extra_env,
    )
    return subprocess.run(
        ["bash", str(LAUNCHER), "--mode", mode],
        capture_output=True,
        text=True,
        timeout=30,
        cwd=str(workspace),
        env=env,
    )


def _only_log(session_dir: Path, mode: str = "mcp") -> Path:
    logs = sorted(session_dir.glob(f"ivy-{mode}-*.log"))
    assert len(logs) == 1, f"expected one launcher log under {session_dir}, found {logs}"
    return logs[0]


def _default_log(tmp_path: Path, mode: str = "mcp") -> Path:
    """The one log of a launch with no session, under IVY_LSP_LOG_DIR; a link there is not one."""
    logs = sorted(p for p in (tmp_path / "logs").glob(f"ivy-{mode}-*.log") if not p.is_symlink())
    assert len(logs) == 1, logs
    return logs[0]


def test_the_directory_is_the_resolvers_answer_under_an_explicit_root(tmp_path):
    obs = tmp_path / "obs"

    _run(tmp_path, path="/usr/bin:/bin", observability_dir=obs)

    log = _only_log(obs / "sessions" / _SESSION)
    text = log.read_text()
    assert "Log files redirected to session dir (python resolver)" in text
    assert "FAILED" not in text
    assert not (tmp_path / "ws" / ".observability").exists(), (
        "an isolated run must leave nothing under the workspace root (ruling 2)"
    )


def test_the_workspace_root_level_still_applies_without_the_override(tmp_path):
    _run(tmp_path, path="/usr/bin:/bin", observability_dir=None)

    log = _only_log(tmp_path / "ws" / ".observability" / "sessions" / _SESSION)
    assert "python resolver" in log.read_text()


@pytest.mark.parametrize("mode", ["mcp", "lsp"])
def test_a_failed_folder_lookup_names_its_stand_in_and_keeps_its_error_output(tmp_path, mode):
    """A python3 that fails: the old expression stands in, and the log says so, with the error output."""
    shim = tmp_path / "shim"
    _failing_python(shim)

    result = _run(
        tmp_path, path=f"{shim}:/usr/bin:/bin", observability_dir=tmp_path / "obs", mode=mode
    )

    assert result.stdout == "", "a server's standard output is its protocol channel"
    session_dir = tmp_path / "ws" / ".observability" / "sessions" / _SESSION
    lines = _only_log(session_dir, mode).read_text().splitlines()
    assert (
        f"[ivy-{mode}] Session folder lookup (lib.hook_utils.resolve_log_dir) FAILED; its stand-in "
        f"is the folder {session_dir}: {_SHIM_LAST_LINE}"
    ) in lines
    assert f"[ivy-{mode}] {_SHIM_TRACEBACK[1]}" in lines
    assert f"[ivy-{mode}] {_SHIM_LAST_LINE}" in lines
    assert not any("bash fallback" in line for line in lines)
    assert not (tmp_path / "obs").exists()


def test_a_failure_before_the_log_opens_is_written_after_the_lines_before_it(tmp_path):
    """The failure line and its error output are held with the first lines, in the order logged."""
    shim = tmp_path / "shim"
    _failing_python(shim)

    _run(tmp_path, path=f"{shim}:/usr/bin:/bin", observability_dir=tmp_path / "obs")

    session_dir = tmp_path / "ws" / ".observability" / "sessions" / _SESSION
    lines = _only_log(session_dir).read_text().splitlines()
    early = _early_lines(tmp_path)
    assert lines[: len(early)] == early
    assert lines[len(early)].startswith("[ivy-mcp] Session folder lookup (lib.hook_utils.resolve_log_dir) FAILED")
    assert lines[len(early) + 1 : len(early) + 1 + len(_SHIM_TRACEBACK)] == [
        f"[ivy-mcp] {line}" for line in _SHIM_TRACEBACK
    ]


def test_a_failed_call_with_no_error_output_names_its_exit_status(tmp_path):
    shim = tmp_path / "shim"
    _shim(shim, "python3", "exit 3\n")

    _run(tmp_path, path=f"{shim}:/usr/bin:/bin", observability_dir=tmp_path / "obs")

    session_dir = tmp_path / "ws" / ".observability" / "sessions" / _SESSION
    text = _only_log(session_dir).read_text()
    assert (
        f"FAILED; its stand-in is the folder {session_dir}: python3 exited with status 3\n"
    ) in text


def test_a_failed_call_whose_error_output_cannot_be_kept_says_so(tmp_path):
    shim = tmp_path / "shim"
    _failing_python(shim)

    _run(tmp_path, path=f"{shim}:/usr/bin:/bin", observability_dir=tmp_path / "obs",
         extra_env={"TMPDIR": str(tmp_path / "no-such-directory")})

    session_dir = tmp_path / "ws" / ".observability" / "sessions" / _SESSION
    text = _only_log(session_dir).read_text()
    assert (
        f"FAILED; its stand-in is the folder {session_dir}: python3 exited with status 1; its error "
        "output was lost: no temporary file could be made\n"
    ) in text


def test_a_call_that_answers_keeps_its_error_output_out_of_the_log(tmp_path):
    """Only a failed call's error output is logged; a call that exits 0 has answered."""
    real = shutil.which("python3", path="/usr/bin:/bin")
    assert real, "precondition: a python3 the launcher's resolvers can run"
    shim = tmp_path / "shim"
    _shim(shim, "python3", f'"{real}" "$@"\nstatus=$?\necho "noise from an answer" >&2\nexit $status\n')

    _run(tmp_path, path=f"{shim}:/usr/bin:/bin", observability_dir=tmp_path / "obs", session_id=None,
         extra_env={"CLAUDE_SESSION_ID": "answered-1"})

    text = _only_log(tmp_path / "obs" / "sessions" / "answered-1").read_text()
    assert "Session id resolved: answered-1" in text
    assert "noise from an answer" not in text
    assert "FAILED" not in text


# --- The session id (journal map ticket 11, landed by 19) ---


def test_an_inherited_id_is_used_and_its_source_named(tmp_path):
    """A launcher spawned with IVY_SESSION_ID passes it down unchanged."""
    _run(tmp_path, path="/usr/bin:/bin", observability_dir=tmp_path / "obs")

    log = _only_log(tmp_path / "obs" / "sessions" / _SESSION)
    assert f"Session id resolved: {_SESSION} (source: IVY_SESSION_ID)" in log.read_text()


def test_a_delegated_id_logs_the_source_the_python_resolver_named(tmp_path):
    """With no IVY_SESSION_ID the Python resolver decides, in the written order.

    Until 19 this path ran a bash list of its own (CLAUDE_SESSION_ID first,
    IVY_SESSION_ID last -- a different order) when the delegation failed,
    and the log named no source at all.
    """
    _run(
        tmp_path,
        path="/usr/bin:/bin",
        observability_dir=tmp_path / "obs",
        session_id=None,
        extra_env={"CLAUDE_SESSION_ID": "delegated-1"},
    )

    log = _only_log(tmp_path / "obs" / "sessions" / "delegated-1")
    text = log.read_text()
    assert "Session id resolved: delegated-1 (source: CLAUDE_SESSION_ID)" in text
    assert "Session registered: delegated-1" in text


def test_no_source_creates_no_session_directory_at_all(tmp_path):
    """Ruling 4: unresolved means no directory -- not ``sessions/unknown/``.

    Until 19 ``resolve_session_id`` echoed the literal ``unknown`` when
    nothing resolved, the launcher's non-empty check accepted it as an id,
    and every such launch created and wrote into ``sessions/unknown/``.
    """
    _run(tmp_path, path="/usr/bin:/bin", observability_dir=tmp_path / "obs", session_id=None)

    text = _default_log(tmp_path).read_text()
    assert "Session id unresolved; no session directory will be created" in text
    assert "Session tag is 'unknown'; skipping heartbeat registration" in text
    assert "Session id resolved" not in text
    assert not (tmp_path / "obs").exists()
    assert not (tmp_path / "ws" / ".observability").exists()


def test_the_literal_unknown_in_the_environment_is_not_an_id(tmp_path):
    _run(
        tmp_path,
        path="/usr/bin:/bin",
        observability_dir=tmp_path / "obs",
        session_id="unknown",
    )

    assert "Session id unresolved" in _default_log(tmp_path).read_text()
    assert not (tmp_path / "obs").exists()


def test_the_heartbeat_is_kept_after_the_launcher_exits(tmp_path):
    """The heartbeat is one file in the session's folder, and the launcher's exit leaves it.

    The ``exec`` fails here (no ``uvx``), so the EXIT trap runs: it removes the launcher's own PID
    file and nothing else.
    """
    folder = tmp_path / "obs" / "sessions" / _SESSION

    _run(tmp_path, path="/usr/bin:/bin", observability_dir=tmp_path / "obs")

    text = _only_log(folder).read_text()
    assert "exec: uvx: not found" in text, "precondition: the exec failed, so the EXIT trap ran"
    assert (folder / "heartbeat").is_file()
    assert not list(folder.glob("*.pid")), "the trap removes the launcher's own PID file"
    assert f"Session registered: {_SESSION} (workspace=" in text
    assert f"; heartbeat {folder / 'heartbeat'}\n" in text


# --- The PID file is written in the Session folder as soon as the folder is known ---

_OWN_PID_FILE = re.compile(rf"^mcp-[0-9a-f]{{12}}-{re.escape(_SESSION)}-\d+\.pid$")


def _shim(directory: Path, name: str, body: str) -> None:
    directory.mkdir(exist_ok=True)
    (directory / name).write_text("#!/bin/sh\n" + body)
    (directory / name).chmod(0o755)


# What ``_failing_python``'s python3 writes to its error output before it exits 1.
_SHIM_TRACEBACK = [
    "Traceback (most recent call last):",
    '  File "<string>", line 1, in <module>',
    "RuntimeError: the shim refuses",
]
_SHIM_LAST_LINE = _SHIM_TRACEBACK[-1]


def _failing_python(directory: Path) -> None:
    """A ``python3`` that fails every call, with a traceback on its error output."""
    echoes = "".join(f"echo '{line}' >&2\n" for line in _SHIM_TRACEBACK)
    _shim(directory, "python3", echoes + "exit 1\n")


def test_a_failed_session_lookup_runs_unresolved_and_says_why(tmp_path):
    shim = tmp_path / "shim"
    _failing_python(shim)

    _run(tmp_path, path=f"{shim}:/usr/bin:/bin", observability_dir=tmp_path / "obs", session_id=None)

    lines = _default_log(tmp_path).read_text().splitlines()
    assert (
        "[ivy-mcp] Session id lookup (lib.hook_utils.session) FAILED; its stand-in is no id, "
        f"so the launch runs unresolved: {_SHIM_LAST_LINE}"
    ) in lines
    assert f"[ivy-mcp] {_SHIM_TRACEBACK[0]}" in lines
    assert "[ivy-mcp] Session id unresolved; no session directory will be created" in lines
    assert not (tmp_path / "obs").exists()


def test_an_unresolved_answer_is_not_a_failed_call(tmp_path):
    """The resolver answering that nothing resolves is an answer: no failure line."""
    _run(tmp_path, path="/usr/bin:/bin", observability_dir=tmp_path / "obs", session_id=None)

    text = _default_log(tmp_path).read_text()
    assert "Session id unresolved" in text
    assert "FAILED" not in text


def _plugin_copy_with_a_broken_session_module(tmp_path: Path) -> Path:
    """A plugin root whose session module does not import; the launcher reads it as its own."""
    copy = tmp_path / "plugin"
    shutil.copytree(PLUGIN_ROOT / "hooks" / "scripts", copy / "hooks" / "scripts",
                    ignore=shutil.ignore_patterns("__pycache__"))
    session = copy / "hooks" / "scripts" / "lib" / "hook_utils" / "session.py"
    session.write_text(session.read_text() + "\n\ndef (:\n")
    return copy


def test_a_session_module_that_does_not_import_is_a_failed_call(tmp_path):
    copy = _plugin_copy_with_a_broken_session_module(tmp_path)

    _run(tmp_path, path="/usr/bin:/bin", observability_dir=tmp_path / "obs", session_id=None,
         extra_env={"CLAUDE_PLUGIN_ROOT": str(copy), "CLAUDE_SESSION_ID": "broken-1"})

    lines = _default_log(tmp_path).read_text().splitlines()
    failure = [line for line in lines if "Session id lookup (lib.hook_utils.session) FAILED" in line]
    assert len(failure) == 1, lines
    assert failure[0].endswith("SyntaxError: invalid syntax"), failure
    assert "[ivy-mcp] SyntaxError: invalid syntax" in lines


def test_an_apostrophe_in_the_plugin_path_is_a_failed_call(tmp_path):
    """The path is spliced into the Python source, so a quote in it breaks every call."""
    quoted = tmp_path / "o'brien"
    quoted.symlink_to(PLUGIN_ROOT)

    _run(tmp_path, path="/usr/bin:/bin", observability_dir=tmp_path / "obs",
         extra_env={"CLAUDE_PLUGIN_ROOT": str(quoted)})

    session_dir = tmp_path / "ws" / ".observability" / "sessions" / _SESSION
    lines = _only_log(session_dir).read_text().splitlines()
    failure = [line for line in lines if "Session folder lookup (lib.hook_utils.resolve_log_dir) FAILED" in line]
    assert len(failure) == 1, lines
    assert "SyntaxError" in failure[0]


def test_an_lsp_launch_is_joined_to_its_claude_session_by_the_parents_record(tmp_path):
    """Statusline Repair 61. Claude Code hands an ``lspServers`` child no session variable, so the
    ``.lsp.json`` LSP fell back to the shared hint and its log was refused as borrowed. Its parent is
    the Claude Code process, whose own record ``<config dir>/sessions/<pid>.json`` names the session.

    Here the launcher's parent is this test process: its record sits under the run's ``HOME``, and a
    ``ps`` shim reports the start time the record carries, as the real ``ps`` does in UTC.
    """
    started = "Mon Oct  5 10:12:49 2026"
    me = os.getpid()
    sessions = tmp_path / "home" / ".claude" / "sessions"
    sessions.mkdir(parents=True)
    (sessions / f"{me}.json").write_text(
        json.dumps({"pid": me, "sessionId": "joined-1", "procStart": started})
    )
    shim = tmp_path / "shim"
    _shim(
        shim,
        "ps",
        f'if [ "$2" = "lstart=" ]; then [ "$4" = "{me}" ] && echo "{started}" && exit 0; exit 1; fi\n'
        'case "$2" in "$PPID") exit 0 ;; esac\nexit 1\n',
    )

    _run(
        tmp_path,
        path=f"{shim}:/usr/bin:/bin",
        observability_dir=tmp_path / "obs",
        session_id=None,
        mode="lsp",
    )

    text = _only_log(tmp_path / "obs" / "sessions" / "joined-1", "lsp").read_text()
    assert "Session id resolved: joined-1 (source: claude session record)" in text


# --- The Language Server's pointer ---
#
# A /clear starts a new session inside the same Claude Code process, and the Language Server it
# started keeps logging into the earlier session's folder. The launcher leaves that process a
# pointer to its log, only in lsp mode and only when Claude Code's record named the session.

_STARTED = "Mon Oct  5 10:12:49 2026"


def _record_launch(
    tmp_path: Path,
    mode: str,
    session_id: str | None = None,
    extra_env: dict[str, str] | None = None,
) -> Path:
    """Run a launch whose parent's record names ``joined-1``, as the join test above does.

    ``session_id`` is handed down as ``IVY_SESSION_ID`` when given, and ``extra_env`` beside it;
    either source is taken before the record.

    Returns:
        The session's folder.
    """
    me = os.getpid()
    sessions = tmp_path / "home" / ".claude" / "sessions"
    sessions.mkdir(parents=True, exist_ok=True)
    (sessions / f"{me}.json").write_text(
        json.dumps({"pid": me, "sessionId": "joined-1", "procStart": _STARTED})
    )
    shim = tmp_path / "shim"
    _shim(
        shim,
        "ps",
        f'if [ "$2" = "lstart=" ]; then [ "$4" = "{me}" ] && echo "{_STARTED}" && exit 0; exit 1; fi\n'
        'case "$2" in "$PPID") exit 0 ;; esac\nexit 1\n',
    )
    _run(
        tmp_path,
        path=f"{shim}:/usr/bin:/bin",
        observability_dir=tmp_path / "obs",
        session_id=session_id,
        extra_env=extra_env,
        mode=mode,
    )
    return tmp_path / "obs" / "sessions" / (
        session_id or (extra_env or {}).get("CLAUDE_CODE_SESSION_ID") or "joined-1"
    )


def _pointers(tmp_path: Path) -> list[Path]:
    run = tmp_path / "run"
    return sorted(run.glob("*.pointer")) if run.is_dir() else []


def test_an_lsp_launch_named_by_the_record_leaves_its_process_a_pointer_to_its_log(
    tmp_path, monkeypatch
):
    """The pointer holds the record's start and the log's path, under the name the hooks build."""
    log = _only_log(_record_launch(tmp_path, "lsp"), "lsp")
    text = log.read_text()
    digest = re.search(r"workspace=([0-9a-f]{12})", text).group(1)
    monkeypatch.setenv("IVY_LSP_RUNTIME_DIR", str(tmp_path / "run"))
    expected = lsp_pointer_path(digest, os.getpid())
    assert _pointers(tmp_path) == [expected]
    lines = expected.read_text().splitlines()
    assert lines[0] == f"procStart={' '.join(_STARTED.split())}"
    assert lines[1].startswith("log=")
    assert Path(lines[1][len("log="):]).resolve() == log.resolve()
    assert f"Language Server pointer for Claude Code process {os.getpid()} written: " in text


def test_an_mcp_launch_leaves_no_pointer(tmp_path):
    _record_launch(tmp_path, "mcp")
    assert _pointers(tmp_path) == []


def test_an_lsp_launch_with_an_inherited_id_leaves_no_pointer(tmp_path):
    """The record did not name the session, even where one exists, so no pointer is written."""
    folder = _record_launch(tmp_path, "lsp", session_id=_SESSION)
    assert "(source: IVY_SESSION_ID)" in _only_log(folder, "lsp").read_text()
    assert _pointers(tmp_path) == []


def test_an_id_from_claude_codes_variable_leaves_no_pointer_beside_a_valid_record(tmp_path):
    """The resolver took the id from an environment variable, not from the record, so a reader
    has no start to match it by, whatever the record of the parent says.
    """
    folder = _record_launch(tmp_path, "lsp", extra_env={"CLAUDE_CODE_SESSION_ID": "env-1"})
    assert "(source: CLAUDE_CODE_SESSION_ID)" in _only_log(folder, "lsp").read_text()
    assert _pointers(tmp_path) == []


def test_an_unresolved_lsp_launch_leaves_no_pointer(tmp_path):
    _run(tmp_path, path="/usr/bin:/bin", observability_dir=tmp_path / "obs", session_id=None, mode="lsp")
    assert _pointers(tmp_path) == []


def test_the_pointers_directory_defaults_to_the_engines_runtime_directory(monkeypatch):
    """The launcher and the hooks fall back to the same directory the engine's ``runtime_dir`` does."""
    script = (PLUGIN_ROOT / "scripts" / "workspace-common.sh").read_text()
    assert '"${IVY_LSP_RUNTIME_DIR:-/tmp}"' in script
    monkeypatch.delenv("IVY_LSP_RUNTIME_DIR", raising=False)
    assert lsp_pointer_path("468dbde5ba31", 4242) == Path("/tmp/ivy-lsp-468dbde5ba31-4242.pointer")


def test_the_pid_file_is_in_the_session_folder_before_the_next_python_call(tmp_path):
    """The startup wait's grace watches for this session's log OR PID file.

    The PID file is written in the Session folder right after the call that names the folder,
    before the launcher's log opens and before the python calls that choose the ivy-lsp source and
    pin the engine. No external command runs between the write and the log's opening, so a shim
    cannot observe that step alone; a ``python3`` shim records the folder at every call, and the
    first call after the folder lookup -- the engine pin's export, run here on a scratch engine
    tree -- already sees the file.
    """
    real = shutil.which("python3", path="/usr/bin:/bin")
    assert real, "precondition: a python3 the launcher's resolvers can run"
    repo = _engine_repo(tmp_path, _COMMITTED_INIT)
    folder = tmp_path / "obs" / "sessions" / _SESSION
    record = tmp_path / "python3-calls.txt"
    shim = tmp_path / "shim"
    _shim(
        shim,
        "python3",
        f'{{ printf "CALL %s\\n" "$*"; ls "{folder}" 2>/dev/null; }} >> "{record}"\n'
        f'exec "{real}" "$@"\n',
    )
    _shim(shim, "uvx", "exit 0\n")

    _run(
        tmp_path,
        path=f"{shim}:/usr/bin:/bin",
        observability_dir=tmp_path / "obs",
        extra_env={"IVY_LSP_DEV_ROOT": str(repo)},
    )

    calls = record.read_text().split("CALL ")[1:]
    lookup = next((i for i, call in enumerate(calls) if "resolve_log_dir" in call), None)
    assert lookup is not None, f"precondition: the folder lookup ran through the shim: {calls}"
    assert not any(_OWN_PID_FILE.match(name) for name in calls[lookup].splitlines()[1:])
    assert len(calls) > lookup + 1, f"precondition: a python call follows the lookup: {calls}"
    listed = calls[lookup + 1].splitlines()[1:]
    assert any(_OWN_PID_FILE.match(name) for name in listed), listed


def test_a_blind_ps_does_not_delete_the_launchers_own_pid_file(tmp_path):
    """The stale-PID sweep's second loop removes any PID file whose ``ps -p`` fails.

    With the PID file written before the sweep (ticket 27), a ``ps`` that cannot run -- refused
    by a sandbox, or missing -- would make that loop delete the launcher's own file. The loop
    skips ``$$`` as the first one always did. A ``uvx`` shim records the directory at ``exec``.
    Since ticket 46 a blind ``ps`` stands the whole sweep down before either loop runs
    (``test_a_blind_ps_stands_the_whole_sweep_down``); the skip stays.
    """
    record = tmp_path / "at-exec.txt"
    shim = tmp_path / "shim"
    _shim(shim, "ps", "exit 1\n")
    _shim(shim, "uvx", f'ls "{tmp_path / "obs" / "sessions" / _SESSION}" > "{record}"\n')

    _run(tmp_path, path=f"{shim}:/usr/bin:/bin", observability_dir=tmp_path / "obs")

    assert record.is_file(), "precondition: the launcher reached its exec"
    listed = record.read_text().splitlines()
    assert any(_OWN_PID_FILE.match(name) for name in listed), listed


# --- The stale-PID sweep (Statusline Repair ticket 46) ---
#
# Every PID seeded below is above any real PID (macOS ends at 99 999, Linux's pid_max at
# 4 194 304), so a SIGTERM the launcher sends reaches nothing. The cases read the launcher's
# decision from its "Killing stale" log line and from which files survive, never from a kill.

_KILL_LINE = re.compile(r"Killing stale (?:mcp|lsp) server for this session \(PID=(\d+)\)")
_STAND_DOWN = "ps unavailable; stale PID sweep skipped, PID files left in place"


def _ps_shim(directory: Path, *, sees: bool, alive: tuple[int, ...] = ()) -> None:
    """A ``ps`` that answers ``ps -p <pid>`` from a fixed list, so no case reads the real one.

    The real ``ps`` is refused in the Bash sandbox (the suite's 13 ``ps`` rows). ``sees=False`` is
    a blind ``ps``: every call fails. Otherwise the launcher -- the shim's parent, ``$$`` in the
    launcher -- and the listed PIDs are alive, and every other PID is dead.
    """
    if not sees:
        _shim(directory, "ps", "exit 1\n")
        return
    pids = "|".join(['"$PPID"', *(str(pid) for pid in alive)])
    _shim(directory, "ps", f'case "$2" in {pids}) exit 0 ;; esac\nexit 1\n')


def _launcher_hash(tmp_path: Path, mode: str) -> str:
    """The workspace hash this launcher names its PID files with, read from its own log.

    Learned from a first run, never recomputed: ticket 32 found a placeholder hash in a seed made a
    whole class of assertions pass for the wrong reason. That run's ``exec`` fails (no ``uvx``), so
    its EXIT trap removes its own PID file, and it has an observability root of its own, which no
    later run of the test reads.
    """
    probe = tmp_path / "obs-probe"
    _run(tmp_path, path="/usr/bin:/bin", observability_dir=probe, mode=mode)
    folder = probe / "sessions" / _SESSION
    text = _only_log(folder, mode).read_text()
    registered = rf"Session registered: {re.escape(_SESSION)} \(workspace=([0-9a-f]{{12}})\)"
    found = re.search(registered, text)
    assert found, f"precondition: the launcher registered its session: {text}"
    assert not list(folder.glob("*.pid")), "precondition: the first run left no PID file"
    return found.group(1)


def _folder(tmp_path: Path, sid: str = _SESSION) -> Path:
    """The Session folder of ``sid`` under the observability root a ``_sweep`` run uses."""
    return tmp_path / "obs" / "sessions" / sid


def _seed(tmp_path: Path, seeds: dict[str, int], sid: str = _SESSION) -> None:
    """Write each PID file as the launcher does: the PID alone, in ``sid``'s Session folder."""
    folder = _folder(tmp_path, sid)
    folder.mkdir(parents=True, exist_ok=True)
    for name, pid in seeds.items():
        (folder / name).write_text(f"{pid}\n")


def _sweep(
    tmp_path: Path,
    *,
    mode: str,
    sees: bool,
    alive: tuple[int, ...] = (),
    session_id: str | None = _SESSION,
    folder_id: str | None = None,
) -> tuple[str, list[str]]:
    """Run the launcher on the ``ps`` shim; return its log and its Session folder at ``exec``.

    ``session_id`` is the id the launcher inherits. With ``None`` or the literal ``unknown`` it
    resolves no session: unless ``folder_id`` names the folder its log goes to (an id borrowed
    from the hint), its log is the one file a launch with no session writes and the listing is
    empty.
    """
    if folder_id is None and session_id not in (None, "unknown"):
        folder_id = session_id
    record = tmp_path / "at-exec.txt"
    shim = tmp_path / "shim"
    _ps_shim(shim, sees=sees, alive=alive)
    if folder_id is None:
        _shim(shim, "uvx", f': > "{record}"\n')
    else:
        _shim(shim, "uvx", f'ls "{_folder(tmp_path, folder_id)}" > "{record}"\n')

    _run(
        tmp_path,
        path=f"{shim}:/usr/bin:/bin",
        observability_dir=tmp_path / "obs",
        session_id=session_id,
        mode=mode,
    )

    assert record.is_file(), "precondition: the launcher reached its exec"
    if folder_id is None:
        log = _default_log(tmp_path, mode).read_text()
    else:
        log = _only_log(_folder(tmp_path, folder_id), mode).read_text()
    return log, record.read_text().splitlines()


def test_the_kill_matches_exactly_the_names_own_pid_file_owns(tmp_path):
    """The restart kill takes a PID file by its whole name, the rule ``own_pid_file`` holds.

    It globbed ``<mode>-<hash>-<sid>-*.pid``, so a peer whose id extends this one on the right
    (``<sid>-x``, ``<sid>-5``) matched, and relaunching this session's server ended the peer's --
    ticket 32's site 1, mirrored. Every seed carries the launcher's own hash and is alive by the
    shim, so the name alone decides. The launcher keeps a bash copy of the rule (it covers ``lsp``
    as well, and only its own workspace); this pins the copy to ``own_pid_file`` on ``mcp`` names.
    Every seed sits in this session's own folder, the one folder the kill reads.
    """
    digest = _launcher_hash(tmp_path, "mcp")
    seeds = {
        f"mcp-{digest}-{_SESSION}-9000001.pid": 9_000_001,  # this session's older server
        f"mcp-{digest}-{_SESSION}-x-9000002.pid": 9_000_002,  # a peer extending the id
        f"mcp-{digest}-{_SESSION}-5-9000003.pid": 9_000_003,  # ... by a digit run
        f"mcp-{digest}-y-{_SESSION}-9000004.pid": 9_000_004,  # ... on the left
        f"mcp-{digest}-{_SESSION}-12a.pid": 9_000_005,  # not a PID after the id
    }
    _seed(tmp_path, seeds)

    log, at_exec = _sweep(tmp_path, mode="mcp", sees=True, alive=tuple(seeds.values()))

    owned = {name for name in seeds if own_pid_file(_SESSION).match(name)}
    assert owned == {f"mcp-{digest}-{_SESSION}-9000001.pid"}, "precondition: the rule's answer"
    assert {int(pid) for pid in _KILL_LINE.findall(log)} == {seeds[name] for name in owned}
    survivors = {name for name in seeds if (_folder(tmp_path) / name).exists()}
    assert survivors == set(seeds) - owned
    assert any(_OWN_PID_FILE.match(name) for name in at_exec), at_exec


def test_an_lsp_launch_spares_a_peer_whose_id_extends_this_one(tmp_path):
    """The whole-name rule in ``lsp`` mode, which ``own_pid_file`` (``mcp-`` only) does not cover."""
    digest = _launcher_hash(tmp_path, "lsp")
    own_older = f"lsp-{digest}-{_SESSION}-9000001.pid"
    peer = f"lsp-{digest}-{_SESSION}-x-9000002.pid"
    _seed(tmp_path, {own_older: 9_000_001, peer: 9_000_002})

    log, at_exec = _sweep(tmp_path, mode="lsp", sees=True, alive=(9_000_001, 9_000_002))

    assert [int(pid) for pid in _KILL_LINE.findall(log)] == [9_000_001]
    assert not (_folder(tmp_path) / own_older).exists()
    assert (_folder(tmp_path) / peer).exists()
    own = re.compile(rf"^lsp-{digest}-{re.escape(_SESSION)}-\d+\.pid$")
    assert any(own.match(name) for name in at_exec if name != own_older), at_exec


def test_a_blind_ps_stands_the_whole_sweep_down(tmp_path):
    """No PID file is deleted when ``ps`` cannot see this launcher (ticket 46, plan-time ruling P1).

    The dead-file loop read a ``ps`` that cannot run as death and unlinked every session's files;
    the kill loop unlinked this session's older files whatever ``ps`` said, without killing them.
    Either leaves a live server untracked. Hook-review 34's ruling 2 for the SessionEnd hook
    (``cleanup/ivy-lsp.py``), applied here: one ``ps -p $$`` probe, and on failure no delete at all.
    """
    digest = _launcher_hash(tmp_path, "mcp")
    foreign = f"mcp-{digest}-other-9000004.pid"
    own_older = f"mcp-{digest}-{_SESSION}-9000005.pid"
    _seed(tmp_path, {foreign: 9_000_004}, sid="other")
    _seed(tmp_path, {own_older: 9_000_005})

    log, at_exec = _sweep(tmp_path, mode="mcp", sees=False)

    assert (_folder(tmp_path, "other") / foreign).exists()
    assert (_folder(tmp_path) / own_older).exists()
    assert not _KILL_LINE.findall(log)
    assert _STAND_DOWN in log
    assert any(_OWN_PID_FILE.match(name) for name in at_exec if name != own_older), at_exec


def test_a_seeing_ps_removes_this_roots_dead_files_from_every_session_folder(tmp_path):
    """With a ``ps`` that sees, the dead-file loop collects this root's dead files in any folder.

    It reads every Session folder beside this session's, under the same sessions directory, and
    takes only a file of this root's hash: a dead file of another root's hash is left for a session
    of that root, and a live file of this root is kept. The control for the stand-down: it must
    not fire when ``ps`` works.
    """
    digest = _launcher_hash(tmp_path, "mcp")
    dead = f"mcp-{digest}-other-9000006.pid"
    live = f"mcp-{digest}-other2-9000007.pid"
    other_root = "mcp-000000000000-other-9000008.pid"
    _seed(tmp_path, {dead: 9_000_006, other_root: 9_000_008}, sid="other")
    _seed(tmp_path, {live: 9_000_007}, sid="other2")

    log, at_exec = _sweep(tmp_path, mode="mcp", sees=True, alive=(9_000_007,))

    assert not (_folder(tmp_path, "other") / dead).exists()
    assert (_folder(tmp_path, "other") / other_root).exists()
    assert (_folder(tmp_path, "other2") / live).exists()
    assert _STAND_DOWN not in log
    assert any(_OWN_PID_FILE.match(name) for name in at_exec), at_exec


# --- A launcher whose tag is ``unknown`` ---
#
# A launcher that resolved no session id carries the tag ``unknown``, which it shares with every
# other launcher of the workspace that resolved none either; a launcher whose id came from the
# shared hint carries it too (below). A file under that tag could not be told from another such
# launch's, so the launcher writes no PID file and no heartbeat, ends no older server and removes
# no dead file: the SessionStart sweep collects those.

_NO_KILL = (
    "Session tag is 'unknown'; no older server is ended and no PID file is swept, every launch "
    "without an id of its own shares this tag"
)
_NO_HEARTBEAT = "Session tag is 'unknown'; skipping heartbeat registration"


def _pid_files_and_heartbeats(obs: Path) -> list[str]:
    """Every PID file and heartbeat under an observability root, relative to it."""
    if not obs.is_dir():
        return []
    return sorted(
        str(path.relative_to(obs))
        for path in obs.rglob("*")
        if path.suffix == ".pid" or path.name == "heartbeat"
    )


@pytest.mark.parametrize("mode", ["mcp", "lsp"])
@pytest.mark.parametrize("inherited", [None, "unknown"], ids=["no-id", "the-literal-unknown"])
def test_an_unresolved_launch_ends_no_older_server(tmp_path, mode, inherited):
    """A launcher with no session id leaves a live server of this workspace alone.

    The seed is another session's server of this root, in that session's folder, alive by the
    shim. The launch has no folder of its own and writes no PID file anywhere.
    """
    digest = _launcher_hash(tmp_path, mode)
    peer = f"{mode}-{digest}-peer-9000001.pid"
    _seed(tmp_path, {peer: 9_000_001}, sid="peer")

    log, _at_exec = _sweep(tmp_path, mode=mode, sees=True, alive=(9_000_001,), session_id=inherited)

    assert not _KILL_LINE.findall(log)
    assert _pid_files_and_heartbeats(tmp_path / "obs") == [f"sessions/peer/{peer}"]
    assert _NO_KILL in log


# --- A launcher whose id came from the shared hint ---
#
# With no session variable and no record of its parent, the resolver falls back to the hint file
# that SessionStart writes per workspace. It names whichever session started there last, so its id
# is not this launch's to claim. As a PID tag it let this launch end that session's live server, and
# let that session's own restart end this one. The id still names the log folder; the PID file and
# the heartbeat take the shared ``unknown`` tag, so neither is written.
#
# The hint lives in the engine's runtime directory, which ``_environment`` redirects into the
# test's own directory. The name hashes this test's own workspace.

_BORROWED = "peer-b"
_BORROWED_LINE = (
    f"Session id {_BORROWED} came from the shared hint file, which names the last session to start "
    "in this workspace; it names the log folder only, and no PID file or heartbeat is written under it"
)


def _borrow(tmp_path: Path, digest: str) -> None:
    """Leave the shared hint naming ``_BORROWED`` for the workspace whose hash is ``digest``."""
    run = tmp_path / "run"
    run.mkdir(exist_ok=True)
    (run / f"ivy-session-{digest}.id").write_text(f"{_BORROWED}\n")


@pytest.mark.parametrize("mode", ["mcp", "lsp"])
def test_a_launch_whose_id_came_from_the_hint_neither_ends_nor_names_that_sessions_server(
    tmp_path, mode
):
    """The hint's session keeps its live server, and this launch writes nothing in its folder.

    The seed is that session's server, alive by the shim, in that session's own folder: the folder
    this launch's log goes to. Its name is the one the whole-name rule takes for the hint's id, so
    the launcher ended it while the id was its tag; and a PID file or heartbeat this launch wrote
    there would be read as that session's.
    """
    digest = _launcher_hash(tmp_path, mode)
    peer = f"{mode}-{digest}-{_BORROWED}-9000001.pid"
    _seed(tmp_path, {peer: 9_000_001}, sid=_BORROWED)
    _borrow(tmp_path, digest)

    log, at_exec = _sweep(
        tmp_path,
        mode=mode,
        sees=True,
        alive=(9_000_001,),
        session_id=None,
        folder_id=_BORROWED,
    )

    assert f"Session id resolved: {_BORROWED} (source: session file)" in log, (
        f"precondition: the id came from the hint: {log}"
    )
    assert not _KILL_LINE.findall(log)
    assert [name for name in at_exec if name.endswith(".pid")] == [peer]
    assert "heartbeat" not in at_exec
    assert _pid_files_and_heartbeats(tmp_path / "obs") == [f"sessions/{_BORROWED}/{peer}"]
    assert _BORROWED_LINE in log
    assert _NO_KILL in log
    assert _NO_HEARTBEAT in log
    assert not list((tmp_path / "run").glob("*.pointer"))


@pytest.mark.parametrize("source", ["no-id", "the-literal-unknown", "borrowed"])
def test_an_unknown_launch_writes_no_pid_file_or_heartbeat_and_removes_nothing(tmp_path, source):
    """The tag spares dead files too: such a launch writes nothing and removes nothing.

    A dead file of this root and a dead file of another root sit in a session's folder beside the
    one a borrowed id names, where the dead-file loop of a launch with an id of its own would look.
    """
    digest = _launcher_hash(tmp_path, "mcp")
    dead_peer = f"mcp-{digest}-peer-9000002.pid"
    dead_other_root = "mcp-000000000000-other-9000003.pid"
    _seed(tmp_path, {dead_peer: 9_000_002, dead_other_root: 9_000_003}, sid="peer")
    before = _pid_files_and_heartbeats(tmp_path / "obs")
    if source == "borrowed":
        _borrow(tmp_path, digest)

    log, at_exec = _sweep(
        tmp_path,
        mode="mcp",
        sees=True,
        session_id="unknown" if source == "the-literal-unknown" else None,
        folder_id=_BORROWED if source == "borrowed" else None,
    )

    assert _pid_files_and_heartbeats(tmp_path / "obs") == before
    assert not [name for name in at_exec if name.endswith(".pid") or name == "heartbeat"]
    assert not _KILL_LINE.findall(log)
    assert _STAND_DOWN not in log
    assert _NO_KILL in log
    assert _NO_HEARTBEAT in log


@pytest.mark.parametrize("source", ["no-id", "the-literal-unknown", "borrowed"])
def test_an_inherited_pid_file_path_never_reaches_the_server_of_an_unknown_launch(
    tmp_path, source
):
    """An inherited ``IVY_PID_FILE`` names another process's file, which the engine would rewrite.

    A launch tagged ``unknown`` writes no PID file of its own, so its server is handed none.
    """
    inherited = tmp_path / "another-process.pid"
    inherited.write_text("9000001\n")
    if source == "borrowed":
        _borrow(tmp_path, _launcher_hash(tmp_path, "mcp"))
    shim, record = _env_at_exec(tmp_path)
    _ps_shim(shim, sees=True)

    _run(
        tmp_path,
        path=f"{shim}:/usr/bin:/bin",
        observability_dir=tmp_path / "obs",
        session_id="unknown" if source == "the-literal-unknown" else None,
        extra_env={"IVY_PID_FILE": str(inherited)},
    )

    assert record.is_file(), "precondition: the launcher reached its exec"
    if source == "borrowed":
        log = _only_log(_folder(tmp_path, _BORROWED)).read_text()
        assert "(source: session file)" in log, f"precondition: the id came from the hint: {log}"
    assert _exported(record, "IVY_PID_FILE") is None
    assert inherited.read_text() == "9000001\n"


def test_a_launch_with_its_own_id_hands_the_server_its_own_pid_file(tmp_path):
    """The ``IVY_PID_FILE`` the server is handed names this launch's file in its Session folder.

    An inherited value is replaced. The ``exec`` succeeds here, so no trap removes the file.
    """
    inherited = tmp_path / "another-process.pid"
    shim, record = _env_at_exec(tmp_path)
    _ps_shim(shim, sees=True)

    _run(
        tmp_path,
        path=f"{shim}:/usr/bin:/bin",
        observability_dir=tmp_path / "obs",
        extra_env={"IVY_PID_FILE": str(inherited)},
    )

    assert record.is_file(), "precondition: the launcher reached its exec"
    handed = _exported(record, "IVY_PID_FILE")
    assert handed is not None
    assert Path(handed).parent == _folder(tmp_path)
    assert _OWN_PID_FILE.match(Path(handed).name), handed
    assert Path(handed).is_file()
    assert not inherited.exists()


# --- The workspace hash in a PID file's name ---
#
# The hooks' readers find a root's PID files by ``root_workspace_hash``, which hashes the root's
# real path with no trailing slash. The launcher must name its files with that same hash however
# the root was spelled when it was handed over.


def _hash_of_a_launch(tmp_path: Path, root: str) -> str:
    """The ``workspace=`` hash a launch handed ``root`` as ``IVY_WORKSPACE_ROOT`` logs."""
    _run(
        tmp_path,
        path="/usr/bin:/bin",
        observability_dir=tmp_path / "obs",
        extra_env={"IVY_WORKSPACE_ROOT": root},
    )
    text = _only_log(_folder(tmp_path)).read_text()
    found = re.search(r"\(workspace=([0-9a-f]{12})\)", text)
    assert found, f"precondition: the launcher registered its session: {text}"
    return found.group(1)


@pytest.mark.parametrize("spelling", ["plain", "trailing-slash", "through-a-link"])
def test_the_launchers_hash_is_the_readers_hash_for_one_root(tmp_path, spelling):
    """A root spelled any way the launcher may be handed it names one hash on both sides."""
    root = tmp_path / "ws"
    root.mkdir()
    link = tmp_path / "link"
    link.symlink_to(root, target_is_directory=True)
    given = {
        "plain": str(root),
        "trailing-slash": f"{root}/",
        "through-a-link": str(link),
    }[spelling]

    assert _hash_of_a_launch(tmp_path, given) == root_workspace_hash(given)


# --- The launcher's first lines and its one log ---
#
# The launcher logs before it knows which session it serves. It keeps those lines until the path
# of its log is final and writes them first, so a launch leaves one log: the session's own, or
# one file in the launcher's log directory when no session resolves.


def _early_lines(tmp_path: Path, mode: str = "mcp") -> list[str]:
    """The lines a ``_run`` launch logs before it looks its session up, in the order logged."""
    lines = [f"[ivy-{mode}] Detected workspace: {tmp_path / 'ws'} (type=standalone)"]
    if mode == "mcp":
        lines += [f"[ivy-{mode}] Include paths: <none>", f"[ivy-{mode}] Exclude paths: <none>"]
    return lines


def _own_files(directory: Path) -> list[Path]:
    """What a launch wrote in a directory itself: every entry that is not a link."""
    return sorted(entry for entry in directory.iterdir() if not entry.is_symlink())


def _env_at_exec(tmp_path: Path) -> tuple[Path, Path]:
    """A ``uvx`` that records its environment, so a run reaches the launcher's ``exec``."""
    record = tmp_path / "env-at-exec.txt"
    shim = tmp_path / "shim"
    _shim(shim, "uvx", f'env > "{record}"\n')
    return shim, record


def _exported(record: Path, name: str) -> str | None:
    """The value the server's environment carries for ``name``, or ``None`` when it is unset."""
    for line in record.read_text().splitlines():
        if line.startswith(f"{name}="):
            return line[len(name) + 1 :]
    return None


def test_a_resolved_session_gets_the_first_lines_and_the_log_directory_gets_nothing(tmp_path):
    """The lines logged before the session lookup open the session's own log, in the order logged."""
    obs = tmp_path / "obs"

    _run(tmp_path, path="/usr/bin:/bin", observability_dir=obs)

    lines = _only_log(obs / "sessions" / _SESSION).read_text().splitlines()
    early = _early_lines(tmp_path)
    assert lines[: len(early)] == early
    assert "Log files redirected to session dir" in lines[len(early)]
    assert _own_files(tmp_path / "logs") == []


def test_no_session_leaves_one_file_and_hands_the_engine_its_path(tmp_path):
    """With no session there is no folder, so the launcher's log directory holds the one log.

    The engine is handed that path: left to choose, it opens a second file in the temp directory.
    """
    shim, record = _env_at_exec(tmp_path)

    _run(
        tmp_path,
        path=f"{shim}:/usr/bin:/bin",
        observability_dir=tmp_path / "obs",
        session_id=None,
    )

    assert record.is_file(), "precondition: the launcher reached its exec"
    files = _own_files(tmp_path / "logs")
    assert len(files) == 1, files
    early = _early_lines(tmp_path)
    assert files[0].read_text().splitlines()[: len(early)] == early
    assert _exported(record, "IVY_LSP_LOG_FILE") == str(files[0])
    assert not (tmp_path / "obs").exists()


def test_an_inherited_log_path_receives_nothing_once_the_session_resolves(tmp_path):
    """An ``IVY_LSP_LOG_FILE`` the launcher inherits names the log of a launch with no session.

    With a session the log is the session's, so nothing may be left at the inherited path: a file
    holding only the first lines would be a second log for one launch.
    """
    inherited = tmp_path / "inherited.log"
    obs = tmp_path / "obs"

    _run(
        tmp_path,
        path="/usr/bin:/bin",
        observability_dir=obs,
        extra_env={"IVY_LSP_LOG_FILE": str(inherited)},
    )

    assert not inherited.exists()
    early = _early_lines(tmp_path)
    lines = _only_log(obs / "sessions" / _SESSION).read_text().splitlines()
    assert lines[: len(early)] == early


def test_an_inherited_log_path_is_the_one_file_when_no_session_resolves(tmp_path):
    """With no session the inherited path is the log, for the launcher and for the engine."""
    inherited = tmp_path / "inherited.log"
    shim, record = _env_at_exec(tmp_path)

    _run(
        tmp_path,
        path=f"{shim}:/usr/bin:/bin",
        observability_dir=tmp_path / "obs",
        session_id=None,
        extra_env={"IVY_LSP_LOG_FILE": str(inherited)},
    )

    assert record.is_file(), "precondition: the launcher reached its exec"
    text = inherited.read_text()
    early = _early_lines(tmp_path)
    assert text.splitlines()[: len(early)] == early
    assert "Session id unresolved" in text
    assert _own_files(tmp_path / "logs") == []
    assert _exported(record, "IVY_LSP_LOG_FILE") == str(inherited)


def test_a_launcher_that_fails_before_its_log_is_open_leaves_its_lines(tmp_path):
    """An exit before the path of the log is final still writes what was logged, to the one file.

    The Session folder cannot be created here, which ends the launcher after its session resolved
    and before it writes its PID file or opens that session's log.
    """
    blocker = tmp_path / "blocker"
    blocker.write_text("a file where the observability root should be\n")

    result = _run(tmp_path, path="/usr/bin:/bin", observability_dir=blocker / "obs")

    assert result.returncode != 0
    files = _own_files(tmp_path / "logs")
    assert len(files) == 1, files
    assert files[0].read_text().splitlines() == _early_lines(tmp_path)
    assert not list(tmp_path.rglob("*.pid"))


def test_a_term_during_the_session_lookup_leaves_the_first_lines(tmp_path):
    """A launcher ended by a signal while it looks its session up still leaves what it logged.

    A ``python3`` stand-in sends the signal from inside the lookup: it waits for this test to hand
    it the launcher's PID, sends ``TERM``, and answers nothing. No ``ps`` is involved.
    """
    real = shutil.which("python3", path="/usr/bin:/bin")
    assert real, "precondition: a python3 the launcher's resolvers can run"
    pid_file = tmp_path / "launcher.pid"
    shim = tmp_path / "shim"
    _shim(
        shim,
        "python3",
        'case "$*" in *resolve_session_id_with_source*)\n'
        f'    while [ ! -s "{pid_file}" ]; do sleep 0.05; done\n'
        f'    kill -TERM "$(cat "{pid_file}")"\n'
        "    sleep 0.3\n"
        "    exit 1 ;;\n"
        "esac\n"
        f'exec "{real}" "$@"\n',
    )
    workspace, env = _environment(
        tmp_path,
        path=f"{shim}:/usr/bin:/bin",
        observability_dir=tmp_path / "obs",
        session_id=None,
    )

    launcher = subprocess.Popen(
        ["bash", str(LAUNCHER), "--mode", "mcp"],
        cwd=str(workspace),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    staged = tmp_path / "launcher.pid.staged"
    staged.write_text(str(launcher.pid))
    staged.rename(pid_file)
    launcher.communicate(timeout=30)

    files = _own_files(tmp_path / "logs")
    assert len(files) == 1, files
    text = files[0].read_text()
    assert text.splitlines() == _early_lines(tmp_path)
    assert "Session id" not in text


@pytest.mark.parametrize("mode", ["mcp", "lsp"])
def test_no_latest_log_link_is_written(tmp_path, mode):
    """The launcher leaves no machine-wide pointer to "the newest log".

    Such a link names whichever server started last on the machine, so a reader that followed one
    read another session's log. A session's logs are found through its own folder.
    """
    _run(tmp_path, path="/usr/bin:/bin", observability_dir=tmp_path / "obs", mode=mode)

    assert _only_log(tmp_path / "obs" / "sessions" / _SESSION, mode).is_file()
    assert list((tmp_path / "logs").iterdir()) == []


# --- A launcher started outside any workspace ---
#
# With no workspace above the directory it starts in, the launcher's root is that directory: a
# last resort that marks nothing. The session's hooks start there too, resolve no root, and file
# their records in the temp fallback folder. The launcher files its log in that folder and hands
# the engine the folder's root, so one session keeps one folder and the start directory gains no
# ``.observability/`` of its own.


def _run_outside_any_workspace(
    tmp_path: Path, *, path: str, extra_env: dict[str, str] | None = None
) -> Path:
    """Run the launcher from a bare directory with no root handed to it; return that directory.

    ``TMPDIR`` is inside ``tmp_path``, so the temp fallback the run resolves is this test's own.
    """
    for sub in ("bare", "logs", "home", "tmp"):
        (tmp_path / sub).mkdir(exist_ok=True)
    bare = tmp_path / "bare"
    assert resolve_workspace_root(bare, {}) is None, "precondition: no workspace above the start"
    env = {
        "PATH": path,
        "HOME": str(tmp_path / "home"),
        "TMPDIR": str(tmp_path / "tmp"),
        "IVY_LSP_LOG_DIR": str(tmp_path / "logs"),
        "IVY_LSP_RUNTIME_DIR": str(tmp_path / "run"),
        "IVY_SESSION_ID": _SESSION,
    }
    if extra_env:
        env.update(extra_env)
    subprocess.run(
        ["bash", str(LAUNCHER), "--mode", "mcp"],
        capture_output=True,
        text=True,
        timeout=30,
        cwd=str(bare),
        env=env,
    )
    return bare


def _handed(record: Path, name: str) -> Path:
    """The path the server's environment carries for ``name``, resolved."""
    value = _exported(record, name)
    assert value is not None, f"the server's environment carries no {name}"
    return Path(value).resolve()


def test_outside_any_workspace_the_logs_join_the_hooks_in_the_temp_folder(tmp_path):
    shim, record = _env_at_exec(tmp_path)

    bare = _run_outside_any_workspace(tmp_path, path=f"{shim}:/usr/bin:/bin")

    assert record.is_file(), "precondition: the launcher reached its exec"
    root = tmp_path / "tmp" / "ivy-observability"
    log = _only_log(root / "sessions" / _SESSION)
    assert "(type=fallback)" in log.read_text(), "precondition: the root was the last resort"
    assert not (bare / ".observability").exists()
    assert _handed(record, "IVY_OBSERVABILITY_DIR") == root.resolve()
    assert _handed(record, "IVY_LSP_LOG_FILE") == log.resolve()
    assert _handed(record, "IVY_LSP_DEBUG_LOG_PATH").parent == log.resolve().parent


def test_outside_any_workspace_an_explicit_observability_root_still_wins(tmp_path):
    shim, record = _env_at_exec(tmp_path)
    obs = tmp_path / "obs"

    bare = _run_outside_any_workspace(
        tmp_path,
        path=f"{shim}:/usr/bin:/bin",
        extra_env={"IVY_OBSERVABILITY_DIR": str(obs)},
    )

    assert record.is_file(), "precondition: the launcher reached its exec"
    assert _only_log(obs / "sessions" / _SESSION).is_file()
    assert _exported(record, "IVY_OBSERVABILITY_DIR") == str(obs)
    assert not (tmp_path / "tmp" / "ivy-observability").exists()
    assert not (bare / ".observability").exists()


def test_outside_any_workspace_a_failed_python_still_lands_in_the_temp_folder(tmp_path):
    """The stand-in for a ``python3`` that fails answers the temp folder too, and says it stood in."""
    shim = tmp_path / "shim"
    _failing_python(shim)

    bare = _run_outside_any_workspace(tmp_path, path=f"{shim}:/usr/bin:/bin")

    folder = tmp_path / "tmp" / "ivy-observability" / "sessions" / _SESSION
    lines = _only_log(folder).read_text().splitlines()
    failures = [line for line in lines if " FAILED; " in line]
    assert failures == [
        "[ivy-mcp] Workspace root lookup (lib.workspace_root) FAILED; its stand-in is the bash "
        f"walk for a PANTHER tree from {bare}, then the start directory, typed fallback: "
        f"{_SHIM_LAST_LINE}",
        f"[ivy-mcp] Real path lookup (os.path.realpath) FAILED; its stand-in is the path as "
        f"given, {bare}: {_SHIM_LAST_LINE}",
        "[ivy-mcp] Session folder lookup (lib.hook_utils.resolve_log_dir) FAILED; its stand-in "
        f"is the folder {folder}: {_SHIM_LAST_LINE}",
    ], "one line per failed call, and no second resolver call before the walk"
    assert f"[ivy-mcp] Detected workspace: {bare} (type=fallback)" in lines
    assert not (bare / ".observability").exists()


# --- The engine a server imports: an export of the engine tree's commit ---
#
# Every server imports ``ivy_lsp`` from a working tree that other sessions edit. At its own start
# the launcher has ``scripts/session-snapshot.py`` export the tree's current commit (an engine
# snapshot) and puts that export first on ``PYTHONPATH``. ``IVY_ENGINE_LIVE`` runs the live tree by
# choice; a failed export runs it as a stand-in, and the launcher says why. Every engine tree here
# is a scratch repo under ``tmp_path``, the server is a shim that records its pid and environment,
# and ``TMPDIR`` is the test's own.

_COMMITTED_INIT = "ENGINE = 'committed'\n"
_ENGINE_VARIABLES = (
    "IVY_ENGINE_MODE",
    "IVY_ENGINE_COMMIT",
    "IVY_ENGINE_UNCOMMITTED",
    "IVY_ENGINE_SNAPSHOT_ERROR",
)
_TRACEBACK = (
    "Traceback (most recent call last):",
    '  File "session-snapshot.py", line 1, in <module>',
    "ImportError: the exporter could not start",
)


def _dirty(repo: Path) -> None:
    """Leave two uncommitted changes under ``ivy_lsp/`` (an edit, a new file) and one outside it."""
    (repo / "ivy_lsp" / "__init__.py").write_text("ENGINE = 'uncommitted'\n", "utf-8")
    (repo / "ivy_lsp" / "untracked.py").write_text("UNTRACKED = True\n", "utf-8")
    (repo / "README.md").write_text("changed outside the package\n", "utf-8")


def _dirty_engine(tmp_path: Path) -> tuple[Path, str]:
    """A scratch engine repo, its ``HEAD``, and two uncommitted engine changes in its tree."""
    repo = _engine_repo(tmp_path, _COMMITTED_INIT)
    sha = _git(repo, "rev-parse", "HEAD")
    _dirty(repo)
    return repo, sha


def _engine_without_a_committed_package(tmp_path: Path) -> tuple[Path, str]:
    """A repo whose ``HEAD`` holds no ``ivy_lsp/__init__.py``; its tree holds it, untracked."""
    repo = tmp_path / "engine"
    repo.mkdir()
    (repo / "README.md").write_text("the engine\n", "utf-8")
    _git(tmp_path, "init", "-q", str(repo))
    sha = _commit(repo)
    (repo / "ivy_lsp").mkdir()
    (repo / "ivy_lsp" / "__init__.py").write_text(_COMMITTED_INIT, "utf-8")
    return repo, sha


def _server_shim(path: Path, record: Path) -> None:
    """A server that records its pid (``SERVER_PID``) and its environment, then exits."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'#!/bin/sh\n{{ echo "SERVER_PID=$$"; env; }} > "{record}"\n')
    path.chmod(0o755)


def _exporter_shim(shim: Path, case_body: str) -> None:
    """A ``python3`` that runs ``case_body`` for the export call, and the real one for any other."""
    real = shutil.which("python3", path="/usr/bin:/bin")
    assert real, "precondition: a python3 the launcher's resolvers can run"
    _shim(
        shim,
        "python3",
        f'case "$*" in *session-snapshot.py*)\n{case_body}esac\nexec "{real}" "$@"\n',
    )


def _pin_launch(
    tmp_path: Path,
    repo: Path | None,
    *,
    mode: str,
    tier: str = "venv",
    run: str = "run",
    inherited: bool = True,
    extra_env: dict[str, str] | None = None,
) -> tuple[subprocess.CompletedProcess, Path, str]:
    """Run the launcher on the engine tree ``repo`` to its ``exec``; return run, record and log.

    ``tier`` "venv" gives the tree a ``.venv-3.11/bin/ivy_lsp`` server, the launcher's first choice;
    "uvx" gives it none, so the ``uvx`` on ``PATH`` is what the launcher starts. ``repo`` None
    hands the launcher no engine tree at all. ``inherited`` hands it a ``PYTHONPATH`` entry of its
    own, which must stay behind the engine's. Each ``run`` keeps its own record and log.
    """
    record = tmp_path / f"{run}-server.txt"
    shim = tmp_path / "shim"
    shim.mkdir(exist_ok=True)
    if tier == "venv":
        assert repo is not None
        _server_shim(repo / ".venv-3.11" / "bin" / "ivy_lsp", record)
    else:
        if repo is not None:
            shutil.rmtree(repo / ".venv-3.11", ignore_errors=True)
        _server_shim(shim / "uvx", record)
    (tmp_path / "tmp").mkdir(exist_ok=True)
    env = {"TMPDIR": str(tmp_path / "tmp")}
    if repo is not None:
        env["IVY_LSP_DEV_ROOT"] = str(repo)
    if inherited:
        env["PYTHONPATH"] = str(tmp_path / "inherited")
    env.update(extra_env or {})
    obs = tmp_path / f"{run}-obs"

    result = _run(
        tmp_path, path=f"{shim}:/usr/bin:/bin", observability_dir=obs, mode=mode, extra_env=env
    )

    assert record.is_file(), f"precondition: the launcher reached its exec: {result.stderr}"
    return result, record, _only_log(obs / "sessions" / _SESSION, mode).read_text()


def _search_path(record: Path) -> list[Path]:
    """The server's ``PYTHONPATH`` entries, resolved; an empty entry stays the empty string."""
    value = _exported(record, "PYTHONPATH")
    assert value is not None, "the server's environment carries no PYTHONPATH"
    return [Path(entry).resolve() if entry else entry for entry in value.split(":")]


def _failure_lines(log: str) -> list[str]:
    marker = "Engine snapshot export (session-snapshot.py) FAILED"
    return [line for line in log.splitlines() if marker in line]


@pytest.mark.parametrize("tier", ["venv", "uvx"])
@pytest.mark.parametrize("mode", ["mcp", "lsp"])
def test_a_server_runs_the_engine_snapshot_of_the_trees_commit(tmp_path, mode, tier):
    """The export of ``HEAD`` comes first, with the committed bytes; the tree's edits do not run."""
    repo, sha = _dirty_engine(tmp_path)

    result, record, log = _pin_launch(tmp_path, repo, mode=mode, tier=tier)

    snapshot = (repo / ".engine-snapshots" / sha).resolve()
    assert _search_path(record) == [snapshot, (tmp_path / "inherited").resolve()]
    assert (snapshot / "ivy_lsp" / "__init__.py").read_text("utf-8") == _COMMITTED_INIT
    assert _exported(record, "IVY_ENGINE_MODE") == "pinned"
    assert _exported(record, "IVY_ENGINE_COMMIT") == sha
    assert _exported(record, "IVY_ENGINE_UNCOMMITTED") == "2"
    assert _exported(record, "IVY_ENGINE_SNAPSHOT_ERROR") is None
    marker = f"[ivy-{mode}] Engine pinned to commit {sha}"
    pinned = [line for line in log.splitlines() if marker in line]
    assert len(pinned) == 1, log
    assert str(snapshot) in pinned[0]
    assert "uncommitted engine files not running: 2" in pinned[0]
    assert not _failure_lines(log)
    assert "engine snapshot" not in result.stderr
    server_pid = _exported(record, "SERVER_PID")
    assert (snapshot / ".servers" / f"{server_pid}.json").is_file(), "the export names its server"


@pytest.mark.parametrize("value", ["1", "true"])
@pytest.mark.parametrize("mode", ["mcp", "lsp"])
def test_live_by_choice_runs_the_tree_and_hands_the_same_commit_and_count(tmp_path, mode, value):
    """``IVY_ENGINE_LIVE`` on: the tree comes first, no snapshot is made, and the facts still go."""
    repo, sha = _dirty_engine(tmp_path)

    result, record, log = _pin_launch(
        tmp_path, repo, mode=mode, run="live", extra_env={"IVY_ENGINE_LIVE": value}
    )

    assert _search_path(record) == [repo.resolve(), (tmp_path / "inherited").resolve()]
    assert _exported(record, "IVY_ENGINE_MODE") == "live-optin"
    assert _exported(record, "IVY_ENGINE_COMMIT") == sha
    assert _exported(record, "IVY_ENGINE_SNAPSHOT_ERROR") is None
    assert not (repo / ".engine-snapshots").exists()
    live = [line for line in log.splitlines() if f"[ivy-{mode}] Engine runs LIVE by choice" in line]
    assert len(live) == 1, log
    assert str(repo) in live[0] and sha in live[0]
    assert "engine snapshot" not in result.stderr

    # The first launch's exec succeeded, so its PID file names a real pid. The second launch has
    # an observability root of its own, so its stale sweep never reads that file; it goes anyway,
    # so that no later change to the roots lets a sweep send that pid a TERM.
    for pid_file in (tmp_path / "live-obs" / "sessions" / _SESSION).glob("*.pid"):
        pid_file.unlink()
    _result, pinned, _log = _pin_launch(tmp_path, repo, mode=mode, run="pinned")

    assert _exported(pinned, "IVY_ENGINE_MODE") == "pinned", "precondition: the same tree, pinned"
    live_count = _exported(record, "IVY_ENGINE_UNCOMMITTED")
    assert live_count == _exported(pinned, "IVY_ENGINE_UNCOMMITTED") == "2"
    assert "uncommitted engine files running: 2" in live[0]


@pytest.mark.parametrize("mode", ["mcp", "lsp"])
def test_a_failed_export_runs_the_live_tree_and_says_why(tmp_path, mode):
    """An export that dies: the tree stands in; its reason reaches the server and both outputs."""
    repo, sha = _dirty_engine(tmp_path)
    body = "".join(f"    echo '{line}' >&2\n" for line in _TRACEBACK) + "    exit 1 ;;\n"
    _exporter_shim(tmp_path / "shim", body)

    result, record, log = _pin_launch(tmp_path, repo, mode=mode)

    assert _search_path(record) == [repo.resolve(), (tmp_path / "inherited").resolve()]
    assert _exported(record, "IVY_ENGINE_MODE") == "live-fallback"
    assert _exported(record, "IVY_ENGINE_SNAPSHOT_ERROR") == _TRACEBACK[-1]
    assert _exported(record, "IVY_ENGINE_COMMIT") == sha
    assert _exported(record, "IVY_ENGINE_UNCOMMITTED") == "2"
    failed = _failure_lines(log)
    assert len(failed) == 1, log
    assert str(repo) in failed[0] and _TRACEBACK[-1] in failed[0]
    for line in _TRACEBACK:
        assert f"[ivy-{mode}] {line}\n" in log, f"the call's error output is logged whole: {line!r}"
    said = [line for line in result.stderr.splitlines() if "engine snapshot FAILED" in line]
    assert len(said) == 1, result.stderr
    assert _TRACEBACK[-1] in said[0] and str(repo) in said[0]
    assert not (repo / ".engine-snapshots").exists()


@pytest.mark.parametrize("mode", ["mcp", "lsp"])
def test_a_refused_export_hands_its_reason_without_the_helpers_prefix(tmp_path, mode):
    """``HEAD`` holds no package: the exporter refuses in one line; its prefix is not the reason."""
    repo, sha = _engine_without_a_committed_package(tmp_path)

    result, record, log = _pin_launch(tmp_path, repo, mode=mode)

    reason = f"HEAD {sha[:12]} has no ivy_lsp/__init__.py"
    assert _search_path(record) == [repo.resolve(), (tmp_path / "inherited").resolve()]
    assert _exported(record, "IVY_ENGINE_MODE") == "live-fallback"
    assert _exported(record, "IVY_ENGINE_SNAPSHOT_ERROR") == reason
    assert _exported(record, "IVY_ENGINE_COMMIT") == sha
    assert _exported(record, "IVY_ENGINE_UNCOMMITTED") == "1", "the untracked package is one change"
    assert len(_failure_lines(log)) == 1, log
    assert f"[ivy-{mode}] session-snapshot: {reason}\n" in log
    assert reason in result.stderr


@pytest.mark.parametrize("mode", ["mcp", "lsp"])
def test_an_export_without_the_package_is_not_run(tmp_path, mode):
    """An export that exits 0 but names a directory with no ``ivy_lsp`` package: the tree runs.

    The stand-in prints a commit that is not the tree's, so the commit handed is git's own.
    """
    repo, sha = _dirty_engine(tmp_path)
    empty = tmp_path / "empty-snapshot"
    empty.mkdir()
    _exporter_shim(
        tmp_path / "shim",
        f"    printf '%s\\t%s\\t%s\\n' '{empty}' '{'f' * 40}' 0\n    exit 0 ;;\n",
    )

    result, record, log = _pin_launch(tmp_path, repo, mode=mode)

    assert _search_path(record) == [repo.resolve(), (tmp_path / "inherited").resolve()]
    assert _exported(record, "IVY_ENGINE_MODE") == "live-fallback"
    error = _exported(record, "IVY_ENGINE_SNAPSHOT_ERROR")
    assert error and str(empty) in error and "ivy_lsp" in error
    assert _exported(record, "IVY_ENGINE_COMMIT") == sha
    assert _exported(record, "IVY_ENGINE_UNCOMMITTED") == "2"
    assert len(_failure_lines(log)) == 1, log
    assert "engine snapshot FAILED" in result.stderr


@pytest.mark.parametrize("live", [None, "1"], ids=["pinned", "live-optin"])
def test_the_engine_entry_leaves_no_empty_entry_on_the_search_path(tmp_path, live):
    """With no ``PYTHONPATH`` inherited, the engine's entry is the whole value: an empty entry is
    the current directory to Python."""
    repo, _sha = _dirty_engine(tmp_path)

    _result, record, _log = _pin_launch(
        tmp_path,
        repo,
        mode="mcp",
        inherited=False,
        extra_env={"IVY_ENGINE_LIVE": live} if live else None,
    )

    assert len(_search_path(record)) == 1, _exported(record, "PYTHONPATH")


@pytest.mark.parametrize("mode", ["mcp", "lsp"])
def test_with_no_local_tree_nothing_is_pinned(tmp_path, mode):
    """The remote tier runs a published release: no engine variable, the search path untouched."""
    _result, record, log = _pin_launch(tmp_path, None, mode=mode, tier="uvx")

    assert "Using REMOTE ivy-lsp" in log, "precondition: no local engine tree was found"
    assert not [line for line in record.read_text().splitlines() if line.startswith("IVY_ENGINE_")]
    assert _exported(record, "PYTHONPATH") == str(tmp_path / "inherited")
    assert f"[ivy-{mode}] Engine " not in log


@pytest.mark.parametrize("case", ["no-tree", "pinned", "live-optin", "live-fallback"])
@pytest.mark.parametrize("mode", ["mcp", "lsp"])
def test_an_inherited_engine_variable_never_reaches_the_server(tmp_path, mode, case):
    """Every case clears the four variables first, whatever the launcher inherited.

    The live-optin tree here is no git repo, so its commit is left unset and its count unknown;
    git looks no higher than ``tmp_path``.
    """
    stale = {name: "stale" for name in _ENGINE_VARIABLES}
    if case == "no-tree":
        repo, tier = None, "uvx"
    elif case == "pinned":
        repo, tier = _dirty_engine(tmp_path)[0], "venv"
    elif case == "live-optin":
        repo, tier = tmp_path / "plain", "venv"
        (repo / "ivy_lsp").mkdir(parents=True)
        (repo / "ivy_lsp" / "__init__.py").write_text(_COMMITTED_INIT, "utf-8")
        stale.update(IVY_ENGINE_LIVE="1", GIT_CEILING_DIRECTORIES=str(tmp_path))
    else:
        repo, tier = _engine_without_a_committed_package(tmp_path)[0], "venv"

    _result, record, _log = _pin_launch(tmp_path, repo, mode=mode, tier=tier, extra_env=stale)

    handed = {name: _exported(record, name) for name in _ENGINE_VARIABLES}
    assert "stale" not in handed.values(), handed
    expected_unset = {
        "no-tree": set(_ENGINE_VARIABLES),
        "pinned": {"IVY_ENGINE_SNAPSHOT_ERROR"},
        "live-optin": {"IVY_ENGINE_COMMIT", "IVY_ENGINE_SNAPSHOT_ERROR"},
        "live-fallback": set(),
    }[case]
    assert {name for name, value in handed.items() if value is None} == expected_unset
    if case == "live-optin":
        assert handed["IVY_ENGINE_UNCOMMITTED"] == "unknown"


# --- The environment a local engine tree's server runs in ---
#
# A local engine tree's server runs under the tree's Python 3.11 environment, ``.venv-3.11``. The
# older ``.venv`` beside it is never started: a tree without ``.venv-3.11`` goes to the local-source
# ``uvx``, whatever else it holds.


def _local_venv_line(log: str, mode: str) -> Path:
    """The environment the one ``Using LOCAL ivy-lsp venv`` line names, resolved."""
    marker = f"[ivy-{mode}] Using LOCAL ivy-lsp venv: "
    lines = [line for line in log.splitlines() if marker in line]
    assert len(lines) == 1, log
    return Path(lines[0].split(marker, 1)[1].strip()).resolve()


@pytest.mark.parametrize("mode", ["mcp", "lsp"])
def test_a_tree_holding_both_environments_runs_its_python_3_11_one(tmp_path, mode):
    """``.venv-3.11/bin/ivy_lsp`` is started and named; the older ``.venv`` server never runs."""
    repo, _sha = _dirty_engine(tmp_path)
    older = tmp_path / "older-environment-server.txt"
    _server_shim(repo / ".venv" / "bin" / "ivy_lsp", older)

    _result, record, log = _pin_launch(tmp_path, repo, mode=mode)

    assert _local_venv_line(log, mode) == (repo / ".venv-3.11" / "bin" / "ivy_lsp").resolve()
    assert "SERVER_PID=" in record.read_text()
    assert not older.exists(), "the older environment's server was started"


@pytest.mark.parametrize("mode", ["mcp", "lsp"])
def test_a_tree_holding_only_the_older_environment_starts_uvx(tmp_path, mode):
    """No fallback to ``.venv``: with no ``.venv-3.11`` the local-source ``uvx`` is started."""
    repo, _sha = _dirty_engine(tmp_path)
    older = tmp_path / "older-environment-server.txt"
    _server_shim(repo / ".venv" / "bin" / "ivy_lsp", older)

    _result, record, log = _pin_launch(tmp_path, repo, mode=mode, tier="uvx")

    assert f"[ivy-{mode}] Using LOCAL ivy-lsp via uvx: " in log
    assert "Using LOCAL ivy-lsp venv" not in log
    assert "SERVER_PID=" in record.read_text()
    assert not older.exists(), "the older environment's server was started"
