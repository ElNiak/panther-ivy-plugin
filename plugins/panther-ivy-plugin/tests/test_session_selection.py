"""A hook reads its own session's workspace selection, else the starting workspace.

``lib.hook_utils.session_selection`` is the hooks' one reader. A session's
choice is ``workspace.json`` at the top level of its Session folder, written by
its own MCP server; a session that never chose, and a payload that names no
session, take the starting workspace (the variable ``IVY_STARTING_WORKSPACE``
before the plugin option), resolved against the workspace root's own groups.
No hook reads the workspace root's old shared file.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests import _parity

pytestmark = pytest.mark.unit

_PLUGIN = Path(__file__).resolve().parent.parent
_HOOK_SCRIPTS_DIR = _PLUGIN / "hooks" / "scripts"
_SID = "0b3c5d7e-1111-4222-8333-944455556666"
_PEER = "9f8e7d6c-5555-4444-8333-222211110000"
_OPTION = "CLAUDE_PLUGIN_OPTION_STARTING_WORKSPACE"


@pytest.fixture
def ws_mod(monkeypatch):
    """The hooks' workspace module, with no SessionEnd start declared.

    Every call here passes its own ``environ``, so the module needs no fresh
    import; a fresh one would leave a second copy of ``lib`` behind for the
    tests that run after.
    """
    monkeypatch.syspath_prepend(str(_HOOK_SCRIPTS_DIR))
    import lib.hook_utils.workspace as mod

    monkeypatch.setattr(mod, "_declared_start", None)
    return mod


@pytest.fixture
def root(tmp_path):
    """A workspace root defining two groups."""
    (tmp_path / ".ivyworkspace").write_text(
        json.dumps(
            {
                "version": 3,
                "workspace_groups": {"bgp": ["bgp", "bgp_tests"], "apt": ["apt"]},
            }
        )
    )
    return tmp_path


def _env(root: Path, **extra: str) -> dict[str, str]:
    return {"IVY_WORKSPACE_ROOT": str(root), **extra}


def _write_selection(root: Path, sid: str, data: object) -> Path:
    path = root / ".observability" / "sessions" / sid / "workspace.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data))
    return path


class TestTheSessionsOwnFile:
    def test_an_explicit_choice_is_read_from_the_sessions_folder(self, ws_mod, root):
        _write_selection(
            root,
            _SID,
            {"active_group": "apt", "active_layers": ["apt"], "set_by": "explicit"},
        )
        sel = ws_mod.session_selection(
            {"session_id": _SID}, _env(root, IVY_STARTING_WORKSPACE="bgp")
        )
        assert (sel.group, sel.layers, sel.set_by) == ("apt", frozenset({"apt"}), "explicit")
        assert sel.own_choice

    def test_a_cleared_file_selects_nothing_and_is_the_sessions_own_choice(
        self, ws_mod, root
    ):
        _write_selection(
            root, _SID, {"active_group": None, "active_layers": [], "set_by": "cleared"}
        )
        sel = ws_mod.session_selection(
            {"session_id": _SID}, _env(root, IVY_STARTING_WORKSPACE="bgp")
        )
        assert (sel.group, sel.layers, sel.set_by) == ("", frozenset(), "cleared")
        assert sel.own_choice

    @pytest.mark.parametrize(
        "body",
        [
            "{not json",
            json.dumps(["apt"]),
            json.dumps({"active_group": 7, "set_by": "explicit"}),
            json.dumps({"active_group": "apt", "active_layers": "apt"}),
        ],
        ids=["not-json", "not-an-object", "group-not-a-string", "layers-not-a-list"],
    )
    def test_an_unreadable_file_counts_as_never_chose(self, ws_mod, root, body):
        _write_selection(root, _SID, body)
        sel = ws_mod.session_selection(
            {"session_id": _SID}, _env(root, IVY_STARTING_WORKSPACE="bgp")
        )
        assert (sel.group, sel.set_by) == ("bgp", "starting_workspace")

    def test_a_peers_file_is_never_read(self, ws_mod, root):
        _write_selection(
            root, _PEER, {"active_group": "apt", "active_layers": ["apt"], "set_by": "explicit"}
        )
        sel = ws_mod.session_selection(
            {"session_id": _SID}, _env(root, IVY_STARTING_WORKSPACE="bgp")
        )
        assert sel.group == "bgp"


class TestTheStartingWorkspace:
    def test_a_session_that_never_chose_takes_it_with_its_groups_layers(
        self, ws_mod, root
    ):
        sel = ws_mod.session_selection(
            {"session_id": _SID}, _env(root, IVY_STARTING_WORKSPACE="bgp")
        )
        assert (sel.group, sel.layers) == ("bgp", frozenset({"bgp", "bgp_tests"}))
        assert (sel.set_by, sel.source) == ("starting_workspace", "IVY_STARTING_WORKSPACE")
        assert not sel.own_choice

    @pytest.mark.parametrize("payload", [None, {}, {"session_id": "unknown"}])
    def test_a_payload_naming_no_session_takes_it_and_guesses_none(
        self, ws_mod, root, payload, monkeypatch
    ):
        """Not even from the environment, where a launcher may name another session."""
        _write_selection(
            root, _PEER, {"active_group": "apt", "active_layers": ["apt"], "set_by": "explicit"}
        )
        monkeypatch.setenv("IVY_SESSION_ID", _PEER)
        env = _env(root, IVY_STARTING_WORKSPACE="bgp", IVY_SESSION_ID=_PEER)
        sel = ws_mod.session_selection(payload, env)
        assert (sel.group, sel.set_by) == ("bgp", "starting_workspace")

    def test_the_variable_decides_before_the_option(self, ws_mod, root):
        sel = ws_mod.session_selection(
            None, _env(root, IVY_STARTING_WORKSPACE="apt", **{_OPTION: "bgp"})
        )
        assert (sel.group, sel.source) == ("apt", "IVY_STARTING_WORKSPACE")

    def test_the_option_alone_names_itself_as_the_source(self, ws_mod, root):
        sel = ws_mod.session_selection(None, _env(root, **{_OPTION: "bgp"}))
        assert (sel.group, sel.source) == ("bgp", "the plugin option starting_workspace")

    def test_a_name_the_root_does_not_define_selects_nothing_and_is_kept(
        self, ws_mod, root
    ):
        sel = ws_mod.session_selection(None, _env(root, IVY_STARTING_WORKSPACE="quic"))
        assert (sel.group, sel.layers, sel.unknown_start) == ("", frozenset(), "quic")
        assert sel.source == "IVY_STARTING_WORKSPACE"

    def test_nothing_stored_selects_nothing_with_no_source(self, ws_mod, root):
        sel = ws_mod.session_selection({"session_id": _SID}, _env(root))
        assert (sel.group, sel.set_by, sel.source, sel.unknown_start) == (
            "",
            "starting_workspace",
            "",
            "",
        )


class TestTheRootFileIsNeverRead:
    def test_a_root_file_naming_another_group_changes_nothing(self, ws_mod, root):
        (root / ".ivy-workspace-state.json").write_text(
            json.dumps({"active_group": "apt", "active_layers": ["apt"], "set_by": "explicit"})
        )
        sel = ws_mod.session_selection(
            {"session_id": _SID}, _env(root, IVY_STARTING_WORKSPACE="bgp")
        )
        assert sel.group == "bgp"

    def test_no_hook_or_renderer_names_the_root_file(self):
        offenders = [
            str(path.relative_to(_PLUGIN))
            for base in (_HOOK_SCRIPTS_DIR, _PLUGIN / "scripts" / "statusline")
            for path in base.rglob("*")
            if path.suffix in {".py", ".sh"}
            and ".ivy-workspace-state.json" in path.read_text(errors="replace")
        ]
        assert offenders == []


class TestTheSelectionFileIsWhereTheEngineWritesIt:
    """The hooks' path to a session's selection file equals the engine's.

    The rows are the engine's own fixture, read as data: neither side imports
    the other.
    """

    def test_every_row_of_the_engines_fixture(self, ws_mod):
        fixture = _parity.require_engine("tests/fixtures/selection-file-paths.json")
        rows = json.loads(fixture.read_text())["rows"]
        assert rows
        for row in rows:
            env = {"IVY_WORKSPACE_ROOT": row["workspace_root"]}
            if row["observability_dir"] is not None:
                env["IVY_OBSERVABILITY_DIR"] = row["observability_dir"]
            got = ws_mod.selection_file_path(row["session_id"], env)
            assert str(got) == row["expected"], row["case"]
