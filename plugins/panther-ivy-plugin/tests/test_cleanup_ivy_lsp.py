"""Tests for hooks/scripts/cleanup/ivy-lsp.py.

The SessionEnd hook used to SIGTERM every live PID under
``/tmp/ivy-lsp-pids``, although ``scripts/start-ivy-server.sh`` names each
PID file ``<mode>-<ws_hash>-<session_id>-<pid>.pid`` precisely so that
concurrent sessions sharing one worktree do not kill each other's servers.
On 2026-09-05 one session ending took down another live session's MCP
server. These tests pin the session-scoped ownership rule: only PID files
tagged with the ending session's own ``session_id`` are terminated, dead
PID files of any session are still unlinked, a live foreign server is left
alone and reported, and an untrustworthy ``ps`` stops the sweep entirely.

The PID files the hook sweeps live in the Session folders under
``$IVY_OBSERVABILITY_DIR/sessions``, which ``conftest.py`` redirects per test,
so running this module cannot disturb a live session. The hook reads this
session's own folder, then the other folders for the files of the root it
resolves from ``CLAUDE_PROJECT_DIR``; ``_base_env`` points that at a scratch
topology, and every seed carries that root's hash (:func:`_seed_pid_file`).

``IVY_MCP_PORT_DIR`` (default ``/tmp``) is still set by ``_base_env`` and is
now **inert**: ticket 34's ruling 2 took the sidecar port files and the MCP
health-state file away from this hook entirely, because both belong to the
engine — it removes its own port file on shutdown, unlinks a stale one on
evidence, and owns ``ivy-mcp-health-state.json`` as its circuit breaker. The
variable stays set because a test that stopped setting it would silently
depend on the hook's *absence* of a glob rather than assert it;
``test_never_touches_port_files_or_health_state`` seeds files where the old
glob would have found them and asserts they survive.

These tests need the Bash sandbox off: the hook's liveness probe is
``ps -p``, which the sandbox blocks, so under the sandbox every PID looks
dead and the hook refuses to sweep at all. The tests that do not depend on
a live process pass either way — ``test_ps_unavailable_leaves_pid_files_in_place``,
``test_never_touches_port_files_or_health_state``,
``test_envelope_is_top_level_only``, and the pure
``test_owned_by_session_predicate`` table.

Liveness in the test itself is read from the decoy's own ``Popen`` handle
(``poll()``), never ``ps -p``: the handle is waitpid-backed and therefore
immune both to the sandbox and to PID reuse after the decoy exits.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "hooks" / "scripts" / "cleanup" / "ivy-lsp.py"

# Out of range on every real platform, so never a live process.
DEAD_PID = 2**31 - 1


def _load_hook_module() -> Any:
    """Import the hook as a module so its pure helpers can be called.

    The filename contains a hyphen, so it is not importable by name; the
    module is loaded from its path under a synthetic name instead. The
    hook does its work inside ``main()``, so importing it has no side
    effects.
    """
    sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))
    spec = importlib.util.spec_from_file_location("cleanup_ivy_lsp", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _base_env(tmp_path: Path) -> dict[str, str]:
    env = os.environ.copy()
    env.pop("IVY_SESSION_ID", None)
    env.pop("CLAUDE_SESSION_ID", None)
    env.pop("CLAUDE_CODE_SESSION_ID", None)
    env.pop("IVY_WORKSPACE_ROOT", None)
    env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
    env["IVY_MCP_PORT_DIR"] = str(tmp_path / "ivy-mcp-tmp")
    # The SessionEnd walk starts at the project directory, never the cwd, so
    # an ambient value would make the hook hash the developer's live root.
    (tmp_path / _ROOT_SUBPATH / "protocol-testing").mkdir(parents=True, exist_ok=True)
    env["CLAUDE_PROJECT_DIR"] = str(tmp_path)
    return env


#: Where the production topology puts the workspace root under a project directory.
_ROOT_SUBPATH = Path("panther") / "plugins" / "services" / "testers" / "panther_ivy"

#: Twelve hex characters that are not the hash of any root these cases use.
_OTHER_HASH = "0123456789ab"


def _sessions_dir() -> Path:
    """The sessions directory the hook walks, under this test's observability root."""
    return Path(os.environ["IVY_OBSERVABILITY_DIR"]) / "sessions"


