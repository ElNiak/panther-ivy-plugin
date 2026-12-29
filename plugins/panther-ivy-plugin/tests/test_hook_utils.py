"""Tests for shared hook utilities."""

import importlib
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import pytest

from tests._module_table import drop_modules
from tests._statusline_files import session_file

pytestmark = pytest.mark.unit

_HOOK_SCRIPTS_DIR = str(Path(__file__).resolve().parent.parent / "hooks" / "scripts")

# Minimal hook stdin payload used across the dedup tests. The session_id
# value is arbitrary — the dedup cache file path is keyed off it, so as
# long as every dedup test reuses the same value, repeated calls within
# one test see the same cache.
_DEDUP_HOOK_INPUT = {"session_id": "test-sid"}


@pytest.fixture(autouse=True)
def _patch_sys_path():
    """Temporarily add hooks/scripts/ to sys.path for imports."""
    sys.path.insert(0, _HOOK_SCRIPTS_DIR)
    # The whole library goes and comes back. Dropped alone, `lib.hook_utils` would come back as a
    # second copy, and a module loaded before would push its warnings into the first one.
    loaded = drop_modules("lib")
    yield
    sys.path.remove(_HOOK_SCRIPTS_DIR)
    drop_modules("lib")
    sys.modules.update(loaded)


def _import_hook_utils():
    if "lib.hook_utils" in sys.modules:
        return importlib.reload(sys.modules["lib.hook_utils"])
    return importlib.import_module("lib.hook_utils")


def _import_hook_utils_session():
    _import_hook_utils()
    return importlib.import_module("lib.hook_utils.session")


class TestResolveSessionId:
    def test_env_var_priority(self, monkeypatch):
        session_mod = _import_hook_utils_session()
        monkeypatch.setenv("IVY_SESSION_ID", "from-ivy")
        monkeypatch.setenv("CLAUDE_SESSION_ID", "from-claude")
        assert session_mod.resolve_session_id() == "from-ivy"

    def test_fallback_to_unknown(self, monkeypatch):
        session_mod = _import_hook_utils_session()
        monkeypatch.delenv("IVY_SESSION_ID", raising=False)
        monkeypatch.delenv("CLAUDE_SESSION_ID", raising=False)
        monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
        result = session_mod.resolve_session_id()
        assert isinstance(result, str)
        assert len(result) > 0


class TestEmitHookOutput:
    def test_emit_additional_context(self, capsys):
        mod = _import_hook_utils()
        mod.emit_hook_output(
            "PreToolUse",
            system_message="",
            additional_context="test message",
        )
        output = json.loads(capsys.readouterr().out)
        assert output["hookSpecificOutput"]["additionalContext"] == "test message"

    def test_emit_deny(self, capsys):
        mod = _import_hook_utils()
        mod.emit_hook_output(
            "PreToolUse",
            system_message="",
            deny_reason="blocked",
        )
        output = json.loads(capsys.readouterr().out)
        assert output["hookSpecificOutput"]["permissionDecision"] == "deny"

    def test_a_warning_pushed_by_the_ledger_write_rides_the_line(
        self, tmp_path, monkeypatch, capsys
    ):
        """The ledger writes BEFORE the drain (hook-review ticket 28, site 4).

        ``_write_ledger_row`` delegates to ``side_state.append_record``, which
        reports a refused write through ``push_warning``. With the drain
        running first, that warning was pushed into a buffer nothing would
        read again and died at process exit -- so a ledger that silently
        stopped recording looked exactly like one with nothing to record.

        The failure is provoked by pointing the record root at a regular
        file, which makes the row's ``mkdir`` raise. The session is the
        stashed payload's, as ``read_stdin`` leaves it in a real hook: an
        ambient id gets no row at all (hook-review ticket 44), so it would
        never reach the write this case provokes.
        """
        mod = _import_hook_utils()
        blocker = tmp_path / "observability-is-a-file"
        blocker.write_text("")
        monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(blocker))
        monkeypatch.setenv("IVY_OBSERVABILITY_ENABLED", "1")
        io_mod = importlib.import_module("lib.hook_utils.io")
        monkeypatch.setattr(
            io_mod,
            "_last_stdin",
            {"session_id": "11111111-1111-4111-8111-111111111111"},
        )

        mod.emit_hook_output(
            "PreToolUse",
            system_message="[ivy-test] ledgered",
            additional_context="some context for the model",
        )

        message = json.loads(capsys.readouterr().out)["systemMessage"]
        assert message.startswith("WARN: "), message
        assert "[ivy-side-state]" in message, message
        assert "[ivy-test] ledgered" in message, message


class TestValidEventNamesCoversCurrentRuntime:
    """VALID_EVENT_NAMES predates a dozen current Claude Code hook events
    (PostCompact, TaskCreated, WorktreeCreate, ...). Registering any of
    them raised ``ValueError`` before the hook could emit anything -- this
    pins the current, widened list.
    """

    _NEWLY_ADDED = (
        "PostCompact",
        "PermissionDenied",
        "StopFailure",
        "Setup",
        "UserPromptExpansion",
        "PostToolBatch",
        "TaskCreated",
        "TaskCompleted",
        "TeammateIdle",
        "InstructionsLoaded",
        "ConfigChange",
        "CwdChanged",
        "DirectoryAdded",
        "FileChanged",
        "WorktreeCreate",
        "WorktreeRemove",
        "PreModelSwitch",
        "PostModelSwitch",
        "MessageDisplay",
        "Elicitation",
        "ElicitationResult",
    )

    def test_newly_added_events_are_accepted(self, capsys):
        mod = _import_hook_utils()
        for event_name in self._NEWLY_ADDED:
            mod.emit_hook_output(event_name, system_message="")
            capsys.readouterr()  # drain; failure would have raised, not printed

    def test_pre_existing_events_still_accepted(self, capsys):
        mod = _import_hook_utils()
        for event_name in (
            "PreToolUse", "PostToolUse", "PostToolUseFailure",
            "UserPromptSubmit", "SessionStart", "SessionEnd", "Stop",
            "SubagentStart", "SubagentStop", "Notification", "PreCompact",
            "PermissionRequest",
        ):
            mod.emit_hook_output(event_name, system_message="")
            capsys.readouterr()

    def test_unknown_event_still_rejected(self):
        mod = _import_hook_utils()
        with pytest.raises(ValueError):
            mod.emit_hook_output("TotallyBogusEvent", system_message="")


