"""Tests for WorkflowContext.current() helper."""

import importlib
import sys
from pathlib import Path

import pytest

from tests._active_workflow import seed_active_workflow

pytestmark = pytest.mark.unit

_HOOK_SCRIPTS_DIR = str(Path(__file__).resolve().parent.parent / "hooks" / "scripts")


@pytest.fixture(autouse=True)
def _patch_sys_path():
    sys.path.insert(0, _HOOK_SCRIPTS_DIR)
    yield
    sys.path.remove(_HOOK_SCRIPTS_DIR)
    # Drop the package AND every loaded submodule so the next test gets a
    # fresh module-level state for things like _WARNED_UNKNOWN_FIELDS.
    # Without this, any test (including collection-time imports from peer
    # test files) that loads lib.workflow_state.context leaves a populated
    # warned-fields set behind, and the subsequent unknown-keys assertion
    # finds zero new warnings.
    for mod_name in list(sys.modules):
        if mod_name == "lib.workflow_state" or mod_name.startswith("lib.workflow_state."):
            del sys.modules[mod_name]


def _import_module():
    if "lib.workflow_state" in sys.modules:
        return importlib.reload(sys.modules["lib.workflow_state"])
    return importlib.import_module("lib.workflow_state")


class TestWorkflowContextCurrent:
    def test_returns_none_when_protocol_dir_missing(self, monkeypatch, tmp_path):
        # No protocol-testing/ subdir anywhere reachable.
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        monkeypatch.chdir(tmp_path)
        mod = _import_module()
        assert mod.WorkflowContext.current() is None

    def test_returns_none_when_state_file_missing(self, monkeypatch, tmp_path):
        # Protocol dir resolves but no active-workflow file.
        (tmp_path / "protocol-testing" / "bgp").mkdir(parents=True)
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        monkeypatch.chdir(tmp_path)
        mod = _import_module()
        assert mod.WorkflowContext.current() is None

    def test_returns_populated_context(self, monkeypatch, tmp_path):
        from lib.hook_utils import drain_warnings

        protocol_dir = tmp_path / "protocol-testing" / "bgp"
        protocol_dir.mkdir(parents=True)
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        monkeypatch.chdir(tmp_path)
        mod = _import_module()
        seed_active_workflow(str(protocol_dir), "build", "modeling")
        ctx = mod.WorkflowContext.current(protocol="bgp")
        assert ctx is not None
        assert ctx.protocol_dir == str(protocol_dir)
        assert ctx.workflow == "build"
        assert ctx.phase == "modeling"
        assert ctx.started is not None  # Written by the engine's set, seeded here
        # Regression guard: last_activity is written by the engine's set (seeded
        # here in its shape) and must survive WorkflowContext's field filter. If
        # _WORKFLOW_CONTEXT_FIELDS and the dataclass field ever drift apart
        # again, this either goes back to None (frozenset missing the key,
        # so it's filtered out before construction) or the whole call raises
        # TypeError (dataclass missing the key, so **filtered passes an
        # argument the constructor doesn't accept).
        assert ctx.last_activity is not None
        assert drain_warnings() == [], (
            "a real active-workflow file must not trip the 'dropped unknown "
            "fields' warning for a field the schema itself writes"
        )
        # post-refactor: WorkflowContext exposes only 4 state fields + protocol_dir
        assert not hasattr(ctx, "invocation_depth")
        assert not hasattr(ctx, "caller")

    def test_warns_and_drops_unknown_yaml_keys(self, monkeypatch, tmp_path):
        """Schema drift: unknown keys (including legacy invocation_depth / caller
        from the pre-cluster-1 schema) are dropped, and a WARN is buffered for the
        calling hook to surface via emit_hook_output's auto-drain prepend.
        """
        import yaml

        protocol_dir = tmp_path / "protocol-testing" / "bgp"
        state_dir = protocol_dir / ".panther-ivy"
        state_dir.mkdir(parents=True)
        with open(state_dir / "active-workflow", "w") as f:
            yaml.safe_dump(
                {
                    "workflow": "refine",
                    "phase": "exec",
                    "invocation_depth": 2,
                    "caller": "build",
                    "rogue_field": "should-be-dropped",
                    "another_new_key": 42,
                },
                f,
            )
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        monkeypatch.chdir(tmp_path)
        mod = _import_module()
        # Reset cross-test residue: the autouse fixture deletes the package
        # entry from sys.modules but the loaded submodule keeps its module-
        # level state, so the once-per-key warning suppression set bleeds
        # between tests.
        from lib.workflow_state.context import _WARNED_UNKNOWN_FIELDS
        _WARNED_UNKNOWN_FIELDS.clear()
        from lib.hook_utils import drain_warnings
        drain_warnings()

        ctx = mod.WorkflowContext.current(protocol="bgp")
        assert ctx is not None
        assert ctx.workflow == "refine"
        assert ctx.phase == "exec"
        assert not hasattr(ctx, "invocation_depth")
        assert not hasattr(ctx, "caller")
        assert not hasattr(ctx, "rogue_field")
        assert not hasattr(ctx, "another_new_key")

        warnings = drain_warnings()
        assert len(warnings) == 1
        warn = warnings[0]
        assert "WorkflowContext dropped unknown fields" in warn
        # Legacy fields from pre-cluster-1 schema are now unknown and reported.
        assert "invocation_depth" in warn
        assert "caller" in warn
        assert "rogue_field" in warn
        assert "another_new_key" in warn

        # Second call with the same unknown fields should NOT re-buffer the WARN
        # (one-shot guard prevents hot-path spam).
        mod.WorkflowContext.current(protocol="bgp")
        assert drain_warnings() == []

    def test_returns_none_when_workflow_key_missing(self, monkeypatch, tmp_path):
        """Guard: if active-workflow YAML lacks `workflow`, current() returns None."""
        import yaml

        protocol_dir = tmp_path / "protocol-testing" / "bgp"
        state_dir = protocol_dir / ".panther-ivy"
        state_dir.mkdir(parents=True)
        with open(state_dir / "active-workflow", "w") as f:
            yaml.safe_dump({"phase": "init"}, f)
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        monkeypatch.chdir(tmp_path)
        mod = _import_module()
        assert mod.WorkflowContext.current(protocol="bgp") is None

    def test_allows_missing_phase(self, monkeypatch, tmp_path):
        """`phase` is Optional: current() returns a context with phase=None."""
        import yaml

        protocol_dir = tmp_path / "protocol-testing" / "bgp"
        state_dir = protocol_dir / ".panther-ivy"
        state_dir.mkdir(parents=True)
        with open(state_dir / "active-workflow", "w") as f:
            yaml.safe_dump({"workflow": "refine"}, f)
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        monkeypatch.chdir(tmp_path)
        mod = _import_module()
        ctx = mod.WorkflowContext.current(protocol="bgp")
        assert ctx is not None
        assert ctx.workflow == "refine"
        assert ctx.phase is None
