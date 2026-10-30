"""``mcp/activity.py`` heals a recorded ``down`` once a newer server of this session is alive.

Statusline Repair ticket 62, landing ticket 45's rulings R1, R4 and R5. After this session's MCP
server dies, Claude Code starts a new one for the next ivy-tools call (a *relaunch*). PreToolUse
``mcp/health.py`` runs before that reconnect, so it meets only the dead PID file, unlinks it and
records ``down``; the call then succeeds on the new server, and nothing wrote ``mcp`` again. The
bar read ``mcp:?`` (a live process beside a cached ``down``) until some later ivy-tools call.

The rule is written once, ``lib/mcp_heal.py::heal_mcp_section``, so the turn-boundary heal
(ticket 63) calls the same one: a cached ``down`` or ``unknown`` without the ``provisional`` marker
becomes ``up`` only when a live PID file of this session was modified after the record's
``last_checked_at``. It unlinks nothing and leaves the breaker alone.

Plan-time rulings (user): P1, the carrier is ``mcp/activity.py``, and only an ivy-tools call
attempts the heal; P2, its line gains a clause only when the cached ``mcp`` read ``down`` or
``unknown``, and reads as it did otherwise.

Five tests here pass before the landing too, because they pin what must not change: the line on a
cached ``up`` or ``starting``, the line with no session file, a payload naming no session, a
Serena call, and the registration. The mutation check is what shows each of them bites.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import lib.server_evidence as server_evidence  # noqa: E402
import lib.statusline_cache as sc  # noqa: E402

ACTIVITY = SCRIPTS / "mcp" / "activity.py"
SID = "heal-own-session"
IVY_TOOL = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_status"
SERENA_TOOL = "mcp__plugin_panther-ivy-plugin_serena__ivy_diagnostics"

#: When the cached record was written. Whole seconds, so a PID file's mtime can equal it exactly.
STAMP = "2026-10-06T09:00:00+00:00"
RECORDED_AT = datetime.fromisoformat(STAMP).timestamp()
LATER_STAMP = "2026-10-06T09:00:30+00:00"

SERVER_PID = 4242

_DOWN = {"status": "down", "last_error": "died"}


def _activity_line(tool: str = IVY_TOOL) -> str:
    """The hook's line as it read before this ticket, and still reads when no heal is attempted."""
    return (
        f"[ivy-activity] recorded 1 activity signal (mcp:{tool}) "
        "to side-state slot SESSION_ACTIVITY"
    )


class _Ps:
    """``pid_state`` answered from a table, recording every PID it was asked about."""

    def __init__(self) -> None:
        self.states: dict[int, str] = {}
        self.asked: list[int] = []
        self.before_answer = None

    def __call__(self, pid: int) -> str:
        self.asked.append(pid)
        if self.before_answer is not None:
            self.before_answer()
        return self.states[pid]


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "panther_ivy"
    (root / "protocol-testing").mkdir(parents=True)
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(root))
    return root


@pytest.fixture
def ps(monkeypatch: pytest.MonkeyPatch) -> _Ps:
    """No real ``ps``: the sandbox refuses it, and a heal must be shown to spend none."""
    table = _Ps()
    monkeypatch.setattr(importlib.import_module("lib.hook_utils.session"), "pid_state", table)
    return table


def _seed_mcp(ws: Path, section: dict, stamp: str = STAMP) -> None:
    outcome = sc.update_session_section(
        str(ws), SID, "mcp", {**section, "last_checked_at": stamp}
    )
    assert outcome.written, outcome


def _restamp(ws: Path, stamp: str | None) -> None:
    """Give the cached ``mcp`` a ``last_checked_at`` no writer would, or none at all."""
    path = sc.session_path_for(str(ws), SID)
    body = json.loads(path.read_text())
    if stamp is None:
        del body["mcp"]["last_checked_at"]
    else:
        body["mcp"]["last_checked_at"] = stamp
    path.write_text(json.dumps(body))


def _mcp(ws: Path) -> dict:
    return json.loads(sc.session_path_for(str(ws), SID).read_text())["mcp"]


