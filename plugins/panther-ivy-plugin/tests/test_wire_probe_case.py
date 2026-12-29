"""A Probe case is loaded, and refused, before anything is written.

``wire_probe.load`` reads a case, applies the command line's overrides and the defaults, and
refuses a case whose expectations cannot be scored or whose ``SLEEP:`` line gives no number of
seconds. ``wire_probe.stage`` places it under a run directory and refuses every case that can be
refused without launching: a retired variable, a tree copy it cannot make, an ARM line and block
that do not pair, an arm path that leaves its base or an executable nothing creates, a KILL line it
cannot honour, an unreadable plugin manifest, a manifest check with no YAML reader. Neither creates
a directory or writes a file.

The last class runs the script as an operator does, in a child process, from a copy of
``scripts/probe/`` with a stub ``claude`` first on ``PATH``: a refused case exits 2 with its reason
and leaves no run directory, no scratch tree, and no launch.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests._stand_in_claude import search_path, write_claude

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
PROBE = PLUGIN_ROOT / "scripts" / "probe"
CASES = PROBE / "cases"
if str(PROBE) not in sys.path:
    sys.path.insert(0, str(PROBE))

from wire_probe import Case, CaseRefused, Roots, load, plan_copies, stage  # noqa: E402
from wire_probe._case_format import CASE_KEYS  # noqa: E402

pytestmark = pytest.mark.unit

PLUGIN_NAME = json.loads((PLUGIN_ROOT / ".claude-plugin" / "plugin.json").read_text())["name"]
IN_SCRATCH = "{scratch}/protocol-testing/demo/demo1_requirements.yaml"
READY_LINE = r"\[demo-indexing\] MCP server ready\. Model: ready\."
SAYS_READY = [{"message": 1, "says": [{"regex": "^READY$"}]}]
DISPATCHED = {
    "name": "dispatched",
    "calls": [{"tool": "Agent", "input": {"subagent_type": r"demo-refiner-agent$"}}],
}
ASKED = {
    "name": "asked",
    "says": [{"contains": "accept or fix"}],
    "calls": [{"tool": "Agent", "min": 0, "max": 0}],
}


def _roots(tmp_path: Path, **changes) -> Roots:
    live = tmp_path / "live"
    live.mkdir(exist_ok=True)
    fields = {"plugin": PLUGIN_ROOT, "cwd": live, "launch": tmp_path, "temp": tmp_path / "temp"}
    return Roots(**{**fields, **changes})


def _load(tmp_path: Path, case: dict, **overrides) -> Case:
    """Load ``case`` from a file, as ``--case`` does."""
    cases = tmp_path / "cases"
    cases.mkdir(exist_ok=True)
    path = cases / "probe.json"
    path.write_text(json.dumps(case))
    return load(path, overrides=overrides, roots=_roots(tmp_path))


def _stage(tmp_path: Path, case: dict, **roots) -> None:
    stage(load(case, roots=_roots(tmp_path, **roots)), tmp_path / "run", roots=_roots(tmp_path, **roots))


# ------------------------------------------------------------------------------------- loading


class TestACaseIsLoaded:
    def test_overrides_replace_or_merge_and_the_defaults_fill_the_rest(self, tmp_path):
        case = {"prompt": "from the case", "tokens": ["t"], "env": {"A": "1"}, "cwd": "{scratch}"}
        loaded = _load(tmp_path, case, prompt="from the command line", env={"B": "2"},
                       expect={"delivery": "none"})
        spec = loaded.as_spec()
        assert loaded.name == "probe" and spec["case_name"] == "probe"
        assert spec["prompt"] == "from the command line"
        assert spec["env"] == {"A": "1", "B": "2"}
        assert spec["expect"] == {"delivery": "none"}
        assert spec["max_turns"] == 12
        assert spec["plugin_dir"] == str(PLUGIN_ROOT.resolve())
        assert spec["cwd"] == str((tmp_path / "live").resolve())
        assert spec["case_cwd"] == "{scratch}"

    def test_a_case_scored_by_delivery_gets_the_parent_by_default(self, tmp_path):
        assert _load(tmp_path, {"prompt": "go", "tokens": ["t"]}).get("expect")["delivery"] == "parent"

    def test_the_loaded_case_is_read_only_and_its_spec_a_fresh_copy(self, tmp_path):
        loaded = _load(tmp_path, {"prompt": "go", "tokens": ["t"]})
        with pytest.raises(TypeError):
            loaded.fields["prompt"] = "changed"  # type: ignore[index]
        assert loaded.get("tokens") == ("t",)
        spec = loaded.as_spec()
        spec["tokens"].append("u")
        assert loaded.as_spec()["tokens"] == ["t"]

    def test_a_missing_case_file_is_refused(self, tmp_path):
        with pytest.raises(CaseRefused, match="VOID: no case file"):
            load(tmp_path / "no-such-case.json", roots=_roots(tmp_path))

    def test_a_case_file_that_is_not_json_is_refused(self, tmp_path):
        bad = tmp_path / "bad.json"
        bad.write_text("{")
        with pytest.raises(CaseRefused, match="VOID: case .* is not valid JSON"):
            load(bad, roots=_roots(tmp_path))

    def test_a_case_with_no_prompt_is_refused(self, tmp_path):
        with pytest.raises(CaseRefused, match="VOID: a prompt"):
            load(None, overrides={"tokens": ["t"]}, roots=_roots(tmp_path))


class TestACaseScoredByItsChecksIsResolved:
    def test_it_needs_no_token(self, tmp_path):
        spec = _load(tmp_path, {"prompt": "go", "expect": {"scored_by": "checks", "turns": SAYS_READY}}).as_spec()
        assert spec["tokens"] == []
        assert "delivery" not in spec["expect"]

    def test_a_case_scored_by_delivery_still_needs_one(self, tmp_path):
        with pytest.raises(CaseRefused, match="VOID.*token"):
            _load(tmp_path, {"prompt": "go", "expect": {"turns": SAYS_READY}})

    def test_it_is_refused_when_it_asserts_nothing(self, tmp_path):
        with pytest.raises(CaseRefused, match="VOID.*no check"):
            _load(tmp_path, {"prompt": "go", "expect": {"scored_by": "checks"}})

    def test_it_is_refused_when_it_names_a_delivery_too(self, tmp_path):
        case = {"prompt": "go", "expect": {"scored_by": "checks", "delivery": "parent", "turns": SAYS_READY}}
        with pytest.raises(CaseRefused, match="VOID.*delivery"):
            _load(tmp_path, case)

    def test_a_delivery_given_on_the_command_line_is_refused_the_same_way(self, tmp_path):
        case = {"prompt": "go", "expect": {"scored_by": "checks", "turns": SAYS_READY}}
        with pytest.raises(CaseRefused, match="VOID.*delivery"):
            _load(tmp_path, case, expect={"delivery": "none"})

    def test_an_unknown_way_of_scoring_is_refused(self, tmp_path):
        with pytest.raises(CaseRefused, match="VOID.*scored_by"):
            _load(tmp_path, {"prompt": "go", "tokens": ["t"], "expect": {"scored_by": "vibes"}})

    @pytest.mark.parametrize(
        "item",
        [{"regex": "("}, {"regex": "a", "contains": "a"}, {}],
        ids=["a regex that does not compile", "both a regex and a literal", "neither"],
    )
    def test_a_malformed_text_item_is_refused(self, tmp_path, item):
        case = {"prompt": "go", "expect": {"scored_by": "checks", "turns": [{"message": 1, "says": [item]}]}}
        with pytest.raises(CaseRefused, match="VOID.*turns"):
            _load(tmp_path, case)

    @pytest.mark.parametrize("key", ["hook_says", "hook_lacks"])
    @pytest.mark.parametrize(
        "item",
        [{"regex": "("}, {"regex": "a", "contains": "a"}, {}],
        ids=["a regex that does not compile", "both a regex and a literal", "neither"],
    )
    def test_a_malformed_hook_line_item_is_refused(self, tmp_path, key, item):
        # Workflow Navigation Landing 39: a hook's user line is read like the session's text.
        case = {"prompt": "go", "expect": {"scored_by": "checks", "turns": [{"message": 1, key: [item]}]}}
        with pytest.raises(CaseRefused, match="VOID.*turns"):
            _load(tmp_path, case)

    @pytest.mark.parametrize(
        "item",
        [{"check": "was"}, {}, {"check": "was_row", "before_first_tool_call": True}, "was_row"],
        ids=["an unknown check", "no check", "a key the check does not read", "not a mapping"],
    )
    def test_a_malformed_block_item_is_refused(self, tmp_path, item):
        case = {"prompt": "go", "expect": {"scored_by": "checks", "turns": [{"message": 1, "block": [item]}]}}
        with pytest.raises(CaseRefused, match=r"VOID: expect\.turns\[1\]\.block"):
            _load(tmp_path, case)

    def test_the_two_block_checks_load(self, tmp_path):
        block = [{"check": "was_row"}, {"check": "state_row"}]
        case = {"prompt": "go", "expect": {"scored_by": "checks", "turns": [{"message": 1, "block": block}]}}
        assert _load(tmp_path, case).as_spec()["expect"]["turns"][0]["block"] == block

    def test_a_turn_entry_must_name_its_message(self, tmp_path):
        case = {"prompt": "go", "expect": {"scored_by": "checks", "turns": [{"says": [{"contains": "x"}]}]}}
        with pytest.raises(CaseRefused, match="VOID.*message"):
            _load(tmp_path, case)


class TestAnEitherOrEntryIsCheckedAtLoad:
    def _case(self, entry: dict) -> dict:
        return {"prompt": "go", "expect": {"scored_by": "checks", "turns": [entry]}}

    def test_a_well_formed_entry_resolves(self, tmp_path):
        spec = _load(tmp_path, self._case({"message": 1, "any_of": [DISPATCHED, ASKED]})).as_spec()
        assert spec["expect"]["turns"][0]["any_of"][0]["name"] == "dispatched"

    @pytest.mark.parametrize(
        "any_of",
        [[], "dispatched", [{"name": "empty"}], [{"says": [{"regex": "("}]}]],
        ids=["no branch", "not a list", "a branch with no item", "a regex that does not compile"],
    )
    def test_a_malformed_entry_is_refused(self, tmp_path, any_of):
        with pytest.raises(CaseRefused, match=r"VOID.*turns\[1\]"):
            _load(tmp_path, self._case({"message": 1, "any_of": any_of}))

    def test_an_entry_holds_its_branches_or_its_own_items_not_both(self, tmp_path):
        entry = {"message": 1, "any_of": [DISPATCHED], "says": [{"contains": "x"}]}
        with pytest.raises(CaseRefused, match="VOID.*any_of"):
            _load(tmp_path, self._case(entry))


class TestAToolResultCheckIsResolved:
    def test_it_is_a_check_a_case_scored_by_its_checks_may_rest_on(self, tmp_path):
        case = {"prompt": "go", "expect": {"scored_by": "checks", "tool_results": [{"tool": "demo_state"}]}}
        assert _load(tmp_path, case).as_spec()["tokens"] == []

    @pytest.mark.parametrize(
        "entry",
        [{"contains": ["x"]}, {"tool": "t", "in": "elsewhere"}, {"tool": "t", "contains": "x"}, {"tool": "t", "contains": [1]}],
        ids=["no tool", "an unknown place", "a bare string for the list", "a list of something else"],
    )
    def test_a_malformed_entry_is_refused(self, tmp_path, entry):
        with pytest.raises(CaseRefused, match="VOID.*tool_results"):
            _load(tmp_path, {"prompt": "go", "expect": {"scored_by": "checks", "tool_results": [entry]}})


class TestReadinessInACaseFile:
    def test_a_well_formed_block_resolves(self, tmp_path):
        ready = {"servers": ["demo-tools"], "lines": [READY_LINE]}
        assert _load(tmp_path, {"prompt": "go", "tokens": ["t"], "expect": {"ready": ready}}).as_spec()["expect"]["ready"] == ready

    @pytest.mark.parametrize(
        "ready",
        [{"servers": "demo-tools"}, {"servers": [1]}, {"lines": ["("]}, {"lines": "x"}, ["demo-tools"]],
        ids=["a bare server name", "a server that is no name", "a regex that does not compile", "a bare regex", "no mapping"],
    )
    def test_a_malformed_block_is_refused(self, tmp_path, ready):
        with pytest.raises(CaseRefused, match="VOID.*expect.ready"):
            _load(tmp_path, {"prompt": "go", "tokens": ["t"], "expect": {"ready": ready}})

    def test_readiness_is_no_check_a_case_scored_by_its_checks_can_rest_on(self, tmp_path):
        case = {"prompt": "go", "expect": {"scored_by": "checks", "ready": {"servers": ["demo-tools"]}}}
        with pytest.raises(CaseRefused, match="VOID.*no check"):
            _load(tmp_path, case)


class TestAMalformedManifestKeyIsRefused:
    @pytest.mark.parametrize(
        "entry",
        [{"path": IN_SCRATCH}, {"key": "demo1:2.1"}, {"path": IN_SCRATCH, "key": 21}, "demo1:2.1"],
        ids=["no key", "no path", "a key that is no string", "a bare string"],
    )
    def test_at_load(self, tmp_path, entry):
        with pytest.raises(CaseRefused, match="VOID.*manifest_keys"):
            _load(tmp_path, {"prompt": "go", "tokens": ["t"], "setup": {"manifest_keys": [entry]}})


class TestAKeyTheHarnessDoesNotReadIsRefused:
    """A key nothing reads would run a case other than the one written, so it voids the case."""

    def test_an_unknown_top_level_key_is_refused_and_named(self, tmp_path):
        with pytest.raises(CaseRefused) as excinfo:
            _load(tmp_path, {"prompt": "go", "tokens": ["t"], "allowed_tool": "Write"})
        message = str(excinfo.value)
        assert message.startswith("VOID")
        assert "'allowed_tool'" in message
        assert "allowed_tools" in message and "teardown" in message  # names what a case may carry

    @pytest.mark.parametrize(
        ("block", "key"),
        [("expect", "hooks"), ("setup", "scratch_file"), ("seed", "forks"), ("arm", "file")],
    )
    def test_an_unknown_key_in_a_checked_block_is_refused_with_its_block(self, tmp_path, block, key):
        case = {"prompt": "go", "tokens": ["t"], block: {key: "x"}}
        with pytest.raises(CaseRefused) as excinfo:
            _load(tmp_path, case)
        message = str(excinfo.value)
        assert message.startswith("VOID")
        assert f"{block}.{key}" in message

    @pytest.mark.parametrize(
        "key",
        ["case_name", "plugin_dir", "case_cwd", "scratch_dir", "session_id", "obs_dir",
         "settings_file", "live_pid", "add_dirs"],
    )
    def test_a_key_the_run_writes_for_itself_is_refused_in_a_case(self, tmp_path, key):
        # Six of these the run overwrites; three (add_dirs, settings_file, live_pid) it would honour.
        with pytest.raises(CaseRefused, match=f"VOID.*'{key}'"):
            _load(tmp_path, {"prompt": "go", "tokens": ["t"], key: ["x"]})

    def test_a_mapping_source_is_checked_like_a_file(self, tmp_path):
        with pytest.raises(CaseRefused, match="VOID.*'max_turn'"):
            load({"prompt": "go", "tokens": ["t"], "max_turn": 3}, roots=_roots(tmp_path))

    def test_env_and_settings_stay_open(self, tmp_path):
        case = {"prompt": "go", "tokens": ["t"], "env": {"ANY_NAME": "1"},
                "settings": {"anyKey": {"nested": True}}}
        spec = _load(tmp_path, case).as_spec()
        assert spec["env"]["ANY_NAME"] == "1"
        assert spec["settings"] == {"anyKey": {"nested": True}}

    def test_the_command_lines_expect_overrides_are_not_checked_as_case_keys(self, tmp_path):
        loaded = _load(tmp_path, {"prompt": "go", "tokens": ["t"]},
                       expect={"event": "Stop", "hook": "record/turn-end.py", "delivery": "none"})
        assert loaded.as_spec()["expect"] == {"event": "Stop", "hook": "record/turn-end.py", "delivery": "none"}

    def test_the_readmes_key_list_is_case_keys(self):
        readme = (PROBE / "README.md").read_text()
        listed = re.search(r"\*\*A case carries only keys the harness reads\*\*: (.*?) \(`CASE_KEYS`", readme, re.S)
        assert listed is not None
        assert re.findall(r"`([a-z_]+)`", listed.group(1)) == list(CASE_KEYS)


class TestACaseThatAnswersQuestionsIsCheckedAtLoad:
    """A question host needs a driven conversation: a one-shot session takes nothing on stdin."""

    def test_a_driven_case_may_answer(self, tmp_path):
        loaded = _load(tmp_path, {"messages": ["hi"], "tokens": ["t"], "answer_questions": True})
        assert loaded.as_spec()["answer_questions"] is True

    def test_a_one_shot_case_that_answers_is_refused(self, tmp_path):
        with pytest.raises(CaseRefused, match="VOID: answer_questions needs .*messages"):
            _load(tmp_path, {"prompt": "go", "tokens": ["t"], "answer_questions": True})

    def test_a_one_shot_case_that_does_not_answer_loads(self, tmp_path):
        assert _load(tmp_path, {"prompt": "go", "tokens": ["t"], "answer_questions": False}).as_spec()["prompt"] == "go"

    @pytest.mark.parametrize("value", ["true", 1, None, ["yes"]])
    def test_a_value_that_is_not_true_or_false_is_refused(self, tmp_path, value):
        with pytest.raises(CaseRefused, match="VOID: answer_questions is .*true or false"):
            _load(tmp_path, {"messages": ["hi"], "tokens": ["t"], "answer_questions": value})


class TestAMessageBoundIsCheckedAtLoad:
    """``message_wait_s`` bounds each sent line's wait for its result; a one-shot session has none."""

    def test_a_driven_case_may_set_its_bound(self, tmp_path):
        loaded = _load(tmp_path, {"messages": ["hi"], "tokens": ["t"], "message_wait_s": 1800})
        assert loaded.as_spec()["message_wait_s"] == 1800

    def test_a_fraction_of_a_second_is_a_bound(self, tmp_path):
        assert _load(tmp_path, {"messages": ["hi"], "tokens": ["t"], "message_wait_s": 0.5}).get("message_wait_s") == 0.5

    @pytest.mark.parametrize(
        "value",
        [0, -30, "1800", True, None, [1800], float("nan"), float("inf")],
        ids=["zero", "negative", "a string", "a boolean", "null", "a list", "nan", "infinite"],
    )
    def test_a_value_that_is_no_positive_number_is_refused(self, tmp_path, value):
        with pytest.raises(CaseRefused, match="VOID: message_wait_s is .*a positive number of seconds"):
            _load(tmp_path, {"messages": ["hi"], "tokens": ["t"], "message_wait_s": value})

    def test_a_one_shot_case_that_sets_one_is_refused(self, tmp_path):
        with pytest.raises(CaseRefused, match="VOID: message_wait_s needs .*messages"):
            _load(tmp_path, {"prompt": "go", "tokens": ["t"], "message_wait_s": 1800})


