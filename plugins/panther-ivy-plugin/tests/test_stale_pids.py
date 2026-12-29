"""Tests for hooks/scripts/cleanup/stale-pids.py.

Part of B1c. Phase 2 (kill ivy_lsp processes orphaned from their PID
files) gated on ``_resolve_workspace_root()``, a private env-var-only
helper (``IVY_WORKSPACE_ROOT``) that a hook subprocess never receives --
so Phase 2 has silently no-op'd in production. It now gates on
``lib.workspace_root.launcher_workspace_root()`` only: the launcher,
``scripts/start-ivy-server.sh``, exports the root into its own
descendants, and this hook is never one of them.

R10 fix round: the orphan predicate now requires (1) a word-boundary
``ivy_lsp`` match plus an explicit ``--workspace``/``--workspace=``
argument whose realpath is this workspace root -- a root that merely
appears somewhere in the command line (a binary installed under it, a
sibling root sharing its prefix) is NOT a match, (2) the candidate's PPID is not
itself in the matched set (protects a live server's ProcessPoolExecutor
workers, which inherit its argv under fork() but are never individually
tracked), and (3) the tracked-PID set is re-read immediately before
killing, not reused from Phase 1's earlier snapshot.

The PID files the hook sweeps live in the Session folders under
``$IVY_OBSERVABILITY_DIR/sessions``, which ``conftest.py`` redirects per test,
so these tests never touch a live session's files. A file is named
``<mode>-<12 hex>-<tag>-<pid>.pid`` with the hash of the root it serves, and
Phase 1 sweeps only this root's, so every seed below carries the hash of the
root the hook resolves (:func:`_root_hash`). The hook walks no session's
side-state.

Ticket 34 fix round (hook-review map #11, 2026-09-21): an orphan is now a
candidate whose parent is **dead as well as** untracked -- PPID ``"1"``, or a
PPID absent from the same ``ps`` snapshot. Ticket 26 proved the wire probe's
own SessionStart sweep ended five live MCP servers on 2026-09-18 and three on
2026-09-11: with ``IVY_LSP_PID_DIR`` redirected into scratch and the cwd in
the live tree, every server on the machine was untracked, and **every one of
them had a live parent**. Two consequences for this file, both mechanical:

* a decoy spawned by pytest has the pytest worker as its parent, alive for the
  whole run, so every case that asserts a kill now spawns its decoy through a
  launcher that exits at once and leaves it re-parented to PID 1
  (:func:`_spawn_orphaned_decoy`, :func:`_spawn_orphaned_tree`);
* ``_kill_orphans`` returns ``(killed, parented)`` and the unlink sites read
  ``pid_state`` rather than ``is_pid_alive``, so the stubs and patches below
  name those instead.

The sandbox-safe half of the same rule -- the table-driven cases that inject a
``ps`` snapshot instead of spawning anything -- lives in
``test_cleanup_ownership.py``. These cases stay here because only a real
process table can show that the rule reaches the real ``ps`` output. They
skip where ``ps`` cannot be read (:func:`tests._ps.require_ps`).

Deliberate deviation from the B1c brief's suggested seeding technique
("seed a PID file for a non-existent pid"): a dead-pid-only seed only
exercises Phase 1 (the file gets cleared, ``cleared > 0``) and the test
would never reach the ``"N orphans killed"`` branch of the system message
at all -- Phase 2 needs a live process to actually kill to prove it ran.
These tests spawn throwaway decoy processes instead, all owned by the
test itself and cleaned up in ``finally``, never a real system process.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests._hook_run import run_hook_script
from tests._ps import require_ps

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "hooks" / "scripts" / "cleanup" / "stale-pids.py"


def _load_module():
    """Import stale-pids.py fresh by path (hyphenated filename)."""
    spec = importlib.util.spec_from_file_location("b4_stale_pids", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _pid_is_alive(pid: int) -> bool:
    try:
        return subprocess.run(
            ["ps", "-p", str(pid)], capture_output=True, timeout=2, env=os.environ
        ).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _base_env(tmp_path: Path) -> dict[str, str]:
    env = os.environ.copy()
    env.pop("IVY_WORKSPACE_ROOT", None)
    env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
    return env


def _sessions_dir() -> Path:
    """The sessions directory the hook walks, under this test's observability root."""
    return Path(os.environ["IVY_OBSERVABILITY_DIR"]) / "sessions"


def _root_hash(root: Path | str) -> str:
    """The hash the launcher puts in the name of ``root``'s PID files."""
    return _load_module().server_evidence.root_workspace_hash(root)


def _seed_pid_file(workspace_hash: str, tag: str, pid: int) -> Path:
    """Write ``mcp-<hash>-<tag>-<pid>.pid`` naming ``pid`` in the Session folder ``<tag>``.

    Args:
        workspace_hash: The twelve hex characters of the root the file serves.
        tag: The session id, which names both the folder and the file.
        pid: The pid the file records.

    Returns:
        The file's path.
    """
    folder = _sessions_dir() / tag
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"mcp-{workspace_hash}-{tag}-{pid}.pid"
    path.write_text(str(pid))
    return path


