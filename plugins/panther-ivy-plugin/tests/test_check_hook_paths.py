"""Tests for the SessionStart self-test ``session/start/check-hook-paths.py``.

Three scenarios cover the hook's contract:

  * Clean tree → ``[ivy-noop] all hooks.json command paths verified``. It is a
    one-script tree, not the real plugin: the real tree's check can outrun the
    hook's budget on a loaded machine, and ``test_tree_check.py`` already
    pins the real tree as clean.
  * Constructed tree with one missing script → ``[ivy-meta] N hook script(s)
    missing`` system message + ``additionalContext`` listing the missing rels.
  * Missing or unparseable hooks.json → graceful ``[ivy-meta]`` error
    message, no crash.

The hook always exits 0 so a missing path never blocks a session.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "hooks" / "scripts" / "session/start/check-hook-paths.py"


# The runtime always sends one; a payload without it draws the outcome record's
# "not written" WARN ahead of the line these cases pin (hook-review ticket 44).
SESSION = {"session_id": "check-hook-paths-test"}


def _clean_tree(root: Path) -> Path:
    """Build a plugin tree with one registered script that imports and names nothing undefined."""
    probe = root / "hooks" / "scripts" / "probe"
    probe.mkdir(parents=True)
    (probe / "ok.py").write_text("x = 1\n")
    (root / "hooks" / "hooks.json").write_text(json.dumps({
        "hooks": {"SessionStart": [{"hooks": [{
            "type": "command",
            "command": "python3 ${CLAUDE_PLUGIN_ROOT}/hooks/scripts/probe/ok.py",
        }]}]},
    }))
    return root


def test_clean_plugin_tree_emits_noop(run_hook, tmp_path: Path):
    root = _clean_tree(tmp_path / "clean-plugin")
    out = run_hook(SCRIPT, SESSION, env={"CLAUDE_PLUGIN_ROOT": str(root)})
    assert out.get("systemMessage", "").startswith("[ivy-noop]")
    assert "verified" in out["systemMessage"]


def test_missing_script_surfaces_meta_warning(run_hook, tmp_path: Path):
    """Build a fake plugin with a hooks.json pointing at a non-existent script."""
    fake_root = tmp_path / "fake-plugin"
    (fake_root / "hooks").mkdir(parents=True)
    (fake_root / "hooks" / "hooks.json").write_text(json.dumps({
        "hooks": {
            "SessionStart": [
                {"hooks": [{
                    "type": "command",
                    "command": "python3 ${CLAUDE_PLUGIN_ROOT}/hooks/scripts/missing.py",
                    "timeout": 5,
                }]},
            ],
        },
    }))
    out = run_hook(SCRIPT, {}, env={"CLAUDE_PLUGIN_ROOT": str(fake_root)})
    assert "missing" in out["systemMessage"]
    ctx = out["hookSpecificOutput"]["additionalContext"]
    assert "hooks/scripts/missing.py" in ctx


def test_unparseable_hooks_json_surfaces_meta_warning(run_hook, tmp_path: Path):
    fake_root = tmp_path / "fake-plugin"
    (fake_root / "hooks").mkdir(parents=True)
    (fake_root / "hooks" / "hooks.json").write_text("{ this is not valid json")
    out = run_hook(SCRIPT, {}, env={"CLAUDE_PLUGIN_ROOT": str(fake_root)})
    assert "[ivy-meta]" in out["systemMessage"]
    assert "unparseable" in out["systemMessage"]


def test_missing_hooks_json_surfaces_meta_warning(run_hook, tmp_path: Path):
    fake_root = tmp_path / "fake-plugin-no-hooks"
    fake_root.mkdir()
    out = run_hook(SCRIPT, {}, env={"CLAUDE_PLUGIN_ROOT": str(fake_root)})
    assert "[ivy-meta]" in out["systemMessage"]
    assert "not found" in out["systemMessage"]


def test_no_plugin_root_emits_noop(run_hook):
    """Run with CLAUDE_PLUGIN_ROOT empty — hook should not crash."""
    out = run_hook(SCRIPT, SESSION, env={"CLAUDE_PLUGIN_ROOT": ""})
    assert out.get("systemMessage", "").startswith("[ivy-noop]")


def test_a_manifest_resolving_outside_the_plugin_root_is_reported_not_read(
    run_hook, tmp_path: Path
):
    """``<root>/hooks/hooks.json`` is composed, never verified to be inside ``<root>``.

    The hook reads whatever that join lands on, and a symlink at
    ``hooks/hooks.json`` makes it land anywhere. Everything downstream — the
    registered script paths, the import sweep, the ``pyflakes`` pass — is then
    a report about a different tree, delivered under this plugin's name. The
    check still exits 0: naming the surprise is the whole job, and blocking a
    session start on it would be more disruptive than the problem.
    """
    fake_root = tmp_path / "fake-plugin"
    (fake_root / "hooks").mkdir(parents=True)
    elsewhere = tmp_path / "outside" / "hooks.json"
    elsewhere.parent.mkdir(parents=True)
    elsewhere.write_text(json.dumps({"hooks": {}}))
    (fake_root / "hooks" / "hooks.json").symlink_to(elsewhere)

    out = run_hook(SCRIPT, {}, env={"CLAUDE_PLUGIN_ROOT": str(fake_root)})
    assert "[ivy-meta]" in out["systemMessage"]
    assert "hooks.json resolves outside CLAUDE_PLUGIN_ROOT" in out["systemMessage"]


def test_a_dangling_outside_symlink_reads_as_outside_not_missing(
    run_hook, tmp_path: Path
):
    """The containment check runs before the existence check, on purpose.

    A dangling link pointing out of the tree is the more alarming of the two
    facts, and ``not found`` would hide it behind the less alarming one.
    """
    fake_root = tmp_path / "fake-plugin"
    (fake_root / "hooks").mkdir(parents=True)
    (fake_root / "hooks" / "hooks.json").symlink_to(tmp_path / "outside" / "gone.json")

    out = run_hook(SCRIPT, {}, env={"CLAUDE_PLUGIN_ROOT": str(fake_root)})
    assert "resolves outside CLAUDE_PLUGIN_ROOT" in out["systemMessage"]


SID = "11111111-1111-4111-8111-111111111111"


def _end_row(tmp_path: Path) -> dict:
    """The end row check-hook-paths.py wrote to this session's outcome record."""
    path = tmp_path / "observability" / "sessions" / SID / "hook-outcomes.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    ends = [r for r in rows if r.get("phase") == "end"]
    assert len(ends) == 1, rows
    return ends[0]


