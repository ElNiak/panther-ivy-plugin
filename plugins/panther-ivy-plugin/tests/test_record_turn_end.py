"""Tests for record/turn-end.py Stop hook.

Three scenarios per the plan's Decisions locked table:
  1. Activity flag absent → one-line confirmation noop, no journal write.
  2. Activity flag present, WorkflowContext None → activity noop, no journal write.
  3. Activity flag present, WorkflowContext populated → turn_end appended to journal.

In scenarios 2 and 3 the hook also rewrites the Session summary and reports it
as the last clause of its line.

The hook and its row were `session-end.py` / `session_end` until 2026-09-21
(journal map ticket 13): Stop fires on every turn end, so the row never meant
"the session ended". Scenario 3 is the ticket's direct check.
"""

from __future__ import annotations

import importlib
import json
import os
from pathlib import Path

import pytest
import yaml

from tests._hook_run import plugin_python, run_hook_script

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "hooks" / "scripts" / "record/turn-end.py"
HOOK_SCRIPTS_DIR = PLUGIN_ROOT / "hooks" / "scripts"

#: ``_run_hook``'s default for the payload's session and the flag's stamp:
#: the same id as the environment's.
_SAME = object()

#: The two names of the knowledge-capture switch, as the hook process sees them.
_CAPTURE_OPTION_ENV = "CLAUDE_PLUGIN_OPTION_ENABLE_KNOWLEDGE_CAPTURE"
_CAPTURE_VARIABLE = "IVY_DISPATCH_G6"


def _run_hook(
    tmp_path: Path,
    *,
    session_active: bool = False,
    workflow: str | None = None,
    phase: str | None = None,
    session_id: str = "test-session-42",
    stop_hook_active: bool = False,
    seed_journal: list[dict] | None = None,
    payload_session: object = _SAME,
    flag_stamp: object = _SAME,
    extra_env: dict[str, str] | None = None,
) -> dict:
    """Run record/turn-end.py with controlled session-activity and workflow state.

    ``seed_journal`` rows are written to bgp's journal before the run, and only
    when the journal does not exist yet -- a second call in one test appends to
    what the first run left.

    ``session_id`` names the environment's session and the activity flag's
    directory. The payload's ``session_id`` and the active-workflow stamp
    follow it unless ``payload_session`` / ``flag_stamp`` say otherwise; a
    ``payload_session`` of None omits the key (hook-review ticket 46).

    ``extra_env`` is laid over the environment last. The two names of the
    knowledge-capture switch are removed from the inherited environment first,
    so a run reads only the values its test sets: the shell that launches the
    suite may carry either name.
    """
    env = {
        "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT),
        "IVY_SESSION_ID": session_id,
        "TMPDIR": str(tmp_path),
    }

    flag_dir = tmp_path / "observability" / "sessions" / session_id

    if session_active:
        flag_dir.mkdir(parents=True, exist_ok=True)
        (flag_dir / "session-activity").touch()

    if workflow:
        proto_dir = tmp_path / "protocol-testing" / "bgp"
        panther_dir = proto_dir / ".panther-ivy"
        panther_dir.mkdir(parents=True, exist_ok=True)
        # The flag is this session's own: since journal map ticket 16 a writer
        # files by the flag its session owns, so an unstamped flag is nobody's.
        stamp = session_id if flag_stamp is _SAME else flag_stamp
        state: dict = {"workflow": workflow, "session_id": stamp}
        if phase:
            state["phase"] = phase
        (panther_dir / "active-workflow").write_text(yaml.safe_dump(state))
        env["IVY_WORKSPACE_ROOT"] = str(tmp_path)
        journal = panther_dir / "workflow-journal.yaml"
        if seed_journal is not None and not journal.exists():
            journal.write_text(yaml.safe_dump(seed_journal))

    env.update(extra_env or {})
    named = session_id if payload_session is _SAME else payload_session
    payload: dict = {} if named is None else {"session_id": named}
    if stop_hook_active:
        payload["stop_hook_active"] = True
    return run_hook_script(
        SCRIPT,
        payload,
        env=env,
        unset=[_CAPTURE_OPTION_ENV, _CAPTURE_VARIABLE],
        cwd=tmp_path,
        timeout=10,
    )


def _summary_file(tmp_path: Path, session_id: str = "test-session-42") -> Path:
    """Where the store files a session's summary, under the test's record root."""
    return tmp_path / "observability" / "sessions" / session_id / "session-summary.md"


def _seed_tool_call(tmp_path: Path, session_id: str = "test-session-42") -> None:
    """One recorded tool call, so a session with no workflow has something to report.

    The general section of the summary renders a tool count from the session's
    ``hook-events.jsonl``. With no row there and no workflow the summary is
    empty, so the hook writes no file and its line is a no-op.
    """
    record = _summary_file(tmp_path, session_id).with_name("hook-events.jsonl")
    record.parent.mkdir(parents=True, exist_ok=True)
    row = {"event_type": "PostToolUse", "payload": {"tool_name": "Read"}}
    with record.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row) + "\n")


