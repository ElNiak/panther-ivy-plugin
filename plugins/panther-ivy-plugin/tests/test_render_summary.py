"""Tests for render/summary/main.py, the SessionEnd session summary.

Until 2026-09-23 this hook ran on Stop and put its text in the systemMessage;
it now runs once at SessionEnd, writes ``session-summary.md`` into the
session's observability directory, and its systemMessage is the T1 line
naming that file (style-composition map, tickets 06 and 10). The tests read
the file through the path the line names.
"""

import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest
import yaml

from tests._hook_run import plugin_python, run_hook_script

pytestmark = pytest.mark.unit

SCRIPT = str(
    Path(__file__).resolve().parent.parent / "hooks" / "scripts" / "render/summary/main.py"
)
PLUGIN_ROOT = str(Path(__file__).resolve().parent.parent)


_DEFAULT_SESSION_ID = "test-render-summary-default"

_T1_PREFIX = "[ivy-summary] recorded session summary ("

#: ``run_hook``'s default for the payload's session: the environment's.
_SAME = object()


def _summary_text(output: dict | None) -> str:
    """Read the summary file the T1 line names; fail loudly if there is none."""
    assert output is not None, "the hook must not be silent"
    msg = output.get("systemMessage", "")
    assert msg.startswith(_T1_PREFIX), f"expected the T1 summary line, got: {msg!r}"
    return Path(msg.rsplit(" to ", 1)[1]).read_text()


def _seed_rows(tmp_path: Path, rows: list[dict], protocol: str = "bgp") -> None:
    """Write journal rows into one home, the way the writers file them."""
    state_dir = tmp_path / "protocol-testing" / protocol / ".panther-ivy"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "workflow-journal.yaml").write_text(yaml.safe_dump(rows))


def run_hook(
    tmp_path: Path,
    workflow: str | None = None,
    phase: str | None = None,
    ivy_files: dict[str, str] | None = None,
    events_jsonl: str | None = None,
    *,
    session_active: bool = True,
    session_id: str = _DEFAULT_SESSION_ID,
    stop_hook_active: bool = False,
    payload_session: object = _SAME,
) -> dict | None:
    """Run the hook with given state, return parsed JSON or None.

    ``session_id`` names the environment's session and the activity flag's
    directory; the payload's ``session_id`` follows it unless
    ``payload_session`` says otherwise, and None omits the key (hook-review
    ticket 47).
    """
    env = {
        "CLAUDE_PLUGIN_ROOT": PLUGIN_ROOT,
        "IVY_WORKSPACE_ROOT": str(tmp_path),
        "IVY_SESSION_ID": session_id,
        "TMPDIR": str(tmp_path),
    }

    if session_active:
        flag_dir = tmp_path / "observability" / "sessions" / session_id
        flag_dir.mkdir(parents=True, exist_ok=True)
        (flag_dir / "session-activity").touch()

    proto_dir = tmp_path / "protocol-testing"
    proto_dir.mkdir(exist_ok=True)

    # Ensure a scope anchor so _is_under_protocol_testing() can resolve .ivy files.
    bgp_panther_dir = proto_dir / "bgp" / ".panther-ivy"
    bgp_panther_dir.mkdir(parents=True, exist_ok=True)

    if workflow:
        state = {"workflow": workflow}
        if phase:
            state["phase"] = phase
        (bgp_panther_dir / "active-workflow").write_text(yaml.safe_dump(state))

    # Initialize a real git repo so find_modified_ivy_files() works
    subprocess.run(["git", "init"], cwd=str(tmp_path), capture_output=True, env=os.environ.copy())
    subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=str(tmp_path), capture_output=True, env=os.environ.copy())
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(tmp_path), capture_output=True, env=os.environ.copy())
    # Create initial commit so HEAD exists
    (tmp_path / ".gitkeep").write_text("")
    subprocess.run(["git", "add", ".gitkeep"], cwd=str(tmp_path), capture_output=True, env=os.environ.copy())
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(tmp_path), capture_output=True, env=os.environ.copy())

    if ivy_files:
        for name, content in ivy_files.items():
            f = tmp_path / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(content)
        # Stage the ivy files so git diff HEAD shows them
        subprocess.run(["git", "add", "-A"], cwd=str(tmp_path), capture_output=True, env=os.environ.copy())

    if events_jsonl:
        obs_dir = tmp_path / ".observability" / "sessions" / "test-session"
        obs_dir.mkdir(parents=True, exist_ok=True)
        (obs_dir / "hook-events.jsonl").write_text(events_jsonl)
        env["IVY_OBSERVABILITY_DIR"] = str(tmp_path / ".observability" / "sessions")

    # The payload names the session, as the runtime's always does: an id from
    # the environment alone is ambient, and the outcome record then writes no
    # row and says so ahead of the line these cases pin (hook-review ticket 44).
    named = session_id if payload_session is _SAME else payload_session
    payload: dict = {} if named is None else {"session_id": named}
    if stop_hook_active:
        payload["stop_hook_active"] = True
    proc = run_hook_script(SCRIPT, payload, env=env, cwd=tmp_path, timeout=10, raw=True)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout) if proc.stdout.strip() else None


class TestNoModifiedFiles:
    def test_emits_noop(self, tmp_path):
        # Strict-literal scope: no .ivy files modified produces an
        # [ivy-noop] systemMessage rather than total silence so the user
        # sees the Stop hook ran.
        output = run_hook(tmp_path)
        assert output is not None
        assert output.get("systemMessage", "").startswith("[ivy-noop]")
        assert "hookSpecificOutput" not in output or (
            "additionalContext" not in output["hookSpecificOutput"]
        )


class TestLintDetection:
    def test_detects_missing_lang_header(self, tmp_path):
        output = run_hook(
            tmp_path,
            ivy_files={"protocol-testing/bgp/test.ivy": "include order\n# no lang header\n"},
        )
        text = _summary_text(output)
        assert "missing #lang header" in text


class TestCheckLintStripsStringsAndCommentsInOnePass:
    """Hook-review ticket 44: ``check_lint`` had ``lint/ivy.py``'s finding (1).

    It stripped ``#.*`` before string literals, so a ``#`` inside a string ate
    the rest of its line -- closing brace included -- and a balanced file was
    reported as ``unbalanced braces``. Ticket 30 fixed the same bug in
    ``posttooluse/lint/ivy.py`` (plugin ``4f08af1``); the summary reuses that
    one alternation rather than carrying a third stripper. The brace sits on
    the SAME line as the ``#``: on the next line the old order would still have
    balanced, and the case would prove nothing.
    """

    @staticmethod
    def _check_lint(monkeypatch):
        monkeypatch.syspath_prepend(str(Path(PLUGIN_ROOT) / "hooks" / "scripts"))
        from render.summary.helpers import check_lint

        return check_lint

    def test_a_hash_inside_a_string_is_not_a_comment(self, monkeypatch):
        check_lint = self._check_lint(monkeypatch)
        content = '#lang ivy1.7\nobject o = { attribute a = "a#b" }\n'
        assert check_lint(content) == []

    def test_a_brace_inside_a_comment_is_still_ignored(self, monkeypatch):
        check_lint = self._check_lint(monkeypatch)
        content = "#lang ivy1.7\nobject o = { } # a stray { in a comment\n"
        assert check_lint(content) == []

    def test_a_real_imbalance_is_still_reported(self, monkeypatch):
        check_lint = self._check_lint(monkeypatch)
        content = '#lang ivy1.7\nobject o = { attribute a = "a#b"\n'
        assert check_lint(content) == ["unbalanced braces (1/0)"]


