"""The hook-side record writer: determinations, question tickets and their amendments.

``lib/workflow_state/record_writer.py`` is the hooks' copy of what the engine's record action
writes (hooks never import the engine). A hook knows its session, so it writes the session id and
the AI stamp itself instead of leaving them for a stamping hook. Every write runs inside one hold
of the home's record lock, and the journal rows the writes owe are appended inside that hold.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from tests import _parity

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.hook_utils import drain_warnings  # noqa: E402
from lib.workflow_state import (  # noqa: E402
    LockOrderError,
    RECORD_SCHEMA,
    record_writer,
    stamp_workflow_session,
)
from tests._active_workflow import seed_active_workflow  # noqa: E402

SESSION = "writer-test-1"
SUBJECT = {"kind": "requirement_tag", "value": "rfc4271:6.8"}
AI_STAMP = {
    "models": ["claude-opus-5-5"],
    "claude_code_version": "2.1.300",
    "plugin_version": "1.0.0",
    "plugin_commit": "0" * 40,
}
NOW = "2026-10-12T05:00:00+00:00"


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "protocol-testing" / "bgp").mkdir(parents=True)
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
    return tmp_path


@pytest.fixture
def bgp(workspace: Path) -> record_writer.Home:
    home = record_writer.resolve_home("bgp", SESSION)
    assert isinstance(home, record_writer.Home), home
    return home


def _records(home: record_writer.Home, directory: str) -> list[dict]:
    folder = Path(home.protocol_dir) / ".panther-ivy" / directory
    return [yaml.safe_load(p.read_text()) for p in sorted(folder.glob("*.yaml"))]


def _journal(home: record_writer.Home) -> list[dict]:
    path = Path(home.protocol_dir) / ".panther-ivy" / "workflow-journal.yaml"
    return (yaml.safe_load(path.read_text()) if path.exists() else None) or []


def _determine(hold: record_writer.Hold, **overrides) -> record_writer.Determined:
    fields = dict(
        decider="user",
        question="Which connection?",
        alternatives=[{"text": "Higher", "argument": "the RFC", "recommended": True}],
        answer="Higher",
        rationale="not given",
        subject=SUBJECT,
        citations=[],
        ai_stamp=AI_STAMP,
        source_stamp={"commit": None, "path": None, "dirty": None},
        summary="Collision: Higher",
        question_record_id="0123456789ab",
    )
    fields.update(overrides)
    return record_writer.write_determination(hold, **fields)


class TestTheHome:
    def test_a_named_protocol(self, workspace: Path):
        home = record_writer.resolve_home("bgp", SESSION)
        assert home == record_writer.Home("bgp", str(workspace / "protocol-testing" / "bgp"))

    def test_the_plugin_home(self, workspace: Path):
        home = record_writer.resolve_home("plugin", SESSION)
        assert home == record_writer.Home("plugin", str(workspace / "protocol-testing"))

    def test_a_named_home_that_does_not_exist_is_a_reason(self, workspace: Path):
        reason = record_writer.resolve_home("quic", SESSION)
        assert reason == "the home 'quic' is not a protocol under protocol-testing/"

    def test_no_name_takes_the_flag_the_session_owns(self, workspace: Path):
        bgp_dir = workspace / "protocol-testing" / "bgp"
        seed_active_workflow(str(bgp_dir), "refine", "4")
        stamp_workflow_session(str(bgp_dir), SESSION)
        assert record_writer.resolve_home(None, SESSION) == record_writer.Home("bgp", str(bgp_dir))

    def test_no_name_and_no_flag_is_a_reason(self, workspace: Path):
        reason = record_writer.resolve_home(None, SESSION)
        assert reason == "no home is named and this session owns no workflow flag"

    def test_no_protocol_testing_is_a_reason(self, tmp_path: Path, monkeypatch):
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        assert record_writer.resolve_home("bgp", SESSION) == (
            "no protocol-testing/ under the workspace root"
        )


def _git(cwd: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True, env=env
    ).stdout.strip()


class TestTheSourceStamp:
    @pytest.fixture
    def model_file(self, workspace: Path) -> Path:
        _git(workspace, "init", "-q")
        _git(workspace, "config", "user.email", "t@example.com")
        _git(workspace, "config", "user.name", "t")
        path = workspace / "protocol-testing" / "bgp" / "conn.ivy"
        path.write_text("#lang ivy1.7\n")
        _git(workspace, "add", "-A")
        _git(workspace, "commit", "-q", "-m", "x")
        return path

    def test_a_clean_file_relative_to_the_workspace_root(self, workspace: Path, model_file: Path):
        subject = dict(SUBJECT, file="protocol-testing/bgp/conn.ivy")
        stamp, gap = record_writer.source_stamp(subject, record_writer.Deadline(5))
        assert gap is None
        assert stamp == {
            "commit": _git(workspace, "rev-parse", "HEAD"),
            "path": "protocol-testing/bgp/conn.ivy",
            "dirty": False,
        }

    def test_an_uncommitted_change_marks_it_dirty(self, workspace: Path, model_file: Path):
        model_file.write_text("#lang ivy1.7\n# changed\n")
        subject = dict(SUBJECT, file="protocol-testing/bgp/conn.ivy")
        stamp, _ = record_writer.source_stamp(subject, record_writer.Deadline(5))
        assert stamp["dirty"] is True

    def test_a_subject_naming_no_file_is_a_null_stamp_and_a_gap(self, workspace: Path):
        stamp, gap = record_writer.source_stamp(SUBJECT, record_writer.Deadline(5))
        assert stamp == {"commit": None, "path": None, "dirty": None}
        assert gap == "source stamp not computed: the subject 'rfc4271:6.8' names no file"

    def test_a_missing_file_is_a_null_stamp_and_a_gap(self, workspace: Path):
        subject = dict(SUBJECT, file="protocol-testing/bgp/gone.ivy")
        stamp, gap = record_writer.source_stamp(subject, record_writer.Deadline(5))
        assert stamp["commit"] is None
        assert gap.startswith("source stamp not computed for ")

    def test_a_spent_deadline_computes_nothing(self, workspace: Path, model_file: Path):
        subject = dict(SUBJECT, file="protocol-testing/bgp/conn.ivy")
        stamp, gap = record_writer.source_stamp(subject, record_writer.Deadline(0))
        assert stamp["commit"] is None
        assert gap == "source stamp not computed: the hook's deadline was spent"

    def test_a_plugin_topic_uses_the_plugin_root(self, workspace: Path, monkeypatch):
        monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(PLUGIN_ROOT))
        subject = {"kind": "plugin_topic", "value": "the framing"}
        stamp, gap = record_writer.source_stamp(subject, record_writer.Deadline(5))
        assert gap is None, gap
        assert stamp["commit"] == _git(PLUGIN_ROOT, "rev-parse", "HEAD")

    SNAP_SHA = "dd29f8029f3058e83b1d94ac6b701e7cc936ab27"

    def _snapshot(self, workspace: Path, manifest: str) -> Path:
        # The snapshot sits inside the workspace's own repository, as it does under PANTHER:
        # git run in it would answer for that repository instead.
        _git(workspace, "init", "-q")
        _git(workspace, "config", "user.email", "t@example.com")
        _git(workspace, "config", "user.name", "t")
        (workspace / "README").write_text("outer\n")
        _git(workspace, "add", "-A")
        _git(workspace, "commit", "-q", "-m", "outer")
        root = workspace / ".plugin-snapshots" / self.SNAP_SHA
        root.mkdir(parents=True)
        (root / ".session-snapshot.json").write_text(manifest)
        return root

    def test_a_plugin_topic_under_a_snapshot_names_the_snapshots_commit(
        self, workspace: Path, monkeypatch
    ):
        root = self._snapshot(workspace, json.dumps({"sha": self.SNAP_SHA}))
        monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(root))
        subject = {"kind": "plugin_topic", "value": "the framing"}
        stamp, gap = record_writer.source_stamp(subject, record_writer.Deadline(5))
        assert gap is None, gap
        assert stamp == {
            "commit": self.SNAP_SHA,
            "path": "plugins/panther-ivy-plugin",
            "dirty": False,
        }

    def test_a_plugin_topic_under_an_unreadable_snapshot_is_a_null_stamp_and_a_gap(
        self, workspace: Path, monkeypatch
    ):
        root = self._snapshot(workspace, "{not json")
        monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(root))
        subject = {"kind": "plugin_topic", "value": "the framing"}
        stamp, gap = record_writer.source_stamp(subject, record_writer.Deadline(5))
        assert stamp == {"commit": None, "path": None, "dirty": None}
        assert gap is not None and ".session-snapshot.json" in gap, gap


class TestCitations:
    def test_a_well_formed_citation_is_kept_with_its_attach_stamp(self):
        kept, dropped = record_writer.check_citations(
            [{"kind": "file", "pointer": {"path": "a.ivy", "lines": "3-5"}, "note": "n"}],
            attached_at=NOW,
            attached_by=SESSION,
        )
        assert dropped == []
        assert kept == [
            {
                "kind": "file",
                "pointer": {"path": "a.ivy", "lines": "3-5"},
                "attached_at": NOW,
                "attached_by": SESSION,
                "at_settling": True,
                "note": "n",
            }
        ]

    @pytest.mark.parametrize(
        ("item", "reason"),
        [
            ({"kind": "certification_check", "pointer": {}}, "a certification_check citation's pointer is the check"),
            ({"kind": "rumour", "pointer": {}}, "a citation's kind must be one of"),
            ({"kind": "file", "pointer": {"line": 3}}, "a file citation's pointer takes path"),
            ({"kind": "determination", "pointer": {"home": "bgp", "id": "t-0123456789ab"}}, "names a determination id"),
            ({"kind": "preserved_output", "pointer": {"digest": "a", "size": 1, "sub_kind": "x"}}, "sub_kind must be one of"),
            ("file", "a citation is {kind, pointer[, note]}"),
        ],
    )
    def test_a_malformed_citation_is_dropped_and_named(self, item, reason):
        good = {"kind": "journal_row", "pointer": {"home": "bgp", "event_id": "e1"}}
        kept, dropped = record_writer.check_citations(
            [item, good], attached_at=NOW, attached_by=SESSION
        )
        assert [c["kind"] for c in kept] == ["journal_row"]
        (problem,) = dropped
        assert problem.startswith("citation 1: "), problem
        assert reason in problem, problem

    def test_the_pointer_keys_equal_the_engines(self):
        """Both writers take one citation shape; the engine keeps its table in ``record.py``."""
        tree = ast.parse(_parity.require_engine("ivy_lsp/mcp/tools/record.py").read_text())
        engine = _pointer_keys(tree)
        from lib.workflow_state.record_schema import CITATION_POINTER_KEYS

        assert CITATION_POINTER_KEYS == engine


def _pointer_keys(tree: ast.Module) -> dict:
    """``_POINTER_KEYS`` as a value: a dict literal of ``(frozenset({...}), frozenset())`` pairs."""

    def value(node: ast.expr):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "frozenset":
            return frozenset(ast.literal_eval(node.args[0])) if node.args else frozenset()
        if isinstance(node, ast.Tuple):
            return tuple(value(e) for e in node.elts)
        return ast.literal_eval(node)

    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", None) == "_POINTER_KEYS":
            assert isinstance(node.value, ast.Dict)
            return {ast.literal_eval(k): value(v) for k, v in zip(node.value.keys, node.value.values, strict=True)}
    raise AssertionError("the engine's record.py holds no _POINTER_KEYS")


NOT_RUN = "not verified: not run at settling"
AI_OUTPUT = {"kind": "preserved_output", "pointer": {"digest": "ab" * 32, "size": 10, "sub_kind": "ai_output"}}
PROMPT = {"kind": "preserved_output", "pointer": {"digest": "cd" * 32, "size": 7, "sub_kind": "prompt"}}
ROW = {"kind": "journal_row", "pointer": {"home": "bgp", "event_id": "e1"}}


def _outcome(which: str, by: str, **over) -> dict:
    check = {
        "check": which,
        "result": "PASS",
        "runner": by,
        "access": "full",
        "method": "ivy_compile on the changed file",
        "pointer": ROW,
        "names": ["bgp_connection.ivy"],
    }
    check.update(over)
    return {"kind": "certification_check", "pointer": check}


def _checks(record: dict) -> dict[str, dict]:
    return {c["pointer"]["check"]: c["pointer"] for c in record["citations"] if c["kind"] == "certification_check"}


def _prompts(record: dict) -> list[dict]:
    return [
        c for c in record["citations"]
        if c["kind"] == "preserved_output" and c["pointer"].get("sub_kind") == "prompt"
    ]


class TestCertificationChecks:
    """A framed check is taken under the runner rule; a cited AI output gets all five and a prompt."""

    def _check(self, items):
        return record_writer.check_citations(items, attached_at=NOW, attached_by=SESSION)

    def test_an_allowed_outcome_beside_an_ai_output_is_kept(self):
        b2 = _outcome("b2", "model")
        kept, dropped = self._check([AI_OUTPUT, b2])
        assert dropped == []
        assert kept[1]["pointer"] == b2["pointer"]

    @pytest.mark.parametrize(("which", "by", "allowed"), [("b1", "model", "tool"), ("b4", "gate", "user"), ("b5", "user", "tool")])
    def test_a_forbidden_runner_is_kept_as_not_verified_and_named(self, which, by, allowed):
        kept, dropped = self._check([AI_OUTPUT, _outcome(which, by)])
        assert kept[1]["pointer"] == {
            "check": which,
            "result": f"not verified: {by} may not run {which}",
            "runner": by,
        }
        (problem,) = dropped
        assert problem.startswith("citation 2: "), problem
        assert f"may not run {which}" in problem and allowed in problem

    @pytest.mark.parametrize(
        ("over", "reason"),
        [
            ({"check": "b6"}, "check must be one of b1"),
            ({"runner": "critic"}, "runner must be one of user"),
            ({"access": "some"}, "access must be one of full"),
            ({"result": ""}, "result is a non-empty string"),
            ({"names": "one file"}, "names is a non-empty list"),
            ({"pointer": {"kind": "journal_row", "pointer": {}}}, "journal_row citation's pointer"),
            ({"pointer": {"kind": "certification_check", "pointer": {}}}, "pointer is one citation"),
            ({"surplus": 1}, "takes no surplus"),
        ],
    )
    def test_a_malformed_check_is_dropped_and_named(self, over, reason):
        kept, dropped = self._check([AI_OUTPUT, _outcome("b2", "model", **over)])
        assert [c["kind"] for c in kept] == ["preserved_output"]
        (problem,) = dropped
        assert reason in problem, problem

    @pytest.mark.parametrize("missing", ["runner", "access", "method", "pointer"])
    def test_an_outcome_without_all_its_fields_is_dropped(self, missing):
        claim = _outcome("b2", "model")
        del claim["pointer"][missing]
        kept, dropped = self._check([AI_OUTPUT, claim])
        assert [c["kind"] for c in kept] == ["preserved_output"]
        (problem,) = dropped
        assert missing in problem, problem

    def test_a_not_verified_check_holds_its_reason_alone(self):
        claim = {"kind": "certification_check", "pointer": {"check": "b5", "result": "not verified: no IUT"}}
        kept, dropped = self._check([AI_OUTPUT, claim])
        assert dropped == []
        assert kept[1]["pointer"] == claim["pointer"]

    def test_a_check_with_no_ai_output_cited_is_dropped(self):
        kept, dropped = self._check([ROW, _outcome("b1", "tool")])
        assert [c["kind"] for c in kept] == ["journal_row"]
        (problem,) = dropped
        assert problem.startswith("citation 2: ") and "AI output" in problem, problem

    def test_a_determination_citing_ai_output_carries_five_checks_and_a_prompt(self, bgp):
        kept, _ = self._check([AI_OUTPUT])
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            _determine(hold, citations=kept)
            now = hold.now
        (record,) = _records(bgp, "determinations")
        checks = _checks(record)
        assert sorted(checks) == ["b1", "b2", "b3", "b4", "b5"]
        assert all(check == {"check": name, "result": NOT_RUN} for name, check in checks.items())
        (prompt,) = _prompts(record)
        assert prompt["pointer"] == {"sub_kind": "prompt"}
        assert prompt["unresolved"] == "not preserved: the framing cites no prompt"
        for cite in record["citations"][1:]:
            assert (cite["attached_at"], cite["attached_by"], cite["at_settling"]) == (now, SESSION, True)

    def test_a_given_outcome_is_kept_and_the_other_four_filled(self, bgp):
        kept, _ = self._check([AI_OUTPUT, PROMPT, _outcome("b2", "model")])
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            _determine(hold, citations=kept)
        (record,) = _records(bgp, "determinations")
        checks = _checks(record)
        assert checks["b2"]["result"] == "PASS"
        assert [checks[c]["result"] for c in ("b1", "b3", "b4", "b5")] == [NOT_RUN] * 4
        (prompt,) = _prompts(record)
        assert prompt["pointer"] == PROMPT["pointer"]

    def test_an_unresolved_ai_output_carries_the_checks_too(self, bgp):
        unresolved = record_writer.citation(
            "preserved_output", {"sub_kind": "ai_output"}, attached_at=NOW, attached_by=SESSION
        )
        unresolved["unresolved"] = "not preserved: the file could not be read"
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            _determine(hold, decider="gate", citations=[unresolved])
        (record,) = _records(bgp, "determinations")
        assert len(_checks(record)) == 5
        (prompt,) = _prompts(record)
        assert prompt["unresolved"] == "not preserved: the writer holds no prompt"

    def test_a_determination_citing_no_ai_output_carries_no_check(self, bgp):
        kept, _ = self._check([ROW])
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            _determine(hold, citations=kept)
        (record,) = _records(bgp, "determinations")
        assert _checks(record) == {}
        assert _prompts(record) == []


class TestTheHold:
    def test_a_hold_inside_a_hold_is_refused(self, bgp):
        with record_writer.record_hold(bgp, session_id=SESSION):
            with pytest.raises(LockOrderError):
                with record_writer.record_hold(bgp, session_id=SESSION):
                    pass

    def test_the_hold_carries_the_homes_workflow(self, bgp):
        seed_active_workflow(bgp.protocol_dir, "refine", "4")
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            assert (hold.workflow, hold.phase) == ("refine", "4")

    def test_a_row_the_journal_does_not_take_is_a_warning_that_points_to_the_reason(self, bgp):
        drain_warnings()
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            (bgp.state_dir / "workflow-journal.yaml.lock").mkdir()
            tid = record_writer.open_ticket(hold, kind="question", text="Q", by="question_recorder")
        assert hold.warnings == ["ticket_opened journal row not written (see warning)"]
        (reason,) = drain_warnings()
        assert "ticket_opened not written to " in reason and ": IsADirectoryError: " in reason
        assert (bgp.state_dir / "tickets" / f"{tid}.yaml").is_file()

    @pytest.mark.parametrize("linked", ["state", "folder", "record", None])
    def test_a_record_behind_a_link_that_leads_nowhere_is_unreadable_not_missing(
        self, bgp, linked, tmp_path
    ):
        """The state folder's link is met only by a hold whose folder went away since."""
        state, tid = bgp.state_dir, "t-0123456789ab"
        path = state / "tickets" / f"{tid}.yaml"
        hold = record_writer.Hold(bgp, SESSION, None, None, NOW)
        if linked is not None:
            link = {"state": state, "folder": path.parent, "record": path}[linked]
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(tmp_path / "gone")
        why = f"no ticket {tid} in this home" if linked is None else f"ticket {tid} is unreadable: "
        with pytest.raises(record_writer.RecordRefused, match=why):
            record_writer.read_record(hold, "ticket", tid)


