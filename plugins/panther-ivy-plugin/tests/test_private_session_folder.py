"""Only its owner can read a Session folder, the files in it and a launcher's log.

A Session folder has mode 0700, as every folder in it, and each file a hook, a launcher or the
renderer writes there has 0600, whichever writes first. One that others could read is closed at
the next write of a hook or a launcher; a leftover PID file and the status bar's debug log keep
their mode in the closed folder. A session start in a workspace closes each of its folders that
the ``by-start/`` index lists. The folders above keep their modes: a root the user named may hold
other things. A refused mode stops no write.
"""

from __future__ import annotations

import importlib
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from tests._launchers import ivy_server_launch, serena_launch
from tests._statusline_files import door

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

SESSION = "private-session-1"


@pytest.fixture(autouse=True)
def _usual_umask():
    """The mask that leaves a plain new file readable by everyone."""
    before = os.umask(0o022)
    yield
    os.umask(before)


@pytest.fixture
def folder(tmp_path, monkeypatch) -> Path:
    """The session's folder, not made yet."""
    monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "obs"))
    return tmp_path / "obs" / "sessions" / SESSION


def _mode(path: Path) -> str:
    return oct(stat.S_IMODE(path.lstat().st_mode))


def _open_to_others(folder: Path) -> dict[str, str]:
    """The session's folders and files that have another mode than their owner's alone."""
    return {
        str(path.relative_to(folder)): _mode(path)
        for path in (folder, *folder.rglob("*"))
        if _mode(path) != ("0o700" if path.is_dir() else "0o600")
    }


def _workspace(tmp_path: Path) -> Path:
    root = tmp_path / "panther_ivy"
    (root / "protocol-testing").mkdir(parents=True)
    return root


def _store():
    # Imported per test: other test files reload ``lib.*``.
    module = importlib.import_module("lib.side_state")
    return module, module.side_state({"session_id": SESSION})


# --- The hooks ----------------------------------------------------------------------


def test_each_kind_of_slot_is_written_closed(folder):
    module, store = _store()
    kind = module.Kind
    values = {
        kind.FLAG: True,
        kind.COUNTER: 1,
        kind.DOCUMENT: {"a": 1},
        kind.KEYED_SET: "x",
        kind.TALLY: ["x"],
        kind.TEXT: "text",
    }
    written = set()
    for slot in module.ALL_SLOTS:
        if slot.kind is kind.APPEND_LOG:
            assert store.append_record(slot, {"a": 1})
        else:
            keyed = slot.kind in (kind.KEYED_SET, kind.TALLY)
            change = store.update(
                slot, lambda _previous, kind=slot.kind: values[kind], key="k" if keyed else None
            )
            assert change.applied, slot.name
        written.add(slot.kind)
        assert _open_to_others(folder) == {}, slot.name
        assert _mode(folder.parent) == "0o755", slot.name
        for path in sorted(folder.rglob("*"), reverse=True):
            path.rmdir() if path.is_dir() else path.unlink()
        folder.rmdir()
    assert written == set(kind)


def test_a_rotated_log_and_the_new_one_are_closed(folder):
    module, store = _store()
    slot = module.Slot("small.jsonl", module.Kind.APPEND_LOG, "record", rotate=(10, 2))
    for number in range(4):
        assert store.append_record(slot, {"number": number, "text": "x" * 20})
    assert {path.name for path in folder.iterdir()} == {
        "small.jsonl",
        "small.jsonl.1",
        "small.jsonl.2",
        "small.jsonl.lock",
    }
    assert _open_to_others(folder) == {}


def test_an_open_folder_and_its_log_are_closed_at_the_next_write(folder):
    module, store = _store()
    folder.mkdir(parents=True)
    (folder / "hook-events.jsonl").write_text("{}\n")
    assert len(_open_to_others(folder)) == 2
    assert store.append_record(module.HOOK_EVENTS, {"a": 1})
    assert _open_to_others(folder) == {}


def test_the_folders_above_the_session_folder_keep_their_mode(folder):
    module, store = _store()
    assert store.append_record(module.HOOK_EVENTS, {"a": 1})
    assert _mode(folder.parent) == "0o755"
    assert _mode(folder.parent.parent) == "0o755"


def test_a_refused_mode_stops_no_write_and_says_nothing(folder, monkeypatch):
    module, store = _store()
    warnings = importlib.import_module("lib.hook_utils").drain_warnings
    warnings()
    folder.mkdir(parents=True)

    def _refuse(*_args, **_kwargs):
        raise PermissionError(1, "no modes here")

    monkeypatch.setattr(os, "chmod", _refuse)
    assert store.append_record(module.HOOK_EVENTS, {"a": 1})
    assert store.touch(module.CLASSIFICATION_OWED).applied
    assert (folder / "hook-events.jsonl").read_text() == '{"a": 1}\n'
    assert warnings() == []


