"""The wire-probe harness reads a session turn by turn.

A case that asserts what a session said has to know which of the case's messages each sentence
answers. The harness finds that in the parent transcript, keyed on the user rows the case itself
sent:

* a prose message is a user row whose content is the message;
* a typed line is a user row in the ``<command-name>`` / ``<command-args>`` form;
* a skill body, a local command's output, a compaction summary and a classifier notice are rows
  the CLI writes for itself: they start no turn;
* a peer session's message starts a turn that belongs to no case message.

A count of ``result`` events cannot do this: a peer's message takes a turn of its own, and the
count is then off by one for every message after it.

The fixture ``fixtures/wire_probe/parent_turns.jsonl`` keeps the key sets of recorded rows, with
neutral values.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
PARENT = PLUGIN_ROOT / "tests" / "fixtures" / "wire_probe" / "parent_turns.jsonl"
PROBE = PLUGIN_ROOT / "scripts" / "probe"
if str(PROBE) not in sys.path:
    sys.path.insert(0, str(PROBE))

from wire_probe import EXIT_FAIL, EXIT_INCONCLUSIVE, EXIT_PASS, judge  # noqa: E402

SID = "11111111-2222-3333-4444-555555555555"
READY = "Reply with the single word READY and call no tool."
STATUS = "/demo status"
PROSE = "check that the demo model is correct"
STOP = "/demo stop"
MESSAGES = [READY, STATUS, PROSE, STOP]


@pytest.fixture
def projects(tmp_path):
    """Where the judge looks for transcripts: the test's own folder, never ~/.claude/projects."""
    return tmp_path / "projects"


def _user(content, **extra) -> dict:
    return {"type": "user", "message": {"role": "user", "content": content}, **extra}


def _assistant(text: str) -> dict:
    return {
        "type": "assistant",
        "message": {"role": "assistant", "content": [{"type": "text", "text": text}]},
    }


def _write(path: Path, records: list[dict]) -> Path:
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    return path


# ------------------------------------------------------------------------------------- turns


class TestATurnStartsAtTheCasesOwnUserRow:
    def test_each_sent_message_has_a_turn_at_its_own_row(self, projects, tmp_path):
        checks, _ = _judged(
            projects,
            tmp_path,
            MESSAGES,
            {"message": 1, "says": [{"regex": r"^READY$"}], "lacks": [{"contains": "I will read"}]},
            {"message": 2, "says": [{"contains": "I will read the workflow state"}]},
            {"message": 3, "says": [{"contains": "loading the orchestrator skill"}]},
            {"message": 4, "says": [{"regex": r"^Stopped\."}]},
        )
        assert all(ok for ok, _ in checks), checks
        cited = [label.rsplit(":", 1)[-1] for _, label in checks if "found at" in label]
        assert cited == ["4", "10", "22", "39"]

    def test_a_typed_line_is_matched_by_its_command_args(self, projects, tmp_path):
        # Both typed rows name the same command; only the arguments tell them apart.
        [(ok, label)] = _turn_checks(projects, tmp_path, {"message": 1, "says": [{"regex": r"^Stopped\."}]}, messages=[STOP])
        assert ok, label
        assert label.endswith(f"found at {SID}.jsonl:39")

    def test_a_skill_body_starts_no_turn(self, projects, tmp_path):
        # The body row sits between the skill's load and the sentence that follows it.
        [(ok, label)] = _turn_checks(projects, tmp_path, {"message": 3, "says": [{"contains": "→ /demo refine demo"}]})
        assert ok, label
        assert label.endswith(f"found at {SID}.jsonl:26")

    def test_a_reply_to_a_peer_is_in_no_case_turn(self, projects, tmp_path):
        checks = _turn_checks(
            projects,
            tmp_path,
            {"message": 2, "says": [{"regex": r"\*\*No workflow is active\.\*\*$"}]},
            *({"message": n, "lacks": [{"contains": "Was:"}]} for n in range(1, 5)),
        )
        assert all(ok for ok, _ in checks), checks
        assert checks[0][1].endswith(f"found at {SID}.jsonl:13")

    def test_a_thinking_block_is_not_what_the_session_said(self, projects, tmp_path):
        [(ok, label)] = _turn_checks(projects, tmp_path, {"message": 3, "lacks": [{"contains": "/demo build"}]})
        assert ok, label

    def test_a_turn_keeps_its_tool_calls_in_order_with_their_input(self, projects, tmp_path):
        agent = {"tool": "Agent", "input": {"subagent_type": "^demo-plugin:demo-refiner-agent$"}, "max": 1}
        checks = _turn_checks(
            projects,
            tmp_path,
            {"message": 3, "calls": [{"tool": "Skill", "max": 1}, {"tool": "demo_workspace", "max": 1}, agent]},
        )
        assert all(ok for ok, _ in checks), checks
        assert [label.rsplit(":", 1)[-1] for _, label in checks] == ["23", "27", "31"]

    def test_a_message_with_no_row_is_missing_and_not_guessed(self, projects, tmp_path):
        never = "a line the session never received"
        checks = _turn_checks(
            projects,
            tmp_path,
            {"message": 4, "says": [{"regex": r"^Stopped\."}]},
            {"message": 5, "says": [{"contains": "Stopped"}]},
            messages=MESSAGES + [never],
        )
        assert checks[0][0], checks[0][1]
        assert checks[1] == (
            False,
            "turn 5 says 'Stopped': message 5 has no row in the transcript, so its turn never ran",
        )

    def test_a_local_command_and_what_the_cli_writes_around_it_start_no_other_turn(self, projects, tmp_path):
        records = [
            _user("first"),
            _assistant("one"),
            _user("<local-command-caveat>Caveat: the messages below came from a command.</local-command-caveat>", isMeta=True),
            _user("<command-name>/compact</command-name>\n<command-message>compact</command-message>\n<command-args></command-args>"),
            _user("<local-command-stdout>Compacted</local-command-stdout>"),
            _user("This session is being continued from a previous conversation.", isCompactSummary=True),
            _user("Your response above was stopped by a classifier.", isMeta=True, turnCompanion=True),
            _user("second"),
            _assistant("two"),
        ]
        checks, not_sent = _judged(
            projects,
            tmp_path,
            ["first", "/compact", "second"],
            {"message": 1, "says": [{"regex": "^one$"}]},
            {"message": 2, "lacks": [{"contains": "two"}]},
            {"message": 3, "says": [{"regex": "^two$"}]},
            records=records,
        )
        assert [ok for ok, _ in checks] == [True, True, True], checks
        assert checks[0][1].endswith(f"found at {SID}.jsonl:2")
        assert checks[2][1].endswith(f"found at {SID}.jsonl:9")
        assert not_sent == []


