#!/usr/bin/env python3
"""One-command wire probe: did a hook's ``additionalContext`` reach a model?

Runs one headless ``claude -p`` case with the plugin loaded from ``--plugin-dir``,
then scores it from the three channels that were measured to be distinct on
Claude Code 2.1.267 (``.scratch/hook-tool-contract/research/01-delivery-by-event.md``):

* **load** -- the stream's ``init`` event must list the plugin; otherwise the run
  is void and the script exits 2. It never skips.
* **emission** -- ``--debug-file`` lines (``-p`` writes no per-session debug file
  under ``~/.claude/debug``) and ``hook_success`` transcript attachments.
* **delivery** -- a ``hook_additional_context`` attachment carrying the
  discriminator in the parent transcript, or in a subagent transcript.

Usage::

    wire-probe.py run --case laws
    wire-probe.py run --prompt "..." --token "grep-unique text" --expect-delivery parent
    wire-probe.py score --run ~/.claude/panther-ivy-plugin/probes/<run-dir>
    wire-probe.py list-cases

Run the ``run`` subcommand with the Bash sandbox OFF: ``claude -p`` needs
``~/.claude/projects`` and the plugin's servers need the network. ``score`` and
``--dry-run`` work inside the sandbox.

Exit codes: 0 PASS, 1 FAIL (plugin loaded, expectation unmet), 2 VOID (the run
says nothing about the plugin: it did not load, a rate limit was hit, the
session was not ready, or the harness erred), 3 INCONCLUSIVE
(``error_max_turns`` -- never a verdict).
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
CASES_DIR = Path(__file__).resolve().parent / "cases"
DEFAULT_OUT_ROOT = Path.home() / ".claude" / "panther-ivy-plugin" / "probes"
PROJECTS_DIR = Path.home() / ".claude" / "projects"

# The judge is a package beside this script. Every caller loads the script by its path, so the
# script puts its own directory on ``sys.path`` before importing it.
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

# All four exit codes stay names of this script: its callers read them here.
from wire_probe import EXIT_FAIL, EXIT_INCONCLUSIVE, EXIT_PASS, EXIT_VOID, judge  # noqa: E402, F401
from wire_probe import ClaudeCLI, Session  # noqa: E402
from wire_probe._judge import _CHECK_KEYS, _TURN_ITEM_KEYS, _compiles, _turn_items  # noqa: E402


# --------------------------------------------------------------------------- cases


def load_case(name: str) -> dict:
    """Load a case file from ``scripts/probe/cases/<name>.json``.

    Args:
        name: Case basename without extension.

    Returns:
        The parsed case dictionary.

    Raises:
        SystemExit: When the case file does not exist or is not valid JSON.
    """
    path = CASES_DIR / f"{name}.json"
    if not path.exists():
        sys.exit(f"VOID: no case file {path}")
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        sys.exit(f"VOID: case {path} is not valid JSON: {exc}")


def plugin_name(plugin_dir: Path) -> str:
    """Return the ``name`` declared in the plugin manifest under ``plugin_dir``."""
    manifest = plugin_dir / ".claude-plugin" / "plugin.json"
    try:
        return json.loads(manifest.read_text())["name"]
    except (OSError, KeyError, json.JSONDecodeError) as exc:
        sys.exit(f"VOID: cannot read plugin name from {manifest}: {exc}")


# ----------------------------------------------------------------------------- run


def _build_command(
    spec: dict,
    sid: str,
    out: Path,
    resume_from: str | None = None,
    fork: bool = True,
) -> list[str]:
    cmd = [
        "claude",
        "-p",
        "--plugin-dir",
        spec["plugin_dir"],
        "--permission-mode",
        "default",
        "--output-format",
        "stream-json",
        "--verbose",
        "--max-turns",
        str(spec["max_turns"]),
        "--debug-file",
        str(out / "debug.txt"),
    ]
    if spec.get("settings_file"):
        cmd += ["--settings", spec["settings_file"]]
    if resume_from and fork:
        # A fork is definitionally a resume that gets a new session id ("--fork-session: when
        # resuming, create a new session ID instead of reusing the original", CLI 2.1.268).
        # Measured 2026-09-11 on that CLI: `--session-id` SURVIVES `--fork-session`, so the
        # fork's id is the one requested above rather than one the CLI invents -- which is what
        # lets a case assert against the fork's own observability directory. Also measured: this
        # gesture emits `fork` ALONE, with no accompanying `resume` row.
        cmd += ["--session-id", sid, "--resume", resume_from, "--fork-session"]
    elif resume_from:
        # `seed.fork: false` -- a plain resume, which REUSES the original id. `--session-id` is
        # deliberately omitted: the resumed session's identity comes from `--resume`, and asking
        # for both invites a conflict over which wins. The caller sets `sid = seed_sid` so
        # `{sid}` and `{seed_sid}` expand to the same value, which for ticket 18 is the whole
        # condition under test -- a session meeting a flag stamped with its own id.
        cmd += ["--resume", resume_from]
    else:
        cmd += ["--session-id", sid]
    if spec.get("messages"):
        cmd += ["--input-format", "stream-json"]
    if spec.get("allowed_tools"):
        cmd += ["--allowedTools", spec["allowed_tools"]]
    for extra_dir in spec.get("add_dirs", []):
        cmd += ["--add-dir", extra_dir]
    if spec.get("prompt") and not spec.get("messages"):
        cmd.insert(2, spec["prompt"])
    return cmd


#: The message line that arms a case's seeds between turns instead of sending anything.
ARM_DIRECTIVE = "ARM"

#: The message-line prefix that SIGKILLs this session's own server of one mode between turns.
KILL_DIRECTIVE = "KILL:"
KILL_MODES = ("mcp", "lsp")

# ``start-ivy-server.sh`` names every PID file ``<mode>-<ws hash>-<session tag>-<pid>.pid``. An LSP
# never reliably carries the probe's session id -- the runtime hands ``lspServers`` none, so its
# launcher takes an inherited variable or a shared hint file (Statusline Repair ticket 40, item 7)
# -- so the lsp rule matches any tag, and the run's own observability directory is what makes the
# file this run's: an LSP that borrowed an id files under that id's folder, so every folder of the
# run's sessions directory is looked in.
_LSP_PID_FILE = re.compile(r"^lsp-[0-9a-f]{12}-.+-(\d+)\.pid$")


def _server_pid_pattern(mode: str, sid: str) -> re.Pattern[str]:
    """The name of this session's PID file for one server mode, anchored.

    ``mcp`` is ``lib.server_evidence.own_pid_file`` itself, the one rule the readiness readers and
    the SessionEnd kill share, imported here rather than copied so the three cannot disagree on
    which server a session owns. It is imported lazily: the harness stays standard-library-only for
    every run that kills nothing, and ``hooks/scripts`` is this checkout's (or archive's) own.

    Args:
        mode: ``"mcp"`` or ``"lsp"``.
        sid: This run's session id.

    Returns:
        A pattern whose last group is the PID in the name.
    """
    if mode == "lsp":
        return _LSP_PID_FILE
    hooks = str(PLUGIN_ROOT / "hooks" / "scripts")
    if hooks not in sys.path:
        sys.path.insert(0, hooks)
    from lib.server_evidence import own_pid_file  # pyright: ignore[reportMissingImports]

    return own_pid_file(sid)


def _run_sessions_dir(spec: dict) -> Path:
    """The sessions directory of the run's observability directory, refused unless it is the run's.

    The effective ``IVY_OBSERVABILITY_DIR`` is the case's own value when it sets one, else the
    run's ``obs`` directory, which the harness sets for every case. PID files live in the Session
    folders under it, so a value outside the run's own directories -- the run directory and its
    scratch -- could name a live peer's server.

    Args:
        spec: The case, with ``obs_dir`` set (``<run>/obs``), ``scratch_dir`` when it has one, and
            its ``env`` expanded.

    Returns:
        ``<observability dir>/sessions``.

    Raises:
        ValueError: The observability directory is in neither of the run's own directories.
    """
    if not spec.get("obs_dir"):
        raise ValueError("KILL needs the run's observability directory, and the case has none yet")
    owned = [Path(spec["obs_dir"]).resolve().parent]
    if spec.get("scratch_dir"):
        owned.append(Path(spec["scratch_dir"]).resolve())
    raw = (spec.get("env") or {}).get("IVY_OBSERVABILITY_DIR") or spec["obs_dir"]
    obs = Path(raw).resolve()
    if not any(obs.is_relative_to(d) for d in owned):
        raise ValueError(
            f"KILL needs the run's own observability directory; IVY_OBSERVABILITY_DIR is {raw!r}, "
            f"outside the run directory and its scratch ({', '.join(str(d) for d in owned)})"
        )
    return obs / "sessions"


def _kill_server(spec: dict, mode: str, harness_pid: int | None = None) -> list[str]:
    """SIGKILL this session's one live server of ``mode``, named by its PID file in the run.

    Statusline Repair ticket 40, item 3 (31's ruling R8; plan-time ruling P1). The driver calls this
    on a ``KILL:<mode>`` line. SIGKILL, not SIGTERM: no ``atexit`` runs, so a killed LSP's sidecar
    port file survives, fresh and refusing -- the state ticket 42(b)'s three-strike deny needs.

    The PID files are read from the run's own Session folders (:func:`_run_sessions_dir`), or a
    stray match could be a live peer's server: ``mcp`` from this session's folder, ``lsp`` from
    every folder of the run. A file whose process is dead is skipped and named, a file naming the
    harness or the ``{live_pid}`` sleeper is spared and named, and exactly one live file must remain.

    Args:
        spec: The case, with ``obs_dir``, ``session_id`` and ``env`` set; ``live_pid`` when the
            run has a sleeper.
        mode: ``"mcp"`` or ``"lsp"``.
        harness_pid: The PID never to signal; this process's when omitted.

    Returns:
        One line per action and per skipped or spared file, for the run log.

    Raises:
        ValueError: The observability directory is not the run's, or not exactly one live file
            matches. Nothing is signalled then.
    """
    sessions = _run_sessions_dir(spec)
    sid = spec.get("session_id") or ""
    pid_dir = sessions / sid if mode == "mcp" else sessions
    candidates = sorted(pid_dir.glob(f"{mode}-*.pid") if mode == "mcp" else pid_dir.glob(f"*/{mode}-*.pid"))
    pattern = _server_pid_pattern(mode, sid)
    spared_pids = {harness_pid or os.getpid(): "the harness"}
    if spec.get("live_pid"):
        spared_pids[int(spec["live_pid"])] = "{live_pid}"
    live: list[tuple[Path, int]] = []
    notes: list[str] = []
    for path in candidates:
        if not pattern.match(path.name):
            continue
        try:
            pid = int(path.read_text().strip())
        except (OSError, ValueError):
            notes.append(f"skipped unreadable: {path.name}")
            continue
        if pid in spared_pids:
            notes.append(f"spared: {path.name} ({spared_pids[pid]})")
            continue
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            notes.append(f"skipped dead: {path.name}")
            continue
        except PermissionError:
            pass  # alive, and the SIGKILL below will say whether it can be signalled
        live.append((path, pid))
    if len(live) != 1:
        found = ", ".join(p.name for p, _ in live) or "none"
        raise ValueError(
            f"KILL:{mode} needs exactly one live {mode} server PID file in {pid_dir}; "
            f"found {len(live)} ({found}){'; ' + '; '.join(notes) if notes else ''}"
        )
    path, pid = live[0]
    os.kill(pid, signal.SIGKILL)
    return [f"KILL:{mode} SIGKILLed PID {pid} ({path.name})", *notes]


def _arm_scratch(spec: dict) -> list[str]:
    """Perform a case's ``arm`` block in its scratch directory: write files, then mark executables.

    Hook-tool-contract ticket 24 (ruling 8 of 23). Some seeds must be armed AFTER SessionStart and
    WITHOUT a model turn: a fake ``ps`` that is live at SessionStart makes every SessionStart hook pay
    its 2 s timeout per call, and both Opus 5 and Sonnet 5 refuse to arm one themselves ("process
    masquerading", ticket 21). The driver performs this when it meets the ``ARM`` message line.

    ``{sid}`` expands in a file's name and content, and a name beginning ``{obs}/`` lands in the
    run's observability directory instead of scratch (Statusline Repair ticket 20): the readiness
    hooks read only this session's PID files and its logs in ``{obs}/sessions/<sid>/``, so a seed
    that stands for this session's own server must be able to name it. Both are known only once
    :func:`run_case` has minted the session id (:func:`_fill_session`).

    ``{live_pid}`` expands the same way, to the throwaway sleeper :func:`_spawn_live_pid` started
    for this run (Statusline Repair ticket 40, item 4): a seed that must name a LIVE process --
    ``mcp-…-{sid}-{live_pid}.pid``, which SessionEnd's ``cleanup/ivy-lsp.py`` will SIGTERM --
    names that child, never the harness.

    Args:
        spec: The case, with ``scratch_dir`` set and an ``arm`` block of the shape
            ``{"files": {"<rel>": "<content>"}, "executable": ["<rel>", ...]}``; ``session_id``,
            ``obs_dir`` and ``live_pid`` when its paths or contents name them.

    Returns:
        One line per action taken, for the run log.

    Raises:
        ValueError: The case has no ``arm`` block, no scratch, a path that leaves scratch (or,
            for an ``{obs}/`` path, the observability directory), or a ``{live_pid}`` with no
            sleeper.
        FileNotFoundError: An ``executable`` entry names a file that neither ``setup`` nor ``files``
            created.
    """
    arm = spec.get("arm")
    scratch_dir = spec.get("scratch_dir")
    if not arm or not scratch_dir:
        raise ValueError("an ARM line needs an `arm` block and a scratch directory")
    scratch = Path(scratch_dir).resolve()
    obs = Path(spec["obs_dir"]).resolve() if spec.get("obs_dir") else None
    sid = spec.get("session_id") or ""
    live_pid = spec.get("live_pid")

    def fill(text: str) -> str:
        if sid:
            text = text.replace("{sid}", sid)
        if "{live_pid}" in text:
            if live_pid is None:
                raise ValueError(f"arm names {{live_pid}} but the run has no sleeper: {text!r}")
            text = text.replace("{live_pid}", str(live_pid))
        return text

    def inside(rel: str) -> Path:
        rel = fill(rel)
        base, where = scratch, "scratch"
        if rel.startswith("{obs}/"):
            if obs is None:
                raise ValueError(f"arm path names {{obs}} but the run has none: {rel!r}")
            base, where, rel = obs, "the observability directory", rel[len("{obs}/"):]
        target = (base / rel).resolve()
        if not target.is_relative_to(base):
            raise ValueError(f"arm path leaves {where}: {rel!r}")
        return target

    # Every path and content is checked before anything is written, so a refused one leaves nothing
    # half armed.
    for rel in [*(arm.get("files") or {}), *(arm.get("executable") or [])]:
        inside(rel)
    for content in (arm.get("files") or {}).values():
        fill(content)
    done: list[str] = []
    for rel, content in (arm.get("files") or {}).items():
        target = inside(rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(fill(content))
        done.append(f"wrote {fill(rel)}")
    for rel in arm.get("executable") or []:
        target = inside(rel)
        target.chmod(target.stat().st_mode | 0o111)
        done.append(f"chmod +x {rel}")
    return done


def _spawn_live_pid(spec: dict) -> subprocess.Popen | None:
    """Start the throwaway sleeper ``{live_pid}`` names, when the case's ``arm`` block names it.

    Statusline Repair ticket 40, item 4 (31's ruling R8). A seed that stands for this session's
    own live server needs a PID that is really alive. It cannot be the harness's: SessionEnd's
    ``cleanup/ivy-lsp.py`` SIGTERMs every live process this session's ``mcp-*`` PID files name, and
    SessionEnd fires in a probe, so the harness would kill itself. A child that sleeps is the
    disposable stand-in; :func:`_reap_live_pid` ends it after the run.

    Args:
        spec: The case; only its ``arm`` block is read.

    Returns:
        The sleeper process, or ``None`` when nothing in ``arm`` names ``{live_pid}``.
    """
    if "{live_pid}" not in json.dumps(spec.get("arm") or {}):
        return None
    return subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(86400)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env={"PATH": os.environ.get("PATH", "")},  # a sleeper reads nothing else
    )


def _reap_live_pid(sleeper: subprocess.Popen) -> str:
    """End the ``{live_pid}`` sleeper and say whether the run had already ended it.

    A sleeper that exited during the run was signalled by something in it -- most likely
    SessionEnd's cleanup, which is the behaviour such a seed exists to exercise -- so the run
    records which of the two happened.

    Args:
        sleeper: The process :func:`_spawn_live_pid` returned.

    Returns:
        ``"exited during the run (returncode N)"`` or ``"alive at the end; reaped by the harness"``.
    """
    code = sleeper.poll()
    if code is not None:
        return f"exited during the run (returncode {code})"
    sleeper.terminate()
    try:
        sleeper.wait(timeout=5)
    except subprocess.TimeoutExpired:
        sleeper.kill()
        sleeper.wait(timeout=5)
    return "alive at the end; reaped by the harness"


def _sent_messages(spec: dict) -> list[str]:
    """Return the lines a run really sends to its session, in order.

    A ``SLEEP:``, ``ARM`` or ``KILL:`` line is the harness's own directive and reaches no session;
    a case with a ``prompt`` sends that one line. The run record keeps this list, so a saved run
    can be read turn by turn (:func:`_case_turns`).
    """
    if spec.get("messages"):
        return [
            message
            for message in spec["messages"]
            if not message.startswith("SLEEP:")
            and message != ARM_DIRECTIVE
            and not message.startswith(KILL_DIRECTIVE)
        ]
    return [spec["prompt"]] if spec.get("prompt") else []


def _snapshot(spec: dict) -> dict[str, tuple[bytes, float, float]]:
    """Record the bytes and timestamps of every file in ``spec["teardown"]``.

    A case that must exercise a real tool on a real target has to edit a
    tracked file, and the probe must not be the reason the working tree
    changed. Content alone is not enough to restore: the freshness machinery
    these probes exist to test reads *mtime*, so a file restored byte-for-byte
    under a new mtime would leave the index reading ``stale_minor`` until the
    next rebuild -- the probe would create the very drift it went to measure.

    Args:
        spec: The resolved case spec; ``teardown`` is a list of paths relative
            to ``cwd``.

    Returns:
        Mapping of absolute path to ``(bytes, mtime, atime)``. A path that does
        not exist is skipped rather than recorded as empty, so a restore can
        never create a file the run was supposed to.
    """
    saved: dict[str, tuple[bytes, float, float]] = {}
    for rel in spec.get("teardown") or []:
        path = Path(spec["cwd"]) / rel
        if not path.is_file():
            print(f"[wire-probe] teardown: {rel} does not exist, not snapshotted")
            continue
        stat = path.stat()
        saved[str(path)] = (path.read_bytes(), stat.st_mtime, stat.st_atime)
    return saved


def _restore(saved: dict[str, tuple[bytes, float, float]]) -> None:
    """Put every snapshotted file back, bytes and timestamps alike.

    Reports each restore rather than doing it silently: a probe that edits the
    working tree should say so in its own output, so a reader of the run log
    can see the tree was returned to where it started.
    """
    for path_str, (data, mtime, atime) in saved.items():
        path = Path(path_str)
        try:
            changed = (not path.is_file()) or path.read_bytes() != data
            path.write_bytes(data)
            os.utime(path, (atime, mtime))
        except OSError as exc:
            print(f"[wire-probe] teardown: could not restore {path}: {exc}")
            continue
        print(
            f"[wire-probe] teardown: restored {path.name}"
            + ("" if changed else " (unchanged by the run)")
        )


def _session_env(spec: dict, out: Path) -> dict[str, str]:
    """Return the environment the ``claude`` process runs with.

    The harness's own environment, this run's observability directory, then
    the case's resolved ``env`` on top -- so a case value always wins over an
    inherited one.
    """
    env = dict(os.environ)
    # The launching shell's session is not this run's. ``scripts/start-ivy-server.sh`` takes an
    # inherited ``IVY_SESSION_ID`` before anything else, so passing it on filed the probe's own
    # servers under the LAUNCHING session's id -- their logs in its directory, their PID files
    # under its prefix -- where hooks reading the run's own session see nothing (Statusline Repair
    # ticket 20). A case that wants one sets it.
    env.pop("IVY_SESSION_ID", None)
    # The same leak through Claude Code's own variables (Statusline Repair ticket 40, item 7).
    # Claude Code sets CLAUDE_CODE_SESSION_ID for its ``mcpServers`` children but passes an
    # inherited one through to ``lspServers`` children, so on 2026-10-03
    # (``plugin-option-reaches-hook-GREEN-c52cf9d-20261003-080206``) the probe's LSP launcher took
    # the LAUNCHING session's id from it and filed its log under that id. Dropping both moves the
    # LSP's id source, it does not give the LSP this run's id: the runtime hands an LSP none, so the
    # launcher falls to the shared ``/tmp/ivy-session-<root hash>.id`` hint -- for a live-cwd case,
    # whichever live session wrote it last (``cleanup/ivy-lsp.py::_claude_code_owned``).
    env.pop("CLAUDE_CODE_SESSION_ID", None)
    env.pop("CLAUDE_SESSION_ID", None)
    env["IVY_OBSERVABILITY_DIR"] = str(out / "obs")
    env.update(spec.get("env") or {})
    return env


def _fill_session(spec: dict, sid: str, out: Path) -> None:
    """Expand ``{sid}`` in the prompt and the messages, and record what ``ARM`` expands with.

    The session id is minted in :func:`run_case`, after :func:`_apply_scratch` expanded everything
    else; ticket 18 expanded the seed prompt there for the same reason. Statusline Repair ticket 20
    needed the main prompt, the messages and the ``arm`` block to name the run's session too: the
    readiness hooks read only the payload session's own evidence.

    Args:
        spec: The case, expanded by :func:`_apply_scratch`.
        sid: This run's session id.
        out: The run directory, whose ``obs`` is the run's observability directory.
    """
    spec["session_id"] = sid
    spec["obs_dir"] = str(out / "obs")
    if spec.get("prompt"):
        spec["prompt"] = spec["prompt"].replace("{sid}", sid)
    if spec.get("messages"):
        spec["messages"] = [m.replace("{sid}", sid) for m in spec["messages"]]


def _write_settings(spec: dict, out: Path) -> Path | None:
    """Write a case's ``settings`` to ``<out>/settings.json``, for ``--settings``.

    ``{plugin}`` expands to the plugin's manifest name plus ``@inline``, the key Claude Code
    stores a ``--plugin-dir`` plugin's options under in ``pluginConfigs`` -- so a case can set a
    plugin option and nothing else (Statusline Repair ticket 15 site 2d). A plain token replace,
    like every other expansion here.

    Args:
        spec: Resolved case specification; ``settings`` is optional.
        out: Run directory; created if missing.

    Returns:
        The file written, also recorded as ``spec["settings_file"]``; ``None`` when the case
        carries no settings.
    """
    settings = spec.get("settings")
    if not settings:
        return None
    plugin_key = f"{plugin_name(Path(spec['plugin_dir']))}@inline"
    text = json.dumps(settings, indent=2).replace("{plugin}", plugin_key)
    out.mkdir(parents=True, exist_ok=True)
    path = out / "settings.json"
    path.write_text(text + "\n")
    spec["settings_file"] = str(path)
    return path


def _check_manifest_keys(spec: dict) -> list[tuple[bool, str]]:
    """Check ``setup.manifest_keys`` before anything is launched.

    Each entry is ``{"path", "key"}``: a requirements manifest in the run's scratch tree, and a
    requirement its ``requirements`` mapping must hold. ``{scratch}`` and ``{cwd}`` expand in the
    path. The YAML is parsed, so an id that only appears in a comment, in a requirement's text or
    under another mapping is not a requirement.

    A case that asks a session to work on a requirement the fixture does not hold cannot pass,
    and launching it again would not change that. So a missing requirement, a missing manifest
    and malformed YAML are each a failed check here, which :func:`run_case` turns into a run that
    is not launched and :func:`score_run` into a probe FAIL -- never a VOID.

    Raises:
        SystemExit: ``VOID`` when PyYAML is unavailable: the harness cannot read the manifest,
            which says nothing about the plugin.
    """
    wanted = (spec.get("setup") or {}).get("manifest_keys") or []
    if not wanted:
        return []
    try:
        import yaml
    except ImportError:
        sys.exit("VOID: PyYAML is unavailable, so a requirements manifest cannot be read")
    results: list[tuple[bool, str]] = []
    for entry in wanted:
        raw, key = entry["path"], entry["key"]
        label = f"manifest {raw}: requirement {key!r}"
        manifest = Path(
            raw.replace("{scratch}", str(spec.get("scratch_dir") or "")).replace("{cwd}", str(spec.get("cwd") or ""))
        )
        if not manifest.is_file():
            results.append((False, f"{label}: the manifest is missing"))
            continue
        try:
            loaded = yaml.safe_load(manifest.read_text(errors="replace"))
        except yaml.YAMLError as exc:
            first = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
            results.append((False, f"{label}: malformed YAML ({first})"))
            continue
        requirements = loaded.get("requirements") if isinstance(loaded, dict) else None
        if not isinstance(requirements, dict):
            results.append((False, f"{label}: the manifest holds no requirements mapping"))
            continue
        held = key in requirements
        results.append((held, f"{label}: {'present' if held else 'absent from its requirements'}"))
    return results


def _keep_scratch(spec: dict, out: Path) -> None:
    """Copy the run's scratch tree into the run directory and remove it from the temp root."""
    scratch = spec.get("scratch_dir")
    if scratch and Path(scratch).exists():
        shutil.copytree(scratch, out / "scratch", dirs_exist_ok=True)
        shutil.rmtree(Path(scratch).parent, ignore_errors=True)


def run_case(
    spec: dict, out: Path, timeout: int, dry_run: bool, *, session: Session | None = None
) -> Path:
    """Execute one headless case and save its artefacts under ``out``.

    Args:
        spec: Resolved case specification (prompt or messages, tokens, expect,
            plugin_dir, allowed_tools, max_turns, add_dirs, env, cwd,
            teardown).
        out: Run directory; created if missing.
        timeout: Wall-clock cap in seconds for the ``claude`` process.
        dry_run: Print the command and write ``run.json`` without executing.
        session: What opens the ``claude`` process; the real command line
            (:class:`ClaudeCLI`) when left out.

    Returns:
        The run directory.
    """
    out.mkdir(parents=True, exist_ok=True)
    sid = str(uuid.uuid4())
    # A ``seed`` block makes this a two-phase case: phase 1 runs the seed prompt in its own
    # session, phase 2 forks it. Nothing else reaches a `fork` SessionStart -- a fork is only
    # ever produced by resuming -- and that source was silently unmatched by every scoped
    # matcher in the plugin until ticket 16.
    seed = spec.get("seed")
    seed_sid = str(uuid.uuid4()) if seed else None
    # `seed.fork` (default true) picks which gesture phase 2 uses. True forks, so phase 2 gets a
    # NEW id; false resumes plainly, so it KEEPS the seed's -- and then `sid` must be that id,
    # or every `{sid}` assertion would point at a session that never ran.
    seed_forks = bool((seed or {}).get("fork", True))
    if seed and not seed_forks:
        sid = seed_sid or sid
    _fill_session(spec, sid, out)
    _write_settings(spec, out)
    cmd = _build_command(spec, sid, out, resume_from=seed_sid, fork=seed_forks)
    env = _session_env(spec, out)
    meta = {
        "session_id": sid,
        "seed_session_id": seed_sid,
        "command": cmd,
        "cwd": spec["cwd"],
        "plugin_dir": spec["plugin_dir"],
        "plugin_name": plugin_name(Path(spec["plugin_dir"])),
        "tokens": spec["tokens"],
        "expect": spec["expect"],
        "messages": _sent_messages(spec),
        "pre_launch": _check_manifest_keys(spec),
        "scratch_dir": spec.get("scratch_dir"),
        "settings_file": spec.get("settings_file"),
        "case": spec.get("case_name"),
        "started_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
    }
    (out / "run.json").write_text(json.dumps(meta, indent=2))
    print(f"[wire-probe] run dir {out}")
    print("[wire-probe] " + " ".join(_shell_quote(c) for c in cmd))
    for ok, label in meta["pre_launch"]:
        if not ok:
            print(f"[wire-probe] pre-launch FAILED: {label}", flush=True)
    if dry_run:
        print("[wire-probe] dry run; nothing executed")
        return out
    if not all(ok for ok, _ in meta["pre_launch"]):
        # The run record above already holds the failed check; scoring it gives the FAIL.
        print("[wire-probe] a pre-launch check failed; nothing is launched", flush=True)
        _keep_scratch(spec, out)
        return out
    # Snapshot before anything runs, and restore in the ``finally`` below, so
    # a timeout or a crash leaves the tree as it was found. A probe that dirties
    # the working tree only on the happy path is worse than one that never
    # cleans up, because the failure is the case you forget to check.
    saved = _snapshot(spec)
    session = session or ClaudeCLI()
    stream = out / "stream.jsonl"
    started = time.time()
    sleeper = None
    try:
        # Inside the ``try`` so the ``finally`` reaps it whatever happens to the run.
        sleeper = _spawn_live_pid(spec)
        if sleeper is not None:
            spec["live_pid"] = meta["live_pid"] = sleeper.pid
            print(f"[wire-probe] live_pid child {sleeper.pid}", flush=True)
        if seed_sid:
            # Phase 1. Its own spec so the seed turn carries no `messages` driver and no
            # resume; its stream is kept separately, because the case's expectations are about
            # the FORK and scoring the seed's stream alongside would let the parent satisfy
            # them -- which is the whole distinction this case exists to draw.
            # `_prepare_scratch` expands `prompt`, `messages` and `env`, but it runs before any
            # session id exists and it never saw `seed` -- so the seed prompt is expanded here,
            # where `{sid}` and `{seed_sid}` are finally known. Ticket 16's seed carried no
            # tokens, which is why the gap survived until ticket 18 needed a seed that writes
            # its own session id into the file under test.
            seed_fill = {
                "{scratch}": str(spec.get("scratch_dir") or ""),
                "{cwd}": str(spec.get("cwd") or ""),
                "{seed_sid}": seed_sid,
                "{sid}": sid,
            }
            seed_prompt = str((seed or {})["prompt"])
            for token, value in seed_fill.items():
                seed_prompt = seed_prompt.replace(token, value)
            seed_spec = {**spec, "prompt": seed_prompt, "messages": None}
            meta["seed_message"] = seed_prompt
            seed_cmd = _build_command(seed_spec, seed_sid, out)
            print(f"[wire-probe] seed session {seed_sid}")
            print("[wire-probe] " + " ".join(_shell_quote(c) for c in seed_cmd))
            seed_rc = _converse(
                session, seed_spec, seed_cmd, env, out, out / "seed-stream.jsonl", timeout
            )
            meta["seed_returncode"] = seed_rc
            if seed_rc != 0:
                # Without a parent there is nothing to fork, so the case cannot run at all.
                # Reported rather than papered over: a fork probe whose seed failed would
                # otherwise score a plain `startup` session and call it a fork.
                print(f"[wire-probe] seed session failed (rc={seed_rc}); cannot fork", flush=True)
        rc = _converse(session, spec, cmd, env, out, stream, timeout)
    finally:
        _restore(saved)
        if sleeper is not None:
            meta["live_pid_outcome"] = _reap_live_pid(sleeper)
            print(f"[wire-probe] live_pid child {sleeper.pid}: {meta['live_pid_outcome']}", flush=True)
    meta["returncode"] = rc
    meta["seconds"] = round(time.time() - started, 1)
    meta["ended_at"] = _dt.datetime.now(_dt.timezone.utc).isoformat()
    (out / "run.json").write_text(json.dumps(meta, indent=2))
    _keep_scratch(spec, out)
    return out


def _converse(
    session: Session,
    spec: dict,
    cmd: list,
    env: dict,
    out: Path,
    stream: Path,
    timeout: int,
) -> int | None:
    """Run the ``claude`` process for one case and return its exit code.

    Split out of `run_case` so the snapshot/restore pair can wrap the whole
    execution in one ``try``/``finally`` without indenting it.

    A case with ``messages`` is driven one line per turn. A ``SLEEP:<seconds>`` line
    pauses instead of sending. An ``ARM`` line runs :func:`_arm_scratch` and sends
    nothing: the seed is armed between turns, by the harness, never by a model. A
    ``KILL:<mode>`` line runs :func:`_kill_server` with the mode and sends nothing
    either. A turn with no ``result`` ends the drive. The exit code is ``None`` when
    the driven process outlived its close and was killed unreaped.
    """
    driven = bool(spec.get("messages"))
    conversation = session.open(
        cmd, cwd=spec["cwd"], env=env, stream=stream, stderr=out / "stderr.txt", driven=driven
    )
    if not driven:
        return conversation.close(timeout=timeout)
    try:
        for index, message in enumerate(spec["messages"], 1):
            if message.startswith("SLEEP:"):
                time.sleep(float(message[6:]))
                continue
            if message == ARM_DIRECTIVE:
                for line in _arm_scratch(spec):
                    print(f"[wire-probe] armed: {line}", flush=True)
                continue
            if message.startswith(KILL_DIRECTIVE):
                for line in _kill_server(spec, message[len(KILL_DIRECTIVE):]):
                    print(f"[wire-probe] {line}", flush=True)
                continue
            print(f"[wire-probe] sent message {index}", flush=True)
            if not conversation.say(message):
                print(f"[wire-probe] no result for message {index}", flush=True)
                break
    except BaseException:
        # An ARM that raises (or anything else) must not orphan the claude child: kill it, then let
        # the error through (ticket 24).
        conversation.abort()
        raise
    finally:
        rc = conversation.close(timeout=60)
    return rc


def _shell_quote(arg: str) -> str:
    return arg if re.fullmatch(r"[A-Za-z0-9_./:=,-]+", arg) else repr(arg)


# --------------------------------------------------------------------------- score


def score_run(out: Path) -> int:
    """Judge a saved run directory, print what the judge found, and return the exit code.

    Args:
        out: A run directory written by :func:`run_case`.

    Returns:
        One of the module exit codes.
    """
    verdict = judge(out, projects=PROJECTS_DIR)
    for line in verdict.lines:
        print(line)
    return verdict.exit_code


# ---------------------------------------------------------------------------- main


def _validate_turn_items(where: str, holder: dict) -> None:
    """Refuse a turn entry's or a branch's ``says``, ``lacks`` or ``calls`` item that cannot be read.

    Args:
        where: The field's path, for the message.
        holder: The turn entry or the ``any_of`` branch.

    Raises:
        SystemExit: With a ``VOID:`` message naming the field at fault.
    """
    for key in ("says", "lacks"):
        for item in holder.get(key) or []:
            if ("regex" in item) == ("contains" in item):
                sys.exit(f"VOID: {where}.{key}: give a regex or a contains, one of the two: {item!r}")
            fault = _compiles(item["regex"]) if "regex" in item else None
            if fault:
                sys.exit(f"VOID: {where}.{key}: the regex {fault}")
    for call in holder.get("calls") or []:
        if not call.get("tool"):
            sys.exit(f"VOID: {where}.calls: a call names its tool: {call!r}")
        for name, pattern in (call.get("input") or {}).items():
            fault = _compiles(pattern)
            if fault:
                sys.exit(f"VOID: {where}.calls: the regex for input {name!r}: {fault}")


def _validate_expect(expect: dict) -> None:
    """Refuse a case whose expectations cannot be scored, before anything is launched.

    Args:
        expect: The case's ``expect`` block, with the command line's overrides applied and no
            default filled in yet.

    Raises:
        SystemExit: With a ``VOID:`` message naming the field at fault.
    """
    scored_by = expect.get("scored_by", "delivery")
    if scored_by not in ("delivery", "checks"):
        sys.exit(f'VOID: expect.scored_by is {scored_by!r}; use "delivery" or "checks"')
    if scored_by == "checks":
        if "delivery" in expect:
            sys.exit(
                'VOID: a case with expect.scored_by "checks" names no expect.delivery: '
                "its verdict does not read one"
            )
        if not any(expect.get(key) for key in _CHECK_KEYS):
            sys.exit(
                'VOID: a case with expect.scored_by "checks" holds no check, so it would pass '
                f"by asserting nothing; give one of {', '.join(_CHECK_KEYS)}"
            )
    for index, entry in enumerate(expect.get("turns") or [], 1):
        where = f"expect.turns[{index}]"
        number = entry.get("message")
        if not isinstance(number, int) or isinstance(number, bool) or number < 1:
            sys.exit(f"VOID: {where} names no message; give the number of a sent message, from 1")
        if "any_of" not in entry:
            _validate_turn_items(where, entry)
            continue
        branches = entry["any_of"]
        if any(entry.get(key) for key in _TURN_ITEM_KEYS):
            sys.exit(f"VOID: {where} holds any_of and items of its own; put every item in a branch")
        if not isinstance(branches, list) or not branches:
            sys.exit(f"VOID: {where}.any_of is a non-empty list of branches, and it is {branches!r}")
        for position, branch in enumerate(branches, 1):
            at = f"{where}.any_of[{position}]"
            if not isinstance(branch, dict) or not _turn_items(branch):
                sys.exit(f"VOID: {at} holds no says, lacks or calls item: {branch!r}")
            _validate_turn_items(at, branch)
    ready = expect.get("ready")
    if ready is not None:
        if not isinstance(ready, dict):
            sys.exit(f"VOID: expect.ready is a mapping with servers and lines, and it is {ready!r}")
        servers = ready.get("servers", [])
        if not isinstance(servers, list) or not all(isinstance(name, str) for name in servers):
            sys.exit(f"VOID: expect.ready.servers is a list of server names, and it is {servers!r}")
        lines = ready.get("lines", [])
        if not isinstance(lines, list):
            sys.exit(f"VOID: expect.ready.lines is a list of regexes, and it is {lines!r}")
        for pattern in lines:
            fault = _compiles(pattern)
            if fault:
                sys.exit(f"VOID: expect.ready.lines: the regex {fault}")
    for index, entry in enumerate(expect.get("tool_results") or [], 1):
        where = f"expect.tool_results[{index}]"
        if not entry.get("tool"):
            sys.exit(f"VOID: {where} names no tool: {entry!r}")
        if entry.get("in", "any") not in ("parent", "subagent", "any"):
            sys.exit(f'VOID: {where}: "in" is {entry["in"]!r}; use "parent", "subagent" or "any"')
        contains = entry.get("contains", [])
        if not isinstance(contains, list) or not all(isinstance(string, str) for string in contains):
            sys.exit(f"VOID: {where}: contains is a list of strings, and it is {contains!r}")


def _validate_setup(setup: dict) -> None:
    """Refuse a malformed ``setup.manifest_keys`` entry before anything is launched.

    Raises:
        SystemExit: With a ``VOID:`` message naming the entry at fault.
    """
    for index, entry in enumerate(setup.get("manifest_keys") or [], 1):
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("path"), str)
            or not isinstance(entry.get("key"), str)
        ):
            sys.exit(
                f"VOID: setup.manifest_keys[{index}] names a manifest path and a requirement key, "
                f"both strings, and it is {entry!r}"
            )


def _resolve_spec(args: argparse.Namespace) -> dict:
    spec: dict = {}
    if args.case:
        spec = load_case(args.case)
        spec["case_name"] = args.case
    if args.prompt:
        spec["prompt"] = args.prompt
    if args.prompt_file:
        spec["prompt"] = Path(args.prompt_file).read_text()
    if args.messages:
        spec["messages"] = [
            ln.rstrip("\n") for ln in Path(args.messages).read_text().splitlines() if ln.strip()
        ]
    if args.token:
        spec["tokens"] = list(args.token)
    spec.setdefault("expect", {})
    if args.expect_event:
        spec["expect"]["event"] = args.expect_event
    if args.expect_hook:
        spec["expect"]["hook"] = args.expect_hook
    if args.expect_delivery:
        spec["expect"]["delivery"] = args.expect_delivery
    _validate_expect(spec["expect"])
    _validate_setup(spec.get("setup") or {})
    scored_by_checks = spec["expect"].get("scored_by") == "checks"
    if not scored_by_checks:
        spec["expect"].setdefault("delivery", "parent")
    if args.allowed_tools:
        spec["allowed_tools"] = args.allowed_tools
    spec["max_turns"] = args.max_turns or spec.get("max_turns", 12)
    spec["plugin_dir"] = str(Path(args.plugin_dir or PLUGIN_ROOT).resolve())
    # A case may declare ``"cwd": "{scratch}"``. Kept aside here and applied by
    # ``_apply_scratch`` once the scratch directory exists; ``--cwd`` names the
    # live directory a case without that key runs in.
    spec["case_cwd"] = spec.pop("cwd", None)
    spec["cwd"] = str(Path(args.cwd or os.getcwd()).resolve())
    spec.setdefault("env", {})
    for item in args.env or []:
        key, _, value = item.partition("=")
        spec["env"][key] = value
    if not (spec.get("prompt") or spec.get("messages")):
        sys.exit("VOID: a prompt, prompt file, messages file, or case is required")
    if scored_by_checks:
        # No delivery is read, so there is no injection a discriminator would have to recognise.
        spec["tokens"] = spec.get("tokens") or []
    elif not spec.get("tokens"):
        sys.exit("VOID: at least one discriminator token is required (--token or case.tokens)")
    return spec


#: What ``setup.copy_tree`` leaves out, at any depth: a copied ``.ivy-index/`` turns on
#: ``mcp/indexing-ready.py``'s offline-index signal, and a copied ``.panther-ivy/`` journal or flag,
#: or ``.observability/`` record, feeds the probe's own SessionStart sweeps.
_COPY_EXCLUDED = (".ivy-index", ".panther-ivy", ".observability")


def _repository_root(start: Path) -> Path | None:
    """The outermost git work tree enclosing ``start``, followed up through its superprojects.

    Statusline Repair ticket 40, plan-time ruling P2: this is the boundary of ``setup.copy_tree``.
    In this checkout the plugin repository is a submodule of ``panther_ivy``, itself a submodule of
    PANTHER, and ticket 43(a) copies ``panther_ivy/protocol-testing/<p>`` -- so the plugin
    repository alone is too narrow. It is found from the directory the harness is launched in, not
    from the harness's own, because a run from a ``git archive`` has no ``.git`` of its own.

    Args:
        start: The directory to begin from.

    Returns:
        The resolved root, or ``None`` when ``start`` is in no git work tree.
    """
    # Without GIT_* variables: an inherited GIT_DIR or GIT_WORK_TREE (set inside a git hook) would
    # answer for that repository instead of ``start``'s, and widen or move the boundary.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

    def git(where: Path, *args: str) -> str:
        try:
            done = subprocess.run(
                ["git", "-C", str(where), "rev-parse", *args],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
                env=env,
            )
        except (OSError, subprocess.TimeoutExpired):
            return ""
        return done.stdout.strip() if done.returncode == 0 else ""

    top = git(start, "--show-toplevel")
    if not top:
        return None
    root = Path(top)
    while superproject := git(root, "--show-superproject-working-tree"):
        root = Path(superproject)
    return root.resolve()


def _copy_trees(spec: dict, scratch: Path, root: Path | None) -> list[str]:
    """Copy each ``setup.copy_tree`` source into scratch as real files.

    Statusline Repair ticket 40, item 5 (31's ruling R8). ``{"<dest in scratch>": "<source>"}``,
    the source relative to ``root`` (:func:`_repository_root`, plan-time ruling P2) and required
    inside it, so a case can copy a protocol tree large enough to index for minutes (43(a)) and
    nothing from outside the repository. Symlinks are followed (``symlinks=False``), so the copy
    holds real files, and a symlink that resolves outside the repository is refused rather than
    copied. ``_COPY_EXCLUDED`` is left out at any depth. Everything is checked before anything is
    copied.

    Args:
        spec: The case; ``setup.copy_tree`` is optional.
        scratch: The resolved scratch directory.
        root: The repository root, or ``None`` when the harness was not launched in a work tree.

    Returns:
        One line per tree copied, for the run log.

    Raises:
        SystemExit: (``VOID: …``) No repository, a source outside it or not a directory, a symlink
            leaving it, or a destination leaving scratch.
    """
    copies = (spec.get("setup") or {}).get("copy_tree") or {}
    if not copies:
        return []
    if root is None:
        raise SystemExit(
            "VOID: setup.copy_tree needs the harness launched inside a git work tree, whose "
            "outermost superproject bounds what may be copied"
        )
    planned: list[tuple[str, str, Path, Path]] = []
    for dest_rel, src_rel in copies.items():
        src = (root / src_rel).resolve()
        if not src.is_relative_to(root):
            raise SystemExit(f"VOID: setup.copy_tree source {src_rel!r} is outside the repository {root}")
        if not src.is_dir():
            raise SystemExit(f"VOID: setup.copy_tree source {src_rel!r} is not a directory")
        dest = (scratch / dest_rel).resolve()
        if not dest.is_relative_to(scratch) or dest == scratch:
            raise SystemExit(f"VOID: setup.copy_tree destination {dest_rel!r} leaves scratch")
        for dirpath, dirnames, filenames in os.walk(src):
            dirnames[:] = [d for d in dirnames if d not in _COPY_EXCLUDED]
            for name in [*dirnames, *filenames]:
                entry = Path(dirpath) / name
                if entry.is_symlink() and not entry.resolve().is_relative_to(root):
                    raise SystemExit(
                        f"VOID: setup.copy_tree source {src_rel!r} holds a symlink leaving the "
                        f"repository: {entry.relative_to(src)} -> {entry.resolve()}"
                    )
        planned.append((dest_rel, src_rel, src, dest))
    done: list[str] = []
    for dest_rel, src_rel, src, dest in planned:
        shutil.copytree(
            src, dest, symlinks=False, ignore=shutil.ignore_patterns(*_COPY_EXCLUDED), dirs_exist_ok=True
        )
        count = sum(1 for p in dest.rglob("*") if p.is_file())
        done.append(f"copied {src_rel} to {dest_rel} ({count} files)")
    return done


def _apply_scratch(spec: dict, out: Path) -> None:
    """Create the model-facing scratch directory and expand ``{scratch}``.

    The scratch directory lives under the user's temp root, never under the run
    directory: Claude Code refuses a model-issued Write anywhere below
    ``~/.claude`` as "a sensitive file" (measured 2026-09-10, run
    ``laws-20260910-120513``), and the default run root is there. The harness
    copies the scratch tree back into the run directory after the run.
    """
    scratch = Path(tempfile.gettempdir()) / "ivy-wire-probe" / out.name / "scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    # Resolved, so every consumer is handed one string for this directory (Statusline Repair
    # ticket 40, item 6). The cwd below was always resolved, but ``{scratch}`` was not: the
    # launcher then hashed ``IVY_WORKSPACE_ROOT`` as given (it hashes the real path now) and the
    # sidecar hashes the root it holds, so behind ``/tmp`` -> ``/private/tmp`` (this machine's sandboxed
    # temp root, ``/tmp/claude-501``) or ``/var`` -> ``/private/var`` a scratch root named two
    # workspaces. The 2026-10-03 runs agreed only because their temp root held no symlink.
    scratch = scratch.resolve()
    spec["scratch_dir"] = str(scratch)
    # A case that declares ``"cwd": "{scratch}"`` runs INSIDE the scratch tree, so no
    # workspace root can resolve from it. Applied before ``fill`` so ``{cwd}`` in a
    # prompt or an expected path names the directory the session really enters.
    case_cwd = spec.get("case_cwd")
    if case_cwd:
        spec["cwd"] = str(Path(case_cwd.replace("{scratch}", str(scratch))).resolve())
        Path(spec["cwd"]).mkdir(parents=True, exist_ok=True)
    # Containment must redirect the TARGET of a sweep, not only its evidence. Two
    # cases once redirected the PID directory to scratch and ran with the live cwd:
    # ``cleanup/stale-pids.py``'s SessionStart orphan sweep then saw NO tracked
    # server and EVERY live server for the workspace as an orphan. It ended three
    # MCP servers on 2026-09-11 (``compact-sweep-scope-20260911-133144``) and five
    # on 2026-09-18 (``health-liveness-unknown-20260918-121814``). PID files now
    # live in Session folders, which every case's IVY_OBSERVABILITY_DIR redirects,
    # and the sweep's tracked set also reads the root's own Session folders, so a
    # live-cwd case sees the live servers as tracked. The PID-directory variable
    # is gone; a case that still sets it is refused, since it would redirect nothing.
    if "IVY_LSP_PID_DIR" in (spec.get("env") or {}):
        sys.exit(
            "VOID: this case sets IVY_LSP_PID_DIR, which nothing reads any more: PID files "
            "live in the session's Session folder, under IVY_OBSERVABILITY_DIR. Remove it, "
            "and seed a PID file at {obs}/sessions/{sid}/ instead."
        )
    # The same rule for the engine's runtime directory, which holds every workspace's sidecar port
    # file, and it applies to EVERY case, live cwd included (Statusline Repair ticket 40, item 2,
    # from 31's ruling R6). A live-cwd probe inherited it: on 2026-10-03
    # (``plugin-option-reaches-hook-GREEN-c52cf9d-20261003-080206``) the probe's LSP sidecar wrote
    # the LIVE workspace's ``/tmp/ivy-mcp-468dbde5ba31.port`` and removed it at exit, because the
    # port in it was its own -- so every live session's MCP server lost its sidecar. A value the case
    # sets wins. The directory is made here: the sidecar ``open()``s its port file in it and writes
    # nothing when it is missing (``ivy_lsp/mcp/sidecar.py::_write_port_file``).
    if spec.get("env") is None:
        spec["env"] = {}
    if "IVY_LSP_RUNTIME_DIR" not in spec["env"]:
        spec["env"]["IVY_LSP_RUNTIME_DIR"] = "{scratch}/run"
        (scratch / "run").mkdir(exist_ok=True)
    # A scratch cwd hides the live root only if the environment does not name it (hook-review
    # ticket 13). A probe launched from a plugin session's Bash tool inherits IVY_WORKSPACE_ROOT
    # -- the live panther_ivy root, measured 2026-09-21 -- and resolve_workspace_root() takes
    # that variable BEFORE it walks, so ticket 26's mechanism (an orphan sweep handed the live
    # root) was still reachable from scratch, and mcp/indexing-ready.py's offline-index signal
    # turned on. Ticket 13 blanked it; a blank root is unset to every reader, so the launcher then
    # walked for one (``detect_ivy_workspace``; Statusline Repair ticket 41 deleted that walk) and
    # adopted a temp root as a standalone workspace through other sessions' residue -- why
    # mcp-health-deny's ivy-tools never connected on 2026-09-30. So the root is scratch itself (Statusline Repair ticket 40, item 1, from 31's
    # ruling R2): the launcher stops at ``start-ivy-server.sh:39`` and nothing walks. A value the
    # case sets itself wins; a live-cwd case keeps what it inherited.
    in_scratch = Path(spec["cwd"]).resolve().is_relative_to(scratch)
    if in_scratch and "IVY_WORKSPACE_ROOT" not in spec["env"]:
        spec["env"]["IVY_WORKSPACE_ROOT"] = str(scratch)
    # Trees first, so ``scratch_files`` can overlay a copied file (Statusline Repair ticket 40,
    # item 5). The repository is found from the directory the harness was launched in.
    if (spec.get("setup") or {}).get("copy_tree"):
        for line in _copy_trees(spec, scratch, _repository_root(Path.cwd())):
            print(f"[wire-probe] setup: {line}", flush=True)
    for rel, content in (spec.get("setup") or {}).get("scratch_files", {}).items():
        target = scratch / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
    # An ARM line and an arm block come as a pair, and ARM is never the first message (it would race
    # SessionStart) -- refused here, before any claude is launched, rather than mid-run (ticket 24).
    arm_lines = [i for i, m in enumerate(spec.get("messages") or []) if m == ARM_DIRECTIVE]
    if bool(arm_lines) != bool(spec.get("arm")):
        raise SystemExit("VOID: a case needs both an `arm` block and an ARM message line, or neither")
    if arm_lines and arm_lines[0] == 0:
        raise SystemExit("VOID: ARM must not be the first message; put a harmless turn before it")
    # Plain token substitution, not ``str.format``: a prompt that quotes a JSON
    # object (an MCP-call probe) carries literal braces that ``format`` would
    # parse as placeholders and reject with ``KeyError``.
    # ``{path}`` is the harness's own PATH, so a case can PREPEND a directory
    # (``"{scratch}/bin:{path}"``) instead of replacing the whole variable --
    # ``env`` is applied wholesale, and a case that spells out this machine's
    # PATH would not be portable. Added for hook-tool-contract ticket 20, whose
    # case puts a hanging ``ps`` in front of the real one.
    fill = {
        "{scratch}": str(scratch),
        "{cwd}": spec["cwd"],
        "{path}": os.environ.get("PATH", ""),
        # The run's observability directory, the one ``_session_env`` passes as
        # IVY_OBSERVABILITY_DIR (Statusline Repair ticket 20). ``{sid}`` follows later, in
        # ``_fill_session``, once the session id exists.
        "{obs}": str(out / "obs"),
    }

    def _expand(text: str) -> str:
        for token, value in fill.items():
            text = text.replace(token, value)
        return text

    if spec.get("prompt"):
        spec["prompt"] = _expand(spec["prompt"])
    if spec.get("messages"):
        spec["messages"] = [_expand(m) for m in spec["messages"]]
    # ``env`` expands too, so a case can redirect a machine-shared path at a
    # per-run directory, ``{"IVY_LSP_RUNTIME_DIR": "{scratch}/run"}`` say. Without
    # this a case that wants to observe such state has to write to the real one,
    # which every other session on the machine reads.
    if spec.get("env"):
        spec["env"] = {key: _expand(value) for key, value in spec["env"].items()}
    # A KILL line is checked here too, before any claude is launched (Statusline Repair ticket 40,
    # item 3): its mode must be one the launcher writes PID files for, and the observability
    # directory must be the run's own, or the file it kills could be a live peer's server. The
    # match itself happens between turns (``_kill_server``), when the server exists.
    for message in spec.get("messages") or []:
        if not message.startswith(KILL_DIRECTIVE):
            continue
        if message[len(KILL_DIRECTIVE):] not in KILL_MODES:
            raise SystemExit(f"VOID: {message!r} names no server mode; use KILL:mcp or KILL:lsp")
        obs = spec["env"].get("IVY_OBSERVABILITY_DIR")
        owned = (out.resolve(), scratch)
        if obs and not any(Path(obs).resolve().is_relative_to(d) for d in owned):
            raise SystemExit(
                f"VOID: a {message} line needs the run's own observability directory, in the run "
                f"directory or its scratch (the case sets IVY_OBSERVABILITY_DIR to {obs!r}), so the "
                "server it kills can only be this run's"
            )
    # ``seed.prompt`` is checked here but expanded later (in ``run_case``, where the session ids
    # exist) -- so this looks for the token, not the expanded path. Without it a two-phase case
    # whose SEED writes to scratch while its main prompt does not gets no ``--add-dir`` and the
    # write is refused.
    wants_scratch = (
        "{scratch}" in json.dumps(spec.get("setup") or {})
        or "scratch" in spec.get("prompt", "")
        or "{scratch}" in str((spec.get("seed") or {}).get("prompt", ""))
        or bool(spec.get("messages") and any("scratch" in m for m in spec["messages"]))
    )
    if wants_scratch:
        spec.setdefault("add_dirs", []).append(str(scratch))


def main(argv: list[str] | None = None) -> int:
    """CLI entry point.

    Args:
        argv: Argument vector without the program name; defaults to ``sys.argv``.

    Returns:
        The process exit code.
    """
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="execute one headless case, then score it")
    run.add_argument("--case", help=f"case name under {CASES_DIR}")
    run.add_argument("--prompt")
    run.add_argument("--prompt-file")
    run.add_argument("--messages", help="file with one user message per line (multi-turn)")
    run.add_argument("--token", action="append", help="grep-unique discriminator (repeatable)")
    run.add_argument("--expect-event")
    run.add_argument("--expect-hook", help="substring of the hook script path, e.g. workspace/scope.py")
    run.add_argument("--expect-delivery", choices=["parent", "subagent", "none", "any"])
    run.add_argument("--allowed-tools")
    run.add_argument("--max-turns", type=int)
    run.add_argument("--plugin-dir")
    run.add_argument("--cwd")
    run.add_argument("--env", action="append", help="KEY=VALUE for the claude process")
    run.add_argument("--name")
    run.add_argument("--out-dir")
    run.add_argument("--timeout", type=int, default=900)
    run.add_argument("--dry-run", action="store_true")
    score = sub.add_parser("score", help="re-score a saved run directory")
    score.add_argument("--run", required=True)
    sub.add_parser("list-cases", help="list case files")
    args = parser.parse_args(argv)

    if args.command == "list-cases":
        for path in sorted(CASES_DIR.glob("*.json")):
            try:
                desc = json.loads(path.read_text()).get("description", "")
            except json.JSONDecodeError:
                desc = "(invalid JSON)"
            print(f"{path.stem:<24} {desc}")
        return EXIT_PASS
    if args.command == "score":
        return score_run(Path(args.run).resolve())

    spec = _resolve_spec(args)
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    name = args.name or args.case or "adhoc"
    out = Path(args.out_dir).resolve() if args.out_dir else DEFAULT_OUT_ROOT / f"{name}-{stamp}"
    _apply_scratch(spec, out)
    run_case(spec, out, args.timeout, args.dry_run)
    if args.dry_run:
        return EXIT_PASS
    return score_run(out)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit as ending:
        # A case refused before anything is launched raises its "VOID: ..." reason
        # as the exit value, which Python turns into exit 1, the FAIL code. Such a
        # run says nothing about the plugin, so it exits VOID, with the same text
        # on stderr.
        if isinstance(ending.code, str) and ending.code.startswith("VOID:"):
            print(ending.code, file=sys.stderr)
            sys.exit(EXIT_VOID)
        raise