def _root_hash(tmp_path: Path) -> str:
    """The hash in the name of a PID file of the root ``_base_env`` sets up."""
    sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))
    from lib.server_evidence import root_workspace_hash

    return root_workspace_hash(tmp_path / _ROOT_SUBPATH)


def _seed_pid_file(
    workspace_hash: str, tag: str, pid: int, *, folder: str | None = None
) -> Path:
    """Write ``mcp-<hash>-<tag>-<pid>.pid`` naming ``pid`` in a Session folder.

    Args:
        workspace_hash: The twelve hex characters of the root the file serves.
        tag: The session id in the file's name.
        pid: The pid the file records.
        folder: The Session folder's name; the tag's when omitted.

    Returns:
        The file's path.
    """
    directory = _sessions_dir() / (folder or tag)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"mcp-{workspace_hash}-{tag}-{pid}.pid"
    path.write_text(str(pid))
    return path


def _port_dir(env: dict[str, str]) -> Path:
    port_dir = Path(env["IVY_MCP_PORT_DIR"])
    port_dir.mkdir(parents=True, exist_ok=True)
    return port_dir


def _run_hook(
    tmp_path: Path, env: dict[str, str], payload: dict
) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=False,
        cwd=str(tmp_path),
        env=env,
        timeout=15,
    )


def _spawn_decoy() -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        env=os.environ.copy(),
    )


def _reap(*decoys: subprocess.Popen) -> None:
    for decoy in decoys:
        if decoy.poll() is None:
            decoy.kill()
        decoy.wait(timeout=5)


def test_kills_only_pid_files_tagged_with_this_session(tmp_path):
    """The ending session's server dies; a peer session's server does not.

    Each PID file sits in its own session's folder and carries this root's
    hash, so the hook reads both: they differ only in whose session they
    are, which is the whole point. The pre-fix hook SIGTERMed both.
    """
    env = _base_env(tmp_path)
    root_hash = _root_hash(tmp_path)

    decoy_a = _spawn_decoy()
    decoy_b = _spawn_decoy()
    try:
        file_a = _seed_pid_file(root_hash, "sess-A", decoy_a.pid)
        file_b = _seed_pid_file(root_hash, "sess-B", decoy_b.pid)

        proc = _run_hook(tmp_path, env, {"session_id": "sess-A", "reason": "other"})
        assert proc.returncode == 0, proc.stderr

        # SIGTERM delivery plus process exit is not instantaneous.
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and decoy_a.poll() is None:
            time.sleep(0.2)
        assert decoy_a.poll() is not None, (
            f"this session's own server survived -- stdout={proc.stdout!r}"
        )

        # A SIGTERM wrongly sent to B landed at the same moment as A's, but
        # B may not have finished exiting yet; settle before asserting.
        time.sleep(0.5)
        assert decoy_b.poll() is None, (
            f"a foreign session's server was killed -- stdout={proc.stdout!r}"
        )

        assert not file_a.exists()
        assert file_b.exists()

        message = json.loads(proc.stdout).get("systemMessage", "")
        assert str(decoy_a.pid) in message
        assert str(decoy_b.pid) not in message
        assert "left 1 foreign session server(s) running" in message
    finally:
        _reap(decoy_a, decoy_b)