class TestABranchThatReadsTheWholeRunIsCheckedAtLoad:
    """A branch may carry ``files`` and ``tool_results`` items, checked as at ``expect`` level."""

    WRITTEN = {"path": "{scratch}/model.ivy", "contains": "[demo1:2.1]"}
    ANSWERED = {"tool": "demo_coverage", "contains": ['"uncovered_ids":[]']}

    def _case(self, entry: dict) -> dict:
        return {"prompt": "go", "expect": {"scored_by": "checks", "turns": [entry]}}

    def test_a_branch_may_carry_both_beside_its_turn_items(self, tmp_path):
        branch = {**DISPATCHED, "files": [self.WRITTEN], "tool_results": [self.ANSWERED]}
        spec = _load(tmp_path, self._case({"message": 1, "any_of": [branch, ASKED]})).as_spec()
        assert spec["expect"]["turns"][0]["any_of"][0]["tool_results"] == [self.ANSWERED]

    def test_a_branch_may_hold_them_alone(self, tmp_path):
        _load(tmp_path, self._case({"message": 1, "any_of": [{"files": [self.WRITTEN]}, ASKED]}))

    @pytest.mark.parametrize(
        "branch",
        [
            {"tool_results": [{"contains": ["x"]}]},
            {"tool_results": [{"tool": "t", "in": "elsewhere"}]},
            {"tool_results": [{"tool": "t", "contains": "x"}]},
            {"files": [{"contains": "x"}]},
            {"files": ["model.ivy"]},
        ],
        ids=["a tool result naming no tool", "an unknown place", "a bare string for the list", "a file naming no path", "a bare path"],
    )
    def test_a_malformed_item_is_refused_with_its_branch(self, tmp_path, branch):
        with pytest.raises(CaseRefused, match=r"VOID: expect\.turns\[1\]\.any_of\[1\]\.(tool_results|files)"):
            _load(tmp_path, self._case({"message": 1, "any_of": [branch]}))

    @pytest.mark.parametrize("key", ["files", "tool_results"])
    def test_an_entry_of_its_own_cannot_hold_them(self, tmp_path, key):
        item = self.WRITTEN if key == "files" else self.ANSWERED
        entry = {"message": 1, "says": [{"contains": "x"}], key: [item]}
        with pytest.raises(CaseRefused, match=rf"VOID: expect\.turns\[1\] holds {key}, which reads the whole run"):
            _load(tmp_path, self._case(entry))

    def test_a_file_check_at_expect_level_names_its_path_too(self, tmp_path):
        case = {"prompt": "go", "expect": {"scored_by": "checks", "files": [{"contains": "x"}]}}
        with pytest.raises(CaseRefused, match=r"VOID: expect\.files\[1\]"):
            _load(tmp_path, case)