class TestADetermination:
    def test_it_is_written_whole_with_its_pointer_row(self, bgp):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            written = _determine(hold, own_answer="my own", open_discrepancy="a conflict")
        (record,) = _records(bgp, "determinations")
        assert record["id"] == written.determination_id
        assert set(RECORD_SCHEMA["determination"]["required"]) <= set(record)
        assert set(record) <= set(
            RECORD_SCHEMA["determination"]["required"] + RECORD_SCHEMA["determination"]["optional"]
        )
        assert record["session_id"] == SESSION
        assert record["ai_stamp"] == AI_STAMP
        assert record["decider"] == "user"
        assert record["question_record_id"] == "0123456789ab"
        assert record["own_answer"] == "my own"
        assert record["open_discrepancy"] == "a conflict"
        (row,) = _journal(bgp)
        assert row["type"] == "decision"
        assert row["session_id"] == SESSION
        assert row["payload"] == {
            "summary": "Collision: Higher",
            "determination_id": written.determination_id,
        }

    @pytest.mark.parametrize(
        "content",
        [b"text: caf\xe9", b"at: 2026-99-99", b"[" * 5000 + b"]" * 5000],
        ids=["utf-8", "date", "nested"],
    )
    def test_a_record_that_cannot_be_read_is_refused(self, bgp, content):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            tid = record_writer.open_ticket(hold, kind="question", text="Q", by="question_recorder")
            (bgp.state_dir / "tickets" / f"{tid}.yaml").write_bytes(content)
            with pytest.raises(record_writer.RecordRefused, match="unreadable"):
                record_writer.read_record(hold, "ticket", tid)

    @pytest.mark.parametrize("linked", ["folder", "record"])
    @pytest.mark.parametrize("kind", ["ticket", "determination"])
    def test_a_record_behind_a_link_that_leads_nowhere_is_unreadable(
        self, bgp, tmp_path, kind, linked
    ):
        """It is not missing: the record may be whole where the link used to lead."""
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            if kind == "ticket":
                rid = record_writer.open_ticket(hold, kind="question", text="Q", by="session")
            else:
                rid = _determine(hold).determination_id
            absent = rid[:2] + "0" * 12
            with pytest.raises(record_writer.RecordRefused, match=f"^no {kind} {absent} in this home"):
                record_writer.read_record(hold, kind, absent)
            link = bgp.state_dir / f"{kind}s"
            if linked == "record":
                link = link / f"{rid}.yaml"
            link.rename(tmp_path / "kept")
            if linked == "folder":
                link.symlink_to(tmp_path / "kept")
                with pytest.raises(record_writer.RecordRefused, match=f"^no {kind} {absent} in"):
                    record_writer.read_record(hold, kind, absent)
                link.unlink()
            link.symlink_to(tmp_path / "gone")
            with pytest.raises(record_writer.RecordRefused) as refused:
                record_writer.read_record(hold, kind, rid)
        why = f"{kind} {rid} is unreadable: FileNotFoundError: [Errno 2] "
        assert str(refused.value).startswith(why) and str(link) in str(refused.value)

    def test_an_unknown_decider_is_refused(self, bgp):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            with pytest.raises(record_writer.RecordRefused):
                _determine(hold, decider="oracle")
        assert _records(bgp, "determinations") == []

    def test_each_gap_opens_a_question_ticket_before_the_pointer_row(self, bgp):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            written = _determine(hold, gaps=["tie-break unspecified", "timer unspecified"])
        tickets = _records(bgp, "tickets")
        assert sorted(t["id"] for t in tickets) == sorted(written.gap_ticket_ids)
        for ticket in tickets:
            assert ticket["kind"] == "question"
            assert ticket["opened_by"] == "determination_writer"
            assert ticket["opener"] == {
                "kind": "determination",
                "home": "bgp",
                "id": written.determination_id,
            }
            assert ticket["subject"] == SUBJECT
        assert [r["type"] for r in _journal(bgp)] == ["ticket_opened", "ticket_opened", "decision"]

    def test_the_user_supersedes_a_head_of_any_decider(self, bgp):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            old = _determine(hold, decider="model")
        from lib.side_state import side_state

        folder = side_state({"session_id": SESSION}).session_folder()
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "questions.jsonl").write_text(json.dumps({"id": "aaaaaaaaaaaa"}) + "\n")
        author_cites = [record_writer.citation(
            "question_record", {"row_id": "aaaaaaaaaaaa", "log": SESSION},
            attached_at=NOW, attached_by="user",
        )]
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            new = _determine(
                hold,
                supersedes=[old.determination_id],
                author="user",
                author_citations=author_cites,
            )
        assert new.superseded_ids == [old.determination_id]
        head = next(r for r in _records(bgp, "determinations") if r["id"] == old.determination_id)
        (entry,) = head["history"]
        assert entry["kind"] == "supersession"
        assert entry["superseded_by"] == new.determination_id
        assert entry["by"] == "user"
        assert entry["citations"] == author_cites

    def test_a_superseded_determination_is_no_head_and_nothing_is_written(self, bgp):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            old = _determine(hold)
            _determine(hold, supersedes=[old.determination_id], author="user")
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            with pytest.raises(record_writer.RecordRefused, match="is not a head"):
                _determine(hold, supersedes=[old.determination_id], author="user")
        assert len(_records(bgp, "determinations")) == 2

    def test_a_gate_may_not_supersede_a_users_answer(self, bgp):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            old = _determine(hold)
            with pytest.raises(record_writer.RecordRefused, match="a decider supersedes its own kind"):
                _determine(hold, decider="gate", supersedes=[old.determination_id])

    def test_a_target_in_no_record_of_this_home_is_refused(self, bgp):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            with pytest.raises(record_writer.RecordRefused, match="no determination d-0123456789ab"):
                _determine(hold, supersedes=["d-0123456789ab"], author="user")


