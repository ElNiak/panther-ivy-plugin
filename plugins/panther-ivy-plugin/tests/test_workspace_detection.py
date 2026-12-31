"""Test workspace-common.sh functions via subprocess.

Tests the detect_ivy_workspace function by sourcing workspace-common.sh
and invoking the function in various directory structures.
"""

import importlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from tests._launchers import serena_launch, uv_naming
from tests._selection import write_selection
from tests._shared_helpers import engine_repo as _engine_repo, git as _git
from tests._statusline_files import session_file

pytestmark = pytest.mark.unit


def _run_workspace_detection(
    workspace_common_sh: Path,
    cwd: Path,
    extra_script: str = "",
    env: dict | None = None,
) -> subprocess.CompletedProcess:
    """Source workspace-common.sh in a bash subprocess, run
    detect_ivy_workspace, and print the results.

    Args:
        workspace_common_sh: Path to workspace-common.sh
        cwd: Working directory where the detection runs
        extra_script: Additional bash commands to run after sourcing
        env: Subprocess environment (None inherits parent).
    """
    script = f"""
set -euo pipefail
source "{workspace_common_sh}"
{extra_script}
detect_ivy_workspace
echo "TYPE=$DETECTED_TYPE"
echo "ROOT=$DETECTED_ROOT"
"""
    return subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        timeout=10,
        cwd=str(cwd),
        env=env,
    )


def _parse_detection_output(result: subprocess.CompletedProcess) -> dict:
    """Parse TYPE= and ROOT= from detection output."""
    info = {}
    for line in result.stdout.splitlines():
        if line.startswith("TYPE="):
            info["type"] = line.split("=", 1)[1]
        elif line.startswith("ROOT="):
            info["root"] = line.split("=", 1)[1]
    return info


# ---------------------------------------------------------------------------
# The layouts both detectors are pinned on -- the launcher's
# detect_ivy_workspace and detect.py's _detect_via_hook_utils. Both take the
# root from lib.workspace_root.launcher_workspace_root: an IVY_WORKSPACE_ROOT
# override, verbatim, else find_panther_ivy's PANTHER root, else a
# .ivyworkspace root. A root holding protocol-testing/ is typed panther, any
# other standalone; with no root the cwd is typed fallback. Each builder
# returns (cwd, root, type, env): the directory to detect from, the expected
# root and type, and what the environment adds.
# ---------------------------------------------------------------------------

_PANTHER_IVY = Path("panther/plugins/services/testers/panther_ivy")


def _ivy_files(directory: Path, count: int = 3) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for i in range(count):
        (directory / f"model_{i}.ivy").write_text("#lang ivy1.7\n")


def _protocol_directory(base: Path):
    """A cwd inside ``protocol-testing/bgp/`` keeps the ``panther_ivy`` root.

    ``bgp/.ivyworkspace`` is what the resolver meets first, so a copy that took
    the marker before the PANTHER root would re-root the session at ``bgp``.
    ``detect.py`` did exactly that, typed ``standalone``, until ticket 41.
    """
    panther_ivy = base / _PANTHER_IVY
    bgp = panther_ivy / "protocol-testing" / "bgp"
    _ivy_files(bgp)
    (bgp / ".ivyworkspace").write_text("{}")
    return bgp, panther_ivy, "panther", {}


def _temp_root(base: Path):
    """``.ivy`` files near the cwd and no marker anywhere: the cwd, typed ``fallback``.

    The walk adopted ``T`` here. That is the shape of the system temp root, where
    every live engine keeps ``ivy-lsp-stage-*`` farms of ``.ivy`` links (31's R5).
    """
    temp_root = base / "T"
    _ivy_files(temp_root)
    cwd = temp_root / "scratch" / "run"
    cwd.mkdir(parents=True)
    return cwd, cwd, "fallback", {}


def _marker_standalone(base: Path):
    """A ``.ivyworkspace`` root with no PANTHER root above it is adopted, typed ``standalone``.

    The ``.ivy`` files sit in ``models/``, which the walk adopted instead.
    """
    project = base / "project"
    _ivy_files(project / "models")
    (project / ".ivyworkspace").write_text("{}")
    cwd = project / "models" / "deep"
    cwd.mkdir()
    return cwd, project, "standalone", {}


def _override_without_marker(base: Path):
    """An ``IVY_WORKSPACE_ROOT`` holding neither marker is taken verbatim, typed ``standalone``.

    The launchers take an override they are handed before they detect anything,
    and type it ``standalone`` when it holds no ``protocol-testing/``. Both
    detectors take it the same way, so they name the root the servers are given.
    """
    override = base / "override"
    override.mkdir()
    cwd = base / "elsewhere"
    cwd.mkdir()
    return cwd, override, "standalone", {"IVY_WORKSPACE_ROOT": str(override)}


def _override_missing(base: Path):
    """An ``IVY_WORKSPACE_ROOT`` naming no directory is taken verbatim too.

    The launchers' own override step skips a path that is not a directory and
    calls ``detect_ivy_workspace``, which takes the override unchecked, as the
    card and every hook do. Pinned so the two detectors cannot part here.
    """
    cwd = base / "elsewhere"
    cwd.mkdir()
    missing = base / "missing"
    return cwd, missing, "standalone", {"IVY_WORKSPACE_ROOT": str(missing)}


_LAYOUTS = {
    "protocol-directory": _protocol_directory,
    "temp-root": _temp_root,
    "marker-standalone": _marker_standalone,
    "override-without-marker": _override_without_marker,
    "override-missing": _override_missing,
}