def _before_the_summary_clause(msg: str) -> str:
    """The line without its last clause, the one that reports the Session summary."""
    for opening in ("; recorded session summary (", "; session summary"):
        head, found, _clause = msg.rpartition(opening)
        if found:
            return head
    raise AssertionError(f"the line carries no session summary clause: {msg!r}")


class TestFlagAbsent:
    def test_emits_noop_when_session_inactive(self, tmp_path):
        out = _run_hook(tmp_path, session_active=False)
        msg = out.get("systemMessage", "")
        assert msg.startswith("[ivy-noop]"), f"Expected [ivy-noop] prefix, got: {msg!r}"
        assert "no ivy activity" in msg

    def test_no_journal_written_when_session_inactive(self, tmp_path):
        _run_hook(tmp_path, session_active=False, workflow="refine", phase="compile")
        proto_dir = tmp_path / "protocol-testing" / "bgp"
        journal = proto_dir / ".panther-ivy" / "workflow-journal.yaml"
        if journal.exists():
            data = yaml.safe_load(journal.read_text())
            events = data if isinstance(data, list) else data.get("events", [])
            turn_end_events = [e for e in events if e.get("type") == "turn_end"]
            assert not turn_end_events, "turn_end should not be written when flag is absent"


class TestAPayloadNamingNoSession:
    """Hook-review ticket 46, item 3: a sessionless Stop has no turn of its own.

    The activity check answered from the session the environment names, and
    the workflow lookup took ``data.get("session_id") or None`` -- which keeps
    a literal ``"unknown"`` as an id. So a Stop whose payload said
    ``"unknown"``, with a peer active in the environment and a flag stamped
    ``unknown``, closed out that flag's workflow as this session's turn. The
    hook now stops at the payload and says why, before either lookup.
    """

    @pytest.mark.parametrize(
        "payload_session", [None, "unknown"], ids=["absent", "literal-unknown"]
    )
    def test_nothing_is_appended_and_the_line_says_why(self, tmp_path, payload_session):
        out = _run_hook(
            tmp_path,
            session_active=True,
            workflow="refine",
            phase="compile",
            session_id="peer",
            payload_session=payload_session,
            flag_stamp="unknown",
        )
        journal = (
            tmp_path
            / "protocol-testing"
            / "bgp"
            / ".panther-ivy"
            / "workflow-journal.yaml"
        )
        msg = out.get("systemMessage", "")
        assert not journal.exists(), f"no turn_end may be filed; line was {msg!r}"
        # Not `startswith`: a sessionless run's outcome-record warning is
        # drained ahead of the hook's own text (hook-review ticket 44). That
        # warning names the same reason, so the noop's own text is pinned.
        assert "[ivy-noop] the hook input names no session" in msg, msg


class TestFlagPresentNoWorkflow:
    def test_emits_noop_when_no_workflow_context(self, tmp_path):
        out = _run_hook(tmp_path, session_active=True, workflow=None)
        msg = out.get("systemMessage", "")
        assert msg.startswith("[ivy-noop]"), f"Expected [ivy-noop] prefix, got: {msg!r}"
        assert "activity recorded" in msg or "no orchestrator workflow" in msg

    def test_no_journal_written_when_no_workflow(self, tmp_path):
        _run_hook(tmp_path, session_active=True, workflow=None)
        proto_dir = tmp_path / "protocol-testing" / "bgp"
        journal = proto_dir / ".panther-ivy" / "workflow-journal.yaml"
        assert not journal.exists(), "No journal should be written when no workflow context"


class TestFlagPresentWithWorkflow:
    def test_emits_journal_message_when_active(self, tmp_path):
        out = _run_hook(
            tmp_path, session_active=True, workflow="refine", phase="compile"
        )
        msg = out.get("systemMessage", "")
        assert "[ivy-session]" in msg, f"Expected [ivy-session] prefix, got: {msg!r}"
        assert "turn_end appended" in msg
        assert "session_end" not in msg, "the retired name must not be reported"
        assert "journal" in msg

    def test_journal_contains_turn_end_event(self, tmp_path):
        """Ticket 13's direct check: a Stop with an active workflow appends `turn_end`."""
        _run_hook(
            tmp_path, session_active=True, workflow="refine", phase="compile"
        )
        proto_dir = tmp_path / "protocol-testing" / "bgp"
        journal = proto_dir / ".panther-ivy" / "workflow-journal.yaml"
        assert journal.exists(), "Journal should be written when flag is present and workflow is active"
        data = yaml.safe_load(journal.read_text())
        events = data if isinstance(data, list) else data.get("events", [])
        turn_end_events = [e for e in events if e.get("type") == "turn_end"]
        assert turn_end_events, "turn_end event should be in journal"
        assert not [e for e in events if e.get("type") == "session_end"], (
            "the retired name must not be written"
        )
        payload = turn_end_events[0].get("payload", {})
        assert payload.get("clean") is True
        # The minimal flag this helper writes carries no `last_activity`, which
        # `is_workflow_stale` reads as stale -- so the value is the OTHER enum
        # member here. Either way it must be one of the two the hook can compute.
        assert payload.get("reason") in {"clean_stop", "stale_workflow"}


