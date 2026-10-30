"""Tests for ``run_hook_main`` — the crash guard, the emit latch, the outcome record.

Before 2026-09-09 an uncaught exception in a hook produced a traceback and a
non-zero exit, and the runtime discards a hook's output on a non-zero exit. A
hook that died was therefore indistinguishable from one that never ran. Exactly
one script guarded against it (``workspace/change-notify.py``).

There is still deliberately **no timeout guard**, and that is a measured
decision rather than an omission: a hook registered at ``"timeout": 1`` that
slept 3s was sent SIGTERM at ~0.92s and its handler did run, but neither the
stdout nor the stderr it wrote reached the user. Nothing *inside* a hook can
report its own timeout.

What changed (hook-review ticket 37) is that the hook no longer has to. Every
run writes a start row and an end row to the ``HOOK_OUTCOMES`` slot, so a
start row with no end row past the registration's timeout **is** a timeout's
evidence — the record is the witness, not the hook. ``TestSigterm`` below
asserts exactly that, which is why this docstring no longer says "no test here
asserts one".

These drive the helper in a subprocess so exit codes are real.
"""

from __future__ import annotations

import json
import os
import pathlib
import signal
import subprocess
import sys
import textwrap
import time

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"

if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from lib.hook_utils.io import _crash_notice  # noqa: E402

SESSION_ID = "11111111-1111-4111-8111-111111111111"
DEFAULT_PAYLOAD = {"session_id": SESSION_ID}


def _script(
    body: str,
    tmp_path: pathlib.Path,
    argv_name: str = "probe-hook.py",
    event: str = "PostToolUse",
    event_expr: str | None = None,
) -> pathlib.Path:
    """Write a throwaway hook that hands ``main`` to ``run_hook_main``."""
    script = tmp_path / argv_name
    # Assembled line by line, not via textwrap.dedent: `body` is multi-line and
    # its own lines carry no template indentation, which defeats dedent's
    # common-prefix calculation and yields an IndentationError.
    script.write_text("\n".join([
        "import sys",
        f"sys.path.insert(0, {str(SCRIPTS)!r})",
        "from lib.hook_utils import (",
        "    emit_hook_output,",
        "    emit_noop,",
        "    has_emitted,",
        "    push_warning,",
        "    read_stdin,",
        "    run_hook_main,",
        "    set_outcome_detail,",
        ")",
        "",
        body,
        "",
        'if __name__ == "__main__":',
        f"    run_hook_main({event_expr or repr(event)}, main)",
        "",
    ]))
    return script


# An empty payload is NOT an unknown session on its own: `resolve_session_id`
# falls through to IVY_SESSION_ID / CLAUDE_SESSION_ID / CLAUDE_CODE_SESSION_ID
# and then to the workspace session file, and a suite run from inside a live
# Claude Code session inherits the third of those. A test that wants the
# "nobody can attribute this run" branch has to close the whole chain: blank
# the three variables AND start the hook somewhere no workspace marker and no
# `/tmp/ivy-session-<hash>.id` can be found, which is what `cwd=tmp_path` is
# for below.
_ANONYMOUS_ENV = {
    "IVY_SESSION_ID": "",
    "CLAUDE_SESSION_ID": "",
    "CLAUDE_CODE_SESSION_ID": "",
}


def _run(
    body: str,
    tmp_path: pathlib.Path,
    argv_name: str = "probe-hook.py",
    payload: dict | None = None,
    env_extra: dict | None = None,
    event: str = "PostToolUse",
    event_expr: str | None = None,
    cwd: pathlib.Path | None = None,
):
    """Write the throwaway hook, run it, return the completed process."""
    script = _script(body, tmp_path, argv_name, event, event_expr)
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, str(script)],
        input=json.dumps(DEFAULT_PAYLOAD if payload is None else payload),
        capture_output=True, text=True, timeout=30,
        env=env, cwd=None if cwd is None else str(cwd),
    )


def _outcomes_path(tmp_path: pathlib.Path, session_id: str = SESSION_ID) -> pathlib.Path:
    """Where the record lands, asserted from the env the conftest fixture set."""
    root = os.environ["IVY_OBSERVABILITY_DIR"]
    assert root == str(tmp_path / "observability"), root
    return pathlib.Path(root) / "sessions" / session_id / "hook-outcomes.jsonl"


def _rows(tmp_path: pathlib.Path, session_id: str = SESSION_ID) -> list[dict]:
    """Every outcome row this session wrote, oldest first."""
    path = _outcomes_path(tmp_path, session_id)
    if not path.exists():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _pair(rows: list[dict]) -> tuple[dict, dict]:
    """Assert exactly one start and one end sharing an invocation id."""
    assert [r["phase"] for r in rows] == ["start", "end"], rows
    start, end = rows
    assert start["inv"] == end["inv"], rows
    return start, end


