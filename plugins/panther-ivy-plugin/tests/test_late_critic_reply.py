"""A critic that answers again fills its own unreadable vote.

No ``PostToolUse:Agent`` fires for an agent resumed with ``SendMessage``, so the
verdict it hands back used to reach the orchestrator and no record: the gate
stayed ABSTAIN beside three readable replies. ``record/return-shape.py`` now runs
on ``PostToolUse:SendMessage`` too. It finds the critic among this session's closed
fan-outs, reads the hand-back its transcript holds since its vote, and closes the
gate again with a ``gate_verdict`` that names the one it supersedes.

A critic that runs in the background is late in another way: its ``Agent`` call
returns as it starts. That launch is no vote, and its reply is counted at its stop. So
is the answer of a critic resumed while its round is open, or with a message that
returned before the critic was done.

``fixtures/late_critic_reply`` holds three resumed critics' transcripts, trimmed to
the row shapes and the verdict lines. Each test stamps their times itself.
"""

from __future__ import annotations

import fcntl
import hashlib
import importlib.util
import json
import os
import signal
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from tests._hook_run import run_hook_script
from tests._module_table import drop_modules

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "late_critic_reply"
DISPATCH = SCRIPTS / "record" / "agent-dispatch.py"
RETURN = SCRIPTS / "record" / "return-shape.py"
STYLE = SCRIPTS / "prompt" / "style.py"
SID = "s-late"
CRITIC = "panther-ivy-plugin:g-fidelity-critic"
SOUND = 'VERDICT_SOUND(#00, "the property holds", "bgp_queue.ivy")'
UNSOUND = 'VERDICT_UNSOUND(#207, "the guard is missing", "bgp/bgp_stack/bgp_queue.ivy:12")'
ABSTAIN = 'VERDICT_ABSTAIN("the trace was not read")'
#: What a critic whose run died on an API error returns.
DIED = "Agent terminated early due to an API error: <error>"


@pytest.fixture(autouse=True)
def _scripts_on_path():
    sys.path.insert(0, str(SCRIPTS))
    yield
    sys.path.remove(str(SCRIPTS))
    # As the other tally tests do: the parser and the workflow-state package go,
    # and nothing else.
    drop_modules("lib.gate_tally", "lib.workflow_state")


@pytest.fixture
def ws(tmp_path, monkeypatch):
    """A workspace root holding one protocol home."""
    import tempfile

    (tmp_path / "protocol-testing" / "bgp" / ".panther-ivy").mkdir(parents=True)
    (tmp_path / "protocol-testing" / ".panther-ivy").mkdir()
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.delenv("IVY_OBSERVABILITY_DIR", raising=False)
    return tmp_path


def _state(ws: Path) -> Path:
    return ws / "protocol-testing" / "bgp" / ".panther-ivy"


def _journal(ws: Path) -> Path:
    return _state(ws) / "workflow-journal.yaml"


def _run(script: Path, payload: dict, ws: Path, *args: str) -> dict:
    env = {
        "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT),
        "IVY_WORKSPACE_ROOT": str(ws),
        "TMPDIR": str(ws),
    }
    return run_hook_script(script, payload, argv=args, env=env, cwd=ws)


def _rows(ws: Path, etype: str) -> list[dict]:
    if not _journal(ws).exists():
        return []
    rows = yaml.safe_load(_journal(ws).read_text()) or []
    return [row for row in rows if row.get("type") == etype]


def _append(ws: Path, etype: str, payload: dict, sid: str = SID) -> str:
    journal = importlib.import_module("lib.workflow_state.journal")
    schema = importlib.import_module("lib.workflow_state.schema")
    event_id = schema.new_event_id()
    assert journal.append_journal_event(
        str(_state(ws).parent), etype, payload, "refine", "4",
        session_id=sid, event_id=event_id,
    )
    return event_id


def _request(
    ws: Path,
    gate: str = "g4",
    sid: str = SID,
    artifact: str = "bgp/bgp_tests/bgp_verify_error_queue.ivy",
) -> str:
    return _append(
        ws, "gate_dispatched", {"gate": gate, "trigger": "test", "artifact": artifact}, sid
    )


def _agent_call(gate: str, n: int, dispatch: str | None) -> dict:
    tail = f" (dispatch {dispatch})" if dispatch else ""
    return {
        "session_id": SID,
        "tool_name": "Agent",
        "tool_use_id": f"toolu_{gate}_{n}",
        "tool_input": {
            "subagent_type": CRITIC,
            "description": f"{gate.upper()} critic {n}{tail}",
            "prompt": "<critic prompt>",
        },
    }


def _fan_out(ws: Path, replies, gate: str = "g4", ids=("a1", "a2", "a3")) -> str | None:
    """Request a gate, dispatch three critics and return them; the request's id."""
    dispatch = _request(ws, gate) if gate == "g4" else None
    for n in (1, 2, 3):
        _run(DISPATCH, _agent_call(gate, n, dispatch), ws, "--event", "PreToolUse")
    for n, (text, agent) in enumerate(zip(replies, ids), start=1):
        response = {
            "status": "completed",
            "content": [{"type": "text", "text": text}],
            "resolvedModel": "claude-sonnet-5",
        }
        if agent:
            response["agentId"] = agent
        call = {**_agent_call(gate, n, dispatch), "tool_response": response}
        _run(RETURN, call, ws, "--event", "PostToolUse")
    return dispatch


def _two_of_three(ws: Path) -> dict:
    """A G4 fan-out with two SOUND returned; the payload of the third return."""
    dispatch = _request(ws)
    for n in (1, 2, 3):
        _run(DISPATCH, _agent_call("g4", n, dispatch), ws, "--event", "PreToolUse")
    calls = [_agent_call("g4", n, dispatch) for n in (1, 2, 3)]
    for call in calls:
        call["tool_response"] = {"status": "completed", "content": SOUND}
    for call in calls[:2]:
        _run(RETURN, call, ws, "--event", "PostToolUse")
    return calls[2]


def _subagents(ws: Path) -> Path:
    folder = ws / "transcripts" / SID / "subagents"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _transcript(ws: Path, agent: str, source, *, seconds: int = 1) -> None:
    """Write one critic's transcript, its last rows ``seconds`` from now.

    ``source`` is a fixture's number, or the text to hand back in its place.
    """
    fixture = FIXTURES / f"critic-{source if isinstance(source, int) else 1}.jsonl"
    rows = [json.loads(line) for line in fixture.read_text().splitlines()]
    at = datetime.now(timezone.utc) + timedelta(seconds=seconds)
    stamp = at.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    for row in rows:
        row["timestamp"] = stamp
        for block in row["message"]["content"]:
            if (
                not isinstance(source, int)
                and isinstance(block, dict)
                and block.get("name") == "SubagentHandback"
            ):
                block["input"]["message"] = source
    path = _subagents(ws) / f"agent-{agent}.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


def _meta(ws: Path, agent: str, **meta) -> None:
    meta = {"agentType": CRITIC, "description": "g4 verification critic", **meta}
    (_subagents(ws) / f"agent-{agent}.meta.json").write_text(json.dumps(meta))


def _send(ws: Path, to: str, sid: str = SID, **extra) -> dict:
    """The hook on one ``SendMessage``, and its envelope; ``extra`` joins the payload."""
    return _run(
        RETURN,
        {
            "session_id": sid,
            "transcript_path": str(ws / "transcripts" / f"{sid}.jsonl"),
            "hook_event_name": "PostToolUse",
            "tool_name": "SendMessage",
            "tool_input": {"to": to, "summary": "<summary>", "message": "<message>"},
            "tool_response": {
                "success": True,
                "message": "Resumed agent. Its final report is not in this message.",
            },
            **extra,
        },
        ws,
        "--event",
        "PostToolUse",
    )


def _late(ws: Path, agent: str, source, **kwargs) -> str:
    """Resume one critic, which hands back ``source``; the line both channels carry."""
    _transcript(ws, agent, source, **kwargs)
    return _line(_send(ws, agent))


def _line(envelope: dict) -> str:
    said = envelope["systemMessage"]
    assert envelope["hookSpecificOutput"]["additionalContext"] in said
    return said


def _counted_line(envelope: dict, critic: str) -> str:
    """The gate's line, which only the model gets of an answer that a stop has counted."""
    # Before the note of how much the model got.
    user, _, _ = envelope["systemMessage"].partition(" -> model ")
    assert user == f"[ivy-gate] G4 {critic} was counted when it stopped"
    line = envelope["hookSpecificOutput"]["additionalContext"]
    assert (
        f"{critic} was counted when it stopped and stands; another answer from it "
        "changes nothing"
    ) in line
    return line


def _quiet(envelope: dict) -> bool:
    return not envelope.get("systemMessage") and not (
        envelope.get("hookSpecificOutput") or {}
    ).get("additionalContext")


def _records(ws: Path, folder: str) -> list[dict]:
    paths = sorted((_state(ws) / folder).glob("*.yaml"))
    return [yaml.safe_load(path.read_text()) for path in paths]


def _standing(ws: Path) -> list[dict]:
    ended = {"supersession", "withdrawal"}
    return [
        record
        for record in _records(ws, "determinations")
        if not ended & {entry["kind"] for entry in record.get("history") or []}
    ]


def _questions(ws: Path) -> list[dict]:
    return [t for t in _records(ws, "tickets") if t["kind"] == "question"]


def _verdicts(ws: Path) -> list[dict]:
    return [row["payload"] for row in _rows(ws, "gate_verdict")]


def _held(ws: Path) -> list[str]:
    owed = importlib.import_module("lib.workflow_state.owed_gates")
    rows = yaml.safe_load(_journal(ws).read_text())
    return [hold["gate"] for hold in owed.held_gates(rows, SID)]


def _snapshot(ws: Path) -> dict[str, bytes]:
    """The journal and every record, to compare byte for byte."""
    paths = [_journal(ws)]
    for folder in ("determinations", "tickets"):
        paths += sorted((_state(ws) / folder).glob("*.yaml"))
    return {str(path): path.read_bytes() for path in paths}


def _rounds(ws: Path) -> list[dict]:
    from lib.side_state import CLOSED_ROUNDS, side_state

    value = side_state({"session_id": SID}).read(CLOSED_ROUNDS)
    return value["rounds"] if value else []


def _set_rounds(ws: Path, rounds: list[dict]) -> None:
    from lib.side_state import CLOSED_ROUNDS, side_state

    side_state({"session_id": SID}).update(
        CLOSED_ROUNDS, lambda _: {"rounds": rounds}
    )


def _notes(citations: list[dict], word: str) -> dict[str, str]:
    """The digest of each preserved citation whose note ends with ``word``, by note."""
    return {
        c["note"]: c["pointer"]["digest"]
        for c in citations
        if c["note"].endswith(word)
    }


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class TestThreeResumedCritics:
    def test_the_gate_closes_again_with_each_reply(self, ws):
        """SOUND, ABSTAIN and SOUND handed back over three unreadable votes."""
        dispatch = _fan_out(ws, [DIED] * 3)
        first = _rows(ws, "gate_verdict")[0]["event_id"]
        ((question),) = _questions(ws)

        lines = [_late(ws, f"a{n}", n) for n in (1, 2, 3)]

        verdicts = _verdicts(ws)
        assert [v["verdict"] for v in verdicts] == ["abstain", "abstain", "abstain", "sound"]
        assert (verdicts[-1]["vote"], len(verdicts)) == ("2-of-3", 4)
        ids = [row["event_id"] for row in _rows(ws, "gate_verdict")]
        assert [v.get("supersedes") for v in verdicts] == [None, *ids[:-1]]
        assert {v["dispatch_event_id"] for v in verdicts} == {dispatch}
        assert lines[0].startswith("[ivy-gate] G4 ABSTAIN by ")
        assert f"superseding gate_verdict {first}" in lines[0]
        assert f"question ticket {question['id']} stays open" in lines[0]
        assert "counts the late SOUND of critic 1" in lines[0]
        assert lines[2].startswith("[ivy-gate] G4 SOUND by 2-of-3 asymmetric vote")
        assert _held(ws) == []

    def test_the_question_ticket_closes_with_a_pointer_to_the_new_verdict(self, ws):
        _fan_out(ws, [DIED] * 3)
        for n in (1, 2, 3):
            _late(ws, f"a{n}", n)

        ((determination),) = _standing(ws)
        ((question),) = _questions(ws)
        close = question["close"]
        assert (close["word"], close["by"]) == ("done", "holder")
        assert close["detail"].startswith("a late critic reply decided the vote: ")
        pointers = {c["kind"]: c["pointer"] for c in close["citations"]}
        assert pointers["determination"] == {"home": "bgp", "id": determination["id"]}
        newest = _rows(ws, "gate_verdict")[-1]["event_id"]
        assert newest in json.dumps(close["citations"])
        ((row),) = _rows(ws, "ticket_closed")
        assert row["payload"]["ticket_id"] == question["id"]
        assert row["payload"]["cites"] == [determination["id"]]

    def test_the_late_reply_is_preserved(self, ws):
        _fan_out(ws, [SOUND, SOUND, DIED])
        line = _late(ws, "a3", SOUND)
        kept = line.split("recorded 1 critic reply to ")[1].split()[0]
        assert SOUND in Path(kept).read_text()

    def test_the_new_determination_cites_the_late_reply(self, ws):
        """Its votes, reasons and citations are the late reply's, not the failed one's."""
        _fan_out(ws, [SOUND, DIED, DIED])
        late = SOUND.replace("the property holds", "the late words")
        _late(ws, "a2", late)

        ((determination),) = _standing(ws)
        replies = _notes(determination["citations"], " reply")
        assert replies["critic 2 (agent a2) SOUND reply"] == _digest(late)
        assert replies["critic 3 (agent a3) UNREADABLE reply"] == _digest(DIED)
        assert "the late words" in json.dumps(determination["alternatives"])

    def test_a_late_reply_with_two_verdicts_says_which_counted(self, ws):
        """The strictest counts, and the row names the critic, as at a first return."""
        _fan_out(ws, [SOUND, DIED, DIED])
        _late(ws, "a2", f"{SOUND}\n\n{UNSOUND}")
        assert _verdicts(ws)[-1]["disagreements"] == [
            "critic 2 (agent a2) gave UNSOUND and SOUND; UNSOUND counted"
        ]
        assert "counts the late SOUND of critic 3" in _late(ws, "a3", SOUND)

    def test_a_first_reply_with_two_verdicts_keeps_its_fan_out(self, ws):
        _fan_out(ws, [f"{SOUND}\n\n{ABSTAIN}", SOUND, DIED])
        assert "counts the late SOUND of critic 3" in _late(ws, "a3", SOUND)

    def test_a_recount_does_not_lengthen_the_day(self, ws):
        _fan_out(ws, [DIED] * 3)
        ((before),) = _rounds(ws)
        assert "counts the late SOUND" in _late(ws, "a1", SOUND)
        ((after),) = _rounds(ws)
        assert after["verdict_event_id"] != before["verdict_event_id"]
        assert after["closed_at"] == before["closed_at"]

    def test_a_recount_keeps_the_other_fan_outs_and_what_a_vote_says_of_its_critic(self, ws):
        _fan_out(ws, [DIED] * 3, gate="g3", ids=("c1", "c2", "c3"))
        _fan_out(ws, [DIED] * 3)
        other, before = _rounds(ws)
        _late(ws, "a1", SOUND)
        kept, after = _rounds(ws)
        assert kept == other
        for key in ("agent_id", "number", "model", "prompt"):
            assert before["entries"][0][key], key
            assert after["entries"][0][key] == before["entries"][0][key], key