def _seed_server(
    seeds, ps: _Ps, *, state: str = "alive", started: float = RECORDED_AT + 5
) -> Path:
    """This session's PID file, written at ``started`` and naming a process in ``state``."""
    path = seeds.pid(SID, SERVER_PID)
    os.utime(path, (started, started))
    ps.states[SERVER_PID] = state
    return path


def _call(
    monkeypatch: pytest.MonkeyPatch,
    capsys,
    *,
    sid: str | None = SID,
    tool: str = IVY_TOOL,
    mark_refused: bool = False,
) -> str:
    """Run the real hook in-process on a PostToolUse payload and return its line.

    ``mark_refused`` makes the activity mark report a write the store refused.
    """
    monkeypatch.delitem(sys.modules, "t62_activity", raising=False)
    spec = importlib.util.spec_from_file_location("t62_activity", str(ACTIVITY))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if mark_refused:
        monkeypatch.setattr(mod, "mark_session_activity", lambda signal: False)
    payload: dict = {"hook_event_name": "PostToolUse", "tool_name": tool, "tool_input": {}}
    if sid is not None:
        payload["session_id"] = sid
    # The stash ``read_stdin`` fills: the activity mark keys its slot on it, so patching
    # ``read_stdin`` alone would leave the mark with no session.
    monkeypatch.setattr(sys.modules[mod.read_stdin.__module__], "_last_stdin", payload)
    mod.main()
    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    message = json.loads(lines[-1])["systemMessage"]
    if message.startswith("WARN:") and " | " in message:
        block, message = message.split(" | ", 1)
        assert sc.UNREAD_WRITE_MARK not in block, block
    return message


# --- The heal -------------------------------------------------------------------------------------


class TestARelaunchedServerIsRecorded:
    def test_a_recorded_down_becomes_up_when_a_newer_server_is_alive(
        self, ws, server_evidence_seeds, ps, monkeypatch, capsys
    ):
        _seed_mcp(ws, _DOWN)
        _seed_server(server_evidence_seeds, ps)

        line = _call(monkeypatch, capsys)

        section = _mcp(ws)
        assert section["status"] == "up"
        # A write replaces the section whole (08 Q1): the failure's token goes with it.
        assert "last_error" not in section
        assert section["last_checked_at"] != STAMP
        assert line == (
            _activity_line()
            + "; recorded mcp up (a server newer than the recorded down is alive) to "
            + str(sc.session_path_for(str(ws), SID))
        )

    def test_a_recorded_unknown_heals_the_same_way(
        self, ws, server_evidence_seeds, ps, monkeypatch, capsys
    ):
        _seed_mcp(ws, {"status": "unknown"})
        _seed_server(server_evidence_seeds, ps)

        line = _call(monkeypatch, capsys)

        assert _mcp(ws)["status"] == "up"
        assert "; recorded mcp up (a server newer than the recorded unknown is alive) to " in line

    def test_the_heal_leaves_the_breaker_and_the_pid_file_alone(
        self, ws, server_evidence_seeds, ps, monkeypatch, capsys
    ):
        """45's R5 and 31's R7: ``health.py`` alone counts strikes and unlinks a dead file."""
        import lib.hook_utils as hook_utils

        payload = {"session_id": SID}
        hook_utils.bump_mcp_failures(payload)
        hook_utils.bump_mcp_failures(payload)
        _seed_mcp(ws, _DOWN)
        pid_file = _seed_server(server_evidence_seeds, ps)

        _call(monkeypatch, capsys)

        assert _mcp(ws)["status"] == "up"
        assert hook_utils.mcp_failure_count(payload) == 2
        assert pid_file.exists()

    def test_the_heal_does_not_depend_on_the_activity_mark(
        self, ws, server_evidence_seeds, ps, monkeypatch, capsys
    ):
        """Two independent writes: a flag the store refused does not cost the bar its heal."""
        _seed_mcp(ws, _DOWN)
        _seed_server(server_evidence_seeds, ps)

        line = _call(monkeypatch, capsys, mark_refused=True)

        assert _mcp(ws)["status"] == "up"
        assert line == (
            f"[ivy-activity] activity signal mcp:{IVY_TOOL} not recorded (side-state write failed)"
            "; recorded mcp up (a server newer than the recorded down is alive) to "
            + str(sc.session_path_for(str(ws), SID))
        )


