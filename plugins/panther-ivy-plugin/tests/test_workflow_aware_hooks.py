"""Tests for workflow-aware hook scripts (post-write)."""

import json
import os
import tempfile
from pathlib import Path

import yaml

from tests._hook_run import run_hook_script

POST_WRITE_SCRIPT = str(
    Path(__file__).resolve().parent.parent
    / "hooks"
    / "scripts"
    / "render/workflow-aware-annotation.py"
)


def _make_workflow_env(tmpdir: str) -> dict:
    """Create a tmp workspace with an active-workflow file and return env dict."""
    protocol_dir = os.path.join(tmpdir, "protocol-testing")
    state_dir = os.path.join(protocol_dir, ".panther-ivy")
    os.makedirs(state_dir)
    with open(os.path.join(state_dir, "active-workflow"), "w") as f:
        yaml.safe_dump(
            {
                "workflow": "review",
                "phase": "analyze",
                "started": "2026-01-01T00:00:00+00:00",
            },
            f,
        )
    env = os.environ.copy()
    env["IVY_WORKSPACE_ROOT"] = tmpdir
    return env


def _run_hook(payload: dict, env: dict | None) -> dict | None:
    """Run the hook in an empty folder, with ``env`` as its whole environment."""
    with tempfile.TemporaryDirectory() as isolated_cwd:
        return run_hook_script(
            POST_WRITE_SCRIPT, payload, env=env or os.environ,
            inherit=False, cwd=isolated_cwd, timeout=5,
        ) or None


def _run_post_write(file_path: str, env: dict | None = None) -> dict | None:
    # With a session, as the runtime sends it: without one the outcome
    # record's "not written" WARN leads the line (hook-review ticket 44).
    return _run_hook(
        {"session_id": "workflow-aware-test", "tool_input": {"file_path": file_path}}, env
    )


def _run_agent(subagent_type: str, env: dict | None = None) -> dict | None:
    """Invoke the hook's Agent branch and return the parsed envelope."""
    payload = {
        "tool_name": "Agent",
        "tool_input": {
            "subagent_type": subagent_type,
            "prompt": "Verify protocol-testing/bgp/bgp_stack/bgp_connection.ivy",
        },
        "session_id": "11111111-2222-3333-4444-555555555555",
    }
    return _run_hook(payload, env)


def test_agent_dispatch_writes_no_active_agent_section():
    """R6 (hook-review ticket 39): nothing read ``active_agent``, so nothing writes it.

    The Agent branch refreshed a shared-cache ``active_agent`` section on
    every plugin-specialist dispatch, and no renderer ever read it
    (``scripts/statusline/cache.sh``). It also ran at PostToolUse — after the
    dispatched agent had already returned — so the section named the agent
    that had just finished. Deleted rather than moved: the `[ivy-state]` line
    below already says which agent was dispatched.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        env = _make_workflow_env(tmpdir)
        out = _run_agent("panther-ivy-plugin:ivy-refiner-agent", env=env)

    assert out is not None
    assert "ivy-refiner-agent" in out.get("systemMessage", "")
    cache_root = Path(os.environ["PANTHER_IVY_STATUSLINE_CACHE_ROOT"])
    written = [
        section
        for cache in cache_root.rglob("statusline.json")
        for section in json.loads(cache.read_text())
    ]
    assert "active_agent" not in written, written


def test_post_write_no_workflow_suggests_review():
    env = os.environ.copy()
    env.pop("IVY_WORKSPACE_ROOT", None)
    output = _run_post_write("/some/path/model.ivy", env=env)
    assert output is not None
    ctx = output["hookSpecificOutput"]["additionalContext"]
    assert "outside of a workflow" in ctx
    assert "review workflow" in ctx


def test_post_write_active_workflow_suppresses_the_hint_not_the_report():
    with tempfile.TemporaryDirectory() as tmpdir:
        env = _make_workflow_env(tmpdir)
        output = _run_post_write("/some/path/model.ivy", env=env)
        # Strict-literal hook output discipline: every code path emits a
        # status line. Inside a workflow the orientation suggestion is
        # suppressed -- but the statusline write still happened, so the line
        # reports it (hook-review map ticket 31, site 4). It said
        # "[ivy-noop]" until then, which denied a write that had occurred.
        assert output is not None
        assert output.get("systemMessage", "").startswith(
            "[ivy-state] recorded test_file model.ivy to "
        ), f"got: {output.get('systemMessage', '')!r}"
        assert "hookSpecificOutput" not in output or (
            "additionalContext" not in output["hookSpecificOutput"]
        )


def test_post_write_non_ivy_file_silent():
    output = _run_post_write("/some/path/readme.md")
    # Strict-literal scope: no orientation context for non-.ivy files, but
    # the hook still surfaces a [ivy-noop] status line so the user sees it ran.
    assert output is not None
    assert output.get("systemMessage", "").startswith("[ivy-noop]")
    assert "hookSpecificOutput" not in output or (
        "additionalContext" not in output["hookSpecificOutput"]
    )
