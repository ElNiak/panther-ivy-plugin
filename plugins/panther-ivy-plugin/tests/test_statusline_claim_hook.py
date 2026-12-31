"""``statusline/claim.py``: the session-start read of the claim, and the refresh after a ticket edit.

The rule is ``lib/ticket_claim.py``'s and its own cases are in ``test_ticket_claim.py``. The cases
here pin what this hook adds to it: the two events, the order of its cheap exits, the envelope of
each exit, and the notice that reaches the user and the model when an edit writes a claim line
without the session's id.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

from tests._statusline_files import door, session_file

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import lib.ticket_claim as tc  # noqa: E402

CLAIM = SCRIPTS / "statusline" / "claim.py"
SID = "0f3c1d2e-4b5a-4c6d-8e7f-901234567890"
PEER = "11111111-2222-3333-4444-555555555555"
MINE = f"ElNiak (session some-name [0a1b2c], full id `{SID}`)"

_NO_SESSION = "[ivy-noop] the hook input names no session — claim not refreshed"
_NO_WORKSPACE = "[ivy-noop] no panther_ivy workspace detected; claim not refreshed"
_OFF = "[ivy-noop] claim not read (the plugin option enable_ticket_claim is off)"


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "panther_ivy"
    (root / "protocol-testing").mkdir(parents=True)
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(root))
    return root


@pytest.fixture
def tracker(tmp_path: Path) -> Path:
    root = tmp_path / "checkout"
    (root / ".scratch").mkdir(parents=True)
    return root.resolve()


@pytest.fixture
def on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PANTHER_IVY_TICKET_CLAIM", "1")


def _ticket(root: Path, where: str, name: str, *, status: str = "open", claimed: str = "—") -> Path:
    issues = root / ".scratch" / where / "issues"
    issues.mkdir(parents=True, exist_ok=True)
    (root / ".scratch" / where / "map.md").write_text("# A map\n")
    path = issues / name
    path.write_text(
        f"# {name}\n\nType: task\nStatus: {status}\nClaimed: {claimed}\nBlocked by: —\n\n"
        "## Question\n\nNothing.\n"
    )
    return path


def _run_in_process(monkeypatch: pytest.MonkeyPatch, capsys, payload: dict) -> dict:
    """Run the real hook in-process and return its envelope."""
    spec = importlib.util.spec_from_file_location("statusline_claim_hook", CLAIM)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "read_stdin", lambda: payload)
    mod.main()
    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    return json.loads(lines[-1])


def _start(cwd: Path, sid: str | None = SID, source: str = "startup") -> dict:
    payload: dict = {"hook_event_name": "SessionStart", "source": source, "cwd": str(cwd)}
    if sid is not None:
        payload["session_id"] = sid
    return payload


def _edit(
    cwd: Path,
    path: Path | str,
    *,
    sid: str | None = SID,
    tool: str = "Edit",
    added: list[str] | None = None,
    new_string: str | None = None,
    content: str | None = None,
) -> dict:
    tool_input: dict = {"file_path": str(path)}
    if new_string is not None:
        tool_input["new_string"] = new_string
    if content is not None:
        tool_input["content"] = content
    payload: dict = {
        "hook_event_name": "PostToolUse",
        "tool_name": tool,
        "cwd": str(cwd),
        "tool_input": tool_input,
    }
    if sid is not None:
        payload["session_id"] = sid
    if added is not None:
        payload["tool_response"] = {
            "filePath": str(path),
            "structuredPatch": [{"oldStart": 3, "oldLines": 2, "newStart": 3, "newLines": 2, "lines": added}],
        }
    return payload


def _claim(ws: Path, sid: str = SID) -> dict | None:
    path = session_file(ws, sid)
    if not path.exists():
        return None
    return json.loads(path.read_text()).get("claim")


def _entry(where: str, ticket_id: str) -> dict:
    return {"source": "wayfinder", "where": where, "id": ticket_id}


# --- Session start ------------------------------------------------------------------------------


@pytest.mark.parametrize("source", ["startup", "resume", "clear", "compact", "fork"])
def test_a_session_start_records_the_tickets_the_session_holds(
    ws, tracker, on, monkeypatch, capsys, source
):
    """Every source: a resumed session shows the ticket it still holds."""
    _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=MINE)
    path = session_file(ws, SID)

    out = _run_in_process(monkeypatch, capsys, _start(tracker / "panther", source=source))

    assert out["systemMessage"] == f"[ivy-statusline] claim: a-map/01 (was: <none>) recorded to {path}"
    assert _claim(ws) == {"tickets": [_entry("a-map", "01")]}
    assert "additionalContext" not in json.dumps(out), out


def test_a_session_that_holds_nothing_is_an_idle_run(ws, tracker, on, monkeypatch, capsys):
    _ticket(tracker, "a-map", "01-x.md")

    out = _run_in_process(monkeypatch, capsys, _start(tracker))

    assert out["systemMessage"] == "[ivy-noop] claim unchanged (<none>)"
    assert not session_file(ws, SID).exists()


def test_with_the_option_off_a_session_start_scans_nothing(ws, tracker, monkeypatch, capsys):
    _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=MINE)
    monkeypatch.setattr(tc, "held_tickets", lambda *a, **k: pytest.fail("scanned while off"))

    out = _run_in_process(monkeypatch, capsys, _start(tracker))

    assert out["systemMessage"] == _OFF
    assert not session_file(ws, SID).exists()


@pytest.mark.parametrize("sid", [None, "unknown", ""], ids=["absent", "unknown", "empty"])
def test_a_session_start_naming_no_session_reads_and_writes_nothing(
    ws, tracker, on, monkeypatch, capsys, sid
):
    """An id the environment names is another session's, and its claim is not this run's."""
    monkeypatch.setenv("IVY_SESSION_ID", SID)
    _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=MINE)

    out = _run_in_process(monkeypatch, capsys, _start(tracker, sid))

    assert out["systemMessage"] == _NO_SESSION
    assert not session_file(ws, SID).exists()


def test_with_no_workspace_root_nothing_is_recorded(tmp_path, tracker, on, monkeypatch, capsys):
    bare = tmp_path / "no_protocols"
    bare.mkdir()
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(bare))
    monkeypatch.chdir(bare)
    _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=MINE)

    out = _run_in_process(monkeypatch, capsys, _start(tracker))

    assert out["systemMessage"] == _NO_WORKSPACE
    assert not list((tmp_path / "cache").rglob("session.json"))


def test_the_session_start_read_and_the_launch_clear_meet_in_either_order(
    ws, tracker, on, monkeypatch, capsys
):
    """SessionStart hooks run in parallel, so neither order may lose the claim."""
    _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=MINE)
    held = {"tickets": [_entry("a-map", "01")]}

    assert door(ws, SID).write({"lsp": {"status": "ready"}}).written
    _run_in_process(monkeypatch, capsys, _start(tracker, source="resume"))
    assert door(ws, SID).start_launch().written
    assert _claim(ws) == held

    assert door(ws, SID).clear("claim").written
    assert door(ws, SID).write({"lsp": {"status": "ready"}}).written
    assert door(ws, SID).start_launch().written
    _run_in_process(monkeypatch, capsys, _start(tracker, source="resume"))
    assert _claim(ws) == held


# --- After a Write or an Edit -------------------------------------------------------------------


@pytest.mark.parametrize(
    "file_path",
    ["/w/protocol-testing/bgp/bgp_stack/bgp_connection.ivy", "/w/.scratch/a-map/map.md", "/w/README.md"],
)
def test_an_edit_of_anything_but_a_ticket_costs_nothing(ws, tracker, on, monkeypatch, capsys, file_path):
    """The path's text decides before the option, the workspace or any file is read."""
    monkeypatch.setattr(tc, "claim_enabled", lambda *a, **k: pytest.fail("read the option"))
    monkeypatch.setattr(tc, "find_tracker_root", lambda *a, **k: pytest.fail("walked the tree"))

    out = _run_in_process(monkeypatch, capsys, _edit(tracker, file_path))

    assert out["systemMessage"] == "[ivy-noop] not a ticket file"


