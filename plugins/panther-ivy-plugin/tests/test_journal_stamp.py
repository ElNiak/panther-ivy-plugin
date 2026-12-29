"""``record/journal-stamp.py``: the engine's rows get this session's id after the fact.

Journal map ticket 14 (from 02's rulings). The engine writes every row with
``session_id: null`` and returns the ``event_id``(s) it wrote; this PostToolUse
hook rewrites exactly those rows under ``journal_lock``. What is pinned here:

* only the listed rows are stamped, and a row already stamped is left alone;
* no payload id, no ids in the response, or no journal named -> no write;
* the response shapes of all three engine writers are understood
  (``journal_event_ids`` list, scalar ``event_id``, ``journal_protocol_dir``);
* the end-to-end script run stamps through the real stdin/stdout protocol and
  reports a T3-shaped line.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest
import yaml

from tests._hook_run import run_hook_script
from tests._reply import reply_blocks
from tests._statusline_files import session_file

_PLUGIN_ROOT = Path(__file__).resolve().parent.parent
_HOOK_SCRIPTS_DIR = _PLUGIN_ROOT / "hooks" / "scripts"
_SCRIPT = _HOOK_SCRIPTS_DIR / "record" / "journal-stamp.py"

SID = "0123abcd-4567-489a-bcde-f0123456789a"


@pytest.fixture()
def stamp_module():
    """Load the dash-named hook script as a module."""
    sys.path.insert(0, str(_HOOK_SCRIPTS_DIR))
    try:
        spec = importlib.util.spec_from_file_location("journal_stamp", _SCRIPT)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        yield module
    finally:
        sys.path.remove(str(_HOOK_SCRIPTS_DIR))


def _row(event_id: str, session_id: str | None = None, **payload) -> dict:
    row = {
        "ts": "2026-09-21T12:00:00+00:00",
        "type": "progress",
        "workflow": "refine",
        "phase": "compile",
        "payload": payload or {"detail": event_id},
        "event_id": event_id,
    }
    if session_id is not None:
        row["session_id"] = session_id
    else:
        row["session_id"] = None
    return row


def _write_journal(tmp_path: Path, rows: list[dict]) -> Path:
    protocol_dir = tmp_path / "protocol-testing" / "bgp"
    state = protocol_dir / ".panther-ivy"
    state.mkdir(parents=True)
    journal = state / "workflow-journal.yaml"
    journal.write_text(yaml.safe_dump(rows, default_flow_style=False))
    return protocol_dir


# --- event_ids_from_response -------------------------------------------------


def test_ids_prefer_the_uniform_list(stamp_module):
    assert stamp_module.event_ids_from_response(
        {"journal_event_ids": ["aaaaaaaaaaaa", "bbbbbbbbbbbb"], "event_id": "cccccccccccc"}
    ) == ["aaaaaaaaaaaa", "bbbbbbbbbbbb"]


def test_ids_fall_back_to_the_scalar(stamp_module):
    assert stamp_module.event_ids_from_response({"event_id": "cccccccccccc"}) == [
        "cccccccccccc"
    ]


def test_ids_are_empty_when_the_response_names_none(stamp_module):
    # A read, a clear of nothing, an ivy_verify that journalled nothing: the
    # keys are ABSENT (never an empty list on the verify side), and a
    # non-dict response is nothing to stamp either.
    assert stamp_module.event_ids_from_response({"success": True}) == []
    assert stamp_module.event_ids_from_response({"journal_event_ids": []}) == []
    assert stamp_module.event_ids_from_response(None) == []


# --- stamp_rows --------------------------------------------------------------


def test_stamps_exactly_the_listed_null_rows(stamp_module, tmp_path):
    protocol_dir = _write_journal(
        tmp_path,
        [_row("aaaaaaaaaaaa"), _row("bbbbbbbbbbbb"), _row("cccccccccccc")],
    )
    journal = protocol_dir / ".panther-ivy" / "workflow-journal.yaml"

    stamped = stamp_module.stamp_rows(journal, ["bbbbbbbbbbbb"], SID)

    assert stamped == ["bbbbbbbbbbbb"]
    rows = yaml.safe_load(journal.read_text())
    assert [r["session_id"] for r in rows] == [None, SID, None]


def test_a_stamp_keeps_the_rows_no_reader_can_read(stamp_module, tmp_path):
    """The stamp writes the whole journal back, and each damaged row with it, as it stood."""
    damaged = ["bare text", None, ["a", "list"], _row("dddddddddddd") | {"payload": "text"}]
    protocol_dir = _write_journal(tmp_path, [*damaged, _row("aaaaaaaaaaaa"), *damaged])
    journal = protocol_dir / ".panther-ivy" / "workflow-journal.yaml"

    assert stamp_module.stamp_rows(journal, ["aaaaaaaaaaaa"], SID) == ["aaaaaaaaaaaa"]

    rows = yaml.safe_load(journal.read_text())
    assert rows == [*damaged, _row("aaaaaaaaaaaa", session_id=SID), *damaged]


def test_never_overwrites_a_row_already_stamped(stamp_module, tmp_path):
    """The stamp says who wrote the row; rewriting it would make a record an opinion."""
    protocol_dir = _write_journal(tmp_path, [_row("aaaaaaaaaaaa", session_id="peer")])
    journal = protocol_dir / ".panther-ivy" / "workflow-journal.yaml"

    stamped = stamp_module.stamp_rows(journal, ["aaaaaaaaaaaa"], SID)

    assert stamped == []
    (row,) = yaml.safe_load(journal.read_text())
    assert row["session_id"] == "peer"


def test_stamps_a_pre_key_row_too(stamp_module, tmp_path):
    """A row from before the key existed has no key at all; it is null by reading and gets stamped."""
    protocol_dir = _write_journal(tmp_path, [_row("aaaaaaaaaaaa")])
    journal = protocol_dir / ".panther-ivy" / "workflow-journal.yaml"
    rows = yaml.safe_load(journal.read_text())
    del rows[0]["session_id"]
    journal.write_text(yaml.safe_dump(rows))

    assert stamp_module.stamp_rows(journal, ["aaaaaaaaaaaa"], SID) == ["aaaaaaaaaaaa"]


def test_takes_the_journal_lock_sidecar(stamp_module, tmp_path):
    protocol_dir = _write_journal(tmp_path, [_row("aaaaaaaaaaaa")])
    journal = protocol_dir / ".panther-ivy" / "workflow-journal.yaml"
    stamp_module.stamp_rows(journal, ["aaaaaaaaaaaa"], SID)
    assert (journal.parent / "workflow-journal.yaml.lock").exists()


# --- the script, end to end ----------------------------------------------------


def _run(stdin: dict, env_extra: dict | None = None) -> dict:
    env = {**os.environ, **(env_extra or {})}
    return run_hook_script(_SCRIPT, stdin, env=env, inherit=False, timeout=30)


def _response(payload: dict) -> list[dict]:
    # The shape Claude Code delivers to a PostToolUse hook: the reply's text
    # blocks, opening with the reply header the engine writes for the result.
    return reply_blocks(payload)


def test_script_stamps_the_row_the_append_named(tmp_path):
    protocol_dir = _write_journal(tmp_path, [_row("aaaaaaaaaaaa"), _row("bbbbbbbbbbbb")])
    out = _run(
        {
            "session_id": SID,
            "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
            "tool_input": {"action": "append_journal", "protocol": "bgp"},
            "tool_response": _response(
                {
                    "success": True,
                    "protocol_dir": str(protocol_dir),
                    "event_id": "bbbbbbbbbbbb",
                    "journal_event_ids": ["bbbbbbbbbbbb"],
                }
            ),
        }
    )
    rows = yaml.safe_load((protocol_dir / ".panther-ivy" / "workflow-journal.yaml").read_text())
    assert [r["session_id"] for r in rows] == [None, SID]
    message = out["systemMessage"]
    assert message.startswith("[ivy-stamp] session_id: 0123abcd (was: null) on 1 row(s)")
    assert "bbbbbbbbbbbb" in message and "workflow-journal.yaml" in message


def test_script_uses_the_verify_writers_own_journal_key(tmp_path):
    protocol_dir = _write_journal(tmp_path, [_row("aaaaaaaaaaaa"), _row("bbbbbbbbbbbb")])
    _run(
        {
            "session_id": SID,
            "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_verify",
            "tool_input": {"relative_path": "protocol-testing/bgp/x.ivy"},
            "tool_response": _response(
                {
                    "success": True,
                    "journal_event_ids": ["aaaaaaaaaaaa", "bbbbbbbbbbbb"],
                    "journal_protocol_dir": str(protocol_dir),
                }
            ),
        }
    )
    rows = yaml.safe_load((protocol_dir / ".panther-ivy" / "workflow-journal.yaml").read_text())
    assert [r["session_id"] for r in rows] == [SID, SID]


@pytest.mark.parametrize("text", [b"{not: [a list", b"- caf\xe9\n"], ids=["yaml", "utf-8"])
def test_script_says_a_journal_it_cannot_read_and_leaves_it(tmp_path, text):
    protocol_dir = _write_journal(tmp_path, [])
    journal = protocol_dir / ".panther-ivy" / "workflow-journal.yaml"
    journal.write_bytes(text)
    out = _run(
        {
            "session_id": SID,
            "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
            "tool_input": {"action": "append_journal", "protocol": "bgp"},
            "tool_response": _response(
                {
                    "success": True,
                    "protocol_dir": str(protocol_dir),
                    "journal_event_ids": ["aaaaaaaaaaaa"],
                }
            ),
        }
    )
    assert "journal unreadable, nothing stamped: cannot parse journal at" in out["systemMessage"]
    assert journal.read_bytes() == text


def test_script_writes_nothing_without_a_payload_id(tmp_path):
    protocol_dir = _write_journal(tmp_path, [_row("aaaaaaaaaaaa")])
    journal = protocol_dir / ".panther-ivy" / "workflow-journal.yaml"
    before = journal.read_text()
    out = _run(
        {
            "session_id": "unknown",  # the resolver's sentinel is ABSENT, not an id
            "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
            "tool_input": {"action": "append_journal"},
            "tool_response": _response(
                {"success": True, "protocol_dir": str(protocol_dir), "event_id": "aaaaaaaaaaaa"}
            ),
        }
    )
    assert journal.read_text() == before
    assert "[ivy-noop]" in out["systemMessage"]


def test_script_writes_nothing_when_the_response_names_no_rows(tmp_path):
    protocol_dir = _write_journal(tmp_path, [_row("aaaaaaaaaaaa")])
    journal = protocol_dir / ".panther-ivy" / "workflow-journal.yaml"
    before = journal.read_text()
    out = _run(
        {
            "session_id": SID,
            "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
            "tool_input": {"action": "get_journal"},
            "tool_response": _response(
                {"success": True, "protocol_dir": str(protocol_dir), "entries": [], "count": 0}
            ),
        }
    )
    assert journal.read_text() == before
    assert "[ivy-noop]" in out["systemMessage"]


def test_script_writes_nothing_for_a_refused_record_act(tmp_path):
    protocol_dir = _write_journal(tmp_path, [_row("aaaaaaaaaaaa")])
    out = _run(
        {
            "session_id": SID,
            "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
            "tool_input": {"action": "record", "act": "claim", "protocol": "bgp"},
            "tool_response": _response({"success": False, "message": "claim refused"}),
        }
    )
    assert out["systemMessage"].startswith("[ivy-noop]")
    assert not (protocol_dir / ".panther-ivy" / "tickets").exists()


@pytest.mark.parametrize(
    "action, result",
    [
        ("standing", {"report": "Standing report — home bgp", "counts": {}, "left_out": {}}),
        (
            "dossier",
            {"location": "x", "digest": "a" * 64, "size": 1, "counts": {},
             "preserved_output": None},
        ),
    ],
)
def test_script_writes_nothing_for_a_standing_report_or_a_dossier(tmp_path, action, result):
    # The two read actions name no act, record or journal row, so the stamp
    # has nothing to fill; the result keys pinned here are the engine's.
    protocol_dir = _write_journal(tmp_path, [_row("aaaaaaaaaaaa")])
    journal = protocol_dir / ".panther-ivy" / "workflow-journal.yaml"
    before = journal.read_text()
    out = _run(
        {
            "session_id": SID,
            "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
            "tool_input": {"action": action, "protocol": "bgp"},
            "tool_response": _response(
                {"success": True, "protocol_dir": str(protocol_dir), **result}
            ),
        }
    )
    assert journal.read_text() == before
    assert out["systemMessage"].startswith("[ivy-noop]")


# --- the record act: its record, its rows and the status bar's claim ------------------

AT = "2026-10-11T16:00:00.000001+00:00"
EARLIER = "2026-10-11T15:00:00.000001+00:00"
TID = "t-0123456789ab"
PEER = "11111111-2222-3333-4444-555555555555"
TOOL = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state"


@pytest.fixture()
def home(tmp_path, monkeypatch):
    """A workspace root with a bgp home, so the session files have somewhere to live."""
    root = tmp_path / "panther_ivy"
    protocol_dir = root / "protocol-testing" / "bgp"
    (protocol_dir / ".panther-ivy").mkdir(parents=True)
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(root))
    monkeypatch.delenv("PANTHER_IVY_TICKET_CLAIM", raising=False)
    return protocol_dir


def _ticket_file(protocol_dir: Path, **extra) -> Path:
    ticket = {"id": TID, "kind": "work", "text": "t", "opened_at": EARLIER,
              "opened_by": "session", "blockers": [], "notes": [], "history": []}
    ticket.update(extra)
    path = protocol_dir / ".panther-ivy" / "tickets" / f"{TID}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(ticket, default_flow_style=False))
    return path


def _act_payload(protocol_dir: Path, act: str, *, state=None, rows=(), record_id=TID,
                 extra=None, result=None) -> dict:
    response = {"success": True, "protocol_dir": str(protocol_dir), "act": act,
                "record_id": record_id, "at": AT, "journal_event_ids": list(rows)}
    if record_id.startswith("t-"):
        response["ticket_id"] = record_id
    response.update(result or {})
    payload = {
        "session_id": SID,
        "tool_name": TOOL,
        "tool_use_id": "toolu_01ABCDEFGHIJ",
        "tool_input": {"action": "record", "act": act, "protocol": "bgp",
                       "state": json.dumps(state or {})},
        "tool_response": _response(response),
    }
    payload.update(extra or {})
    return payload


def _bar(sid: str) -> dict | None:
    path = session_file(os.environ["IVY_WORKSPACE_ROOT"], sid)
    return json.loads(path.read_text()).get("claim") if path.exists() else None


def test_a_claim_is_stamped_with_its_row_and_shown_on_the_bar(home):
    path = _ticket_file(home, claim={"session_id": None, "at": AT})
    (home / ".panther-ivy" / "workflow-journal.yaml").write_text(
        yaml.safe_dump([_row("aaaaaaaaaaaa")], default_flow_style=False))

    out = _run(_act_payload(home, "claim", rows=["aaaaaaaaaaaa"]))

    assert yaml.safe_load(path.read_text())["claim"]["session_id"] == SID
    rows = yaml.safe_load((home / ".panther-ivy" / "workflow-journal.yaml").read_text())
    assert rows[0]["session_id"] == SID
    assert _bar(SID) == {"tickets": [{"source": "record", "where": "bgp", "id": TID}]}
    message = out["systemMessage"]
    assert message.startswith("[ivy-stamp] session_id: 0123abcd (was: null) on 1 row(s)")
    assert f"on claim.session_id in {path}" in message
    assert f"claim: bgp/{TID} (was: <none>) recorded to" in message


def test_a_note_with_no_row_is_still_stamped(home):
    path = _ticket_file(home, notes=[{"by": None, "at": EARLIER, "text": "a peer's"},
                                     {"by": None, "at": AT, "text": "mine"}])

    out = _run(_act_payload(home, "note"))

    assert [n["by"] for n in yaml.safe_load(path.read_text())["notes"]] == [None, SID]
    assert out["systemMessage"] == (
        f"[ivy-stamp] session_id: 0123abcd (was: null) on notes[1].by in {path}"
    )
    assert _bar(SID) is None


def test_a_users_release_of_a_peers_claim_clears_the_peers_bar(home):
    _run(_act_payload(home, "claim", extra={"session_id": PEER}))  # nothing on disk to stamp
    assert _bar(PEER) == {"tickets": [{"source": "record", "where": "bgp", "id": TID}]}
    _ticket_file(
        home,
        notes=[{"by": "user", "at": AT, "text": "the user's release"}],
        history=[{"kind": "release", "at": AT, "by": "user", "reason": "r",
                  "displaced": {"session_id": PEER, "at": EARLIER}}],
    )

    out = _run(_act_payload(home, "release", state={"by": "user", "record_id": "q-1"}))

    assert _bar(PEER) is None
    assert f"former holder 11111111's claim: <none> (was: bgp/{TID}) removed from" in (
        out["systemMessage"])


def test_a_users_close_of_a_claim_that_names_no_session_says_so(home):
    _ticket_file(home, claim={"session_id": None, "at": EARLIER},
                 close={"by": "user", "at": AT, "word": "abandoned", "citations": []})

    out = _run(_act_payload(home, "close", state={"by": "user", "record_id": "q-1"}))

    assert "the former holder's claim not rewritten (the ended claim names no session)" in (
        out["systemMessage"])


def test_a_holders_close_clears_its_own_bar(home):
    _run(_act_payload(home, "claim"))
    _ticket_file(home, claim={"session_id": SID, "at": EARLIER},
                 close={"by": "holder", "at": AT, "word": "done", "citations": []})

    out = _run(_act_payload(home, "close"))

    assert _bar(SID) is None
    assert f"claim: <none> (was: bgp/{TID}) removed from" in out["systemMessage"]
    assert "former holder" not in out["systemMessage"]


def test_a_determination_gets_its_ai_stamp_from_the_transcript(home, tmp_path):
    did = "d-0123456789ab"
    path = home / ".panther-ivy" / "determinations" / f"{did}.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(yaml.safe_dump({"id": did, "timestamp": AT, "session_id": None,
                                    "ai_stamp": None, "citations": [], "history": []}))
    transcript = tmp_path / f"{SID}.jsonl"
    transcript.write_text("\n".join(json.dumps(row) for row in [
        {"type": "user", "message": {"role": "user", "content": "go"}},
        {"type": "assistant", "version": "2.1.296", "message": {
            "role": "assistant", "model": "claude-opus-5-5",
            "content": [{"type": "tool_use", "id": "toolu_01ABCDEFGHIJ", "name": TOOL}],
            "usage": {"iterations": [{"type": "advisor_message", "model": "claude-fable-5-1"}]},
        }},
    ]) + "\n")
    plugin = tmp_path / "installed"
    (plugin / ".claude-plugin").mkdir(parents=True)
    (plugin / ".claude-plugin" / "plugin.json").write_text('{"version": "9.9.9"}')

    out = _run(
        _act_payload(home, "determine", record_id=did,
                     extra={"transcript_path": str(transcript)}),
        env_extra={"CLAUDE_PLUGIN_ROOT": str(plugin), "GIT_CEILING_DIRECTORIES": str(tmp_path)},
    )

    record = yaml.safe_load(path.read_text())
    assert record["session_id"] == SID
    assert record["ai_stamp"] == {
        "models": ["claude-opus-5-5", "claude-fable-5-1"],
        "claude_code_version": "2.1.296",
        "plugin_version": "9.9.9",
        "plugin_commit": None,
        "plugin_not_a_checkout": True,
    }
    assert "ai_stamp: models claude-opus-5-5, claude-fable-5-1 (was: null)" in (
        out["systemMessage"])


def test_an_unreadable_record_is_warned_about_and_left(home):
    path = home / ".panther-ivy" / "tickets" / f"{TID}.yaml"
    path.parent.mkdir(parents=True)
    path.write_text("- not a mapping\n")

    out = _run(_act_payload(home, "note"))

    assert path.read_text() == "- not a mapping\n"
    assert out["systemMessage"].startswith("WARN: [ivy-stamp] note record")
    assert "not stamped" in out["systemMessage"]


# --- the records a determination act wrote beside its own ------------------------------

DID = "d-0123456789ab"
NEW = "d-ba9876543210"


def _determination_file(protocol_dir: Path, did: str, timestamp: str, history=()) -> Path:
    path = protocol_dir / ".panther-ivy" / "determinations" / f"{did}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(
        {"id": did, "timestamp": timestamp, "session_id": PEER if timestamp != AT else None,
         "ai_stamp": None, "citations": [], "history": list(history)},
        default_flow_style=False))
    return path


def _supersession() -> dict:
    return {"kind": "supersession", "at": AT, "by": None, "reason": "r", "superseded_by": NEW}


def test_the_act_names_the_records_it_wrote_beside_its_own(stamp_module):
    data = {"success": True, "protocol_dir": "/p/protocol-testing/bgp", "act": "determine",
            "record_id": NEW, "at": AT,
            "superseded_ids": [DID, NEW, DID, 7, ""], "question_ticket_id": TID}
    act = stamp_module.record_act(data, {"protocol": "bgp"})
    assert act.also == (DID, TID)


def test_a_supersession_stamps_each_head_and_names_it(home):
    other = "d-0000000000aa"
    _determination_file(home, NEW, AT)
    heads = [_determination_file(home, did, EARLIER, [_supersession()]) for did in (DID, other)]

    out = _run(_act_payload(home, "determine", record_id=NEW,
                            result={"superseded_ids": [DID, other]}))

    for head in heads:
        record = yaml.safe_load(head.read_text())
        assert record["history"][0]["by"] == SID
        assert record["session_id"] == PEER
        assert f"session_id: 0123abcd (was: null) on history[0].by in {head}" in (
            out["systemMessage"])


def test_a_withdrawal_stamps_the_question_ticket_it_reopened(home):
    _determination_file(home, DID, EARLIER, [
        {"kind": "withdrawal", "at": AT, "by": None, "reason": "r"}])
    ticket = _ticket_file(home, kind="question", history=[
        {"kind": "reopen", "at": AT, "by": None, "reason": "r",
         "displaced": {"close": {"by": "holder", "at": EARLIER, "word": "done",
                                 "citations": []}}}])

    out = _run(_act_payload(home, "withdraw", record_id=DID,
                            result={"question_ticket_id": TID}))

    assert yaml.safe_load(ticket.read_text())["history"][0]["by"] == SID
    assert f"session_id: 0123abcd (was: null) on history[0].by in {ticket}" in (
        out["systemMessage"])


def test_a_head_that_cannot_be_read_is_warned_about_and_the_determination_kept(home):
    primary = _determination_file(home, NEW, AT)

    out = _run(_act_payload(home, "determine", record_id=NEW,
                            result={"superseded_ids": [DID]}))

    assert yaml.safe_load(primary.read_text())["session_id"] == SID
    message = out["systemMessage"]
    assert message.startswith(f"WARN: [ivy-stamp] determine record {DID} not stamped: "
                              f"no determination {DID} at ")
    assert f"session_id: 0123abcd (was: null) on session_id, ai_stamp in {primary}" in message


# --- the stamp is what the caller check reads ----------------------------------------

_CALLER_CHECK = _HOOK_SCRIPTS_DIR / "record" / "caller-check.py"


def _caller_check(session_id: str) -> bool:
    """Run the record action's caller check on a release of the ticket; True when it denies."""
    envelope = run_hook_script(
        _CALLER_CHECK,
        {
            "hook_event_name": "PreToolUse",
            "session_id": session_id,
            "tool_name": TOOL,
            "tool_input": {"action": "record", "act": "release", "protocol": "bgp",
                           "state": {"ticket_id": TID, "note": "n"}},
        },
        env=os.environ,
        inherit=False,
        timeout=30,
    )
    assert envelope, "the caller check printed nothing"
    return (envelope.get("hookSpecificOutput") or {}).get("permissionDecision") == "deny"


