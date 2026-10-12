"""Unit tests for mcp_failure_count / bump_mcp_failures / reset_mcp_failures.

These helpers own the MCP circuit-breaker persistence: every PreToolUse on
an ivy tool reads the current failure count via mcp_failure_count, every
definitive MCP failure adds one via bump_mcp_failures, and a healthy check
closes the circuit via reset_mcp_failures. If the count reads stale or a
bump is silently lost, the circuit breaker either blocks legitimate tool
calls or lets a crashed MCP server keep being called. These tests pin the
bump/reset contract, the TTL auto-reset, the unknown-session fail-closed
path, and the exactness of the count under concurrent bumpers.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path
from typing import Any

import pytest

HOOKS_SCRIPTS = Path(__file__).resolve().parent.parent / "hooks" / "scripts"
sys.path.insert(0, str(HOOKS_SCRIPTS))


def _load_module() -> Any:
    spec = importlib.util.spec_from_file_location(
        "lib.hook_utils", HOOKS_SCRIPTS / "lib" / "hook_utils" / "__init__.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def mod(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Load hook_utils with the state path scoped to a tmp workspace."""
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setenv("IVY_SESSION_ID", "test-session")
    return _load_module()


def test_bump_counts_and_reset_clears(mod: Any) -> None:
    payload = {"session_id": "h1"}
    assert mod.mcp_failure_count(payload) == 0
    assert mod.bump_mcp_failures(payload) == 1
    assert mod.bump_mcp_failures(payload) == 2
    assert mod.mcp_failure_count(payload) == 2
    mod.reset_mcp_failures(payload)
    assert mod.mcp_failure_count(payload) == 0


def test_expires_after_300s_by_mtime(mod: Any, tmp_path: Path) -> None:
    payload = {"session_id": "h2"}
    mod.bump_mcp_failures(payload)
    path = tmp_path / "observability" / "sessions" / "h2" / "mcp-health-state.json"
    old = time.time() - 301
    os.utime(path, (old, old))
    assert mod.mcp_failure_count(payload) == 0
    assert mod.bump_mcp_failures(payload) == 1


def test_unknown_session_keeps_nothing(
    mod: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A session the store cannot key fails closed: no count, no files.

    ``IVY_WORKSPACE_ROOT`` is deleted alongside the three session vars
    because the key chain does not stop at the environment -- its last link
    reads the workspace session file for the resolved root, so leaving the
    ``mod`` fixture's root in place would let the id resolve after all.
    """
    for var in (
        "IVY_SESSION_ID",
        "CLAUDE_SESSION_ID",
        "CLAUDE_CODE_SESSION_ID",
        "IVY_WORKSPACE_ROOT",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.chdir(tmp_path)
    assert mod.bump_mcp_failures({}) == 0
    assert mod.mcp_failure_count({}) == 0
    assert not any(tmp_path.rglob("mcp-health-state.json"))


_WORKER_SCRIPT = textwrap.dedent(
    """
    import sys
    sys.path.insert(0, {hooks_scripts!r})
    from lib.hook_utils import bump_mcp_failures
    for _ in range({iterations}):
        bump_mcp_failures({{"session_id": "h-race"}})
    """
)


def test_concurrent_bumps_are_all_counted(mod: Any) -> None:
    """Every bump from every process lands -- the increment is inside the lock.

    Replaces ``test_concurrent_writers_never_corrupt_the_state_file``, which
    could only assert ``1 <= count <= N*K``: the old helpers locked the read
    and the write independently, so the read-modify-write sequence lost
    updates by design and an exact total was unavailable to assert. The slot
    runs the increment inside ``update``'s ``fn``, under the slot's flock, so
    the exact total is now the contract -- and an inexact assertion here
    would no longer distinguish a working lock from a missing one.

    This is also the file's live multi-process proof, which
    ``tests/test_journal_integrity.py`` cites by name; the ``env=`` keyword
    is load-bearing twice over, satisfying that file's subprocess lint and
    carrying ``IVY_OBSERVABILITY_DIR`` to the children.
    """
    n_workers = 8
    iterations = 10
    env = {**os.environ}
    worker_src = _WORKER_SCRIPT.format(
        hooks_scripts=str(HOOKS_SCRIPTS),
        iterations=iterations,
    )

    procs = [
        subprocess.Popen(
            [sys.executable, "-c", worker_src],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        for _ in range(n_workers)
    ]
    for p in procs:
        _, err = p.communicate(timeout=30)
        assert p.returncode == 0, err.decode(errors="replace")

    assert mod.mcp_failure_count({"session_id": "h-race"}) == n_workers * iterations
