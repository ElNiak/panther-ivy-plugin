"""``lib/record_stamp.py``: the session fields the engine leaves null on a record are filled.

The engine has no session identity, so a session's act writes its author fields null and
returns the act's one timestamp. The stamp fills exactly the null fields carrying that
timestamp, under the home's record lock, and never one already filled. What is pinned here:

* each site an act leaves null (a claim, a note, a history entry, a close's citation, a
  determination's session and AI stamp) is filled, and only when its timestamp is the act's;
* a value already written, and a null of another act, are left alone;
* nothing is written when nothing matched, and a rewrite changes only the stamped lines;
* the record lock is taken, so the journal's lock is never held around it;
* the holder whose claim a release or a close ended is read from the record;
* the records an act wrote beside its own (a superseded determination, a reopened question
  ticket) are stamped in the same hold, and one that cannot be read never holds the act's own
  record back.
"""

from __future__ import annotations

import difflib
import sys
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

SCRIPTS = Path(__file__).resolve().parent.parent / "hooks" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from lib import record_stamp as rs  # noqa: E402
from lib.workflow_state.locking import LockOrderError, journal_lock  # noqa: E402

SID = "0123abcd-4567-489a-bcde-f0123456789a"
PEER = "11111111-2222-3333-4444-555555555555"
AT = "2026-10-11T16:00:00.000001+00:00"
EARLIER = "2026-10-11T15:00:00.000001+00:00"
TID = "t-0123456789ab"
EID = "e-0123456789ab"
DID = "d-0123456789ab"


def _ticket(**extra) -> dict:
    ticket = {
        "id": TID,
        "kind": "work",
        "text": "a ticket",
        "opened_at": EARLIER,
        "opened_by": "session",
        "blockers": [],
        "notes": [],
        "history": [],
    }
    ticket.update(extra)
    return ticket


def _write(state: Path, directory: str, record: dict) -> Path:
    path = state / directory / f"{record['id']}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(record, default_flow_style=False))
    return path


@pytest.fixture
def state(tmp_path: Path) -> Path:
    path = tmp_path / "protocol-testing" / "bgp" / ".panther-ivy"
    path.mkdir(parents=True)
    return path


def _read(path: Path) -> dict:
    return yaml.safe_load(path.read_text())


def test_a_claim_gets_the_session(state):
    path = _write(state, "tickets", _ticket(claim={"session_id": None, "at": AT}))
    result = rs.stamp_record(state, TID, AT, SID)
    assert result.sites == ("claim.session_id",)
    assert result.path == path
    assert _read(path)["claim"] == {"session_id": SID, "at": AT}


def test_a_claim_already_stamped_is_kept(state):
    path = _write(state, "tickets", _ticket(claim={"session_id": PEER, "at": AT}))
    before = path.read_bytes()
    result = rs.stamp_record(state, TID, AT, SID)
    assert result.sites == ()
    assert path.read_bytes() == before


def test_a_null_of_another_act_is_left_alone(state):
    path = _write(
        state,
        "tickets",
        _ticket(
            notes=[
                {"by": None, "at": EARLIER, "text": "a peer's, never stamped"},
                {"by": None, "at": AT, "text": "this act's"},
            ]
        ),
    )
    result = rs.stamp_record(state, TID, AT, SID)
    assert result.sites == ("notes[1].by",)
    notes = _read(path)["notes"]
    assert [n["by"] for n in notes] == [None, SID]


def test_a_release_stamps_its_note_and_history_and_names_the_ended_holder(state):
    path = _write(
        state,
        "tickets",
        _ticket(
            notes=[{"by": None, "at": AT, "text": "half done"}],
            history=[
                {
                    "kind": "release",
                    "at": AT,
                    "by": None,
                    "reason": "half done",
                    "displaced": {"session_id": PEER, "at": EARLIER},
                }
            ],
        ),
    )
    result = rs.stamp_record(state, TID, AT, SID)
    assert result.sites == ("notes[0].by", "history[0].by")
    record = _read(path)
    assert record["notes"][0]["by"] == SID and record["history"][0]["by"] == SID
    assert rs.ended_claim_holder(result.record, "release", AT) == PEER


def test_a_user_act_has_nothing_null_to_stamp(state):
    path = _write(
        state,
        "tickets",
        _ticket(
            notes=[{"by": "user", "at": AT, "text": "n"}],
            history=[{"kind": "release", "at": AT, "by": "user", "reason": "n", "displaced": None}],
        ),
    )
    before = path.read_bytes()
    assert rs.stamp_record(state, TID, AT, SID).sites == ()
    assert path.read_bytes() == before