class TestCleanIsDerived:
    """`clean` reports this turn's hook runs; it was the literal `True`.

    The outcome record (ticket 37) and its reader (ticket 38) are what made
    the derivation possible — before them no turn-level error state was
    reachable from a Stop hook, which is exactly what the replaced comment
    said. The window and the two dirty conditions are ticket 11's ruling 7;
    `lib/hook_utils/unfinished.py::turn_clean` owns them and its own cases
    cover the edges. This file's job is that the hook calls it, writes what
    it returns, and says why on the line.
    """

    @staticmethod
    def _seed_crash(tmp_path: Path, session_id: str = "test-session-42") -> Path:
        """One crashed `mcp/health.py` run in this session's outcome record.

        The record lives under `IVY_OBSERVABILITY_DIR`, which conftest's
        autouse fixture points at `tmp_path`; `_run_hook` copies the
        environment, so the file seeded here is the file the hook reads.
        """
        from datetime import datetime, timedelta, timezone

        def _iso(moment: datetime) -> str:
            return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")

        now = datetime.now(timezone.utc)
        record = (
            tmp_path / "observability" / "sessions" / session_id / "hook-outcomes.jsonl"
        )
        record.parent.mkdir(parents=True, exist_ok=True)
        common = {
            "session_id": session_id,
            "inv": "cra5h001",
            "event": "PreToolUse",
            "hook": "mcp/health.py",
            "argv": "",
        }
        rows = [
            {**common, "ts": _iso(now - timedelta(seconds=5)), "phase": "start"},
            {
                **common,
                "ts": _iso(now - timedelta(seconds=4)),
                "phase": "end",
                "outcome": "crash",
                "exc": "RuntimeError",
                "ms": 900,
            },
        ]
        with record.open("a", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row) + "\n")
        return record

    def test_a_crashed_hook_this_turn_writes_clean_false(self, tmp_path):
        self._seed_crash(tmp_path)

        out = _run_hook(
            tmp_path, session_active=True, workflow="refine", phase="compile"
        )

        journal = tmp_path / "protocol-testing" / "bgp" / ".panther-ivy" / "workflow-journal.yaml"
        events = yaml.safe_load(journal.read_text())
        turn_end = [e for e in events if e.get("type") == "turn_end"]
        assert turn_end, "the row must still be written — clean is a field, not a gate"
        assert turn_end[0]["payload"]["clean"] is False

        # The payload schema is unchanged: `clean` stays a bool and the
        # reasons ride the line, because a new field would need both repos'
        # registries.
        assert "reasons" not in turn_end[0]["payload"]

        msg = out["systemMessage"]
        assert "recorded clean=false" in msg, msg
        assert "(crash: mcp/health.py)" in msg, msg
        assert "turn_end appended" in msg

    def test_a_turn_with_no_bad_runs_still_reports_clean_true_with_no_reasons(
        self, tmp_path
    ):
        out = _run_hook(
            tmp_path, session_active=True, workflow="refine", phase="compile"
        )

        msg = out["systemMessage"]
        assert "recorded clean=true" in msg
        assert "(" not in msg.split(";")[0], (
            f"a clean turn names no reasons: {msg!r}"
        )


class TestStopHookActiveGuard:
    """Neither this hook nor render/summary/main.py reads ``stop_hook_active``
    today, so a chained Stop invocation (the harness re-invoking Stop hooks
    when a prior one asked to continue) would re-append turn_end. Uses
    an active session + active workflow so, without the guard, the
    unguarded path would actually write a journal entry -- proving the
    guard is what suppressed it, not the absence of activity.
    """

    def test_stop_hook_active_emits_noop_and_skips_journal_write(self, tmp_path):
        out = _run_hook(
            tmp_path,
            session_active=True,
            workflow="refine",
            phase="compile",
            stop_hook_active=True,
        )
        assert out.get("systemMessage") == "[ivy-noop] already continuing"
        proto_dir = tmp_path / "protocol-testing" / "bgp"
        journal = proto_dir / ".panther-ivy" / "workflow-journal.yaml"
        assert not journal.exists(), (
            "stop_hook_active must short-circuit before any journal write"
        )