class TestExitCodePropagation:
    def test_none_becomes_zero(self, tmp_path):
        proc = _run("def main():\n    return None", tmp_path)
        assert proc.returncode == 0

    def test_int_is_propagated(self, tmp_path):
        """contract-check.py returns 2 to block plugin load; that must survive."""
        proc = _run("def main():\n    return 2", tmp_path)
        assert proc.returncode == 2, proc.stderr

    def test_systemexit_passes_through(self, tmp_path):
        """Argparse exits 2 on a bad --id/--event; the guard must not swallow it."""
        proc = _run("def main():\n    raise SystemExit(2)", tmp_path)
        assert proc.returncode == 2, proc.stderr


class TestCrashIsVisible:
    def test_crash_emits_an_ivy_hook_error_envelope(self, tmp_path):
        proc = _run("def main():\n    raise ValueError('boom')", tmp_path)
        assert proc.returncode == 0, "guard exits 0 so the JSON is not discarded"
        payload = json.loads(proc.stdout)
        msg = payload["systemMessage"]
        assert msg.startswith("[ivy-hook] ERROR ")
        assert "ValueError: boom" in msg

    def test_crash_names_the_script(self, tmp_path):
        """The guard is shared, so the line must say which hook died."""
        proc = _run("def main():\n    raise RuntimeError('x')", tmp_path,
                    argv_name="which-one-died.py")
        assert "which-one-died" in json.loads(proc.stdout)["systemMessage"]

    def test_crash_is_mirrored_to_stderr(self, tmp_path):
        """Stderr is the channel that survives a non-zero exit elsewhere."""
        proc = _run("def main():\n    raise KeyError('k')", tmp_path)
        assert "[ivy-hook] ERROR" in proc.stderr

    def test_marker_is_not_ivy_noop(self, tmp_path):
        """A crash must not be filterable: users filter [ivy-noop] away."""
        proc = _run("def main():\n    raise ValueError('boom')", tmp_path)
        assert "[ivy-noop]" not in proc.stdout


class TestLatch:
    def test_no_second_envelope_when_main_already_emitted(self, tmp_path):
        """Two envelopes on one stdout stream confuse the runtime parser."""
        proc = _run(
            "def main():\n"
            "    emit_hook_output('PostToolUse', system_message='[ivy-x] did work')\n"
            "    raise ValueError('after emitting')",
            tmp_path,
        )
        lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
        assert len(lines) == 1, f"expected exactly one envelope, got {lines}"
        assert "[ivy-x] did work" in lines[0]
        # The crash is still reported, on the channel that has room for it.
        assert "[ivy-hook] ERROR" in proc.stderr

    def test_has_emitted_tracks_emit_hook_output(self, tmp_path):
        proc = _run(
            "def main():\n"
            "    before = has_emitted()\n"
            "    emit_hook_output('PostToolUse', system_message='[ivy-x] hi')\n"
            "    sys.stderr.write(f'before={before} after={has_emitted()}\\n')\n"
            "    return 0",
            tmp_path,
        )
        assert "before=False after=True" in proc.stderr


class TestGuardCannotItselfCrash:
    def test_bad_event_name_still_reports_on_stderr(self, tmp_path):
        """emit_hook_output raises on an invalid event name by design.

        A guard that crashes while reporting a crash is worse than none, so the
        emit is wrapped and stderr still carries the message.
        """
        script = tmp_path / "bad-event.py"
        script.write_text(textwrap.dedent(f"""
            import sys
            sys.path.insert(0, {str(SCRIPTS)!r})
            from lib.hook_utils import run_hook_main

            def main():
                raise ValueError('boom')

            if __name__ == "__main__":
                run_hook_main("NotARealEvent", main)
        """))
        proc = subprocess.run([sys.executable, str(script)], input="{}",
                              capture_output=True, text=True, timeout=20,
                              env=os.environ.copy())
        assert proc.returncode == 0
        assert "[ivy-hook] ERROR" in proc.stderr


_EMIT_CTX = (
    "def main():\n"
    "    emit_hook_output('PostToolUse', system_message='[ivy-x] ran',\n"
    "                     additional_context='for the model')\n"
    "    return 0"
)
_EMIT_MSG = (
    "def main():\n"
    "    emit_hook_output('PostToolUse', system_message='[ivy-x] ran')\n"
    "    return 0"
)
_EMIT_NOOP = "def main():\n    emit_noop('PostToolUse', 'nothing to do')\n    return 0"
_EMIT_DENY = (
    "def main():\n"
    "    emit_hook_output('PreToolUse', system_message='[ivy-x] denied',\n"
    "                     deny_reason='not allowed')\n"
    "    return 0"
)
_SILENT = "def main():\n    return None"
_ARGPARSE = textwrap.dedent(
    """
    import argparse

    def main():
        parser = argparse.ArgumentParser()
        parser.add_argument("--id", required=True)
        parser.parse_args([])
        return 0
    """
).strip()


