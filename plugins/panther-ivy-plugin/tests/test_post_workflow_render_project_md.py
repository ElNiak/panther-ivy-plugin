"""Tests for hooks/scripts/render/project-md.py."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import yaml

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
HOOK = PLUGIN_ROOT / "hooks" / "scripts" / "render/project-md.py"


def _load_module():
    """Import project-md.py fresh by path (hyphenated filename)."""
    spec = importlib.util.spec_from_file_location("b4_project_md", HOOK)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _seed_workspace_root(root: Path) -> None:
    """Mark ``root`` as a workspace root the launcher's rule finds."""
    (root / "protocol-testing").mkdir(parents=True, exist_ok=True)


def _seed_protocol(root: Path, protocol: str) -> Path:
    protocol_dir = root / "protocol-testing" / protocol
    panther_dir = protocol_dir / ".panther-ivy"
    panther_dir.mkdir(parents=True, exist_ok=True)
    # A bare list, matching the on-disk root schema.py documents and the 826
    # live entries use. The former `{"events": []}` dict root was an obsolete
    # shape that only looked valid because load_entries silently returned []
    # for any non-list.
    (panther_dir / "workflow-journal.yaml").write_text(yaml.safe_dump([]))
    return protocol_dir


def _run_hook(payload: dict, cwd: Path) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    # Neutralise so launcher_workspace_root() resolves only via the ancestor
    # probe this test controls (from cwd), not via an ambiently set
    # IVY_WORKSPACE_ROOT short-circuiting that resolution to an unrelated
    # real workspace.
    env.pop("IVY_WORKSPACE_ROOT", None)
    env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
    return subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=False,
        cwd=str(cwd),
        env=env,
    )


