"""``record/clear-held-claims.py``: the clear names the claims the session still holds.

A session that leaves work unfinished releases its claim with a note, and one
that finishes it closes the ticket. The workflow's terminal step is the clear,
so the hook on the clear lists every ticket this session still holds, with the
calls that release or close it, and the model can settle each before its turn
ends. The clear itself is never refused for it. What is pinned here:

* every ``ivy_workflow_state(action="clear")`` call is answered, whatever the
  engine said, and no other action is;
* a held claim is a ticket file under any home's ``.panther-ivy/tickets/``
  (each protocol home and the plugin home, with a workflow flag or without)
  whose ``claim.session_id`` is the payload's and whose ``close`` is no mapping;
* a claim whose holder is still null is not this session's, and is counted on
  the line so that an empty answer is not read as "none held";
* a peer's claim, a closed ticket, an unclaimed one, a temporary file and an
  unreadable file are never named, the last counted;
* a home whose tickets folder cannot be listed is named on the line, with its remedy;
* every exit path emits a line.
"""

from __future__ import annotations

import codecs
import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

from tests._hook_run import plugin_python, run_hook_script

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "hooks" / "scripts" / "record" / "clear-held-claims.py"
TOOL = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state"
SID = "4d1e7a90-2c5b-4f3e-9a18-6b0c2e7d5f41"
PEER = "8b3f0c21-7d4e-4a96-b1c5-3e9f6a2d8c07"


def _home(tmp_path: Path, name: str | None) -> Path:
    """A home's ``tickets/`` directory; ``None`` is the plugin home (the root)."""
    root = tmp_path / "protocol-testing"
    home = root if name is None else root / name
    tickets = home / ".panther-ivy" / "tickets"
    tickets.mkdir(parents=True, exist_ok=True)
    return tickets


def _ticket(
    tickets: Path,
    tid: str,
    *,
    holder: str | None | bool = SID,
    closed: bool = False,
    kind: str = "work",
    text: str = "Land the thing\n\nWith a second paragraph.",
) -> Path:
    """Write one ticket file in the engine's shape; ``holder=False`` leaves it unclaimed."""
    ticket: dict = {
        "id": tid,
        "kind": kind,
        "text": text,
        "opened_at": "2026-10-11T15:00:00+00:00",
        "opened_by": SID,
        "blockers": [],
        "notes": [],
        "history": [],
    }
    if holder is not False:
        ticket["claim"] = {"session_id": holder, "at": "2026-10-11T15:05:00+00:00"}
    if closed:
        ticket["close"] = {
            "by": "holder",
            "at": "2026-10-11T15:30:00+00:00",
            "word": "done",
            "citations": [],
        }
    path = tickets / f"{tid}.yaml"
    path.write_text(yaml.safe_dump(ticket, default_flow_style=False))
    return path


def _payload(
    *,
    action: str = "clear",
    session_id: str | None = SID,
    response: dict | None = None,
) -> dict:
    if response is None:
        response = {"success": True, "journal_event_ids": []}
    payload: dict = {
        "hook_event_name": "PostToolUse",
        "tool_name": TOOL,
        "tool_input": {"action": action, "protocol": "bgp", "outcome": "completed"},
        "tool_response": json.dumps(response),
    }
    if session_id is not None:
        payload["session_id"] = session_id
    return payload


def _run(tmp_path: Path, payload: dict) -> dict:
    env = {
        "IVY_WORKSPACE_ROOT": str(tmp_path),
        "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT),
        "IVY_OBSERVABILITY_DIR": str(tmp_path / "obs"),
    }
    return run_hook_script(SCRIPT, payload, env=env, cwd=tmp_path, timeout=30)


def _context(out: dict) -> str:
    return (out.get("hookSpecificOutput") or {}).get("additionalContext") or ""


# --- naming the held claims ---------------------------------------------------


def test_a_clear_names_the_ticket_this_session_holds_and_how_to_settle_it(tmp_path):
    _ticket(_home(tmp_path, "bgp"), "t-0123456789ab")

    out = _run(tmp_path, _payload())

    message = out["systemMessage"]
    assert message.startswith("[ivy-claims] this session still holds 1 ticket claim"), message
    assert "tk:bgp/t-0123456789ab" in message
    context = _context(out)
    assert "tk:bgp/t-0123456789ab" in context
    # The kind, the claim's time and the text's first line identify the ticket.
    assert "work" in context
    assert "2026-10-11T15:05:00+00:00" in context
    assert "Land the thing" in context
    assert "second paragraph" not in context
    # The two calls that settle it, in the engine's own spelling.
    assert 'act="release"' in context
    assert 'act="close"' in context
    assert '"ticket_id": "t-0123456789ab"' in context
    assert 'protocol="bgp"' in context
    assert '"note"' in context
    assert '"word"' in context