def _ps_sees_own_process() -> bool:
    """The hook's own trust probe (``_ps_can_see_processes``), run from the test."""
    try:
        return subprocess.run(
            ["ps", "-p", str(os.getpid())],
            capture_output=True,
            timeout=2,
            env=os.environ.copy(),
        ).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def test_a_peer_whose_id_extends_this_one_is_not_killed(tmp_path):
    """A peer tagged ``x-sess-A`` survives the SessionEnd of ``sess-A``.

    Statusline Repair ticket 32, site 1. The predicate tested the stem for a
    ``-<id>`` suffix, so ``mcp-<hash>-x-sess-A-<pid>`` read as ``sess-A``'s
    and the hook SIGTERMed it. Asserting survival alone would prove nothing
    under a blind ``ps``, where the hook stands down and every decoy
    survives on the old code too; so the test also asserts the foreign
    count the hook reports, and it skips -- rather than fail as one more
    sandbox-only row -- when ``ps`` cannot see this process.
    """
    if not _ps_sees_own_process():
        pytest.skip("ps cannot see this process (the Bash sandbox); the hook would stand down")
    env = _base_env(tmp_path)

    decoy = _spawn_decoy()
    try:
        peer = _seed_pid_file(_root_hash(tmp_path), "x-sess-A", decoy.pid)

        proc = _run_hook(tmp_path, env, {"session_id": "sess-A", "reason": "other"})
        assert proc.returncode == 0, proc.stderr

        # Give a SIGTERM, if one was wrongly sent, time to land.
        time.sleep(0.5)
        assert decoy.poll() is None, (
            f"a peer whose id extends this one was killed -- stdout={proc.stdout!r}"
        )
        assert peer.exists()
        message = json.loads(proc.stdout).get("systemMessage", "")
        assert "left 1 foreign session server(s) running" in message, message
    finally:
        _reap(decoy)


def test_unlinks_dead_pid_files_of_any_session(tmp_path):
    """A dead PID file is cleanup regardless of which session wrote it.

    ``start-ivy-server.sh`` (:162-170) already drops dead PID files from
    any workspace or session; nothing is killed, so nothing is at risk.
    Here the file is another session's, of this root, in that session's
    folder.
    """
    env = _base_env(tmp_path)
    dead_file = _seed_pid_file(_root_hash(tmp_path), "sess-B", DEAD_PID)

    proc = _run_hook(tmp_path, env, {"session_id": "sess-A", "reason": "other"})
    assert proc.returncode == 0, proc.stderr
    assert not dead_file.exists(), proc.stdout

    message = json.loads(proc.stdout).get("systemMessage", "")
    assert message == "[ivy-cleanup] no MCP server owned by session sess-A"


@pytest.mark.parametrize(
    ("payload", "tag"),
    [
        ({"reason": "other"}, "sess-B"),
        ({"session_id": "unknown", "reason": "other"}, "unknown"),
        ({"session_id": None, "reason": "other"}, "sess-B"),
    ],
    ids=["absent", "literal-unknown", "json-null"],
)
def test_unknown_session_terminates_nothing(tmp_path, payload, tag):
    """An unresolved session means no kill at all, however it is spelled.

    Three spellings reach the hook. A payload with no ``session_id`` is
    the obvious one; the environment's session variables are popped too,
    so there is no ambient value to fall back on. A JSON ``null`` is the
    second — coercing it with ``str()`` would make the id the string
    ``"None"``. The literal ``"unknown"`` is the third:
    ``start-ivy-server.sh:146`` writes ``${IVY_SESSION_ID:-unknown}`` into
    the PID filename for every session it cannot resolve, so treating it
    as a real id would claim every unresolved session's server at once.

    That last case carries the launcher's own ``unknown`` tag in its
    fixture, not a foreign one. The distinction is the point: against a
    foreign tag the decoy survives whatever the hook decides about the
    id, so only a matching tag can prove the normalisation prevents a
    kill rather than merely changing a message.
    """
    env = _base_env(tmp_path)

    decoy = _spawn_decoy()
    try:
        pidfile = _seed_pid_file(_root_hash(tmp_path), tag, decoy.pid)

        proc = _run_hook(tmp_path, env, payload)
        assert proc.returncode == 0, proc.stderr

        # Give a SIGTERM, if one was wrongly sent, time to land.
        time.sleep(0.5)
        assert decoy.poll() is None, (
            f"a server was killed for an unresolved session -- "
            f"stdout={proc.stdout!r}"
        )
        assert pidfile.exists()

        message = json.loads(proc.stdout).get("systemMessage", "")
        # The outcome record refuses the same unattributable run and says so
        # ahead of the hook's own line (hook-review ticket 44). Pinned whole,
        # so any OTHER warning on the line still fails the case.
        assert message.startswith(
            "WARN: [ivy-hook] outcome record not written: the hook input names "
            "no session, and an ambient id is not this run's | "
            "[ivy-cleanup] session id unresolved; no MCP server terminated"
        ), message
    finally:
        _reap(decoy)