class TestG6Record:
    """The turn end records G6 when there is something to capture.

    Hook-review ticket 33, landing ticket 15's ruling 1 with the three rulings
    taken at landing. The orchestrator's instructed `gate_dispatched{g6}`
    append never executed in 306 turn ends; this hook already holds the
    journal, so it writes the record itself:

    * the batch is `apply_dedup(extract_candidates(journal, since, T))`, where
      T is this turn's `turn_end` ts and `since` is the ts of the newest g6
      `gate_verdict` that supersedes none, or "" (ruling 3);
    * a non-empty batch writes `gate_dispatched{g6, candidate_count, since_ts,
      turn_end_ts}` at EVERY turn end -- refreshed, never deduplicated
      (ruling 2, which overrides the cross-map note);
    * an empty batch writes nothing and the `[ivy-session]` line says so, so
      the journal's silence is no longer ambiguous.
    """

    SID = "test-session-42"

    @staticmethod
    def _ago(seconds: int) -> str:
        """An envelope ts in the shape `build_entry` mints, `seconds` in the past."""
        from datetime import datetime, timedelta, timezone

        return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()

    @classmethod
    def _learning(cls, seconds_ago: int, summary: str = "chose the tcp framing") -> dict:
        return {
            "ts": cls._ago(seconds_ago),
            "type": "progress",
            "workflow": "refine",
            "phase": "compile",
            "payload": {"kind": "candidate_learning", "summary": summary, "context": "probe"},
            "event_id": f"lrn{seconds_ago:09d}",
            "session_id": cls.SID,
        }

    @classmethod
    def _g6_verdict(cls, seconds_ago: int, verdict: str = "sound") -> dict:
        return {
            "ts": cls._ago(seconds_ago),
            "type": "gate_verdict",
            "workflow": None,
            "phase": None,
            "payload": {"gate": "g6", "verdict": verdict, "vote": "2-of-3"},
            "event_id": f"g6v{seconds_ago:09d}",
            "session_id": cls.SID,
        }

    @staticmethod
    def _events(tmp_path: Path) -> list[dict]:
        journal = tmp_path / "protocol-testing" / "bgp" / ".panther-ivy" / "workflow-journal.yaml"
        return yaml.safe_load(journal.read_text()) or []

    @staticmethod
    def _g6_records(events: list[dict]) -> list[dict]:
        return [
            e
            for e in events
            if e.get("type") == "gate_dispatched" and (e.get("payload") or {}).get("gate") == "g6"
        ]

    def _turn(self, tmp_path: Path, seed: list[dict] | None = None) -> dict:
        return _run_hook(
            tmp_path,
            session_active=True,
            workflow="refine",
            phase="compile",
            seed_journal=seed,
        )

    def test_a_fresh_candidate_writes_one_g6_record_with_its_bounds(self, tmp_path):
        out = self._turn(tmp_path, seed=[self._learning(60)])

        events = self._events(tmp_path)
        (turn_end,) = [e for e in events if e.get("type") == "turn_end"]
        (record,) = self._g6_records(events)
        assert record["payload"] == {
            "gate": "g6",
            "trigger": "record/turn-end.py",
            "artifact": None,
            "candidate_count": 1,
            "since_ts": "",
            "turn_end_ts": turn_end["ts"],
        }
        assert record["session_id"] == self.SID
        msg = out["systemMessage"]
        assert "turn_end appended" in msg
        assert "G6:" in msg and "gate_dispatched g6" in msg, msg
        assert msg.count("appended to journal at") == 2, msg

    def test_the_record_is_refreshed_at_every_turn_end(self, tmp_path):
        """Ruling 2: a second turn end writes a second record; none is deduped."""
        self._turn(tmp_path, seed=[self._learning(60)])
        self._turn(tmp_path)

        events = self._events(tmp_path)
        turn_ends = [e["ts"] for e in events if e.get("type") == "turn_end"]
        records = self._g6_records(events)
        assert len(turn_ends) == 2
        assert [r["payload"]["turn_end_ts"] for r in records] == turn_ends
        assert [r["payload"]["candidate_count"] for r in records] == [1, 1]

    def test_an_empty_batch_writes_nothing_and_the_line_says_so(self, tmp_path):
        out = self._turn(tmp_path)

        assert self._g6_records(self._events(tmp_path)) == []
        msg = out["systemMessage"]
        assert _before_the_summary_clause(msg).endswith("G6: no fresh candidates"), msg
        # The clean clause is untouched: the first `;`-segment names no reasons.
        assert "(" not in msg.split(";")[0], msg

    def test_the_window_starts_at_the_newest_g6_verdict(self, tmp_path):
        """A candidate older than the verdict was already offered to G6."""
        out = self._turn(
            tmp_path, seed=[self._learning(120), self._g6_verdict(60)]
        )

        assert self._g6_records(self._events(tmp_path)) == []
        msg = out["systemMessage"]
        assert _before_the_summary_clause(msg).endswith("G6: no fresh candidates"), msg

    def test_a_candidate_after_the_verdict_is_counted_from_it(self, tmp_path):
        verdict = self._g6_verdict(120)
        self._turn(tmp_path, seed=[self._learning(180), verdict, self._learning(60, "b")])

        (record,) = self._g6_records(self._events(tmp_path))
        assert record["payload"]["since_ts"] == verdict["ts"]
        assert record["payload"]["candidate_count"] == 1

    def test_a_vote_closed_again_does_not_move_the_window(self, tmp_path):
        """Its row answers the same request as the first, so the learnings recorded
        between the two were never put to a vote."""
        first = self._g6_verdict(120)
        again = self._g6_verdict(60)
        again["payload"]["supersedes"] = first["event_id"]
        between = self._learning(90, "recorded between the two")
        self._turn(tmp_path, seed=[self._learning(180), first, between, again])

        (record,) = self._g6_records(self._events(tmp_path))
        assert record["payload"]["since_ts"] == first["ts"]
        assert record["payload"]["candidate_count"] == 1

    def test_of_two_votes_the_newest_opens_the_window(self, tmp_path):
        """Also when a late reply closed that one again."""
        newest = self._g6_verdict(120)
        again = self._g6_verdict(60)
        again["payload"]["supersedes"] = newest["event_id"]
        seed = [self._g6_verdict(180), self._learning(150), newest]
        self._turn(tmp_path, seed=[*seed, self._learning(90, "b"), again])

        (record,) = self._g6_records(self._events(tmp_path))
        assert record["payload"]["since_ts"] == newest["ts"]
        assert record["payload"]["candidate_count"] == 1

    def test_what_is_recorded_during_the_vote_is_in_the_next_batch(self, tmp_path):
        """The verdict names the record it answers, and that record says where its batch ended."""
        ended = self._ago(150)
        record = {
            **self._learning(149),
            "type": "gate_dispatched",
            "payload": {"gate": "g6", "trigger": "t", "artifact": None, "turn_end_ts": ended},
            "event_id": "g6r000000149",
        }
        verdict = self._g6_verdict(60)
        verdict["payload"]["dispatch_event_id"] = record["event_id"]
        seed = [self._learning(180), record, self._learning(90, "recorded during the vote"), verdict]
        out = self._turn(tmp_path, seed=seed)

        written = self._g6_records(self._events(tmp_path))[-1]
        assert written["payload"]["since_ts"] == ended
        assert written["payload"]["candidate_count"] == 1
        assert f"1 fresh candidate(s) since {ended}" in out["systemMessage"]

    def test_g6s_own_unsound_verdict_is_not_a_candidate(self, tmp_path):
        """The verdict sits AT the window's inclusive lower bound.

        `extract_candidates` counts every unsound `gate_verdict` as a candidate
        and its window is inclusive at both ends, so without the exclusion in
        `knowledge_capture` G6's own "nothing worth capturing" verdict would be
        the next batch's one fresh candidate -- and every later turn end would
        re-arm G6 on it, forever.
        """
        out = self._turn(tmp_path, seed=[self._g6_verdict(60, verdict="unsound")])

        assert self._g6_records(self._events(tmp_path)) == []
        msg = out["systemMessage"]
        assert _before_the_summary_clause(msg).endswith("G6: no fresh candidates"), msg

    def test_a_classification_row_arms_nothing(self, tmp_path):
        """A turn whose only fresh row records how a prose turn was routed owes no G6."""
        row = self._learning(60, summary="prose → /ivy refine bgp")
        row["payload"].update(
            {"kind": "classification", "twin": "/ivy refine bgp", "route": "refine"}
        )
        out = self._turn(tmp_path, seed=[row])

        assert self._g6_records(self._events(tmp_path)) == []
        msg = out["systemMessage"]
        assert _before_the_summary_clause(msg).endswith("G6: no fresh candidates"), msg