class TestAQuestionTicket:
    def test_it_is_written_with_its_row(self, bgp):
        opener = {"kind": "question_record", "row_id": "0123456789ab", "log": SESSION}
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            tid = record_writer.open_ticket(
                hold, kind="question", text="Which connection?", by="question_recorder",
                opener=opener, subject=SUBJECT,
            )
        (ticket,) = _records(bgp, "tickets")
        assert ticket["id"] == tid
        assert ticket["opener"] == opener
        assert ticket["opened_by"] == "question_recorder"
        assert set(RECORD_SCHEMA["ticket"]["required"]) <= set(ticket)
        (row,) = _journal(bgp)
        assert row["type"] == "ticket_opened"
        assert row["session_id"] == SESSION
        assert row["payload"] == {
            "ticket_id": tid, "home": "bgp", "kind": "question", "effort_id": None,
            "by": "question_recorder",
        }

    def test_an_unknown_kind_is_refused(self, bgp):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            with pytest.raises(record_writer.RecordRefused):
                record_writer.open_ticket(hold, kind="chore", text="x", by="question_recorder")


    def test_a_null_close_is_open_and_is_closed(self, bgp):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            tid = record_writer.open_ticket(hold, kind="question", text="Q", by="question_recorder")
            path = bgp.state_dir / "tickets" / f"{tid}.yaml"
            path.write_text(yaml.safe_dump({**yaml.safe_load(path.read_text()), "close": None}))
            record_writer.close_question(hold, tid, detail="settled", citations=[])
        assert yaml.safe_load(path.read_text())["close"]["detail"] == "settled"

    @pytest.mark.parametrize("close", ["settled by hand", ["done"], ""])
    def test_a_close_that_is_no_mapping_is_refused_and_kept(self, bgp, close):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            tid = record_writer.open_ticket(hold, kind="question", text="Q", by="question_recorder")
            path = bgp.state_dir / "tickets" / f"{tid}.yaml"
            path.write_text(yaml.safe_dump({**yaml.safe_load(path.read_text()), "close": close}))
            before = path.read_bytes()
            why = f"ticket {tid} holds a 'close' that is not a mapping; correct its file"
            with pytest.raises(record_writer.RecordRefused, match=why):
                record_writer.close_question(hold, tid, detail="settled", citations=[])
        assert path.read_bytes() == before
        assert [row["type"] for row in _journal(bgp)] == ["ticket_opened"]


