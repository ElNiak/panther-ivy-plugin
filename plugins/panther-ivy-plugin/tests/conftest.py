"""Fixtures for panther-ivy-plugin integration tests."""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest


# Root of the panther-ivy-plugin Claude Code plugin
PLUGIN_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def plugin_root() -> Path:
    """Path to the panther-ivy-plugin plugin root directory."""
    return PLUGIN_ROOT


@pytest.fixture
def ivy_lsp_root() -> Path:
    """Path to the plugin root containing .lsp.json (unified plugin)."""
    return PLUGIN_ROOT


@pytest.fixture
def hook_scripts_dir() -> Path:
    """Path to the hooks/scripts/ directory containing hook shell scripts."""
    scripts_dir = PLUGIN_ROOT / "hooks" / "scripts"
    assert scripts_dir.is_dir(), f"Hook scripts directory not found at {scripts_dir}"
    return scripts_dir


@pytest.fixture
def has_python3() -> bool:
    """Whether python3 is available on PATH (required by hook scripts)."""
    return shutil.which("python3") is not None


@pytest.fixture
def run_hook():
    """Subprocess-invoke a hook script with JSON stdin and return parsed stdout.

    Consolidates the per-file ``_run`` / ``_run_hook`` helpers across
    ``test_track_skill_invocation.py``, ``test_post_edit_python_format.py``,
    ``test_check_hook_paths.py``, and ``test_hooks.py``. New tests should
    prefer this fixture; the per-file helpers stay until a follow-up sweep.

    Args via the returned callable:
        script: Path to the hook script.
        payload: JSON-serializable dict piped to stdin (defaults to ``{}``).
        env: Optional dict merged into the subprocess environment;
            ``CLAUDE_PLUGIN_ROOT`` is set to ``PLUGIN_ROOT`` if unset.
        cwd: Optional working directory.
        timeout: Subprocess timeout in seconds (default 20).

    Returns:
        Parsed JSON envelope from stdout, or ``{}`` when the hook produced
        empty output.
    """
    def _run_hook(
        script,
        payload: dict | None = None,
        *,
        env: dict | None = None,
        cwd=None,
        timeout: int = 20,
    ) -> dict:
        full_env = os.environ.copy()
        full_env.setdefault("CLAUDE_PLUGIN_ROOT", str(PLUGIN_ROOT))
        if env:
            full_env.update(env)
        proc = subprocess.run(
            [sys.executable, str(script)],
            input=json.dumps(payload or {}),
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=str(cwd) if cwd else None,
            env=full_env,
        )
        assert proc.returncode == 0, (
            f"hook exited {proc.returncode}: stderr={proc.stderr!r}"
        )
        return json.loads(proc.stdout) if proc.stdout.strip() else {}

    return _run_hook


POSTTOOLUSE_FIXTURES = PLUGIN_ROOT / "tests" / "fixtures" / "posttooluse"

# Byte-for-byte the trailer `ivy_lsp/mcp/tools/__init__.py::_truncate_if_needed`
# appends. It is pinned against the real function by
# `tests/test_rendered_result_roundtrip.py`, which drives the server's own
# truncation rather than reproducing it.
_TRUNCATION_TRAILER = (
    "\n\n---\n*Truncated at {at} chars. "
    "Use more specific parameters to narrow results.*"
)