@pytest.mark.parametrize("tool_input", [None, {}, {"file_path": 7}, "text"])
def test_a_payload_naming_no_file_is_an_idle_run(ws, tracker, on, monkeypatch, capsys, tool_input):
    payload = _edit(tracker, "x")
    payload["tool_input"] = tool_input

    out = _run_in_process(monkeypatch, capsys, payload)

    assert out["systemMessage"] == "[ivy-noop] not a ticket file"


def test_a_ticket_edit_naming_no_session_reads_and_writes_nothing(
    ws, tracker, on, monkeypatch, capsys
):
    monkeypatch.setenv("IVY_SESSION_ID", SID)
    path = _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=MINE)

    out = _run_in_process(monkeypatch, capsys, _edit(tracker, path, sid=None))

    assert out["systemMessage"] == _NO_SESSION
    assert not session_file(ws, SID).exists()


def test_with_the_option_off_a_ticket_edit_scans_nothing_and_draws_no_notice(
    ws, tracker, monkeypatch, capsys
):
    path = _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed="some-name")
    monkeypatch.setattr(tc, "held_tickets", lambda *a, **k: pytest.fail("scanned while off"))

    out = _run_in_process(monkeypatch, capsys, _edit(tracker, path, added=["+Claimed: some-name"]))

    assert out["systemMessage"] == _OFF
    assert "additionalContext" not in json.dumps(out), out


