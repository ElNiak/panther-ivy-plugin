"""Each statusline-writing hook reports the write it made, from its outcome.

Statusline Repair map, ticket 12 (sites 1 and 5). A hook says ``recorded <x>
to <path>`` only when the library's :class:`WriteOutcome` says the write
landed, and names the file the library targeted rather than one it computed
for itself; otherwise ``<x> not recorded (<reason>)``. When the write rebuilt
an unreadable cache (ticket 06 Q2/Q7) the line gains ``; replaced unreadable
cache at <path>, N section(s) lost`` — or ``…, its contents lost`` when the old
file was unparseable and its sections cannot be counted.

The library itself is pinned in ``test_statusline_write_outcome.py``;
``workspace/change-notify.py`` (site 2) in ``test_notify_workspace_change.py``.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from tests._hook_run import run_hook_script
from tests._shared_helpers import hook_line as _body
from tests._statusline_files import current_test_file, door, group_file, session_file

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from lib.side_state import INDEXING_DENY, side_state  # noqa: E402

HEALTH = SCRIPTS / "mcp" / "health.py"
INDEXING_WAIT = SCRIPTS / "mcp" / "indexing-wait.py"
INDEXING_READY = SCRIPTS / "mcp" / "indexing-ready.py"
DETECT = SCRIPTS / "workspace" / "detect.py"
SYNC = SCRIPTS / "statusline" / "sync.py"
ANNOTATION = SCRIPTS / "render" / "workflow-aware-annotation.py"
RENDERER = PLUGIN_ROOT / "scripts" / "statusline" / "main.sh"

UNPARSEABLE = "not json"
# Another version's object: rebuilt, and its two sections counted as lost.
OTHER_VERSION = json.dumps(
    {"version": 2, "mcp": {"status": "up"}, "lsp": {"status": "ready"}}
)


@pytest.fixture
def ws(tmp_path: Path) -> Path:
    root = tmp_path / "panther_ivy"
    (root / "protocol-testing").mkdir(parents=True)
    return root


@pytest.fixture
def read_only() -> Callable[[Path], None]:
    """Make a directory unwritable for the test, and writable again after it."""
    locked: list[Path] = []

    def _lock(directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        os.chmod(directory, 0o500)
        locked.append(directory)

    yield _lock
    for directory in locked:
        os.chmod(directory, 0o700)


@pytest.fixture
def unwritable_lock() -> Callable[[Path], None]:
    """Make one statusline file's sibling lock unwritable, so its write fails.

    A session's statusline files share their Session folder with the session's
    records, so the folder itself cannot be made read-only without failing those
    writers first. The library opens ``<file>.lock`` before anything else, so a
    lock it cannot open fails the write alone, with ``PermissionError``.
    """

    def _deny(path: Path) -> None:
        lock = path.with_suffix(path.suffix + ".lock")
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.touch()
        os.chmod(lock, 0o400)

    return _deny


def _default_file(ws: Path) -> Path:
    return group_file(ws)


def _session_file(ws: Path, session: str) -> Path:
    """The session's own file, in its Session folder, where ``mcp`` and ``lsp`` live."""
    return session_file(ws, session)


def _seed(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)