def _run_hook(cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess:
    return run_hook_script(SCRIPT, env=env, inherit=False, cwd=cwd, raw=True)


# Spawns the real decoy, records its pid where the test can read it, and
# exits at once so the decoy is re-parented to PID 1. ``start_new_session``
# detaches the decoy from the test's process group, so a group-wide signal
# aimed at pytest cannot reach it and vice versa.
_LAUNCHER = (
    "import subprocess, sys\n"
    "child = subprocess.Popen(sys.argv[2:], start_new_session=True)\n"
    "open(sys.argv[1], 'w').write(str(child.pid))\n"
)

# A decoy that spawns one child decoy sharing its argv (a ProcessPoolExecutor
# worker's shape) and records the child's pid, then lives long enough to be
# swept. Itself launched through _LAUNCHER, so it too is re-parented to PID 1.
_ORPHAN_PARENT = (
    "import subprocess, sys, time\n"
    "child = subprocess.Popen([sys.executable, '-c', "
    "'import time; time.sleep(30)', sys.argv[2], sys.argv[3], sys.argv[4]])\n"
    "open(sys.argv[1], 'w').write(str(child.pid))\n"
    "time.sleep(30)\n"
)


def _await_pid_file(path: Path) -> int:
    """Read a pid a just-spawned process wrote, waiting briefly for it.

    Args:
        path: File the spawning process writes its child's pid into.

    Returns:
        The pid it recorded.
    """
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if path.exists() and path.read_text().strip():
            return int(path.read_text().strip())
        time.sleep(0.05)
    raise AssertionError(f"no pid was recorded at {path}")


def _spawn_orphaned_decoy(tmp_path: Path, tail_argv: list[str], name: str) -> int:
    """Spawn a decoy whose parent is gone, so rule 1 can reach it.

    Under ticket 34 an orphan is a candidate that is untracked **and** whose
    parent is dead. A decoy spawned directly by pytest has the pytest worker
    as its parent, alive for the whole run, so it is spared -- correctly, but
    for a reason that makes a kill assertion unsatisfiable. Routing it through
    a launcher that exits immediately leaves it adopted by PID 1, which is the
    shape a genuinely abandoned server has.

    The launcher records the pid in a file rather than on stdout: the caller
    needs the pid after the launcher has already been reaped, and a file has
    no interleaving to lose it to.

    Args:
        tmp_path: The case's temporary directory (holds the pid file).
        tail_argv: Arguments appended after the decoy's sleep body -- the
            tokens the orphan predicate reads.
        name: Distinguishes the pid file when a case spawns more than one.

    Returns:
        The decoy's pid. It is NOT this process's child, so reap it with
        :func:`_reap_pid`, never ``Popen.wait``.
    """
    pid_path = tmp_path / f"decoy-{name}.pid"
    subprocess.run(
        [
            sys.executable,
            "-c",
            _LAUNCHER,
            str(pid_path),
            sys.executable,
            "-c",
            "import time; time.sleep(30)",
            *tail_argv,
        ],
        check=True,
        timeout=15,
        env=os.environ.copy(),
    )
    return _await_pid_file(pid_path)


def _reap_pid(pid: int) -> None:
    """SIGTERM a pid this process does not own, if it is still there.

    Liveness is probed with signal 0 first, so a pid the OS has already
    recycled for an unrelated process is never signalled.
    """
    try:
        os.kill(pid, 0)
    except OSError:
        return
    try:
        os.kill(pid, 15)
    except OSError:
        pass


def _await_death(pid: int) -> bool:
    """Poll ``ps -p`` until ``pid`` is gone or five seconds pass.

    ``Popen.poll`` is unavailable for these decoys -- they are init's
    children, not this process's -- so ``ps -p`` is the only reading
    available. PID reuse inside the few hundred milliseconds a case runs is
    not a realistic risk, and the tracked-pid cases below never rely on it.
    """
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and _pid_is_alive(pid):
        time.sleep(0.2)
    return not _pid_is_alive(pid)


def test_phase_two_kills_orphan_matching_resolved_workspace(tmp_path):
    """F1 + real production topology: cwd sits above the panther_ivy
    submodule, IVY_WORKSPACE_ROOT is deleted.

    Before B1c, the workspace root never resolved, so Phase 2
    (``_kill_orphans``) was never even called -- the decoy process below
    survives untouched. After B1c the workspace resolves via the ancestor
    walk from cwd, Phase 2 runs, and the decoy (whose ps command line
    carries "ivy_lsp" plus the resolved workspace path, which no PID file
    tracks, **and whose parent is gone**) gets SIGTERM'd.

    The decoy is launched through :func:`_spawn_orphaned_decoy` for that last
    clause: ticket 34 spares a candidate whose parent is alive, and a decoy
    spawned directly by pytest has one.
    """
    require_ps()
    workspace_root = (
        tmp_path / "panther" / "plugins" / "services" / "testers" / "panther_ivy"
    )
    (workspace_root / "protocol-testing").mkdir(parents=True)

    env = _base_env(tmp_path)

    # One PID file of this root for a guaranteed-dead PID, so Phase 1 has
    # deterministic, harmless work before Phase 2.
    dead_pid = 2**31 - 1  # out of range on every real platform; never alive
    assert not _pid_is_alive(dead_pid)
    _seed_pid_file(_root_hash(workspace_root), "sess-dead", dead_pid)

    decoy_pid = _spawn_orphaned_decoy(
        tmp_path,
        [
            "ivy_lsp",  # word-boundary token match
            "--workspace",  # explicit flag the predicate requires
            str(workspace_root),  # ... naming this workspace root
        ],
        "space-form",
    )

    try:
        # Give `ps` a moment to observe the new process.
        time.sleep(0.3)
        assert _pid_is_alive(decoy_pid), "decoy process failed to start"

        proc = _run_hook(tmp_path, env)
        assert proc.returncode == 0, proc.stderr

        # SIGTERM delivery + process exit is not instantaneous.
        assert _await_death(decoy_pid), (
            "Phase 2 did not terminate the decoy orphan -- "
            f"stdout={proc.stdout!r}"
        )

        out = json.loads(proc.stdout) if proc.stdout.strip() else {}
        # "0 orphans killed" also contains the substring "orphans killed"
        # -- assert the count, not just the phrase.
        assert "1 orphans killed" in out.get("systemMessage", "")
    finally:
        _reap_pid(decoy_pid)


def test_phase_two_ignores_embedded_non_word_boundary_match(tmp_path):
    """R10 point 1: a plain substring check would also match
    "my_ivy_lsp_wrapper" -- a process that merely embeds the token, not
    an ivy_lsp process. The word-boundary regex must not match it, so
    this decoy survives even though it passes a well-formed
    ``--workspace <root>`` naming this very workspace: the word boundary
    is the only thing saving it, which is what this test discriminates.

    Since ticket 34 it has a second reason to survive -- pytest is its live
    parent -- so a regression in the word-boundary regex alone would no
    longer reach it. The discriminating case for the regex is now
    ``test_cleanup_ownership.py``'s injected table, where every candidate's
    parentage is stated explicitly.
    """
    require_ps()
    workspace_root = (
        tmp_path / "panther" / "plugins" / "services" / "testers" / "panther_ivy"
    )
    (workspace_root / "protocol-testing").mkdir(parents=True)

    env = _base_env(tmp_path)
    _seed_pid_file(_root_hash(workspace_root), "sess-dead", 2**31 - 1)

    decoy = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import time; time.sleep(30)",
            "my_ivy_lsp_wrapper",  # embeds "ivy_lsp" without a word boundary
            "--workspace",
            str(workspace_root),
        ],
        env=os.environ.copy(),
    )

    try:
        time.sleep(0.3)
        assert _pid_is_alive(decoy.pid), "decoy process failed to start"

        proc = _run_hook(tmp_path, env)
        assert proc.returncode == 0, proc.stderr

        # Give a real Phase 2 (if it wrongly matched) time to act, then
        # assert the decoy is untouched.
        time.sleep(0.5)
        assert decoy.poll() is None, "word-boundary regex wrongly matched"

        out = json.loads(proc.stdout) if proc.stdout.strip() else {}
        assert "orphans killed" not in out.get("systemMessage", "")
    finally:
        if decoy.poll() is None:
            decoy.kill()
        decoy.wait(timeout=5)


