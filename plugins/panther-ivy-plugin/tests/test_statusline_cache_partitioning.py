"""Tests for statusline cache partitioning by ``active_group``.

The shared statusline cache file is keyed by ``(workspace_root, active_group)``
so two Claude Code sessions in the same panther_ivy/ checkout but with
different ``ivy_workspace`` selections (e.g. one in bgp, one in quic)
do not overwrite each other's ``wf:`` segment. Sessions that have not
called ``ivy_workspace(action="set", ...)`` fall through to the
:data:`_DEFAULT_GROUP` partition so a session-default behaviour is
preserved for the legacy callers.

These tests drive the handle directly (without going through a hook
subprocess) and look at the file each write names. Which group a session has
selected is not this package's to read: a hook reads it with
``session_selection`` and hands it in.
"""

from __future__ import annotations

import fcntl
import json
import sys
import threading
import time
from pathlib import Path

import pytest

from tests._statusline_files import current_test_file, door, group_file, session_file

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

import lib.statusline_cache as sc  # noqa: E402
from lib.statusline_cache import catalogue  # noqa: E402


def _make_workspace(tmp_path: Path) -> Path:
    """Build a panther_ivy-like workspace dir."""
    ws = tmp_path / "panther_ivy"
    (ws / "protocol-testing").mkdir(parents=True)
    return ws


def _filed_at(ws: Path, group: str | None) -> Path | None:
    """The file a write of ``workflow`` names for ``group``."""
    return door(ws, group=group).write({"workflow": {"name": "build"}}).path


