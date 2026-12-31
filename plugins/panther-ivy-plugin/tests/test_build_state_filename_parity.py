"""The hooks read the build state from the file the engine writes.

The build workflow's per-protocol record lives in
``<protocol>/.panther-ivy/build-state.yaml``. Its only production writer is
the engine: ``ivy_workflow_state(action="set_build")`` in
``ivy_lsp/mcp/tools/workflow_state.py``, through its ``_BUILD_STATE_FILE``.
The hooks read it through ``lib/workflow_state/context.py::_BUILD_STATE_FILE``.

Until hook-review ticket 43 (2026-09-22) the hook constant said
``scaffold-state.yaml``, a file nothing in production writes. So from
2026-05-01 six hook readers read nothing: the G2/G3/G5 ``layer``, G4's
``protocol`` and ``methodology``, and the session summary's layer table and
decisions. The hooks' own build-state writer had no production caller, so
the unit tests, which seeded through it under the hooks' name, stayed green
throughout. Ticket 41 ruled that the hooks adopt the engine's filename, with
no engine change and no file move.

Two guards follow from that:

* **Parity.** The hook constant is pinned to the engine constant by reading
  the ENGINE SOURCE as text from the checkout ``tests/_parity.py`` finds, as
  ``tests/test_event_types_parity.py`` does. ADR 0002 forbids hooks importing
  the engine. Without an ivy-lsp checkout it fails, unless ``IVY_LSP_ABSENT=1``
  states the absence (``tests/_parity.py``).
* **Readers.** A protocol dir seeded with a ``build-state.yaml`` of bgp's
  live shape must give G2 and G4 their methodology. The seed writes
  the literal filename, never through the constant under test: seeding
  through it would pass whatever the constant said, which is exactly how the
  old name survived.
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from tests import _parity

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_HOOK = PLUGIN_ROOT / "hooks" / "scripts" / "lib" / "workflow_state" / "context.py"
IVY_LSP_TOOL = "ivy_lsp/mcp/tools/workflow_state.py"

_HOOK_SCRIPTS_DIR = str(PLUGIN_ROOT / "hooks" / "scripts")
if _HOOK_SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _HOOK_SCRIPTS_DIR)

from hooks.scripts.posttooluse.gates import gate_handlers as gh  # noqa: E402


def _module_string_constant(py_file: Path, var_name: str) -> str:
    """Return the string literal a module assigns to ``var_name`` at top level.

    Parsed with ``ast`` rather than imported, so the engine module is never
    imported and its dependency chain never loads.

    Args:
        py_file: The Python source file to read.
        var_name: The module-level name whose string value is wanted.

    Returns:
        The assigned string.

    Raises:
        AssertionError: If no top-level assignment of a string literal to
            ``var_name`` exists in the file.
    """
    tree = ast.parse(py_file.read_text())
    for node in tree.body:
        if isinstance(node, ast.AnnAssign):
            targets = [node.target]
        elif isinstance(node, ast.Assign):
            targets = node.targets
        else:
            continue
        if not any(isinstance(t, ast.Name) and t.id == var_name for t in targets):
            continue
        if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            return node.value.value
    raise AssertionError(f"{var_name} not found in {py_file}")


# --- Parity: the hooks' filename is the engine's filename ---------------------


def test_hooks_read_the_build_state_file_the_engine_writes() -> None:
    """``_BUILD_STATE_FILE`` names the same file in the hooks and in the engine.

    A divergence is silent. The hook reader returns ``None`` for a missing
    file, and every gate row omits its methodology. That is the state the
    six readers were in from 2026-05-01 until ticket 43.
    """
    engine = _module_string_constant(
        _parity.require_engine(IVY_LSP_TOOL), "_BUILD_STATE_FILE"
    )
    hooks = _module_string_constant(PLUGIN_HOOK, "_BUILD_STATE_FILE")
    assert hooks == engine, (
        f"The hooks read {hooks!r} but the engine writes {engine!r}; "
        "every build-state reader in the hooks would read nothing."
    )


# --- Readers: a bgp-shaped build state reaches G2 and G4 ----------------------

# The keys and value shapes of protocol-testing/bgp/.panther-ivy/build-state.yaml
# as the engine wrote them (read 2026-09-22), cut down to two layers.
_BGP_SHAPED_BUILD_STATE = {
    "decisions": ["All 14 layers present - extend existing files only"],
    "layers": {
        "bgp_error_code": {"file": "bgp_stack/bgp_error_code.ivy", "status": "exists"},
        "bgp_fsm": {"file": "bgp_stack/bgp_fsm.ivy", "status": "exists"},
    },
    "methodology": "nct",
    "open_items": ["Submodule pointer in PANTHER parent not yet updated"],
    "protocol": "bgp",
    "started": "2026-04-14T15:28:00Z",
    "workflow": "workflow-build",
}


@pytest.fixture
def bgp_protocol_dir(tmp_path: Path) -> Path:
    """A protocol dir holding only the engine's ``build-state.yaml``."""
    proto = tmp_path / "protocol-testing" / "bgp"
    state_dir = proto / ".panther-ivy"
    state_dir.mkdir(parents=True)
    (state_dir / "build-state.yaml").write_text(yaml.safe_dump(_BGP_SHAPED_BUILD_STATE))
    return proto


def test_g2_reads_the_methodology_and_names_no_layer(
    bgp_protocol_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``dispatch_g2`` reads the methodology here and resolves no layer.

    A build's blueprint is work tickets, so the gate row carries the edited
    file as its artifact and no ``layer``, and the directive has no layer
    line, even beside a ``layers`` block written before.
    """
    monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "obs"))
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
    edited = bgp_protocol_dir / "bgp_stack" / "bgp_fsm.ivy"
    gh.dispatch_g2(
        {
            "file_path": str(edited),
            "protocol_dir": str(bgp_protocol_dir),
            "workflow_ctx": SimpleNamespace(workflow="build", phase="2"),
            "hook_input": {},
        }
    )
    journal = yaml.safe_load(
        (bgp_protocol_dir / ".panther-ivy" / "workflow-journal.yaml").read_text()
    )
    (row,) = [e for e in journal if e["type"] == "gate_dispatched"]
    assert row["payload"]["gate"] == "g2"
    assert row["payload"]["methodology"] == "nct"
    assert "layer" not in row["payload"]
    directive = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"]
    assert "Layer" not in directive


def test_g4_reads_the_methodology_from_the_engines_build_state(bgp_protocol_dir: Path) -> None:
    """``record/workflow-error.py``'s G4 path reads protocol and methodology here."""
    state = gh.get_scaffold_state_safe(str(bgp_protocol_dir)) or {}
    assert state.get("methodology") == "nct"
    assert state.get("protocol") == "bgp"
