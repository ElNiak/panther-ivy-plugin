"""What a statusline section write keeps: nothing it was not given.

Statusline Repair map, ticket 17, landing ticket 08's rulings:

- **Q1, replace everywhere.** A section write replaces the whole section, the
  per-session current-test file included. Until 17 every write laid its fields over the
  prior section (``{**existing, **data}``), so a key one write set outlived the
  state it described: ``mcp.last_error`` stayed beside ``status: up``. The one
  writer that sent part of a section, ``workspace/change-notify.py``, writes the
  session's own ``selection`` section whole and no shared section at all.
- **Q2, re-sync on** ``ivy_workspace``. ``statusline/sync.py`` also runs after an
  ``ivy_workspace`` call, so a re-selected group's ``workflow`` is re-synced from
  its home's flag, and cleared when there is none.
- **Q4/Q5, the Current test file.** The writer stores the file's ``path`` beside
  its ``basename``, so the renderer can mark a file that no longer exists. The
  renderer half is pinned in ``tests/statusline/run-tests.sh``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import lib.statusline_cache as sc  # noqa: E402
from tests._selection import write_selection  # noqa: E402
from tests._statusline_files import (  # noqa: E402
    current_test_file,
    door,
    group_file,
    session_file,
)

CHANGE_NOTIFY = SCRIPTS / "workspace" / "change-notify.py"
SYNC = SCRIPTS / "statusline" / "sync.py"
ANNOTATION = SCRIPTS / "render" / "workflow-aware-annotation.py"
HOOKS_JSON = PLUGIN_ROOT / "hooks" / "hooks.json"

SESSION = "merge-rulings-test"
IVY_WORKSPACE_TOOL = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workspace"


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A workspace root with ``protocol-testing/`` and a scratch cache root."""
    root = tmp_path / "panther_ivy"
    (root / "protocol-testing").mkdir(parents=True)
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(root))
    monkeypatch.setenv("PANTHER_IVY_STATUSLINE_CACHE_ROOT", str(tmp_path / "cache"))
    monkeypatch.delenv("PANTHER_IVY_STATUSLINE_CACHE_PATH", raising=False)
    return root


def _hook_env(ws: Path) -> dict:
    return {
        "IVY_WORKSPACE_ROOT": str(ws),
        "PANTHER_IVY_STATUSLINE_CACHE_ROOT": str(ws.parent / "cache"),
        "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT),
    }


def _read(path: Path) -> dict:
    return json.loads(path.read_text())


def _select(ws: Path, group: str) -> None:
    write_selection(ws, SESSION, group)


def _flag(ws: Path, protocol: str, workflow: str) -> None:
    home = ws / "protocol-testing" / protocol / ".panther-ivy"
    home.mkdir(parents=True, exist_ok=True)
    (home / "active-workflow").write_text(
        f"workflow: {workflow}\nphase: init\nstarted: '2026-09-30T10:00:00+00:00'\n"
    )


# ---------------------------------------------------------------------------
# Q1: a section write replaces the section
# ---------------------------------------------------------------------------


def test_a_write_drops_the_keys_it_does_not_send(ws: Path) -> None:
    """``mcp`` written down with an error, then up: the error goes with it.

    ``mcp`` is written to the session's own file since Statusline Repair ticket 19.
    """
    door(ws, SESSION).write(
        {"mcp": {"status": "down", "last_error": "startup-timeout"}}
    )
    outcome = door(ws, SESSION).write({"mcp": {"status": "up"}})

    section = _read(session_file(ws, SESSION))["mcp"]
    assert outcome.written
    assert "last_error" not in section, section
    assert section["status"] == "up"
    # 39 R5's stamp survives the rule: a timestamped section is re-stamped.
    assert "last_checked_at" in section


def test_a_multi_section_write_replaces_every_section_it_names(ws: Path) -> None:
    """A multi-section write replaces each section it names."""
    door(ws, SESSION).write(
        {
            "mcp": {"status": "down", "last_error": "x"},
            "lsp": {"status": "indexing", "extra": 1},
        }
    )
    door(ws, SESSION).write({"mcp": {"status": "up"}, "lsp": {"status": "ready"}})

    cache = _read(session_file(ws, SESSION))
    assert "last_error" not in cache["mcp"], cache["mcp"]
    assert "extra" not in cache["lsp"], cache["lsp"]