class TestClaimCounting:
    def test_counts_resolved_claims(self, tmp_path):
        output = run_hook(
            tmp_path,
            ivy_files={"protocol-testing/bgp/test.ivy": "#lang ivy1.7\n# RESOLVED(rfc9000:4.1) confirmed\n"},
        )
        assert "Claim markers: 1 confirmed" in _summary_text(output)

    def test_counts_a_deferred_line_naming_its_ticket(self, tmp_path):
        output = run_hook(
            tmp_path,
            ivy_files={
                "protocol-testing/bgp/test.ivy": (
                    "#lang ivy1.7\n#    require x;  # DEFERRED t-0123456789ab\n"
                )
            },
        )
        assert "Claim markers: 1 deferred" in _summary_text(output)

    def test_one_marker_of_each_kind_gives_the_whole_line_in_its_order(self, tmp_path):
        """The six kinds are shown in the table's order, not in the file's."""
        output = run_hook(
            tmp_path,
            ivy_files={
                "protocol-testing/bgp/test.ivy": (
                    "#lang ivy1.7\n"
                    "# RESOLVED(2026-01-01): a\n"
                    "# IUT_FINDING(2026-01-01): b\n"
                    "# GUARD_ADDED(2026-01-01): c\n"
                    "#    require x;  # DEFERRED t-0123456789ab\n"
                    "# KNOWN_DEVIATION(2026-01-01): d\n"
                    "# N/A(2026-01-01): e\n"
                )
            },
        )
        assert (
            "- Claim markers: 1 confirmed, 1 IUT findings, 1 guards added, 1 deferred, "
            "1 N/A, 1 known deviations"
        ) in _summary_text(output).splitlines()

    def test_a_kind_added_to_the_table_is_counted_and_labelled(self, monkeypatch, tmp_path):
        """Each kind is named once, so a kind added to the table needs nothing else.

        The counter counts it and the claims line shows it with its label; with a
        separate list of labels it was counted and then dropped without a word.
        """
        monkeypatch.syspath_prepend(str(Path(PLUGIN_ROOT) / "hooks" / "scripts"))
        monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "observability"))
        from render.summary import build, helpers

        monkeypatch.setitem(
            helpers.CLAIM_KINDS,
            "probe_kind",
            (re.compile(r"PROBE_KIND\("), "probe kinds"),
        )
        ivy = tmp_path / "probe.ivy"
        ivy.write_text("#lang ivy1.7\n# PROBE_KIND(2026-01-01): a\n")

        assert helpers.count_claims(ivy.read_text())["probe_kind"] == 1
        fields = build.session_fields(
            [str(ivy)], {"session_id": "claim-kinds-table", "cwd": str(tmp_path)}
        )
        assert fields["claims"] == "1 probe kinds"


class TestTheDeferredLocatorHasOneForm:
    """A deferred site carries one `# DEFERRED t-<12 hex>` line naming its work ticket.

    The reason lives in the ticket's deferral, so the line carries the id and nothing else,
    and the counter reads that one form only: a dated form or a `//` line (which Ivy does not
    read as a comment) is not a deferral.
    """

    @staticmethod
    def _count_claims(monkeypatch):
        monkeypatch.syspath_prepend(str(Path(PLUGIN_ROOT) / "hooks" / "scripts"))
        from render.summary.helpers import count_claims

        return count_claims

    def test_the_ticket_line_counts(self, monkeypatch):
        count_claims = self._count_claims(monkeypatch)
        assert count_claims("require x;  # DEFERRED t-0123456789ab\n")["deferred"] == 1

    @pytest.mark.parametrize(
        "line",
        [
            "# DEFERRED(2026-01-01): later\n",
            "// DEFERRED 2026-01-01: later\n",
            "# DEFERRED t-0123\n",
            "# DEFERRED bgp/t-0123456789ab\n",
            "# DEFERRED t-0123456789abcd\n",
        ],
    )
    def test_no_other_form_counts(self, monkeypatch, line):
        count_claims = self._count_claims(monkeypatch)
        assert count_claims(line)["deferred"] == 0


def _row(ts, type_, payload, session_id=_DEFAULT_SESSION_ID, workflow="refine"):
    return {
        "ts": ts,
        "type": type_,
        "workflow": workflow,
        "phase": "3",
        "event_id": f"ev-{ts}",
        "session_id": session_id,
        "payload": payload,
    }


class TestWorkflowSections:
    """One section per workflow this session ran, from its own journal rows."""

    def test_a_refine_run_renders_its_section(self, tmp_path):
        _seed_rows(
            tmp_path,
            [
                _row("2026-09-23T09:00:00+00:00", "phase_transition", {"from": "2", "to": "3"}),
                _row("2026-09-23T09:05:00+00:00", "verify_result", {"status": "FAIL", "isolate": "this"}),
                _row(
                    "2026-09-23T09:07:00+00:00",
                    "progress",
                    {"kind": "agent_dispatch_start", "agent": "ivy-builder-agent"},
                ),
            ],
        )
        output = run_hook(tmp_path)
        assert output["systemMessage"].startswith(
            "[ivy-summary] recorded session summary (1 workflow section(s))"
        )
        text = _summary_text(output)
        assert "## Refine (bgp)" in text
        assert "- Verification: 1 FAIL" in text
        assert "- Failed isolates: this" in text
        assert "- Specialists dispatched: ivy-builder-agent" in text
        # The label holds at a turn end and at the session's end alike.
        assert "outcome: still active" in text
        assert "at session end" not in text
        # Empty fields drop their line rather than print an empty label.
        assert "Gate verdicts" not in text

    def test_a_peers_rows_are_not_this_sessions_summary(self, tmp_path):
        _seed_rows(
            tmp_path,
            [
                _row("2026-09-23T09:05:00+00:00", "verify_result",
                     {"status": "FAIL", "isolate": "mine"}),
                _row("2026-09-23T09:06:00+00:00", "verify_result",
                     {"status": "PASS", "isolate": "theirs"}, session_id="sess-peer"),
            ],
        )
        text = _summary_text(run_hook(tmp_path))
        assert "- Verification: 1 FAIL" in text
        assert "theirs" not in text and "PASS" not in text

    def test_consecutive_workflows_become_separate_sections(self, tmp_path):
        _seed_rows(
            tmp_path,
            [
                _row("2026-09-23T09:00:00+00:00", "decision", {"summary": "a", "context": "b"}),
                _row("2026-09-23T10:00:00+00:00", "workflow_ended",
                     {"outcome": "completed", "workflow": "refine", "last_phase": "4"}),
                _row("2026-09-23T10:05:00+00:00", "iut_result",
                     {"iut": "picoquic", "verdict": "NON_COMPLIANT"}, workflow="experiment"),
            ],
        )
        output = run_hook(tmp_path)
        assert "(2 workflow section(s))" in output["systemMessage"]
        text = _summary_text(output)
        assert text.index("## Refine (bgp)") < text.index("## Experiment (bgp)")
        assert "outcome: completed" in text
        assert "- IUT results: picoquic NON_COMPLIANT" in text

    def test_a_run_whose_workflow_has_no_template_is_left_out_and_a_warning_says_so(
        self, tmp_path
    ):
        """No stand-in section, no count, and one warning per workflow and home.

        A workflow name outside the templated set reaches the journal when a
        ``set`` names one (both writers warn and still write it), and every row
        filed while that flag is live carries it.
        """
        _seed_rows(
            tmp_path,
            [
                _row(
                    "2026-10-20T09:00:00+00:00",
                    "verify_result",
                    {"status": "FAIL", "isolate": "this"},
                ),
                _row(
                    "2026-10-20T09:10:00+00:00",
                    "decision",
                    {"summary": "a", "context": "b"},
                    workflow="scaffold",
                ),
                _row(
                    "2026-10-20T09:20:00+00:00",
                    "verify_result",
                    {"status": "PASS", "isolate": "other"},
                ),
                _row(
                    "2026-10-20T09:30:00+00:00",
                    "decision",
                    {"summary": "c", "context": "d"},
                    workflow="scaffold",
                ),
            ],
        )
        output = run_hook(tmp_path)
        msg = output["systemMessage"]
        # The two refine runs render; the two scaffold runs are not counted.
        assert "[ivy-summary] recorded session summary (2 workflow section(s))" in msg
        text = Path(msg.rsplit(" to ", 1)[1]).read_text()
        assert "## Refine (bgp)" in text
        assert "## scaffold" not in text
        template = Path(PLUGIN_ROOT) / "styles" / "summaries" / "scaffold.md"
        warning = (
            f"[ivy-summary] workflow 'scaffold' in bgp has no summary template at "
            f"{template}; its run is left out of the summary"
        )
        assert msg.count(warning) == 1, msg