class TestEmitDedup:
    """Regression tests for the per-session deduplicating hook emitter
    added 2026-05-02 to fix the [ivy-ready] / [ivy-health] chatter
    (Issue C of the hook fix pass).
    """

    def _make_dedup_env(self, tmp_path, monkeypatch):
        # The autouse `IVY_OBSERVABILITY_DIR` fixture isolates the HOOK_DEDUP
        # slot; only the session env vars need clearing so
        # `_DEDUP_HOOK_INPUT`'s id wins.
        monkeypatch.delenv("IVY_SESSION_ID", raising=False)
        monkeypatch.delenv("CLAUDE_SESSION_ID", raising=False)
        monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
        mod = _import_hook_utils()
        # A real hook's `run_hook_main` stashes the payload before `main`, and
        # the injection ledger keys on that stash, never on an ambient id
        # (hook-review ticket 44). `emit_dedup` threads `hook_input` to its own
        # slot only, so the stash is what a context-carrying case needs.
        io_mod = importlib.import_module("lib.hook_utils.io")
        monkeypatch.setattr(io_mod, "_last_stdin", _DEDUP_HOOK_INPUT)
        return mod

    def test_first_emit_fires_then_repeated_suppressed(
        self, capsys, tmp_path, monkeypatch
    ):
        mod = self._make_dedup_env(tmp_path, monkeypatch)
        hi = _DEDUP_HOOK_INPUT
        mod.emit_dedup(
            "PreToolUse", "ivy-ready",
            system_message="[ivy-ready] indexed", hook_input=hi,
        )
        first = json.loads(capsys.readouterr().out)
        assert first["systemMessage"] == "[ivy-ready] indexed"

        mod.emit_dedup(
            "PreToolUse", "ivy-ready",
            system_message="[ivy-ready] indexed", hook_input=hi,
        )
        second = json.loads(capsys.readouterr().out)
        # Pin the dedup_key suffix so silently dropping the parenthesized
        # key from the noop message would fail this test.
        assert "[ivy-noop] deduplicated (ivy-ready)" in second["systemMessage"]

    def test_changed_message_re_fires(self, capsys, tmp_path, monkeypatch):
        mod = self._make_dedup_env(tmp_path, monkeypatch)
        hi = _DEDUP_HOOK_INPUT
        mod.emit_dedup(
            "PreToolUse", "ivy-health",
            system_message="[ivy-health] OK", hook_input=hi,
        )
        capsys.readouterr()
        mod.emit_dedup(
            "PreToolUse", "ivy-health",
            system_message="[ivy-health] 2 timeouts", hook_input=hi,
        )
        out = json.loads(capsys.readouterr().out)
        assert out["systemMessage"] == "[ivy-health] 2 timeouts"

    @pytest.mark.parametrize(
        "system_message, kwarg_name, kwarg_value, expected_hook_fields",
        [
            (
                "[ivy-health] OK",
                "additional_context",
                "hint for the model",
                {"additionalContext": "hint for the model"},
            ),
            (
                "[ivy-health] crashed",
                "deny_reason",
                "server crashed; run /mcp",
                {
                    "permissionDecision": "deny",
                    "permissionDecisionReason": "server crashed; run /mcp",
                },
            ),
        ],
        ids=["additional_context", "deny_reason"],
    )
    def test_kwarg_bypasses_dedup(
        self, capsys, tmp_path, monkeypatch,
        system_message, kwarg_name, kwarg_value, expected_hook_fields,
    ):
        # Both ``additional_context`` (model context) and ``deny_reason``
        # (blocking decision) must reach the runtime every call, never
        # replaced by ``[ivy-noop]``. Two invocations should produce two
        # full payloads.
        mod = self._make_dedup_env(tmp_path, monkeypatch)
        for _ in range(2):
            mod.emit_dedup(
                "PreToolUse", "ivy-health",
                system_message=system_message,
                hook_input=_DEDUP_HOOK_INPUT,
                **{kwarg_name: kwarg_value},
            )
        outputs = capsys.readouterr().out.strip().splitlines()
        assert len(outputs) == 2
        for line in outputs:
            payload = json.loads(line)
            # ``startswith``, not equality: since hook-to-tool-contract ticket
            # 08 a line carrying ``additional_context`` also gets the size
            # suffix (``-> model 18 B``). What this case is about is that the
            # line is not replaced by ``[ivy-noop]`` on the second call, which
            # a prefix match still pins.
            assert payload["systemMessage"].startswith(system_message)
            hook_out = payload["hookSpecificOutput"]
            for field, expected in expected_hook_fields.items():
                assert hook_out[field] == expected

    def test_corrupt_cache_treated_as_empty(
        self, capsys, tmp_path, monkeypatch
    ):
        # A malformed slot file must not block emission. The swallow now
        # lives in side_state's `_load`, which reads a corrupt DOCUMENT as
        # absent, so `decide` sees an empty cache, the emit fires
        # unconditionally, and the atomic write leaves valid JSON behind.
        # Unlike the old in-emit_dedup swallow, the store also *says* so:
        # its warning is drained into the systemMessage, which is why the
        # assertion below is `endswith` plus a check for the report.
        mod = self._make_dedup_env(tmp_path, monkeypatch)
        hi = _DEDUP_HOOK_INPUT
        # Layout owned by lib/side_state (Session folder / slot name), the
        # same way tests/test_side_state.py::_root spells it.
        cache_path = (
            tmp_path / "observability" / "sessions" / "test-sid" / "hook-dedup.json"
        )
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text("{not valid json")

        mod.emit_dedup(
            "PreToolUse", "ivy-ready",
            system_message="[ivy-ready] indexed", hook_input=hi,
        )
        out = json.loads(capsys.readouterr().out)
        assert out["systemMessage"].endswith("[ivy-ready] indexed")
        assert "corrupt" in out["systemMessage"]
        rewritten = json.loads(cache_path.read_text())
        assert rewritten == {"ivy-ready": "[ivy-ready] indexed"}

    @pytest.mark.parametrize(
        "hook_input",
        [{}, {"session_id": "unknown"}, None],
        ids=["absent", "literal-unknown", "no-payload"],
    )
    def test_an_ambient_session_gets_no_dedupe_state(
        self, capsys, tmp_path, monkeypatch, hook_input
    ):
        """Hook-review ticket 46, item 1: ``HOOK_DEDUP`` is the payload's session's.

        With no session in the input and ``IVY_SESSION_ID`` naming one, the
        cache was read and written under THAT session: a sessionless run filed
        its line in a peer's slot and then swallowed its own repeat as that
        peer's. It now takes the path an unknown session always took -- no
        slot, and the line every time.
        """
        mod = self._make_dedup_env(tmp_path, monkeypatch)
        monkeypatch.setenv("IVY_SESSION_ID", "peer")
        io_mod = importlib.import_module("lib.hook_utils.io")
        monkeypatch.setattr(io_mod, "_last_stdin", hook_input)

        for _ in range(2):
            mod.emit_dedup(
                "PreToolUse",
                "ivy-ready",
                system_message="[ivy-ready] indexed",
                hook_input=hook_input,
            )

        assert not (
            tmp_path / "observability" / "sessions" / "peer" / "hook-dedup.json"
        ).exists()
        outputs = capsys.readouterr().out.strip().splitlines()
        assert [json.loads(line)["systemMessage"] for line in outputs] == [
            "[ivy-ready] indexed",
            "[ivy-ready] indexed",
        ]