class PostToolUseSeeds:
    """Build PostToolUse hook stdin out of the frozen ivy-lsp replies.

    Every ivy-tools seed in this suite is derived from a file under
    ``tests/fixtures/posttooluse/`` rather than hand-typed, because the
    reply a hook receives is the server's output and a typed approximation
    of it proves nothing (the whole B3 defect was consumers written against
    an imagined shape). Each fixture holds the reply the engine rendered for
    its ``_result`` dict.
    Mutating variants -- a key removed, a truncated body -- rebuild the
    reply header from the edited dict with the vendored writer, the one the
    engine uses, and keep the fixture's body.
    """

    def payload(self, name: str) -> dict:
        """Return one frozen PostToolUse stdin payload.

        Args:
            name: Fixture stem, e.g. ``"ivy_verify_pass"``.

        Returns:
            The parsed transcript JSON, including ``tool_name`` (the FULL
            MCP name) and ``tool_response``, the reply as one text block.
            Pass it to a hook verbatim.
        """
        path = POSTTOOLUSE_FIXTURES / f"{name}.transcript.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def text(self, name: str) -> str:
        """Return the server's reply for a fixture: its header, then its body."""
        return self.payload(name)["tool_response"][0]["text"]

    def result(self, name: str, **changes) -> dict:
        """Return the result dict a fixture's reply was rendered from, edited.

        Args:
            name: Fixture stem.
            **changes: Keys to set. A value of ``None`` deletes the key
                instead of setting it to null.
        """
        result = dict(self.payload(name)["_result"])
        for key, value in changes.items():
            if value is None:
                result.pop(key, None)
            else:
                result[key] = value
        return result

    def blocks(self, text: str) -> list:
        """Wrap a reply the way the MCP runtime delivers it."""
        return [{"type": "text", "text": text}]

    def reply(self, name: str, **changes) -> str:
        """Return a fixture's reply with its header rebuilt from the edited dict.

        Args:
            name: Fixture stem.
            **changes: Keys to set on the fixture's ``_result``. ``None``
                deletes a key.

        Returns:
            The header the engine writes for the edited dict, then the
            fixture's own body.
        """
        from tests._reply import reply_text

        body = self.text(name).split("\n\n", 1)[1]
        return reply_text(self.result(name, **changes), body)

    def truncate(self, text: str, at: int) -> str:
        """Cut a reply's body at ``at`` chars and append the server's own trailer.

        The server cuts the body only (``_truncate_if_needed`` runs before the
        reply header is put on), so the header stays whole.
        """
        header, body = text.split("\n\n", 1)
        return header + "\n\n" + body[:at] + _TRUNCATION_TRAILER.format(at=at)

    def timeout_render(self, message: str, tool: str) -> str:
        """Return the reply ``_error_result`` sends for a call that timed out.

        The header reads INCOMPLETE ``timeout``, and the body is
        ``format_error``'s two lines, because ivy-lsp has two timeout paths and
        only one of them says so in the message: the call timeout reads "Tool
        timed out after Ns", while the queue timeout reads "Tool queued too
        long ..." and is identifiable only by the appended note. Both shapes
        are pinned against the real ``format_error`` by
        ``test_both_ivy_lsp_timeout_paths_render_the_note_line`` in
        ``tests/test_rendered_result_roundtrip.py``.
        """
        from tests._reply import reply_text  # puts hooks/scripts on sys.path

        from lib.outcome_contract import INCOMPLETE, make

        result = {
            "success": False,
            "tool": tool,
            "message": message,
            "timeout": True,
            "outcome": make(tool, INCOMPLETE, reason="timeout", detail=message, partial=True),
        }
        body = f"**Error** -- {message}\n\nTool `{tool}` exceeded its timeout limit."
        return reply_text(result, body)

    def error_render(self, message: str = "Unknown error", tool: str = "ivy_verify") -> str:
        """Return the reply for an error envelope: a falsy ``success`` with a message.

        ``_format_result`` routes such a result to ``format_error`` instead of
        the per-tool formatter, and ``safe_tool`` derives its outcome, ERROR
        ``internal_error`` with the message as the detail. The body is pinned
        against the real function by
        ``test_format_error_has_no_heading_and_yields_the_message`` in
        ``tests/test_rendered_result_roundtrip.py``.
        """
        from tests._reply import reply_text

        result = {"success": False, "message": message}
        return reply_text(result, f"**Error** -- {message}", tool=tool)


@pytest.fixture
def posttooluse_seeds() -> PostToolUseSeeds:
    """Seed builder for PostToolUse hook tests; see :class:`PostToolUseSeeds`."""
    return PostToolUseSeeds()