@pytest.mark.parametrize(
    ("script", "argv", "payload", "leaves"),
    [
        (
            "observability/observe.py",
            ("--event", "PostToolUse"),
            {"tool_name": "Bash", "tool_input": {"command": "ls"}, "tool_response": "x"},
            "hook-outcomes.jsonl.reconcile.lock",
        ),
        (
            "record/askuserquestion.py",
            (),
            {
                "tool_name": "AskUserQuestion",
                "tool_input": {"questions": [{"question": "Q?", "header": "H", "options": []}]},
                "tool_response": {"answers": {"Q?": "yes"}},
            },
            "questions.jsonl",
        ),
    ],
)
def test_a_hook_run_leaves_nothing_open(
    run_hook, folder, tmp_path, script, argv, payload, leaves
):
    run_hook(
        SCRIPTS / script,
        {"session_id": SESSION, "hook_event_name": "PostToolUse", **payload},
        argv=argv,
        env={"IVY_WORKSPACE_ROOT": str(tmp_path), "TMPDIR": str(tmp_path)},
        cwd=tmp_path,
    )
    assert (folder / leaves).exists()
    assert _open_to_others(folder) == {}


def test_the_question_record_alone_is_written_closed(run_hook, folder, tmp_path):
    """With the hooks' own rows switched off, no other write closes the folder."""
    run_hook(
        SCRIPTS / "record" / "askuserquestion.py",
        {
            "session_id": SESSION,
            "hook_event_name": "PostToolUse",
            "tool_name": "AskUserQuestion",
            "tool_input": {"questions": [{"question": "Q?", "header": "H", "options": []}]},
            "tool_response": {"answers": {"Q?": "yes"}},
        },
        env={"IVY_WORKSPACE_ROOT": str(tmp_path), "IVY_OBSERVABILITY_ENABLED": "0"},
        cwd=tmp_path,
    )
    assert "Q?" in (folder / "questions.jsonl").read_text()
    assert _open_to_others(folder) == {}


@pytest.mark.parametrize("name", ["statusline-session.json", "statusline-current-test.json"])
def test_the_status_bars_files_are_written_closed(folder, tmp_path, name):
    root = _workspace(tmp_path)
    if name == "statusline-session.json":
        outcome = door(root, SESSION).write({"mcp": {"status": "up"}})
    else:
        outcome = door(root, SESSION, "bgp").write({"test_file": {"basename": "a.ivy"}})
    assert outcome.written, outcome
    assert (folder / name).is_file()
    assert _open_to_others(folder) == {}


def test_a_section_that_is_cleared_leaves_the_session_file_and_its_lock_closed(folder, tmp_path):
    root = _workspace(tmp_path)
    assert door(root, SESSION).write({"mcp": {"status": "up"}}).written
    lock = folder / "statusline-session.json.lock"
    lock.unlink()
    assert door(root, SESSION).clear("mcp").written
    assert lock.is_file()
    assert _open_to_others(folder) == {}


def _start_session(run_hook, tmp_path: Path, start: Path) -> None:
    """Run the SessionStart hook that makes the session's folder, from ``start``."""
    run_hook(
        SCRIPTS / "workspace" / "detect.py",
        {"session_id": SESSION, "hook_event_name": "SessionStart", "source": "startup"},
        env={
            "IVY_LSP_RUNTIME_DIR": str(tmp_path),
            "HOME": str(tmp_path),
            "TMPDIR": str(tmp_path),
            "IVY_OBSERVABILITY_ENABLED": "0",
        },
        unset=("IVY_WORKSPACE_ROOT",),
        cwd=start,
        timeout=60,
    )


def test_a_session_start_outside_a_workspace_makes_a_closed_folder(
    run_hook, folder, tmp_path
):
    """The status bar writes nothing there, so the start alone makes the folder."""
    start = tmp_path / "elsewhere"
    start.mkdir()
    _start_session(run_hook, tmp_path, start)
    assert list(folder.iterdir()) == []
    assert _open_to_others(folder) == {}


def test_a_session_start_closes_its_folder_and_each_one_the_index_lists(
    run_hook, folder, tmp_path
):
    sessions = folder.parent
    index = sessions / "by-start"
    index.mkdir(parents=True)
    for name in ("listed", "not-listed"):
        (sessions / name).mkdir()
        (sessions / name / "events.jsonl").write_text("{}\n")
    (index / "2026-01-01T0000-listed").symlink_to(Path("..") / "listed")
    _start_session(run_hook, tmp_path, _workspace(tmp_path))
    assert _open_to_others(folder) == {}
    assert _mode(sessions / "listed") == "0o700"
    assert _mode(sessions / "not-listed") == "0o755"
    assert _mode(index) == _mode(sessions) == "0o755"


# --- The launchers and the status bar ----------------------------------------------