def test_a_stamped_claim_is_what_turns_the_caller_check_on(home):
    _ticket_file(home, claim={"session_id": None, "at": AT})
    assert _caller_check(PEER) is False  # an unknown holder is not another session

    _run(_act_payload(home, "claim"))

    assert _caller_check(PEER) is True
    assert _caller_check(SID) is False


def _users_close(protocol_dir: Path, row_id: str) -> Path:
    cite = {"kind": "question_record", "pointer": {"row_id": row_id}, "attached_at": AT,
            "attached_by": "user", "at_settling": True}
    return _ticket_file(protocol_dir, close={"by": "user", "at": AT, "word": "abandoned",
                                             "citations": [cite]})


def test_a_users_answer_is_completed_with_the_session_and_resolved(home, tmp_path, monkeypatch):
    monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "obs"))
    folder = tmp_path / "obs" / "sessions" / SID
    folder.mkdir(parents=True)
    (folder / "questions.jsonl").write_text(json.dumps({"id": "0123456789ab"}) + "\n")
    path = _users_close(home, "0123456789ab")

    out = _run(_act_payload(home, "close", state={"by": "user", "record_id": "0123456789ab"}))

    cite = yaml.safe_load(path.read_text())["close"]["citations"][0]
    assert cite["pointer"] == {"row_id": "0123456789ab", "log": SID}
    assert "unresolved" not in cite
    assert "close.citations[0].pointer.log" in out["systemMessage"]
    assert "cited unresolved" not in out["systemMessage"]


