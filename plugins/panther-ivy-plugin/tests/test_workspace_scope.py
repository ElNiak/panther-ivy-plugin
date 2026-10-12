"""Tests for hooks/scripts/workspace/scope.py (the PreToolUse edit-scope guard).

Part of B1c: this hook used to read ``IVY_WORKSPACE_ROOT`` directly and
no-op whenever it was unset -- which, since no hook subprocess ever
receives that variable, meant it always no-op'd in production. It now
routes through ``lib.workspace_root.launcher_workspace_root()`` and warns
(rather than blocks) on an out-of-workspace edit.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "hooks" / "scripts" / "workspace" / "scope.py"

_HOOK_SCRIPTS_DIR = str(PLUGIN_ROOT / "hooks" / "scripts")
if _HOOK_SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _HOOK_SCRIPTS_DIR)

from lib.side_state import INFERRED_PROTOCOL, side_state  # noqa: E402


def _seed_two_layer_workspace(cwd: Path) -> tuple[Path, Path]:
    """Build a synthetic panther_ivy workspace two levels below ``cwd``.

    Returns (workspace_root, quic_file_path). The active workspace state
    activates only the ``bgp`` layer; the file under test lives in the
    ``quic`` layer, so it is outside the active scope.
    """
    workspace_root = (
        cwd / "panther" / "plugins" / "services" / "testers" / "panther_ivy"
    )
    bgp_dir = workspace_root / "protocol-testing" / "bgp" / "bgp_stack"
    quic_dir = workspace_root / "protocol-testing" / "quic" / "quic_stack"
    bgp_dir.mkdir(parents=True)
    quic_dir.mkdir(parents=True)
    quic_file = quic_dir / "quic_connection.ivy"
    quic_file.write_text("#lang ivy1.7\n")

    (workspace_root / ".ivyworkspace").write_text(
        json.dumps(
            {
                "workspace_layers": [
                    {"id": "bgp_layer", "include_paths": ["protocol-testing/bgp"]},
                    {"id": "quic_layer", "include_paths": ["protocol-testing/quic"]},
                ],
                "workspace_groups": {"bgp": ["bgp_layer"], "quic": ["quic_layer"]},
            }
        )
    )
    return workspace_root, quic_file


def _run(cwd: Path, file_path: Path) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env.pop("IVY_WORKSPACE_ROOT", None)
    env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
    # The payload names no session, so the hook takes the starting workspace.
    env["IVY_STARTING_WORKSPACE"] = "bgp"
    payload = {"tool_input": {"file_path": str(file_path)}}
    return subprocess.run(
        [sys.executable, str(SCRIPT)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=False,
        cwd=str(cwd),
        env=env,
    )


def test_warns_on_out_of_workspace_edit_without_env_var(tmp_path):
    """F1: cwd sits ABOVE the panther_ivy submodule, IVY_WORKSPACE_ROOT is
    deleted -- the real production topology. Before B1c the hook read the
    env var directly, found it unset, and silently no-op'd every time (the
    scope guard has never fired in production). After B1c it resolves the
    workspace in-process and warns (does not block) on the out-of-scope edit.
    """
    _workspace_root, quic_file = _seed_two_layer_workspace(tmp_path)
    proc = _run(tmp_path, quic_file)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)

    system_message = out.get("systemMessage", "")
    assert "WARNING" in system_message
    assert "quic_connection.ivy" in system_message

    hook_output = out.get("hookSpecificOutput", {})
    assert "permissionDecision" not in hook_output, (
        "warns, permanently -- ruled by hook-review map ticket 18, "
        "'Should workspace/scope.py block or warn?'"
    )
    additional_context = hook_output.get("additionalContext", "")
    assert "Outside the active workspace:" in additional_context
    assert "BLOCKED" not in additional_context
    assert "quic_layer" in additional_context
    assert "'bgp'" in additional_context  # active_group echoed verbatim


def test_cross_protocol_edit_is_detected_across_two_hook_runs(tmp_path, run_hook):
    """The inferred-protocol record carries a layer from one hook process to the next.

    With no selection (no file in the session's folder and no starting
    workspace) the selection has no layers, so ``main()`` runs
    ``_progressive_narrowing``, the branch that models "no workspace has been
    set yet". Run 1 is a first edit in
    ``quic_layer``; run 2 edits ``bgp_layer`` under the same ``session_id`` and
    must recognise run 1's layer, which holds only while the record is the
    ``INFERRED_PROTOCOL`` slot keyed by the session in the payload.
    """
    workspace_root, quic_file = _seed_two_layer_workspace(tmp_path)
    bgp_file = workspace_root / "protocol-testing" / "bgp" / "bgp_stack" / "bgp_open.ivy"
    bgp_file.write_text("#lang ivy1.7\n")

    session_id = "task13-cross-protocol"
    # Taken verbatim by launcher_workspace_root; resolved so that the hook's own
    # os.path.realpath of the file path lands under the same prefix.
    env = {"IVY_WORKSPACE_ROOT": str(workspace_root.resolve())}

    def _edit(path: Path) -> dict:
        return run_hook(
            SCRIPT,
            {"session_id": session_id, "tool_input": {"file_path": str(path)}},
            env=env,
            cwd=tmp_path,
        )

    first_message = _edit(quic_file).get("systemMessage", "")
    assert "first edit in layer 'quic_layer'" in first_message
    assert "cross-protocol edit detected" not in first_message

    second_message = _edit(bgp_file).get("systemMessage", "")
    assert "cross-protocol edit detected" in second_message
    assert "(quic_layer" in second_message  # direction: previous -> current
    assert "bgp_layer)" in second_message

    assert side_state({"session_id": session_id}).read(INFERRED_PROTOCOL) == {
        "inferred_layer": "bgp_layer"
    }