_PER_ACTION_FAIL = {
    "status": "FAIL",
    "isolate": "this",
    "action": "hold_timer_expired",
    "reason": "check_failed",
}
_PER_ACTION_PASS = {"status": "PASS", "isolate": "this", "action": "keepalive"}


def _verdict(ts, gate, verdict, vote, workflow="refine", **more):
    payload = {"gate": gate, "verdict": verdict, "vote": vote, **more}
    return _row(ts, "gate_verdict", payload, workflow=workflow)


class TestAGateClosedAgain:
    """A late critic reply files a second verdict of one vote, which is listed once."""

    FIRST = _verdict("2026-09-23T09:00:00+00:00", "g4", "abstain", "3-of-3")
    OTHER = _verdict("2026-09-23T09:01:00+00:00", "g2", "sound", "3-of-3")
    AGAIN = _verdict(
        "2026-09-23T09:02:00+00:00",
        "g4",
        "abstain",
        "2-of-3",
        supersedes=FIRST["event_id"],
    )
    LAST = _verdict(
        "2026-09-23T09:03:00+00:00",
        "g4",
        "sound",
        "2-of-3",
        supersedes=AGAIN["event_id"],
    )

    def test_it_is_listed_once_with_its_last_verdict(self, tmp_path):
        _seed_rows(tmp_path, [self.FIRST, self.OTHER, self.AGAIN, self.LAST])
        text = _summary_text(run_hook(tmp_path))
        assert "- Gate verdicts: g4 sound (2-of-3); g2 sound (3-of-3)\n" in text

    def test_the_run_that_asked_for_the_vote_lists_it(self, tmp_path):
        """A late row keeps its first vote's workflow, whatever ran in between."""
        between = _row(
            "2026-09-23T09:01:30+00:00",
            "iut_result",
            {"iut": "picoquic", "verdict": "COMPLIANT"},
            workflow="experiment",
        )
        _seed_rows(tmp_path, [self.FIRST, between, self.AGAIN, self.LAST])
        output = run_hook(tmp_path)
        assert "(2 workflow section(s))" in output["systemMessage"]
        text = _summary_text(output)
        assert text.count("g4 ") == 1
        assert text.index("g4 sound (2-of-3)") < text.index("## Experiment (bgp)")

    @pytest.mark.parametrize("named", ["0123456789ab", ["x"], None])
    def test_a_verdict_that_names_no_row_of_this_session_stands_alone(
        self, tmp_path, named
    ):
        again = _verdict(
            "2026-09-23T09:02:00+00:00", "g4", "sound", "2-of-3", supersedes=named
        )
        _seed_rows(tmp_path, [self.FIRST, again])
        text = _summary_text(run_hook(tmp_path))
        assert "g4 abstain (3-of-3); g4 sound (2-of-3)\n" in text

    def test_the_first_row_keeps_all_but_its_payload(self, monkeypatch):
        """The late row can stand in another home, workflow and phase."""
        monkeypatch.syspath_prepend(str(Path(PLUGIN_ROOT) / "hooks" / "scripts"))
        from render.summary.helpers import votes_closed_once

        late = {**self.AGAIN, "workflow": "experiment", "phase": "3"}
        ((home, row),) = votes_closed_once([("bgp", self.FIRST), ("plugin", late)])
        assert home == "bgp"
        assert row == {**self.FIRST, "payload": late["payload"]}

    @pytest.mark.parametrize("event_id", [None, ["x"], {"x": 1}])
    def test_two_votes_of_rows_with_no_usable_id_are_both_listed(
        self, tmp_path, event_id
    ):
        rows = [self.FIRST, self.OTHER]
        _seed_rows(tmp_path, [{**row, "event_id": event_id} for row in rows])
        text = _summary_text(run_hook(tmp_path))
        assert "g4 abstain (3-of-3); g2 sound (3-of-3)\n" in text


class TestPerActionVerification:
    """Controller Ruling 28: a per-action row is never a whole-isolate word.

    The summary folds outcomes, so map #9's 33 ruling 2 binds it. A per-action
    ``verify_result`` row (Engine Landing 22) carries ``action``
    beside ``isolate``: it checked one action's preservation of the invariants,
    never the isolate. Until the ruling a per-action FAIL of
    ``hold_timer_expired`` plus a per-action PASS rendered ``1 FAIL, 1 PASS``
    and ``Failed isolates: this``.
    """

    @staticmethod
    def _helpers(monkeypatch):
        monkeypatch.syspath_prepend(str(Path(PLUGIN_ROOT) / "hooks" / "scripts"))
        from render.summary import helpers

        return helpers

    @staticmethod
    def _fields(helpers, payloads: list[dict]) -> dict[str, str]:
        rows = [
            _row(f"2026-10-04T09:0{i}:00+00:00", "verify_result", p)
            for i, p in enumerate(payloads)
        ]
        return helpers.run_fields("bgp", "refine", rows)

    def test_a_per_action_fail_is_never_a_bare_isolate_failure(self, monkeypatch):
        """The reviewer's case: the FAIL names its action, the counts stand apart."""
        fields = self._fields(
            self._helpers(monkeypatch), [_PER_ACTION_FAIL, _PER_ACTION_PASS]
        )
        assert fields["verify_failed"] == "this (action hold_timer_expired)"
        assert fields["verify_summary"] == "per-action: 1 FAIL, 1 PASS"

    def test_per_action_rows_are_counted_apart_from_whole_isolate_rows(
        self, monkeypatch
    ):
        """A whole-isolate PASS and per-action rows are two groups, never one sum."""
        fields = self._fields(
            self._helpers(monkeypatch),
            [{"status": "PASS", "isolate": "this"}, _PER_ACTION_FAIL, _PER_ACTION_PASS],
        )
        assert fields["verify_summary"] == "1 PASS; per-action: 1 FAIL, 1 PASS"
        assert fields["verify_failed"] == "this (action hold_timer_expired)"

    def test_a_whole_isolate_and_a_per_action_failure_are_listed_apart(
        self, monkeypatch
    ):
        """The isolate's own FAIL and its action's FAIL are two entries; a seed is not."""
        fields = self._fields(
            self._helpers(monkeypatch),
            [
                {"status": "FAIL", "isolate": "this", "reason": "check_failed"},
                _PER_ACTION_FAIL,
                dict(_PER_ACTION_FAIL, seed=5),
            ],
        )
        assert fields["verify_failed"] == "this, this (action hold_timer_expired)"
        assert fields["verify_summary"] == "1 FAIL; per-action: 2 FAIL"

    def test_whole_isolate_rows_are_unchanged(self, monkeypatch):
        """A run with no per-action row renders exactly as before the ruling."""
        fields = self._fields(
            self._helpers(monkeypatch),
            [
                {"status": "FAIL", "isolate": "this", "reason": "check_failed"},
                {"status": "PASS", "isolate": "c"},
                {"status": "FAIL", "isolate": "d", "reason": "check_failed"},
            ],
        )
        assert fields["verify_summary"] == "2 FAIL, 1 PASS"
        assert fields["verify_failed"] == "this, d"

    def test_no_verify_rows_leave_both_fields_empty(self, monkeypatch):
        """A run is never empty, so it holds one row that is not a verify_result."""
        rows = [_row("2026-10-04T09:00:00+00:00", "decision", {"summary": "a", "context": "b"})]
        fields = self._helpers(monkeypatch).run_fields("bgp", "refine", rows)
        assert (fields["verify_summary"], fields["verify_failed"]) == ("", "")

    @pytest.mark.parametrize("template", ["refine", "build", "review"])
    def test_every_template_naming_the_fields_renders_them(self, monkeypatch, template):
        """The three templates that name the fields still read as one line each."""
        helpers = self._helpers(monkeypatch)
        fields = self._fields(
            helpers,
            [{"status": "PASS", "isolate": "this"}, _PER_ACTION_FAIL, _PER_ACTION_PASS],
        )
        source = (
            Path(PLUGIN_ROOT) / "styles" / "summaries" / f"{template}.md"
        ).read_text()
        lines = helpers.render_template(source, fields).splitlines()
        assert any(
            line.startswith("- Verification") and line.endswith(": 1 PASS; per-action: 1 FAIL, 1 PASS")
            for line in lines
        ), lines
        if template == "refine":
            assert "- Failed isolates: this (action hold_timer_expired)" in lines

    def test_the_session_summary_file_labels_the_action(self, tmp_path):
        """The reviewer's case, end to end through the SessionEnd hook."""
        _seed_rows(
            tmp_path,
            [
                _row("2026-10-04T09:00:00+00:00", "verify_result", _PER_ACTION_FAIL),
                _row("2026-10-04T09:01:00+00:00", "verify_result", _PER_ACTION_PASS),
            ],
        )
        lines = _summary_text(run_hook(tmp_path)).splitlines()
        assert "- Verification: per-action: 1 FAIL, 1 PASS" in lines
        assert "- Failed isolates: this (action hold_timer_expired)" in lines
        assert "- Failed isolates: this" not in lines