def test_phase_two_never_kills_a_live_workers_child_process(tmp_path):
    """R10 point 2: a live ivy_lsp server's ProcessPoolExecutor workers
    inherit its argv under the fork start method and are never
    individually tracked by a PID file. Killing them while their (here,
    also untracked and therefore itself orphan-eligible) parent gets
    reaped would leave a runtime orphan of its own. The predicate must
    drop any candidate whose PPID is also in the matched set: the parent
    decoy gets killed, but its child survives because the parent's PID
    was still a matched candidate at scan time -- a peer session's live
    workers must never be candidates.

    Three levels since ticket 34, because this case asserts a kill: a
    launcher exits at once so the **parent** decoy is adopted by PID 1 and
    therefore eligible under rule 1, and the parent spawns the child. The
    child is spared by the worker rule -- which is checked first, and spares
    it *uncounted*, since its parent being a live candidate would otherwise
    also make it "untracked but parented" and double-count it in the line.
    """
    require_ps()
    workspace_root = (
        tmp_path / "panther" / "plugins" / "services" / "testers" / "panther_ivy"
    )
    (workspace_root / "protocol-testing").mkdir(parents=True)

    env = _base_env(tmp_path)
    _seed_pid_file(_root_hash(workspace_root), "sess-dead", 2**31 - 1)

    child_pid_path = tmp_path / "worker-child.pid"
    parent_pid_path = tmp_path / "worker-parent.pid"
    subprocess.run(
        [
            sys.executable,
            "-c",
            _LAUNCHER,
            str(parent_pid_path),
            sys.executable,
            "-c",
            _ORPHAN_PARENT,
            str(child_pid_path),
            "ivy_lsp",
            "--workspace",
            str(workspace_root),
        ],
        check=True,
        timeout=15,
        env=os.environ.copy(),
    )
    parent_pid = _await_pid_file(parent_pid_path)
    child_pid = _await_pid_file(child_pid_path)

    try:
        time.sleep(0.3)
        assert _pid_is_alive(parent_pid), "parent decoy failed to start"
        assert _pid_is_alive(child_pid), "child decoy failed to start"

        proc = _run_hook(tmp_path, env)
        assert proc.returncode == 0, proc.stderr

        assert _await_death(parent_pid), (
            f"parent decoy survived -- stdout={proc.stdout!r}"
        )
        assert _pid_is_alive(child_pid), (
            "Phase 2 killed a live worker whose parent was also a "
            f"matched candidate -- stdout={proc.stdout!r}"
        )

        out = json.loads(proc.stdout) if proc.stdout.strip() else {}
        assert "1 orphans killed" in out.get("systemMessage", "")
        assert "untracked but parented" not in out.get("systemMessage", ""), (
            "the worker rule spares uncounted -- counting it here would "
            "report every worker as a spared live-parented candidate"
        )
    finally:
        _reap_pid(child_pid)
        _reap_pid(parent_pid)


def _seed_workspace(tmp_path: Path) -> Path:
    """Create the production topology under tmp_path; return the root."""
    workspace_root = (
        tmp_path / "panther" / "plugins" / "services" / "testers" / "panther_ivy"
    )
    (workspace_root / "protocol-testing").mkdir(parents=True)
    return workspace_root