def _clean_env(home: Path) -> dict[str, str]:
    """A minimal environment: no inherited ``IVY_WORKSPACE_ROOT`` or plugin root."""
    return {"PATH": f"/usr/bin:/bin:{uv_naming(home / 'uv')}", "HOME": str(home)}


class TestDetectIvyWorkspace:
    """Test the detect_ivy_workspace function from workspace-common.sh."""

    @pytest.fixture
    def workspace_common_sh(self, plugin_root) -> Path:
        path = plugin_root / "scripts" / "workspace-common.sh"
        assert path.is_file(), f"workspace-common.sh not found at {path}"
        return path

    def test_panther_project_detection(self, workspace_common_sh, tmp_path):
        """A directory tree with the PANTHER structure should be detected
        as 'panther' type, with DETECTED_ROOT pointing to the panther_ivy
        directory.
        """
        # Create the expected PANTHER directory structure
        panther_ivy = (
            tmp_path
            / "panther"
            / "plugins"
            / "services"
            / "testers"
            / "panther_ivy"
        )
        (panther_ivy / "protocol-testing").mkdir(parents=True)

        result = _run_workspace_detection(workspace_common_sh, tmp_path)
        assert result.returncode == 0, f"Script failed: {result.stderr}"

        info = _parse_detection_output(result)
        assert info["type"] == "panther"
        assert info["root"] == str(panther_ivy)

    @pytest.mark.parametrize("layout", sorted(_LAYOUTS))
    def test_the_marker_rule(self, workspace_common_sh, tmp_path, layout):
        """Statusline Repair ticket 41: a PANTHER root first, else the resolver's
        ``.ivyworkspace`` root, typed ``standalone``, else the cwd, typed ``fallback``.
        """
        base = tmp_path.resolve()
        cwd, root, kind, extra = _LAYOUTS[layout](base)
        env = {**_clean_env(base), **extra}
        result = _run_workspace_detection(workspace_common_sh, cwd, env=env)
        assert result.returncode == 0, f"Script failed: {result.stderr}"
        assert _parse_detection_output(result) == {"type": kind, "root": str(root)}

    def test_a_startup_file_that_prints_changes_no_answer(self, workspace_common_sh, tmp_path):
        """A session may name one in ``BASH_ENV``. The bash walk does not find this tree."""
        base = tmp_path.resolve()
        project = base / "project"
        (project / "protocol-testing").mkdir(parents=True)
        startup = base / "startup.sh"
        startup.write_text("echo noise\n")
        result = _run_workspace_detection(
            workspace_common_sh,
            project,
            extra_script='echo "FOUND=$(find_panther_ivy "$PWD")"',
            env={**_clean_env(base), "BASH_ENV": str(startup)},
        )
        assert result.stdout.splitlines() == [
            "noise", f"FOUND={project}", "TYPE=panther", f"ROOT={project}"
        ]

    def test_ivy_files_without_a_marker_are_not_adopted(
        self, workspace_common_sh, tmp_path
    ):
        """``.ivy`` files in the cwd and below it make no workspace without a marker.

        Until Statusline Repair ticket 41 this was ``test_standalone_project_detection``
        and its siblings for one or two files and for nested files: the launcher adopted
        the first directory, up to eight ancestors up, holding three or more ``.ivy``
        files within depth 2. Ticket 31's R5 deleted that walk.
        """
        base = tmp_path.resolve()
        models = base / "models"
        _ivy_files(models, count=4)
        _ivy_files(models / "nested")
        result = _run_workspace_detection(
            workspace_common_sh, models, env=_clean_env(base)
        )
        assert result.returncode == 0, f"Script failed: {result.stderr}"
        assert _parse_detection_output(result) == {"type": "fallback", "root": str(models)}

    def test_fallback_no_ivy_files(self, workspace_common_sh, tmp_path):
        """An empty directory with no marker above it falls back to the cwd.

        Until Statusline Repair ticket 41 this accepted ``standalone`` as well,
        because the walk could adopt ``.ivy`` files a sibling test had left in
        the shared temp tree.
        """
        base = tmp_path.resolve()
        isolated = base / "deep" / "isolated" / "empty"
        isolated.mkdir(parents=True)
        result = _run_workspace_detection(
            workspace_common_sh, isolated, env=_clean_env(base)
        )
        assert result.returncode == 0, f"Script failed: {result.stderr}"
        assert _parse_detection_output(result) == {
            "type": "fallback",
            "root": str(isolated),
        }


def _failing_python(directory: Path) -> Path:
    """A ``python3`` that fails every call, with one line on its error output.

    Returns:
        The file each call appends one line to.
    """
    directory.mkdir(parents=True, exist_ok=True)
    calls = directory / "calls.txt"
    shim = directory / "python3"
    shim.write_text(
        f"#!/bin/sh\necho call >> '{calls}'\necho 'RuntimeError: the shim refuses' >&2\nexit 1\n"
    )
    shim.chmod(0o755)
    uv_naming(directory, shim)
    return calls