class TestWhatADecidedRoundBecomes:
    def test_a_late_dissent_withdraws_a_pass_and_asks_once(self, ws):
        """Two SOUND do not outvote one UNSOUND, so the pass was one vote too early."""
        _fan_out(ws, [SOUND, SOUND, DIED])
        ((passed),) = _standing(ws)

        assert _held(ws) == []

        line = _late(ws, "a3", UNSOUND)

        assert _verdicts(ws)[-1]["verdict"] == "abstain"
        assert _held(ws) == ["g4"], "the hold asks the user, as for any ABSTAIN"
        assert _standing(ws) == []
        ((question),) = _records(ws, "tickets")
        assert (question["kind"], "close" in question) == ("question", False)
        assert f"withdrew determination {passed['id']}" in line
        assert f"recorded question ticket {question['id']}" in line
        assert len(_rows(ws, "ticket_opened")) == 1

    def test_the_withdrawal_says_who_why_and_on_what_row(self, ws):
        _fan_out(ws, [SOUND, SOUND, DIED])
        _late(ws, "a3", UNSOUND)
        ((determination),) = _records(ws, "determinations")
        ((entry),) = determination["history"]
        assert (entry["kind"], entry["by"]) == ("withdrawal", SID)
        assert "ended ABSTAIN (SOUND/SOUND/UNSOUND)" in entry["reason"]
        assert "the guard is missing" in entry["reason"]
        newest = _rows(ws, "gate_verdict")[-1]["event_id"]
        assert newest in json.dumps(entry["citations"])

    def test_a_dissent_after_a_late_pass_reopens_the_first_question(self, ws):
        _fan_out(ws, [SOUND, DIED, DIED])
        ((question),) = _questions(ws)
        _late(ws, "a2", SOUND)
        assert "close" in _questions(ws)[0]
        line = _late(ws, "a3", UNSOUND)
        ((again),) = _questions(ws)
        assert (again["id"], "close" in again) == (question["id"], False)
        assert f"recorded question ticket {question['id']}" in line
        assert _standing(ws) == []

    def test_a_decided_vote_that_stays_decided_leaves_one_determination(self, ws):
        _fan_out(ws, [SOUND, SOUND, DIED])
        ((before),) = _standing(ws)
        line = _late(ws, "a3", SOUND)
        ((after),) = _standing(ws)
        assert after["id"] != before["id"]
        ((old),) = (r for r in _records(ws, "determinations") if r["id"] == before["id"])
        ((entry),) = old["history"]
        assert (entry["kind"], entry["by"]) == ("supersession", SID)
        assert f"superseded determination {before['id']}" in line
        assert _verdicts(ws)[-1]["vote"] == "3-of-3"

    def test_only_a_finding_without_a_ticket_opens_one(self, ws):
        _fan_out(ws, [UNSOUND, UNSOUND, DIED])
        assert len(_records(ws, "tickets")) == 1
        other = UNSOUND.replace("bgp_queue.ivy:12", "bgp_peer.ivy:7")
        line = _late(ws, "a3", other)
        assert len(_records(ws, "tickets")) == 2
        assert " and 1 GAP ticket(s) (" in line


class TestWhatIsNotCounted:
    def _refused(self, ws, before, line, why):
        assert line.startswith("[ivy-gate] G4 critic ")
        assert "replied late; not counted" in line.splitlines()[0]
        assert why in line
        assert _snapshot(ws) == before

    @pytest.mark.parametrize("text", ["I could not finish.", ""])
    def test_no_readable_verdict_changes_nothing(self, ws, text):
        _fan_out(ws, [DIED] * 3)
        before, ((round_before),) = _snapshot(ws), _rounds(ws)
        line = _late(ws, "a1", text)
        self._refused(ws, before, line, "its UNREADABLE vote stands")
        ((after),) = _rounds(ws)
        # The critic may still run, so the gate's next line waits for it.
        assert [*after.pop("resumed")] == ["a1"]
        assert round_before.pop("resumed") == {}
        assert after == round_before

    def test_a_hand_back_older_than_the_vote_is_not_read_again(self, ws):
        _fan_out(ws, [DIED] * 3)
        before = _snapshot(ws)
        line = _late(ws, "a1", SOUND, seconds=-3600)
        self._refused(ws, before, line, "no readable verdict")

    def test_a_hand_back_with_no_readable_time_is_not_taken(self, ws):
        _fan_out(ws, [DIED] * 3)
        _transcript(ws, "a1", SOUND)
        path = _subagents(ws) / "agent-a1.jsonl"
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        path.write_text(
            "".join(json.dumps({**row, "timestamp": "soon"}) + "\n" for row in rows)
        )
        before = _snapshot(ws)
        self._refused(ws, before, _line(_send(ws, "a1")), "no readable verdict")

    def test_a_vote_already_read_stands(self, ws):
        _fan_out(ws, [SOUND, DIED, DIED])
        before = _snapshot(ws)
        line = _late(ws, "a1", UNSOUND)
        self._refused(ws, before, line, "its vote SOUND was already read and stands")

    def test_a_vote_is_filled_once(self, ws):
        _fan_out(ws, [DIED] * 3)
        _late(ws, "a1", SOUND)
        before = _snapshot(ws)
        line = _late(ws, "a1", UNSOUND, seconds=2)
        self._refused(ws, before, line, "already read")

    @pytest.mark.parametrize("sid", [SID, "s-peer"])
    @pytest.mark.parametrize("closed", [False, True])
    def test_a_newer_request_of_the_gate_keeps_the_old_vote(self, ws, sid, closed):
        _fan_out(ws, [DIED] * 3)
        newer = _request(ws, sid=sid)
        if closed:
            answer = {
                "gate": "g4", "verdict": "sound", "vote": "3-of-3",
                "tally": "SOUND / SOUND / SOUND", "dispatch_event_id": newer,
            }
            _append(ws, "gate_verdict", answer, sid)
        before = _snapshot(ws)
        line = _late(ws, "a1", SOUND)
        self._refused(ws, before, line, f"a newer G4 round was requested (dispatch {newer})")

    def test_a_reply_that_a_newer_round_overtook_is_still_preserved(self, ws):
        _fan_out(ws, [DIED] * 3)
        _request(ws)
        line = _late(ws, "a1", SOUND)
        assert "not counted: a newer G4 round" in line
        kept = line.split("recorded 1 critic reply to ")[1].split()[0]
        assert SOUND in Path(kept).read_text()

    def test_another_gates_request_is_not_newer(self, ws):
        _fan_out(ws, [DIED] * 3)
        _request(ws, "g3")
        _run(DISPATCH, _agent_call("g3", 1, None), ws, "--event", "PreToolUse")
        assert "counts the late SOUND" in _late(ws, "a1", SOUND)

    @pytest.mark.parametrize("closed", [False, True])
    def test_a_request_about_another_file_is_not_newer(self, ws, closed):
        """Each file is its own question, and so is the vote on it."""
        _fan_out(ws, [DIED] * 3)
        other = _request(ws, artifact="bgp/bgp_stack/bgp_connection.ivy")
        if closed:
            answer = {
                "gate": "g4", "verdict": "sound", "vote": "3-of-3",
                "tally": "SOUND / SOUND / SOUND", "dispatch_event_id": other,
            }
            _append(ws, "gate_verdict", answer)
        assert "counts the late SOUND" in _late(ws, "a1", SOUND)

    def test_a_request_that_spells_the_same_file_another_way_is_newer(self, ws):
        _fan_out(ws, [DIED] * 3)
        file = ws / "protocol-testing" / "bgp" / "bgp_tests" / "bgp_verify_error_queue.ivy"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("#lang ivy1.7\n")
        newer = _request(ws, artifact=str(file))
        before = _snapshot(ws)
        line = _late(ws, "a1", SOUND)
        self._refused(ws, before, line, f"a newer G4 round was requested (dispatch {newer})")

    def test_an_answer_whose_file_cannot_be_told_keeps_the_old_vote(self, ws):
        """The request has left the journal, and the answer names neither it nor the vote."""
        _fan_out(ws, [DIED] * 3)
        answer = {"gate": "g4", "verdict": "sound", "vote": "user", "tier": "user"}
        _append(ws, "gate_verdict", answer)
        rows = yaml.safe_load(_journal(ws).read_text())
        _journal(ws).write_text(
            yaml.safe_dump([row for row in rows if row["type"] != "gate_dispatched"])
        )
        before = _snapshot(ws)
        line = _late(ws, "a1", SOUND)
        self._refused(ws, before, line, "the user has answered G4")

    def test_a_round_whose_request_has_left_the_journal_is_still_counted(self, ws):
        """Rotation takes the oldest rows first, and the round keeps its own request."""
        _fan_out(ws, [DIED] * 3)
        rows = yaml.safe_load(_journal(ws).read_text())
        _journal(ws).write_text(
            yaml.safe_dump([row for row in rows if row["type"] != "gate_dispatched"])
        )
        assert "counts the late SOUND" in _late(ws, "a1", SOUND)

    @pytest.mark.parametrize("returned", [0, 1])
    def test_a_second_fan_out_of_the_same_request_is_newer(self, ws, returned):
        """It writes no new request, so only its open tally shows it."""
        dispatch = _fan_out(ws, [DIED] * 3)
        for n in (1, 2, 3):
            _run(DISPATCH, _agent_call("g4", n, dispatch), ws, "--event", "PreToolUse")
        for n in range(returned):
            response = {"status": "completed", "content": SOUND, "agentId": f"b{n}"}
            call = {**_agent_call("g4", n + 1, dispatch), "tool_response": response}
            _run(RETURN, call, ws, "--event", "PostToolUse")
        before = _snapshot(ws)
        line = _late(ws, "a1", SOUND)
        self._refused(
            ws, before, line, f"a newer G4 fan-out is open ({returned} of 3 returned)"
        )

    def test_a_second_fan_out_of_the_same_request_that_closed_is_newer(self, ws):
        """No newer request and no open tally: only its verdict's row shows it."""
        dispatch = _fan_out(ws, [DIED] * 3)
        for n in (1, 2, 3):
            _run(DISPATCH, _agent_call("g4", n, dispatch), ws, "--event", "PreToolUse")
        for n in (1, 2, 3):
            response = {"status": "completed", "content": UNSOUND, "agentId": f"b{n}"}
            call = {**_agent_call("g4", n, dispatch), "tool_response": response}
            _run(RETURN, call, ws, "--event", "PostToolUse")
        newest = _rows(ws, "gate_verdict")[-1]["event_id"]
        before = _snapshot(ws)
        line = _late(ws, "a1", SOUND)
        self._refused(ws, before, line, f"G4 has a newer gate_verdict ({newest})")

    def test_an_abandoned_fan_out_stands_in_the_way_until_the_next_prompt(self, ws):
        """The prompt hook discards it, and the same hand-back is then counted."""
        dispatch = _fan_out(ws, [DIED] * 3)
        _run(DISPATCH, _agent_call("g4", 1, dispatch), ws, "--event", "PreToolUse")
        assert "a newer G4 fan-out is open" in _late(ws, "a1", SOUND)
        _run(STYLE, {"session_id": SID, "prompt": "go on"}, ws)
        assert "counts the late SOUND" in _line(_send(ws, "a1"))

    @pytest.mark.parametrize("since", ["answer", "request", "nothing"])
    def test_a_round_whose_verdict_left_the_journal_is_not_reclosed(self, ws, since):
        """Rotation takes the oldest rows, so what followed it may be gone as well."""
        _fan_out(ws, [SOUND, DIED, DIED])
        if since == "answer":
            answer = {"gate": "g4", "verdict": "unsound", "vote": "user", "tally": "user"}
            _append(ws, "gate_verdict", answer)
        elif since == "request":
            _request(ws)
        ((kept),) = _rounds(ws)
        for n in range(8):
            _append(ws, "progress", {"detail": f"row {n}"})
        journal = importlib.import_module("lib.workflow_state.journal")
        journal.rotate_journal(str(_state(ws).parent), max_entries=6)
        assert _rows(ws, "gate_verdict") == []
        before = _snapshot(ws)
        line = _late(ws, "a2", SOUND)
        self._refused(
            ws, before, line,
            f"its gate_verdict {kept['verdict_event_id']} has left the live journal",
        )

    def test_the_users_answer_is_never_replaced(self, ws):
        _fan_out(ws, [DIED] * 3)
        answer = {"gate": "g4", "verdict": "sound", "vote": "user", "tally": "user"}
        owed = importlib.import_module("lib.workflow_state.owed_gates")
        assert owed.is_user_answer(answer)
        _append(ws, "gate_verdict", answer)
        before = _snapshot(ws)
        line = _late(ws, "a1", UNSOUND)
        self._refused(ws, before, line, "the user has answered G4")

    def test_a_question_already_closed_is_not_reopened_or_replaced(self, ws):
        _fan_out(ws, [SOUND, DIED, DIED])
        ((path),) = (_state(ws) / "tickets").glob("*.yaml")
        ticket = yaml.safe_load(path.read_text())
        ticket["close"] = {
            "by": "user", "at": datetime.now(timezone.utc).isoformat(), "word": "done",
            "detail": "settled by the user", "citations": [],
        }
        path.write_text(yaml.safe_dump(ticket))
        before = _snapshot(ws)
        line = _late(ws, "a2", SOUND)
        self._refused(ws, before, line, f"question ticket {ticket['id']} is closed")

    @pytest.mark.parametrize("close", [None, "settled by hand"])
    def test_a_question_whose_close_is_no_mapping_is_not_closed_yet(self, ws, close):
        """The late reply counts; text in the close's place is kept, and the line says so."""
        _fan_out(ws, [SOUND, DIED, DIED])
        ((path),) = (_state(ws) / "tickets").glob("*.yaml")
        ticket = yaml.safe_load(path.read_text())
        path.write_text(yaml.safe_dump({**ticket, "close": close}))
        line = _late(ws, "a2", SOUND)
        assert "counts the late SOUND" in line, line
        now = _questions(ws)[0]["close"]
        if close is None:
            assert now["word"] == "done"
        else:
            assert now == close
            assert f"ticket {ticket['id']} holds a 'close' that is not a mapping" in line, line

    @pytest.mark.parametrize("kind", ["supersession", "withdrawal"])
    def test_a_determination_settled_since_is_not_replaced(self, ws, kind):
        _fan_out(ws, [SOUND, SOUND, DIED])
        ((path),) = (_state(ws) / "determinations").glob("*.yaml")
        record = yaml.safe_load(path.read_text())
        record.setdefault("history", []).append(
            {"kind": kind, "author": "user", "reason": "not given"}
        )
        path.write_text(yaml.safe_dump(record))
        before = _snapshot(ws)
        line = _late(ws, "a3", UNSOUND)
        self._refused(ws, before, line, f"has had a {kind} since")

    def test_a_transcript_that_cannot_be_read_says_so(self, ws):
        _fan_out(ws, [DIED] * 3)
        before = _snapshot(ws)
        line = _line(_send(ws, "a1"))
        self._refused(ws, before, line, "its transcript could not be read")

    def test_a_vote_with_no_time_says_so(self, ws):
        """A vote tallied without one cannot tell the first reply from the late one."""
        _fan_out(ws, [DIED] * 3)
        ((kept),) = _rounds(ws)
        kept["entries"][0].pop("at")
        _set_rounds(ws, [kept])
        before = _snapshot(ws)
        self._refused(ws, before, _late(ws, "a1", SOUND), "its vote holds no time")

    def test_a_message_that_names_no_transcript_says_so(self, ws):
        _fan_out(ws, [DIED] * 3)
        before = _snapshot(ws)
        call = {
            "session_id": SID, "tool_name": "SendMessage", "tool_input": {"to": "a1"},
        }
        line = _line(_run(RETURN, call, ws, "--event", "PostToolUse"))
        self._refused(ws, before, line, "the hook input names no transcript")

    def test_a_determination_that_cannot_be_read_is_not_replaced(self, ws):
        _fan_out(ws, [SOUND, SOUND, DIED])
        ((path),) = (_state(ws) / "determinations").glob("*.yaml")
        path.unlink()
        before = _snapshot(ws)
        line = _late(ws, "a3", UNSOUND)
        self._refused(ws, before, line, path.stem)

    def test_a_journal_that_cannot_be_read_is_left_as_it_is(self, ws):
        _fan_out(ws, [DIED] * 3)
        _journal(ws).write_text("- {unclosed\n")
        before = _snapshot(ws)
        self._refused(ws, before, _late(ws, "a1", SOUND), "the earlier vote stands")

    def test_a_fan_out_that_filed_no_verdict_is_not_reclosed(self, ws):
        _fan_out(ws, [DIED] * 3)
        ((kept),) = _rounds(ws)
        _set_rounds(ws, [{**kept, "verdict_event_id": None}])
        before = _snapshot(ws)
        line = _late(ws, "a1", SOUND)
        self._refused(ws, before, line, "its fan-out wrote no gate_verdict")

    def test_a_critic_that_left_no_agent_id_is_named_and_not_counted(self, ws):
        _fan_out(ws, [SOUND, DIED, DIED], ids=("a1", "a2", None))
        _meta(ws, "a9")
        before = _snapshot(ws)
        _transcript(ws, "a9", SOUND)
        line = _line(_send(ws, "a9"))
        assert line.startswith("[ivy-gate] G4 late reply of agent a9 not counted")
        assert _snapshot(ws) == before

    def test_only_a_critic_of_that_fan_out_is_told_a_vote_left_no_agent_id(self, ws):
        dispatch = _fan_out(ws, [SOUND, SOUND, DIED], ids=("a1", "a2", None))
        for agent, description, told in (
            ("b1", f"G4 critic 3 (dispatch {dispatch})", True),
            ("b2", "G4 critic 3 (dispatch 0123456789ab)", False),
            ("b3", "G3 critic 3", False),
        ):
            _meta(ws, agent, description=description)
            _transcript(ws, agent, SOUND)
            assert _quiet(_send(ws, agent)) is not told, description

    def test_a_vote_with_no_agent_id_that_was_read_is_nobodys_to_fill(self, ws):
        _fan_out(ws, [SOUND, DIED, SOUND], ids=("a1", "a2", None))
        _meta(ws, "a9")
        _transcript(ws, "a9", SOUND)
        assert _quiet(_send(ws, "a9"))