class TestATransitionsItemIsCheckedAtLoad:
    """A ``transitions`` item names the journal it reads and how many of its newest rows."""

    def _case(self, item: object) -> dict:
        return {"prompt": "go", "expect": {"scored_by": "checks", "turns": [{"message": 1, "transitions": [item]}]}}

    def test_a_well_formed_item_resolves_and_last_defaults_to_three(self, tmp_path):
        item = {"journal": "{scratch}/protocol-testing/demo/.panther-ivy/workflow-journal.yaml"}
        spec = _load(tmp_path, self._case(item)).as_spec()
        assert spec["expect"]["turns"][0]["transitions"] == [item]

    @pytest.mark.parametrize(
        "item",
        [{}, {"journal": 3}, {"journal": "j.yaml", "last": 0}, {"journal": "j.yaml", "last": True},
         {"journal": "j.yaml", "last": "3"}, "j.yaml"],
        ids=["no journal", "a journal that is no path", "zero rows", "a boolean", "a string count", "a bare path"],
    )
    def test_a_malformed_item_is_refused(self, tmp_path, item):
        with pytest.raises(CaseRefused, match=r"VOID: expect\.turns\[1\]\.transitions"):
            _load(tmp_path, self._case(item))

    def test_a_branch_may_hold_one(self, tmp_path):
        branch = {"name": "shown", "transitions": [{"journal": "j.yaml", "last": 2}]}
        case = {"prompt": "go", "expect": {"scored_by": "checks", "turns": [{"message": 1, "any_of": [branch]}]}}
        _load(tmp_path, case)