class TestOutcomeVocabulary:
    """One start row and one end row per run, naming what the hook did."""

    @pytest.mark.parametrize(
        ("outcome", "event", "body"),
        [
            ("context", "PostToolUse", _EMIT_CTX),
            ("message", "PostToolUse", _EMIT_MSG),
            ("noop", "PostToolUse", _EMIT_NOOP),
            ("deny", "PreToolUse", _EMIT_DENY),
            ("silent", "PostToolUse", _SILENT),
        ],
    )
    def test_end_row_names_the_outcome(self, tmp_path, outcome, event, body):
        proc = _run(body, tmp_path, event=event)
        assert proc.returncode == 0, proc.stderr
        start, end = _pair(_rows(tmp_path))
        assert end["outcome"] == outcome
        assert start["event"] == event and end["event"] == event

    def test_crash_records_the_exception_and_where_it_died(self, tmp_path):
        _run("def main():\n    raise ValueError('boom')", tmp_path)
        _start, end = _pair(_rows(tmp_path))
        assert end["outcome"] == "crash"
        assert end["exc"].startswith("ValueError: boom")
        assert end["at"], "the last frame is what points at the defect"

    def test_a_non_zero_return_is_an_exit_with_its_code(self, tmp_path):
        proc = _run("def main():\n    return 2", tmp_path)
        assert proc.returncode == 2
        _start, end = _pair(_rows(tmp_path))
        assert end["outcome"] == "exit" and end["code"] == 2

    def test_an_explicit_systemexit_is_an_exit_with_its_code(self, tmp_path):
        proc = _run("def main():\n    raise SystemExit(2)", tmp_path)
        assert proc.returncode == 2
        _start, end = _pair(_rows(tmp_path))
        assert end["outcome"] == "exit" and end["code"] == 2

    def test_argparse_exit_is_recorded_once(self, tmp_path):
        """The real shape: argparse raises SystemExit(2) from inside main."""
        proc = _run(_ARGPARSE, tmp_path)
        assert proc.returncode == 2, proc.stderr
        _start, end = _pair(_rows(tmp_path))
        assert end["outcome"] == "exit" and end["code"] == 2

    def test_start_row_carries_no_verdict_and_end_row_carries_a_duration(self, tmp_path):
        _run(_SILENT, tmp_path)
        start, end = _pair(_rows(tmp_path))
        assert "outcome" not in start and "ms" not in start
        assert isinstance(end["ms"], int) and end["ms"] >= 0


class TestWarningCount:
    """The end row counts the warnings the run pushed, whether or not a line carried them.

    A line that carried a ``WARN:`` prefix and one that did not used to leave
    the same end row, so no record could say how often a hook warned. The count
    is of warnings *pushed*: an ``exit`` or ``silent`` run never drains the
    queue, and a crash row is written before the guard's own emit, so a count of
    warnings shown would be blind exactly where nobody saw them.
    """

    def test_a_noop_that_carried_a_warning_counts_it(self, tmp_path):
        body = (
            "def main():\n"
            "    push_warning('[ivy-x] something was refused')\n"
            "    emit_noop('PostToolUse', 'nothing to do')\n"
            "    return 0"
        )
        proc = _run(body, tmp_path)
        assert "WARN: [ivy-x] something was refused" in proc.stdout
        _start, end = _pair(_rows(tmp_path))
        assert end["outcome"] == "noop"
        assert end["warnings"] == 1

    def test_every_warning_on_the_line_is_counted(self, tmp_path):
        body = (
            "def main():\n"
            "    push_warning('[ivy-x] first')\n"
            "    push_warning('[ivy-x] second')\n"
            "    emit_hook_output('PostToolUse', system_message='[ivy-x] ran')\n"
            "    return 0"
        )
        _run(body, tmp_path)
        _start, end = _pair(_rows(tmp_path))
        assert end["outcome"] == "message"
        assert end["warnings"] == 2

    def test_a_clean_run_writes_no_count(self, tmp_path):
        _run(_EMIT_NOOP, tmp_path)
        _start, end = _pair(_rows(tmp_path))
        assert end["outcome"] == "noop"
        assert "warnings" not in end

    def test_the_start_row_carries_no_count(self, tmp_path):
        body = "def main():\n    push_warning('[ivy-x] early')\n    return None"
        _run(body, tmp_path)
        start, _end = _pair(_rows(tmp_path))
        assert "warnings" not in start

    @pytest.mark.parametrize(
        ("outcome", "tail"),
        [
            ("exit", "    return 1"),
            ("silent", "    return None"),
            ("crash", "    raise ValueError('boom')"),
        ],
    )
    def test_a_warning_no_line_carried_is_still_counted(self, tmp_path, outcome, tail):
        body = f"def main():\n    push_warning('[ivy-x] never shown')\n{tail}"
        _run(body, tmp_path)
        _start, end = _pair(_rows(tmp_path))
        assert end["outcome"] == outcome
        assert end["warnings"] == 1

    def test_the_count_follows_the_duration(self, tmp_path):
        """The new key never sits between ``phase`` and ``outcome``.

        A wire-probe case matches the literal ``"phase": "end", "outcome": "``
        in the record file, so the order of those two keys is part of the
        record's contract.
        """
        body = "def main():\n    push_warning('[ivy-x] w')\n    return None"
        _run(body, tmp_path)
        line = _outcomes_path(tmp_path).read_text(encoding="utf-8").splitlines()[-1]
        assert '"phase": "end", "outcome": "silent", "ms": ' in line
        keys = list(json.loads(line))
        assert keys.index("warnings") == keys.index("ms") + 1


