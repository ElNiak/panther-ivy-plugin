"""The hook writers resolve each citation's pointer when they write it.

``lib/workflow_state/pointer_resolver.py`` reads what one pointer names: a journal row in the
named home's live journal or its archive, a preserved output in the citing home's store, a
determination, a file as given, a question row. The writers in ``record_writer.py`` keep every
citation, mark one that does not resolve ``unresolved`` with the reason and warn on the hold, and
copy a resolved journal row's payload. The stamping hook completes a user act's question-record
citation, which the engine writes with only its row id, with the session it belongs to, and
resolves it then.
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

import pytest
import yaml

from tests._shared_helpers import commit, git

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib import record_stamp as rs  # noqa: E402
from lib.workflow_state import pointer_resolver as pr  # noqa: E402
from lib.workflow_state import record_writer  # noqa: E402

SESSION = "mirror-test-1"
PAYLOAD = {"gate": "g2", "verdict": "sound", "vote": "3-of-3"}
SUBJECT = {"kind": "requirement_tag", "value": "rfc4271:6.8"}


class _Spent:
    def remaining(self) -> float:
        return 0.0


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for home in ("bgp", "quic"):
        (tmp_path / "protocol-testing" / home).mkdir(parents=True)
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "obs"))
    return tmp_path


@pytest.fixture
def bgp(workspace: Path) -> record_writer.Home:
    home = record_writer.resolve_home("bgp", SESSION)
    assert isinstance(home, record_writer.Home), home
    return home


def _state(workspace: Path, home: str = "bgp") -> Path:
    state = workspace / "protocol-testing" / home / ".panther-ivy"
    state.mkdir(parents=True, exist_ok=True)
    return state


def _row(event_id: str, payload: dict) -> dict:
    return {
        "ts": "2026-10-01T10:00:00+00:00",
        "type": "gate_verdict",
        "workflow": None,
        "phase": None,
        "payload": payload,
        "event_id": event_id,
        "session_id": None,
    }


def _journal(workspace: Path, rows: list[dict], home: str = "bgp", archive: str | None = None) -> None:
    state = _state(workspace, home)
    if archive is None:
        path = state / "workflow-journal.yaml"
    else:
        (state / "journal-archive").mkdir(exist_ok=True)
        path = state / "journal-archive" / archive
    path.write_text(yaml.safe_dump(rows, sort_keys=False))


def _preserved(workspace: Path, sub_kind: str, content: bytes) -> dict:
    digest = hashlib.sha256(content).hexdigest()
    folder = _state(workspace) / "preserved" / sub_kind
    folder.mkdir(parents=True, exist_ok=True)
    (folder / digest).write_bytes(content)
    return {"digest": digest, "size": len(content), "sub_kind": sub_kind}


def _question_row(workspace: Path, session: str, row_id: str) -> None:
    folder = workspace / "obs" / "sessions" / session
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "questions.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"id": row_id, "questions": []}) + "\n")


def _budget() -> record_writer.Deadline:
    return record_writer.Deadline(5.0)


def _cite(kind: str, pointer: dict) -> dict:
    return record_writer.citation(kind, pointer, attached_at="2026-10-12T09:00:00+00:00", attached_by=SESSION)


def _write(bgp: record_writer.Home, citations: list[dict], **extra) -> tuple[dict, list[str]]:
    with record_writer.record_hold(bgp, session_id=SESSION) as hold:
        did = record_writer.write_determination(
            hold,
            decider="gate",
            question="Is the layer sound?",
            alternatives=[{"text": "SOUND"}],
            answer="SOUND",
            rationale="not given",
            subject=SUBJECT,
            citations=citations,
            ai_stamp=None,
            source_stamp={"commit": None, "path": None, "dirty": None},
            summary="G2 SOUND",
            **extra,
        ).determination_id
        warnings = list(hold.warnings)
    record = yaml.safe_load((Path(bgp.protocol_dir) / ".panther-ivy" / "determinations" / f"{did}.yaml").read_text())
    return record, warnings


# ---------------------------------------------------------------------------
# The resolver
# ---------------------------------------------------------------------------


class TestTheResolver:
    def test_a_journal_row_resolves_live_and_in_the_archive(self, workspace: Path):
        _journal(workspace, [_row("aaaaaaaaaaaa", {"x": 1})])
        _journal(workspace, [_row("bbbbbbbbbbbb", PAYLOAD)], archive="2026-10-01.yaml")
        live = pr.resolve("bgp", "journal_row", {"home": "bgp", "event_id": "aaaaaaaaaaaa"}, _budget())
        archived = pr.journal_payload({"home": "bgp", "event_id": "bbbbbbbbbbbb"}, _budget())
        assert live == pr.payload_bytes({"x": 1})
        assert archived == PAYLOAD

    @pytest.mark.parametrize("text", [b"{not: [a list", b"- caf\xe9\n"], ids=["yaml", "utf-8"])
    def test_an_unreadable_journal_hides_no_row_of_its_archive_and_is_named(self, workspace: Path, text: bytes):
        _journal(workspace, [_row("bbbbbbbbbbbb", PAYLOAD)], archive="2026-10-01.yaml")
        (_state(workspace) / "workflow-journal.yaml").write_bytes(text)
        archived = pr.journal_payload({"home": "bgp", "event_id": "bbbbbbbbbbbb"}, _budget())
        missing = pr.journal_payload({"home": "bgp", "event_id": "cccccccccccc"}, _budget())
        assert archived == PAYLOAD
        assert missing.reason.startswith("no event cccccccccccc in the bgp journal or its archive (cannot parse")

    def test_a_citation_behind_a_closed_folder_names_that_folder(self, workspace: Path):
        for day in ("2026-10-01", "2026-10-02"):
            _journal(workspace, [_row("bbbbbbbbbbbb", PAYLOAD)], archive=f"{day}.yaml")
        archive = _state(workspace) / "journal-archive"
        determinations = _state(workspace) / "determinations"
        determinations.mkdir()
        for folder in (archive, determinations):
            folder.chmod(0o444)
        try:
            row = pr.journal_payload({"home": "bgp", "event_id": "bbbbbbbbbbbb"}, _budget())
            record = pr.resolve("bgp", "determination", {"home": "bgp", "id": "d-0123456789ab"}, _budget())
        finally:
            for folder in (archive, determinations):
                folder.chmod(0o755)
        assert row == pr.Unresolvable(
            "no event bbbbbbbbbbbb in the bgp journal or its archive "
            f"({archive} cannot be read or entered. Change its permissions.)"
        )
        assert record == pr.Unresolvable(
            f"determination unreadable: {determinations} cannot be read or entered. Change its permissions."
        )

    def test_a_missing_journal_row_says_where_it_looked(self, workspace: Path):
        got = pr.resolve("bgp", "journal_row", {"home": "quic", "event_id": "cccccccccccc"}, _budget())
        assert got == pr.Unresolvable("no event cccccccccccc in the quic journal or its archive")

    def test_a_home_that_is_not_a_directory_is_named(self, workspace: Path):
        got = pr.resolve("bgp", "determination", {"home": "minip", "id": "d-0123456789ab"}, _budget())
        assert got == pr.Unresolvable("home 'minip' names no directory under protocol-testing/")

    def test_a_preserved_output_is_read_from_the_citing_homes_store(self, workspace: Path):
        kept = _preserved(workspace, "agent_reply", b"VERDICT_SOUND")
        assert pr.resolve("bgp", "preserved_output", kept, _budget()) == b"VERDICT_SOUND"
        assert pr.resolve("quic", "preserved_output", kept, _budget()) == pr.Unresolvable(
            f"no preserved agent_reply {kept['digest']} in home quic"
        )

    def test_a_preserved_output_whose_size_is_wrong_is_named(self, workspace: Path):
        kept = {**_preserved(workspace, "prompt", b"verify it"), "size": 3}
        got = pr.resolve("bgp", "preserved_output", kept, _budget())
        assert got == pr.Unresolvable(f"the preserved prompt {kept['digest']} holds 9 bytes, its size says 3")

    def test_a_file_resolves_relative_to_the_workspace_root_and_by_lines(self, workspace: Path):
        (workspace / "notes.md").write_text("one\ntwo\nthree\n")
        assert pr.resolve("bgp", "file", {"path": "notes.md", "lines": "2-3"}, _budget()) == b"two\nthree\n"
        assert pr.resolve("bgp", "file", {"path": "notes.md", "lines": "9"}, _budget()) == pr.Unresolvable(
            "lines 9 are outside notes.md's 3 lines"
        )
        assert pr.resolve("bgp", "file", {"path": "gone.md"}, _budget()) == pr.Unresolvable("no file gone.md")

    def test_a_question_row_is_read_in_the_named_sessions_record(self, workspace: Path):
        _question_row(workspace, "peer-1", "0123456789ab")
        got = pr.resolve("bgp", "question_record", {"row_id": "0123456789ab", "log": "peer-1"}, _budget())
        assert json.loads(got) == {"id": "0123456789ab", "questions": []}
        missing = pr.resolve("bgp", "question_record", {"row_id": "ffffffffffff", "log": "peer-1"}, _budget())
        assert missing == pr.Unresolvable("no row ffffffffffff in the Question record of session peer-1")

    def test_a_pointer_read_past_the_writers_budget_is_out_of_time(self, workspace: Path):
        _journal(workspace, [_row("aaaaaaaaaaaa", {"x": 1})])
        pointer = {"home": "bgp", "event_id": "aaaaaaaaaaaa"}
        assert pr.resolve("bgp", "journal_row", pointer, _Spent()) == pr.Unresolvable(pr.OUT_OF_TIME)
        assert pr.journal_payload(pointer, _Spent()) == pr.Unresolvable(pr.OUT_OF_TIME)
        assert pr.OUT_OF_TIME == "not resolved: the writer's time budget ran out"

    def test_a_file_at_a_commit_is_read_by_its_id_and_git_says_why_not(self, workspace: Path):
        (workspace / "notes.md").write_text("one\n")
        git(workspace, "init", "-q")
        commit(workspace, "first")
        head = git(workspace, "rev-parse", "HEAD").strip()
        (workspace / "notes.md").write_text("two\n")

        def read(sha: str, path: str = "notes.md") -> object:
            return pr.resolve("bgp", "file", {"path": path, "commit": sha}, _budget())

        assert read(head) == read(head[:8]) == b"one\n"
        assert read(head, "gone.md") == pr.Unresolvable(
            f"no gone.md at commit {head} (git show: fatal: path 'gone.md' does not exist in '{head}')"
        )
        for no_id in ("HEAD", "--output=ran", "abc"):
            assert read(no_id) == pr.Unresolvable(f"{no_id!r} is not a commit id (4 to 64 hexadecimal digits)")

    def test_no_bare_repository_in_the_workspace_is_asked(self, workspace: Path):
        bare = workspace / "bare"
        for name in ("objects", "refs"):
            (bare / name).mkdir(parents=True)
        (bare / "HEAD").write_text("ref: refs/heads/main\n")
        got = pr.resolve("bgp", "file", {"path": "bare/a.md", "commit": "0123abcd"}, _budget())
        assert got == pr.Unresolvable(
            f"file unreadable: git rev-parse: {bare.resolve()} is a bare repository, which is not used"
        )

    def test_a_git_that_ends_with_the_writers_budget_is_out_of_time(self, workspace: Path, monkeypatch):
        def failed(*_args, **_options):
            raise pr.GitFailed("git rev-parse: no answer in 1 seconds")

        class _OneLook:
            left = [1.0, 1.0, 1.0]

            def remaining(self) -> float:
                return self.left.pop() if self.left else 0.0

        monkeypatch.setattr(pr, "read_git", failed)
        got = pr.resolve("bgp", "file", {"path": "a.md", "commit": "0123abcd"}, _OneLook())
        assert got == pr.Unresolvable(pr.OUT_OF_TIME)

    @pytest.mark.parametrize("name", ["workflow-journal.yaml", "journal-archive", "determinations", "preserved"])
    def test_nothing_is_read_through_a_link_that_leads_out_of_the_store(self, workspace: Path, tmp_path_factory, name):
        elsewhere = tmp_path_factory.mktemp("elsewhere")
        state = _state(workspace)
        did = "d-0123456789ab"
        _journal(workspace, [_row("aaaaaaaaaaaa", PAYLOAD)], archive=None if name.endswith("yaml") else "a.yaml")
        kept = _preserved(workspace, "prompt", b"verify it")
        (state / "determinations").mkdir()
        (state / "determinations" / f"{did}.yaml").write_text("{}")
        (state / name).rename(elsewhere / name)
        (state / name).symlink_to(elsewhere / name)
        why = (
            f"{state / name} is a link that leads out of the protocol's own .panther-ivy, "
            f"to {(elsewhere / name).resolve()}"
        )
        row = {"home": "bgp", "event_id": "aaaaaaaaaaaa"}

        kind, pointer, reason = {
            "workflow-journal.yaml": (
                "journal_row", row,
                "no event aaaaaaaaaaaa in the bgp journal or its archive "
                f"(cannot read journal at {state / name}: {why})",
            ),
            "journal-archive": ("journal_row", row, f"journal_row unreadable: {why}"),
            "determinations": ("determination", {"home": "bgp", "id": did}, f"determination unreadable: {why}"),
            "preserved": ("preserved_output", kept, f"preserved_output unreadable: {why}"),
        }[name]

        assert pr.resolve("bgp", kind, pointer, _budget()) == pr.Unresolvable(reason)

    @pytest.mark.parametrize("tracked", [True, False], ids=["the-repositorys", "the-users"])
    def test_a_protocols_folder_may_be_a_link_of_the_users_only(self, workspace: Path, tmp_path_factory, tracked):
        elsewhere = tmp_path_factory.mktemp("elsewhere") / "dns"
        _journal(workspace, [_row("aaaaaaaaaaaa", PAYLOAD)])
        home = workspace / "protocol-testing" / "bgp"
        home.rename(elsewhere)
        git(workspace, "init", "-q")
        if tracked:
            home.symlink_to(elsewhere)
        (workspace / "file").write_text("")
        commit(workspace, "first")
        if not tracked:
            home.symlink_to(elsewhere)

        got = pr.journal_payload({"home": "bgp", "event_id": "aaaaaaaaaaaa"}, _budget())

        why = f"{home}, a link that the repository holds, leads out of the workspace, to {elsewhere.resolve()}"
        journal = home / ".panther-ivy" / "workflow-journal.yaml"
        assert got == (PAYLOAD if not tracked else pr.Unresolvable(
            f"no event aaaaaaaaaaaa in the bgp journal or its archive (cannot read journal at {journal}: {why})"
        ))

    def test_a_question_history_is_not_read_through_a_link(self, workspace: Path, tmp_path_factory):
        elsewhere = tmp_path_factory.mktemp("elsewhere") / "log"
        elsewhere.write_text(json.dumps({"id": "0123456789ab"}) + "\n")
        history = _state(workspace) / "askuserquestion-log.jsonl"
        history.symlink_to(elsewhere)
        got = pr.resolve("bgp", "question_record", {"row_id": "0123456789ab", "home": "bgp"}, _budget())
        assert got == pr.Unresolvable(
            f"question_record unreadable: {history} is a link that leads out of the protocol's own .panther-ivy, "
            f"to {elsewhere.resolve()}"
        )

    @pytest.mark.parametrize("name", ["peer-1", "peer-1/questions.jsonl"])
    def test_a_question_record_is_not_read_through_the_repositorys_link(
        self, workspace: Path, tmp_path_factory, monkeypatch, name
    ):
        elsewhere = tmp_path_factory.mktemp("elsewhere")
        monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(workspace / ".observability"))
        record = Path(".observability", "sessions", name)
        (workspace / record).parent.mkdir(parents=True)
        (workspace / record).symlink_to(elsewhere)
        git(workspace, "init", "-q")
        commit(workspace, "first")
        got = pr.resolve("bgp", "question_record", {"row_id": "0123456789ab", "log": "peer-1"}, _budget())
        assert got == pr.Unresolvable(
            "the Question record of session peer-1 is not read: it leads out of the workspace through "
            f"{record}, a link that the repository holds"
        )

    def test_a_malformed_pointer_never_raises(self, workspace: Path):
        assert pr.resolve("bgp", "file", "notes.md", _budget()) == pr.Unresolvable(
            "a file pointer must be a mapping; got 'notes.md'"
        )


# ---------------------------------------------------------------------------
# The writers
# ---------------------------------------------------------------------------


class TestTheWriters:
    def test_a_missing_journal_row_is_kept_marked_and_warned(self, bgp: record_writer.Home):
        pointer = {"home": "bgp", "event_id": "0123abcd4567"}
        record, warnings = _write(bgp, [_cite("journal_row", pointer)])
        [cite] = record["citations"]
        assert cite["pointer"] == pointer
        assert cite["unresolved"] == "no event 0123abcd4567 in the bgp journal or its archive"
        assert warnings == [
            "citation 1 (journal_row) is cited unresolved: no event 0123abcd4567 in the bgp journal or its archive"
        ]

    def test_a_resolved_journal_row_gains_its_payload(self, bgp: record_writer.Home, workspace: Path):
        _journal(workspace, [_row("aaaaaaaaaaaa", PAYLOAD)])
        record, warnings = _write(bgp, [_cite("journal_row", {"home": "bgp", "event_id": "aaaaaaaaaaaa"})])
        [cite] = record["citations"]
        assert cite["payload_copy"] == PAYLOAD
        assert "unresolved" not in cite
        assert warnings == []

    def test_a_copy_its_writer_took_is_kept(self, bgp: record_writer.Home, workspace: Path):
        _journal(workspace, [_row("aaaaaaaaaaaa", PAYLOAD)])
        taken = {**PAYLOAD, "tally": "SOUND/SOUND/SOUND"}
        cite = record_writer.citation(
            "journal_row",
            {"home": "bgp", "event_id": "aaaaaaaaaaaa"},
            attached_at="2026-10-12T09:00:00+00:00",
            attached_by=SESSION,
            payload_copy=taken,
        )
        record, _ = _write(bgp, [cite])
        assert record["citations"][0]["payload_copy"] == taken

    def test_what_its_writer_marked_unresolved_is_left_as_written(self, bgp: record_writer.Home):
        marked = {**_cite("preserved_output", {"sub_kind": "agent_reply"}), "unresolved": "not preserved: no reply"}
        record, warnings = _write(bgp, [marked])
        assert record["citations"][0]["unresolved"] == "not preserved: no reply"
        assert warnings == []

    def test_a_checks_unresolvable_pointer_is_marked_on_its_citation(self, bgp: record_writer.Home, workspace: Path):
        output = _preserved(workspace, "ai_output", b"type marker = bv[128]")
        rests_on = {"kind": "file", "pointer": {"path": "gone.ivy"}}
        check = {
            "check": "b3",
            "result": "reads as the RFC",
            "runner": "model",
            "access": "full",
            "method": "read-back",
            "pointer": rests_on,
        }
        record, warnings = _write(bgp, [_cite("preserved_output", output), _cite("certification_check", check)])
        [b3] = [c for c in record["citations"] if c["kind"] == "certification_check" and c["pointer"]["check"] == "b3"]
        assert b3["unresolved"] == "its pointer: no file gone.ivy"
        assert "citation 2 (certification_check) is cited unresolved: its pointer: no file gone.ivy" in warnings

    def test_a_users_question_record_with_no_session_is_left_for_the_stamp(self, bgp: record_writer.Home):
        record, warnings = _write(bgp, [_cite("question_record", {"row_id": "0123456789ab"})])
        assert "unresolved" not in record["citations"][0]
        assert warnings == []

    def test_a_withdrawals_citation_is_resolved(self, bgp: record_writer.Home):
        record, _ = _write(bgp, [])
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            record_writer.withdraw(
                hold,
                record["id"],
                withdrawer="user",
                author="user",
                citations=[_cite("question_record", {"row_id": "ffffffffffff", "log": SESSION})],
            )
            warnings = list(hold.warnings)
        folder = Path(bgp.protocol_dir) / ".panther-ivy" / "determinations"
        entry = yaml.safe_load((folder / f"{record['id']}.yaml").read_text())["history"][-1]
        reason = f"no row ffffffffffff in the Question record of session {SESSION}"
        assert entry["citations"][0]["unresolved"] == reason
        assert any(reason in w for w in warnings)

    def test_the_gate_tally_writer_resolves_under_its_own_budget(
        self, workspace: Path, monkeypatch: pytest.MonkeyPatch
    ):
        from lib.workflow_state import gate_records

        # The gate tally writer's own budget, spent before it starts.
        monkeypatch.setattr(gate_records, "Deadline", lambda seconds: record_writer.Deadline(0.0))
        entries = [{"verdict": "SOUND", "line": 'VERDICT_SOUND(#401, "holds", "t:1")', "model": "m"}] * 3
        gate_records.write_gate_records(
            {"session_id": SESSION},
            "g4",
            entries,
            "SOUND",
            verdict_event_id="abcdefabcdef",
            verdict_payload=dict(PAYLOAD),
            dispatch={"home": "bgp", "event_id": "0123456789ab", "artifact": None},
        )
        [det] = [yaml.safe_load(p.read_text()) for p in (_state(workspace) / "determinations").glob("d-*.yaml")]
        [row] = [c for c in det["citations"] if c["kind"] == "journal_row"]
        assert row["unresolved"] == pr.OUT_OF_TIME
        assert row["payload_copy"] == PAYLOAD

    def test_a_spent_writers_budget_marks_what_it_did_not_read(self, bgp: record_writer.Home, workspace: Path):
        (workspace / "notes.md").write_text("one\n")
        deadline = record_writer.Deadline(0.0)
        time.sleep(0.001)
        record, warnings = _write(bgp, [_cite("file", {"path": "notes.md"})], deadline=deadline)
        assert record["citations"][0]["unresolved"] == pr.OUT_OF_TIME
        assert warnings == [f"citation 1 (file) is cited unresolved: {pr.OUT_OF_TIME}"]


# ---------------------------------------------------------------------------
# The stamp completes a user act's question-record citation
# ---------------------------------------------------------------------------

AT = "2026-10-12T09:30:00+00:00"
TID = "t-0123456789ab"


def _user_closed_ticket(workspace: Path, row_id: str, at: str = AT) -> Path:
    folder = _state(workspace) / "tickets"
    folder.mkdir(parents=True, exist_ok=True)
    user_cite = {
        "kind": "question_record",
        "pointer": {"row_id": row_id},
        "attached_at": at,
        "attached_by": "user",
        "at_settling": True,
    }
    ticket = {
        "id": TID,
        "kind": "work",
        "text": "a ticket",
        "opened_at": "2026-10-12T09:00:00+00:00",
        "opened_by": "session",
        "blockers": [],
        "notes": [],
        "history": [],
        "close": {"by": "user", "at": at, "word": "done", "citations": [user_cite]},
    }
    path = folder / f"{TID}.yaml"
    path.write_text(yaml.safe_dump(ticket, sort_keys=False))
    return path


class TestTheStamp:
    def test_the_users_row_is_completed_with_the_session_and_resolves(self, workspace: Path):
        _question_row(workspace, SESSION, "0123456789ab")
        _user_closed_ticket(workspace, "0123456789ab")
        result = rs.stamp_record(_state(workspace), TID, AT, SESSION)
        [cite] = result.record["close"]["citations"]
        assert cite["pointer"] == {"row_id": "0123456789ab", "log": SESSION}
        assert "unresolved" not in cite
        assert "close.citations[0].pointer.log" in result.sites
        assert result.unresolved == ()

    def test_a_row_not_in_the_sessions_record_is_marked(self, workspace: Path):
        path = _user_closed_ticket(workspace, "ffffffffffff")
        result = rs.stamp_record(_state(workspace), TID, AT, SESSION)
        reason = f"no row ffffffffffff in the Question record of session {SESSION}"
        assert result.unresolved == (f"close.citations[0]: {reason}",)
        on_disk = yaml.safe_load(path.read_text())["close"]["citations"][0]
        assert on_disk["unresolved"] == reason
        assert on_disk["pointer"]["log"] == SESSION

    def test_another_acts_citation_is_never_completed(self, workspace: Path):
        _user_closed_ticket(workspace, "0123456789ab", at="2026-10-12T08:00:00+00:00")
        result = rs.stamp_record(_state(workspace), TID, AT, SESSION)
        assert result.record["close"]["citations"][0]["pointer"] == {"row_id": "0123456789ab"}
        assert result.sites == ()
