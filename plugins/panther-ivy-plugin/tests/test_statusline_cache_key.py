"""One Workspace root keys the statusline cache, on the writers' side.

Statusline Repair map, ticket 18, landing ticket 09's rulings. The cache key is
the **Workspace root**: the real path of the nearest directory, the handed one
or an ancestor, that holds ``protocol-testing/`` -- or of its
``panther/plugins/services/testers/panther_ivy`` child that holds it, the step
down from a PANTHER root (Q5, Q2). A per-protocol ``.ivyworkspace`` never
qualifies. Until 18 the library hashed whatever root it was handed, unresolved,
so a hook whose root resolved to ``protocol-testing/bgp/`` (it carries its own
``.ivyworkspace``) wrote to a digest the renderer never read.

With no Workspace root nothing is written, and the outcome says so with one
reason, ``no workspace root`` (Q6; plan-time ruling P1 replaced ticket 12's
``no workspace``, since the glossary's **Workspace** is the group selection).
The group partition is read from the same root (plan-time ruling P2).

The renderer's half of the rule is pinned in ``tests/statusline/run-tests.sh``.

A session's own two files are not in the cache: they are in its Session folder,
under the root the caller hands (``test_statusline_session_file.py``,
``test_statusline_current_test.py``). The no-root rule holds for them too.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

import lib.statusline_cache as sc  # noqa: E402

SESSION = "00893aaf-19fa-41d2-8238-13269b9b3ca0"
PANTHER_IVY_SUBPATH = Path("panther/plugins/services/testers/panther_ivy")
NO_ROOT = "no workspace root"


@pytest.fixture
def tree(tmp_path: Path) -> tuple[Path, Path]:
    """A PANTHER checkout whose ``panther_ivy`` holds ``protocol-testing/bgp/``.

    ``bgp/`` carries its own ``.ivyworkspace``, as every protocol directory in
    the real tree does. Returns ``(PANTHER root, panther_ivy real path)``.
    """
    panther = tmp_path / "PANTHER"
    ivy = panther / PANTHER_IVY_SUBPATH
    bgp = ivy / "protocol-testing" / "bgp"
    bgp.mkdir(parents=True)
    (bgp / ".ivyworkspace").write_text("")
    return panther, ivy.resolve()


@pytest.fixture
def ivy(tree: tuple[Path, Path]) -> Path:
    """The fixture tree's ``panther_ivy``, its Workspace root."""
    return tree[1]


@pytest.fixture
def bgp(ivy: Path) -> Path:
    """The fixture tree's protocol directory."""
    return ivy / "protocol-testing" / "bgp"


@pytest.fixture
def bare(tmp_path: Path) -> Path:
    """A directory with no ``protocol-testing/`` in it or above it."""
    root = tmp_path / "bare"
    root.mkdir()
    return root


def _digest_dir(path: Path) -> str:
    """The ``<hash>`` component of a cache path."""
    return path.relative_to(Path(sc._cache_root())).parts[0]


def _no_cache_files() -> bool:
    """True when nothing was written under the (isolated) cache root."""
    cache_root = Path(sc._cache_root())
    return not cache_root.exists() or not any(cache_root.rglob("*.json"))


# --- site 1: the key rule -------------------------------------------------------


def test_a_protocol_directory_keys_to_its_workspace_root(ivy: Path, bgp: Path) -> None:
    """A root under ``protocol-testing/bgp/`` hashes ``panther_ivy``, not itself."""
    assert sc.workspace_root_for(str(bgp)) == ivy
    assert sc.cache_path_for(str(bgp), "bgp") == sc.cache_path_for(str(ivy), "bgp")
    assert _digest_dir(sc.cache_path_for(str(bgp))) == sc._workspace_digest(str(ivy))


def test_a_symlinked_root_keys_like_its_real_path(ivy: Path, tmp_path: Path) -> None:
    """Q2: real path on both sides, so a link to the root gives one directory."""
    link = tmp_path / "ivy-link"
    link.symlink_to(ivy, target_is_directory=True)
    assert sc.workspace_root_for(str(link)) == ivy
    assert sc.cache_path_for(str(link)) == sc.cache_path_for(str(ivy))


def test_a_trailing_slash_does_not_change_the_key(ivy: Path) -> None:
    """Q2: ``<root>/`` and ``<root>`` are one key."""
    assert sc.workspace_root_for(f"{ivy}/") == ivy
    assert sc.cache_path_for(f"{ivy}/") == sc.cache_path_for(str(ivy))