def _live_io():
    """The ``lib.hook_utils.io`` that ``sys.modules`` holds now, as the conftest reset finds it."""
    return sys.modules["lib.hook_utils.io"]


@pytest.fixture(scope="module")
def _warning_pushed_before_the_reset():
    """Push one warning in this worker before the per-test reset runs.

    A module-scoped fixture is set up ahead of every function-scoped one,
    the conftest's autouse reset included, so what it pushes is what that reset
    has to clear.
    """
    _live_io().push_warning("[ivy-x] left by an earlier test")


@pytest.mark.usefixtures("_warning_pushed_before_the_reset")
def test_a_test_starts_with_no_pushed_warnings_counted():
    """A worker process outlives the tests it runs, so the count is reset with the queue."""
    io_mod = _live_io()
    assert io_mod.drain_warnings() == []
    assert io_mod._warnings_pushed == 0


class TestRecordScope:
    @pytest.mark.parametrize(
        ("name", "value"),
        [
            ("IVY_OBSERVABILITY_ENABLED", "0"),
            ("CLAUDE_PLUGIN_OPTION_OBSERVABILITY_ENABLED", "false"),
        ],
    )
    def test_disabled_observability_writes_no_record_at_all(self, tmp_path, name, value):
        """Either name switches it off (Statusline Repair ticket 15 site 2c)."""
        proc = _run(_EMIT_MSG, tmp_path, env_extra={name: value})
        assert proc.returncode == 0, proc.stderr
        assert "[ivy-x] ran" in json.loads(proc.stdout)["systemMessage"]
        assert not _outcomes_path(tmp_path).exists()

    def test_a_run_nobody_can_attribute_writes_no_record(self, tmp_path):
        """No payload id and no ambient fallback: a row nobody could place.

        Said, not silent (hook-review ticket 44): the hook's own line carries
        why its run has no row.
        """
        proc = _run(_EMIT_MSG, tmp_path, payload={},
                    env_extra=_ANONYMOUS_ENV, cwd=tmp_path)
        assert proc.returncode == 0, proc.stderr
        message = json.loads(proc.stdout)["systemMessage"]
        assert "[ivy-x] ran" in message
        assert "outcome record not written" in message, message
        sessions = tmp_path / "observability" / "sessions"
        found = list(sessions.rglob("hook-outcomes.jsonl")) if sessions.exists() else []
        assert found == [], found

    @pytest.mark.parametrize(
        "payload",
        [{}, {"session_id": ""}, {"session_id": "unknown"}],
        ids=["absent", "empty", "literal-unknown"],
    )
    def test_an_ambient_session_is_not_this_runs(self, tmp_path, payload):
        """Hook-review ticket 44: the row is keyed by the PAYLOAD's session.

        With no session in stdin and ``IVY_SESSION_ID`` in the environment,
        the record used to land in the environment's session -- the same
        defect ``log_event`` had (44bab8f). No row there; the line says why;
        the hook's own envelope still arrives.
        """
        proc = _run(
            _EMIT_MSG,
            tmp_path,
            payload=payload,
            env_extra={"IVY_SESSION_ID": "sess-ambient"},
        )
        assert proc.returncode == 0, proc.stderr
        message = json.loads(proc.stdout)["systemMessage"]
        assert "[ivy-x] ran" in message, message
        assert "outcome record not written" in message, message
        assert not _outcomes_path(tmp_path, "sess-ambient").exists()

    def test_a_payload_session_still_writes_its_pair_beside_an_ambient_one(
        self, tmp_path
    ):
        proc = _run(_EMIT_MSG, tmp_path, env_extra={"IVY_SESSION_ID": "sess-ambient"})
        assert proc.returncode == 0, proc.stderr
        _pair(_rows(tmp_path))
        assert not _outcomes_path(tmp_path, "sess-ambient").exists()
        assert (
            "outcome record not written" not in json.loads(proc.stdout)["systemMessage"]
        )

    def test_an_ambient_session_gets_no_injection_ledger_row(self, tmp_path):
        """The injection ledger follows the outcome record's rule (ticket 44).

        A hook that injects context with no session in stdin used to ledger
        the injection under ``IVY_SESSION_ID``'s session.
        """
        proc = _run(
            _EMIT_CTX,
            tmp_path,
            payload={},
            env_extra={"IVY_SESSION_ID": "sess-ambient"},
        )
        assert proc.returncode == 0, proc.stderr
        envelope = json.loads(proc.stdout)
        assert envelope["hookSpecificOutput"]["additionalContext"] == "for the model"
        assert "injection ledger row not written" in envelope["systemMessage"]
        ledger = _outcomes_path(tmp_path, "sess-ambient").with_name("injections.jsonl")
        assert not ledger.exists()

    def test_a_payload_session_still_ledgers_its_injection(self, tmp_path):
        proc = _run(_EMIT_CTX, tmp_path, env_extra={"IVY_SESSION_ID": "sess-ambient"})
        assert proc.returncode == 0, proc.stderr
        ledger = _outcomes_path(tmp_path).with_name("injections.jsonl")
        (row,) = [json.loads(line) for line in ledger.read_text().splitlines()]
        assert row["session_id"] == SESSION_ID
        assert not _outcomes_path(tmp_path, "sess-ambient").parent.exists()

    def test_tool_events_carry_the_tool_and_its_use_id(self, tmp_path):
        rows_payload = {
            "session_id": SESSION_ID,
            "tool_name": "mcp__x__ivy_verify",
            "tool_use_id": "toolu_01",
        }
        _run(_SILENT, tmp_path, payload=rows_payload, event="PreToolUse")
        for row in _pair(_rows(tmp_path)):
            assert row["tool"] == "mcp__x__ivy_verify"
            assert row["tool_use_id"] == "toolu_01"

    def test_non_tool_events_carry_neither(self, tmp_path):
        rows_payload = {
            "session_id": SESSION_ID,
            "tool_name": "mcp__x__ivy_verify",
            "tool_use_id": "toolu_01",
        }
        _run(_SILENT, tmp_path, payload=rows_payload, event="SessionStart")
        for row in _pair(_rows(tmp_path)):
            assert "tool" not in row and "tool_use_id" not in row


