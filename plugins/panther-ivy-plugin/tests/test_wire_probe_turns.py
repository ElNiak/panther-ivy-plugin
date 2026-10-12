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

import argparse
import importlib.util
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "scripts" / "probe" / "wire-probe.py"
PARENT = PLUGIN_ROOT / "tests" / "fixtures" / "wire_probe" / "parent_turns.jsonl"
PROBE = PLUGIN_ROOT / "scripts" / "probe"
if str(PROBE) not in sys.path:
    sys.path.insert(0, str(PROBE))

from wire_probe import judge  # noqa: E402

SID = "11111111-2222-3333-4444-555555555555"
READY = "Reply with the single word READY and call no tool."
STATUS = "/demo status"
PROSE = "check that the demo model is correct"
STOP = "/demo stop"
MESSAGES = [READY, STATUS, PROSE, STOP]


def _load():
    spec = importlib.util.spec_from_file_location("wire_probe", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def wp(tmp_path, monkeypatch):
    mod = _load()
    # Transcripts are located under ~/.claude/projects; keep the test's under tmp_path.
    monkeypatch.setattr(mod, "PROJECTS_DIR", tmp_path / "projects")
    return mod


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
    def test_each_sent_message_has_a_turn_at_its_own_row(self, wp, tmp_path):
        checks, _ = _judged(
            wp,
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

    def test_a_typed_line_is_matched_by_its_command_args(self, wp, tmp_path):
        # Both typed rows name the same command; only the arguments tell them apart.
        [(ok, label)] = _turn_checks(wp, tmp_path, {"message": 1, "says": [{"regex": r"^Stopped\."}]}, messages=[STOP])
        assert ok, label
        assert label.endswith(f"found at {SID}.jsonl:39")

    def test_a_skill_body_starts_no_turn(self, wp, tmp_path):
        # The body row sits between the skill's load and the sentence that follows it.
        [(ok, label)] = _turn_checks(wp, tmp_path, {"message": 3, "says": [{"contains": "→ /demo refine demo"}]})
        assert ok, label
        assert label.endswith(f"found at {SID}.jsonl:26")

    def test_a_reply_to_a_peer_is_in_no_case_turn(self, wp, tmp_path):
        checks = _turn_checks(
            wp,
            tmp_path,
            {"message": 2, "says": [{"regex": r"\*\*No workflow is active\.\*\*$"}]},
            *({"message": n, "lacks": [{"contains": "Was:"}]} for n in range(1, 5)),
        )
        assert all(ok for ok, _ in checks), checks
        assert checks[0][1].endswith(f"found at {SID}.jsonl:13")

    def test_a_thinking_block_is_not_what_the_session_said(self, wp, tmp_path):
        [(ok, label)] = _turn_checks(wp, tmp_path, {"message": 3, "lacks": [{"contains": "/demo build"}]})
        assert ok, label

    def test_a_turn_keeps_its_tool_calls_in_order_with_their_input(self, wp, tmp_path):
        agent = {"tool": "Agent", "input": {"subagent_type": "^demo-plugin:demo-refiner-agent$"}, "max": 1}
        checks = _turn_checks(
            wp,
            tmp_path,
            {"message": 3, "calls": [{"tool": "Skill", "max": 1}, {"tool": "demo_workspace", "max": 1}, agent]},
        )
        assert all(ok for ok, _ in checks), checks
        assert [label.rsplit(":", 1)[-1] for _, label in checks] == ["23", "27", "31"]

    def test_a_message_with_no_row_is_missing_and_not_guessed(self, wp, tmp_path):
        never = "a line the session never received"
        checks = _turn_checks(
            wp,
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

    def test_a_local_command_and_what_the_cli_writes_around_it_start_no_other_turn(self, wp, tmp_path):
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
            wp,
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
    def test_a_peer_message_that_took_a_turn_is_named_with_its_line(self, wp, tmp_path):
        _, not_sent = _judged(wp, tmp_path, MESSAGES)
        own = [entry for entry in not_sent if entry["form"] == "own turn"]
        assert [entry["line"] for entry in own] == [16]
        assert "peer-one" in own[0]["text"]

    def test_a_peer_message_delivered_inside_a_turn_is_named_too(self, wp, tmp_path):
        _, not_sent = _judged(wp, tmp_path, MESSAGES)
        inside = [entry for entry in not_sent if entry["form"] == "inside a turn"]
        assert [entry["line"] for entry in inside] == [30]
        assert "peer-two" in inside[0]["text"]

    def test_nothing_the_case_sent_is_named(self, wp, tmp_path):
        _, not_sent = _judged(wp, tmp_path, MESSAGES)
        assert len(not_sent) == 2

    def test_the_seed_prompt_is_the_harnesss_own_and_is_not_named(self, wp, tmp_path):
        records = [_user("plant the seed"), _assistant("planted"), _user("first"), _assistant("one")]
        checks, not_sent = _judged(
            wp,
            tmp_path,
            ["first"],
            {"message": 1, "says": [{"regex": "^one$"}]},
            records=records,
            seed="plant the seed",
        )
        assert not_sent == []
        assert checks == [(True, f"turn 1 says /^one$/: found at {SID}.jsonl:4")]

    def test_a_typed_row_nobody_can_account_for_is_named_as_unrecognised(self, wp, tmp_path):
        records = [_user("first"), _assistant("one"), _user("who typed this?"), _assistant("two")]
        checks, not_sent = _judged(
            wp,
            tmp_path,
            ["first"],
            {"message": 1, "says": [{"regex": "^one$"}], "lacks": [{"contains": "two"}]},
            records=records,
        )
        assert [(e["line"], e["form"]) for e in not_sent] == [(3, "unrecognised")]
        # Its reply is not the first message's.
        assert [ok for ok, _ in checks] == [True, True], checks


# ------------------------------------------------------------------------- the run record


def _spec(tmp_path: Path, **over) -> dict:
    spec = {
        "tokens": ["probe-token"],
        "expect": {"delivery": "none"},
        "plugin_dir": str(PLUGIN_ROOT),
        "cwd": str(tmp_path),
        "max_turns": 3,
    }
    spec.update(over)
    return spec


class _ExitsZero:
    """A session whose every ``claude`` process writes nothing and exits 0."""

    def open(self, argv, *, cwd, env, stream, stderr, driven):
        stream.write_text("")
        stderr.write_text("")
        return self

    def say(self, message, *, within=480):
        return True

    def close(self, *, timeout):
        return 0

    def abort(self):
        pass


class TestTheRunRecordKeepsWhatItSent:
    def test_the_sent_lines_are_recorded_without_the_harnesss_own_directives(self, wp, tmp_path):
        out = tmp_path / "run"
        spec = _spec(tmp_path, messages=["first", "SLEEP:0", "KILL:mcp", "ARM", "second {sid}"])
        wp.run_case(spec, out, timeout=5, dry_run=True)
        meta = json.loads((out / "run.json").read_text())
        assert meta["messages"] == ["first", f"second {meta['session_id']}"]

    def test_a_prompt_is_the_one_message_of_its_case(self, wp, tmp_path):
        out = tmp_path / "run"
        wp.run_case(_spec(tmp_path, prompt="only this"), out, timeout=5, dry_run=True)
        assert json.loads((out / "run.json").read_text())["messages"] == ["only this"]

    def test_a_two_phase_run_records_the_seed_prompt_it_also_sent(self, wp, tmp_path):
        # run_case removes scratch's PARENT when it is done, as it does under the temp root.
        scratch = tmp_path / "probe-tmp" / "scratch"
        scratch.mkdir(parents=True)
        spec = _spec(
            tmp_path,
            prompt="then this",
            seed={"prompt": "plant it in {scratch} for {sid}"},
            scratch_dir=str(scratch),
        )
        out = tmp_path / "run"
        wp.run_case(spec, out, timeout=5, dry_run=False, session=_ExitsZero())
        meta = json.loads((out / "run.json").read_text())
        assert meta["seed_message"] == f"plant it in {scratch} for {meta['session_id']}"
        assert meta["messages"] == ["then this"]


# -------------------------------------------------------------------------------- the score


def _saved_run(wp, tmp_path: Path, messages: list[str] | None) -> Path:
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
    target = wp.PROJECTS_DIR / escaped / f"{SID}.jsonl"
    target.parent.mkdir(parents=True)
    shutil.copyfile(PARENT, target)
    return out


class TestTheScoreNamesInputTheCaseDidNotSend:
    def test_both_forms_are_printed_with_the_transcript_line(self, wp, tmp_path, capsys):
        code = wp.score_run(_saved_run(wp, tmp_path, MESSAGES))
        printed = capsys.readouterr().out
        assert f"{SID}.jsonl:16 (own turn)" in printed
        assert f"{SID}.jsonl:30 (inside a turn)" in printed
        assert code == wp.EXIT_PASS, "input the case did not send is reported, never judged"

    def test_the_verdict_file_keeps_them(self, wp, tmp_path):
        out = _saved_run(wp, tmp_path, MESSAGES)
        wp.score_run(out)
        kept = json.loads((out / "verdict.json").read_text())["not_sent_by_case"]
        assert [(e["line"], e["form"]) for e in kept] == [(16, "own turn"), (30, "inside a turn")]

    def test_the_seed_prompt_the_run_recorded_is_not_named(self, wp, tmp_path, capsys):
        out = _saved_run(wp, tmp_path, ["first"])
        meta = json.loads((out / "run.json").read_text())
        meta["seed_message"] = "plant the seed"
        (out / "run.json").write_text(json.dumps(meta))
        transcript = wp.PROJECTS_DIR / re.sub(r"[/.]", "-", meta["cwd"]) / f"{SID}.jsonl"
        _write(transcript, [_user("plant the seed"), _assistant("planted"), _user("first"), _assistant("one")])
        wp.score_run(out)
        assert "not sent" not in capsys.readouterr().out
        assert json.loads((out / "verdict.json").read_text())["not_sent_by_case"] == []

    def test_a_run_recorded_without_its_messages_scores_as_it_always_did(self, wp, tmp_path, capsys):
        out = _saved_run(wp, tmp_path, None)
        code = wp.score_run(out)
        assert "not sent" not in capsys.readouterr().out
        assert "not_sent_by_case" not in json.loads((out / "verdict.json").read_text())
        assert code == wp.EXIT_PASS


# ------------------------------------------------------------------------ per-turn checks


def _judged(
    wp,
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
    out = _saved_run(wp, tmp_path, messages)
    meta = json.loads((out / "run.json").read_text())
    meta["expect"] = {"delivery": "none", "turns": list(entries)}
    if seed is not None:
        meta["seed_message"] = seed
    (out / "run.json").write_text(json.dumps(meta))
    if records is not None:
        _write(wp.PROJECTS_DIR / re.sub(r"[/.]", "-", meta["cwd"]) / f"{SID}.jsonl", records)
    judge(out, projects=wp.PROJECTS_DIR)
    verdict = json.loads((out / "verdict.json").read_text())
    return [(ok, label) for ok, label in verdict["checks"]], verdict.get("not_sent_by_case")


def _turn_checks(wp, tmp_path: Path, *entries: dict, messages: list[str] | None = MESSAGES):
    """Run ``expect.turns`` against the fixture and return ``(ok, label)`` per item."""
    return _judged(wp, tmp_path, messages, *entries)[0]


ARROW = {"regex": r"^→ /demo refine demo\b", "before_first_tool_call": True}


class TestWhatATurnSaid:
    def test_a_regex_the_turn_matches_passes_and_cites_the_line(self, wp, tmp_path):
        [(ok, label)] = _turn_checks(wp, tmp_path, {"message": 3, "says": [{"regex": r"^\[demo-refine\] demo: PASS$"}]})
        assert ok, label
        assert f"{SID}.jsonl:34" in label

    def test_a_regex_the_turn_does_not_match_fails(self, wp, tmp_path):
        [(ok, label)] = _turn_checks(wp, tmp_path, {"message": 3, "says": [{"regex": r"demo: FAIL"}]})
        assert not ok
        assert "turn 3" in label and "not found" in label

    def test_contains_is_a_literal_read_in_the_decoded_text(self, wp, tmp_path):
        [(ok, label)] = _turn_checks(wp, tmp_path, {"message": 3, "says": [{"contains": '(say "no" to change it)'}]})
        assert ok, label

    def test_text_after_the_first_tool_call_is_not_before_it(self, wp, tmp_path):
        proposal = {"regex": r"^→ /demo review demo$"}
        anywhere, early = _turn_checks(
            wp,
            tmp_path,
            {"message": 3, "says": [proposal, {**proposal, "before_first_tool_call": True, "ignore_tools": ["Skill"]}]},
        )
        assert anywhere[0], anywhere[1]
        assert not early[0], early[1]

    def test_a_call_the_case_names_does_not_count_as_the_first_tool_call(self, wp, tmp_path):
        counted, ignored = _turn_checks(
            wp, tmp_path, {"message": 3, "says": [ARROW, {**ARROW, "ignore_tools": ["Skill"]}]}
        )
        # The session loads the skill, and only then can it write the line the skill teaches.
        assert not counted[0], counted[1]
        assert ignored[0], ignored[1]

    def test_a_thinking_block_is_never_searched(self, wp, tmp_path):
        [(ok, label)] = _turn_checks(wp, tmp_path, {"message": 3, "says": [{"regex": r"/demo build"}]})
        assert not ok, label


class TestWhatATurnDidNotSay:
    def test_a_reply_to_a_peer_cannot_fail_a_case_turn(self, wp, tmp_path):
        results = _turn_checks(
            wp, tmp_path, *({"message": n, "lacks": [{"regex": r"\bWas:"}]} for n in (1, 2, 3, 4))
        )
        assert all(ok for ok, _ in results), results

    def test_text_the_turn_holds_fails_and_cites_the_line(self, wp, tmp_path):
        [(ok, label)] = _turn_checks(wp, tmp_path, {"message": 3, "lacks": [{"contains": "→ /demo review"}]})
        assert not ok
        assert f"{SID}.jsonl:34" in label

    def test_lacks_can_be_limited_to_what_came_before_the_first_tool_call(self, wp, tmp_path):
        item = {"contains": "→ /demo review", "before_first_tool_call": True}
        [(ok, label)] = _turn_checks(wp, tmp_path, {"message": 3, "lacks": [item]})
        assert ok, label


class TestATurnThatNeverRan:
    def test_a_message_with_no_row_fails_what_it_should_have_said(self, wp, tmp_path):
        messages = MESSAGES + ["a line the session never received"]
        [(ok, label)] = _turn_checks(wp, tmp_path, {"message": 5, "says": [{"contains": "x"}]}, messages=messages)
        assert not ok
        assert "message 5" in label and "no row" in label

    def test_it_cannot_prove_an_absence_either(self, wp, tmp_path):
        messages = MESSAGES + ["a line the session never received"]
        [(ok, label)] = _turn_checks(wp, tmp_path, {"message": 5, "lacks": [{"contains": "x"}]}, messages=messages)
        assert not ok, label

    def test_a_run_record_without_its_messages_fails_every_item(self, wp, tmp_path):
        results = _turn_checks(
            wp, tmp_path, {"message": 1, "says": [{"contains": "READY"}], "lacks": [{"contains": "x"}]}, messages=None
        )
        assert [ok for ok, _ in results] == [False, False]
        assert all("no messages" in label for _, label in results)


class TestWhatATurnCalled:
    def test_a_dispatch_is_counted_by_its_subagent_type(self, wp, tmp_path):
        entry = {"message": 3, "calls": [{"tool": "Agent", "input": {"subagent_type": r"demo-refiner-agent$"}}]}
        [(ok, label)] = _turn_checks(wp, tmp_path, entry)
        assert ok, label
        assert f"{SID}.jsonl:31" in label

    def test_another_specialist_is_not_that_dispatch(self, wp, tmp_path):
        entry = {"message": 3, "calls": [{"tool": "Agent", "input": {"subagent_type": r"demo-builder-agent$"}}]}
        [(ok, label)] = _turn_checks(wp, tmp_path, entry)
        assert not ok
        assert "0 call(s)" in label

    def test_an_mcp_tool_is_named_by_its_own_name(self, wp, tmp_path):
        entry = {"message": 3, "calls": [{"tool": "demo_workspace", "input": {"action": "^set$", "group": "^demo$"}}]}
        [(ok, label)] = _turn_checks(wp, tmp_path, entry)
        assert ok, label

    def test_a_call_belongs_to_the_turn_it_was_made_in(self, wp, tmp_path):
        [(ok, label)] = _turn_checks(wp, tmp_path, {"message": 2, "calls": [{"tool": "demo_workspace"}]})
        assert not ok, label

    def test_max_zero_asserts_that_no_such_call_was_made(self, wp, tmp_path):
        none_made, one_made = _turn_checks(
            wp,
            tmp_path,
            {"message": 2, "calls": [{"tool": "Agent", "min": 0, "max": 0}]},
            {"message": 3, "calls": [{"tool": "Agent", "min": 0, "max": 0}]},
        )
        assert none_made[0], none_made[1]
        assert not one_made[0], one_made[1]


# ----------------------------------------------------------------- a case scored by its checks


def _scored_by_checks(wp, tmp_path: Path, turns: list[dict], subtype: str = "success") -> Path:
    out = _saved_run(wp, tmp_path, MESSAGES)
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
    def test_every_check_passing_is_a_pass_with_no_token_and_no_delivery(self, wp, tmp_path, capsys):
        out = _scored_by_checks(wp, tmp_path, [{"message": 1, "says": [{"regex": "^READY$"}]}])
        assert wp.score_run(out) == wp.EXIT_PASS
        assert "VERDICT PASS  scored_by=checks" in capsys.readouterr().out

    def test_a_failed_check_is_a_fail_named_for_what_it_is(self, wp, tmp_path):
        out = _scored_by_checks(wp, tmp_path, [{"message": 1, "says": [{"regex": "^NOT READY$"}]}])
        assert wp.score_run(out) == wp.EXIT_FAIL
        assert json.loads((out / "verdict.json").read_text())["verdict"] == "FAIL (a check failed)"

    def test_the_turn_cap_is_still_no_verdict(self, wp, tmp_path):
        out = _scored_by_checks(wp, tmp_path, [{"message": 1, "says": [{"regex": "^READY$"}]}], subtype="error_max_turns")
        assert wp.score_run(out) == wp.EXIT_INCONCLUSIVE

    def test_a_case_scored_by_delivery_may_add_turn_checks(self, wp, tmp_path):
        out = _saved_run(wp, tmp_path, MESSAGES)
        meta = json.loads((out / "run.json").read_text())
        meta["expect"] = {"delivery": "none", "turns": [{"message": 1, "says": [{"regex": "^NOT READY$"}]}]}
        (out / "run.json").write_text(json.dumps(meta))
        assert wp.score_run(out) == wp.EXIT_FAIL


#: The ``run`` subcommand's options, each ``None`` when the command line leaves it out.
_RUN_OPTIONS = (
    "prompt",
    "prompt_file",
    "messages",
    "token",
    "expect_event",
    "expect_hook",
    "expect_delivery",
    "allowed_tools",
    "max_turns",
    "plugin_dir",
    "env",
)


def _resolve(wp, tmp_path: Path, monkeypatch, case: dict, **args) -> dict:
    cases = tmp_path / "cases"
    cases.mkdir(exist_ok=True)
    (cases / "probe.json").write_text(json.dumps(case))
    monkeypatch.setattr(wp, "CASES_DIR", cases)
    namespace = {**dict.fromkeys(_RUN_OPTIONS), "case": "probe", "cwd": str(tmp_path), **args}
    return wp._resolve_spec(argparse.Namespace(**namespace))


SAYS_READY = [{"message": 1, "says": [{"regex": "^READY$"}]}]


class TestACaseScoredByItsChecksIsResolved:
    def test_it_needs_no_token(self, wp, tmp_path, monkeypatch):
        case = {"prompt": "go", "expect": {"scored_by": "checks", "turns": SAYS_READY}}
        spec = _resolve(wp, tmp_path, monkeypatch, case)
        assert spec["tokens"] == []
        assert "delivery" not in spec["expect"]

    def test_a_case_scored_by_delivery_still_needs_one(self, wp, tmp_path, monkeypatch):
        with pytest.raises(SystemExit, match="VOID.*token"):
            _resolve(wp, tmp_path, monkeypatch, {"prompt": "go", "expect": {"turns": SAYS_READY}})

    def test_it_is_refused_when_it_asserts_nothing(self, wp, tmp_path, monkeypatch):
        with pytest.raises(SystemExit, match="VOID.*no check"):
            _resolve(wp, tmp_path, monkeypatch, {"prompt": "go", "expect": {"scored_by": "checks"}})

    def test_it_is_refused_when_it_names_a_delivery_too(self, wp, tmp_path, monkeypatch):
        case = {"prompt": "go", "expect": {"scored_by": "checks", "delivery": "parent", "turns": SAYS_READY}}
        with pytest.raises(SystemExit, match="VOID.*delivery"):
            _resolve(wp, tmp_path, monkeypatch, case)

    def test_a_delivery_given_on_the_command_line_is_refused_the_same_way(self, wp, tmp_path, monkeypatch):
        case = {"prompt": "go", "expect": {"scored_by": "checks", "turns": SAYS_READY}}
        with pytest.raises(SystemExit, match="VOID.*delivery"):
            _resolve(wp, tmp_path, monkeypatch, case, expect_delivery="none")

    def test_an_unknown_way_of_scoring_is_refused(self, wp, tmp_path, monkeypatch):
        case = {"prompt": "go", "tokens": ["t"], "expect": {"scored_by": "vibes"}}
        with pytest.raises(SystemExit, match="VOID.*scored_by"):
            _resolve(wp, tmp_path, monkeypatch, case)

    @pytest.mark.parametrize(
        "item",
        [{"regex": "("}, {"regex": "a", "contains": "a"}, {}],
        ids=["a regex that does not compile", "both a regex and a literal", "neither"],
    )
    def test_a_malformed_text_item_is_refused_before_anything_is_launched(self, wp, tmp_path, monkeypatch, item):
        case = {"prompt": "go", "expect": {"scored_by": "checks", "turns": [{"message": 1, "says": [item]}]}}
        with pytest.raises(SystemExit, match="VOID.*turns"):
            _resolve(wp, tmp_path, monkeypatch, case)

    def test_a_turn_entry_must_name_its_message(self, wp, tmp_path, monkeypatch):
        case = {"prompt": "go", "expect": {"scored_by": "checks", "turns": [{"says": [{"contains": "x"}]}]}}
        with pytest.raises(SystemExit, match="VOID.*message"):
            _resolve(wp, tmp_path, monkeypatch, case)


class TestEveryShippedCaseStillResolves:
    def test_each_case_file_resolves_to_one_way_of_scoring(self, wp, tmp_path):
        names = sorted(path.stem for path in wp.CASES_DIR.glob("*.json"))
        assert names, "no case file was found"
        for name in names:
            namespace = {**dict.fromkeys(_RUN_OPTIONS), "case": name, "cwd": str(tmp_path)}
            spec = wp._resolve_spec(argparse.Namespace(**namespace))
            if spec["expect"].get("scored_by") == "checks":
                # Its verdict is its checks: it names no delivery, and it may carry no token.
                assert "delivery" not in spec["expect"], name
            else:
                assert spec["expect"]["delivery"] in ("parent", "subagent", "none", "any"), name
                assert spec["tokens"], name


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
    def test_the_branch_the_turn_took_passes_the_entry_and_is_named(self, wp, tmp_path):
        [(ok, label)] = _turn_checks(wp, tmp_path, {"message": 3, "any_of": [ASKED, DISPATCHED]})
        assert ok, label
        assert label.startswith('turn 3 any_of: branch "dispatched" passed')
        assert f"{SID}.jsonl:31" in label

    def test_an_entry_no_branch_passes_fails_and_names_each_branch(self, wp, tmp_path):
        [(ok, label)] = _turn_checks(wp, tmp_path, {"message": 2, "any_of": [DISPATCHED, ASKED]})
        assert not ok
        assert label.startswith("turn 2 any_of: no branch passed")
        assert 'branch "dispatched": turn 2 calls Agent' in label
        assert 'branch "asked": turn 2 says \'accept or fix\': not found' in label

    def test_every_item_of_a_branch_must_pass(self, wp, tmp_path):
        half = {"name": "half", "says": [{"regex": "demo: FAIL"}], "calls": DISPATCHED["calls"]}
        [(ok, label)] = _turn_checks(wp, tmp_path, {"message": 3, "any_of": [half]})
        assert not ok, label

    def test_a_branch_with_no_name_is_named_by_its_position(self, wp, tmp_path):
        unnamed = {"calls": DISPATCHED["calls"]}
        [(ok, label)] = _turn_checks(wp, tmp_path, {"message": 3, "any_of": [ASKED, unnamed]})
        assert ok, label
        assert 'branch "2" passed' in label

    def test_a_turn_that_never_ran_fails_every_branch(self, wp, tmp_path):
        [(ok, label)] = _turn_checks(wp, tmp_path, {"message": 9, "any_of": [DISPATCHED, ASKED]})
        assert not ok
        assert "message 9 has no row in the transcript" in label

    def test_it_sits_beside_ordinary_entries_in_their_order(self, wp, tmp_path):
        results = _turn_checks(
            wp,
            tmp_path,
            {"message": 2, "calls": [{"tool": "Agent", "min": 0, "max": 0}]},
            {"message": 3, "any_of": [ASKED, DISPATCHED]},
        )
        assert [ok for ok, _ in results] == [True, True]
        assert results[1][1].startswith("turn 3 any_of")


class TestAnEitherOrEntryIsCheckedBeforeLaunch:
    def _case(self, entry: dict) -> dict:
        return {"prompt": "go", "expect": {"scored_by": "checks", "turns": [entry]}}

    def test_a_well_formed_entry_resolves(self, wp, tmp_path, monkeypatch):
        spec = _resolve(wp, tmp_path, monkeypatch, self._case({"message": 1, "any_of": [DISPATCHED, ASKED]}))
        assert spec["expect"]["turns"][0]["any_of"][0]["name"] == "dispatched"

    @pytest.mark.parametrize(
        "any_of",
        [[], "dispatched", [{"name": "empty"}], [{"says": [{"regex": "("}]}]],
        ids=["no branch", "not a list", "a branch with no item", "a regex that does not compile"],
    )
    def test_a_malformed_entry_is_refused(self, wp, tmp_path, monkeypatch, any_of):
        with pytest.raises(SystemExit, match=r"VOID.*turns\[1\]"):
            _resolve(wp, tmp_path, monkeypatch, self._case({"message": 1, "any_of": any_of}))

    def test_an_entry_holds_its_branches_or_its_own_items_not_both(self, wp, tmp_path, monkeypatch):
        entry = {"message": 1, "any_of": [DISPATCHED], "says": [{"contains": "x"}]}
        with pytest.raises(SystemExit, match="VOID.*any_of"):
            _resolve(wp, tmp_path, monkeypatch, self._case(entry))
