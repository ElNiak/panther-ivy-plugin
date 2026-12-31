"""``lib/plugin_snapshot.py``: which commit a session snapshot is, read without ``git``.

A session launched by ``scripts/launch/ivy-claude`` runs an export of one plugin commit at
``<PANTHER root>/.plugin-snapshots/<sha>/``. The export is not a checkout, so ``git`` run in it
answers for the repository around it. What is pinned:

* a root is a snapshot when its parent directory is ``.plugin-snapshots``, and only then;
* its commit is the ``sha`` of its ``.session-snapshot.json``, or the directory's own name
  when the manifest is absent and that name is a commit id;
* a manifest that cannot be read, that names no commit, or that names another commit than the
  directory gives no commit, and says why;
* the names it reads agree with the export that writes them (``scripts/session-snapshot.py``)
  and with the engine's own copy of the reader.
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import pytest

from tests import _parity

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib import plugin_snapshot  # noqa: E402

SHA = "dd29f8029f3058e83b1d94ac6b701e7cc936ab27"


def _root(tmp_path: Path, name: str = SHA, manifest: str | None = None) -> Path:
    root = tmp_path / ".plugin-snapshots" / name
    root.mkdir(parents=True)
    if manifest is not None:
        (root / ".session-snapshot.json").write_text(manifest, "utf-8")
    return root


def test_a_root_outside_the_snapshots_directory_is_not_a_snapshot(tmp_path: Path):
    identity = plugin_snapshot.snapshot_identity(tmp_path / "plugins" / "panther-ivy-plugin")
    assert identity == plugin_snapshot.SnapshotIdentity(False, None, None)


def test_the_manifest_names_the_commit(tmp_path: Path):
    root = _root(tmp_path, manifest=json.dumps({"sha": SHA, "source_repo": "/x"}))
    assert plugin_snapshot.snapshot_identity(root) == plugin_snapshot.SnapshotIdentity(
        True, SHA, None
    )


def test_without_a_manifest_the_directory_names_the_commit(tmp_path: Path):
    assert plugin_snapshot.snapshot_identity(_root(tmp_path)).sha == SHA


@pytest.mark.parametrize(
    ("name", "manifest", "why"),
    [
        (SHA, "{not json", "could not be read"),
        (SHA, json.dumps(["not", "an", "object"]), "names no commit"),
        (SHA, json.dumps({"sha": ""}), "names no commit"),
        (SHA, json.dumps({"sha": "0" * 40}), "names commit 0000000"),
        ("not-a-sha", None, "is not a commit id"),
    ],
)
def test_an_identity_that_cannot_be_read_names_no_commit_and_says_why(
    tmp_path: Path, name: str, manifest: str | None, why: str
):
    identity = plugin_snapshot.snapshot_identity(_root(tmp_path, name, manifest))
    assert identity.is_snapshot is True and identity.sha is None
    assert identity.problem is not None and why in identity.problem, identity.problem


def _constants(path: Path, names: set[str]) -> dict[str, object]:
    """The module-level string constants ``names`` of the source file ``path``."""
    found: dict[str, object] = {}
    for node in ast.parse(path.read_text("utf-8")).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name) and target.id in names:
                found[target.id] = ast.literal_eval(node.value)
    return found


def test_the_names_agree_with_the_export_that_writes_them():
    export = _constants(PLUGIN_ROOT / "scripts" / "session-snapshot.py", {"BUNDLE", "MANIFEST"})
    assert export == {"BUNDLE": plugin_snapshot.BUNDLE, "MANIFEST": plugin_snapshot.MANIFEST}


def test_the_engines_copy_reads_the_same_names():
    engine = _parity.require_engine("ivy_lsp/mcp/tools/plugin_snapshot.py")
    names = {"SNAPSHOTS_DIRNAME", "MANIFEST", "BUNDLE"}
    assert _constants(engine, names) == {
        "SNAPSHOTS_DIRNAME": plugin_snapshot.SNAPSHOTS_DIRNAME,
        "MANIFEST": plugin_snapshot.MANIFEST,
        "BUNDLE": plugin_snapshot.BUNDLE,
    }
