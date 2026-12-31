"""The hooks' pointer resolver says why a pointer does not resolve in the engine's words.

Hooks never import the engine, so a record writer on each side resolves its citations with its
own resolver: ``hooks/scripts/lib/workflow_state/pointer_resolver.py`` here,
``ivy_lsp/mcp/tools/pointer_resolver.py`` there. A citation's ``unresolved`` reason is read back by
the Standing report and the Derivation dossier whoever wrote it, so the two must give one pointer
one reason. Both files are read as source: every ``Unresolvable(...)`` reason template is compared,
apart from the three differences the hooks' module documents (a writer's time budget, finding a
session's Session folder by its id, and that a hook reads no pointer of a stored record). The texts
that a reason quotes, on a link and of a failed ``git``, are compared too.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

from tests import _parity

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))
HOOK_RESOLVER = PLUGIN_ROOT / "hooks" / "scripts" / "lib" / "workflow_state" / "pointer_resolver.py"
ENGINE_RESOLVER = "ivy_lsp/mcp/tools/pointer_resolver.py"

#: Reasons only the hooks give: a writer's time budget ran out; a session's folder found by id.
HOOK_ONLY = {"OUT_OF_TIME", "f'no Session folder for session {log}'"}
#: Reasons only the engine gives: it looks for Session folders beside its own, and it also reads the
#: file pointers of a stored record, which may name no file outside the workspace.
ENGINE_ONLY = {"'no Session folder is visible to the engine'", "f'{rel} is not read: {exc}'"}

#: Where the engine writes the texts that a reason quotes: file, and functions.
QUOTED = {
    ENGINE_RESOLVER: {"_led_out_by_the_repository"},
    "ivy_lsp/infra/utils/git_reads.py": {"git", "commit_fault", "not_the_users_link"},
    "ivy_lsp/infra/utils/protocol_store.py": {"way_out", "_brought_away"},
}
#: Where the hooks have them.
HOOK_LIB = HOOK_RESOLVER.parents[1]
HOOKS_QUOTED = (HOOK_RESOLVER, HOOK_LIB / "git_env.py", HOOK_LIB / "brought_links.py")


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


def _templates(tree: ast.AST) -> set[str]:
    return {ast.unparse(node) for node in ast.walk(tree) if isinstance(node, ast.JoinedStr)}


@pytest.mark.parametrize("name", QUOTED)
def test_the_texts_that_a_reason_quotes_are_the_engines(name):
    tree = ast.parse(_parity.require_engine(name).read_text(encoding="utf-8"))
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in QUOTED[name]]
    engine = set().union(*map(_templates, functions))
    hooks = set().union(*(_templates(ast.parse(path.read_text(encoding="utf-8"))) for path in HOOKS_QUOTED))
    assert len(functions) == len(QUOTED[name]) and engine
    assert engine - hooks == set()


def test_a_link_of_the_repositorys_has_the_engines_name():
    from lib.brought_links import HELD_BY_THE_REPOSITORY

    engine = _parity.require_engine("ivy_lsp/infra/utils/git_reads.py").read_text(encoding="utf-8")
    assert f'HELD_BY_THE_REPOSITORY = "{HELD_BY_THE_REPOSITORY}"' in engine


def test_the_payload_serialization_is_the_engines():
    engine = ast.parse(_parity.require_engine(ENGINE_RESOLVER).read_text(encoding="utf-8"))
    hooks = ast.parse(HOOK_RESOLVER.read_text(encoding="utf-8"))

    def body(tree: ast.Module) -> str:
        [fn] = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "payload_bytes"]
        return ast.unparse(fn.body[-1])

    assert body(hooks) == body(engine)