def _two_homes(monkeypatch, tmp_path: Path) -> tuple[str, str]:
    """Make and return the homes of ``bgp`` and ``quic`` in the test's own workspace."""
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
    homes = [tmp_path / "protocol-testing" / name for name in ("bgp", "quic")]
    for home in homes:
        home.mkdir(parents=True)
    return str(homes[0]), str(homes[1])


class TestAnUnreadableJournal:
    """Engine Landing 22's P3: ``session_rows``' broad handler keeps failing open, loudly."""

    def test_its_rows_are_left_out_and_a_warning_says_so(self, monkeypatch, tmp_path):
        """The other homes still render; the warning names the home and the cause."""
        monkeypatch.syspath_prepend(str(Path(PLUGIN_ROOT) / "hooks" / "scripts"))
        from lib.hook_utils import drain_warnings
        from render.summary import helpers

        bad, good = _two_homes(monkeypatch, tmp_path)

        def entries(home, last_n):
            if home == bad:
                raise ValueError("torn yaml")
            if home != good:
                return []
            return [_row("2026-10-04T09:00:00+00:00", "decision", {"summary": "a", "context": "b"})]

        monkeypatch.setattr(helpers, "get_journal_entries", entries)
        drain_warnings()
        rows = helpers.session_rows(_DEFAULT_SESSION_ID)
        assert [label for label, _row_ in rows] == ["quic"]
        warnings = drain_warnings()
        assert any(
            f"[ivy-summary] journal in {bad} not read (ValueError: torn yaml)" in w
            for w in warnings
        ), warnings


class TestAPayloadNamingNoSession:
    """Hook-review ticket 47, site 1: the summary is the PAYLOAD's session's.

    The session came from the ambient chain, so a SessionEnd naming none took
    ``IVY_SESSION_ID`` -- a peer -- read the peer's journal rows as activity,
    and wrote a summary into the PEER's record slot. Now nothing is written and
    the line says why.
    """

    @pytest.mark.parametrize(
        "payload_session", [None, "unknown"], ids=["absent", "literal-unknown"]
    )
    def test_nothing_is_written_and_the_line_says_why(self, tmp_path, payload_session):
        _seed_rows(
            tmp_path,
            [
                _row(
                    "2026-09-29T09:05:00+00:00",
                    "verify_result",
                    {"status": "FAIL", "isolate": "this"},
                    session_id="peer",
                ),
            ],
        )
        output = run_hook(tmp_path, session_id="peer", payload_session=payload_session)

        written = sorted(str(p) for p in tmp_path.rglob("session-summary.md"))
        msg = (output or {}).get("systemMessage", "")
        assert (
            written == []
        ), f"a summary was written under the peer: {written}; {msg!r}"
        # `in`, not `startswith`: a sessionless run's outcome-record warning
        # is drained ahead of the hook's own text (hook-review ticket 44).
        assert (
            "[ivy-noop] the hook input names no session — no summary written" in msg
        ), msg


class TestFallbackBehavior:
    def test_no_workflow_renders_the_general_section_only(self, tmp_path):
        output = run_hook(
            tmp_path,
            ivy_files={"protocol-testing/bgp/test.ivy": "#lang ivy1.7\nrelation foo(X:t)\n"},
        )
        assert "(0 workflow section(s))" in output["systemMessage"]
        text = _summary_text(output)
        assert "## Files and tools" in text
        assert "- .ivy files modified: 1" in text


def _run_hook_with_activity(
    tmp_path: Path,
    *,
    session_active: bool = False,
    ivy_files: dict[str, str] | None = None,
    session_id: str = "test-render-summary-42",
) -> dict | None:
    """Variant of run_hook that controls the session-activity flag."""
    flag_dir = tmp_path / "observability" / "sessions" / session_id
    if session_active:
        flag_dir.mkdir(parents=True, exist_ok=True)
        (flag_dir / "session-activity").touch()

    subprocess.run(["git", "init"], cwd=str(tmp_path), capture_output=True, env=os.environ.copy())
    subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=str(tmp_path), capture_output=True, env=os.environ.copy())
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(tmp_path), capture_output=True, env=os.environ.copy())
    (tmp_path / ".gitkeep").write_text("")
    subprocess.run(["git", "add", ".gitkeep"], cwd=str(tmp_path), capture_output=True, env=os.environ.copy())
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(tmp_path), capture_output=True, env=os.environ.copy())

    if ivy_files:
        for name, content in ivy_files.items():
            f = tmp_path / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(content)
        subprocess.run(["git", "add", "-A"], cwd=str(tmp_path), capture_output=True, env=os.environ.copy())

    env = {
        "CLAUDE_PLUGIN_ROOT": PLUGIN_ROOT,
        "IVY_WORKSPACE_ROOT": str(tmp_path),
        "IVY_SESSION_ID": session_id,
        "TMPDIR": str(tmp_path),
    }
    return run_hook_script(
        SCRIPT, {"session_id": session_id}, env=env, cwd=tmp_path, timeout=10
    ) or None


class TestActivityGate:
    def test_emits_noop_when_flag_absent(self, tmp_path):
        """With no activity flag, hook is silent regardless of .ivy files."""
        output = _run_hook_with_activity(
            tmp_path,
            session_active=False,
            ivy_files={"protocol-testing/bgp/.panther-ivy/.keep": "",
                       "protocol-testing/bgp/test.ivy": "#lang ivy1.7\nrelation foo(X:t)\n"},
        )
        assert output is not None
        assert output.get("systemMessage", "").startswith("[ivy-noop]"), (
            "render-summary should be silent when session is inactive"
        )

    def test_emits_summary_when_flag_present(self, tmp_path):
        """With activity flag set and .ivy files under protocol-testing, emits summary."""
        panther_ivy_dir = tmp_path / "protocol-testing" / "bgp" / ".panther-ivy"
        panther_ivy_dir.mkdir(parents=True, exist_ok=True)
        output = _run_hook_with_activity(
            tmp_path,
            session_active=True,
            ivy_files={"protocol-testing/bgp/test.ivy": "#lang ivy1.7\nrelation foo(X:t)\n"},
        )
        assert "- .ivy files modified: 1" in _summary_text(output), (
            "render-summary should write a summary when session is active and .ivy files exist"
        )


