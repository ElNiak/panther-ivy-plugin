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

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests._launchers import tools_without_checksums
from tests._statusline_files import current_test_file, door, group_file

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


def _filed_at(root: Path | str, group: str | None = None) -> Path | None:
    """The cache file a write from a session started in ``root`` names."""
    return door(root, group=group).write({"workflow": {"name": "refine"}}).path


def _no_cache_files() -> bool:
    """True when nothing was written under the (isolated) cache root."""
    cache_root = Path(os.environ["PANTHER_IVY_STATUSLINE_CACHE_ROOT"])
    return not cache_root.exists() or not any(cache_root.rglob("*.json"))


# --- site 1: the key rule -------------------------------------------------------


def test_a_protocol_directory_keys_to_its_workspace_root(ivy: Path, bgp: Path) -> None:
    """A root under ``protocol-testing/bgp/`` hashes ``panther_ivy``, not itself."""
    assert sc.workspace_root_for(str(bgp)) == ivy
    assert _filed_at(bgp, "bgp") == _filed_at(ivy, "bgp") == group_file(ivy, "bgp")


def test_a_symlinked_root_keys_like_its_real_path(ivy: Path, tmp_path: Path) -> None:
    """Q2: real path on both sides, so a link to the root gives one directory."""
    link = tmp_path / "ivy-link"
    link.symlink_to(ivy, target_is_directory=True)
    assert sc.workspace_root_for(str(link)) == ivy
    assert _filed_at(link) == group_file(ivy)


def test_a_trailing_slash_does_not_change_the_key(ivy: Path) -> None:
    """Q2: ``<root>/`` and ``<root>`` are one key."""
    assert sc.workspace_root_for(f"{ivy}/") == ivy
    assert _filed_at(f"{ivy}/") == group_file(ivy)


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
    """Nothing to key: a write of any section names no file and invents no directory."""
    assert sc.workspace_root_for(str(bare)) is None
    for section in ("workflow", "test_file", "mcp"):
        assert door(bare, SESSION).write({section: {"x": 1}}).path is None
    assert _no_cache_files()
    assert not current_test_file(bare, SESSION).parent.exists()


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
    ivy: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``PANTHER_IVY_STATUSLINE_CACHE_PATH`` redirects the file, whatever the group."""
    override = tmp_path / "pinned.json"
    monkeypatch.setenv("PANTHER_IVY_STATUSLINE_CACHE_PATH", str(override))
    assert _filed_at(ivy, "bgp") == override


def test_a_write_through_a_protocol_directory_lands_where_the_root_reads(
    ivy: Path, bgp: Path
) -> None:
    """09's defect: a hook rooted in ``bgp/`` and the renderer now share one file."""
    written = door(bgp, group="bgp").write({"workflow": {"name": "refine"}})
    assert written.written
    assert written.path == group_file(ivy, "bgp")


# --- site 2: no Workspace root, no write ------------------------------------------


def test_a_write_writes_nothing_without_a_workspace_root(bare: Path) -> None:
    """Q6: nothing written, and the outcome names why."""
    outcome = door(bare).write({"workflow": {"name": "refine"}})
    assert (outcome.written, outcome.reason, outcome.path) == (False, NO_ROOT, None)
    assert _no_cache_files()


def test_a_multi_section_write_writes_nothing_without_a_workspace_root(
    bare: Path,
) -> None:
    """The same, for a multi-section write."""
    outcome = door(bare, SESSION).write(
        {"mcp": {"status": "up"}, "lsp": {"status": "ready"}}
    )
    assert (outcome.written, outcome.reason, outcome.path) == (False, NO_ROOT, None)
    assert _no_cache_files()


def test_a_clear_says_there_is_no_workspace_root(bare: Path) -> None:
    """A clear has nothing to key either."""
    outcome = door(bare).clear("workflow")
    assert (outcome.written, outcome.reason, outcome.path) == (False, NO_ROOT, None)


def test_a_current_test_write_writes_nothing_without_a_workspace_root(
    bare: Path,
) -> None:
    """Q6, for the per-session current-test file."""
    outcome = door(bare, SESSION).write({"test_file": {"basename": "a.ivy"}})
    assert (outcome.written, outcome.reason, outcome.path) == (False, NO_ROOT, None)
    assert _no_cache_files()