#: The session every in-process health-hook call below is. Since Statusline Repair ticket 20 the
#: hook reads only this session's PID files and log (``conftest.py``'s ``server_evidence_seeds``).
_HEALTH_SID = "health-hook-test"


class TestCheckMcpHealthFiltering:
    """Regression test for the PID-start-time filter on error
    categorisation in mcp/health.py, added 2026-05-02 to fix
    Issue B (old log lines reported as 'recent' indefinitely).
    Read through the hook, on its own line.
    """

    def test_filter_drops_pre_floor_lines_keeps_post_floor(
        self, monkeypatch, hook_scripts_dir, server_evidence_seeds, capsys
    ):
        # This session's PID file: since Statusline Repair ticket 20 the floor is
        # the payload session's newest, resolved at call time by
        # lib/server_evidence.py in the session's own Session folder.
        pid_file = server_evidence_seeds.pid(_HEALTH_SID, 12345)
        peer = server_evidence_seeds.pid("a-peer-session", 12346)
        os.utime(peer, (1, 1))
        floor_ts = pid_file.stat().st_mtime

        pre = (
            datetime.fromtimestamp(floor_ts - 600).strftime("%Y-%m-%d %H:%M:%S,000")
            + " ivy_lsp.mcp.tools ERROR: pre-floor TimeoutError"
        )
        post = (
            datetime.fromtimestamp(floor_ts + 60).strftime("%Y-%m-%d %H:%M:%S,000")
            + " ivy_lsp.mcp.tools ERROR: post-floor TimeoutError"
        )
        no_ts = "    File 'x.py' line 5  ERROR continuation"
        server_evidence_seeds.log(_HEALTH_SID, 12345, "\n".join([pre, post, no_ts]) + "\n")

        # Load check-mcp-health fresh.
        # Drop any prior cmh module so test isolation does not depend on
        # this being the only cmh test in the file (the autouse fixture
        # only cleans hook_utils).
        monkeypatch.delitem(sys.modules, "cmh", raising=False)
        spec = importlib.util.spec_from_file_location(
            "cmh", str(hook_scripts_dir / "mcp/health.py")
        )
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        monkeypatch.setattr(
            importlib.import_module("lib.hook_utils.session"), "pid_state", lambda pid: "alive"
        )
        payload = {"session_id": _HEALTH_SID, "hook_event_name": "PreToolUse"}
        monkeypatch.setattr(mod, "read_stdin", lambda: payload)

        mod.main()

        out = json.loads([ln for ln in capsys.readouterr().out.splitlines() if ln.strip()][-1])
        # Pre-floor record dropped; post-floor record kept, and counted once as
        # a timeout by its header's words. The untimestamped line is part of the
        # post-floor record, so it adds nothing of its own. The peer's older PID
        # file does not lower the floor.
        assert (
            "[ivy-health] 1 recent errors (0 crashes / 1 timeouts / 0 connection / 0 other)"
            in out["systemMessage"]
        )


class TestPidState:
    """``pid_state`` is tri-state (hook-tool-contract ticket 20, from ticket 15's ruling 3): *dead*
    and *cannot determine* are different answers, and ``health.py`` unlinks on the first only. Its
    bool sibling ``is_pid_alive``, which collapsed the two, is gone since ticket 24.
    """

    def _session(self):
        _import_hook_utils()
        from lib.hook_utils import session as session_mod

        return session_mod

    def test_alive_when_ps_finds_the_process(self, monkeypatch):
        s = self._session()
        monkeypatch.setattr(
            s.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0)
        )
        assert s.pid_state(4242) == "alive"

    def test_dead_when_ps_does_not(self, monkeypatch):
        s = self._session()
        monkeypatch.setattr(
            s.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1)
        )
        assert s.pid_state(4242) == "dead"

    def test_unknown_when_ps_hangs(self, monkeypatch):
        s = self._session()

        def _hang(*a, **k):
            raise subprocess.TimeoutExpired(cmd=a[0], timeout=k.get("timeout", 2))

        monkeypatch.setattr(s.subprocess, "run", _hang)
        assert s.pid_state(4242) == "unknown"

    def test_unknown_when_ps_is_unavailable(self, monkeypatch):
        """The sandbox refuses ``ps`` with ``PermissionError`` -- an ``OSError``. Today that is
        exactly what made ``health.py`` raise into the crash guard.
        """
        s = self._session()

        def _refused(*a, **k):
            raise PermissionError(1, "Operation not permitted", "ps")

        monkeypatch.setattr(s.subprocess, "run", _refused)
        assert s.pid_state(4242) == "unknown"

    def test_ps_is_still_timeout_guarded(self, monkeypatch):
        s = self._session()
        seen = {}

        def _capture(*a, **k):
            seen.update(k)
            return subprocess.CompletedProcess(a, 0)

        monkeypatch.setattr(s.subprocess, "run", _capture)
        s.pid_state(4242)
        assert seen.get("timeout") == 2

    def test_a_blind_ps_is_paid_for_once_per_process(self, monkeypatch):
        """Ticket 24 (user ruling): after one hung or refused ``ps`` the process answers ``unknown``
        at once. Before it, ``mcp/health.py`` paid 2 s per call under a blind ``ps`` and was killed
        at its 5 s budget (``health-liveness-unknown-20260923-133715``).
        """
        s = self._session()
        calls: list[int] = []

        def _hang(*a, **k):
            calls.append(1)
            raise subprocess.TimeoutExpired(cmd=a[0], timeout=k.get("timeout", 2))

        monkeypatch.setattr(s.subprocess, "run", _hang)
        monkeypatch.setattr(s, "_ps_blind", False)
        assert s.pid_state(4242) == "unknown"
        assert s.pid_state(4243) == "unknown"
        assert calls == [1], "the second pid_state must not spawn ps again"

    def test_a_caller_may_pass_a_shorter_guard(self, monkeypatch):
        """Hook-review ticket 44: ``cleanup/stale-pids.py`` hands a lookup what is left of its
        liveness bound, so a lookup started just before the bound cannot run 2 s past it.
        """
        s = self._session()
        seen = {}

        def _capture(*a, **k):
            seen.update(k)
            return subprocess.CompletedProcess(a, 0)

        monkeypatch.setattr(s.subprocess, "run", _capture)
        assert s.pid_state(4242, timeout=0.25) == "alive"
        assert seen.get("timeout") == 0.25

    def test_a_shortened_guard_expiring_does_not_blind_the_process(self, monkeypatch):
        """A guard the caller shortened says only that ``ps`` was slower than that bound, not that
        the process table is unreadable -- so the next full-guard lookup still runs.
        """
        s = self._session()
        calls: list[float] = []

        def _slow(*a, **k):
            calls.append(k["timeout"])
            if k["timeout"] < 1:
                raise subprocess.TimeoutExpired(cmd=a[0], timeout=k["timeout"])
            return subprocess.CompletedProcess(a, 1)

        monkeypatch.setattr(s.subprocess, "run", _slow)
        monkeypatch.setattr(s, "_ps_blind", False)
        assert s.pid_state(4242, timeout=0.25) == "unknown"
        assert s.pid_state(4243) == "dead"
        assert calls == [0.25, 2]

    def test_is_pid_alive_is_gone(self):
        """Hook-tool-contract ticket 24 removed it: its last caller, the log owner gate, must keep
        ``unknown`` apart from ``dead`` (ticket 23). No shim is left behind.
        """
        s = self._session()
        assert not hasattr(s, "is_pid_alive")


