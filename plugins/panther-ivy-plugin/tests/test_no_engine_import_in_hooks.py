"""ADR-0002: no hook script or hook library imports the engine.

A hook runs in the plugin's own Python with no promise that ivy_lsp is importable, so an
optional import made behaviour depend on which interpreter spawned the hook --
and the value it changed was the session id every per-session file is keyed by.
"""

import ast
import pathlib

import pytest

pytestmark = pytest.mark.unit

HOOKS_DIR = pathlib.Path(__file__).parents[1] / "hooks" / "scripts"


def _engine_imports(path: pathlib.Path) -> list[int]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(alias.name.split(".")[0] == "ivy_lsp" for alias in node.names):
                lines.append(node.lineno)
        elif isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[0] == "ivy_lsp":
                lines.append(node.lineno)
    return lines


def test_hooks_never_import_the_engine():
    offenders = {
        str(p.relative_to(HOOKS_DIR)): _engine_imports(p)
        for p in sorted(HOOKS_DIR.rglob("*.py"))
        if "__pycache__" not in p.parts and _engine_imports(p)
    }
    assert offenders == {}, f"ivy_lsp imported under hooks/: {offenders}"