class TestAFailedLookupSaysSo:
    """A failed ``python3`` call in the detection is logged once, and the walk still stands in."""

    @pytest.fixture
    def workspace_common_sh(self, plugin_root) -> Path:
        return plugin_root / "scripts" / "workspace-common.sh"

    @staticmethod
    def _detect(workspace_common_sh: Path, cwd: Path, path: str) -> subprocess.CompletedProcess:
        """Run the detection with no ``log`` defined; print its type, root and the lines it held."""
        script = f"""
set -euo pipefail
source "{workspace_common_sh}"
detect_ivy_workspace
echo "TYPE=$DETECTED_TYPE"
echo "ROOT=$DETECTED_ROOT"
printf '%s' "$_LAUNCHER_HELD_LINES"
"""
        (cwd / "tmp").mkdir(exist_ok=True)
        path = f"{path}:{uv_naming(cwd / 'uv')}"
        env = {"PATH": path, "HOME": str(cwd), "TMPDIR": str(cwd / "tmp")}
        return subprocess.run(
            ["bash", "-c", script], capture_output=True, text=True, timeout=10, cwd=str(cwd), env=env
        )

    def test_the_walk_finds_a_panther_tree_after_one_failed_lookup(self, workspace_common_sh, tmp_path):
        panther_ivy = tmp_path / _PANTHER_IVY
        (panther_ivy / "protocol-testing").mkdir(parents=True)
        calls = _failing_python(tmp_path / "shim")

        result = self._detect(workspace_common_sh, tmp_path, f"{tmp_path / 'shim'}:/usr/bin:/bin")

        assert result.returncode == 0, result.stderr
        assert calls.read_text().splitlines() == ["call"], "the walk asks the resolver nothing"
        info = _parse_detection_output(result)
        assert (info["type"], info["root"]) == ("panther", str(panther_ivy))
        held = [line for line in result.stdout.splitlines() if not line.startswith(("TYPE=", "ROOT="))]
        assert held == [
            "Workspace root lookup (lib.workspace_root) FAILED; its stand-in is the bash walk for a "
            f"PANTHER tree from {tmp_path}, then the start directory, typed fallback: "
            "RuntimeError: the shim refuses",
            "RuntimeError: the shim refuses",
        ]

    def test_an_answered_lookup_holds_nothing(self, workspace_common_sh, tmp_path):
        (tmp_path / _PANTHER_IVY / "protocol-testing").mkdir(parents=True)

        result = self._detect(workspace_common_sh, tmp_path, "/usr/bin:/bin")

        assert result.returncode == 0, result.stderr
        held = [line for line in result.stdout.splitlines() if not line.startswith(("TYPE=", "ROOT="))]
        assert held == []


