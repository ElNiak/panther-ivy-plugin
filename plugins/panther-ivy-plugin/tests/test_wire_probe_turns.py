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