def test_envelope_is_top_level_only(tmp_path):
    """SessionEnd rejects ``hookSpecificOutput``; the envelope stays flat.

    No PID file is seeded, so there is nothing to sweep and the hook
    must not probe ``ps`` at all — no probe means no ``WARN:`` prefix on
    the message even where ``ps`` is unavailable, which is what keeps
    this test passing in either sandbox mode.
    """
    env = _base_env(tmp_path)

    proc = _run_hook(tmp_path, env, {"session_id": "sess-A", "reason": "other"})
    assert proc.returncode == 0, proc.stderr

    out = json.loads(proc.stdout)
    assert "hookSpecificOutput" not in out
    assert "systemMessage" in out
    assert "WARN" not in out["systemMessage"], (
        "the hook probed ps with no PID file seeded -- nothing to sweep"
    )


def test_never_touches_port_files_or_health_state(tmp_path):
    """Ticket 34, ruling 2: both files are the engine's, so no hook deletes them.

    This test used to assert the opposite. The hook globbed every
    ``ivy-mcp-*.port`` in ``IVY_MCP_PORT_DIR`` and unlinked
    ``ivy-mcp-health-state.json`` beside them, unscoped by session and by
    age — against the real ``/tmp`` that deleted every live session's
    sidecar discovery file, which made merely running this module
    destructive and is what forced the redirect in the first place.

    Neither file was ever the hook's. The engine removes its own port file
    on shutdown and unlinks a stale one on evidence (TCP refused *and*
    older than its staleness window), and ``ivy-mcp-health-state.json`` is
    the engine's circuit-breaker file, which no hook writes. The plugin's
    own health slot is a different file under the side-state root.

    The files are seeded exactly where the old glob would have found them,
    so this case fails if the glob ever comes back. It needs no ``ps``: no
    PID file is seeded, so the hook never probes.
    """
    env = _base_env(tmp_path)
    port_dir = _port_dir(env)
    portfile = port_dir / "ivy-mcp-abc123def456.port"
    portfile.write_text("19847")
    health_state = port_dir / "ivy-mcp-health-state.json"
    health_state.write_text("{}")

    proc = _run_hook(tmp_path, env, {"session_id": "sess-A", "reason": "other"})
    assert proc.returncode == 0, proc.stderr
    assert portfile.exists(), (
        "the hook unlinked the engine's sidecar port file -- the glob is "
        f"back; stdout={proc.stdout!r}"
    )
    assert health_state.exists(), (
        "the hook unlinked the engine's MCP health-state file -- its "
        f"circuit breaker; stdout={proc.stdout!r}"
    )


def test_ps_unavailable_leaves_pid_files_in_place(tmp_path):
    """An untrustworthy ``ps`` stops the sweep instead of emptying it.

    ``is_pid_alive`` (removed by hook-tool-contract ticket 24) reported "not alive" both for a
    genuinely dead process
    and for a ``ps`` that cannot run at all, and acting on the second
    reading unlinks live peers' PID files while reporting that nothing was
    running. Emptying ``PATH`` reproduces that condition exactly, so this
    test does not need the sandbox off.
    """
    env = _base_env(tmp_path)
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    env["PATH"] = str(empty_bin)
    dead_file = _seed_pid_file(_root_hash(tmp_path), "sess-A", DEAD_PID)

    proc = _run_hook(tmp_path, env, {"session_id": "sess-A", "reason": "other"})
    assert proc.returncode == 0, proc.stderr
    assert dead_file.exists(), (
        "a PID file was unlinked on a ps verdict the hook could not trust -- "
        f"stdout={proc.stdout!r}"
    )

    message = json.loads(proc.stdout).get("systemMessage", "")
    assert "ps unavailable" in message