_OFF_BY_OPTION = "G6: off by the plugin option enable_knowledge_capture; nothing recorded"
_OFF_BY_VARIABLE = "G6: off by IVY_DISPATCH_G6; nothing recorded"
_OFF_BY_BOTH = (
    "G6: off by the plugin option enable_knowledge_capture and IVY_DISPATCH_G6; nothing recorded"
)


class TestKnowledgeCaptureSwitch:
    """The user can turn knowledge capture off, and the turn end then records nothing for G6.

    The switch has two names: the plugin option ``enable_knowledge_capture``,
    which reaches the hook as ``CLAUDE_PLUGIN_OPTION_ENABLE_KNOWLEDGE_CAPTURE``
    only when the user stored a value, and the environment variable
    ``IVY_DISPATCH_G6``. The gate is on by default and an off from either name
    wins. The hook is the switch's only reader. It reads the switch where the
    record would be written, so a gate that is off leaves nothing owed. The
    ``G6:`` clause names the name that turned the gate off, because that is
    the one the user has to change to turn it back on.
    """

    @staticmethod
    def _turn(tmp_path: Path, env: dict[str, str] | None = None, seed: list[dict] | None = None) -> dict:
        return _run_hook(
            tmp_path,
            session_active=True,
            workflow="refine",
            phase="compile",
            seed_journal=seed,
            extra_env=env,
        )

    @staticmethod
    def _records(tmp_path: Path) -> list[dict]:
        return TestG6Record._g6_records(TestG6Record._events(tmp_path))

    @staticmethod
    def _turn_ends(tmp_path: Path) -> list[dict]:
        return [e for e in TestG6Record._events(tmp_path) if e.get("type") == "turn_end"]

    def test_the_option_off_records_nothing_and_the_line_names_the_option(self, tmp_path):
        out = self._turn(
            tmp_path, env={_CAPTURE_OPTION_ENV: "false"}, seed=[TestG6Record._learning(60)]
        )

        assert self._records(tmp_path) == []
        # The turn itself is still recorded: the switch governs the gate, not the row.
        assert len(self._turn_ends(tmp_path)) == 1
        msg = out["systemMessage"]
        assert "turn_end appended to journal at" in msg, msg
        assert _before_the_summary_clause(msg).endswith(_OFF_BY_OPTION), msg

    @pytest.mark.parametrize("spelling", ["0", "false", "no", "off", " OFF "])
    def test_the_variable_off_records_nothing_at_every_off_spelling(self, tmp_path, spelling):
        out = self._turn(
            tmp_path, env={_CAPTURE_VARIABLE: spelling}, seed=[TestG6Record._learning(60)]
        )

        assert self._records(tmp_path) == []
        msg = out["systemMessage"]
        assert _before_the_summary_clause(msg).endswith(_OFF_BY_VARIABLE), msg

    @pytest.mark.parametrize(
        ("env", "clause"),
        [
            ({_CAPTURE_OPTION_ENV: "false", _CAPTURE_VARIABLE: "1"}, _OFF_BY_OPTION),
            ({_CAPTURE_OPTION_ENV: "true", _CAPTURE_VARIABLE: "0"}, _OFF_BY_VARIABLE),
        ],
    )
    def test_an_off_from_one_name_wins_over_an_on_from_the_other(self, tmp_path, env, clause):
        """The clause names only the name that said off, never the one that said on."""
        out = self._turn(tmp_path, env=env, seed=[TestG6Record._learning(60)])

        assert self._records(tmp_path) == []
        msg = out["systemMessage"]
        assert _before_the_summary_clause(msg).endswith(clause), msg

    def test_both_names_off_are_both_named_the_option_first(self, tmp_path):
        out = self._turn(
            tmp_path,
            env={_CAPTURE_OPTION_ENV: "false", _CAPTURE_VARIABLE: "off"},
            seed=[TestG6Record._learning(60)],
        )

        assert self._records(tmp_path) == []
        msg = out["systemMessage"]
        assert _before_the_summary_clause(msg).endswith(_OFF_BY_BOTH), msg

    @pytest.mark.parametrize(
        "env",
        [
            {},
            {_CAPTURE_OPTION_ENV: "true", _CAPTURE_VARIABLE: "1"},
        ],
    )
    def test_the_gate_is_on_unless_a_name_says_off(self, tmp_path, env):
        out = self._turn(tmp_path, env=env, seed=[TestG6Record._learning(60)])

        (record,) = self._records(tmp_path)
        assert record["payload"]["candidate_count"] == 1
        assert "G6: gate_dispatched g6" in out["systemMessage"], out["systemMessage"]

    @pytest.mark.parametrize(
        "env",
        [
            {_CAPTURE_OPTION_ENV: "maybe"},
            {_CAPTURE_VARIABLE: "2"},
            {_CAPTURE_OPTION_ENV: "", _CAPTURE_VARIABLE: ""},
        ],
    )
    def test_a_value_outside_the_spelling_set_is_no_opinion(self, tmp_path, env):
        """Empty or unrecognised text leaves the default, on, to decide."""
        out = self._turn(tmp_path, env=env, seed=[TestG6Record._learning(60)])

        assert len(self._records(tmp_path)) == 1
        assert "off by" not in out["systemMessage"], out["systemMessage"]

    def test_off_is_said_even_when_there_is_nothing_to_capture(self, tmp_path):
        """An off gate reads no journal, so it cannot say whether candidates exist."""
        out = self._turn(tmp_path, env={_CAPTURE_OPTION_ENV: "false"})

        assert self._records(tmp_path) == []
        msg = out["systemMessage"]
        assert _before_the_summary_clause(msg).endswith(_OFF_BY_OPTION), msg
        assert "no fresh candidates" not in msg, msg

    def test_a_candidate_seen_while_off_is_offered_once_the_gate_is_back_on(self, tmp_path):
        """Off consumes nothing: no marker row is written for what was skipped."""
        self._turn(tmp_path, env={_CAPTURE_OPTION_ENV: "false"}, seed=[TestG6Record._learning(60)])
        assert self._records(tmp_path) == []

        out = self._turn(tmp_path)

        (record,) = self._records(tmp_path)
        assert record["payload"]["candidate_count"] == 1
        assert record["payload"]["since_ts"] == ""
        assert "G6: gate_dispatched g6 (1 fresh candidate(s)" in out["systemMessage"]

    def test_a_record_already_written_is_left_alone_by_an_off_turn(self, tmp_path):
        """Off stops new records only: the one this session already owes stays owed."""
        self._turn(tmp_path, seed=[TestG6Record._learning(60)])
        (before,) = self._records(tmp_path)

        out = self._turn(tmp_path, env={_CAPTURE_VARIABLE: "0"})

        assert self._records(tmp_path) == [before]
        assert len(self._turn_ends(tmp_path)) == 2
        msg = out["systemMessage"]
        assert _before_the_summary_clause(msg).endswith(_OFF_BY_VARIABLE), msg