class TestASleepLineIsCheckedAtLoad:
    @pytest.mark.parametrize("line", ["SLEEP:", "SLEEP:five", "SLEEP:-1", "SLEEP:nan", "SLEEP:inf"])
    def test_a_line_that_gives_no_number_of_seconds_is_refused(self, tmp_path, line):
        with pytest.raises(CaseRefused, match=r"VOID: messages\[2\] is .*a SLEEP: line gives a number of seconds"):
            _load(tmp_path, {"messages": ["hi", line, "bye"], "tokens": ["t"]})

    def test_a_number_of_seconds_loads(self, tmp_path):
        case = _load(tmp_path, {"messages": ["hi", "SLEEP:0", "SLEEP:2.5", "SLEEP:30", "bye"], "tokens": ["t"]})
        assert case.as_spec()["messages"][1:4] == ["SLEEP:0", "SLEEP:2.5", "SLEEP:30"]

    def test_a_messages_file_is_checked_the_same_way(self, tmp_path):
        with pytest.raises(CaseRefused, match="SLEEP:soon"):
            _load(tmp_path, {"prompt": "go", "tokens": ["t"]}, messages=["hi", "SLEEP:soon"])


class TestEveryShippedCaseLoadsAndStages:
    def test_each_case_file_resolves_to_one_way_of_scoring(self, tmp_path):
        paths = sorted(CASES.glob("*.json"))
        assert paths, "no case file was found"
        for path in paths:
            spec = load(path, roots=_roots(tmp_path)).as_spec()
            if spec["expect"].get("scored_by") == "checks":
                # Its verdict is its checks: it names no delivery, and it may carry no token.
                assert "delivery" not in spec["expect"], path.stem
            else:
                assert spec["expect"]["delivery"] in ("parent", "subagent", "none", "any"), path.stem
                assert spec["tokens"], path.stem

    def test_each_case_file_stages_and_creates_nothing(self, tmp_path):
        # A case that copies a tree stages only from inside a git work tree holding its source, so
        # the launch directory is one, holding each source a shipped case names.
        launch = tmp_path / "launch"
        for path in sorted(CASES.glob("*.json")):
            for source in (json.loads(path.read_text()).get("setup") or {}).get("copy_tree", {}).values():
                (launch / source).mkdir(parents=True, exist_ok=True)
                (launch / source / "placeholder.txt").write_text("x")
        launch.mkdir(exist_ok=True)
        subprocess.run(
            ["git", "-C", str(launch), "init", "-q"],
            env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
            check=True,
        )
        roots = _roots(tmp_path, launch=launch)
        for path in sorted(CASES.glob("*.json")):
            staged = stage(load(path, roots=roots), tmp_path / "run" / path.stem, roots=roots)
            assert staged.plugin_name == PLUGIN_NAME, path.stem
        assert not (tmp_path / "run").exists()
        assert not (tmp_path / "temp").exists()