class TestANameThatIsNotUtf8:
    """Git lists names as bytes; one such name in the repository ended the whole hook."""

    @pytest.fixture
    def workspace(self, tmp_path: Path) -> Path:
        """A workspace with one changed model and, in the index, two names in Latin-1."""
        folder = "protocol-testing/bgp"
        (tmp_path / folder / ".panther-ivy").mkdir(parents=True)
        output = _run_hook_with_activity(tmp_path)
        assert output is not None
        blob = subprocess.run(
            ["git", "hash-object", "-w", "--stdin"], cwd=tmp_path, input=b"object x = {\n",
            capture_output=True, check=True, env=os.environ.copy(),
        ).stdout.strip()
        rows = b"".join(
            b"100644 " + blob + b"\t" + name + b"\0"
            for name in (b"caf\xe9.txt", folder.encode() + b"/caf\xe9.ivy")
        )
        subprocess.run(
            ["git", "update-index", "-z", "--index-info"], cwd=tmp_path, input=rows,
            check=True, env=os.environ.copy(),
        )
        return tmp_path

    def test_the_hook_still_writes_the_summary(self, workspace):
        output = _run_hook_with_activity(
            workspace,
            session_active=True,
            ivy_files=None,
        )
        assert "- .ivy files modified: 1" in _summary_text(output)

    def test_a_line_that_names_it_can_be_written(self, workspace, monkeypatch):
        """A file system of macOS refuses the name, so the file's text comes from here."""
        from render.summary.build import record_summary

        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(workspace))
        monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(workspace / "obs"))
        read_text = Path.read_text

        def _read_text(path, *args, **kwargs):
            if path.suffix == ".ivy":
                return "object x = {\n"
            return read_text(path, *args, **kwargs)

        monkeypatch.setattr(Path, "read_text", _read_text)

        written = record_summary({"session_id": _DEFAULT_SESSION_ID}, _DEFAULT_SESSION_ID)

        assert written.outcome == "recorded"
        assert "protocol-testing/bgp/caf\\xe9.ivy: " in written.path.read_text(encoding="utf-8")


class TestLintScopeFilter:
    def test_repo_root_ivy_files_excluded(self, tmp_path):
        """Scratch .ivy files at repo root are NOT included in the lint pass."""
        panther_ivy_dir = tmp_path / "protocol-testing" / "bgp" / ".panther-ivy"
        panther_ivy_dir.mkdir(parents=True, exist_ok=True)
        output = _run_hook_with_activity(
            tmp_path,
            session_active=True,
            # Only repo-root .ivy files; none under protocol-testing/
            ivy_files={"scratch.ivy": "# no lang header\n", "empty.ivy": ""},
        )
        msg = output.get("systemMessage", "") if output else ""
        # The hook should emit a noop because no scope-filtered files exist
        assert msg.startswith("[ivy-noop]"), (
            f"Repo-root .ivy files should be excluded from scope-filtered lint; got: {msg!r}"
        )


def test_render_summary_package_has_no_lazy_getattr() -> None:
    """Guard against the c26c734 PEP 562 recursion bug.

    The render.summary package previously declared a __getattr__ that
    triggered RecursionError on `from render.summary import build_summary`.
    Hook tests never imported the package directly, so the bug was caught
    only by spec review. This test pins the surface so a future re-add
    fails loudly.
    """
    sys.path.insert(0, str(Path(PLUGIN_ROOT) / "hooks" / "scripts"))
    try:
        import render.summary as pkg
    finally:
        sys.path.pop(0)
    assert not hasattr(pkg, "__getattr__"), (
        "render.summary must not declare __getattr__ — see commit c26c734."
    )


class TestGatherToolMetricsFileSelection:
    """The latest-mtime walk must ignore ivy-lsp's events.jsonl."""

    def test_scan_reads_only_hook_events_jsonl(self, tmp_path, monkeypatch):
        """A newer foreign events.jsonl beside hook-events.jsonl is not read.

        ivy-lsp writes its own ``events.jsonl`` into the same session
        directories. Its rows carry the same ``event_type``/``payload`` keys
        with different values, so a scan that matched both would silently
        report the wrong tool counts rather than failing.
        """
        monkeypatch.syspath_prepend(
            str(Path(PLUGIN_ROOT) / "hooks" / "scripts")
        )
        from render.summary.helpers import gather_tool_metrics

        session_dir = tmp_path / "obs" / "sessions" / "recorded"
        session_dir.mkdir(parents=True)
        (session_dir / "hook-events.jsonl").write_text(
            json.dumps({"event_type": "PostToolUse", "payload": {"tool_name": "Bash"}})
            + "\n"
        )
        foreign = session_dir / "events.jsonl"
        foreign.write_text(
            "\n".join(
                json.dumps({"event_type": "PostToolUse", "payload": {"tool_name": "Foreign"}})
                for _ in range(3)
            )
            + "\n"
        )
        # Newer than the file we want, so mtime preference cannot excuse a hit.
        os.utime(foreign, (2 ** 31, 2 ** 31))

        monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "obs"))
        # A session id whose own directory does not exist forces the
        # latest-mtime walk, which is the branch under test.
        monkeypatch.setenv("IVY_SESSION_ID", "no-directory-of-its-own")
        monkeypatch.delenv("CLAUDE_SESSION_ID", raising=False)
        monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)

        result = gather_tool_metrics()
        assert "Bash=1" in result
        assert "Foreign" not in result
        assert result.startswith("Tool calls: 1 ")


def test_an_untracked_file_is_dated_against_the_start_the_slot_wrote(
    tmp_path, monkeypatch
):
    """Writer and reader agree by construction, through the payload.

    An untracked ``.ivy`` file older than the session's start is not this session's
    work. The reader used to compose ``<sessions_root>/<session_id>/hook-events.jsonl``
    by hand from an ambiently resolved id, so a rename of the slot, or a peer
    session in the same workspace, would have made it read the wrong file (or
    none) in silence. Both ends now name ``HOOK_EVENTS`` and let the store
    derive the path from the payload this hook was handed.
    """
    monkeypatch.syspath_prepend(str(Path(PLUGIN_ROOT) / "hooks" / "scripts"))
    monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "obs"))
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))

    from lib.side_state import HOOK_EVENTS, side_state
    from render.summary.helpers import find_modified_ivy_files

    payload = {"session_id": "s-t"}
    started = "2026-09-17T08:00:00+00:00"
    assert side_state(payload).append_record(
        HOOK_EVENTS, {"event_type": "SessionStart", "timestamp": started}
    )
    _git(tmp_path, "init")
    bgp = tmp_path / "protocol-testing" / "bgp"
    (bgp / ".panther-ivy").mkdir(parents=True)
    for name, offset in (("before.ivy", -1), ("at-the-start.ivy", 0), ("after.ivy", 1)):
        (bgp / name).write_text("#lang ivy1.7\n")
        written = datetime.fromisoformat(started).timestamp() + offset
        os.utime(bgp / name, (written, written))

    found = [Path(path).name for path in find_modified_ivy_files(payload)]

    assert found == ["after.ivy", "at-the-start.ivy"]


def _git(repo: Path, *args: str) -> None:
    """Run one git command inside ``repo``, ignoring its exit status.

    Args:
        repo: Working directory for the command.
        *args: The git sub-command and its arguments.
    """
    subprocess.run(
        ["git", *args], cwd=str(repo), capture_output=True, env=os.environ.copy()
    )


