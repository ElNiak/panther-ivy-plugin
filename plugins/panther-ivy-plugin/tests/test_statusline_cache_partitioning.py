"""Tests for statusline cache partitioning by ``active_group``.

The shared statusline cache file is keyed by ``(workspace_root, active_group)``
so two Claude Code sessions in the same panther_ivy/ checkout but with
different ``ivy_workspace`` selections (e.g. one in bgp, one in quic)
do not overwrite each other's ``wf:`` segment. Sessions that have not
called ``ivy_workspace(action="set", ...)`` fall through to the
:data:`_DEFAULT_GROUP` partition so a session-default behaviour is
preserved for the legacy callers.

These tests exercise the :func:`cache_path_for` API directly (without
going through a hook subprocess). Which group a session has selected is not
this package's to read: a hook reads it with ``session_selection`` and hands
it in.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

import lib.statusline_cache as sc  # noqa: E402


def _make_workspace(tmp_path: Path) -> Path:
    """Build a panther_ivy-like workspace dir."""
    ws = tmp_path / "panther_ivy"
    (ws / "protocol-testing").mkdir(parents=True)
    return ws


class TestCachePathPartitioning:
    def test_distinct_groups_produce_distinct_paths(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        bgp_path = sc.cache_path_for(str(ws), "bgp")
        quic_path = sc.cache_path_for(str(ws), "quic")
        assert bgp_path != quic_path
        assert bgp_path.parent.name == "bgp"
        assert quic_path.parent.name == "quic"
        # Same workspace_root → same workspace-hash directory
        assert bgp_path.parent.parent == quic_path.parent.parent

    def test_none_and_default_collide(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        path_none = sc.cache_path_for(str(ws), None)
        path_default = sc.cache_path_for(str(ws), "default")
        assert path_none == path_default
        assert path_none.parent.name == "default"

    def test_unsafe_group_names_collapse_to_default(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        for unsafe in ["../etc", "a/b", "x:y", "", "  "]:
            path = sc.cache_path_for(str(ws), unsafe)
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
        assert sc.cache_path_for(str(ws), "bgp") == override
        assert sc.cache_path_for(str(ws), "quic") == override

    def test_writes_to_different_groups_are_isolated(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        sc.update_section(
            str(ws), "workflow", {"name": "build:phase4"}, active_group="bgp"
        )
        sc.update_section(
            str(ws), "workflow", {"name": "refine:diagnose"}, active_group="quic"
        )

        bgp_cache = json.loads(sc.cache_path_for(str(ws), "bgp").read_text())
        quic_cache = json.loads(sc.cache_path_for(str(ws), "quic").read_text())

        assert bgp_cache["workflow"]["name"] == "build:phase4"
        assert quic_cache["workflow"]["name"] == "refine:diagnose"

    def test_clear_section_targets_only_its_group(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        sc.update_section(
            str(ws), "workflow", {"name": "build:phase4"}, active_group="bgp"
        )
        sc.update_section(
            str(ws), "workflow", {"name": "refine:diagnose"}, active_group="quic"
        )
        sc.clear_section(str(ws), "workflow", active_group="bgp")

        bgp_cache = json.loads(sc.cache_path_for(str(ws), "bgp").read_text())
        quic_cache = json.loads(sc.cache_path_for(str(ws), "quic").read_text())
        assert "workflow" not in bgp_cache
        assert quic_cache["workflow"]["name"] == "refine:diagnose"


_SID = "00893aaf-19fa-41d2-8238-13269b9b3ca0"


class TestWorkspaceWideSections:
    """R2 (hook-review ticket 39): the library decides the partition by section.

    ``workspace`` describes the one root a workspace has, so it lives in the
    ``default`` partition whatever the ``ivy_workspace`` selection is;
    ``workflow`` and ``test_file`` stay per-protocol. Before 39, a session in
    ``bgp`` filed the workspace facts under ``bgp/`` while the renderer read one
    file.

    **Statusline Repair ticket 19 narrowed this to** ``workspace``. ``mcp`` and
    ``lsp`` were filed here too, on the premise of one server per workspace;
    ticket 10 measured seven per-session servers live and made them **Session
    sections**, written to the session's own file
    (``test_statusline_session_file.py``). Every shared-cache writer now refuses
    them, so a stray caller cannot file a server's status under a group.
    """

    def test_a_workspace_wide_section_lands_in_default_under_a_group(
        self, tmp_path: Path
    ):
        ws = _make_workspace(tmp_path)

        sc.update_section(str(ws), "workspace", {"protocol": "bgp"}, active_group="bgp")

        default_cache = json.loads(sc.cache_path_for(str(ws), "default").read_text())
        assert default_cache["workspace"]["protocol"] == "bgp"
        assert not sc.cache_path_for(str(ws), "bgp").exists()

    def test_a_per_protocol_section_still_lands_in_its_group(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)

        sc.update_section(
            str(ws), "workflow", {"name": "verify"}, active_group="bgp"
        )

        bgp_cache = json.loads(sc.cache_path_for(str(ws), "bgp").read_text())
        assert bgp_cache["workflow"]["name"] == "verify"
        assert not sc.cache_path_for(str(ws), "default").exists()

    def test_update_sections_splits_a_mixed_mapping(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)

        sc.update_sections(
            str(ws),
            {"workspace": {"protocol": "bgp"}, "workflow": {"name": "verify"}},
            active_group="bgp",
        )

        default_cache = json.loads(sc.cache_path_for(str(ws), "default").read_text())
        bgp_cache = json.loads(sc.cache_path_for(str(ws), "bgp").read_text())
        assert default_cache["workspace"]["protocol"] == "bgp"
        assert "workflow" not in default_cache
        assert bgp_cache["workflow"]["name"] == "verify"
        assert "workspace" not in bgp_cache

    def test_clear_section_clears_the_default_partition(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        sc.update_section(str(ws), "workspace", {"protocol": "bgp"}, active_group="bgp")

        sc.clear_section(str(ws), "workspace", active_group="bgp")

        default_cache = json.loads(sc.cache_path_for(str(ws), "default").read_text())
        assert "workspace" not in default_cache

    def test_the_constants_name_the_sections(self):
        assert sc.WORKSPACE_WIDE_SECTIONS == frozenset({"workspace"})
        assert sc.SESSION_SECTIONS == frozenset(
            {"mcp", "lsp", "model", "claim", "selection", "specialist"}
        )

    @pytest.mark.parametrize(
        "section", ["mcp", "lsp", "model", "claim", "selection", "specialist"]
    )
    @pytest.mark.parametrize(
        "write",
        [
            lambda ws, s: sc.update_section(str(ws), s, {"status": "up"}),
            lambda ws, s: sc.update_sections(
                str(ws), {s: {"status": "up"}, "workflow": {"name": "verify"}}
            ),
            lambda ws, s: sc.update_from_hook(s, {"status": "up"}),
            lambda ws, s: sc.update_sections_from_hook({s: {"status": "up"}}),
            lambda ws, s: sc.clear_section(str(ws), s),
        ],
        ids=[
            "update_section",
            "update_sections",
            "update_from_hook",
            "update_sections_from_hook",
            "clear_section",
        ],
    )
    def test_every_shared_writer_refuses_a_session_section(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, write, section: str
    ):
        ws = _make_workspace(tmp_path)
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(ws))

        outcome = write(ws, section)

        assert outcome.written is False
        assert outcome.reason == f"{section} is a session section"
        assert not sc.cache_path_for(str(ws), "default").exists()


class TestTimestampIsRestamped:
    """R5: ``last_checked_at`` means "since a hook last checked".

    ``mcp`` and ``lsp`` are written to the session's own file since Statusline
    Repair ticket 19, so these cases drive the session writers.
    """

    def test_a_second_write_restamps(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        sc.update_session_section(str(ws), _SID, "mcp", {"status": "up"})
        first = json.loads(sc.session_path_for(str(ws), _SID).read_text())["mcp"][
            "last_checked_at"
        ]
        time.sleep(0.01)

        sc.update_session_section(str(ws), _SID, "mcp", {"status": "up"})

        second = json.loads(sc.session_path_for(str(ws), _SID).read_text())["mcp"][
            "last_checked_at"
        ]
        assert second > first

    def test_a_caller_supplied_stamp_is_left_alone(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        sc.update_session_section(str(ws), _SID, "mcp", {"status": "up"})

        sc.update_session_section(
            str(ws),
            _SID,
            "mcp",
            {"status": "up", "last_checked_at": "2026-05-04T00:00:00+00:00"},
        )

        cache = json.loads(sc.session_path_for(str(ws), _SID).read_text())
        assert cache["mcp"]["last_checked_at"] == "2026-05-04T00:00:00+00:00"

    def test_update_sections_restamps_too(self, tmp_path: Path):
        ws = _make_workspace(tmp_path)
        sc.update_session_sections(str(ws), _SID, {"lsp": {"status": "ready"}})
        first = json.loads(sc.session_path_for(str(ws), _SID).read_text())["lsp"][
            "last_checked_at"
        ]
        time.sleep(0.01)

        sc.update_session_sections(str(ws), _SID, {"lsp": {"status": "ready"}})

        second = json.loads(sc.session_path_for(str(ws), _SID).read_text())["lsp"][
            "last_checked_at"
        ]
        assert second > first


class TestFromHookResolvesViaAncestorWalk:
    """F4-proof coverage for shared.py's ``_from_hook`` pair.

    cwd sits at the PANTHER project root, several levels above the
    panther_ivy submodule that actually carries the workspace markers, so a
    write that lands in the deep workspace's cache resolved it rather than
    returning what it was handed.
    """

    def test_update_from_hook_resolves_the_deep_workspace(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
        project = tmp_path / "project"
        ws = project / "panther" / "plugins" / "services" / "testers" / "panther_ivy"
        (ws / "protocol-testing").mkdir(parents=True)
        monkeypatch.chdir(project)

        sc.update_from_hook("workflow", {"name": "build"})

        cache = json.loads(sc.cache_path_for(str(ws)).read_text())
        assert cache["workflow"] == {"name": "build"}

    def test_update_sections_from_hook_resolves_the_deep_workspace(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
        project = tmp_path / "project"
        ws = project / "panther" / "plugins" / "services" / "testers" / "panther_ivy"
        (ws / "protocol-testing").mkdir(parents=True)
        monkeypatch.chdir(project)

        sc.update_sections_from_hook({"workspace": {"protocol": "bgp"}})

        cache = json.loads(sc.cache_path_for(str(ws)).read_text())
        assert cache["workspace"] == {"protocol": "bgp"}

    def test_from_hook_no_ops_when_no_marker_anywhere(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
        empty = tmp_path / "empty"
        empty.mkdir()
        monkeypatch.chdir(empty)

        # Must not raise even though nothing resolves.
        outcome = sc.update_from_hook("workflow", {"name": "build"})

        assert outcome.written is False
        assert outcome.reason == "no workspace root"