# ------------------------------------------------------------------------------------- staging


class TestStagingWritesNothing:
    def test_a_scratch_case_is_placed_and_nothing_is_created(self, tmp_path):
        roots = _roots(tmp_path)
        case = {"prompt": "write to {scratch}/x", "tokens": ["t"], "cwd": "{scratch}",
                "setup": {"scratch_files": {"a.txt": "seed"}}}
        out = tmp_path / "run"
        staged = stage(load(case, roots=roots), out, roots=roots)
        scratch = (tmp_path / "temp" / "ivy-wire-probe" / "run" / "scratch").resolve()
        assert staged.scratch == scratch
        assert staged.cwd == str(scratch)
        assert staged.env["IVY_LSP_RUNTIME_DIR"] == f"{scratch}/run"
        assert staged.env["IVY_WORKSPACE_ROOT"] == str(scratch)
        assert staged.env["PANTHER_IVY_STATUSLINE_CACHE_ROOT"] == f"{scratch}/statusline-cache"
        assert staged.prompt == f"write to {scratch}/x"
        assert staged.add_dirs == (str(scratch),)
        assert staged.plugin_name == PLUGIN_NAME
        assert not out.exists()
        assert not (tmp_path / "temp").exists()

    def test_sid_waits_for_the_run(self, tmp_path):
        roots = _roots(tmp_path)
        staged = stage(load({"messages": ["hi {sid}"], "tokens": ["t"]}, roots=roots), tmp_path / "run", roots=roots)
        assert staged.messages == ("hi {sid}",)


