"""The wire probe's judge: one call over a Probe record.

``judge(out, *, projects=None)`` reads a Probe record -- the run directory a recording left -- and
the session's transcripts, writes ``verdict.json`` into the record, and returns a
``ProbeVerdict``: the verdict, the exit code the command line ends with, and the lines it prints.
It prints nothing itself. ``wire-probe.py score --run`` and the end of ``wire-probe.py run`` print
those lines and exit with that code.

``projects`` is where Claude Code files transcripts. Left out, it is read when the call is made,
from the home directory of that moment.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
PROBE = PLUGIN_ROOT / "scripts" / "probe"
if str(PROBE) not in sys.path:
    sys.path.insert(0, str(PROBE))

from wire_probe import ProbeVerdict, judge  # noqa: E402

pytestmark = pytest.mark.unit

SID = "11111111-2222-3333-4444-555555555555"
TOKEN = "a discriminator only the hook emits"


def _record(
    tmp_path: Path,
    *,
    expect: dict | None = None,
    subtype: str = "success",
    plugin_loaded: bool = True,
    **meta,
) -> Path:
    """A Probe record whose stream lists the plugin unless told otherwise."""
    out = tmp_path / "run"
    out.mkdir(parents=True)
    run = {
        "session_id": SID,
        "seed_session_id": None,
        "cwd": str(tmp_path / "probe-cwd"),
        "plugin_name": "demo-plugin",
        "tokens": [TOKEN],
        "expect": {"delivery": "none", **(expect or {})},
        "ended_at": "2026-10-21T00:00:00+00:00",  # a recording that finished; a test drops it for one that did not
        **meta,
    }
    (out / "run.json").write_text(json.dumps(run))
    plugins = [{"name": "demo-plugin"}] if plugin_loaded else [{"name": "another-plugin"}]
    stream = [
        {"type": "system", "subtype": "init", "plugins": plugins, "tools": []},
        {"type": "result", "subtype": subtype, "num_turns": 2, "result": "done"},
    ]
    (out / "stream.jsonl").write_text("".join(json.dumps(e) + "\n" for e in stream))
    return out


def _transcript(projects: Path, tmp_path: Path, records: list[dict]) -> Path:
    """Place the parent transcript where Claude Code files it under ``projects``."""
    path = projects / re.sub(r"[/.]", "-", str(tmp_path / "probe-cwd")) / f"{SID}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    return path


def _delivery(text: str) -> dict:
    return {
        "type": "attachment",
        "attachment": {"type": "hook_additional_context", "content": [text], "hookName": "SessionStart"},
    }


def _verdict_file(out: Path) -> dict:
    return json.loads((out / "verdict.json").read_text())


class TestTheVerdict:
    def test_a_run_that_meets_its_expectation_is_a_pass(self, tmp_path):
        out = _record(tmp_path)
        _transcript(tmp_path / "projects", tmp_path, [])
        verdict = judge(out, projects=tmp_path / "projects")
        assert isinstance(verdict, ProbeVerdict)
        assert (verdict.verdict, verdict.exit_code) == ("PASS", 0)

    def test_a_delivery_that_never_came_is_a_fail(self, tmp_path):
        out = _record(tmp_path, expect={"delivery": "parent"})
        _transcript(tmp_path / "projects", tmp_path, [])
        verdict = judge(out, projects=tmp_path / "projects")
        assert (verdict.verdict, verdict.exit_code) == ("FAIL", 1)

    def test_a_delivery_in_the_parent_transcript_is_a_pass(self, tmp_path):
        out = _record(tmp_path, expect={"delivery": "parent"})
        _transcript(tmp_path / "projects", tmp_path, [_delivery(f"[demo] {TOKEN}")])
        verdict = judge(out, projects=tmp_path / "projects")
        assert (verdict.verdict, verdict.exit_code) == ("PASS", 0)

    def test_a_record_with_no_run_file_is_void_and_writes_no_verdict(self, tmp_path):
        out = tmp_path / "run"
        out.mkdir()
        verdict = judge(out, projects=tmp_path / "projects")
        assert (verdict.verdict, verdict.exit_code) == ("VOID", 2)
        assert len(verdict.lines) == 1
        assert verdict.lines[0].startswith(f"VOID: cannot read {out / 'run.json'}: ")
        assert not (out / "verdict.json").exists()

    def test_a_plugin_that_did_not_load_voids_the_run(self, tmp_path):
        out = _record(tmp_path, plugin_loaded=False)
        verdict = judge(out, projects=tmp_path / "projects")
        assert (verdict.verdict, verdict.exit_code) == ("VOID", 2)
        assert "VOID: plugin 'demo-plugin' not in init.plugins -- run is void" in verdict.lines

    def test_a_run_the_turn_cap_ended_is_inconclusive(self, tmp_path):
        out = _record(tmp_path, subtype="error_max_turns")
        _transcript(tmp_path / "projects", tmp_path, [])
        verdict = judge(out, projects=tmp_path / "projects")
        assert (verdict.verdict, verdict.exit_code) == ("INCONCLUSIVE", 3)

    def test_a_failed_pre_launch_check_is_the_verdict_and_nothing_else_is_read(self, tmp_path):
        out = _record(tmp_path, pre_launch=[[True, "a check that held"], [False, "the manifest key is missing"]])
        verdict = judge(out, projects=tmp_path / "projects")
        assert verdict.exit_code == 1
        assert verdict.verdict == "FAIL (a pre-launch check failed; nothing was launched)"
        assert list(verdict.lines[-2:]) == [
            "  FAILED  the manifest key is missing",
            "VERDICT FAIL (a pre-launch check failed; nothing was launched)",
        ]


class TestWhatTheJudgeLeaves:
    def test_it_writes_the_verdict_file_into_the_record(self, tmp_path):
        out = _record(tmp_path, expect={"delivery": "parent"})
        _transcript(tmp_path / "projects", tmp_path, [_delivery(f"[demo] {TOKEN}")])
        verdict = judge(out, projects=tmp_path / "projects")
        written = _verdict_file(out)
        assert written["verdict"] == verdict.verdict
        assert written["deliveries"] == [["parent", 1], ["subagent", 0]]

    def test_it_prints_nothing_and_returns_the_lines_instead(self, tmp_path, capsys):
        out = _record(tmp_path)
        _transcript(tmp_path / "projects", tmp_path, [])
        verdict = judge(out, projects=tmp_path / "projects")
        assert capsys.readouterr().out == ""
        assert verdict.lines[0] == f"== run run  sid={SID}"
        assert verdict.lines[-1] == "VERDICT PASS  expect.delivery=none  deliveries={'parent': 0, 'subagent': 0}"

    def test_its_lines_are_what_the_command_line_prints(self, tmp_path):
        # ``score --run`` reads transcripts under the home directory, so the child gets this one.
        home = tmp_path / "home"
        out = _record(tmp_path, expect={"delivery": "parent"})
        _transcript(home / ".claude" / "projects", tmp_path, [_delivery(f"[demo] {TOKEN}")])
        verdict = judge(out, projects=home / ".claude" / "projects")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("IVY_", "GIT_"))}
        env["HOME"] = str(home)
        done = subprocess.run(
            [sys.executable, str(PROBE / "wire-probe.py"), "score", "--run", str(out)],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert done.returncode == verdict.exit_code, done.stderr
        assert done.stdout == "".join(line + "\n" for line in verdict.lines)



def _results(out: Path, count: int, *, name: str = "stream.jsonl", plugin: str = "demo-plugin") -> None:
    """Rewrite one of the record's streams: its init, then ``count`` answered turns."""
    init = {"type": "system", "subtype": "init", "plugins": [{"name": plugin}], "tools": []}
    turns = [{"type": "result", "subtype": "success", "num_turns": 1, "result": "done"}] * count
    (out / name).write_text("".join(json.dumps(e) + "\n" for e in [init, *turns]))


