"""Claude Code's own record of a process joins an LSP to its session (Statusline Repair 61).

Claude Code hands its ``lspServers`` children no session variable, so the LSP that ``.lsp.json``
launches fell back to the shared hint file ``/tmp/ivy-session-<hash>.id``, which names whichever
session started last in the workspace. Its log then landed in a peer's directory as often as not,
and ``server_evidence`` (20's ruling P1) refused it, so ``lsp:`` read ``?`` with Serena off.

Claude Code keeps one record per live process, ``<config dir>/sessions/<pid>.json`` (measured on
2.1.289: ``pid``, ``sessionId``, ``procStart`` -- the process's ``ps -o lstart=`` in UTC -- and
more). The LSP's launcher is a direct child of that process, so the record of its parent names its
session exactly. The resolver consults it after the environment and before the shared hint, and
trusts it only when ``procStart`` matches the live process, so a record a reused PID left behind
names nobody.
"""

from __future__ import annotations

import calendar
import json
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.hook_utils import session as s  # noqa: E402

PID = 4242
STARTED = "Mon Oct  5 10:12:49 2026"
SID = "6d648aa8-9780-4f8a-9f5d-e793fcf7c6bc"


@pytest.fixture
def config_dir(tmp_path, monkeypatch):
    """A Claude Code config dir of the test's own; no real ``~/.claude`` is read."""
    root = tmp_path / "claude-config"
    (root / "sessions").mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(root))
    for var in ("IVY_SESSION_ID", "CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID"):
        monkeypatch.delenv(var, raising=False)
    return root


@pytest.fixture
def started(monkeypatch):
    """The live start time ``ps`` reports, per PID; a PID missing from it is one ``ps`` cannot see."""
    starts: dict[int, str] = {PID: STARTED}
    monkeypatch.setattr(s, "process_start_utc", lambda pid: starts.get(pid))
    return starts


def _record(config_dir: Path, pid: int = PID, **fields) -> Path:
    data = {"pid": pid, "sessionId": SID, "procStart": STARTED, "kind": "interactive"}
    data.update(fields)
    path = config_dir / "sessions" / f"{pid}.json"
    path.write_text(json.dumps(data))
    return path


# --- the reader ---


def test_a_record_whose_start_matches_the_live_process_names_its_session(config_dir, started):
    _record(config_dir)
    assert s.read_claude_session_record(PID) == SID


