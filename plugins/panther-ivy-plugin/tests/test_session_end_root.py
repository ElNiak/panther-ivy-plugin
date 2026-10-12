"""A SessionEnd hook acts on the session's own workspace root.

Claude Code's worktree exit dialog returns the process to the directory the
session was launched from before it runs the SessionEnd hooks. At that one
event the working directory can therefore name another checkout than the one
the session worked in, while ``CLAUDE_PROJECT_DIR`` still names the session's
project. So a SessionEnd hook walks up from that variable, and every other
event keeps walking up from the working directory.

Two trees stand in for the two checkouts: ``main`` is the hook's working
directory and ``worktree`` is the project directory. Every environment handed
to a hook here has ``IVY_WORKSPACE_ROOT`` removed: the resolver returns that
override verbatim, whatever start it is given, so a test that set it would
pass whichever tree the hook acted on.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from lib.hook_utils import workspace  # noqa: E402

SID = "session-end-root"
IVY_TOOL = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_status"
PROJECT_DIR = "CLAUDE_PROJECT_DIR"


@pytest.fixture(autouse=True)
def _no_declaration_outlives_a_test(monkeypatch):
    """The declaration is process state, and one worker runs many tests."""
    monkeypatch.setattr(workspace, "_declared_start", None, raising=False)


@pytest.fixture
def trees(tmp_path: Path) -> tuple[Path, Path]:
    """``(main, worktree)``: two workspace roots, neither above the other."""
    made = []
    for name in ("main", "worktree"):
        tree = (tmp_path / name).resolve()
        (tree / "protocol-testing").mkdir(parents=True)
        made.append(tree)
    return made[0], made[1]


def _record(tree: Path) -> Path:
    return tree / ".observability" / "sessions" / SID


def _rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


class TestWhereTheWalkStarts:
    """``declare_session_end`` moves the start; nothing else does."""

    def test_an_undeclared_process_walks_from_the_working_directory(
        self, trees, monkeypatch
    ):
        main, worktree = trees
        monkeypatch.chdir(main)
        env = {PROJECT_DIR: str(worktree)}

        assert workspace.session_root(env) == (main, "cwd")
        assert workspace.resolve_log_dir(SID, env) == str(_record(main))

    def test_a_declared_process_walks_from_the_project_directory(
        self, trees, monkeypatch
    ):
        main, worktree = trees
        monkeypatch.chdir(main)
        env = {PROJECT_DIR: str(worktree)}

        workspace.declare_session_end(env)

        assert workspace.session_root(env) == (worktree, PROJECT_DIR)
        assert workspace.resolve_log_dir(SID, env) == str(_record(worktree))

    def test_the_walk_goes_up_from_a_directory_inside_the_tree(
        self, trees, monkeypatch
    ):
        main, worktree = trees
        monkeypatch.chdir(main)
        inside = worktree / "docs" / "deep"
        inside.mkdir(parents=True)
        env = {PROJECT_DIR: str(inside)}

        workspace.declare_session_end(env)

        assert workspace.session_root(env) == (worktree, PROJECT_DIR)

    @pytest.mark.parametrize(
        "value", [None, "", "   "], ids=["unset", "empty", "blank"]
    )
    def test_an_unset_or_blank_variable_keeps_the_working_directory(
        self, trees, monkeypatch, value
    ):
        main, _worktree = trees
        monkeypatch.chdir(main)
        env = {} if value is None else {PROJECT_DIR: value}

        workspace.declare_session_end(env)

        assert workspace.session_root(env) == (main, "cwd")
        assert workspace.resolve_log_dir(SID, env) == str(_record(main))

    def test_an_explicit_record_directory_still_wins(
        self, trees, tmp_path, monkeypatch
    ):
        main, worktree = trees
        monkeypatch.chdir(main)
        explicit = tmp_path / "explicit"
        env = {PROJECT_DIR: str(worktree), "IVY_OBSERVABILITY_DIR": str(explicit)}

        workspace.declare_session_end(env)

        assert workspace.resolve_log_dir(SID, env) == str(explicit / "sessions" / SID)

    def test_a_vanished_project_directory_resolves_the_tree_it_stood_in(
        self, trees, tmp_path, monkeypatch
    ):
        """A worktree removed at exit stood under the checkout it was made from."""
        main, _worktree = trees
        monkeypatch.chdir(tmp_path)
        gone = main / ".claude" / "worktrees" / "gone"
        env = {PROJECT_DIR: str(gone)}

        workspace.declare_session_end(env)

        assert workspace.session_root(env) == (main, PROJECT_DIR)

    def test_a_project_directory_outside_every_workspace_gives_no_root(
        self, trees, tmp_path, monkeypatch
    ):
        """No second walk: the working directory is not asked when the name fails."""
        main, _worktree = trees
        monkeypatch.chdir(main)
        outside = tmp_path / "elsewhere"
        outside.mkdir()
        env = {PROJECT_DIR: str(outside)}

        workspace.declare_session_end(env)

        assert workspace.session_root(env) == (None, PROJECT_DIR)
        assert workspace.resolve_log_dir(SID, env) == os.path.join(
            tempfile.gettempdir(), "ivy-observability", "sessions", SID
        )


def _hook_env(tmp_path: Path, project_dir: Path | None) -> dict[str, str]:
    """A hook's environment with every ambient root, id and record override removed."""
    env = os.environ.copy()
    for name in (
        "IVY_WORKSPACE_ROOT",
        "IVY_OBSERVABILITY_DIR",
        "IVY_SESSION_ID",
        "CLAUDE_SESSION_ID",
        "CLAUDE_CODE_SESSION_ID",
        PROJECT_DIR,
    ):
        env.pop(name, None)
    scratch = tmp_path / "scratch"
    scratch.mkdir(exist_ok=True)
    env["TMPDIR"] = str(scratch)
    env["IVY_OBSERVABILITY_ENABLED"] = "1"
    env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
    env["PANTHER_IVY_STATUSLINE_CACHE_ROOT"] = str(tmp_path / "cache")
    env["IVY_MCP_PORT_DIR"] = str(tmp_path / "ports")
    # No PID file is seeded in any Session folder: with none to judge, the cleanup
    # hook does not ask ``ps``, which a sandbox can refuse.
    if project_dir is not None:
        env[PROJECT_DIR] = str(project_dir)
    return env