class TestWhatOnlyARaceShows:
    """The hook run in this process, so that one step can be replaced."""

    def _hook(self, ws, monkeypatch, payload=None):
        """The hook's module, given one ``SendMessage`` to critic 1, or ``payload``."""
        spec = importlib.util.spec_from_file_location("_late_reply", RETURN)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        payload = payload or {
            "session_id": SID,
            "transcript_path": str(ws / "transcripts" / f"{SID}.jsonl"),
            "tool_name": "SendMessage",
            "tool_input": {"to": "a1"},
        }
        # Not stdin: the reader keeps a process's first payload for every later test.
        monkeypatch.setattr(
            sys.modules[module.read_stdin.__module__], "_last_stdin", payload
        )
        monkeypatch.setattr(sys, "argv", [str(RETURN), "--event", "PostToolUse"])
        return module

    def test_a_request_written_after_the_check_is_still_newer(self, ws, monkeypatch, capsys):
        """The journal is asked again under its lock, as the row is written."""
        _fan_out(ws, [DIED] * 3)
        _transcript(ws, "a1", SOUND)
        module = self._hook(ws, monkeypatch)
        earlier = module.load_entries(_journal(ws))
        _request(ws)
        monkeypatch.setattr(module, "load_entries", lambda path: earlier)
        before = _snapshot(ws)
        assert module.main() == 0
        line = _line(json.loads(capsys.readouterr().out))
        assert "not counted: the journal took no new gate_verdict (SOUND read)" in line
        assert _snapshot(ws) == before

    def test_a_fan_out_that_cannot_be_kept_still_says_its_verdict(
        self, ws, monkeypatch, capsys
    ):
        """Whatever goes wrong there, the verdict's row is written and its line owed."""
        module = self._hook(ws, monkeypatch, _two_of_three(ws))
        update = module.SideState.update

        def broken(self, slot, *args, **kwargs):
            if slot is module.CLOSED_ROUNDS:
                raise RuntimeError("no such value")
            return update(self, slot, *args, **kwargs)

        monkeypatch.setattr(module.SideState, "update", broken)
        assert module.main() == 0
        line = _line(json.loads(capsys.readouterr().out))
        assert "[ivy-gate] G4 SOUND by 3-of-3 asymmetric vote" in line
        assert "; not kept for a late reply (RuntimeError)" in line
        assert "a closed fan-out was not kept: no such value" in line

    def test_a_wait_that_ends_during_the_read_drops_no_other_fan_out(
        self, ws, monkeypatch, capsys
    ):
        """The store takes an OSError for an absent slot, and would write over it."""
        _fan_out(ws, [DIED] * 3, gate="g3", ids=("c1", "c2", "c3"))
        before = _rounds(ws)
        module = self._hook(ws, monkeypatch, _two_of_three(ws))
        read_text = Path.read_text

        def slow(path, *args, **kwargs):
            if path.name == module.CLOSED_ROUNDS.name:
                time.sleep(2)
            return read_text(path, *args, **kwargs)

        monkeypatch.setattr(Path, "read_text", slow)
        assert module.main() == 0
        monkeypatch.setattr(Path, "read_text", read_text)
        line = _line(json.loads(capsys.readouterr().out))
        assert "[ivy-gate] G4 SOUND by 3-of-3 asymmetric vote" in line
        assert "; not kept for a late reply (" in line
        assert _rounds(ws) == before

    @pytest.mark.parametrize("step", ["open", "fsync"])
    def test_a_wait_that_ends_inside_the_write_leaves_no_file(
        self, ws, monkeypatch, capsys, step
    ):
        """The alarm can fire at any step, also just after the file was made."""
        module = self._hook(ws, monkeypatch, _two_of_three(ws))
        prefix = f".{module.CLOSED_ROUNDS.name}."
        steps = {"open": os.open, "fsync": os.fsync}
        made: dict[int, Path] = {}

        def slow_open(path, *args, **kwargs):
            fd = steps["open"](path, *args, **kwargs)
            if Path(path).name.startswith(prefix):
                made[fd] = Path(path)
                if step == "open":
                    time.sleep(2)
            return fd

        def slow_fsync(fd):
            if fd in made and step == "fsync":
                time.sleep(2)
            return steps["fsync"](fd)

        monkeypatch.setattr(os, "open", slow_open)
        monkeypatch.setattr(os, "fsync", slow_fsync)
        assert module.main() == 0
        assert "; not kept for a late reply (" in capsys.readouterr().out
        (path,) = made.values()
        assert [p.name for p in path.parent.iterdir() if p.name.startswith(prefix)] == []

    @pytest.mark.parametrize("installed", [None, lambda *_: None])
    def test_an_alarm_that_comes_after_the_wait_ends_nothing(
        self, ws, monkeypatch, capsys, installed
    ):
        """By default an alarm ends the process, and the verdict's line with it."""
        module = self._hook(ws, monkeypatch, _two_of_three(ws))
        before = signal.signal(signal.SIGALRM, installed or signal.SIG_DFL)
        try:
            assert module.main() == 0
            left, timer = signal.getsignal(signal.SIGALRM), signal.getitimer(signal.ITIMER_REAL)
        finally:
            signal.signal(signal.SIGALRM, before)
        assert "not kept" not in capsys.readouterr().out
        assert left == (installed or signal.SIG_IGN)
        assert timer == (0.0, 0.0)

    def test_a_store_that_takes_no_update_says_so(self, ws, monkeypatch, capsys):
        _fan_out(ws, [DIED] * 3)
        _transcript(ws, "a1", SOUND)
        module = self._hook(ws, monkeypatch)
        monkeypatch.setattr(module.SideState, "update", lambda *a, **k: None)
        assert module.main() == 0
        line = _line(json.loads(capsys.readouterr().out))
        assert "not counted: the closed fan-outs could not be updated" in line

    def test_a_fan_out_dropped_since_the_first_read_says_so(self, ws, monkeypatch, capsys):
        _fan_out(ws, [DIED] * 3)
        _transcript(ws, "a1", SOUND)
        module = self._hook(ws, monkeypatch)
        monkeypatch.setattr(module.SideState, "update", lambda self, slot, fn: fn(None))
        assert module.main() == 0
        line = _line(json.loads(capsys.readouterr().out))
        assert "not counted: its fan-out is no longer kept" in line

    def test_a_question_that_cannot_be_closed_is_named(self, ws, monkeypatch, capsys):
        """The determination stands beside it, so the line warns of the open ticket."""
        _fan_out(ws, [SOUND, DIED, DIED], ids=("a2", "a1", "a3"))
        _transcript(ws, "a1", SOUND)
        module = self._hook(ws, monkeypatch)
        records = sys.modules["lib.workflow_state.gate_records"]

        def refused(*args, **kwargs):
            raise records.RecordRefused("it moved")

        monkeypatch.setattr(records, "close_question", refused)
        assert module.main() == 0
        line = _line(json.loads(capsys.readouterr().out))
        assert "counts the late SOUND" in line
        assert "question ticket not closed: it moved" in line
        assert "closed question ticket" not in line
        assert len(_standing(ws)) == 1
        assert "close" not in _questions(ws)[0]


#: The ``Agent`` result of a call that comes back as its agent starts, by the keys that
#: Claude Code 2.1.306 gave thirty critics of one session.
LAUNCH = {
    "isAsync": True,
    "status": "async_launched",
    "description": "<description>",
    "prompt": "<critic prompt>",
    "outputFile": "<output file>",
    "canReadOutputFile": True,
    "canContinueAgent": True,
    "resolvedModel": "claude-sonnet-5",
}