def test_a_close_stamps_its_citations_and_names_the_claim_it_ended(state):
    citation = {
        "kind": "determination",
        "pointer": {"home": "bgp", "id": DID},
        "attached_at": AT,
        "attached_by": None,
        "at_settling": True,
    }
    path = _write(
        state,
        "tickets",
        _ticket(
            claim={"session_id": PEER, "at": EARLIER},
            close={"by": "holder", "at": AT, "word": "done", "citations": [citation]},
        ),
    )
    result = rs.stamp_record(state, TID, AT, SID)
    assert result.sites == ("close.citations[0].attached_by",)
    assert _read(path)["close"]["citations"][0]["attached_by"] == SID
    assert rs.ended_claim_holder(result.record, "close", AT) == PEER


def test_an_amendment_stamps_each_history_entry_it_wrote(state):
    path = _write(
        state,
        "tickets",
        _ticket(
            history=[
                {"kind": "text", "at": AT, "by": None, "reason": "r", "displaced": "a"},
                {"kind": "blockers", "at": AT, "by": None, "reason": "r", "displaced": []},
            ]
        ),
    )
    assert rs.stamp_record(state, TID, AT, SID).sites == ("history[0].by", "history[1].by")
    assert [h["by"] for h in _read(path)["history"]] == [SID, SID]


def test_an_effort_amendment_is_stamped(state):
    effort = {
        "id": EID,
        "goal": "g",
        "fog": "f",
        "notes": [{"by": None, "at": AT, "text": "n"}],
        "opened_at": EARLIER,
        "opened_by": "user",
        "opened_citations": [],
        "history": [{"kind": "fog", "at": AT, "by": None, "reason": "not given", "displaced": ""}],
    }
    path = _write(state, "efforts", effort)
    assert rs.stamp_record(state, EID, AT, SID).sites == ("notes[0].by", "history[0].by")
    assert _read(path)["notes"][0]["by"] == SID


def test_a_determination_gets_its_session_and_ai_stamp(state):
    determination = {"id": DID, "timestamp": AT, "session_id": None, "ai_stamp": None,
                     "citations": [], "history": []}
    path = _write(state, "determinations", determination)
    stamp = {"models": ["claude-opus-5-5"], "claude_code_version": "2.1.296",
             "plugin_version": "1.0.0", "plugin_commit": "abc"}
    result = rs.stamp_record(state, DID, AT, SID, ai_stamp=stamp)
    assert result.sites == ("session_id", "ai_stamp")
    record = _read(path)
    assert record["session_id"] == SID and record["ai_stamp"] == stamp


def test_a_determinations_ai_stamp_already_written_is_kept(state):
    kept = {"models": ["x"], "claude_code_version": "1", "plugin_version": "1",
            "plugin_commit": "c"}
    determination = {"id": DID, "timestamp": AT, "session_id": None, "ai_stamp": kept,
                      "citations": [], "history": []}
    path = _write(state, "determinations", determination)
    result = rs.stamp_record(state, DID, AT, SID, ai_stamp={"models": ["y"]})
    assert result.sites == ("session_id",)
    assert _read(path)["ai_stamp"] == kept


def test_a_rewrite_changes_only_the_stamped_line(state):
    path = _write(
        state,
        "tickets",
        _ticket(claim={"session_id": None, "at": AT},
                notes=[{"by": "user", "at": EARLIER, "text": "x" * 120}]),
    )
    before = path.read_text().splitlines()
    rs.stamp_record(state, TID, AT, SID)
    after = path.read_text().splitlines()
    changed = [line for line in difflib.ndiff(before, after) if line[:1] in "+-"]
    assert changed == ["-   session_id: null", f"+   session_id: {SID}"]


def test_the_record_lock_is_taken(state):
    _write(state, "tickets", _ticket(claim={"session_id": None, "at": AT}))
    rs.stamp_record(state, TID, AT, SID)
    assert (state / "records.lock").exists()
    with journal_lock(state / "workflow-journal.yaml"):
        with pytest.raises(LockOrderError):
            rs.stamp_record(state, TID, AT, SID)


def test_an_unknown_or_malformed_record_is_refused(state):
    with pytest.raises(rs.RecordStampError, match="no ticket"):
        rs.stamp_record(state, TID, AT, SID)
    with pytest.raises(rs.RecordStampError, match="not a record id"):
        rs.stamp_record(state, "t-xyz", AT, SID)
    (state / "tickets").mkdir(exist_ok=True)
    for content in (b"- not\n- a mapping\n", b"text: caf\xe9", b"at: 2026-99-99"):
        (state / "tickets" / f"{TID}.yaml").write_bytes(content)
        with pytest.raises(rs.RecordStampError, match="unreadable"):
            rs.stamp_record(state, TID, AT, SID)


