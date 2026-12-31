"""Tests for cleanup/stale-workflow.py SessionStart hook.

Per plan Task 8: the idle path (no active workflow) should NOT write
session_start to the journal. Only the real resume path writes it now: since
journal map ticket 12 (2026-09-21) the stale-CLEAR branch records the expiry as
``workflow_ended {outcome: expired}`` through ``clear_active_workflow`` and writes
no ``session_start`` -- a cleared workflow was not resumed (ticket 01, ruling 5).
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from tests._hook_run import plugin_python, run_hook_script

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "hooks" / "scripts" / "cleanup/stale-workflow.py"


def _load_module():
    """Import stale-workflow.py fresh by path (hyphenated filename)."""
    spec = importlib.util.spec_from_file_location("b4_stale_workflow", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run_hook(
    tmp_path: Path,
    *,
    workflow: str | None = None,
    phase: str | None = None,
    source: str | None = None,
    last_activity: str | None = None,
    flag_session_id: str | None = None,
    # The runtime always sends one; without it the outcome record's "not
    # written" WARN leads the line (hook-review ticket 44). The default names
    # no flag any case writes, so it owns nothing.
    session_id: str | None = "stale-workflow-test",
) -> dict:
    if workflow:
        proto_dir = tmp_path / "protocol-testing" / "bgp"
        panther_dir = proto_dir / ".panther-ivy"
        panther_dir.mkdir(parents=True, exist_ok=True)
        state: dict = {
            "workflow": workflow,
            "started": datetime.now(timezone.utc).isoformat(),
        }
        if phase:
            state["phase"] = phase
        if last_activity:
            state["last_activity"] = last_activity
        if flag_session_id:
            state["session_id"] = flag_session_id
        (panther_dir / "active-workflow").write_text(yaml.safe_dump(state))

    payload: dict = {}
    if source:
        payload["source"] = source
    if session_id:
        payload["session_id"] = session_id

    env = {"CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT), "IVY_WORKSPACE_ROOT": str(tmp_path)}
    return run_hook_script(SCRIPT, payload, env=env, cwd=tmp_path, timeout=10)


class TestIdlePath:
    def test_emits_noop_when_no_workflow(self, tmp_path):
        (tmp_path / "protocol-testing" / "bgp" / ".panther-ivy").mkdir(parents=True, exist_ok=True)
        out = _run_hook(tmp_path, workflow=None)
        msg = out.get("systemMessage", "")
        assert msg.startswith("[ivy-noop]"), f"Expected [ivy-noop] for idle path, got: {msg!r}"

    def test_no_session_start_written_when_no_workflow(self, tmp_path):
        panther_dir = tmp_path / "protocol-testing" / "bgp" / ".panther-ivy"
        panther_dir.mkdir(parents=True, exist_ok=True)
        journal = panther_dir / "workflow-journal.yaml"
        _run_hook(tmp_path, workflow=None)
        if journal.exists():
            data = yaml.safe_load(journal.read_text())
            events = data.get("events", [])
            session_start_events = [e for e in events if e.get("type") == "session_start"]
            assert not session_start_events, (
                "session_start should NOT be written in idle (no-workflow) path"
            )


class TestResumePath:
    def test_emits_noop_for_fresh_active_workflow(self, tmp_path):
        """Fresh, non-stale active workflow: defers to orchestrator, emits noop."""
        out = _run_hook(tmp_path, workflow="refine", phase="compile")
        msg = out.get("systemMessage", "")
        assert msg.startswith("[ivy-noop]"), f"Expected [ivy-noop] for resume, got: {msg!r}"

    def test_session_start_written_for_fresh_active_workflow(self, tmp_path):
        """Fresh resume writes session_start (stale-clear and resume paths stay unchanged)."""
        _run_hook(tmp_path, workflow="refine", phase="compile")
        proto_dir = tmp_path / "protocol-testing" / "bgp"
        journal = proto_dir / ".panther-ivy" / "workflow-journal.yaml"
        assert journal.exists(), "Journal should be written when there is a fresh active workflow"
        data = yaml.safe_load(journal.read_text())
        events = data if isinstance(data, list) else data.get("events", [])
        session_start_events = [e for e in events if e.get("type") == "session_start"]
        assert session_start_events, "session_start should be written for fresh active workflow (resume path)"


class TestRegenerationTimeout:
    """The PROJECT.md regeneration subprocess passed timeout=10 under a 5s
    SessionStart hook budget -- align it to 4s like project-md.py's own
    PostToolUse regeneration call.
    """

    def test_regenerate_project_md_call_passes_a_bounded_timeout(self) -> None:
        source = SCRIPT.read_text(encoding="utf-8")
        assert "timeout=4" in source, (
            "cleanup/stale-workflow.py's render-project-md subprocess call "
            "must pass timeout=4 (5s hook budget minus headroom)"
        )
        assert "timeout=10" not in source

    def test_regenerate_project_md_warns_and_returns_false_on_timeout(
        self, monkeypatch
    ) -> None:
        sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))
        from lib.hook_utils import drain_warnings  # noqa: E402 (path-dependent import)

        mod = _load_module()

        def _raise_timeout(cmd, **kwargs):
            raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout", 4))

        monkeypatch.setattr(mod.subprocess, "run", _raise_timeout)

        ok = mod._regenerate_project_md("/some/protocol-dir")

        assert ok is False
        warnings = drain_warnings()
        assert any("regeneration failed" in w for w in warnings)


class TestSessionSourceScoping:
    """Ticket 16: this hook fires on every source except ``compact``.

    It used to carry ``matcher: "startup|resume"`` in hooks.json, which excluded ``compact``
    correctly and excluded ``fork`` by accident -- so a forked session kept rendering a
    workflow abandoned hours earlier as resumable. The predicate now lives here, tests the
    negative, and so covers any source value Claude Code adds later.

    Ticket 17 added ``clear`` and ``""``, and they are the vindication of the negative test
    rather than an afterthought: ``clear`` is a **fifth** source nobody knew about when this
    class was written, and because the predicate tests "not ``compact``" it was already
    handled correctly -- the positive matcher this replaced would have dropped it exactly as
    it dropped ``fork``. ``""`` is here because ``observability/observe.py`` records an absent
    ``source`` field as the empty string, and until ticket 17's probe reads a real ``/clear``
    row we do not know which of the two the hook actually receives. Both must clear.
    """

    def test_compact_is_not_a_new_session(self):
        mod = _load_module()
        assert mod._is_new_session({"source": "compact"}) is False

    @pytest.mark.parametrize("origin", ["startup", "resume", "fork", "clear", ""])
    def test_every_other_observed_source_is_a_new_session(self, origin):
        mod = _load_module()
        assert mod._is_new_session({"source": origin}) is True

    def test_an_unknown_source_still_checks_for_staleness(self):
        """The predicate tests "not compact" rather than listing the positives, so a value
        Claude Code adds later degrades to the checking behaviour rather than vanishing.
        """
        mod = _load_module()
        assert mod._is_new_session({"source": "teleported"}) is True
        assert mod._is_new_session({}) is True

    def test_compact_emits_a_noop_rather_than_returning_silently(self, tmp_path):
        """A silent skip is indistinguishable from a hook SIGTERMed at its budget.

        Charter 6 of wayfinder map #4 inherits workflow navigation's ruling that nothing goes
        quiet, because a missing ``[ivy-*]`` line is the only observable signature of a timeout.
        """
        out = _run_hook(tmp_path, workflow="refine", phase="compile", source="compact")
        msg = out.get("systemMessage", "")
        assert msg.startswith("[ivy-noop]"), f"expected a noop line on compact, got {msg!r}"
        assert "compact" in msg

    def test_compact_leaves_a_stale_workflow_alone(self, tmp_path):
        """An auto-compact can fire on a session whose workflow was last touched beyond the
        2 h window while it is still being worked; clearing it there would delete a LIVE
        workflow. That hazard is why this hook was scoped away from compact in the first
        place, and dropping the matcher must not lose it.
        """
        stale = (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat()
        _run_hook(
            tmp_path, workflow="refine", phase="compile",
            source="compact", last_activity=stale,
        )
        flag = tmp_path / "protocol-testing" / "bgp" / ".panther-ivy" / "active-workflow"
        assert flag.exists(), "compact must not clear the active-workflow flag"

    def test_fork_clears_a_stale_workflow(self, tmp_path):
        """The defect ticket 16 exists to fix: before this, a fork matched no scoped matcher,
        so a workflow abandoned hours earlier still rendered as resumable.
        """
        stale = (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat()
        out = _run_hook(
            tmp_path, workflow="refine", phase="compile",
            source="fork", last_activity=stale,
        )
        flag = tmp_path / "protocol-testing" / "bgp" / ".panther-ivy" / "active-workflow"
        assert not flag.exists(), "a fork must clear a stale workflow"
        assert "[ivy-cleanup]" in out.get("systemMessage", "")

    def test_fork_leaves_a_live_workflow_alone(self, tmp_path):
        """Only *stale* workflows are cleared. A fork of a session whose workflow is still
        being worked defers to the orchestrator, exactly as a resume does.
        """
        fresh = datetime.now(timezone.utc).isoformat()
        out = _run_hook(
            tmp_path, workflow="refine", phase="compile",
            source="fork", last_activity=fresh,
        )
        flag = tmp_path / "protocol-testing" / "bgp" / ".panther-ivy" / "active-workflow"
        assert flag.exists(), "a fork must not clear a live workflow"
        assert out.get("systemMessage", "").startswith("[ivy-noop]")


class TestFlagOwnership:
    """Ticket 18: the predicate, exercised directly so every condition is separable.

    Three things must each be true for a flag to be ours, and each rules out a distinct way of
    being wrong. Driving them through the subprocess would conflate them with the environment's
    own session id, which is exactly the ambiguity the predicate exists to remove.
    """

    _MINE = "11111111-1111-1111-1111-111111111111"
    _THEIRS = "22222222-2222-2222-2222-222222222222"

    def _mod_with_id(self, monkeypatch, resolved):
        mod = _load_module()
        monkeypatch.setattr(mod, "resolve_session_id", lambda _payload=None: resolved)
        return mod

    def test_the_same_id_is_ours(self, monkeypatch):
        mod = self._mod_with_id(monkeypatch, self._MINE)
        assert mod.flag_is_ours({"session_id": self._MINE}, {}) is True

    def test_another_sessions_id_is_not_ours(self, monkeypatch):
        mod = self._mod_with_id(monkeypatch, self._MINE)
        assert mod.flag_is_ours({"session_id": self._THEIRS}, {}) is False

    def test_an_unstamped_flag_is_never_ours(self, monkeypatch):
        """Absence reads as NOT ours, never as a match.

        The field is stamped by `record/workflow-session.py` AFTER the MCP tool writes the file,
        and the tool rewrites the whole mapping on each `set` -- so it is absent, never stale, in
        that window and on any file written before the field existed. Reading absence as
        ownership would strand every flag written in it (`journaling-internals.md` 4.3).
        """
        mod = self._mod_with_id(monkeypatch, self._MINE)
        assert mod.flag_is_ours({}, {}) is False
        assert mod.flag_is_ours({"session_id": ""}, {}) is False
        assert mod.flag_is_ours({"session_id": None}, {}) is False

    def test_an_unresolvable_caller_owns_nothing(self, monkeypatch):
        """`resolve_session_id` returns "unknown" when it cannot resolve.

        A flag never carries that value -- `stamp_workflow_session` refuses it -- so this can
        only fire if something upstream changes, and then it must fail toward clearing rather
        than toward a spurious match.
        """
        mod = self._mod_with_id(monkeypatch, "unknown")
        assert mod.flag_is_ours({"session_id": "unknown"}, {}) is False
        assert mod.flag_is_ours({"session_id": self._MINE}, {}) is False


class TestOwnershipEndToEnd:
    """What the hook actually does with an owned versus a foreign stale flag."""

    _MINE = "33333333-3333-3333-3333-333333333333"
    _THEIRS = "44444444-4444-4444-4444-444444444444"

    def _stale(self) -> str:
        return (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat()

    def _flag(self, tmp_path):
        return tmp_path / "protocol-testing" / "bgp" / ".panther-ivy" / "active-workflow"

    def test_this_sessions_own_stale_flag_survives(self, tmp_path):
        """The hazard ticket 18 closes.

        A resume REUSES the session id, so before this the hook deleted its own caller's flag
        and forced a cold start. Measured: 20 of 23 multi-SessionStart sessions span more than
        the 2h window, one by 69.8 h.
        """
        out = _run_hook(
            tmp_path, workflow="refine", phase="compile", source="resume",
            last_activity=self._stale(), flag_session_id=self._MINE, session_id=self._MINE,
        )
        assert self._flag(tmp_path).exists(), "a session must not delete its own workflow flag"
        assert out.get("systemMessage", "").startswith("[ivy-noop]")

    def test_the_kept_flag_is_announced_not_silently_skipped(self, tmp_path):
        """Charter 6: nothing goes quiet. Declining the 2h expiry is a thing the reader may not
        expect, so it must not read as business as usual.
        """
        out = _run_hook(
            tmp_path, workflow="refine", phase="compile", source="resume",
            last_activity=self._stale(), flag_session_id=self._MINE, session_id=self._MINE,
        )
        message = out.get("systemMessage", "")
        assert "own" in message and "2h" in message, f"expiry-declined not announced: {message!r}"

    def test_an_owned_stale_flag_still_writes_session_start(self, tmp_path):
        """It takes the DEFER path, not an early return, so the journal still records that a
        session began -- the property the clear and defer branches already shared.
        """
        _run_hook(
            tmp_path, workflow="refine", phase="compile", source="resume",
            last_activity=self._stale(), flag_session_id=self._MINE, session_id=self._MINE,
        )
        journal = tmp_path / "protocol-testing" / "bgp" / ".panther-ivy" / "workflow-journal.yaml"
        assert journal.exists()
        data = yaml.safe_load(journal.read_text())
        events = data if isinstance(data, list) else data.get("events", [])
        assert [e for e in events if e.get("type") == "session_start"]

    def test_another_sessions_stale_flag_is_still_cleared(self, tmp_path):
        """The half section 10.5 cares about, unchanged.

        The deliberate 2h expiry exists so an abandoned flag does not look resumable no matter
        how old. That property is fully intact for every session but the owner -- if this ever
        goes red, the ownership check has swallowed the policy.
        """
        out = _run_hook(
            tmp_path, workflow="refine", phase="compile", source="startup",
            last_activity=self._stale(), flag_session_id=self._THEIRS, session_id=self._MINE,
        )
        assert not self._flag(tmp_path).exists(), "a foreign stale flag must still expire"
        assert "[ivy-cleanup]" in out.get("systemMessage", "")

    def test_an_unstamped_stale_flag_is_still_cleared(self, tmp_path):
        """Absence is not ownership -- the pre-stamp files must still expire."""
        out = _run_hook(
            tmp_path, workflow="refine", phase="compile", source="startup",
            last_activity=self._stale(), session_id=self._MINE,
        )
        assert not self._flag(tmp_path).exists()
        assert "[ivy-cleanup]" in out.get("systemMessage", "")

    def test_the_expiry_is_recorded_as_an_end_not_a_resume(self, tmp_path):
        """Journal map tickets 01 + 12. Until 2026-09-21 the clear branch appended
        ``session_start {resumed_from: <phase>, stale_cleared: true}`` -- a START
        event carrying an end. The bgp journal read as "resumed
        holdtimer-6.5-enforce" on the very row that had just cleared it, so
        four consecutive INCOMPLETE timeouts never looked like an ending.
        """
        out = _run_hook(
            tmp_path, workflow="refine", phase="holdtimer-6.5-enforce", source="startup",
            last_activity=self._stale(), flag_session_id=self._THEIRS, session_id=self._MINE,
        )
        journal = tmp_path / "protocol-testing" / "bgp" / ".panther-ivy" / "workflow-journal.yaml"
        events = yaml.safe_load(journal.read_text())
        ended = [e for e in events if e.get("type") == "workflow_ended"]
        assert len(ended) == 1, events
        payload = ended[0]["payload"]
        assert payload["outcome"] == "expired"
        assert payload["workflow"] == "refine"
        assert payload["last_phase"] == "holdtimer-6.5-enforce"
        assert payload["idle_for_s"] >= 5 * 3600 - 60
        assert self._THEIRS in payload["detail"] and self._MINE in payload["detail"]
        assert not [e for e in events if e.get("type") == "session_start"], (
            "a cleared workflow was not resumed; no session_start on the clear branch"
        )
        assert "stale_cleared" not in journal.read_text()
        msg = out.get("systemMessage", "")
        assert msg.startswith("[ivy-cleanup] expired workflow"), msg
        assert "workflow_ended appended" in msg, msg
        assert "Recorded as workflow_ended, not resumed" in out.get("hookSpecificOutput", {}).get(
            "additionalContext", ""
        ), out

    def test_a_fresh_owned_flag_is_untouched_and_defers(self, tmp_path):
        """Ownership changes nothing for a workflow that was never stale."""
        out = _run_hook(
            tmp_path, workflow="refine", phase="compile", source="resume",
            last_activity=datetime.now(timezone.utc).isoformat(),
            flag_session_id=self._MINE, session_id=self._MINE,
        )
        assert self._flag(tmp_path).exists()
        message = out.get("systemMessage", "")
        assert "active workflow refine (phase compile) in bgp; deferring to orchestrator" in message
        assert "2h" not in message, message


class TestEveryHome:
    """Journal map ticket 06 ruling 8 (landed by 16): the sweep visits every home.

    Until 2026-09-22 this hook resolved ONE protocol directory through the
    writers' resolver -- the workspace's active group, or a single scanned flag
    -- so a stale flag in any other home was never looked at, and the plugin
    home (a dot-name every scan skips) could never be swept at all.
    """

    _MINE = "sess-sweeper"

    def test_each_home_is_decided_on_its_own_in_one_envelope(self, tmp_path):
        root = tmp_path / "protocol-testing"
        stale = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
        fresh = datetime.now(timezone.utc).isoformat()
        homes = (
            # bgp: another session's, and stale -> expired.
            (
                root / "bgp",
                {
                    "workflow": "refine",
                    "phase": "compile",
                    "started": stale,
                    "last_activity": stale,
                    "session_id": "sess-other",
                },
            ),
            # the plugin home: this session's, and fresh -> deferred (resumed).
            (
                root,
                {
                    "workflow": "meta",
                    "phase": "init",
                    "started": fresh,
                    "last_activity": fresh,
                    "session_id": self._MINE,
                },
            ),
        )
        for home, state in homes:
            (home / ".panther-ivy").mkdir(parents=True, exist_ok=True)
            (home / ".panther-ivy" / "active-workflow").write_text(yaml.safe_dump(state))
        env = os.environ.copy()
        env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
        env["IVY_WORKSPACE_ROOT"] = str(tmp_path)
        proc = subprocess.run(
            [plugin_python(), str(SCRIPT)],
            input=json.dumps({"source": "resume", "session_id": self._MINE}),
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
            cwd=str(tmp_path),
        )
        assert proc.returncode == 0, proc.stderr
        out = json.loads(proc.stdout)

        msg = out["systemMessage"]
        assert msg.startswith("[ivy-cleanup] expired workflow 'refine'"), msg
        assert "in bgp" in msg and "in plugin" in msg, msg
        assert "deferring to orchestrator" in msg, msg
        # One envelope, both homes: the expiry was recorded in bgp, the resume
        # in the plugin home, and no PROJECT.md was rendered for the root.
        assert not (root / "bgp" / ".panther-ivy" / "active-workflow").exists()
        assert (root / ".panther-ivy" / "active-workflow").exists()
        bgp_rows = yaml.safe_load(
            (root / "bgp" / ".panther-ivy" / "workflow-journal.yaml").read_text()
        )
        assert [r["type"] for r in bgp_rows] == ["workflow_ended"]
        assert bgp_rows[0]["payload"]["outcome"] == "expired"
        home_rows = yaml.safe_load(
            (root / ".panther-ivy" / "workflow-journal.yaml").read_text()
        )
        assert [r["type"] for r in home_rows] == ["session_start"]
        assert home_rows[0]["workflow"] == "meta"
        assert home_rows[0]["session_id"] == self._MINE
        assert not (root / "PROJECT.md").exists()


class TestAFlagThatCannotBeRemoved:
    """The sweep says a workflow expired only when its flag is gone."""

    _STALE = "2026-01-01T10:00:00+00:00"
    _STANDS = (
        "workflow 'refine' (phase: compile) in bgp not expired: its flag could not be removed "
        "(see warning)"
    )
    _CONTEXT = (
        "Workflow 'refine' (phase: compile) in bgp is silent for more than 2h and not this "
        "session's own, but its flag could not be removed, so it still reads as active."
    )

    def test_a_folder_it_may_not_write_keeps_the_flag_and_takes_no_end(self, tmp_path):
        folder = tmp_path / "protocol-testing" / "bgp" / ".panther-ivy"
        folder.mkdir(parents=True)
        flag = {"workflow": "refine", "phase": "compile", "started": self._STALE}
        (folder / "active-workflow").write_text(yaml.safe_dump(flag))
        folder.chmod(0o555)
        try:
            out = _run_hook(tmp_path, source="startup")
        finally:
            folder.chmod(0o755)

        assert [p.name for p in folder.iterdir()] == ["active-workflow"]
        msg = out["systemMessage"]
        assert f"[ivy-cleanup] {self._STANDS}; journal append REJECTED (see warning)" in msg, msg
        assert "expired workflow" not in msg and "appended to journal" not in msg, msg
        assert out["hookSpecificOutput"]["additionalContext"] == self._CONTEXT

    def test_an_end_that_was_recorded_is_still_named(self, tmp_path, monkeypatch, capsys):
        """The journal can take the end while the flag cannot be removed."""
        folder = tmp_path / "protocol-testing" / "bgp" / ".panther-ivy"
        folder.mkdir(parents=True)
        flag = {"workflow": "refine", "phase": "compile", "started": self._STALE}
        (folder / "active-workflow").write_text(yaml.safe_dump(flag))
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        mod = _load_module()
        monkeypatch.setattr(mod, "read_stdin", lambda: {"source": "startup", "session_id": "me"})
        unlink = Path.unlink

        def refused(path, *args, **kwargs):
            if path.name == "active-workflow":
                raise PermissionError(1, "Operation not permitted", str(path))
            return unlink(path, *args, **kwargs)

        monkeypatch.setattr(Path, "unlink", refused)
        mod.main()

        out = json.loads(capsys.readouterr().out)
        journal = folder / "workflow-journal.yaml"
        assert [r["type"] for r in yaml.safe_load(journal.read_text())] == ["workflow_ended"]
        msg = out["systemMessage"]
        assert f"[ivy-cleanup] {self._STANDS}; workflow_ended appended to journal at {journal}" in msg, msg
        assert out["hookSpecificOutput"]["additionalContext"] == self._CONTEXT

    def test_an_end_that_could_not_be_recorded_is_not_called_recorded(self, tmp_path):
        folder = tmp_path / "protocol-testing" / "bgp" / ".panther-ivy"
        folder.mkdir(parents=True)
        (folder / "workflow-journal.yaml.lock").touch(mode=0o444)
        out = _run_hook(
            tmp_path, workflow="refine", phase="compile", source="startup", last_activity=self._STALE
        )
        assert not (folder / "active-workflow").exists()
        assert (
            "[ivy-cleanup] expired workflow 'refine' (phase: compile) in bgp; journal append REJECTED"
        ) in out["systemMessage"]
        assert out["hookSpecificOutput"]["additionalContext"] == (
            "Workflow 'refine' (phase: compile) in bgp EXPIRED: silent for more than 2h and not "
            "this session's own. Not resumed."
        )

    def test_a_flag_another_session_set_meanwhile_is_not_the_expired_one(
        self, tmp_path, monkeypatch, capsys
    ):
        folder = tmp_path / "protocol-testing" / "bgp" / ".panther-ivy"
        folder.mkdir(parents=True)
        flag = {"workflow": "refine", "phase": "compile", "started": self._STALE}
        (folder / "active-workflow").write_text(yaml.safe_dump(flag))
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        mod = _load_module()
        monkeypatch.setattr(mod, "read_stdin", lambda: {"source": "startup", "session_id": "me"})
        clear = mod.clear_active_workflow

        def cleared_then_set_again(home, **kwargs):
            recorded = clear(home, **kwargs)
            assert not (folder / "active-workflow").exists()
            fresh = flag | {"workflow": "build", "session_id": "a peer"}
            (folder / "active-workflow").write_text(yaml.safe_dump(fresh))
            return recorded

        monkeypatch.setattr(mod, "clear_active_workflow", cleared_then_set_again)
        mod.main()

        out = json.loads(capsys.readouterr().out)
        assert "expired workflow 'refine' (phase: compile) in bgp" in out["systemMessage"]
        assert "not expired" not in out["systemMessage"]
        assert "bgp EXPIRED: " in out["hookSpecificOutput"]["additionalContext"]


class TestAHomeThatMayNotBeWritten:
    """One closed state folder ends the sweep neither at that home nor before the later ones."""

    def test_the_later_homes_are_still_swept(self, tmp_path):
        fresh = datetime.now(timezone.utc).isoformat()
        root = tmp_path / "protocol-testing"
        for name, last in (("bgp", fresh), ("quic", "2026-01-01T10:00:00+00:00")):
            folder = root / name / ".panther-ivy"
            folder.mkdir(parents=True)
            flag = {"workflow": "refine", "phase": "compile", "started": last}
            (folder / "active-workflow").write_text(yaml.safe_dump(flag))
        closed = root / "bgp" / ".panther-ivy"
        closed.chmod(0o555)
        try:
            out = _run_hook(tmp_path, source="startup")
        finally:
            closed.chmod(0o755)

        msg = out["systemMessage"]
        assert "[ivy-hook] ERROR" not in msg, msg
        assert f"session_start not written to {closed / 'workflow-journal.yaml'}: PermissionError: " in msg
        assert (
            "active workflow refine (phase compile) in bgp; deferring to orchestrator [ivy-resume]"
            " -- session_start append REJECTED (see warning)"
        ) in msg, msg
        assert [p.name for p in closed.iterdir()] == ["active-workflow"]
        journal = root / "quic" / ".panther-ivy" / "workflow-journal.yaml"
        assert "[ivy-cleanup] expired workflow 'refine' (phase: compile) in quic" in msg, msg
        assert f"; workflow_ended appended to journal at {journal}" in msg, msg
        assert not (journal.parent / "active-workflow").exists()