@pytest.mark.parametrize("launch", ["mcp", "lsp", "serena"])
def test_a_launch_leaves_its_session_folder_closed(tmp_path, launch):
    env = {"IVY_SESSION_ID": SESSION, "IVY_LSP_RUNTIME_DIR": str(tmp_path)}
    folder = tmp_path / "obs" / "sessions" / SESSION
    if launch == "serena":
        serena_launch(tmp_path, env)
        assert [path.suffix for path in folder.iterdir()] == [".log"]
    else:
        ivy_server_launch(tmp_path, launch, env)
        names = {path.name for path in folder.iterdir()}
        assert "heartbeat" in names
        assert {Path(name).suffix for name in names} == {"", ".log", ".pid"}
    assert _open_to_others(folder) == {}
    assert _mode(folder.parent) == "0o755"
    # The server makes its own files with the caller's umask.
    assert _mode(tmp_path / "server-env") == "0o644"


@pytest.mark.parametrize("there", [False, True])
def test_the_log_of_a_launch_without_a_session_is_closed(tmp_path, there):
    log = tmp_path / "chosen.log"
    if there:
        log.write_text("an earlier line\n")
    ivy_server_launch(
        tmp_path,
        "mcp",
        {
            "IVY_SESSION_ID": "",
            "CLAUDE_CONFIG_DIR": str(tmp_path),
            "IVY_LSP_RUNTIME_DIR": str(tmp_path),
            "IVY_LSP_LOG_FILE": str(log),
        },
    )
    text = log.read_text()
    assert text.startswith("an earlier line\n") is there
    assert "Session id unresolved" in text
    assert _mode(log) == "0o600"


def test_a_log_deleted_during_a_launch_is_made_again_closed(tmp_path):
    log = tmp_path / "launcher.log"
    subprocess.run(
        [
            "bash",
            "-c",
            'source "$1"; open_launcher_log "$2"; launcher_log one; rm "$2"; launcher_log two',
            "_",
            str(PLUGIN_ROOT / "scripts" / "workspace-common.sh"),
            str(log),
        ],
        env={"PATH": os.environ["PATH"]},
        timeout=30,
        check=True,
    )
    assert log.read_text() == "two\n"
    assert _mode(log) == "0o600"


def test_a_launch_whose_modes_are_refused_goes_on_and_logs_it_once(tmp_path):
    folder = tmp_path / "there" / "sessions" / SESSION
    folder.mkdir(parents=True)
    (folder / "heartbeat").write_text("")
    chmod = tmp_path / "bin" / "chmod"
    chmod.parent.mkdir()
    chmod.write_text("#!/bin/sh\nexit 1\n")
    chmod.chmod(0o755)
    _environment, log = ivy_server_launch(
        tmp_path,
        "mcp",
        {
            "IVY_SESSION_ID": SESSION,
            "IVY_OBSERVABILITY_DIR": str(tmp_path / "there"),
            "IVY_LSP_RUNTIME_DIR": str(tmp_path),
        },
    )
    assert log.count("to other users (chmod go-rwx failed)") == 1
    assert "Session registered" in log


def test_the_status_bars_debug_log_is_closed(folder, tmp_path):
    root = _workspace(tmp_path)
    folder.mkdir(parents=True, mode=0o700)
    # A file the renderer cannot read is a line in its debug log.
    broken = folder / "statusline-session.json"
    broken.write_text("{not json")
    broken.chmod(0o600)
    subprocess.run(
        ["bash", str(PLUGIN_ROOT / "scripts" / "statusline" / "main.sh")],
        input=json.dumps({"session_id": SESSION, "cwd": str(root)}),
        env={
            "PATH": "/usr/bin:/bin:/opt/homebrew/bin",
            "HOME": str(tmp_path),
            "IVY_OBSERVABILITY_DIR": str(tmp_path / "obs"),
            "PANTHER_IVY_STATUSLINE_DEBUG": "1",
        },
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    assert (folder / "statusline.log").read_text()
    assert _open_to_others(folder) == {}


def test_an_open_flag_is_closed_when_it_is_set_again(folder):
    module, store = _store()
    folder.mkdir(parents=True)
    flag = folder / module.CLASSIFICATION_OWED.name
    flag.touch(mode=0o644)
    assert store.touch(module.CLASSIFICATION_OWED).applied
    assert _mode(flag) == "0o600"


def test_a_device_named_as_the_log_keeps_its_mode(tmp_path):
    chmod = tmp_path / "bin" / "chmod"
    chmod.parent.mkdir()
    chmod.write_text(f'#!/bin/sh\necho "$2" >> "{tmp_path}/changed"\n')
    chmod.chmod(0o755)
    ivy_server_launch(
        tmp_path,
        "mcp",
        {
            "IVY_SESSION_ID": "",
            "CLAUDE_CONFIG_DIR": str(tmp_path),
            "IVY_LSP_RUNTIME_DIR": str(tmp_path),
            "IVY_LSP_LOG_FILE": "/dev/null",
        },
    )
    assert not (tmp_path / "changed").exists()