class TestTheRetiredPidDirIsVoid:
    @pytest.mark.parametrize("case_cwd", [None, "{scratch}"], ids=["live-cwd", "scratch-cwd"])
    def test_a_case_setting_it_is_refused_whatever_its_cwd(self, tmp_path, case_cwd):
        case = {"prompt": "go", "tokens": ["t"], "env": {"IVY_LSP_PID_DIR": "{scratch}"}}
        if case_cwd:
            case["cwd"] = case_cwd
        with pytest.raises(CaseRefused) as excinfo:
            _stage(tmp_path, case)
        message = str(excinfo.value)
        assert message.startswith("VOID")
        assert "IVY_LSP_PID_DIR" in message
        assert "{obs}/sessions/{sid}/" in message  # tells the author the fix, not only the fault

    def test_an_empty_value_is_refused_too(self, tmp_path):
        # The key, not its value, is what the harness refuses: no reader is left to honour either.
        case = {"prompt": "go", "tokens": ["t"], "env": {"IVY_LSP_PID_DIR": ""}, "cwd": "{scratch}"}
        with pytest.raises(CaseRefused, match="IVY_LSP_PID_DIR"):
            _stage(tmp_path, case)


class TestArmIsCheckedAtStaging:
    def test_an_arm_block_without_an_arm_line_is_void(self, tmp_path):
        with pytest.raises(CaseRefused, match="both an `arm` block and an ARM"):
            _stage(tmp_path, {"messages": ["hi"], "tokens": ["t"], "arm": {"executable": ["x"]}})

    def test_an_arm_line_as_the_first_message_is_void(self, tmp_path):
        with pytest.raises(CaseRefused, match="must not be the first message"):
            _stage(tmp_path, {"messages": ["ARM", "hi"], "tokens": ["t"], "arm": {"executable": ["x"]}})

    @pytest.mark.parametrize(
        ("rel", "where"),
        [("../escape", "scratch"), ("{obs}/../../escape", "the observability directory")],
        ids=["out of scratch", "out of the observability directory"],
    )
    def test_an_arm_path_leaving_its_base_is_void(self, tmp_path, rel, where):
        case = {"messages": ["hi", "ARM"], "tokens": ["t"], "arm": {"files": {rel: "x"}}}
        with pytest.raises(CaseRefused, match=f"VOID: arm path leaves {where}"):
            _stage(tmp_path, case)

    def test_an_arm_path_naming_the_session_inside_its_base_stages(self, tmp_path):
        arm = {"files": {"{obs}/sessions/{sid}/mcp-{sid}-{live_pid}.pid": "{live_pid}"}, "executable": []}
        _stage(tmp_path, {"messages": ["hi", "ARM"], "tokens": ["t"], "arm": arm})

    @pytest.mark.parametrize("rel", ["bin/ps", "{obs}/bin/ps"], ids=["in scratch", "in the observability directory"])
    def test_an_executable_nothing_creates_is_void(self, tmp_path, rel):
        with pytest.raises(CaseRefused, match=f"VOID: arm.executable names '{rel}', which no"):
            _stage(tmp_path, {"messages": ["hi", "ARM"], "tokens": ["t"], "arm": {"executable": [rel]}})

    @pytest.mark.parametrize("rel", ["bin/ps", "{obs}/bin/ps"], ids=["in scratch", "in the observability directory"])
    def test_an_executable_the_arm_block_writes_stages(self, tmp_path, rel):
        arm = {"files": {rel: "#!/bin/sh\n"}, "executable": [rel]}
        _stage(tmp_path, {"messages": ["hi", "ARM"], "tokens": ["t"], "arm": arm})

    def test_an_executable_seeded_in_scratch_stages(self, tmp_path):
        case = {
            "messages": ["hi", "ARM"],
            "tokens": ["t"],
            "setup": {"scratch_files": {"bin/ps": "#!/bin/sh\n"}},
            "arm": {"executable": ["./bin/ps"]},
        }
        _stage(tmp_path, case)

    def test_a_seed_in_scratch_does_not_create_one_in_the_observability_directory(self, tmp_path):
        case = {
            "messages": ["hi", "ARM"],
            "tokens": ["t"],
            "setup": {"scratch_files": {"bin/ps": "#!/bin/sh\n"}},
            "arm": {"executable": ["{obs}/bin/ps"]},
        }
        with pytest.raises(CaseRefused, match="arm.executable names"):
            _stage(tmp_path, case)