def _run_hook(
    script: str, *args: str, cwd: Path, env: dict[str, str], event: str = "SessionEnd"
) -> subprocess.CompletedProcess:
    payload = {"session_id": SID, "hook_event_name": event, "cwd": str(cwd)}
    if event == "SessionEnd":
        payload["reason"] = "prompt_input_exit"
    return subprocess.run(
        [sys.executable, str(SCRIPTS / script), *args],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=False,
        cwd=str(cwd),
        env=env,
        timeout=20,
    )


class TestTheObserver:
    """``observe.py`` files the SessionEnd row and its outcome rows together."""

    def test_session_end_files_its_rows_in_the_project_directorys_record(
        self, tmp_path, trees
    ):
        main, worktree = trees
        record = _record(worktree)
        record.mkdir(parents=True)
        tool_row = {"event_type": "PreToolUse", "payload": {"tool_name": IVY_TOOL}}
        (record / "hook-events.jsonl").write_text((json.dumps(tool_row) + "\n") * 2)

        proc = _run_hook(
            "observability/observe.py",
            "--event",
            "SessionEnd",
            cwd=main,
            env=_hook_env(tmp_path, worktree),
        )

        assert proc.returncode == 0, proc.stderr
        last = _rows(record / "hook-events.jsonl")[-1]
        assert last["event_type"] == "SessionEnd"
        assert last["payload"]["root_source"] == PROJECT_DIR
        assert last["payload"]["total_tool_calls"] == 2
        phases = [
            row["phase"]
            for row in _rows(record / "hook-outcomes.jsonl")
            if row["event"] == "SessionEnd"
        ]
        assert phases == ["start", "end"]
        assert not (main / ".observability").exists()

    def test_another_event_keeps_the_working_directory(self, tmp_path, trees):
        main, worktree = trees

        proc = _run_hook(
            "observability/observe.py",
            "--event",
            "Stop",
            cwd=main,
            env=_hook_env(tmp_path, worktree),
            event="Stop",
        )

        assert proc.returncode == 0, proc.stderr
        assert _rows(_record(main) / "hook-events.jsonl")[-1]["event_type"] == "Stop"
        assert not (worktree / ".observability").exists()

    def test_session_end_with_no_project_directory_keeps_the_working_directory(
        self, tmp_path, trees
    ):
        main, worktree = trees

        proc = _run_hook(
            "observability/observe.py",
            "--event",
            "SessionEnd",
            cwd=main,
            env=_hook_env(tmp_path, None),
        )

        assert proc.returncode == 0, proc.stderr
        last = _rows(_record(main) / "hook-events.jsonl")[-1]
        assert last["event_type"] == "SessionEnd"
        assert last["payload"]["root_source"] == "cwd"
        assert not (worktree / ".observability").exists()


def _seed_journal(tree: Path) -> None:
    """One journal row of this session in ``tree``'s ``bgp`` home."""
    state = tree / "protocol-testing" / "bgp" / ".panther-ivy"
    state.mkdir(parents=True)
    row = {
        "ts": "2026-01-01T09:00:00+00:00",
        "type": "phase_transition",
        "workflow": "refine",
        "phase": "3",
        "event_id": "ev-1",
        "session_id": SID,
        "payload": {"from": "2", "to": "3"},
    }
    (state / "workflow-journal.yaml").write_text(yaml.safe_dump([row]))


class TestTheSummary:
    """``render/summary/main.py`` reads the journal and writes the summary in one tree."""

    def test_session_end_reads_and_writes_in_the_project_directorys_tree(
        self, tmp_path, trees
    ):
        main, worktree = trees
        _seed_journal(worktree)

        proc = _run_hook(
            "render/summary/main.py", cwd=main, env=_hook_env(tmp_path, worktree)
        )

        assert proc.returncode == 0, proc.stderr
        summary = _record(worktree) / "session-summary.md"
        assert summary.is_file(), proc.stdout
        assert "## Refine (bgp)" in summary.read_text()
        assert str(summary) in proc.stdout, proc.stdout
        assert not (main / ".observability").exists()

    def test_session_end_with_no_project_directory_reads_the_working_directorys_tree(
        self, tmp_path, trees
    ):
        main, worktree = trees
        _seed_journal(worktree)

        proc = _run_hook(
            "render/summary/main.py", cwd=main, env=_hook_env(tmp_path, None)
        )

        assert proc.returncode == 0, proc.stderr
        assert "no ivy activity this session" in proc.stdout, proc.stdout
        assert not (_record(worktree) / "session-summary.md").exists()