class TestEveryRowNamesItsAgent:
    """Both rows name the agent the hook's input names, as the event log does."""

    AGENT = {"agent_id": "a5f3c2e1d0b9a8c7d", "agent_type": "general-purpose"}

    def test_a_subagents_run_names_its_agent_on_both_rows(self, tmp_path):
        payload = {
            "session_id": SESSION_ID,
            "tool_name": "Bash",
            "tool_use_id": "toolu_01",
            **self.AGENT,
        }
        _run(_SILENT, tmp_path, payload=payload, event="PreToolUse")
        for row in _pair(_rows(tmp_path)):
            assert row["agent_id"] == "a5f3c2e1d0b9a8c7d"
            assert row["agent_type"] == "general-purpose"

    def test_a_run_whose_input_names_no_agent_writes_two_empty_strings(self, tmp_path):
        _run(_SILENT, tmp_path, event="UserPromptSubmit")
        for row in _pair(_rows(tmp_path)):
            assert row["agent_id"] == ""
            assert row["agent_type"] == ""

    def test_a_crash_row_names_the_agent_too(self, tmp_path):
        _run("def main():\n    raise ValueError('x')", tmp_path, payload={
            "session_id": SESSION_ID, **self.AGENT,
        })
        _start, end = _pair(_rows(tmp_path))
        assert end["outcome"] == "crash"
        assert end["agent_id"] == "a5f3c2e1d0b9a8c7d"