class TestKillIsCheckedAtStaging:
    def test_an_observability_directory_outside_the_run_is_void(self, tmp_path):
        case = {"messages": ["hi", "KILL:mcp"], "tokens": ["t"], "cwd": "{scratch}",
                "env": {"IVY_OBSERVABILITY_DIR": str(tmp_path / "elsewhere")}}
        with pytest.raises(CaseRefused, match="observability directory") as excinfo:
            _stage(tmp_path, case)
        assert str(excinfo.value).startswith("VOID")

    def test_an_unknown_mode_is_void(self, tmp_path):
        with pytest.raises(CaseRefused, match="KILL:sidecar"):
            _stage(tmp_path, {"messages": ["hi", "KILL:sidecar"], "tokens": ["t"], "cwd": "{scratch}"})


class TestThePluginAndTheYamlReaderAreCheckedAtStaging:
    def test_an_unreadable_plugin_manifest_is_void(self, tmp_path):
        with pytest.raises(CaseRefused, match="VOID: cannot read plugin name"):
            _stage(tmp_path, {"prompt": "go", "tokens": ["t"]}, plugin=tmp_path / "no-plugin")

    def test_without_a_yaml_reader_a_manifest_check_is_void(self, tmp_path, monkeypatch):
        monkeypatch.setitem(sys.modules, "yaml", None)
        case = {"prompt": "go", "tokens": ["t"], "setup": {"manifest_keys": [{"path": IN_SCRATCH, "key": "demo1:2.1"}]}}
        with pytest.raises(CaseRefused, match="VOID.*PyYAML"):
            _stage(tmp_path, case)


def _tree(root: Path) -> Path:
    src = root / "protocol-testing" / "bgp"
    (src / "bgp_stack").mkdir(parents=True)
    (src / "bgp_stack" / "bgp_frame.ivy").write_text("#lang ivy1.7\n")
    (src / "README.md").write_text("bgp\n")
    return src


class TestTheCopyPlanIsBounded:
    def test_a_source_outside_the_repository_is_refused(self, tmp_path):
        root, scratch = tmp_path / "repo", tmp_path / "scratch"
        _tree(root)
        _tree(tmp_path / "elsewhere")
        with pytest.raises(CaseRefused, match="outside the repository"):
            plan_copies({"bgp": "../elsewhere/protocol-testing/bgp"}, scratch, root)

    def test_a_symlink_leaving_the_repository_is_refused(self, tmp_path):
        root, scratch = tmp_path / "repo", tmp_path / "scratch"
        src = _tree(root)
        secret = tmp_path / "secret.txt"
        secret.write_text("not the repository's")
        (src / "leak.txt").symlink_to(secret)
        with pytest.raises(CaseRefused, match="leak.txt"):
            plan_copies({"bgp": "protocol-testing/bgp"}, scratch, root)

    def test_a_destination_leaving_scratch_is_refused(self, tmp_path):
        root, scratch = tmp_path / "repo", tmp_path / "scratch"
        _tree(root)
        with pytest.raises(CaseRefused, match="leaves scratch"):
            plan_copies({"../escape": "protocol-testing/bgp"}, scratch, root)

    def test_no_repository_refuses_every_copy(self, tmp_path):
        with pytest.raises(CaseRefused, match="git work tree"):
            plan_copies({"bgp": "protocol-testing/bgp"}, tmp_path, None)

    def test_a_source_that_is_not_a_directory_is_refused(self, tmp_path):
        root, scratch = tmp_path / "repo", tmp_path / "scratch"
        _tree(root)
        with pytest.raises(CaseRefused, match="not a directory"):
            plan_copies({"x": "protocol-testing/bgp/README.md"}, scratch, root)

    def test_a_good_plan_names_each_copy_and_copies_nothing(self, tmp_path):
        root, scratch = tmp_path / "repo", tmp_path / "scratch"
        src = _tree(root)
        [(dest_rel, src_rel, src_path, dest_path)] = plan_copies({"bgp": "protocol-testing/bgp"}, scratch, root)
        assert (dest_rel, src_rel, src_path, dest_path) == ("bgp", "protocol-testing/bgp", src.resolve(), scratch / "bgp")
        assert not scratch.exists()


