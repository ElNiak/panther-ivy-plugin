"""The wire probe's ``run`` command, driven at its command line against a stub ``claude``.

A ``--dry-run`` returns before most of what a run does: the environment the session is
given, the two phases of a seeded case, ``ARM``, ``KILL``, the ``{live_pid}`` sleeper, the
turn-by-turn drive, teardown and the copy-back of scratch. Every shipped case is run here
through ``scripts/probe/wire-probe.py`` as an operator runs it, in a child process, with a
stub ``claude`` first on ``PATH``. The stub records the argv, working directory, environment
and stdin it was given and answers each message with one ``result``, so a run costs nothing,
needs no network and writes nothing under the real ``~/.claude``.

What each run must show is derived from that case's own JSON, so a new case is checked
without an edit here. A case with a ``SLEEP:`` line waits for real; those run only when
``WIRE_PROBE_SLEEP_CASES=1`` is set. Their dry runs always run.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "scripts" / "probe" / "wire-probe.py"
CASES = PLUGIN_ROOT / "scripts" / "probe" / "cases"
PLUGIN_NAME = json.loads((PLUGIN_ROOT / ".claude-plugin" / "plugin.json").read_text())["name"]

#: Set to ``1`` to run the cases whose ``SLEEP:`` lines make them slow (545 s in all).
SLEEP_GATE = "WIRE_PROBE_SLEEP_CASES"

#: The ids a launching session would leak; the harness must drop all three.
LEAKED = {
    "IVY_SESSION_ID": "leaked-ivy-session",
    "CLAUDE_CODE_SESSION_ID": "leaked-claude-code-session",
    "CLAUDE_SESSION_ID": "leaked-claude-session",
}

#: What the stub writes over each teardown file, and what the test seeds there first.
SEEDED_BYTES = b"seeded by the test\n"
STUB_BYTES = b"rewritten by the stub\n"
SEEDED_TIMES = (1_000_000_000, 1_000_000_100)  # atime, mtime

_STUB = r'''#!{python}
"""Stand-in for ``claude``: records what it was given and answers every message."""
import json, os, sys, time

records = os.environ["WIRE_PROBE_STUB_RECORDS"]
os.makedirs(records, exist_ok=True)
index = 0
while True:
    try:
        fd = os.open(os.path.join(records, f"inv-{{index:02d}}.json"), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        break
    except FileExistsError:
        index += 1
argv = sys.argv[1:]
with os.fdopen(fd, "w") as fh:
    json.dump({{"argv": argv, "cwd": os.getcwd(), "env": dict(os.environ)}}, fh)
for rel in filter(None, os.environ.get("WIRE_PROBE_STUB_TOUCH", "").split(os.pathsep)):
    with open(os.path.join(os.getcwd(), rel), "wb") as fh:
        fh.write({stub_bytes!r})
sid = ""
for flag in ("--session-id", "--resume"):
    if flag in argv:
        sid = argv[argv.index(flag) + 1]
        break
plugin_dir = argv[argv.index("--plugin-dir") + 1]


def emit(event):
    sys.stdout.write(json.dumps(event) + "\n")
    sys.stdout.flush()


def result():
    emit({{"type": "result", "subtype": "success", "is_error": False, "num_turns": 1,
          "result": "stub", "session_id": sid}})


emit({{"type": "system", "subtype": "init", "session_id": sid,
      "plugins": [{{"name": {plugin_name!r}, "path": plugin_dir}}]}})
streamed = "--input-format" in argv and argv[argv.index("--input-format") + 1] == "stream-json"
if not streamed:
    result()
    sys.exit(0)
delay = float(os.environ.get("WIRE_PROBE_STUB_DELAY") or 0)
lines = os.path.join(records, f"inv-{{index:02d}}.lines.jsonl")
for line in sys.stdin:
    received = time.time()
    time.sleep(delay)
    result()
    with open(lines, "a") as fh:
        fh.write(json.dumps({{"line": json.loads(line), "received": received,
                             "answered": time.time()}}) + "\n")
'''

_REFUSING_STUB = '#!/bin/sh\ntouch "$(dirname "$0")/launched"\nexit 1\n'


def _case_names() -> list[str]:
    return sorted(path.stem for path in CASES.glob("*.json"))


def _case(name: str) -> dict:
    return json.loads((CASES / f"{name}.json").read_text())


def _sleeps(case: dict) -> bool:
    return any(str(m).startswith("SLEEP:") for m in case.get("messages") or [])


def _gated(names: list[str]) -> list:
    gate = pytest.mark.skipif(
        os.environ.get(SLEEP_GATE) != "1",
        reason=f"a case with SLEEP lines; set {SLEEP_GATE}=1 to run it",
    )
    return [pytest.param(n, marks=gate) if _sleeps(_case(n)) else n for n in names]


class Harness:
    """One temporary world for one run: a stub on ``PATH``, a live cwd, a temp root, a home."""

    def __init__(self, root: Path, refusing: bool = False) -> None:
        self.root = root
        self.bin = root / "bin"
        self.bin.mkdir()
        claude = self.bin / "claude"
        if refusing:
            claude.write_text(_REFUSING_STUB)
        else:
            claude.write_text(
                _STUB.format(python=sys.executable, stub_bytes=STUB_BYTES, plugin_name=PLUGIN_NAME)
            )
        claude.chmod(0o755)
        self.records = root / "records"
        self.live = root / "live"
        self.live.mkdir()
        self.temp = root / "t"
        self.temp.mkdir()
        (root / "home").mkdir()
        self.out = root / "out"
        # No IVY_* or GIT_* variable of this process reaches the child; the three session ids
        # a launching session would leak are put back on purpose, to be dropped by the harness.
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("IVY_", "GIT_"))}
        self.env.update(LEAKED)
        self.env["PATH"] = f"{self.bin}{os.pathsep}{self.env.get('PATH', '')}"
        self.env["TMPDIR"] = str(self.temp)
        self.env["HOME"] = str(root / "home")
        self.env["WIRE_PROBE_STUB_RECORDS"] = str(self.records)

    def run(self, *argv: str, timeout: int = 120) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT), "run", *argv, "--out-dir", str(self.out), "--cwd", str(self.live)],
            cwd=self.live,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    @property
    def scratch(self) -> Path:
        return self.temp.resolve() / "ivy-wire-probe" / self.out.name / "scratch"

    @property
    def launched(self) -> bool:
        return (self.bin / "launched").exists()

    def invocations(self) -> list[dict]:
        found = []
        for path in sorted(self.records.glob("inv-*.json")):
            record = json.loads(path.read_text())
            lines = path.with_name(path.stem + ".lines.jsonl")
            record["lines"] = (
                [json.loads(raw) for raw in lines.read_text().splitlines()] if lines.exists() else []
            )
            found.append(record)
        return found

    def run_record(self) -> dict:
        return json.loads((self.out / "run.json").read_text())


class Expected:
    """What the script should do with one case, read from the case alone."""

    def __init__(self, case: dict, harness: Harness, record: dict) -> None:
        self.case = case
        self.h = harness
        self.sid = record["session_id"]
        self.seed_sid = record.get("seed_session_id")
        self.scratch = harness.scratch
        case_cwd = case.get("cwd")
        if case_cwd:
            self.cwd = str(Path(case_cwd.replace("{scratch}", str(self.scratch))).resolve())
        else:
            self.cwd = str(harness.live.resolve())
        self.obs = harness.out.resolve() / "obs"

    def fill(self, text: str) -> str:
        for token, value in (
            ("{scratch}", str(self.scratch)),
            ("{cwd}", self.cwd),
            ("{path}", self.h.env["PATH"]),
            ("{obs}", str(self.obs)),
        ):
            text = text.replace(token, value)
        return text

    def env(self) -> dict[str, str]:
        """The case's own ``env`` as the session receives it, with the containment defaults."""
        env = dict(self.case.get("env") or {})
        env.setdefault("IVY_LSP_RUNTIME_DIR", "{scratch}/run")
        if Path(self.cwd).is_relative_to(self.scratch):
            env.setdefault("IVY_WORKSPACE_ROOT", str(self.scratch))
        return {key: self.fill(value) for key, value in env.items()}

    def prompt(self) -> str | None:
        prompt = self.case.get("prompt")
        return self.fill(prompt).replace("{sid}", self.sid) if prompt else None

    def messages(self) -> list[str]:
        return [self.fill(m).replace("{sid}", self.sid) for m in self.case.get("messages") or []]

    def sent(self) -> list[str]:
        if not self.case.get("messages"):
            prompt = self.prompt()
            return [prompt] if prompt else []
        return [
            m for m in self.messages() if not m.startswith(("SLEEP:", "KILL:")) and m != "ARM"
        ]

    def seed_prompt(self) -> str:
        text = str(self.case["seed"]["prompt"])
        for token, value in (
            ("{scratch}", str(self.scratch)),
            ("{cwd}", self.cwd),
            ("{seed_sid}", self.seed_sid or ""),
            ("{sid}", self.sid),
        ):
            text = text.replace(token, value)
        return text

    def add_dirs(self) -> list[str]:
        wants = (
            "{scratch}" in json.dumps(self.case.get("setup") or {})
            or "scratch" in (self.fill(self.case["prompt"]) if self.case.get("prompt") else "")
            or "{scratch}" in str((self.case.get("seed") or {}).get("prompt", ""))
            or any("scratch" in self.fill(m) for m in self.case.get("messages") or [])
        )
        return [str(self.scratch)] if wants else []

    def argv(self, seed_phase: bool = False) -> list[str]:
        """The full command, ``claude`` first, for the main session or the seed."""
        out = self.h.out.resolve()
        cmd = [
            "claude",
            "-p",
            "--plugin-dir",
            str(PLUGIN_ROOT.resolve()),
            "--permission-mode",
            "default",
            "--output-format",
            "stream-json",
            "--verbose",
            "--max-turns",
            str(self.case.get("max_turns", 12)),
            "--debug-file",
            str(out / "debug.txt"),
        ]
        if self.case.get("settings"):
            cmd += ["--settings", str(out / "settings.json")]
        seed = self.case.get("seed")
        if seed and not seed_phase:
            if seed.get("fork", True):
                cmd += ["--session-id", self.sid, "--resume", self.seed_sid, "--fork-session"]
            else:
                cmd += ["--resume", self.seed_sid]
        else:
            cmd += ["--session-id", self.seed_sid if seed_phase else self.sid]
        streamed = bool(self.case.get("messages")) and not seed_phase
        if streamed:
            cmd += ["--input-format", "stream-json"]
        if self.case.get("allowed_tools"):
            cmd += ["--allowedTools", self.case["allowed_tools"]]
        for extra in self.add_dirs():
            cmd += ["--add-dir", extra]
        prompt = self.seed_prompt() if seed_phase else self.prompt()
        if prompt and not streamed:
            cmd.insert(2, prompt)
        return cmd

    def expect(self) -> dict:
        expect = dict(self.case.get("expect") or {})
        if expect.get("scored_by") != "checks":
            expect.setdefault("delivery", "parent")
        return expect

    def tokens(self) -> list[str]:
        return list(self.case.get("tokens") or [])

    def kill_index(self) -> int | None:
        messages = self.case.get("messages") or []
        kills = [i for i, m in enumerate(messages) if str(m).startswith("KILL:")]
        return kills[0] if kills else None