def test_every_example_call_is_balanced(tmp_path):
    """A model copies these calls; a stray bracket would make its call malformed."""
    _ticket(_home(tmp_path, "bgp"), "t-0123456789ab")

    context = _context(_run(tmp_path, _payload()))

    calls = [line.strip() for line in context.splitlines() if "ivy_workflow_state(" in line]
    assert len(calls) == 2, context
    for call in calls:
        assert call.endswith("})"), call
        for open_, close in ("()", "{}", "[]"):
            assert call.count(open_) == call.count(close), call


def test_claims_in_every_home_are_named_flag_or_no_flag(tmp_path):
    """No home here has an active-workflow flag; the plugin home is the root."""
    _ticket(_home(tmp_path, "bgp"), "t-aaaaaaaaaaaa")
    _ticket(_home(tmp_path, "quic"), "t-bbbbbbbbbbbb")
    _ticket(_home(tmp_path, None), "t-cccccccccccc")

    out = _run(tmp_path, _payload())

    message = out["systemMessage"]
    assert "holds 3 ticket claim" in message
    for token in ("tk:bgp/t-aaaaaaaaaaaa", "tk:quic/t-bbbbbbbbbbbb", "tk:plugin/t-cccccccccccc"):
        assert token in message
        assert token in _context(out)
    assert 'protocol="plugin"' in _context(out)


def test_a_question_ticket_is_told_that_a_done_close_must_cite(tmp_path):
    _ticket(_home(tmp_path, "bgp"), "t-0123456789ab", kind="question")

    context = _context(_run(tmp_path, _payload()))

    assert "question" in context
    assert '"cites"' in context


def test_a_refused_clear_still_names_the_claims(tmp_path):
    _ticket(_home(tmp_path, "bgp"), "t-0123456789ab")

    out = _run(
        tmp_path,
        _payload(response={"success": False, "message": "This write requires 'protocol'"}),
    )

    assert "tk:bgp/t-0123456789ab" in out["systemMessage"]


# --- what is not this session's held claim ------------------------------------


def test_a_peer_claim_a_closed_ticket_and_an_unclaimed_one_are_not_named(tmp_path):
    tickets = _home(tmp_path, "bgp")
    _ticket(tickets, "t-111111111111", holder=PEER)
    _ticket(tickets, "t-222222222222", closed=True)
    _ticket(tickets, "t-333333333333", holder=False)

    out = _run(tmp_path, _payload())

    message = out["systemMessage"]
    assert message.startswith("[ivy-noop]"), message
    assert "holds no ticket claim" in message
    for tid in ("t-111111111111", "t-222222222222", "t-333333333333"):
        assert tid not in message
        assert tid not in _context(out)


@pytest.mark.parametrize("close", [None, "settled by hand"])
def test_a_claimed_ticket_whose_close_is_no_mapping_is_still_held(tmp_path, close):
    path = _ticket(_home(tmp_path, "bgp"), "t-0123456789ab")
    path.write_text(yaml.safe_dump({**yaml.safe_load(path.read_text()), "close": close}))

    message = _run(tmp_path, _payload())["systemMessage"]

    assert "still holds 1 ticket claim(s): tk:bgp/t-0123456789ab" in message, message


def test_a_claim_with_no_recorded_holder_is_counted_not_named(tmp_path):
    tickets = _home(tmp_path, "bgp")
    _ticket(tickets, "t-444444444444", holder=None)
    _ticket(tickets, "t-555555555555", holder=None)

    out = _run(tmp_path, _payload())

    message = out["systemMessage"]
    assert message.startswith("[ivy-noop]"), message
    assert "2 claim(s) with no recorded holder" in message
    assert "t-444444444444" not in message
    assert _context(out) == ""


def test_the_null_holder_count_rides_beside_named_claims(tmp_path):
    tickets = _home(tmp_path, "bgp")
    _ticket(tickets, "t-0123456789ab")
    _ticket(tickets, "t-444444444444", holder=None)

    message = _run(tmp_path, _payload())["systemMessage"]

    assert "holds 1 ticket claim" in message
    assert "1 claim(s) with no recorded holder" in message


def test_an_unreadable_ticket_is_counted_and_a_temporary_file_is_skipped(tmp_path):
    tickets = _home(tmp_path, "bgp")
    _ticket(tickets, "t-0123456789ab")
    (tickets / "t-666666666666.yaml").write_text("claim: [unclosed\n")
    (tickets / "t-888888888888.yaml").write_bytes(b"text: caf\xe9\n")
    # An interrupted write's temporary: not an id-shaped name, never read.
    (tickets / "t-777777777777.yaml.tmp").write_text(
        yaml.safe_dump({"id": "t-777777777777", "claim": {"session_id": SID, "at": "x"}})
    )

    out = _run(tmp_path, _payload())

    message = out["systemMessage"]
    assert "holds 1 ticket claim" in message
    assert "2 ticket file(s) unreadable" in message
    assert "t-777777777777" not in message