def _repo(tmp_path: Path) -> Path:
    """A git work tree holding ``_tree``'s protocol folder, and a ``.panther-ivy/`` state file in it."""
    repo = tmp_path / "repo"
    src = _tree(repo)
    (src / ".panther-ivy").mkdir()
    (src / ".panther-ivy" / "flag.sh").write_text("#!/bin/sh\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    subprocess.run(["git", "init", "-q", str(repo)], env=env, check=True)
    return repo


class TestAnExecutableAPlannedCopyCreates:
    def _case(self, executable: str) -> dict:
        return {
            "messages": ["hi", "ARM"],
            "tokens": ["t"],
            "setup": {"copy_tree": {"bgp": "protocol-testing/bgp"}},
            "arm": {"executable": [executable]},
        }

    def test_a_file_the_copy_source_holds_stages(self, tmp_path):
        _stage(tmp_path, self._case("bgp/bgp_stack/bgp_frame.ivy"), launch=_repo(tmp_path))

    def test_a_file_the_copy_source_lacks_is_void(self, tmp_path):
        with pytest.raises(CaseRefused, match="arm.executable names 'bgp/missing.sh'"):
            _stage(tmp_path, self._case("bgp/missing.sh"), launch=_repo(tmp_path))

    def test_a_file_in_a_folder_the_copy_leaves_out_is_void(self, tmp_path):
        with pytest.raises(CaseRefused, match=r"arm.executable names 'bgp/\.panther-ivy/flag\.sh'"):
            _stage(tmp_path, self._case("bgp/.panther-ivy/flag.sh"), launch=_repo(tmp_path))

    def test_the_copy_destination_itself_is_no_file(self, tmp_path):
        with pytest.raises(CaseRefused, match="arm.executable names 'bgp'"):
            _stage(tmp_path, self._case("bgp"), launch=_repo(tmp_path))


# --------------------------------------------------------------------------- at the command line

_STUB_CLAUDE = '#!/bin/sh\ntouch "$(dirname "$0")/launched"\nexit 1\n'
_NO_YAML = "raise ImportError('no YAML reader in this test')\n"


class Probe:
    """A copy of the probe folder, a stub ``claude``, a temp root, and where one command runs."""

    def __init__(self, root: Path) -> None:
        self.dir = root / "plugin" / "scripts" / "probe"
        shutil.copytree(PROBE, self.dir, ignore=shutil.ignore_patterns("cases", "__pycache__"))
        (self.dir / "cases").mkdir()
        self.bin = root / "bin"
        write_claude(self.bin, _STUB_CLAUDE)
        self.work = root / "work"
        self.work.mkdir()
        self.out = root / "out"
        self.temp = root / "tmp"
        self.temp.mkdir()
        # No IVY_* or GIT_* variable reaches the child: an inherited GIT_DIR would point the
        # harness's repository lookup at another tree.
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("IVY_", "GIT_", "PYTHONPATH"))}
        self.env["PATH"] = search_path(self.bin)
        self.env["TMPDIR"] = str(self.temp)

    def case(self, body: dict) -> None:
        (self.dir / "cases" / "probe.json").write_text(json.dumps(body))

    def without_yaml(self) -> None:
        shadow = self.work.parent / "no-yaml" / "yaml"
        shadow.mkdir(parents=True)
        (shadow / "__init__.py").write_text(_NO_YAML)
        self.env["PYTHONPATH"] = str(shadow.parent)

    def run(self, *argv: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(self.dir / "wire-probe.py"), "run", "--case", "probe",
             "--out-dir", str(self.out), *argv],
            cwd=self.work,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    def assert_refused_leaving_nothing(self, done: subprocess.CompletedProcess[str], reason: str) -> None:
        assert done.returncode == 2, (done.returncode, done.stderr)
        assert reason in done.stderr, done.stderr
        assert not self.out.exists(), sorted(p.name for p in self.out.iterdir())
        assert not (self.temp / "ivy-wire-probe").exists()
        assert not (self.bin / "launched").exists()


@pytest.fixture
def probe(tmp_path: Path) -> Probe:
    return Probe(tmp_path)


class TestARefusedCaseLeavesNothing:
    def test_an_unreadable_plugin_manifest(self, probe):
        # The copy's own plugin root has no manifest.
        probe.case({"prompt": "go", "tokens": ["t"], "settings": {"x": "{plugin}"}})
        probe.assert_refused_leaving_nothing(probe.run(), "VOID: cannot read plugin name")

    def test_the_retired_pid_directory(self, probe):
        probe.case({"prompt": "go", "tokens": ["t"], "cwd": "{scratch}", "env": {"IVY_LSP_PID_DIR": "x"}})
        probe.assert_refused_leaving_nothing(probe.run("--plugin-dir", str(PLUGIN_ROOT)), "IVY_LSP_PID_DIR")

    def test_a_tree_copy_the_harness_cannot_make(self, probe):
        probe.case({"prompt": "go", "tokens": ["t"], "setup": {"copy_tree": {"tree": "no/such/source"}}})
        probe.assert_refused_leaving_nothing(probe.run("--plugin-dir", str(PLUGIN_ROOT)), "VOID: setup.copy_tree")

    def test_an_arm_block_without_its_line_after_seeding_scratch(self, probe):
        probe.case({"messages": ["hi"], "tokens": ["t"], "arm": {"executable": ["x"]},
                    "setup": {"scratch_files": {"seed.txt": "seeded"}}})
        probe.assert_refused_leaving_nothing(
            probe.run("--plugin-dir", str(PLUGIN_ROOT)), "VOID: a case needs both an `arm` block"
        )

    def test_a_kill_line_naming_no_mode(self, probe):
        probe.case({"messages": ["hi", "KILL:sidecar"], "tokens": ["t"]})
        probe.assert_refused_leaving_nothing(probe.run("--plugin-dir", str(PLUGIN_ROOT)), "KILL:sidecar")

    def test_a_kill_line_with_an_observability_directory_not_the_runs(self, probe):
        elsewhere = str(probe.work / "elsewhere")
        probe.case({"messages": ["hi", "KILL:mcp"], "tokens": ["t"], "env": {"IVY_OBSERVABILITY_DIR": elsewhere}})
        probe.assert_refused_leaving_nothing(
            probe.run("--plugin-dir", str(PLUGIN_ROOT)), "needs the run's own observability directory"
        )

    def test_an_arm_path_leaving_scratch_is_refused_before_launch(self, probe):
        probe.case({"messages": ["hi", "ARM"], "tokens": ["t"], "arm": {"files": {"../escape": "x"}}})
        probe.assert_refused_leaving_nothing(
            probe.run("--plugin-dir", str(PLUGIN_ROOT)), "VOID: arm path leaves scratch"
        )

    def test_a_manifest_check_with_no_yaml_reader(self, probe):
        probe.without_yaml()
        probe.case({"prompt": "go", "tokens": ["t"], "settings": {"x": "{plugin}"},
                    "setup": {"manifest_keys": [{"path": IN_SCRATCH, "key": "demo1:2.1"}]}})
        probe.assert_refused_leaving_nothing(probe.run("--plugin-dir", str(PLUGIN_ROOT)), "VOID: PyYAML")
