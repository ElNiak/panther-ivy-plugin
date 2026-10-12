"""What a statusline section write keeps: nothing it was not given.

Statusline Repair map, ticket 17, landing ticket 08's rulings:

- **Q1, replace everywhere.** A section write replaces the whole section, the
  per-session current-test file included. Until 17 every write laid its fields over the
  prior section (``{**existing, **data}``), so a key one write set outlived the
  state it described: ``mcp.last_error`` stayed beside ``status: up``. The one
  writer that sent part of a section, ``workspace/change-notify.py``, no longer
  writes the ``workspace`` section at all: it writes the session's own
  ``selection`` section whole, and ``workspace`` keeps ``root`` (which the
  dead-cache sweep reads) and ``detected_at``.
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


def test_update_section_drops_keys_the_write_does_not_send(ws: Path) -> None:
    """``mcp`` written down with an error, then up: the error goes with it.

    ``mcp`` is written to the session's own file since Statusline Repair ticket 19.
    """
    sc.update_session_section(
        str(ws), SESSION, "mcp", {"status": "down", "last_error": "startup-timeout"}
    )
    outcome = sc.update_session_section(str(ws), SESSION, "mcp", {"status": "up"})

    section = _read(sc.session_path_for(str(ws), SESSION))["mcp"]
    assert outcome.written
    assert "last_error" not in section, section
    assert section["status"] == "up"
    # 39 R5's stamp survives the rule: a timestamped section is re-stamped.
    assert "last_checked_at" in section


def test_update_from_hook_drops_keys_the_write_does_not_send(ws: Path) -> None:
    """The path ``mcp/health.py`` writes through."""
    sc.update_session_section_from_hook(
        SESSION, "mcp", {"status": "down", "last_error": "tcp-unreachable"}
    )
    sc.update_session_section_from_hook(SESSION, "mcp", {"status": "up"})

    section = _read(sc.session_path_for(str(ws), SESSION))["mcp"]
    assert "last_error" not in section, section


def test_update_sections_replaces_every_section_it_writes(ws: Path) -> None:
    """A multi-section write replaces each section it names."""
    sc.update_sections(
        str(ws),
        {
            "workflow": {"status": "down", "last_error": "x"},
            "workspace": {"status": "indexing", "extra": 1},
        },
    )
    sc.update_sections(
        str(ws), {"workflow": {"status": "up"}, "workspace": {"status": "ready"}}
    )

    cache = _read(sc.cache_path_for(str(ws), "default"))
    assert "last_error" not in cache["workflow"], cache["workflow"]
    assert "extra" not in cache["workspace"], cache["workspace"]


def test_a_section_the_write_does_not_name_is_left_alone(ws: Path) -> None:
    """Replace is per section: the file's other sections stay."""
    sc.update_section(str(ws), "workspace", {"status": "ready"})
    sc.update_section(str(ws), "workflow", {"status": "up"})

    cache = _read(sc.cache_path_for(str(ws), "default"))
    assert cache["workspace"]["status"] == "ready"


def test_the_current_test_file_replaces_its_section_too(ws: Path) -> None:
    """08 Q1 names the per-session file: no exception."""
    sc.update_current_test(
        str(ws), SESSION, {"test_file": {"basename": "a.ivy", "path": "/x/a.ivy"}}
    )
    sc.update_current_test(str(ws), SESSION, {"test_file": {"basename": "b.ivy"}})

    section = _read(sc.current_test_path_for(str(ws), SESSION))["groups"]["default"][
        "test_file"
    ]
    assert section == {"basename": "b.ivy"}


def test_a_callable_builds_the_section_from_its_current_value(ws: Path) -> None:
    """A writer that keeps part of a section reads it under the write's lock.

    This is how ``change-notify.py`` writes ``workspace`` back whole (08 Q1)
    without reopening the race ticket 12 closed at its site 2: the current value
    is read inside the lock, never before the call.
    """
    sc.update_section(
        str(ws), "workspace", {"root": "/r", "protocol": "bgp", "detected_at": "t0"}
    )
    seen: list[dict | None] = []

    def build(current: dict | None) -> dict:
        seen.append(current)
        return {**(current or {}), "protocol": "quic"}

    outcome = sc.update_section(str(ws), "workspace", build)

    assert outcome.written
    assert seen == [{"root": "/r", "protocol": "bgp", "detected_at": "t0"}]
    assert _read(sc.cache_path_for(str(ws), "default"))["workspace"] == {
        "root": "/r",
        "protocol": "quic",
        "detected_at": "t0",
    }
    assert outcome.previous == {"root": "/r", "protocol": "bgp", "detected_at": "t0"}


def test_a_callable_sees_none_for_an_absent_section(ws: Path) -> None:
    """A section not yet written reaches the callable as ``None``."""
    seen: list[dict | None] = []
    sc.update_section(str(ws), "workspace", lambda cur: seen.append(cur) or {"protocol": "bgp"})
    assert seen == [None]