def _run_case(tmp_path: Path, name: str) -> tuple[Harness, dict, subprocess.CompletedProcess[str]]:
    case = _case(name)
    harness = Harness(tmp_path)
    teardown = case.get("teardown") or []
    for rel in teardown:
        path = harness.live / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(SEEDED_BYTES)
        os.utime(path, SEEDED_TIMES)
    if teardown:
        harness.env["WIRE_PROBE_STUB_TOUCH"] = os.pathsep.join(teardown)
    done = harness.run("--case", name, timeout=900)
    return harness, case, done


@pytest.mark.parametrize("name", _gated(_case_names()))
def test_a_shipped_case_runs_as_its_json_says(tmp_path, name):
    harness, case, done = _run_case(tmp_path, name)
    record = harness.run_record()
    want = Expected(case, harness, record)
    calls = harness.invocations()
    killed = want.kill_index() is not None

    # The run record, written before anything is launched.
    assert record["command"] == want.argv(), done.stdout
    assert record["cwd"] == want.cwd
    assert record["plugin_dir"] == str(PLUGIN_ROOT.resolve())
    assert record["plugin_name"] == PLUGIN_NAME
    assert record["case"] == name
    assert record["messages"] == want.sent()
    assert record["tokens"] == want.tokens()
    assert record["expect"] == want.expect()
    assert record["pre_launch"] == []
    assert record["scratch_dir"] == str(want.scratch)
    if case.get("settings"):
        settings = json.dumps(case["settings"], indent=2).replace("{plugin}", f"{PLUGIN_NAME}@inline")
        assert (harness.out / "settings.json").read_text() == settings + "\n"
        assert record["settings_file"] == str(harness.out.resolve() / "settings.json")
    else:
        assert record["settings_file"] is None
        assert not (harness.out / "settings.json").exists()

    # The sessions the stub saw: the seed first, when the case has one.
    if case.get("seed"):
        assert record["seed_session_id"]
        if not case["seed"].get("fork", True):
            assert record["session_id"] == record["seed_session_id"]
        assert len(calls) == 2, calls
        seed_call, main = calls
        assert ["claude", *seed_call["argv"]] == want.argv(seed_phase=True)
    else:
        assert record["seed_session_id"] is None
        assert len(calls) == 1, calls
        seed_call, main = None, calls[0]
    assert ["claude", *main["argv"]] == want.argv()
    assert main["cwd"] == want.cwd

    # The environment each session runs with.
    case_env = want.env()
    for call in [c for c in (seed_call, main) if c]:
        env = call["env"]
        for leaked in LEAKED:
            if leaked in case_env:
                assert env[leaked] == case_env[leaked]
            else:
                assert leaked not in env, leaked
        assert env.get("IVY_OBSERVABILITY_DIR") == case_env.get(
            "IVY_OBSERVABILITY_DIR", str(harness.out.resolve() / "obs")
        )
        for key, value in case_env.items():
            assert env.get(key) == value, key
        for key in ("IVY_LSP_RUNTIME_DIR", "IVY_WORKSPACE_ROOT"):
            if key not in case_env:
                assert key not in env, key

    # What reached the session, one line per turn, never a directive.
    if case.get("messages"):
        stop = want.kill_index()
        before_kill = case["messages"][:stop] if killed else case["messages"]
        expected_lines = [
            m for m in want.messages()[: len(before_kill)] if not m.startswith("SLEEP:") and m != "ARM"
        ]
        got = [entry["line"] for entry in main["lines"]]
        assert got == [
            {"type": "user", "message": {"role": "user", "content": m}} for m in expected_lines
        ]
    else:
        assert main["lines"] == []

    if killed:
        # With no server of the run's own, the KILL line refuses mid-run: the driver ends the
        # session, the tree is restored, and the error reaches the operator.
        assert done.returncode == 1, done.stderr
        assert "Traceback" in done.stderr
        mode = case["messages"][want.kill_index()][len("KILL:") :]
        assert f"KILL:{mode} needs exactly one live {mode} server PID file" in done.stderr
        # Nothing reaches the copy-back, so scratch stays under the temp root.
        scratch = want.scratch
    else:
        assert done.returncode in (0, 1, 2, 3), done.stderr
        assert "Traceback" not in done.stderr, done.stderr
        final = harness.run_record()
        assert final["returncode"] == 0
        if case.get("seed"):
            assert final["seed_returncode"] == 0
        # Scratch is copied into the run directory and its temp root removed.
        scratch = harness.out / "scratch"
        assert scratch.is_dir()
        assert not (harness.temp.resolve() / "ivy-wire-probe" / harness.out.name).exists()

    # ARM writes the case's files between turns, with the run's ids filled in. A KILL line
    # before it refuses first, so ARM never runs.
    arm = case.get("arm")
    stop = want.kill_index()
    armed = bool(arm) and (stop is None or case["messages"].index("ARM") < stop)
    if arm and not armed:
        for rel in arm.get("executable") or []:
            assert not (scratch / rel).stat().st_mode & 0o111, rel
    if arm and armed:
        live_pid = harness.run_record().get("live_pid")

        def filled(text: str) -> str:
            text = text.replace("{sid}", want.sid)
            return text.replace("{live_pid}", str(live_pid)) if live_pid is not None else text

        def where(rel: str) -> Path:
            rel = filled(rel)
            if rel.startswith("{obs}/"):
                return harness.out / "obs" / rel[len("{obs}/") :]
            return scratch / rel

        for rel, content in (arm.get("files") or {}).items():
            assert where(rel).read_text() == filled(content), rel
        for rel in arm.get("executable") or []:
            assert where(rel).stat().st_mode & 0o111, rel

    # The {live_pid} sleeper is started for the run and reaped after it.
    if "{live_pid}" in json.dumps(arm or {}):
        final = harness.run_record()
        assert isinstance(final["live_pid"], int)
        assert final["live_pid_outcome"] == "alive at the end; reaped by the harness"
        with pytest.raises(ProcessLookupError):
            os.kill(final["live_pid"], 0)
    elif not killed:
        assert "live_pid" not in harness.run_record()

    # Teardown puts every file back, bytes and times alike.
    for rel in case.get("teardown") or []:
        path = harness.live / rel
        stat = path.stat()
        assert (stat.st_atime, stat.st_mtime) == SEEDED_TIMES, rel
        assert path.read_bytes() == SEEDED_BYTES, rel


