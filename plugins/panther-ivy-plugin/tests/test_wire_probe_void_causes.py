"""Two things that make a wire-probe run VOID: a rate limit, and a session that was not ready.

A VOID run says nothing about the plugin and is launched again. Two causes of that were invisible
to the scorer, which then reported a FAIL the plugin had not earned:

* **a rate limit** -- every healthy stream holds ``rate_limit_event`` rows, so the event's
  presence means nothing; its ``status`` does. ``allowed`` and ``allowed_warning`` let the
  request through. Any other status is one this harness has never seen let a request through,
  and the run is VOID whatever the case;
* **readiness** -- a case may name, under ``expect.ready``, the MCP servers that must be
  ``connected`` in the stream's ``init`` event and regexes that must each match a line of the
  run's ``debug.txt`` (where a session's start lines are logged).

The rows built here keep the key sets of recorded rows, with neutral values.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
PROBE = PLUGIN_ROOT / "scripts" / "probe"
if str(PROBE) not in sys.path:
    sys.path.insert(0, str(PROBE))

from wire_probe import EXIT_FAIL, EXIT_PASS, EXIT_VOID, judge  # noqa: E402

SID = "11111111-2222-3333-4444-555555555555"
WINDOWS = {"five_hour": {"utilization": 0.5, "resetsAt": 1}, "seven_day": {"utilization": 0.8, "resetsAt": 2}}
ALLOWED = {
    "status": "allowed",
    "resetsAt": 1,
    "rateLimitType": "five_hour",
    "overageStatus": "rejected",
    "overageDisabledReason": "org_level_disabled",
    "isUsingOverage": False,
    "unifiedWindows": WINDOWS,
}
WARNING = {
    "status": "allowed_warning",
    "resetsAt": 2,
    "rateLimitType": "seven_day",
    "utilization": 0.8,
    "isUsingOverage": False,
    "surpassedThreshold": 0.75,
    "unifiedWindows": WINDOWS,
}
SERVERS = [
    {"name": "plugin:demo-plugin:demo-tools", "status": "connected", "source": "plugin"},
    {"name": "plugin:demo-plugin:demo-lsp", "status": "failed", "source": "plugin"},
    {"name": "plugin:other-plugin:search", "status": "needs-auth", "source": "plugin"},
]
DEBUG = (
    '2000-01-01T00:00:00.000Z [DEBUG] Hooks: Parsed initial response: {"hookSpecificOutput":'
    '{"hookEventName":"SessionStart","additionalContext":"[demo-workspace] Detected a project. '
    'MCP: starting | Models: 19 files. Say \\"/demo status\\" to begin."}}\n'
    '2000-01-01T00:00:09.000Z [DEBUG] Hooks: Parsed initial response: {"hookSpecificOutput":'
    '{"hookEventName":"SessionStart","additionalContext":"[demo-indexing] MCP server ready. '
    'Model: ready. LSP: not started"}}\n'
)
READY_LINE = r"\[demo-indexing\] MCP server ready\. Model: ready\."


@pytest.fixture
def projects(tmp_path):
    """Where the judge looks for transcripts: the test's own folder, never ~/.claude/projects."""
    return tmp_path / "projects"


def _limit(info: dict | None) -> dict:
    event: dict = {"type": "rate_limit_event", "uuid": "00000000-0000-0000-0000-000000000001", "session_id": SID}
    if info is not None:
        event["rate_limit_info"] = info
    return event


