"""Tests for ``scripts/render-hook-outcomes.py`` -- the outcome record's reader.

The record is written by ``lib/hook_utils/io.py::run_hook_main`` (hook-review
ticket 37): a ``start`` row before a hook's ``main`` and an ``end`` row after
it. The reader answers the two questions ticket 11 ruled a person asks of it:
which runs failed or never finished, and how long each hook takes. A start row
with no end row is judged against its registration's timeout in ``hooks.json``
-- rows deliberately carry no budget -- and "now" defaults to the newest row so
the answer does not depend on when the reader runs.

The fixture is the twelve scenarios of ticket 11's prototype, written the way
the guard writes them, plus the two shapes an ``overdue`` row comes in (ticket
38 writes those, from ticket 12's ruling 6) and one row of a phase nobody
defines. The two shapes are the distinction this reader has to draw: an
``overdue`` row followed by an ``end`` row is a run that was **late**, and one
with no ``end`` row after it is a run the observer found **unfinished** — the
same verdict the reader reaches on its own for a run nobody has noticed yet,
reported differently because one of them names who noticed and when.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests._hook_run import plugin_python

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "scripts" / "render-hook-outcomes.py"
FIXTURE = PLUGIN_ROOT / "tests" / "fixtures" / "hook-outcomes-sample.jsonl"

_HOOK_SCRIPTS_DIR = str(PLUGIN_ROOT / "hooks" / "scripts")
if _HOOK_SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _HOOK_SCRIPTS_DIR)


def _load():
    spec = importlib.util.spec_from_file_location("render_hook_outcomes", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    # Registered before execution: the script's dataclasses resolve their
    # (string, PEP 563) annotations through ``sys.modules[cls.__module__]``,
    # and an unregistered module makes that lookup return None.
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def manifest(tmp_path: Path) -> Path:
    """A hooks.json naming two budgets; every other hook falls to the runtime default."""
    path = tmp_path / "hooks.json"
    path.write_text(json.dumps({
        "hooks": {
            "PostToolUse": [{"matcher": "Edit|Write", "hooks": [{
                "type": "command",
                "command": "python3 ${CLAUDE_PLUGIN_ROOT}/hooks/scripts/posttooluse/lint/python-format.py",
                "timeout": 15,
            }]}],
            "PreToolUse": [{"matcher": ".*", "hooks": [{
                "type": "command",
                "command": "python3 ${CLAUDE_PLUGIN_ROOT}/hooks/scripts/observability/observe.py --event PreToolUse",
                "timeout": 5,
            }]}],
        },
    }))
    return path


class TestBudgets:
    def test_registrations_are_keyed_by_event_script_and_argv(self, manifest: Path):
        mod = _load()
        assert mod.budgets(manifest) == {
            ("PostToolUse", "posttooluse/lint/python-format.py", ""): 15,
            ("PreToolUse", "observability/observe.py", "--event PreToolUse"): 5,
        }

    def test_an_unreadable_manifest_yields_no_budgets(self, tmp_path: Path):
        mod = _load()
        assert mod.budgets(tmp_path / "nope.json") == {}
        (tmp_path / "bad.json").write_text("{")
        assert mod.budgets(tmp_path / "bad.json") == {}

    def test_the_table_has_one_owner(self):
        """``budgets`` lives in ``lib/hook_utils/unfinished.py`` since ticket 38.

        The observer judges a run against its registration and this reader
        reports the same judgement; two copies of that table would eventually
        disagree about which run was overdue, which is the one thing both
        surfaces have to agree on.
        """
        from lib.hook_utils.unfinished import budgets as owner

        assert _load().budgets is owner


class TestLoadRows:
    def test_torn_lines_are_skipped(self, tmp_path: Path):
        mod = _load()
        path = tmp_path / "hook-outcomes.jsonl"
        path.write_text(
            json.dumps({"inv": "a", "phase": "start"}) + "\n"
            + '{"inv": "b", "pha'
            + "\n"
            + json.dumps({"inv": "c", "phase": "end"}) + "\n"
        )
        assert [r["inv"] for r in mod.load_rows(path)] == ["a", "c"]

    def test_a_missing_file_reads_as_empty(self, tmp_path: Path):
        assert _load().load_rows(tmp_path / "absent.jsonl") == []


class TestAnalyse:
    def test_failed_runs_are_crash_silent_and_exit(self, manifest: Path):
        mod = _load()
        report = mod.analyse(mod.load_rows(FIXTURE), mod.budgets(manifest))
        failed = {run.inv: run.end["outcome"] for run in report.failed}
        assert failed == {
            "a04b91c2": "crash",
            "d77f0e19": "exit",
            "0b8c9e42": "exit",
            "91a4c3e8": "silent",
        }

    def test_a_deny_is_a_normal_outcome(self, manifest: Path):
        mod = _load()
        report = mod.analyse(mod.load_rows(FIXTURE), mod.budgets(manifest))
        assert "b913d6aa" not in {run.inv for run in report.failed}
        deny = next(run for run in report.runs if run.inv == "b913d6aa")
        assert deny.end["outcome"] == "deny"

    def test_a_start_with_no_end_past_its_budget_is_unfinished(self, manifest: Path):
        mod = _load()
        report = mod.analyse(mod.load_rows(FIXTURE), mod.budgets(manifest))
        assert [run.inv for run in report.unfinished] == ["c2d0a7f3", "b0a7c0de"]
        assert report.unfinished[0].budget_s == 15
        assert report.running == []

    def test_a_start_with_no_end_within_its_budget_is_still_running(self, manifest: Path):
        mod = _load()
        now = mod.parse_ts("2026-09-21T10:44:20.000Z")  # 3 s after c2d0a7f3 started
        report = mod.analyse(mod.load_rows(FIXTURE), mod.budgets(manifest), now=now)
        assert [run.inv for run in report.running] == ["c2d0a7f3"]
        # b0a7c0de stays unfinished at any ``now``: the observer already wrote
        # its ``overdue`` row, and that is a judgement this reader honours
        # rather than re-derives -- the observer was there at the time.
        assert [run.inv for run in report.unfinished] == ["b0a7c0de"]

    def test_an_observer_found_run_is_unfinished_whoever_is_asking(self, manifest: Path):
        """An ``overdue`` row with no ``end`` after it is the observer's verdict."""
        mod = _load()
        report = mod.analyse(mod.load_rows(FIXTURE), mod.budgets(manifest))
        found = next(run for run in report.unfinished if run.inv == "b0a7c0de")
        assert found.end is None
        assert found.found_by == "observability/observe.py"
        assert found.found_at == "2026-09-21T10:48:15.000Z"
        assert found not in report.late, "it never finished, so it was not merely late"

    def test_a_run_nobody_has_noticed_yet_names_no_finder(self, manifest: Path):
        mod = _load()
        report = mod.analyse(mod.load_rows(FIXTURE), mod.budgets(manifest))
        unnoticed = next(run for run in report.unfinished if run.inv == "c2d0a7f3")
        assert unnoticed.found_at is None and unnoticed.found_by is None

    def test_an_unregistered_hook_falls_back_to_the_runtime_default(self, tmp_path: Path):
        mod = _load()
        rows = [{
            "ts": "2026-09-21T10:00:00.000Z", "session_id": "s", "inv": "deadbeef",
            "event": "Stop", "hook": "record/turn-end.py", "argv": "", "phase": "start",
        }]
        soon = mod.parse_ts("2026-09-21T10:00:59.000Z")
        late = mod.parse_ts("2026-09-21T10:01:01.000Z")
        assert mod.analyse(rows, {}, now=soon).running[0].budget_s == 60
        assert [run.inv for run in mod.analyse(rows, {}, now=late).unfinished] == ["deadbeef"]

    def test_an_overdue_row_marks_a_late_run_and_an_unknown_phase_is_ignored(
        self, manifest: Path
    ):
        mod = _load()
        rows = mod.load_rows(FIXTURE)
        assert any(r.get("phase") == "note" for r in rows), "fixture lost its unknown-phase row"
        report = mod.analyse(rows, mod.budgets(manifest))
        assert [run.inv for run in report.late] == ["f00dfeed"]
        late = report.late[0]
        assert late.end is not None and late.end["outcome"] == "noop"
        assert late not in report.unfinished and late not in report.failed
        assert len(report.runs) == 14
        assert "0badcafe" not in {run.inv for run in report.runs}