def _seed_dead_pid_file(workspace_root: Path) -> Path:
    """Seed one dead PID file of this root so Phase 1 has work; return it."""
    return _seed_pid_file(_root_hash(workspace_root), "sess-dead", 2**31 - 1)


def _assert_survives(
    decoy: subprocess.Popen, proc: subprocess.CompletedProcess
) -> None:
    """Give a wrongly-matching Phase 2 time to act, then assert no kill."""
    time.sleep(0.5)
    assert decoy.poll() is None, f"decoy was killed -- stdout={proc.stdout!r}"
    out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    assert "orphans killed" not in out.get("systemMessage", "")


def _reap(decoy: subprocess.Popen) -> None:
    if decoy.poll() is None:
        decoy.kill()
    decoy.wait(timeout=5)


def test_phase_two_spares_a_tracked_live_process(tmp_path):
    """A tracked live process survives the sweep.

    The tracked-set exclusion is the only thing standing between this
    hook and a peer session's own healthy ivy_lsp server, and it had zero
    coverage: every prior test's decoy was untracked. This decoy carries
    the exact argv the predicate matches (`ivy_lsp --workspace <root>`)
    and differs from a kill-eligible orphan in one respect only -- a PID
    file naming it.

    Since ticket 34 it differs in a second respect as well: pytest is its
    live parent, which spares it on its own. The two conjuncts are separated
    in ``test_cleanup_ownership.py``, where a tracked candidate is given a
    dead parent and is still spared.
    """
    require_ps()
    workspace_root = _seed_workspace(tmp_path)
    env = _base_env(tmp_path)
    _seed_dead_pid_file(workspace_root)

    decoy = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import time; time.sleep(30)",
            "ivy_lsp",
            "--workspace",
            str(workspace_root),
        ],
        env=os.environ.copy(),
    )

    try:
        time.sleep(0.3)
        assert _pid_is_alive(decoy.pid), "decoy process failed to start"
        # This root's hash, so Phase 1 reaches the file and must keep it.
        tracked = _seed_pid_file(_root_hash(workspace_root), "sess-tracked", decoy.pid)

        proc = _run_hook(tmp_path, env)
        assert proc.returncode == 0, proc.stderr
        _assert_survives(decoy, proc)
        assert tracked.exists(), "Phase 1 unlinked a live PID file"
    finally:
        _reap(decoy)


def test_phase_two_spares_a_process_whose_binary_lives_under_the_root(tmp_path):
    """C1: an executable installed under the workspace root is not a match.

    Serena's LSP-mode child runs
    ``<root>/submodules/panther-serena/.venv/bin/ivy_lsp``: the token
    matches on a word boundary and the root appears in its argv purely
    because its virtualenv lives there. It has no PID file (Serena never
    writes one) and its parent (`serena-mcp-server --project <root>`)
    carries no ``ivy_lsp`` token, so neither the tracked-set nor the PPID
    exclusion protects it. Only the ``--workspace`` requirement does.

    Ticket 34 adds a live parent here too (pytest's), so this case no longer
    isolates the ``--workspace`` requirement on its own; the isolated form is
    in ``test_cleanup_ownership.py``.
    """
    require_ps()
    workspace_root = _seed_workspace(tmp_path)
    env = _base_env(tmp_path)
    _seed_dead_pid_file(workspace_root)

    venv_bin = workspace_root / "submodules" / "panther-serena" / ".venv" / "bin"
    venv_bin.mkdir(parents=True)
    fake_binary = venv_bin / "ivy_lsp"
    fake_binary.write_text("import time\ntime.sleep(30)\n")

    decoy = subprocess.Popen(
        [sys.executable, str(fake_binary)], env=os.environ.copy()
    )

    try:
        time.sleep(0.3)
        assert _pid_is_alive(decoy.pid), "decoy process failed to start"

        proc = _run_hook(tmp_path, env)
        assert proc.returncode == 0, proc.stderr
        _assert_survives(decoy, proc)
    finally:
        _reap(decoy)


def test_phase_two_spares_a_workspace_flag_naming_a_sibling_root(tmp_path):
    """C1: ``<root>-other`` shares the root's prefix but is not the root.

    A substring test cannot tell the two apart; comparing the realpath of
    the flag's argument can.

    Ticket 34 adds a live parent here too (pytest's), so the sibling-root
    rule is no longer the only thing saving this decoy.
    """
    require_ps()
    workspace_root = _seed_workspace(tmp_path)
    env = _base_env(tmp_path)
    _seed_dead_pid_file(workspace_root)

    decoy = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import time; time.sleep(30)",
            "ivy_lsp",
            "--workspace",
            f"{workspace_root}-other",
        ],
        env=os.environ.copy(),
    )

    try:
        time.sleep(0.3)
        assert _pid_is_alive(decoy.pid), "decoy process failed to start"

        proc = _run_hook(tmp_path, env)
        assert proc.returncode == 0, proc.stderr
        _assert_survives(decoy, proc)
    finally:
        _reap(decoy)