@pytest.fixture(autouse=True)
def _isolate_statusline_cache_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Redirect the statusline cache root under ``tmp_path`` for every test.

    Consolidates the per-file ``_isolate_cache_root`` autouse fixture
    duplicated across ``test_statusline_cache_partitioning.py`` and
    ``test_statusline_current_test.py`` (and the migration suite retired by
    hook-review ticket 39).
    The path override is cleared so each test gets the partition-aware
    layout (rather than the env-override short-circuit) by default. A
    session's own statusline files are in its Session folder, under the
    observability root the fixture below redirects.

    Tests that need the literal-path override can still set
    ``PANTHER_IVY_STATUSLINE_CACHE_PATH`` via their own ``monkeypatch``
    inside the test body — that takes precedence over this fixture's
    delenv because pytest's monkeypatch is LIFO at teardown.
    """
    monkeypatch.setenv("PANTHER_IVY_STATUSLINE_CACHE_ROOT", str(tmp_path / "cache"))
    monkeypatch.delenv("PANTHER_IVY_STATUSLINE_CACHE_PATH", raising=False)
    return tmp_path


@pytest.fixture(autouse=True)
def _isolate_observability_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Redirect the observability root under ``tmp_path`` for every test.

    Since hook-to-tool-contract ticket 08, ``emit_hook_output`` appends a row to
    ``<obs>/sessions/<sid>/injections.jsonl`` for every emit carrying
    ``additional_context``. Without this, any test exercising the emit path
    writes into the live tree's ledger and pollutes the very record
    ``/panther-ivy-plugin:injections`` reports on — silently, because the
    ledger writer swallows ``OSError`` by design.

    Same reasoning as ``_isolate_statusline_cache_root`` above: a test must not
    be able to reach real session state.

    A session's transient side-state is kept in the same folder as its
    records, so this one redirect covers both, for an in-process test and for
    a hook subprocess that inherits the environment: the store resolves the
    folder at call time.
    """
    monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "observability"))
    return tmp_path