class TestPidStateWithinADeadline:
    """Several ``ps`` lookups under one deadline.

    A hook that looks up one process per PID file has a budget for the whole
    pass, not per lookup. Each lookup is handed what is left of the deadline as
    its guard, and a lookup the deadline has no time for is not made at all.
    The clock is injected, so no case waits on a real ``ps`` or a real second.
    """

    def _session(self):
        _import_hook_utils()
        from lib.hook_utils import session as session_mod

        return session_mod

    def _slow_ps(self, monkeypatch, s, cost_s: float):
        """Make every ``ps`` cost ``cost_s`` on an injected clock.

        Returns:
            ``(now, guards)``: the one-item clock and the guard each ``ps`` ran under.
        """
        now = [0.0]
        guards: list[float] = []

        def _run(*a, **k):
            guards.append(k["timeout"])
            now[0] += cost_s
            return subprocess.CompletedProcess(a, 1)

        monkeypatch.setattr(s, "_clock", lambda: now[0])
        monkeypatch.setattr(s.subprocess, "run", _run)
        return now, guards

    def test_each_lookup_is_handed_what_is_left_and_a_late_one_is_refused(
        self, monkeypatch
    ):
        s = self._session()
        _now, guards = self._slow_ps(monkeypatch, s, 0.2)
        deadline = s.PsDeadline(0.5)

        states = [s.pid_state_within(pid, deadline) for pid in (101, 102, 103, 104)]

        assert states == ["dead", "dead", "dead", None]
        assert guards == pytest.approx([0.5, 0.3, 0.1])
        assert deadline.refused == 1

    def test_a_guard_is_never_longer_than_one_lookups_own(self, monkeypatch):
        """A long deadline does not lengthen a lookup: one ``ps`` keeps its 2 s guard."""
        s = self._session()
        _now, guards = self._slow_ps(monkeypatch, s, 0.0)

        assert s.pid_state_within(101, s.PsDeadline(30.0)) == "dead"
        assert guards == [2.0]

    def test_no_deadline_looks_with_the_full_guard(self, monkeypatch):
        s = self._session()
        _now, guards = self._slow_ps(monkeypatch, s, 0.0)

        assert s.pid_state_within(101, None) == "dead"
        assert guards == [2.0]


class TestLogOwnerState:
    """The log owner gate, tri-state plus "no evidence" (hook-tool-contract ticket 23, landed by 24).

    A per-PID log's name ends in its owner's PID -- read from the file the path resolves to, so a
    session's own ``ivy-<mode>-<ts>-<pid>.log`` and a symlink onto one answer alike (Statusline
    Repair ticket 20). ``none`` is "no ownership evidence"; the other three are ``pid_state``'s, and
    ``unknown`` is NOT dead -- the change 23 ruled.
    """

    def _session(self):
        _import_hook_utils()
        from lib.hook_utils import session as session_mod

        return session_mod

    def _link(self, tmp_path, target_name: str):
        target = tmp_path / target_name
        target.write_text("[MCP-READY]\n")
        link = tmp_path / "ivy-mcp-latest.log"
        link.symlink_to(target)
        return link

    @pytest.mark.parametrize("state", ["alive", "dead", "unknown"])
    def test_a_parsed_owner_reports_pid_state(self, tmp_path, monkeypatch, state):
        s = self._session()
        seen = []
        monkeypatch.setattr(s, "pid_state", lambda pid: (seen.append(pid), state)[1])
        link = self._link(tmp_path, "ivy-mcp-2026-09-23T00-00-00-4242.log")
        assert s.log_owner_state(link) == state
        assert seen == [4242]

    @pytest.mark.parametrize("state", ["alive", "dead", "unknown"])
    def test_a_per_pid_log_file_names_its_own_owner(self, tmp_path, monkeypatch, state):
        """Ticket 20: the readers hold a session's own log, a plain file with no symlink in front
        of it. Until then only a symlink's target was parsed, so this read ``none``.
        """
        s = self._session()
        seen = []
        monkeypatch.setattr(s, "pid_state", lambda pid: (seen.append(pid), state)[1])
        log = tmp_path / "ivy-mcp-2026-09-30T174049-92163.log"
        log.write_text("[MCP-READY]\n")
        assert s.log_owner_state(log) == state
        assert seen == [92163]

    def test_a_file_whose_name_carries_no_pid_is_no_evidence(self, tmp_path):
        s = self._session()
        plain = tmp_path / "ivy-mcp-latest.log"
        plain.write_text("[MCP-READY]\n")
        assert s.log_owner_state(plain) == "none"

    def test_an_unparseable_target_is_no_evidence(self, tmp_path):
        s = self._session()
        assert s.log_owner_state(self._link(tmp_path, "ivy-mcp-no-pid.log")) == "none"

    def test_a_missing_path_is_no_evidence(self, tmp_path, monkeypatch):
        """No file, no owner to name -- and no ``ps`` spent finding that out. Carried over from
        ``test_mcp_indexing.py``'s ``TestLogOwnerDead`` when ``log_owner_dead`` went (ticket 22).
        """
        s = self._session()
        monkeypatch.setattr(s, "pid_state", lambda pid: pytest.fail("ps consulted"))
        assert s.log_owner_state(tmp_path / "nothing-here.log") == "none"


