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

import importlib
import importlib.util
import json
import os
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


def test_a_snapshot_whose_manifest_cannot_be_read_says_so(tmp_path: Path):
    detect = _load_detect()
    root = _snapshot(tmp_path, manifest=False)
    (root / ".session-snapshot.json").write_text("{not json", "utf-8")
    line = detect._plugin_line(root, {"IVY_PLUGIN_UNCOMMITTED": "0"})
    assert line.startswith("Plugin: snapshot (identity not read: ")
    assert ".session-snapshot.json" in line
    assert line.endswith("(0 uncommitted plugin change(s) in the live tree not running).")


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


# --- The Engine: clause beside the Plugin: line ------------------------------------------------
#
# Which engine code this session's MCP server runs, read from that server's own ``[ENGINE]``
# start-up line in this session's MCP log, never from the hook's environment. At a fresh start
# the card is usually built before the server has logged anything, so it often says unknown.

CARD_SID = "11111111-1111-1111-1111-111111111111"

#: A made-up engine commit; the clause names its first seven characters.
ENGINE_COMMIT = "a1b2c3d" + "0" * 33

PINNED_LINE = (
    "2026-10-21 17:22:11,773 ivy_lsp INFO: [MIL:startup] [ENGINE] This server runs engine "
    f"commit {ENGINE_COMMIT} (pinned: the engine snapshot); uncommitted engine files not "
    "running: 14 | "
    + json.dumps(
        {
            "told": True,
            "mode": "pinned",
            "commit": ENGINE_COMMIT,
            "uncommitted": 14,
            "call_id": "startup-1",
        }
    )
    + "\n"
)
PINNED_CLAUSE = "Engine: pinned a1b2c3d (14 uncommitted engine file(s) not running)."
NOT_LOGGED = (
    "Engine: unknown (this session's MCP server had not logged its start when this card was "
    "built)."
)
NO_SESSION = "Engine: not judged (the hook input names no session)."
NO_ENGINE_LINE = "Engine: unknown (this session's MCP log carries no engine line)."
UNREADABLE = "Engine: unknown (this session's MCP log could not be read)."
PREVIOUS_SERVER = "Engine: unknown (this session's MCP log is a previous server's)."

#: Each case: what this session's MCP log holds, and the clause the card says for it.
CARD_CASES = {
    "no-session": (None, NO_SESSION),
    "not-logged": ("", NOT_LOGGED),
    "no-engine-line": ("[MCP-READY] tools registered\n", NO_ENGINE_LINE),
    "unreadable": ("unreadable", UNREADABLE),
    "pinned": (PINNED_LINE, PINNED_CLAUSE),
}


def _project(tmp_path: Path, kind: str = "panther") -> Path:
    """A workspace root the card detects as ``kind`` (``panther`` or ``standalone``)."""
    root = tmp_path / "panther_ivy"
    root.mkdir(parents=True, exist_ok=True)
    if kind == "panther":
        (root / "protocol-testing").mkdir(exist_ok=True)
    return root


def _seed(seeds, log: str | None, pid: int) -> dict:
    """Seed this session's MCP log as ``CARD_CASES`` describes it; return the hook's payload."""
    if log is None:
        return {"hook_event_name": "SessionStart", "source": "startup"}
    if log == "unreadable":
        os.chmod(seeds.log(CARD_SID, pid, PINNED_LINE), 0)
    elif log:
        seeds.log(CARD_SID, pid, log)
    return {"session_id": CARD_SID, "hook_event_name": "SessionStart", "source": "startup"}


def _card(
    monkeypatch, capsys, tmp_path: Path, payload: dict, *, owner: str = "alive", phrase=None
) -> dict:
    """Run the card's ``main`` in-process with the log's owner read as ``owner``; its envelope.

    The owner is patched where ``server_evidence`` reads it, because the sandbox refuses ``ps`` and
    a real lookup would answer ``unknown`` whatever the PID. ``phrase``, when given, replaces the
    ``server_evidence.engine_phrase`` the loaded card calls.
    """
    monkeypatch.setenv("IVY_PLUGIN_MODE", "live-optin")
    monkeypatch.setenv("CLAUDE_ENV_FILE", "")
    monkeypatch.chdir(tmp_path)
    detect = _load_detect()
    monkeypatch.setattr(detect, "read_stdin", lambda: payload)
    if phrase is not None:
        monkeypatch.setattr(detect.server_evidence, "engine_phrase", phrase)
    monkeypatch.setattr(
        importlib.import_module("lib.hook_utils.session"), "pid_state", lambda _pid: owner
    )
    detect.main()
    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    return json.loads(lines[-1])


@pytest.mark.parametrize("case", sorted(CARD_CASES))
def test_the_engine_clause_follows_the_plugin_line_for_both_audiences(
    case, monkeypatch, capsys, tmp_path: Path, server_evidence_seeds
):
    log, clause = CARD_CASES[case]
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(_project(tmp_path)))
    out = _card(monkeypatch, capsys, tmp_path, _seed(server_evidence_seeds, log, 4242))
    assert f"Plugin: LIVE (opt-in). {clause}" in out["systemMessage"], out
    context = out["hookSpecificOutput"]["additionalContext"]
    assert f"Plugin: LIVE (opt-in). {clause}" in context, context


