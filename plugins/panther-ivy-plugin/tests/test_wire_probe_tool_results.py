"""The wire-probe harness's ``expect.tool_results`` check.

Some of what a session did is only visible in what a tool answered it: a coverage figure, a
verdict, a count. That answer is a ``tool_result`` block, and it sits in the transcript of
whoever made the call -- the parent session, or the subagent it dispatched. ``expect.tool_results``
counts the answers of a named tool that hold every string a case gives, in either place.

A result is paired with its call through ``tool_use_id``, as ``expect.deny`` pairs them, and the
two checks share that pairing. They read opposite halves of it: a deny is an ``is_error`` result,
and an errored call is not an answer.

The fixtures under ``fixtures/wire_probe/`` keep the key sets of recorded rows, with neutral
values.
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
FIXTURES = PLUGIN_ROOT / "tests" / "fixtures" / "wire_probe"
PROBE = PLUGIN_ROOT / "scripts" / "probe"
if str(PROBE) not in sys.path:
    sys.path.insert(0, str(PROBE))

from wire_probe import judge  # noqa: E402

SID = "11111111-2222-3333-4444-555555555555"
SUBAGENT = "agent-a0000000000000000.jsonl"
STATS = ['"manifests":["protocol-testing/demo/demo1_requirements.yaml"]', '"uncovered_ids":[]']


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


@pytest.fixture
def run(wp, tmp_path):
    """A run directory whose parent and subagent transcripts are the fixtures."""
    out = tmp_path / "run"
    out.mkdir()
    meta = {"cwd": str(tmp_path / "probe-cwd"), "session_id": SID, "seed_session_id": None}
    project = wp.PROJECTS_DIR / re.sub(r"[/.]", "-", meta["cwd"])
    (project / SID / "subagents").mkdir(parents=True)
    shutil.copyfile(FIXTURES / "parent_turns.jsonl", project / f"{SID}.jsonl")
    shutil.copyfile(FIXTURES / "subagent_results.jsonl", project / SID / "subagents" / SUBAGENT)
    return out, meta


def _judged_checks(wp, out: Path, meta: dict, expect: dict) -> list[tuple[bool, str]]:
    """Judge a Probe record whose ``expect`` holds only ``expect``'s checks; return their results.

    The record's stream lists the plugin and ends in a success, and no delivery is expected, so
    nothing voids it and the checks are all ``verdict.json`` holds.
    """
    run = dict(meta, plugin_name="demo-plugin", tokens=[], expect={"delivery": "none", **expect})
    (out / "run.json").write_text(json.dumps(run))
    stream = [
        {"type": "system", "subtype": "init", "plugins": [{"name": "demo-plugin"}], "tools": []},
        {"type": "result", "subtype": "success", "num_turns": 1, "result": "done"},
    ]
    (out / "stream.jsonl").write_text("".join(json.dumps(e) + "\n" for e in stream))
    judge(out, projects=wp.PROJECTS_DIR)
    return [(ok, label) for ok, label in json.loads((out / "verdict.json").read_text())["checks"]]


def _check(wp, run, **entry):
    out, meta = run
    [result] = _judged_checks(wp, out, meta, {"tool_results": [entry]})
    return result


class TestAnAnswerIsFoundWhereverTheToolWasCalled:
    def test_an_answer_a_subagent_got_is_found_and_cited(self, wp, run):
        ok, label = _check(wp, run, tool="demo_coverage", contains=STATS)
        assert ok, label
        assert f"{SUBAGENT}:5" in label

    def test_an_answer_the_parent_got_is_found_and_cited(self, wp, run):
        ok, label = _check(wp, run, tool="demo_state", contains=['"active":false'])
        assert ok, label
        assert f"{SID}.jsonl:12" in label

    def test_parent_reads_no_subagent(self, wp, run):
        ok, label = _check(wp, run, tool="demo_coverage", contains=STATS, **{"in": "parent"})
        assert not ok
        assert "0 result(s)" in label

    def test_subagent_reads_no_parent(self, wp, run):
        ok, label = _check(wp, run, tool="demo_state", contains=['"active":false'], **{"in": "subagent"})
        assert not ok, label


class TestWhatCountsAsTheAnswer:
    def test_every_string_must_be_in_one_and_the_same_answer(self, wp, run):
        # One answer holds the first string and another holds the second.
        ok, label = _check(wp, run, tool="demo_coverage", contains=['"gaps":[]', '"uncovered_ids":[]'])
        assert not ok, label

    def test_another_tools_answer_with_the_same_text_is_not_it(self, wp, run):
        ok, label = _check(wp, run, tool="demo_workspace", contains=['"active":false'])
        assert not ok, label

    def test_an_errored_call_is_not_an_answer(self, wp, run):
        ok, label = _check(wp, run, tool="demo_coverage", contains=["no index is loaded"])
        assert not ok, label

    def test_with_no_string_every_answer_of_the_tool_counts(self, wp, run):
        two, three = (
            _check(wp, run, tool="demo_coverage", min=2, max=2),
            _check(wp, run, tool="demo_coverage", min=3),
        )
        assert two[0], two[1]
        assert not three[0], three[1]

    def test_max_zero_asserts_the_tool_never_answered(self, wp, run):
        never, once = (
            _check(wp, run, tool="demo_never_called", min=0, max=0),
            _check(wp, run, tool="demo_state", min=0, max=0),
        )
        assert never[0], never[1]
        assert not once[0], once[1]


class TestWhenTheTranscriptIsNotThere:
    def test_a_missing_parent_transcript_fails_the_check_and_says_so(self, wp, tmp_path):
        meta = {"cwd": str(tmp_path / "nowhere"), "session_id": SID, "seed_session_id": None}
        [(ok, label)] = _judged_checks(wp, tmp_path, meta, {"tool_results": [{"tool": "demo_state"}]})
        assert not ok
        assert "parent transcript not found" in label

    def test_a_case_with_no_such_check_gets_no_result(self, wp, run):
        out, meta = run
        assert _judged_checks(wp, out, meta, {}) == []


class TestADenyStillReadsOnlyTheErroredHalf:
    def test_the_denied_calls_of_a_transcript_are_its_errored_results(self, wp, tmp_path):
        # The subagent fixture read as a parent transcript: its one errored result is the deny.
        out = tmp_path / "run"
        out.mkdir()
        meta = {"cwd": str(tmp_path / "probe-cwd"), "session_id": SID, "seed_session_id": None}
        project = wp.PROJECTS_DIR / re.sub(r"[/.]", "-", meta["cwd"])
        project.mkdir(parents=True)
        shutil.copyfile(FIXTURES / "subagent_results.jsonl", project / f"{SID}.jsonl")
        reason = {"tool": "demo_coverage", "reason": "internal error: no index is loaded", "min": 1, "max": 1}
        [(ok, label)] = _judged_checks(wp, out, meta, {"deny": [reason]})
        assert ok, label
        assert label.endswith(f"1 denied call(s), expected 1 at {SID}.jsonl:7")
        [(ok, label)] = _judged_checks(wp, out, meta, {"deny": [dict(reason, tool="demo_state", min=0, max=0)]})
        assert ok, label


# -------------------------------------------------------------------------------- the score


class TestTheScoreCountsTheCheck:
    def _saved(self, run, expect: dict) -> Path:
        out, meta = run
        meta = {**meta, "plugin_name": "demo-plugin", "tokens": [], "expect": expect}
        (out / "run.json").write_text(json.dumps(meta))
        stream = [
            {"type": "system", "subtype": "init", "plugins": [{"name": "demo-plugin"}], "tools": []},
            {"type": "result", "subtype": "success", "num_turns": 4, "result": "Stopped."},
        ]
        (out / "stream.jsonl").write_text("".join(json.dumps(e) + "\n" for e in stream))
        return out

    def test_an_answer_that_is_there_passes_a_case_scored_by_its_checks(self, wp, run):
        expect = {"scored_by": "checks", "tool_results": [{"tool": "demo_coverage", "contains": STATS}]}
        assert wp.score_run(self._saved(run, expect)) == wp.EXIT_PASS

    def test_an_answer_that_is_not_there_fails_it(self, wp, run):
        expect = {"scored_by": "checks", "tool_results": [{"tool": "demo_coverage", "contains": ["nowhere"]}]}
        assert wp.score_run(self._saved(run, expect)) == wp.EXIT_FAIL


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


def _resolve(wp, tmp_path: Path, monkeypatch, expect: dict) -> dict:
    cases = tmp_path / "cases"
    cases.mkdir(exist_ok=True)
    (cases / "probe.json").write_text(json.dumps({"prompt": "go", "expect": expect}))
    monkeypatch.setattr(wp, "CASES_DIR", cases)
    namespace = {**dict.fromkeys(_RUN_OPTIONS), "case": "probe", "cwd": str(tmp_path)}
    return wp._resolve_spec(argparse.Namespace(**namespace))


class TestTheCheckIsResolved:
    def test_it_is_a_check_a_case_scored_by_its_checks_may_rest_on(self, wp, tmp_path, monkeypatch):
        spec = _resolve(wp, tmp_path, monkeypatch, {"scored_by": "checks", "tool_results": [{"tool": "demo_state"}]})
        assert spec["tokens"] == []

    @pytest.mark.parametrize(
        "entry",
        [{"contains": ["x"]}, {"tool": "t", "in": "elsewhere"}, {"tool": "t", "contains": "x"}, {"tool": "t", "contains": [1]}],
        ids=["no tool", "an unknown place", "a bare string for the list", "a list of something else"],
    )
    def test_a_malformed_entry_is_refused_before_anything_is_launched(self, wp, tmp_path, monkeypatch, entry):
        with pytest.raises(SystemExit, match="VOID.*tool_results"):
            _resolve(wp, tmp_path, monkeypatch, {"scored_by": "checks", "tool_results": [entry]})