def test_phase_two_kills_orphan_with_equals_form_workspace_flag(tmp_path):
    """``--workspace=<root>`` is the same instruction as ``--workspace <root>``.

    Parsing only the space-separated form would let a genuine orphan
    accumulate across sessions, which is the failure Phase 2 exists to
    prevent.

    Like its space-form sibling, the decoy is launched through a parent that
    exits at once: since ticket 34 a candidate with a live parent is spared,
    so a pytest-parented decoy could not reach the kill this case asserts.
    """
    require_ps()
    workspace_root = _seed_workspace(tmp_path)
    env = _base_env(tmp_path)
    _seed_dead_pid_file(workspace_root)

    decoy_pid = _spawn_orphaned_decoy(
        tmp_path,
        ["ivy_lsp", f"--workspace={workspace_root}"],
        "equals-form",
    )

    try:
        time.sleep(0.3)
        assert _pid_is_alive(decoy_pid), "decoy process failed to start"

        proc = _run_hook(tmp_path, env)
        assert proc.returncode == 0, proc.stderr

        assert _await_death(decoy_pid), (
            f"equals-form --workspace was not matched -- stdout={proc.stdout!r}"
        )

        out = json.loads(proc.stdout) if proc.stdout.strip() else {}
        assert "1 orphans killed" in out.get("systemMessage", "")
    finally:
        _reap_pid(decoy_pid)


def test_names_workspace_root_ignores_empty_and_relative_workspace_values(
    tmp_path, monkeypatch
):
    """R19: ``--workspace=`` (empty) and ``--workspace .`` never name the root.

    ``os.path.realpath`` resolves both against the hook's own cwd, and in a
    standalone-Ivy session that cwd *is* the workspace root -- so without a
    guard both false-match and Phase 2 kills a process that never claimed
    the root. No launcher emits either form (``start-ivy-server.sh`` passes
    the realpath'd absolute root; Serena passes no flag), so only an
    absolute value is comparable. The positive control pins that the
    absolute form still matches.
    """
    mod = _load_module()
    root = tmp_path / "panther_ivy"
    root.mkdir()
    real_root = os.path.realpath(root)
    monkeypatch.chdir(root)

    assert mod._names_workspace_root(f"ivy_lsp --workspace {real_root}", real_root)
    assert not mod._names_workspace_root("ivy_lsp --workspace=", real_root)
    assert not mod._names_workspace_root("ivy_lsp --workspace .", real_root)


class TestPsUnavailableWarning:
    """Phase 2's ``except OSError: return 0`` on the ``ps`` subprocess call
    made "ps is unavailable" indistinguishable from "nothing to kill" --
    both produce ``0``. A monkeypatched, subprocess-free ``subprocess.run``
    exercises the exact OSError path without depending on the real ``ps``
    binary being absent (it never is in CI/dev).

    Since ticket 34 the ``ps`` call lives in ``_ps_snapshot`` and the counts
    are a ``(killed, parented)`` pair; the path under test is unchanged, and
    ``test_cleanup_ownership.py`` covers the snapshot helper directly.
    """

    def test_kill_orphans_warns_when_ps_raises_oserror(self, monkeypatch):
        sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))
        from lib.hook_utils import drain_warnings  # noqa: E402 (path-dependent import)

        mod = _load_module()

        def _raise_oserror(*args, **kwargs):
            raise OSError("ps: command not found")

        monkeypatch.setattr(mod.subprocess, "run", _raise_oserror)

        assert mod._kill_orphans("/some/workspace/root") == (0, 0)
        warnings = drain_warnings()
        assert any("ps unavailable" in w for w in warnings), warnings


# ---------------------------------------------------------------------------
# hook-to-tool-contract ticket 14 (2026-09-11): the indexing-wait / stale-pids
# pair.
#
# The ticket was charted as a race -- this hook "unlinks the very log
# mcp/indexing-wait.py polls". Measurement refuted that: the link sweep this
# hook then had unlinked only when the target's PID was DEAD, and [MCP-READY]
# is only ever written by a LIVE server, so the two could not contend over a
# file that mattered. The sweep running first was a correct dependency, not a
# hazard.
#
# What was real: this hook carries no matcher, so its whole main() ran on every
# /compact -- including a SIGTERM sweep and a reset of indexing-ready.py's
# anti-deadlock deny counter.
# ---------------------------------------------------------------------------


def _prepare_env(tmp_path, monkeypatch):
    """The sessions directory the hook walks; ``conftest.py`` has redirected it already."""
    return _sessions_dir()