def _build_superproject(tmp_path: Path) -> tuple[Path, Path]:
    """Build the real PANTHER topology: a superproject with a nested repo.

    ``protocol-testing/`` lives inside the ``panther_ivy`` submodule, not in
    the superproject the hook is launched from. In the superproject a
    ``.ivy`` edit shows up only as a moved gitlink, which is why git
    commands run without ``cwd=`` never saw one.

    Args:
        tmp_path: The test's temporary directory.

    Returns:
        A ``(superproject, ivy_file)`` pair: the directory the hook runs in,
        and the committed-then-modified ``.ivy`` file inside the submodule.
    """
    superproject = tmp_path / "PANTHER"
    superproject.mkdir()
    _git(superproject, "init")
    _git(superproject, "config", "user.email", "test@test.com")
    _git(superproject, "config", "user.name", "Test")
    (superproject / ".gitkeep").write_text("")
    _git(superproject, "add", ".gitkeep")
    _git(superproject, "commit", "-m", "init")

    submodule = (
        superproject / "panther" / "plugins" / "services" / "testers" / "panther_ivy"
    )
    bgp = submodule / "protocol-testing" / "bgp"
    (bgp / ".panther-ivy").mkdir(parents=True)
    _git(submodule, "init")
    _git(submodule, "config", "user.email", "test@test.com")
    _git(submodule, "config", "user.name", "Test")
    ivy_file = bgp / "bgp_community.ivy"
    ivy_file.write_text("#lang ivy1.7\nrelation foo(X:t)\n")
    _git(submodule, "add", "-A")
    _git(submodule, "commit", "-m", "init")

    # Modified vs HEAD *inside the submodule*; the header goes away so the
    # lint pass has something to report and the rendered path is visible.
    ivy_file.write_text("# edited this session\nrelation foo(X:t)\n")
    # Stage the gitlink: in the superproject this is the only thing that
    # moved, and it is not an .ivy path.
    _git(superproject, "add", "panther/plugins/services/testers/panther_ivy")
    return superproject, ivy_file


class TestSuperprojectTopology:
    """The Stop hook runs from the superproject, the .ivy lives in a submodule."""

    def test_summary_lists_an_ivy_modified_inside_the_submodule(self, tmp_path):
        superproject, ivy_file = _build_superproject(tmp_path)
        session_id = "test-render-summary-superproject"

        env = os.environ.copy()
        env["CLAUDE_PLUGIN_ROOT"] = PLUGIN_ROOT
        # No IVY_WORKSPACE_ROOT: a hook subprocess never receives it, so the
        # ancestor walk in workspace_root.py is what must resolve the root.
        env.pop("IVY_WORKSPACE_ROOT", None)
        env["IVY_SESSION_ID"] = session_id
        env["TMPDIR"] = str(tmp_path)

        flag_dir = tmp_path / "observability" / "sessions" / session_id
        flag_dir.mkdir(parents=True, exist_ok=True)
        (flag_dir / "session-activity").touch()

        result = subprocess.run(
            [plugin_python(), SCRIPT],
            input=json.dumps({"session_id": session_id}),
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
            cwd=str(superproject),
        )
        assert result.returncode == 0, f"Hook exited {result.returncode}: {result.stderr}"
        assert result.stdout.strip(), "SessionEnd hook produced no output at all"
        text = _summary_text(json.loads(result.stdout))

        assert "- .ivy files modified: 1" in text, (
            f"the submodule's modified .ivy was not found; got: {text!r}"
        )
        # The file was read for lint, so the helper returned a path that
        # resolves from the superproject cwd (i.e. an absolute one)...
        assert "missing #lang header" in text, (
            f"the modified .ivy was listed but never read; got: {text!r}"
        )
        # ...while what the user is shown stays workspace-root-relative.
        assert "  - protocol-testing/bgp/bgp_community.ivy: missing #lang header" in text
        assert str(ivy_file) not in text


class TestTheSharedBuilder:
    """``render/summary/build.py`` builds the Session summary and writes it.

    ``record_summary`` builds the document, writes it whole through the
    side-state store and returns the outcome with the clause that reports it.
    It says ``recorded`` only when the store applied the write, and a build the
    caller's ``git`` budget cut short writes nothing over the earlier file.
    """

    SID = "test-shared-builder"
    PAYLOAD = {"session_id": SID}

    @staticmethod
    def _modules(monkeypatch, tmp_path):
        """The builder and its helpers, with the workspace root pinned to ``tmp_path``."""
        monkeypatch.syspath_prepend(str(Path(PLUGIN_ROOT) / "hooks" / "scripts"))
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        (tmp_path / "protocol-testing" / "bgp" / ".panther-ivy").mkdir(
            parents=True, exist_ok=True
        )
        from render.summary import build, helpers

        return build, helpers

    def _target(self, tmp_path: Path) -> Path:
        return tmp_path / "observability" / "sessions" / self.SID / "session-summary.md"

    def test_a_built_summary_is_written_whole_and_the_clause_names_the_file(
        self, monkeypatch, tmp_path
    ):
        build, _helpers = self._modules(monkeypatch, tmp_path)
        monkeypatch.setattr(
            build, "build_summary", lambda *_a, **_k: ("# Session summary\n", 2)
        )

        write = build.record_summary(self.PAYLOAD, self.SID)

        target = self._target(tmp_path)
        assert (write.outcome, write.runs, write.path) == ("recorded", 2, target)
        assert target.read_text() == "# Session summary\n"
        assert write.clause == (
            f"recorded session summary (2 workflow section(s)) to {target}"
        )

    def test_an_empty_summary_writes_nothing_and_says_so(self, monkeypatch, tmp_path):
        build, _helpers = self._modules(monkeypatch, tmp_path)
        monkeypatch.setattr(build, "build_summary", lambda *_a, **_k: ("", 0))

        write = build.record_summary(self.PAYLOAD, self.SID)

        assert (write.outcome, write.runs) == ("nothing", 0)
        assert write.clause == "session summary: nothing to report, not written"
        assert not self._target(tmp_path).exists()

    def test_a_write_the_store_did_not_apply_is_never_called_recorded(
        self, monkeypatch, tmp_path
    ):
        build, _helpers = self._modules(monkeypatch, tmp_path)
        monkeypatch.setattr(
            build, "build_summary", lambda *_a, **_k: ("# Session summary\n", 1)
        )

        # A payload that names no session: the store acts for no one, names no
        # file and applies nothing.
        write = build.record_summary({}, self.SID)

        assert (write.outcome, write.path) == ("failed", None)
        assert write.clause == "session summary NOT written to no record location"
        assert list(tmp_path.rglob("session-summary.md")) == []

    def test_a_spent_git_budget_leaves_the_earlier_file_and_names_the_cause(
        self, monkeypatch, tmp_path
    ):
        build, helpers = self._modules(monkeypatch, tmp_path)
        monkeypatch.setattr(build, "build_summary", lambda *_a, **_k: ("earlier\n", 1))
        build.record_summary(self.PAYLOAD, self.SID)

        def spent(*_a, **_k):
            raise helpers.GitBudgetSpent

        monkeypatch.setattr(build, "build_summary", spent)
        write = build.record_summary(self.PAYLOAD, self.SID, git_budget_s=2.5)

        target = self._target(tmp_path)
        assert write.outcome == "failed"
        assert write.clause == (
            f"session summary NOT written to {target} "
            "(git did not list the modified files within 2.5 s)"
        )
        assert target.read_text() == "earlier\n"

    def test_a_write_that_fails_is_reported_with_the_file_it_did_not_reach(
        self, monkeypatch, tmp_path
    ):
        build, _helpers = self._modules(monkeypatch, tmp_path)
        from lib.side_state import _store

        monkeypatch.setattr(
            build, "build_summary", lambda *_a, **_k: ("# Session summary\n", 1)
        )

        def no_space(path, payload):
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(_store, "replace_file", no_space)

        write = build.record_summary(self.PAYLOAD, self.SID)

        target = self._target(tmp_path)
        assert (write.outcome, write.path) == ("failed", target)
        assert write.clause == f"session summary NOT written to {target}"
        assert not target.exists()

    @pytest.mark.parametrize(
        ("rows", "tool_call", "active"),
        [
            (False, False, False),
            (True, False, True),
            (False, True, True),
        ],
        ids=["no-sign", "journal-rows-alone", "an-ivy-tools-call-alone"],
    )
    def test_without_the_flag_a_session_is_active_by_its_rows_or_its_tool_calls(
        self, monkeypatch, tmp_path, rows, tool_call, active
    ):
        build, _helpers = self._modules(monkeypatch, tmp_path)
        monkeypatch.setattr(build, "is_session_active", lambda: False)
        monkeypatch.setattr(
            build, "session_rows", lambda _sid: [("bgp", {"type": "decision"})] if rows else []
        )
        if tool_call:
            record = self._target(tmp_path).with_name("hook-events.jsonl")
            record.parent.mkdir(parents=True, exist_ok=True)
            record.write_text(
                json.dumps(
                    {
                        "event_type": "PostToolUse",
                        "payload": {
                            "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_status"
                        },
                    }
                )
                + "\n"
            )

        assert build.session_is_active(self.SID, self.PAYLOAD) is active

    @staticmethod
    def _a_git_that_never_answers(monkeypatch, helpers) -> list[float]:
        """Make every ``git`` call time out; return the list its guards are noted in."""
        guards: list[float] = []

        def never_answers(cmd, **kwargs):
            guards.append(kwargs["timeout"])
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

        monkeypatch.setattr(helpers.subprocess, "run", never_answers)
        return guards

    def test_under_a_budget_a_call_gets_what_is_left_and_running_out_ends_the_listing(
        self, monkeypatch, tmp_path
    ):
        _build, helpers = self._modules(monkeypatch, tmp_path)
        guards = self._a_git_that_never_answers(monkeypatch, helpers)

        with pytest.raises(helpers.GitBudgetSpent):
            helpers.find_modified_ivy_files(self.PAYLOAD, budget_s=0.3)

        # One call, guarded inside the budget; the other is never made.
        assert len(guards) == 1
        assert 0 < guards[0] <= 0.3

    def test_without_a_budget_each_call_keeps_its_own_guard_and_a_late_one_is_left_out(
        self, monkeypatch, tmp_path
    ):
        _build, helpers = self._modules(monkeypatch, tmp_path)
        guards = self._a_git_that_never_answers(monkeypatch, helpers)

        assert helpers.find_modified_ivy_files(self.PAYLOAD) == []
        assert guards == [2.0, 2.0]

    def test_within_its_budget_the_file_list_is_what_it_is_without_one(
        self, monkeypatch, tmp_path
    ):
        _build, helpers = self._modules(monkeypatch, tmp_path)
        _git(tmp_path, "init", "-q")
        _git(tmp_path, "config", "user.email", "test@test.com")
        _git(tmp_path, "config", "user.name", "Test")
        (tmp_path / ".gitkeep").write_text("")
        _git(tmp_path, "add", ".gitkeep")
        _git(tmp_path, "commit", "-q", "-m", "init")
        model = tmp_path / "protocol-testing" / "bgp" / "model.ivy"
        model.write_text("#lang ivy1.7\n")
        _git(tmp_path, "add", "-A")

        unbounded = helpers.find_modified_ivy_files(self.PAYLOAD)
        bounded = helpers.find_modified_ivy_files(self.PAYLOAD, budget_s=30)

        assert bounded == unbounded
        assert [Path(p).name for p in bounded] == ["model.ivy"]