def _close_citing(did):
    """A done close citing the determination, as the record action writes it."""
    return {
        "by": "holder", "at": NOW, "word": "done",
        "citations": [{"kind": "determination", "pointer": {"home": "bgp", "id": did}}],
    }


class TestAWithdrawal:
    def test_the_user_withdraws_and_the_question_reopens(self, bgp):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            old = _determine(hold, decider="model")
            tid = record_writer.open_ticket(hold, kind="question", text="Q", by="question_recorder")
        path = Path(bgp.protocol_dir) / ".panther-ivy" / "tickets" / f"{tid}.yaml"
        ticket = yaml.safe_load(path.read_text())
        ticket["close"] = _close_citing(old.determination_id)
        path.write_text(yaml.safe_dump(ticket))
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            reopened = record_writer.withdraw(
                hold, old.determination_id, withdrawer="user", author="user", reason="wrong",
            )
        assert reopened == tid
        target = next(r for r in _records(bgp, "determinations") if r["id"] == old.determination_id)
        assert target["history"][-1]["kind"] == "withdrawal"
        assert target["history"][-1]["by"] == "user"
        ticket = yaml.safe_load(path.read_text())
        assert "close" not in ticket and ticket["history"][-1]["kind"] == "reopen"
        last = _journal(bgp)[-1]
        assert last["payload"]["by"] == "withdrawal_writer" and last["payload"]["reopened"] is True

    @pytest.mark.parametrize(
        ("claim", "kept"),
        [
            (None, {}),
            ({"session_id": None, "at": NOW}, {"claim": {"session_id": None, "at": NOW}}),
            ("mine", {"claim": "mine"}),
        ],
        ids=["null", "a-claim", "text"],
    )
    def test_the_reopened_ticket_loses_its_claim_and_a_null_one_is_none(self, bgp, claim, kept):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            old = _determine(hold)
            tid = record_writer.open_ticket(hold, kind="question", text="Q", by="question_recorder")
        path = bgp.state_dir / "tickets" / f"{tid}.yaml"
        by_hand = {"close": _close_citing(old.determination_id), "claim": claim}
        path.write_text(yaml.safe_dump({**yaml.safe_load(path.read_text()), **by_hand}))
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            record_writer.withdraw(hold, old.determination_id, withdrawer="user", author="user")
        ticket = yaml.safe_load(path.read_text())
        assert "claim" not in ticket
        assert ticket["history"][-1]["displaced"] == {"close": by_hand["close"], **kept}

    def test_with_no_ticket_citing_it_a_question_ticket_opens(self, bgp):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            old = _determine(hold)
            tid = record_writer.withdraw(hold, old.determination_id, withdrawer="user", author="user")
        (ticket,) = _records(bgp, "tickets")
        assert ticket["id"] == tid
        assert ticket["opened_by"] == "withdrawal_writer"
        assert ticket["text"] == "Which connection?"

    @pytest.mark.parametrize(
        ("fault", "remedy"),
        [
            ("a file", "Move or remove the file in its place."),
            ("a link to nothing", "Repair or remove the link."),
            ("closed", "{folder} cannot be read or entered. Change its permissions."),
        ],
    )
    def test_a_withdrawal_that_cannot_list_the_tickets_names_the_remedy(self, bgp, fault, remedy):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            old = _determine(hold)
        folder = bgp.state_dir / "tickets"
        if fault == "a file":
            folder.write_text("")
        elif fault == "a link to nothing":
            folder.symlink_to(bgp.state_dir / "gone")
        else:
            folder.mkdir(mode=0)
        try:
            with (
                record_writer.record_hold(bgp, session_id=SESSION) as hold,
                pytest.raises(record_writer.RecordRefused) as refused,
            ):
                record_writer.withdraw(hold, old.determination_id, withdrawer="user", author="user")
        finally:
            if fault == "closed":
                folder.chmod(0o755)
        assert str(refused.value).endswith(
            f"whether a ticket's close cites {old.determination_id} is not known. "
            + remedy.format(folder=folder.resolve())
        )

    def test_a_withdrawal_is_final(self, bgp):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            old = _determine(hold)
            record_writer.withdraw(hold, old.determination_id, withdrawer="user", author="user")
            with pytest.raises(record_writer.RecordRefused, match="already withdrawn"):
                record_writer.withdraw(hold, old.determination_id, withdrawer="user", author="user")

    def test_the_model_withdraws_only_its_own(self, bgp):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            old = _determine(hold)
            with pytest.raises(record_writer.RecordRefused, match="may not withdraw"):
                record_writer.withdraw(hold, old.determination_id, withdrawer="model", author=None)

    @pytest.mark.parametrize(
        "text",
        [
            b"{not: [",
            b"text: caf\xe9\n",
            b"kind: question\nclose: {citations: 7}\n",
            b"kind: question\nclose: {citations: [7]}\n",
        ],
        ids=["yaml", "utf-8", "citations", "citation"],
    )
    def test_a_ticket_it_cannot_read_is_named_and_the_withdrawal_stands(self, bgp, text):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            old = _determine(hold)
            record_writer.open_ticket(hold, kind="question", text="Q", by="question_recorder")
        broken = "t-00000000000a.yaml"
        (bgp.state_dir / "tickets" / broken).write_bytes(text)
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            tid = record_writer.withdraw(hold, old.determination_id, withdrawer="user", author="user")
        assert hold.warnings == [
            f"1 ticket file(s) unreadable or of a wrong shape, not reopened for {old.determination_id}: {broken}"
        ]
        assert (bgp.state_dir / "tickets" / f"{tid}.yaml").is_file()
        (target,) = _records(bgp, "determinations")
        assert [entry["kind"] for entry in target["history"]] == ["withdrawal"]

    def test_a_question_whose_close_is_text_cites_nothing_and_is_left_alone(self, bgp):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            old = _determine(hold)
            tid = record_writer.open_ticket(hold, kind="question", text="Q", by="question_recorder")
        path = bgp.state_dir / "tickets" / f"{tid}.yaml"
        by_hand = {"close": f"settled by {old.determination_id}"}
        path.write_text(yaml.safe_dump({**yaml.safe_load(path.read_text()), **by_hand}))
        before = path.read_bytes()
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            opened = record_writer.withdraw(
                hold, old.determination_id, withdrawer="user", author="user"
            )
        assert (opened != tid, hold.warnings, path.read_bytes()) == (True, [], before)

    def test_a_citing_ticket_is_reopened_beside_one_it_cannot_read(self, bgp):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            old = _determine(hold)
            tid = record_writer.open_ticket(hold, kind="question", text="Q", by="question_recorder")
        tickets = bgp.state_dir / "tickets"
        path = tickets / f"{tid}.yaml"
        close = _close_citing(old.determination_id)
        ticket = {**yaml.safe_load(path.read_text()), "close": close}
        ticket.pop("history", None)  # a ticket with no history yet is reopened too
        path.write_text(yaml.safe_dump(ticket))
        # Their names sort first, so the citing ticket is read after them.
        broken = "t-000000000000.yaml, t-000000000001.yaml"
        for name in broken.split(", "):
            (tickets / name).write_text("{not: [")
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            reopened = record_writer.withdraw(
                hold, old.determination_id, withdrawer="user", author="user"
            )
        assert reopened == tid
        assert "close" not in yaml.safe_load(path.read_text())
        assert hold.warnings == [
            f"2 ticket file(s) unreadable or of a wrong shape, not reopened for {old.determination_id}: {broken}"
        ]

    @pytest.mark.parametrize(
        "wrong",
        [{"history": None}, {"history": 7}, {"id": None}, {"id": 7}, {"id": "t-00000000000b"}],
        ids=["null-history", "number-history", "no-id", "number-id", "another-id"],
    )
    def test_a_citing_ticket_it_cannot_reopen_is_named_and_the_question_is_asked_again(
        self, bgp, wrong
    ):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            old = _determine(hold)
        name = "t-00000000000a"
        ticket = {
            "id": name, "kind": "question", "text": "Q", "history": [],
            "close": _close_citing(old.determination_id), **wrong,
        }
        if ticket["id"] is None:
            del ticket["id"]
        path = bgp.state_dir / "tickets" / f"{name}.yaml"
        path.parent.mkdir(exist_ok=True)
        path.write_text(yaml.safe_dump(ticket))
        before = path.read_bytes()
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            tid = record_writer.withdraw(hold, old.determination_id, withdrawer="user", author="user")
        assert hold.warnings == [
            f"1 ticket file(s) unreadable or of a wrong shape, not reopened for {old.determination_id}: {name}.yaml"
        ]
        assert path.read_bytes() == before
        assert {p.stem for p in path.parent.glob("*.yaml")} == {name, tid}
        (target,) = _records(bgp, "determinations")
        assert [entry["kind"] for entry in target["history"]] == ["withdrawal"]

    @pytest.mark.parametrize("error", ["FileNotFoundError", "NotADirectoryError"])
    def test_a_tickets_folder_it_cannot_list_refuses_before_anything_is_written(self, bgp, error):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            old = _determine(hold)
        folder = bgp.state_dir / "tickets"
        if error == "FileNotFoundError":
            folder.symlink_to(bgp.state_dir / "gone")
        else:
            folder.write_text("a file, where the folder should be")
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            with pytest.raises(
                record_writer.RecordRefused, match=rf"tickets folder of bgp not listed \({error}: "
            ):
                record_writer.withdraw(hold, old.determination_id, withdrawer="user", author="user")
        (target,) = _records(bgp, "determinations")
        assert target["history"] == []