class TestRender:
    def test_table_one_names_each_failed_and_unfinished_run(self, manifest: Path):
        mod = _load()
        text = mod.render(mod.load_rows(FIXTURE), "sid-1", mod.budgets(manifest))
        table_one = text.split("Per hook")[0]
        assert "UNFINISHED" in table_one
        assert "posttooluse/lint/python-format.py" in table_one
        assert "15 s" in table_one
        assert "CRASH NameError" in table_one
        assert "SILENT" in table_one
        assert table_one.count("EXIT code 2") == 2
        assert "mcp/health.py" not in table_one, "a deny is a normal outcome"
        assert "render/summary/main.py" not in table_one, "a late run that ended is not a failure"

    def test_table_one_says_who_found_an_observer_found_run(self, manifest: Path):
        """The two UNFINISHED renderings, told apart by whether anyone noticed."""
        mod = _load()
        text = mod.render(mod.load_rows(FIXTURE), "sid-1", mod.budgets(manifest))
        table_one = text.split("Per hook")[0]
        assert (
            "UNFINISHED - found 10:48:15 by observability/observe.py, 15 s budget"
            in table_one
        ), table_one
        assert "UNFINISHED - no end row 15 s after its start" in table_one, table_one

    def test_table_two_gives_runs_median_and_max_per_hook_and_argv(self, manifest: Path):
        mod = _load()
        text = mod.render(mod.load_rows(FIXTURE), "sid-1", mod.budgets(manifest))
        table_two = text.split("Per hook")[1]
        fmt = next(
            line for line in table_two.splitlines()
            if "posttooluse/lint/python-format.py" in line
        )
        assert "1842" in fmt and "noop,unfinished" in fmt
        assert any("observability/observe.py --event PreToolUse" in line for line in table_two.splitlines())
        assert any("observability/observe.py --event PostToolUse" in line for line in table_two.splitlines())

    def test_the_header_counts_runs_failed_unfinished_and_late(self, manifest: Path):
        mod = _load()
        text = mod.render(mod.load_rows(FIXTURE), "sid-1", mod.budgets(manifest))
        head = text.splitlines()[0]
        assert "14 runs" in head and "4 failed" in head
        assert "2 unfinished" in head and "1 late" in head

    def test_an_empty_record_says_so(self):
        assert "no hook runs recorded" in _load().render([], "sid-1", {})


