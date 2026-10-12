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
  whose ``claim.session_id`` is the payload's and which has no ``close``;
* a claim whose holder is still null is not this session's, and is counted on
  the line so that an empty answer is not read as "none held";
* a peer's claim, a closed ticket, an unclaimed one, a temporary file and an
  unreadable file are never named, the last counted;
* every exit path emits a line.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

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
    env = os.environ.copy()
    env["IVY_WORKSPACE_ROOT"] = str(tmp_path)
    env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
    env["IVY_OBSERVABILITY_DIR"] = str(tmp_path / "obs")
    proc = subprocess.run(
        [sys.executable, str(SCRIPT)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
        cwd=str(tmp_path),
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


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
    # An interrupted write's temporary: not an id-shaped name, never read.
    (tickets / "t-777777777777.yaml.tmp").write_text(
        yaml.safe_dump({"id": "t-777777777777", "claim": {"session_id": SID, "at": "x"}})
    )

    out = _run(tmp_path, _payload())

    message = out["systemMessage"]
    assert "holds 1 ticket claim" in message
    assert "1 ticket file(s) unreadable" in message
    assert "t-777777777777" not in message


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