def test_a_slow_ps_keeps_the_files_and_the_line_names_the_bound(tmp_path):
    """The real hook against a ``ps`` that answers late, end to end.

    A stand-in ``ps`` first on ``PATH`` answers at once for the hook's own
    process and sleeps for the two seeded PIDs, so this case needs no real
    ``ps`` and runs under the sandbox. The hook must come back with both PID
    files in place and a line that names its half-second bound. Which phrase
    carries the bound depends on where the time went (a lookup cut short, or
    under heavy load the probe itself), so the case asserts the bound and not
    the phrase; the phrases are pinned in ``test_cleanup_ownership.py`` on an
    injected clock.
    """
    env = _base_env(tmp_path)
    shim_dir = tmp_path / "slow-ps-bin"
    shim_dir.mkdir()
    shim = shim_dir / "ps"
    shim.write_text(
        "#!/bin/sh\n"
        'case "$2" in\n'
        "  900001|900002) exec /bin/sleep 5 ;;\n"
        "esac\n"
        "exit 0\n"
    )
    shim.chmod(0o755)
    env["PATH"] = f"{shim_dir}{os.pathsep}{env.get('PATH', '')}"
    root_hash = _root_hash(tmp_path)
    seeded = [_seed_pid_file(root_hash, "sess-B", pid) for pid in (900001, 900002)]

    proc = _run_hook(tmp_path, env, {"session_id": "sess-A", "reason": "other"})

    assert proc.returncode == 0, proc.stderr
    assert all(pidfile.exists() for pidfile in seeded), proc.stdout
    message = json.loads(proc.stdout).get("systemMessage", "")
    assert "0.5 s" in message, message


_UUID = "245e29f0-f4cc-4df6-b852-5edb1287673e"