def _agent_row(summary: dict, event: str = "PreToolUse") -> dict:
    """One row of the event log for an ``Agent`` call, as the event log hook writes it.

    The keys and their order are copied from rows of a recorded session's
    ``hook-events.jsonl``; the values are neutral. ``summary`` is the row's
    ``tool_summary``, which is where the three recorded shapes differ (below).
    """
    return {
        "timestamp": "2026-01-01T00:00:00+00:00",
        "session_id": "recorded",
        "channel": "hook",
        "event_type": event,
        "name": event,
        "status": "ok",
        "cwd": "/workspace",
        "payload": {
            "tool_name": "Agent",
            "tool_use_id": "toolu_recorded",
            "tool_summary": summary,
            "active_workspace": "",
            "agent_id": "",
            "agent_type": "",
        },
    }


def _typed(agent_type: str, label: str | None = None) -> dict:
    """A row that keeps the dispatched type, and the label when the call passed one."""
    if label is None:
        return _agent_row(
            {"keys": ["description", "prompt", "subagent_type"], "subagent_type": agent_type}
        )
    return _agent_row(
        {
            "keys": ["description", "prompt", "subagent_type", "name"],
            "subagent_type": agent_type,
            "name": label,
        }
    )


#: A row from a record that kept the call's key names and no value.
_KEYS_ONLY_ROW = _agent_row({"keys": ["description", "prompt", "subagent_type", "model"]})
#: A row whose call sent no type at all.
_NO_TYPE_ROW = _agent_row({"keys": ["description", "prompt"]})
#: The row the same call leaves when it returns: it names the tool and no type.
_RETURN_ROW = {
    "event_type": "PostToolUse",
    "payload": {"tool_name": "Agent", "tool_use_id": "toolu_recorded", "is_mcp_tool": False},
}