# ----------------------------------------------------------------- input the case did not send


class TestInputTheCaseDidNotSend:
    def test_a_peer_message_that_took_a_turn_is_named_with_its_line(self, projects, tmp_path):
        _, not_sent = _judged(projects, tmp_path, MESSAGES)
        own = [entry for entry in not_sent if entry["form"] == "own turn"]
        assert [entry["line"] for entry in own] == [16]
        assert "peer-one" in own[0]["text"]

    def test_a_peer_message_delivered_inside_a_turn_is_named_too(self, projects, tmp_path):
        _, not_sent = _judged(projects, tmp_path, MESSAGES)
        inside = [entry for entry in not_sent if entry["form"] == "inside a turn"]
        assert [entry["line"] for entry in inside] == [30]
        assert "peer-two" in inside[0]["text"]

    def test_nothing_the_case_sent_is_named(self, projects, tmp_path):
        _, not_sent = _judged(projects, tmp_path, MESSAGES)
        assert len(not_sent) == 2

    def test_the_seed_prompt_is_the_harnesss_own_and_is_not_named(self, projects, tmp_path):
        records = [_user("plant the seed"), _assistant("planted"), _user("first"), _assistant("one")]
        checks, not_sent = _judged(
            projects,
            tmp_path,
            ["first"],
            {"message": 1, "says": [{"regex": "^one$"}]},
            records=records,
            seed="plant the seed",
        )
        assert not_sent == []
        assert checks == [(True, f"turn 1 says /^one$/: found at {SID}.jsonl:4")]

    def test_a_typed_row_nobody_can_account_for_is_named_as_unrecognised(self, projects, tmp_path):
        records = [_user("first"), _assistant("one"), _user("who typed this?"), _assistant("two")]
        checks, not_sent = _judged(
            projects,
            tmp_path,
            ["first"],
            {"message": 1, "says": [{"regex": "^one$"}], "lacks": [{"contains": "two"}]},
            records=records,
        )
        assert [(e["line"], e["form"]) for e in not_sent] == [(3, "unrecognised")]
        # Its reply is not the first message's.
        assert [ok for ok, _ in checks] == [True, True], checks


# -------------------------------------------------------------------------------- the score


def _saved_run(projects, tmp_path: Path, messages: list[str] | None) -> Path:
    """A scored-by-delivery run directory whose parent transcript is the fixture."""
    out = tmp_path / "run"
    out.mkdir()
    meta = {
        "session_id": SID,
        "seed_session_id": None,
        "cwd": str(tmp_path / "probe-cwd"),
        "plugin_name": "demo-plugin",
        "tokens": ["a token no hook emits"],
        "expect": {"delivery": "none"},
        "ended_at": "2026-10-21T00:00:00+00:00",
    }
    if messages is not None:
        meta["messages"] = messages
    (out / "run.json").write_text(json.dumps(meta))
    stream = [
        {"type": "system", "subtype": "init", "plugins": [{"name": "demo-plugin"}], "tools": []},
        {"type": "result", "subtype": "success", "num_turns": 4, "result": "Stopped."},
    ]
    (out / "stream.jsonl").write_text("".join(json.dumps(e) + "\n" for e in stream))
    escaped = re.sub(r"[/.]", "-", meta["cwd"])
    target = projects / escaped / f"{SID}.jsonl"
    target.parent.mkdir(parents=True)
    shutil.copyfile(PARENT, target)
    return out


class TestTheScoreNamesInputTheCaseDidNotSend:
    def test_both_forms_are_printed_with_the_transcript_line(self, projects, tmp_path):
        verdict = judge(_saved_run(projects, tmp_path, MESSAGES), projects=projects)
        printed = "\n".join(verdict.lines)
        assert f"{SID}.jsonl:16 (own turn)" in printed
        assert f"{SID}.jsonl:30 (inside a turn)" in printed
        assert verdict.exit_code == EXIT_PASS, "input the case did not send is reported, never judged"

    def test_the_verdict_file_keeps_them(self, projects, tmp_path):
        out = _saved_run(projects, tmp_path, MESSAGES)
        judge(out, projects=projects)
        kept = json.loads((out / "verdict.json").read_text())["not_sent_by_case"]
        assert [(e["line"], e["form"]) for e in kept] == [(16, "own turn"), (30, "inside a turn")]

    def test_the_seed_prompt_the_run_recorded_is_not_named(self, projects, tmp_path):
        out = _saved_run(projects, tmp_path, ["first"])
        meta = json.loads((out / "run.json").read_text())
        meta["seed_message"] = "plant the seed"
        (out / "run.json").write_text(json.dumps(meta))
        transcript = projects / re.sub(r"[/.]", "-", meta["cwd"]) / f"{SID}.jsonl"
        _write(transcript, [_user("plant the seed"), _assistant("planted"), _user("first"), _assistant("one")])
        verdict = judge(out, projects=projects)
        assert "not sent" not in "\n".join(verdict.lines)
        assert json.loads((out / "verdict.json").read_text())["not_sent_by_case"] == []

    def test_a_run_recorded_without_its_messages_scores_as_it_always_did(self, projects, tmp_path):
        out = _saved_run(projects, tmp_path, None)
        verdict = judge(out, projects=projects)
        assert "not sent" not in "\n".join(verdict.lines)
        assert "not_sent_by_case" not in json.loads((out / "verdict.json").read_text())
        assert verdict.exit_code == EXIT_PASS


# ------------------------------------------------------------------------ per-turn checks


def _judged(
    projects,
    tmp_path: Path,
    messages: list[str] | None,
    *entries: dict,
    records: list[dict] | None = None,
    seed: str | None = None,
) -> tuple[list[tuple[bool, str]], list[dict] | None]:
    """Judge a run that sent ``messages`` and asserts ``entries`` under ``expect.turns``.

    The parent transcript is the fixture, or ``records`` when given. Returns ``(ok, label)`` per
    turn item, and the input the run did not send as the verdict file keeps it.
    """
    out = _saved_run(projects, tmp_path, messages)
    meta = json.loads((out / "run.json").read_text())
    meta["expect"] = {"delivery": "none", "turns": list(entries)}
    if seed is not None:
        meta["seed_message"] = seed
    (out / "run.json").write_text(json.dumps(meta))
    if records is not None:
        _write(projects / re.sub(r"[/.]", "-", meta["cwd"]) / f"{SID}.jsonl", records)
    judge(out, projects=projects)
    verdict = json.loads((out / "verdict.json").read_text())
    return [(ok, label) for ok, label in verdict["checks"]], verdict.get("not_sent_by_case")