@pytest.mark.parametrize(
    ("filename", "session_id", "expected"),
    [
        (f"mcp-468dbde5ba31-{_UUID}-9057.pid", _UUID, True),
        (f"mcp-468dbde5ba31-2026-09-05T0855-{_UUID}-9057.pid", _UUID, False),
        (f"mcp-468dbde5ba31-{_UUID}-9057.pid", "ffffffff-0000-0000-0000-0", False),
        (f"mcp-468dbde5ba31-{_UUID}-9057.pid", "", False),
        ("mcp-468dbde5ba31-unknown-9057.pid", "unknown", True),
        (f"mcp-468dbde5ba31-{_UUID}-9057.pid", "b852-5edb1287673e", False),
        (f"mcp-468dbde5ba31-a-peer-{_UUID}-9057.pid", _UUID, False),
        (f"mcp-468dbde5ba31-{_UUID}-9057.pid.bak", _UUID, False),
        (f"lsp-468dbde5ba31-{_UUID}-9057.pid", _UUID, False),
    ],
    ids=[
        "bare-uuid-owned",
        "retired-date-prefixed-tag-not-owned",
        "foreign-uuid-not-owned",
        "empty-id-owns-nothing",
        "unknown-tag-owned-at-predicate-level",
        "hyphen-aligned-partial-id-not-owned",
        "peer-id-extending-this-one-not-owned",
        "trailing-text-after-pid-not-owned",
        "lsp-file-not-owned-by-the-mcp-rule",
    ],
)
def test_owned_by_session_predicate(filename, session_id, expected):
    """Table test of the kill decision itself, with no subprocess at all.

    Runs sandboxed: it imports the hook and calls one pure function, so
    it needs neither ``ps`` nor a live process. It covers inputs the
    subprocess tests never reach.

    The rule is ``lib.server_evidence.own_pid_file``: the whole name,
    ``mcp-<12 hex>-<session id>-<pid>.pid``, anchored at both ends
    (Statusline Repair ticket 32, plan-time ruling P1). Until then the
    predicate tested the stem for a ``-<id>`` suffix, so a session whose id
    a peer's id extends -- a hyphen-aligned tail of a UUID, or any id with
    something in front of it -- claimed that peer's PID file at SessionEnd,
    and the kill that follows the claim ended the peer's server.

    Boundaries pinned deliberately:

    - ``"unknown"`` is *owned* here. Normalising the launcher's
      unresolved tag is ``main``'s job, not the predicate's, and this
      case is what keeps that division of labour from drifting.
    - The date-prefixed tag (``<%Y-%m-%dT%H%M>-<id>``) is *not* owned. The
      suffix test existed to match it, and journal map ticket 19 retired
      that form on 2026-09-22: every launcher now writes the bare id.
    - An ``lsp-`` file is not owned by this rule. ``main`` never asks: it
      leaves every ``lsp-`` file to Claude Code before the ownership test
      (``_claude_code_owned``).
    """
    mod = _load_hook_module()
    assert mod._owned_by_session(Path(filename), session_id) is expected


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        (f"lsp-468dbde5ba31-{_UUID}-9057.pid", True),
        (f"lsp-468dbde5ba31-2026-09-05T0855-{_UUID}-9057.pid", True),
        ("lsp-468dbde5ba31-unknown-9057.pid", True),
        (f"mcp-468dbde5ba31-{_UUID}-9057.pid", False),
        ("mcp-468dbde5ba31-unknown-9057.pid", False),
    ],
    ids=[
        "lsp-bare-uuid-is-claude-owned",
        "lsp-date-prefixed-tag-is-claude-owned",
        "lsp-unknown-tag-is-claude-owned",
        "mcp-is-not-claude-owned",
        "mcp-unknown-tag-is-not-claude-owned",
    ],
)
def test_claude_code_owned_predicate(filename, expected):
    """An ``lsp-*`` PID file is never this hook's to terminate.

    Runs sandboxed, like the ``_owned_by_session`` table above and for the
    same reason: one pure function, no ``ps``, no live process.

    The rule is checked on the **mode prefix alone, ahead of any
    session-ownership question**, because the session tag is the thing that was
    wrong. Measured 2026-09-10 (hook-tool-contract ticket 09): a probe session
    started an LSP server that registered itself under a *different*, live
    session's id, so its PID file read ``lsp-<ws>-<peer-sid>-<pid>`` and
    ``_owned_by_session`` returned True for that peer. Ownership could not save
    it; only the mode could.

    Hence the ``unknown``-tag cases on both sides. ``_owned_by_session`` treats
    ``unknown`` as owned at predicate level, and ``start-ivy-server.sh:146``
    tags every unresolvable session that way, so without this rule an
    ``lsp-…-unknown-….pid`` would be a kill candidate for whichever session
    resolved to nothing.
    """
    mod = _load_hook_module()
    assert mod._claude_code_owned(Path(filename)) is expected


def test_this_sessions_own_folder_is_read_first(tmp_path, monkeypatch):
    """The session's own PID files come first, then this root's in the other folders.

    The order is what spends the shared SessionEnd budget on the session's
    own teardown before anything else, so the peer folder is named to sort
    ahead of the session's. The own folder is read whole, a file of another
    root's hash included, while a peer folder gives up this root's files
    alone. With no session id there is no own folder: every folder is a
    peer's.

    Runs sandboxed: the root is handed in and nothing is looked up.
    """
    mod = _load_hook_module()
    _base_env(tmp_path)
    monkeypatch.setattr(
        mod, "session_root", lambda: (tmp_path / _ROOT_SUBPATH, "CLAUDE_PROJECT_DIR")
    )
    root_hash = _root_hash(tmp_path)
    own = _seed_pid_file(root_hash, "sess-A", 101)
    own_of_another_root = _seed_pid_file(_OTHER_HASH, "sess-A", 102)
    peer = _seed_pid_file(root_hash, "aaa-peer", 201)
    _seed_pid_file(_OTHER_HASH, "aaa-peer", 202)

    assert mod._pid_files_in_order("sess-A") == [
        *sorted([own, own_of_another_root]),
        peer,
    ]
    assert mod._pid_files_in_order("") == [peer, own]