class TestTheSessionSummaryAtATurnEnd:
    """A turn end of a session that touched Ivy rewrites the Session summary.

    Every SessionEnd hook shares one short budget, and a cancelled exit cuts
    the summary hook mid-run, so the file is kept current here and SessionEnd
    writes it a last time. The write is reported as the last clause of the
    line this hook already prints, in the SessionEnd line's own words, and
    never as a second line. The journal row comes first: a summary that cannot
    be built costs its own clause and nothing else.
    """

    SID = "test-session-42"
    _NO_WORKFLOW = "activity recorded; no orchestrator workflow — skipping journal append"
    _NOTHING = "session summary: nothing to report, not written"

    @staticmethod
    def _turn(tmp_path: Path, **kwargs) -> dict:
        return _run_hook(
            tmp_path, session_active=True, workflow="refine", phase="compile", **kwargs
        )

    @staticmethod
    def _turn_ends(tmp_path: Path) -> list[dict]:
        return [e for e in TestG6Record._events(tmp_path) if e.get("type") == "turn_end"]

    def test_with_a_workflow_the_file_is_written_and_the_last_clause_names_it(self, tmp_path):
        out = self._turn(tmp_path)

        target = _summary_file(tmp_path)
        msg = out["systemMessage"]
        assert msg.endswith(
            f"; recorded session summary (1 workflow section(s)) to {target}"
        ), msg
        assert (
            msg.index("turn_end appended")
            < msg.index("G6:")
            < msg.index("recorded session summary")
        ), msg
        text = target.read_text()
        assert "## Refine (bgp)" in text
        assert "outcome: still active" in text
        assert "at session end" not in text

    def test_with_no_workflow_a_written_file_makes_it_a_session_line(self, tmp_path):
        _seed_tool_call(tmp_path)

        out = _run_hook(tmp_path, session_active=True, workflow=None)

        target = _summary_file(tmp_path)
        assert out["systemMessage"] == (
            f"[ivy-session] {self._NO_WORKFLOW}; "
            f"recorded session summary (0 workflow section(s)) to {target}"
        )
        assert "Tool calls: 1" in target.read_text()

    def test_a_recorded_dispatch_is_in_the_file_a_turn_end_writes(self, tmp_path):
        record = _summary_file(tmp_path).with_name("hook-events.jsonl")
        record.parent.mkdir(parents=True, exist_ok=True)
        dispatch = {
            "event_type": "PreToolUse",
            "payload": {
                "tool_name": "Agent",
                "tool_summary": {
                    "keys": ["description", "prompt", "subagent_type"],
                    "subagent_type": "Explore",
                },
            },
        }
        record.write_text(json.dumps(dispatch) + "\n")

        out = _run_hook(tmp_path, session_active=True, workflow=None)

        target = _summary_file(tmp_path)
        assert out["systemMessage"].endswith(
            f"recorded session summary (0 workflow section(s)) to {target}"
        )
        assert "- Agents dispatched: 1 (Explore=1)" in target.read_text()

    def test_with_nothing_to_report_the_line_stays_a_no_op_and_no_file_is_written(
        self, tmp_path
    ):
        out = _run_hook(tmp_path, session_active=True, workflow=None)

        assert out["systemMessage"] == f"[ivy-noop] {self._NO_WORKFLOW}; {self._NOTHING}"
        assert list(tmp_path.rglob("session-summary.md")) == []

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"session_active": False},
            {"session_active": True, "payload_session": None},
            {"session_active": True, "stop_hook_active": True},
        ],
        ids=["no-activity", "no-session-in-the-payload", "a-continuation-re-run"],
    )
    def test_an_early_exit_writes_no_file_and_reports_no_summary(self, tmp_path, kwargs):
        _seed_tool_call(tmp_path)

        out = _run_hook(tmp_path, workflow="refine", phase="compile", **kwargs)

        msg = out["systemMessage"]
        assert "[ivy-noop]" in msg, msg
        assert "session summary" not in msg, msg
        assert list(tmp_path.rglob("session-summary.md")) == []

    def test_a_second_turn_end_leaves_one_file_holding_the_newer_render(self, tmp_path):
        self._turn(tmp_path)
        target = _summary_file(tmp_path)
        first = target.read_text()
        journal = tmp_path / "protocol-testing" / "bgp" / ".panther-ivy" / "workflow-journal.yaml"
        rows = yaml.safe_load(journal.read_text())
        rows.append(
            {
                "ts": TestG6Record._ago(0),
                "type": "verify_result",
                "workflow": "refine",
                "phase": "compile",
                "payload": {"status": "PASS", "isolate": "this"},
                "event_id": "ver000000001",
                "session_id": self.SID,
            }
        )
        journal.write_text(yaml.safe_dump(rows))

        self._turn(tmp_path)

        second = target.read_text()
        assert "Verification" not in first
        assert "- Verification: 1 PASS" in second
        assert list(tmp_path.rglob("session-summary.md")) == [target]

    def test_a_git_that_does_not_answer_costs_only_the_summary_clause(self, tmp_path):
        self._turn(tmp_path)
        target = _summary_file(tmp_path)
        first = target.read_text()
        stuck = tmp_path / "bin"
        stuck.mkdir()
        git = stuck / "git"
        git.write_text("#!/bin/sh\nexec sleep 8\n")
        git.chmod(0o755)

        out = self._turn(
            tmp_path, extra_env={"PATH": f"{stuck}{os.pathsep}{os.environ['PATH']}"}
        )

        msg = out["systemMessage"]
        assert "turn_end appended to journal at" in msg, msg
        assert msg.endswith(
            f"; session summary NOT written to {target} "
            "(git did not list the modified files within 2.5 s)"
        ), msg
        assert target.read_text() == first
        assert len(self._turn_ends(tmp_path)) == 2

    def test_a_session_end_right_after_a_turn_end_leaves_the_same_bytes(self, tmp_path):
        import subprocess

        self._turn(tmp_path)
        target = _summary_file(tmp_path)
        at_turn_end = target.read_bytes()

        env = os.environ.copy()
        env.update(
            {
                "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT),
                "IVY_SESSION_ID": self.SID,
                "TMPDIR": str(tmp_path),
                "IVY_WORKSPACE_ROOT": str(tmp_path),
            }
        )
        proc = subprocess.run(
            [plugin_python(), str(HOOK_SCRIPTS_DIR / "render" / "summary" / "main.py")],
            input=json.dumps({"session_id": self.SID}),
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
            cwd=str(tmp_path),
        )
        assert proc.returncode == 0, proc.stderr
        line = json.loads(proc.stdout)["systemMessage"]
        assert line == (
            f"[ivy-summary] recorded session summary (1 workflow section(s)) to {target}"
        )
        assert target.read_bytes() == at_turn_end


