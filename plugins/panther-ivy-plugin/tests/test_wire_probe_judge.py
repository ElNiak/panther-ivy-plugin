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

import importlib.util
import json
import re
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

    def test_its_lines_are_what_the_command_line_prints(self, tmp_path, monkeypatch, capsys):
        out = _record(tmp_path, expect={"delivery": "parent"})
        _transcript(tmp_path / "projects", tmp_path, [_delivery(f"[demo] {TOKEN}")])
        verdict = judge(out, projects=tmp_path / "projects")
        spec = importlib.util.spec_from_file_location("wire_probe_script", PROBE / "wire-probe.py")
        script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(script)
        monkeypatch.setattr(script, "PROJECTS_DIR", tmp_path / "projects")
        assert script.score_run(out) == verdict.exit_code
        assert capsys.readouterr().out == "".join(line + "\n" for line in verdict.lines)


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