def test_session_end_leaves_the_sessions_side_state_where_it_is(tmp_path):
    """A session's end removes none of its side-state, and its line says nothing of it.

    Every slot lasts as long as the folder it is kept in, so a resumed launch
    reads back what this one left: the activity flag, a gate's verdicts so far,
    the plan-approved watermark G0b reads to tell its own plan from a peer's.

    No PID file is seeded, so the hook never reaches ``_ps_can_see_processes`` and
    this case runs under the sandbox, unlike its neighbours above.
    """
    sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))
    from lib.side_state import GATE_TALLY, PLAN_APPROVED, SESSION_ACTIVITY, side_state

    st = side_state({"session_id": "sess-A"})
    st.touch(SESSION_ACTIVITY)
    st.append(GATE_TALLY, "g4", "SOUND")
    st.update(PLAN_APPROVED, lambda _: {"ts": "t"})
    env = _base_env(tmp_path)

    proc = _run_hook(tmp_path, env, {"session_id": "sess-A", "reason": "other"})

    assert proc.returncode == 0, proc.stderr
    assert "side-state" not in proc.stdout, proc.stdout
    left = side_state({"session_id": "sess-A"})
    assert left.read(SESSION_ACTIVITY) is True
    assert left.read(GATE_TALLY) == {"g4": ["SOUND"]}
    assert left.read(PLAN_APPROVED) == {"ts": "t"}


# ---------------------------------------------------------------------------
# A session's statusline files are kept with its Session folder: SessionEnd
# removes neither of them, nor any of the session's directories an older plugin
# snapshot left in the statusline cache, which the SessionStart sweep drains.
# Independent of ``ps``: no PID file is seeded, so no liveness verdict is
# consulted.
# ---------------------------------------------------------------------------


def _statusline_env(tmp_path: Path) -> tuple[dict[str, str], Path]:
    env = _base_env(tmp_path)
    workspace = tmp_path / "ws"
    (workspace / "protocol-testing").mkdir(parents=True)
    env["IVY_WORKSPACE_ROOT"] = str(workspace)
    env["IVY_OBSERVABILITY_DIR"] = str(tmp_path / "obs")
    env["PANTHER_IVY_STATUSLINE_CACHE_ROOT"] = str(tmp_path / "cache")
    env["TMPDIR"] = str(tmp_path)
    return env, workspace


def test_session_end_leaves_the_sessions_statusline_files(tmp_path):
    env, _workspace = _statusline_env(tmp_path)
    folder = tmp_path / "obs" / "sessions" / "sess-own"
    folder.mkdir(parents=True)
    kept = [folder / "statusline-session.json", folder / "statusline-current-test.json"]
    for path in kept:
        path.write_text("{}")

    proc = _run_hook(tmp_path, env, {"session_id": "sess-own", "reason": "other"})

    assert proc.returncode == 0, proc.stderr
    for path in kept:
        assert path.is_file(), f"{path.name} lasts as long as the Session folder"
    assert "statusline" not in proc.stdout, proc.stdout


def test_session_end_leaves_an_older_snapshots_cache_directories_to_the_sweep(tmp_path):
    env, workspace = _statusline_env(tmp_path)
    sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))
    from lib.statusline_cache import _workspace_digest

    digest_dir = tmp_path / "cache" / _workspace_digest(str(workspace.resolve()))
    old = [
        digest_dir / "sessions" / "sess-own" / "session.json",
        digest_dir / "bgp" / "sessions" / "sess-own" / "overlay.json",
    ]
    for path in old:
        path.parent.mkdir(parents=True)
        path.write_text("{}")

    proc = _run_hook(tmp_path, env, {"session_id": "sess-own", "reason": "other"})

    assert proc.returncode == 0, proc.stderr
    for path in old:
        assert path.is_file(), path
    assert "statusline" not in proc.stdout, proc.stdout