class TestAStateFolderThatMayNotBeWritten:
    """The turn end is refused: the line says so, and the rest of the run goes on."""

    def test_the_line_claims_no_row_and_the_summary_is_still_written(self, tmp_path):
        folder = tmp_path / "protocol-testing" / "bgp" / ".panther-ivy"
        _run_hook(tmp_path, session_active=True, workflow="refine", phase="1")
        journal = folder / "workflow-journal.yaml"
        before = journal.read_bytes()
        (folder / "workflow-journal.yaml.lock").unlink()
        summary = _summary_file(tmp_path)
        summary.unlink()
        # A run that seeds no flag: the folder is closed to the helper as well.
        folder.chmod(0o555)
        try:
            out = _run_hook(
                tmp_path, session_active=True, extra_env={"IVY_WORKSPACE_ROOT": str(tmp_path)}
            )
        finally:
            folder.chmod(0o755)

        msg = out["systemMessage"]
        assert "[ivy-hook] ERROR" not in msg, msg
        assert f"[ivy-journal] turn_end not written to {journal}: PermissionError: " in msg, msg
        assert (
            "; turn_end append REJECTED (see warning); "
            "G6: not counted (no turn_end row to bound the batch); "
        ) in msg, msg
        assert "appended to journal" not in msg, msg
        assert journal.read_bytes() == before
        assert summary.exists()

    def test_a_row_of_another_type_does_not_cost_the_batch(self, tmp_path):
        ts = "2026-01-01T10:00:00+00:00"
        payload = {"kind": "candidate_learning", "summary": ["not", "text"]}
        out = _run_hook(
            tmp_path,
            session_active=True,
            workflow="refine",
            phase="1",
            seed_journal=[{"ts": ts, "type": "progress", "payload": payload}],
        )
        assert "G6: gate_dispatched g6 (1 fresh candidate(s)" in out["systemMessage"], out