@pytest.fixture(autouse=True)
def _isolate_runtime_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Redirect the engine's runtime directory under ``tmp_path`` for every test.

    ``IVY_LSP_RUNTIME_DIR`` (``/tmp`` by default) holds the sidecar's port files and the pointer the
    ``.lsp.json`` launcher leaves for its Claude Code process; every ``lsp`` reader looks one up and
    ``cleanup/stale-pids.py`` removes the ones no reader can trust. Without this a test could read,
    or remove, a live session's pointer. A test that needs the default deletes the variable itself.
    """
    monkeypatch.setenv("IVY_LSP_RUNTIME_DIR", str(tmp_path / "runtime"))


@pytest.fixture(autouse=True)
def _strip_plugin_options(monkeypatch: pytest.MonkeyPatch) -> None:
    """Drop every inherited ``CLAUDE_PLUGIN_OPTION_*`` for every test.

    Since Statusline Repair ticket 15 every boolean option is read beside its
    old variable, and a non-default value from either wins (ADR 0005). A suite
    run from a shell that carries the user's options -- a hook-launched one,
    say -- would otherwise switch observability off or the mirror on under
    tests that set only the old name. Hook subprocesses inherit the stripped
    environment.

    ``IVY_STARTING_WORKSPACE`` goes too: the hooks read it as the starting
    workspace of a session that never chose, and a shell started by the
    launcher can carry it. A test that needs one sets it.
    """
    for name in [key for key in os.environ if key.startswith("CLAUDE_PLUGIN_OPTION_")]:
        monkeypatch.delenv(name)
    monkeypatch.delenv("IVY_STARTING_WORKSPACE", raising=False)


@pytest.fixture(autouse=True)
def _reset_ps_blind():
    """``session.pid_state`` fails fast for the rest of a PROCESS after one blind ``ps``
    (hook-tool-contract ticket 24). A test process is long-lived, so reset the flag around every
    test -- otherwise one timed-out ``ps`` would make every later ``pid_state`` in the worker read
    ``unknown``.
    """
    import sys as _sys

    session_mod = _sys.modules.get("lib.hook_utils.session")
    if session_mod is not None:
        setattr(session_mod, "_ps_blind", False)
    yield
    session_mod = _sys.modules.get("lib.hook_utils.session")
    if session_mod is not None:
        setattr(session_mod, "_ps_blind", False)


@pytest.fixture(autouse=True)
def _reset_write_results():
    """The statusline library notes every write result it returns for the rest of a PROCESS
    (Statusline Repair ticket 39), and a hook is one short process while a test worker is not.
    Forget them around every test -- otherwise a library test's unread result would be reported
    as a ``WARN:`` on the line of a later in-process hook test in the same worker. Keyed on the
    registry's own module, not the package: ``test_notify_workspace_change.py`` pops the package
    key and leaves ``shared`` loaded, and a package keyed reset then cleared nothing.
    """
    import sys as _sys

    library = _sys.modules.get("lib.statusline_cache.shared")
    if library is not None:
        library.forget_write_results()
    yield
    library = _sys.modules.get("lib.statusline_cache.shared")
    if library is not None:
        library.forget_write_results()


@pytest.fixture(autouse=True)
def _reset_engine_config():
    """The engine builds its configuration once per PROCESS and rebuilds it only when
    ``IVY_SESSION_ID`` changes, so a test that reaches ``get_config`` leaves its own environment
    -- the redirects above among it -- answering for every later test in the worker. Clear it
    around every test. Only a loaded module holds a cache, so the module is looked up on each
    side and never imported: the first test to load the engine finds it absent at setup and still
    has its cache cleared at teardown. Being autouse here, this runs before a test's own fixtures,
    so a configuration one of them builds is cleared by ``pytest_runtest_call`` below instead.
    """
    import sys as _sys

    engine_config = _sys.modules.get("ivy_lsp.infra.config")
    if engine_config is not None:
        engine_config.reset_config()
    yield
    engine_config = _sys.modules.get("ivy_lsp.infra.config")
    if engine_config is not None:
        engine_config.reset_config()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item: pytest.Item):
    """Clear the engine's configuration after every fixture and before each test body.

    A fixture can build the engine's configuration while it is set up: any engine call it
    makes that reaches ``get_config()`` builds it from the environment of that moment, and
    ``_reset_engine_config`` has already run. Cleared here, the configuration a test body
    reads is built from the environment its fixtures left, with whatever the body changed
    before its first engine call. As in that fixture, the module is looked up and never
    imported.

    Args:
        item: The test whose body is about to run.

    Returns:
        The result of the test's call, unchanged.
    """
    engine_config = sys.modules.get("ivy_lsp.infra.config")
    if engine_config is not None:
        engine_config.reset_config()
    return (yield)


@pytest.fixture(autouse=True)
def _reset_pending_warnings():
    """A library helper's warning waits in a PROCESS-wide list until the next emit puts it on a
    hook's line, and a hook is one short process while a test worker is not. Empty the list before
    every test -- otherwise a warning one test caused and never read would lead the line of a later
    in-process hook test in the same worker. The module is looked up on every call: several test
    files purge or reload ``lib.hook_utils``, and a function bound once would drain a list nobody
    writes to any more. The count of pushed warnings the end row carries is zeroed with it, for the
    same reason.
    """
    import sys as _sys

    io_mod = _sys.modules.get("lib.hook_utils.io")
    if io_mod is not None:
        io_mod.drain_warnings()
        setattr(io_mod, "_warnings_pushed", 0)


class ServerEvidenceSeeds:
    """Seed a session's own server evidence where the launcher writes it.

    Since Statusline Repair ticket 20 every reader in ``lib/server_evidence.py`` is handed the
    payload's session id and reads that session's evidence alone: its PID files
    ``mcp-<wshash>-<sid>-<pid>.pid`` and its logs ``ivy-{mcp,lsp}-<ts>-<pid>.log``, both in
    ``$IVY_OBSERVABILITY_DIR/sessions/<sid>/`` (the directory ``resolve_log_dir`` names,
    redirected per test by ``_isolate_observability_dir``). The
    single-file overrides ``IVY_MCP_LOG_PATH`` / ``IVY_LSP_LOG_PATH`` that tests used before are not
    read any more (its plan-time ruling P1).
    """

    #: The workspace hash the launcher puts in a PID file's name; any 12 hex digits match.
    WS_HASH = "468dbde5ba31"

    @staticmethod
    def session_dir(sid: str) -> Path:
        """The session's log directory under this test's observability root."""
        return Path(os.environ["IVY_OBSERVABILITY_DIR"]) / "sessions" / sid

    def log(
        self,
        sid: str,
        pid: int,
        text: str,
        mode: str = "mcp",
        ts: str = "2026-09-30T120000",
        *,
        launcher: bool = True,
    ) -> Path:
        """Write ``text`` as the session's ``ivy-<mode>-<ts>-<pid>.log``; its owner is ``pid``.

        An LSP log counts only when the ``.lsp.json`` launcher wrote it, which its first lines say
        (``[ivy-lsp] Session id resolved: <id> (source: <source>)``). Unless ``text`` already
        carries such a line, an ``lsp`` log gets the one a launcher that read Claude Code's record
        writes; ``launcher=False`` writes ``text`` alone, as a Language Server Serena started does.
        """
        directory = self.session_dir(sid)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"ivy-{mode}-{ts}-{pid}.log"
        if mode == "lsp" and launcher and "Session id resolved" not in text:
            text = f"[ivy-lsp] Session id resolved: {sid} (source: claude session record)\n" + text
        path.write_text(text)
        return path

    @staticmethod
    def pointer(claude_pid: int, started: str, log: Path, ws_hash: str = WS_HASH) -> Path:
        """Write the pointer the ``.lsp.json`` launcher leaves for Claude Code process ``claude_pid``.

        ``<IVY_LSP_RUNTIME_DIR>/ivy-lsp-<ws_hash>-<claude_pid>.pointer``, naming ``log`` and the
        ``procStart`` of the record that confirmed the launcher's parent.
        """
        directory = Path(os.environ["IVY_LSP_RUNTIME_DIR"])
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"ivy-lsp-{ws_hash}-{claude_pid}.pointer"
        path.write_text(f"procStart={started}\nlog={log}\n")
        return path

    def pid(self, sid: str, pid: int) -> Path:
        """Write ``mcp-<wshash>-<sid>-<pid>.pid`` naming ``pid`` in the session's own folder."""
        directory = self.session_dir(sid)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"mcp-{self.WS_HASH}-{sid}-{pid}.pid"
        path.write_text(str(pid))
        return path


