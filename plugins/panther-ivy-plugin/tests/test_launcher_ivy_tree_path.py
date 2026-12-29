"""Every launcher puts the workspace's Ivy source tree on its server's search path.

A server imports the ``ivy`` package and runs Ivy's compiler from the first ``PYTHONPATH``
entry that holds it. In a PANTHER workspace that must be the panther_ivy directory itself,
not a copy installed in the server's environment: a stale copy cannot load models written
against the current standard library. ``prepend_panther_ivy_to_pythonpath`` in
``scripts/workspace-common.sh`` adds that entry for every launcher, before the engine's
entry is put in front of it, and never writes an empty entry, which Python would read as
the working directory.

Serena's launcher also turns the engine's install check into a refusal, so a Serena-started
server that still imports a copy refuses Ivy work instead of answering from it.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests._launchers import env_value, ivy_server_launch, serena_launch
from tests._shared_helpers import LAUNCHERS

pytestmark = pytest.mark.unit


def _panther_ivy_workspace(tmp_path: Path) -> Path:
    """A panther_ivy-shaped workspace: ``protocol-testing/`` and the ``ivy/`` source tree."""
    workspace = tmp_path / "panther_ivy"
    (workspace / "protocol-testing").mkdir(parents=True)
    (workspace / "ivy").mkdir()
    return workspace


def _engine_tree(tmp_path: Path) -> Path:
    """A tree holding ``ivy_lsp/``, for the launchers to find as the engine's source."""
    source = tmp_path / "engine-src"
    (source / "ivy_lsp").mkdir(parents=True)
    return source


def _launch(
    tmp_path: Path,
    launcher: str,
    extra_env: dict[str, str],
    workspace: Path,
    *,
    with_engine: bool,
) -> tuple[str, str]:
    if launcher == "serena":
        if with_engine:
            extra_env = {**extra_env, "IVY_LSP_DEV_ROOT": str(_engine_tree(tmp_path))}
        return serena_launch(tmp_path, extra_env, workspace=workspace)
    return ivy_server_launch(
        tmp_path, launcher, extra_env, workspace=workspace, dev_root=with_engine
    )


def _search_path(environment: str) -> list[str]:
    value = env_value(environment, "PYTHONPATH")
    assert value is not None, "the server was handed no PYTHONPATH"
    return value.split(":")


@pytest.mark.parametrize("incoming", [None, "/incoming/entry"], ids=["unset", "set"])
@pytest.mark.parametrize("with_engine", [True, False], ids=["engine", "no-engine"])
@pytest.mark.parametrize("launcher", LAUNCHERS)
def test_the_server_imports_ivy_from_the_workspace_tree_with_no_empty_entry(
    tmp_path, launcher, with_engine, incoming
):
    workspace = _panther_ivy_workspace(tmp_path)
    extra_env = {} if incoming is None else {"PYTHONPATH": incoming}

    environment, _ = _launch(
        tmp_path, launcher, extra_env, workspace, with_engine=with_engine
    )

    entries = _search_path(environment)
    assert "" not in entries, entries
    assert str(workspace) in entries, entries
    if incoming is not None:
        assert entries.index(incoming) > entries.index(str(workspace)), entries


@pytest.mark.parametrize("launcher", LAUNCHERS)
def test_the_engines_entry_comes_before_the_ivy_tree(tmp_path, launcher):
    workspace = _panther_ivy_workspace(tmp_path)

    environment, _ = _launch(tmp_path, launcher, {}, workspace, with_engine=True)

    entries = _search_path(environment)
    engine = [i for i, entry in enumerate(entries) if Path(entry, "ivy_lsp").is_dir()]
    assert engine, f"no entry holds ivy_lsp: {entries}"
    assert engine[0] < entries.index(str(workspace)), entries


@pytest.mark.parametrize("with_engine", [True, False], ids=["engine", "no-engine"])
@pytest.mark.parametrize("launcher", LAUNCHERS)
def test_a_workspace_without_an_ivy_tree_adds_no_entry(tmp_path, launcher, with_engine):
    workspace = _panther_ivy_workspace(tmp_path)
    (workspace / "ivy").rmdir()

    environment, _ = _launch(
        tmp_path, launcher, {}, workspace, with_engine=with_engine
    )

    # With nothing to add, a launcher may leave PYTHONPATH unset; set, it holds no
    # empty entry.
    value = env_value(environment, "PYTHONPATH")
    entries = [] if value is None else value.split(":")
    assert str(workspace) not in entries, entries
    assert "" not in entries, entries


def test_serenas_own_source_stays_first(tmp_path):
    workspace = _panther_ivy_workspace(tmp_path)

    environment, _ = _launch(tmp_path, "serena", {}, workspace, with_engine=True)

    entries = _search_path(environment)
    assert entries[0].endswith("/panther-serena/src"), entries


def test_serena_makes_an_ivy_install_mismatch_a_refusal(tmp_path):
    workspace = _panther_ivy_workspace(tmp_path)

    environment, log = _launch(tmp_path, "serena", {}, workspace, with_engine=True)

    assert env_value(environment, "IVY_LSP_REFUSE_ON_MISMATCH") == "1"
    assert f"added {workspace} to PYTHONPATH" in log


@pytest.mark.parametrize("launcher", ["lsp", "mcp"])
def test_the_plugins_own_servers_keep_the_engines_default(tmp_path, launcher):
    workspace = _panther_ivy_workspace(tmp_path)

    environment, _ = _launch(tmp_path, launcher, {}, workspace, with_engine=True)

    assert env_value(environment, "IVY_LSP_REFUSE_ON_MISMATCH") is None