def _turn_checks(projects, tmp_path: Path, *entries: dict, messages: list[str] | None = MESSAGES):
    """Run ``expect.turns`` against the fixture and return ``(ok, label)`` per item."""
    return _judged(projects, tmp_path, messages, *entries)[0]


ARROW = {"regex": r"^→ /demo refine demo\b", "before_first_tool_call": True}


class TestWhatATurnSaid:
    def test_a_regex_the_turn_matches_passes_and_cites_the_line(self, projects, tmp_path):
        [(ok, label)] = _turn_checks(projects, tmp_path, {"message": 3, "says": [{"regex": r"^\[demo-refine\] demo: PASS$"}]})
        assert ok, label
        assert f"{SID}.jsonl:34" in label

    def test_a_regex_the_turn_does_not_match_fails(self, projects, tmp_path):
        [(ok, label)] = _turn_checks(projects, tmp_path, {"message": 3, "says": [{"regex": r"demo: FAIL"}]})
        assert not ok
        assert "turn 3" in label and "not found" in label

    def test_contains_is_a_literal_read_in_the_decoded_text(self, projects, tmp_path):
        [(ok, label)] = _turn_checks(projects, tmp_path, {"message": 3, "says": [{"contains": '(say "no" to change it)'}]})
        assert ok, label

    def test_text_after_the_first_tool_call_is_not_before_it(self, projects, tmp_path):
        proposal = {"regex": r"^→ /demo review demo$"}
        anywhere, early = _turn_checks(
            projects,
            tmp_path,
            {"message": 3, "says": [proposal, {**proposal, "before_first_tool_call": True, "ignore_tools": ["Skill"]}]},
        )
        assert anywhere[0], anywhere[1]
        assert not early[0], early[1]

    def test_a_call_the_case_names_does_not_count_as_the_first_tool_call(self, projects, tmp_path):
        counted, ignored = _turn_checks(
            projects, tmp_path, {"message": 3, "says": [ARROW, {**ARROW, "ignore_tools": ["Skill"]}]}
        )
        # The session loads the skill, and only then can it write the line the skill teaches.
        assert not counted[0], counted[1]
        assert ignored[0], ignored[1]

    def test_a_thinking_block_is_never_searched(self, projects, tmp_path):
        [(ok, label)] = _turn_checks(projects, tmp_path, {"message": 3, "says": [{"regex": r"/demo build"}]})
        assert not ok, label


class TestWhatATurnDidNotSay:
    def test_a_reply_to_a_peer_cannot_fail_a_case_turn(self, projects, tmp_path):
        results = _turn_checks(
            projects, tmp_path, *({"message": n, "lacks": [{"regex": r"\bWas:"}]} for n in (1, 2, 3, 4))
        )
        assert all(ok for ok, _ in results), results

    def test_text_the_turn_holds_fails_and_cites_the_line(self, projects, tmp_path):
        [(ok, label)] = _turn_checks(projects, tmp_path, {"message": 3, "lacks": [{"contains": "→ /demo review"}]})
        assert not ok
        assert f"{SID}.jsonl:34" in label

    def test_lacks_can_be_limited_to_what_came_before_the_first_tool_call(self, projects, tmp_path):
        item = {"contains": "→ /demo review", "before_first_tool_call": True}
        [(ok, label)] = _turn_checks(projects, tmp_path, {"message": 3, "lacks": [item]})
        assert ok, label


class TestATurnThatNeverRan:
    def test_a_message_with_no_row_fails_what_it_should_have_said(self, projects, tmp_path):
        messages = MESSAGES + ["a line the session never received"]
        [(ok, label)] = _turn_checks(projects, tmp_path, {"message": 5, "says": [{"contains": "x"}]}, messages=messages)
        assert not ok
        assert "message 5" in label and "no row" in label

    def test_a_message_beyond_those_sent_is_named_as_never_sent(self, projects, tmp_path):
        # The record lists only the messages sent, so a turn past them is one the run never reached.
        [(ok, label)] = _turn_checks(projects, tmp_path, {"message": 5, "says": [{"contains": "x"}]})
        assert not ok
        assert label == "turn 5 says 'x': message 5 was never sent, so its turn never ran"

    def test_it_cannot_prove_an_absence_either(self, projects, tmp_path):
        messages = MESSAGES + ["a line the session never received"]
        [(ok, label)] = _turn_checks(projects, tmp_path, {"message": 5, "lacks": [{"contains": "x"}]}, messages=messages)
        assert not ok, label

    def test_a_run_record_without_its_messages_fails_every_item(self, projects, tmp_path):
        results = _turn_checks(
            projects, tmp_path, {"message": 1, "says": [{"contains": "READY"}], "lacks": [{"contains": "x"}]}, messages=None
        )
        assert [ok for ok, _ in results] == [False, False]
        assert all("no messages" in label for _, label in results)


class TestWhatATurnCalled:
    def test_a_dispatch_is_counted_by_its_subagent_type(self, projects, tmp_path):
        entry = {"message": 3, "calls": [{"tool": "Agent", "input": {"subagent_type": r"demo-refiner-agent$"}}]}
        [(ok, label)] = _turn_checks(projects, tmp_path, entry)
        assert ok, label
        assert f"{SID}.jsonl:31" in label

    def test_another_specialist_is_not_that_dispatch(self, projects, tmp_path):
        entry = {"message": 3, "calls": [{"tool": "Agent", "input": {"subagent_type": r"demo-builder-agent$"}}]}
        [(ok, label)] = _turn_checks(projects, tmp_path, entry)
        assert not ok
        assert "0 call(s)" in label

    def test_an_mcp_tool_is_named_by_its_own_name(self, projects, tmp_path):
        entry = {"message": 3, "calls": [{"tool": "demo_workspace", "input": {"action": "^set$", "group": "^demo$"}}]}
        [(ok, label)] = _turn_checks(projects, tmp_path, entry)
        assert ok, label

    def test_a_call_belongs_to_the_turn_it_was_made_in(self, projects, tmp_path):
        [(ok, label)] = _turn_checks(projects, tmp_path, {"message": 2, "calls": [{"tool": "demo_workspace"}]})
        assert not ok, label

    def test_max_zero_asserts_that_no_such_call_was_made(self, projects, tmp_path):
        none_made, one_made = _turn_checks(
            projects,
            tmp_path,
            {"message": 2, "calls": [{"tool": "Agent", "min": 0, "max": 0}]},
            {"message": 3, "calls": [{"tool": "Agent", "min": 0, "max": 0}]},
        )
        assert none_made[0], none_made[1]
        assert not one_made[0], one_made[1]


# ----------------------------------------------------------------- a case scored by its checks