class TestHealthTierOneIsTriState:
    """``mcp/health.py``'s first tier by the table ruled in hook-tool-contract ticket 20, read
    through the hook: only a definite ``dead`` unlinks a PID file; any ``unknown`` with no ``alive``
    reaches no verdict of its own, so Tier 2 decides and the breaker is not bumped. Since Statusline
    Repair ticket 20 the PID files read are this session's alone, and Tier 2 reads this workspace's
    port (ruling P2).
    """

    _PAYLOAD = {"session_id": _HEALTH_SID, "hook_event_name": "PreToolUse"}

    def _name(self, pid: int, sid: str = "") -> str:
        return f"mcp-468dbde5ba31-{sid or _HEALTH_SID}-{pid}.pid"

    def _load(self, tmp_path, monkeypatch, hook_scripts_dir, states: dict[int, str]):
        # The Workspace root the hook's write keys on, and the session's own Session folder.
        root = tmp_path / "panther_ivy"
        (root / "protocol-testing").mkdir(parents=True)
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(root))
        pid_dir = Path(os.environ["IVY_OBSERVABILITY_DIR"]) / "sessions" / _HEALTH_SID
        pid_dir.mkdir(parents=True, exist_ok=True)
        for pid in states:
            (pid_dir / self._name(pid)).write_text(str(pid))
        monkeypatch.delitem(sys.modules, "cmh_tri", raising=False)
        spec = importlib.util.spec_from_file_location(
            "cmh_tri", str(hook_scripts_dir / "mcp/health.py")
        )
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        monkeypatch.setattr(
            importlib.import_module("lib.hook_utils.session"), "pid_state", lambda pid: states[pid]
        )
        monkeypatch.setattr(mod, "read_stdin", lambda: self._PAYLOAD)
        return mod, pid_dir, root

    @staticmethod
    def _run_in_process(mod, capsys) -> dict:
        """Run the hook once; return its envelope."""
        mod.main()
        lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
        return json.loads(lines[-1])

    @staticmethod
    def _recorded(root: Path) -> dict:
        """This session's recorded ``mcp`` section, without its time."""
        section = json.loads(session_file(root, _HEALTH_SID).read_text())["mcp"]
        section.pop("last_checked_at", None)
        return section

    @staticmethod
    def _closed_port() -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            return probe.getsockname()[1]

    def test_any_alive_is_up(self, tmp_path, monkeypatch, hook_scripts_dir, capsys):
        mod, pid_dir, root = self._load(
            tmp_path, monkeypatch, hook_scripts_dir, {1: "dead", 2: "alive"}
        )
        out = self._run_in_process(mod, capsys)
        assert self._recorded(root) == {"status": "up"}
        assert "[ivy-health] OK;" in out["systemMessage"]
        assert (pid_dir / self._name(2)).exists()

    def test_all_dead_is_down_and_unlinks(self, tmp_path, monkeypatch, hook_scripts_dir, capsys):
        mod, pid_dir, root = self._load(
            tmp_path, monkeypatch, hook_scripts_dir, {1: "dead", 2: "dead"}
        )
        out = self._run_in_process(mod, capsys)
        assert self._recorded(root) == {"status": "down", "last_error": "died"}
        assert (
            "[ivy-health] liveness check FAILED: this session's MCP server process is dead "
            "(died; strike 1 of 3)"
        ) in out["systemMessage"]
        assert not list(pid_dir.glob("mcp-*.pid"))

    def test_an_unknown_keeps_its_pid_file_and_is_inconclusive(
        self, tmp_path, monkeypatch, hook_scripts_dir, capsys
    ):
        """The defect. A hung ``ps`` used to unlink a LIVE server's PID file, report definitive
        death, bump the breaker and skip Tier 2 -- three such calls denied every ivy-tools call.
        """
        mod, pid_dir, root = self._load(tmp_path, monkeypatch, hook_scripts_dir, {1: "unknown"})
        out = self._run_in_process(mod, capsys)
        assert self._recorded(root) == {"status": "unknown"}
        assert (pid_dir / self._name(1)).exists()
        assert self._name(1) in out["hookSpecificOutput"]["additionalContext"]
        assert mod.mcp_failure_count(self._PAYLOAD) == 0

    def test_mixed_dead_and_unknown_unlinks_only_the_dead(
        self, tmp_path, monkeypatch, hook_scripts_dir, capsys
    ):
        mod, pid_dir, root = self._load(
            tmp_path, monkeypatch, hook_scripts_dir, {1: "dead", 2: "unknown"}
        )
        self._run_in_process(mod, capsys)
        assert self._recorded(root) == {"status": "unknown"}
        assert not (pid_dir / self._name(1)).exists()
        assert (pid_dir / self._name(2)).exists()

    def test_no_pid_files_is_inconclusive(self, tmp_path, monkeypatch, hook_scripts_dir, capsys):
        mod, _, root = self._load(tmp_path, monkeypatch, hook_scripts_dir, {})
        out = self._run_in_process(mod, capsys)
        assert self._recorded(root) == {"status": "unknown"}
        assert (
            "[ivy-health] liveness unknown (no PID file or port file of this session's server)"
        ) in out["systemMessage"]
        assert mod.mcp_failure_count(self._PAYLOAD) == 0

    def test_a_peers_files_are_neither_read_nor_unlinked(
        self, tmp_path, monkeypatch, hook_scripts_dir, capsys
    ):
        """Statusline Repair ticket 20: a peer's live server does not make this session alive, and
        a peer's dead one is not this hook's to unlink (the launcher and ``cleanup/stale-pids.py``
        sweep it). Until 20 any ``mcp-*.pid`` alive answered for every session.
        """
        mod, pid_dir, root = self._load(tmp_path, monkeypatch, hook_scripts_dir, {})
        (pid_dir / self._name(7, "a-peer-session")).write_text("7")
        (pid_dir / self._name(8, "a-peer-session")).write_text("8")
        monkeypatch.setattr(
            importlib.import_module("lib.hook_utils.session"),
            "pid_state",
            {7: "alive", 8: "dead"}.__getitem__,
        )
        self._run_in_process(mod, capsys)
        assert self._recorded(root) == {"status": "unknown"}
        assert (pid_dir / self._name(8, "a-peer-session")).exists()

    def test_undetermined_liveness_is_said_out_loud(
        self, tmp_path, monkeypatch, hook_scripts_dir, capsys
    ):
        """A silent pass-through would be indistinguishable from "no PID files"; the advisory names
        the cause and is what the wire probe ``health-liveness-unknown`` looks for.
        """
        mod, _, _ = self._load(tmp_path, monkeypatch, hook_scripts_dir, {1: "unknown"})
        out = self._run_in_process(mod, capsys)
        assert "[ivy-health]" in out["systemMessage"]
        assert "liveness undetermined" in out["hookSpecificOutput"]["additionalContext"]

    def test_port_dir_is_env_overridable(self, tmp_path, monkeypatch, hook_scripts_dir, capsys):
        """Without this a probe with an empty scratch PID dir falls to Tier 2 and TCP-connects the
        developer's LIVE server (ticket 15, the peer's acceptance trap). ``IVY_LSP_RUNTIME_DIR`` is
        the engine's own variable, so it redirects the port file's writer too (ticket 20).
        """
        monkeypatch.setenv("IVY_LSP_RUNTIME_DIR", str(tmp_path / "run"))
        mod, _, root = self._load(tmp_path, monkeypatch, hook_scripts_dir, {})
        assert mod.server_evidence.port_dir() == tmp_path / "run"
        self._run_in_process(mod, capsys)
        assert self._recorded(root) == {"status": "unknown"}

    def test_tier_two_reads_this_workspaces_port_alone(
        self, tmp_path, monkeypatch, hook_scripts_dir, capsys
    ):
        """Ruling P2: the port of the workspace this session's PID file names, never the first
        ``/tmp/ivy-mcp-*.port`` of any workspace. A closed port THERE is a failure -- this session's
        server delegates through that sidecar -- and another workspace's port is not read."""
        run = tmp_path / "run"
        run.mkdir()
        monkeypatch.setenv("IVY_LSP_RUNTIME_DIR", str(run))
        mod, _, root = self._load(tmp_path, monkeypatch, hook_scripts_dir, {1: "unknown"})
        (run / "ivy-mcp-0123456789ab.port").write_text(str(self._closed_port()))
        self._run_in_process(mod, capsys)
        assert self._recorded(root) == {"status": "unknown"}, "another workspace's port was read"

        (run / "ivy-mcp-468dbde5ba31.port").write_text(str(self._closed_port()))
        self._run_in_process(mod, capsys)
        assert self._recorded(root) == {"status": "down", "last_error": "tcp-unreachable"}

    def test_an_undetermined_file_beside_a_live_one_names_nothing(
        self, tmp_path, monkeypatch, hook_scripts_dir, capsys
    ):
        """Tier 1 decided, so an unreadable file met before a live one is not reported."""
        mod, pid_dir, root = self._load(
            tmp_path, monkeypatch, hook_scripts_dir, {1: "unknown", 2: "alive"}
        )
        os.utime(pid_dir / self._name(1), (1, 1))  # older, so the scan meets it first
        out = self._run_in_process(mod, capsys)
        assert self._recorded(root) == {"status": "up"}
        assert "[ivy-health] OK;" in out["systemMessage"]
        assert "Tier 1 liveness undetermined" not in out["systemMessage"]
        assert "liveness undetermined" not in json.dumps(out.get("hookSpecificOutput", {}))

    def test_a_dead_server_leaves_the_port_file_alone(
        self, tmp_path, monkeypatch, hook_scripts_dir, capsys
    ):
        """Every PID file dead is definitive, so the port is not asked: a stale port file stays."""
        run = tmp_path / "run"
        run.mkdir()
        monkeypatch.setenv("IVY_LSP_RUNTIME_DIR", str(run))
        mod, _, root = self._load(tmp_path, monkeypatch, hook_scripts_dir, {1: "dead"})
        # Under the PID file's hash and under the root's: once the dead PID file is unlinked, a
        # port read would hash the Workspace root, which in a real session names the same file.
        stale = [
            run / f"ivy-mcp-{wshash}.port"
            for wshash in ("468dbde5ba31", mod.server_evidence.root_workspace_hash(root))
        ]
        for port_file in stale:
            port_file.write_text(str(self._closed_port()))
            os.utime(port_file, (1, 1))
        self._run_in_process(mod, capsys)
        assert self._recorded(root) == {"status": "down", "last_error": "died"}
        assert all(port_file.exists() for port_file in stale)