class TestCaps:
    def test_every_row_stays_under_1_kb(self, tmp_path):
        body = (
            "def main():\n"
            "    for _ in range(10):\n"
            "        push_warning('w' * 5000)\n"
            "    set_outcome_detail('d' * 5000)\n"
            "    raise ValueError('x' * 5000)"
        )
        _run(body, tmp_path)
        path = _outcomes_path(tmp_path)
        for line in path.read_text(encoding="utf-8").splitlines():
            assert len(line.encode("utf-8")) < 1024, len(line)
        _start, end = _pair(_rows(tmp_path))
        assert len(end["exc"].encode("utf-8")) <= 200
        assert len(end["detail"].encode("utf-8")) <= 200
        assert end["warnings"] == 10

    def test_a_subagents_crash_row_stays_under_1_kb(self, tmp_path):
        """The longest agent shapes still leave a crash row under 1 KB.

        A named agent's type is its label, up to 64 characters, and its id is
        ``a``, the label, a hyphen and 16 hex digits.
        """
        label = "l" * 64
        payload = {
            "session_id": SESSION_ID,
            "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_verify",
            "tool_use_id": "toolu_01AbCdEfGhIjKlMnOpQrStUv",
            "agent_id": f"a{label}-0123456789abcdef",
            "agent_type": label,
        }
        body = (
            "def main():\n"
            "    for _ in range(10):\n"
            "        push_warning('w' * 5000)\n"
            "    set_outcome_detail('d' * 5000)\n"
            "    raise ValueError('x' * 5000)"
        )
        _run(body, tmp_path, payload=payload, event="PreToolUse")
        for line in _outcomes_path(tmp_path).read_text(encoding="utf-8").splitlines():
            assert len(line.encode("utf-8")) < 1024, len(line.encode("utf-8"))
        _start, end = _pair(_rows(tmp_path))
        assert end["warnings"] == 10


class TestCrashNotice:
    def test_first_crash_tells_the_model_the_effect_did_not_happen(self, tmp_path):
        body = "def main():\n    raise ValueError('boom')"
        first = _run(body, tmp_path, argv_name="noticed.py")
        second = _run(body, tmp_path, argv_name="noticed.py")
        context = json.loads(first.stdout)["hookSpecificOutput"]["additionalContext"]
        assert "crashed on PostToolUse (ValueError)" in context
        assert "did not happen" in context
        repeat = json.loads(second.stdout)
        assert repeat["systemMessage"].startswith("[ivy-hook] ERROR")
        assert "additionalContext" not in repeat["hookSpecificOutput"]

    def test_a_subagents_crash_gets_no_notice(self, tmp_path):
        """An agent_id means the envelope reaches the subagent, not the model."""
        proc = _run(
            "def main():\n    raise ValueError('boom')", tmp_path,
            payload={"session_id": SESSION_ID, "agent_id": "a1"},
        )
        envelope = json.loads(proc.stdout)
        assert "additionalContext" not in envelope["hookSpecificOutput"]

    def test_subagent_start_gets_no_notice(self, tmp_path):
        proc = _run("def main():\n    raise ValueError('boom')", tmp_path,
                    event="SubagentStart")
        assert "additionalContext" not in json.loads(proc.stdout)["hookSpecificOutput"]

    def test_an_event_outside_the_allowlist_gets_no_envelope_slot(self, tmp_path):
        proc = _run("def main():\n    raise ValueError('boom')", tmp_path, event="Stop")
        envelope = json.loads(proc.stdout)
        assert "hookSpecificOutput" not in envelope
        assert envelope["systemMessage"].startswith("[ivy-hook] ERROR")

    def test_an_unknown_session_cannot_dedupe_so_it_repeats(self, tmp_path):
        """No session, no dedupe state: announce every time rather than never."""
        body = "def main():\n    raise ValueError('boom')"
        runs = [
            _run(body, tmp_path, argv_name="anon.py", payload={},
                 env_extra=_ANONYMOUS_ENV, cwd=tmp_path)
            for _ in range(2)
        ]
        for proc in runs:
            context = json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"]
            assert "crashed on PostToolUse (ValueError)" in context

    def test_an_ambient_session_is_not_used_for_the_dedupe(self, tmp_path):
        """No session in stdin, ``IVY_SESSION_ID`` in the environment (ticket 44).

        The once-per-session slot used to be written under the environment's
        session, so a sessionless crash silenced that session's own first
        notice of the same hook and exception type. It is now never written:
        the run cannot dedupe, so it announces every time, and it keeps its
        user line.
        """
        body = "def main():\n    raise ValueError('boom')"
        runs = [
            _run(
                body,
                tmp_path,
                argv_name="ambient.py",
                payload={},
                env_extra={"IVY_SESSION_ID": "sess-ambient"},
            )
            for _ in range(2)
        ]
        for proc in runs:
            assert proc.returncode == 0, proc.stderr
            envelope = json.loads(proc.stdout)
            assert (
                "[ivy-hook] ERROR ambient: ValueError: boom"
                in envelope["systemMessage"]
            )
            context = envelope["hookSpecificOutput"].get("additionalContext", "")
            assert "crashed on PostToolUse (ValueError)" in context, envelope
        ambient = (
            pathlib.Path(os.environ["IVY_OBSERVABILITY_DIR"])
            / "sessions"
            / "sess-ambient"
        )
        assert not (ambient / "crash-noticed.json").exists()

    def test_readiness_hooks_say_the_call_was_allowed(self):
        notice = _crash_notice("mcp/health.py", "PreToolUse", "KeyError")
        assert "the readiness check did not run; the call was allowed" in notice

    def test_every_other_hook_says_its_effect_did_not_happen(self):
        notice = _crash_notice("record/turn-end.py", "Stop", "KeyError")
        assert "its gate or effect did not happen" in notice