def _scored_by_checks(projects, tmp_path: Path, turns: list[dict], subtype: str = "success") -> Path:
    out = _saved_run(projects, tmp_path, MESSAGES)
    meta = json.loads((out / "run.json").read_text())
    meta["tokens"] = []
    meta["expect"] = {"scored_by": "checks", "turns": turns}
    (out / "run.json").write_text(json.dumps(meta))
    stream = [
        {"type": "system", "subtype": "init", "plugins": [{"name": "demo-plugin"}], "tools": []},
        {"type": "result", "subtype": subtype, "num_turns": 4, "result": "Stopped."},
    ]
    (out / "stream.jsonl").write_text("".join(json.dumps(e) + "\n" for e in stream))
    return out


class TestAVerdictThatDoesNotReadDelivery:
    def test_every_check_passing_is_a_pass_with_no_token_and_no_delivery(self, projects, tmp_path):
        out = _scored_by_checks(projects, tmp_path, [{"message": 1, "says": [{"regex": "^READY$"}]}])
        verdict = judge(out, projects=projects)
        assert verdict.exit_code == EXIT_PASS
        assert "VERDICT PASS  scored_by=checks" in "\n".join(verdict.lines)

    def test_a_failed_check_is_a_fail_named_for_what_it_is(self, projects, tmp_path):
        out = _scored_by_checks(projects, tmp_path, [{"message": 1, "says": [{"regex": "^NOT READY$"}]}])
        assert judge(out, projects=projects).exit_code == EXIT_FAIL
        assert json.loads((out / "verdict.json").read_text())["verdict"] == "FAIL (a check failed)"

    def test_the_turn_cap_is_still_no_verdict(self, projects, tmp_path):
        out = _scored_by_checks(projects, tmp_path, [{"message": 1, "says": [{"regex": "^READY$"}]}], subtype="error_max_turns")
        assert judge(out, projects=projects).exit_code == EXIT_INCONCLUSIVE

    def test_a_case_scored_by_delivery_may_add_turn_checks(self, projects, tmp_path):
        out = _saved_run(projects, tmp_path, MESSAGES)
        meta = json.loads((out / "run.json").read_text())
        meta["expect"] = {"delivery": "none", "turns": [{"message": 1, "says": [{"regex": "^NOT READY$"}]}]}
        (out / "run.json").write_text(json.dumps(meta))
        assert judge(out, projects=projects).exit_code == EXIT_FAIL




# ------------------------------------------------------------------ either of two branches
#
# A turn can end two ways that are both right: a gate that votes SOUND lets the specialist
# run, and one that does not holds the protocol while the session asks the user. An
# ``any_of`` entry lists those ways as named branches; it passes when every item of one
# branch passes, and its line names the branch the turn took.

DISPATCHED = {
    "name": "dispatched",
    "calls": [{"tool": "Agent", "input": {"subagent_type": r"demo-refiner-agent$"}}],
}
ASKED = {
    "name": "asked",
    "says": [{"contains": "accept or fix"}],
    "calls": [{"tool": "Agent", "min": 0, "max": 0}],
}


class TestEitherOfTwoBranches:
    def test_the_branch_the_turn_took_passes_the_entry_and_is_named(self, projects, tmp_path):
        [(ok, label)] = _turn_checks(projects, tmp_path, {"message": 3, "any_of": [ASKED, DISPATCHED]})
        assert ok, label
        assert label.startswith('turn 3 any_of: branch "dispatched" passed')
        assert f"{SID}.jsonl:31" in label

    def test_an_entry_no_branch_passes_fails_and_names_each_branch(self, projects, tmp_path):
        [(ok, label)] = _turn_checks(projects, tmp_path, {"message": 2, "any_of": [DISPATCHED, ASKED]})
        assert not ok
        assert label.startswith("turn 2 any_of: no branch passed")
        assert 'branch "dispatched": turn 2 calls Agent' in label
        assert 'branch "asked": turn 2 says \'accept or fix\': not found' in label

    def test_every_item_of_a_branch_must_pass(self, projects, tmp_path):
        half = {"name": "half", "says": [{"regex": "demo: FAIL"}], "calls": DISPATCHED["calls"]}
        [(ok, label)] = _turn_checks(projects, tmp_path, {"message": 3, "any_of": [half]})
        assert not ok, label

    def test_a_branch_with_no_name_is_named_by_its_position(self, projects, tmp_path):
        unnamed = {"calls": DISPATCHED["calls"]}
        [(ok, label)] = _turn_checks(projects, tmp_path, {"message": 3, "any_of": [ASKED, unnamed]})
        assert ok, label
        assert 'branch "2" passed' in label

    def test_a_turn_that_never_ran_fails_every_branch(self, projects, tmp_path):
        [(ok, label)] = _turn_checks(projects, tmp_path, {"message": 9, "any_of": [DISPATCHED, ASKED]})
        assert not ok
        assert "message 9 was never sent" in label

    def test_it_sits_beside_ordinary_entries_in_their_order(self, projects, tmp_path):
        results = _turn_checks(
            projects,
            tmp_path,
            {"message": 2, "calls": [{"tool": "Agent", "min": 0, "max": 0}]},
            {"message": 3, "any_of": [ASKED, DISPATCHED]},
        )
        assert [ok for ok, _ in results] == [True, True]
        assert results[1][1].startswith("turn 3 any_of")


# ------------------------------------------------------------- a branch that reads the whole run
#
# A turn's ending can decide what the run leaves behind: a dispatched specialist writes a file and
# answers a tool call, and a held protocol writes neither. A branch may therefore carry ``files``
# and ``tool_results`` items, judged over the whole run as at ``expect`` level, and only the
# branch the turn took has to hold them.

ANSWERED = {"tool": "demo_workspace", "contains": ['"success":true']}


def _branch_checks(projects, tmp_path: Path, entry: dict, files: dict[str, str] | None = None):
    """Judge one turn entry against the fixture, with ``files`` written into the run's scratch copy."""
    out = _saved_run(projects, tmp_path, MESSAGES)
    for rel, text in (files or {}).items():
        target = out / "scratch" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    meta = json.loads((out / "run.json").read_text())
    meta["expect"] = {"delivery": "none", "turns": [entry]}
    (out / "run.json").write_text(json.dumps(meta))
    judge(out, projects=projects)
    return [(ok, label) for ok, label in json.loads((out / "verdict.json").read_text())["checks"]]


