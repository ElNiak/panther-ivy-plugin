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

import argparse
import importlib.util
import json
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "scripts" / "probe" / "wire-probe.py"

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


def _limit(info: dict | None) -> dict:
    event: dict = {"type": "rate_limit_event", "uuid": "00000000-0000-0000-0000-000000000001", "session_id": SID}
    if info is not None:
        event["rate_limit_info"] = info
    return event


def _saved_run(
    wp,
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
    project = wp.PROJECTS_DIR / re.sub(r"[/.]", "-", meta["cwd"])
    project.mkdir(parents=True, exist_ok=True)
    (project / f"{SID}.jsonl").write_text("")
    return out


def _verdict(out: Path) -> dict:
    return json.loads((out / "verdict.json").read_text())


# ------------------------------------------------------------------------------ rate limit


class TestARateLimitRowIsReadByItsStatus:
    def test_the_two_statuses_of_a_healthy_stream_void_nothing(self, wp, tmp_path):
        out = _saved_run(wp, tmp_path, limits=[_limit(ALLOWED), _limit(WARNING), _limit(ALLOWED)])
        assert wp.score_run(out) == wp.EXIT_PASS

    def test_any_other_status_voids_the_run_and_cites_the_row(self, wp, tmp_path, capsys):
        out = _saved_run(wp, tmp_path, limits=[_limit(ALLOWED), _limit({**ALLOWED, "status": "rejected"})])
        assert wp.score_run(out) == wp.EXIT_VOID
        assert "VOID: rate limit: status 'rejected' at stream.jsonl:3" in capsys.readouterr().out
        assert _verdict(out)["verdict"] == "VOID"
        assert _verdict(out)["void"] == ["rate limit: status 'rejected' at stream.jsonl:3"]

    def test_a_status_the_harness_has_never_seen_is_not_assumed_to_be_harmless(self, wp, tmp_path):
        out = _saved_run(wp, tmp_path, limits=[_limit({**ALLOWED, "status": "throttled"})])
        assert wp.score_run(out) == wp.EXIT_VOID

    def test_a_row_that_names_no_status_voids_too(self, wp, tmp_path):
        out = _saved_run(wp, tmp_path, limits=[_limit(None)])
        assert wp.score_run(out) == wp.EXIT_VOID

    def test_it_voids_a_run_the_turn_cap_ended(self, wp, tmp_path):
        out = _saved_run(wp, tmp_path, limits=[_limit({**ALLOWED, "status": "rejected"})], subtype="error_max_turns")
        assert wp.score_run(out) == wp.EXIT_VOID, "a turn cap under a rate limit says nothing either"

    def test_it_voids_a_run_whose_delivery_would_have_failed(self, wp, tmp_path):
        out = _saved_run(wp, tmp_path, limits=[_limit({**ALLOWED, "status": "rejected"})], expect={"delivery": "parent"})
        assert wp.score_run(out) == wp.EXIT_VOID

    def test_without_the_limit_that_same_run_is_a_fail(self, wp, tmp_path):
        out = _saved_run(wp, tmp_path, limits=[_limit(ALLOWED)], expect={"delivery": "parent"})
        assert wp.score_run(out) == wp.EXIT_FAIL


# -------------------------------------------------------------------------------- readiness


class TestAServerACaseNeeds:
    def test_a_connected_server_is_ready_by_its_own_name(self, wp, tmp_path):
        out = _saved_run(wp, tmp_path, expect={"ready": {"servers": ["demo-tools"]}})
        assert wp.score_run(out) == wp.EXIT_PASS

    def test_its_full_name_names_it_too(self, wp, tmp_path):
        out = _saved_run(wp, tmp_path, expect={"ready": {"servers": ["plugin:demo-plugin:demo-tools"]}})
        assert wp.score_run(out) == wp.EXIT_PASS

    def test_a_server_that_failed_voids_the_run_and_says_its_status(self, wp, tmp_path, capsys):
        out = _saved_run(wp, tmp_path, expect={"ready": {"servers": ["demo-tools", "demo-lsp"]}})
        assert wp.score_run(out) == wp.EXIT_VOID
        printed = capsys.readouterr().out
        assert "VOID: not ready: MCP server 'demo-lsp' is 'failed'" in printed
        assert "'demo-tools'" not in printed

    def test_a_server_init_does_not_list_voids_the_run(self, wp, tmp_path):
        out = _saved_run(wp, tmp_path, expect={"ready": {"servers": ["demo-absent"]}})
        assert wp.score_run(out) == wp.EXIT_VOID
        assert _verdict(out)["void"] == ["not ready: MCP server 'demo-absent' is not listed in init"]

    def test_a_name_is_matched_whole_never_by_its_tail(self, wp, tmp_path):
        out = _saved_run(wp, tmp_path, expect={"ready": {"servers": ["tools"]}})
        assert wp.score_run(out) == wp.EXIT_VOID

    def test_a_server_no_case_names_may_fail_freely(self, wp, tmp_path):
        assert wp.score_run(_saved_run(wp, tmp_path)) == wp.EXIT_PASS


class TestAStartLineACaseNeeds:
    def test_a_line_the_session_printed_is_ready(self, wp, tmp_path):
        out = _saved_run(wp, tmp_path, expect={"ready": {"lines": [READY_LINE]}})
        assert wp.score_run(out) == wp.EXIT_PASS

    def test_a_regex_can_read_a_number_in_the_line(self, wp, tmp_path):
        out = _saved_run(wp, tmp_path, expect={"ready": {"lines": [r"\[demo-workspace\].*Models: [1-9]"]}})
        assert wp.score_run(out) == wp.EXIT_PASS

    def test_a_line_nothing_printed_voids_the_run_and_names_the_regex(self, wp, tmp_path, capsys):
        missing = r"\[demo-indexing\] MCP server up \(tools registered\)"
        out = _saved_run(wp, tmp_path, expect={"ready": {"lines": [READY_LINE, missing]}})
        assert wp.score_run(out) == wp.EXIT_VOID
        assert _verdict(out)["void"] == [f"not ready: no line of debug.txt matches /{missing}/"]

    def test_each_regex_needs_its_own_line_but_not_a_different_one(self, wp, tmp_path):
        out = _saved_run(wp, tmp_path, expect={"ready": {"lines": [r"MCP server ready", r"Model: ready"]}})
        assert wp.score_run(out) == wp.EXIT_PASS

    def test_a_missing_debug_log_cannot_show_readiness(self, wp, tmp_path):
        out = _saved_run(wp, tmp_path, expect={"ready": {"lines": [READY_LINE]}}, debug=None)
        assert wp.score_run(out) == wp.EXIT_VOID
        assert "debug.txt not found" in _verdict(out)["void"][0]

    def test_a_double_quote_is_stored_escaped_in_the_debug_log(self, wp, tmp_path):
        plain, escaped = r'Say "/demo status"', r'Say \\"/demo status\\"'
        assert wp.score_run(_saved_run(wp, tmp_path / "a", expect={"ready": {"lines": [escaped]}})) == wp.EXIT_PASS
        assert wp.score_run(_saved_run(wp, tmp_path / "b", expect={"ready": {"lines": [plain]}})) == wp.EXIT_VOID


class TestEveryCauseIsNamed:
    def test_a_run_void_for_two_reasons_names_both(self, wp, tmp_path):
        out = _saved_run(
            wp,
            tmp_path,
            limits=[_limit({**ALLOWED, "status": "rejected"})],
            expect={"ready": {"servers": ["demo-lsp"]}},
        )
        assert wp.score_run(out) == wp.EXIT_VOID
        assert len(_verdict(out)["void"]) == 2


# ---------------------------------------------------------------------------- the case file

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


def _resolve(wp, tmp_path: Path, monkeypatch, expect: dict, tokens: list[str] | None = None) -> dict:
    cases = tmp_path / "cases"
    cases.mkdir(exist_ok=True)
    (cases / "probe.json").write_text(json.dumps({"prompt": "go", "tokens": tokens or [], "expect": expect}))
    monkeypatch.setattr(wp, "CASES_DIR", cases)
    namespace = {**dict.fromkeys(_RUN_OPTIONS), "case": "probe", "cwd": str(tmp_path)}
    return wp._resolve_spec(argparse.Namespace(**namespace))


class TestReadinessInACaseFile:
    def test_a_well_formed_block_resolves(self, wp, tmp_path, monkeypatch):
        expect = {"ready": {"servers": ["demo-tools"], "lines": [READY_LINE]}}
        assert _resolve(wp, tmp_path, monkeypatch, expect, tokens=["t"])["expect"]["ready"] == expect["ready"]

    @pytest.mark.parametrize(
        "ready",
        [{"servers": "demo-tools"}, {"servers": [1]}, {"lines": ["("]}, {"lines": "x"}, ["demo-tools"]],
        ids=["a bare server name", "a server that is no name", "a regex that does not compile", "a bare regex", "no mapping"],
    )
    def test_a_malformed_block_is_refused_before_anything_is_launched(self, wp, tmp_path, monkeypatch, ready):
        with pytest.raises(SystemExit, match="VOID.*expect.ready"):
            _resolve(wp, tmp_path, monkeypatch, {"ready": ready}, tokens=["t"])

    def test_readiness_is_no_check_a_case_scored_by_its_checks_can_rest_on(self, wp, tmp_path, monkeypatch):
        with pytest.raises(SystemExit, match="VOID.*no check"):
            _resolve(wp, tmp_path, monkeypatch, {"scored_by": "checks", "ready": {"servers": ["demo-tools"]}})