@pytest.fixture
def server_evidence_seeds() -> ServerEvidenceSeeds:
    """A :class:`ServerEvidenceSeeds` writing under this test's observability root."""
    return ServerEvidenceSeeds()


_LSTART_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_LSTART_MONTHS = (
    "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"
)


def lstart_utc(epoch: float) -> str:
    """``epoch`` as Claude Code records ``procStart``: ``ps -o lstart=`` in UTC, English names.

    Built by hand rather than with ``time.strftime``, whose ``%a`` / ``%b`` follow the locale.
    """
    t = time.gmtime(epoch)
    return (
        f"{_LSTART_DAYS[t.tm_wday]} {_LSTART_MONTHS[t.tm_mon - 1]} {t.tm_mday:2d} "
        f"{t.tm_hour:02d}:{t.tm_min:02d}:{t.tm_sec:02d} {t.tm_year}"
    )


class ClaudeLaunch:
    """Seed Claude Code's record of the process a hook runs under (Statusline Repair ticket 48, P3).

    ``lib.hook_utils.session.claude_launch_start`` reads the hook's parent's
    ``<config dir>/sessions/<pid>.json`` for when this launch began, and ``server_evidence`` reads
    an LSP log born before that as a previous launch's. A hook driven in-process has the test
    process's parent as its parent, so the record is filed under ``os.getppid()``.
    """

    def __init__(self, root: Path) -> None:
        self.root = root

    def record(self, sid: str, started: float, **fields) -> Path:
        """Write the record naming ``sid``, begun at ``started`` (epoch seconds); ``fields`` override."""
        data = {
            "pid": os.getppid(),
            "sessionId": sid,
            "procStart": lstart_utc(started),
            "kind": "interactive",
        }
        data.update(fields)
        path = self.root / "sessions" / f"{os.getppid()}.json"
        path.write_text(json.dumps(data))
        return path


@pytest.fixture
def claude_launch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ClaudeLaunch:
    """A :class:`ClaudeLaunch` over a Claude Code config dir of the test's own."""
    root = tmp_path / "claude-config"
    (root / "sessions").mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(root))
    return ClaudeLaunch(root)