def _load_detect(plugin_root: Path):
    """Load ``hooks/scripts/workspace/detect.py`` as a module (its name has no package)."""
    import importlib.util
    import sys as _sys

    scripts = plugin_root / "hooks" / "scripts"
    if str(scripts) not in _sys.path:
        _sys.path.insert(0, str(scripts))
    spec = importlib.util.spec_from_file_location(
        "ticket41_detect", scripts / "workspace" / "detect.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestTheCardFollowsTheLaunchersRule:
    """``detect.py``'s ``_detect_via_hook_utils``, the ``[ivy-workspace]`` card's detector.

    Statusline Repair ticket 41 (31's R12): the card applies the launcher's rule, on the
    launcher's layouts. Run in-process, so no hook writes an env file, a session file or
    a statusline cache; the override is deleted unless the layout sets it.
    """

    @pytest.mark.parametrize("layout", sorted(_LAYOUTS))
    def test_the_marker_rule(self, plugin_root, tmp_path, monkeypatch, layout):
        base = tmp_path.resolve()
        cwd, root, kind, extra = _LAYOUTS[layout](base)
        monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
        for name, value in extra.items():
            monkeypatch.setenv(name, value)
        monkeypatch.chdir(cwd)
        module = _load_detect(plugin_root)
        assert module._detect_via_hook_utils(cwd) == (str(root), kind)


def _project_root(base: Path):
    """The PANTHER project root itself: the submodule below it is the root."""
    panther_ivy = base / _PANTHER_IVY
    (panther_ivy / "protocol-testing" / "quic").mkdir(parents=True)
    return base, panther_ivy, "panther", {}


def _checkout_outside_panther(base: Path):
    """Ticket 41's plan-time ruling P1 (user): ``find_panther_ivy`` as it is.

    In a ``panther_ivy`` checkout outside PANTHER, a start under a protocol's
    marker finds no PANTHER root, so both copies root at the protocol, typed
    ``standalone``, while the statusline cache keys on the checkout.
    """
    bgp = base / "panther_ivy" / "protocol-testing" / "bgp"
    _ivy_files(bgp)
    (bgp / ".ivyworkspace").write_text("{}")
    return bgp, bgp, "standalone", {}


_PARITY_LAYOUTS = {
    **_LAYOUTS,
    "project-root": _project_root,
    "checkout-outside-panther": _checkout_outside_panther,
}


class TestOneRootForTheLauncherAndTheCard:
    """Ticket 31's R12: the launcher and the ``[ivy-workspace]`` card name one root.

    Until Statusline Repair ticket 41 each carried its own copy of a walk, and they
    already disagreed inside ``protocol-testing/<p>/``. This runs the shell
    ``detect_ivy_workspace`` and ``detect.py``'s ``_detect_via_hook_utils`` on the
    same tree, from the same cwd, with the same override, and requires one answer.
    """

    @pytest.mark.parametrize("layout", sorted(_PARITY_LAYOUTS))
    def test_both_copies_name_one_root(self, plugin_root, tmp_path, monkeypatch, layout):
        base = tmp_path.resolve()
        cwd, root, kind, extra = _PARITY_LAYOUTS[layout](base)
        result = _run_workspace_detection(
            plugin_root / "scripts" / "workspace-common.sh",
            cwd,
            env={**_clean_env(base), **extra},
        )
        assert result.returncode == 0, f"Script failed: {result.stderr}"
        launcher = _parse_detection_output(result)

        monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
        for name, value in extra.items():
            monkeypatch.setenv(name, value)
        monkeypatch.chdir(cwd)
        card = _load_detect(plugin_root)._detect_via_hook_utils(cwd)

        assert (launcher["root"], launcher["type"]) == card == (str(root), kind)


class TestFindPantherIvy:
    """Test the find_panther_ivy function from workspace-common.sh."""

    @pytest.fixture
    def workspace_common_sh(self, plugin_root) -> Path:
        return plugin_root / "scripts" / "workspace-common.sh"

    def test_direct_match(self, workspace_common_sh, tmp_path):
        """find_panther_ivy should find the panther_ivy directory when
        called from the project root.
        """
        panther_ivy = (
            tmp_path
            / "panther"
            / "plugins"
            / "services"
            / "testers"
            / "panther_ivy"
        )
        (panther_ivy / "protocol-testing").mkdir(parents=True)

        script = f"""
set -euo pipefail
source "{workspace_common_sh}"
result=$(find_panther_ivy "{tmp_path}")
echo "FOUND=$result"
"""
        result = subprocess.run(
            ["bash", "-c", script],
            capture_output=True,
            text=True,
            timeout=10,
            cwd=str(tmp_path),
            env=os.environ.copy(),
        )
        assert result.returncode == 0
        assert f"FOUND={panther_ivy}" in result.stdout

    def test_walk_up_from_subdirectory(self, workspace_common_sh, tmp_path):
        """find_panther_ivy should walk up from a subdirectory to find
        the panther_ivy directory.
        """
        panther_ivy = (
            tmp_path
            / "panther"
            / "plugins"
            / "services"
            / "testers"
            / "panther_ivy"
        )
        (panther_ivy / "protocol-testing").mkdir(parents=True)

        # Create a subdirectory to start from
        start_dir = tmp_path / "src" / "deep"
        start_dir.mkdir(parents=True)

        script = f"""
set -euo pipefail
source "{workspace_common_sh}"
result=$(find_panther_ivy "{start_dir}")
echo "FOUND=$result"
"""
        result = subprocess.run(
            ["bash", "-c", script],
            capture_output=True,
            text=True,
            timeout=10,
            cwd=str(start_dir),
            env=os.environ.copy(),
        )
        assert result.returncode == 0
        assert f"FOUND={panther_ivy}" in result.stdout

    def test_not_found_returns_nonzero(self, workspace_common_sh):
        """find_panther_ivy should return non-zero when no panther_ivy
        directory exists.
        """
        with tempfile.TemporaryDirectory() as td:
            isolated = Path(td)
            script = f"""
set -euo pipefail
source "{workspace_common_sh}"
if find_panther_ivy "{isolated}"; then
    echo "FOUND=yes"
else
    echo "FOUND=no"
fi
"""
            result = subprocess.run(
                ["bash", "-c", script],
                capture_output=True,
                text=True,
                timeout=10,
                cwd=str(isolated),
                env={"PATH": "/usr/bin:/bin", "HOME": str(isolated)},
            )
            assert result.returncode == 0
            assert "FOUND=no" in result.stdout


class TestResolveIvyLspSource:
    """Test the resolve_ivy_lsp_source function from workspace-common.sh."""

    @pytest.fixture
    def workspace_common_sh(self, plugin_root) -> Path:
        return plugin_root / "scripts" / "workspace-common.sh"

    def test_explicit_dev_root(self, workspace_common_sh, tmp_path):
        """When IVY_LSP_DEV_ROOT is set and contains ivy_lsp/, that
        path should be used as the source.
        """
        dev_root = tmp_path / "dev-lsp"
        (dev_root / "ivy_lsp").mkdir(parents=True)

        script = f"""
set -euo pipefail
export IVY_LSP_DEV_ROOT="{dev_root}"
source "{workspace_common_sh}"
resolve_ivy_lsp_source
echo "SRC=$IVY_LSP_SRC"
"""
        result = subprocess.run(
            ["bash", "-c", script],
            capture_output=True,
            text=True,
            timeout=10,
            cwd=str(tmp_path),
            env=os.environ.copy(),
        )
        assert result.returncode == 0
        assert f"SRC={dev_root}" in result.stdout

    def test_empty_when_no_source_found(self, workspace_common_sh):
        """When no ivy-lsp source is found, IVY_LSP_SRC should be empty."""
        with tempfile.TemporaryDirectory() as td:
            isolated = Path(td)
            script = f"""
set -euo pipefail
source "{workspace_common_sh}"
resolve_ivy_lsp_source
echo "SRC=[$IVY_LSP_SRC]"
"""
            result = subprocess.run(
                ["bash", "-c", script],
                capture_output=True,
                text=True,
                timeout=10,
                cwd=str(isolated),
                env={"PATH": "/usr/bin:/bin", "HOME": str(isolated)},
            )
            assert result.returncode == 0
            assert "SRC=[]" in result.stdout


# ---------------------------------------------------------------------------
# Fix 3A: Serena opt-in gate tests
# ---------------------------------------------------------------------------


class TestSerenaOptIn:
    """Test the PANTHER_IVY_ENABLE_SERENA gate in start-serena.sh."""

    @pytest.fixture
    def start_serena_sh(self, plugin_root) -> Path:
        path = plugin_root / "scripts" / "start-serena.sh"
        assert path.is_file(), f"start-serena.sh not found at {path}"
        return path

    def test_serena_disabled_by_default(self, start_serena_sh, tmp_path):
        """When PANTHER_IVY_ENABLE_SERENA is not set, script exits 0."""
        result = subprocess.run(
            ["bash", str(start_serena_sh)],
            capture_output=True,
            text=True,
            timeout=10,
            cwd=str(tmp_path),
            env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)},
        )
        assert result.returncode == 0
        assert "Disabled" in result.stderr

    def test_serena_disabled_when_zero(self, start_serena_sh, tmp_path):
        """When PANTHER_IVY_ENABLE_SERENA=0, script exits 0."""
        result = subprocess.run(
            ["bash", str(start_serena_sh)],
            capture_output=True,
            text=True,
            timeout=10,
            cwd=str(tmp_path),
            env={
                "PATH": "/usr/bin:/bin",
                "HOME": str(tmp_path),
                "PANTHER_IVY_ENABLE_SERENA": "0",
            },
        )
        assert result.returncode == 0
        assert "Disabled" in result.stderr

    def test_serena_enabled_without_source_fails(self, start_serena_sh, tmp_path):
        """When PANTHER_IVY_ENABLE_SERENA=1 but no panther-serena found, exits non-zero."""
        (tmp_path / "tmp").mkdir()
        result = subprocess.run(
            ["bash", str(start_serena_sh)],
            capture_output=True,
            text=True,
            timeout=10,
            cwd=str(tmp_path),
            env={
                "PATH": "/usr/bin:/bin",
                "HOME": str(tmp_path),
                "IVY_LSP_LOG_DIR": str(tmp_path),
                "TMPDIR": str(tmp_path / "tmp"),
                "PANTHER_IVY_ENABLE_SERENA": "1",
            },
        )
        # Script should fail because panther-serena is not found
        assert result.returncode != 0