class TestCachePathPartitioning:
    def test_distinct_groups_produce_distinct_paths(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        bgp_path = _filed_at(ws, "bgp")
        quic_path = _filed_at(ws, "quic")
        assert bgp_path != quic_path
        assert bgp_path.parent.name == "bgp"
        assert quic_path.parent.name == "quic"
        # Same workspace_root → same workspace-hash directory
        assert bgp_path.parent.parent == quic_path.parent.parent

    def test_none_and_default_collide(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        path_none = _filed_at(ws, None)
        path_default = _filed_at(ws, "default")
        assert path_none == path_default
        assert path_none.parent.name == "default"

    def test_unsafe_group_names_collapse_to_default(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        for unsafe in ["../etc", "a/b", "x:y", "", "  "]:
            path = _filed_at(ws, unsafe)
            assert path.parent.name == "default", (
                f"unsafe group '{unsafe}' must not escape the cache directory"
            )

    def test_env_override_short_circuits_partitioning(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        ws = _make_workspace(tmp_path)
        override = tmp_path / "explicit-override.json"
        monkeypatch.setenv("PANTHER_IVY_STATUSLINE_CACHE_PATH", str(override))
        # Override returns the literal path regardless of active_group.
        assert _filed_at(ws, "bgp") == override
        assert _filed_at(ws, "quic") == override

    def test_writes_to_different_groups_are_isolated(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        door(ws, group="bgp").write({"workflow": {"name": "build:phase4"}})
        door(ws, group="quic").write({"workflow": {"name": "refine:diagnose"}})

        bgp_cache = json.loads(group_file(ws, "bgp").read_text())
        quic_cache = json.loads(group_file(ws, "quic").read_text())

        assert bgp_cache["workflow"]["name"] == "build:phase4"
        assert quic_cache["workflow"]["name"] == "refine:diagnose"

    def test_a_clear_targets_only_its_group(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        door(ws, group="bgp").write({"workflow": {"name": "build:phase4"}})
        door(ws, group="quic").write({"workflow": {"name": "refine:diagnose"}})
        door(ws, group="bgp").clear("workflow")

        bgp_cache = json.loads(group_file(ws, "bgp").read_text())
        quic_cache = json.loads(group_file(ws, "quic").read_text())
        assert "workflow" not in bgp_cache
        assert quic_cache["workflow"]["name"] == "refine:diagnose"


_SID = "00893aaf-19fa-41d2-8238-13269b9b3ca0"


_SESSION_SECTIONS = ["mcp", "lsp", "model", "claim", "selection", "specialist"]


class TestSectionPlacement:
    """A hook names a section, and its catalogue entry says which file it is in.

    ``workflow`` alone follows its caller's group into the shared cache. ``test_file`` is
    filed for this session under its group, and every other section in the session's own
    file, whatever group is selected. No caller can file one elsewhere, because no verb
    takes a file.
    """

    def test_a_workflow_lands_in_the_callers_group(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)

        outcome = door(ws, _SID, "bgp").write({"workflow": {"name": "verify"}})

        assert outcome.path == group_file(ws, "bgp")
        assert json.loads(outcome.path.read_text())["workflow"] == {"name": "verify"}
        assert not group_file(ws).exists()

    def test_a_test_file_lands_in_the_sessions_file_under_its_group(
        self, tmp_path: Path
    ):
        ws = _make_workspace(tmp_path)

        outcome = door(ws, _SID, "bgp").write({"test_file": {"basename": "a.ivy"}})

        assert outcome.path == current_test_file(ws, _SID)
        assert json.loads(outcome.path.read_text())["groups"] == {
            "bgp": {"test_file": {"basename": "a.ivy"}}
        }
        assert not group_file(ws, "bgp").exists()

    @pytest.mark.parametrize("section", _SESSION_SECTIONS)
    def test_a_session_section_lands_in_the_sessions_file_whatever_the_group(
        self, tmp_path: Path, section: str
    ):
        ws = _make_workspace(tmp_path)

        outcome = door(ws, _SID, "bgp").write({section: {"status": "up"}})

        assert outcome.path == session_file(ws, _SID)
        assert json.loads(outcome.path.read_text())[section]["status"] == "up"
        assert not group_file(ws, "bgp").exists()

    @pytest.mark.parametrize("section", _SESSION_SECTIONS)
    def test_a_session_section_with_no_session_is_refused_and_not_shared(
        self, tmp_path: Path, section: str
    ):
        ws = _make_workspace(tmp_path)

        for outcome in (
            door(ws).write({section: {"status": "up"}}),
            door(ws).clear(section),
        ):
            assert outcome.written is False
            assert outcome.reason == "unsafe session id"
        assert not group_file(ws).exists()

    def test_a_workflow_is_read_from_the_callers_group(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        door(ws, group="bgp").write({"workflow": {"name": "verify"}})

        assert door(ws, group="bgp").read("workflow") == {"name": "verify"}
        assert door(ws, group="quic").read("workflow") is None

    def test_a_workflow_of_another_version_is_read_so_that_it_can_be_cleared(
        self, tmp_path: Path
    ):
        """The hook clears the section only when it read one, and the clear heals the file.

        A session's own file of another version reads as no section, as the bar shows it.
        """
        ws = _make_workspace(tmp_path)
        body = {"version": 2, "workflow": {"name": "verify"}, "claim": {"tickets": []}}
        for path in (group_file(ws, "bgp"), session_file(ws, _SID)):
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(body))

        assert door(ws, group="bgp").read("workflow") == {"name": "verify"}
        assert door(ws, _SID).read("claim") is None

    def test_every_section_is_in_the_catalogue_and_no_other(self):
        assert set(catalogue.SECTIONS) == {"workflow", "test_file", *_SESSION_SECTIONS}

    @pytest.mark.parametrize("section", ["workspace", "root", "version", "groups"])
    def test_a_name_the_catalogue_does_not_hold_is_refused(
        self, tmp_path: Path, section: str
    ):
        ws = _make_workspace(tmp_path)
        statusline = door(ws, _SID)

        for outcome in (
            statusline.write({section: {"x": 1}}),
            statusline.clear(section),
        ):
            assert outcome.written is False
            assert outcome.reason == f"{section} is not a statusline section"
            assert outcome.path is None
        assert statusline.read(section) is None
        assert not group_file(ws).exists()
        assert not session_file(ws, _SID).exists()

    def test_sections_of_two_files_are_refused_in_one_write(self, tmp_path: Path):
        """One write is one locked file and one outcome, so half of it cannot land."""
        ws = _make_workspace(tmp_path)

        outcome = door(ws, _SID).write(
            {"workflow": {"name": "verify"}, "mcp": {"status": "up"}}
        )

        assert outcome.written is False
        assert outcome.reason == "workflow and mcp are not filed in one file"
        assert not group_file(ws).exists()
        assert not session_file(ws, _SID).exists()

    def test_an_empty_name_and_a_non_dict_value_are_skipped(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)

        outcome = door(ws).write(
            {"": {"x": 1}, "test_file": "a.ivy", "workflow": {"name": "verify"}}
        )

        assert outcome.written
        cache = json.loads(outcome.path.read_text())
        assert set(cache) == {"version", "root", "workflow"}

    def test_a_write_of_nothing_says_so(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)

        for sections in ({}, {"workflow": "verify"}):
            assert door(ws).write(sections).reason == "nothing to write"
        assert not group_file(ws).exists()

    def test_only_the_session_file_has_a_launch_rule(self):
        """``start_launch`` applies the rules of that file's sections and opens no other."""
        ruled = {
            entry.home
            for entry in catalogue.SECTIONS.values()
            if entry.launch is not catalogue.Launch.KEEP
        }
        assert ruled == {catalogue.Home.SESSION_FILE}


class TestAWriteWaitsForTheLockOfItsFile:
    """A write reads, changes and replaces its file while it holds the lock beside it.

    One section of each file, because each file has a lock of its own. ``flock`` is per open
    file, so a descriptor of this test keeps a write of this process waiting as another hook's
    process would.
    """

    @pytest.mark.parametrize("section", ["workflow", "mcp", "test_file"])
    def test_a_write_decides_from_what_the_lock_holder_left(
        self, tmp_path: Path, section: str
    ):
        statusline = door(_make_workspace(tmp_path), _SID)
        path = statusline.write({section: {"count": 1}}).path
        decided = threading.Event()

        def _one_more(current: dict | None) -> dict:
            decided.set()
            return {"count": current["count"] + 1}

        writer = threading.Thread(target=statusline.write, args=({section: _one_more},))
        with open(f"{path}.lock") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            writer.start()
            waited = not decided.wait(0.5)
            path.write_text(path.read_text().replace('"count":1', '"count":5'))
        writer.join(timeout=30)

        assert waited, f"the write of {section} did not wait for the file's lock"
        assert statusline.read(section)["count"] == 6


class TestTimestampIsRestamped:
    """R5: ``last_checked_at`` means "since a hook last checked".

    ``mcp`` and ``lsp`` are stamped sections, filed in the session's own file.
    """

    def test_a_second_write_restamps(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        door(ws, _SID).write({"mcp": {"status": "up"}})
        first = json.loads(session_file(ws, _SID).read_text())["mcp"]["last_checked_at"]
        time.sleep(0.01)

        door(ws, _SID).write({"mcp": {"status": "up"}})

        second = json.loads(session_file(ws, _SID).read_text())["mcp"][
            "last_checked_at"
        ]
        assert second > first

    def test_a_caller_supplied_stamp_is_left_alone(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        door(ws, _SID).write({"mcp": {"status": "up"}})

        door(ws, _SID).write(
            {"mcp": {"status": "up", "last_checked_at": "2026-05-04T00:00:00+00:00"}}
        )

        cache = json.loads(session_file(ws, _SID).read_text())
        assert cache["mcp"]["last_checked_at"] == "2026-05-04T00:00:00+00:00"

    def test_a_write_of_lsp_restamps_too(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        door(ws, _SID).write({"lsp": {"status": "ready"}})
        first = json.loads(session_file(ws, _SID).read_text())["lsp"]["last_checked_at"]
        time.sleep(0.01)

        door(ws, _SID).write({"lsp": {"status": "ready"}})

        second = json.loads(session_file(ws, _SID).read_text())["lsp"][
            "last_checked_at"
        ]
        assert second > first


class TestTheHandleResolvesViaAncestorWalk:
    """The constructor finds the workspace from a start several levels above it.

    cwd sits at the PANTHER project root, above the panther_ivy submodule that
    actually carries the workspace markers, so a write that lands in the deep
    workspace's cache resolved it rather than returning what it was handed.
    """

    def test_a_write_resolves_the_deep_workspace(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
        project = tmp_path / "project"
        ws = project / "panther" / "plugins" / "services" / "testers" / "panther_ivy"
        (ws / "protocol-testing").mkdir(parents=True)
        monkeypatch.chdir(project)

        sc.Statusline("").write({"workflow": {"name": "build"}})

        cache = json.loads(group_file(ws).read_text())
        assert cache["workflow"] == {"name": "build"}

    def test_a_write_no_ops_when_no_marker_anywhere(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
        empty = tmp_path / "empty"
        empty.mkdir()
        monkeypatch.chdir(empty)

        # Must not raise even though nothing resolves.
        outcome = sc.Statusline("").write({"workflow": {"name": "build"}})

        assert outcome.written is False
        assert outcome.reason == "no workspace root"