def test_a_ticket_edit_with_no_workspace_root_records_nothing(
    tmp_path, tracker, on, monkeypatch, capsys
):
    bare = tmp_path / "no_protocols"
    bare.mkdir()
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(bare))
    monkeypatch.chdir(bare)
    path = _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=MINE)

    out = _run_in_process(monkeypatch, capsys, _edit(tracker, path))

    assert out["systemMessage"] == _NO_WORKSPACE


def test_a_ticket_of_another_tracker_is_not_this_sessions(ws, tracker, tmp_path, on, monkeypatch, capsys):
    _ticket(tracker, "a-map", "01-x.md")
    other = _ticket(tmp_path / "elsewhere", "b-map", "02-y.md", status="claimed", claimed=MINE)

    out = _run_in_process(monkeypatch, capsys, _edit(tracker, other, added=["+Claimed: some-name"]))

    assert out["systemMessage"] == (
        "[ivy-noop] 02-y.md is not a ticket of this session's tracker; claim not refreshed"
    )
    assert _claim(ws) is None


def test_a_ticket_edit_with_no_tracker_above_the_session_records_nothing(
    ws, tracker, tmp_path, on, monkeypatch, capsys
):
    path = _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=MINE)
    monkeypatch.setattr(tc, "find_tracker_root", lambda start: None)

    out = _run_in_process(monkeypatch, capsys, _edit(tmp_path, path))

    assert out["systemMessage"] == (
        "[ivy-noop] 01-x.md is not a ticket of this session's tracker; claim not refreshed"
    )


def test_a_claim_written_by_edit_shows_within_its_turn(ws, tracker, on, monkeypatch, capsys):
    path = _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=MINE)
    recorded_to = session_file(ws, SID)

    out = _run_in_process(monkeypatch, capsys, _edit(tracker, path, added=["-Claimed: —", f"+Claimed: {MINE}"]))

    assert out["systemMessage"] == (
        f"[ivy-statusline] claim: a-map/01 (was: <none>) recorded to {recorded_to}"
    )
    assert _claim(ws) == {"tickets": [_entry("a-map", "01")]}
    assert "additionalContext" not in json.dumps(out), out


def test_an_edit_elsewhere_in_a_held_ticket_is_an_idle_run(ws, tracker, on, monkeypatch, capsys):
    path = _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=MINE)
    _run_in_process(monkeypatch, capsys, _start(tracker))
    recorded_to = session_file(ws, SID)

    out = _run_in_process(monkeypatch, capsys, _edit(tracker, path, added=["+A comment appended below."]))

    assert out["systemMessage"] == (
        f"[ivy-noop] claim unchanged (a-map/01); nothing written to {recorded_to}"
    )


def _injections(sid: str = SID) -> list[dict]:
    path = Path(os.environ["IVY_OBSERVABILITY_DIR"]) / "sessions" / sid / "injections.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def test_an_edit_that_writes_a_claim_line_without_the_id_tells_the_user_and_the_model(
    ws, tracker, on, run_hook
):
    """A real run of the hook: the notice is an injection, and the ledger files it by session."""
    path = _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed="some-name [0a1b2c]")
    payload = _edit(tracker, path, added=["-Claimed: —", "+Claimed: some-name [0a1b2c]"])
    notice = tc.claim_line_notice(payload, path, tracker, SID)
    assert notice is not None

    out = run_hook(CLAIM, payload=payload)

    message = out["systemMessage"]
    assert message.startswith(
        f"[ivy-statusline] {notice.user}; claim unchanged (<none>) -> model "
    ), message
    assert "(seen in the edit's patch)" in message
    assert out["hookSpecificOutput"] == {
        "hookEventName": "PostToolUse",
        "additionalContext": notice.model,
    }
    assert _claim(ws) is None
    rows = [row for row in _injections() if row.get("hook") == "statusline/claim.py"]
    assert len(rows) == 1, rows
    assert rows[0]["event"] == "PostToolUse"
    assert rows[0]["first_line"].startswith("`.scratch/a-map/issues/01-x.md`: the `Claimed:` line")