def _saved_run(
    projects: Path,
    tmp_path: Path,
    limits: list[dict] | None = None,
    expect: dict | None = None,
    subtype: str = "success",
    debug: str | None = DEBUG,
) -> Path:
    """A run directory that scores PASS unless something voids it: no delivery is expected."""
    out = tmp_path / "run"
    out.mkdir(parents=True)
    meta = {
        "session_id": SID,
        "seed_session_id": None,
        "cwd": str(tmp_path / "probe-cwd"),
        "plugin_name": "demo-plugin",
        "tokens": ["a token no hook emits"],
        "expect": {"delivery": "none", **(expect or {})},
        "ended_at": "2026-10-21T00:00:00+00:00",
    }
    (out / "run.json").write_text(json.dumps(meta))
    stream = [
        {"type": "system", "subtype": "init", "plugins": [{"name": "demo-plugin"}], "tools": [], "mcp_servers": SERVERS},
        *(limits or []),
        {"type": "result", "subtype": subtype, "num_turns": 1, "result": "done"},
    ]
    (out / "stream.jsonl").write_text("".join(json.dumps(e) + "\n" for e in stream))
    if debug is not None:
        (out / "debug.txt").write_text(debug)
    project = projects / re.sub(r"[/.]", "-", meta["cwd"])
    project.mkdir(parents=True, exist_ok=True)
    (project / f"{SID}.jsonl").write_text("")
    return out


def _verdict(out: Path) -> dict:
    return json.loads((out / "verdict.json").read_text())


# ------------------------------------------------------------------------------ rate limit


class TestARateLimitRowIsReadByItsStatus:
    def test_the_two_statuses_of_a_healthy_stream_void_nothing(self, projects, tmp_path):
        out = _saved_run(projects, tmp_path, limits=[_limit(ALLOWED), _limit(WARNING), _limit(ALLOWED)])
        assert judge(out, projects=projects).exit_code == EXIT_PASS

    def test_any_other_status_voids_the_run_and_cites_the_row(self, projects, tmp_path):
        out = _saved_run(projects, tmp_path, limits=[_limit(ALLOWED), _limit({**ALLOWED, "status": "rejected"})])
        verdict = judge(out, projects=projects)
        assert verdict.exit_code == EXIT_VOID
        assert "VOID: rate limit: status 'rejected' at stream.jsonl:3" in "\n".join(verdict.lines)
        assert _verdict(out)["verdict"] == "VOID"
        assert _verdict(out)["void"] == ["rate limit: status 'rejected' at stream.jsonl:3"]

    def test_a_status_the_harness_has_never_seen_is_not_assumed_to_be_harmless(self, projects, tmp_path):
        out = _saved_run(projects, tmp_path, limits=[_limit({**ALLOWED, "status": "throttled"})])
        assert judge(out, projects=projects).exit_code == EXIT_VOID

    def test_a_row_that_names_no_status_voids_too(self, projects, tmp_path):
        out = _saved_run(projects, tmp_path, limits=[_limit(None)])
        assert judge(out, projects=projects).exit_code == EXIT_VOID

    def test_it_voids_a_run_the_turn_cap_ended(self, projects, tmp_path):
        out = _saved_run(projects, tmp_path, limits=[_limit({**ALLOWED, "status": "rejected"})], subtype="error_max_turns")
        assert judge(out, projects=projects).exit_code == EXIT_VOID, "a turn cap under a rate limit says nothing either"

    def test_it_voids_a_run_whose_delivery_would_have_failed(self, projects, tmp_path):
        out = _saved_run(projects, tmp_path, limits=[_limit({**ALLOWED, "status": "rejected"})], expect={"delivery": "parent"})
        assert judge(out, projects=projects).exit_code == EXIT_VOID

    def test_without_the_limit_that_same_run_is_a_fail(self, projects, tmp_path):
        out = _saved_run(projects, tmp_path, limits=[_limit(ALLOWED)], expect={"delivery": "parent"})
        assert judge(out, projects=projects).exit_code == EXIT_FAIL


# -------------------------------------------------------------------------------- readiness