@pytest.mark.parametrize("name", _case_names())
def test_a_dry_run_of_a_shipped_case_launches_nothing(tmp_path, name):
    harness = Harness(tmp_path, refusing=True)
    done = harness.run("--case", name, "--dry-run")
    assert done.returncode == 0, done.stderr
    assert not harness.launched
    assert not (harness.out / "stream.jsonl").exists()
    record = harness.run_record()
    want = Expected(_case(name), harness, record)
    assert record["command"] == want.argv()
    assert record["messages"] == want.sent()
    # One way of scoring: checks with no delivery, or a delivery with a token.
    if record["expect"].get("scored_by") == "checks":
        assert "delivery" not in record["expect"]
    else:
        assert record["expect"]["delivery"] in ("parent", "subagent", "none", "any")
        assert record["tokens"]


def test_each_message_is_sent_only_after_the_previous_result(tmp_path):
    harness = Harness(tmp_path)
    harness.env["WIRE_PROBE_STUB_DELAY"] = "0.5"
    messages = harness.root / "messages.txt"
    messages.write_text("first\nSLEEP:0.3\nsecond\n")
    done = harness.run("--messages", str(messages), "--token", "t")
    assert "Traceback" not in done.stderr, done.stderr
    [call] = harness.invocations()
    first, second = call["lines"]
    assert first["line"]["message"]["content"] == "first"
    assert second["line"]["message"]["content"] == "second"
    assert first["answered"] - first["received"] >= 0.5
    # The second line waited for the first result, then for the SLEEP.
    assert second["received"] - first["answered"] >= 0.3
    assert harness.run_record()["messages"] == ["first", "second"]