class TestSessionScoping:
    """``compact`` is a context boundary, not a session start."""

    def test_compact_is_not_a_new_session(self):
        mod = _load_module()
        assert mod._is_new_session({"source": "compact"}) is False

    @pytest.mark.parametrize("origin", ["startup", "resume", "fork", "clear", ""])
    def test_every_other_observed_source_is_a_new_session(self, origin):
        """This hook was the precedent, and two later sources proved it right.

        ``fork`` is real (measured across 121 recorded sessions) and the neighbours' old
        ``startup|resume`` matcher silently excluded it -- which is why they were moved onto
        this hook's negative predicate in ticket 16, and the matcher no longer exists.

        ``clear`` (ticket 17) is the stronger vindication: a **fifth** source, unknown to
        anyone when this predicate was written, handled correctly by it anyway because it
        tests "not ``compact``". ``""`` is the same argument at the limit -- it is how
        ``observability/observe.py`` records an absent ``source`` field.
        """
        mod = _load_module()
        assert mod._is_new_session({"source": origin}) is True

    def test_an_unknown_source_keeps_the_full_sweep(self):
        """The predicate tests "not compact" rather than listing the positives,
        so a value Claude Code adds later degrades to today's behaviour.
        """
        mod = _load_module()
        assert mod._is_new_session({"source": "teleported"}) is True
        assert mod._is_new_session({}) is True

    def test_compact_skips_the_sigterm_sweep(self, tmp_path, monkeypatch):
        """The gate reaches ``main()``, not just ``_is_new_session``.

        The sibling tests above pin the predicate; this is the only case that drives
        ``main()`` and observes that ``_kill_orphans`` is never called on a compaction.
        It was previously carried by a deny-counter test, whose counter half went with
        the counter (Task 7); the kill half is about ``_is_new_session`` and stays.
        """
        _prepare_env(tmp_path, monkeypatch)
        mod = _load_module()
        killed = []
        monkeypatch.setattr(mod, "read_stdin", lambda: {"source": "compact"})
        monkeypatch.setattr(mod, "launcher_workspace_root", lambda: tmp_path)
        monkeypatch.setattr(
            mod, "_kill_orphans", lambda root, **_: (killed.append(root), (0, 0))[1]
        )

        mod.main()

        assert killed == [], "compact must not run the SIGTERM sweep"

    def test_a_session_start_runs_the_sigterm_sweep(self, tmp_path, monkeypatch):
        """The other half of the gate: a real session start still sweeps.

        Without this, a predicate inverted in ``main()`` would pass every test in this
        class -- the compact case asserts an absence, and an absence is what a hook that
        never sweeps at all also produces.
        """
        _prepare_env(tmp_path, monkeypatch)
        mod = _load_module()
        killed = []
        monkeypatch.setattr(mod, "read_stdin", lambda: {"source": "startup"})
        monkeypatch.setattr(mod, "launcher_workspace_root", lambda: tmp_path)
        monkeypatch.setattr(
            mod, "_kill_orphans", lambda root, **_: (killed.append(root), (0, 0))[1]
        )

        mod.main()

        assert killed == [str(tmp_path)]

    @pytest.mark.parametrize("source", ["startup", "compact"])
    def test_another_sessions_side_state_is_left_however_old(
        self, tmp_path, monkeypatch, capsys, source
    ):
        """A session's start removes nothing another session keeps.

        A peer idle for seven hours still has its side-state after this hook runs,
        and so has the caller: age says nothing about whether an owner is done with
        it, since a ``--resume`` reuses the session id. A session's side-state is kept
        as long as the session's folder is, and nothing removes a piece of it sooner.
        The line says nothing of side-state either.

        **Both sources**: a startup and a compaction leave it alike.

        ``_kill_orphans`` is monkeypatched away because the sandbox refuses the process
        table; this case is about what the hook leaves, not about ``ps``.
        """
        import os
        import time

        _prepare_env(tmp_path, monkeypatch)
        mod = _load_module()  # inserts hooks/scripts on sys.path for the import below

        from lib.side_state import SESSION_ACTIVITY, side_state

        side_state({"session_id": "own"}).touch(SESSION_ACTIVITY)
        side_state({"session_id": "idle"}).touch(SESSION_ACTIVITY)
        ancient = time.time() - 7 * 3600
        for p in sorted(tmp_path.rglob("*"), reverse=True):
            os.utime(p, (ancient, ancient))
        monkeypatch.setattr(
            mod, "read_stdin", lambda: {"session_id": "own", "source": source}
        )
        monkeypatch.setattr(mod, "launcher_workspace_root", lambda: tmp_path)
        monkeypatch.setattr(mod, "_kill_orphans", lambda root, **_: (0, 0))

        mod.main()

        out = capsys.readouterr().out
        assert "side-state" not in out, out
        assert side_state({"session_id": "own"}).read(SESSION_ACTIVITY) is True
        assert side_state({"session_id": "idle"}).read(SESSION_ACTIVITY) is True

    def test_compact_still_sweeps_pidfiles(self, tmp_path, monkeypatch):
        """Row (a) is deliberately NOT gated: a dead server's PID file is still
        stale at a compaction, and clearing it is what keeps a reader of this
        session's PID files from counting a server that is gone.

        The verdict is stubbed as a definite ``"dead"`` since ticket 34: only
        that unlinks, and ``"unknown"`` would now keep the file.
        """
        _prepare_env(tmp_path, monkeypatch)
        pidfile = _seed_pid_file(_root_hash(tmp_path), "sid", 999999)
        mod = _load_module()
        monkeypatch.setattr(mod, "read_stdin", lambda: {"source": "compact"})
        # The lookup runs in the shared liveness module, so the verdict goes there.
        monkeypatch.setitem(
            mod.pid_state_within.__globals__, "pid_state", lambda pid, **_: "dead"
        )
        monkeypatch.setattr(mod, "launcher_workspace_root", lambda: tmp_path)

        mod.main()

        assert not pidfile.exists()


def test_a_log_link_whose_owner_is_dead_is_left_alone(tmp_path, monkeypatch):
    """No hook reads a ``-latest.log`` link, so this hook has nothing to keep honest there.

    A link still on disk -- one a launcher of an older plugin snapshot wrote -- is left where it
    is, whatever became of the server it names and wherever ``IVY_MCP_LOG_PATH`` points.
    """
    _prepare_env(tmp_path, monkeypatch)
    target = tmp_path / "ivy-mcp-2026-09-11T00-00-00-999999.log"
    target.write_text("[MCP-READY]\n")
    link = tmp_path / "ivy-mcp-latest.log"
    link.symlink_to(target)
    monkeypatch.setenv("IVY_MCP_LOG_PATH", str(link))
    mod = _load_module()
    monkeypatch.setattr(mod, "read_stdin", lambda: {"source": "compact"})
    # The lookup runs in the shared liveness module, so the verdict goes there.
    monkeypatch.setitem(
        mod.pid_state_within.__globals__, "pid_state", lambda pid, **_: "dead"
    )
    monkeypatch.setattr(mod, "launcher_workspace_root", lambda: None)

    mod.main()

    assert link.is_symlink()