def test_hook_invokes_render_for_set_action(tmp_path):
    _seed_workspace_root(tmp_path)
    protocol_dir = _seed_protocol(tmp_path, "bgp")
    payload = {
        "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
        "tool_input": {
            "action": "set",
            "workflow": "build",
            "phase": "1",
            "protocol": "bgp",
        },
    }
    proc = _run_hook(payload, tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert (protocol_dir / "PROJECT.md").exists()


def test_hook_invokes_render_for_clear_action(tmp_path):
    _seed_workspace_root(tmp_path)
    protocol_dir = _seed_protocol(tmp_path, "bgp")
    payload = {
        "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
        "tool_input": {"action": "clear", "protocol": "bgp"},
    }
    proc = _run_hook(payload, tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert (protocol_dir / "PROJECT.md").exists()


def test_hook_skips_silently_for_get_action(tmp_path):
    _seed_workspace_root(tmp_path)
    _seed_protocol(tmp_path, "bgp")
    payload = {
        # With a session, as the runtime sends it: without one the outcome
        # record's "not written" WARN leads the line (hook-review ticket 44).
        "session_id": "render-project-md-test",
        "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
        "tool_input": {"action": "get"},
    }
    proc = _run_hook(payload, tmp_path)
    assert proc.returncode == 0
    # No PROJECT.md regenerated -- the intent this always protected. Since
    # 2026-09-09 the hook says so with an [ivy-noop] line rather than returning
    # silently, so "did not regenerate" is distinguishable from "did not run".
    assert not (tmp_path / "protocol-testing" / "bgp" / "PROJECT.md").exists()
    out = json.loads(proc.stdout)
    assert out["systemMessage"].startswith("[ivy-noop]")
    assert "set/clear" in out["systemMessage"]


def test_hook_no_op_when_no_workspace_root(tmp_path):
    payload = {
        "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
        "tool_input": {"action": "set", "workflow": "build", "protocol": "bgp"},
    }
    proc = _run_hook(payload, tmp_path)
    assert proc.returncode == 0
    output = json.loads(proc.stdout) if proc.stdout.strip() else {}
    assert "[ivy-project-md] no-op" in output.get("systemMessage", "")


def test_named_protocol_beats_the_active_workspace(tmp_path):
    """`protocol="quic"` under a `bgp` workspace must regenerate QUIC's PROJECT.md.

    Ticket 05, H2. The MCP tool honours the `protocol` parameter and writes
    quic's active-workflow YAML; this hook read the workspace-global
    `active_group` instead and regenerated **bgp's** PROJECT.md from that write.
    Both protocols ended up wrong: bgp's warm-resume view described a workflow
    bgp never ran, and quic's stayed stale.

    `active_group` is shared mutable state any session can repoint; the
    parameter on the call that triggered this hook cannot be.
    """
    _seed_workspace_root(tmp_path)
    _seed_protocol(tmp_path, "bgp")
    quic_dir = _seed_protocol(tmp_path, "quic")

    payload = {
        "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
        "tool_input": {
            "action": "set",
            "workflow": "build",
            "phase": "1",
            "protocol": "quic",
        },
    }
    proc = _run_hook(payload, tmp_path)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    message = out.get("systemMessage", "")
    assert "quic" in message, message
    assert "protocol-testing/bgp/PROJECT.md" not in message, message
    # The rendered file is the real evidence -- a message naming quic while
    # writing bgp's file would pass a message-only assertion.
    assert (quic_dir / "PROJECT.md").exists(), "quic's PROJECT.md was not written"


def test_a_set_that_names_no_protocol_renders_nothing(tmp_path):
    """Journal map ticket 06 (landed by 16): the workspace is not a destination.

    The engine refuses a `set` without `protocol`, so this hook has nothing to
    render; until 2026-09-22 it fell back to the workspace-global active group
    and regenerated whichever protocol someone last selected.
    """
    _seed_workspace_root(tmp_path)
    bgp_dir = _seed_protocol(tmp_path, "bgp")

    payload = {
        "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
        "tool_input": {
            "action": "set",
            "workflow": "build",
            "phase": "1",
        },
    }
    proc = _run_hook(payload, tmp_path)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    assert "named no protocol" in out.get("systemMessage", ""), out
    assert not (bgp_dir / "PROJECT.md").exists()


def test_the_plugin_home_keeps_no_project_md(tmp_path):
    """`protocol="plugin"` addresses protocol-testing/.panther-ivy/ (06 ruling 5);
    PROJECT.md is a per-protocol view, so the plugin home renders none.
    """
    _seed_workspace_root(tmp_path)
    _seed_protocol(tmp_path, "bgp")

    payload = {
        "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
        "tool_input": {
            "action": "set",
            "workflow": "meta",
            "phase": "init",
            "protocol": "plugin",
        },
    }
    proc = _run_hook(payload, tmp_path)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    assert "plugin home" in out.get("systemMessage", ""), out
    assert not (tmp_path / "protocol-testing" / "PROJECT.md").exists()


def test_hook_resolves_protocol_dir_against_the_launchers_root_not_cwd(tmp_path):
    """Regression test for the real production topology: cwd is the PANTHER
    project root, while protocol-testing/ lives several levels down, under
    panther/plugins/services/testers/panther_ivy/ -- the panther_ivy
    submodule root the launcher's rule finds. The hook once rebuilt
    protocol_dir from raw cwd, so protocol-testing/<workspace>/ never existed
    under cwd and it silently took the no-op branch on every set/clear in
    this topology; it later found the root only through a workspace-wide
    state file that nothing writes any more, so a workspace without one
    no-op'd too.

    tmp_path is deliberately NOT the workspace root: seeding both under one
    directory (as the other tests here do, for setup simplicity) makes
    resolving against cwd accidentally correct and would not catch this bug.
    """
    workspace_root = (
        tmp_path / "panther" / "plugins" / "services" / "testers" / "panther_ivy"
    )
    workspace_root.mkdir(parents=True)
    _seed_workspace_root(workspace_root)
    protocol_dir = _seed_protocol(workspace_root, "bgp")

    payload = {
        "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
        "tool_input": {"action": "set", "workflow": "build", "protocol": "bgp"},
    }
    proc = _run_hook(payload, tmp_path)
    assert proc.returncode == 0, proc.stderr
    output = json.loads(proc.stdout) if proc.stdout.strip() else {}
    assert "PROJECT.md updated" in output.get("systemMessage", ""), output
    assert (protocol_dir / "PROJECT.md").exists()


def test_hook_no_op_when_protocol_dir_missing(tmp_path):
    _seed_workspace_root(tmp_path)
    payload = {
        "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
        "tool_input": {"action": "set", "workflow": "build", "protocol": "ghost"},
    }
    proc = _run_hook(payload, tmp_path)
    assert proc.returncode == 0
    output = json.loads(proc.stdout) if proc.stdout.strip() else {}
    assert "[ivy-project-md] no-op" in output.get("systemMessage", "")


def test_hook_emits_marker_on_success(tmp_path):
    _seed_workspace_root(tmp_path)
    _seed_protocol(tmp_path, "bgp")
    payload = {
        "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
        "tool_input": {"action": "set", "workflow": "build", "protocol": "bgp"},
    }
    proc = _run_hook(payload, tmp_path)
    assert proc.returncode == 0
    output = json.loads(proc.stdout)
    assert "[ivy-project-md]" in output.get("systemMessage", "")
    assert "PROJECT.md updated" in output.get("systemMessage", "")


def test_hook_surfaces_corrupt_journal_warning_in_success_message(tmp_path):
    """A corrupt journal makes derive_state() start from an empty event list
    -- the render still "succeeds" and writes a fresh PROJECT.md, but a human
    needs to see that the view was built without history.

    ``load_entries`` now raises ``JournalUnreadableError`` rather than
    returning []; the tolerance lives in render-project-md.py::_load_journal,
    which catches it and pushes a warning. The renderer is read-only, so it
    is not the data-loss path -- append_journal_event quarantines the bytes.
    render-project-md.py drains its warning buffer to stderr; this hook must
    fold that stderr into its own systemMessage rather than dropping it on
    the success path.
    """
    _seed_workspace_root(tmp_path)
    protocol_dir = _seed_protocol(tmp_path, "bgp")
    (protocol_dir / ".panther-ivy" / "workflow-journal.yaml").write_text("{not: a: list")
    payload = {
        "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
        "tool_input": {"action": "set", "workflow": "build", "protocol": "bgp"},
    }
    proc = _run_hook(payload, tmp_path)
    assert proc.returncode == 0, proc.stderr
    output = json.loads(proc.stdout)
    assert "WARN:" in output.get("systemMessage", "")
    assert "PROJECT.md updated" in output.get("systemMessage", "")
    assert (protocol_dir / "PROJECT.md").exists()


def test_hook_exits_nonzero_and_reports_reason_on_render_failure(tmp_path):
    """render-project-md.py's JSON systemMessage is dropped by the harness
    on a non-zero exit (see hook_utils.io.emit_hook_output's contract), so
    the failure reason must survive on stderr instead. Forces a real
    failure -- a read-only protocol dir that write_project_md cannot
    create PROJECT.md inside -- rather than a corrupt-journal shape, which
    is a different, deliberately out-of-scope robustness question.
    """
    _seed_workspace_root(tmp_path)
    protocol_dir = _seed_protocol(tmp_path, "bgp")
    protocol_dir.chmod(0o555)
    try:
        payload = {
            "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
            "tool_input": {"action": "set", "workflow": "build", "protocol": "bgp"},
        }
        proc = _run_hook(payload, tmp_path)
    finally:
        protocol_dir.chmod(0o755)
    assert proc.returncode == 1
    assert "[ivy-project-md] ERROR" in proc.stderr
    assert "PermissionError" in proc.stderr
    assert not (protocol_dir / "PROJECT.md").exists()


def test_hook_emits_noop_and_returns_0_on_render_timeout(tmp_path, monkeypatch, capsys):
    """The renderer subprocess had no timeout under a 5s hook budget. A
    hang there previously hung the whole PostToolUse hook chain; it must
    now bail via emit_noop within the timeout and never block the turn.
    """
    _seed_workspace_root(tmp_path)
    _seed_protocol(tmp_path, "bgp")

    mod = _load_module()
    payload = {
        "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
        "tool_input": {"action": "set", "workflow": "build", "protocol": "bgp"},
    }
    monkeypatch.setattr(mod, "read_stdin", lambda: payload)
    monkeypatch.chdir(tmp_path)

    def _raise_timeout(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout", 4))

    monkeypatch.setattr(mod.subprocess, "run", _raise_timeout)

    result = mod.main()

    assert result == 0
    output = json.loads(capsys.readouterr().out)
    assert output["systemMessage"].startswith("[ivy-noop]")
    assert "timed out" in output["systemMessage"]


def test_render_subprocess_call_passes_a_bounded_timeout():
    """render-project-md.py must not be spawned with no timeout under the
    5s PostToolUse hook budget.
    """
    source = HOOK.read_text(encoding="utf-8")
    assert "timeout=4" in source, (
        "render-project-md.py subprocess call must pass timeout=4 "
        "(5s hook budget minus headroom)"
    )
