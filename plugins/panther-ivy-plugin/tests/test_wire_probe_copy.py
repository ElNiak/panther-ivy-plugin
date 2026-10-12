"""The wire-probe harness copies a repository tree into scratch as real files.

Statusline Repair ticket 40, item 5 (31's ruling R8; plan-time ruling P2). ``setup.copy_tree`` maps a
destination inside scratch to a source directory, which must sit inside "the repository": the git
work tree the harness is launched from, followed up through its superprojects to the outermost one
(P2) -- so ticket 43(a) can copy ``panther_ivy/protocol-testing/<p>``, which is outside the plugin
repository, and a run from a ``git archive`` (which has no ``.git``) still has a boundary.

The copy holds real files, never symlinks, and leaves out ``.ivy-index/`` (a copied index would turn
on ``mcp/indexing-ready.py``'s Signal 2), ``.panther-ivy/`` and ``.observability/`` (a copied
journal or flag would feed the probe's SessionStart sweeps).
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "probe" / "wire-probe.py"

#: Spawns get no IVY_* or GIT_* variables: an inherited GIT_DIR (set whenever the suite runs under a
#: git hook) would point git at the outer repository, and the suite's subprocess lint requires env=.
_ENV = {k: v for k, v in os.environ.items() if not k.startswith(("IVY_", "GIT_"))}


def _run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, env=_ENV, **kwargs)


@pytest.fixture
def wp():
    spec = importlib.util.spec_from_file_location("wire_probe_copy", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _tree(root: Path) -> Path:
    src = root / "protocol-testing" / "bgp"
    (src / "bgp_stack").mkdir(parents=True)
    (src / "bgp_stack" / "bgp_frame.ivy").write_text("#lang ivy1.7\n")
    (src / "README.md").write_text("bgp\n")
    for excluded in (".ivy-index", ".panther-ivy", ".observability"):
        (src / excluded).mkdir()
        (src / excluded / "state").write_text("x")
        (src / "bgp_stack" / excluded).mkdir()
        (src / "bgp_stack" / excluded / "state").write_text("x")
    return src


def _spec(copies: dict) -> dict:
    return {"setup": {"copy_tree": copies}}


class TestTheCopy:
    def test_the_tree_lands_as_real_files_without_the_three_state_dirs(self, wp, tmp_path):
        root, scratch = tmp_path / "repo", tmp_path / "scratch"
        scratch.mkdir()
        src = _tree(root)
        (src / "bgp_stack" / "alias.ivy").symlink_to(src / "bgp_stack" / "bgp_frame.ivy")
        lines = wp._copy_trees(_spec({"protocol-testing/bgp": "protocol-testing/bgp"}), scratch, root)
        dest = scratch / "protocol-testing" / "bgp"
        assert (dest / "bgp_stack" / "bgp_frame.ivy").read_text() == "#lang ivy1.7\n"
        alias = dest / "bgp_stack" / "alias.ivy"
        assert alias.is_file() and not alias.is_symlink()
        for excluded in (".ivy-index", ".panther-ivy", ".observability"):
            assert not (dest / excluded).exists()
            assert not (dest / "bgp_stack" / excluded).exists()
        assert lines == ["copied protocol-testing/bgp to protocol-testing/bgp (3 files)"]

    def test_no_copy_tree_copies_nothing_and_needs_no_repository(self, wp, tmp_path):
        assert wp._copy_trees({"setup": {}}, tmp_path, None) == []
        assert wp._copy_trees({}, tmp_path, None) == []


class TestTheBoundary:
    def test_a_source_outside_the_repository_is_refused(self, wp, tmp_path):
        root, scratch = tmp_path / "repo", tmp_path / "scratch"
        scratch.mkdir()
        _tree(root)
        _tree(tmp_path / "elsewhere")
        with pytest.raises(SystemExit, match="outside the repository"):
            wp._copy_trees(_spec({"bgp": "../elsewhere/protocol-testing/bgp"}), scratch, root)
        assert not (scratch / "bgp").exists()

    def test_a_symlink_leaving_the_repository_is_refused(self, wp, tmp_path):
        root, scratch = tmp_path / "repo", tmp_path / "scratch"
        scratch.mkdir()
        src = _tree(root)
        secret = tmp_path / "secret.txt"
        secret.write_text("not the repository's")
        (src / "leak.txt").symlink_to(secret)
        with pytest.raises(SystemExit, match="leak.txt"):
            wp._copy_trees(_spec({"bgp": "protocol-testing/bgp"}), scratch, root)
        assert not (scratch / "bgp").exists()

    def test_a_destination_leaving_scratch_is_refused(self, wp, tmp_path):
        root, scratch = tmp_path / "repo", tmp_path / "scratch"
        scratch.mkdir()
        _tree(root)
        with pytest.raises(SystemExit, match="leaves scratch"):
            wp._copy_trees(_spec({"../escape": "protocol-testing/bgp"}), scratch, root)
        assert not (tmp_path / "escape").exists()

    def test_no_repository_refuses_every_copy(self, wp, tmp_path):
        with pytest.raises(SystemExit, match="git work tree"):
            wp._copy_trees(_spec({"bgp": "protocol-testing/bgp"}), tmp_path, None)

    def test_a_source_that_is_not_a_directory_is_refused(self, wp, tmp_path):
        root, scratch = tmp_path / "repo", tmp_path / "scratch"
        scratch.mkdir()
        _tree(root)
        with pytest.raises(SystemExit, match="not a directory"):
            wp._copy_trees(_spec({"x": "protocol-testing/bgp/README.md"}), scratch, root)


class TestTheRepositoryRoot:
    def test_a_plain_work_tree_is_its_own_root(self, wp, tmp_path):
        repo = tmp_path / "repo"
        (repo / "a" / "b").mkdir(parents=True)
        _run(["git", "init", "-q", str(repo)], check=True)
        assert wp._repository_root(repo / "a" / "b") == repo.resolve()

    def test_a_submodule_reaches_its_superproject(self, wp, tmp_path):
        git = ["git", "-c", "user.email=probe@example.invalid", "-c", "user.name=probe"]
        inner, outer = tmp_path / "inner", tmp_path / "outer"
        for repo in (inner, outer):
            _run([*git, "init", "-q", str(repo)], check=True)
            (repo / "f").write_text("x")
            _run([*git, "-C", str(repo), "add", "f"], check=True)
            _run([*git, "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
        _run(
            [*git, "-C", str(outer), "-c", "protocol.file.allow=always", "submodule", "add", "-q",
             str(inner), "sub"],
            check=True,
        )
        (outer / "sub" / "deep").mkdir()
        assert wp._repository_root(outer / "sub" / "deep") == outer.resolve()

    def test_outside_any_work_tree_there_is_none(self, wp, tmp_path):
        assert wp._repository_root(tmp_path) is None

    def test_a_submodule_checkout_reaches_its_outermost_superproject(self, wp):
        # This checkout: the plugin repo inside panther_ivy inside PANTHER. A standalone clone or an
        # archive has no superproject, and the case has nothing to measure there.
        sup = _run(
            ["git", "-C", str(wp.PLUGIN_ROOT), "rev-parse", "--show-superproject-working-tree"],
            capture_output=True,
            text=True,
        )
        if sup.returncode != 0 or not sup.stdout.strip():
            pytest.skip("the plugin is not checked out as a submodule here")
        root = wp._repository_root(wp.PLUGIN_ROOT)
        assert wp.PLUGIN_ROOT.resolve().is_relative_to(root)
        assert Path(sup.stdout.strip()).resolve().is_relative_to(root)
        outer = _run(
            ["git", "-C", str(root), "rev-parse", "--show-superproject-working-tree"],
            capture_output=True,
            text=True,
        )
        assert not outer.stdout.strip()


class TestApplyScratchCopiesBeforeSeeding:
    def test_scratch_files_overlay_the_copied_tree(self, wp, tmp_path, monkeypatch):
        root = tmp_path / "repo"
        _tree(root)
        monkeypatch.setattr(wp.tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))
        monkeypatch.setattr(wp, "_repository_root", lambda start: root.resolve())
        spec = {
            "env": {},
            "cwd": str(tmp_path),
            "case_cwd": "{scratch}",
            "expect": {},
            "setup": {
                "copy_tree": {"protocol-testing/bgp": "protocol-testing/bgp"},
                "scratch_files": {"protocol-testing/bgp/README.md": "seeded\n"},
            },
        }
        wp._apply_scratch(spec, tmp_path / "run")
        dest = Path(spec["scratch_dir"]) / "protocol-testing" / "bgp"
        assert (dest / "bgp_stack" / "bgp_frame.ivy").is_file()
        assert (dest / "README.md").read_text() == "seeded\n"