@pytest.mark.parametrize("by, expected", [("user", True), (None, False)])
def test_a_release_is_the_users_when_its_history_entry_says_so(by, expected):
    record = _ticket(history=[{"kind": "release", "at": AT, "by": by, "reason": "r",
                               "displaced": None}])
    assert rs.ended_by_user(record, "release", AT) is expected
    assert rs.ended_by_user(record, "release", EARLIER) is False


@pytest.mark.parametrize("by, expected", [("user", True), ("holder", False)])
def test_a_close_is_the_users_when_its_close_says_so(by, expected):
    record = _ticket(close={"by": by, "at": AT, "word": "abandoned", "citations": []})
    assert rs.ended_by_user(record, "close", AT) is expected
    assert rs.ended_by_user(record, "claim", AT) is False


def test_no_holder_is_named_when_the_act_ended_no_claim(state):
    _write(state, "tickets", _ticket(claim={"session_id": None, "at": EARLIER}))
    record = rs.stamp_record(state, TID, AT, SID).record
    assert rs.ended_claim_holder(record, "claim", AT) is None
    assert rs.ended_claim_holder(record, "close", AT) is None


# --- the records an act wrote beside its own --------------------------------------------

NEW = "d-ba9876543210"
KEPT_STAMP = {"models": ["x"], "claude_code_version": "1", "plugin_version": "1",
              "plugin_commit": "c"}


def _determination(did: str, timestamp: str, **extra) -> dict:
    record = {"id": did, "timestamp": timestamp, "session_id": None, "ai_stamp": None,
              "citations": [], "history": []}
    record.update(extra)
    return record


def test_a_superseded_head_is_stamped_beside_the_determination_that_superseded_it(state):
    _write(state, "determinations", _determination(NEW, AT))
    head = _write(
        state,
        "determinations",
        _determination(
            DID,
            EARLIER,
            session_id=PEER,
            ai_stamp=KEPT_STAMP,
            history=[
                {"kind": "correction", "at": EARLIER, "by": None, "reason": "r",
                 "displaced": None},
                {"kind": "supersession", "at": AT, "by": None, "reason": "r",
                 "superseded_by": NEW},
            ],
        ),
    )

    result = rs.stamp_record(state, NEW, AT, SID, ai_stamp={"models": ["y"]}, also=(DID,))

    assert result.sites == ("session_id", "ai_stamp")
    assert [(extra.path, extra.sites) for extra in result.also] == [(head, ("history[1].by",))]
    record = _read(head)
    assert [h["by"] for h in record["history"]] == [None, SID]
    assert record["session_id"] == PEER and record["ai_stamp"] == KEPT_STAMP


def test_a_reopened_question_ticket_is_stamped_and_what_it_displaced_is_not(state):
    _write(state, "determinations", _determination(DID, EARLIER, history=[
        {"kind": "withdrawal", "at": AT, "by": None, "reason": "r"}]))
    # The displaced claim carries the act's time and a null holder, so only the walk's
    # refusal to enter `displaced` keeps it as written.
    displaced = {"close": {"by": "holder", "at": EARLIER, "word": "done", "citations": []},
                 "claim": {"session_id": None, "at": AT}}
    ticket = _write(state, "tickets", _ticket(kind="question", history=[
        {"kind": "reopen", "at": AT, "by": None, "reason": "r", "displaced": displaced}]))

    result = rs.stamp_record(state, DID, AT, SID, also=(TID,))

    assert result.sites == ("history[0].by",)
    assert [extra.sites for extra in result.also] == [("history[0].by",)]
    entry = _read(ticket)["history"][0]
    assert entry["by"] == SID and entry["displaced"] == displaced


def test_a_ticket_the_withdrawal_opened_has_nothing_to_stamp(state):
    _write(state, "determinations", _determination(DID, EARLIER, history=[
        {"kind": "withdrawal", "at": AT, "by": None, "reason": "r"}]))
    ticket = _write(state, "tickets", _ticket(kind="question", opened_at=AT,
                                              opened_by="withdrawal_writer"))
    before = ticket.read_bytes()

    result = rs.stamp_record(state, DID, AT, SID, also=(TID,))

    assert [extra.sites for extra in result.also] == [()]
    assert ticket.read_bytes() == before