def test_the_config_dir_defaults_to_dot_claude_under_home(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert s.claude_sessions_dir() == tmp_path / ".claude" / "sessions"


def test_a_record_left_by_a_reused_pid_names_nobody(config_dir, started):
    _record(config_dir, procStart="Sun Oct  4 07:00:00 2026")
    assert s.read_claude_session_record(PID) is None


def test_a_process_ps_cannot_see_is_not_trusted(config_dir, started):
    """No start time to compare: the record is not proof, so it is not used."""
    started.clear()
    _record(config_dir)
    assert s.read_claude_session_record(PID) is None


@pytest.mark.parametrize(
    "fields",
    [
        {"pid": PID + 1},
        {"sessionId": ""},
        {"sessionId": "unknown"},
        {"procStart": ""},
    ],
    ids=["other-pid", "empty-id", "unknown-id", "no-start"],
)
def test_a_record_that_does_not_name_this_process_names_nobody(config_dir, started, fields):
    _record(config_dir, **fields)
    assert s.read_claude_session_record(PID) is None


def test_a_missing_or_unreadable_record_names_nobody(config_dir, started):
    assert s.read_claude_session_record(PID) is None
    (config_dir / "sessions" / f"{PID}.json").write_text("{not json")
    assert s.read_claude_session_record(PID) is None
    (config_dir / "sessions" / f"{PID}.json").write_text("[1, 2]")
    assert s.read_claude_session_record(PID) is None


def test_the_start_time_is_compared_whitespace_normalised(config_dir, started):
    """``ps`` pads ``lstart``; the record carries single spaces except the day's own padding."""
    started[PID] = "Mon Oct  5 10:12:49 2026   "
    _record(config_dir)
    assert s.read_claude_session_record(PID) == SID


#: A ``ps`` that prints ``lstart`` as the real one does: the month before the day under the C or
#: POSIX locale, the day before the month under ``en_NZ`` and its like (measured on macOS with
#: ``LANG=en_NZ.UTF-8``: ``Wed 21 Oct 12:30:24 2026`` against Claude Code's ``Wed Oct 21 12:30:24
#: 2026``). ``LC_ALL`` decides before ``LC_TIME``, and ``LC_TIME`` before ``LANG``.
_LOCALE_PS = """#!/bin/sh
locale="${LC_ALL:-${LC_TIME:-${LANG:-C}}}"
case "$locale" in
    C|C.*|POSIX) echo "Mon Oct  5 10:12:49 2026" ;;
    *) echo "Mon  5 Oct 10:12:49 2026" ;;
esac
"""


@pytest.fixture
def day_first_locale(tmp_path, monkeypatch):
    """A ``ps`` on ``PATH`` that answers by its locale, under a day-before-month ``LANG``."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    ps = bin_dir / "ps"
    ps.write_text(_LOCALE_PS)
    ps.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    monkeypatch.setenv("LANG", "en_NZ.UTF-8")
    monkeypatch.delenv("LC_ALL", raising=False)
    monkeypatch.delenv("LC_TIME", raising=False)


@pytest.mark.usefixtures("day_first_locale")
def test_the_live_start_is_read_in_the_records_form_whatever_the_locale():
    """The live start reads month first, as Claude Code records ``procStart``.

    Read day first, it never equals the record, and every launch falls to the shared hint.
    """
    assert s.process_start_utc(PID) == "Mon Oct 5 10:12:49 2026"


@pytest.mark.usefixtures("day_first_locale")
def test_a_day_first_locale_still_joins_the_record(config_dir, monkeypatch):
    _record(config_dir)
    _hint(monkeypatch, "peer-session")
    assert s.resolve_session_id_with_source(None, claude_pid=PID) == (SID, s.CLAUDE_SESSION_RECORD)


# --- its place in the order ---


def _hint(monkeypatch, value: str | None) -> None:
    monkeypatch.setattr(s, "launcher_workspace_root", lambda environ=None: Path("/ws"))
    monkeypatch.setattr(s, "read_workspace_session_file", lambda root, session_dir="/tmp": value)


def test_the_record_outranks_the_shared_hint(config_dir, started, monkeypatch):
    _record(config_dir)
    _hint(monkeypatch, "peer-session")
    assert s.resolve_session_id_with_source(None, claude_pid=PID) == (SID, s.CLAUDE_SESSION_RECORD)


def test_the_environment_outranks_the_record(config_dir, started, monkeypatch):
    _record(config_dir)
    _hint(monkeypatch, "peer-session")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "from-env")
    assert s.resolve_session_id_with_source(None, claude_pid=PID) == (
        "from-env",
        "CLAUDE_CODE_SESSION_ID",
    )


def test_no_record_falls_through_to_the_hint(config_dir, started, monkeypatch):
    _hint(monkeypatch, "peer-session")
    assert s.resolve_session_id_with_source(None, claude_pid=PID) == ("peer-session", "session file")


def test_the_record_consulted_by_default_is_the_parent_processs(config_dir, started, monkeypatch):
    """A hook or a server is a direct child of its Claude Code process (measured, 61 Q1/Q2)."""
    monkeypatch.setattr(s.os, "getppid", lambda: PID)
    _record(config_dir)
    _hint(monkeypatch, None)
    assert s.resolve_session_id_with_source(None) == (SID, s.CLAUDE_SESSION_RECORD)


def test_the_source_is_not_one_server_evidence_refuses():
    """The join must not read as borrowed: only the shared hint's source is."""
    assert f"(source: {s.CLAUDE_SESSION_RECORD})" != "(source: session file)"


# --- the launch start (Statusline Repair 48, plan-time ruling P3) ---
#
# A ``--resume`` keeps the session id, so the previous launch's LSP log is this session's by name.
# A log born before this Claude Code process started is that launch's; the start is the
# ``procStart`` of the hook's parent's record. The record's ``sessionId`` is a consistency check,
# not the lookup: nothing measured shows a resumed process's record carries the resumed id.

#: ``STARTED`` as epoch seconds, ``procStart`` being UTC (measured on 2.1.289, 61).
STARTED_EPOCH = float(calendar.timegm((2026, 10, 5, 10, 12, 49, 0, 0, 0)))


def test_the_launch_start_is_the_records_procstart_in_utc(config_dir):
    _record(config_dir)
    assert s.claude_launch_start(SID, claude_pid=PID) == STARTED_EPOCH


def test_the_launch_start_spends_no_ps(config_dir, monkeypatch):
    """The parent is alive by construction, so its record is its own: no ``procStart`` check."""

    def _no_ps(pid):
        raise AssertionError("ps consulted")

    monkeypatch.setattr(s, "process_start_utc", _no_ps)
    _record(config_dir)
    assert s.claude_launch_start(SID, claude_pid=PID) == STARTED_EPOCH


def test_the_launch_record_read_by_default_is_the_parent_processs(config_dir, monkeypatch):
    monkeypatch.setattr(s.os, "getppid", lambda: PID)
    _record(config_dir)
    assert s.claude_launch_start(SID) == STARTED_EPOCH


@pytest.mark.parametrize(
    "fields",
    [
        {"sessionId": "another-session"},
        {"procStart": ""},
        {"procStart": "yesterday"},
        {"procStart": "Mon Foo  5 10:12:49 2026"},
        {"procStart": "Mon Oct  5 25:12:49 2026"},
        {"procStart": "Mon Oct 32 10:12:49 2026"},
    ],
    ids=["other-session", "no-start", "prose", "month", "hour", "day"],
)
def test_a_record_that_gives_this_launch_no_start_gives_none(config_dir, fields):
    _record(config_dir, **fields)
    assert s.claude_launch_start(SID, claude_pid=PID) is None


def test_a_record_naming_another_pid_gives_none(config_dir):
    """The file is the parent's, but the record inside names another process: no start.

    Written by hand because ``_record``'s ``pid`` names the file too; passing it as a field moved
    the file, so a first version of this case found no record at all and passed vacuously (its
    mutant, the ``pid`` check deleted, survived).
    """
    path = _record(config_dir)
    path.write_text(json.dumps({**json.loads(path.read_text()), "pid": PID + 1}))
    assert s.claude_launch_start(SID, claude_pid=PID) is None


def test_no_record_or_an_unreadable_one_gives_no_launch_start(config_dir):
    assert s.claude_launch_start(SID, claude_pid=PID) is None
    (config_dir / "sessions" / f"{PID}.json").write_text("{not json")
    assert s.claude_launch_start(SID, claude_pid=PID) is None


@pytest.mark.parametrize("sid", [None, "", "unknown"])
def test_no_session_gives_no_launch_start(config_dir, sid):
    _record(config_dir, sessionId=sid or "")
    assert s.claude_launch_start(sid, claude_pid=PID) is None


def test_the_start_is_parsed_whatever_the_locale(config_dir, monkeypatch):
    """``time.strptime``'s ``%a`` / ``%b`` follow ``LC_TIME``; a French locale must not read every
    record as no start. The month table is the parser's own, so a ``strptime`` that refuses every
    English name changes nothing.
    """
    import time

    def _localised(*args, **kwargs):
        raise ValueError("unconverted data: a locale without English month names")

    monkeypatch.setattr(time, "strptime", _localised)
    _record(config_dir)
    assert s.claude_launch_start(SID, claude_pid=PID) == STARTED_EPOCH