# --- What is never healed -------------------------------------------------------------------------


class TestWhatIsNeverHealed:
    def test_a_provisional_value_is_left_alone(
        self, ws, server_evidence_seeds, ps, monkeypatch, capsys
    ):
        """The marker gate's own case.

        No writer produces this shape today: every provisional value is ``starting``
        (``workspace/detect.py``), which the status gate already turns away. A provisional ``down``
        is seeded so the marker gate is tested on its own and not through the status gate.
        """
        _seed_mcp(ws, {**_DOWN, sc.PROVISIONAL: True})
        _seed_server(server_evidence_seeds, ps)

        line = _call(monkeypatch, capsys)

        assert _mcp(ws) == {**_DOWN, sc.PROVISIONAL: True, "last_checked_at": STAMP}
        assert ps.asked == []
        assert line == _activity_line() + "; mcp left down (its value is provisional)"

    @pytest.mark.parametrize("started", [RECORDED_AT - 5, RECORDED_AT], ids=["older", "equal"])
    def test_a_server_no_newer_than_the_record_is_not_proof(
        self, ws, server_evidence_seeds, ps, monkeypatch, capsys, started
    ):
        """The live server is the one the record already judged, or cannot be shown not to be."""
        _seed_mcp(ws, _DOWN)
        _seed_server(server_evidence_seeds, ps, started=started)

        line = _call(monkeypatch, capsys)

        assert _mcp(ws) == {**_DOWN, "last_checked_at": STAMP}
        assert line == (
            _activity_line()
            + "; mcp left down (this session's live server is not newer than the record)"
        )

    @pytest.mark.parametrize(
        ("state", "words"),
        [
            ("dead", "every PID file of this session's names a dead process"),
            ("unknown", "this session's server process could not be checked"),
        ],
    )
    def test_a_server_that_is_not_alive_heals_nothing_and_loses_no_file(
        self, ws, server_evidence_seeds, ps, monkeypatch, capsys, state, words
    ):
        _seed_mcp(ws, _DOWN)
        pid_file = _seed_server(server_evidence_seeds, ps, state=state)

        line = _call(monkeypatch, capsys)

        assert _mcp(ws) == {**_DOWN, "last_checked_at": STAMP}
        assert pid_file.exists()
        assert line == _activity_line() + f"; mcp left down ({words})"

    def test_no_pid_file_heals_nothing(self, ws, server_evidence_seeds, ps, monkeypatch, capsys):
        _seed_mcp(ws, {"status": "unknown"})

        line = _call(monkeypatch, capsys)

        assert _mcp(ws) == {"status": "unknown", "last_checked_at": STAMP}
        assert line == _activity_line() + "; mcp left unknown (this session has no PID file)"

    @pytest.mark.parametrize(
        "stamp", [None, "not-a-date", "2026-10-06T09:00:00"], ids=["absent", "garbage", "naive"]
    )
    def test_a_record_with_no_readable_stamp_is_never_healed(
        self, ws, server_evidence_seeds, ps, monkeypatch, capsys, stamp
    ):
        """Without the stamp nothing shows the live server started after the record."""
        _seed_mcp(ws, _DOWN)
        _restamp(ws, stamp)
        _seed_server(server_evidence_seeds, ps)

        line = _call(monkeypatch, capsys)

        assert _mcp(ws)["status"] == "down"
        assert ps.asked == []
        assert line == (
            _activity_line() + "; mcp left down (the record carries no readable last_checked_at)"
        )


# --- The healthy path -----------------------------------------------------------------------------


class TestTheHealthyPathSpendsNothing:
    @pytest.mark.parametrize("status", ["up", "starting"])
    def test_a_status_that_needs_no_heal_asks_ps_nothing_and_the_line_is_unchanged(
        self, ws, server_evidence_seeds, ps, monkeypatch, capsys, status
    ):
        _seed_mcp(ws, {"status": status})
        _seed_server(server_evidence_seeds, ps)

        line = _call(monkeypatch, capsys)

        assert _mcp(ws) == {"status": status, "last_checked_at": STAMP}
        assert ps.asked == []
        assert line == _activity_line()

    def test_no_session_file_is_not_created_and_the_line_is_unchanged(
        self, ws, server_evidence_seeds, ps, monkeypatch, capsys
    ):
        _seed_server(server_evidence_seeds, ps)

        line = _call(monkeypatch, capsys)

        assert not sc.session_path_for(str(ws), SID).exists()
        assert ps.asked == []
        assert line == _activity_line()