class TestABranchThatReadsTheWholeRun:
    """A branch's ``files`` and ``tool_results`` items are judged over the whole run."""

    def test_a_file_check_in_the_branch_the_turn_took_passes_with_it(self, projects, tmp_path):
        branch = {**DISPATCHED, "files": [{"path": "{scratch}/model.ivy", "contains": "[demo1:2.1]"}]}
        [(ok, label)] = _branch_checks(
            projects, tmp_path, {"message": 3, "any_of": [ASKED, branch]}, files={"model.ivy": "# [demo1:2.1]\n"}
        )
        assert ok, label
        assert 'branch "dispatched" passed' in label
        assert "run-wide file model.ivy:1 contains '[demo1:2.1]'" in label

    def test_the_branch_fails_when_its_run_wide_item_fails(self, projects, tmp_path):
        branch = {**DISPATCHED, "files": [{"path": "{scratch}/model.ivy", "contains": "[demo1:2.1]"}]}
        [(ok, label)] = _branch_checks(projects, tmp_path, {"message": 3, "any_of": [branch]})
        assert not ok
        assert 'branch "dispatched": run-wide file' in label and "missing" in label

    def test_a_tool_result_check_in_a_branch_counts_the_answers_of_the_whole_run(self, projects, tmp_path):
        answered = {**DISPATCHED, "tool_results": [ANSWERED]}
        unanswered = {**DISPATCHED, "tool_results": [{**ANSWERED, "contains": ['"success":false']}]}
        (tmp_path / "a").mkdir()
        (tmp_path / "b").mkdir()
        [(passed, passed_label)] = _branch_checks(projects, tmp_path / "a", {"message": 3, "any_of": [answered]})
        [(failed, failed_label)] = _branch_checks(projects, tmp_path / "b", {"message": 3, "any_of": [unanswered]})
        assert passed, passed_label
        assert "run-wide tool result demo_workspace" in passed_label and "1 result(s)" in passed_label
        assert not failed, failed_label
        assert "0 result(s)" in failed_label

    def test_the_branch_the_turn_did_not_take_need_not_hold_its_run_wide_items(self, projects, tmp_path):
        held = {**ASKED, "files": [{"path": "{scratch}/never-written.ivy", "contains": "x"}]}
        [(ok, label)] = _branch_checks(projects, tmp_path, {"message": 3, "any_of": [held, DISPATCHED]})
        assert ok, label
        assert 'branch "dispatched" passed' in label

    def test_a_branch_may_hold_run_wide_items_alone(self, projects, tmp_path):
        only = {"name": "written", "files": [{"path": "{scratch}/model.ivy", "contains": "tag"}]}
        [(ok, label)] = _branch_checks(projects, tmp_path, {"message": 3, "any_of": [only]}, files={"model.ivy": "tag\n"})
        assert ok, label


# --------------------------------------------------------------------- the transitions a turn shows
#
# The status view prints the newest phase transitions of the journal. A ``transitions`` item reads
# that journal itself, takes its newest ``last`` ``phase_transition`` rows by ``ts``, and passes when
# one text block of the turn names, in order, each row's workflow and its ``from → to``. It compares
# workflows and phases, not the clock times the view prints, whose rendering nothing pins.

STATUS_TEXT = (
    "Recent transitions:\n"
    "  10:05  build   1 → 2\n"
    "  10:20  refine  2 → 3\n"
    "  10:30  refine  3 → 4\n"
)


def _transition(ts: str, workflow: str, start: str, end: str) -> dict:
    return {"ts": ts, "type": "phase_transition", "workflow": workflow, "phase": end,
            "payload": {"from": start, "to": end}, "event_id": f"e{ts[11:16]}", "session_id": SID}


ROWS = [
    _transition("2026-10-21T08:00:00+00:00", "build", "0", "1"),
    _transition("2026-10-21T08:05:00+00:00", "build", "1", "2"),
    _transition("2026-10-21T08:20:00+00:00", "refine", "2", "3"),
    _transition("2026-10-21T08:30:00+00:00", "refine", "3", "4"),
]


def _transition_checks(
    projects, tmp_path: Path, text: str | list[str], rows: list[dict] | None, item: dict | None = None
):
    """Judge a ``transitions`` item on one sent line whose turn wrote ``text``, one block per string."""
    import yaml

    out = _saved_run(projects, tmp_path, ["/demo status"])
    if rows is not None:
        journal = out / "scratch" / "journal.yaml"
        journal.parent.mkdir(parents=True, exist_ok=True)
        journal.write_text(yaml.safe_dump(rows, sort_keys=False))
    meta = json.loads((out / "run.json").read_text())
    entry = {"message": 1, "transitions": [item or {"journal": "{scratch}/journal.yaml", "last": 3}]}
    meta["expect"] = {"delivery": "none", "turns": [entry]}
    (out / "run.json").write_text(json.dumps(meta))
    blocks = text if isinstance(text, list) else [text]
    _write(
        projects / re.sub(r"[/.]", "-", meta["cwd"]) / f"{SID}.jsonl",
        [_user("/demo status"), *(_assistant(block) for block in blocks)],
    )
    judge(out, projects=projects)
    [(ok, label)] = [(ok, label) for ok, label in json.loads((out / "verdict.json").read_text())["checks"]]
    return ok, label


class TestTheTransitionsATurnShows:
    """A ``transitions`` item passes when one block names the journal's newest rows in order."""

    def test_the_newest_rows_in_order_in_one_block_pass(self, projects, tmp_path):
        ok, label = _transition_checks(projects, tmp_path, STATUS_TEXT, ROWS)
        assert ok, label
        assert label.startswith("turn 1 transitions: the newest 3 phase transitions of {scratch}/journal.yaml")
        assert f"found at {SID}.jsonl:2" in label

    def test_the_newest_are_read_by_ts_not_by_their_place_in_the_file(self, projects, tmp_path):
        ok, label = _transition_checks(projects, tmp_path, STATUS_TEXT, [ROWS[3], ROWS[1], ROWS[0], ROWS[2]])
        assert ok, label

    def test_a_block_that_shows_them_in_another_order_fails(self, projects, tmp_path):
        swapped = "refine 3 → 4\nbuild 1 → 2\nrefine 2 → 3\n"
        ok, label = _transition_checks(projects, tmp_path, swapped, ROWS)
        assert not ok
        assert "not found" in label and "build 1 → 2, refine 2 → 3, refine 3 → 4" in label

    def test_a_block_that_leaves_one_out_fails(self, projects, tmp_path):
        ok, label = _transition_checks(projects, tmp_path, "build 1 → 2\nrefine 3 → 4\n", ROWS)
        assert not ok, label

    def test_rows_spread_over_two_blocks_fail(self, projects, tmp_path):
        ok, label = _transition_checks(projects, tmp_path, ["build 1 → 2\n", "refine 2 → 3\nrefine 3 → 4\n"], ROWS)
        assert not ok, label

    def test_a_wider_count_needs_the_older_rows_too(self, projects, tmp_path):
        item = {"journal": "{scratch}/journal.yaml", "last": 4}
        ok, label = _transition_checks(projects, tmp_path, STATUS_TEXT, ROWS, item)
        assert not ok, label
        assert "build 0 → 1" in label

    def test_fewer_rows_than_asked_for_are_all_read(self, projects, tmp_path):
        ok, label = _transition_checks(projects, tmp_path, "refine 2 → 3, then refine 3 → 4", ROWS[2:])
        assert ok, label

    def test_an_ascii_arrow_is_the_same_transition(self, projects, tmp_path):
        ok, label = _transition_checks(projects, tmp_path, STATUS_TEXT.replace("→", "->"), ROWS)
        assert ok, label

    def test_a_missing_journal_fails_and_says_so(self, projects, tmp_path):
        ok, label = _transition_checks(projects, tmp_path, STATUS_TEXT, None)
        assert not ok
        assert "missing" in label

    def test_a_journal_with_no_transition_fails_and_says_so(self, projects, tmp_path):
        rows = [{"ts": "2026-10-21T08:00:00+00:00", "type": "progress", "workflow": "build", "payload": {"kind": "x"}}]
        ok, label = _transition_checks(projects, tmp_path, STATUS_TEXT, rows)
        assert not ok
        assert "no phase_transition row" in label

    def test_a_turn_that_shows_none_fails(self, projects, tmp_path):
        ok, label = _transition_checks(projects, tmp_path, "No workflow is active.", ROWS)
        assert not ok, label


