"""The two session-directory resolvers agree, and so do the two enabled defaults.

The launcher delegates its session directory to the plugin's
``lib.hook_utils.resolve_log_dir`` because the engine is not importable from
the launcher's Python; the engine resolves its own files through
``resolve_session_log_dir``. No third copy of the precedence is allowed, so
this pins the two existing ones equal on the two levels where they must agree
(an explicit ``IVY_OBSERVABILITY_DIR``; the workspace root), and records the
one level where they differ: with neither set, the engine says ``/tmp`` and the
plugin says the process's tempdir. The folder there has one name on both sides,
which carries the user's id: the temp folder can be shared, and one user cannot
write in the folder another made there. A launcher started outside any workspace
takes the plugin's answer and hands the engine that root as
``IVY_OBSERVABILITY_DIR``, so a server it starts meets the engine's own last
resort on no path.

``IVY_OBSERVABILITY_ENABLED`` defaults ON on both surfaces. The engine's
default is read from its source by path, as the registry parity tests do
(ADR-0002: hooks never import the engine, and neither do their tests) -- with
``ast``, because the regex it replaced pinned a ``_bool_env(`` call the engine
had dropped and failed at the engine's committed HEAD.
"""

from __future__ import annotations

import ast
import importlib.util
import os
import sys
import tempfile
from pathlib import Path

import pytest

from tests import _parity
from tests._module_table import drop_modules

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.hook_utils import resolve_log_dir  # noqa: E402

ENGINE_SESSION = "ivy_lsp/infra/observability/session.py"
ENGINE_CONFIG = "ivy_lsp/infra/config.py"
HOOK_SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"

_SID = "parity-session"


@pytest.fixture
def engine_resolver():
    engine_session = _parity.require_engine(ENGINE_SESSION)
    spec = importlib.util.spec_from_file_location("engine_session_under_test", engine_session)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # The module defines dataclasses, which look their module up in sys.modules.
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
        yield module.resolve_session_log_dir
    finally:
        drop_modules(spec.name)


def test_an_explicit_observability_dir_resolves_the_same(monkeypatch, tmp_path, engine_resolver):
    monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "obs"))
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path / "ws"))

    assert resolve_log_dir(_SID) == str(engine_resolver(_SID))
    assert resolve_log_dir(_SID) == str(tmp_path / "obs" / "sessions" / _SID)


def test_the_workspace_root_level_resolves_the_same(monkeypatch, tmp_path, engine_resolver):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    monkeypatch.delenv("IVY_OBSERVABILITY_DIR", raising=False)
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(workspace))

    assert resolve_log_dir(_SID) == str(engine_resolver(_SID))
    assert resolve_log_dir(_SID) == str(workspace / ".observability" / "sessions" / _SID)


def test_the_last_resort_differs_between_the_engine_and_the_plugin(monkeypatch, engine_resolver):
    monkeypatch.delenv("IVY_OBSERVABILITY_DIR", raising=False)
    monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
    # The suite points the engine's runtime directory under tmp_path; this level
    # reads the engine's default.
    monkeypatch.delenv("IVY_LSP_RUNTIME_DIR", raising=False)
    monkeypatch.chdir(tempfile.gettempdir())

    engine = str(engine_resolver(_SID))
    name = f"ivy-observability-{os.getuid()}"
    assert engine == f"/tmp/{name}/sessions/{_SID}"
    # The plugin's third level is the process's tempdir, which the sandbox
    # reaps between sessions. A launcher that reaches this
    # level hands the engine the plugin's root, so the two never meet in a
    # server it starts.
    assert resolve_log_dir(_SID).endswith(f"/{name}/sessions/{_SID}")


def _plugin_observability_reads() -> list[tuple[str, list[object]]]:
    """Every ``plugin_flag("observability_enabled", ...)`` call under hooks/scripts."""
    found = []
    for path in sorted(HOOK_SCRIPTS.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
                continue
            if node.func.id != "plugin_flag" or not node.args:
                continue
            args = [arg.value if isinstance(arg, ast.Constant) else None for arg in node.args]
            if args[0] == "observability_enabled":
                found.append((str(path.relative_to(HOOK_SCRIPTS)), args))
    return found


def _engine_key_row(name: str) -> dict[str, object]:
    """The engine's ``_Key(<name>, ...)`` row, positional and keyword fields alike."""
    fields = ("name", "kind", "env", "default")
    engine_config = _parity.require_engine(ENGINE_CONFIG)
    for node in ast.walk(ast.parse(engine_config.read_text())):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
            continue
        if node.func.id != "_Key" or not node.args:
            continue
        first = node.args[0]
        # Other rows carry names (``_TOOL_TIMEOUT_SCALE_ENV``), so match first.
        if not (isinstance(first, ast.Constant) and first.value == name):
            continue
        row: dict[str, object] = {
            field: ast.literal_eval(arg) for field, arg in zip(fields, node.args)
        }
        for keyword in node.keywords:
            row[str(keyword.arg)] = ast.literal_eval(keyword.value)
        return row
    raise AssertionError(f"no _Key({name!r}, ...) row in {engine_config}")


def test_observability_is_enabled_by_default_on_both_surfaces():
    reads = _plugin_observability_reads()
    assert reads, "no hook reads the observability_enabled option any more"
    for where, args in reads:
        assert args == ["observability_enabled", "IVY_OBSERVABILITY_ENABLED", True], where
    row = _engine_key_row("observability_enabled")
    assert row["kind"] == "bool"
    assert row["env"] == "IVY_OBSERVABILITY_ENABLED"
    assert row["default"] is True
    assert row["option_env"] == "CLAUDE_PLUGIN_OPTION_OBSERVABILITY_ENABLED"