class TestStdinPreRead:
    def test_read_stdin_twice_returns_the_same_payload(self, tmp_path):
        """A second json.load would hit EOF and overwrite the stash with {}."""
        body = (
            "def main():\n"
            "    first = read_stdin()\n"
            "    second = read_stdin()\n"
            "    same = first == second and second.get('session_id') is not None\n"
            "    emit_hook_output('PostToolUse', system_message=f'[ivy-x] same={same}')\n"
            "    return 0"
        )
        proc = _run(body, tmp_path)
        assert "[ivy-x] same=True" in json.loads(proc.stdout)["systemMessage"]

    def test_a_hook_that_never_reads_stdin_still_gets_both_rows(self, tmp_path):
        """The guard pre-reads, so the record is keyed even for the 3 that do not."""
        _run(_SILENT, tmp_path)
        start, end = _pair(_rows(tmp_path))
        assert start["session_id"] == SESSION_ID == end["session_id"]

    def test_a_callable_event_that_raises_records_unknown(self, tmp_path):
        body = (
            "def resolve_event():\n"
            "    raise RuntimeError('no event on stdin')\n"
            "\n"
            "def main():\n"
            "    return 3"
        )
        proc = _run(body, tmp_path, event_expr="resolve_event")
        assert proc.returncode == 3, proc.stderr
        start, end = _pair(_rows(tmp_path))
        assert start["event"] == "unknown" and end["event"] == "unknown"
        assert end["outcome"] == "exit" and end["code"] == 3