def test_the_path_override_does_not_license_a_write(
    bare: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The override redirects the file; whether there is anything to key is the rule's."""
    override = tmp_path / "pinned.json"
    monkeypatch.setenv("PANTHER_IVY_STATUSLINE_CACHE_PATH", str(override))
    outcome = door(bare).write({"workflow": {"name": "refine"}})
    assert outcome.reason == NO_ROOT
    assert not override.exists()


def test_no_verb_raises_without_a_workspace_root(bare: Path) -> None:
    """A read gives nothing, and each clear says why nothing went."""
    statusline = door(bare, SESSION)
    for section in ("workflow", "test_file", "mcp"):
        assert statusline.read(section) is None
        assert statusline.clear(section).reason == NO_ROOT
    assert statusline.start_launch().reason == NO_ROOT


def test_a_root_the_override_names_gives_the_same_reason(
    bare: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A root that resolved but holds no ``protocol-testing/`` above it."""
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(bare))
    assert sc.Statusline("").write({"workflow": {"name": "refine"}}).reason == NO_ROOT
    assert sc.Statusline(SESSION).write({"mcp": {"status": "up"}}).reason == NO_ROOT
    current_test = sc.Statusline(SESSION).write({"test_file": {"basename": "a.ivy"}})
    assert current_test.reason == NO_ROOT


def test_a_resolver_that_finds_nothing_names_the_same_reason(
    bare: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1: one reason whether the resolver found nothing or a root with nothing above."""
    monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
    monkeypatch.chdir(bare)
    assert sc.Statusline("").write({"workflow": {"name": "refine"}}).reason == NO_ROOT
    current_test = sc.Statusline(SESSION).write({"test_file": {"basename": "a.ivy"}})
    assert current_test.reason == NO_ROOT


# --- site 3: the library stamps the root it hashed ---------------------------------


def _file(path: Path) -> dict:
    """A cache file's JSON body."""
    return json.loads(path.read_text())


def test_a_section_write_stamps_its_workspace_root(ivy: Path, bgp: Path) -> None:
    """09 Q3: a top-level ``root``, the real path hashed, on every write."""
    outcome = door(bgp, group="bgp").write({"workflow": {"name": "refine"}})
    assert _file(outcome.path)["root"] == str(ivy)


def test_each_groups_file_carries_the_stamp(ivy: Path) -> None:
    """Every partition file is stamped, so any one is evidence."""
    for group in ("bgp", "quic", None):
        assert _file(_filed_at(ivy, group))["root"] == str(ivy)


def test_a_clear_stamps_the_file_it_writes_back(ivy: Path) -> None:
    """A clear rewrites the file, so it stamps it too, even one written before 18."""
    path = group_file(ivy, "bgp")
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"version": 1, "workflow": {"name": "refine"}}))
    assert door(ivy, group="bgp").clear("workflow").written
    assert _file(path) == {"version": 1, "root": str(ivy)}


def test_a_per_session_write_stamps_no_root(ivy: Path) -> None:
    """A session's files are in its Session folder, which already lies under one root."""
    outcome = door(ivy, SESSION, "bgp").write({"test_file": {"basename": "a.ivy"}})
    assert "root" not in _file(outcome.path)
    outcome = door(ivy, SESSION).write({"mcp": {"status": "up"}})
    assert "root" not in _file(outcome.path)


def test_the_stamp_is_not_a_section(ivy: Path) -> None:
    """08's replace rule and the sections a hook reads never see ``root``."""
    door(ivy, group="bgp").write({"workflow": {"name": "refine"}})
    body = _file(group_file(ivy, "bgp"))
    assert body["workflow"] == {"name": "refine"}
    assert sorted(body) == ["root", "version", "workflow"]


def test_a_rebuild_does_not_count_the_stamp_as_a_lost_section(ivy: Path) -> None:
    """``N section(s) lost`` counts sections, not the file's own keys."""
    path = group_file(ivy)
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps({"version": 0, "root": str(ivy), "workflow": {"name": "refine"}})
    )
    outcome = door(ivy).write({"workflow": {"name": "review"}})
    assert outcome.rebuilt
    assert outcome.sections_lost == 1


@pytest.mark.parametrize(
    ("program", "broken"), [("shasum", False), ("sha1sum", False), ("sha1sum", True)]
)
def test_the_renderers_digest_needs_only_one_of_the_two_programs(tmp_path, program, broken):
    """``shasum`` comes with Perl; a system without it has ``sha1sum`` from coreutils.

    One can also be there and not run: ``shasum`` without its Perl.
    """
    root = "/a/root with a space"
    tools = tools_without_checksums(tmp_path / "tools", program)
    if broken:
        (tools / "shasum").write_text("#!/no/such/perl\n")
        (tools / "shasum").chmod(0o755)
    done = subprocess.run(
        ["bash", "-c", 'source "$1"; statusline_workspace_digest "$2"', "bash",
         str(PLUGIN_ROOT / "scripts" / "statusline" / "cache.sh"), root],
        capture_output=True,
        text=True,
        timeout=20,
        env={"PATH": str(tools)},
    )

    assert (done.stdout, done.stderr) == (hashlib.sha1(root.encode()).hexdigest()[:12], "")
