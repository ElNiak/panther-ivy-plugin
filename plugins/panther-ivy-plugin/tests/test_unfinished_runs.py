"""``lib/hook_utils/unfinished.py`` — noticing a hook run that never finished.

Ticket 37 made a timeout visible *after the fact*: a start row with no end row
in ``hook-outcomes.jsonl``, listed as UNFINISHED by
``/panther-ivy-plugin:hook-outcomes``. Nobody looks unless asked. Ticket 12
ruled that ``observability/observe.py`` notices such runs automatically at the
next event of the same session — it writes an ``overdue`` row into the record,
tells the user on every unfinished run it finds, and tells the main-thread
model once per session per ``(hook, argv)`` on the first event whose envelope
can carry it.

These cases drive the reconcile in-process. Nothing here spawns a hook: the
whole point of putting the logic in a library rather than in ``observe.py`` is
that it is testable without a hook process, and site 3's cases cover the
envelope end-to-end.

The autouse fixture in ``conftest.py`` redirects ``IVY_OBSERVABILITY_DIR``
under ``tmp_path``, so the record a case seeds and the record the reconcile
reads are the same file and neither is a live session's.
"""

from __future__ import annotations

import importlib
import json
import os
import runpy
import sys
import threading
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from tests._shared_helpers import git

pytestmark = pytest.mark.unit

_HOOK_SCRIPTS_DIR = str(Path(__file__).resolve().parents[1] / "hooks" / "scripts")
if _HOOK_SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _HOOK_SCRIPTS_DIR)

from lib.hook_utils import unfinished  # noqa: E402
from lib.side_state import (  # noqa: E402
    CRASH_NOTICED,
    HOOK_EVENTS,
    HOOK_OUTCOMES,
    RECONCILE_ANCHOR,
    side_state,
)
from render.summary.helpers import find_modified_ivy_files  # noqa: E402

SESSION = "38-unfinished-sess"
_ROOT = "${CLAUDE_PLUGIN_ROOT}"
_START = f'bash -p "{_ROOT}/scripts/start-python.sh"'
NOW = datetime(2026, 9, 22, 8, 30, 0, tzinfo=timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _payload(**extra) -> dict:
    return {"session_id": SESSION, **extra}


def _record() -> Path:
    path = side_state(_payload()).path(HOOK_OUTCOMES)
    assert path is not None
    return path


def _seed(*rows: dict) -> Path:
    """Append rows to the session's record the way the guard writes them."""
    path = _record()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")
    return path


def _start(
    inv: str,
    *,
    hook: str = "posttooluse/lint/python-format.py",
    event: str = "PostToolUse",
    argv: str = "",
    ago_s: float = 30.0,
    **extra,
) -> dict:
    return {
        "ts": _iso(NOW - timedelta(seconds=ago_s)),
        "session_id": SESSION,
        "inv": inv,
        "event": event,
        "hook": hook,
        "argv": argv,
        "phase": "start",
        **extra,
    }


def _end(start_row: dict, *, outcome: str = "noop", ago_s: float = 1.0) -> dict:
    row = {k: v for k, v in start_row.items() if k != "phase"}
    row["ts"] = _iso(NOW - timedelta(seconds=ago_s))
    row["phase"] = "end"
    row["outcome"] = outcome
    row["ms"] = 10
    return row


def _rows() -> list[dict]:
    return [json.loads(line) for line in _record().read_text().splitlines() if line.strip()]


def _overdue_rows() -> list[dict]:
    return [row for row in _rows() if row.get("phase") == "overdue"]


@pytest.fixture
def manifest(tmp_path: Path) -> Path:
    """A hooks.json naming three registrations; everything else takes the default.

    ``observe.py`` is one script under twelve registrations and only its
    ``--event`` tells them apart, so the SessionEnd one at its real 2 s budget
    is here beside the PreToolUse one at 5 s.
    """
    path = tmp_path / "hooks.json"
    path.write_text(
        json.dumps(
            {
                "hooks": {
                    "PostToolUse": [
                        {
                            "matcher": "Edit|Write",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": (
                                        f'{_START} "{_ROOT}/hooks/scripts/'
                                        'posttooluse/lint/python-format.py"'
                                    ),
                                    "timeout": 15,
                                }
                            ],
                        }
                    ],
                    "PreToolUse": [
                        {
                            "matcher": ".*",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": (
                                        f'{_START} "{_ROOT}/hooks/scripts/'
                                        'mcp/health.py"'
                                    ),
                                    "timeout": 5,
                                }
                            ],
                        }
                    ],
                    "SessionEnd": [
                        {
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": (
                                        f'{_START} "{_ROOT}/hooks/scripts/'
                                        'observability/observe.py" --event SessionEnd'
                                    ),
                                    "timeout": 2,
                                }
                            ]
                        }
                    ],
                }
            }
        )
    )
    return path


def _turn_end(*, ago_s: float, outcome: str = "message") -> list[dict]:
    """The previous turn's own `record/turn-end.py` run: its start and end rows.

    ``turn_clean`` anchors on the newest END row of this hook, so a case that
    wants an anchor has to seed the pair the hook itself writes.
    """
    start = _start(
        f"turnend{int(ago_s)}",
        hook="record/turn-end.py",
        event="Stop",
        ago_s=ago_s + 0.1,
    )
    return [start, _end(start, outcome=outcome, ago_s=ago_s)]


