"""The caller check on the record action: ``hooks/scripts/record/caller-check.py``.

The engine cannot name the session that calls it, so refusing an act on a ticket
another session has claimed is a PreToolUse hook's job. The hook reads the
payload's session id and the ticket file the act names, and denies a release, a
close, a note or an amendment when another session holds the claim. Everything
else passes: an act made for the user (it cites the user's answer), a ticket no
one has claimed, a claim whose holder is not yet stamped, the holder's own act,
and any input the hook cannot read, which the engine then judges itself.

Every case runs the hook as a subprocess with ``IVY_WORKSPACE_ROOT`` pinned at a
``tmp_path`` holding its own ``protocol-testing/`` tree, so no case can resolve
the repository's live homes.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import yaml

from tests._hook_run import run_hook_script

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
HOOK = PLUGIN_ROOT / "hooks" / "scripts" / "record" / "caller-check.py"
TOOL = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state"

ME = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"
TICKET = "t-0123456789ab"


def _home(tmp_path: Path, protocol: str = "bgp") -> Path:
    root = tmp_path / "protocol-testing"
    root.mkdir(parents=True, exist_ok=True)
    home = root if protocol == "plugin" else root / protocol
    home.mkdir(parents=True, exist_ok=True)
    return home


def _seed_ticket(
    tmp_path: Path,
    claim: dict | None,
    *,
    protocol: str = "bgp",
    ticket_id: str = TICKET,
) -> Path:
    tickets = _home(tmp_path, protocol) / ".panther-ivy" / "tickets"
    tickets.mkdir(parents=True, exist_ok=True)
    ticket = {
        "id": ticket_id,
        "kind": "work",
        "text": "a ticket",
        "opened_at": "2026-01-01T00:00:00+00:00",
        "opened_by": "session",
        "blockers": [],
        "notes": [],
        "history": [],
    }
    if claim is not None:
        ticket["claim"] = claim
    path = tickets / f"{ticket_id}.yaml"
    path.write_text(yaml.safe_dump(ticket), encoding="utf-8")
    return path


def _payload(
    act: str,
    state: dict | str | None = None,
    *,
    protocol: str | None = "bgp",
    session_id: str | None = ME,
    action: str = "record",
    tool: str = TOOL,
) -> dict:
    tool_input: dict = {"action": action, "act": act}
    if protocol is not None:
        tool_input["protocol"] = protocol
    tool_input["state"] = {"ticket_id": TICKET} if state is None else state
    payload: dict = {
        "hook_event_name": "PreToolUse",
        "tool_name": tool,
        "tool_input": tool_input,
    }
    if session_id is not None:
        payload["session_id"] = session_id
    return payload


def _run(payload: dict, tmp_path: Path) -> dict:
    (tmp_path / "protocol-testing").mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["IVY_WORKSPACE_ROOT"] = str(tmp_path)
    env["TMPDIR"] = str(tmp_path)
    proc = run_hook_script(HOOK, payload, env=env, inherit=False, timeout=30, raw=True)
    assert proc.returncode == 0, proc.stderr
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    assert len(lines) == 1, proc.stdout
    return json.loads(lines[0])


def _denied(envelope: dict) -> bool:
    specific = envelope.get("hookSpecificOutput") or {}
    return specific.get("permissionDecision") == "deny"


def _reason(envelope: dict) -> str:
    return (envelope.get("hookSpecificOutput") or {}).get(
        "permissionDecisionReason", ""
    )


_HELD_BY_OTHER = {"session_id": OTHER, "at": "2026-01-01T00:00:00+00:00"}


# ---------------------------------------------------------------------------
# Denied: another session holds the claim
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("act", ["release", "close", "note", "amend_ticket"])
def test_an_act_on_a_ticket_another_session_holds_is_denied(act, tmp_path):
    _seed_ticket(tmp_path, _HELD_BY_OTHER)
    envelope = _run(_payload(act), tmp_path)
    assert _denied(envelope)


def test_the_denial_names_the_ticket_the_holder_and_the_users_release(tmp_path):
    _seed_ticket(tmp_path, _HELD_BY_OTHER)
    reason = _reason(_run(_payload("close"), tmp_path))
    assert TICKET in reason
    assert OTHER in reason
    assert "user" in reason


def test_a_state_given_as_a_json_string_is_read_like_a_dict(tmp_path):
    _seed_ticket(tmp_path, _HELD_BY_OTHER)
    state = json.dumps({"ticket_id": TICKET, "note": "left off here"})
    assert _denied(_run(_payload("release", state), tmp_path))


def test_a_ticket_in_the_plugin_home_is_read_from_the_root(tmp_path):
    _seed_ticket(tmp_path, _HELD_BY_OTHER, protocol="plugin")
    assert _denied(_run(_payload("note", protocol="plugin"), tmp_path))


# ---------------------------------------------------------------------------
# Passed: the act is not one the check covers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("act", ["claim", "defer", "open_ticket", "open_effort"])
def test_an_act_the_check_does_not_cover_passes(act, tmp_path):
    _seed_ticket(tmp_path, _HELD_BY_OTHER)
    assert not _denied(_run(_payload(act), tmp_path))


def test_another_action_of_the_tool_passes(tmp_path):
    _seed_ticket(tmp_path, _HELD_BY_OTHER)
    assert not _denied(_run(_payload("close", action="append_journal"), tmp_path))


def test_another_tool_passes(tmp_path):
    _seed_ticket(tmp_path, _HELD_BY_OTHER)
    payload = _payload(
        "close", tool="mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_verify"
    )
    assert not _denied(_run(payload, tmp_path))


# ---------------------------------------------------------------------------
# Passed: who acts, and who holds
# ---------------------------------------------------------------------------


def test_the_holders_own_act_passes(tmp_path):
    _seed_ticket(tmp_path, {"session_id": ME, "at": "2026-01-01T00:00:00+00:00"})
    assert not _denied(_run(_payload("close"), tmp_path))


def test_an_act_made_for_the_user_passes(tmp_path):
    _seed_ticket(tmp_path, _HELD_BY_OTHER)
    state = {"ticket_id": TICKET, "by": "user", "record_id": "q-1", "note": "n"}
    assert not _denied(_run(_payload("release", state), tmp_path))


def test_an_unclaimed_ticket_passes(tmp_path):
    _seed_ticket(tmp_path, None)
    assert not _denied(_run(_payload("amend_ticket"), tmp_path))


def test_a_claim_whose_holder_is_not_yet_stamped_passes(tmp_path):
    _seed_ticket(tmp_path, {"session_id": None, "at": "2026-01-01T00:00:00+00:00"})
    assert not _denied(_run(_payload("release"), tmp_path))


def test_a_payload_that_names_no_session_passes(tmp_path):
    _seed_ticket(tmp_path, _HELD_BY_OTHER)
    assert not _denied(_run(_payload("close", session_id=None), tmp_path))


# ---------------------------------------------------------------------------
# Passed: input the hook cannot read (the engine judges it)
# ---------------------------------------------------------------------------


def test_a_missing_ticket_file_passes(tmp_path):
    _home(tmp_path)
    assert not _denied(_run(_payload("close"), tmp_path))


@pytest.mark.parametrize(
    "content",
    [
        b"{ not: [yaml",
        b"text: caf\xe9",
        b"claim: {at: 2026-99-99}",
        b"claim: !!bool x",
    ],
    ids=["yaml", "utf-8", "date", "tag"],
)
def test_an_unreadable_ticket_file_passes_and_is_named(content, tmp_path):
    _seed_ticket(tmp_path, _HELD_BY_OTHER).write_bytes(content)
    result = _run(_payload("close"), tmp_path)
    assert not _denied(result)
    assert f"ticket {TICKET} is unreadable" in result["systemMessage"]


@pytest.mark.parametrize("ticket_id", ["t-not-a-record", "../tickets/" + TICKET])
def test_a_malformed_ticket_id_passes_even_when_a_file_answers_to_it(
    ticket_id, tmp_path
):
    # A claimed file sits at the name the malformed id would open, so only the
    # id's form keeps the hook from reading it; the engine refuses such an id.
    _seed_ticket(tmp_path, _HELD_BY_OTHER)
    _seed_ticket(tmp_path, _HELD_BY_OTHER, ticket_id="t-not-a-record")
    state = {"ticket_id": ticket_id}
    assert not _denied(_run(_payload("close", state), tmp_path))


def test_an_unparseable_state_passes(tmp_path):
    _seed_ticket(tmp_path, _HELD_BY_OTHER)
    assert not _denied(_run(_payload("close", "{not json"), tmp_path))


def test_a_call_naming_no_protocol_passes(tmp_path):
    _seed_ticket(tmp_path, _HELD_BY_OTHER)
    assert not _denied(_run(_payload("close", protocol=None), tmp_path))


def test_a_protocol_naming_no_home_passes(tmp_path):
    _seed_ticket(tmp_path, _HELD_BY_OTHER)
    assert not _denied(_run(_payload("close", protocol="quic"), tmp_path))


@pytest.mark.parametrize("linked", ["state", "folder", "ticket"])
def test_a_ticket_behind_a_link_that_leads_nowhere_is_unreadable_not_missing(linked, tmp_path):
    path = _seed_ticket(tmp_path, _HELD_BY_OTHER)
    absent = "t-000000000000"
    gone = _run(_payload("close", {"ticket_id": absent}), tmp_path)
    assert f"[ivy-caller-check] no ticket {absent} in bgp" in gone["systemMessage"]

    link = {"state": path.parent.parent, "folder": path.parent, "ticket": path}[linked]
    link.rename(tmp_path / "kept")
    link.symlink_to(tmp_path / "gone")
    result = _run(_payload("close"), tmp_path)

    assert not _denied(result)
    why = f"[ivy-caller-check] ticket {TICKET} is unreadable: FileNotFoundError: [Errno 2] "
    assert why in result["systemMessage"], result


def test_a_ticket_missing_from_a_linked_whole_folder_is_missing(tmp_path):
    folder = _seed_ticket(tmp_path, _HELD_BY_OTHER).parent
    folder.rename(tmp_path / "kept")
    folder.symlink_to(tmp_path / "kept")
    absent = "t-000000000000"
    result = _run(_payload("close", {"ticket_id": absent}), tmp_path)
    assert f"[ivy-caller-check] no ticket {absent} in bgp" in result["systemMessage"], result


def test_a_ticket_file_that_holds_a_list_is_unreadable_and_says_why(tmp_path):
    _seed_ticket(tmp_path, _HELD_BY_OTHER).write_text("- a list\n")
    result = _run(_payload("close"), tmp_path)
    assert not _denied(result)
    why = f"[ivy-caller-check] ticket {TICKET} is unreadable: not a mapping"
    assert why in result["systemMessage"], result
