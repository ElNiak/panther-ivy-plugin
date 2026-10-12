"""Tests for the per-session current-test file.

``statusline-current-test.json``, in the session's Session folder, holds the
session's **Current test file** for each group it has worked in, under one
``groups`` key, so two Claude Code windows in the same workspace+protocol do not
overwrite each other's ``test_file`` and a group switch shows the new group's
test. The renderer reads the session's entry for its group and falls back to
the shared cache when there is none.

These tests exercise the library directly; the hook-side writer
(``render/workflow-aware-annotation.py``) is tested in
``test_post_write_current_test.py``.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

import lib.statusline_cache as sc  # noqa: E402
from lib.statusline_cache.current_test import CURRENT_TEST_VERSION  # noqa: E402


SESSION_A = "00893aaf-19fa-41d2-8238-13269b9b3ca0"
SESSION_B = "11111111-2222-3333-4444-555555555555"


def _make_workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "panther_ivy"
    (ws / "protocol-testing").mkdir(parents=True)
    return ws


def _body(ws: Path, session_id: str = SESSION_A) -> dict:
    return json.loads(sc.current_test_path_for(str(ws), session_id).read_text())


class TestTheCurrentTestPath:
    def test_the_file_is_in_the_session_folder(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        obs = Path(os.environ["IVY_OBSERVABILITY_DIR"])

        assert sc.current_test_path_for(str(ws), SESSION_A) == (
            obs / "sessions" / SESSION_A / "statusline-current-test.json"
        )

    def test_it_sits_beside_the_session_file(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)

        assert (
            sc.current_test_path_for(str(ws), SESSION_A).parent
            == sc.session_path_for(str(ws), SESSION_A).parent
        )

    def test_a_root_with_no_workspace_root_has_no_path(self, tmp_path: Path):
        bare = tmp_path / "bare"
        bare.mkdir()

        with pytest.raises(sc.NoWorkspaceRoot):
            sc.current_test_path_for(str(bare), SESSION_A)


class TestTheFileShape:
    def test_groups_are_nested_under_one_key_and_no_root_is_stamped(
        self, tmp_path: Path
    ):
        ws = _make_workspace(tmp_path)
        sc.update_current_test(
            str(ws), SESSION_A, {"test_file": {"basename": "a.ivy"}}, active_group="bgp"
        )

        assert _body(ws) == {
            "version": CURRENT_TEST_VERSION,
            "groups": {"bgp": {"test_file": {"basename": "a.ivy"}}},
        }

    @pytest.mark.parametrize("group", ["version", "root", "groups"])
    def test_a_group_named_like_a_top_level_key_meets_none(
        self, tmp_path: Path, group: str
    ):
        ws = _make_workspace(tmp_path)
        sc.update_current_test(
            str(ws), SESSION_A, {"test_file": {"basename": "a.ivy"}}, active_group=group
        )

        body = _body(ws)
        assert body["version"] == CURRENT_TEST_VERSION
        assert body["groups"][group] == {"test_file": {"basename": "a.ivy"}}
        entry = sc.read_current_test(str(ws), SESSION_A, active_group=group)
        assert entry == {"test_file": {"basename": "a.ivy"}}


class TestWriteRead:
    def test_write_then_read_roundtrip(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        sc.update_current_test(
            str(ws),
            SESSION_A,
            {"test_file": {"path": "bgp/bgp_frame.ivy", "action": "Edit"}},
            active_group="bgp",
        )
        entry = sc.read_current_test(str(ws), SESSION_A, active_group="bgp")
        assert entry is not None
        assert entry["test_file"]["path"] == "bgp/bgp_frame.ivy"
        assert entry["test_file"]["action"] == "Edit"

    def test_a_section_write_replaces_the_section(self, tmp_path: Path):
        """A section write replaces the whole section (Statusline Repair ticket 08 Q1)."""
        ws = _make_workspace(tmp_path)
        sc.update_current_test(
            str(ws),
            SESSION_A,
            {"test_file": {"path": "x.ivy", "action": "Edit"}},
            active_group="bgp",
        )
        sc.update_current_test(
            str(ws), SESSION_A, {"test_file": {"path": "y.ivy"}}, active_group="bgp"
        )
        entry = sc.read_current_test(str(ws), SESSION_A, active_group="bgp")
        assert entry == {"test_file": {"path": "y.ivy"}}

    def test_two_sessions_have_independent_files(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        sc.update_current_test(
            str(ws),
            SESSION_A,
            {"test_file": {"path": "bgp_frame.ivy"}},
            active_group="bgp",
        )
        sc.update_current_test(
            str(ws),
            SESSION_B,
            {"test_file": {"path": "bgp_route.ivy"}},
            active_group="bgp",
        )
        a = sc.read_current_test(str(ws), SESSION_A, active_group="bgp")
        b = sc.read_current_test(str(ws), SESSION_B, active_group="bgp")
        assert a is not None and a["test_file"]["path"] == "bgp_frame.ivy"
        assert b is not None and b["test_file"]["path"] == "bgp_route.ivy"

    def test_read_missing_returns_none(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        assert sc.read_current_test(str(ws), SESSION_A, active_group="bgp") is None

    def test_clear_current_test_deletes_the_file(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        sc.update_current_test(
            str(ws), SESSION_A, {"test_file": {"path": "x.ivy"}}, active_group="bgp"
        )
        assert sc.current_test_path_for(str(ws), SESSION_A).exists()
        sc.clear_current_test(str(ws), SESSION_A)
        assert not sc.current_test_path_for(str(ws), SESSION_A).exists()
        assert sc.read_current_test(str(ws), SESSION_A, active_group="bgp") is None

    def test_each_group_keeps_its_own_entry_in_one_file(self, tmp_path: Path):
        """Same session, two groups: one file, and a switch shows each group's own test."""
        ws = _make_workspace(tmp_path)
        sc.update_current_test(
            str(ws),
            SESSION_A,
            {"test_file": {"path": "bgp_frame.ivy"}},
            active_group="bgp",
        )
        sc.update_current_test(
            str(ws),
            SESSION_A,
            {"test_file": {"path": "quic_frame.ivy"}},
            active_group="quic",
        )
        bgp = sc.read_current_test(str(ws), SESSION_A, active_group="bgp")
        quic = sc.read_current_test(str(ws), SESSION_A, active_group="quic")
        assert bgp is not None and bgp["test_file"]["path"] == "bgp_frame.ivy"
        assert quic is not None and quic["test_file"]["path"] == "quic_frame.ivy"
        assert set(_body(ws)["groups"]) == {"bgp", "quic"}

    def test_a_group_with_no_entry_reads_none(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        sc.update_current_test(
            str(ws), SESSION_A, {"test_file": {"path": "a.ivy"}}, active_group="bgp"
        )
        assert sc.read_current_test(str(ws), SESSION_A, active_group="quic") is None

    def test_an_unset_group_is_the_default_one(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        sc.update_current_test(str(ws), SESSION_A, {"test_file": {"path": "a.ivy"}})
        assert set(_body(ws)["groups"]) == {"default"}
        assert (
            sc.read_current_test(str(ws), SESSION_A, active_group="default") is not None
        )

    def test_corrupt_file_returns_none(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        path = sc.current_test_path_for(str(ws), SESSION_A)
        path.parent.mkdir(parents=True)
        path.write_text("{not valid json")
        assert sc.read_current_test(str(ws), SESSION_A, active_group="bgp") is None

    def test_version_mismatch_returns_none(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        path = sc.current_test_path_for(str(ws), SESSION_A)
        path.parent.mkdir(parents=True)
        path.write_text(
            json.dumps(
                {"version": 999, "groups": {"bgp": {"test_file": {"path": "x"}}}}
            )
        )
        assert sc.read_current_test(str(ws), SESSION_A, active_group="bgp") is None

    def test_an_unreadable_file_is_rebuilt_and_said(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        path = sc.current_test_path_for(str(ws), SESSION_A)
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"version": 999, "groups": {"bgp": {}, "quic": {}}}))

        outcome = sc.update_current_test(
            str(ws), SESSION_A, {"test_file": {"path": "a.ivy"}}, active_group="bgp"
        )

        assert outcome.written is True
        assert outcome.rebuilt is True
        assert outcome.sections_lost == 2
        assert _body(ws)["groups"] == {"bgp": {"test_file": {"path": "a.ivy"}}}


class TestSafety:
    def test_unsafe_session_id_dropped(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        for unsafe in ["", "../escape", "a/b", "x:y", "  "]:
            outcome = sc.update_current_test(
                str(ws), unsafe, {"test_file": {"path": "x.ivy"}}, active_group="bgp"
            )
            assert outcome.written is False
            assert outcome.reason == "unsafe session id"
        sessions_dir = sc.current_test_path_for(str(ws), SESSION_A).parent.parent
        if sessions_dir.exists():
            assert (
                list(sessions_dir.iterdir()) == []
            ), "unsafe session_id values must not create session directories"

    def test_unsafe_session_id_returns_none_on_read(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        assert sc.read_current_test(str(ws), "../escape", active_group="bgp") is None

    def test_empty_workspace_root_returns_none(self):
        assert sc.read_current_test("", SESSION_A, active_group="bgp") is None

    def test_empty_sections_no_op(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        sc.update_current_test(str(ws), SESSION_A, {}, active_group="bgp")
        assert not sc.current_test_path_for(str(ws), SESSION_A).exists()

    def test_a_root_with_no_workspace_root_writes_nothing_anywhere(
        self, tmp_path: Path
    ):
        bare = tmp_path / "bare"
        bare.mkdir()
        obs = Path(os.environ["IVY_OBSERVABILITY_DIR"])

        outcome = sc.update_current_test(
            str(bare), SESSION_A, {"test_file": {"path": "x.ivy"}}, active_group="bgp"
        )

        assert outcome.written is False
        assert outcome.reason == "no workspace root"
        assert outcome.path is None
        assert not (obs / "sessions" / SESSION_A).exists()


class TestFromHook:
    def test_from_hook_files_under_the_group_its_caller_names(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        ws = _make_workspace(tmp_path)
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(ws))

        sc.update_current_test_from_hook(
            SESSION_A, {"test_file": {"path": "bgp_frame.ivy"}}, "bgp"
        )

        entry = sc.read_current_test_from_hook(SESSION_A, "bgp")
        assert entry is not None
        assert entry["test_file"]["path"] == "bgp_frame.ivy"
        # Filed under the bgp group, not default.
        assert set(_body(ws)["groups"]) == {"bgp"}

    def test_from_hook_falls_through_when_no_workspace(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        # No IVY_WORKSPACE_ROOT and tmp_path doesn't look like a panther_ivy tree.
        monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
        monkeypatch.chdir(tmp_path)
        outcome = sc.update_current_test_from_hook(
            SESSION_A, {"test_file": {"path": "x.ivy"}}, None
        )
        assert outcome.reason == "no workspace root"
        assert sc.read_current_test_from_hook(SESSION_A, None) is None

    def test_from_hook_resolves_via_ancestor_walk_when_cwd_is_above_workspace(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """F4-proof: cwd sits above the submodule, so a write that lands in the
        deep workspace's Session folder resolved it rather than handing cwd back.
        """
        monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
        project = tmp_path / "project"
        ws = project / "panther" / "plugins" / "services" / "testers" / "panther_ivy"
        (ws / "protocol-testing").mkdir(parents=True)
        monkeypatch.chdir(project)

        sc.update_current_test_from_hook(
            SESSION_A, {"test_file": {"path": "bgp_frame.ivy"}}, "bgp"
        )

        entry = sc.read_current_test_from_hook(SESSION_A, "bgp")
        assert entry is not None
        assert entry["test_file"]["path"] == "bgp_frame.ivy"
        # Filed in the deep workspace's Session folder, under the group named.
        assert set(_body(ws)["groups"]) == {"bgp"}

    def test_from_hook_files_under_the_launchers_root_from_a_deep_start(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """Four levels below a protocol directory the launcher keeps that directory as the root."""
        monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
        monkeypatch.delenv("IVY_OBSERVABILITY_DIR", raising=False)
        ws = (
            tmp_path
            / "base"
            / "panther"
            / "plugins"
            / "services"
            / "testers"
            / "panther_ivy"
        )
        bgp = ws / "protocol-testing" / "bgp"
        bgp.mkdir(parents=True)
        (bgp / ".ivyworkspace").write_text("{}")
        deep = bgp / "test" / "nordsec" / "quinn-vuln"
        deep.mkdir(parents=True)
        monkeypatch.chdir(deep)

        outcome = sc.update_current_test_from_hook(
            SESSION_A, {"test_file": {"path": "x.ivy"}}, None
        )

        assert outcome.written is True
        assert outcome.path == (
            bgp.resolve()
            / ".observability"
            / "sessions"
            / SESSION_A
            / "statusline-current-test.json"
        )