class TestSerenaEnginePin:
    """Serena's engine child imports ``ivy_lsp`` through Serena's search path, pinned like a server.

    Serena's language server starts ``ivy_lsp`` from a copy of Serena's environment, so the entry
    after Serena's own source decides which engine that child runs. ``serena_launch`` builds the
    ``panther-serena`` layout and a ``serena-mcp-server`` that records its environment; the engine
    tree is a scratch repo under ``tmp_path``.
    """

    @staticmethod
    def _launch(tmp_path: Path, extra_env: dict[str, str]) -> tuple[dict[str, str], str, Path]:
        """Run Serena's launcher on a scratch engine repo; return its environment, log, and repo."""
        repo = _engine_repo(tmp_path)
        (tmp_path / "tmp").mkdir()
        environment, log = serena_launch(
            tmp_path,
            {"IVY_LSP_DEV_ROOT": str(repo), "TMPDIR": str(tmp_path / "tmp"), **extra_env},
        )
        handed = dict(pair.partition("=")[::2] for pair in environment.splitlines())
        return handed, log, repo

    @staticmethod
    def _entries(handed: dict[str, str]) -> list[Path]:
        return [Path(entry).resolve() for entry in handed["PYTHONPATH"].split(":") if entry]

    @staticmethod
    def _serena_source(tmp_path: Path) -> Path:
        return tmp_path.joinpath(
            "panther", "plugins", "services", "testers", "panther_ivy", "submodules",
            "panther-serena", "src",
        ).resolve()

    def test_a_pinned_serena_names_the_export_right_after_its_own_source(self, tmp_path):
        handed, log, repo = self._launch(tmp_path, {})

        sha = _git(repo, "rev-parse", "HEAD")
        snapshot = (repo / ".engine-snapshots" / sha).resolve()
        entries = self._entries(handed)
        assert entries[:2] == [self._serena_source(tmp_path), snapshot]
        assert repo.resolve() not in entries, "the live tree is no longer on Serena's search path"
        assert (snapshot / "ivy_lsp" / "__init__.py").is_file()
        assert handed.get("IVY_ENGINE_MODE") == "pinned"
        assert handed.get("IVY_ENGINE_COMMIT") == sha
        assert f"[serena] Engine pinned to commit {sha}" in log

    @pytest.mark.parametrize("value", ["1", "true"])
    def test_live_by_choice_names_the_tree_right_after_serenas_own_source(self, tmp_path, value):
        handed, log, repo = self._launch(tmp_path, {"IVY_ENGINE_LIVE": value})

        assert self._entries(handed)[:2] == [self._serena_source(tmp_path), repo.resolve()]
        assert not (repo / ".engine-snapshots").exists()
        assert handed.get("IVY_ENGINE_MODE") == "live-optin"
        assert "[serena] Engine runs LIVE by choice" in log


class TestAnEngineFolderThatIsNotItsOwnWorkTree:
    """``pin_engine_snapshot`` runs such a folder in place and names no commit."""

    @staticmethod
    def _pin(script: Path, tmp_path: Path, tree: Path) -> tuple[list[str], str]:
        """Pin ``tree``; return mode, commit, count and search path, and stderr."""
        (tmp_path / "tmp").mkdir()
        body = f"""
set -euo pipefail
source "{script}"
IVY_LSP_SRC="{tree}"
pin_engine_snapshot $$ ""
printf '%s\\n' "$IVY_ENGINE_MODE" "${{IVY_ENGINE_COMMIT-unset}}" \\
    "$IVY_ENGINE_UNCOMMITTED" "$PYTHONPATH"
"""
        result = subprocess.run(
            ["bash", "-c", body],
            capture_output=True,
            text=True,
            timeout=30,
            cwd=str(tmp_path),
            env={
                "PATH": f"/usr/bin:/bin:{uv_naming(tmp_path / 'uv')}",
                "HOME": str(tmp_path),
                "TMPDIR": str(tmp_path / "tmp"),
            },
        )
        assert result.returncode == 0, result.stderr
        return result.stdout.splitlines(), result.stderr

    def test_a_copy_of_a_submodule_runs_in_place_with_an_unknown_count(
        self, plugin_root, tmp_path
    ):
        """Git answers for the submodule, whose commit the copy need not hold."""
        outer = tmp_path / "outer"
        _git(tmp_path, "init", "-q", str(outer))
        allow = ("-c", "protocol.file.allow=always")
        engine = str(_engine_repo(tmp_path))
        _git(outer, *allow, "submodule", "--quiet", "add", engine, "ivy-lsp")
        copy = outer / "ivy-lsp-copy"
        shutil.copytree(outer / "ivy-lsp", copy)
        (copy / "ivy_lsp" / "__init__.py").write_text("COMMITTED = False\n")

        script = plugin_root / "scripts" / "workspace-common.sh"
        handed, said = self._pin(script, tmp_path, copy)

        assert handed == ["live-fallback", "unset", "unknown", str(copy)]
        [line] = said.splitlines()
        assert "not the top of its own git work tree" in line
        assert f"the live engine tree runs: {copy}" in line
        assert not list(tmp_path.rglob(".engine-snapshots"))


