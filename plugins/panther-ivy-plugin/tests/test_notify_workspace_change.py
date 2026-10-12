"""Tests for the mid-session workspace-change notifier.

The hook fires PostToolUse on the ``mcp__.*ivy_workspace`` matcher. It reads
this session's selection (its own file in its Session folder, else the starting
workspace), records it as the ``selection`` Session section of the session's
statusline file, and emits a T3 state-change banner when the group differs from
the one that write replaced. The scenarios:

  * set with a change → banner cites new and was-prev.
  * clear (a cleared selection file) → banner shows ``(none)`` for new.
  * set with same target / get / list → emit_noop, nothing written.
  * nothing recorded and nothing selected → emit_noop (cold call).
  * an unreadable selection file counts as never chose → the starting workspace.
  * a peer session's switch changes nothing here.
  * a payload naming no session records nothing and says so.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from tests._selection import selection_path, write_selection

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "hooks" / "scripts" / "workspace/change-notify.py"

# The runtime always sends one; a payload without it draws the outcome record's
# "not written" WARN ahead of the line these cases pin (hook-review ticket 44).
SID = "change-notify-test"
SESSION = {"session_id": SID}
PEER = "change-notify-peer"
HOOK_SCRIPTS_DIR = PLUGIN_ROOT / "hooks" / "scripts"


def _build_panther_ivy(panther_ivy: Path) -> None:
    """A panther_ivy root with its protocol-testing marker, defining bgp and quic."""
    (panther_ivy / "protocol-testing").mkdir(parents=True, exist_ok=True)
    (panther_ivy / ".ivyworkspace").write_text(
        json.dumps({"workspace_groups": {"bgp": ["bgp"], "quic": ["quic"]}})
    )


def _choose(panther_ivy: Path, group: str | None, session_id: str = SID) -> None:
    """The session's MCP server answering a ``set`` (or, with None, a ``clear``)."""
    _build_panther_ivy(panther_ivy)
    write_selection(panther_ivy, session_id, group)


def _sc():
    """The statusline cache library; it reads its environment at each call."""
    if str(HOOK_SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(HOOK_SCRIPTS_DIR))
    import lib.statusline_cache as statusline_cache

    return statusline_cache


def _seed_section(panther_ivy: Path, prev_group: str) -> None:
    """Record ``prev_group`` as this session's ``selection``, as the last write left it."""
    _sc().update_session_section(
        str(panther_ivy), SID, "selection", {"group": prev_group, "set_by": "explicit"}
    )


def _session_file(panther_ivy: Path) -> Path:
    return _sc().session_path_for(str(panther_ivy), SID)


def _hook_env(panther_ivy: Path) -> dict:
    return {
        "IVY_WORKSPACE_ROOT": str(panther_ivy),
        "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT),
    }


def test_emits_t3_banner_on_set_with_change(run_hook, tmp_path: Path):
    """ivy_workspace(set, group=quic) when prev was bgp → T3 banner."""
    panther_ivy = tmp_path / "panther_ivy"
    _choose(panther_ivy, "quic")
    _seed_section(panther_ivy, "bgp")

    out = run_hook(SCRIPT, SESSION, env=_hook_env(panther_ivy), cwd=tmp_path)
    msg = out.get("systemMessage", "")
    assert "[ivy-workspace] active workspace: quic (was: bgp)" in msg, msg


def test_emits_t3_banner_on_clear(run_hook, tmp_path: Path):
    """ivy_workspace(clear): a cleared selection file → banner shows (none)."""
    panther_ivy = tmp_path / "panther_ivy"
    _choose(panther_ivy, None)
    _seed_section(panther_ivy, "bgp")

    out = run_hook(SCRIPT, SESSION, env=_hook_env(panther_ivy), cwd=tmp_path)
    msg = out.get("systemMessage", "")
    assert "[ivy-workspace] active workspace: (none) (was: bgp)" in msg, msg
    assert json.loads(_session_file(panther_ivy).read_text())["selection"] == {
        "group": "",
        "set_by": "cleared",
    }


def test_noop_when_unchanged(run_hook, tmp_path: Path):
    """ivy_workspace(set, group=bgp) when prev was bgp → emit_noop."""
    panther_ivy = tmp_path / "panther_ivy"
    _choose(panther_ivy, "bgp")
    _seed_section(panther_ivy, "bgp")

    out = run_hook(SCRIPT, SESSION, env=_hook_env(panther_ivy), cwd=tmp_path)
    msg = out.get("systemMessage", "")
    assert msg.startswith("[ivy-noop]"), msg