#: The same for an agent that runs as a teammate in the dispatching process.
TEAMMATE = {
    "status": "teammate_spawned",
    "agentId": "acritic-0123456789abcdef",
    "agent_id": "acritic-0123456789abcdef",
    "agent_type": CRITIC,
    "teammate_id": "critic@session-01234567",
    "team_name": "session-01234567",
    "name": "critic",
    "color": "blue",
    "prompt": "<critic prompt>",
    "outputFile": "<output file>",
    "is_splitpane": False,
    "plan_mode_required": False,
    "tmux_session_name": "in-process",
    "tmux_window_name": "in-process",
    "tmux_pane_id": "in-process",
    "model": "claude-sonnet-5",
    "resolvedModel": "claude-sonnet-5",
}


class TestACriticInTheBackground:
    def _dispatch(self, ws, gate="g4", request=True) -> str | None:
        """Request the gate and dispatch its three critics; the request's id."""
        dispatch = _request(ws, gate) if request else None
        for n in (1, 2, 3):
            _run(DISPATCH, _agent_call(gate, n, dispatch), ws, "--event", "PreToolUse")
        return dispatch

    def _launch(self, ws, n, dispatch=None, gate="g4", **changed) -> dict:
        """The hook on the result of critic *n*'s call, which came back at its start."""
        response = {"agentId": f"a{n}", **LAUNCH, **changed}
        call = {**_agent_call(gate, n, dispatch), "tool_response": response}
        return _run(RETURN, call, ws, "--event", "PostToolUse")

    def _all_launched(self, ws) -> str | None:
        dispatch = self._dispatch(ws)
        for n in (1, 2, 3):
            self._launch(ws, n, dispatch)
        return dispatch

    def _stop(self, ws, agent, handed_back=None, *, text="") -> dict:
        """The hook on one critic's stop, which handed back a report or ended on *text*."""
        if handed_back is not None:
            _transcript(ws, agent, handed_back)
        return _run(RETURN, self._stop_payload(ws, agent, text), ws)

    def _stop_payload(self, ws, agent, text) -> dict:
        return {
            "session_id": SID,
            "transcript_path": str(ws / "transcripts" / f"{SID}.jsonl"),
            "hook_event_name": "SubagentStop",
            "stop_hook_active": False,
            "agent_id": agent,
            "agent_type": CRITIC,
            "agent_transcript_path": str(_subagents(ws) / f"agent-{agent}.jsonl"),
            "last_assistant_message": text,
        }

    def _demand(self, ws, agent, text) -> None:
        """Write the transcript of a critic that ended on *text* and is sent back."""
        from lib.transcript_tail import HAND_BACK_DEMAND

        said = {"content": [{"type": "text", "text": text}]}
        rows = [
            {"type": "assistant", "message": said},
            {"type": "user", "isMeta": True, "message": {"content": HAND_BACK_DEMAND}},
        ]
        path = _subagents(ws) / f"agent-{agent}.jsonl"
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))

    def _keeps_again(self, ws, seconds) -> threading.Timer:
        """Take the closed fan-outs away, and put them back after *seconds*."""
        rounds = _rounds(ws)
        _set_rounds(ws, [])
        timer = threading.Timer(seconds, _set_rounds, (ws, rounds))
        timer.start()
        return timer

    def _stop_here(self, ws, monkeypatch, agent, text):
        """The hook's module, given one critic's stop, to run in this process."""
        payload = self._stop_payload(ws, agent, text)
        module = TestWhatOnlyARaceShows._hook(self, ws, monkeypatch, payload)
        monkeypatch.setattr(sys, "argv", [str(RETURN)])
        return module

    def _return(self, ws, n, text, dispatch) -> dict:
        """The hook on the result of critic *n*'s call, which waited for its report."""
        response = {"status": "completed", "content": text, "agentId": f"a{n}"}
        call = {**_agent_call("g4", n, dispatch), "tool_response": response}
        return _run(RETURN, call, ws, "--event", "PostToolUse")

    def _votes(self, ws, gate="g4") -> list[str]:
        from lib.gate_tally import tally_entries
        from lib.side_state import GATE_TALLY, side_state

        opened = side_state({"session_id": SID}).read(GATE_TALLY, gate)
        return [entry["verdict"] for entry in tally_entries(opened)]

    @pytest.mark.parametrize(
        "launch",
        [
            {},
            # No saved result shows the other keys of this one.
            {"status": "remote_launched"},
            TEAMMATE,
            {**TEAMMATE, "is_splitpane": True, "tmux_pane_id": "%7"},
        ],
        ids=["background", "remote", "teammate", "teammate-in-its-own-process"],
    )
    def test_a_launch_is_no_vote(self, ws, launch):
        dispatch = self._dispatch(ws)
        said = [self._launch(ws, n, dispatch, **launch) for n in (1, 2, 3)]
        assert _verdicts(ws) == []
        assert _rows(ws, "error") == []
        assert self._votes(ws) == []
        line = _line(said[0])
        assert "[ivy-gate] recorded 1 critic launch" in line
        assert "G4 critic 1 runs in the background" in line
        # Not promised: the stop of a critic elsewhere never reaches this hook.
        assert "counted when it stops in this session" in line
        assert "one in a process or session of its own does not" in line
        assert "its event_id" in line, "what the vote recorded is found by this id"
        assert f"dispatch_event_id {dispatch}, newer than this launch at " in line
        assert "only when the journal holds none for this round" in line

    def test_a_launch_names_its_own_rounds_dispatch_beside_an_earlier_verdict(self, ws):
        """A round that stays short leaves the journal with the earlier round's row."""
        _fan_out(ws, [SOUND] * 3)
        dispatch = self._dispatch(ws)
        line = _line(self._launch(ws, 1, dispatch))
        ((earlier),) = _verdicts(ws)
        assert earlier["dispatch_event_id"] not in line
        assert f"dispatch_event_id {dispatch}, newer than this launch at " in line

    @pytest.mark.parametrize("agent", ["a1", None], ids=["recorded", "refused"])
    def test_a_launch_gives_its_time_as_the_journal_writes_one(self, ws, agent):
        """Of two rounds on one dispatch row, only the time tells the verdicts apart."""
        _fan_out(ws, [SOUND] * 3)
        dispatch = self._dispatch(ws)
        said = self._launch(ws, 1, dispatch, agentId=agent)
        line = said["hookSpecificOutput"]["additionalContext"]
        written = line.split("newer than this launch at ")[1].split(")")[0]
        at = datetime.fromisoformat(written)
        ((earlier),) = _rows(ws, "gate_verdict")
        assert at.utcoffset() == timedelta(0)
        assert datetime.fromisoformat(earlier["ts"]) < at < datetime.now(timezone.utc)

    def test_a_g0_launch_names_no_dispatch_id_its_verdict_would_lack(self, ws):
        self._dispatch(ws, "g0", request=False)
        line = _line(self._launch(ws, 1, gate="g0"))
        assert "G0 gate_verdict for this dispatch (newer than this launch at " in line
        assert "dispatch_event_id" not in line

    def test_a_teammate_in_this_process_votes_at_its_stop(self, ws):
        dispatch = self._dispatch(ws)
        self._launch(ws, 1, dispatch, **TEAMMATE)
        self._stop(ws, TEAMMATE["agentId"], SOUND)
        assert self._votes(ws) == ["SOUND"]

    def test_the_replies_are_counted_as_the_critics_stop(self, ws):
        dispatch = self._all_launched(ws)
        first = self._stop(ws, "a2", SOUND)
        assert "G4 verdict 1 of 3 recorded (SOUND)" in first["systemMessage"]
        self._stop(ws, "a1", text=SOUND)
        last = self._stop(ws, "a3", f"{ABSTAIN}\n\nREASON: no trace")

        (verdict,) = _verdicts(ws)
        assert (verdict["verdict"], verdict["vote"]) == ("sound", "2-of-3")
        assert verdict["tally"] == "SOUND/SOUND/ABSTAIN"
        assert verdict["dispatch_event_id"] == dispatch
        assert last["systemMessage"].startswith("[ivy-gate] G4 SOUND by 2-of-3")
        # Context at a stop would start another turn of the critic that stopped.
        assert "hookSpecificOutput" not in last
        assert _rows(ws, "error") == []

    def test_a_vote_says_as_much_of_its_critic_as_one_in_the_foreground(self, ws):
        self._all_launched(ws)
        for n in (3, 1, 2):
            self._stop(ws, f"a{n}", SOUND)
        ((closed),) = _rounds(ws)
        kept = [
            {key: entry[key] for key in ("call", "number", "model", "agent_id", "prompt")}
            for entry in closed["entries"]
        ]
        prompt = {
            "digest": _digest("<critic prompt>"),
            "size": len("<critic prompt>"),
            "sub_kind": "prompt",
        }
        assert kept == [
            {
                "call": f"toolu_g4_{n}",
                "number": n,
                "model": "claude-sonnet-5",
                "agent_id": f"a{n}",
                "prompt": prompt,
            }
            for n in (3, 1, 2)
        ]
        ((determination),) = _standing(ws)
        assert determination["ai_stamp"]["models"] == ["claude-sonnet-5"]

    def test_the_stamp_is_read_from_the_session_that_dispatched_the_critic(self, ws):
        """The critic's own transcript holds another version and not the call."""
        self._all_launched(ws)
        row = {
            "type": "assistant",
            "version": "2.1.358",
            "message": {
                "model": "claude-opus-5-5",
                "content": [{"type": "tool_use", "id": "toolu_g4_3", "name": "Agent"}],
            },
        }
        session = ws / "transcripts" / f"{SID}.jsonl"
        session.parent.mkdir(exist_ok=True)
        session.write_text(json.dumps(row) + "\n")
        for n in (1, 2, 3):
            said = self._stop(ws, f"a{n}", SOUND)["systemMessage"]

        ((determination),) = _standing(ws)
        assert determination["ai_stamp"]["claude_code_version"] == "2.1.358"
        assert "was not in" not in said, said

    def test_the_records_of_a_vote_are_found_by_its_verdicts_event_id(self, ws):
        """No line at a stop names them to the orchestrator, which searches for the id."""
        self._all_launched(ws)
        for n in (1, 2, 3):
            self._stop(ws, f"a{n}", UNSOUND)
        ((verdict),) = _rows(ws, "gate_verdict")
        for folder in ("determinations", "tickets"):
            ((record),) = (_state(ws) / folder).glob("*.yaml")
            assert verdict["event_id"] in record.read_text()

    def test_a_stop_that_is_sent_back_is_not_counted_and_the_next_one_is(self, ws):
        self._all_launched(ws)
        self._demand(ws, "a1", UNSOUND)
        sent_back = self._stop(ws, "a1", text=UNSOUND)
        assert "its hand-back is pending; the next stop is read" in sent_back["systemMessage"]
        assert self._votes(ws) == []
        self._stop(ws, "a1", SOUND)
        assert self._votes(ws) == ["SOUND"]

    def test_a_critic_that_stops_again_has_voted(self, ws):
        self._all_launched(ws)
        self._stop(ws, "a1", SOUND)
        again = self._stop(ws, "a1", UNSOUND)
        assert "its dispatch has voted in the open G4 round" in again["systemMessage"]
        assert self._votes(ws) == ["SOUND"]

    def test_a_stop_with_nothing_to_read_leaves_the_gate_owed(self, ws):
        self._all_launched(ws)
        said = self._stop(ws, "a1")["systemMessage"]
        assert said.startswith("[ivy-noop] G4 critic reply not tallied: ")
        assert "no hand-back was found" in said
        assert self._votes(ws) == []
        assert _rows(ws, "error") == []

    def test_an_unreadable_reply_votes_and_a_resumption_fills_it(self, ws):
        self._all_launched(ws)
        said = self._stop(ws, "a1", text="The property looks fine.")["systemMessage"]
        assert said.startswith("[ivy-return] return_shape_violation appended to journal")
        assert "G4 verdict 1 of 3 recorded (UNREADABLE)" in said
        for n in (2, 3):
            self._stop(ws, f"a{n}", UNSOUND if n == 2 else SOUND)
        assert "counts the late UNSOUND of critic 1" in _late(ws, "a1", UNSOUND)
        assert [v["verdict"] for v in _verdicts(ws)] == ["abstain", "unsound"]

    @pytest.mark.parametrize("ground", ["background", "foreground"])
    @pytest.mark.parametrize("handed_back", [True, False], ids=["hand-back", "text"])
    def test_a_resumed_critic_fills_its_unreadable_vote_in_the_open_round(
        self, ws, ground, handed_back
    ):
        """Two SOUND votes beside a lost UNSOUND would let the gate pass."""
        dispatch = self._dispatch(ws)
        for n in (2, 3):
            self._launch(ws, n, dispatch)
        if ground == "background":
            self._launch(ws, 1, dispatch)
            self._stop(ws, "a1", text="The property looks fine.")
        else:
            self._return(ws, 1, DIED, dispatch)
        self._stop(ws, "a2", SOUND)
        assert self._votes(ws) == ["UNREADABLE", "SOUND"]

        report = {"handed_back": UNSOUND} if handed_back else {"text": UNSOUND}
        said = self._stop(ws, "a1", **report)["systemMessage"]

        assert "G4 verdict 2 of 3 recorded (UNSOUND), in place of its UNREADABLE" in said
        assert self._votes(ws) == ["UNSOUND", "SOUND"]
        assert _verdicts(ws) == []
        last = self._stop(ws, "a3", SOUND)
        ((verdict),) = _verdicts(ws)
        assert (verdict["tally"], verdict["verdict"]) == ("UNSOUND/SOUND/SOUND", "abstain")
        assert last["systemMessage"].startswith("[ivy-gate] G4 ABSTAIN by ")
        assert _held(ws) == ["g4"]

    def test_a_vote_filled_in_the_open_round_stands(self, ws):
        self._all_launched(ws)
        self._stop(ws, "a1", text="The property looks fine.")
        self._stop(ws, "a1", text=UNSOUND)
        again = self._stop(ws, "a1", text=SOUND)
        assert "its dispatch has voted in the open G4 round" in again["systemMessage"]
        assert self._votes(ws) == ["UNSOUND"]

    def test_a_report_older_than_the_vote_does_not_fill_it(self, ws):
        """The critic's result was unreadable though its transcript holds a verdict."""
        dispatch = self._dispatch(ws)
        self._return(ws, 1, DIED, dispatch)
        _transcript(ws, "a1", SOUND, seconds=-3600)
        said = self._stop(ws, "a1")["systemMessage"]
        assert said.startswith("[ivy-noop] G4 critic reply not tallied: ")
        assert self._votes(ws) == ["UNREADABLE"]

    @pytest.mark.parametrize("handed_back", [True, False], ids=["hand-back", "text"])
    def test_a_resumption_that_ends_after_the_round_is_counted_at_its_stop(
        self, ws, handed_back
    ):
        """The message returns while the critic runs, so it finds no answer yet."""
        _fan_out(ws, [SOUND, SOUND, DIED])
        first = _rows(ws, "gate_verdict")[0]["event_id"]
        ((passed),) = _standing(ws)
        _transcript(ws, "a3", DIED, seconds=-3600)
        early = _line(_send(ws, "a3"))
        assert "its UNREADABLE vote stands" in early
        assert "counted when it stops in this session" in early
        assert "once it and any other resumed critic of the round are reported as" in early
        assert "read in the journal this round's newest G4 gate_verdict" in early
        assert f"when none is newer than {first}, the vote stands" in early

        report = {"handed_back": UNSOUND} if handed_back else {"text": UNSOUND}
        said = self._stop(ws, "a3", **report)

        assert "hookSpecificOutput" not in said, "context would start another turn of it"
        assert said["systemMessage"].startswith("[ivy-gate] G4 ABSTAIN by ")
        newest = _verdicts(ws)[-1]
        assert (newest["tally"], newest["supersedes"]) == ("SOUND/SOUND/UNSOUND", first)
        assert "counts the late UNSOUND of critic 3" in said["systemMessage"]
        assert f"withdrew determination {passed['id']}" in said["systemMessage"]
        assert _held(ws) == ["g4"]

    def test_two_messages_after_the_close_lead_to_the_last_row_of_the_round(self, ws):
        """The second answer supersedes the first one's row, not the one that was named."""
        self._two_resumed(ws, "closed")
        ((first),) = _rows(ws, "gate_verdict")
        lines = [_line(_send(ws, agent)) for agent in ("a1", "a2")]
        self._stop(ws, "a1", SOUND)
        self._stop(ws, "a2", UNSOUND)

        rows = _rows(ws, "gate_verdict")
        assert [row["payload"]["verdict"] for row in rows] == ["abstain", "sound", "abstain"]
        assert [row["payload"].get("supersedes") for row in rows] == [
            None, *(row["event_id"] for row in rows[:-1])
        ]
        for line in lines:
            assert "once it and any other resumed critic of the round are" in line
            assert "this round's newest G4 gate_verdict" in line
            assert f"when none is newer than {first['event_id']}, the vote stands" in line
            assert "that supersedes" not in line
        assert _held(ws) == ["g4"]

    def test_the_message_that_ends_after_that_stop_gives_the_gates_line(self, ws):
        """Of the two, only the message's result reaches the orchestrator."""
        _fan_out(ws, [SOUND, SOUND, DIED])
        self._stop(ws, "a3", UNSOUND)
        before = _snapshot(ws)
        line = _counted_line(_send(ws, "a3"), "critic 3 (agent a3)")
        assert line.startswith("[ivy-gate] G4 ABSTAIN by ")
        assert _snapshot(ws) == before, "one critic never has two votes"
        assert "its vote UNSOUND was already read and stands" in _line(_send(ws, "a3"))

    @pytest.mark.parametrize("closes", ["its-own-vote", "a-later-vote"])
    def test_that_message_gives_the_line_of_a_round_that_was_still_open(self, ws, closes):
        """The stop gave the vote in the open round, and the message came back later."""
        self._all_launched(ws)
        if closes == "its-own-vote":
            resumed, other = 3, 1
            for n in (1, 2):
                self._stop(ws, f"a{n}", SOUND)
            self._stop(ws, "a3")
            self._stop(ws, "a3", UNSOUND)
        else:
            resumed, other = 1, 3
            self._stop(ws, "a1", text="The property looks fine.")
            self._stop(ws, "a2", SOUND)
            self._stop(ws, "a1", UNSOUND)
            self._stop(ws, "a3", SOUND)
        before = _snapshot(ws)

        who = f"critic {resumed} (agent a{resumed})"
        line = _counted_line(_send(ws, f"a{resumed}"), who)

        assert line.startswith("[ivy-gate] G4 ABSTAIN by ")
        assert "the gate is held" in line
        assert _snapshot(ws) == before
        for n, vote in ((resumed, UNSOUND), (other, SOUND)):
            said = _line(_send(ws, f"a{n}"))
            value = "UNSOUND" if vote == UNSOUND else "SOUND"
            assert f"its vote {value} was already read and stands" in said

    @pytest.mark.parametrize("answers_again", ["in-the-closed-round", "in-the-open-round"])
    @pytest.mark.parametrize("again", [SOUND, UNSOUND], ids=["another", "the-same"])
    def test_a_later_message_is_told_that_another_answer_is_not_counted(
        self, ws, answers_again, again
    ):
        """The first message returned early, so none has given the gate's line yet."""
        self._all_launched(ws)
        if answers_again == "in-the-closed-round":
            resumed = "a3"
            for n in (1, 2):
                self._stop(ws, f"a{n}", SOUND)
            self._stop(ws, resumed)
        else:
            resumed = "a1"
            self._stop(ws, resumed, text="The property looks fine.")
        assert "was resumed while its round is open" in _line(_send(ws, resumed))
        for text in (UNSOUND, again):
            self._stop(ws, resumed, text=text)
        if answers_again == "in-the-open-round":
            for n in (2, 3):
                self._stop(ws, f"a{n}", SOUND)
        ((verdict),) = _verdicts(ws)
        assert verdict["verdict"] == "abstain"

        said = _send(ws, resumed)

        if again == UNSOUND:
            # As when two copies of the plugin read one stop: the gate's line is still news.
            line = _counted_line(said, f"critic {resumed[1]} (agent {resumed})")
            assert line.startswith("[ivy-gate] G4 ABSTAIN by ")
        else:
            line = _line(said)
            assert "not counted: its vote UNSOUND was already read and stands" in line

    def test_that_message_repeats_no_line_of_a_round_without_a_gate_verdict(self, ws):
        """Nothing can say whether a newer round has overtaken it."""
        self._dispatch(ws, request=False)
        for n in (1, 2, 3):
            self._launch(ws, n)
        for n in (1, 2):
            self._stop(ws, f"a{n}", SOUND)
        self._stop(ws, "a3")
        self._stop(ws, "a3", UNSOUND)
        assert _line(_send(ws, "a3")).startswith(
            "[ivy-gate] G4 critic 3 (agent a3) was counted when it stopped (UNSOUND) and "
            "stands; another answer from it changes nothing; its gate line is not "
            "repeated: its fan-out wrote no gate_verdict"
        )
        assert "its vote UNSOUND was already read and stands" in _line(_send(ws, "a3"))

    def test_that_message_says_that_the_answer_it_asks_for_cannot_count(self, ws):
        """Else the orchestrator waits for it: its stop says so to the user alone."""
        self._two_resumed(ws, "closed")
        self._stop(ws, "a1", UNSOUND)
        _counted_line(_send(ws, "a1"), "critic 1 (agent a1)")
        said = self._stop(ws, "a1", SOUND)["systemMessage"]
        assert said.startswith("[ivy-noop] ")
        assert _verdicts(ws)[-1]["tally"] == "UNSOUND/UNREADABLE/SOUND"

    def test_an_answer_that_the_message_counted_is_not_said_to_be_the_stops(self, ws):
        """The stop before it had read no verdict."""
        self._all_launched(ws)
        for n in (1, 2):
            self._stop(ws, f"a{n}", SOUND)
        self._stop(ws, "a3")
        self._stop(ws, "a3", text="The property looks fine.")
        assert "counts the late UNSOUND of critic 3" in _late(ws, "a3", UNSOUND)
        assert "its vote UNSOUND was already read and stands" in _line(_send(ws, "a3"))

    def test_a_message_gives_the_newest_line_of_its_gate(self, ws):
        """The other critic's late vote has changed the outcome since."""
        _fan_out(ws, [SOUND, DIED, DIED])
        self._stop(ws, "a2", SOUND)
        self._stop(ws, "a3", UNSOUND)
        for n in (2, 3):
            line = _counted_line(_send(ws, f"a{n}"), f"critic {n} (agent a{n})")
            assert line.startswith("[ivy-gate] G4 ABSTAIN by "), n

    def test_a_stop_after_the_message_counted_its_answer_adds_no_vote(self, ws):
        _fan_out(ws, [SOUND, SOUND, DIED])
        _late(ws, "a3", UNSOUND)
        before = _snapshot(ws)
        said = self._stop(ws, "a3")["systemMessage"]
        assert said.startswith("[ivy-noop] ")
        assert "its vote UNSOUND was already read and stands" in said
        assert _snapshot(ws) == before

    @pytest.mark.parametrize("text", ["I could not finish.", ""])
    def test_a_late_stop_without_a_verdict_changes_nothing(self, ws, text):
        _fan_out(ws, [SOUND, SOUND, DIED])
        before, rounds = _snapshot(ws), _rounds(ws)
        said = self._stop(ws, "a3", text=text)["systemMessage"]
        assert said.startswith("[ivy-noop] G4 critic 3 (agent a3) replied late; not counted")
        assert (_snapshot(ws), _rounds(ws)) == (before, rounds)

    def test_a_late_stop_yields_to_a_newer_round(self, ws):
        _fan_out(ws, [SOUND, SOUND, DIED])
        newer = _request(ws)
        before = _snapshot(ws)
        said = self._stop(ws, "a3", UNSOUND)["systemMessage"]
        assert f"not counted: a newer G4 round was requested (dispatch {newer})" in said
        assert _snapshot(ws) == before

    @pytest.mark.parametrize("kept_after", [0, 0.4], ids=["kept", "being-kept"])
    def test_an_answer_whose_round_closes_as_it_is_read_is_counted_there(
        self, ws, monkeypatch, capsys, kept_after
    ):
        """A stop on plain text waits for a row, and the third vote can come meanwhile."""
        self._all_launched(ws)
        self._stop(ws, "a1", text="The property looks fine.")
        self._stop(ws, "a2", SOUND)
        module = self._stop_here(ws, monkeypatch, "a1", UNSOUND)
        keeping = []

        def closes_meanwhile(*_):
            self._stop(ws, "a3", SOUND)
            if kept_after:
                keeping.append(self._keeps_again(ws, kept_after))
            return False

        monkeypatch.setattr(module, "hand_back_demanded", closes_meanwhile)
        assert module.main() == 0
        for timer in keeping:
            timer.join()
        said = json.loads(capsys.readouterr().out)["systemMessage"]
        assert said.startswith("[ivy-gate] G4 ABSTAIN by ")
        assert "counts the late UNSOUND of critic 1" in said
        tallies = [v["tally"] for v in _verdicts(ws)]
        assert tallies == ["UNREADABLE/SOUND/SOUND", "UNSOUND/SOUND/SOUND"]
        assert _held(ws) == ["g4"]

    def test_a_stop_waits_for_a_round_that_is_being_kept(self, ws, monkeypatch, capsys):
        """The critic is then neither in the open round nor among the closed ones."""
        _fan_out(ws, [SOUND, SOUND, DIED])
        module = self._stop_here(ws, monkeypatch, "a3", UNSOUND)
        monkeypatch.setattr(module, "hand_back_demanded", lambda *_: False)
        keeping = self._keeps_again(ws, 0.4)
        assert module.main() == 0
        keeping.join()
        assert "counts the late UNSOUND of critic 3" in capsys.readouterr().out

    def test_the_first_stop_of_a_critic_in_the_foreground_waits_for_nothing(
        self, ws, monkeypatch, capsys
    ):
        """Its result is still to come, so its round cannot have closed."""
        self._dispatch(ws)
        module = self._stop_here(ws, monkeypatch, "a1", SOUND)

        def waits(_):
            raise AssertionError("the stop waited")

        monkeypatch.setattr(time, "sleep", waits)
        assert module.main() == 0
        assert "read where it was returned, not here" in capsys.readouterr().out

    def test_a_message_that_finds_the_round_open_says_when_the_answer_counts(self, ws):
        """The third vote can close the gate before the critic is done."""
        self._all_launched(ws)
        self._stop(ws, "a1", text="The property looks fine.")
        self._stop(ws, "a2", SOUND)
        _meta(ws, "a1", name="first")
        for to in ("a1", "first"):
            line = _line(_send(ws, to))
            assert line.startswith("[ivy-gate] G4 critic 1 (agent a1) was resumed while")
            assert "its round is open (2 of 3 returned)" in line
            assert "before you route on G4" in line
            assert "read this round's newest G4 gate_verdict in the journal then" in line
        assert self._votes(ws) == ["UNREADABLE", "SOUND"]

    @pytest.mark.parametrize("ground", ["background", "foreground"])
    def test_a_gate_that_closes_while_a_resumed_critic_runs_says_to_wait_for_it(
        self, ws, ground
    ):
        """Two SOUND votes close it, and the answer still to come can be an UNSOUND."""
        dispatch = self._dispatch(ws)
        if ground == "background":
            for n in (1, 2, 3):
                self._launch(ws, n, dispatch)
            self._stop(ws, "a1", text="The property looks fine.")
        else:
            self._return(ws, 1, DIED, dispatch)
        _send(ws, "a1")
        if ground == "background":
            self._stop(ws, "a2", SOUND)
            line = self._stop(ws, "a3", SOUND)["systemMessage"]
        else:
            self._return(ws, 2, SOUND, dispatch)
            said = self._return(ws, 3, SOUND, dispatch)
            line = said["hookSpecificOutput"]["additionalContext"]
            assert line in said["systemMessage"]

        assert line.startswith("[ivy-gate] G4 SOUND by 2-of-3 asymmetric vote")
        assert "; wait for critic 1 (agent a1), resumed and not seen to stop" in line
        assert "read this round's newest G4 gate_verdict in the journal" in line
        assert "proceed" not in line
        ((first),) = _rows(ws, "gate_verdict")
        assert first["payload"]["verdict"] == "sound", "the vote is the vote"
        assert _held(ws) == []

        late = self._stop(ws, "a1", UNSOUND)["systemMessage"]
        assert late.startswith("[ivy-gate] G4 ABSTAIN by ")
        assert "wait for" not in late
        assert _verdicts(ws)[-1]["supersedes"] == first["event_id"]

    def test_a_gate_without_a_row_sends_no_reader_to_the_journal(self, ws):
        """The late answer is counted by nobody else then."""
        self._dispatch(ws, request=False)
        for n in (1, 2, 3):
            self._launch(ws, n)
        for n in (1, 2):
            self._stop(ws, f"a{n}", text="The property looks fine.")
            _send(ws, f"a{n}")
        line = self._stop(ws, "a3", SOUND)["systemMessage"]
        assert "wait for critic 1 (agent a1) and critic 2 (agent a2), resumed and " in line
        assert "count the three replies by hand -- not journalled" in line
        assert "newest G4 gate_verdict" not in line

    def _two_resumed(self, ws, sent) -> str:
        """Two critics resumed over their unreadable votes, and the third SOUND.

        Args:
            sent: Whether both were sent their message ``"before"`` the gate closed or
                ``"after"`` it; ``"closed"`` leaves the messages to the test.

        Returns:
            The gate's line at its first close.
        """
        self._all_launched(ws)
        for n in (1, 2):
            self._stop(ws, f"a{n}", text="The property looks fine.")
        if sent != "before":
            first = self._stop(ws, "a3", SOUND)["systemMessage"]
            for n in (1, 2):
                _transcript(ws, f"a{n}", DIED, seconds=-3600)
        if sent != "closed":
            for n in (1, 2):
                _send(ws, f"a{n}")
        if sent == "before":
            first = self._stop(ws, "a3", SOUND)["systemMessage"]
        return first

    @pytest.mark.parametrize("sent", ["before", "after"])
    def test_a_gate_that_closes_again_waits_for_the_other_resumed_critic(self, ws, sent):
        """The first answer makes it SOUND, and the second can still take that back."""
        first = self._two_resumed(ws, sent)
        both = "wait for critic 1 (agent a1) and critic 2 (agent a2), resumed"
        assert (both in first) == (sent == "before")

        at_stop = self._stop(ws, "a1", SOUND)["systemMessage"]
        repeated = _counted_line(_send(ws, "a1"), "critic 1 (agent a1)")

        for line in (at_stop, repeated):
            assert line.startswith("[ivy-gate] G4 SOUND by 2-of-3 asymmetric vote")
            assert "; wait for critic 2 (agent a2), resumed and not seen to stop" in line
            assert "read this round's newest G4 gate_verdict in the journal" in line
            assert "proceed" not in line
        last = self._stop(ws, "a2", UNSOUND)["systemMessage"]
        assert last.startswith("[ivy-gate] G4 ABSTAIN by ")
        assert "wait for" not in last

    def test_a_message_that_brings_one_answer_waits_for_the_other_critic(self, ws):
        """Its line is the one that the orchestrator routes on."""
        _fan_out(ws, [DIED, DIED, SOUND])
        _transcript(ws, "a2", DIED, seconds=-3600)
        _send(ws, "a2")
        line = _late(ws, "a1", SOUND)
        assert line.startswith("[ivy-gate] G4 SOUND by 2-of-3 asymmetric vote")
        assert "; wait for critic 2 (agent a2), resumed and not seen to stop" in line

    def test_a_message_that_failed_makes_no_gate_wait(self, ws):
        _fan_out(ws, [DIED, DIED, SOUND])
        _transcript(ws, "a2", DIED, seconds=-3600)
        _send(ws, "a2", tool_response={"success": False})
        assert "; proceed -- " in _late(ws, "a1", SOUND)

    @pytest.mark.parametrize("sent_back", [False, True], ids=["ended", "sent-back"])
    def test_a_repeated_line_waits_only_for_a_critic_that_still_runs(self, ws, sent_back):
        """The other critic has stopped since, for good or to be sent back."""
        self._two_resumed(ws, "before")
        self._stop(ws, "a1", SOUND)
        text = "I could not finish."
        if sent_back:
            self._demand(ws, "a2", text)
        self._stop(ws, "a2", text=text)
        line = _counted_line(_send(ws, "a1"), "critic 1 (agent a1)")
        assert ("wait for critic 2 (agent a2)" in line) == sent_back
        assert ("; proceed -- " in line) != sent_back

    def test_a_gate_that_is_not_kept_sends_no_reader_to_the_journal(self, ws):
        """No hook can count the late answer then, so no later row will hold it."""
        dispatch = self._dispatch(ws)
        self._return(ws, 1, DIED, dispatch)
        _send(ws, "a1")
        self._return(ws, 2, SOUND, dispatch)
        TestAnUnusableSlot._slot_file(self, ws).mkdir()
        line = _line(self._return(ws, 3, SOUND, dispatch))
        assert "[ivy-gate] G4 SOUND by 2-of-3 asymmetric vote" in line
        assert "; wait for critic 1 (agent a1), resumed" in line
        assert "count the three replies by hand -- appended to journal at " in line
        assert "newest G4 gate_verdict" not in line
        assert "; not kept for a late reply (" in line

    def test_a_gate_closed_again_that_is_not_kept_sends_no_reader_there_either(
        self, ws, monkeypatch, capsys
    ):
        """The row it filed is unknown to the kept round, so it reads as a newer one."""
        self._two_resumed(ws, "before")
        module = self._stop_here(ws, monkeypatch, "a1", SOUND)
        monkeypatch.setattr(module, "hand_back_demanded", lambda *_: False)
        update = module.SideState.update

        def unwritten(self, slot, fn, key=None):
            if slot is not module.CLOSED_ROUNDS:
                return update(self, slot, fn, key)
            fn(self.read(slot))
            return update(self, slot, lambda _: None)

        monkeypatch.setattr(module.SideState, "update", unwritten)
        assert module.main() == 0
        line = json.loads(capsys.readouterr().out)["systemMessage"]
        assert "[ivy-gate] G4 SOUND by 2-of-3 asymmetric vote" in line
        assert "; wait for critic 2 (agent a2), resumed" in line
        assert "count the three replies by hand -- appended to journal at " in line
        assert "newest G4 gate_verdict" not in line
        assert "; not kept for a late reply (" in line
        assert _verdicts(ws)[-1]["verdict"] == "sound"

    def test_a_gate_that_is_held_stays_held_beside_the_wait(self, ws):
        """No answer of the third critic can undo two UNSOUND votes."""
        dispatch = self._dispatch(ws)
        self._return(ws, 1, DIED, dispatch)
        _send(ws, "a1")
        self._return(ws, 2, UNSOUND, dispatch)
        line = _line(self._return(ws, 3, UNSOUND, dispatch))
        assert "(UNREADABLE/UNSOUND/UNSOUND); the gate is held: " in line
        assert "until answered; before that, wait for critic 1 (agent a1), resumed" in line

    def test_a_critic_that_had_finished_before_the_message_came_back_needs_no_wait(
        self, ws
    ):
        """Its stop came first, and no hook can tell it from one that runs again."""
        self._all_launched(ws)
        for _ in range(2):
            self._stop(ws, "a1", text="The property looks fine.")
        _send(ws, "a1")
        for n in (2, 3):
            line = self._stop(ws, f"a{n}", SOUND)["systemMessage"]
        assert "; wait for critic 1 (agent a1), resumed and not seen to stop" in line
        assert "once reported as finished since the message, which may have" in line

    def test_a_message_says_once_that_the_stop_counted_in_the_open_round(self, ws):
        """The answer it asked for did replace the vote."""
        self._all_launched(ws)
        self._stop(ws, "a1", text="The property looks fine.")
        self._stop(ws, "a2", SOUND)
        self._stop(ws, "a1", UNSOUND)
        assert _line(_send(ws, "a1")).startswith(
            "[ivy-gate] G4 critic 1 (agent a1) was counted when it stopped (UNSOUND, 2 of "
            "3 returned) and stands; another answer changes nothing"
        )
        stands = "its vote UNSOUND was already read and stands"
        assert stands in _line(_send(ws, "a1"))
        self._stop(ws, "a3", SOUND)
        assert stands in _line(_send(ws, "a1"))
        assert _verdicts(ws)[-1]["tally"] == "UNSOUND/SOUND/SOUND"

    @pytest.mark.parametrize(
        ("last", "step"),
        [(SOUND, "proceed"), ("I could not finish.", "the gate is held")],
        ids=["read", "unreadable"],
    )
    def test_a_gate_waits_only_for_the_critics_that_still_run(self, ws, last, step):
        """One stopped again with nothing to read, and one gives the closing vote."""
        self._all_launched(ws)
        self._stop(ws, "a1", text="The property looks fine.")
        self._stop(ws, "a2", SOUND)
        self._stop(ws, "a3")
        for agent in ("a1", "a3"):
            _send(ws, agent)
        self._stop(ws, "a1", text="I could not finish.")
        line = self._stop(ws, "a3", text=last)["systemMessage"]
        ((verdict),) = _verdicts(ws)
        assert verdict["tally"].startswith("UNREADABLE/SOUND/")
        assert f"({verdict['tally']}); {step}" in line
        assert "wait for" not in line

    def test_a_message_to_a_critic_that_has_not_stopped_says_what_can_count(self, ws):
        """Its first stop votes, and a second answer can still replace an unreadable one."""
        self._all_launched(ws)
        self._stop(ws, "a2", SOUND)
        line = _line(_send(ws, "a1"))
        assert line.startswith(
            "[ivy-gate] G4 critic 1 (agent a1) has not been seen to stop (1 of 3 returned)"
        )
        assert "its vote is counted when it stops in this session" in line
        assert "a later answer replaces only an UNREADABLE vote" in line
        assert "Wait until it and the round's other critics are reported as finished" in line
        assert "newest G4 gate_verdict" in line
        self._stop(ws, "a1", text="The property looks fine.")
        assert self._votes(ws) == ["SOUND", "UNREADABLE"]

    @pytest.mark.parametrize("ground", ["background", "foreground"])
    def test_a_message_to_a_critic_whose_vote_was_read_says_that_it_stands(
        self, ws, ground
    ):
        """In the open round too: the answer it asks for changes nothing."""
        if ground == "background":
            self._all_launched(ws)
            self._stop(ws, "a1", SOUND)
        else:
            self._return(ws, 1, SOUND, self._dispatch(ws))
        line = _line(_send(ws, "a1"))
        assert line.startswith("[ivy-gate] G4 critic 1 (agent a1): its vote SOUND was ")
        assert "already read and stands (1 of 3 returned)" in line
        self._stop(ws, "a1", UNSOUND)
        assert self._votes(ws) == ["SOUND"]
        said = self._prompt(ws)["systemMessage"]
        kept = "kept" if ground == "background" else "abandoned"
        assert f"G4 fan-out {kept} (1 of 3" in said, "the message resumed no vote"

    def test_a_critic_that_left_no_agent_id_is_told_so_in_the_open_round(self, ws):
        """Else the gate can close as SOUND over an answer that nobody counted."""
        dispatch = self._dispatch(ws)
        self._return(ws, 1, SOUND, dispatch)
        _meta(ws, "a9", description=f"G4 critic 2 (dispatch {dispatch})")
        _meta(ws, "b9", description="G4 critic 2 (dispatch 0123456789ab)")
        assert _quiet(_send(ws, "a9")), "no critic of the round has failed"
        failed = {**_agent_call("g4", 2, dispatch), "error": "API error"}
        _run(RETURN, failed, ws, "--event", "PostToolUseFailure")
        assert self._votes(ws) == ["SOUND", "UNREADABLE"]
        undelivered = _send(ws, "a9", tool_response={"success": False})
        assert _quiet(undelivered), "nothing was asked of it"
        line = _line(_send(ws, "a9"))
        assert line.startswith("[ivy-gate] G4 late reply of agent a9 not counted: ")
        assert "failed without naming its agent" in line
        assert _quiet(_send(ws, "b9")), "it answers another dispatch"

    def test_a_gate_line_that_a_newer_round_overtook_is_not_repeated(self, ws):
        """Read as the gate's newest, it would send work on over a standing UNSOUND."""
        _fan_out(ws, [SOUND, DIED, DIED])
        self._stop(ws, "a2", SOUND)
        assert _verdicts(ws)[-1]["verdict"] == "sound"
        newer = _fan_out(ws, [UNSOUND] * 3, ids=("b1", "b2", "b3"))
        line = _line(_send(ws, "a2"))
        assert line.startswith("[ivy-gate] G4 critic 2 (agent a2) was counted when it ")
        assert f"a newer G4 round was requested (dispatch {newer})" in line
        assert "proceed" not in line
        assert "its vote SOUND was already read and stands" in _line(_send(ws, "a2"))

    def test_a_hold_the_user_has_answered_is_not_announced_again(self, ws):
        _fan_out(ws, [SOUND, SOUND, DIED])
        self._stop(ws, "a3", UNSOUND)
        answer = {"gate": "g4", "verdict": "sound", "vote": "user", "tally": "user"}
        _append(ws, "gate_verdict", answer)
        line = _line(_send(ws, "a3"))
        assert "the user has answered G4" in line
        assert "the gate is held" not in line

    @pytest.mark.parametrize("closes", ["before", "after"])
    def test_a_critic_whose_call_failed_is_found_by_its_call(self, ws, closes):
        """The failure names no agent; the runtime's note of the agent names the call."""
        dispatch = self._dispatch(ws)
        _meta(ws, "a1", toolUseId="toolu_g4_1")
        failed = {
            **_agent_call("g4", 1, dispatch),
            "transcript_path": str(ws / "transcripts" / f"{SID}.jsonl"),
            "error": "API error",
        }
        _run(RETURN, failed, ws, "--event", "PostToolUseFailure")
        self._return(ws, 2, SOUND, dispatch)
        if closes == "before":
            self._return(ws, 3, SOUND, dispatch)
        self._stop(ws, "a1", UNSOUND)
        if closes == "after":
            self._return(ws, 3, SOUND, dispatch)
        assert _verdicts(ws)[-1]["tally"] == "UNSOUND/SOUND/SOUND"
        assert _held(ws) == ["g4"]

    @pytest.mark.parametrize("closed", [True, False], ids=["closed", "open"])
    def test_a_vote_without_a_time_takes_no_hand_back_at_a_stop(self, ws, closed):
        """An old hand-back cannot be told from the answer."""
        from lib.side_state import GATE_TALLY, side_state

        if closed:
            _fan_out(ws, [SOUND, SOUND, DIED])
            ((kept),) = _rounds(ws)
            kept["entries"][2].pop("at")
            _set_rounds(ws, [kept])
        else:
            self._return(ws, 3, DIED, self._dispatch(ws))
            side_state({"session_id": SID}).update(
                GATE_TALLY,
                lambda v: {**v, "entries": [{**v["entries"][0], "at": None}]},
                key="g4",
            )
        before = _snapshot(ws)
        _transcript(ws, "a3", UNSOUND, seconds=-3600)
        said = self._stop(ws, "a3")["systemMessage"]
        assert said.startswith("[ivy-noop] ")
        assert "its vote holds no time" in said
        assert _snapshot(ws) == before

    def test_a_late_stop_reads_no_report_older_than_the_vote(self, ws):
        _fan_out(ws, [SOUND, SOUND, DIED])
        before = _snapshot(ws)
        _transcript(ws, "a3", UNSOUND, seconds=-3600)
        said = self._stop(ws, "a3")["systemMessage"]
        assert "no SubagentHandback call since its vote" in said
        assert _snapshot(ws) == before

    def test_a_late_stop_yields_to_a_newer_fan_out_that_is_still_open(self, ws):
        """It has written no row, so only its tally shows it."""
        dispatch = _fan_out(ws, [SOUND, SOUND, DIED])
        call = {**_agent_call("g4", 1, dispatch), "tool_use_id": "toolu_new_1"}
        _run(DISPATCH, call, ws, "--event", "PreToolUse")
        before = _snapshot(ws)
        said = self._stop(ws, "a3", UNSOUND)["systemMessage"]
        assert "not counted: a newer G4 fan-out is open (0 of 3 returned)" in said
        assert _snapshot(ws) == before

    def test_an_entry_that_is_no_vote_costs_no_critic_its_own(self, ws):
        """Another version, or a hand edit, may have left one."""
        from lib.side_state import GATE_TALLY, side_state

        self._all_launched(ws)
        side_state({"session_id": SID}).update(
            GATE_TALLY, lambda v: {**v, "entries": ["SOUND"]}, key="g4"
        )
        said = self._stop(ws, "a1", UNSOUND)["systemMessage"]
        assert self._votes(ws) == ["UNSOUND"]
        assert "G4 verdict 1 of 3 recorded (UNSOUND)" in said
        assert "in place of" not in said, "it had no vote before"

    def test_a_tally_that_is_a_list_counts_no_stop_and_promises_no_message_one(
        self, ws, monkeypatch, capsys
    ):
        """An earlier version kept it so, and it records no dispatch."""
        from lib.side_state import GATE_TALLY, side_state

        dispatch = self._dispatch(ws)
        self._return(ws, 1, DIED, dispatch)
        side_state({"session_id": SID}).update(
            GATE_TALLY, lambda v: v["entries"], key="g4"
        )
        # In this process: a crash after the hook's one envelope shows nowhere else.
        assert self._stop_here(ws, monkeypatch, "a1", UNSOUND).main() == 0
        said = json.loads(capsys.readouterr().out)["systemMessage"]
        assert said.startswith("[ivy-noop] G4 critic return (UNSOUND) not tallied: ")
        assert _quiet(_send(ws, "a1"))
        assert self._votes(ws) == ["UNREADABLE"]

    def test_critics_in_both_grounds_close_one_round(self, ws):
        """A stop comes before the result of a call that waited for its critic."""
        dispatch = self._dispatch(ws)
        self._launch(ws, 1, dispatch)
        waited = self._stop(ws, "a2", SOUND)
        assert waited["systemMessage"].startswith("[ivy-noop]")
        assert self._votes(ws) == []
        for n in (2, 3):
            self._return(ws, n, SOUND, dispatch)
        self._stop(ws, "a1", UNSOUND)
        assert [v["tally"] for v in _verdicts(ws)] == ["SOUND/SOUND/UNSOUND"]

    def test_a_notice_between_the_stops_keeps_the_votes(self, ws):
        self._all_launched(ws)
        for n in (1, 2, 3):
            self._stop(ws, f"a{n}", SOUND)
            notice = f'<agent-message from="a{n}">\n{SOUND}\n</agent-message>'
            _run(STYLE, {"session_id": SID, "prompt": notice}, ws)
        assert [v["tally"] for v in _verdicts(ws)] == ["SOUND/SOUND/SOUND"]

    def _prompt(self, ws) -> dict:
        """The prompt hook on words that the user typed."""
        return _run(STYLE, {"session_id": SID, "prompt": "how is it going?"}, ws)

    def _age(self, ws, *, minutes, votes=0) -> None:
        """Let the round's dispatches be *minutes* old, and its votes *votes* minutes."""
        from lib.side_state import GATE_TALLY, side_state

        def ago(n):
            return (datetime.now(timezone.utc) - timedelta(minutes=n)).isoformat()

        side_state({"session_id": SID}).update(
            GATE_TALLY,
            lambda v: {
                **v,
                "dispatched_at": ago(minutes),
                "entries": [{**e, "at": ago(votes)} for e in v["entries"]],
            },
            key="g4",
        )

    def test_a_prompt_keeps_the_round_of_critics_that_still_run(self, ws):
        """The user is free to type while they run, and types about something else."""
        self._all_launched(ws)
        self._stop(ws, "a1", UNSOUND)
        said = self._prompt(ws)
        line = (
            "[ivy-gate] G4 fan-out kept (1 of 3 returned): 2 of its critics have not been "
            "seen to stop; do not fan the gate out again while they run. A prompt later "
            "than 10 minutes after the round's last dispatch, resumption or vote "
            "discards it"
        )
        assert said["systemMessage"].startswith(line)
        assert said["hookSpecificOutput"]["additionalContext"] == line
        assert self._votes(ws) == ["UNSOUND"]
        self._stop(ws, "a2", UNSOUND)
        self._prompt(ws)
        self._stop(ws, "a3", SOUND)
        ((verdict),) = _verdicts(ws)
        assert (verdict["tally"], verdict["verdict"]) == ("UNSOUND/UNSOUND/SOUND", "unsound")

    def test_a_prompt_ends_a_round_whose_last_critic_stopped_without_a_report(self, ws):
        self._all_launched(ws)
        for n in (1, 2):
            self._stop(ws, f"a{n}", SOUND)
        self._stop(ws, "a3")
        said = self._prompt(ws)["systemMessage"]
        assert said.startswith("[ivy-gate] G4 fan-out abandoned (2 of 3 returned); ")
        assert self._votes(ws) == []

    def test_a_critic_that_is_sent_back_for_its_report_still_runs(self, ws):
        self._all_launched(ws)
        for n in (1, 2):
            self._stop(ws, f"a{n}", SOUND)
        self._demand(ws, "a3", UNSOUND)
        self._stop(ws, "a3", text=UNSOUND)
        assert "1 of its critics has not been seen" in self._prompt(ws)["systemMessage"]
        self._stop(ws, "a3", UNSOUND)
        assert [v["tally"] for v in _verdicts(ws)] == ["SOUND/SOUND/UNSOUND"]

    def test_a_critic_that_stopped_without_a_report_can_still_give_one(self, ws):
        """Resumed while another critic keeps the round open."""
        self._all_launched(ws)
        self._stop(ws, "a1")
        self._prompt(ws)
        self._stop(ws, "a1", UNSOUND)
        assert self._votes(ws) == ["UNSOUND"]

    @pytest.mark.parametrize(
        ("opened", "returned", "kept"),
        [(9, 9, True), (11, 9, True), (11, 11, False), (-600, -600, False)],
        ids=["young", "a-return-since", "neither", "ahead-of-the-clock"],
    )
    def test_a_round_ends_after_ten_minutes_without_an_open_or_a_return(
        self, ws, opened, returned, kept
    ):
        self._all_launched(ws)
        self._stop(ws, "a1", SOUND)
        self._age(ws, minutes=opened, votes=returned)
        said = self._prompt(ws)["systemMessage"]
        word = "kept" if kept else "abandoned"
        assert said.startswith(f"[ivy-gate] G4 fan-out {word} (1 of 3 returned)")
        assert self._votes(ws) == (["SOUND"] if kept else [])

    def test_a_resumption_lets_a_critic_without_a_vote_run_again(self, ws):
        self._all_launched(ws)
        for n in (1, 2):
            self._stop(ws, f"a{n}", SOUND)
        self._stop(ws, "a3")
        self._age(ws, minutes=11, votes=11)
        line = _line(_send(ws, "a3"))
        assert line.startswith("[ivy-gate] G4 critic 3 (agent a3) was resumed while its ")
        assert "its reply is counted when it stops in this session" in line
        assert "UNREADABLE" not in line
        said = self._prompt(ws)["systemMessage"]
        assert said.startswith("[ivy-gate] G4 fan-out kept (2 of 3 returned): 1 of its ")
        self._stop(ws, "a3", UNSOUND)
        assert [v["tally"] for v in _verdicts(ws)] == ["SOUND/SOUND/UNSOUND"]

    @pytest.mark.parametrize("answer", [UNSOUND, "I could not finish.", ""])
    def test_a_resumption_lets_a_critic_with_an_unreadable_vote_run_again(self, ws, answer):
        """Until it stops: then nothing of the round runs, and a prompt discards it."""
        self._all_launched(ws)
        self._stop(ws, "a1", text="The property looks fine.")
        self._stop(ws, "a2", SOUND)
        self._stop(ws, "a3")
        _send(ws, "a1")
        said = self._prompt(ws)["systemMessage"]
        assert said.startswith("[ivy-gate] G4 fan-out kept (2 of 3 returned): 1 of its ")
        self._stop(ws, "a1", text=answer)
        assert self._votes(ws) == ["UNSOUND" if answer == UNSOUND else "UNREADABLE", "SOUND"]
        assert "G4 fan-out abandoned (2 of 3" in self._prompt(ws)["systemMessage"]

    def test_a_message_that_failed_resumes_no_critic(self, ws):
        self._all_launched(ws)
        for n in (1, 2, 3):
            self._stop(ws, f"a{n}")
        assert _quiet(_send(ws, "a1", tool_response={"success": False}))
        assert "fan-out abandoned" in self._prompt(ws)["systemMessage"]

    def test_an_entry_that_is_no_vote_does_not_stop_the_prompt(self, ws):
        from lib.side_state import GATE_TALLY, side_state

        self._all_launched(ws)
        side_state({"session_id": SID}).update(
            GATE_TALLY, lambda v: {**v, "entries": ["SOUND"]}, key="g4"
        )
        assert "G4 fan-out kept (1 of 3" in self._prompt(ws)["systemMessage"]

    def test_a_critic_sent_after_the_prompt_goes_on_with_the_round_or_starts_one(self, ws):
        """As after a delivered notice, only the critic's number says which."""
        dispatch = _request(ws)
        for n in (2, 3):
            _run(DISPATCH, _agent_call("g4", n, dispatch), ws, "--event", "PreToolUse")
            self._launch(ws, n, dispatch)
        self._prompt(ws)
        said = _run(DISPATCH, _agent_call("g4", 1, dispatch), ws, "--event", "PreToolUse")
        assert "; the open G4 round (0 of 3 returned) is dropped" in said["systemMessage"]

    @pytest.mark.parametrize("after", ["prompt", "round"])
    def test_a_critic_of_a_round_that_is_gone_is_not_counted(self, ws, after):
        dispatch = self._all_launched(ws)
        if after == "prompt":
            self._age(ws, minutes=11)
            assert "fan-out abandoned" in self._prompt(ws)["systemMessage"]
        else:
            call = {**_agent_call("g4", 1, dispatch), "tool_use_id": "toolu_new_1"}
            _run(DISPATCH, call, ws, "--event", "PreToolUse")
        said = self._stop(ws, "a1", SOUND)["systemMessage"]
        assert said.startswith("[ivy-noop]")
        assert self._votes(ws) == []
        assert _verdicts(ws) == []

    @pytest.mark.parametrize("agent", [None, "", ["a1"], {"id": "a1"}])
    def test_a_launch_that_names_no_agent_says_so_to_the_orchestrator(self, ws, agent):
        """Untold, it would count three launches by hand as three ABSTAIN votes."""
        dispatch = self._dispatch(ws)
        said = _line(self._launch(ws, 1, dispatch, agentId=agent))
        assert said.startswith("[ivy-gate] G4 critic 1 launch not recorded: ")
        assert "it names no agent" in said
        assert "A launch is no vote" in said
        assert "no G4 gate_verdict for this dispatch, newer than this launch at " in said
        assert self._votes(ws) == []

    def test_a_launch_of_no_open_round_says_so_to_the_orchestrator(self, ws):
        said = _line(self._launch(ws, 1))
        assert said.startswith(
            "[ivy-gate] G4 critic 1 launch not recorded: no open tally for G4. "
        )
        assert "A launch is no vote" in said

    @pytest.mark.parametrize("agent", [["a1"], {"id": "a1"}, None])
    def test_a_stop_that_names_no_agent_is_read_nowhere(self, ws, agent):
        self._all_launched(ws)
        said = self._stop(ws, agent, text=SOUND)["systemMessage"]
        assert said.startswith("[ivy-noop]"), said
        assert self._votes(ws) == []

    @pytest.mark.parametrize(
        "launched",
        ["xa1x", {"a1": "x"}, {"a1": ["x"]}, {"a1": {"n": 1}}, {"a1": {"call": ["x"]}}],
    )
    def test_a_launch_list_of_another_shape_is_read_as_empty(self, ws, launched):
        from lib.side_state import GATE_TALLY, side_state

        dispatch = self._dispatch(ws)
        store = side_state({"session_id": SID})
        store.update(GATE_TALLY, lambda v: {**v, "launched": launched}, key="g4")
        assert self._stop(ws, "a1", text=SOUND)["systemMessage"].startswith("[ivy-noop]")
        self._launch(ws, 1, dispatch)
        self._stop(ws, "a1", text=SOUND)
        assert self._votes(ws) == ["SOUND"]


