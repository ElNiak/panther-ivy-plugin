"""The renderer finds the Session folder the session's records are in.

The statusline's session files are at the top level of the session's Session
folder. The writers take the folder from ``resolve_log_dir_with_source`` (the
records' own resolver), handed the launcher's root; the bash renderer cannot
afford a Python call per render, so ``scripts/statusline/workspace.sh`` carries
the same order: ``$IVY_OBSERVABILITY_DIR/sessions/<id>``, else
``<launcher root>/.observability/sessions/<id>``, the launcher's root found by
a bash copy of ``launcher_workspace_root``. It has no temp step: the writers
never write there.

This pins the bash copy against the resolver from the start layouts the
launcher's rule decides, with the override set and unset. The launcher's root
is not the Workspace root everywhere: from four levels below a protocol
directory, or in a ``panther_ivy`` checkout outside PANTHER, it is the protocol
directory, while the group cache stays keyed on ``panther_ivy``.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.hook_utils import workspace  # noqa: E402
from lib.hook_utils.workspace import (  # noqa: E402
    LOG_DIR_FROM_TEMPDIR,
    resolve_log_dir_with_source,
)
from lib.statusline_cache import (  # noqa: E402
    current_test_path_for,
    session_path_for,
    workspace_root_for,
)
from lib.workspace_root import launcher_workspace_root  # noqa: E402

SID = "folder-parity"
WORKSPACE_SH = PLUGIN_ROOT / "scripts" / "statusline" / "workspace.sh"
_PANTHER_IVY = Path("panther/plugins/services/testers/panther_ivy")


@pytest.fixture(autouse=True)
def _walk_from_the_start(monkeypatch: pytest.MonkeyPatch) -> None:
    """No override and no declared start: the walk alone decides the root."""
    monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
    monkeypatch.delenv("IVY_OBSERVABILITY_DIR", raising=False)
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.setattr(workspace, "_declared_start", None, raising=False)


def _protocol(protocol_testing: Path, name: str = "bgp") -> Path:
    """A protocol directory with a marker shaped like the real ones."""
    directory = protocol_testing / name
    directory.mkdir(parents=True)
    marker = {"version": 3, "protocol_id": name, "workspace_root_offset": "../.."}
    (directory / ".ivyworkspace").write_text(json.dumps(marker))
    return directory


def _start(base: Path, layout: str) -> tuple[Path, dict[str, str]]:
    """``(start directory, extra environment)`` for each layout."""
    panther_ivy = base / _PANTHER_IVY
    if layout == "panther-root":
        _protocol(panther_ivy / "protocol-testing")
        return base, {}
    if layout == "panther-ivy":
        _protocol(panther_ivy / "protocol-testing")
        return panther_ivy, {}
    if layout == "protocol-directory":
        return _protocol(panther_ivy / "protocol-testing"), {}
    if layout == "two-levels-below":
        start = _protocol(panther_ivy / "protocol-testing") / "bgp_stack" / "deep"
        start.mkdir(parents=True)
        return start, {}
    if layout == "checkout-outside-panther":
        return _protocol(base / "panther_ivy" / "protocol-testing"), {}
    if layout in ("four-levels-below", "five-levels-below"):
        bgp = _protocol(panther_ivy / "protocol-testing")
        start = bgp / "test" / "nordsec" / "quinn-vuln"
        if layout == "five-levels-below":
            start = start / "build"
        start.mkdir(parents=True)
        return start, {}
    if layout == "marker-standalone":
        project = base / "project"
        (project / "models" / "deep").mkdir(parents=True)
        (project / ".ivyworkspace").write_text("{}")
        return project / "models" / "deep", {}
    if layout == "override":
        override = base / "override"
        override.mkdir()
        elsewhere = base / "elsewhere"
        elsewhere.mkdir()
        return elsewhere, {"IVY_WORKSPACE_ROOT": f"{override}/"}
    raise AssertionError(layout)


_LAYOUTS = (
    "panther-root",
    "panther-ivy",
    "protocol-directory",
    "two-levels-below",
    "checkout-outside-panther",
    "four-levels-below",
    "five-levels-below",
    "marker-standalone",
    "override",
)


def _bash_folder(start: Path, env: dict[str, str]) -> str:
    """The folder ``statusline_session_folder`` finds from ``start``, or ``""``."""
    script = (
        'source "$0"; '
        'statusline_session_folder "$PWD" "$1" && printf %s "$STATUSLINE_SESSION_FOLDER"'
    )
    result = subprocess.run(
        ["bash", "-c", script, str(WORKSPACE_SH), SID],
        capture_output=True,
        text=True,
        timeout=20,
        cwd=str(start),
        env={"PATH": "/usr/bin:/bin", **env},
    )
    return result.stdout


@pytest.mark.parametrize("layout", _LAYOUTS)
@pytest.mark.parametrize("observability", ["unset", "set"])
def test_the_renderer_finds_the_records_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, layout: str, observability: str
) -> None:
    base = tmp_path.resolve() / "base"
    base.mkdir()
    start, env = _start(base, layout)
    if observability == "set":
        env["IVY_OBSERVABILITY_DIR"] = str(tmp_path / "obs")
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(start)

    folder, source = resolve_log_dir_with_source(SID)

    assert source != LOG_DIR_FROM_TEMPDIR, f"{layout} resolved no root"
    assert _bash_folder(start, env) == folder


@pytest.mark.parametrize("layout", ("four-levels-below", "checkout-outside-panther"))
def test_the_launchers_root_is_not_the_workspace_root_here(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, layout: str
) -> None:
    """Where the two roots part, the folder follows the launcher's, not the cache key's."""
    base = tmp_path.resolve() / "base"
    base.mkdir()
    start, _env = _start(base, layout)
    monkeypatch.chdir(start)
    launcher = launcher_workspace_root()

    assert launcher is not None and launcher.name == "bgp"
    assert workspace_root_for(str(start)) != launcher
    assert _bash_folder(start, {}) == str(
        launcher / ".observability" / "sessions" / SID
    )


@pytest.mark.parametrize(
    "layout", ("protocol-directory", "four-levels-below", "override")
)
def test_the_writers_files_are_in_the_folder_the_renderer_finds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, layout: str
) -> None:
    """A hook hands the library the launcher's root; the renderer finds the same files."""
    base = tmp_path.resolve() / "base"
    base.mkdir()
    start, env = _start(base, layout)
    if layout == "override":
        override = Path(env["IVY_WORKSPACE_ROOT"])
        (override / "protocol-testing").mkdir()
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(start)
    root = str(launcher_workspace_root())

    folder = Path(_bash_folder(start, env))

    assert session_path_for(root, SID) == folder / "statusline-session.json"
    assert current_test_path_for(root, SID) == folder / "statusline-current-test.json"


def test_no_root_and_no_override_is_no_folder(tmp_path: Path) -> None:
    """The resolver falls back to the temp folder; the renderer finds nothing there."""
    lonely = tmp_path.resolve() / "lonely" / "dir"
    lonely.mkdir(parents=True)

    assert _bash_folder(lonely, {}) == ""


def test_no_session_id_is_no_folder(tmp_path: Path) -> None:
    base = tmp_path.resolve()
    start, _env = _start(base, "protocol-directory")
    result = subprocess.run(
        [
            "bash",
            "-c",
            'source "$0"; statusline_session_folder "$PWD" ""; echo "rc=$?"',
            str(WORKSPACE_SH),
        ],
        capture_output=True,
        text=True,
        timeout=20,
        cwd=str(start),
        env={"PATH": "/usr/bin:/bin"},
    )
    assert result.stdout.strip() == "rc=1"