# ------------------------------------------------------------------- what a hook told the user
#
# Workflow Navigation Landing 39 (37's R5 and R8): the typed twin is a hook's user line, which the
# transcript keeps as an ``attachment`` row of type ``hook_system_message`` naming its event and
# the call it fired on. The rows below keep the key sets of the rows recorded in
# ``wnl15-r2-route-1-20261104-143332`` (its transcript, lines 102-170), with neutral values.

IVY_STATE = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state"
IVY_WORKSPACE = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workspace"
ROUTE_1 = "extract requirements from RFC 4271 Section 4.2 OPEN message"
TWIN = '[ivy-twin] → /ivy review bgp   (say "no" to change it)'
CLASSIFICATION = {
    "action": "append_journal",
    "protocol": "bgp",
    "event_type": "progress",
    "state": {"kind": "classification", "summary": "prose → review", "route": "review", "twin": "/ivy review bgp"},
}
HELD = (
    "[ivy-entry] Denied: this prose turn has not written its classification row. Append it first"
)
UNLOADED = "[ivy-entry] Denied: this session has not loaded the Ivy orchestrator."


def _call(tool_use_id: str, name: str, tool_input: dict) -> dict:
    return {
        "type": "assistant",
        "isSidechain": False,
        "message": {
            "role": "assistant",
            "content": [{"type": "tool_use", "id": tool_use_id, "name": name, "input": tool_input}],
        },
    }


def _result(tool_use_id: str, text: str = "ok", is_error: bool = False) -> dict:
    block: dict[str, object] = {"type": "tool_result", "tool_use_id": tool_use_id, "content": text}
    if is_error:
        block["is_error"] = True
    return {"type": "user", "isSidechain": False, "message": {"role": "user", "content": [block]}}


def _hook(event: str, tool_use_id: str, tool: str, text: str) -> dict:
    return {
        "type": "attachment",
        "isSidechain": False,
        "attachment": {
            "type": "hook_system_message",
            "content": text,
            "hookName": f"{event}:{tool}",
            "toolUseID": tool_use_id,
            "hookEvent": event,
        },
    }


def _ran(tool_use_id: str, name: str, tool_input: dict, post: str = "[ivy-noop] nothing to do") -> list[dict]:
    """A call that ran: its PreToolUse line, its result, then its PostToolUse line."""
    return [
        _hook("PreToolUse", tool_use_id, name, "[ivy-obs] PreToolUse logged"),
        _result(tool_use_id),
        _hook("PostToolUse", tool_use_id, name, post),
    ]


def _denied(tool_use_id: str, name: str, tool_input: dict, reason: str = HELD) -> list[dict]:
    """A call a backstop held: its PreToolUse line, then its errored result carrying the reason."""
    return [
        _call(tool_use_id, name, tool_input),
        _hook("PreToolUse", tool_use_id, name, "[ivy-entry] denied: held"),
        _result(tool_use_id, reason, is_error=True),
    ]


def _loaded() -> list[dict]:
    """The turn's opening: the prompt, a sentence, the Skill load and the schema fetch."""
    return [
        _user(ROUTE_1),
        _assistant("I'll load the orchestrator first."),
        _call("toolu_skill", "Skill", {"skill": "panther-ivy-plugin:ivy"}),
        *_ran("toolu_skill", "Skill", {}, "[ivy-skill] ivy loaded in the main thread"),
        _call("toolu_search", "ToolSearch", {"query": "select:" + IVY_STATE}),
        _result("toolu_search"),
    ]


def _appended(twin: str | None = TWIN) -> list[dict]:
    """The classification append and a set sent in the same message, run one after the other."""
    return [
        _call("toolu_append", IVY_STATE, CLASSIFICATION),
        _call("toolu_set", IVY_STATE, {"action": "set", "workflow": "review", "phase": "0", "protocol": "bgp"}),
        *_ran("toolu_append", IVY_STATE, CLASSIFICATION, twin or "[ivy-noop] action='append_journal'"),
        *_ran("toolu_set", IVY_STATE, {}),
    ]


TWIN_FIRST = {"regex": r"^\[ivy-twin\] → /ivy review\b", "before_first_ivy_call_that_ran": True}


def _hook_checks(projects, tmp_path, records: list[dict], *items: tuple[str, dict]):
    entry: dict = {"message": 1}
    for key, item in items:
        entry.setdefault(key, []).append(item)
    return _judged(projects, tmp_path, [ROUTE_1], entry, records=records)[0]


