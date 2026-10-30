"""The hooks' pointer resolver says why a pointer does not resolve in the engine's words.

Hooks never import the engine, so a record writer on each side resolves its citations with its
own resolver: ``hooks/scripts/lib/workflow_state/pointer_resolver.py`` here,
``ivy_lsp/mcp/tools/pointer_resolver.py`` there. A citation's ``unresolved`` reason is read back by
the Standing report and the Derivation dossier whoever wrote it, so the two must give one pointer
one reason. Both files are read as source: every ``Unresolvable(...)`` reason template is compared,
apart from the two differences the hooks' module documents (a writer's time budget, and finding a
session's Session folder by its id).
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests import _parity

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
HOOK_RESOLVER = PLUGIN_ROOT / "hooks" / "scripts" / "lib" / "workflow_state" / "pointer_resolver.py"
ENGINE_RESOLVER = "ivy_lsp/mcp/tools/pointer_resolver.py"

#: Reasons only the hooks give: a writer's time budget ran out; a session's folder found by id.
HOOK_ONLY = {"OUT_OF_TIME", "f'no Session folder for session {log}'"}
#: Reasons only the engine gives: it looks for Session folders beside its own.
ENGINE_ONLY = {"'no Session folder is visible to the engine'"}


def _reasons(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {
        ast.unparse(node.args[0])
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "Unresolvable"
        and node.args
    }


def test_every_reason_template_is_the_engines():
    engine = _reasons(_parity.require_engine(ENGINE_RESOLVER))
    hooks = _reasons(HOOK_RESOLVER)
    assert hooks - HOOK_ONLY == engine - ENGINE_ONLY, (
        f"only in the hooks' resolver: {sorted(hooks - HOOK_ONLY - engine)}; "
        f"only in the engine's ({ENGINE_RESOLVER} in ivy-lsp): {sorted(engine - ENGINE_ONLY - hooks)}"
    )


def test_the_documented_differences_are_still_differences():
    engine = _reasons(_parity.require_engine(ENGINE_RESOLVER))
    hooks = _reasons(HOOK_RESOLVER)
    assert HOOK_ONLY <= hooks and not HOOK_ONLY & engine
    assert ENGINE_ONLY <= engine and not ENGINE_ONLY & hooks


def test_the_payload_serialization_is_the_engines():
    engine = ast.parse(_parity.require_engine(ENGINE_RESOLVER).read_text(encoding="utf-8"))
    hooks = ast.parse(HOOK_RESOLVER.read_text(encoding="utf-8"))

    def body(tree: ast.Module) -> str:
        [fn] = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "payload_bytes"]
        return ast.unparse(fn.body[-1])

    assert body(hooks) == body(engine)