class TestSessionActivityHelpers:
    """Tests for mark_session_activity / is_session_active over SESSION_ACTIVITY."""

    def _make_env(self, tmp_path, monkeypatch, session_id: str = "test-sa-42"):
        monkeypatch.setenv("IVY_SESSION_ID", session_id)
        monkeypatch.delenv("CLAUDE_SESSION_ID", raising=False)
        monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
        mod = _import_hook_utils()
        # The payload names the session too, as a real hook's stash does: the
        # flag is keyed by the payload's session alone, never the ambient
        # `IVY_SESSION_ID` (hook-review ticket 46).
        io_mod = importlib.import_module("lib.hook_utils.io")
        monkeypatch.setattr(io_mod, "_last_stdin", {"session_id": session_id})
        return mod

    def test_flag_created_on_first_call(self, tmp_path, monkeypatch):
        mod = self._make_env(tmp_path, monkeypatch)
        assert not mod.is_session_active()
        mod.mark_session_activity("test:signal")
        assert mod.is_session_active()

    def test_mark_idempotent(self, tmp_path, monkeypatch):
        mod = self._make_env(tmp_path, monkeypatch)
        mod.mark_session_activity("test:first")
        mod.mark_session_activity("test:second")
        assert mod.is_session_active()
        flag = (
            tmp_path / "observability" / "sessions" / "test-sa-42" / "session-activity"
        )
        # Should still be a single file, not duplicated
        assert flag.exists()

    # `test_fail_closed_when_session_id_unknown` was retired by hook-review
    # ticket 47: it patched `resolve_session_id`, which no longer decides
    # fail-closed -- `key_from_payload` does, from `payload_session_id`. The
    # payload side is pinned by `test_an_ambient_session_is_not_this_runs`
    # (its `literal-unknown` case) below, and the store's refusal to key
    # "unknown" by `test_side_state.py::test_unknown_key_writes_nothing_and_reads_absent`.

    def test_flag_in_tmpdir_subdir(self, tmp_path, monkeypatch):
        mod = self._make_env(tmp_path, monkeypatch, session_id="sess-abc")
        mod.mark_session_activity("test:path-check")
        flag = tmp_path / "observability" / "sessions" / "sess-abc" / "session-activity"
        assert flag.exists(), f"Expected flag at {flag}"

    def test_signals_log_only_when_env_set(self, tmp_path, monkeypatch):
        """ACTIVITY_SIGNALS is off by default; one JSON row per mark when on.

        The log is a debugging aid nothing reads back, so the only thing that
        keeps its shape honest is a test. It moved twice in one commit --
        `signals-<sid>.log` beside the flag became `<sid>/signals.log` inside
        the session's own side-state directory -- and the branch had no
        coverage at all before this. It is a record now, so it sits in the
        session's folder beside the other records.
        """
        mod = self._make_env(tmp_path, monkeypatch)
        log = (
            Path(os.environ["IVY_OBSERVABILITY_DIR"]) / "sessions" / "test-sa-42" / "signals.log"
        )

        monkeypatch.delenv("IVY_SESSION_ACTIVITY_LOG", raising=False)
        mod.mark_session_activity("test:off")
        assert not log.exists(), "signals log must stay absent unless opted in"

        monkeypatch.setenv("IVY_SESSION_ACTIVITY_LOG", "1")
        mod.mark_session_activity("test:on")
        rows = [json.loads(line) for line in log.read_text().splitlines() if line]
        assert [row["signal"] for row in rows] == ["test:on"]
        # tz-aware, not the naive utcnow() the pre-migration writer used.
        assert rows[0]["ts"].endswith("+00:00")

    def test_mark_suppresses_oserror(self, tmp_path, monkeypatch):
        """mark_session_activity must not raise even when the filesystem is unwritable."""
        monkeypatch.setenv("IVY_SESSION_ID", "test-sa-oserr")
        # The store keeps the flag in the session's folder, and conftest's
        # autouse fixture points `IVY_OBSERVABILITY_DIR` at a WRITABLE
        # tmp_path, so patching gettempdir alone reaches no OSError at all.
        # Point the override at an unwritable place to reach it, and keep the
        # gettempdir patch so the fallback folder is unwritable too.
        monkeypatch.setenv("IVY_OBSERVABILITY_DIR", "/dev/null/no-such-dir")
        monkeypatch.setattr(tempfile, "gettempdir", lambda: "/dev/null/no-such-dir")
        mod = _import_hook_utils()
        # A payload session, or the mark returns before the store and never
        # reaches the OSError this case is about (hook-review ticket 46).
        io_mod = importlib.import_module("lib.hook_utils.io")
        monkeypatch.setattr(io_mod, "_last_stdin", {"session_id": "test-sa-oserr"})
        # Should not raise: the mkdir raises NotADirectoryError, the store
        # warns once and reports applied=False -- which the mark returns.
        assert mod.mark_session_activity("test:oserror") is False
        assert mod.is_session_active() is False

    def test_is_session_active_false_when_no_flag(self, tmp_path, monkeypatch):
        mod = self._make_env(tmp_path, monkeypatch, session_id="fresh-session")
        assert mod.is_session_active() is False

    def test_mark_reports_that_the_flag_is_set(self, tmp_path, monkeypatch):
        """Hook-review ticket 46, item 2: the callers' line reads this, not the key.

        A FLAG write reports ``applied`` on every successful touch, so a repeat
        mark is still True -- the flag is set -- and a caller's "recorded" is
        never contradicted by a second skill call in the same session.
        """
        mod = self._make_env(tmp_path, monkeypatch)
        assert mod.mark_session_activity("test:first") is True
        assert mod.mark_session_activity("test:again") is True

    @pytest.mark.parametrize(
        "payload",
        [{}, {"session_id": ""}, {"session_id": "unknown"}, None],
        ids=["absent", "empty", "literal-unknown", "no-payload"],
    )
    def test_an_ambient_session_is_not_this_runs(self, tmp_path, monkeypatch, payload):
        """Hook-review ticket 46, items 2 and 4: the flag is the PAYLOAD's session's.

        With no session in the input and ``IVY_SESSION_ID`` naming one, the
        mark touched THAT session's flag and the check answered from it -- so a
        sessionless run made a peer look active, and a peer's activity made a
        sessionless Stop look like this session's. Both sides now answer for
        the payload's session alone: no write, and not active.
        """
        monkeypatch.setenv("IVY_SESSION_ID", "peer")
        monkeypatch.delenv("CLAUDE_SESSION_ID", raising=False)
        monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
        mod = _import_hook_utils()
        io_mod = importlib.import_module("lib.hook_utils.io")
        monkeypatch.setattr(io_mod, "_last_stdin", payload)
        flag = tmp_path / "observability" / "sessions" / "peer" / "session-activity"

        wrote = mod.mark_session_activity("test:ambient")

        assert not flag.exists(), "the peer's flag must not be touched"
        # A peer that really is active is still not this run's activity.
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.touch()
        assert mod.is_session_active() is False
        assert wrote is False