def test_handles_a_cold_call_with_nothing_selected(run_hook, tmp_path: Path):
    """No selection file, no starting workspace, nothing recorded → noop."""
    panther_ivy = tmp_path / "panther_ivy"
    _build_panther_ivy(panther_ivy)

    out = run_hook(SCRIPT, SESSION, env=_hook_env(panther_ivy), cwd=tmp_path)
    msg = out.get("systemMessage", "")
    assert msg.startswith("[ivy-noop]"), msg
    assert not _session_file(panther_ivy).exists()


def test_an_unreadable_selection_file_counts_as_never_chose(run_hook, tmp_path: Path):
    """A selection file that is not JSON: the session takes the starting workspace."""
    panther_ivy = tmp_path / "panther_ivy"
    _build_panther_ivy(panther_ivy)
    path = selection_path(panther_ivy, SID)
    path.parent.mkdir(parents=True)
    path.write_text("{not valid json}")

    out = run_hook(
        SCRIPT,
        SESSION,
        env={**_hook_env(panther_ivy), "IVY_STARTING_WORKSPACE": "bgp"},
        cwd=tmp_path,
    )
    msg = out.get("systemMessage", "")
    assert "[ivy-workspace] active workspace: bgp (was: (none))" in msg, msg
    assert json.loads(_session_file(panther_ivy).read_text())["selection"] == {
        "group": "bgp",
        "set_by": "starting_workspace",
    }


def test_choosing_the_starting_group_is_recorded_as_the_sessions_own(
    run_hook, tmp_path: Path
):
    """The group is the same, but the session now chose it: the section says so."""
    panther_ivy = tmp_path / "panther_ivy"
    _choose(panther_ivy, "bgp")
    _sc().update_session_section(
        str(panther_ivy), SID, "selection", {"group": "bgp", "set_by": "starting_workspace"}
    )

    out = run_hook(SCRIPT, SESSION, env=_hook_env(panther_ivy), cwd=tmp_path)
    msg = out.get("systemMessage", "")
    assert "[ivy-workspace] active workspace: bgp (was: bgp)" in msg, msg
    assert json.loads(_session_file(panther_ivy).read_text())["selection"] == {
        "group": "bgp",
        "set_by": "explicit",
    }


def test_a_peers_switch_changes_nothing_here(run_hook, tmp_path: Path):
    """A peer session chose quic; this session's own file and section say bgp."""
    panther_ivy = tmp_path / "panther_ivy"
    _choose(panther_ivy, "bgp")
    _choose(panther_ivy, "quic", session_id=PEER)
    _seed_section(panther_ivy, "bgp")

    out = run_hook(SCRIPT, SESSION, env=_hook_env(panther_ivy), cwd=tmp_path)
    msg = out.get("systemMessage", "")
    assert msg.startswith("[ivy-noop]"), msg


def test_a_payload_naming_no_session_records_nothing(run_hook, tmp_path: Path):
    """No session in the payload: no statusline file to write, and the line says so."""
    panther_ivy = tmp_path / "panther_ivy"
    _build_panther_ivy(panther_ivy)

    out = run_hook(
        SCRIPT,
        {},
        env={**_hook_env(panther_ivy), "IVY_STARTING_WORKSPACE": "bgp"},
        cwd=tmp_path,
    )
    msg = out.get("systemMessage", "")
    assert "[ivy-workspace] active workspace: bgp; selection not recorded" in msg, msg


# ---------------------------------------------------------------------------
# Statusline Repair ticket 12, site 2: the decision is taken inside the lock.
#
# The hook read the cached section WITHOUT the cache lock, decided "unchanged"
# from it, and only then wrote. A peer's write between the two made the
# decision stale: an unchanged verdict left the cache holding the old group,
# and the ``(was: …)`` banner named a value the write never replaced. The
# comparison now runs inside the write's lock (``skip_if``): an unchanged
# selection writes nothing, and the banner's ``(was: …)`` is
# ``outcome.previous`` -- the section as read under the lock.
# ---------------------------------------------------------------------------


def test_the_second_write_reports_the_first_as_was(run_hook, tmp_path: Path):
    """Two writes: the second's ``(was: …)`` is what the first wrote."""
    panther_ivy = tmp_path / "panther_ivy"
    env = _hook_env(panther_ivy)
    _choose(panther_ivy, "bgp")
    first = run_hook(SCRIPT, SESSION, env=env, cwd=tmp_path).get("systemMessage", "")

    _choose(panther_ivy, "quic")
    second = run_hook(SCRIPT, SESSION, env=env, cwd=tmp_path).get("systemMessage", "")

    assert first == "[ivy-workspace] active workspace: bgp (was: (none))", first
    assert second == "[ivy-workspace] active workspace: quic (was: bgp)", second