class TestACorrection:
    def test_the_user_corrects_a_users_subject_and_the_old_one_is_kept(self, bgp):
        new_subject = {"kind": "requirement_tag", "value": "rfc4271:6.9"}
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            old = _determine(hold)
            record_writer.correct_subject(
                hold, old.determination_id, new_subject, corrector="user", author="user",
            )
        (record,) = _records(bgp, "determinations")
        assert record["subject"] == new_subject
        (entry,) = record["history"]
        assert entry["kind"] == "correction"
        assert entry["displaced"] == SUBJECT

    @pytest.mark.parametrize("decider", ["model", "gate"])
    def test_the_user_does_not_correct_another_deciders_subject(self, bgp, decider):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            old = _determine(hold, decider=decider)
            with pytest.raises(record_writer.RecordRefused):
                record_writer.correct_subject(
                    hold, old.determination_id, SUBJECT, corrector="user", author="user",
                )


class TestEverySubjectWriteIsPlaced:
    """A subject's file is stored from the Workspace root by every write, and a correction re-stamps."""

    MISROOTED = {"kind": "file_symbol", "value": "conn", "file": "bgp/conn.ivy"}
    PLACED = {"kind": "file_symbol", "value": "conn", "file": "protocol-testing/bgp/conn.ivy"}

    @pytest.fixture
    def model_file(self, workspace: Path) -> Path:
        _git(workspace, "init", "-q")
        _git(workspace, "config", "user.email", "t@example.com")
        _git(workspace, "config", "user.name", "t")
        path = workspace / "protocol-testing" / "bgp" / "conn.ivy"
        path.write_text("#lang ivy1.7\n")
        _git(workspace, "add", "-A")
        _git(workspace, "commit", "-q", "-m", "x")
        return path

    def test_a_determination_and_its_gap_tickets_store_the_placed_file(self, bgp, model_file):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            _determine(hold, subject=self.MISROOTED, gaps=["which conn?"])
        (record,) = _records(bgp, "determinations")
        (ticket,) = _records(bgp, "tickets")
        assert record["subject"] == self.PLACED
        assert ticket["subject"] == self.PLACED

    def test_a_ticket_stores_the_placed_file(self, bgp, model_file):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            record_writer.open_ticket(
                hold, kind="question", text="open?", by="question_recorder", subject=self.MISROOTED,
            )
        (ticket,) = _records(bgp, "tickets")
        assert ticket["subject"] == self.PLACED

    def test_a_withdrawal_places_the_subject_of_the_question_it_opens(self, bgp, model_file):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            old = _determine(hold, decider="model")
        # A record written before placing existed keeps its form on disk.
        path = Path(bgp.protocol_dir) / ".panther-ivy" / "determinations" / f"{old.determination_id}.yaml"
        record = yaml.safe_load(path.read_text())
        record["subject"] = dict(self.MISROOTED)
        path.write_text(yaml.safe_dump(record))
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            record_writer.withdraw(hold, old.determination_id, withdrawer="model", author=None)
        (ticket,) = _records(bgp, "tickets")
        assert ticket["subject"] == self.PLACED
        assert _records(bgp, "determinations")[0]["subject"] == self.MISROOTED

    def test_a_correction_places_the_new_file_and_stamps_it_again(self, workspace, bgp, model_file):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            old = _determine(hold)
            gap = record_writer.correct_subject(
                hold, old.determination_id, self.MISROOTED, corrector="user", author="user",
                deadline=record_writer.Deadline(5),
            )
        assert gap is None
        (record,) = _records(bgp, "determinations")
        assert record["subject"] == self.PLACED
        assert record["source_stamp"] == {
            "commit": _git(workspace, "rev-parse", "HEAD"),
            "path": "protocol-testing/bgp/conn.ivy",
            "dirty": False,
        }
        (entry,) = record["history"]
        assert entry["displaced"] == SUBJECT
        assert entry["displaced_source_stamp"] == {"commit": None, "path": None, "dirty": None}

    def test_a_correction_to_a_file_naming_nothing_is_a_null_stamp_and_a_gap(self, bgp, model_file):
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            old = _determine(hold, subject=self.PLACED,
                             source_stamp={"commit": "c" * 40, "path": "protocol-testing/bgp/conn.ivy", "dirty": False})
            gap = record_writer.correct_subject(
                hold, old.determination_id, dict(self.MISROOTED, file="bgp/gone.ivy"),
                corrector="user", author="user",
            )
        assert gap is not None and gap.startswith("source stamp not computed for ")
        (record,) = _records(bgp, "determinations")
        assert record["subject"]["file"] == "bgp/gone.ivy"
        assert record["source_stamp"] == {"commit": None, "path": None, "dirty": None}
        (entry,) = record["history"]
        assert entry["displaced_source_stamp"]["commit"] == "c" * 40

    def test_the_displaced_stamp_is_a_field_of_a_history_entry(self):
        assert "displaced_source_stamp" in RECORD_SCHEMA["history_entry"]["optional"]

    def test_a_file_citation_is_placed_through_the_resolver(self, bgp, model_file):
        kept, _ = record_writer.check_citations(
            [
                {"kind": "file", "pointer": {"path": "bgp/conn.ivy"}},
                {"kind": "file", "pointer": {"path": "protocol-testing/bgp/conn.ivy"}},
                {"kind": "file", "pointer": {"path": "bgp/gone.ivy"}},
            ],
            attached_at=NOW, attached_by=SESSION,
        )
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            notes = record_writer.place_file_citations(hold, kept, record_writer.Deadline(5))
        assert [c["pointer"]["path"] for c in kept] == [
            "protocol-testing/bgp/conn.ivy", "protocol-testing/bgp/conn.ivy", "bgp/gone.ivy",
        ]
        assert notes == ["citation 1 path placed from 'bgp/conn.ivy' as 'protocol-testing/bgp/conn.ivy'"]

    def test_a_commit_pinned_citation_is_placed_at_its_commit(self, workspace, bgp, model_file):
        head = _git(workspace, "rev-parse", "HEAD")
        model_file.unlink()  # gone from disk, still in the commit
        kept, _ = record_writer.check_citations(
            [{"kind": "file", "pointer": {"path": "bgp/conn.ivy", "commit": head}}],
            attached_at=NOW, attached_by=SESSION,
        )
        with record_writer.record_hold(bgp, session_id=SESSION) as hold:
            record_writer.place_file_citations(hold, kept, record_writer.Deadline(5))
        assert kept[0]["pointer"] == {"path": "protocol-testing/bgp/conn.ivy", "commit": head}