class TestSplitToolName:
    """PostToolUse delivers the full MCP name; the server segment disambiguates."""

    @pytest.mark.parametrize(
        ("tool_name", "expected"),
        [
            (
                "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_verify",
                ("plugin_panther-ivy-plugin_ivy-tools", "ivy_verify"),
            ),
            # Serena exposes a same-named tool; only the server tells them apart.
            (
                "mcp__plugin_panther-ivy-plugin_serena__ivy_diagnostics",
                ("plugin_panther-ivy-plugin_serena", "ivy_diagnostics"),
            ),
            # A base name containing `__` survives intact.
            ("mcp__srv__a__b", ("srv", "a__b")),
            ("Write", ("", "Write")),
            ("mcp__x", ("", "mcp__x")),
            ("mcp____ivy_verify", ("", "mcp____ivy_verify")),
            # Not MCP-prefixed despite having two separators.
            ("foo__bar__baz", ("", "foo__bar__baz")),
            ("", ("", "")),
        ],
    )
    def test_split(self, tool_name, expected):
        mod = _import_hook_utils()
        assert mod.split_tool_name(tool_name) == expected

    def test_non_string_never_raises(self):
        mod = _import_hook_utils()
        assert mod.split_tool_name(None) == ("", "")


class TestIsIvyTool:
    """The one watched-tools predicate every PostToolUse consumer shares."""

    BASES = frozenset({"ivy_verify", "ivy_diagnostics"})

    @pytest.mark.parametrize(
        ("tool_name", "expected"),
        [
            ("mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_verify", True),
            # Serena's same-named tool renders something else entirely.
            ("mcp__plugin_panther-ivy-plugin_serena__ivy_diagnostics", False),
            # The bare name is what the May refactor left the consumers matching.
            ("ivy_verify", False),
            # Right server, unwatched base.
            ("mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_status", False),
            ("Write", False),
            ("", False),
        ],
    )
    def test_match(self, tool_name, expected):
        mod = _import_hook_utils()
        assert mod.is_ivy_tool(tool_name, self.BASES) is expected

    def test_empty_base_set_never_matches(self):
        mod = _import_hook_utils()
        assert (
            mod.is_ivy_tool(
                "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_verify", frozenset()
            )
            is False
        )


class TestUnwrapToolResponse:
    """Every runtime shape reduces to the text the server rendered."""

    def test_content_block_list_is_joined(self):
        mod = _import_hook_utils()
        assert (
            mod.unwrap_tool_response(
                [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]
            )
            == "a\nb"
        )

    def test_non_text_blocks_are_ignored(self):
        mod = _import_hook_utils()
        assert (
            mod.unwrap_tool_response(
                [
                    {"type": "image", "data": "..."},
                    {"type": "text", "text": "kept"},
                    "not a dict",
                ]
            )
            == "kept"
        )

    def test_content_envelope_is_recursed(self):
        mod = _import_hook_utils()
        assert (
            mod.unwrap_tool_response(
                {"type": "text", "content": [{"type": "text", "text": "inner"}]}
            )
            == "inner"
        )

    def test_plain_dict_is_serialised(self):
        mod = _import_hook_utils()
        assert json.loads(mod.unwrap_tool_response({"answers": {"q": "a"}})) == {
            "answers": {"q": "a"}
        }

    def test_unserialisable_dict_never_raises(self):
        mod = _import_hook_utils()
        assert mod.unwrap_tool_response({"path": Path("/tmp/x")})

    def test_string_passes_through(self):
        mod = _import_hook_utils()
        assert mod.unwrap_tool_response("## Verification: PASS") == (
            "## Verification: PASS"
        )

    @pytest.mark.parametrize("raw", [None, 42, True, [], [{"type": "image"}]])
    def test_unreadable_shapes_yield_empty_string(self, raw):
        mod = _import_hook_utils()
        assert mod.unwrap_tool_response(raw) == ""

    def test_empty_dict_serialises_rather_than_vanishing(self):
        mod = _import_hook_utils()
        assert mod.unwrap_tool_response({}) == "{}"