# ---------------------------------------------------------------------------
# 2026-05-02: SessionStart workspace banner regression
# ---------------------------------------------------------------------------


class TestSerenaSaysAFailedCall:
    """Serena's launcher logs the library's failure line under its own prefix."""

    def test_a_failed_session_lookup_is_in_serenas_log(self, tmp_path):
        _failing_python(tmp_path / "shim")
        (tmp_path / "tmp").mkdir()

        _, log = serena_launch(
            tmp_path,
            {
                "PATH": f"{tmp_path / 'shim'}:/usr/bin:/bin",
                "IVY_SESSION_ID": "",
                "TMPDIR": str(tmp_path / "tmp"),
            },
        )

        lines = log.splitlines()
        assert (
            "[serena] Session id lookup (lib.hook_utils.session) FAILED; its stand-in is no id, "
            "so the launch runs unresolved: RuntimeError: the shim refuses"
        ) in lines
        assert "[serena] RuntimeError: the shim refuses" in lines
        assert "[serena] Session id unresolved; the ivy_lsp child runs without one" in lines


class TestTheCardSaysWhichSelection:
    """The session-start card names this session's selection and says which it is.

    The session's own choice is its file in its Session folder; a session that
    never chose takes the starting workspace; with none, the card says why and
    how to set one. The card's groups clause closes every sentence that names
    no group.
    """

    SID = "card-selection-test"

    def _run(self, run_hook, plugin_root: Path, tmp_path: Path, **env: str) -> dict:
        panther_ivy = tmp_path / "panther_ivy"
        (panther_ivy / "protocol-testing").mkdir(parents=True, exist_ok=True)
        (panther_ivy / ".ivyworkspace").write_text(
            '{"workspace_groups": {"bgp": ["bgp"], "apt": ["apt"]}}'
        )
        cwd = tmp_path / "elsewhere"
        cwd.mkdir(exist_ok=True)
        return run_hook(
            plugin_root / "hooks" / "scripts" / "workspace/detect.py",
            {"session_id": self.SID, "hook_event_name": "SessionStart", "source": "startup"},
            env={
                "IVY_WORKSPACE_ROOT": str(panther_ivy),
                "CLAUDE_PLUGIN_ROOT": str(plugin_root),
                "PANTHER_IVY_STATUSLINE_CACHE_ROOT": str(tmp_path / "cache"),
                "CLAUDE_ENV_FILE": "",
                **env,
            },
            cwd=cwd,
        )

    @staticmethod
    def _context(out: dict) -> str:
        return out.get("hookSpecificOutput", {}).get("additionalContext", "")

    def test_the_sessions_own_choice(self, run_hook, plugin_root: Path, tmp_path: Path):
        write_selection(tmp_path / "panther_ivy", self.SID, "apt")
        out = self._run(run_hook, plugin_root, tmp_path, IVY_STARTING_WORKSPACE="bgp")
        assert (
            "Active workspace restored: apt (set by: explicit), this session's own "
            "choice. Use /set-workspace to choose another for this session or "
            "/clear-workspace to have none." in self._context(out)
        ), out
        assert "Active workspace: apt." in out.get("systemMessage", ""), out

    def test_the_starting_workspace(self, run_hook, plugin_root: Path, tmp_path: Path):
        out = self._run(run_hook, plugin_root, tmp_path, IVY_STARTING_WORKSPACE="bgp")
        assert (
            "Active workspace: bgp, the starting workspace from IVY_STARTING_WORKSPACE; "
            "this session has chosen none." in self._context(out)
        ), out

    def test_a_cleared_selection(self, run_hook, plugin_root: Path, tmp_path: Path):
        write_selection(tmp_path / "panther_ivy", self.SID, None)
        out = self._run(run_hook, plugin_root, tmp_path, IVY_STARTING_WORKSPACE="bgp")
        assert (
            "No active workspace: this session cleared its selection. Use "
            "/set-workspace <protocol> to be warned of edits outside it. Available: bgp, apt."
            in self._context(out)
        ), out

    def test_nothing_stored_names_the_option(
        self, run_hook, plugin_root: Path, tmp_path: Path
    ):
        out = self._run(run_hook, plugin_root, tmp_path)
        assert (
            "No active workspace set, and no starting workspace is stored: set the "
            "plugin option starting_workspace" in self._context(out)
        ), out

    def test_a_starting_name_the_root_does_not_define(
        self, run_hook, plugin_root: Path, tmp_path: Path
    ):
        out = self._run(run_hook, plugin_root, tmp_path, IVY_STARTING_WORKSPACE="quic")
        assert (
            "No active workspace set: the starting workspace 'quic' from "
            "IVY_STARTING_WORKSPACE names no group of this workspace."
            in self._context(out)
        ), out

    def test_the_selection_is_seeded_as_a_session_section(
        self, run_hook, plugin_root: Path, tmp_path: Path, monkeypatch
    ):
        """The renderer's partition key; the hook writes no shared cache file for it."""
        panther_ivy = tmp_path / "panther_ivy"
        write_selection(panther_ivy, self.SID, "apt")
        self._run(run_hook, plugin_root, tmp_path)

        monkeypatch.setenv("PANTHER_IVY_STATUSLINE_CACHE_ROOT", str(tmp_path / "cache"))
        session = json.loads(session_file(panther_ivy, self.SID).read_text())
        assert session["selection"] == {"group": "apt", "set_by": "explicit"}
        assert not list((tmp_path / "cache").rglob("statusline.json"))