def _run(script: Path, payload: dict, env: dict[str, str], cwd: Path) -> dict:
    env = {"CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT), **env}
    return run_hook_script(script, payload, env=env, cwd=cwd, timeout=60)


# ---------------------------------------------------------------------------
# mcp/health.py
# ---------------------------------------------------------------------------


class TestHealth:
    """No PID file, no port file, no log of this session: Tier 1 and 2 are
    inconclusive, so the hook records ``unknown`` (ticket 10 Q3, landed by 19)
    without consulting ``ps``, in this session's own file (Q9).
    """

    UNKNOWN = (
        "[ivy-health] liveness unknown (no PID file or port file of this "
        "session's server)"
    )

    def _run(self, tmp_path: Path, ws: Path | None, session: str) -> str:
        env = {
            # The engine's runtime directory, where this workspace's port file would be: empty.
            "IVY_LSP_RUNTIME_DIR": str(tmp_path / "run"),
            # An empty override is no override: the walk from a marker-less
            # cwd then finds no workspace.
            "IVY_WORKSPACE_ROOT": str(ws) if ws is not None else "",
        }
        cwd = tmp_path / "cwd"
        cwd.mkdir(exist_ok=True)
        payload = {"session_id": session, "hook_event_name": "PreToolUse"}
        return _run(HEALTH, payload, env, cwd).get("systemMessage", "")

    def test_a_landed_write_names_the_session_file(self, tmp_path: Path, ws: Path):
        msg = self._run(tmp_path, ws, "health-ok")

        path = _session_file(ws, "health-ok")
        assert msg == f"{self.UNKNOWN}; recorded mcp status to {path}"
        assert json.loads(path.read_text())["mcp"]["status"] == "unknown"
        assert not _default_file(ws).exists()

    def test_no_workspace_root_is_named_on_the_line(self, tmp_path: Path):
        """Statusline Repair ticket 18's P1: one reason, the glossary's Workspace root."""
        msg = self._run(tmp_path, None, "health-nows")

        assert msg == f"{self.UNKNOWN}; mcp status not recorded (no workspace root)"

    def test_a_failed_write_is_not_claimed(
        self, tmp_path: Path, ws: Path, unwritable_lock
    ):
        unwritable_lock(_session_file(ws, "health-ro"))

        msg = self._run(tmp_path, ws, "health-ro")

        assert msg == (
            f"{self.UNKNOWN}; mcp status not recorded (write failed: PermissionError)"
        )

    def test_an_unparseable_cache_is_named(self, tmp_path: Path, ws: Path):
        path = _session_file(ws, "health-corrupt")
        _seed(path, UNPARSEABLE)

        msg = self._run(tmp_path, ws, "health-corrupt")

        assert msg == (
            f"{self.UNKNOWN}; recorded mcp status to {path}; "
            f"replaced unreadable cache at {path}, its contents lost"
        )

    def test_another_versions_cache_counts_what_it_lost(self, tmp_path: Path, ws: Path):
        path = _session_file(ws, "health-v2")
        _seed(path, OTHER_VERSION)

        msg = self._run(tmp_path, ws, "health-v2")

        assert msg.endswith(f"; replaced unreadable cache at {path}, 2 section(s) lost")

    def test_a_payload_naming_no_session_is_not_judged_and_writes_nothing(
        self, tmp_path: Path, ws: Path
    ):
        """Statusline Repair ticket 20: no session, no server of its own -- the call is allowed,
        the breaker untouched, nothing recorded, and the line says so on the hook's marker.
        """
        env = {
            "IVY_LSP_RUNTIME_DIR": str(tmp_path / "run"),
            "IVY_WORKSPACE_ROOT": str(ws),
        }
        cwd = tmp_path / "cwd"
        cwd.mkdir(exist_ok=True)
        out = _run(HEALTH, {"hook_event_name": "PreToolUse"}, env, cwd)

        assert "permissionDecision" not in json.dumps(out), out
        # `_body` drops the outcome record's own `WARN: … not written` lead, which every
        # sessionless run carries (hook-review ticket 44).
        assert _body(out["systemMessage"]) == (
            "[ivy-health] liveness not judged: the hook input names no session — allowing"
        )
        assert not _default_file(ws).exists()
        assert not (_default_file(ws).parent.parent / "sessions").exists()


# ---------------------------------------------------------------------------
# mcp/indexing-wait.py -- driven in-process through main(), its own waits on a
# clock that moves only when the hook sleeps, so nothing waits for real.
# ---------------------------------------------------------------------------


def _load_indexing_wait(name: str):
    spec = importlib.util.spec_from_file_location(name, INDEXING_WAIT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_indexing_wait_on_a_fake_clock(monkeypatch: pytest.MonkeyPatch):
    """Load the startup wait on a clock that moves only when it sleeps, and return it.

    The hook reads its start from ``time.monotonic()`` as it loads, so the standard library's clock
    is the fake one for that load alone. The hook is loaded once on the real clock first: that puts
    every library it imports in ``sys.modules``, so none of them binds the fake clock at its own
    import and keeps it after this test.
    """
    now = [1000.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    def monotonic() -> float:
        return now[0]

    _load_indexing_wait("t12_indexing_wait_imports")
    with monkeypatch.context() as patch:
        patch.setattr(time, "monotonic", monotonic)
        patch.setattr(time, "sleep", sleep)
        mod = _load_indexing_wait("t12_indexing_wait")
    monkeypatch.setattr(mod, "time", SimpleNamespace(monotonic=monotonic, sleep=sleep))
    return mod


class TestIndexingWait:
    @pytest.fixture(autouse=True)
    def _this_sessions_log(self, server_evidence_seeds):
        """A log of this session's server, so the skip guard lets control reach the write."""
        server_evidence_seeds.log("iw", os.getpid(), "[MCP-READY] x\n")
        self.seeds = server_evidence_seeds

    def _main(self, tmp_path, monkeypatch, capsys, ws: Path, *, indexed: bool = True):
        """Run the hook on this session's server, whose tools are registered and model not warm.

        With ``indexed``, this session's LSP log says ``Indexed 3 files``, which ends the wait: the
        server is ready, and its model stays ``starting``. Without it the wait runs to its deadline.
        """
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(ws))
        if indexed:
            self.seeds.log("iw", os.getpid(), "x INFO: Indexed 3 files\n", mode="lsp")
        mod = _load_indexing_wait_on_a_fake_clock(monkeypatch)
        monkeypatch.setattr(mod, "read_stdin", lambda: {"source": "startup", "session_id": "iw"})
        monkeypatch.setattr(
            importlib.import_module("lib.hook_utils.session"), "pid_state", lambda pid: "alive"
        )
        mod.main()
        return _body(json.loads(capsys.readouterr().out.strip())["systemMessage"])

    def test_one_write_carries_every_section(self, tmp_path, monkeypatch, capsys, ws):
        msg = self._main(tmp_path, monkeypatch, capsys, ws)

        path = _session_file(ws, 'iw')
        assert msg.endswith(f"; recorded mcp+lsp+model status to {path}"), msg
        cache = json.loads(path.read_text())
        assert cache["mcp"]["status"] == "up"
        assert cache["lsp"]["status"] == "ready"
        # The MCP log is read and shows no pre-warm yet (Statusline Repair ticket 52).
        assert cache["model"]["status"] == "starting"

    def test_an_lsp_with_no_status_writes_no_lsp(self, tmp_path, monkeypatch, capsys, ws):
        # A log that reads ``starting`` (no ``Indexed`` line, no progress) is not recorded at
        # SessionStart; with no LSP log at all the run records ``not started`` (Statusline Repair 61).
        self.seeds.log("iw", os.getpid(), "x INFO: booting\n", mode="lsp")
        msg = self._main(tmp_path, monkeypatch, capsys, ws, indexed=False)

        assert msg.endswith(f"; recorded mcp+model status to {_session_file(ws, 'iw')}"), msg
        assert "lsp" not in json.loads(_session_file(ws, 'iw').read_text())

    def test_a_failed_write_is_not_claimed(
        self, tmp_path, monkeypatch, capsys, ws, unwritable_lock
    ):
        unwritable_lock(_session_file(ws, "iw"))

        msg = self._main(tmp_path, monkeypatch, capsys, ws)

        assert msg.endswith(
            "; mcp+lsp+model status not recorded (write failed: PermissionError)"
        ), msg

    def test_a_rebuild_is_named(self, tmp_path, monkeypatch, capsys, ws):
        """Since Statusline Repair ticket 48 the start-time reset is the first writer to meet an
        unreadable session file, so the rebuild is named by its clause, ahead of the final write's
        T1 clause; it was named after it until then.
        """
        path = _session_file(ws, 'iw')
        _seed(path, OTHER_VERSION)

        msg = self._main(tmp_path, monkeypatch, capsys, ws)

        assert msg.endswith(
            f"; replaced unreadable cache at {path}, 2 section(s) lost; "
            f"recorded mcp+lsp+model status to {path}"
        ), msg


# ---------------------------------------------------------------------------
# mcp/indexing-ready.py -- exempt from the T1 lint; only a rebuild is added.
# ---------------------------------------------------------------------------


class TestIndexingReady:
    @pytest.fixture(autouse=True)
    def _seeds(self, server_evidence_seeds):
        self.seeds = server_evidence_seeds

    def _hook(self, tmp_path: Path, ws: Path, session: str) -> str:
        env = {
            "IVY_WORKSPACE_ROOT": str(ws),
        }
        payload = {"session_id": session, "hook_event_name": "PreToolUse"}
        return _run(INDEXING_READY, payload, env, tmp_path).get("systemMessage", "")

    def _run(self, tmp_path: Path, ws: Path, session: str) -> str:
        # This session's LSP log, owned by the test process: alive to a real `ps`,
        # undetermined (and so trusted) to a sandboxed one.
        self.seeds.log(session, os.getpid(), "INFO Indexed 5 files in 0.1s\n", mode="lsp")
        return self._hook(tmp_path, ws, session)

    def _run_not_ready(self, tmp_path: Path, ws: Path, session: str) -> str:
        """This session's MCP server starting and its LSP log fresh but not indexed.

        That is the counted deny, or the six-denial escape once the session's deny
        count is past the threshold. Both lines carry model context, so the line is
        returned through :func:`_body`. The seeded workspace has no ``.ivy-index/``,
        so the offline-index signal cannot allow the call.
        """
        self.seeds.log(session, os.getpid(), "Starting ivy-lsp MCP server (workspace: x)\n")
        self.seeds.log(session, os.getpid(), "INFO indexing...\n", mode="lsp")
        return _body(self._hook(tmp_path, ws, session))

    def test_the_ready_line_is_unchanged(self, tmp_path: Path, ws: Path):
        msg = self._run(tmp_path, ws, "ready-ok")

        assert msg == "[ivy-ready] LSP Phase 1 indexing finished"
        path = _session_file(ws, "ready-ok")
        assert json.loads(path.read_text())["lsp"]["status"] == "ready"
        assert not _default_file(ws).exists()

    def test_a_rebuild_is_named(self, tmp_path: Path, ws: Path):
        path = _session_file(ws, "ready-corrupt")
        _seed(path, UNPARSEABLE)

        msg = self._run(tmp_path, ws, "ready-corrupt")

        assert msg == (
            "[ivy-ready] LSP Phase 1 indexing finished; "
            f"replaced unreadable cache at {path}, its contents lost"
        )

    # The deny and the escape (Statusline Repair ticket 38, from 30's census): the
    # two deny-path sites whose lines no test pinned.

    def test_the_deny_line_is_pinned(self, tmp_path: Path, ws: Path):
        msg = self._run_not_ready(tmp_path, ws, "deny-ok")

        assert msg == "[ivy-indexing] not ready (attempt 1/6)"
        path = _session_file(ws, "deny-ok")
        assert json.loads(path.read_text())["lsp"]["status"] == "indexing"
        assert not _default_file(ws).exists()

    def test_a_deny_names_a_rebuild(self, tmp_path: Path, ws: Path):
        path = _session_file(ws, "deny-corrupt")
        _seed(path, UNPARSEABLE)

        msg = self._run_not_ready(tmp_path, ws, "deny-corrupt")

        assert msg == (
            "[ivy-indexing] not ready (attempt 1/6); "
            f"replaced unreadable cache at {path}, its contents lost"
        )

    def test_the_escape_names_a_rebuild(self, tmp_path: Path, ws: Path):
        """The hook's own increment takes the count from 6 to 7, past the threshold.

        Two exact anchors rather than ``==``: the line embeds ``(~<age>s)``, the
        seeded LSP log's age read inside the subprocess, which no mtime offset makes
        stable across a spawn. The age is the only token left unpinned.
        """
        side_state({"session_id": "escape-corrupt"}).increment(INDEXING_DENY, by=6)
        path = _session_file(ws, "escape-corrupt")
        _seed(path, UNPARSEABLE)

        msg = self._run_not_ready(tmp_path, ws, "escape-corrupt")

        assert msg.startswith("[ivy-indexing] allowing after 7 denials (~"), msg
        assert msg.endswith(
            f"s); replaced unreadable cache at {path}, its contents lost"
        ), msg
        assert re.fullmatch(r"\d+", msg.split("(~", 1)[1].split("s)", 1)[0]), msg


# ---------------------------------------------------------------------------
# workspace/detect.py -- only a rebuild is added to its status line.
# ---------------------------------------------------------------------------


class TestDetect:
    def _run(self, tmp_path: Path, ws: Path, session: str) -> str:
        # The observability root is the suite's redirected one, which the
        # session file is read back from.
        env = {
            "IVY_WORKSPACE_ROOT": str(ws),
            "CLAUDE_ENV_FILE": "",
        }
        payload = {"session_id": session, "hook_event_name": "SessionStart", "source": "startup"}
        return _body(_run(DETECT, payload, env, tmp_path).get("systemMessage", ""))

    def test_the_status_line_carries_no_clause_on_a_plain_write(self, tmp_path, ws):
        """No log and no PID file of this session: no hard evidence, so no ``mcp``
        (Statusline Repair ticket 19, plan-time ruling P1; it wrote ``down``).
        """
        msg = self._run(tmp_path, ws, "detect-ok")

        assert "replaced unreadable cache" not in msg, msg
        assert "not recorded" not in msg, msg
        # The shared cache is the per-protocol writers' alone.
        assert not _default_file(ws).exists()
        # The session's file holds its selection alone: no server section.
        session = json.loads(_session_file(ws, "detect-ok").read_text())
        assert "mcp" not in session
        assert session["selection"] == {"group": "", "set_by": "starting_workspace"}

    def test_a_launching_server_seeds_a_provisional_starting(
        self, tmp_path, ws, server_evidence_seeds
    ):
        """This session's PID file and no log yet: ``starting``, marked provisional, in
        this session's file (ticket 10 Q2/Q7 and Q9, landed by 19).
        """
        server_evidence_seeds.pid("detect-launching", 4242)

        self._run(tmp_path, ws, "detect-launching")

        mcp = json.loads(_session_file(ws, "detect-launching").read_text())["mcp"]
        assert mcp["status"] == "starting"
        assert mcp["provisional"] is True
        assert not _default_file(ws).exists()

    def test_a_provisional_seed_never_replaces_a_final_verdict(
        self, tmp_path, ws, server_evidence_seeds
    ):
        """A SessionStart that re-fires (``compact``) after the final verdict keeps it."""
        server_evidence_seeds.pid("detect-final", 4242)
        door(ws, "detect-final").write({"mcp": {"status": "up"}})

        self._run(tmp_path, ws, "detect-final")

        mcp = json.loads(_session_file(ws, "detect-final").read_text())["mcp"]
        assert mcp["status"] == "up"
        assert "provisional" not in mcp

    def test_a_rebuild_is_named(self, tmp_path, ws):
        path = _session_file(ws, "detect-v2")
        _seed(path, OTHER_VERSION)

        msg = self._run(tmp_path, ws, "detect-v2")

        assert f"; replaced unreadable cache at {path}, 2 section(s) lost" in msg, msg


@pytest.mark.skipif(shutil.which("jq") is None, reason="the renderer needs jq")
class TestTheBarAfterSessionStart:
    """The bars that show SessionStart writes only the session's own file.

    Each runs two SessionStart hooks, ``detect.py`` and then ``sync.py``, then the
    renderer, with no workspace selected and no workflow active.
    """

    INITIALIZING = "🐍 [ivy: initializing]"

    def _start(self, tmp_path: Path, ws: Path, session: str | None) -> None:
        payload = {"hook_event_name": "SessionStart", "source": "startup"}
        if session is not None:
            payload["session_id"] = session
        for hook in (DETECT, SYNC):
            _run(hook, payload, self._env(ws), tmp_path)

    def _env(self, ws: Path) -> dict[str, str]:
        return {
            "IVY_WORKSPACE_ROOT": str(ws),
            "IVY_STARTING_WORKSPACE": "",
            "CLAUDE_ENV_FILE": "",
        }

    def _bar(self, ws: Path, session: str | None) -> str:
        stdin: dict = {"workspace": {"current_dir": str(ws)}}
        if session is not None:
            stdin["session_id"] = session
        env = {
            **os.environ,
            **self._env(ws),
            "NO_COLOR": "1",
            "PANTHER_IVY_STATUSLINE_MODE": "ivy-only",
        }
        proc = subprocess.run(
            ["bash", str(RENDERER)],
            input=json.dumps(stdin),
            capture_output=True,
            text=True,
            timeout=60,
            cwd=str(ws),
            env=env,
        )
        assert proc.returncode == 0, proc.stderr
        return re.sub(r"\x1b\[[0-9;]*m", "", proc.stdout).strip()

    def test_an_ordinary_session_has_a_bar_at_once(self, tmp_path, ws):
        self._start(tmp_path, ws, "bar-plain")

        assert self._bar(ws, "bar-plain") == (
            "wf:— · S:lain · lsp:? · mcp:? · model:?"
        )

    def test_a_session_with_no_id_reads_initializing(self, tmp_path, ws):
        self._start(tmp_path, ws, None)

        assert self._bar(ws, None) == self.INITIALIZING

    def test_a_session_whose_file_cannot_be_written_reads_initializing(
        self, tmp_path, ws, unwritable_lock
    ):
        unwritable_lock(_session_file(ws, "bar-denied"))

        self._start(tmp_path, ws, "bar-denied")

        assert self._bar(ws, "bar-denied") == self.INITIALIZING

    def test_a_damaged_default_file_keeps_its_token_until_the_next_write(
        self, tmp_path, ws
    ):
        _seed(_default_file(ws), UNPARSEABLE)

        self._start(tmp_path, ws, "bar-damaged")

        assert _default_file(ws).read_text() == UNPARSEABLE
        assert "[ivy: cache error]" in self._bar(ws, "bar-damaged")
        door(ws).write({"workflow": {"name": "build", "phase": "init"}})
        assert "wf:build:init" in self._bar(ws, "bar-damaged")


# ---------------------------------------------------------------------------
# statusline/sync.py -- three lines claim a write; the resync line reports a rebuild.
# ---------------------------------------------------------------------------


class TestSync:
    SESSION = "sync-outcome-test"

    def _workspace(self, tmp_path: Path, workflow: str | None) -> tuple[Path, Path]:
        root = tmp_path / "panther_ivy"
        state = root / "protocol-testing" / "bgp" / ".panther-ivy"
        state.mkdir(parents=True)
        if workflow is not None:
            (state / "active-workflow").write_text(
                yaml.safe_dump(
                    {"workflow": workflow, "phase": "init", "started": "2026-09-30T00:00:00+00:00"}
                )
            )
        cache = tmp_path / "cache_root" / "ws" / "statusline.json"
        cache.parent.mkdir(parents=True)
        return root, cache

    def _run(self, tmp_path: Path, root: Path, cache: Path) -> str:
        env = {
            "IVY_WORKSPACE_ROOT": str(root),
            "PANTHER_IVY_STATUSLINE_CACHE_PATH": str(cache),
        }
        payload = {"hook_event_name": "SessionStart", "session_id": self.SESSION}
        return _body(_run(SYNC, payload, env, tmp_path).get("systemMessage", ""))

    def test_a_seed_is_claimed_when_it_lands(self, tmp_path):
        root, cache = self._workspace(tmp_path, "build")

        msg = self._run(tmp_path, root, cache)

        assert msg == f"[ivy-statusline] workflow: build (was: <none>) seeded in {cache}"

    def test_a_failed_seed_is_not_claimed(self, tmp_path, read_only):
        root, cache = self._workspace(tmp_path, "build")
        read_only(cache.parent)

        msg = self._run(tmp_path, root, cache)

        assert msg == (
            "[ivy-statusline] workflow: build (was: <none>) not seeded "
            "(write failed: PermissionError)"
        )

    def test_a_clear_is_claimed_when_it_lands(self, tmp_path):
        root, cache = self._workspace(tmp_path, None)
        cache.write_text(json.dumps({"version": 1, "workflow": {"name": "refine"}}))

        msg = self._run(tmp_path, root, cache)

        assert msg == f"[ivy-statusline] workflow: <none> (was: refine) cleared in {cache}"

    def test_a_failed_clear_is_not_claimed(self, tmp_path, read_only):
        root, cache = self._workspace(tmp_path, None)
        cache.write_text(json.dumps({"version": 1, "workflow": {"name": "refine"}}))
        read_only(cache.parent)

        msg = self._run(tmp_path, root, cache)

        assert msg == (
            "[ivy-statusline] workflow: <none> (was: refine) not cleared "
            "(write failed: PermissionError)"
        )

    def test_a_clear_of_another_versions_cache_names_the_rebuild(self, tmp_path):
        root, cache = self._workspace(tmp_path, None)
        cache.write_text(json.dumps({"version": 2, "workflow": {"name": "refine"}}))

        msg = self._run(tmp_path, root, cache)

        assert msg == (
            f"[ivy-statusline] workflow: <none> (was: refine) cleared in {cache}; "
            f"replaced unreadable cache at {cache}, 1 section(s) lost"
        )

    def test_a_non_canonical_clear_is_claimed_when_it_lands(self, tmp_path):
        root, cache = self._workspace(tmp_path, "workflow-verify")
        cache.write_text(json.dumps({"version": 1, "workflow": {"name": "verify"}}))

        msg = self._run(tmp_path, root, cache)

        assert msg == (
            "[ivy-statusline] non-canonical workflow 'workflow-verify' detected; "
            f"cleared cache section in {cache}"
        )

    def test_a_failed_non_canonical_clear_is_not_claimed(self, tmp_path, read_only):
        root, cache = self._workspace(tmp_path, "workflow-verify")
        cache.write_text(json.dumps({"version": 1, "workflow": {"name": "verify"}}))
        read_only(cache.parent)

        msg = self._run(tmp_path, root, cache)

        assert msg == (
            "[ivy-statusline] non-canonical workflow 'workflow-verify' detected; "
            "cache section not cleared (write failed: PermissionError)"
        )

    def test_a_resync_over_another_versions_cache_names_the_rebuild(self, tmp_path):
        root, cache = self._workspace(tmp_path, "build")
        cache.write_text(
            json.dumps({"version": 2, "workflow": {"name": "refine"}, "mcp": {"status": "up"}})
        )

        msg = self._run(tmp_path, root, cache)

        assert msg == (
            "[ivy-statusline] workflow: build (was: refine); "
            f"replaced unreadable cache at {cache}, 2 section(s) lost"
        )

    def test_a_failed_resync_is_not_claimed(self, tmp_path, read_only):
        root, cache = self._workspace(tmp_path, "build")
        cache.write_text(json.dumps({"version": 1, "workflow": {"name": "refine"}}))
        read_only(cache.parent)

        msg = self._run(tmp_path, root, cache)

        assert msg == (
            "[ivy-statusline] workflow: build (was: refine) not recorded "
            "(write failed: PermissionError)"
        )


# ---------------------------------------------------------------------------
# render/workflow-aware-annotation.py -- the per-session write, its one home.
# ---------------------------------------------------------------------------


class TestAnnotation:
    SESSION = "annotation-outcome-42"

    def _run(self, tmp_path: Path, ws: Path, payload_session: str | None) -> str:
        ivy = ws / "protocol-testing" / "model.ivy"
        ivy.write_text("#lang ivy1.7\n")
        payload: dict = {"tool_name": "Write", "tool_input": {"file_path": str(ivy)}}
        if payload_session is not None:
            payload["session_id"] = payload_session
        env = {
            "IVY_WORKSPACE_ROOT": str(ws),
            "IVY_SESSION_ID": self.SESSION,
            "TMPDIR": str(tmp_path),
        }
        return _body(_run(ANNOTATION, payload, env, tmp_path).get("systemMessage", ""))

    def _current_test(self, ws: Path) -> Path:
        return current_test_file(ws, self.SESSION)

    def test_the_per_session_write_names_the_file_the_library_wrote(self, tmp_path, ws):
        msg = self._run(tmp_path, ws, self.SESSION)

        assert msg.startswith(
            f"[ivy-state] recorded test_file model.ivy to {self._current_test(ws)}"
        ), msg

    def test_a_failed_per_session_write_is_not_claimed(
        self, tmp_path, ws, unwritable_lock
    ):
        unwritable_lock(self._current_test(ws))

        msg = self._run(tmp_path, ws, self.SESSION)

        assert msg.startswith(
            "[ivy-state] test_file model.ivy not recorded (write failed: PermissionError)"
        ), msg

    def test_a_per_session_rebuild_is_named(self, tmp_path, ws):
        current_test = self._current_test(ws)
        _seed(current_test, UNPARSEABLE)

        msg = self._run(tmp_path, ws, self.SESSION)

        assert msg.startswith(
            f"[ivy-state] recorded test_file model.ivy to {current_test}; "
            f"replaced unreadable cache at {current_test}, its contents lost"
        ), msg

    def test_a_payload_naming_no_session_writes_no_cache_file(self, tmp_path, ws):
        path = _default_file(ws)
        body = json.dumps({"workflow": {"name": "refine"}})
        _seed(path, body)

        msg = self._run(tmp_path, ws, None)

        assert msg == (
            "[ivy-state] test_file model.ivy not recorded "
            "(the hook input names no session)"
        )
        assert path.read_text() == body
        assert not self._current_test(ws).exists()