# --- Whose session, and which calls ---------------------------------------------------------------


class TestWhoseSessionAndWhichCalls:
    def test_a_payload_naming_no_session_heals_nothing(
        self, ws, server_evidence_seeds, ps, monkeypatch, capsys
    ):
        """Hook-review 44 and 46: the payload's session alone, never the ambient one."""
        monkeypatch.setenv("IVY_SESSION_ID", SID)
        _seed_mcp(ws, _DOWN)
        _seed_server(server_evidence_seeds, ps)

        line = _call(monkeypatch, capsys, sid=None)

        assert _mcp(ws) == {**_DOWN, "last_checked_at": STAMP}
        assert ps.asked == []
        assert line.endswith("not recorded (the hook input names no session)"), line

    def test_a_serena_call_marks_activity_and_attempts_no_heal(
        self, ws, server_evidence_seeds, ps, monkeypatch, capsys
    ):
        """P1: the hook's matcher takes Serena's tools too, and the heal is an ivy-tools call's."""
        _seed_mcp(ws, _DOWN)
        _seed_server(server_evidence_seeds, ps)

        line = _call(monkeypatch, capsys, tool=SERENA_TOOL)

        assert _mcp(ws) == {**_DOWN, "last_checked_at": STAMP}
        assert ps.asked == []
        assert line == _activity_line(SERENA_TOOL)


# --- A concurrent writer --------------------------------------------------------------------------


class TestAConcurrentWriteWins:
    def test_a_record_rewritten_while_ps_ran_is_kept(
        self, ws, server_evidence_seeds, ps, monkeypatch, capsys
    ):
        """The read is unlocked and ``ps`` can take two seconds, so the write re-checks under the lock.

        ``health.py`` records a fresh ``down`` while the heal waits on ``ps``. That record judged a
        later moment than the one the heal read, so it stands.
        """
        _seed_mcp(ws, _DOWN)
        _seed_server(server_evidence_seeds, ps)
        newer = {"status": "down", "last_error": "tcp-unreachable"}
        ps.before_answer = lambda: _seed_mcp(ws, newer, LATER_STAMP)

        line = _call(monkeypatch, capsys)

        assert _mcp(ws) == {**newer, "last_checked_at": LATER_STAMP}
        assert line == _activity_line() + "; mcp left down (it changed while the heal ran)"

    def test_a_starting_written_while_ps_ran_is_never_replaced(
        self, ws, server_evidence_seeds, ps, monkeypatch, capsys
    ):
        """45's R5: the heal never replaces ``starting``, whatever the stamp says.

        Synthetic: the rewrite carries the old stamp over, which no writer does (every write
        re-stamps the section). It is seeded that way so the status half of the under-lock
        check is tested on its own and not through the stamp.
        """
        _seed_mcp(ws, _DOWN)
        _seed_server(server_evidence_seeds, ps)
        ps.before_answer = lambda: _seed_mcp(ws, {"status": "starting"}, STAMP)

        line = _call(monkeypatch, capsys)

        assert _mcp(ws) == {"status": "starting", "last_checked_at": STAMP}
        assert line == _activity_line() + "; mcp left down (it changed while the heal ran)"


# --- The rule itself, as the turn-boundary heal will call it --------------------------------------