def test_a_section_the_write_does_not_name_is_left_alone(ws: Path) -> None:
    """Replace is per section: the file's other sections stay, one no catalogue holds too."""
    path = group_file(ws)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"version": 1, "workspace": {"status": "ready"}}))

    door(ws).write({"workflow": {"status": "up"}})

    cache = _read(path)
    assert cache["workspace"] == {"status": "ready"}
    assert cache["workflow"] == {"status": "up"}


def test_the_current_test_file_replaces_its_section_too(ws: Path) -> None:
    """08 Q1 names the per-session file: no exception."""
    door(ws, SESSION).write({"test_file": {"basename": "a.ivy", "path": "/x/a.ivy"}})
    door(ws, SESSION).write({"test_file": {"basename": "b.ivy"}})

    section = _read(current_test_file(ws, SESSION))["groups"]["default"]["test_file"]
    assert section == {"basename": "b.ivy"}


def test_a_callable_builds_the_section_from_its_current_value(ws: Path) -> None:
    """A writer that keeps part of a section reads it under the write's lock.

    This writes the section back whole without racing a peer's write: the current
    value is read inside the lock, never before the call.
    """
    before = {"agent": "ivy-refiner-agent", "running": [{"id": "a1"}]}
    door(ws, SESSION).write({"specialist": before})
    seen: list[dict | None] = []

    def build(current: dict | None) -> dict:
        seen.append(current)
        return {**(current or {}), "running": []}

    outcome = door(ws, SESSION).write({"specialist": build})

    assert outcome.written
    assert seen == [before]
    assert _read(session_file(ws, SESSION))["specialist"] == {
        "agent": "ivy-refiner-agent",
        "running": [],
    }
    assert outcome.prior("specialist") == before


def test_a_callable_sees_none_for_an_absent_section(ws: Path) -> None:
    """A section not yet written reaches the callable as ``None``."""
    seen: list[dict | None] = []
    door(ws).write({"workflow": lambda cur: seen.append(cur) or {"name": "build"}})
    assert seen == [None]


def test_a_callable_that_gives_no_dict_is_a_failed_write(ws: Path) -> None:
    """The renderer reads objects only, so nothing else is ever stored."""
    outcome = door(ws).write({"workflow": lambda cur: "build"})

    assert outcome.reason == "write failed: TypeError"
    assert not group_file(ws).exists()


def test_skip_if_is_decided_before_the_callable_runs(ws: Path) -> None:
    """An unchanged write never calls the callable."""
    door(ws).write({"workflow": {"name": "build"}})
    calls: list[dict | None] = []

    outcome = door(ws).write(
        {"workflow": lambda cur: calls.append(cur) or {"name": "build"}},
        skip_if=lambda cur: True,
    )

    assert outcome.reason == sc.UNCHANGED
    assert calls == []


def test_change_notify_writes_the_sessions_selection_and_no_shared_section(
    run_hook, ws: Path
) -> None:
    """The switch is filed in this session's ``selection``, never in the cache.

    A peer session's selection must not move with this session's switch, so the
    selected group is filed in no partition.
    """
    door(ws, SESSION).write({"selection": {"group": "bgp", "set_by": "explicit"}})
    _select(ws, "quic")

    out = run_hook(CHANGE_NOTIFY, {"session_id": SESSION}, env=_hook_env(ws), cwd=ws)

    assert "active workspace: quic (was: bgp)" in out.get("systemMessage", ""), out
    assert _read(session_file(ws, SESSION))["selection"] == {
        "group": "quic",
        "set_by": "explicit",
    }
    for group in ("default", "bgp", "quic"):
        assert not group_file(ws, group).exists()


# ---------------------------------------------------------------------------
# Q2: sync.py re-syncs on ivy_workspace
# ---------------------------------------------------------------------------


def test_sync_is_registered_after_ivy_workspace_calls() -> None:
    """08 Q2: ``hooks.json`` runs ``sync.py`` after every ``ivy_workspace`` call."""
    config = json.loads(HOOKS_JSON.read_text())
    commands = [
        hook["command"]
        for group in config["hooks"]["PostToolUse"]
        if group.get("matcher") == "mcp__.*ivy_workspace"
        for hook in group["hooks"]
    ]
    assert any("statusline/sync.py" in command for command in commands), commands


def _workspace_call(group: str, **extra: str) -> dict:
    return {
        "hook_event_name": "PostToolUse",
        "session_id": SESSION,
        "tool_name": IVY_WORKSPACE_TOOL,
        "tool_input": {"action": "set", "group": group, **extra},
    }