class TestTreeCheckSummaryOnTheEndRow:
    """Ticket 09 ruling 7, landed by hook-review ticket 37 step 6.

    The SessionStart tree check leaves its summary on its own outcome-record
    end row -- counts plus script names only -- so a later reader can ask "was
    the tree clean at the start of session X" without the scrollback. The full
    diagnostic stays in ``systemMessage``.
    """

    def test_a_clean_tree_records_its_counts(self, run_hook, tmp_path: Path):
        root = _clean_tree(tmp_path / "clean-plugin")
        run_hook(SCRIPT, {"session_id": SID}, env={"CLAUDE_PLUGIN_ROOT": str(root)})
        end = _end_row(tmp_path)
        assert end["outcome"] == "noop"
        assert end["detail"] == "1 paths; 1 import; 0 undefined", end

    def test_a_broken_tree_records_the_script_names(self, run_hook, tmp_path: Path):
        fake_root = tmp_path / "fake-plugin"
        probe = fake_root / "hooks" / "scripts" / "probe"
        probe.mkdir(parents=True)
        (probe / "bad.py").write_text("x = undefined_name\n")
        (fake_root / "hooks" / "hooks.json").write_text(json.dumps({
            "hooks": {"SessionStart": [{"hooks": [{
                "type": "command",
                "command": "python3 ${CLAUDE_PLUGIN_ROOT}/hooks/scripts/probe/bad.py",
            }]}]},
        }))
        out = run_hook(SCRIPT, {"session_id": SID}, env={"CLAUDE_PLUGIN_ROOT": str(fake_root)})
        assert "[ivy-tree] BROKEN" in out["systemMessage"]
        end = _end_row(tmp_path)
        assert end["outcome"] == "context"
        assert end["detail"] == "BROKEN 1: bad.py", end