class TestTheQuestionRowReader:
    ROW = {
        "id": "49782129053e",
        "questions": [
            {"question": "Old?", "header": "Old", "multiSelect": False,
             "options": [{"label": "A (Recommended)", "description": "a"},
                         {"label": "B", "description": "b"}]},
        ],
        "answers": {"Old?": "B"},
    }

    def test_a_question_history_row_by_home(self, bgp):
        history = Path(bgp.protocol_dir) / ".panther-ivy" / "askuserquestion-log.jsonl.1"
        history.parent.mkdir(parents=True, exist_ok=True)
        history.write_text('{"id": "other"}\n' + json.dumps(self.ROW) + "\n")
        assert record_writer.find_question_row({"row_id": "49782129053e", "home": "bgp"}) == self.ROW

    def test_another_sessions_question_record_row_by_log(self, workspace: Path, monkeypatch):
        monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(workspace / "obs"))
        folder = workspace / "obs" / "sessions" / "peer-session"
        folder.mkdir(parents=True)
        (folder / "questions.jsonl").write_text(json.dumps(self.ROW) + "\n")
        row = record_writer.find_question_row({"row_id": "49782129053e", "log": "peer-session"})
        assert row == self.ROW

    @pytest.mark.parametrize(
        ("pointer", "reason"),
        [
            ({"row_id": "nope", "home": "bgp"}, "no row nope in the Question history of bgp"),
            ({"row_id": "x", "home": "quic"}, "the home 'quic' is not a protocol"),
            ({"row_id": "x", "log": "../etc"}, "'../etc' is not a session id"),
        ],
    )
    def test_a_row_not_found_is_a_reason(self, bgp, pointer, reason):
        found = record_writer.find_question_row(pointer)
        assert isinstance(found, str) and reason in found, found

    def test_a_faithful_reproduction_matches(self):
        question = {"question": "Again: Old? (you said: n)", "options": [
            {"label": "A (Recommended)", "description": "a"},
            {"label": "B", "description": "b"},
            {"label": "Leave open", "description": "decide nothing"},
        ]}
        assert record_writer.reproduces(self.ROW, question, leave_open="Leave open") is True

    def test_an_old_question_that_offered_leave_open_matches_its_reask(self):
        """The reserved option is set aside on both sides, not only the re-ask's."""
        offered = {"label": "Leave open", "description": "decide later"}
        row = dict(self.ROW, questions=[dict(self.ROW["questions"][0], options=self.ROW["questions"][0]["options"] + [offered])])
        question = {"question": "Again?", "options": row["questions"][0]["options"]}
        assert record_writer.reproduces(row, question, leave_open="Leave open") is True

    @pytest.mark.parametrize(
        "options",
        [
            [{"label": "A", "description": "a"}, {"label": "B", "description": "b"}],
            [{"label": "A (Recommended)", "description": "changed"}, {"label": "B", "description": "b"}],
            [{"label": "B", "description": "b"}],
        ],
        ids=["mark-moved", "argument-changed", "alternative-dropped"],
    )
    def test_an_altered_reproduction_does_not_match(self, options):
        assert record_writer.reproduces(self.ROW, {"question": "Old?", "options": options}) is False