class TestTheShippedCasesKeepTheirMeasuredContent:
    """Content of shipped cases that their measurements rely on, read from the JSON alone."""

    @pytest.mark.parametrize("name", ["mcp-pretooluse-after-mcp-death", "mcp-relaunch-fails-at-start"])
    def test_a_kill_case_reads_the_tier_one_dead_hint(self, name):
        case = _case(name)
        assert "KILL:mcp" in case["messages"]
        assert case["tokens"] == ["MCP liveness check failed. If this persists"]
        assert case["expect"]["delivery"] == "parent"
        assert case["expect"]["hook"] == "mcp/health.py"

    def test_every_case_pairs_its_arm_line_and_block(self):
        for name in _case_names():
            case = _case(name)
            assert ("ARM" in (case.get("messages") or [])) == bool(case.get("arm")), name

    def test_no_case_sets_the_retired_pid_dir(self):
        offenders = [n for n in _case_names() if "IVY_LSP_PID_DIR" in (_case(n).get("env") or {})]
        assert offenders == []

    def test_every_pid_file_a_case_seeds_or_expects_is_in_a_session_folder(self):
        offenders = {}
        for name in _case_names():
            case = _case(name)
            paths = [
                *((case.get("setup") or {}).get("scratch_files") or {}),
                *((case.get("arm") or {}).get("files") or {}),
                *(check.get("path", "") for check in (case.get("expect") or {}).get("files") or []),
            ]
            stray = [p for p in paths if p.endswith(".pid") and not p.startswith("{obs}/sessions/")]
            if stray:
                offenders[name] = stray
        assert offenders == {}

    def test_the_plugin_option_case_sets_the_option_and_nothing_else(self):
        case = _case("plugin-option-reaches-hook")
        assert "env" not in case
        assert case["settings"] == {
            "pluginConfigs": {"{plugin}": {"options": {"injection_mirror": True}}}
        }