def test_a_write_of_a_whole_ticket_draws_the_notice_from_its_content(ws, tracker, on, run_hook):
    path = _ticket(tracker, "a-map", "01-x.md", status="open", claimed="some-name")

    out = run_hook(CLAIM, payload=_edit(tracker, path, tool="Write", content=path.read_text()))

    assert out["systemMessage"].startswith(
        "[ivy-statusline] WARN: .scratch/a-map/issues/01-x.md: the Claimed: line this edit wrote "
        f"does not carry this session's id; add {SID} for the ticket to count as this session's "
        "(seen in the text the call wrote; the payload carried no patch); claim unchanged (<none>)"
    ), out
    assert SID in out["hookSpecificOutput"]["additionalContext"]


def test_the_notice_rides_beside_a_claim_the_same_edit_changed(ws, tracker, on, run_hook):
    """One ticket held, another one's claim line written without the id: both are said."""
    _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=MINE)
    other = _ticket(tracker, "a-map", "02-y.md", status="claimed", claimed="some-name")
    recorded_to = session_file(ws, SID)

    out = run_hook(CLAIM, payload=_edit(tracker, other, added=["+Claimed: some-name"]))

    message = out["systemMessage"]
    assert message.startswith("[ivy-statusline] WARN: .scratch/a-map/issues/02-y.md: "), message
    assert f"; claim: a-map/01 (was: <none>) recorded to {recorded_to}" in message, message
    assert _claim(ws) == {"tickets": [_entry("a-map", "01")]}


def test_a_peers_claim_line_rewritten_by_this_session_is_left_to_the_conditional_wording(
    ws, tracker, on, run_hook
):
    """The hook cannot tell a claim from a rewrite of a peer's, so the text only says "if"."""
    path = _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=f"x (`{PEER}`)")

    out = run_hook(CLAIM, payload=_edit(tracker, path, added=[f"+Claimed: x (`{PEER}`)"]))

    assert "If this session is claiming the ticket" in out["hookSpecificOutput"]["additionalContext"]


# --- Events, registration, the record -----------------------------------------------------------


def test_an_event_the_hook_is_not_registered_for_is_said(ws, tracker, on, monkeypatch, capsys):
    out = _run_in_process(monkeypatch, capsys, {"hook_event_name": "Stop", "session_id": SID})

    assert out["systemMessage"] == (
        "[ivy-noop] unrecognized hook_event_name 'Stop'; claim not refreshed"
    )


def test_the_hook_is_registered_at_session_start_and_after_a_write_or_an_edit():
    hooks = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text())["hooks"]
    found = {
        event: [
            (group.get("matcher", ""), hook["timeout"])
            for group in hooks[event]
            for hook in group["hooks"]
            if hook["command"].endswith('/hooks/scripts/statusline/claim.py"')
        ]
        for event in hooks
    }

    assert {event: entries for event, entries in found.items() if entries} == {
        "SessionStart": [("", 5)],
        "PostToolUse": [("Write|Edit", 5)],
    }


def _outcome_rows(sid: str = SID) -> list[dict]:
    path = Path(os.environ["IVY_OBSERVABILITY_DIR"]) / "sessions" / sid / "hook-outcomes.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


@pytest.mark.parametrize("event", ["SessionStart", "PostToolUse"])
def test_the_outcome_record_names_the_event_the_run_served(ws, tracker, run_hook, event):
    payload = _start(tracker) if event == "SessionStart" else _edit(tracker, "/w/README.md")

    out = run_hook(CLAIM, payload=payload)

    assert out["systemMessage"].startswith("[ivy-noop] "), out
    rows = [row for row in _outcome_rows() if row.get("hook") == "statusline/claim.py"]
    assert [row["phase"] for row in rows] == ["start", "end"], rows
    assert {row["event"] for row in rows} == {event}, rows


def test_a_real_run_with_the_option_on_records_the_claim(ws, tracker, run_hook):
    """The option reaches the hook process under the name Claude Code exports it by."""
    _ticket(tracker, "a-map", "01-x.md", status="claimed", claimed=MINE)

    out = run_hook(
        CLAIM,
        payload=_start(tracker),
        env={"CLAUDE_PLUGIN_OPTION_ENABLE_TICKET_CLAIM": "true"},
    )

    assert out["systemMessage"].startswith("[ivy-statusline] claim: a-map/01 (was: <none>) recorded to ")
    assert _claim(ws) == {"tickets": [_entry("a-map", "01")]}