@pytest.mark.parametrize(
    "error",
    [
        "NotADirectoryError",
        "FileNotFoundError",
        pytest.param(
            "PermissionError",
            marks=pytest.mark.skipif(os.geteuid() == 0, reason="root lists a mode-000 folder"),
        ),
    ],
)
def test_a_tickets_folder_that_cannot_be_listed_qualifies_the_answer(tmp_path, error):
    held = _ticket(_home(tmp_path, "quic"), "t-0123456789ab")
    folder = _home(tmp_path, "bgp")
    folder.rmdir()
    if error == "PermissionError":
        folder.mkdir(mode=0)
    elif error == "FileNotFoundError":
        folder.symlink_to(tmp_path / "gone")
    else:
        folder.write_text("a file, where the folder should be")

    try:
        beside_a_claim = _run(tmp_path, _payload())["systemMessage"]
        held.unlink()
        alone = _run(tmp_path, _payload())["systemMessage"]
    finally:
        if error == "PermissionError":
            folder.chmod(0o755)

    clause = f"; tickets folder of bgp not listed ({error}: "
    remedy = {
        "NotADirectoryError": "Move or remove the file in its place",
        "FileNotFoundError": "Repair or remove the link",
        "PermissionError": f"{folder} cannot be read or entered. Change its permissions",
    }[error]
    assert beside_a_claim.startswith("[ivy-claims] this session still holds 1 ticket claim(s): ")
    assert "tk:quic/t-0123456789ab" in beside_a_claim and clause in beside_a_claim
    assert alone.startswith(f"[ivy-noop] this session holds no ticket claim{clause}")
    assert alone.endswith(f"), no claim there was judged. {remedy}")


def test_each_folder_that_cannot_be_listed_is_named_beside_the_unreadable_count(tmp_path):
    _ticket(_home(tmp_path, "quic"), "t-0123456789ab").write_text("{ not: [yaml")
    for name in ("bgp", "minip"):
        folder = _home(tmp_path, name)
        folder.rmdir()
        folder.write_text("a file, where the folder should be")

    message = _run(tmp_path, _payload())["systemMessage"]

    said = " was judged. Move or remove the file in its place; "
    assert "; tickets folder of bgp not listed (" in message
    assert "; tickets folder of minip not listed (" in message
    assert message.count(said) == 1 and message.endswith(said.removesuffix("; "))
    assert "; 1 ticket file(s) unreadable" in message


def test_a_hand_edited_ticket_is_read_under_an_ascii_locale(tmp_path, monkeypatch):
    ticket = _ticket(_home(tmp_path, "bgp"), "t-0123456789ab", text="Land the caf\u00e9")
    ticket.write_text(
        yaml.safe_dump(yaml.safe_load(ticket.read_text()), allow_unicode=True), encoding="utf-8"
    )
    for name, value in {"LC_ALL": "C", "PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0"}.items():
        monkeypatch.setenv(name, value)
    probe = [plugin_python(), "-c", "import locale; print(locale.getpreferredencoding(False))"]
    default = subprocess.run(
        probe, capture_output=True, text=True, check=True, timeout=30, env=dict(os.environ)
    ).stdout.strip()
    assert codecs.lookup(default).name == "ascii", "a read by the locale would not fail"

    out = _run(tmp_path, _payload())

    assert "unreadable" not in out["systemMessage"]
    assert "Land the caf\u00e9" in _context(out)


def test_a_home_with_no_tickets_folder_is_not_mentioned(tmp_path):
    _home(tmp_path, "bgp").rmdir()

    message = _run(tmp_path, _payload())["systemMessage"]

    assert message == "[ivy-noop] this session holds no ticket claim"


# --- the quiet exits ----------------------------------------------------------


def test_another_action_is_a_noop_and_reads_nothing(tmp_path):
    _ticket(_home(tmp_path, "bgp"), "t-0123456789ab")

    out = _run(tmp_path, _payload(action="set"))

    message = out["systemMessage"]
    assert message.startswith("[ivy-noop]"), message
    assert "action='set'" in message
    assert "t-0123456789ab" not in message
    assert _context(out) == ""


def test_a_payload_naming_no_session_names_nothing(tmp_path):
    _ticket(_home(tmp_path, "bgp"), "t-0123456789ab")

    out = _run(tmp_path, _payload(session_id=None))

    # The library leads a sessionless run's line with its own outcome-record WARN.
    message = out["systemMessage"]
    assert "[ivy-noop] the hook input names no session" in message, message
    assert "t-0123456789ab" not in message


def test_no_protocol_testing_root_is_said(tmp_path):
    out = _run(tmp_path, _payload())

    message = out["systemMessage"]
    assert message.startswith("[ivy-noop]"), message
    assert "protocol-testing" in message