class TestAServerACaseNeeds:
    def test_a_connected_server_is_ready_by_its_own_name(self, projects, tmp_path):
        out = _saved_run(projects, tmp_path, expect={"ready": {"servers": ["demo-tools"]}})
        assert judge(out, projects=projects).exit_code == EXIT_PASS

    def test_its_full_name_names_it_too(self, projects, tmp_path):
        out = _saved_run(projects, tmp_path, expect={"ready": {"servers": ["plugin:demo-plugin:demo-tools"]}})
        assert judge(out, projects=projects).exit_code == EXIT_PASS

    def test_a_server_that_failed_voids_the_run_and_says_its_status(self, projects, tmp_path):
        out = _saved_run(projects, tmp_path, expect={"ready": {"servers": ["demo-tools", "demo-lsp"]}})
        verdict = judge(out, projects=projects)
        assert verdict.exit_code == EXIT_VOID
        printed = "\n".join(verdict.lines)
        assert "VOID: not ready: MCP server 'demo-lsp' is 'failed'" in printed
        assert "'demo-tools'" not in printed

    def test_a_server_init_does_not_list_voids_the_run(self, projects, tmp_path):
        out = _saved_run(projects, tmp_path, expect={"ready": {"servers": ["demo-absent"]}})
        assert judge(out, projects=projects).exit_code == EXIT_VOID
        assert _verdict(out)["void"] == ["not ready: MCP server 'demo-absent' is not listed in init"]

    def test_a_name_is_matched_whole_never_by_its_tail(self, projects, tmp_path):
        out = _saved_run(projects, tmp_path, expect={"ready": {"servers": ["tools"]}})
        assert judge(out, projects=projects).exit_code == EXIT_VOID

    def test_a_server_no_case_names_may_fail_freely(self, projects, tmp_path):
        assert judge(_saved_run(projects, tmp_path), projects=projects).exit_code == EXIT_PASS


class TestAStartLineACaseNeeds:
    def test_a_line_the_session_printed_is_ready(self, projects, tmp_path):
        out = _saved_run(projects, tmp_path, expect={"ready": {"lines": [READY_LINE]}})
        assert judge(out, projects=projects).exit_code == EXIT_PASS

    def test_a_regex_can_read_a_number_in_the_line(self, projects, tmp_path):
        out = _saved_run(projects, tmp_path, expect={"ready": {"lines": [r"\[demo-workspace\].*Models: [1-9]"]}})
        assert judge(out, projects=projects).exit_code == EXIT_PASS

    def test_a_line_nothing_printed_voids_the_run_and_names_the_regex(self, projects, tmp_path):
        missing = r"\[demo-indexing\] MCP server up \(tools registered\)"
        out = _saved_run(projects, tmp_path, expect={"ready": {"lines": [READY_LINE, missing]}})
        assert judge(out, projects=projects).exit_code == EXIT_VOID
        assert _verdict(out)["void"] == [f"not ready: no line of debug.txt matches /{missing}/"]

    def test_each_regex_needs_its_own_line_but_not_a_different_one(self, projects, tmp_path):
        out = _saved_run(projects, tmp_path, expect={"ready": {"lines": [r"MCP server ready", r"Model: ready"]}})
        assert judge(out, projects=projects).exit_code == EXIT_PASS

    def test_a_missing_debug_log_cannot_show_readiness(self, projects, tmp_path):
        out = _saved_run(projects, tmp_path, expect={"ready": {"lines": [READY_LINE]}}, debug=None)
        assert judge(out, projects=projects).exit_code == EXIT_VOID
        assert "debug.txt not found" in _verdict(out)["void"][0]

    def test_a_double_quote_is_stored_escaped_in_the_debug_log(self, projects, tmp_path):
        plain, escaped = r'Say "/demo status"', r'Say \\"/demo status\\"'
        assert judge(_saved_run(projects, tmp_path / "a", expect={"ready": {"lines": [escaped]}}), projects=projects).exit_code == EXIT_PASS
        assert judge(_saved_run(projects, tmp_path / "b", expect={"ready": {"lines": [plain]}}), projects=projects).exit_code == EXIT_VOID


class TestEveryCauseIsNamed:
    def test_a_run_void_for_two_reasons_names_both(self, projects, tmp_path):
        out = _saved_run(
            projects,
            tmp_path,
            limits=[_limit({**ALLOWED, "status": "rejected"})],
            expect={"ready": {"servers": ["demo-lsp"]}},
        )
        assert judge(out, projects=projects).exit_code == EXIT_VOID
        assert len(_verdict(out)["void"]) == 2


# ---------------------------------------------------------------------------- the case file