class TestTheQuestionTicketsClose:
    def test_only_an_open_question_ticket_is_closed(self, ws):
        """What the close writer refuses, whatever its caller has checked."""
        _fan_out(ws, [DIED] * 3)
        # Last: its open GAP ticket refuses the gate's next run on this file.
        _fan_out(ws, [UNSOUND, UNSOUND, DIED], ids=("b1", "b2", "b3"))
        writer = importlib.import_module("lib.workflow_state.record_writer")
        records = importlib.import_module("lib.workflow_state.gate_records")
        home = records.resolve_home("bgp", SID)
        ids = {t["kind"]: t["id"] for t in _records(ws, "tickets")}
        with writer.record_hold(home, session_id=SID) as hold:
            with pytest.raises(writer.RecordRefused, match="not a question"):
                writer.close_question(hold, ids["work"], detail="x", citations=[])
            writer.close_question(hold, ids["question"], detail="x", citations=[])
            with pytest.raises(writer.RecordRefused, match="already closed"):
                writer.close_question(hold, ids["question"], detail="y", citations=[])
        assert _questions(ws)[0]["close"]["detail"] == "x"


class TestWhoTheMessageWentTo:
    @pytest.mark.parametrize("to", ["peer-session", "user@peer", "../a1", "", "main"])
    def test_any_other_target_is_quiet(self, ws, to):
        _fan_out(ws, [DIED] * 3)
        before = _snapshot(ws)
        assert _quiet(_send(ws, to))
        assert _snapshot(ws) == before

    def test_a_specialist_is_quiet_even_beside_a_vote_with_no_agent(self, ws):
        _fan_out(ws, [DIED] * 3, ids=("a1", "a2", None))
        _meta(ws, "a7", agentType="panther-ivy-plugin:ivy-refiner-agent",
              description="g4 refine", name="refiner")
        assert _quiet(_send(ws, "a7"))
        assert _quiet(_send(ws, "refiner"))

    def test_another_session_does_not_see_the_fan_out(self, ws):
        _fan_out(ws, [DIED] * 3)
        assert _quiet(_send(ws, "a1", sid="s-peer"))

    def test_nothing_kept_reads_nothing_else(self, ws):
        """The message is quiet, and quiet is not a run that ended without a word."""
        envelope = _send(ws, "a1")
        assert _quiet(envelope)
        assert envelope, "an exit with no envelope is recorded as a silent run"

    def test_a_name_that_one_critic_carries_is_that_critic(self, ws):
        _fan_out(ws, [DIED] * 3)
        _meta(ws, "a1", name="critic-one")
        _transcript(ws, "a1", SOUND)
        assert "counts the late SOUND of critic 1" in _line(_send(ws, "critic-one"))

    def test_a_meta_file_that_cannot_be_read_hides_no_other(self, ws):
        _fan_out(ws, [DIED] * 3)
        for agent, text in (("b1", "{"), ("b2", "[]")):
            (_subagents(ws) / f"agent-{agent}.meta.json").write_text(text)
        _meta(ws, "a1", name="critic-one")
        _transcript(ws, "a1", SOUND)
        assert "counts the late SOUND of critic 1" in _line(_send(ws, "critic-one"))

    def test_a_name_two_agents_carry_is_quiet(self, ws):
        _fan_out(ws, [DIED] * 3)
        for agent in ("a1", "a2"):
            _meta(ws, agent, name="critic")
            _transcript(ws, agent, SOUND)
        assert _quiet(_send(ws, "critic"))


