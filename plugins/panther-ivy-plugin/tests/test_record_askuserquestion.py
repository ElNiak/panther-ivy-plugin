"""Tests for the PostToolUse:AskUserQuestion hook ``record/askuserquestion.py``.

The hook records every ``AskUserQuestion`` invocation as one row of the
session's Question record, ``questions.jsonl`` in its Session folder, and
additionally appends a compact ``progress{kind: "question_answered"}`` event
to the workflow journal when an active workflow context is found.

These tests subprocess-invoke the hook so they exercise the end-to-end
JSON-on-stdin → JSON-on-stdout contract, not just the helper internals.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "hooks" / "scripts" / "record/askuserquestion.py"

sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))
from lib.workflow_state import stamp_workflow_session  # noqa: E402
from tests._active_workflow import seed_active_workflow  # noqa: E402

SESSION = "ask-test-1"

#: The file the hook wrote before a session had a Question record: one in each
#: workflow home that asked, and one at the workspace root. Nothing writes it now.
_HISTORY_GLOB = "askuserquestion-log.jsonl*"

_BASE_KEYS = {"id", "ts", "session_id", "questions", "answers", "active_workflow"}
_WORKFLOW_KEYS = {"workflow", "phase", "protocol_dir"}


def _session_folder(tmp_path: Path, session: str = SESSION) -> Path:
    """The Session folder of ``session``, where conftest redirects it."""
    return tmp_path / "observability" / "sessions" / session


def _rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _question_payload(payload_session: str | None = SESSION) -> dict:
    payload: dict = {
        "tool_name": "AskUserQuestion",
        "tool_input": {
            "questions": [
                {"question": "Q?", "header": "Q", "multiSelect": False, "options": []}
            ]
        },
        "tool_response": {"answers": {"Q?": "A"}},
    }
    if payload_session is not None:
        payload["session_id"] = payload_session
    return payload


def _question_events(protocol_dir: Path) -> list[dict]:
    journal = protocol_dir / ".panther-ivy" / "workflow-journal.yaml"
    entries = (yaml.safe_load(journal.read_text()) if journal.exists() else None) or []
    return [
        e
        for e in entries
        if e.get("type") == "progress"
        and isinstance(e.get("payload"), dict)
        and e["payload"].get("kind") == "question_answered"
    ]


# ---------------------------------------------------------------------------
# 1. Non-AskUserQuestion tool → noop
# ---------------------------------------------------------------------------


class TestNonAskUserQuestionTool:
    def test_non_matching_tool_emits_noop(self, run_hook):
        # With a session, as the runtime sends it: without one the outcome
        # record's "not written" WARN leads the line (hook-review ticket 44).
        out = run_hook(
            SCRIPT,
            {
                "session_id": "askuserquestion-test",
                "tool_name": "Read",
                "tool_input": {"file_path": "/tmp/x"},
            },
        )
        assert out.get("systemMessage", "").startswith("[ivy-noop]")
        assert "non-AskUserQuestion" in out["systemMessage"]
        assert "additionalContext" not in out.get("hookSpecificOutput", {})

    def test_unexpected_payload_shape_emits_noop(self, run_hook):
        out = run_hook(
            SCRIPT,
            {
                "tool_name": "AskUserQuestion",
                "session_id": "ask-test-1",
                "tool_input": "not-a-dict",
                "tool_response": [],
            },
        )
        assert out.get("systemMessage", "").startswith("[ivy-noop]")


# ---------------------------------------------------------------------------
# 2. No active workflow → one row in the session's Question record
# ---------------------------------------------------------------------------


class TestNoActiveWorkflow:
    def test_the_row_lands_in_the_session_folder(self, run_hook, tmp_path):
        (tmp_path / "protocol-testing").mkdir()
        env = {"IVY_WORKSPACE_ROOT": str(tmp_path)}
        out = run_hook(
            SCRIPT,
            {
                "tool_name": "AskUserQuestion",
                "session_id": "ask-test-1",
                "tool_input": {
                    "questions": [
                        {
                            "question": "Pick a colour?",
                            "header": "Colour",
                            "multiSelect": False,
                            "options": [
                                {"label": "red", "description": "the red one"},
                                {"label": "blue", "description": "the blue one"},
                            ],
                        }
                    ]
                },
                "tool_response": {"answers": {"Pick a colour?": "red"}},
            },
            env=env,
            cwd=tmp_path,
        )
        log_file = _session_folder(tmp_path) / "questions.jsonl"
        assert (
            f"[ivy-question] recorded 1 question(s), 1 answer(s) to {log_file} (id="
            in out["systemMessage"]
        ), "the line cites the file the row is in"
        records = _rows(log_file)
        assert len(records) == 1
        record = records[0]
        assert set(record) == _BASE_KEYS
        assert record["session_id"] == SESSION
        assert record["active_workflow"] is False
        assert record["answers"] == {"Pick a colour?": "red"}
        assert record["questions"][0]["header"] == "Colour"
        assert list(tmp_path.rglob(_HISTORY_GLOB)) == [], (
            "nothing is written at the workspace root any more"
        )

    def test_without_an_override_the_row_is_under_the_workspace_root(
        self, run_hook, tmp_path
    ):
        """The folder is the store's: with no override it follows the workspace root.

        conftest redirects ``IVY_OBSERVABILITY_DIR`` for every test and the hook
        subprocess inherits it, so the override is emptied here; the resolver
        reads an empty value as unset.
        """
        (tmp_path / "protocol-testing").mkdir()
        run_hook(
            SCRIPT,
            _question_payload(),
            env={"IVY_OBSERVABILITY_DIR": "", "IVY_WORKSPACE_ROOT": str(tmp_path)},
            cwd=tmp_path,
        )

        log_file = tmp_path / ".observability" / "sessions" / SESSION / "questions.jsonl"
        assert len(_rows(log_file)) == 1
        assert not (tmp_path / "observability").exists()

    def test_with_no_workspace_root_the_row_is_in_the_temp_fallback(
        self, run_hook, tmp_path
    ):
        """No override and no workspace root: the row is kept, in the temp fallback.

        The hook makes no workspace-root test of its own, so a session that
        runs outside every workspace still has its questions on record, beside
        that session's other records.
        """
        temp = tmp_path / "tmp"
        temp.mkdir()
        cwd = tmp_path / "somewhere"
        cwd.mkdir()

        out = run_hook(
            SCRIPT,
            _question_payload(),
            env={
                "IVY_OBSERVABILITY_DIR": "",
                "IVY_WORKSPACE_ROOT": "",
                "TMPDIR": str(temp),
            },
            cwd=cwd,
        )

        log_file = temp / f"ivy-observability-{os.getuid()}" / "sessions" / SESSION / "questions.jsonl"
        assert len(_rows(log_file)) == 1
        assert "[ivy-question] recorded 1 question(s), 1 answer(s) to " in out["systemMessage"]
        assert "questions.jsonl (id=" in out["systemMessage"]

    def test_the_row_is_written_with_observability_off(self, run_hook, tmp_path):
        """The switch turns telemetry off; the Question record is not telemetry."""
        (tmp_path / "protocol-testing").mkdir()
        run_hook(
            SCRIPT,
            _question_payload(),
            env={"IVY_WORKSPACE_ROOT": str(tmp_path), "IVY_OBSERVABILITY_ENABLED": "0"},
            cwd=tmp_path,
        )

        assert len(_rows(_session_folder(tmp_path) / "questions.jsonl")) == 1


# ---------------------------------------------------------------------------
# 2b. The JSONL write itself failed → the line must not claim a record
# ---------------------------------------------------------------------------


class TestTheWriteFailed:
    """A failed append is reported as a failure, never as a record.

    ``_append_jsonl`` once returned ``None`` when the write raised, and the
    caller rendered that as a T1 "recorded" claim for data that reached no
    file, naming a cause that was not the cause.
    """

    def test_a_row_that_cannot_be_written_is_reported_and_nothing_is_claimed(
        self, run_hook, tmp_path
    ):
        (tmp_path / "protocol-testing").mkdir()
        # A directory stands where the file goes, so this one write fails and
        # the session's other records are still written.
        blocked = _session_folder(tmp_path) / "questions.jsonl"
        blocked.mkdir(parents=True)

        out = run_hook(
            SCRIPT,
            _question_payload(),
            env={"IVY_WORKSPACE_ROOT": str(tmp_path)},
            cwd=tmp_path,
        )

        msg = out["systemMessage"]
        assert msg.startswith(f"[ivy-question] JSONL write FAILED at {blocked}: "), msg
        assert "1 question(s), 1 answer(s) NOT recorded (id=" in msg
        assert "recorded 1 question(s)" not in msg, (
            "a failed write must never render as the T1 recorded claim"
        )
        assert "journal pointer" not in msg
        assert blocked.is_dir()


# ---------------------------------------------------------------------------
# 2b'. A payload naming no session writes nothing
# ---------------------------------------------------------------------------

_NO_SESSION_LINE = (
    "[ivy-question] 1 question(s), 1 answer(s) NOT recorded "
    "(the hook input names no session)"
)


class TestAPayloadNamingNoSession:
    """A payload that names no session writes no row and no pointer, and says so.

    The row is never stamped with an id the environment named, which can be
    another session's, and a literal ``"unknown"`` is not an id: a flag
    stamped ``unknown`` must not claim this question as its workflow's.
    """

    @pytest.mark.parametrize(
        "payload_session", [None, "unknown"], ids=["absent", "literal-unknown"]
    )
    def test_nothing_is_written_and_the_line_says_so(
        self, run_hook, tmp_path, payload_session
    ):
        protocol_dir = tmp_path / "protocol-testing" / "test_proto"
        protocol_dir.mkdir(parents=True)
        seed_active_workflow(str(protocol_dir), "build", "Phase 3")
        # The stamper refuses "unknown", so this flag is written by hand.
        flag = protocol_dir / ".panther-ivy" / "active-workflow"
        state = yaml.safe_load(flag.read_text())
        state["session_id"] = "unknown"
        flag.write_text(yaml.safe_dump(state))

        out = run_hook(
            SCRIPT,
            _question_payload(payload_session),
            env={"IVY_WORKSPACE_ROOT": str(tmp_path), "IVY_SESSION_ID": "peer"},
            cwd=tmp_path,
        )

        msg = out["systemMessage"]
        assert _NO_SESSION_LINE in msg, msg
        assert "recorded 1 question(s)" not in msg
        assert list(tmp_path.rglob("questions.jsonl*")) == [], (
            f"a row was filed under some session, the peer's included: {msg!r}"
        )
        assert list(tmp_path.rglob(_HISTORY_GLOB)) == []
        assert _question_events(protocol_dir) == [], (
            f"a pointer was journalled under the flag stamped 'unknown': {msg!r}"
        )


# ---------------------------------------------------------------------------
# 2c. The record is bounded
# ---------------------------------------------------------------------------


class TestTheLogIsBounded:
    """Nothing bounded the files this record replaced: 2.90 MB across three.

    Same budget as the record-durability append-logs the side-state slots
    carry: 5 MiB, five generations. The hook borrows ``rotate_log`` rather
    than carrying a second rotation implementation.
    """

    def test_an_oversized_log_rotates_before_the_append(self, run_hook, tmp_path):
        (tmp_path / "protocol-testing").mkdir()
        folder = _session_folder(tmp_path)
        folder.mkdir(parents=True)
        log_file = folder / "questions.jsonl"
        log_file.write_bytes(b"x" * (5 * 1024 * 1024 + 1))

        out = run_hook(
            SCRIPT,
            _question_payload(),
            env={"IVY_WORKSPACE_ROOT": str(tmp_path)},
            cwd=tmp_path,
        )

        assert "recorded 1 question(s)" in out["systemMessage"]
        rotated = folder / "questions.jsonl.1"
        assert rotated.is_file(), "the oversized log must be rotated out of the way"
        assert rotated.stat().st_size == 5 * 1024 * 1024 + 1
        assert len(_rows(log_file)) == 1, "the new record starts the fresh generation"

    def test_a_log_under_the_bound_is_appended_to_not_rotated(self, run_hook, tmp_path):
        (tmp_path / "protocol-testing").mkdir()
        folder = _session_folder(tmp_path)
        folder.mkdir(parents=True)
        log_file = folder / "questions.jsonl"
        log_file.write_text('{"id": "preexisting"}\n')

        run_hook(
            SCRIPT,
            _question_payload(),
            env={"IVY_WORKSPACE_ROOT": str(tmp_path)},
            cwd=tmp_path,
        )

        assert not (folder / "questions.jsonl.1").exists()
        assert len(log_file.read_text().splitlines()) == 2


# ---------------------------------------------------------------------------
# 3. Active workflow → the same record, with the workflow as data, + journal entry
# ---------------------------------------------------------------------------


class TestActiveWorkflow:
    @pytest.fixture
    def active_protocol(self, tmp_path: Path) -> Path:
        protocol_dir = tmp_path / "protocol-testing" / "test_proto"
        protocol_dir.mkdir(parents=True)
        seed_active_workflow(str(protocol_dir), "build", "Phase 3")
        # The payloads below carry this id: a writer files by the flag its
        # session owns (journal map ticket 16), so the flag must be stamped.
        stamp_workflow_session(str(protocol_dir), "ask-test-1")
        return protocol_dir

    def test_the_row_lands_in_the_session_folder_with_its_workflow(
        self, run_hook, tmp_path, active_protocol
    ):
        env = {"IVY_WORKSPACE_ROOT": str(tmp_path)}
        out = run_hook(
            SCRIPT,
            {
                "tool_name": "AskUserQuestion",
                "session_id": "ask-test-1",
                "tool_input": {
                    "questions": [
                        {
                            "question": "Multi?",
                            "header": "Pick",
                            "multiSelect": True,
                            "options": [
                                {"label": "A", "description": "a"},
                                {"label": "B", "description": "b"},
                            ],
                        }
                    ]
                },
                "tool_response": {
                    "answers": {"Multi?": "A, B"},
                    "annotations": {"Multi?": {"notes": "user typed extra context"}},
                },
            },
            env=env,
            cwd=tmp_path,
        )
        assert "[ivy-question] recorded 1 question(s), 1 answer(s)" in out["systemMessage"]

        records = _rows(_session_folder(tmp_path) / "questions.jsonl")
        assert len(records) == 1
        record = records[0]
        assert set(record) == _BASE_KEYS | _WORKFLOW_KEYS | {"annotations"}
        assert record["active_workflow"] is True
        assert record["workflow"] == "build"
        assert record["phase"] == "Phase 3"
        assert Path(record["protocol_dir"]) == active_protocol
        assert record["annotations"] == {"Multi?": {"notes": "user typed extra context"}}
        assert list(tmp_path.rglob(_HISTORY_GLOB)) == [], (
            "filing by workflow ended: nothing is written into a home"
        )
        assert list(active_protocol.rglob("questions.jsonl*")) == []

    def test_appends_journal_event(self, run_hook, tmp_path, active_protocol):
        env = {"IVY_WORKSPACE_ROOT": str(tmp_path)}
        run_hook(
            SCRIPT,
            {
                "tool_name": "AskUserQuestion",
                "session_id": "ask-test-1",
                "tool_input": {
                    "questions": [
                        {"question": "Q1?", "header": "1", "multiSelect": False, "options": []},
                        {"question": "Q2?", "header": "2", "multiSelect": False, "options": []},
                    ]
                },
                "tool_response": {"answers": {"Q1?": "yes", "Q2?": "no"}},
            },
            env=env,
            cwd=tmp_path,
        )

        question_events = _question_events(active_protocol)
        assert len(question_events) == 1
        payload = question_events[0]["payload"]
        assert payload["question_count"] == 2
        assert payload["answer_count"] == 2
        # The pointer's address: the row with this id, in the Question record
        # of the session that asked.
        (record,) = _rows(_session_folder(tmp_path) / "questions.jsonl")
        assert payload["record_id"] == record["id"]

    def test_a_failed_row_write_journals_no_pointer(
        self, run_hook, tmp_path, active_protocol
    ):
        """A pointer is written only when its row was: it must not point at nothing."""
        blocked = _session_folder(tmp_path) / "questions.jsonl"
        blocked.mkdir(parents=True)

        out = run_hook(
            SCRIPT,
            _question_payload(),
            env={"IVY_WORKSPACE_ROOT": str(tmp_path)},
            cwd=tmp_path,
        )

        msg = out["systemMessage"]
        assert "[ivy-question] JSONL write FAILED at " in msg, msg
        assert _question_events(active_protocol) == []
        assert "journal pointer" not in msg

    def test_appends_to_the_existing_record(self, run_hook, tmp_path, active_protocol):
        log_file = _session_folder(tmp_path) / "questions.jsonl"
        log_file.parent.mkdir(parents=True, exist_ok=True)
        log_file.write_text('{"id": "preexisting", "ts": "2026-01-01T00:00:00+00:00"}\n')
        env = {"IVY_WORKSPACE_ROOT": str(tmp_path)}
        run_hook(
            SCRIPT,
            _question_payload(),
            env=env,
            cwd=tmp_path,
        )
        records = _rows(log_file)
        assert len(records) == 2
        assert records[0]["id"] == "preexisting"
        assert records[1]["active_workflow"] is True
        assert set(records[1]) == _BASE_KEYS | _WORKFLOW_KEYS