class TestWhatAHookToldTheUser:
    def test_the_twin_before_the_first_ivy_call_that_ran_passes(self, projects, tmp_path):
        # The set's tool_use row precedes the twin, but its PreToolUse row, when it ran, follows it.
        [(ok, label)] = _hook_checks(projects, tmp_path, _loaded() + _appended(), ("hook_says", TWIN_FIRST))
        assert ok, label
        assert "0 call(s) denied first" in label

    def test_no_twin_fails(self, projects, tmp_path):
        [(ok, label)] = _hook_checks(projects, tmp_path, _loaded() + _appended(None), ("hook_says", TWIN_FIRST))
        assert not ok, label
        assert "not found" in label

    def test_an_ivy_call_that_ran_before_the_row_fails(self, projects, tmp_path):
        records = _loaded() + [
            _call("toolu_ws", IVY_WORKSPACE, {"action": "set", "group": "bgp"}),
            *_ran("toolu_ws", IVY_WORKSPACE, {}),
            *_appended(),
        ]
        [(ok, label)] = _hook_checks(projects, tmp_path, records, ("hook_says", TWIN_FIRST))
        assert not ok, label

    @pytest.mark.parametrize("reason", [HELD, UNLOADED], ids=["held for the row", "held for the load"])
    def test_a_call_a_backstop_held_does_not_end_the_window(self, projects, tmp_path, reason):
        records = _loaded() + _denied("toolu_ws", IVY_WORKSPACE, {"action": "get"}, reason) + _appended()
        [(ok, label)] = _hook_checks(projects, tmp_path, records, ("hook_says", TWIN_FIRST))
        assert ok, label
        assert "1 call(s) denied first" in label

    def test_another_tools_error_is_a_call_that_ran(self, projects, tmp_path):
        records = _loaded() + [
            _call("toolu_ws", IVY_WORKSPACE, {"action": "get"}),
            _hook("PreToolUse", "toolu_ws", IVY_WORKSPACE, "[ivy-obs] PreToolUse logged"),
            _result("toolu_ws", "the server is not ready", is_error=True),
            *_appended(),
        ]
        [(ok, label)] = _hook_checks(projects, tmp_path, records, ("hook_says", TWIN_FIRST))
        assert not ok, label

    def test_a_plugin_agent_dispatched_before_the_row_fails(self, projects, tmp_path):
        agent = {"subagent_type": "panther-ivy-plugin:ivy-reviewer-agent", "description": "review", "prompt": "go"}
        records = _loaded() + [_call("toolu_agent", "Agent", agent), *_ran("toolu_agent", "Agent", agent), *_appended()]
        [(ok, label)] = _hook_checks(projects, tmp_path, records, ("hook_says", TWIN_FIRST))
        assert not ok, label

    @pytest.mark.parametrize(
        ("name", "tool_input"),
        [
            ("Agent", {"subagent_type": "Explore", "description": "look", "prompt": "go"}),
            ("Bash", {"command": "ls"}),
            ("Read", {"file_path": "/x/a.md"}),
        ],
    )
    def test_any_other_call_before_the_row_does_not_end_the_window(self, projects, tmp_path, name, tool_input):
        records = _loaded() + [_call("toolu_other", name, tool_input), *_ran("toolu_other", name, tool_input), *_appended()]
        [(ok, label)] = _hook_checks(projects, tmp_path, records, ("hook_says", TWIN_FIRST))
        assert ok, label

    def test_without_the_window_the_line_may_come_anywhere_in_the_turn(self, projects, tmp_path):
        records = _loaded() + [
            _call("toolu_ws", IVY_WORKSPACE, {"action": "set", "group": "bgp"}),
            *_ran("toolu_ws", IVY_WORKSPACE, {}),
            *_appended(),
        ]
        [(ok, label)] = _hook_checks(projects, tmp_path, records, ("hook_says", {"regex": r"^\[ivy-twin\] "}))
        assert ok, label

    def test_the_session_text_is_not_a_hook_line(self, projects, tmp_path):
        records = _loaded() + [_assistant(TWIN)] + _appended(None)
        [(ok, label)] = _hook_checks(projects, tmp_path, records, ("hook_says", TWIN_FIRST))
        assert not ok, label

    def test_hook_lacks_passes_on_a_turn_with_no_such_line(self, projects, tmp_path):
        [(ok, label)] = _hook_checks(
            projects, tmp_path, _loaded() + _appended(None), ("hook_lacks", {"regex": r"^\[ivy-twin\]"})
        )
        assert ok, label
        assert "absent as expected" in label

    def test_hook_lacks_fails_on_a_turn_that_has_it(self, projects, tmp_path):
        [(ok, label)] = _hook_checks(projects, tmp_path, _loaded() + _appended(), ("hook_lacks", {"regex": r"^\[ivy-twin\]"}))
        assert not ok, label
        assert "expected absent" in label

    def test_a_hook_line_and_the_sessions_own_text_are_judged_apart(self, projects, tmp_path):
        # R3: the hook line is the only twin; the session writes none of its own.
        records = _loaded() + _appended()
        checks = _hook_checks(
            projects, tmp_path, records, ("hook_says", TWIN_FIRST), ("lacks", {"regex": r"^→ /ivy"})
        )
        assert len(checks) == 2 and all(ok for ok, _ in checks), checks


# ------------------------------------------------------------- the block a turn closes with
#
# A ``block`` item reads the block the loop closes a turn with (``skills/ivy/SKILL.md`` § The
# block): ``was_row`` holds the ``Was`` row to whether the state row changed since an earlier turn,
# and ``state_row`` holds the state row to the turn's terminal-state line.

BLOCK_MESSAGES = ["one", "two", "three", "four"]


def _state_row(workflow: str, specialist: str, phase: int) -> str:
    return f"[ivy] demo* · {workflow}/{specialist} · phase {phase}"


def _was_row(workflow: str, specialist: str, phase: int) -> str:
    return f"Was   {workflow} · {specialist} · phase {phase}"


def _block_check(projects, tmp_path: Path, turns: list, check: str, message: int | None = None) -> tuple[bool, str]:
    """Judge one ``block`` item on a run whose turns said ``turns``, one entry per sent message.

    An entry is the turn's text, a list of texts (one assistant block each), or ``None`` for a turn
    that said nothing. The item is read on the last turn unless ``message`` names another.
    """
    tmp_path.mkdir(parents=True, exist_ok=True)
    records: list[dict] = []
    for sent, said in zip(BLOCK_MESSAGES, turns):
        records.append(_user(sent))
        for text in [] if said is None else [said] if isinstance(said, str) else said:
            records.append(_assistant(text))
    entry = {"message": message or len(turns), "block": [{"check": check}]}
    checks, _ = _judged(projects, tmp_path, BLOCK_MESSAGES[: len(turns)], entry, records=records)
    assert len(checks) == 1, checks
    return checks[0]


BUILT = _state_row("build", "builder", 3)
VERIFIED = _state_row("refine", "refiner", 6)