def test_a_link_from_outside_the_tree_into_a_protocol_keys_to_its_workspace(
    ivy: Path, bgp: Path, tmp_path: Path
) -> None:
    """The path is resolved BEFORE the walk; a walk up the link's own path finds nothing."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    link = elsewhere / "bgp-link"
    link.symlink_to(bgp, target_is_directory=True)
    assert sc.workspace_root_for(str(link)) == ivy


def test_a_panther_root_steps_down_into_panther_ivy(tree: tuple[Path, Path]) -> None:
    """Q5: the step down both resolvers already took is kept."""
    panther, ivy = tree
    assert sc.workspace_root_for(str(panther)) == ivy


def test_a_standalone_ivy_project_keys_to_itself(tmp_path: Path) -> None:
    """Q5: no ``panther_ivy`` name check, so a standalone project has a root."""
    project = tmp_path / "my-models"
    (project / "protocol-testing" / "coap").mkdir(parents=True)
    project = project.resolve()
    assert sc.workspace_root_for(str(project)) == project
    assert sc.workspace_root_for(str(project / "protocol-testing" / "coap")) == project


def test_no_protocol_testing_above_means_no_workspace_root(bare: Path) -> None:
    """Nothing to key: the path functions raise rather than invent a directory."""
    assert sc.workspace_root_for(str(bare)) is None
    with pytest.raises(sc.NoWorkspaceRoot):
        sc.cache_path_for(str(bare))
    with pytest.raises(sc.NoWorkspaceRoot):
        sc.current_test_path_for(str(bare), SESSION)
    with pytest.raises(sc.NoWorkspaceRoot):
        sc.session_path_for(str(bare), SESSION)


def test_a_directory_that_does_not_exist_has_no_workspace_root(ivy: Path) -> None:
    """The renderer's ``cd`` fails on a missing directory; the writers must agree."""
    assert sc.workspace_root_for(str(ivy / "protocol-testing" / "gone")) is None


def test_the_walk_stops_at_ten_directories(ivy: Path) -> None:
    """The renderer's bound: the start and nine ancestors."""
    nine_below = ivy / "protocol-testing" / "a" / "b" / "c" / "d" / "e" / "f" / "g" / "h"
    nine_below.mkdir(parents=True)
    ten_below = nine_below / "i"
    ten_below.mkdir()
    assert sc.workspace_root_for(str(nine_below)) == ivy
    assert sc.workspace_root_for(str(ten_below)) is None


