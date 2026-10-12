"""The ``Plugin:`` line on ``workspace/detect.py``'s card (hook-review ticket 36, step 6).

A session launched by ``scripts/launch/ivy-claude`` runs a **session snapshot**
(an export of one committed plugin HEAD under ``.plugin-snapshots/<sha>/``),
never the live tree. The card names which one this session runs, so the user
can see it (ticket 36, ruling 5):

- a snapshot names its commit and how many uncommitted plugin changes in the
  live tree it is NOT running;
- a live tree says which of three cases put it there: ``opt-in``,
  ``snapshot failed: <reason>``, or ``not launched through the wrapper``;
- an **installed** copy (Claude Code's versioned cache) gets no line at all:
  someone who installed the plugin never meets the launcher, and a line telling
  them otherwise would be false (the user's ruling, 2026-09-23).

Which case applies is decided by the plugin root's PATH; the launcher's
``IVY_PLUGIN_*`` variables supply only the mode, the reason and the count.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
DETECT = SCRIPTS / "workspace" / "detect.py"
sys.path.insert(0, str(SCRIPTS))

SHA = "c24fa9eea10d9781c9137fa919985c2c7ae54f54"


def _load_detect():
    spec = importlib.util.spec_from_file_location(
        "workspace_detect_plugin_line", DETECT
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _snapshot(tmp_path: Path, *, manifest: bool = True) -> Path:
    root = tmp_path / ".plugin-snapshots" / SHA
    (root / "hooks").mkdir(parents=True)
    if manifest:
        (root / ".session-snapshot.json").write_text(
            json.dumps({"sha": SHA, "source_repo": "/x", "exported_at": "t"}), "utf-8"
        )
    return root


def _checkout(tmp_path: Path) -> Path:
    repo = tmp_path / "panther-ivy-plugin"
    root = repo / "plugins" / "panther-ivy-plugin"
    (root / "hooks").mkdir(parents=True)
    # A submodule's .git is a file, a clone's a directory; either marks a checkout.
    (repo / ".git").write_text("gitdir: ../.git/modules/x\n", "utf-8")
    return root


def _installed(tmp_path: Path) -> Path:
    root = tmp_path / ".claude" / "plugins" / "cache" / "mkt" / "panther-ivy-plugin"
    root = root / "1.0.0"
    (root / "hooks").mkdir(parents=True)
    return root


def test_snapshot_names_its_commit_and_the_uncommitted_count(tmp_path: Path):
    detect = _load_detect()
    line = detect._plugin_line(
        _snapshot(tmp_path),
        {"IVY_PLUGIN_MODE": "snapshot", "IVY_PLUGIN_UNCOMMITTED": "3"},
    )
    assert line == (
        "Plugin: snapshot c24fa9e (3 uncommitted plugin change(s) in the live tree "
        "not running)."
    )


def test_snapshot_without_the_launcher_count_says_unknown(tmp_path: Path):
    detect = _load_detect()
    line = detect._plugin_line(_snapshot(tmp_path), {})
    assert line == (
        "Plugin: snapshot c24fa9e (uncommitted plugin changes in the live tree: "
        "unknown)."
    )


def test_snapshot_sha_comes_from_the_directory_when_the_manifest_is_absent(
    tmp_path: Path,
):
    detect = _load_detect()
    line = detect._plugin_line(
        _snapshot(tmp_path, manifest=False), {"IVY_PLUGIN_UNCOMMITTED": "0"}
    )
    assert line.startswith("Plugin: snapshot c24fa9e (0 uncommitted")


def test_live_opt_in(tmp_path: Path):
    detect = _load_detect()
    line = detect._plugin_line(_checkout(tmp_path), {"IVY_PLUGIN_MODE": "live-optin"})
    assert line == "Plugin: LIVE (opt-in)."


def test_live_fallback_carries_the_reason(tmp_path: Path):
    detect = _load_detect()
    line = detect._plugin_line(
        _checkout(tmp_path),
        {
            "IVY_PLUGIN_MODE": "live-fallback",
            "IVY_PLUGIN_SNAPSHOT_ERROR": "disk on fire",
        },
    )
    assert line == "Plugin: LIVE (snapshot failed: disk on fire)."


def test_checkout_without_the_launcher(tmp_path: Path):
    detect = _load_detect()
    line = detect._plugin_line(_checkout(tmp_path), {})
    assert line == "Plugin: LIVE (not launched through the wrapper)."


def test_an_installed_copy_gets_no_line(tmp_path: Path):
    detect = _load_detect()
    installed = _installed(tmp_path)
    assert detect._plugin_line(installed, {}) == ""
    # Even a stray mode variable cannot make an installed copy claim a live tree.
    assert detect._plugin_line(installed, {"IVY_PLUGIN_MODE": "live-optin"}) == ""


def test_the_card_shows_the_line_to_both_audiences(
    run_hook, hook_scripts_dir: Path, tmp_path: Path
):
    """The real hook, run from this checkout: the line reaches the user and the model."""
    out = run_hook(
        hook_scripts_dir / "workspace/detect.py",
        {"session_id": "11111111-1111-1111-1111-111111111111"},
        env={
            "IVY_PLUGIN_MODE": "live-optin",
            "IVY_OBSERVABILITY_DIR": str(tmp_path / "obs"),
            "PANTHER_IVY_STATUSLINE_CACHE_ROOT": str(tmp_path / "cache"),
        },
        cwd=tmp_path,
    )
    assert "Plugin: LIVE (opt-in)." in out["systemMessage"]
    context = out["hookSpecificOutput"]["additionalContext"]
    assert "Plugin: LIVE (opt-in)." in context