def test_a_dead_owners_log_is_a_previous_servers(
    monkeypatch, capsys, tmp_path: Path, server_evidence_seeds
):
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(_project(tmp_path)))
    payload = _seed(server_evidence_seeds, PINNED_LINE, 999999)
    out = _card(monkeypatch, capsys, tmp_path, payload, owner="dead")
    assert PREVIOUS_SERVER in out["systemMessage"], out
    assert PREVIOUS_SERVER in out["hookSpecificOutput"]["additionalContext"], out


def test_an_undetermined_owners_log_is_read(
    monkeypatch, capsys, tmp_path: Path, server_evidence_seeds
):
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(_project(tmp_path)))
    payload = _seed(server_evidence_seeds, PINNED_LINE, 4242)
    out = _card(monkeypatch, capsys, tmp_path, payload, owner="unknown")
    assert PINNED_CLAUSE in out["hookSpecificOutput"]["additionalContext"], out


def test_a_standalone_project_gets_the_clause_too(
    monkeypatch, capsys, tmp_path: Path, server_evidence_seeds
):
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(_project(tmp_path, "standalone")))
    out = _card(monkeypatch, capsys, tmp_path, _seed(server_evidence_seeds, PINNED_LINE, 4242))
    context = out["hookSpecificOutput"]["additionalContext"]
    assert context.startswith("[ivy-workspace] Detected standalone Ivy project at:"), context
    assert f"Plugin: LIVE (opt-in). {PINNED_CLAUSE}" in context, context
    assert f"Plugin: LIVE (opt-in). {PINNED_CLAUSE}" in out["systemMessage"], out


def test_no_ivy_project_gets_no_clause(
    monkeypatch, capsys, tmp_path: Path, server_evidence_seeds
):
    monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
    out = _card(monkeypatch, capsys, tmp_path, _seed(server_evidence_seeds, PINNED_LINE, 4242))
    context = out["hookSpecificOutput"]["additionalContext"]
    assert context.startswith("[ivy-workspace] No Ivy project detected."), context
    assert "Engine:" not in context, context
    assert "Engine:" not in out["systemMessage"], out


def test_the_hooks_own_engine_variables_are_never_read(
    monkeypatch, capsys, tmp_path: Path, server_evidence_seeds
):
    """The clause is the server's own word; the hook's environment says nothing about it."""
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(_project(tmp_path)))
    monkeypatch.setenv("IVY_ENGINE_MODE", "pinned")
    monkeypatch.setenv("IVY_ENGINE_COMMIT", ENGINE_COMMIT)
    monkeypatch.setenv("IVY_ENGINE_UNCOMMITTED", "14")
    out = _card(monkeypatch, capsys, tmp_path, _seed(server_evidence_seeds, "", 4242))
    assert f"Plugin: LIVE (opt-in). {NOT_LOGGED}" in out["systemMessage"], out
    assert NOT_LOGGED in out["hookSpecificOutput"]["additionalContext"], out


def test_a_failure_costs_the_clause_never_the_card(
    monkeypatch, capsys, tmp_path: Path, server_evidence_seeds
):
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(_project(tmp_path)))
    payload = _seed(server_evidence_seeds, PINNED_LINE, 4242)

    def boom(_engine):
        raise RuntimeError("boom")

    out = _card(monkeypatch, capsys, tmp_path, payload, phrase=boom)
    assert "Plugin: LIVE (opt-in). Engine: (RuntimeError: boom)." in out["systemMessage"], out
    assert "[ivy-workspace] Engine: line lost: RuntimeError: boom" in out["systemMessage"], out
    context = out["hookSpecificOutput"]["additionalContext"]
    assert "Plugin: LIVE (opt-in). Engine: (RuntimeError: boom)." in context, context


@pytest.mark.parametrize("case", sorted(CARD_CASES))
def test_the_real_hook_says_the_engine_clause(
    case, run_hook, hook_scripts_dir: Path, tmp_path: Path, server_evidence_seeds
):
    """The real hook, run from this checkout. The seeded log's owner is this test's process, which
    a ``ps`` reads alive, or undetermined under the sandbox: its log is read either way.
    """
    log, clause = CARD_CASES[case]
    payload = _seed(server_evidence_seeds, log, os.getpid())
    out = run_hook(
        hook_scripts_dir / "workspace/detect.py",
        payload,
        env={
            "IVY_PLUGIN_MODE": "live-optin",
            "IVY_WORKSPACE_ROOT": str(_project(tmp_path)),
            "CLAUDE_ENV_FILE": "",
        },
        cwd=tmp_path,
    )
    assert f"Plugin: LIVE (opt-in). {clause}" in out["systemMessage"], out
    context = out["hookSpecificOutput"]["additionalContext"]
    assert f"Plugin: LIVE (opt-in). {clause}" in context, context
