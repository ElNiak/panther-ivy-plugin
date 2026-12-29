"""Tests for the single workspace-root resolver and the log-dir chain.

Every case here puts ``cwd`` (or ``start_dir``) somewhere other than the
workspace it is meant to resolve, and seeds a decoy marker at the start
directory: a fixture that seeds the input and the expected answer under
the same path cannot distinguish "resolved" from "returned what it was
handed".
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.hook_utils import resolve_log_dir  # noqa: E402
from lib.workspace_root import resolve_workspace_root  # noqa: E402

_PANTHER_IVY_SUBPATH = Path("panther/plugins/services/testers/panther_ivy")


def _panther_topology(tmp_path: Path) -> tuple[Path, Path]:
    """Build the real PANTHER layout and return ``(start_dir, workspace)``.

    ``start_dir`` is the PANTHER project root; the workspace markers live
    only in the panther_ivy submodule several levels below it.
    """
    project = tmp_path / "project"
    workspace = project / _PANTHER_IVY_SUBPATH
    (workspace / "protocol-testing" / "bgp").mkdir(parents=True)
    (workspace / ".ivyworkspace").write_text("{}")
    return project, workspace


class TestResolveWorkspaceRoot:
    def test_resolves_the_submodule_not_the_start_dir(self, tmp_path):
        project, workspace = _panther_topology(tmp_path)
        resolved = resolve_workspace_root(start_dir=project, environ={})
        assert resolved == workspace
        assert resolved != project

    def test_walks_up_from_a_protocol_directory(self, tmp_path):
        _, workspace = _panther_topology(tmp_path)
        deep = workspace / "protocol-testing" / "bgp"
        assert resolve_workspace_root(start_dir=deep, environ={}) == workspace

    def test_standalone_project_with_only_the_marker_file(self, tmp_path):
        standalone = tmp_path / "standalone"
        standalone.mkdir()
        (standalone / ".ivyworkspace").write_text("{}")
        assert resolve_workspace_root(start_dir=standalone, environ={}) == standalone

    def test_bare_ancestor_with_protocol_testing_and_no_marker_file(self, tmp_path):
        """The standalone PANTHER-less layout: a protocol-testing/ dir, no marker.

        This is the case the cwd-parents walk in ``_find_protocol_testing_root``
        used to serve; the resolver probes every bare ancestor, so the walk is
        redundant and was deleted.
        """
        standalone = tmp_path / "standalone"
        (standalone / "protocol-testing" / "bgp").mkdir(parents=True)
        deep = standalone / "nested" / "deeper"
        deep.mkdir(parents=True)
        assert not (standalone / ".ivyworkspace").exists()
        assert resolve_workspace_root(start_dir=deep, environ={}) == standalone

    def test_env_override_wins_and_is_taken_verbatim(self, tmp_path):
        project, workspace = _panther_topology(tmp_path)
        override = tmp_path / "override-does-not-exist"
        resolved = resolve_workspace_root(
            start_dir=project, environ={"IVY_WORKSPACE_ROOT": str(override)}
        )
        assert resolved == override
        assert resolved != workspace

    def test_empty_override_falls_through_to_the_walk(self, tmp_path):
        project, workspace = _panther_topology(tmp_path)
        resolved = resolve_workspace_root(
            start_dir=project, environ={"IVY_WORKSPACE_ROOT": "  "}
        )
        assert resolved == workspace

    def test_no_marker_anywhere_returns_none_never_cwd(self, tmp_path):
        empty = tmp_path / "empty"
        empty.mkdir()
        assert resolve_workspace_root(start_dir=empty, environ={}) is None

    def test_defaults_to_cwd_when_no_start_dir(self, tmp_path, monkeypatch):
        project, workspace = _panther_topology(tmp_path)
        monkeypatch.chdir(project)
        assert resolve_workspace_root(environ={}) == workspace

    def test_defaults_to_os_environ_when_no_environ(self, tmp_path, monkeypatch):
        project, workspace = _panther_topology(tmp_path)
        override = tmp_path / "from-os-environ"
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(override))
        assert resolve_workspace_root(start_dir=project) == override
        monkeypatch.delenv("IVY_WORKSPACE_ROOT")
        assert resolve_workspace_root(start_dir=project) == workspace

    def test_returns_none_when_cwd_raises_and_no_start_dir(self, monkeypatch):
        """An unlinked or unreadable cwd, with no explicit ``start_dir``,
        degrades to "no workspace" rather than propagating: there is no
        start directory to walk from, so this is the same terminal case
        as "no ancestor carries a marker" rather than a distinct error
        path. An explicit ``start_dir`` bypasses ``os.getcwd()`` entirely
        and is unaffected (see the other cases in this class).
        """

        def _boom():
            raise OSError("cwd has been unlinked")

        monkeypatch.setattr(os, "getcwd", _boom)
        assert resolve_workspace_root(environ={}) is None


class TestFindPantherIvy:
    """The Python copy of the launcher's ``find_panther_ivy`` (Statusline Repair ticket 41).

    Imported per test, so this class alone fails while the function does not
    exist, rather than the whole file.
    """

    @staticmethod
    def _find(start_dir, environ):
        from lib.workspace_root import find_panther_ivy

        return find_panther_ivy(start_dir=start_dir, environ=environ)

    def test_the_resolvers_root_when_it_holds_protocol_testing(self, tmp_path):
        _, workspace = _panther_topology(tmp_path)
        assert self._find(workspace, {}) == workspace

    def test_a_protocol_marker_below_a_panther_root_is_stepped_over(self, tmp_path):
        """``bgp/.ivyworkspace`` is the resolver's first hit; the PANTHER subpath walk
        then finds the submodule from the project root above it.
        """
        _, workspace = _panther_topology(tmp_path)
        bgp = workspace / "protocol-testing" / "bgp"
        (bgp / ".ivyworkspace").write_text("{}")
        assert resolve_workspace_root(start_dir=bgp, environ={}) == bgp
        assert self._find(bgp, {}) == workspace

    def test_an_override_holding_protocol_testing_wins(self, tmp_path):
        project, _ = _panther_topology(tmp_path)
        other = tmp_path / "other"
        (other / "protocol-testing").mkdir(parents=True)
        assert self._find(project, {"IVY_WORKSPACE_ROOT": str(other)}) == other

    def test_a_checkout_outside_panther_is_found_only_through_the_resolver(
        self, tmp_path
    ):
        """Plan-time ruling P1 (user): ``find_panther_ivy`` as it is. A ``protocol-testing/``
        met directly counts only as the resolver's first hit, so a start under a
        protocol's marker in a ``panther_ivy`` checkout outside PANTHER finds nothing,
        where the cache's ``workspace_root_for`` would find the checkout.
        """
        checkout = tmp_path / "panther_ivy"
        bgp = checkout / "protocol-testing" / "bgp"
        bgp.mkdir(parents=True)
        (bgp / ".ivyworkspace").write_text("{}")
        assert self._find(checkout, {}) == checkout
        assert self._find(bgp, {}) is None

    def test_nothing_found_is_none(self, tmp_path):
        bare = tmp_path / "bare"
        bare.mkdir()
        assert self._find(bare, {}) is None


class TestLoadIvyworkspace:
    """The one reader of a workspace's ``.ivyworkspace`` file.

    Imported per test, so this class alone fails while the function does not
    exist, rather than the whole file.
    """

    @staticmethod
    def _load(workspace_root):
        from lib.workspace_root import load_ivyworkspace

        return load_ivyworkspace(workspace_root)

    def test_the_files_object_is_returned_with_its_key_order(self, tmp_path):
        config = {"version": 3, "workspace_groups": {"zeta": ["z"], "alpha": ["a"]}}
        (tmp_path / ".ivyworkspace").write_text(json.dumps(config))
        loaded = self._load(tmp_path)
        assert loaded == config
        assert list(loaded["workspace_groups"]) == ["zeta", "alpha"]

    def test_a_root_given_as_a_string_reads_the_same_file(self, tmp_path):
        (tmp_path / ".ivyworkspace").write_text('{"version": 3}')
        assert self._load(str(tmp_path)) == {"version": 3}

    def test_a_root_without_the_file_gives_an_empty_object(self, tmp_path):
        assert self._load(tmp_path) == {}

    def test_a_file_that_is_not_json_gives_an_empty_object(self, tmp_path):
        (tmp_path / ".ivyworkspace").write_text("{not json")
        assert self._load(tmp_path) == {}


class TestResolveLogDir:
    def test_explicit_observability_dir_wins(self, tmp_path):
        obs = tmp_path / "obs"
        path = resolve_log_dir("sess-1", environ={"IVY_OBSERVABILITY_DIR": str(obs)})
        assert Path(path) == obs / "sessions" / "sess-1"

    def test_falls_back_to_the_resolved_workspace(self, tmp_path, monkeypatch):
        project, workspace = _panther_topology(tmp_path)
        monkeypatch.chdir(project)
        path = resolve_log_dir("sess-2", environ={})
        assert Path(path) == workspace / ".observability" / "sessions" / "sess-2"

    def test_never_raises_when_cwd_is_gone(self, tmp_path, monkeypatch):
        """Call-site proof that the tempdir fallback still fires under a
        raising cwd, now that the guard lives in the resolver itself
        rather than here (see ``TestResolveWorkspaceRoot``'s
        ``test_returns_none_when_cwd_raises_and_no_start_dir``).
        ``lib.side_state``'s ``record_root`` and ``sessions_root`` both call
        ``resolve_log_dir`` with no handler of their own, so this is the one
        call-site test that matters for those callers -- and since every
        per-session record now goes through a slot, they are its only
        callers left outside the resolver's own module.
        """
        def _boom():
            raise OSError("cwd has been unlinked")

        monkeypatch.setenv("TMPDIR", str(tmp_path))
        monkeypatch.setattr(tempfile, "tempdir", None)
        monkeypatch.setattr(os, "getcwd", _boom)
        path = resolve_log_dir("sess-4", environ={})
        assert Path(path) == tmp_path / f"ivy-observability-{os.getuid()}" / "sessions" / "sess-4"

    def test_tempdir_fallback_honours_tmpdir_never_literal_tmp(
        self, tmp_path, monkeypatch
    ):
        empty = tmp_path / "empty"
        empty.mkdir()
        monkeypatch.chdir(empty)
        monkeypatch.setenv("TMPDIR", str(tmp_path))
        monkeypatch.setattr(tempfile, "tempdir", None)
        path = resolve_log_dir("sess-3", environ={})
        assert Path(path) == tmp_path / f"ivy-observability-{os.getuid()}" / "sessions" / "sess-3"