def test_skip_if_is_decided_before_the_callable_runs(ws: Path) -> None:
    """An unchanged write never calls the callable."""
    sc.update_section(str(ws), "workspace", {"protocol": "bgp"})
    calls: list[dict | None] = []

    outcome = sc.update_section(
        str(ws),
        "workspace",
        lambda cur: calls.append(cur) or {"protocol": "bgp"},
        skip_if=lambda cur: True,
    )

    assert outcome.reason == sc.UNCHANGED
    assert calls == []


def test_change_notify_writes_the_sessions_selection_and_leaves_the_workspace_section(
    run_hook, ws: Path
) -> None:
    """The switch is filed in this session's ``selection``, never in ``workspace``.

    ``workspace`` is workspace-wide: ``root`` is what the dead-cache sweep reads
    and ``detected_at`` is SessionStart's. A peer session's selection must not
    move with this session's switch, so the selected group is not filed there.
    """
    workspace = {"root": str(ws), "detected_at": "2026-09-30T10:00:00Z"}
    sc.update_section(str(ws), "workspace", workspace)
    sc.update_session_section(
        str(ws), SESSION, "selection", {"group": "bgp", "set_by": "explicit"}
    )
    _select(ws, "quic")

    out = run_hook(CHANGE_NOTIFY, {"session_id": SESSION}, env=_hook_env(ws), cwd=ws)

    assert "active workspace: quic (was: bgp)" in out.get("systemMessage", ""), out
    assert _read(sc.session_path_for(str(ws), SESSION))["selection"] == {
        "group": "quic",
        "set_by": "explicit",
    }
    assert _read(sc.cache_path_for(str(ws), "default"))["workspace"] == workspace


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
    sc.update_section(
        str(ws), "workflow", {"name": "refine", "phase": "old"}, active_group="bgp"
    )
    _select(ws, "bgp")

    out = run_hook(SYNC, _workspace_call("bgp"), env=_hook_env(ws), cwd=ws)

    assert "workflow: <none> (was: refine) cleared" in out.get("systemMessage", ""), out
    assert "workflow" not in _read(sc.cache_path_for(str(ws), "bgp"))


def test_selecting_a_group_resyncs_its_homes_flag(run_hook, ws: Path) -> None:
    """A flag in the selected group's home replaces the stale ``workflow``."""
    _flag(ws, "bgp", "review")
    sc.update_section(
        str(ws), "workflow", {"name": "refine", "phase": "old"}, active_group="bgp"
    )
    _select(ws, "bgp")

    out = run_hook(SYNC, _workspace_call("bgp"), env=_hook_env(ws), cwd=ws)

    assert "workflow: review (was: refine)" in out.get("systemMessage", ""), out
    assert _read(sc.cache_path_for(str(ws), "bgp"))["workflow"]["name"] == "review"


def test_an_ivy_workspace_protocol_key_does_not_choose_the_home(
    run_hook, ws: Path
) -> None:
    """``protocol`` names the home on an ``ivy_workflow_state`` set only.

    ``ivy_workspace`` declares ``group``; a ``protocol`` key there is undeclared
    and dropped by the server (measured on the wire 2026-09-10), so it proves
    nothing about which flag was written.
    """
    _flag(ws, "bgp", "review")
    _flag(ws, "quic", "refine")
    _select(ws, "quic")

    run_hook(SYNC, _workspace_call("quic", protocol="bgp"), env=_hook_env(ws), cwd=ws)

    assert _read(sc.cache_path_for(str(ws), "quic"))["workflow"]["name"] == "refine"


def test_a_cache_whose_body_is_a_list_does_not_crash_sync(run_hook, ws: Path) -> None:
    """Found landing 12: ``_read_cache_workflow`` called ``.get`` on a list."""
    (ws / "protocol-testing" / "bgp").mkdir()
    _select(ws, "bgp")
    path = sc.cache_path_for(str(ws), "bgp")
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

    section = _read(sc.current_test_path_for(str(ws), SESSION))["groups"]["default"][
        "test_file"
    ]
    assert section["basename"] == "hand.ivy"
    assert section["path"] == str(target)


def test_the_shared_fallback_test_file_carries_the_path(run_hook, ws: Path) -> None:
    """No session in the payload: the shared cache takes the write (46)."""
    target = ws / "protocol-testing" / "shared.ivy"
    target.write_text("#lang ivy1.7\n")

    run_hook(ANNOTATION, _edit(str(target), None, ws), env=_hook_env(ws), cwd=ws)

    section = _read(sc.cache_path_for(str(ws), "default"))["test_file"]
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

    section = _read(sc.current_test_path_for(str(ws), SESSION))["groups"]["default"][
        "test_file"
    ]
    assert section["path"] == str(target)