class TestSigterm:
    def test_a_killed_hook_leaves_a_start_row_and_no_end_row(self, tmp_path):
        """The record is the witness a hook can never be for its own timeout."""
        script = _script(
            "import time\n\ndef main():\n    time.sleep(30)\n    return 0",
            tmp_path, argv_name="slow-hook.py",
        )
        proc = subprocess.Popen(
            [sys.executable, str(script)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, env=os.environ.copy(),
        )
        try:
            proc.stdin.write(json.dumps(DEFAULT_PAYLOAD))
            proc.stdin.close()
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and not _rows(tmp_path):
                time.sleep(0.05)
            assert _rows(tmp_path), "no start row within 10s"
            proc.send_signal(signal.SIGTERM)
            assert proc.wait(timeout=10) == -signal.SIGTERM
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
        rows = _rows(tmp_path)
        assert [r["phase"] for r in rows] == ["start"], rows


# The recorder imports ``side_state`` when it is built, so a hook script can
# replace it before ``run_hook_main`` runs: one that raises makes the record's
# setup fail, and a store whose start-row write raises makes ``start`` fail.
_SETUP_FAILS = (
    "import lib.side_state\n"
    "\n"
    "def refuse(payload):\n"
    "    raise RuntimeError('side-state unavailable')\n"
    "\n"
    "lib.side_state.side_state = refuse\n"
)
_START_ROW_FAILS = (
    "import lib.side_state\n"
    "\n"
    "real_side_state = lib.side_state.side_state\n"
    "\n"
    "class StartRowFails:\n"
    "    def __init__(self, store):\n"
    "        self.store = store\n"
    "\n"
    "    def __getattr__(self, name):\n"
    "        return getattr(self.store, name)\n"
    "\n"
    "    def append_record(self, slot, row):\n"
    "        if row.get('phase') == 'start':\n"
    "            raise OSError('disk full')\n"
    "        return self.store.append_record(slot, row)\n"
    "\n"
    "lib.side_state.side_state = lambda payload: StartRowFails(real_side_state(payload))\n"
)
_SETUP_WARNING = (
    "[ivy-hook] outcome record failed while being set up "
    "(RuntimeError: side-state unavailable); this run is not recorded"
)
_START_WARNING = (
    "[ivy-hook] outcome record failed at its start row "
    "(OSError: disk full); a timeout of this run would leave no trace"
)


class TestARecorderThatFails:
    """A failure of the recorder before ``main`` leaves the hook running.

    The outcome record is bookkeeping inside the crash guard, so building it or
    writing its start row must never stop the hook: the run goes on, its line is
    emitted, and the failure is noted on stderr. Both happen before ``main``,
    so the failure is also pushed as a warning, which the run's first emit
    carries on its user line.
    """

    def test_a_setup_failure_leaves_the_run_unrecorded(self, tmp_path):
        """Nothing is written for the run, and its own line still goes out."""
        proc = _run(_SETUP_FAILS + "\n" + _EMIT_MSG, tmp_path)
        assert proc.returncode == 0, proc.stderr
        assert "[ivy-x] ran" in json.loads(proc.stdout)["systemMessage"]
        assert (
            "[ivy-hook] outcome record failed: RuntimeError: side-state unavailable"
            in proc.stderr
        )
        assert _rows(tmp_path) == []

    def test_a_start_row_failure_still_writes_the_end_row(self, tmp_path):
        """The start row is lost; the end row, written later, is not."""
        proc = _run(_START_ROW_FAILS + "\n" + _EMIT_MSG, tmp_path)
        assert proc.returncode == 0, proc.stderr
        assert "[ivy-x] ran" in json.loads(proc.stdout)["systemMessage"]
        assert "[ivy-hook] outcome record failed: OSError: disk full" in proc.stderr
        rows = _rows(tmp_path)
        assert [r["phase"] for r in rows] == ["end"], rows
        assert rows[0]["outcome"] == "message"

    def test_a_setup_failure_is_said_on_the_runs_line(self, tmp_path):
        """The warning names the step and the exception, ahead of main's line."""
        proc = _run(_SETUP_FAILS + "\n" + _EMIT_MSG, tmp_path)
        assert proc.returncode == 0, proc.stderr
        message = json.loads(proc.stdout)["systemMessage"]
        assert message == f"WARN: {_SETUP_WARNING} | [ivy-x] ran"

    def test_a_start_row_failure_is_said_on_the_runs_line(self, tmp_path):
        """A lost start row is the trace a timeout would have left, so it is said."""
        proc = _run(_START_ROW_FAILS + "\n" + _EMIT_MSG, tmp_path)
        assert proc.returncode == 0, proc.stderr
        message = json.loads(proc.stdout)["systemMessage"]
        assert message == f"WARN: {_START_WARNING} | [ivy-x] ran"

    def test_a_start_row_failure_is_counted_on_the_end_row(self, tmp_path):
        """The end row counts the pushed warning like any other."""
        _run(_START_ROW_FAILS + "\n" + _EMIT_MSG, tmp_path)
        rows = _rows(tmp_path)
        assert [r["phase"] for r in rows] == ["end"], rows
        assert rows[0]["warnings"] == 1

    def test_the_warning_reaches_the_user_and_not_the_model(self, tmp_path):
        """The warning rides systemMessage; additionalContext stays the hook's own."""
        proc = _run(_START_ROW_FAILS + "\n" + _EMIT_CTX, tmp_path)
        assert proc.returncode == 0, proc.stderr
        out = json.loads(proc.stdout)
        assert out["systemMessage"].startswith(f"WARN: {_START_WARNING} | [ivy-x] ran")
        assert out["hookSpecificOutput"]["additionalContext"] == "for the model"

    def test_a_noop_line_carries_the_warning_too(self, tmp_path):
        """An emit_noop is an emit: the warning rides it."""
        proc = _run(_SETUP_FAILS + "\n" + _EMIT_NOOP, tmp_path)
        assert proc.returncode == 0, proc.stderr
        message = json.loads(proc.stdout)["systemMessage"]
        assert message.startswith(f"WARN: {_SETUP_WARNING} | [ivy-noop]")

    def test_a_crash_line_carries_the_warning(self, tmp_path):
        """The crash guard's line is the run's emit, so the warning rides it."""
        body = _START_ROW_FAILS + "\ndef main():\n    raise ValueError('boom')"
        proc = _run(body, tmp_path)
        assert proc.returncode == 0, proc.stderr
        message = json.loads(proc.stdout)["systemMessage"]
        assert message.startswith(f"WARN: {_START_WARNING}")
        assert "[ivy-hook] ERROR probe-hook: ValueError: boom" in message

    def test_a_run_that_emits_nothing_still_exits_zero(self, tmp_path):
        """With no line to carry it, the stderr note and the count remain."""
        proc = _run(_START_ROW_FAILS + "\n" + _SILENT, tmp_path)
        assert proc.returncode == 0, proc.stderr
        assert proc.stdout.strip() == ""
        assert "[ivy-hook] outcome record failed: OSError: disk full" in proc.stderr
        rows = _rows(tmp_path)
        assert [r["phase"] for r in rows] == ["end"], rows
        assert rows[0]["outcome"] == "silent" and rows[0]["warnings"] == 1