def _unfinished(out: Path) -> None:
    """Drop ``ended_at`` from the record, as a recording killed outright leaves it."""
    meta = json.loads((out / "run.json").read_text())
    del meta["ended_at"]
    (out / "run.json").write_text(json.dumps(meta))


KILL_ERROR = {
    "kind": "ValueError",
    "text": "KILL:mcp needs exactly one live mcp server PID file in /x; found 0 (none)",
    "message": 2,
    "line": "KILL:mcp",
    "traceback": "Traceback (most recent call last):\n  ...\nValueError: KILL:mcp needs ...\n",
}


class TestARecordThatCannotBeRead:
    def test_a_record_lacking_a_key_the_judge_needs_is_void_and_names_it(self, tmp_path):
        out = tmp_path / "run"
        out.mkdir()
        (out / "run.json").write_text(json.dumps({"session_id": SID, "tokens": [], "expect": {}}))
        verdict = judge(out, projects=tmp_path / "projects")
        assert (verdict.verdict, verdict.exit_code) == ("VOID", 2)
        assert verdict.lines == (f"VOID: {out / 'run.json'} lacks 'plugin_name', 'cwd', which the judge needs",)
        assert not (out / "verdict.json").exists()

    def test_a_record_that_is_not_an_object_is_void(self, tmp_path):
        out = tmp_path / "run"
        out.mkdir()
        (out / "run.json").write_text("[]")
        verdict = judge(out, projects=tmp_path / "projects")
        assert verdict.lines == (f"VOID: cannot read {out / 'run.json'}: it holds a JSON list, not an object",)
        assert not (out / "verdict.json").exists()


