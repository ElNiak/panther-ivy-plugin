"""Tests for the per-session current-test file.

``statusline-current-test.json``, in the session's Session folder, holds the
session's **Current test file** for each group it has worked in, under one
``groups`` key, so two Claude Code windows in the same workspace+protocol do not
overwrite each other's ``test_file`` and a group switch shows the new group's
test. The renderer reads the session's entry for its group, and shows no test
file when there is none.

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

from tests._statusline_files import current_test_file, door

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
    return json.loads(current_test_file(ws, session_id).read_text())


class TestTheCurrentTestPath:
    def test_the_file_is_in_the_session_folder(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        obs = Path(os.environ["IVY_OBSERVABILITY_DIR"])

        outcome = door(ws, SESSION_A).write({"test_file": {"basename": "a.ivy"}})

        assert outcome.path == (
            obs / "sessions" / SESSION_A / "statusline-current-test.json"
        )

    def test_it_sits_beside_the_session_file(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        statusline = door(ws, SESSION_A)

        test_file = statusline.write({"test_file": {"basename": "a.ivy"}}).path
        session = statusline.write({"claim": {"tickets": []}}).path

        assert test_file != session
        assert test_file.parent == session.parent


class TestTheFileShape:
    def test_groups_are_nested_under_one_key_and_no_root_is_stamped(
        self, tmp_path: Path
    ):
        ws = _make_workspace(tmp_path)
        door(ws, SESSION_A, "bgp").write({"test_file": {"basename": "a.ivy"}})

        assert _body(ws) == {
            "version": CURRENT_TEST_VERSION,
            "groups": {"bgp": {"test_file": {"basename": "a.ivy"}}},
        }

    @pytest.mark.parametrize("group", ["version", "root", "groups"])
    def test_a_group_named_like_a_top_level_key_meets_none(
        self, tmp_path: Path, group: str
    ):
        ws = _make_workspace(tmp_path)
        door(ws, SESSION_A, group).write({"test_file": {"basename": "a.ivy"}})

        body = _body(ws)
        assert body["version"] == CURRENT_TEST_VERSION
        assert body["groups"][group] == {"test_file": {"basename": "a.ivy"}}
        entry = door(ws, SESSION_A, group).read("test_file")
        assert entry == {"basename": "a.ivy"}


class TestWriteRead:
    def test_write_then_read_roundtrip(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        door(ws, SESSION_A, "bgp").write(
            {"test_file": {"path": "bgp/bgp_frame.ivy", "action": "Edit"}}
        )
        entry = door(ws, SESSION_A, "bgp").read("test_file")
        assert entry is not None
        assert entry["path"] == "bgp/bgp_frame.ivy"
        assert entry["action"] == "Edit"

    def test_a_section_write_replaces_the_section(self, tmp_path: Path):
        """A section write replaces the whole section (Statusline Repair ticket 08 Q1)."""
        ws = _make_workspace(tmp_path)
        door(ws, SESSION_A, "bgp").write(
            {"test_file": {"path": "x.ivy", "action": "Edit"}}
        )
        door(ws, SESSION_A, "bgp").write({"test_file": {"path": "y.ivy"}})
        entry = door(ws, SESSION_A, "bgp").read("test_file")
        assert entry == {"path": "y.ivy"}

    def test_two_sessions_have_independent_files(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        door(ws, SESSION_A, "bgp").write({"test_file": {"path": "bgp_frame.ivy"}})
        door(ws, SESSION_B, "bgp").write({"test_file": {"path": "bgp_route.ivy"}})
        a = door(ws, SESSION_A, "bgp").read("test_file")
        b = door(ws, SESSION_B, "bgp").read("test_file")
        assert a is not None and a["path"] == "bgp_frame.ivy"
        assert b is not None and b["path"] == "bgp_route.ivy"

    def test_read_missing_returns_none(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        assert door(ws, SESSION_A, "bgp").read("test_file") is None

    def test_a_clear_removes_this_groups_entry_and_no_other(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        door(ws, SESSION_A, "bgp").write({"test_file": {"path": "x.ivy"}})
        door(ws, SESSION_A, "quic").write({"test_file": {"path": "y.ivy"}})

        outcome = door(ws, SESSION_A, "bgp").clear("test_file")

        assert outcome.written is True
        assert outcome.prior("test_file") == {"path": "x.ivy"}
        assert door(ws, SESSION_A, "bgp").read("test_file") is None
        assert door(ws, SESSION_A, "quic").read("test_file") == {"path": "y.ivy"}

    def test_a_clear_of_a_group_with_no_entry_leaves_the_file(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        door(ws, SESSION_A, "bgp").write({"test_file": {"path": "x.ivy"}})
        before = current_test_file(ws, SESSION_A).read_bytes()

        outcome = door(ws, SESSION_A, "quic").clear("test_file")

        assert outcome.reason == "nothing to clear"
        assert current_test_file(ws, SESSION_A).read_bytes() == before

    def test_each_group_keeps_its_own_entry_in_one_file(self, tmp_path: Path):
        """Same session, two groups: one file, and a switch shows each group's own test."""
        ws = _make_workspace(tmp_path)
        door(ws, SESSION_A, "bgp").write({"test_file": {"path": "bgp_frame.ivy"}})
        door(ws, SESSION_A, "quic").write({"test_file": {"path": "quic_frame.ivy"}})
        bgp = door(ws, SESSION_A, "bgp").read("test_file")
        quic = door(ws, SESSION_A, "quic").read("test_file")
        assert bgp is not None and bgp["path"] == "bgp_frame.ivy"
        assert quic is not None and quic["path"] == "quic_frame.ivy"
        assert set(_body(ws)["groups"]) == {"bgp", "quic"}

    def test_a_group_with_no_entry_reads_none(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        door(ws, SESSION_A, "bgp").write({"test_file": {"path": "a.ivy"}})
        assert door(ws, SESSION_A, "quic").read("test_file") is None

    def test_an_unset_group_is_the_default_one(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        door(ws, SESSION_A).write({"test_file": {"path": "a.ivy"}})
        assert set(_body(ws)["groups"]) == {"default"}
        assert door(ws, SESSION_A, "default").read("test_file") is not None

    @pytest.mark.parametrize("group", ["../etc", "a/b", "sessions", "  "])
    def test_a_group_the_renderer_would_not_look_up_is_the_default_one(
        self, tmp_path: Path, group: str
    ):
        """The renderer reads such a selection as ``default``, so the entry goes there."""
        ws = _make_workspace(tmp_path)
        door(ws, SESSION_A, group).write({"test_file": {"path": "a.ivy"}})
        assert set(_body(ws)["groups"]) == {"default"}

    def test_corrupt_file_returns_none(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        path = current_test_file(ws, SESSION_A)
        path.parent.mkdir(parents=True)
        path.write_text("{not valid json")
        assert door(ws, SESSION_A, "bgp").read("test_file") is None

    def test_version_mismatch_returns_none(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        path = current_test_file(ws, SESSION_A)
        path.parent.mkdir(parents=True)
        path.write_text(
            json.dumps(
                {"version": 999, "groups": {"bgp": {"test_file": {"path": "x"}}}}
            )
        )
        assert door(ws, SESSION_A, "bgp").read("test_file") is None

    def test_an_unreadable_file_is_rebuilt_and_said(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        path = current_test_file(ws, SESSION_A)
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"version": 999, "groups": {"bgp": {}, "quic": {}}}))

        outcome = door(ws, SESSION_A, "bgp").write({"test_file": {"path": "a.ivy"}})

        assert outcome.written is True
        assert outcome.rebuilt is True
        assert outcome.sections_lost == 2
        assert _body(ws)["groups"] == {"bgp": {"test_file": {"path": "a.ivy"}}}


class TestSafety:
    def test_unsafe_session_id_dropped(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        for unsafe in ["", "../escape", "a/b", "x:y", "  "]:
            outcome = door(ws, unsafe, "bgp").write({"test_file": {"path": "x.ivy"}})
            assert outcome.written is False
            assert outcome.reason == "unsafe session id"
        sessions_dir = current_test_file(ws, SESSION_A).parent.parent
        if sessions_dir.exists():
            assert (
                list(sessions_dir.iterdir()) == []
            ), "unsafe session_id values must not create session directories"

    def test_unsafe_session_id_returns_none_on_read(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        assert door(ws, "../escape", "bgp").read("test_file") is None

    def test_empty_sections_no_op(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        door(ws, SESSION_A, "bgp").write({})
        assert not current_test_file(ws, SESSION_A).exists()

    def test_a_root_with_no_workspace_root_writes_nothing_anywhere(
        self, tmp_path: Path
    ):
        bare = tmp_path / "bare"
        bare.mkdir()
        obs = Path(os.environ["IVY_OBSERVABILITY_DIR"])

        outcome = door(bare, SESSION_A, "bgp").write({"test_file": {"path": "x.ivy"}})

        assert outcome.written is False
        assert outcome.reason == "no workspace root"
        assert outcome.path is None
        assert not (obs / "sessions" / SESSION_A).exists()


class TestTheHandlesRoot:
    def test_the_handle_files_under_the_group_its_caller_names(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        ws = _make_workspace(tmp_path)
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(ws))

        sc.Statusline(SESSION_A, "bgp").write({"test_file": {"path": "bgp_frame.ivy"}})

        entry = sc.Statusline(SESSION_A, "bgp").read("test_file")
        assert entry is not None
        assert entry["path"] == "bgp_frame.ivy"
        # Filed under the bgp group, not default.
        assert set(_body(ws)["groups"]) == {"bgp"}

    def test_the_handle_falls_through_when_no_workspace(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        # No IVY_WORKSPACE_ROOT and tmp_path doesn't look like a panther_ivy tree.
        monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
        monkeypatch.chdir(tmp_path)
        outcome = sc.Statusline(SESSION_A).write({"test_file": {"path": "x.ivy"}})
        assert outcome.reason == "no workspace root"
        assert sc.Statusline(SESSION_A).read("test_file") is None

    def test_the_handle_resolves_via_ancestor_walk_when_cwd_is_above_workspace(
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

        sc.Statusline(SESSION_A, "bgp").write({"test_file": {"path": "bgp_frame.ivy"}})

        entry = sc.Statusline(SESSION_A, "bgp").read("test_file")
        assert entry is not None
        assert entry["path"] == "bgp_frame.ivy"
        # Filed in the deep workspace's Session folder, under the group named.
        assert set(_body(ws)["groups"]) == {"bgp"}

    def test_the_handle_files_under_the_launchers_root_from_a_deep_start(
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

        outcome = sc.Statusline(SESSION_A).write({"test_file": {"path": "x.ivy"}})

        assert outcome.written is True
        assert outcome.path == (
            bgp.resolve()
            / ".observability"
            / "sessions"
            / SESSION_A
            / "statusline-current-test.json"
        )