def test_one_record_lock_hold_covers_every_record(state, monkeypatch):
    _write(state, "determinations", _determination(NEW, AT))
    for did in (DID, "d-0000000000aa"):
        _write(state, "determinations", _determination(did, EARLIER, history=[
            {"kind": "supersession", "at": AT, "by": None, "reason": "r",
             "superseded_by": NEW}]))
    takes = []
    real = rs.record_lock

    def counting(state_dir):
        takes.append(state_dir)
        return real(state_dir)

    monkeypatch.setattr(rs, "record_lock", counting)

    result = rs.stamp_record(state, NEW, AT, SID, also=(DID, "d-0000000000aa"))

    assert takes == [state]
    assert [extra.sites for extra in result.also] == [("history[0].by",)] * 2


def test_an_extra_record_that_cannot_be_read_is_named_and_the_primary_still_stamped(state):
    primary = _write(state, "determinations", _determination(NEW, AT))

    result = rs.stamp_record(state, NEW, AT, SID, also=(DID, "d-xyz"))

    assert result.sites == ("session_id",)
    assert _read(primary)["session_id"] == SID
    assert result.also == ()
    assert [record_id for record_id, _why in result.skipped] == [DID, "d-xyz"]
    assert result.skipped[0][1].startswith(f"no determination {DID} at ")
    assert "not a record id" in result.skipped[1][1]


@pytest.mark.parametrize("linked", ["folder", "record"])
@pytest.mark.parametrize("record_id, kind", [(TID, "ticket"), (DID, "determination")])
def test_a_record_behind_a_link_that_leads_nowhere_is_unreadable(state, record_id, kind, linked):
    """It is not missing: the record may be whole where the link used to lead."""
    _write(state, "determinations", _determination(NEW, AT))
    folder = state / f"{kind}s"
    if linked == "folder":
        link = folder
        if folder.exists():
            folder.rename(state / "kept")
    else:
        folder.mkdir(exist_ok=True)
        link = folder / f"{record_id}.yaml"
    link.symlink_to(state / "gone")

    with pytest.raises(rs.RecordStampError) as refused:
        rs.stamp_record(state, record_id, AT, SID)

    why = f"{kind} {record_id} is unreadable: FileNotFoundError: [Errno 2] "
    assert str(refused.value).startswith(why)


def test_a_record_missing_from_a_linked_folder_is_missing(state):
    (state / "kept").mkdir()
    (state / "tickets").symlink_to(state / "kept")
    with pytest.raises(rs.RecordStampError, match=f"^no ticket {TID} at "):
        rs.stamp_record(state, TID, AT, SID)


def test_a_state_folder_link_that_leads_nowhere_is_not_a_missing_record(tmp_path):
    folder = tmp_path / ".panther-ivy"
    folder.symlink_to(tmp_path / "gone")
    with pytest.raises(rs.RecordStampError) as refused:
        rs.stamp_record(folder, TID, AT, SID)
    assert str(refused.value).startswith(f"the record lock of {folder} cannot be taken: ")
    assert not folder.exists()


def _closed(folder, act):
    """Run *act* while *folder* may not be written."""
    folder.chmod(0o555)
    try:
        return act()
    finally:
        folder.chmod(0o755)


@pytest.mark.parametrize("closed", ["state", "tickets"])
def test_a_record_it_cannot_write_is_not_stamped_and_says_why(state, closed):
    """Refused at the lock beside the records, or at the record's own write."""
    path = _write(state, "tickets", _ticket(claim={"session_id": None, "at": AT}))
    before = path.read_bytes()
    folder = state if closed == "state" else path.parent

    with pytest.raises(rs.RecordStampError) as refused:
        _closed(folder, lambda: rs.stamp_record(state, TID, AT, SID))

    said = {
        "state": f"the record lock of {state} cannot be taken: PermissionError: ",
        "tickets": f"ticket {TID} cannot be written: PermissionError: ",
    }
    assert str(refused.value).startswith(said[closed])
    assert path.read_bytes() == before


def test_another_record_it_cannot_write_does_not_hold_the_acts_own_back(state):
    own = _write(state, "determinations", _determination(DID, AT))
    other = _write(state, "tickets", _ticket(claim={"session_id": None, "at": AT}))

    result = _closed(other.parent, lambda: rs.stamp_record(state, DID, AT, SID, also=[TID]))

    assert _read(own)["session_id"] == SID
    ((skipped, why),) = result.skipped
    assert skipped == TID
    assert why.startswith(f"ticket {TID} cannot be written: PermissionError: ")