class TestHowTheRecordingEnded:
    def test_a_recording_that_did_not_finish_is_void(self, tmp_path):
        out = _record(tmp_path)
        _unfinished(out)
        verdict = judge(out, projects=tmp_path / "projects")
        assert (verdict.verdict, verdict.exit_code) == ("VOID (the recording did not finish)", 2)
        assert verdict.lines[-1] == "VOID: the recording did not finish -- run is void"
        assert _verdict_file(out)["void"] == ["the recording did not finish"]

    def test_a_record_that_never_launched_keeps_the_reading_it_had(self, tmp_path):
        # A dry run leaves no stream and no ``ended_at``: nothing was launched to finish.
        out = _record(tmp_path)
        _unfinished(out)
        (out / "stream.jsonl").unlink()
        verdict = judge(out, projects=tmp_path / "projects")
        assert verdict.verdict == "VOID"
        assert "VOID: the recording did not finish -- run is void" not in verdict.lines
        assert "void" not in _verdict_file(out)

    def test_an_operator_interrupt_is_void(self, tmp_path):
        error = {**KILL_ERROR, "kind": "interrupted by the operator", "text": "", "message": 1, "line": "go"}
        out = _record(tmp_path, recording_error=error)
        verdict = judge(out, projects=tmp_path / "projects")
        assert (verdict.verdict, verdict.exit_code) == ("VOID (recording interrupted by the operator)", 2)
        assert verdict.lines[-1] == "VOID: recording interrupted by the operator -- run is void"

    def test_a_recording_error_is_a_fail_naming_it(self, tmp_path):
        out = _record(tmp_path, returncode=-9, recording_error=KILL_ERROR)
        verdict = judge(out, projects=tmp_path / "projects")
        expected = f"FAIL (recording error: KILL:mcp at message 2: {KILL_ERROR['text']})"
        assert (verdict.verdict, verdict.exit_code) == (expected, 1)
        assert verdict.lines[-1] == f"VERDICT {expected}"
        assert _verdict_file(out)["recording_error"] == KILL_ERROR

    def test_an_error_outside_a_case_line_is_named_by_its_kind(self, tmp_path):
        error = {**KILL_ERROR, "kind": "FileNotFoundError", "text": "no claude", "message": None, "line": None}
        verdict = judge(_record(tmp_path, recording_error=error), projects=tmp_path / "projects")
        assert verdict.verdict == "FAIL (recording error: FileNotFoundError: no claude)"

    def test_a_void_cause_wins_over_a_recording_error_and_the_error_is_named(self, tmp_path):
        out = _record(tmp_path, plugin_loaded=False, recording_error=KILL_ERROR)
        verdict = judge(out, projects=tmp_path / "projects")
        assert (verdict.verdict, verdict.exit_code) == ("VOID", 2)
        assert f"  recording error: KILL:mcp at message 2: {KILL_ERROR['text']}" in verdict.lines
        assert _verdict_file(out)["recording_error"] == KILL_ERROR

    def test_judging_it_again_gives_the_same_verdict(self, tmp_path):
        out = _record(tmp_path, recording_error=KILL_ERROR)
        assert judge(out, projects=tmp_path / "projects") == judge(out, projects=tmp_path / "projects")