# ---------------------------------------------------------------------------
# Hook-review map #11 ticket 32, site 13: the MCP status line and a dead server.
# ---------------------------------------------------------------------------


#: The session every ``_mcp_status`` call below judges (Statusline Repair ticket 20).
_CARD_SID = "workspace-card-test"


class TestMcpStatusDoesNotBelieveADeadServersLog:
    """``[MCP-READY]`` in a dead server's log is evidence about a previous one.

    ``_mcp_status`` scanned ``/tmp/ivy-mcp-latest.log`` for the sentinel and
    reported ``ready`` on a match, with no check that the process which wrote
    it still exists. ``-latest.log`` was a symlink onto a per-PID file, so the
    sentinel outlived its server by however long the symlink did, and the
    card injected at SessionStart then told the model the MCP server was up
    when nothing was listening.

    Since hook-to-tool-contract ticket 22 the card reads the log through
    ``server_evidence.mcp_log``, like ``mcp/indexing-ready.py``,
    ``mcp/indexing-wait.py`` and ``mcp/health.py``: one path, one set of
    sentinels, one owner gate. Since Statusline Repair ticket 20 that log is
    the payload session's own, so each case seeds this session's log with
    ``conftest.py``'s ``server_evidence_seeds``.
    """

    def _module(self, plugin_root: Path):
        import importlib.util
        import sys as _sys

        scripts = plugin_root / "hooks" / "scripts"
        if str(scripts) not in _sys.path:
            _sys.path.insert(0, str(scripts))
        path = scripts / "workspace" / "detect.py"
        spec = importlib.util.spec_from_file_location("ticket32_detect", path)
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def _owner(self, plugin_root, monkeypatch, state: str) -> None:
        """Make the log's owner read as ``state``, whatever the process table can answer.

        ``server_evidence`` looks ``session`` up at call time and
        ``log_owner_state`` resolves ``pid_state`` from its module globals, so
        patching there exercises the real gate. The patch keeps each case
        independent of the process table: ``pid_state`` shells out to
        ``/bin/ps``, which the sandbox refuses (``unknown``).
        """
        import sys as _sys

        _sys.path.insert(0, str(plugin_root / "hooks" / "scripts"))
        from lib.hook_utils import session as session_mod

        monkeypatch.setattr(session_mod, "pid_state", lambda _pid: state)

    def test_a_dead_owner_reports_stale_not_ready(
        self, plugin_root, monkeypatch, server_evidence_seeds
    ):
        """A definitely-dead owner's log is a previous server's.

        Patched to ``dead`` since hook-tool-contract ticket 24: this case used to
        rely on ``is_pid_alive`` collapsing "``ps`` cannot run" into death, and
        an owner ``ps`` cannot see is now *undetermined* (ticket 23), not dead.
        """
        self._owner(plugin_root, monkeypatch, "dead")
        module = self._module(plugin_root)
        server_evidence_seeds.log(_CARD_SID, 999999, "[MCP-READY] tools registered\n")
        assert module._mcp_status(_CARD_SID) == ("stale (previous server)", "")

    def test_an_undetermined_owner_is_trusted_and_said_so(
        self, plugin_root, monkeypatch, server_evidence_seeds
    ):
        """Ticket 23, ruling 5, landed by 22: ``detect.py`` follows the startup
        wait -- it trusts the log of an owner ``ps`` cannot see and names the
        doubt in the startup wait's words.
        """
        self._owner(plugin_root, monkeypatch, "unknown")
        module = self._module(plugin_root)
        server_evidence_seeds.log(_CARD_SID, 4242, "[MCP-READY] tools registered\n")
        assert module._mcp_status(_CARD_SID) == ("ready", " (log owner undetermined)")

    def test_an_undetermined_owner_without_the_sentinel_is_starting_and_said_so(
        self, plugin_root, monkeypatch, server_evidence_seeds
    ):
        """``starting`` is read from the same log, so it carries the same doubt."""
        self._owner(plugin_root, monkeypatch, "unknown")
        module = self._module(plugin_root)
        server_evidence_seeds.log(_CARD_SID, 4242, "booting\n")
        assert module._mcp_status(_CARD_SID) == ("starting", " (log owner undetermined)")

    def test_a_project_that_is_not_panther_seeds_nothing(
        self, plugin_root, monkeypatch
    ):
        module = self._module(plugin_root)
        session = self._capture(module, monkeypatch)
        outcomes = module._seed_statusline(
            "generic",
            module.SessionSelection(group="bgp", set_by="explicit"),
            "ready",
            _CARD_SID,
        )
        assert outcomes == []
        assert session == []

    def _capture(self, module, monkeypatch) -> list:
        """Capture the seed's two writes to the session's file."""
        session: list[tuple] = []

        class Recorder:
            def __init__(self, sid):
                self.sid = sid

            def write(self, sections):
                session.extend(
                    (self.sid, name, data) for name, data in sections.items()
                )

        monkeypatch.setattr(module, "Statusline", Recorder)
        return session

    def test_the_statusline_gets_the_status_without_the_note(
        self, plugin_root, monkeypatch, server_evidence_seeds
    ):
        """The note is for the card. ``_seed_statusline`` maps the exact strings
        ``ready`` / ``starting``, so a note inside the status would have dropped an
        undetermined owner's ``ready`` -- the opposite of ruling 5.

        Since Statusline Repair ticket 19 (ticket 10 Q2/Q7, plan-time ruling P1)
        the seed is SessionStart's **provisional** value: ``ready`` and
        ``starting`` both write ``starting``, marked, in this session's file;
        ``indexing-wait.py`` writes the final verdict.
        """
        self._owner(plugin_root, monkeypatch, "unknown")
        module = self._module(plugin_root)
        server_evidence_seeds.log(_CARD_SID, 4242, "[MCP-READY] tools registered\n")
        session = self._capture(module, monkeypatch)
        status, _note = module._mcp_status(_CARD_SID)
        module._seed_statusline(
            "panther",
            module.SessionSelection(group="bgp", set_by="explicit"),
            status,
            _CARD_SID,
        )
        assert session == [
            (_CARD_SID, "selection", {"group": "bgp", "set_by": "explicit"}),
            (_CARD_SID, "mcp", {"status": "starting", "provisional": True}),
        ]

    @pytest.mark.parametrize(
        "status", ["not started", "stale (previous server)", "anything else"]
    )
    def test_no_hard_evidence_writes_no_mcp(self, plugin_root, monkeypatch, status):
        """P1: detect.py reads mtimes only, never ``ps``, so it holds no hard evidence of death;
        a status that is neither ``ready`` nor ``starting`` seeds no ``mcp`` at all."""
        module = self._module(plugin_root)
        session = self._capture(module, monkeypatch)
        module._seed_statusline(
            "panther",
            module.SessionSelection(group="bgp", set_by="explicit"),
            status,
            _CARD_SID,
        )
        # The selection is seeded whatever the server's status; no mcp is.
        assert session == [
            (_CARD_SID, "selection", {"group": "bgp", "set_by": "explicit"})
        ]

    def test_a_live_owner_still_reports_ready(
        self, plugin_root, monkeypatch, server_evidence_seeds
    ):
        """The gate must not swallow the signal it guards."""
        self._owner(plugin_root, monkeypatch, "alive")
        module = self._module(plugin_root)
        server_evidence_seeds.log(_CARD_SID, 4242, "[MCP-READY] tools registered\n")
        assert module._mcp_status(_CARD_SID) == ("ready", "")

    def test_an_absent_log_still_reports_not_started(self, plugin_root, server_evidence_seeds):
        module = self._module(plugin_root)
        assert module._mcp_status(_CARD_SID) == ("not started", "")

    def test_a_live_owner_without_the_sentinel_is_still_starting(
        self, plugin_root, monkeypatch, server_evidence_seeds
    ):
        self._owner(plugin_root, monkeypatch, "alive")
        module = self._module(plugin_root)
        server_evidence_seeds.log(_CARD_SID, 4242, "booting\n")
        assert module._mcp_status(_CARD_SID) == ("starting", "")

    def test_a_pid_file_with_no_log_yet_is_starting(
        self, plugin_root, monkeypatch, server_evidence_seeds
    ):
        """Statusline Repair ticket 20: at SessionStart this session's server is often still
        launching -- the launcher writes its PID file before the server writes a log. Read from
        the file's mtime, so no ``ps`` is spent; ``not started`` would seed the statusline ``down``.
        """
        module = self._module(plugin_root)
        monkeypatch.setattr(
            importlib.import_module("lib.hook_utils.session"),
            "pid_state",
            lambda _pid: pytest.fail("no ps for a PID file's existence"),
        )
        server_evidence_seeds.pid(_CARD_SID, 4242)
        assert module._mcp_status(_CARD_SID) == ("starting", "")

    def test_a_peers_ready_server_is_not_this_sessions(
        self, plugin_root, monkeypatch, server_evidence_seeds
    ):
        """Statusline Repair ticket 20: until then the card read the machine-wide log, whichever
        server started last on the machine -- so a peer's ``[MCP-READY]`` said this session's
        server was ready before it had started."""
        self._owner(plugin_root, monkeypatch, "alive")
        module = self._module(plugin_root)
        server_evidence_seeds.pid("a-peer-session", 4242)
        server_evidence_seeds.log("a-peer-session", 4242, "[MCP-READY] tools registered\n")
        assert module._mcp_status(_CARD_SID) == ("not started", "")

    def test_a_payload_naming_no_session_is_not_judged(self, plugin_root, monkeypatch):
        """No session, no server of its own; the cache maps the words to ``unknown``."""
        module = self._module(plugin_root)
        status, note = module._mcp_status(None)
        assert (status, note) == ("not judged (the hook input names no session)", "")
        session = self._capture(module, monkeypatch)
        outcomes = module._seed_statusline(
            "panther",
            module.SessionSelection(group="bgp", set_by="explicit"),
            status,
            None,
        )
        # No session, no session file: nothing to seed.
        assert outcomes == []
        assert session == []