class TestLspModeIsNeverAKillCandidate:
    """Ticket 09 exempted ``lsp-*`` from termination in ``cleanup/ivy-lsp.py``
    and ticket 14 asked whether that reasoning must reach this hook. It need
    not: ``scripts/start-ivy-server.sh`` gives ``--workspace`` to its MCP-mode
    exec only (:219/:223/:226), never to LSP mode (:207/:211/:214), and
    ``_names_workspace_root`` requires that flag.

    The defence is therefore an argv convention living in another file. These
    tests pin it, so adding ``--workspace`` to the LSP-mode exec fails here
    instead of silently making a Claude-Code-owned language server killable.
    """

    def test_lsp_mode_command_line_does_not_name_the_workspace(self, tmp_path):
        mod = _load_module()
        real_root = os.path.realpath(str(tmp_path))
        lsp_mode_argv = f"{tmp_path}/.venv/bin/ivy_lsp"
        assert mod._names_workspace_root(lsp_mode_argv, real_root) is False

    def test_mcp_mode_command_line_does_name_the_workspace(self, tmp_path):
        mod = _load_module()
        real_root = os.path.realpath(str(tmp_path))
        mcp_mode_argv = f"{tmp_path}/.venv/bin/ivy_lsp --mcp --workspace {tmp_path}"
        assert mod._names_workspace_root(mcp_mode_argv, real_root) is True


_SESSION = "11111111-1111-4111-8111-111111111111"


def _emitted(capsys) -> str:
    """The `systemMessage` of the envelope ``main()`` just printed."""
    out = capsys.readouterr().out.strip()
    assert out, "the hook emitted nothing"
    return json.loads(out.splitlines()[-1]).get("systemMessage", "")


class TestAKillOnlySweepIsReported:
    """A sweep whose only act was a kill says so, and needs nothing on disk first.

    Such a sweep used to report `[ivy-noop]`, because `orphans_killed` was
    absent from the `reportable` disjunction while appearing in the noop text.
    And the orphan sweep must run on a session whose sessions directory holds
    nothing yet: the PID-file walks read an absent directory as empty.

    No `ps` anywhere in this class: `_kill_orphans` is patched, so it runs
    where ``ps`` cannot be read.
    """

    def test_a_kill_only_sweep_is_not_a_noop(self, tmp_path, monkeypatch, capsys):
        sessions = _prepare_env(tmp_path, monkeypatch)
        mod = _load_module()
        swept: list[str] = []
        monkeypatch.setattr(
            mod, "read_stdin", lambda: {"session_id": _SESSION, "source": "startup"}
        )
        monkeypatch.setattr(mod, "launcher_workspace_root", lambda: tmp_path)
        monkeypatch.setattr(
            mod, "_kill_orphans", lambda root, **_: (swept.append(root), (1, 0))[1]
        )
        assert not sessions.exists()

        mod.main()

        message = _emitted(capsys)
        assert swept == [str(tmp_path)], "the orphan sweep did not run"
        assert "[ivy-cleanup]" in message, message
        assert "1 orphans killed" in message, message
        assert "[ivy-noop]" not in message, message


class TestPhaseOneJudgesThisRootsFilesOnly:
    """Phase 1 looks at the PID files of this workspace root and no other.

    Several roots can share one sessions directory, and a PID file's name
    carries the hash of the root its server serves. Another root's file is left
    for a session of that root, and the line counts it; with no workspace root
    there is no hash to match, so no file is looked at. Liveness is stubbed as
    a definite ``"dead"``, recorded per pid: no real ``ps``.
    """

    #: Twelve hex characters that are not the hash of any root these cases use.
    _OTHER_HASH = "0123456789ab"

    @staticmethod
    def _dead_and_asked(monkeypatch, mod) -> list[int]:
        asked: list[int] = []
        monkeypatch.setitem(
            mod.pid_state_within.__globals__,
            "pid_state",
            lambda pid, **_: (asked.append(pid), "dead")[1],
        )
        return asked

    def _drive(self, monkeypatch, mod, root) -> None:
        monkeypatch.setattr(mod, "read_stdin", lambda: {"source": "compact"})
        monkeypatch.setattr(mod, "launcher_workspace_root", lambda: root)
        mod.main()

    def test_another_roots_dead_file_is_kept_and_counted(
        self, tmp_path, monkeypatch, capsys
    ):
        _prepare_env(tmp_path, monkeypatch)
        own = _seed_pid_file(_root_hash(tmp_path), "sess-own", 900101)
        other = _seed_pid_file(self._OTHER_HASH, "sess-other", 900102)
        mod = _load_module()
        asked = self._dead_and_asked(monkeypatch, mod)

        self._drive(monkeypatch, mod, tmp_path)

        message = _emitted(capsys)
        assert not own.exists()
        assert other.exists(), "this root's sweep unlinked another root's PID file"
        assert asked == [900101], "another root's server was looked up"
        assert "1 stale PIDs cleared" in message, message
        assert "1 PID file(s) of another workspace root left" in message, message

    def test_another_roots_file_alone_leaves_a_noop_that_counts_it(
        self, tmp_path, monkeypatch, capsys
    ):
        """Another root's files are not this sweep's to judge, so they make no run reportable."""
        _prepare_env(tmp_path, monkeypatch)
        other = _seed_pid_file(self._OTHER_HASH, "sess-other", 900102)
        mod = _load_module()
        asked = self._dead_and_asked(monkeypatch, mod)

        self._drive(monkeypatch, mod, tmp_path)

        message = _emitted(capsys)
        assert other.exists()
        assert asked == []
        assert "[ivy-noop]" in message, message
        assert "; 1 of another workspace root left)" in message, message

    @pytest.mark.parametrize(("minutes", "kept"), [(0, True), (4, True), (6, False)])
    def test_an_empty_file_is_kept_while_it_is_young(
        self, tmp_path, monkeypatch, capsys, minutes, kept
    ):
        """A launcher makes its PID file a moment before the PID is in it, or ends in between."""
        _prepare_env(tmp_path, monkeypatch)
        empty = _seed_pid_file(_root_hash(tmp_path), "sess-own", 900101)
        empty.write_text("")
        unreadable = _seed_pid_file(_root_hash(tmp_path), "sess-own", 900102)
        unreadable.write_text("not a pid\n")
        for path in (empty, unreadable):
            os.utime(path, (time.time() - 60 * minutes,) * 2)
        mod = _load_module()
        asked = self._dead_and_asked(monkeypatch, mod)

        self._drive(monkeypatch, mod, tmp_path)

        message = _emitted(capsys)
        assert empty.exists() is kept
        assert unreadable.exists(), "a file with bytes in it is not an abandoned one"
        assert asked == []
        assert ("[ivy-noop]" if kept else "1 stale PIDs cleared") in message, message

    def test_no_workspace_root_looks_at_no_file(self, tmp_path, monkeypatch):
        """Without a root no file can be told to be this root's, a dead one included."""
        _prepare_env(tmp_path, monkeypatch)
        pidfile = _seed_pid_file(_root_hash(tmp_path), "sess-own", 900101)
        mod = _load_module()
        asked = self._dead_and_asked(monkeypatch, mod)
        monkeypatch.setattr(mod, "launcher_workspace_root", lambda: None)

        assert mod._clear_dead_pidfiles() == (0, [], 0)
        assert mod._other_root_pid_files() == 0
        assert pidfile.exists()
        assert asked == []

    def test_no_workspace_root_says_no_file_was_walked(self, tmp_path, monkeypatch, capsys):
        """A run that looked at nothing does not read as one that found nothing stale."""
        _prepare_env(tmp_path, monkeypatch)
        _seed_pid_file(_root_hash(tmp_path), "sess-own", 900101)
        mod = _load_module()
        self._dead_and_asked(monkeypatch, mod)

        self._drive(monkeypatch, mod, None)

        message = _emitted(capsys)
        assert "[ivy-noop] no workspace root, so no PID file was walked" in message, message
        assert "no stale PIDs" not in message, message