class TestAFailedSeed:
    def _seeded(self, tmp_path: Path, rc: int, *, seed_plugin: str = "demo-plugin") -> Path:
        out = _record(tmp_path, seed_session_id="seed-id", seed_returncode=rc, messages=[])
        (out / "stream.jsonl").unlink()  # the main session was never launched
        _results(out, 1, name="seed-stream.jsonl", plugin=seed_plugin)
        return out

    def test_it_is_a_fail_naming_its_code(self, tmp_path):
        verdict = judge(self._seeded(tmp_path, 1), projects=tmp_path / "projects")
        assert (verdict.verdict, verdict.exit_code) == ("FAIL (the seed session failed: rc 1)", 1)

    def test_a_void_cause_in_the_seeds_own_stream_wins(self, tmp_path):
        verdict = judge(self._seeded(tmp_path, 1, seed_plugin="another-plugin"), projects=tmp_path / "projects")
        assert (verdict.verdict, verdict.exit_code) == ("VOID", 2)
        assert "VOID: plugin 'demo-plugin' not in init.plugins -- run is void" in verdict.lines

    def test_a_seed_that_succeeded_leaves_the_main_stream_to_be_read(self, tmp_path):
        out = _record(tmp_path, seed_session_id="seed-id", seed_returncode=0)
        _results(out, 1, name="seed-stream.jsonl", plugin="another-plugin")
        _transcript(tmp_path / "projects", tmp_path, [])
        assert judge(out, projects=tmp_path / "projects").verdict == "PASS"


class TestTheClock:
    def _driven(self, tmp_path: Path, sent: list[str] | None, answered: int, **meta) -> Path:
        fields = {**meta, "messages": sent} if sent is not None else meta
        out = _record(tmp_path, **fields)
        _results(out, answered)
        _transcript(tmp_path / "projects", tmp_path, [])
        return out

    def test_a_one_shot_run_killed_at_its_wall_clock_is_inconclusive(self, tmp_path):
        verdict = judge(self._driven(tmp_path, ["go"], 0, returncode=-1), projects=tmp_path / "projects")
        assert (verdict.verdict, verdict.exit_code) == ("INCONCLUSIVE", 3)
        assert "  ended: the session was killed at its wall clock (returncode -1)" in verdict.lines

    def test_a_turn_with_no_result_is_inconclusive_and_named(self, tmp_path):
        out = self._driven(tmp_path, ["first", "second"], 1, returncode=0, no_result={"message": 3, "line": "second"})
        verdict = judge(out, projects=tmp_path / "projects")
        assert (verdict.verdict, verdict.exit_code) == ("INCONCLUSIVE", 3)
        assert "  ended: message 3 ('second') got no result" in verdict.lines

    def test_an_older_record_is_counted_the_same_way(self, tmp_path):
        out = self._driven(tmp_path, ["a", "b", "c"], 2, returncode=None)
        verdict = judge(out, projects=tmp_path / "projects")
        assert (verdict.verdict, verdict.exit_code) == ("INCONCLUSIVE", 3)
        assert "  ended: 2 of 3 sent message(s) got a result" in verdict.lines

    def test_a_hang_the_record_cannot_show_answered_is_inconclusive(self, tmp_path):
        out = self._driven(tmp_path, None, 3, returncode=None)
        verdict = judge(out, projects=tmp_path / "projects")
        assert (verdict.verdict, verdict.exit_code) == ("INCONCLUSIVE", 3)

    def test_a_session_that_would_not_exit_after_every_answer_is_a_fail(self, tmp_path):
        out = self._driven(tmp_path, ["a", "b"], 2, returncode=None)
        verdict = judge(out, projects=tmp_path / "projects")
        assert (verdict.verdict, verdict.exit_code) == ("FAIL (the session did not exit within 60 s of its last message)", 1)

    def test_its_verdict_stands_whatever_the_checks_say(self, tmp_path):
        out = self._driven(tmp_path, ["a", "b"], 1, returncode=0, expect={"files": [{"path": "{run}/absent", "contains": "x"}]})
        verdict = judge(out, projects=tmp_path / "projects")
        assert verdict.verdict == "INCONCLUSIVE"
        assert any(line.startswith("  FAILED  ") for line in verdict.lines)

    def test_a_run_whose_every_message_was_answered_is_judged_as_before(self, tmp_path):
        out = self._driven(tmp_path, ["a", "b"], 2, returncode=0)
        verdict = judge(out, projects=tmp_path / "projects")
        assert verdict.verdict == "PASS"
        assert not any(line.startswith("  ended: ") for line in verdict.lines)