def test_a_stale_unlocked_read_does_not_decide(tmp_path: Path, monkeypatch, capsys):
    """The race, in process: the section under the lock holds ``bgp`` and the
    session's file says ``quic``; the write decides from what the lock holds.
    """
    import importlib.util

    panther_ivy = tmp_path / "panther_ivy"
    _choose(panther_ivy, "quic")
    _seed_section(panther_ivy, "bgp")
    for key, value in _hook_env(panther_ivy).items():
        monkeypatch.setenv(key, value)
    monkeypatch.chdir(tmp_path)

    spec = importlib.util.spec_from_file_location("t12_change_notify", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "read_stdin", lambda: dict(SESSION))

    mod.main()

    msg = json.loads(capsys.readouterr().out.strip())["systemMessage"]
    assert msg.endswith("[ivy-workspace] active workspace: quic (was: bgp)"), msg
    section = json.loads(_session_file(panther_ivy).read_text())["selection"]
    assert section["group"] == "quic"


def test_a_failed_write_is_not_claimed(run_hook, tmp_path: Path):
    panther_ivy = tmp_path / "panther_ivy"
    _choose(panther_ivy, "quic")
    _seed_section(panther_ivy, "bgp")
    folder = _session_file(panther_ivy).parent
    os.chmod(folder, 0o500)
    try:
        out = run_hook(SCRIPT, SESSION, env=_hook_env(panther_ivy), cwd=tmp_path)
    finally:
        os.chmod(folder, 0o700)

    # The outcome record lives in the same folder and fails too; its WARN rides
    # ahead of the hook's own line.
    msg = out.get("systemMessage", "")
    assert msg.endswith(
        "[ivy-workspace] active workspace: quic; selection not recorded "
        "(write failed: PermissionError)"
    ), msg


def test_a_rebuild_is_named(run_hook, tmp_path: Path):
    panther_ivy = tmp_path / "panther_ivy"
    _choose(panther_ivy, "quic")
    session_file = _session_file(panther_ivy)
    session_file.write_text("not json")

    out = run_hook(SCRIPT, SESSION, env=_hook_env(panther_ivy), cwd=tmp_path)

    msg = out.get("systemMessage", "")
    assert msg.startswith("[ivy-workspace] active workspace: quic (was: (none)); "), msg
    assert str(session_file) in msg, msg


def test_an_unchanged_selection_writes_nothing(run_hook, tmp_path: Path):
    """The comparison runs inside the write's lock (``skip_if``): an unchanged
    selection writes nothing, so its ``[ivy-noop]`` is true. Hook-review ticket
    31 removed "a write calling itself a no-op"; always writing would bring it
    back.
    """
    panther_ivy = tmp_path / "panther_ivy"
    _choose(panther_ivy, "bgp")
    env = _hook_env(panther_ivy)
    run_hook(SCRIPT, SESSION, env=env, cwd=tmp_path)
    session_file = _session_file(panther_ivy)
    before = session_file.read_bytes()
    mtime = session_file.stat().st_mtime_ns

    out = run_hook(SCRIPT, SESSION, env=env, cwd=tmp_path)

    msg = out.get("systemMessage", "")
    assert "[ivy-noop]" in msg and "workspace unchanged" in msg, msg
    assert session_file.read_bytes() == before
    assert session_file.stat().st_mtime_ns == mtime


def test_an_unchanged_selection_leaves_an_unreadable_file_alone(run_hook, tmp_path: Path):
    """Nothing selected and no readable session file: nothing changed, so
    nothing is written and the corrupt file stays as it is -- the renderer keeps
    its cache-error token for that file rather than a rebuild the user never
    asked for.
    """
    panther_ivy = tmp_path / "panther_ivy"
    _build_panther_ivy(panther_ivy)
    session_file = _session_file(panther_ivy)
    session_file.parent.mkdir(parents=True)
    body = "not json"
    session_file.write_text(body)

    out = run_hook(SCRIPT, SESSION, env=_hook_env(panther_ivy), cwd=tmp_path)

    msg = out.get("systemMessage", "")
    assert "[ivy-noop]" in msg and "workspace unchanged" in msg, msg
    assert session_file.read_text() == body