class TestTheKeptFanOuts:
    def test_a_day_old_fan_out_is_forgotten(self, ws):
        _fan_out(ws, [DIED] * 3)
        ((kept),) = _rounds(ws)
        old = datetime.now(timezone.utc) - timedelta(hours=25)
        _set_rounds(ws, [{**kept, "closed_at": old.isoformat()}])
        _transcript(ws, "a1", SOUND)
        assert _quiet(_send(ws, "a1"))

    def test_no_more_than_twelve_are_kept(self, ws):
        _fan_out(ws, [DIED] * 3)
        ((kept),) = _rounds(ws)
        _set_rounds(ws, [{**kept, "gate": f"old{n}"} for n in range(12)])
        _fan_out(ws, [DIED] * 3, ids=("b1", "b2", "b3"))
        gates = [r["gate"] for r in _rounds(ws)]
        assert gates == [f"old{n}" for n in range(1, 12)] + ["g4"]

    def test_the_next_prompt_does_not_discard_them(self, ws):
        """The prompt hook discards an open tally as abandoned, and no closed one."""
        _fan_out(ws, [DIED] * 3)
        _run(STYLE, {"session_id": SID, "prompt": "go on"}, ws)
        assert "counts the late SOUND" in _late(ws, "a1", SOUND)

    def test_a_gate_that_binds_no_dispatch_closes_again_where_it_filed(self, ws):
        """G0 files by the live flag, which may be gone when the reply comes."""
        flag = _state(ws) / "active-workflow"
        flag.write_text(
            yaml.safe_dump({"workflow": "refine", "phase": "4", "session_id": SID})
        )
        _fan_out(ws, [SOUND, DIED, DIED], gate="g0")
        flag.unlink()
        line = _late(ws, "a2", SOUND)
        assert line.startswith("[ivy-gate] G0 SOUND by 2-of-3")
        assert _verdicts(ws)[-1]["supersedes"]
        assert _records(ws, "tickets") == []

    def test_a_later_request_of_such_a_gate_is_newer(self, ws):
        flag = _state(ws) / "active-workflow"
        flag.write_text(
            yaml.safe_dump({"workflow": "refine", "phase": "4", "session_id": SID})
        )
        _fan_out(ws, [SOUND, DIED, DIED], gate="g0")
        newer = _request(ws, "g0")
        line = _late(ws, "a2", SOUND)
        assert f"a newer G0 round was requested (dispatch {newer})" in line
        assert len(_verdicts(ws)) == 1


