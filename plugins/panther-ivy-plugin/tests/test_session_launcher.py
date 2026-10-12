"""Tests for the launcher ``scripts/launch/ivy-claude`` (ticket 36, step 2).

The launcher is an executable run by path: it needs no shell configuration,
because nothing about it may ask a user to edit ``~/.zshrc``. It derives the
plugin repo from its own location, so each test copies the launcher and the
export helper into a throwaway git repo with the real plugin layout, runs the
copy, and puts a fake ``claude`` first on ``PATH`` that records its argv and the
three ``IVY_PLUGIN_*`` variables. Four properties:

1. By default the session runs ``HEAD``'s snapshot, and learns how many
   uncommitted plugin changes it is not running.
2. ``IVY_PLUGIN_LIVE=1`` opts one session into the live tree.
3. A failed export launches the live tree, says so loudly, and passes the
   reason on.
4. ``claude`` replaces the launcher, so its exit status is the launcher's, and a
   symlink to the launcher still finds the real plugin directory.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = PLUGIN_ROOT / "scripts" / "launch" / "ivy-claude"
HELPER = PLUGIN_ROOT / "scripts" / "session-snapshot.py"
BUNDLE = Path("plugins") / "panther-ivy-plugin"
FAKE_EXIT = 7

FAKE_CLAUDE = """#!/bin/sh
out="$FAKE_CLAUDE_OUT"
: > "$out"
for a in "$@"; do printf 'arg=%s\\n' "$a" >> "$out"; done
printf 'mode=%s\\n' "${IVY_PLUGIN_MODE-<unset>}" >> "$out"
printf 'uncommitted=%s\\n' "${IVY_PLUGIN_UNCOMMITTED-<unset>}" >> "$out"
printf 'error=%s\\n' "${IVY_PLUGIN_SNAPSHOT_ERROR-<unset>}" >> "$out"
exit @EXIT@
""".replace(
    "@EXIT@", str(FAKE_EXIT)
)


#: The ambient environment minus git's redirections: a GIT_DIR or GIT_INDEX_FILE
#: inherited from a commit hook would point this helper at the real repo.
_GIT_ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env=_GIT_ENV,
    ).stdout.strip()


def _commit(repo: Path) -> str:
    _git(repo, "add", "-A")
    _git(
        repo,
        "-c",
        "user.email=t@t",
        "-c",
        "user.name=t",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-q",
        "-m",
        "c",
    )
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def world(tmp_path: Path) -> dict:
    """A superproject-less plugin repo holding copies of the launcher and helper."""
    repo = tmp_path / "repo"
    bundle = repo / BUNDLE
    (bundle / "hooks").mkdir(parents=True)
    (bundle / "scripts" / "launch").mkdir(parents=True)
    (bundle / "hooks" / "hooks.json").write_text('{"hooks": {}}\n', "utf-8")
    shutil.copy2(HELPER, bundle / "scripts" / "session-snapshot.py")
    shutil.copy2(LAUNCHER, bundle / "scripts" / "launch" / "ivy-claude")
    _git(tmp_path, "init", "-q", str(repo))
    sha = _commit(repo)

    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake = bindir / "claude"
    fake.write_text(FAKE_CLAUDE, "utf-8")
    fake.chmod(0o755)
    return {
        "tmp": tmp_path,
        "repo": repo,
        "bundle": bundle,
        "launcher": bundle / "scripts" / "launch" / "ivy-claude",
        "sha": sha,
        "bin": bindir,
        "out": tmp_path / "claude.out",
    }


def _run(
    world: dict, extra_env: dict | None = None, launcher: Path | None = None
) -> tuple[subprocess.CompletedProcess, dict]:
    """Run the launcher copy by path, as a user would, and read the fake's record."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("IVY_PLUGIN_")}
    env["PATH"] = f"{world['bin']}{os.pathsep}{env.get('PATH', '')}"
    env["FAKE_CLAUDE_OUT"] = str(world["out"])
    env["IVY_PLUGIN_PYTHON"] = sys.executable
    env.update(extra_env or {})
    proc = subprocess.run(
        [str(launcher or world["launcher"]), "--foo", "bar baz"],
        cwd=world["tmp"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    record: dict = {"args": []}
    for line in world["out"].read_text("utf-8").splitlines():
        key, _, value = line.partition("=")
        if key == "arg":
            record["args"].append(value)
        else:
            record[key] = value
    return proc, record


def _plugin_dir(record: dict) -> Path:
    args = record["args"]
    return Path(args[args.index("--plugin-dir") + 1])


def test_the_launcher_is_committed_executable():
    mode = subprocess.run(
        ["git", "ls-files", "-s", "--", str(LAUNCHER)],
        cwd=PLUGIN_ROOT,
        check=True,
        capture_output=True,
        text=True,
        env=_GIT_ENV,
    ).stdout.split()[0]
    assert mode == "100755"


def test_default_launch_runs_head_snapshot(world: dict):
    (world["bundle"] / "hooks" / "hooks.json").write_text("{MID-EDIT", "utf-8")

    proc, record = _run(world)

    snap = (world["repo"] / ".plugin-snapshots" / world["sha"]).resolve()
    assert _plugin_dir(record).resolve() == snap
    assert (snap / "hooks" / "hooks.json").read_text("utf-8") == '{"hooks": {}}\n'
    assert record["mode"] == "snapshot"
    assert record["uncommitted"] == "1"
    assert record["error"] == "<unset>"
    assert record["args"][-2:] == ["--foo", "bar baz"]
    assert proc.returncode == FAKE_EXIT
    assert proc.stderr == ""


def test_live_opt_in_runs_the_live_tree(world: dict):
    proc, record = _run(world, {"IVY_PLUGIN_LIVE": "1"})

    assert _plugin_dir(record).resolve() == world["bundle"].resolve()
    assert record["mode"] == "live-optin"
    assert record["args"][-2:] == ["--foo", "bar baz"]
    assert not (world["repo"] / ".plugin-snapshots").exists()
    assert proc.returncode == FAKE_EXIT


def test_failed_export_falls_back_to_live_loudly(world: dict):
    _git(world["repo"], "rm", "-q", str(BUNDLE / "hooks" / "hooks.json"))
    _commit(world["repo"])

    proc, record = _run(world)

    assert _plugin_dir(record).resolve() == world["bundle"].resolve()
    assert record["mode"] == "live-fallback"
    assert "hooks.json" in record["error"]
    assert record["args"][-2:] == ["--foo", "bar baz"]
    loud = [ln for ln in proc.stderr.splitlines() if "snapshot FAILED" in ln]
    assert len(loud) == 1
    assert loud[0].startswith("ivy-claude: snapshot FAILED (")
    assert "launching the LIVE tree" in loud[0]
    assert proc.returncode == FAKE_EXIT


def test_helper_reason_line_is_passed_through(world: dict):
    fake_py = world["bin"] / "fake-python"
    fake_py.write_text("#!/bin/sh\necho 'session-snapshot: disk on fire' >&2\nexit 1\n")
    fake_py.chmod(0o755)

    proc, record = _run(world, {"IVY_PLUGIN_PYTHON": str(fake_py)})

    assert record["mode"] == "live-fallback"
    assert "disk on fire" in record["error"]
    assert "disk on fire" in proc.stderr
    assert proc.returncode == FAKE_EXIT


def test_a_symlink_to_the_launcher_finds_the_real_plugin(world: dict):
    link = world["tmp"] / "elsewhere" / "ivy-claude"
    link.parent.mkdir()
    link.symlink_to(world["launcher"])

    _, record = _run(world, {"IVY_PLUGIN_LIVE": "1"}, launcher=link)

    assert _plugin_dir(record).resolve() == world["bundle"].resolve()