def _event_log(monkeypatch, session_id: str = _DEFAULT_SESSION_ID) -> Path:
    """Where the store files a session's event log, with its directory made."""
    monkeypatch.syspath_prepend(str(Path(PLUGIN_ROOT) / "hooks" / "scripts"))
    from lib.side_state import HOOK_EVENTS, side_state

    path = side_state({"session_id": session_id}).path(HOOK_EVENTS)
    assert path is not None, "the store names no event log for a named session"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _write_rows(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


class TestTheAgentsDispatchedLine:
    """The session-wide section counts every agent the session dispatched.

    The count is read from the session's own event log, where one PreToolUse
    row of the ``Agent`` tool is one dispatch: inside a workflow or not, a
    plugin agent or any other. A workflow's section names its own specialists
    from the journal, which records a dispatch only inside a workflow.
    """

    PAYLOAD = {"session_id": _DEFAULT_SESSION_ID}

    @staticmethod
    def _helpers(monkeypatch):
        monkeypatch.syspath_prepend(str(Path(PLUGIN_ROOT) / "hooks" / "scripts"))
        from render.summary import helpers

        return helpers

    def test_a_specialist_outside_a_workflow_and_a_non_plugin_agent_are_both_named(
        self, tmp_path, monkeypatch
    ):
        _write_rows(
            _event_log(monkeypatch),
            [
                _typed("panther-ivy-plugin:ivy-refiner-agent"),
                _typed("Explore", label="a-label-of-the-call"),
            ],
        )

        output = run_hook(tmp_path)

        assert "(0 workflow section(s))" in output["systemMessage"]
        text = _summary_text(output)
        assert "## Files and tools" in text
        assert "- Agents dispatched: 2 (ivy-refiner-agent=1, Explore=1)" in text
        # The line names a type and never the label a call passed with it.
        assert "a-label-of-the-call" not in text

    def test_the_prefixed_and_the_bare_spelling_of_a_plugin_agent_are_one_type(
        self, monkeypatch
    ):
        helpers = self._helpers(monkeypatch)
        _write_rows(
            _event_log(monkeypatch),
            [_typed("panther-ivy-plugin:ivy-refiner-agent"), _typed("ivy-refiner-agent")],
        )

        assert helpers.dispatched_agents(self.PAYLOAD) == "2 (ivy-refiner-agent=2)"

    def test_the_most_frequent_type_is_first_and_the_total_counts_every_dispatch(
        self, monkeypatch
    ):
        helpers = self._helpers(monkeypatch)
        _write_rows(
            _event_log(monkeypatch),
            [
                _typed("Explore"),
                _typed("general-purpose"),
                _typed("fork"),
                _typed("general-purpose"),
            ],
        )

        # Types tied on their count keep the order of their first dispatch.
        assert helpers.dispatched_agents(self.PAYLOAD) == (
            "4 (general-purpose=2, Explore=1, fork=1)"
        )

    def test_a_call_that_named_no_type_is_counted_under_the_default_agent(
        self, monkeypatch
    ):
        """Such a call starts ``general-purpose``, so it joins the calls that named it.

        A row with no ``keys`` counts there too: nothing in it says that the call
        sent a type.
        """
        helpers = self._helpers(monkeypatch)
        blank = _typed(" ")
        _write_rows(
            _event_log(monkeypatch),
            [
                _typed("general-purpose"),
                _NO_TYPE_ROW,
                blank,
                _agent_row({}),
                _typed("Explore"),
            ],
        )

        assert helpers.dispatched_agents(self.PAYLOAD) == (
            "5 (general-purpose=4, Explore=1)"
        )

    def test_a_row_that_kept_the_types_key_and_no_value_says_so(self, monkeypatch):
        helpers = self._helpers(monkeypatch)
        _write_rows(
            _event_log(monkeypatch),
            [_KEYS_ONLY_ROW, _NO_TYPE_ROW, _KEYS_ONLY_ROW],
        )

        assert helpers.dispatched_agents(self.PAYLOAD) == (
            "3 (type not recorded=2, general-purpose=1)"
        )

    def test_the_summary_file_names_the_default_agent_for_a_call_with_no_type(
        self, tmp_path, monkeypatch
    ):
        _write_rows(_event_log(monkeypatch), [_NO_TYPE_ROW, _typed("general-purpose")])

        text = _summary_text(run_hook(tmp_path))

        assert "- Agents dispatched: 2 (general-purpose=2)" in text

    def test_every_generation_of_a_rotated_log_is_read_oldest_first(self, monkeypatch):
        helpers = self._helpers(monkeypatch)
        live = _event_log(monkeypatch)
        _write_rows(live.with_name(live.name + ".2"), [_typed("fork")])
        _write_rows(live.with_name(live.name + ".1"), [_typed("Explore")])
        _write_rows(live, [_typed("general-purpose")])

        # All three are counted, and the tie is listed in the order the
        # dispatches were made: the oldest generation first, the live file last.
        assert helpers.dispatched_agents(self.PAYLOAD) == (
            "3 (fork=1, Explore=1, general-purpose=1)"
        )

    def test_another_sessions_log_is_never_this_sessions_count(self, monkeypatch):
        helpers = self._helpers(monkeypatch)
        peer = _event_log(monkeypatch, session_id="a-peer-session")
        _write_rows(peer, [_typed("Explore")])
        # Newer than anything this session wrote: a reader that fell back to the
        # latest log in the record would find it.
        os.utime(peer, (2**31, 2**31))

        assert helpers.dispatched_agents(self.PAYLOAD) == ""

    def test_only_the_call_itself_is_a_dispatch(self, monkeypatch):
        helpers = self._helpers(monkeypatch)
        # A row of another tool that holds the same text as an ``Agent`` row,
        # so it is parsed and then set aside by its tool name.
        another_tool_named_agent = {
            "event_type": "PreToolUse",
            "payload": {
                "tool_name": "mcp__a_server__Agent",
                "tool_summary": {"mcp_server": "a_server", "mcp_tool": "Agent"},
            },
        }
        log = _event_log(monkeypatch)
        _write_rows(log, [_typed("Explore"), _RETURN_ROW, another_tool_named_agent])
        with log.open("a") as handle:
            handle.write('{"event_type": "PreToolUse", "payload": {"tool_name": "Agent"\n')

        assert helpers.dispatched_agents(self.PAYLOAD) == "1 (Explore=1)"

    def test_a_workflows_section_and_the_session_wide_line_both_name_its_specialist(
        self, tmp_path, monkeypatch
    ):
        _seed_rows(
            tmp_path,
            [
                _row(
                    "2026-09-23T09:07:00+00:00",
                    "progress",
                    {"kind": "agent_dispatch_start", "agent": "ivy-builder-agent"},
                ),
            ],
        )
        _write_rows(
            _event_log(monkeypatch),
            [
                _typed("panther-ivy-plugin:ivy-builder-agent"),
                _typed("panther-ivy-plugin:g-fidelity-critic"),
                _typed("panther-ivy-plugin:g-fidelity-critic"),
                _typed("panther-ivy-plugin:g-fidelity-critic"),
            ],
        )

        text = _summary_text(run_hook(tmp_path))

        assert "- Specialists dispatched: ivy-builder-agent" in text
        # The session's total: the specialist the section names is counted too.
        assert "- Agents dispatched: 4 (g-fidelity-critic=3, ivy-builder-agent=1)" in text
        assert text.index("## Refine (bgp)") < text.index("- Agents dispatched:")

    def test_a_session_that_dispatched_no_agent_has_no_such_line(self, tmp_path, monkeypatch):
        _write_rows(
            _event_log(monkeypatch),
            [{"event_type": "PostToolUse", "payload": {"tool_name": "Bash"}}],
        )

        text = _summary_text(run_hook(tmp_path))

        assert "Tool calls: 1" in text
        assert "Agents dispatched" not in text

    def test_the_line_sits_after_the_claim_markers_and_before_the_tool_calls(
        self, tmp_path, monkeypatch
    ):
        _write_rows(
            _event_log(monkeypatch),
            [_typed("Explore"), {"event_type": "PostToolUse", "payload": {"tool_name": "Bash"}}],
        )

        text = _summary_text(
            run_hook(
                tmp_path,
                ivy_files={
                    "protocol-testing/bgp/test.ivy": "#lang ivy1.7\n# RESOLVED(a claim)\n"
                },
            )
        )

        assert (
            text.index("- Claim markers:")
            < text.index("- Agents dispatched: 1 (Explore=1)")
            < text.index("- Tool calls: 1")
        )



class TestTheTriageSection:
    """A triage run names the specialists dispatched in it, as every other workflow does."""

    def test_a_triage_run_with_a_journalled_dispatch_renders_its_specialist(self, tmp_path):
        _seed_rows(
            tmp_path,
            [
                _row(
                    "2026-09-23T09:00:00+00:00",
                    "phase_transition",
                    {"from": "1", "to": "2"},
                    workflow="triage",
                ),
                _row(
                    "2026-09-23T09:07:00+00:00",
                    "progress",
                    {"kind": "agent_dispatch_start", "agent": "ivy-triage-agent"},
                    workflow="triage",
                ),
            ],
        )

        text = _summary_text(run_hook(tmp_path))

        assert "## Triage (bgp)" in text
        assert "- Specialists dispatched: ivy-triage-agent" in text


class TestAMissingCParser:
    """A PyYAML with no C parser crashes the summary's read; nothing else does.

    ``session_rows`` leaves an unreadable home out and goes on. The reader's
    missing-parser error is not a home that could not be read: it is an install
    every home shares, so it reaches the crash guard, which names it.
    """

    def test_the_missing_parser_error_passes_and_another_is_still_caught(
        self, monkeypatch, tmp_path
    ):
        monkeypatch.syspath_prepend(str(Path(PLUGIN_ROOT) / "hooks" / "scripts"))
        from lib.hook_utils import drain_warnings
        from render.summary import helpers

        missing = helpers.JournalParserMissingError
        bad, good = _two_homes(monkeypatch, tmp_path)
        failure: list[Exception] = [ValueError("torn yaml")]

        def entries(home, last_n):
            if home == bad:
                raise failure[0]
            if home != good:
                return []
            return [_row("2026-10-04T09:00:00+00:00", "decision", {"summary": "a", "context": "b"})]

        monkeypatch.setattr(helpers, "get_journal_entries", entries)
        drain_warnings()
        assert [label for label, _r in helpers.session_rows(_DEFAULT_SESSION_ID)] == ["quic"]
        drain_warnings()

        failure[0] = missing("no C parser")
        with pytest.raises(missing):
            helpers.session_rows(_DEFAULT_SESSION_ID)