class TestTheSessionEndBudget:
    """A SessionEnd run is judged, and printed, against the budget those hooks share.

    The reader takes the budget from the same owner the observer does, so the
    two cannot disagree about a run cut at 1.5 s: with no registration in the
    fixture manifest, the old lookup gave it the runtime default of 60 s.
    """

    #: 1.6 s after the start row below.
    _LATER = "2026-09-21T11:00:01.600Z"

    @pytest.fixture(autouse=True)
    def _no_ambient_budget(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("CLAUDE_CODE_SESSIONEND_HOOKS_TIMEOUT_MS", raising=False)

    @staticmethod
    def _rows() -> list[dict]:
        return [
            {
                "ts": "2026-09-21T11:00:00.000Z",
                "session_id": "sid-1",
                "inv": "5e55aaaa",
                "event": "SessionEnd",
                "hook": "cleanup/ivy-lsp.py",
                "argv": "",
                "phase": "start",
            }
        ]

    def test_a_session_end_run_is_unfinished_after_the_shared_budget(
        self, manifest: Path
    ):
        mod = _load()
        report = mod.analyse(
            self._rows(), mod.budgets(manifest), now=mod.parse_ts(self._LATER)
        )

        assert [run.inv for run in report.unfinished] == ["5e55aaaa"]
        assert report.unfinished[0].budget_s == 1.5

    def test_the_table_prints_the_fraction(self, manifest: Path):
        mod = _load()
        text = mod.render(
            self._rows(), "sid-1", mod.budgets(manifest), mod.parse_ts(self._LATER)
        )

        assert "UNFINISHED - no end row 1.5 s after its start" in text, text


class TestResolveRecord:
    """Where the reader looks when it is given a session, and when it is not."""

    def test_no_session_given_reads_the_current_sessions_record(self, monkeypatch):
        from lib.side_state import HOOK_OUTCOMES, side_state

        for var in ("CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID"):
            monkeypatch.delenv(var, raising=False)
        monkeypatch.setenv("IVY_SESSION_ID", "sess-current")
        seeded = side_state({"session_id": "sess-current"})
        assert seeded.append_record(HOOK_OUTCOMES, {"phase": "start"})

        found = _load().resolve_record(None, None)

        assert found is not None and found == seeded.path(HOOK_OUTCOMES)

    def test_a_named_session_wins_over_the_current_one(self, monkeypatch):
        from lib.side_state import HOOK_OUTCOMES, side_state

        monkeypatch.setenv("IVY_SESSION_ID", "sess-current")
        named = side_state({"session_id": "sess-named"}).path(HOOK_OUTCOMES)

        assert _load().resolve_record("sess-named", None) == named

    def test_an_explicit_file_wins_over_every_session(self, monkeypatch, tmp_path: Path):
        monkeypatch.setenv("IVY_SESSION_ID", "sess-current")
        explicit = tmp_path / "elsewhere.jsonl"

        assert _load().resolve_record("sess-named", str(explicit)) == explicit


class TestMain:
    def test_file_and_manifest_render_the_fixture(self, manifest: Path):
        proc = subprocess.run(
            [plugin_python(), str(SCRIPT), "--file", str(FIXTURE), "--manifest", str(manifest)],
            capture_output=True, text=True, timeout=30, env=os.environ.copy(),
        )
        assert proc.returncode == 0, proc.stderr
        assert "Failed or unfinished runs" in proc.stdout
        assert "Per hook" in proc.stdout
        assert str(FIXTURE) in proc.stdout

    def test_a_missing_record_is_reported_not_an_error(self, tmp_path: Path):
        proc = subprocess.run(
            [plugin_python(), str(SCRIPT), "--file", str(tmp_path / "absent.jsonl")],
            capture_output=True, text=True, timeout=30, env=os.environ.copy(),
        )
        assert proc.returncode == 0, proc.stderr
        assert "No outcome record" in proc.stdout


def _run_rows(inv, ts, event, hook, agent=None, end_ts=None, outcome="noop", warnings=None):
    """A start row, and an end row unless ``end_ts`` is None, naming ``agent``.

    ``agent`` is ``(agent_id, agent_type)``; None writes neither key, the shape
    of a row written before rows named their agent. ``warnings`` is the end
    row's count of the warnings the run pushed; None writes no key, as the
    guard does when the run pushed none.
    """
    pair = {} if agent is None else {"agent_id": agent[0], "agent_type": agent[1]}
    base = {"session_id": "sid-a", "inv": inv, "event": event, "hook": hook, "argv": ""}
    rows = [{"ts": ts, **base, **pair, "phase": "start"}]
    if end_ts is not None:
        end = {"ts": end_ts, **base, **pair, "phase": "end", "outcome": outcome, "ms": 5}
        if warnings is not None:
            end["warnings"] = warnings
        rows.append(end)
    return rows


MAIN = ("", "")
EXPLORE_1 = ("aexp1", "Explore")
EXPLORE_2 = ("aexp2", "Explore")
GENERAL = ("agp1", "general-purpose")
STOP_ONLY = ("astop1", "")
_FMT = "posttooluse/lint/python-format.py"


def _agent_rows() -> list[dict]:
    """One session's runs, one or more of every group the per-agent line names.

    ``e3`` never ends: by the newest row (10:00:30) it is past its 15 s budget,
    while the newest row of its own agent is its start at 10:00:01.
    """
    t = "2026-09-21T10:00:"
    return [
        *_run_rows("m1", t + "00.000Z", "PreToolUse", "mcp/health.py", MAIN, t + "00.010Z"),
        *_run_rows("e3", t + "01.000Z", "PostToolUse", _FMT, EXPLORE_2),
        *_run_rows("m2", t + "02.000Z", "UserPromptSubmit", "prompt/style.py", MAIN, t + "02.010Z"),
        *_run_rows("n1", t + "03.000Z", "Notification", "observability/observe.py", MAIN, t + "03.010Z"),
        *_run_rows("e1", t + "04.000Z", "PreToolUse", "mcp/health.py", EXPLORE_1, t + "04.010Z"),
        *_run_rows("e2", t + "05.000Z", "PreToolUse", "mcp/health.py", EXPLORE_2, t + "05.010Z"),
        *_run_rows("g1", t + "06.000Z", "PreToolUse", "mcp/health.py", GENERAL, t + "06.010Z"),
        *_run_rows("s1", t + "07.000Z", "SubagentStop", "record/agent-dispatch.py", STOP_ONLY, t + "07.010Z"),
        *_run_rows("k1", t + "08.000Z", "PreToolUse", "mcp/health.py", None, t + "08.010Z"),
        *_run_rows("m3", t + "30.000Z", "Stop", "record/turn-end.py", MAIN, t + "30.010Z"),
    ]


class TestTheAgents:
    """The per-agent line, and the ``--agent`` filter."""

    LINE = (
        "agents: main thread 3 · no agent named (Notification) 1 · Explore 3 (2 agents)"
        " · general-purpose 1 (1 agent) · no type given (stop only) 1 (1 agent)"
        " · not recorded (written before rows named their agent) 1"
    )

    @staticmethod
    def _render(manifest: Path, agent=None, rows=None) -> str:
        mod = _load()
        rows = _agent_rows() if rows is None else rows
        return mod.render(rows, "sid-a", mod.budgets(manifest), agent=agent)

    def test_the_line_counts_runs_per_group_in_order(self, manifest: Path):
        assert self._render(manifest).splitlines()[1] == self.LINE

    def test_a_record_written_before_rows_named_their_agent_is_not_recorded(
        self, manifest: Path
    ):
        mod = _load()
        text = mod.render(mod.load_rows(FIXTURE), "sid-1", mod.budgets(manifest))
        assert text.splitlines()[1] == (
            "agents: not recorded (written before rows named their agent) 14"
        )

    def test_a_type_selects_every_agent_of_that_type(self, manifest: Path):
        text = self._render(manifest, agent="Explore")
        head = text.splitlines()[0]
        assert "3 runs" in head and "agent: Explore" in head, head
        assert text.splitlines()[1] == self.LINE, "the line counts the whole record"
        assert _FMT in text
        assert "record/turn-end.py" not in text

    def test_an_id_selects_one_agent(self, manifest: Path):
        head = self._render(manifest, agent="aexp2").splitlines()[0]
        assert "2 runs" in head and "1 unfinished" in head, head

    def test_the_main_thread_is_asked_for_by_its_label(self, manifest: Path):
        text = self._render(manifest, agent="main thread")
        assert "3 runs" in text.splitlines()[0], text
        assert "prompt/style.py" in text and "record/turn-end.py" in text
        assert "record/agent-dispatch.py" not in text
        assert "observability/observe.py" not in text, "a Notification is not the main thread's"

    def test_a_typeless_agent_is_asked_for_by_its_label_or_its_id(self, manifest: Path):
        for value in ("no type given (stop only)", "astop1"):
            text = self._render(manifest, agent=value)
            assert "1 runs" in text.splitlines()[0], (value, text)
            assert "record/agent-dispatch.py" in text, value

    def test_the_notification_group_is_asked_for_by_its_label(self, manifest: Path):
        text = self._render(manifest, agent="no agent named (Notification)")
        assert "1 runs" in text.splitlines()[0], text
        assert "observability/observe.py" in text

    def test_a_run_is_judged_on_the_whole_record_before_the_filter(self, manifest: Path):
        """``now`` is the record's newest row, never the selected agent's."""
        text = self._render(manifest, agent="Explore")
        head = text.splitlines()[0]
        assert "1 unfinished" in head and "running" not in head, head
        assert "UNFINISHED - no end row 15 s after its start" in text, text

    def test_an_overdue_row_follows_its_run(self, manifest: Path):
        overdue = {
            "ts": "2026-09-21T10:00:20.000Z", "session_id": "sid-a", "inv": "e3",
            "event": "PostToolUse", "hook": _FMT, "argv": "",
            "agent_id": "aexp2", "agent_type": "Explore", "phase": "overdue",
            "by": "observability/observe.py",
        }
        text = self._render(manifest, agent="aexp2", rows=_agent_rows() + [overdue])
        assert "UNFINISHED - found 10:00:20 by observability/observe.py" in text, text
        assert text.splitlines()[1] == self.LINE, "an overdue row is not a run"

    def test_a_filter_that_selects_nothing_says_so_and_keeps_the_line(
        self, manifest: Path
    ):
        lines = self._render(manifest, agent="nobody").splitlines()
        assert lines[0] == "session sid-a   no hook run names agent nobody", lines
        assert lines[1] == self.LINE

    def test_the_command_line_takes_the_filter(self, manifest: Path, tmp_path: Path):
        record = tmp_path / "hook-outcomes.jsonl"
        record.write_text("".join(json.dumps(r) + "\n" for r in _agent_rows()))
        proc = subprocess.run(
            [
                plugin_python(), str(SCRIPT), "--file", str(record),
                "--manifest", str(manifest), "--agent", "general-purpose",
            ],
            capture_output=True, text=True, timeout=30, env=os.environ.copy(),
        )
        assert proc.returncode == 0, proc.stderr
        head = proc.stdout.splitlines()[0]
        assert "1 runs" in head and "agent: general-purpose" in head, proc.stdout


class TestTheWarnedRuns:
    """The runs whose end row counts the warnings they pushed.

    The count is per run: a run that pushed three warnings is one warned run.
    The header names the warned runs only when there are some, so a record
    written before end rows counted their warnings claims nothing; the per-hook
    table always shows the column, 0 included.
    """

    TITLE = "Per hook (runs, median ms, max ms, warned, outcomes):"
    _OBS = "observability/observe.py"

    @classmethod
    def _rows(cls, first=None, second=None) -> list[dict]:
        """Two runs of one hook, one per agent, then one run of another hook."""
        t = "2026-09-21T10:00:"
        return [
            *_run_rows(
                "w1",
                t + "00.000Z",
                "PostToolUse",
                cls._OBS,
                MAIN,
                t + "00.010Z",
                outcome="message",
                warnings=first,
            ),
            *_run_rows(
                "w2",
                t + "01.000Z",
                "PostToolUse",
                cls._OBS,
                EXPLORE_1,
                t + "01.010Z",
                outcome="message",
                warnings=second,
            ),
            *_run_rows(
                "w3", t + "02.000Z", "PreToolUse", "mcp/health.py", MAIN, t + "02.010Z"
            ),
        ]

    @staticmethod
    def _render(manifest: Path, rows: list[dict], agent=None) -> str:
        mod = _load()
        return mod.render(rows, "sid-a", mod.budgets(manifest), agent=agent)

    @classmethod
    def _columns(cls, text: str) -> dict[str, tuple[str, str]]:
        """Each per-hook line's ``(warned, outcomes)``, keyed by its hook.

        A hook's name can hold spaces (``observe.py --event PostToolUse``), so
        the line is split from the right.
        """
        table = text.split(cls.TITLE)[1]
        cells = {}
        for line in table.splitlines():
            if not line.strip():
                continue
            rest, warned, outcomes = line.rsplit(None, 2)
            cells[rest.split()[0]] = (warned, outcomes)
        return cells

    def test_the_title_names_the_column_before_the_outcomes(self, manifest: Path):
        text = self._render(manifest, self._rows(first=1))
        assert self.TITLE in text.splitlines(), text
        assert self._columns(text)[self._OBS] == ("1", "message"), text

    def test_a_run_that_warned_is_counted_in_the_header_and_its_hooks_column(
        self, manifest: Path
    ):
        text = self._render(manifest, self._rows(first=1))
        head = text.splitlines()[0]
        assert "   1 warned" in head, head
        cells = self._columns(text)
        assert cells[self._OBS][0] == "1", text
        assert cells["mcp/health.py"][0] == "0", text

    def test_a_run_is_counted_once_whatever_its_count(self, manifest: Path):
        text = self._render(manifest, self._rows(first=3))
        assert "   1 warned" in text.splitlines()[0], text
        assert self._columns(text)[self._OBS][0] == "1", text

    def test_each_run_that_warned_is_counted(self, manifest: Path):
        text = self._render(manifest, self._rows(first=1, second=2))
        assert "   2 warned" in text.splitlines()[0], text
        assert self._columns(text)[self._OBS][0] == "2", text

    def test_a_record_without_counts_claims_none(self, manifest: Path):
        text = self._render(manifest, self._rows())
        assert "warned" not in text.splitlines()[0], text
        assert {w for w, _ in self._columns(text).values()} == {"0"}, text

    def test_the_filter_keeps_the_selected_agents_warned_run(self, manifest: Path):
        text = self._render(manifest, self._rows(second=1), agent="Explore")
        assert "   1 warned" in text.splitlines()[0], text
        assert self._columns(text)[self._OBS][0] == "1", text

    def test_the_filter_drops_another_agents_warned_run(self, manifest: Path):
        text = self._render(manifest, self._rows(second=1), agent="main thread")
        assert "warned" not in text.splitlines()[0], text
        assert {w for w, _ in self._columns(text).values()} == {"0"}, text