class TestWhatAPreLaunchCheckLeaves:
    """A recording that ran a ``setup.manifest_keys`` check keeps it under ``pre_launch``."""

    PASSED = "manifest {scratch}/demo1_requirements.yaml: requirement 'demo1:2.1': present"
    FAILED = "manifest {scratch}/demo1_requirements.yaml: requirement 'demo1:7.7': absent from its requirements"

    def test_a_passing_check_is_listed_beside_the_others(self, tmp_path):
        out = _record(tmp_path, pre_launch=[[True, self.PASSED]])
        _transcript(tmp_path / "projects", tmp_path, [])
        verdict = judge(out, projects=tmp_path / "projects")
        assert verdict.exit_code == 0
        assert f"  check   {self.PASSED}" in verdict.lines
        assert [True, self.PASSED] in _verdict_file(out)["checks"]

    def test_a_failed_check_is_a_fail_and_judging_the_record_again_says_the_same(self, tmp_path):
        out = _record(tmp_path, pre_launch=[[False, self.FAILED]])
        first = judge(out, projects=tmp_path / "projects")
        second = judge(out, projects=tmp_path / "projects")
        assert first.exit_code == second.exit_code == 1, "a FAIL, never a VOID"
        assert f"  FAILED  {self.FAILED}" in first.lines
        assert first.lines == second.lines
        assert _verdict_file(out)["verdict"] == "FAIL (a pre-launch check failed; nothing was launched)"


class TestWhatACheckPathMayName:
    def test_run_expands_to_the_run_directory(self, tmp_path):
        """``{run}/debug.txt`` is where a hook's ``systemMessage`` is on disk."""
        out = _record(tmp_path, expect={"files": [{"path": "{run}/debug.txt", "absent": True}]})
        judge(out, projects=tmp_path / "projects")
        [(ok, label)] = _verdict_file(out)["checks"]
        assert (ok, label) == (True, f"file {out}/debug.txt: absent as expected")


class TestWhereTranscriptsAreRead:
    def test_a_given_projects_folder_is_where_the_transcript_is_found(self, tmp_path):
        out = _record(tmp_path, expect={"delivery": "parent"})
        _transcript(tmp_path / "elsewhere", tmp_path, [_delivery(f"[demo] {TOKEN}")])
        assert judge(out, projects=tmp_path / "elsewhere").verdict == "PASS"
        assert judge(out, projects=tmp_path / "projects").verdict == "FAIL"

    def test_left_out_it_is_read_from_the_home_directory_when_the_call_is_made(self, tmp_path, monkeypatch):
        out = _record(tmp_path, expect={"delivery": "parent"})
        _transcript(tmp_path / "home" / ".claude" / "projects", tmp_path, [_delivery(f"[demo] {TOKEN}")])
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        assert judge(out).verdict == "PASS"
