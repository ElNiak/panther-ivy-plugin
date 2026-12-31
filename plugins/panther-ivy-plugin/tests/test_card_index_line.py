"""The session-start card's ``Index:`` line, as the card delivers it.

``workspace/detect.py`` grades the active group's ``.ivy-index/`` with
``lib.freshness.index_freshness``. Its walk for ``.ivy`` files the manifest
never saw skips dot-directories and ``__pycache__``, as the engine's own source
walks do, and stops at a wall-clock budget. A walk the budget cut short cannot
certify the tree, so the card says the question is undecided rather than
calling an unread tree fresh, or calling a built index "not built".

Each case runs the hook as a subprocess against a temporary workspace. The
cut-short case starts it through a wrapper that spends the budget first: no
seeded tree is slow enough to spend it for real.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests._hook_run import plugin_python

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
HOOK_SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
DETECT = HOOK_SCRIPTS / "workspace" / "detect.py"
SESSION_ID = "card-index-line-test"

if str(HOOK_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(HOOK_SCRIPTS))

from lib.freshness import INDEX_FORMAT_VERSION  # noqa: E402

#: Spends the walk's budget, then runs the hook as Claude Code would.
_SPENT_BUDGET_WRAPPER = (
    "import runpy, sys\n"
    f"sys.path.insert(0, {str(HOOK_SCRIPTS)!r})\n"
    "import lib.freshness\n"
    "lib.freshness.INDEX_WALK_BUDGET_S = 0.0\n"
    f"runpy.run_path({str(DETECT)!r}, run_name='__main__')\n"
)


def _workspace(
    tmp_path: Path,
    *,
    noise: tuple[str, ...] = (),
    stored_format: int = INDEX_FORMAT_VERSION,
    excluded: list[str] | None = None,
) -> None:
    """A PANTHER layout whose ``bgp`` group has a built index over one model.

    Args:
        tmp_path: The test's temp directory, used as the session cwd.
        noise: ``.ivy`` files to add under ``bgp/`` after the index is built.
        stored_format: The format number the manifest records; the engine's by
            default.
        excluded: The excluded folders the manifest records, which no marker names;
            none are recorded by default.
    """
    root = tmp_path / "panther" / "plugins" / "services" / "testers" / "panther_ivy"
    proto = root / "protocol-testing" / "bgp"
    proto.mkdir(parents=True)
    (root / ".ivyworkspace").write_text(
        json.dumps({"version": 3, "workspace_groups": {"bgp": ["bgp"]}})
    )
    model = proto / "a.ivy"
    model.write_text("#lang ivy1.7\n")
    index = proto / ".ivy-index"
    index.mkdir()
    (index / "manifest.json").write_text(
        json.dumps(
            {
                "version": stored_format,
                "protocol": "bgp",
                "exclude_paths": excluded,
                "files": {
                    "a.ivy": {
                        "mtime": model.stat().st_mtime,
                        "sha256": hashlib.sha256(model.read_bytes()).hexdigest(),
                    }
                },
            }
        )
    )
    for rel in noise:
        (proto / rel).parent.mkdir(parents=True, exist_ok=True)
        (proto / rel).write_text("#lang ivy1.7\n")


def _card(tmp_path: Path, argv: list[str]) -> str:
    """Run the hook with the starting workspace ``bgp``; return what it injected."""
    env = os.environ.copy()
    env.setdefault("CLAUDE_PLUGIN_ROOT", str(PLUGIN_ROOT))
    env["IVY_STARTING_WORKSPACE"] = "bgp"
    proc = subprocess.run(
        [plugin_python(), *argv],
        input=json.dumps({"session_id": SESSION_ID, "hook_event_name": "SessionStart"}),
        capture_output=True,
        text=True,
        timeout=20,
        cwd=str(tmp_path),
        env=env,
    )
    assert proc.returncode == 0, f"hook exited {proc.returncode}: {proc.stderr!r}"
    out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    return out.get("hookSpecificOutput", {}).get("additionalContext", "")


def test_a_dot_directory_or_pycache_model_leaves_the_index_fresh(tmp_path):
    """Neither file is one the index missed, so the card reads fresh."""
    _workspace(tmp_path, noise=(".hidden/x.ivy", "__pycache__/y.ivy"))
    context = _card(tmp_path, [str(DETECT)])
    assert "Index: fresh (1 files)." in context, context


def test_a_walk_the_budget_cut_short_reads_undecided(tmp_path):
    """Not "fresh", which nothing proved, and not "not built", which is false."""
    _workspace(tmp_path)
    context = _card(tmp_path, ["-c", _SPENT_BUDGET_WRAPPER])
    assert (
        "Index: undecided -- the .ivy walk was cut short by its time budget, "
        "so files the index never saw cannot be counted."
    ) in context, context


def test_an_index_stored_in_another_format_reads_stale_and_says_why(tmp_path):
    """The engine will not load it, so its untouched file still counts, and the line says why."""
    old = INDEX_FORMAT_VERSION - 1
    _workspace(tmp_path, stored_format=old)
    context = _card(tmp_path, [str(DETECT)])
    assert (
        "Index: stale_major -- 1 of 1 files differ from the manifest "
        f"(stored in index format {old}; the engine loads only format "
        f"{INDEX_FORMAT_VERSION})."
    ) in context, context


@pytest.mark.parametrize("noise", [(), ("b.ivy",)])
def test_other_excluded_folders_come_first_when_no_file_differs(tmp_path, noise):
    """"0 of 1 files differ" would read as if nothing were wrong."""
    _workspace(tmp_path, noise=noise, excluded=["protocol-testing/bgp/old"])
    context = _card(tmp_path, [str(DETECT)])
    why = (
        "it was built with other excluded folders "
        "(no longer excluded: protocol-testing/bgp/old)"
    )
    if noise:
        expected = f"Index: stale_major -- 1 of 1 files differ from the manifest ({why}; 1 not indexed)."
    else:
        expected = f"Index: stale_major -- {why}; 0 of 1 files differ from the manifest."
    assert expected in context, context