class TestAnUnusableSlot:
    """No value of the slot costs a line, on either event."""

    #: Values another version or a hand edit could leave, beside a round of ours.
    BAD = [
        "x",
        {},
        {"entries": "x"},
        {"entries": [1, 2, 3]},
        {"entries": [{"verdict": "SOUND"}, {"verdict": "UNREADABLE", "agent_id": "a1"}]},
        {"gate": 4},
        {"home": {"elsewhere": "x"}},
        {"home": {"protocol_dir": 5, "workflow": None, "phase": None}},
        {"entries": [{"verdict": 5}] * 3},
        {"entries": [{"verdict": "UNREADABLE", "agent_id": "a1", "disagreement": 5}] * 3},
        {"entries": [{"verdict": "UNREADABLE", "agent_id": "a1", "disagreement": [5]}] * 3},
        {"entries": [{"verdict": "UNREADABLE", "agent_id": "a1", "reason": 5}] * 3},
        {"dispatch": {}},
        {"dispatch": {"home": 5, "event_id": "0123456789ab"}},
        {"dispatch": {"home": "bgp", "event_id": None}},
        {"dispatch": "x"},
        {"standing": {"unknown": 1}},
        {"standing": None},
        {"closed_at": 5},
    ]

    def _broken(self, kept: dict, bad: object) -> object:
        return {**kept, "gate": "g4", **bad} if isinstance(bad, dict) and bad else bad

    @pytest.mark.parametrize("rounds", ["x", 5, None, {"a": 1}])
    def test_a_value_that_is_no_list_costs_no_line(self, ws, rounds):
        _set_rounds(ws, rounds)
        assert _send(ws, "a1") == {"hookSpecificOutput": {"hookEventName": "PostToolUse"}}
        _set_rounds(ws, rounds)
        _fan_out(ws, [DIED] * 3)
        assert len(_verdicts(ws)) == 1
        assert [kept["gate"] for kept in _rounds(ws)] == ["g4"]
        assert "counts the late SOUND" in _late(ws, "a1", SOUND)

    @pytest.mark.parametrize("bad", BAD)
    def test_an_unusable_round_is_dropped_and_its_neighbour_counted(self, ws, bad):
        _fan_out(ws, [DIED] * 3)
        ((kept),) = _rounds(ws)
        _set_rounds(ws, [kept, self._broken(kept, bad)])
        assert "counts the late SOUND" in _late(ws, "a1", SOUND)
        assert len(_rounds(ws)) == 1

    def _third_return(self, ws) -> dict:
        """The envelope of a fan-out's third return."""
        return _run(RETURN, _two_of_three(ws), ws, "--event", "PostToolUse")

    @pytest.mark.parametrize("rounds", [["x"], "x", 5, [{"closed_at": 5}]])
    def test_an_unusable_value_costs_a_closing_fan_out_nothing(self, ws, rounds):
        _set_rounds(ws, rounds)
        line = _line(self._third_return(ws))
        assert line.startswith("[ivy-gate] G4 SOUND by 3-of-3 asymmetric vote")
        assert "not kept" not in line
        assert [kept["gate"] for kept in _rounds(ws)] == ["g4"]

    def _slot_file(self, ws) -> Path:
        from lib.side_state import CLOSED_ROUNDS
        from lib.side_state._store import transient_folder

        folder = transient_folder(SID)
        folder.mkdir(parents=True, exist_ok=True)
        return folder / CLOSED_ROUNDS.name

    def test_a_slot_that_stays_locked_costs_a_clause_and_not_the_line(self, ws):
        """A recount can hold the slot for seconds, and a hook past its budget is mute."""
        hooks = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text())["hooks"]
        budget = min(
            hook["timeout"]
            for group in hooks["PostToolUse"]
            for hook in group["hooks"]
            if "record/return-shape.py" in hook["command"]
        )
        third = _two_of_three(ws)
        with open(f"{self._slot_file(ws)}.lock", "a") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            began = time.monotonic()
            envelope = _run(RETURN, third, ws, "--event", "PostToolUse")
            assert time.monotonic() - began < budget
        line = _line(envelope)
        assert "[ivy-gate] G4 SOUND by 3-of-3 asymmetric vote" in line
        assert "; not kept for a late reply (" in line
        assert len(_verdicts(ws)) == 1

    def test_a_slot_that_cannot_be_written_costs_a_clause_and_not_the_line(self, ws):
        self._slot_file(ws).mkdir()
        line = _line(self._third_return(ws))
        assert "[ivy-gate] G4 SOUND by 3-of-3 asymmetric vote" in line
        assert "; not kept for a late reply (" in line


