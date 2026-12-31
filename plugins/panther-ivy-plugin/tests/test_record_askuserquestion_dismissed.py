"""The question recorder reconstructs a dismissed question from the transcript, after the fact.

A question the user dismisses fires no PostToolUse, so ``record/askuserquestion.py`` also runs at the
next prompt (``--event UserPromptSubmit``) and at the session's end (``--event SessionEnd``). It reads
the turn that just ended from the transcript's tail, and for each ``AskUserQuestion`` call the user
rejected it writes the call's missing Question-record row, then opens a question ticket for each
question the call's framing marks as a determination. These tests run the hook end to end, against
transcripts shaped as Claude Code writes them: the rejection is a ``tool_result`` with ``is_error``
on a row whose ``toolDenialKind`` is ``user-rejected``, followed by an interrupt marker carrying the
same ``promptId``.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "hooks" / "scripts" / "record" / "askuserquestion.py"
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.workflow_state import stamp_workflow_session  # noqa: E402
from tests._active_workflow import seed_active_workflow  # noqa: E402
from tests._hook_run import run_hook_script  # noqa: E402

SESSION = "dismissed-test-1"
CALL = "toolu_dismissed_01"
TURN = "11111111-1111-4111-8111-111111111111"
NEXT_TURN = "22222222-2222-4222-8222-222222222222"
REJECTED_AT = "2026-10-12T07:24:52.560Z"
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
REJECTED = "User rejected tool use"
CHAT = "Error: The user doesn't want to proceed with this tool use. The tool use was rejected."


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "protocol-testing" / "bgp" / ".panther-ivy").mkdir(parents=True)
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
    return tmp_path


def _framing(*entries: dict) -> str:
    return json.dumps({"framing_version": 1, "questions": list(entries)})


def _entry(**keys) -> dict:
    entry = {"index": 0, "subject": SUBJECT, "home": "bgp"}
    entry.update(keys)
    return entry


def _prompt(prompt_id: str, text: str, ts: str = "2026-10-12T07:24:07.504Z") -> dict:
    return {"type": "user", "promptId": prompt_id, "timestamp": ts, "message": {"role": "user", "content": text}}


def _ask(call: str, questions: list, source: str | None) -> dict:
    tool_input: dict = {"questions": questions}
    if source is not None:
        tool_input["metadata"] = {"source": source}
    return {
        "type": "assistant",
        "timestamp": "2026-10-12T07:24:14.132Z",
        "message": {
            "role": "assistant",
            "model": "claude-opus-5-5",
            "content": [{"type": "tool_use", "id": call, "name": "AskUserQuestion", "input": tool_input}],
        },
    }


def _rejection(call: str, prompt_id: str, ts: str = REJECTED_AT, result: str = REJECTED) -> list[dict]:
    """The rejected result and the interrupt marker after it, as Claude Code writes them."""
    return [
        {
            "type": "user",
            "promptId": prompt_id,
            "timestamp": ts,
            "toolUseResult": result,
            "toolDenialKind": "user-rejected",
            "message": {
                "role": "user",
                "content": [{
                    "type": "tool_result", "tool_use_id": call, "is_error": True,
                    "content": "The user doesn't want to proceed with this tool use. The tool use was rejected.",
                }],
            },
        },
        {
            "type": "user",
            "promptId": prompt_id,
            "timestamp": ts,
            "message": {"role": "user", "content": "[Request interrupted by user for tool use]"},
        },
    ]


def _answered(call: str, prompt_id: str) -> dict:
    return {
        "type": "user",
        "promptId": prompt_id,
        "timestamp": REJECTED_AT,
        "toolUseResult": {"answers": {FILLER["question"]: "A"}},
        "message": {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": call, "content": "answered"}],
        },
    }


def _write(path: Path, rows: list[dict], filler_bytes: int = 0) -> Path:
    with path.open("w", encoding="utf-8") as f:
        if filler_bytes:
            pad = json.dumps({"type": "attachment", "attachment": {"text": "x" * 1000}}) + "\n"
            f.write(pad * (filler_bytes // len(pad) + 1))
        for row in rows:
            f.write(json.dumps(row) + "\n")
    return path


def _dismissed_transcript(tmp_path: Path, questions: list, source: str | None, **kw) -> Path:
    rows = [_prompt(TURN, "go"), _ask(CALL, questions, source), *_rejection(CALL, TURN, **kw)]
    return _write(tmp_path / "transcript.jsonl", rows)


def _payload(transcript: Path, event: str, session: str | None = SESSION) -> dict:
    payload: dict = {"hook_event_name": event, "transcript_path": str(transcript), "prompt_id": NEXT_TURN}
    if session is not None:
        payload["session_id"] = session
    if event == "UserPromptSubmit":
        payload["prompt"] = "next"
    else:
        payload["reason"] = "prompt_input_exit"
    return payload


def _run(workspace: Path, payload: dict, event: str) -> tuple[dict, float]:
    started = time.monotonic()
    out = run_hook_script(
        SCRIPT,
        payload,
        argv=["--event", event],
        env={"IVY_WORKSPACE_ROOT": str(workspace)},
        cwd=workspace,
        timeout=30,
    )
    return out, time.monotonic() - started


def _rows(tmp_path: Path) -> list[dict]:
    path = tmp_path / "observability" / "sessions" / SESSION / "questions.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _tickets(workspace: Path) -> list[dict]:
    folder = workspace / "protocol-testing" / "bgp" / ".panther-ivy" / "tickets"
    return [yaml.safe_load(p.read_text()) for p in sorted(folder.glob("*.yaml"))]


def _journal(workspace: Path) -> list[dict]:
    path = workspace / "protocol-testing" / "bgp" / ".panther-ivy" / "workflow-journal.yaml"
    return (yaml.safe_load(path.read_text()) if path.exists() else None) or []


def _message(out: dict) -> str:
    return out.get("systemMessage", "")


def _context(out: dict) -> str:
    return out.get("hookSpecificOutput", {}).get("additionalContext", "")


class TestADismissedFramedCallIsReconstructed:
    def test_its_row_is_written_and_each_determination_opens_a_question_ticket(self, workspace, tmp_path):
        transcript = _dismissed_transcript(tmp_path, [COLLISION, FILLER], _framing(_entry()))
        out, _ = _run(workspace, _payload(transcript, "UserPromptSubmit"), "UserPromptSubmit")

        (row,) = _rows(tmp_path)
        assert row["dismissed"] is True
        assert row["tool_use_id"] == CALL
        assert row["answers"] == {}
        assert row["questions"] == [COLLISION, FILLER]
        assert row["session_id"] == SESSION
        # The row is dated when the user dismissed the question, not when the hook ran.
        assert row["ts"] == REJECTED_AT
        (ticket,) = _tickets(workspace)
        assert ticket["kind"] == "question"
        assert ticket["text"] == COLLISION["question"]
        assert ticket["opened_by"] == "question_recorder"
        assert ticket["opener"] == {"kind": "question_record", "row_id": row["id"], "log": SESSION}
        assert ticket["subject"] == SUBJECT
        assert f"[ivy-question] recorded dismissed call {CALL}" in _message(out)
        assert f"question 1: unanswered, question ticket {ticket['id']} in bgp" in _message(out)

    def test_the_call_is_read_from_its_transcript_row_never_from_the_input_kept_at_pretooluse(
        self, workspace, tmp_path
    ):
        # The PreToolUse run kept a framing for this call; its transcript row carries none. The
        # dismissed call is read from the row alone, so it stays an ordinary unframed question.
        pre = {
            "hook_event_name": "PreToolUse",
            "tool_name": "AskUserQuestion",
            "session_id": SESSION,
            "tool_use_id": CALL,
            "tool_input": {"questions": [COLLISION], "metadata": {"source": _framing(_entry())}},
        }
        _run(workspace, pre, "PreToolUse")
        transcript = _dismissed_transcript(tmp_path, [COLLISION], None)
        out, _ = _run(workspace, _payload(transcript, "UserPromptSubmit"), "UserPromptSubmit")

        assert [row["tool_use_id"] for row in _rows(tmp_path)] == [CALL]
        assert _tickets(workspace) == []
        assert "kept at PreToolUse" not in _message(out)

    def test_the_model_hears_the_ticket_and_the_header_and_is_not_told_to_re_ask(self, workspace, tmp_path):
        transcript = _dismissed_transcript(tmp_path, [COLLISION], _framing(_entry()))
        out, _ = _run(workspace, _payload(transcript, "UserPromptSubmit"), "UserPromptSubmit")

        (ticket,) = _tickets(workspace)
        context = _context(out)
        assert ticket["id"] in context
        assert "Collision" in context
        assert "re-ask" not in context.lower()
        assert "again" not in context.lower()

    def test_no_question_answered_pointer_is_journalled(self, workspace, tmp_path):
        home = workspace / "protocol-testing" / "bgp"
        seed_active_workflow(str(home), "review", "1")
        stamp_workflow_session(str(home), SESSION)
        transcript = _dismissed_transcript(tmp_path, [COLLISION], _framing(_entry()))
        _run(workspace, _payload(transcript, "UserPromptSubmit"), "UserPromptSubmit")

        kinds = [(e.get("type"), (e.get("payload") or {}).get("kind")) for e in _journal(workspace)]
        assert ("progress", "question_answered") not in kinds
        # The ticket's own open row is the journal's record of the dismissal.
        assert ("ticket_opened", "question") in kinds

    def test_chat_about_this_is_a_dismissal_too(self, workspace, tmp_path):
        transcript = _dismissed_transcript(tmp_path, [COLLISION], _framing(_entry()), result=CHAT)
        _run(workspace, _payload(transcript, "UserPromptSubmit"), "UserPromptSubmit")

        assert [r["tool_use_id"] for r in _rows(tmp_path)] == [CALL]
        assert len(_tickets(workspace)) == 1


class TestWhatOpensNothing:
    def test_a_targeted_entry_leaves_its_targets_and_opens_nothing(self, workspace, tmp_path):
        source = _framing(_entry(supersedes=["d-0123456789ab"]))
        transcript = _dismissed_transcript(tmp_path, [COLLISION], source)
        out, _ = _run(workspace, _payload(transcript, "UserPromptSubmit"), "UserPromptSubmit")

        assert len(_rows(tmp_path)) == 1
        assert _tickets(workspace) == []
        assert "question 1: unanswered; its targets are unchanged" in _message(out)

    def test_an_unframed_call_gets_its_row_and_opens_nothing(self, workspace, tmp_path):
        transcript = _dismissed_transcript(tmp_path, [FILLER], None)
        out, _ = _run(workspace, _payload(transcript, "UserPromptSubmit"), "UserPromptSubmit")

        (row,) = _rows(tmp_path)
        assert row["dismissed"] is True and row["tool_use_id"] == CALL
        assert _tickets(workspace) == []
        assert _context(out) == ""
        # Its input is the transcript row already: the fallback for an answer handed back
        # without metadata has nothing to read, and the line names no such read.
        assert "unframed:" not in _message(out), _message(out)

    def test_an_answered_call_is_left_to_the_post_tool_use_path(self, workspace, tmp_path):
        rows = [_prompt(TURN, "go"), _ask(CALL, [FILLER], None), _answered(CALL, TURN)]
        transcript = _write(tmp_path / "transcript.jsonl", rows)
        out, _ = _run(workspace, _payload(transcript, "UserPromptSubmit"), "UserPromptSubmit")

        assert _rows(tmp_path) == []
        assert _message(out).startswith("[ivy-noop]")

    def test_a_rejected_call_of_another_tool_is_not_a_question(self, workspace, tmp_path):
        bash = _ask(CALL, [], None)
        bash["message"]["content"][0]["name"] = "Bash"
        rows = [_prompt(TURN, "go"), bash, *_rejection(CALL, TURN)]
        transcript = _write(tmp_path / "transcript.jsonl", rows)
        _run(workspace, _payload(transcript, "UserPromptSubmit"), "UserPromptSubmit")

        assert _rows(tmp_path) == []

    @pytest.mark.parametrize(
        ("is_error", "denial"),
        [(True, None), (False, "user-rejected")],
        ids=["an_error_with_no_denial_kind", "a_denial_kind_on_a_result_that_is_no_error"],
    )
    def test_only_an_error_the_user_rejected_is_a_dismissal(self, workspace, tmp_path, is_error, denial):
        result, marker = _rejection(CALL, TURN)
        result["message"]["content"][0]["is_error"] = is_error
        if denial is None:
            del result["toolDenialKind"]
        rows = [_prompt(TURN, "go"), _ask(CALL, [COLLISION], _framing(_entry())), result, marker]
        transcript = _write(tmp_path / "transcript.jsonl", rows)
        _run(workspace, _payload(transcript, "UserPromptSubmit"), "UserPromptSubmit")

        assert _rows(tmp_path) == []

    def test_a_dismissal_from_an_earlier_turn_is_not_read(self, workspace, tmp_path):
        earlier = "33333333-3333-4333-8333-333333333333"
        rows = [
            _prompt(earlier, "go"), _ask(CALL, [COLLISION], _framing(_entry())), *_rejection(CALL, earlier),
            _prompt(TURN, "and then", ts="2026-10-12T07:26:00.000Z"),
            {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "ok"}]}},
        ]
        transcript = _write(tmp_path / "transcript.jsonl", rows)
        _run(workspace, _payload(transcript, "UserPromptSubmit"), "UserPromptSubmit")

        assert _rows(tmp_path) == []
        assert _tickets(workspace) == []

    def test_a_second_run_writes_no_second_row_and_no_second_ticket(self, workspace, tmp_path):
        transcript = _dismissed_transcript(tmp_path, [COLLISION], _framing(_entry()))
        _run(workspace, _payload(transcript, "UserPromptSubmit"), "UserPromptSubmit")
        out, _ = _run(workspace, _payload(transcript, "SessionEnd"), "SessionEnd")

        assert len(_rows(tmp_path)) == 1
        assert len(_tickets(workspace)) == 1
        assert f"dismissed call {CALL} already recorded" in _message(out)
        assert "already open" in _message(out)

    def test_a_run_cut_short_after_the_row_leaves_its_ticket_to_the_next(self, workspace, tmp_path):
        transcript = _dismissed_transcript(tmp_path, [COLLISION], _framing(_entry()))
        _run(workspace, _payload(transcript, "UserPromptSubmit"), "UserPromptSubmit")
        (row,) = _rows(tmp_path)
        for path in (workspace / "protocol-testing" / "bgp" / ".panther-ivy" / "tickets").glob("*.yaml"):
            path.unlink()  # as if the run had ended between the row and its ticket
        out, _ = _run(workspace, _payload(transcript, "SessionEnd"), "SessionEnd")

        (ticket,) = _tickets(workspace)
        assert ticket["opener"] == {"kind": "question_record", "row_id": row["id"], "log": SESSION}
        assert len(_rows(tmp_path)) == 1
        assert _message(out).startswith("[ivy-question]")

    def test_a_row_that_cannot_be_written_is_reported_not_passed_over(self, workspace, tmp_path):
        (tmp_path / "observability" / "sessions" / SESSION / "questions.jsonl").mkdir(parents=True)
        transcript = _dismissed_transcript(tmp_path, [COLLISION], _framing(_entry()))
        out, _ = _run(workspace, _payload(transcript, "UserPromptSubmit"), "UserPromptSubmit")

        assert _message(out).startswith("[ivy-question]")
        assert f"dismissed call {CALL} NOT recorded: JSONL write FAILED" in _message(out)
        assert _tickets(workspace) == []

    def test_a_transcript_not_yet_on_disk_is_nothing_to_do(self, workspace, tmp_path):
        out, _ = _run(workspace, _payload(tmp_path / "absent.jsonl", "UserPromptSubmit"), "UserPromptSubmit")

        assert _message(out).startswith("[ivy-noop] the transcript is not on disk yet")

    def test_a_payload_naming_no_session_writes_nothing_and_says_so(self, workspace, tmp_path):
        transcript = _dismissed_transcript(tmp_path, [COLLISION], _framing(_entry()))
        out, _ = _run(workspace, _payload(transcript, "UserPromptSubmit", session=None), "UserPromptSubmit")

        assert _tickets(workspace) == []
        # The recorder's own clause: the outcome record's warning names no session too.
        assert "[ivy-noop] the hook input names no session — no dismissed question read" in _message(out)


class TestTheTurnWindow:
    def test_the_new_prompts_own_row_on_disk_does_not_hide_the_turn_before_it(self, workspace, tmp_path):
        rows = [
            _prompt(TURN, "go"), _ask(CALL, [COLLISION], _framing(_entry())), *_rejection(CALL, TURN),
            _prompt(NEXT_TURN, "next", ts="2026-10-12T07:26:00.000Z"),
        ]
        transcript = _write(tmp_path / "transcript.jsonl", rows)
        _run(workspace, _payload(transcript, "UserPromptSubmit"), "UserPromptSubmit")

        assert [r["tool_use_id"] for r in _rows(tmp_path)] == [CALL]

    def test_a_turn_longer_than_the_first_read_is_read_whole(self, workspace, tmp_path):
        # The turn's assistant rows carry no promptId: only an earlier turn's row bounds the read.
        earlier = "33333333-3333-4333-8333-333333333333"
        inside = {"type": "attachment", "attachment": {"text": "y" * 1000}}
        rows = [
            _prompt(earlier, "before"),
            _prompt(TURN, "go"),
            _ask(CALL, [COLLISION], _framing(_entry())),
            *[inside] * 1024,
            *_rejection(CALL, TURN),
        ]
        transcript = _write(tmp_path / "transcript.jsonl", rows)
        _run(workspace, _payload(transcript, "UserPromptSubmit"), "UserPromptSubmit")

        assert [r["tool_use_id"] for r in _rows(tmp_path)] == [CALL]
        assert len(_tickets(workspace)) == 1

    def test_a_call_late_in_a_turn_longer_than_the_read_cap_is_found(self, workspace, tmp_path):
        # The read stops at its cap with the turn's prompt outside it: the window starts at the
        # rejection, and its call, read just before, is still found.
        inside = {"type": "attachment", "attachment": {"text": "z" * 1000}}
        rows = [
            _prompt(TURN, "go"),
            *[inside] * (5 * 1024),
            _ask(CALL, [COLLISION], _framing(_entry())),
            *_rejection(CALL, TURN),
        ]
        transcript = _write(tmp_path / "transcript.jsonl", rows)
        _run(workspace, _payload(transcript, "UserPromptSubmit"), "UserPromptSubmit")

        assert [r["tool_use_id"] for r in _rows(tmp_path)] == [CALL]

    def test_session_end_reconstructs_and_tells_the_model_nothing(self, workspace, tmp_path):
        transcript = _dismissed_transcript(tmp_path, [COLLISION], _framing(_entry()))
        out, _ = _run(workspace, _payload(transcript, "SessionEnd"), "SessionEnd")

        assert len(_tickets(workspace)) == 1
        assert _context(out) == ""
        assert f"[ivy-question] recorded dismissed call {CALL}" in _message(out)

    def test_a_large_transcript_is_read_within_the_prompt_budget(self, workspace, tmp_path):
        rows = [_prompt(TURN, "go"), _ask(CALL, [COLLISION], _framing(_entry())), *_rejection(CALL, TURN)]
        transcript = _write(tmp_path / "transcript.jsonl", rows, filler_bytes=40 * 1024 * 1024)
        _, elapsed = _run(workspace, _payload(transcript, "UserPromptSubmit"), "UserPromptSubmit")

        assert len(_tickets(workspace)) == 1
        # Registered with 5 s, and a hook cannot report its own timeout.
        assert elapsed < 3.0, f"{elapsed:.2f} s"


def test_both_events_are_registered():
    hooks = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text())["hooks"]

    def commands(event: str) -> list[str]:
        return [h["command"] for group in hooks.get(event, []) for h in group["hooks"]]

    assert any(c.endswith('record/askuserquestion.py" --event UserPromptSubmit') for c in commands("UserPromptSubmit"))
    assert any(c.endswith('record/askuserquestion.py" --event SessionEnd') for c in commands("SessionEnd"))


class TestTheTicketsItLooksThrough:
    """Before it opens a ticket for a dismissed question, the hook looks for one already open."""

    def _folder(self, workspace: Path) -> Path:
        return workspace / "protocol-testing" / "bgp" / ".panther-ivy" / "tickets"

    def test_a_ticket_it_cannot_read_is_named_beside_the_one_it_opens(self, workspace, tmp_path):
        self._folder(workspace).mkdir()
        broken = self._folder(workspace) / "t-00000000000a.yaml"
        broken.write_text("{not: [a list")
        transcript = _dismissed_transcript(tmp_path, [COLLISION], _framing(_entry()))
        out, _ = _run(workspace, _payload(transcript, "UserPromptSubmit"), "UserPromptSubmit")

        broken.unlink()
        (ticket,) = _tickets(workspace)
        assert f"question 1: unanswered, question ticket {ticket['id']} in bgp" in _message(out)
        named = (
            "question 1: 1 ticket file(s) unreadable, so whether one already asks this question is "
            "not known: t-00000000000a.yaml"
        )
        assert named in _message(out)

        # The next run finds its ticket, so the unreadable one no longer leaves anything open.
        broken.write_text("{not: [a list")
        out, _ = _run(workspace, _payload(transcript, "SessionEnd"), "SessionEnd")
        assert f"question ticket {ticket['id']} in bgp already open" in _message(out)
        assert "unreadable" not in _message(out)

    def test_a_ticket_it_cannot_read_is_named_when_the_new_one_cannot_be_written(self, workspace, tmp_path):
        folder = self._folder(workspace)
        folder.mkdir()
        (folder / "t-00000000000a.yaml").write_text("{not: [a list")
        transcript = _dismissed_transcript(tmp_path, [COLLISION], _framing(_entry()))
        folder.chmod(0o555)
        try:
            out, _ = _run(workspace, _payload(transcript, "UserPromptSubmit"), "UserPromptSubmit")
        finally:
            folder.chmod(0o755)

        assert "question 1 not recorded, or only in part: PermissionError: " in _message(out)
        assert "question 1: 1 ticket file(s) unreadable" in _message(out)

    @pytest.mark.parametrize(
        ("error", "remedy"),
        [
            ("NotADirectoryError", "Move or remove the file in its place."),
            ("FileNotFoundError", "Repair or remove the link."),
            ("PermissionError", "{folder} cannot be read or entered. Change its permissions."),
        ],
    )
    def test_a_folder_it_cannot_list_opens_no_ticket_and_says_why(
        self, workspace, tmp_path, error, remedy
    ):
        folder = self._folder(workspace)
        if error == "NotADirectoryError":
            folder.write_text("a file, where the folder should be")
        elif error == "FileNotFoundError":
            folder.symlink_to(tmp_path / "gone")
        else:
            folder.mkdir(mode=0)
        transcript = _dismissed_transcript(tmp_path, [COLLISION], _framing(_entry()))
        try:
            out, _ = _run(workspace, _payload(transcript, "UserPromptSubmit"), "UserPromptSubmit")
        finally:
            if error == "PermissionError":
                folder.chmod(0o755)

        assert [row["tool_use_id"] for row in _rows(tmp_path)] == [CALL]
        assert f"[ivy-question] recorded dismissed call {CALL}" in _message(out)
        assert f"question 1 not recorded: tickets folder of bgp not listed ({error}: " in _message(out)
        remedy = remedy.format(folder=folder.resolve())
        assert (
            f"), so whether a ticket already asks this question is not known. {remedy}" in _message(out)
        )
        assert _context(out) == ""
        if error == "PermissionError":
            assert _tickets(workspace) == []

    def test_the_marker_table_names_what_was_not_recorded_and_what_was_not_read(self):
        table = (PLUGIN_ROOT / ".claude" / "rules" / "output-style.md").read_text(encoding="utf-8")
        (row,) = [line for line in table.splitlines() if line.startswith("| `[ivy-question]` |")]
        assert "or a tickets folder that cannot be listed)" in row
        assert "`question N not recorded, or only in part: <error>`" in row
        assert "a ticket file that could not be read while looking for one that already asks" in row


@pytest.mark.parametrize(
    "damage", [b'{"question": "caf\xe9"}', b"[" * 100_000], ids=["not-utf-8", "nested-too-deep"]
)
def test_a_damaged_line_of_the_question_record_hides_no_other_row(workspace, tmp_path, damage):
    transcript = _dismissed_transcript(tmp_path, [FILLER], None)
    _run(workspace, _payload(transcript, "UserPromptSubmit"), "UserPromptSubmit")
    log = tmp_path / "observability" / "sessions" / SESSION / "questions.jsonl"
    log.write_bytes(damage + b"\n" + log.read_bytes())
    before = log.read_bytes()

    out, _ = _run(workspace, _payload(transcript, "SessionEnd"), "SessionEnd")

    assert f"dismissed call {CALL} already recorded" in _message(out)
    assert log.read_bytes() == before
