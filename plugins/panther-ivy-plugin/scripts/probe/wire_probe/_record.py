"""A Probe case recorded: one ``claude`` session run as the case says, and its Probe record written.

:func:`record` loads and stages the case (:mod:`._case`), builds its scratch tree, mints the session
id, writes the settings file, opens the session through a :class:`~._session.Session` and drives it
one line per turn, then leaves the Probe record in the run directory: ``run.json``, the event
stream, ``stderr.txt``, ``debug.txt`` and a copy of scratch. The judge reads that record and nothing
else.

Between turns the harness acts on three lines of its own, which reach no session: ``SLEEP:<s>``
pauses, ``ARM`` performs the case's ``arm`` block, and ``KILL:<mode>`` SIGKILLs this run's own
server of that mode.

A driven case that sets ``answer_questions`` runs its session with a question host
(:mod:`._session`): its command line adds ``--permission-prompt-tool stdio`` and keeps
``EnterPlanMode`` and ``ExitPlanMode`` off the session, so its tools differ from any other case's
by ``AskUserQuestion`` alone, and ``run.json`` keeps each question and the answer given, which the
judge does not read.

However the recording ends, the record says how. ``run.json`` is rewritten at the end with the
exit code, the time taken, the end time and the messages actually sent; a turn that got no result
is named in it, and so is a **recording error**: an error in the harness's own work after the first
session started, such as a ``KILL:`` or ``ARM`` line it could not perform, a write that failed, or a
bug in this module. The record is completed and scratch copied into it before the error goes on, as
:class:`RecordingError`, so the judge reads the record as it reads any other. An operator's Ctrl-C
completes the record the same way and is then raised again.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import traceback
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ._case import COPY_EXCLUDED, HARNESS_PLUGIN_ROOT, Roots, StagedCase, load, stage
from ._case_format import (
    ARM_DIRECTIVE,
    INTERRUPTED_BY_THE_OPERATOR,
    KILL_DIRECTIVE,
    SLEEP_DIRECTIVE,
    is_directive,
    recording_error_text,
)
from ._session import TURN_WAIT_S, ClaudeCLI, Session


class RecordingError(Exception):
    """The harness's own work failed after the first session started; the Probe record is complete.

    The recording ended its session, completed ``run.json`` (with ``recording_error``) and copied
    scratch into the record before raising this, so judging the record gives the verdict, and
    judging it again gives the same one. The message reads like the verdict's reason:
    ``<directive or kind> at message N: <text>``.

    Attributes:
        out: The run directory, which holds the complete Probe record.
        error: The record's ``recording_error``: ``kind`` (the exception's class), ``text`` (its
            message), ``message`` (the number of the case line it died at, from 1 over the case's
            ``messages``, or ``None`` outside one), ``line`` (that line) and ``traceback``.
    """

    def __init__(self, out: Path, error: Mapping[str, Any]) -> None:
        super().__init__(recording_error_text(error))
        self.out = out
        self.error = dict(error)


@dataclass
class _Run:
    """What a recording knows about its case once the case is staged and the run has an id.

    Attributes:
        staged: The staged case.
        fields: The case's keys as plain values, for what the run reads and ``run.json`` keeps.
        out: The run directory.
        session_id: This run's session id.
        prompt: The prompt with ``{sid}`` filled in, or what the case gave when it has none.
        messages: The messages with ``{sid}`` filled in.
        settings_file: The file written for ``--settings``, or ``None``.
        live_pid: The ``{live_pid}`` sleeper's PID, once it has been started.
    """

    staged: StagedCase
    fields: dict[str, Any]
    out: Path
    session_id: str
    prompt: str | None
    messages: list[str]
    settings_file: str | None = None
    live_pid: int | None = None

    @property
    def obs_dir(self) -> Path:
        """The run's observability directory, the one the session's environment names."""
        return self.out / "obs"


@dataclass
class _Progress:
    """How far one session of the run got, kept up to date as it goes so an error still leaves it.

    Attributes:
        opened: The ``claude`` process was started.
        at: The case line being performed, as its number from 1 over the case's ``messages`` and
            the line itself; ``None`` outside the drive.
        sent: The lines sent to the session, in order, the one that got no result included.
        no_result: The line whose turn got no result, which ended the drive.
        closed: The process was closed, so ``returncode`` is its exit code.
        returncode: The exit code :meth:`~._session.Conversation.close` gave.
        answered: The questions a question host answered, as
            :meth:`~._session.Conversation.answered` gave them at the close.
    """

    opened: bool = False
    at: tuple[int, str] | None = None
    sent: list[str] = field(default_factory=list)
    no_result: tuple[int, str] | None = None
    closed: bool = False
    returncode: int | None = None
    answered: list[dict[str, Any]] = field(default_factory=list)


#: The tools a question host's session is kept from, as ``--disallowedTools`` takes them.
_PLAN_MODE_TOOLS = "EnterPlanMode,ExitPlanMode"


def _command(
    run: _Run,
    sid: str,
    *,
    prompt: str | None,
    messages: list[str],
    resume_from: str | None = None,
    fork: bool = True,
) -> list[str]:
    cmd = [
        "claude",
        "-p",
        "--plugin-dir",
        run.fields["plugin_dir"],
        "--permission-mode",
        "default",
        "--output-format",
        "stream-json",
        "--verbose",
        "--max-turns",
        str(run.fields["max_turns"]),
        "--debug-file",
        str(run.out / "debug.txt"),
    ]
    if run.settings_file:
        cmd += ["--settings", run.settings_file]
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
    if messages:
        cmd += ["--input-format", "stream-json"]
    if messages and run.fields.get("answer_questions"):
        # The question host answers the session's permission prompts on stdin. With it, ``-p``
        # offers EnterPlanMode and ExitPlanMode as well as AskUserQuestion; both stay off, since
        # plan mode refuses tool calls silently while the run still looks clean.
        cmd += ["--permission-prompt-tool", "stdio", "--disallowedTools", _PLAN_MODE_TOOLS]
    if run.fields.get("allowed_tools"):
        cmd += ["--allowedTools", run.fields["allowed_tools"]]
    for extra_dir in run.staged.add_dirs:
        cmd += ["--add-dir", extra_dir]
    if prompt and not messages:
        cmd.insert(2, prompt)
    return cmd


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
    hooks = str(HARNESS_PLUGIN_ROOT / "hooks" / "scripts")
    if hooks not in sys.path:
        sys.path.insert(0, hooks)
    from lib.server_evidence import own_pid_file  # pyright: ignore[reportMissingImports]

    return own_pid_file(sid)


def _run_sessions_dir(run: _Run) -> Path:
    """The sessions directory of the run's observability directory, refused unless it is the run's.

    The effective ``IVY_OBSERVABILITY_DIR`` is the case's own value when it sets one, else the
    run's ``obs`` directory, which the harness sets for every case. PID files live in the Session
    folders under it, so a value outside the run's own directories -- the run directory and its
    scratch -- could name a live peer's server. Staging refuses a case whose value is outside them,
    but it resolves the path before scratch exists; this check, made when the line is performed,
    also refuses a symlink the session put in its place during the run.

    Args:
        run: The run.

    Returns:
        ``<observability dir>/sessions``.

    Raises:
        ValueError: The observability directory resolves to neither of the run's own directories.
    """
    owned = [run.obs_dir.resolve().parent, run.staged.scratch.resolve()]
    raw = run.staged.env.get("IVY_OBSERVABILITY_DIR") or str(run.obs_dir)
    obs = Path(raw).resolve()
    if not any(obs.is_relative_to(d) for d in owned):
        raise ValueError(
            f"KILL needs the run's own observability directory; IVY_OBSERVABILITY_DIR is {raw!r}, "
            f"outside the run directory and its scratch ({', '.join(str(d) for d in owned)})"
        )
    return obs / "sessions"


def _kill_server(run: _Run, mode: str) -> list[str]:
    """SIGKILL this session's one live server of ``mode``, named by its PID file in the run.

    Statusline Repair ticket 40, item 3 (31's ruling R8; plan-time ruling P1). The driver calls this
    on a ``KILL:<mode>`` line. SIGKILL, not SIGTERM: no ``atexit`` runs, so a killed LSP's sidecar
    port file survives, fresh and refusing -- the state ticket 42(b)'s three-strike deny needs.

    The PID files are read from the run's own Session folders (:func:`_run_sessions_dir`), or a
    stray match could be a live peer's server: ``mcp`` from this session's folder, ``lsp`` from
    every folder of the run. A file whose process is dead is skipped and named, a file naming the
    harness or the ``{live_pid}`` sleeper is spared and named, and exactly one live file must remain.

    Args:
        run: The run.
        mode: ``"mcp"`` or ``"lsp"``.

    Returns:
        One line per action and per skipped or spared file, for the run log.

    Raises:
        ValueError: The observability directory resolves outside the run (:func:`_run_sessions_dir`),
            or not exactly one live file matches. Nothing is signalled then.
    """
    sessions = _run_sessions_dir(run)
    sid = run.session_id
    pid_dir = sessions / sid if mode == "mcp" else sessions
    candidates = sorted(pid_dir.glob(f"{mode}-*.pid") if mode == "mcp" else pid_dir.glob(f"*/{mode}-*.pid"))
    pattern = _server_pid_pattern(mode, sid)
    spared_pids = {os.getpid(): "the harness"}
    if run.live_pid:
        spared_pids[int(run.live_pid)] = "{live_pid}"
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


def _arm_scratch(run: _Run) -> list[str]:
    """Perform a case's ``arm`` block in its scratch directory: write files, then mark executables.

    Hook-tool-contract ticket 24 (ruling 8 of 23). Some seeds must be armed AFTER SessionStart and
    WITHOUT a model turn: a fake ``ps`` that is live at SessionStart makes every SessionStart hook pay
    its 2 s timeout per call, and both Opus 5 and Sonnet 5 refuse to arm one themselves ("process
    masquerading", ticket 21). The driver performs this when it meets the ``ARM`` message line.

    ``{sid}`` expands in a file's name and content, and a name beginning ``{obs}/`` lands in the
    run's observability directory instead of scratch (Statusline Repair ticket 20): the readiness
    hooks read only this session's PID files and its logs in ``{obs}/sessions/<sid>/``, so a seed
    that stands for this session's own server must be able to name it.

    ``{live_pid}`` expands the same way, to the throwaway sleeper :func:`_spawn_live_pid` started
    for this run (Statusline Repair ticket 40, item 4): a seed that must name a LIVE process --
    ``mcp-…-{sid}-{live_pid}.pid``, which SessionEnd's ``cleanup/ivy-lsp.py`` will SIGTERM --
    names that child, never the harness. The sleeper is started before the first session for every
    ``arm`` block that names it, and staging refused an ``ARM`` line with no ``arm`` block.

    Args:
        run: The run; its case's ``arm`` block has the shape
            ``{"files": {"<rel>": "<content>"}, "executable": ["<rel>", ...]}``.

    Returns:
        One line per action taken, for the run log.

    Raises:
        ValueError: A path resolves outside scratch (or, for an ``{obs}/`` path, outside the
            observability directory). Staging refused a path that leaves its base as written, but
            it resolved the path before scratch existed; a symlink the session made there during
            the run is caught here.
        FileNotFoundError: An ``executable`` entry names a file that is not there. Staging refused
            one that nothing the case writes or copies creates, so the session removed it.
    """
    arm = run.fields["arm"]
    scratch = run.staged.scratch.resolve()
    obs = run.obs_dir.resolve()
    sid = run.session_id

    def fill(text: str) -> str:
        if sid:
            text = text.replace("{sid}", sid)
        return text.replace("{live_pid}", str(run.live_pid))

    def inside(rel: str) -> Path:
        rel = fill(rel)
        base, where = scratch, "scratch"
        if rel.startswith("{obs}/"):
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


def _spawn_live_pid(run: _Run) -> subprocess.Popen | None:
    """Start the throwaway sleeper ``{live_pid}`` names, when the case's ``arm`` block names it.

    Statusline Repair ticket 40, item 4 (31's ruling R8). A seed that stands for this session's
    own live server needs a PID that is really alive. It cannot be the harness's: SessionEnd's
    ``cleanup/ivy-lsp.py`` SIGTERMs every live process this session's ``mcp-*`` PID files name, and
    SessionEnd fires in a probe, so the harness would kill itself. A child that sleeps is the
    disposable stand-in; :func:`_reap_live_pid` ends it after the run.

    Args:
        run: The run; only its case's ``arm`` block is read.

    Returns:
        The sleeper process, or ``None`` when nothing in ``arm`` names ``{live_pid}``.
    """
    if "{live_pid}" not in json.dumps(run.fields.get("arm") or {}):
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


def _sent_messages(run: _Run) -> list[str]:
    """Return the lines a run really sends to its session, in order.

    A ``SLEEP:``, ``ARM`` or ``KILL:`` line is the harness's own directive and reaches no session;
    a case with a ``prompt`` sends that one line. The run record written before launch keeps this
    list, so a saved run can be read turn by turn; the end of the run narrows it to what was sent.
    """
    if run.messages:
        return [message for message in run.messages if not is_directive(message)]
    return [run.prompt] if run.prompt else []


def _snapshot(run: _Run) -> dict[str, tuple[bytes, float, float]]:
    """Record the bytes and timestamps of every file in the case's ``teardown``.

    A case that must exercise a real tool on a real target has to edit a
    tracked file, and the probe must not be the reason the working tree
    changed. Content alone is not enough to restore: the freshness machinery
    these probes exist to test reads *mtime*, so a file restored byte-for-byte
    under a new mtime would leave the index reading ``stale_minor`` until the
    next rebuild -- the probe would create the very drift it went to measure.

    Args:
        run: The run; its case's ``teardown`` is a list of paths relative to the session's cwd.

    Returns:
        Mapping of absolute path to ``(bytes, mtime, atime)``. A path that does
        not exist is skipped rather than recorded as empty, so a restore can
        never create a file the run was supposed to.
    """
    saved: dict[str, tuple[bytes, float, float]] = {}
    for rel in run.fields.get("teardown") or []:
        path = Path(run.staged.cwd) / rel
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


def _session_env(run: _Run) -> dict[str, str]:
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
    env["IVY_OBSERVABILITY_DIR"] = str(run.obs_dir)
    env.update(run.staged.env)
    return env


def _write_settings(run: _Run) -> Path | None:
    """Write a case's ``settings`` to ``<out>/settings.json``, for ``--settings``.

    ``{plugin}`` expands to the plugin's manifest name plus ``@inline``, the key Claude Code
    stores a ``--plugin-dir`` plugin's options under in ``pluginConfigs`` -- so a case can set a
    plugin option and nothing else (Statusline Repair ticket 15 site 2d). A plain token replace,
    like every other expansion here.

    Args:
        run: The run; its case's ``settings`` is optional. The run directory is created if missing.

    Returns:
        The file written, also recorded as the run's ``settings_file``; ``None`` when the case
        carries no settings.
    """
    settings = run.fields.get("settings")
    if not settings:
        return None
    plugin_key = f"{run.staged.plugin_name}@inline"
    text = json.dumps(settings, indent=2).replace("{plugin}", plugin_key)
    run.out.mkdir(parents=True, exist_ok=True)
    path = run.out / "settings.json"
    path.write_text(text + "\n")
    run.settings_file = str(path)
    return path


def _check_manifest_keys(run: _Run) -> list[tuple[bool, str]]:
    """Check ``setup.manifest_keys`` before anything is launched.

    Each entry is ``{"path", "key"}``: a requirements manifest in the run's scratch tree, and a
    requirement its ``requirements`` mapping must hold. ``{scratch}`` and ``{cwd}`` expand in the
    path. The YAML is parsed, so an id that only appears in a comment, in a requirement's text or
    under another mapping is not a requirement.

    A case that asks a session to work on a requirement the fixture does not hold cannot pass,
    and launching it again would not change that. So a missing requirement, a missing manifest
    and malformed YAML are each a failed check here, which :func:`record` turns into a run that
    is not launched and the judge into a probe FAIL -- never a VOID. A missing PyYAML is
    refused when the case is staged, before anything is written.
    """
    wanted = (run.fields.get("setup") or {}).get("manifest_keys") or []
    if not wanted:
        return []
    import yaml
    results: list[tuple[bool, str]] = []
    for entry in wanted:
        raw, key = entry["path"], entry["key"]
        label = f"manifest {raw}: requirement {key!r}"
        manifest = Path(raw.replace("{scratch}", str(run.staged.scratch)).replace("{cwd}", run.staged.cwd))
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


def _keep_scratch(run: _Run) -> None:
    """Copy the run's scratch tree into the run directory and remove it from the temp root."""
    scratch = run.staged.scratch
    if scratch.exists():
        shutil.copytree(scratch, run.out / "scratch", dirs_exist_ok=True)
        shutil.rmtree(scratch.parent, ignore_errors=True)


def _copy_trees(staged: StagedCase) -> list[str]:
    """Copy each planned ``setup.copy_tree`` source into scratch as real files.

    The plan, and every refusal, is the case module's (:func:`._case.plan_copies`, run when the case
    was staged); this copies it. Symlinks are followed (``symlinks=False``), so the copy holds real
    files, and the excluded state directories are left out at any depth.

    Args:
        staged: The staged case, whose ``copies`` is the plan.

    Returns:
        One line per tree copied, for the run log.
    """
    done: list[str] = []
    for dest_rel, src_rel, src, dest in staged.copies:
        shutil.copytree(
            src, dest, symlinks=False, ignore=shutil.ignore_patterns(*COPY_EXCLUDED), dirs_exist_ok=True
        )
        count = sum(1 for p in dest.rglob("*") if p.is_file())
        done.append(f"copied {src_rel} to {dest_rel} ({count} files)")
    return done


def _prepare_scratch(staged: StagedCase, fields: Mapping[str, Any]) -> None:
    """Create the model-facing scratch directory and the directories the run needs, then seed it.

    The case was placed, and refused or not, when it was staged, so nothing here refuses.
    """
    staged.scratch.mkdir(parents=True, exist_ok=True)
    for directory in staged.run_dirs:
        directory.mkdir(parents=True, exist_ok=True)
    # Trees first, so ``scratch_files`` can overlay a copied file (Statusline Repair ticket 40,
    # item 5). The repository is the one the harness was launched in (``Roots.launch``).
    if staged.copies:
        for line in _copy_trees(staged):
            print(f"[wire-probe] setup: {line}", flush=True)
    for rel, content in (fields.get("setup") or {}).get("scratch_files", {}).items():
        target = staged.scratch / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)


def _converse(
    session: Session,
    run: _Run,
    cmd: list,
    env: dict,
    stream: Path,
    timeout: int,
    messages: list[str],
    progress: _Progress,
) -> None:
    """Run the ``claude`` process for one session of the case, keeping ``progress`` up to date.

    Split out of :func:`record` so the snapshot/restore pair can wrap the whole
    execution in one ``try``/``finally`` without indenting it.

    A case with ``messages`` is driven one line per turn. A ``SLEEP:<seconds>`` line
    pauses instead of sending. An ``ARM`` line runs :func:`_arm_scratch` and sends
    nothing: the seed is armed between turns, by the harness, never by a model. A
    ``KILL:<mode>`` line runs :func:`_kill_server` with the mode and sends nothing
    either. Each sent line waits for its turn's ``result`` for the case's
    ``message_wait_s``, else :data:`TURN_WAIT_S`. A turn with no ``result`` ends the drive,
    and ``progress`` names it. The
    process is closed whatever happens, and its exit code is kept in ``progress``
    before any error goes on: ``None`` when the driven process outlived its close and
    was killed unreaped, ``-1`` when a one-shot process was killed at its wall clock.
    A driven case that sets ``answer_questions`` opens its session as a question host,
    and the questions it answered are kept in ``progress`` at the close.
    """
    driven = bool(messages)
    within = run.fields.get("message_wait_s", TURN_WAIT_S)
    conversation = session.open(
        cmd,
        cwd=run.staged.cwd,
        env=env,
        stream=stream,
        stderr=run.out / "stderr.txt",
        driven=driven,
        answer_questions=driven and bool(run.fields.get("answer_questions")),
    )
    progress.opened = True
    try:
        for index, message in enumerate(messages, 1):
            progress.at = (index, message)
            if message.startswith(SLEEP_DIRECTIVE):
                time.sleep(float(message[len(SLEEP_DIRECTIVE):]))
                continue
            if message == ARM_DIRECTIVE:
                for line in _arm_scratch(run):
                    print(f"[wire-probe] armed: {line}", flush=True)
                continue
            if message.startswith(KILL_DIRECTIVE):
                for line in _kill_server(run, message[len(KILL_DIRECTIVE):]):
                    print(f"[wire-probe] {line}", flush=True)
                continue
            print(f"[wire-probe] sent message {index}", flush=True)
            progress.sent.append(message)
            if not conversation.say(message, within=within):
                progress.no_result = (index, message)
                print(f"[wire-probe] no result for message {index}", flush=True)
                break
        progress.at = None
    except BaseException:
        # An ARM that raises (or anything else) must not orphan the claude child: kill it, then let
        # the error through (ticket 24).
        conversation.abort()
        raise
    finally:
        progress.returncode = conversation.close(timeout=60 if driven else timeout)
        progress.closed = True
        progress.answered = conversation.answered()


def _shell_quote(arg: str) -> str:
    return arg if re.fullmatch(r"[A-Za-z0-9_./:=,-]+", arg) else repr(arg)


def record(
    case: Path | Mapping,
    out: Path,
    *,
    overrides: Mapping | None = None,
    roots: Roots | None = None,
    session: Session | None = None,
    timeout: int = 900,
    dry_run: bool = False,
) -> Path:
    """Record one Probe case: run its ``claude`` session and leave the Probe record in ``out``.

    The case is loaded and staged first, so a case that can be refused is refused before the run
    directory or the scratch tree exists. Then the scratch tree is built and seeded, the session id
    minted, and ``run.json`` written before anything is launched. A failed ``setup.manifest_keys``
    check launches nothing: the record holds the failed check, which the judge reads as a FAIL. A
    case with a ``seed`` runs it as a session of its own first, and its main session resumes or
    forks it; a seed that exits non-zero stops the run before the main session is launched. The
    files a case's ``teardown`` names are put back after the run, whatever happens to it. Then
    ``run.json`` is completed with how the recording ended (:func:`_complete`) and the scratch
    tree is copied into the record, whether the recording finished or failed.

    Args:
        case: A case file, or a case's mapping.
        out: The run directory; created if missing.
        overrides: What the command line sets, as :func:`._case.load` takes them.
        roots: The outside directories; read now when left out.
        session: What opens the ``claude`` process; the real command line (:class:`ClaudeCLI`) when
            left out.
        timeout: Wall-clock cap in seconds for a one-shot ``claude`` process.
        dry_run: Build the scratch tree, write ``run.json`` and print the command, and launch
            nothing.

    Returns:
        The run directory.

    Raises:
        CaseRefused: The case is refused at loading or staging; nothing has been written.
        RecordingError: The harness's own work failed after the first session started (a ``KILL:``
            or ``ARM`` line it could not perform, a failed write, a bug); the session was ended,
            the record completed and scratch copied in first. Its cause is the original error.
        KeyboardInterrupt: The operator interrupted the recording; raised again once the record
            is completed the same way.
    """
    roots = roots or Roots()
    staged = stage(load(case, overrides=overrides, roots=roots), out, roots=roots)
    fields = staged.case.as_spec()
    _prepare_scratch(staged, fields)
    out.mkdir(parents=True, exist_ok=True)
    sid = str(uuid.uuid4())
    # A ``seed`` block makes this a two-phase case: phase 1 runs the seed prompt in its own
    # session, phase 2 forks it. Nothing else reaches a `fork` SessionStart -- a fork is only
    # ever produced by resuming -- and that source was silently unmatched by every scoped
    # matcher in the plugin until ticket 16.
    seed = fields.get("seed")
    seed_sid = str(uuid.uuid4()) if seed else None
    # `seed.fork` (default true) picks which gesture phase 2 uses. True forks, so phase 2 gets a
    # NEW id; false resumes plainly, so it KEEPS the seed's -- and then `sid` must be that id,
    # or every `{sid}` assertion would point at a session that never ran.
    seed_forks = bool((seed or {}).get("fork", True))
    if seed and not seed_forks:
        sid = seed_sid or sid
    # The session id is minted here, after staging expanded everything else; the seed prompt below
    # is expanded for the same reason. The readiness hooks read only the payload session's own
    # evidence, so the prompt, the messages and the ``arm`` block can name the run's session.
    run = _Run(
        staged=staged,
        fields=fields,
        out=out,
        session_id=sid,
        prompt=staged.prompt.replace("{sid}", sid) if staged.prompt else staged.prompt,
        messages=[m.replace("{sid}", sid) for m in staged.messages],
    )
    _write_settings(run)
    cmd = _command(run, sid, prompt=run.prompt, messages=run.messages, resume_from=seed_sid, fork=seed_forks)
    env = _session_env(run)
    meta = {
        "session_id": sid,
        "seed_session_id": seed_sid,
        "command": cmd,
        "cwd": staged.cwd,
        "plugin_dir": fields["plugin_dir"],
        "plugin_name": staged.plugin_name,
        "tokens": fields["tokens"],
        "expect": fields["expect"],
        "messages": _sent_messages(run),
        "pre_launch": _check_manifest_keys(run),
        "scratch_dir": str(staged.scratch),
        "settings_file": run.settings_file,
        "case": fields.get("case_name"),
        "started_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
    }
    if "message_wait_s" in fields:
        meta["message_wait_s"] = fields["message_wait_s"]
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
        _keep_scratch(run)
        return out
    # Snapshot before anything runs, and restore in the ``finally`` below, so
    # a timeout or a crash leaves the tree as it was found. A probe that dirties
    # the working tree only on the happy path is worse than one that never
    # cleans up, because the failure is the case you forget to check.
    saved = _snapshot(run)
    session = session or ClaudeCLI()
    stream = out / "stream.jsonl"
    started = time.time()
    sleeper = None
    seed_progress, main_progress = _Progress(), _Progress()
    # From the sleeper's start to the last session's close, an error is a recording error: the
    # tree is put back and the sleeper reaped (the inner ``finally``), then the record is completed
    # and scratch copied into it before the error goes on (the handlers below).
    try:
        try:
            # Inside the ``try`` so the ``finally`` reaps it whatever happens to the run.
            sleeper = _spawn_live_pid(run)
            if sleeper is not None:
                run.live_pid = meta["live_pid"] = sleeper.pid
                print(f"[wire-probe] live_pid child {sleeper.pid}", flush=True)
            if seed_sid:
                # Phase 1. Its own command so the seed turn carries no `messages` driver and no
                # resume; its stream is kept separately, because the case's expectations are about
                # the FORK and scoring the seed's stream alongside would let the parent satisfy
                # them -- which is the whole distinction this case exists to draw.
                # Staging expands `prompt`, `messages` and `env`, but before any session id exists,
                # and it never expands `seed` -- so the seed prompt is expanded here, where `{sid}`
                # and `{seed_sid}` are finally known. Ticket 16's seed carried no tokens, which is
                # why the gap survived until ticket 18 needed a seed that writes its own session id
                # into the file under test.
                seed_fill = {
                    "{scratch}": str(staged.scratch),
                    "{cwd}": staged.cwd,
                    "{seed_sid}": seed_sid,
                    "{sid}": sid,
                }
                seed_prompt = str((seed or {})["prompt"])
                for token, value in seed_fill.items():
                    seed_prompt = seed_prompt.replace(token, value)
                meta["seed_message"] = seed_prompt
                seed_cmd = _command(run, seed_sid, prompt=seed_prompt, messages=[])
                print(f"[wire-probe] seed session {seed_sid}")
                print("[wire-probe] " + " ".join(_shell_quote(c) for c in seed_cmd))
                _converse(session, run, seed_cmd, env, out / "seed-stream.jsonl", timeout, [], seed_progress)
                if seed_progress.returncode != 0:
                    # Without a parent there is nothing to fork, so the case cannot run at all,
                    # and the main session is not launched: scored as a fork, a plain `startup`
                    # session would be called one.
                    print(
                        f"[wire-probe] seed session failed (rc={seed_progress.returncode}); "
                        "the main session is not launched",
                        flush=True,
                    )
            if seed_sid is None or seed_progress.returncode == 0:
                _converse(session, run, cmd, env, stream, timeout, run.messages, main_progress)
        finally:
            _restore(saved)
            if sleeper is not None:
                meta["live_pid_outcome"] = _reap_live_pid(sleeper)
                print(f"[wire-probe] live_pid child {sleeper.pid}: {meta['live_pid_outcome']}", flush=True)
    except KeyboardInterrupt as interrupt:
        _complete(meta, run, seed_progress, main_progress, interrupt, started)
        _keep_scratch(run)
        raise
    except Exception as error:
        _complete(meta, run, seed_progress, main_progress, error, started)
        _keep_scratch(run)
        raise RecordingError(out, meta["recording_error"]) from error
    _complete(meta, run, seed_progress, main_progress, None, started)
    _keep_scratch(run)
    return out


def _complete(
    meta: dict[str, Any],
    run: _Run,
    seed: _Progress,
    main: _Progress,
    failure: BaseException | None,
    started: float,
) -> None:
    """Complete the Probe record: say how the recording ended, and rewrite ``run.json``.

    ``returncode`` is the main session's exit code, absent when that session never ran (its seed
    failed, or the error came first); ``seed_returncode`` is the seed's, when it closed.
    ``messages`` becomes the lines actually sent, so a turn check can tell a message that was never
    sent from one that got no answer; ``no_result`` names the line whose turn got no result. A
    case that sets ``answer_questions`` gets ``questions``: each question its session asked and
    the answer the question host gave, recorded and never judged. A failure is kept as
    ``recording_error``, its traceback included.

    Args:
        meta: The record written before launch, completed in place.
        run: The run.
        seed: The seed session's progress (never opened when the case has no seed).
        main: The main session's progress.
        failure: The error that ended the recording, or ``None``.
        started: When the first session was about to start, as ``time.time()``.
    """
    if seed.closed:
        meta["seed_returncode"] = seed.returncode
    if main.closed:
        meta["returncode"] = main.returncode
    meta["seconds"] = round(time.time() - started, 1)
    meta["ended_at"] = _dt.datetime.now(_dt.timezone.utc).isoformat()
    if run.messages:
        meta["messages"] = list(main.sent)
    else:
        meta["messages"] = _sent_messages(run) if main.opened else []
    if main.no_result is not None:
        meta["no_result"] = {"message": main.no_result[0], "line": main.no_result[1]}
    if run.fields.get("answer_questions"):
        meta["questions"] = list(main.answered)
    if failure is not None:
        interrupted = isinstance(failure, KeyboardInterrupt)
        meta["recording_error"] = {
            "kind": INTERRUPTED_BY_THE_OPERATOR if interrupted else type(failure).__name__,
            "text": str(failure),
            "message": main.at[0] if main.at else None,
            "line": main.at[1] if main.at else None,
            "traceback": "".join(traceback.format_exception(failure)),
        }
    (run.out / "run.json").write_text(json.dumps(meta, indent=2))