class TestTheRuleItself:
    def test_a_heal_hands_back_the_write_unread(self, ws, server_evidence_seeds, ps):
        """39's must-use check: the calling hook reads the outcome, so the rule must not."""
        mcp_heal = importlib.import_module("lib.mcp_heal")
        _seed_mcp(ws, _DOWN)
        _seed_server(server_evidence_seeds, ps)

        heal = mcp_heal.heal_mcp_section(SID)

        assert heal.was == "down"
        assert heal.declined is None
        assert [unread.sections for unread in sc.take_unread_writes()] == ["mcp"]
        assert heal.write.written is True

    def test_a_decline_names_its_check_and_attempts_no_write(self, ws, server_evidence_seeds, ps):
        mcp_heal = importlib.import_module("lib.mcp_heal")
        _seed_mcp(ws, {"status": "up"})

        heal = mcp_heal.heal_mcp_section(SID)

        assert heal == mcp_heal.McpHeal(was="up", declined="cached mcp is up", write=None)

    def test_no_cached_section_is_a_decline_too(self, ws, ps):
        mcp_heal = importlib.import_module("lib.mcp_heal")

        heal = mcp_heal.heal_mcp_section(SID)

        assert heal == mcp_heal.McpHeal(
            was=None, declined="no cached mcp of this session's", write=None
        )

    def test_only_down_and_unknown_are_healable(self):
        mcp_heal = importlib.import_module("lib.mcp_heal")

        assert mcp_heal.HEALABLE == {"down", "unknown"}


# --- Registration and budget ----------------------------------------------------------------------


def test_the_carrier_is_on_posttooluse_for_ivy_tools_and_on_no_failed_call():
    """A failed call fires PostToolUseFailure, so a relaunch that failed is never healed (62)."""
    hooks = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text())["hooks"]

    def groups(event: str) -> list[dict]:
        return [
            group
            for group in hooks.get(event, [])
            if any(
                hook["command"].endswith("/hooks/scripts/mcp/activity.py")
                for hook in group["hooks"]
            )
        ]

    post = groups("PostToolUse")
    assert len(post) == 1, post
    assert re.search(post[0]["matcher"], IVY_TOOL), post[0]["matcher"]
    assert groups("PostToolUseFailure") == []


def test_a_heal_attempt_stays_inside_the_registration(ws, server_evidence_seeds, run_hook):
    """The whole process is timed from outside: a hook cannot report its own timeout.

    The PID file names this test's own process. Where ``ps`` runs, the heal lands; where the
    sandbox refuses it, the heal declines on an undetermined process. Either is an attempt.
    """
    _seed_mcp(ws, _DOWN)
    pid_file = server_evidence_seeds.pid(SID, os.getpid())
    os.utime(pid_file, (RECORDED_AT + 5, RECORDED_AT + 5))

    started = time.perf_counter()
    out = run_hook(
        ACTIVITY,
        payload={
            "hook_event_name": "PostToolUse",
            "session_id": SID,
            "tool_name": IVY_TOOL,
            "tool_input": {},
        },
    )
    elapsed = time.perf_counter() - started

    message = out["systemMessage"]
    assert "; recorded mcp up (" in message or "; mcp left down (" in message, message
    assert elapsed < 3.0, f"activity.py took {elapsed:.2f} s on a heal attempt (registration: 5 s)"


class TestKeepDown:
    """An ``unknown`` never replaces a recorded ``down``: the write condition on a new value."""

    def test_an_unknown_is_written_over_anything_but_a_recorded_down(self):
        mcp_heal = importlib.import_module("lib.mcp_heal")
        condition = mcp_heal.keep_down({"status": "unknown"})
        assert condition is not None
        assert condition({"status": "down", "last_error": "died"}) is True
        assert condition({"status": "up"}) is False
        assert condition({"status": "unknown"}) is False
        assert condition(None) is False

    @pytest.mark.parametrize("status", ["up", "starting", "down"])
    def test_any_other_value_is_written_without_a_condition(self, status):
        mcp_heal = importlib.import_module("lib.mcp_heal")
        assert mcp_heal.keep_down({"status": status}) is None

    def test_the_condition_holds_under_the_write_lock(self, ws):
        """Through the library's write: an ``unknown`` meets the recorded ``down`` and is skipped."""
        mcp_heal = importlib.import_module("lib.mcp_heal")
        _seed_mcp(ws, _DOWN)
        unknown = {"status": "unknown"}

        outcome = sc.update_session_section_from_hook(
            SID, "mcp", unknown, skip_if=mcp_heal.keep_down(unknown)
        )

        assert not outcome.written
        assert outcome.reason == sc.UNCHANGED
        assert mcp_heal.records_down(outcome.previous)