def test_the_stamp_names_the_version_before_the_calls_own_row_is_written(ws):
    """The session's transcript holds the ``SendMessage`` row only once its hooks ended."""
    _fan_out(ws, [SOUND, SOUND, DIED])
    call = "toolu_01SENDMESSAGE"
    session = ws / "transcripts" / f"{SID}.jsonl"
    session.parent.mkdir(exist_ok=True)
    prompt = {"type": "user", "version": "2.1.358", "message": {"role": "user", "content": "go"}}
    session.write_text(json.dumps(prompt) + "\n")
    _transcript(ws, "a3", 1)

    line = _line(_send(ws, "a3", tool_use_id=call))

    ((determination),) = _standing(ws)
    stamp = determination["ai_stamp"]
    assert stamp["claude_code_version"] == "2.1.358"
    assert stamp["models"], stamp
    assert call not in line, "nothing of the stamp is missing"


def test_a_version_no_row_holds_is_named_on_the_gates_line(ws):
    """What the stamp could not read is said beside the gaps of the critics' own replies."""
    _fan_out(ws, [SOUND, SOUND, DIED])
    call = "toolu_01SENDMESSAGE"
    session = ws / "transcripts" / f"{SID}.jsonl"
    session.parent.mkdir(exist_ok=True)
    session.write_text(json.dumps({"type": "queue-operation", "operation": "enqueue"}) + "\n")
    _transcript(ws, "a3", 1)

    line = _line(_send(ws, "a3", tool_use_id=call))

    ((determination),) = _standing(ws)
    assert determination["ai_stamp"]["claude_code_version"] is None
    assert f"the row issuing {call} was not in" in line, line
    assert "no earlier row holds a Claude Code version" in line, line


def test_the_hook_is_registered_on_send_message():
    hooks = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text())["hooks"]
    commands = [
        hook["command"]
        for group in hooks["PostToolUse"]
        if group.get("matcher") == "SendMessage"
        for hook in group["hooks"]
    ]
    assert [c.split("/hooks/scripts/")[1] for c in commands] == [
        'record/return-shape.py" --event PostToolUse'
    ]