def test_selecting_a_group_clears_its_stale_workflow(run_hook, ws: Path) -> None:
    """The ticket's test: a stale ``workflow``, no flag in its home, then set."""
    (ws / "protocol-testing" / "bgp").mkdir()
    door(ws, group="bgp").write({"workflow": {"name": "refine", "phase": "old"}})
    _select(ws, "bgp")

    out = run_hook(SYNC, _workspace_call("bgp"), env=_hook_env(ws), cwd=ws)

    assert "workflow: <none> (was: refine) cleared" in out.get("systemMessage", ""), out
    assert "workflow" not in _read(group_file(ws, "bgp"))


def test_selecting_a_group_resyncs_its_homes_flag(run_hook, ws: Path) -> None:
    """A flag in the selected group's home replaces the stale ``workflow``."""
    _flag(ws, "bgp", "review")
    door(ws, group="bgp").write({"workflow": {"name": "refine", "phase": "old"}})
    _select(ws, "bgp")

    out = run_hook(SYNC, _workspace_call("bgp"), env=_hook_env(ws), cwd=ws)

    assert "workflow: review (was: refine)" in out.get("systemMessage", ""), out
    assert _read(group_file(ws, "bgp"))["workflow"]["name"] == "review"


def test_an_ivy_workspace_protocol_key_does_not_choose_the_home(
    run_hook, ws: Path
) -> None:
    """``protocol`` names the home on an ``ivy_workflow_state`` set only.

    ``ivy_workspace`` declares ``group``; a ``protocol`` key there is undeclared.
    Only a server on an engine from before the refusal of such a call runs it, and
    drops the key, so it proves nothing about which flag was written.
    """
    _flag(ws, "bgp", "review")
    _flag(ws, "quic", "refine")
    _select(ws, "quic")

    run_hook(SYNC, _workspace_call("quic", protocol="bgp"), env=_hook_env(ws), cwd=ws)

    assert _read(group_file(ws, "quic"))["workflow"]["name"] == "refine"


def test_a_cache_whose_body_is_a_list_does_not_crash_sync(run_hook, ws: Path) -> None:
    """A group file whose JSON is no object is read as one with no ``workflow``."""
    (ws / "protocol-testing" / "bgp").mkdir()
    _select(ws, "bgp")
    path = group_file(ws, "bgp")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[]")

    out = run_hook(SYNC, _workspace_call("bgp"), env=_hook_env(ws), cwd=ws)

    assert "ERROR" not in out.get("systemMessage", ""), out
    assert "[ivy-noop]" in out.get("systemMessage", ""), out


# ---------------------------------------------------------------------------
# Q4/Q5: the Current test file stores its path
# ---------------------------------------------------------------------------


def _edit(file_path: str, session_id: str | None, cwd: Path) -> dict:
    payload = {
        "hook_event_name": "PostToolUse",
        "tool_name": "Write",
        "tool_input": {"file_path": file_path, "content": "#lang ivy1.7\n"},
        "cwd": str(cwd),
    }
    if session_id is not None:
        payload["session_id"] = session_id
    return payload


def test_the_per_session_test_file_carries_the_path(run_hook, ws: Path) -> None:
    """With a session, the session's ``test_file`` names the absolute path."""
    target = ws / "protocol-testing" / "hand.ivy"
    target.write_text("#lang ivy1.7\n")

    run_hook(ANNOTATION, _edit(str(target), SESSION, ws), env=_hook_env(ws), cwd=ws)

    section = _read(current_test_file(ws, SESSION))["groups"]["default"]["test_file"]
    assert section["basename"] == "hand.ivy"
    assert section["path"] == str(target)


def test_a_relative_file_path_is_stored_against_the_payload_cwd(
    run_hook, ws: Path
) -> None:
    """The renderer tests ``[ -f path ]`` from its own cwd, so the path is absolute."""
    target = ws / "protocol-testing" / "rel.ivy"
    target.write_text("#lang ivy1.7\n")

    run_hook(
        ANNOTATION,
        _edit("protocol-testing/rel.ivy", SESSION, ws),
        env=_hook_env(ws),
        cwd=ws.parent,
    )

    section = _read(current_test_file(ws, SESSION))["groups"]["default"]["test_file"]
    assert section["path"] == str(target)