def test_session_file_is_consulted_for_the_resolved_root(tmp_path, monkeypatch):
    session = _import_hook_utils_session()

    for var in ("IVY_SESSION_ID", "CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(session, "launcher_workspace_root", lambda environ=None: tmp_path / "ws")
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path / "elsewhere"))
    calls = []

    def fake_read(root, session_dir="/tmp"):
        calls.append(root)
        return "from-file" if root == str(tmp_path / "ws") else None

    monkeypatch.setattr(session, "read_workspace_session_file", fake_read)
    assert session.resolve_session_id() == "from-file"
    assert calls == [str(tmp_path / "ws")]
    assert session.resolve_session_id({"session_id": "payload-wins"}) == "payload-wins"


def test_the_cwd_is_never_probed_for_a_session_file(tmp_path, monkeypatch):
    """One key, the resolved workspace root (journal map ticket 11, ruling 6).

    Until 2026-09-22 a second file keyed on the hook's cwd was tried when
    the first root had none -- a key the SessionStart writer wrote only
    because this reader looked for it. With one writer key there is one
    probe, and a miss ends the chain at the ``"unknown"`` sentinel rather
    than at the cwd.
    """
    session = _import_hook_utils_session()

    for var in ("IVY_SESSION_ID", "CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID"):
        monkeypatch.delenv(var, raising=False)
    cwd_dir = tmp_path / "cwd"
    cwd_dir.mkdir()
    monkeypatch.chdir(cwd_dir)
    real_cwd = os.getcwd()
    monkeypatch.setattr(
        session, "launcher_workspace_root", lambda environ=None: tmp_path / "ws"
    )
    calls = []

    def fake_read(root, session_dir="/tmp"):
        calls.append(root)
        return "from-cwd" if root == real_cwd else None

    monkeypatch.setattr(session, "read_workspace_session_file", fake_read)
    assert session.resolve_session_id() == "unknown"
    assert calls == [str(tmp_path / "ws")]
    assert session.resolve_session_id_with_source() == ("unknown", "unresolved")


def test_the_resolver_names_its_source(tmp_path, monkeypatch):
    """``resolve_session_id_with_source`` says which line of the order answered."""
    session = _import_hook_utils_session()

    for var in ("IVY_SESSION_ID", "CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(
        session, "launcher_workspace_root", lambda environ=None: tmp_path / "ws"
    )
    monkeypatch.setattr(
        session, "read_workspace_session_file", lambda root, session_dir="/tmp": "sf"
    )
    assert session.resolve_session_id_with_source() == ("sf", "session file")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "ccs")
    assert session.resolve_session_id_with_source() == ("ccs", "CLAUDE_CODE_SESSION_ID")
    monkeypatch.setenv("CLAUDE_SESSION_ID", "cs")
    assert session.resolve_session_id_with_source() == ("cs", "CLAUDE_SESSION_ID")
    monkeypatch.setenv("IVY_SESSION_ID", "unknown")
    assert session.resolve_session_id_with_source() == ("cs", "CLAUDE_SESSION_ID"), (
        "the literal 'unknown' is never an id"
    )
    monkeypatch.setenv("IVY_SESSION_ID", "is")
    assert session.resolve_session_id_with_source() == ("is", "IVY_SESSION_ID")
    assert session.resolve_session_id_with_source({"session_id": "p"}) == ("p", "payload")


@pytest.mark.parametrize("value", [None, "None", "null", "unknown", ""])
def test_a_payload_naming_no_session_is_absent_not_an_id(value, tmp_path, monkeypatch):
    """Ruling 15. ``str(None)`` is ``"None"``, and the resolver stringifies.

    A JSON-null ``session_id`` therefore used to resolve to the literal id
    ``"None"``, and every session whose payload carried one shared that single
    bucket. That was survivable while the bucket only accumulated; it stopped
    being survivable when ``SideState.reap_own`` began DELETING the directory a
    payload key opens at SessionEnd, because one such session would then delete
    another's state. ``"null"`` is the same absence spelled by a producer that
    stringified first, and ``"unknown"`` is the resolver's own sentinel --
    accepting it as an id would claim every unresolvable session at once.

    All five fall through to the env vars and the session file, both of which
    are blanked here, so the answer is the sentinel.
    """
    session = _import_hook_utils_session()

    for var in ("IVY_SESSION_ID", "CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(session, "launcher_workspace_root", lambda environ=None: None)
    monkeypatch.setattr(
        session, "read_workspace_session_file", lambda root, session_dir="/tmp": None
    )

    assert session.payload_session_id({"session_id": value}) is None
    assert session.resolve_session_id({"session_id": value}) == "unknown"


def test_a_real_payload_id_is_still_taken_verbatim(monkeypatch):
    """The guard above must not narrow the ordinary case.

    ``"None-1"`` is deliberately adjacent to a rejected value: the rule is
    equality after stripping, never a prefix or substring test.
    """
    session = _import_hook_utils_session()
    monkeypatch.setenv("IVY_SESSION_ID", "from-env")

    assert session.payload_session_id({"session_id": "  sess-A  "}) == "sess-A"
    assert session.resolve_session_id({"session_id": "sess-A"}) == "sess-A"
    assert session.resolve_session_id({"session_id": "None-1"}) == "None-1"


class TestHealthMarksAnUndeterminedOwnersErrors:
    """Hook-tool-contract ticket 23, ruling 4 (landed by 24): health.py's error summary counts the
    errors of a log whose owner ``ps`` cannot see, and marks them -- they may be a previous
    server's. Before 24 such a log was thrown away and the summary went silent.
    """

    def test_counted_and_marked(
        self, monkeypatch, hook_scripts_dir, server_evidence_seeds, capsys
    ):
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S,000")
        server_evidence_seeds.log(_HEALTH_SID, 4242, f"{now} ivy_lsp.mcp.tools ERROR: boom\n")
        monkeypatch.delitem(sys.modules, "cmh_owner", raising=False)
        spec = importlib.util.spec_from_file_location(
            "cmh_owner", str(hook_scripts_dir / "mcp/health.py")
        )
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        monkeypatch.setattr(
            importlib.import_module("lib.hook_utils.session"), "pid_state", lambda pid: "unknown"
        )
        payload = {"session_id": _HEALTH_SID, "hook_event_name": "PreToolUse"}
        monkeypatch.setattr(mod, "read_stdin", lambda: payload)

        mod.main()

        out = json.loads([ln for ln in capsys.readouterr().out.splitlines() if ln.strip()][-1])
        assert (
            "[ivy-health] 1 recent errors (0 crashes / 0 timeouts / 0 connection / 1 other) "
            "(log owner undetermined);"
        ) in out["systemMessage"]