def test_the_path_override_still_redirects_the_file(
    bare: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``PANTHER_IVY_STATUSLINE_CACHE_PATH`` redirects the file, whatever the root."""
    override = tmp_path / "pinned.json"
    monkeypatch.setenv("PANTHER_IVY_STATUSLINE_CACHE_PATH", str(override))
    assert sc.cache_path_for(str(bare)) == override


def test_a_write_through_a_protocol_directory_lands_where_the_root_reads(
    ivy: Path, bgp: Path
) -> None:
    """09's defect: a hook rooted in ``bgp/`` and the renderer now share one file."""
    written = sc.update_section(str(bgp), "workflow", {"name": "refine"}, active_group="bgp")
    assert written.written
    assert written.path == sc.cache_path_for(str(ivy), "bgp")


# --- site 2: no Workspace root, no write ------------------------------------------


def test_update_section_writes_nothing_without_a_workspace_root(bare: Path) -> None:
    """Q6: nothing written, and the outcome names why."""
    outcome = sc.update_section(str(bare), "workflow", {"name": "refine"})
    assert (outcome.written, outcome.reason, outcome.path) == (False, NO_ROOT, None)
    assert _no_cache_files()


def test_update_sections_writes_nothing_without_a_workspace_root(bare: Path) -> None:
    """Q6, for a write spanning both partitions."""
    outcome = sc.update_sections(
        str(bare), {"workspace": {"protocol": "bgp"}, "workflow": {"name": "refine"}}
    )
    assert (outcome.written, outcome.reason, outcome.path) == (False, NO_ROOT, None)
    assert _no_cache_files()


def test_clear_section_says_there_is_no_workspace_root(bare: Path) -> None:
    """A clear has nothing to key either."""
    outcome = sc.clear_section(str(bare), "workflow")
    assert (outcome.written, outcome.reason, outcome.path) == (False, NO_ROOT, None)


def test_update_current_test_writes_nothing_without_a_workspace_root(
    bare: Path,
) -> None:
    """Q6, for the per-session current-test file."""
    outcome = sc.update_current_test(
        str(bare), SESSION, {"test_file": {"basename": "a.ivy"}}
    )
    assert (outcome.written, outcome.reason, outcome.path) == (False, NO_ROOT, None)
    assert _no_cache_files()


def test_the_path_override_does_not_license_a_write(
    bare: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The override redirects the file; whether there is anything to key is the rule's."""
    override = tmp_path / "pinned.json"
    monkeypatch.setenv("PANTHER_IVY_STATUSLINE_CACHE_PATH", str(override))
    outcome = sc.update_section(str(bare), "workflow", {"name": "refine"})
    assert outcome.reason == NO_ROOT
    assert not override.exists()


def test_readers_and_clears_degrade_without_a_workspace_root(
    bare: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``NoWorkspaceRoot`` never escapes a reader or a clear."""
    assert sc.read_current_test(str(bare), SESSION) is None
    sc.clear_current_test(str(bare), SESSION)
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(bare))
    assert sc.read_current_test_from_hook(SESSION, None) is None


def test_the_hook_wrappers_name_the_same_reason(
    bare: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A root that resolved but holds no ``protocol-testing/`` above it."""
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(bare))
    assert sc.update_from_hook("workflow", {"name": "refine"}).reason == NO_ROOT
    assert sc.update_sections_from_hook({"mcp": {"status": "up"}}).reason == NO_ROOT
    current_test = sc.update_current_test_from_hook(
        SESSION, {"test_file": {"basename": "a.ivy"}}, None
    )
    assert current_test.reason == NO_ROOT


def test_a_resolver_that_finds_nothing_names_the_same_reason(
    bare: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1: one reason whether the resolver found nothing or a root with nothing above."""
    monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
    monkeypatch.chdir(bare)
    assert sc.update_from_hook("workflow", {"name": "refine"}).reason == NO_ROOT
    current_test = sc.update_current_test_from_hook(
        SESSION, {"test_file": {"basename": "a.ivy"}}, None
    )
    assert current_test.reason == NO_ROOT


# --- site 3: the library stamps the root it hashed ---------------------------------


def _file(path: Path) -> dict:
    """A cache file's JSON body."""
    return json.loads(path.read_text())


def test_a_section_write_stamps_its_workspace_root(ivy: Path, bgp: Path) -> None:
    """09 Q3: a top-level ``root``, the real path hashed, on every write."""
    outcome = sc.update_section(str(bgp), "workflow", {"name": "refine"}, active_group="bgp")
    assert _file(outcome.path)["root"] == str(ivy)


def test_a_write_spanning_both_partitions_stamps_both_files(ivy: Path) -> None:
    """Each partition file carries the stamp, so either one is evidence."""
    sc.update_sections(
        str(ivy), {"workspace": {"protocol": "bgp"}, "workflow": {"name": "refine"}}, active_group="bgp"
    )
    assert _file(sc.cache_path_for(str(ivy), "default"))["root"] == str(ivy)
    assert _file(sc.cache_path_for(str(ivy), "bgp"))["root"] == str(ivy)


def test_a_clear_stamps_the_file_it_writes_back(ivy: Path) -> None:
    """A clear rewrites the file, so it stamps it too, even one written before 18."""
    path = sc.cache_path_for(str(ivy), "bgp")
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"version": 1, "workflow": {"name": "refine"}}))
    assert sc.clear_section(str(ivy), "workflow", active_group="bgp").written
    assert _file(path) == {"version": 1, "root": str(ivy)}


def test_a_per_session_write_stamps_no_root(ivy: Path) -> None:
    """A session's files are in its Session folder, which already lies under one root."""
    outcome = sc.update_current_test(
        str(ivy), SESSION, {"test_file": {"basename": "a.ivy"}}, active_group="bgp"
    )
    assert "root" not in _file(outcome.path)
    outcome = sc.update_session_section(str(ivy), SESSION, "mcp", {"status": "up"})
    assert "root" not in _file(outcome.path)


def test_the_stamp_is_not_a_section(ivy: Path) -> None:
    """08's replace rule and the sections a hook reads never see ``root``."""
    sc.update_section(str(ivy), "workflow", {"name": "refine"}, active_group="bgp")
    body = _file(sc.cache_path_for(str(ivy), "bgp"))
    assert body["workflow"] == {"name": "refine"}
    assert sorted(body) == ["root", "version", "workflow"]


def test_a_rebuild_does_not_count_the_stamp_as_a_lost_section(ivy: Path) -> None:
    """``N section(s) lost`` counts sections, not the file's own keys."""
    path = sc.cache_path_for(str(ivy), "default")
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"version": 0, "root": str(ivy), "workspace": {"protocol": "bgp"}}))
    outcome = sc.update_section(str(ivy), "workspace", {"protocol": "quic"})
    assert outcome.rebuilt
    assert outcome.sections_lost == 1