class TestARowThatCannotBeRead:
    """A row that is not a mapping, or whose payload is not one, costs the turn end nothing."""

    @pytest.mark.parametrize(
        "damaged",
        [
            "bare text",
            None,
            ["a", "list"],
            {"type": "gate_verdict", "payload": "text"},
            {"type": "verify_result", "payload": ["PASS"]},
        ],
        ids=repr,
    )
    def test_the_batch_is_counted_and_the_summary_written(
        self, tmp_path, damaged
    ):
        whole = {
            "ts": "2026-01-01T10:00:00+00:00",
            "type": "progress",
            "workflow": "refine",
            "payload": {"kind": "candidate_learning", "summary": "whole"},
            "event_id": "0123456789ab",
            "session_id": "test-session-42",
        }
        if isinstance(damaged, dict):
            damaged = {**whole, "event_id": "ba9876543210", **damaged}
        out = _run_hook(
            tmp_path,
            session_active=True,
            workflow="refine",
            phase="1",
            seed_journal=[damaged, whole],
        )
        msg = out["systemMessage"]
        assert "[ivy-hook] ERROR" not in msg, msg
        assert "G6: gate_dispatched g6 (1 fresh candidate(s)" in msg, msg
        assert "; recorded session summary (1 workflow section(s)) to " in msg, msg
        journal = tmp_path / "protocol-testing" / "bgp" / ".panther-ivy" / "workflow-journal.yaml"
        rows = yaml.safe_load(journal.read_text())
        assert rows[:2] == [damaged, whole]
        assert [row["type"] for row in rows[2:]] == ["turn_end", "gate_dispatched"]

    def test_the_summary_still_counts_a_row_with_a_null_payload(self, tmp_path):
        row = {
            "ts": "2026-01-01T10:00:00+00:00",
            "type": "error",
            "workflow": "refine",
            "payload": None,
            "event_id": "0123456789ab",
            "session_id": "test-session-42",
        }
        _run_hook(
            tmp_path, session_active=True, workflow="refine", phase="1", seed_journal=[row]
        )
        assert "- Errors recorded: 1\n" in _summary_file(tmp_path).read_text()
