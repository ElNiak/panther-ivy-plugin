"""Tests for the SessionStart hook ``statusline/sync.py``.

The hook mirrors the canonical active-workflow YAML into the per-workspace
statusline cache at SessionStart. It is intentionally NOT a legacy-name
normalizer (per ``.claude/rules/journaling-contract.md`` §9 and
``feedback_no_backward_compat_shims``): legacy or unknown YAML values cause
the cache section to be cleared, and the user is told how to set a canonical
workflow or clear the flag with ``ivy_workflow_state``.

Four scenarios:

  1. Canonical YAML with a legacy cache value → cache mirrored to the
     canonical name; ``[ivy-statusline] synced workflow`` system message.
  2. Legacy YAML → cache ``workflow`` section cleared; system message names
     the offending value and names the ``ivy_workflow_state`` remedy.
  3. Missing YAML with a leftover cache value → cache section cleared;
     system message announces the cleanup.
  4. Missing YAML with no cache → ``[ivy-noop]`` (nothing to do).

Every scenario above passes an explicit ``hook_event_name`` of
``"SessionStart"`` in its payload. The hook used to default a missing or
unrecognized ``hook_event_name`` to ``"SessionStart"`` silently -- exactly
the class of registration/delivery mismatch this plan is about -- so an
absent field is no longer treated as "assume SessionStart"; it fails loud
via ``emit_noop`` instead (see ``TestUnknownHookEventName`` below).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from tests._selection import write_selection

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "hooks" / "scripts" / "statusline/sync.py"

# The runtime always sends one; a payload without it draws the outcome record's
# "not written" WARN ahead of the line these cases pin (hook-review ticket 44).
SESSION_ID = "sync-statusline-test"


def _setup_workspace(
    tmp_path: Path,
    *,
    workflow_value: str | None = "build",
) -> tuple[Path, Path]:
    """Build a panther_ivy/ workspace with one ``protocol-testing/bgp/`` subtree.

    Args:
        tmp_path: pytest tmp_path fixture root.
        workflow_value: When not None, write
            ``protocol-testing/bgp/.panther-ivy/active-workflow`` with
            ``workflow: <value>``. When None, leave the YAML missing.

    Returns:
        ``(workspace_root, cache_path)``: the panther_ivy/ root the hook
        will resolve from ``IVY_WORKSPACE_ROOT`` and the per-workspace
        ``statusline.json`` path the hook will write via the
        ``PANTHER_IVY_STATUSLINE_CACHE_PATH`` override.
    """
    ws_root = tmp_path / "panther_ivy"
    proto_dir = ws_root / "protocol-testing" / "bgp"
    state_dir = proto_dir / ".panther-ivy"
    state_dir.mkdir(parents=True)
    if workflow_value is not None:
        with (state_dir / "active-workflow").open("w") as fh:
            yaml.safe_dump(
                {
                    "workflow": workflow_value,
                    "phase": "init",
                    "started": "2026-05-02T12:00:00+00:00",
                },
                fh,
            )
    cache_path = tmp_path / "cache_root" / "ws" / "statusline.json"
    cache_path.parent.mkdir(parents=True)
    return ws_root, cache_path


def _write_cache(cache_path: Path, workflow_section: dict | None) -> None:
    """Pre-seed ``cache_path`` with an optional ``workflow`` section."""
    payload: dict = {"version": 1}
    if workflow_section is not None:
        payload["workflow"] = workflow_section
    cache_path.write_text(json.dumps(payload))


def _read_cache(cache_path: Path) -> dict:
    """Read the statusline cache JSON; missing file returns an empty dict."""
    if not cache_path.exists():
        return {}
    return json.loads(cache_path.read_text())


@pytest.fixture
def env_for():
    """Build the env dict the hook needs to find workspace + cache root."""

    def _make(ws_root: Path, cache_path: Path) -> dict:
        return {
            "IVY_WORKSPACE_ROOT": str(ws_root),
            "PANTHER_IVY_STATUSLINE_CACHE_PATH": str(cache_path),
            "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT),
        }

    return _make


class TestMirrorCanonical:
    def test_canonical_yaml_overwrites_legacy_cache(
        self, run_hook, tmp_path: Path, env_for
    ):
        ws_root, cache_path = _setup_workspace(tmp_path, workflow_value="build")
        _write_cache(cache_path, {"name": "workflow-triage", "phase": "init"})
        out = run_hook(
            SCRIPT,
            payload={"session_id": SESSION_ID, "hook_event_name": "SessionStart"},
            env=env_for(ws_root, cache_path),
        )
        cached = _read_cache(cache_path)
        assert cached["workflow"]["name"] == "build"
        assert cached["workflow"]["phase"] == "init"
        # T3 template per output-style.md: "[ivy-<surface>] <thing>: <new> (was: <prev>)"
        assert (
            "[ivy-statusline] workflow: build (was: workflow-triage)"
            in out["systemMessage"]
        )


class TestLegacyName:
    def test_legacy_yaml_clears_cache_section(self, run_hook, tmp_path: Path, env_for):
        ws_root, cache_path = _setup_workspace(
            tmp_path, workflow_value="workflow-triage"
        )
        _write_cache(cache_path, {"name": "workflow-triage", "phase": "init"})
        out = run_hook(
            SCRIPT,
            payload={"session_id": SESSION_ID, "hook_event_name": "SessionStart"},
            env=env_for(ws_root, cache_path),
        )
        cached = _read_cache(cache_path)
        assert "workflow" not in cached, (
            "cache workflow section should be cleared when YAML holds a legacy "
            "name; sync hook must not silently normalize"
        )
        assert "non-canonical workflow 'workflow-triage'" in out["systemMessage"]
        context = out["hookSpecificOutput"]["additionalContext"]
        assert 'ivy_workflow_state(action="set"' in context
        assert 'ivy_workflow_state(action="clear"' in context


class TestNoActiveYaml:
    def test_missing_yaml_clears_stale_cache(self, run_hook, tmp_path: Path, env_for):
        ws_root, cache_path = _setup_workspace(tmp_path, workflow_value=None)
        _write_cache(cache_path, {"name": "build", "phase": "init"})
        out = run_hook(
            SCRIPT,
            payload={"session_id": SESSION_ID, "hook_event_name": "SessionStart"},
            env=env_for(ws_root, cache_path),
        )
        cached = _read_cache(cache_path)
        assert "workflow" not in cached
        assert "[ivy-statusline]" in out["systemMessage"]
        assert "cleared" in out["systemMessage"]
        assert "build" in out["systemMessage"]

    def test_missing_yaml_and_no_cache_emits_noop(
        self, run_hook, tmp_path: Path, env_for
    ):
        ws_root, cache_path = _setup_workspace(tmp_path, workflow_value=None)
        out = run_hook(
            SCRIPT,
            payload={"session_id": SESSION_ID, "hook_event_name": "SessionStart"},
            env=env_for(ws_root, cache_path),
        )
        assert out["systemMessage"].startswith("[ivy-noop]")
        assert "no active-workflow YAML and no cache" in out["systemMessage"]


class TestNoOpWhenCacheMatches:
    """Cache value already equals canonical payload -> emit_noop, no rewrite
    (efficiency: avoid fsync per fire on hot path).
    """

    def test_cache_already_matches_yaml_emits_noop(
        self, run_hook, tmp_path: Path, env_for
    ):
        ws_root, cache_path = _setup_workspace(tmp_path, workflow_value="build")
        # Pre-seed cache with the EXACT canonical payload the hook would write.
        _write_cache(
            cache_path,
            {
                "name": "build",
                "phase": "init",
                "started": "2026-05-02T12:00:00+00:00",
            },
        )
        before_mtime = cache_path.stat().st_mtime_ns
        out = run_hook(
            SCRIPT,
            payload={"session_id": SESSION_ID, "hook_event_name": "SessionStart"},
            env=env_for(ws_root, cache_path),
        )
        after_mtime = cache_path.stat().st_mtime_ns
        assert out["systemMessage"].startswith("[ivy-noop]")
        assert "already mirrors active-workflow (build)" in out["systemMessage"]
        # Strongest check: the cache file was NOT rewritten.
        assert before_mtime == after_mtime, (
            "cache file mtime changed despite no-op match; update_section "
            "should be skipped when payload equals existing cache_workflow"
        )


class TestSeedFreshCache:
    """Canonical YAML, no prior cache section -> seed (review-spawned coverage
    for the formerly-uncovered first-time-session branch).
    """

    def test_canonical_yaml_no_prior_cache_seeds(
        self, run_hook, tmp_path: Path, env_for
    ):
        ws_root, cache_path = _setup_workspace(tmp_path, workflow_value="build")
        out = run_hook(
            SCRIPT,
            payload={"session_id": SESSION_ID, "hook_event_name": "SessionStart"},
            env=env_for(ws_root, cache_path),
        )
        cached = _read_cache(cache_path)
        assert cached["workflow"]["name"] == "build"
        # T3 with sentinel <none> for the prior value.
        assert "workflow: build (was: <none>)" in out["systemMessage"]
        assert "seeded" in out["systemMessage"]


class TestLegacyNameNoPriorCache:
    """Legacy YAML + no prior cache: nothing to clear; message must not claim
    a clear happened (Important #2 from code review).
    """

    def test_legacy_yaml_no_prior_cache_does_not_claim_clear(
        self, run_hook, tmp_path: Path, env_for
    ):
        ws_root, cache_path = _setup_workspace(
            tmp_path, workflow_value="workflow-triage"
        )
        out = run_hook(
            SCRIPT,
            payload={"session_id": SESSION_ID, "hook_event_name": "SessionStart"},
            env=env_for(ws_root, cache_path),
        )
        cached = _read_cache(cache_path)
        assert "workflow" not in cached
        assert "non-canonical workflow 'workflow-triage'" in out["systemMessage"]
        assert "no cache section to clear" in out["systemMessage"]
        # Must NOT claim a clear happened when none did.
        assert "cleared cache section" not in out["systemMessage"]


class TestMalformedInputs:
    """Edge cases around malformed YAML / cache shapes (Minor #4 coverage)."""

    def test_empty_workflow_string_emits_noop(self, run_hook, tmp_path: Path, env_for):
        ws_root, cache_path = _setup_workspace(tmp_path, workflow_value="")
        out = run_hook(
            SCRIPT,
            payload={"session_id": SESSION_ID, "hook_event_name": "SessionStart"},
            env=env_for(ws_root, cache_path),
        )
        assert out["systemMessage"].startswith("[ivy-noop]")
        assert "missing 'workflow' field" in out["systemMessage"]

    def test_cache_workflow_not_a_dict_treated_as_missing(
        self, run_hook, tmp_path: Path, env_for
    ):
        ws_root, cache_path = _setup_workspace(tmp_path, workflow_value="build")
        # Pre-seed cache with a non-dict workflow value (shape corruption).
        cache_path.write_text(json.dumps({"version": 1, "workflow": "build"}))
        out = run_hook(
            SCRIPT,
            payload={"session_id": SESSION_ID, "hook_event_name": "SessionStart"},
            env=env_for(ws_root, cache_path),
        )
        cached = _read_cache(cache_path)
        assert cached["workflow"]["name"] == "build"  # rewritten as proper dict
        # Treated as "no prior cache_workflow" -> seed branch fires.
        assert "seeded" in out["systemMessage"]

    def test_missing_workspace_emits_noop(self, run_hook, tmp_path: Path, env_for):
        # IVY_WORKSPACE_ROOT pointing at a dir without protocol-testing/.
        # launcher_workspace_root() now honours the env override verbatim (no
        # existence check), so this exercises the downstream
        # find_protocol_dir() noop rather than a resolver fallback; cwd is
        # still pinned to ws_root so nothing else on this machine leaks in.
        ws_root = tmp_path / "empty"
        ws_root.mkdir()
        cache_path = tmp_path / "cache_root" / "ws" / "statusline.json"
        cache_path.parent.mkdir(parents=True)
        env = {
            "IVY_WORKSPACE_ROOT": str(ws_root),
            "PANTHER_IVY_STATUSLINE_CACHE_PATH": str(cache_path),
            "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT),
        }
        out = run_hook(
            SCRIPT,
            payload={"session_id": SESSION_ID, "hook_event_name": "SessionStart"},
            env=env,
            cwd=ws_root,
        )
        assert out["systemMessage"].startswith("[ivy-noop]")
        # The env override is honoured verbatim, so the workspace always
        # resolves here and only the protocol-dir branch is reachable --
        # accepting either message would let a resolver regression pass.
        assert "no protocol directory detected" in out["systemMessage"]


class TestF4AncestorWalkFallback:
    """F4-proof: no IVY_WORKSPACE_ROOT; cwd sits at the PANTHER project
    root, several levels above the panther_ivy submodule, so a mirror that
    lands in the submodule's cache resolved it rather than returning what it
    was handed.
    """

    def test_resolves_the_submodule_not_the_project_root(
        self, run_hook, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
        project = tmp_path / "project"
        submodule_parent = project / "panther" / "plugins" / "services" / "testers"
        ws_root, cache_path = _setup_workspace(
            submodule_parent, workflow_value="build"
        )
        env = {
            "PANTHER_IVY_STATUSLINE_CACHE_PATH": str(cache_path),
            "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT),
        }
        out = run_hook(
            SCRIPT,
            payload={"session_id": SESSION_ID, "hook_event_name": "SessionStart"},
            env=env,
            cwd=project,
        )
        cached = _read_cache(cache_path)
        assert cached["workflow"]["name"] == "build"
        assert "workflow: build (was: <none>)" in out["systemMessage"]


class TestRaisingGetcwd:
    """R9: launcher_workspace_root() now absorbs an OSError from a missing
    ``start_dir`` internally and returns None, so a raising ``os.getcwd``
    must reach sync.py's existing ``if not workspace_root:`` noop branch
    rather than an uncaught traceback. ``os.getcwd`` is monkeypatched
    inside the subprocess itself (via a ``runpy`` wrapper) so the
    condition is deterministic rather than racing a real directory
    deletion against interpreter startup.
    """

    def test_main_exits_cleanly_when_getcwd_raises(self, tmp_path: Path):
        wrapper = (
            "import runpy, os, sys\n"
            "os.getcwd = lambda: (_ for _ in ()).throw(OSError('cwd unlinked'))\n"
            f"runpy.run_path({str(SCRIPT)!r}, run_name='__main__')\n"
        )
        env = os.environ.copy()
        env.pop("IVY_WORKSPACE_ROOT", None)
        env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
        proc = subprocess.run(
            [sys.executable, "-c", wrapper],
            input=json.dumps(
                {"session_id": SESSION_ID, "hook_event_name": "SessionStart"}
            ),
            capture_output=True,
            text=True,
            check=False,
            cwd=str(tmp_path),
            env=env,
        )
        assert proc.returncode == 0, proc.stderr
        assert "Traceback" not in proc.stderr


class TestUnknownHookEventName:
    """The hook used to default an unrecognized ``hook_event_name`` to
    ``"SessionStart"`` silently -- masking exactly the registration/
    delivery mismatch class this plan is about. It now fails loud: emit a
    noop naming the offending value and return 0, never raise, never
    exit non-zero from a statusline hook.
    """

    def test_unrecognized_event_name_emits_noop_naming_it(
        self, run_hook, tmp_path: Path, env_for
    ):
        ws_root, cache_path = _setup_workspace(tmp_path, workflow_value="build")
        out = run_hook(
            SCRIPT,
            payload={"session_id": SESSION_ID, "hook_event_name": "TotallyBogusEvent"},
            env=env_for(ws_root, cache_path),
        )
        assert out["systemMessage"].startswith("[ivy-noop]")
        assert "TotallyBogusEvent" in out["systemMessage"]
        # No mirror work should have happened -- the hook bailed before
        # ever touching the cache.
        assert not cache_path.exists() or "workflow" not in _read_cache(cache_path)

    def test_missing_hook_event_name_emits_noop_naming_it(
        self, run_hook, tmp_path: Path, env_for
    ):
        """An empty payload (the legacy `< /dev/null` CLI smoke-test
        invocation) is no longer treated as "assume SessionStart" -- per
        `feedback_no_backward_compat_shims`, the special case is removed
        rather than preserved as a silent shim.
        """
        ws_root, cache_path = _setup_workspace(tmp_path, workflow_value="build")
        out = run_hook(SCRIPT, payload={}, env=env_for(ws_root, cache_path))
        # An empty payload names no session either, so the outcome record's
        # "not written" WARN leads the line (hook-review ticket 44); the
        # hook's own verdict follows it.
        message = out["systemMessage"]
        assert message.startswith(
            "WARN: [ivy-hook] outcome record not written"
        ), message
        assert " | [ivy-noop]" in message, message
        assert not cache_path.exists() or "workflow" not in _read_cache(cache_path)


class TestNoLegacyMigration:
    """Hook-review ticket 39 (R4 of ticket 19): ``migrate_legacy_cache`` is retired.

    Ticket 19 measured zero legacy ``<hash>/statusline.json`` files across 24
    cache directories, yet the migration ran on every SessionStart through
    this hook. A legacy file is now left exactly where it is.
    """

    def test_a_legacy_cache_file_is_left_in_place(self, tmp_path: Path, run_hook):
        ws_root, _ = _setup_workspace(tmp_path)
        cache_root = tmp_path / "cache_root"
        sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))
        from lib.statusline_cache import _workspace_digest

        legacy = cache_root / _workspace_digest(str(ws_root)) / "statusline.json"
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_text(json.dumps({"version": 1, "legacy": "probe-39-legacy"}))

        run_hook(
            SCRIPT,
            payload={"hook_event_name": "SessionStart", "session_id": "sess-1"},
            env={
                "IVY_WORKSPACE_ROOT": str(ws_root),
                "PANTHER_IVY_STATUSLINE_CACHE_ROOT": str(cache_root),
            },
            cwd=tmp_path,
        )

        assert legacy.is_file(), "the legacy file was moved; the migration still runs"
        assert "probe-39-legacy" in legacy.read_text()


class TestAFirstSetIsMirroredBeforeItsStampLands:
    """Hook-review ticket 44: the mirror must not wait on the session stamp.

    ``record/workflow-session.py`` stamps ``session_id`` onto the flag a
    ``set`` just wrote, and this hook mirrors on the SAME PostToolUse event --
    in parallel, so either may run first. The engine rewrites the whole flag
    on a ``set`` and drops the stamp, so when this hook wins the race the new
    flag carries no ``session_id`` yet, and "this session's own flag" finds
    nothing. The mirror then fell back to the active group's flag (a peer's) or,
    with two flags and no group match, to none. The ``set`` itself names the
    protocol it wrote; that is the flag to mirror.
    """

    _PAYLOAD = {
        "hook_event_name": "PostToolUse",
        "session_id": "sess-me",
        "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
        "tool_input": {
            "action": "set",
            "protocol": "quic",
            "workflow": "refine",
            "phase": "init",
        },
    }

    @staticmethod
    def _flag(ws_root: Path, protocol: str, workflow: str, session_id: str | None):
        state_dir = ws_root / "protocol-testing" / protocol / ".panther-ivy"
        state_dir.mkdir(parents=True, exist_ok=True)
        body = {
            "workflow": workflow,
            "phase": "init",
            "started": "2026-09-29T10:00:00+00:00",
        }
        if session_id is not None:
            body["session_id"] = session_id
        with (state_dir / "active-workflow").open("w") as fh:
            yaml.safe_dump(body, fh)

    def _run(self, run_hook, tmp_path, env_for, payload, *, peer_session, active_group):
        ws_root, cache_path = _setup_workspace(tmp_path, workflow_value=None)
        # A peer's outstanding flag in bgp, stamped with its own session...
        self._flag(ws_root, "bgp", "build", peer_session)
        # ...and the flag this session's `set` just wrote, before its stamp.
        self._flag(ws_root, "quic", "refine", None)
        if active_group is not None:
            write_selection(ws_root, payload["session_id"], active_group)
        run_hook(SCRIPT, payload=payload, env=env_for(ws_root, cache_path))
        return _read_cache(cache_path).get("workflow")

    @pytest.mark.parametrize(
        "active_group", ["bgp", None], ids=["peer-group", "default"]
    )
    def test_the_set_protocol_is_mirrored(
        self, run_hook, tmp_path: Path, env_for, active_group
    ):
        mirrored = self._run(
            run_hook,
            tmp_path,
            env_for,
            self._PAYLOAD,
            peer_session="sess-peer",
            active_group=active_group,
        )
        assert mirrored is not None, "the new workflow was not mirrored at all"
        assert mirrored["name"] == "refine", mirrored

    def test_a_named_home_holding_a_peers_stamp_is_not_preferred(
        self, run_hook, tmp_path: Path, env_for
    ):
        """A ``set`` the engine refused leaves the named home as it was. If a
        peer's stamped flag is what it holds, the call's protocol proves
        nothing about it, and today's rule decides.
        """
        payload = dict(
            self._PAYLOAD, tool_input=dict(self._PAYLOAD["tool_input"], protocol="bgp")
        )
        mirrored = self._run(
            run_hook,
            tmp_path,
            env_for,
            payload,
            peer_session="sess-peer",
            active_group=None,
        )
        # Two flags, no group match, neither this session's: no mirror.
        assert mirrored is None, mirrored
