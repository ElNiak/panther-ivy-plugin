"""The question recorder turns a framed answer into a determination, and an open one into a ticket.

``record/askuserquestion.py`` reads the framing an asker attached in ``metadata.source``. Each
framed question the user answered becomes a determination decided by the user, with its pointer
row; "Leave open", or no answer, opens a question ticket instead; a question that names
determinations supersedes, withdraws or corrects them. An unframed question makes nothing. These
tests run the hook end to end, as the runtime does.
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
SCRIPT = PLUGIN_ROOT / "hooks" / "scripts" / "record" / "askuserquestion.py"
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.workflow_state import (  # noqa: E402
    record_writer,
    stamp_workflow_session,
)
from tests._active_workflow import seed_active_workflow  # noqa: E402
from tests._hook_run import run_hook_script  # noqa: E402

SESSION = "framed-test-1"
CALL = "toolu_framed_01"
SUBJECT = {"kind": "requirement_tag", "value": "rfc4271:6.8"}
COLLISION = {
    "question": "Which connection should the model keep on an OPEN collision?",
    "header": "Collision",
    "multiSelect": False,
    "options": [
        {"label": "Higher BGP Identifier (Recommended)", "description": "as the RFC says"},
        {"label": "Newer connection", "description": "what the model does today"},
        {"label": "Leave open", "description": "decide nothing now"},
    ],
}
FILLER = {
    "question": "Pick either.",
    "header": "Filler",
    "multiSelect": False,
    "options": [{"label": "A", "description": "a"}, {"label": "B", "description": "b"}],
}


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "protocol-testing" / "bgp" / ".panther-ivy").mkdir(parents=True)
    # For this process too, not only the hook's: a record seeded in-process must land in
    # this tree, never in the checkout the tests run from.
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
    return tmp_path


@pytest.fixture
def transcript(tmp_path: Path) -> Path:
    path = tmp_path / "transcript.jsonl"
    row = {
        "type": "assistant",
        "version": "2.1.300",
        "message": {
            "role": "assistant",
            "model": "claude-opus-5-5",
            "content": [{"type": "tool_use", "id": CALL, "name": "AskUserQuestion", "input": {}}],
            "usage": {"input_tokens": 1},
        },
    }
    path.write_text(json.dumps({"type": "user", "message": {"content": "go"}}) + "\n" + json.dumps(row) + "\n")
    return path


def _framing(*entries: dict) -> str:
    return json.dumps({"framing_version": 1, "questions": list(entries)})


def _entry(**keys) -> dict:
    entry = {"index": 0, "subject": SUBJECT, "home": "bgp"}
    entry.update(keys)
    return entry


def _payload(questions, answers, source, *, transcript=None, annotations=None) -> dict:
    tool_input: dict = {"questions": questions, "answers": answers, "metadata": {"source": source}}
    tool_response: dict = {"questions": questions, "answers": answers}
    if annotations is not None:
        tool_input["annotations"] = annotations
        tool_response["annotations"] = annotations
    payload = {
        "tool_name": "AskUserQuestion",
        "session_id": SESSION,
        "tool_use_id": CALL,
        "tool_input": tool_input,
        "tool_response": tool_response,
    }
    if transcript is not None:
        payload["transcript_path"] = str(transcript)
    return payload


def _run(run_hook, workspace: Path, payload: dict) -> dict:
    return run_hook(SCRIPT, payload, env={"IVY_WORKSPACE_ROOT": str(workspace)}, cwd=workspace)


def _state(workspace: Path, home: str = "bgp") -> Path:
    return workspace / "protocol-testing" / home / ".panther-ivy"


def _records(workspace: Path, directory: str, home: str = "bgp") -> list[dict]:
    return [yaml.safe_load(p.read_text()) for p in sorted((_state(workspace, home) / directory).glob("*.yaml"))]


def _journal(workspace: Path, home: str = "bgp") -> list[dict]:
    path = _state(workspace, home) / "workflow-journal.yaml"
    return (yaml.safe_load(path.read_text()) if path.exists() else None) or []


def _question_row(tmp_path: Path) -> dict:
    path = tmp_path / "observability" / "sessions" / SESSION / "questions.jsonl"
    (row,) = [json.loads(line) for line in path.read_text().splitlines()]
    return row


def _context(out: dict) -> str:
    return out.get("hookSpecificOutput", {}).get("additionalContext", "")


class TestADeterminationIsWritten:
    def test_a_framed_answer_is_the_users_determination(self, run_hook, workspace, transcript, tmp_path):
        payload = _payload(
            [COLLISION, FILLER],
            {COLLISION["question"]: "Higher BGP Identifier (Recommended)", FILLER["question"]: "A"},
            _framing(_entry(open_discrepancy="the model keeps the newer one")),
            transcript=transcript,
            annotations={COLLISION["question"]: {"notes": "the RFC is explicit"}},
        )
        out = _run(run_hook, workspace, payload)

        (record,) = _records(workspace, "determinations")
        row = _question_row(tmp_path)
        assert record["decider"] == "user"
        assert record["session_id"] == SESSION
        assert record["question"] == COLLISION["question"]
        # The card's suffix is the mark, kept on the alternative: the answer reads as its text.
        assert record["answer"] == "Higher BGP Identifier"
        assert record["alternatives"] == [
            {"text": "Higher BGP Identifier", "argument": "as the RFC says", "recommended": True},
            {"text": "Newer connection", "argument": "what the model does today"},
            {"text": "Leave open", "argument": "decide nothing now"},
        ]
        assert record["rationale"] == "the RFC is explicit"
        assert "own_answer" not in record
        assert record["open_discrepancy"] == "the model keeps the newer one"
        assert record["question_record_id"] == row["id"]
        assert record["subject"] == SUBJECT
        assert record["ai_stamp"]["models"] == ["claude-opus-5-5"]
        assert record["ai_stamp"]["claude_code_version"] == "2.1.300"
        assert record["source_stamp"] == {"commit": None, "path": None, "dirty": None}

        decisions = [r for r in _journal(workspace) if r["type"] == "decision"]
        assert [r["payload"] for r in decisions] == [
            {"summary": "Collision: Higher BGP Identifier", "determination_id": record["id"]}
        ]
        assert decisions[0]["session_id"] == SESSION

        msg = out["systemMessage"]
        assert f"question 1: determination {record['id']} in bgp" in msg, msg
        assert "the subject 'rfc4271:6.8' names no file" in msg, "the stamp's gap is on the line"
        assert record["id"] in _context(out), "the model hears the id it will cite"

    def test_a_framing_summary_is_the_pointer_rows_gist(self, run_hook, workspace):
        payload = _payload(
            [COLLISION], {COLLISION["question"]: "Newer connection"},
            _framing(_entry(summary="OPEN collision: keep the newer one")),
        )
        _run(run_hook, workspace, payload)
        (row,) = [r for r in _journal(workspace) if r["type"] == "decision"]
        assert row["payload"]["summary"] == "OPEN collision: keep the newer one"

    def test_an_answer_typed_by_the_user_is_kept_as_their_own(self, run_hook, workspace):
        payload = _payload([COLLISION], {COLLISION["question"]: "Neither, ask the WG"}, _framing(_entry()))
        _run(run_hook, workspace, payload)
        (record,) = _records(workspace, "determinations")
        assert record["own_answer"] == "Neither, ask the WG"
        assert record["rationale"] == "not given"

    def test_only_a_picked_options_suffix_is_dropped_never_typed_text(self, run_hook, workspace):
        question = dict(COLLISION, multiSelect=True)
        answer = "Newer connection, Higher BGP Identifier (Recommended), mine (Recommended)"
        _run(run_hook, workspace, _payload([question], {question["question"]: answer}, _framing(_entry())))
        (record,) = _records(workspace, "determinations")
        assert record["answer"] == "Newer connection, Higher BGP Identifier, mine (Recommended)"
        assert record["own_answer"] == "mine (Recommended)"

    def test_a_multi_select_answer_is_kept_whole(self, run_hook, workspace):
        question = dict(FILLER, multiSelect=True, options=FILLER["options"] + [{"label": "C, D", "description": "cd"}])
        payload = _payload([question], {question["question"]: "A, C, D, mine"}, _framing(_entry()))
        _run(run_hook, workspace, payload)
        (record,) = _records(workspace, "determinations")
        assert record["answer"] == "A, C, D, mine"
        assert record["own_answer"] == "mine"

    def test_the_home_the_session_owns_when_none_is_named(self, run_hook, workspace):
        bgp = workspace / "protocol-testing" / "bgp"
        seed_active_workflow(str(bgp), "refine", "4")
        stamp_workflow_session(str(bgp), SESSION)
        entry = _entry()
        del entry["home"]
        _run(run_hook, workspace, _payload([COLLISION], {COLLISION["question"]: "Newer connection"}, _framing(entry)))
        (record,) = _records(workspace, "determinations")
        assert (record["workflow"], record["phase"]) == ("refine", "4")

    def test_gaps_open_question_tickets(self, run_hook, workspace):
        payload = _payload(
            [COLLISION], {COLLISION["question"]: "Newer connection"},
            _framing(_entry(gaps=["the tie-break is unspecified"])),
        )
        _run(run_hook, workspace, payload)
        (record,) = _records(workspace, "determinations")
        (ticket,) = _records(workspace, "tickets")
        assert ticket["opened_by"] == "determination_writer"
        assert ticket["opener"] == {"kind": "determination", "home": "bgp", "id": record["id"]}


class TestTheRecommendedMark:
    def test_a_framing_that_disagrees_with_the_card_is_overruled_and_named(self, run_hook, workspace):
        payload = _payload(
            [COLLISION], {COLLISION["question"]: "Newer connection"},
            _framing(_entry(recommended="Newer connection")),
        )
        out = _run(run_hook, workspace, payload)
        (record,) = _records(workspace, "determinations")
        assert [a.get("recommended", False) for a in record["alternatives"]] == [True, False, False]
        assert "the card marks 'Higher BGP Identifier' recommended; the framing's 'Newer connection' is not kept" in out["systemMessage"]

    def test_a_mark_only_the_framing_gives_is_kept_and_named(self, run_hook, workspace):
        payload = _payload([FILLER], {FILLER["question"]: "B"}, _framing(_entry(recommended="A")))
        out = _run(run_hook, workspace, payload)
        (record,) = _records(workspace, "determinations")
        assert [a.get("recommended", False) for a in record["alternatives"]] == [True, False]
        assert "'A' is marked recommended from the framing; the user did not see the mark" in out["systemMessage"]


class TestAQuestionLeftOpen:
    def test_leave_open_opens_a_question_ticket_and_no_determination(self, run_hook, workspace, tmp_path):
        payload = _payload(
            [COLLISION], {COLLISION["question"]: "Leave open"}, _framing(_entry(leave_open="Leave open"))
        )
        out = _run(run_hook, workspace, payload)
        assert _records(workspace, "determinations") == []
        (ticket,) = _records(workspace, "tickets")
        assert ticket["kind"] == "question"
        assert ticket["text"] == COLLISION["question"]
        assert ticket["opened_by"] == "question_recorder"
        assert ticket["opener"] == {"kind": "question_record", "row_id": _question_row(tmp_path)["id"], "log": SESSION}
        assert ticket["subject"] == SUBJECT
        (row,) = [r for r in _journal(workspace) if r["type"] == "ticket_opened"]
        assert row["payload"]["by"] == "question_recorder"
        assert [r for r in _journal(workspace) if r["type"] == "decision"] == []
        assert f"question 1: left open, question ticket {ticket['id']} in bgp" in out["systemMessage"]
        assert ticket["id"] in _context(out)

    def test_leave_open_among_other_picks_still_opens_the_ticket(self, run_hook, workspace):
        question = dict(COLLISION, multiSelect=True)
        payload = _payload(
            [question], {question["question"]: "Newer connection, Leave open"},
            _framing(_entry(leave_open="Leave open")),
        )
        out = _run(run_hook, workspace, payload)
        assert _records(workspace, "determinations") == []
        assert len(_records(workspace, "tickets")) == 1
        assert "beside 'Newer connection'" in out["systemMessage"]

    def test_an_unanswered_framed_question_opens_a_ticket(self, run_hook, workspace):
        payload = _payload([FILLER, COLLISION], {FILLER["question"]: "A"}, _framing(_entry(index=1)))
        out = _run(run_hook, workspace, payload)
        assert _records(workspace, "determinations") == []
        (ticket,) = _records(workspace, "tickets")
        assert f"question 2: unanswered, question ticket {ticket['id']} in bgp" in out["systemMessage"]


class TestNothingIsWritten:
    def test_an_unframed_call_writes_only_its_row(self, run_hook, workspace, tmp_path):
        payload = _payload([COLLISION], {COLLISION["question"]: "Newer connection"}, None)
        del payload["tool_input"]["metadata"]
        out = _run(run_hook, workspace, payload)
        assert not _state(workspace).joinpath("determinations").exists()
        assert out["systemMessage"].startswith("[ivy-question] recorded 1 question(s), 1 answer(s) to ")
        assert (
            "unframed: the answer carried no metadata, no input was kept at PreToolUse, and the hook input "
            "names no transcript row"
        ) in out["systemMessage"]
        assert _context(out) == ""
        assert _question_row(tmp_path)

    @pytest.mark.parametrize(
        ("metadata", "said"),
        [
            ("a string", "framing not read: metadata is a str, not an object"),
            ({"other": "x"}, "framing not read: metadata carries no source"),
        ],
        ids=["not-an-object", "no-source"],
    )
    def test_metadata_that_cannot_carry_a_framing_is_named(self, run_hook, workspace, metadata, said):
        payload = _payload([COLLISION], {COLLISION["question"]: "Newer connection"}, None)
        payload["tool_input"]["metadata"] = metadata
        out = _run(run_hook, workspace, payload)
        assert said in out["systemMessage"], out["systemMessage"]
        assert said in _context(out)
        assert not _state(workspace).joinpath("determinations").exists()

    def test_an_unknown_framing_version_frames_nothing_and_says_so(self, run_hook, workspace):
        source = json.dumps({"framing_version": 2, "questions": [_entry()]})
        out = _run(run_hook, workspace, _payload([COLLISION], {COLLISION["question"]: "Newer connection"}, source))
        assert not _state(workspace).joinpath("determinations").exists()
        assert "framing not read: unknown framing version: 2" in out["systemMessage"]
        assert "unknown framing version: 2" in _context(out), "the asker hears its framing failed"

    def test_a_malformed_entry_is_named_and_the_other_still_writes(self, run_hook, workspace):
        payload = _payload(
            [COLLISION, FILLER],
            {COLLISION["question"]: "Newer connection", FILLER["question"]: "A"},
            _framing(_entry(subject={"kind": "rfc", "value": "x"}), _entry(index=1)),
        )
        out = _run(run_hook, workspace, payload)
        (record,) = _records(workspace, "determinations")
        assert record["question"] == FILLER["question"]
        assert "question 1 not framed: 'subject' kind must be one of" in out["systemMessage"]

    def test_a_home_that_does_not_exist_skips_the_question(self, run_hook, workspace):
        payload = _payload([COLLISION], {COLLISION["question"]: "Newer connection"}, _framing(_entry(home="quic")))
        out = _run(run_hook, workspace, payload)
        assert not _state(workspace).joinpath("determinations").exists()
        assert "question 1 not recorded: the home 'quic' is not a protocol under protocol-testing/" in out["systemMessage"]

    def test_no_home_named_and_none_owned_skips_the_question(self, run_hook, workspace):
        entry = _entry()
        del entry["home"]
        out = _run(run_hook, workspace, _payload([COLLISION], {COLLISION["question"]: "Newer connection"}, _framing(entry)))
        assert "question 1 not recorded: no home is named and this session owns no workflow flag" in out["systemMessage"]

    def test_a_question_row_that_could_not_be_written_writes_no_determination(self, run_hook, workspace, tmp_path):
        blocked = tmp_path / "observability" / "sessions" / SESSION / "questions.jsonl"
        blocked.mkdir(parents=True)
        payload = _payload([COLLISION], {COLLISION["question"]: "Newer connection"}, _framing(_entry()))
        out = _run(run_hook, workspace, payload)
        assert "JSONL write FAILED" in out["systemMessage"]
        assert not _state(workspace).joinpath("determinations").exists()


#: A question as a remote client sends it back: rebuilt from what it rendered, without
#: ``multiSelect``. The rebuilt input carries no ``metadata`` and no annotations.
REBUILT = {key: COLLISION[key] for key in ("header", "options", "question")}
PICKED = {COLLISION["question"]: "Higher BGP Identifier (Recommended)"}


def _remote(answers: dict, *, transcript: Path | None = None) -> dict:
    payload = {
        "tool_name": "AskUserQuestion",
        "session_id": SESSION,
        "tool_use_id": CALL,
        "tool_input": {"answers": answers, "questions": [REBUILT]},
        "tool_response": {"questions": [REBUILT], "answers": answers},
    }
    if transcript is not None:
        payload["transcript_path"] = str(transcript)
    return payload


def _issued(tmp_path: Path, call_input: dict | None) -> Path:
    """A transcript holding the turn's prompt and, unless ``None``, the call's issuing row."""
    rows = [{"type": "user", "message": {"content": "go"}}]
    if call_input is not None:
        rows.append(
            {
                "type": "assistant",
                "version": "2.1.303",
                "message": {
                    "role": "assistant",
                    "model": "claude-opus-5-5",
                    "content": [{"type": "tool_use", "id": CALL, "name": "AskUserQuestion", "input": call_input}],
                },
            }
        )
    path = tmp_path / "issued.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


class TestARemoteAnswer:
    """An answer given through a remote client arrives without the call's ``metadata``.

    The call's own row in the transcript, written when the call was issued, still holds it, so
    the recorder reads the framing from there and says so; when it cannot, the line says why.
    """

    def test_the_framing_is_read_from_the_calls_transcript_row(self, run_hook, workspace, tmp_path):
        issued = {"questions": [COLLISION], "metadata": {"source": _framing(_entry())}}
        out = _run(run_hook, workspace, _remote(PICKED, transcript=_issued(tmp_path, issued)))

        (record,) = _records(workspace, "determinations")
        assert record["decider"] == "user"
        assert record["answer"] == "Higher BGP Identifier"
        assert record["question_record_id"] == _question_row(tmp_path)["id"]
        assert record["ai_stamp"]["models"] == ["claude-opus-5-5"]
        msg = out["systemMessage"]
        assert (
            "; framing read from the call's transcript row: the answer arrived without metadata; "
            f"no input was kept at PreToolUse; question 1: determination {record['id']} in bgp"
        ) in msg, msg
        assert "framing read from the call's transcript row" in _context(out)
        assert record["id"] in _context(out)

    def test_a_row_without_metadata_leaves_the_call_unframed_and_says_so(self, run_hook, workspace, tmp_path):
        out = _run(run_hook, workspace, _remote(PICKED, transcript=_issued(tmp_path, {"questions": [COLLISION]})))
        assert not _state(workspace).joinpath("determinations").exists()
        assert (
            "unframed: the call carried no metadata, nor does its transcript row; no input was kept at PreToolUse"
        ) in out["systemMessage"], out["systemMessage"]
        assert _context(out) == ""

    def test_a_row_not_found_within_the_wait_is_named(self, run_hook, workspace, tmp_path):
        out = _run(run_hook, workspace, _remote(PICKED, transcript=_issued(tmp_path, None)))
        assert not _state(workspace).joinpath("determinations").exists()
        assert (
            "unframed: the answer carried no metadata, no input was kept at PreToolUse, and the call's "
            "transcript row was not found within 1.0 s"
        ) in out["systemMessage"], out["systemMessage"]
        assert _context(out) == ""

    def test_a_payload_naming_no_transcript_is_named(self, run_hook, workspace):
        out = _run(run_hook, workspace, _remote(PICKED))
        assert not _state(workspace).joinpath("determinations").exists()
        assert (
            "unframed: the answer carried no metadata, no input was kept at PreToolUse, and the hook input "
            "names no transcript row to read"
        ) in out["systemMessage"]

    @pytest.mark.parametrize("metadata", ["a string", None], ids=["malformed", "null"])
    def test_metadata_that_is_present_is_never_replaced_from_the_row(self, run_hook, workspace, tmp_path, metadata):
        issued = {"questions": [COLLISION], "metadata": {"source": _framing(_entry())}}
        payload = _remote(PICKED, transcript=_issued(tmp_path, issued))
        payload["tool_input"]["metadata"] = metadata
        out = _run(run_hook, workspace, payload)
        assert not _state(workspace).joinpath("determinations").exists()
        assert "transcript row" not in out["systemMessage"], out["systemMessage"]
        if metadata is not None:
            assert "framing not read: metadata is a str, not an object" in out["systemMessage"]


#: Where the PreToolUse run keeps a call's input as issued: the side-state slot ``ISSUED_QUESTIONS``,
#: one file per call in the session's Session folder, named by the call's ``tool_use_id``.
def _kept(tmp_path: Path, call: str = CALL) -> Path:
    return tmp_path / "observability" / "sessions" / SESSION / "issued-questions" / call


def _pre(tool_input: dict, **overrides) -> dict:
    payload = {
        "hook_event_name": "PreToolUse",
        "tool_name": "AskUserQuestion",
        "session_id": SESSION,
        "tool_use_id": CALL,
        "tool_input": tool_input,
    }
    payload.update(overrides)
    return {key: value for key, value in payload.items() if value is not None}


def _run_pre(workspace: Path, payload: dict) -> dict:
    return run_hook_script(
        SCRIPT, payload, argv=["--event", "PreToolUse"],
        env={"IVY_WORKSPACE_ROOT": str(workspace)}, cwd=workspace, timeout=30,
    )


FRAMED_INPUT = {"questions": [COLLISION], "metadata": {"source": _framing(_entry())}}


class TestAnInputKeptAtPreToolUse:
    """The recorder keeps every question call's input as issued, at PreToolUse, by its call id.

    A remote client hands the answer back without ``metadata``, and the call's transcript row is
    not always on disk when PostToolUse runs. What a PreToolUse hook writes is on disk before the
    tool runs, so the recorder reads that first and the transcript row second.
    """

    def test_the_issued_input_is_kept_under_the_call_id(self, workspace, tmp_path):
        out = _run_pre(workspace, _pre(dict(FRAMED_INPUT)))

        assert json.loads(_kept(tmp_path).read_text()) == FRAMED_INPUT
        assert out["systemMessage"] == (
            f"[ivy-question] recorded 1 issued call input ({CALL}) to side-state slot ISSUED_QUESTIONS"
        )
        decision = out.get("hookSpecificOutput", {})
        assert "permissionDecision" not in decision, "the hook never decides whether the question is asked"
        assert "additionalContext" not in decision

    @pytest.mark.parametrize(("metadata", "kept"), [("absent", {}), (None, {"metadata": None})], ids=["absent", "null"])
    def test_metadata_is_kept_as_issued(self, workspace, tmp_path, metadata, kept):
        tool_input: dict = {"questions": [COLLISION]}
        if metadata != "absent":
            tool_input["metadata"] = metadata
        _run_pre(workspace, _pre(tool_input))
        assert json.loads(_kept(tmp_path).read_text()) == {"questions": [COLLISION], **kept}

    @pytest.mark.parametrize(
        ("overrides", "why"),
        [
            ({"session_id": None}, "the hook input names no session"),
            ({"tool_use_id": None}, "the hook input names no call id"),
        ],
        ids=["no-session", "no-call-id"],
    )
    def test_a_payload_missing_its_keys_keeps_nothing_and_says_why(self, workspace, tmp_path, overrides, why):
        out = _run_pre(workspace, _pre(dict(FRAMED_INPUT), **overrides))
        # A sessionless run's line is led by the outcome record's own warning; the line is the end.
        assert out["systemMessage"].endswith(f"[ivy-question] issued call input not recorded ({why})"), out
        assert "recorded 1 issued call input" not in out["systemMessage"]
        assert not list((tmp_path / "observability").rglob("issued-questions"))

    def test_a_write_the_store_refuses_is_not_called_recorded(self, workspace, tmp_path):
        blocked = _kept(tmp_path).parent
        blocked.parent.mkdir(parents=True)
        blocked.write_text("a file where the slot's directory goes")
        out = _run_pre(workspace, _pre(dict(FRAMED_INPUT)))
        assert "[ivy-question] issued call input not recorded (the store refused the write)" in out["systemMessage"]

    def test_another_tool_is_a_noop(self, workspace, tmp_path):
        out = _run_pre(workspace, _pre({"command": "ls"}, tool_name="Bash"))
        assert out["systemMessage"].startswith("[ivy-noop]")
        assert not list((tmp_path / "observability").rglob("issued-questions"))

    def test_a_remote_answer_is_framed_from_the_kept_input(self, run_hook, workspace, tmp_path):
        _run_pre(workspace, _pre(dict(FRAMED_INPUT)))
        out = _run(run_hook, workspace, _remote(PICKED))

        (record,) = _records(workspace, "determinations")
        assert record["decider"] == "user"
        assert record["answer"] == "Higher BGP Identifier"
        msg = out["systemMessage"]
        assert (
            "; framing read from the call as issued, kept at PreToolUse: the answer arrived without metadata; "
            f"question 1: determination {record['id']} in bgp"
        ) in msg, msg
        assert "transcript row" not in msg
        assert "kept at PreToolUse" in _context(out)

    def test_the_kept_input_is_read_before_the_transcript_row(self, run_hook, workspace, tmp_path):
        _run_pre(workspace, _pre(dict(FRAMED_INPUT)))
        out = _run(run_hook, workspace, _remote(PICKED, transcript=_issued(tmp_path, {"questions": [COLLISION]})))
        assert len(_records(workspace, "determinations")) == 1
        assert "framing read from the call as issued, kept at PreToolUse" in out["systemMessage"]
        assert "transcript row" not in out["systemMessage"]

    def test_a_kept_input_without_metadata_leaves_the_call_unframed_and_reads_no_row(
        self, run_hook, workspace, tmp_path
    ):
        _run_pre(workspace, _pre({"questions": [COLLISION]}))
        out = _run(run_hook, workspace, _remote(PICKED, transcript=_issued(tmp_path, FRAMED_INPUT)))
        assert not _state(workspace).joinpath("determinations").exists()
        msg = out["systemMessage"]
        assert msg.endswith("; unframed: the call carried no metadata"), msg
        assert _context(out) == ""

    @pytest.mark.parametrize("kept", ["not json {", "[1, 2]"], ids=["not-json", "not-an-object"])
    def test_an_unreadable_kept_input_is_named_and_the_row_is_read(self, run_hook, workspace, tmp_path, kept):
        _kept(tmp_path).parent.mkdir(parents=True)
        _kept(tmp_path).write_text(kept)
        out = _run(run_hook, workspace, _remote(PICKED, transcript=_issued(tmp_path, FRAMED_INPUT)))
        (record,) = _records(workspace, "determinations")
        assert (
            "; framing read from the call's transcript row: the answer arrived without metadata; "
            f"the input kept at PreToolUse could not be read; question 1: determination {record['id']} in bgp"
        ) in out["systemMessage"], out["systemMessage"]

    def test_an_unreadable_kept_input_and_no_row_say_both(self, run_hook, workspace, tmp_path):
        _kept(tmp_path).parent.mkdir(parents=True)
        _kept(tmp_path).write_text("not json {")
        out = _run(run_hook, workspace, _remote(PICKED, transcript=_issued(tmp_path, None)))
        assert (
            "unframed: the answer carried no metadata, the input kept at PreToolUse could not be read, and "
            "the call's transcript row was not found within 1.0 s"
        ) in out["systemMessage"], out["systemMessage"]

    @pytest.mark.parametrize("metadata", ["a string", None], ids=["malformed", "null"])
    def test_metadata_that_is_present_is_never_replaced_from_the_kept_input(
        self, run_hook, workspace, tmp_path, metadata
    ):
        _run_pre(workspace, _pre(dict(FRAMED_INPUT)))
        payload = _remote(PICKED)
        payload["tool_input"]["metadata"] = metadata
        out = _run(run_hook, workspace, payload)
        assert not _state(workspace).joinpath("determinations").exists()
        assert "kept at PreToolUse" not in out["systemMessage"], out["systemMessage"]

    def test_the_kept_input_outlives_the_answer(self, run_hook, workspace, tmp_path):
        _run_pre(workspace, _pre(dict(FRAMED_INPUT)))
        _run(run_hook, workspace, _remote(PICKED))
        assert json.loads(_kept(tmp_path).read_text()) == FRAMED_INPUT

    def test_a_local_answer_is_framed_from_its_own_metadata(self, run_hook, workspace, tmp_path):
        _run_pre(workspace, _pre({"questions": [COLLISION]}))
        out = _run(run_hook, workspace, _payload([COLLISION], PICKED, _framing(_entry())))
        assert len(_records(workspace, "determinations")) == 1
        assert "kept at PreToolUse" not in out["systemMessage"]


def test_the_issued_input_is_kept_at_pretooluse_within_five_seconds():
    hooks = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text())["hooks"]
    registrations = [
        (group.get("matcher"), hook["timeout"])
        for group in hooks.get("PreToolUse", [])
        for hook in group["hooks"]
        if hook["command"].endswith('record/askuserquestion.py" --event PreToolUse')
    ]
    assert registrations == [("AskUserQuestion", 5)]


class TestCitations:
    def test_a_malformed_citation_is_dropped_and_the_determination_written(self, run_hook, workspace):
        citations = [
            {"kind": "file", "pointer": {"path": "protocol-testing/bgp/x.ivy"}},
            {"kind": "certification_check", "pointer": {}},
        ]
        payload = _payload(
            [COLLISION], {COLLISION["question"]: "Newer connection"}, _framing(_entry(citations=citations))
        )
        out = _run(run_hook, workspace, payload)
        (record,) = _records(workspace, "determinations")
        assert [c["kind"] for c in record["citations"]] == ["file"]
        assert record["citations"][0]["attached_by"] == SESSION
        assert "question 1: citation 2 dropped: a certification_check citation's pointer is the check" in out["systemMessage"]

    def _history_row(self, workspace: Path) -> str:
        row = {"id": "49782129053e", "questions": [COLLISION], "answers": {COLLISION["question"]: "Newer connection"}}
        (_state(workspace) / "askuserquestion-log.jsonl").write_text(json.dumps(row) + "\n")
        return row["id"]

    def test_a_faithful_reask_cites_the_old_row(self, run_hook, workspace):
        row_id = self._history_row(workspace)
        reask = dict(COLLISION, question="You ruled this before; confirm?")
        payload = _payload(
            [reask], {reask["question"]: "Higher BGP Identifier (Recommended)"},
            _framing(_entry(reask={"row_id": row_id, "home": "bgp"})),
        )
        _run(run_hook, workspace, payload)
        (record,) = _records(workspace, "determinations")
        assert [(c["kind"], c["pointer"]) for c in record["citations"]] == [
            ("question_record", {"row_id": row_id, "home": "bgp"})
        ]

    def test_an_altered_reask_loses_the_citation_not_the_determination(self, run_hook, workspace):
        row_id = self._history_row(workspace)
        altered = dict(COLLISION, options=[dict(o) for o in COLLISION["options"]])
        altered["options"][1]["description"] = "a new argument"
        payload = _payload(
            [altered], {altered["question"]: "Newer connection"},
            _framing(_entry(reask={"row_id": row_id, "home": "bgp"})),
        )
        out = _run(run_hook, workspace, payload)
        (record,) = _records(workspace, "determinations")
        assert record["citations"] == []
        assert (
            f"question 1: the re-ask's citation of row {row_id} refused: it does not reproduce "
            "a question of that row" in out["systemMessage"]
        )


def _seed(workspace: Path, decider: str = "user", **fields) -> str:
    home = record_writer.resolve_home("bgp", SESSION)
    assert isinstance(home, record_writer.Home)
    with record_writer.record_hold(home, session_id="earlier") as hold:
        written = record_writer.write_determination(
            hold, decider=decider, question="Old?", alternatives=[], answer="old",
            rationale="not given", subject=SUBJECT, citations=[], ai_stamp=None,
            source_stamp={"commit": None, "path": None, "dirty": None}, summary="old", **fields,
        )
    return written.determination_id


AMEND = {
    "question": "Your earlier ruling: keep it, replace it, or take it back?",
    "header": "Amend",
    "multiSelect": False,
    "options": [
        {"label": "Higher BGP Identifier", "description": "replace it"},
        {"label": "Withdraw it", "description": "take it back"},
        {"label": "Leave open", "description": "change nothing"},
    ],
}


class TestAmendments:
    def test_an_answer_supersedes_the_named_head(self, run_hook, workspace):
        old = _seed(workspace, decider="model")
        payload = _payload(
            [AMEND], {AMEND["question"]: "Higher BGP Identifier"},
            _framing(_entry(supersedes=[old], withdraw="Withdraw it", leave_open="Leave open")),
        )
        out = _run(run_hook, workspace, payload)
        records = {r["id"]: r for r in _records(workspace, "determinations")}
        (new_id,) = set(records) - {old}
        (entry,) = records[old]["history"]
        assert entry["kind"] == "supersession" and entry["superseded_by"] == new_id
        assert entry["by"] == "user"
        assert entry["citations"][0]["pointer"]["log"] == SESSION
        assert f"question 1: determination {new_id} in bgp, superseding {old}" in out["systemMessage"]

    def test_the_withdraw_option_withdraws_and_reopens_the_question(self, run_hook, workspace):
        old = _seed(workspace)
        payload = _payload(
            [AMEND], {AMEND["question"]: "Withdraw it"},
            _framing(_entry(supersedes=[old], withdraw="Withdraw it")),
        )
        out = _run(run_hook, workspace, payload)
        (record,) = _records(workspace, "determinations")
        assert record["history"][-1]["kind"] == "withdrawal"
        (ticket,) = _records(workspace, "tickets")
        assert ticket["opened_by"] == "withdrawal_writer"
        assert f"question 1: withdrew {old}; question ticket {ticket['id']} in bgp" in out["systemMessage"]

    def test_leave_open_on_a_targeted_question_writes_nothing(self, run_hook, workspace):
        old = _seed(workspace)
        payload = _payload(
            [AMEND], {AMEND["question"]: "Leave open"},
            _framing(_entry(supersedes=[old], leave_open="Leave open")),
        )
        out = _run(run_hook, workspace, payload)
        (record,) = _records(workspace, "determinations")
        assert record["history"] == []
        assert not _state(workspace).joinpath("tickets").exists()
        assert "question 1: left open; its targets are unchanged" in out["systemMessage"]

    def test_a_refused_supersession_writes_nothing_and_says_why(self, run_hook, workspace):
        old = _seed(workspace)
        _run(run_hook, workspace, _payload(
            [AMEND], {AMEND["question"]: "Higher BGP Identifier"}, _framing(_entry(supersedes=[old])),
        ))
        out = _run(run_hook, workspace, _payload(
            [AMEND], {AMEND["question"]: "Higher BGP Identifier"}, _framing(_entry(supersedes=[old])),
        ))
        assert len(_records(workspace, "determinations")) == 2
        assert f"question 1 not recorded: {old} is not a head" in out["systemMessage"]

    def test_the_correct_option_replaces_the_subject(self, run_hook, workspace):
        old = _seed(workspace)
        new_subject = {"kind": "requirement_tag", "value": "rfc4271:6.9"}
        question = dict(AMEND, options=[{"label": "Correct it", "description": "6.9"}, {"label": "Keep it", "description": "6.8"}])
        payload = _payload(
            [question], {question["question"]: "Correct it"},
            _framing(_entry(subject=new_subject, correct={"determination_id": old, "option_label": "Correct it"})),
        )
        out = _run(run_hook, workspace, payload)
        (record,) = _records(workspace, "determinations")
        assert record["subject"] == new_subject
        assert record["history"][-1]["displaced"] == SUBJECT
        assert f"question 1: corrected the subject of {old}" in out["systemMessage"]

    def test_another_answer_to_a_correction_writes_nothing(self, run_hook, workspace):
        old = _seed(workspace)
        question = dict(AMEND, options=[{"label": "Correct it", "description": "6.9"}, {"label": "Keep it", "description": "6.8"}])
        payload = _payload(
            [question], {question["question"]: "Keep it"},
            _framing(_entry(subject={"kind": "requirement_tag", "value": "x"},
                            correct={"determination_id": old, "option_label": "Correct it"})),
        )
        out = _run(run_hook, workspace, payload)
        (record,) = _records(workspace, "determinations")
        assert record["subject"] == SUBJECT and record["history"] == []
        assert f"question 1: 'Keep it' leaves {old} as it is" in out["systemMessage"]


def test_the_hook_is_registered_with_room_for_its_deadline():
    hooks = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text())
    timeouts = [
        hook["timeout"]
        for group in hooks["hooks"]["PostToolUse"]
        for hook in group["hooks"]
        if "record/askuserquestion.py" in hook["command"]
    ]
    assert timeouts == [15]


class TestTheSubjectFileIsPlaced:
    """A framed subject's file is stored from the Workspace root, and the asker is told the form."""

    MISROOTED = {"kind": "file_symbol", "value": "conn", "file": "bgp/conn.ivy"}
    PLACED = {"kind": "file_symbol", "value": "conn", "file": "protocol-testing/bgp/conn.ivy"}
    NOTE = "subject file placed from 'bgp/conn.ivy' as 'protocol-testing/bgp/conn.ivy'"

    @staticmethod
    def _git(cwd: Path, *args: str) -> str:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        return subprocess.run(
            ["git", "-c", "user.email=t@t", "-c", "user.name=t", *args],
            cwd=cwd, check=True, capture_output=True, text=True, env=env,
        ).stdout.strip()

    @pytest.fixture
    def committed(self, workspace: Path) -> str:
        path = workspace / "protocol-testing" / "bgp" / "conn.ivy"
        path.write_text("#lang ivy1.7\n")
        self._git(workspace, "init", "-q")
        self._git(workspace, "add", "protocol-testing/bgp/conn.ivy")
        self._git(workspace, "commit", "-q", "-m", "x")
        return self._git(workspace, "rev-parse", "HEAD")

    def test_a_misrooted_file_is_placed_stamped_and_named_to_the_asker(self, run_hook, workspace, committed):
        payload = _payload(
            [COLLISION], {COLLISION["question"]: "Newer connection"}, _framing(_entry(subject=self.MISROOTED))
        )
        out = _run(run_hook, workspace, payload)
        (record,) = _records(workspace, "determinations")
        assert record["subject"] == self.PLACED
        assert record["source_stamp"] == {
            "commit": committed, "path": "protocol-testing/bgp/conn.ivy", "dirty": False,
        }
        assert self.NOTE in out["systemMessage"]
        assert self.NOTE in _context(out), "the asker hears the form its file was stored in"

    def test_a_file_naming_nothing_is_written_as_given_and_its_gap_reaches_the_asker(self, run_hook, workspace):
        subject = dict(self.MISROOTED, file="bgp/gone.ivy")
        payload = _payload([COLLISION], {COLLISION["question"]: "Newer connection"}, _framing(_entry(subject=subject)))
        out = _run(run_hook, workspace, payload)
        (record,) = _records(workspace, "determinations")
        assert record["subject"] == subject
        assert record["source_stamp"] == {"commit": None, "path": None, "dirty": None}
        context = _context(out)
        assert "not placed: no file at 'bgp/gone.ivy'" in context
        assert "source stamp not computed for " in context, "the stamp gap reaches the model, not only the user"
        assert "source stamp not computed for " in out["systemMessage"]

    def test_a_subject_naming_no_file_keeps_its_gap_on_the_users_line_only(self, run_hook, workspace):
        payload = _payload([COLLISION], {COLLISION["question"]: "Newer connection"}, _framing(_entry()))
        out = _run(run_hook, workspace, payload)
        assert "names no file" in out["systemMessage"]
        assert "names no file" not in _context(out)

    def test_an_unanswered_question_opens_its_ticket_with_the_placed_file(self, run_hook, workspace, committed):
        payload = _payload([COLLISION], {}, _framing(_entry(subject=self.MISROOTED)))
        out = _run(run_hook, workspace, payload)
        (ticket,) = _records(workspace, "tickets")
        assert ticket["subject"] == self.PLACED
        assert self.NOTE in out["systemMessage"]

    def test_the_correct_option_places_the_new_file_and_stamps_it_again(self, run_hook, workspace, committed):
        old = _seed(workspace)
        question = dict(AMEND, options=[{"label": "Correct it", "description": "conn"}, {"label": "Keep it", "description": "6.8"}])
        payload = _payload(
            [question], {question["question"]: "Correct it"},
            _framing(_entry(subject=self.MISROOTED, correct={"determination_id": old, "option_label": "Correct it"})),
        )
        out = _run(run_hook, workspace, payload)
        (record,) = _records(workspace, "determinations")
        assert record["subject"] == self.PLACED
        assert record["source_stamp"]["commit"] == committed
        entry = record["history"][-1]
        assert entry["displaced"] == SUBJECT
        assert entry["displaced_source_stamp"] == {"commit": None, "path": None, "dirty": None}
        assert self.NOTE in out["systemMessage"] and self.NOTE in _context(out)

    def test_a_framed_file_citation_is_placed(self, run_hook, workspace, committed):
        citations = [{"kind": "file", "pointer": {"path": "bgp/conn.ivy"}}]
        payload = _payload(
            [COLLISION], {COLLISION["question"]: "Newer connection"}, _framing(_entry(citations=citations))
        )
        out = _run(run_hook, workspace, payload)
        (record,) = _records(workspace, "determinations")
        (cite,) = [c for c in record["citations"] if c["kind"] == "file"]
        assert cite["pointer"] == {"path": "protocol-testing/bgp/conn.ivy"}
        assert "unresolved" not in cite
        assert "citation 1 path placed from 'bgp/conn.ivy' as 'protocol-testing/bgp/conn.ivy'" in _context(out)


def test_a_write_the_home_refuses_is_said_and_the_next_question_is_still_recorded(run_hook, workspace):
    tickets = _state(workspace) / "tickets"
    tickets.mkdir(mode=0o555)
    source = _framing(_entry(gaps=["the tie-break is unspecified"]), _entry(index=1))
    answers = {COLLISION["question"]: "Newer connection", FILLER["question"]: "A"}
    try:
        out = _run(run_hook, workspace, _payload([COLLISION, FILLER], answers, source))
    finally:
        tickets.chmod(0o755)

    # The first determination is on disk: only its gap's ticket was refused.
    first, second = sorted(_records(workspace, "determinations"), key=lambda r: r["question"] != COLLISION["question"])
    assert (first["answer"], second["answer"]) == ("Newer connection", "A")
    assert "question 1 not recorded, or only in part: PermissionError: " in out["systemMessage"]
    assert f"question 2: determination {second['id']} in bgp" in out["systemMessage"]
    assert "question 1 not recorded, or only in part" in _context(out)