class TestTurnClean:
    """``clean`` on the `turn_end` row, derived rather than asserted.

    It was the literal ``True`` with a comment saying "no turn-level error
    state is reachable from a Stop hook" — true when written, and untrue once
    ticket 37 put the outcome record on disk and ticket 38 put a reader in
    front of it. Every `turn_end` row in every journal therefore says the turn
    was clean, including the turns in which a hook crashed.

    Ticket 11's ruling 7 defines the window: since the PREVIOUS `turn_end`,
    did a hook's end row read `crash` or `silent`, or did a run start and
    never finish within its budget? Ticket 12's amendment is why the
    unfinished half is derived here rather than read off `overdue` rows alone
    — `turn-end.py` runs at Stop in parallel with `observe.py`, so the
    `overdue` row may not exist yet when this asks.
    """

    def test_a_tail_of_finished_runs_is_clean(self, manifest: Path):
        started = _start("c1ea0001", ago_s=20)
        _seed(*_turn_end(ago_s=100), started, _end(started))

        clean, reasons = unfinished.turn_clean(_payload(), manifest=manifest, now=NOW)

        assert (clean, reasons) == (True, [])

    def test_an_empty_record_is_clean(self, manifest: Path):
        assert unfinished.turn_clean(_payload(), manifest=manifest, now=NOW) == (True, [])

    def test_a_crash_after_the_anchor_is_named(self, manifest: Path):
        crashed = _start("c4a50001", hook="mcp/health.py", event="PreToolUse", ago_s=50)
        _seed(*_turn_end(ago_s=100), crashed, _end(crashed, outcome="crash", ago_s=49))

        clean, reasons = unfinished.turn_clean(_payload(), manifest=manifest, now=NOW)

        assert clean is False
        assert reasons == ["crash: mcp/health.py"]

    def test_a_silent_end_is_named(self, manifest: Path):
        quiet = _start("511e0001", ago_s=50)
        _seed(*_turn_end(ago_s=100), quiet, _end(quiet, outcome="silent", ago_s=49))

        clean, reasons = unfinished.turn_clean(_payload(), manifest=manifest, now=NOW)

        assert (clean, reasons) == (
            False,
            ["silent: posttooluse/lint/python-format.py"],
        )

    def test_a_crash_before_the_anchor_belongs_to_the_previous_turn(
        self, manifest: Path
    ):
        """The anchor is the whole point: last turn's crash was last turn's row.

        Without it every `turn_end` row after the first crash of a session
        would read `clean: false` for the rest of the session, which says
        nothing about the turn it is filed under.
        """
        old = _start("01d00001", hook="mcp/health.py", event="PreToolUse", ago_s=200)
        _seed(old, _end(old, outcome="crash", ago_s=199), *_turn_end(ago_s=100))

        assert unfinished.turn_clean(_payload(), manifest=manifest, now=NOW) == (True, [])

    def test_a_run_past_its_budget_with_no_end_row_is_unfinished(self, manifest: Path):
        # 15 s budget, started 30 s ago, no end row and no overdue row yet --
        # the case ticket 12's amendment exists for.
        _seed(*_turn_end(ago_s=100), _start("de4d0001", ago_s=30))

        clean, reasons = unfinished.turn_clean(_payload(), manifest=manifest, now=NOW)

        assert (clean, reasons) == (
            False,
            ["unfinished: posttooluse/lint/python-format.py"],
        )

    def test_an_overdue_row_counts_even_inside_the_budget(self, manifest: Path):
        """The observer's verdict is honoured on its own, not re-derived.

        Started 4 s ago against a 15 s budget, so the budget arm cannot be
        what fires: only the `overdue` row an earlier observer wrote can.
        """
        started = _start("0bd00001", ago_s=4)
        overdue = {**started, "phase": "overdue", "budget_s": 15, "by": "observability/observe.py"}
        _seed(*_turn_end(ago_s=100), started, overdue)

        clean, reasons = unfinished.turn_clean(_payload(), manifest=manifest, now=NOW)

        assert (clean, reasons) == (
            False,
            ["unfinished: posttooluse/lint/python-format.py"],
        )

    def test_a_run_still_inside_its_budget_is_clean(self, manifest: Path):
        """`turn-end.py`'s own start row is this case, on every real Stop."""
        _seed(*_turn_end(ago_s=100), _start("11fe0001", ago_s=4))

        assert unfinished.turn_clean(_payload(), manifest=manifest, now=NOW) == (True, [])

    def test_a_run_that_carried_an_overdue_row_and_then_ended_is_finished(
        self, manifest: Path
    ):
        started = _start("1a7e0002", ago_s=40)
        overdue = {**started, "phase": "overdue", "budget_s": 15}
        _seed(*_turn_end(ago_s=100), started, overdue, _end(started, ago_s=1))

        assert unfinished.turn_clean(_payload(), manifest=manifest, now=NOW) == (True, [])

    def test_an_unattributable_session_is_clean_unknown_rather_than_dirty(
        self, manifest: Path
    ):
        """Unknown is not dirty, and not silent either: the reason is said."""
        clean, reasons = unfinished.turn_clean(
            {"session_id": "unknown"}, manifest=manifest, now=NOW
        )
        assert clean is True
        assert reasons == ["clean unknown: the hook input names no session"]

    @pytest.mark.parametrize(
        "payload",
        [None, {}, {"session_id": ""}, {"session_id": "unknown"}],
        ids=["none", "absent", "empty", "literal-unknown"],
    )
    def test_a_sessionless_stop_never_judges_the_ambient_sessions_turn(
        self, manifest: Path, monkeypatch: pytest.MonkeyPatch, payload
    ):
        """Hook-review ticket 44: the record read is the PAYLOAD's session's.

        With no session in stdin and ``IVY_SESSION_ID`` naming a live session
        whose turn crashed, this used to read that session's record and file
        its crash as this turn's. A sessionless Stop has no turn of its own
        to judge, so it is clean-unknown with the reason, and the foreign
        record is never read.
        """
        crashed = _start("a4b10001", hook="mcp/health.py", event="PreToolUse", ago_s=50)
        _seed(*_turn_end(ago_s=100), crashed, _end(crashed, outcome="crash", ago_s=49))
        monkeypatch.setenv("IVY_SESSION_ID", SESSION)

        def _no_foreign_read(_path):
            raise AssertionError("read a record the payload does not name")

        monkeypatch.setattr(unfinished, "_tail", _no_foreign_read)

        clean, reasons = unfinished.turn_clean(payload, manifest=manifest, now=NOW)

        assert clean is True
        assert reasons == ["clean unknown: the hook input names no session"]

    def test_a_failure_to_read_says_so_and_never_raises(
        self, manifest: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """Unknown is not dirty — but it is never silent either.

        This runs inside a Stop hook whose job is the journal row; a raise
        here would cost the row entirely, and a bare ``True`` would file a
        clean verdict the reader never actually reached.
        """
        def _boom(_path):
            raise RuntimeError("record unreadable")

        monkeypatch.setattr(unfinished, "_tail", _boom)

        clean, reasons = unfinished.turn_clean(_payload(), manifest=manifest, now=NOW)

        assert clean is True
        assert len(reasons) == 1
        assert reasons[0].startswith("clean unknown: RuntimeError: record unreadable")

    def test_a_record_with_no_path_is_clean_unknown_rather_than_silently_clean(
        self, manifest: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """Hook-review ticket 46, item 6.

        A payload key always has a record root, so ``path()`` cannot answer
        None here today; the branch that caught it returned ``(True, [])`` --
        the bare clean verdict the test above forbids. Reaching it must say so.
        """
        from lib.side_state import _store

        monkeypatch.setattr(_store.SideState, "path", lambda _self, _slot: None)

        clean, reasons = unfinished.turn_clean(_payload(), manifest=manifest, now=NOW)

        assert clean is True
        assert reasons == ["clean unknown: RuntimeError: the outcome record resolved no path"]


class TestBudgets:
    """``budgets`` moved here from ``scripts/render-hook-outcomes.py``: one owner."""

    def test_registrations_are_keyed_by_event_script_and_argv(self, manifest: Path):
        table = unfinished.budgets(manifest)
        assert table[("PostToolUse", "posttooluse/lint/python-format.py", "")] == 15
        assert table[("PreToolUse", "mcp/health.py", "")] == 5

    def test_observes_session_end_registration_carries_its_own_two_seconds(
        self, manifest: Path
    ):
        table = unfinished.budgets(manifest)
        assert table[("SessionEnd", "observability/observe.py", "--event SessionEnd")] == 2

    def test_an_unreadable_manifest_yields_no_budgets(self, tmp_path: Path):
        assert unfinished.budgets(tmp_path / "nope.json") == {}
        (tmp_path / "bad.json").write_text("{")
        assert unfinished.budgets(tmp_path / "bad.json") == {}


#: The variable Claude Code reads the shared SessionEnd budget from, in ms.
_SESSION_END_VARIABLE = "CLAUDE_CODE_SESSIONEND_HOOKS_TIMEOUT_MS"


def _session_end_start(inv: str, *, ago_s: float) -> dict:
    """A start row of the observer's SessionEnd registration (2 s in the fixture)."""
    return _start(
        inv,
        hook="observability/observe.py",
        event="SessionEnd",
        argv="--event SessionEnd",
        ago_s=ago_s,
    )


class TestTheSessionEndBudget:
    """A SessionEnd run is judged against the budget those hooks share.

    Claude Code runs every SessionEnd hook under one budget, 1.5 s unless the
    user raises it, and a plugin registration's ``timeout`` does not enter it.
    Judged against its registration, a run cut at 1.5 s would be reported as
    overrunning 5, 10 or 2 s, budgets it never had. Every other event keeps
    its registration's timeout.
    """

    @pytest.fixture(autouse=True)
    def _no_ambient_budget(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(_SESSION_END_VARIABLE, raising=False)

    def test_a_session_end_run_is_overdue_after_the_shared_budget(
        self, manifest: Path
    ):
        """1.6 s after its start: past the shared 1.5 s, inside its registered 2 s."""
        _seed(_session_end_start("5e550001", ago_s=1.6))

        result = unfinished.reconcile(_payload(), manifest=manifest, now=NOW)

        assert [item.inv for item in result.found] == ["5e550001"]
        assert _overdue_rows()[0]["budget_s"] == 1.5
        assert unfinished.user_lines(result.found) == [
            "[ivy-hook] UNFINISHED observability/observe.py SessionEnd: "
            "did not finish within its 1.5 s budget"
        ]

    def test_the_variable_raises_the_budget(
        self, manifest: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """Set to 10000 ms, a run 1.6 s old is inside its budget and one 10.1 s old is not."""
        monkeypatch.setenv(_SESSION_END_VARIABLE, "10000")
        _seed(_session_end_start("5e550002", ago_s=1.6))

        early = unfinished.reconcile(_payload(), manifest=manifest, now=NOW)
        late = unfinished.reconcile(
            _payload(), manifest=manifest, now=NOW + timedelta(seconds=8.5)
        )

        assert early.found == []
        assert [item.inv for item in late.found] == ["5e550002"]
        assert _overdue_rows()[0]["budget_s"] == 10
        assert unfinished.user_lines(late.found) == [
            "[ivy-hook] UNFINISHED observability/observe.py SessionEnd: "
            "did not finish within its 10 s budget"
        ]

    @pytest.mark.parametrize("value", ["0", "-5", "abc", "", "nan"])
    def test_a_value_that_is_no_positive_number_leaves_the_default(
        self, manifest: Path, monkeypatch: pytest.MonkeyPatch, value: str
    ):
        monkeypatch.setenv(_SESSION_END_VARIABLE, value)
        _seed(_session_end_start("5e550003", ago_s=1.6))

        result = unfinished.reconcile(_payload(), manifest=manifest, now=NOW)

        assert [item.budget_s for item in result.found] == [1.5]

    def test_another_event_keeps_its_registrations_timeout(
        self, manifest: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """The variable is SessionEnd's alone: a PostToolUse run stays at its 15 s."""
        monkeypatch.setenv(_SESSION_END_VARIABLE, "100")
        _seed(_start("5e550004", ago_s=4))

        early = unfinished.reconcile(_payload(), manifest=manifest, now=NOW)
        late = unfinished.reconcile(
            _payload(), manifest=manifest, now=NOW + timedelta(seconds=12)
        )

        assert early.found == []
        assert [item.budget_s for item in late.found] == [15]

    def test_a_pending_run_keeps_the_fraction_of_its_budget(self, manifest: Path):
        """The budget is read back from the ``overdue`` row: 1.5 must not become 1."""
        _seed(_session_end_start("5e550005", ago_s=1.6))
        unfinished.reconcile(_payload(), manifest=manifest, now=NOW)

        second = unfinished.reconcile(
            _payload(), manifest=manifest, now=NOW + timedelta(seconds=2)
        )

        assert [item.budget_s for item in second.pending] == [1.5]

    def test_a_raised_budget_is_inside_the_window_the_pass_reads(
        self, manifest: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """A budget longer than every registration must not fall out of the look-back."""
        monkeypatch.setenv(_SESSION_END_VARIABLE, "200000")
        _seed(_session_end_start("5e550006", ago_s=201))

        result = unfinished.reconcile(_payload(), manifest=manifest, now=NOW)

        assert [(item.inv, item.budget_s) for item in result.found] == [
            ("5e550006", 200)
        ]

    def test_the_turn_is_judged_against_the_same_budget(self, manifest: Path):
        _seed(_session_end_start("5e550007", ago_s=1.6))

        clean, reasons = unfinished.turn_clean(_payload(), manifest=manifest, now=NOW)

        assert (clean, reasons) == (False, ["unfinished: observability/observe.py"])

    def test_the_plugins_session_end_registrations_keep_their_timeouts(self):
        """The four SessionEnd registrations declare 5, 10, 2 and 5 s, kept on purpose.

        At this event the budget those hooks share decides, so each run is
        judged at 1.5 s whatever its registration declares. The declared
        values are each hook's own ceiling; whether Claude Code applies them
        once a user has raised the shared budget above them is not measured.
        An edit to any of the four meets this case first.
        """
        table = unfinished.budgets(Path(_HOOK_SCRIPTS_DIR).parent / "hooks.json")
        declared = {
            (hook, argv): seconds
            for (event, hook, argv), seconds in table.items()
            if event == "SessionEnd"
        }

        assert declared == {
            ("cleanup/ivy-lsp.py", ""): 5,
            ("render/summary/main.py", ""): 10,
            ("observability/observe.py", "--event SessionEnd"): 2,
            ("record/askuserquestion.py", "--event SessionEnd"): 5,
        }
        for hook, argv in declared:
            assert unfinished.run_budget(table, "SessionEnd", hook, argv) == 1.5


class TestReconcile:
    def test_a_start_past_its_budget_yields_one_overdue_row_and_one_user_line(
        self, manifest: Path
    ):
        _seed(_start("aaaa1111", ago_s=30))  # 15 s budget, 30 s ago
        result = unfinished.reconcile(_payload(), manifest=manifest, now=NOW)

        assert [item.inv for item in result.found] == ["aaaa1111"]
        assert result.written == 1
        assert result.skipped is None

        row = _overdue_rows()[0]
        assert row["phase"] == "overdue"
        assert row["inv"] == "aaaa1111"
        assert row["hook"] == "posttooluse/lint/python-format.py"
        assert row["event"] == "PostToolUse"
        assert row["argv"] == ""
        assert row["budget_s"] == 15
        assert row["by"] == "observability/observe.py"
        assert row["session_id"] == SESSION
        assert row["ts"] == _iso(NOW)
        assert len(json.dumps(row).encode("utf-8")) < 1024

        assert unfinished.user_lines(result.found) == [
            "[ivy-hook] UNFINISHED posttooluse/lint/python-format.py PostToolUse: "
            "did not finish within its 15 s budget"
        ]

    def test_a_tool_events_user_line_names_the_tool(self, manifest: Path):
        _seed(
            _start(
                "bbbb2222",
                hook="mcp/health.py",
                event="PreToolUse",
                ago_s=9,
                tool="mcp__ivy-tools__ivy_verify",
                tool_use_id="toolu_01abc",
            )
        )
        result = unfinished.reconcile(_payload(), manifest=manifest, now=NOW)

        assert unfinished.user_lines(result.found) == [
            "[ivy-hook] UNFINISHED mcp/health.py PreToolUse: "
            "did not finish within its 5 s budget (tool mcp__ivy-tools__ivy_verify)"
        ]
        row = _overdue_rows()[0]
        assert row["tool"] == "mcp__ivy-tools__ivy_verify"
        assert row["tool_use_id"] == "toolu_01abc"

    def test_an_overdue_row_names_the_run_it_judges(self, manifest: Path):
        """The agent is the judged run's, never the agent of the event that judged it."""
        _seed(
            _start(
                "eeee5555",
                ago_s=30,
                agent_id="a5f3c2e1d0b9a8c7d",
                agent_type="general-purpose",
            )
        )
        unfinished.reconcile(
            _payload(agent_id="ajudge-0123456789abcdef", agent_type="judge"),
            manifest=manifest,
            now=NOW,
        )
        row = _overdue_rows()[0]
        assert row["agent_id"] == "a5f3c2e1d0b9a8c7d"
        assert row["agent_type"] == "general-purpose"

    def test_a_main_thread_runs_overdue_row_keeps_its_two_empty_strings(
        self, manifest: Path
    ):
        _seed(_start("ffff6666", ago_s=30, agent_id="", agent_type=""))
        unfinished.reconcile(
            _payload(agent_id="ajudge-0123456789abcdef", agent_type="judge"),
            manifest=manifest,
            now=NOW,
        )
        row = _overdue_rows()[0]
        assert row["agent_id"] == ""
        assert row["agent_type"] == ""

    def test_a_start_row_with_no_agent_key_gets_an_overdue_row_with_none(
        self, manifest: Path
    ):
        """A start row without the keys says nothing about its agent, and nor does its judge."""
        _seed(_start("abab7777", ago_s=30))
        unfinished.reconcile(
            _payload(agent_id="ajudge-0123456789abcdef", agent_type="judge"),
            manifest=manifest,
            now=NOW,
        )
        row = _overdue_rows()[0]
        assert "agent_id" not in row
        assert "agent_type" not in row

    def test_a_start_inside_its_budget_and_a_finished_sibling_are_not_reported(
        self, manifest: Path
    ):
        sibling = _start("cccc3333", ago_s=20)
        inside = _start("dddd4444", ago_s=4)  # 15 s budget, 4 s ago
        _seed(sibling, _end(sibling), inside)

        result = unfinished.reconcile(_payload(), manifest=manifest, now=NOW)

        assert result.found == []
        assert result.written == 0
        assert _overdue_rows() == []

    def test_a_run_already_carrying_an_overdue_row_gets_no_second_one(
        self, manifest: Path
    ):
        started = _start("eeee5555", ago_s=40)
        _seed(started)
        first = unfinished.reconcile(_payload(), manifest=manifest, now=NOW)
        assert first.written == 1

        _seed(_end(started, ago_s=0.5))
        again = unfinished.reconcile(
            _payload(), manifest=manifest, now=NOW + timedelta(seconds=1)
        )

        assert again.found == []
        assert len(_overdue_rows()) == 1

    def test_a_second_pass_and_a_fresh_handle_report_nothing_new(self, manifest: Path):
        _seed(_start("ffff6666", ago_s=40))
        first = unfinished.reconcile(_payload(), manifest=manifest, now=NOW)
        assert [item.inv for item in first.found] == ["ffff6666"]

        second = unfinished.reconcile(
            _payload(), manifest=manifest, now=NOW + timedelta(seconds=2)
        )
        assert second.found == []
        assert second.written == 0

        # A fresh handle is what the next hook PROCESS has: same session id,
        # no in-memory state carried over. The record and the anchor are the
        # only memory, which is the property that makes this work at all.
        third = unfinished.reconcile(
            {"session_id": SESSION}, manifest=manifest, now=NOW + timedelta(seconds=3)
        )
        assert third.found == []
        assert len(_overdue_rows()) == 1

    def test_two_concurrent_reconciles_write_one_row(self, manifest: Path):
        _seed(_start("9999aaaa", ago_s=40))
        barrier = threading.Barrier(2)
        results: list = []

        def run() -> None:
            barrier.wait(timeout=10)
            results.append(unfinished.reconcile(_payload(), manifest=manifest, now=NOW))

        threads = [threading.Thread(target=run) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
            assert not thread.is_alive(), "a reconcile blocked — check the lock sidecar"

        assert len(_overdue_rows()) == 1
        assert sum(result.written for result in results) == 1

    @pytest.mark.parametrize(
        ("name", "value"),
        [
            ("IVY_OBSERVABILITY_ENABLED", "0"),
            ("CLAUDE_PLUGIN_OPTION_OBSERVABILITY_ENABLED", "false"),
        ],
    )
    def test_observability_disabled_writes_nothing(
        self, manifest: Path, monkeypatch: pytest.MonkeyPatch, name: str, value: str
    ):
        """Either name switches it off (Statusline Repair ticket 15 site 2c)."""
        _seed(_start("1212abab", ago_s=40))
        monkeypatch.setenv(name, value)

        result = unfinished.reconcile(_payload(), manifest=manifest, now=NOW)

        assert result.found == []
        assert result.written == 0
        assert _overdue_rows() == []

    def test_an_unattributable_session_writes_nothing(self, manifest: Path):
        result = unfinished.reconcile(
            {"session_id": "unknown"}, manifest=manifest, now=NOW
        )
        assert result.found == []
        assert result.written == 0

    @pytest.mark.parametrize(
        "payload",
        [{}, {"session_id": ""}, {"session_id": "unknown"}, None],
        ids=["absent", "empty", "literal-unknown", "no-payload"],
    )
    def test_an_ambient_session_is_not_this_runs(
        self, manifest: Path, monkeypatch: pytest.MonkeyPatch, payload
    ):
        """Hook-review ticket 44: the reconcile reads and writes the PAYLOAD's session.

        With no session in the input and ``IVY_SESSION_ID`` naming one, the
        pass used to judge that session's record, write ``overdue`` rows into
        it and move its anchor -- another session's runs, reported by a run
        nobody could attribute. It now touches nothing and says why.
        """
        _seed(_start("5656efef", ago_s=40))
        monkeypatch.setenv("IVY_SESSION_ID", SESSION)

        result = unfinished.reconcile(payload, manifest=manifest, now=NOW)

        assert result.found == [] and result.pending == []
        assert result.written == 0
        assert _overdue_rows() == []
        assert side_state(_payload()).read(RECONCILE_ANCHOR) is None
        assert result.skipped is not None
        assert "the hook input names no session" in result.skipped, result.skipped

    def test_a_payload_session_still_moves_its_own_anchor(
        self, manifest: Path, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setenv("IVY_SESSION_ID", "sess-ambient")

        result = unfinished.reconcile(_payload(), manifest=manifest, now=NOW)

        assert result.skipped is None
        assert side_state(_payload()).read(RECONCILE_ANCHOR) == {"ts": _iso(NOW)}
        assert side_state({"session_id": "sess-ambient"}).read(RECONCILE_ANCHOR) is None

    def test_a_zero_budget_is_reported_as_skipped_never_silently(self, manifest: Path):
        _seed(_start("3434cdcd", ago_s=40))

        result = unfinished.reconcile(
            _payload(), manifest=manifest, now=NOW, budget_s=0
        )

        assert result.skipped is not None
        assert "reconcile skipped" in result.skipped
        assert result.written == 0
        assert _overdue_rows() == []

    def test_a_large_record_is_read_as_a_bounded_tail(
        self, manifest: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """A 2 MiB record must cost one 512 KiB read, not a 2 MiB one.

        ``observe.py``'s SessionEnd registration is 2 s. An unbounded read of
        a busy session's record is how the reconciler would become the
        unfinished run it exists to report.
        """
        record = _record()
        record.parent.mkdir(parents=True, exist_ok=True)
        filler = json.dumps(
            {"ts": _iso(NOW - timedelta(seconds=45)), "inv": "pad", "phase": "note",
             "pad": "x" * 900}
        )
        with record.open("w", encoding="utf-8") as handle:
            for _ in range(2400):
                handle.write(filler + "\n")
            handle.write(json.dumps(_start("5656efef", ago_s=40)) + "\n")
        assert record.stat().st_size > 2 * 1024 * 1024

        reads: list[int] = []
        real_open = open

        class _Counting:
            def __init__(self, inner):
                self._inner = inner

            def read(self, *args):
                data = self._inner.read(*args)
                reads.append(len(data))
                return data

            def __getattr__(self, name):
                return getattr(self._inner, name)

            def __enter__(self):
                self._inner.__enter__()
                return self

            def __exit__(self, *args):
                return self._inner.__exit__(*args)

        # raising=False: ``open`` is a builtin the module looks up through its
        # own globals, so there is no attribute to replace until this sets one.
        monkeypatch.setattr(
            unfinished,
            "open",
            lambda *a, **k: _Counting(real_open(*a, **k)),
            raising=False,
        )
        result = unfinished.reconcile(_payload(), manifest=manifest, now=NOW)

        assert [item.inv for item in result.found] == ["5656efef"]
        assert reads, "the reconciler never read the record"
        assert max(reads) <= unfinished._TAIL_BYTES
        assert sum(reads) <= unfinished._TAIL_BYTES

    def test_a_row_timestamp_matches_the_records_own_format(self, manifest: Path):
        from lib.hook_utils.io import _utc_now

        _seed(_start("7878dada", ago_s=40))
        unfinished.reconcile(_payload(), manifest=manifest, now=NOW)

        written, live = _overdue_rows()[0]["ts"], _utc_now()
        assert written.endswith("Z") and live.endswith("Z")
        assert len(written) == len(live)


class TestModelNotice:
    """Who hears about it, and how often. Mirrors ``io.py::_crash_notice_context``."""

    def _found(self, manifest: Path, *, ago_s: float = 40, **start) -> list:
        _seed(_start("cafe0001", ago_s=ago_s, **start))
        return unfinished.reconcile(_payload(), manifest=manifest, now=NOW).found

    def test_an_eligible_event_is_told_once_per_session_per_hook_and_argv(
        self, manifest: Path
    ):
        found = self._found(manifest)
        first = unfinished.model_notice(found, _payload(), "PreToolUse")
        assert first == (
            "[ivy-hook] posttooluse/lint/python-format.py did not finish on PreToolUse "
            "within its 15 s budget: its gate or effect did not happen"
        )
        assert unfinished.model_notice(found, _payload(), "PreToolUse") is None

    def test_stop_carries_no_context_slot_so_nothing_is_told(self, manifest: Path):
        found = self._found(manifest)
        assert unfinished.model_notice(found, _payload(), "Stop") is None

    def test_subagent_start_and_an_agent_payload_are_not_the_model_that_acts(
        self, manifest: Path
    ):
        found = self._found(manifest)
        assert unfinished.model_notice(found, _payload(), "SubagentStart") is None
        assert (
            unfinished.model_notice(
                found, _payload(agent_id="agent-7"), "PreToolUse"
            )
            is None
        )

    def test_an_ineligible_event_leaves_the_run_untold_for_the_next_eligible_one(
        self, manifest: Path
    ):
        found = self._found(manifest)
        assert unfinished.model_notice(found, _payload(), "Stop") is None
        told = unfinished.model_notice(found, _payload(), "UserPromptSubmit")
        assert told is not None and "did not finish on UserPromptSubmit" in told
        assert unfinished.model_notice(found, _payload(), "UserPromptSubmit") is None

    def test_a_readiness_hook_names_the_call_it_let_through(self, manifest: Path):
        # 70 s ago, against the 60 s the runtime gives a hook this manifest
        # does not register -- the readiness hooks are real registrations the
        # fixture deliberately leaves out, so the default is what judges them.
        found = self._found(
            manifest,
            ago_s=70,
            hook="mcp/indexing-ready.py",
            event="PreToolUse",
            tool="mcp__ivy-tools__ivy_verify",
            tool_use_id="toolu_09xyz",
        )
        assert unfinished.model_notice(found, _payload(), "PreToolUse") == (
            "[ivy-hook] mcp/indexing-ready.py did not finish on PreToolUse within its "
            "60 s budget: the readiness check did not run; the call was allowed "
            "(tool mcp__ivy-tools__ivy_verify, tool_use_id toolu_09xyz)"
        )

    def test_nothing_found_is_nothing_to_tell(self):
        assert unfinished.model_notice([], _payload(), "PreToolUse") is None

    @pytest.mark.parametrize(
        "payload",
        [{}, {"session_id": "unknown"}, None],
        ids=["absent", "literal-unknown", "no-payload"],
    )
    def test_a_sessionless_payload_files_no_slot_and_always_tells(
        self, manifest: Path, monkeypatch: pytest.MonkeyPatch, payload
    ):
        """Hook-review ticket 46, item 5: the dedupe slot is the payload's session's.

        With no session in the input and ``IVY_SESSION_ID`` naming one, the
        ``CRASH_NOTICED`` slot was written under THAT session -- marking a
        peer's (hook, argv) told, and swallowing this run's own repeat. It is
        ``io.py``'s crash-notice rule (d8f3e8b): no dedupe for a payload naming
        no session, so it tells every time.
        """
        found = self._found(manifest)
        monkeypatch.setenv("IVY_SESSION_ID", "peer")

        first = unfinished.model_notice(found, payload, "PreToolUse")
        second = unfinished.model_notice(found, payload, "PreToolUse")

        assert side_state({"session_id": "peer"}).read(CRASH_NOTICED) is None
        assert first is not None and "did not finish on PreToolUse" in first
        assert second == first

    def test_a_hook_library_that_cannot_be_imported_gives_no_notice(
        self, manifest: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """A failed import of ``io.py`` gives no notice.

        The notice imports its event tables from ``io.py`` lazily. When that
        import fails, there is no notice, and the observer's run goes on.
        """
        found = self._found(manifest)
        lacking = types.ModuleType("lib.hook_utils.io")
        lacking.__spec__ = None
        monkeypatch.setitem(sys.modules, "lib.hook_utils.io", lacking)

        assert unfinished.model_notice(found, _payload(), "PreToolUse") is None

    def test_a_failed_de_duplication_still_tells(
        self, manifest: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """A dedupe failure must not eat the notice.

        The run is told, once more than it might have been, rather than not at
        all.
        """
        found = self._found(manifest)
        self._refuse_dedupe(monkeypatch)

        assert unfinished.model_notice(found, _payload(), "PreToolUse") == (
            "[ivy-hook] posttooluse/lint/python-format.py did not finish on PreToolUse "
            "within its 15 s budget: its gate or effect did not happen"
        )

    def test_any_other_failure_of_the_lazy_import_reaches_the_crash_guard(
        self, manifest: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """Only a missing hook library falls back to no notice.

        Any other exception while importing propagates, so the crash guard
        records it.
        """
        found = self._found(manifest)
        broken = types.ModuleType("lib.hook_utils.io")
        broken.__spec__ = None
        imported = {
            "_EVENTS_WITH_HOOK_SPECIFIC_OUTPUT",
            "_READINESS_HOOKS",
            "_utc_now",
            "push_warning",
        }

        def lookup(name):
            if name in imported:
                raise RuntimeError(f"{name} is broken")
            raise AttributeError(name)

        broken.__getattr__ = lookup
        monkeypatch.setitem(sys.modules, "lib.hook_utils.io", broken)

        with pytest.raises(RuntimeError, match="is broken"):
            unfinished.model_notice(found, _payload(), "PreToolUse")

    def _refuse_dedupe(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Make the store's update raise, on the class ``model_notice`` will use.

        It imports ``lib.side_state`` when called, and other test files purge
        and reload that package, so the class this file imported at its top may
        no longer be the one in the module table.
        """

        def refuse(self, slot, fn, key=None):
            raise OSError("side-state store unwritable")

        current = importlib.import_module("lib.side_state")
        monkeypatch.setattr(type(current.side_state(_payload())), "update", refuse)

    def test_a_failed_de_duplication_pushes_one_warning_naming_it(
        self, manifest: Path, monkeypatch: pytest.MonkeyPatch
    ):
        found = self._found(manifest)
        self._refuse_dedupe(monkeypatch)

        told = unfinished.model_notice(found, _payload(), "PreToolUse")

        assert told is not None and "did not finish on PreToolUse" in told
        assert sys.modules["lib.hook_utils.io"].drain_warnings() == [
            "[ivy-hook] model_notice: the notice's de-duplication failed "
            "(OSError: side-state store unwritable); told anyway"
        ]

    def test_the_de_duplication_warning_reaches_the_runs_emitted_line(
        self, manifest: Path, monkeypatch: pytest.MonkeyPatch, capsys
    ):
        """The warning rides the run's user line.

        The observer emits after it builds the notice, so the warning is on
        that envelope's user line.
        """
        found = self._found(manifest)
        self._refuse_dedupe(monkeypatch)

        told = unfinished.model_notice(found, _payload(), "PreToolUse")
        sys.modules["lib.hook_utils.io"].emit_hook_output(
            "PreToolUse",
            system_message="[ivy-obs] PreToolUse logged for Read",
            additional_context=told,
        )

        line = json.loads(capsys.readouterr().out)["systemMessage"]
        assert "model_notice: the notice's de-duplication failed" in line
        assert "OSError: side-state store unwritable" in line


class TestARunFoundAtStopIsToldAtTheNextEligibleEvent:
    """Ticket 12 ruling 5: a run found at Stop reaches the model at the next eligible event.

    The ``overdue`` row is what stops a second pass reporting a run twice, so it
    is also the memory the next eligible event reads: a pass returns such runs
    -- overdue, no end row after it -- as ``pending``, and the notice's dedupe
    decides whether the model has already heard. The user line is for ``found``
    only; a pending run was already shown when it was found.
    """

    def test_the_next_pass_carries_the_run_as_pending_and_it_is_told_once(
        self, manifest: Path
    ):
        _seed(_start("5109aaaa", ago_s=40))
        first = unfinished.reconcile(_payload(), manifest=manifest, now=NOW)
        assert [item.inv for item in first.found] == ["5109aaaa"]
        assert first.pending == []
        assert unfinished.model_notice(first.found + first.pending, _payload(), "Stop") is None

        later = NOW + timedelta(seconds=2)
        second = unfinished.reconcile(_payload(), manifest=manifest, now=later)
        assert second.found == [] and second.written == 0
        assert [item.inv for item in second.pending] == ["5109aaaa"]
        assert unfinished.user_lines(second.found) == []
        told = unfinished.model_notice(
            second.found + second.pending, _payload(), "UserPromptSubmit"
        )
        assert told is not None and "did not finish on UserPromptSubmit" in told

        third = unfinished.reconcile(
            _payload(), manifest=manifest, now=later + timedelta(seconds=2)
        )
        assert [item.inv for item in third.pending] == ["5109aaaa"]
        assert unfinished.model_notice(third.found + third.pending, _payload(), "PreToolUse") is None
        assert len(_overdue_rows()) == 1

    def test_a_late_finisher_is_never_pending(self, manifest: Path):
        start = _start("1a7e0001", ago_s=40)
        _seed(start)
        unfinished.reconcile(_payload(), manifest=manifest, now=NOW)
        _seed(_end(start, ago_s=-1))  # the end row lands after the overdue row
        result = unfinished.reconcile(
            _payload(), manifest=manifest, now=NOW + timedelta(seconds=2)
        )
        assert result.found == [] and result.pending == []


@pytest.mark.parametrize("suffix", ["Z", "+00:00"])
class TestATimeIsReadAlikeWithZAndWithAnOffset:
    """Hook outcomes are stamped with ``Z``, hook events with ``+00:00``."""

    def test_by_the_reader_of_unfinished_runs(self, manifest: Path, suffix: str):
        # The budget is 15 s: a time that cannot be read finds neither run.
        over, within = _start("0fe40001", ago_s=16), _start("1b0d0001", ago_s=14)
        for row in (over, within):
            row["ts"] = row["ts"].replace("Z", suffix)
        _seed(over, within)
        result = unfinished.reconcile(_payload(), manifest=manifest, now=NOW)
        assert [item.inv for item in result.found] == ["0fe40001"]

    def test_by_the_outcomes_report(self, suffix: str):
        read = _outcomes_report()["parse_ts"](f"2026-09-22T08:30:00.123{suffix}")
        assert read == NOW + timedelta(milliseconds=123)

    def test_by_the_session_summary(self, tmp_path: Path, monkeypatch, suffix: str):
        # A start that cannot be read would list both files as this session's.
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        started = _iso(NOW).replace("Z", suffix)
        assert side_state(_payload()).append_record(
            HOOK_EVENTS, {"event_type": "SessionStart", "timestamp": started}
        )
        git(tmp_path, "init")
        bgp = tmp_path / "protocol-testing" / "bgp"
        (bgp / ".panther-ivy").mkdir(parents=True)
        for name, offset in (("before.ivy", -1), ("after.ivy", 1)):
            (bgp / name).write_text("#lang ivy1.7\n")
            written = NOW.timestamp() + offset
            os.utime(bgp / name, (written, written))
        found = [Path(path).name for path in find_modified_ivy_files(_payload())]
        assert found == ["after.ivy"]


def _outcomes_report() -> dict:
    """The names that ``scripts/render-hook-outcomes.py`` defines."""
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    return runpy.run_path(str(scripts / "render-hook-outcomes.py"))


def test_the_outcomes_report_passes_over_a_time_that_is_not_text():
    """One damaged row does not cost the reader the report on all the others."""
    damaged, whole = _start("bad00001"), _start("900d0001", ago_s=5)
    damaged["ts"] = None
    report = _outcomes_report()["analyse"]([damaged, whole], {})
    assert {run.inv for run in report.running} == {"bad00001", "900d0001"}
    assert report.now == NOW - timedelta(seconds=5)