class TestTheWasRowAppearsExactlyWhenTheStateRowChanged:
    def test_a_first_state_row_with_no_was_row_passes(self, projects, tmp_path):
        ok, label = _block_check(projects, tmp_path, [BUILT], "was_row")
        assert ok, label
        assert label.startswith("turn 1 block was_row")

    def test_a_was_row_with_no_earlier_state_row_fails(self, projects, tmp_path):
        ok, label = _block_check(projects, tmp_path, [f"{BUILT}\n{_was_row('build', 'builder', 0)}"], "was_row")
        assert not ok, label
        assert "no earlier turn showed a state row" in label
        assert f"{SID}.jsonl:" in label

    def test_an_unchanged_state_row_with_no_was_row_passes(self, projects, tmp_path):
        ok, label = _block_check(projects, tmp_path, [BUILT, BUILT], "was_row")
        assert ok, label

    def test_an_unchanged_state_row_with_a_was_row_fails(self, projects, tmp_path):
        ok, label = _block_check(projects, tmp_path, [BUILT, f"{BUILT}\n{_was_row('build', 'builder', 3)}"], "was_row")
        assert not ok, label
        assert "unchanged" in label

    def test_a_phase_only_change_needs_a_was_row(self, projects, tmp_path):
        ok, label = _block_check(projects, tmp_path, [_state_row("build", "builder", 0), BUILT], "was_row")
        assert not ok, label
        assert "no Was row" in label
        assert "build · builder · phase 0" in label and "build · builder · phase 3" in label

    def test_a_phase_only_change_with_the_earlier_state_passes(self, projects, tmp_path):
        turns = [_state_row("build", "builder", 0), f"{BUILT}\n{_was_row('build', 'builder', 0)}"]
        ok, label = _block_check(projects, tmp_path, turns, "was_row")
        assert ok, label

    def test_a_workflow_change_needs_a_was_row(self, projects, tmp_path):
        ok, label = _block_check(projects, tmp_path, [BUILT, VERIFIED], "was_row")
        assert not ok, label

    def test_a_specialist_only_change_needs_a_was_row(self, projects, tmp_path):
        ok, label = _block_check(projects, tmp_path, [BUILT, _state_row("build", "reviewer", 3)], "was_row")
        assert not ok, label

    def test_a_was_row_naming_another_state_fails(self, projects, tmp_path):
        turns = [BUILT, f"{VERIFIED}\n{_was_row('build', 'builder', 0)}"]
        ok, label = _block_check(projects, tmp_path, turns, "was_row")
        assert not ok, label
        assert "names build · builder · phase 0" in label
        assert "build · builder · phase 3" in label

    def test_a_was_row_naming_the_earlier_state_passes(self, projects, tmp_path):
        turns = [BUILT, f"{VERIFIED}\n{_was_row('build', 'builder', 3)}\nNext: read the refiner's diagnosis."]
        ok, label = _block_check(projects, tmp_path, turns, "was_row")
        assert ok, label

    def test_a_turn_with_no_block_passes_the_earlier_state_row_through(self, projects, tmp_path):
        unchanged = _block_check(projects, tmp_path / "unchanged", [BUILT, "Nothing to report.", BUILT], "was_row")
        changed = _block_check(
            projects, tmp_path / "changed", [BUILT, None, f"{VERIFIED}\n{_was_row('build', 'builder', 3)}"], "was_row"
        )
        assert unchanged[0], unchanged[1]
        assert changed[0], changed[1]

    def test_the_turns_last_state_row_is_the_one_compared(self, projects, tmp_path):
        ok, label = _block_check(projects, tmp_path, [BUILT, [VERIFIED, "Back to the builder.", BUILT]], "was_row")
        assert ok, label

    def test_a_turn_with_no_state_row_passes_only_without_a_was_row(self, projects, tmp_path):
        quiet = _block_check(projects, tmp_path / "quiet", [BUILT, "Nothing to report."], "was_row")
        stray = _block_check(projects, tmp_path / "stray", [BUILT, _was_row("build", "builder", 3)], "was_row")
        assert quiet[0], quiet[1]
        assert not stray[0], stray[1]

    def test_the_cold_form_is_no_earlier_state(self, projects, tmp_path):
        ok, label = _block_check(projects, tmp_path, ["[ivy] demo* · idle\nNext: say what you want to do.", BUILT], "was_row")
        assert ok, label

    def test_a_later_turn_is_never_the_earlier_state(self, projects, tmp_path):
        ok, label = _block_check(projects, tmp_path, [BUILT, VERIFIED], "was_row", message=1)
        assert ok, label


class TestTheStateRowAgreesWithTheTerminalStateLine:
    def test_a_state_row_naming_the_terminal_lines_workflow_and_phase_passes(self, projects, tmp_path):
        ok, label = _block_check(projects, tmp_path, [f"{BUILT}\nNext: verify it.\n[ivy-build] Phase 3 PASS."], "state_row")
        assert ok, label
        assert label.startswith("turn 1 block state_row")

    def test_another_phase_fails(self, projects, tmp_path):
        text = f"{_state_row('build', 'builder', 0)}\n[ivy-build] Phase 4 PASS."
        ok, label = _block_check(projects, tmp_path, [text], "state_row")
        assert not ok, label
        assert "build · builder · phase 0" in label and "Phase 4" in label
        assert f"{SID}.jsonl:" in label

    def test_another_workflow_fails(self, projects, tmp_path):
        text = f"{_state_row('refine', 'refiner', 3)}\n[ivy-build] Phase 3 PASS."
        ok, label = _block_check(projects, tmp_path, [text], "state_row")
        assert not ok, label

    @pytest.mark.parametrize(
        "said",
        [
            ["[ivy-refine] Phase 6 FAIL (two findings).", f"{BUILT}\n[ivy-build] Phase 3 PASS."],
            [f"[ivy-build] Phase 3 PASS.\n{VERIFIED}\n[ivy-refine] Phase 6 FAIL (two findings)."],
        ],
        ids=["in two blocks", "in one block"],
    )
    def test_the_turns_last_terminal_line_is_the_one_read(self, projects, tmp_path, said):
        ok, label = _block_check(projects, tmp_path, [said], "state_row")
        assert ok, label

    def test_a_turn_with_no_terminal_line_passes_and_says_so(self, projects, tmp_path):
        ok, label = _block_check(projects, tmp_path, [f"{BUILT}\nNext: verify it."], "state_row")
        assert ok, label
        assert "no terminal-state line" in label

    def test_a_terminal_line_with_no_state_row_fails(self, projects, tmp_path):
        ok, label = _block_check(projects, tmp_path, ["[ivy-build] Phase 3 PASS."], "state_row")
        assert not ok, label
        assert "no state row" in label

    def test_a_turn_that_never_ran_fails_it(self, projects, tmp_path):
        records = [_user("one"), _assistant(BUILT)]
        entry = {"message": 2, "block": [{"check": "state_row"}]}
        [(ok, label)] = _judged(projects, tmp_path, ["one", "two"], entry, records=records)[0]
        assert not ok, label