_POINTER_START = "Mon Oct  5 10:12:49 2026"
_POINTER_PID = 9_000_123


class TestTheLanguageServerPointerSweep:
    """A pointer the ``.lsp.json`` launcher left goes once no reader can trust it: its Claude Code
    process's record is gone or carries another start, or that process is definitely dead. A live
    process keeps it, through a ``/clear`` too, and so does one whose liveness could not be told.
    Liveness is stubbed, as for the PID files: no real ``ps``.
    """

    def _sweep(self, tmp_path, monkeypatch, capsys, *, state, record_start):
        _prepare_env(tmp_path, monkeypatch)
        runtime = Path(os.environ["IVY_LSP_RUNTIME_DIR"])
        runtime.mkdir(parents=True, exist_ok=True)
        config = tmp_path / "claude-config"
        (config / "sessions").mkdir(parents=True)
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
        if record_start is not None:
            (config / "sessions" / f"{_POINTER_PID}.json").write_text(
                json.dumps({"pid": _POINTER_PID, "sessionId": "s", "procStart": record_start})
            )
        pointer = runtime / f"ivy-lsp-468dbde5ba31-{_POINTER_PID}.pointer"
        pointer.write_text(f"procStart={_POINTER_START}\nlog=/nowhere/ivy-lsp-t-1.log\n")
        mod = _load_module()
        monkeypatch.setattr(mod, "read_stdin", lambda: {"source": "compact"})
        asked: list[int] = []
        monkeypatch.setitem(
            mod.pid_state_within.__globals__,
            "pid_state",
            lambda pid, **_: (asked.append(pid), state)[1],
        )
        monkeypatch.setattr(mod, "launcher_workspace_root", lambda: None)
        mod.main()
        return pointer, _emitted(capsys), asked

    def test_a_live_process_keeps_its_pointer(self, tmp_path, monkeypatch, capsys):
        pointer, message, _ = self._sweep(
            tmp_path, monkeypatch, capsys, state="alive", record_start=_POINTER_START
        )
        assert pointer.exists()
        assert "pointer" not in message, message

    def test_a_dead_process_loses_its_pointer(self, tmp_path, monkeypatch, capsys):
        pointer, message, _ = self._sweep(
            tmp_path, monkeypatch, capsys, state="dead", record_start=_POINTER_START
        )
        assert not pointer.exists()
        assert "1 stale Language Server pointer(s) removed" in message, message

    @pytest.mark.parametrize("record_start", [None, "Tue Oct  6 08:00:00 2026"])
    def test_a_process_whose_record_is_gone_or_restarted_loses_it_without_ps(
        self, tmp_path, monkeypatch, capsys, record_start
    ):
        pointer, message, asked = self._sweep(
            tmp_path, monkeypatch, capsys, state="alive", record_start=record_start
        )
        assert not pointer.exists()
        assert _POINTER_PID not in asked
        assert "1 stale Language Server pointer(s) removed" in message, message

    def test_an_undetermined_process_keeps_its_pointer_and_says_so(
        self, tmp_path, monkeypatch, capsys
    ):
        pointer, message, _ = self._sweep(
            tmp_path, monkeypatch, capsys, state="unknown", record_start=_POINTER_START
        )
        assert pointer.exists()
        assert "1 Language Server pointer(s) kept: liveness undetermined" in message, message