def test_a_users_answer_not_in_the_sessions_record_is_marked_and_warned(home, tmp_path, monkeypatch):
    monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "obs"))
    path = _users_close(home, "ffffffffffff")

    out = _run(_act_payload(home, "close", state={"by": "user", "record_id": "ffffffffffff"}))

    reason = f"no row ffffffffffff in the Question record of session {SID}"
    assert yaml.safe_load(path.read_text())["close"]["citations"][0]["unresolved"] == reason
    assert (f"WARN: [ivy-stamp] close record {TID} cites the user's answer unresolved at "
            f"close.citations[0]: {reason}") in out["systemMessage"]


@pytest.mark.parametrize("lock_there", [False, True])
def test_script_says_that_a_closed_folder_took_no_stamp(home, lock_there):
    """Neither the record nor the rows: each reason is a warning, and the run goes on."""
    path = _ticket_file(home, claim={"session_id": None, "at": AT})
    state = home / ".panther-ivy"
    journal = state / "workflow-journal.yaml"
    journal.write_text(yaml.safe_dump([_row("aaaaaaaaaaaa")]))
    if lock_there:
        (state / "records.lock").touch()
        (state / "workflow-journal.yaml.lock").touch()
    before = (path.read_bytes(), journal.read_bytes())
    folders = (path.parent, state)
    for folder in folders:
        folder.chmod(0o555)
    try:
        message = _run(_act_payload(home, "claim", rows=["aaaaaaaaaaaa"]))["systemMessage"]
    finally:
        for folder in reversed(folders):
            folder.chmod(0o755)

    assert "[ivy-hook] ERROR" not in message, message
    assert f"[ivy-stamp] claim record {TID} not stamped: " in message, message
    assert f"[ivy-stamp] rows not stamped in {journal}: PermissionError: " in message, message
    assert f"[ivy-stamp] {TID} not stamped; row(s) aaaaaaaaaaaa not stamped" in message, message
    assert (path.read_bytes(), journal.read_bytes()) == before
