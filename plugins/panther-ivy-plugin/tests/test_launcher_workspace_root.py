"""A hook takes its workspace root by the launcher's rule.

Inside ``protocol-testing/<p>/`` the protocol carries its own ``.ivyworkspace``,
so ``resolve_workspace_root`` meets that marker before it reaches ``panther_ivy``.
The launchers start from ``find_panther_ivy`` instead and hand the servers the
``panther_ivy`` root, so a hook that followed the resolver there would keep a
second Session folder under the protocol directory, apart from its servers'.

``launcher_workspace_root`` applies the launcher's rule: an ``IVY_WORKSPACE_ROOT``
override verbatim, else ``find_panther_ivy``, else the resolver's root when it
holds a ``.ivyworkspace`` file. These cases build the protocol markers the way
the real ones are written (a ``workspace_root_offset`` and a ``protocol_id``),
remove the observability override the suite sets for every test, and compare
the hooks' Session folder with the one the launcher's shell resolves.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from lib.hook_utils import resolve_log_dir, workspace  # noqa: E402
from lib.workspace_root import launcher_workspace_root  # noqa: E402
from tests._launchers import env_value, ivy_server_launch, uv_naming  # noqa: E402

SID = "launcher-rule"
_PANTHER_IVY = Path("panther/plugins/services/testers/panther_ivy")
_WORKSPACE_COMMON = PLUGIN_ROOT / "scripts" / "workspace-common.sh"


@pytest.fixture(autouse=True)
def _walk_from_the_start(monkeypatch):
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


def _panther(base: Path) -> tuple[Path, Path]:
    """``(panther_ivy, bgp)`` in a PANTHER layout."""
    panther_ivy = base / _PANTHER_IVY
    return panther_ivy, _protocol(panther_ivy / "protocol-testing")


def _session_folder(root: Path) -> str:
    return str(root / ".observability" / "sessions" / SID)


def _start(base: Path, layout: str) -> tuple[Path, Path]:
    """``(start, expected root)`` for each layout the launcher's rule decides."""
    if layout == "protocol-directory":
        panther_ivy, bgp = _panther(base)
        return bgp, panther_ivy
    if layout == "two-levels-below":
        panther_ivy, bgp = _panther(base)
        start = bgp / "bgp_stack" / "deep"
        start.mkdir(parents=True)
        return start, panther_ivy
    if layout == "checkout-outside-panther":
        bgp = _protocol(base / "panther_ivy" / "protocol-testing")
        return bgp, bgp
    if layout == "four-levels-below":
        # One level past find_panther_ivy's ten-level window: the launcher keeps
        # the protocol's own marker here, and so do the hooks.
        _, bgp = _panther(base)
        start = bgp / "test" / "nordsec" / "quinn-vuln"
        start.mkdir(parents=True)
        return start, bgp
    raise AssertionError(layout)


_LAYOUTS = (
    "protocol-directory",
    "two-levels-below",
    "checkout-outside-panther",
    "four-levels-below",
)


@pytest.mark.parametrize("layout", _LAYOUTS)
def test_the_hooks_take_the_launchers_root(tmp_path, monkeypatch, layout):
    start, root = _start(tmp_path.resolve(), layout)
    monkeypatch.chdir(start)

    assert launcher_workspace_root() == root
    assert launcher_workspace_root(start) == root
    assert resolve_log_dir(SID) == _session_folder(root)


def test_an_override_wins_over_a_panther_root_above_the_start(tmp_path, monkeypatch):
    base = tmp_path.resolve()
    _, bgp = _panther(base)
    override = base / "override"
    override.mkdir()
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(override))
    monkeypatch.chdir(bgp)

    assert launcher_workspace_root() == override
    assert resolve_log_dir(SID) == _session_folder(override)


def test_no_marker_anywhere_gives_no_root(tmp_path, monkeypatch):
    start = tmp_path.resolve() / "nowhere"
    start.mkdir()
    monkeypatch.chdir(start)

    assert launcher_workspace_root() is None


def test_a_session_end_start_inside_a_protocol_directory(tmp_path, monkeypatch):
    """The declared project directory is walked by the same rule as the working directory."""
    base = tmp_path.resolve()
    panther_ivy, bgp = _panther(base)
    elsewhere = base / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    workspace.declare_session_end({"CLAUDE_PROJECT_DIR": str(bgp)})

    assert workspace.session_root() == (panther_ivy, "CLAUDE_PROJECT_DIR")
    assert resolve_log_dir(SID) == _session_folder(panther_ivy)


def _launcher_session_folder(start: Path, home: Path) -> str:
    """The Session folder ``start-ivy-server.sh`` gives a server started at ``start``."""
    script = f"""
set -euo pipefail
source "{_WORKSPACE_COMMON}"
detect_ivy_workspace
export IVY_WORKSPACE_ROOT="$DETECTED_ROOT"
resolve_session_log_dir "{SID}" "$DETECTED_TYPE"
printf '%s\\n' "$RESOLVED_SESSION_LOG_DIR"
"""
    result = subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        timeout=20,
        cwd=str(start),
        env={"PATH": f"/usr/bin:/bin:{uv_naming(home / 'uv')}", "HOME": str(home)},
    )
    assert result.returncode == 0, f"the stand-in answered, not Python: {result.stderr}"
    return result.stdout.strip()


@pytest.mark.parametrize("layout", _LAYOUTS)
def test_the_hooks_and_the_launcher_share_one_session_folder(tmp_path, monkeypatch, layout):
    base = tmp_path.resolve()
    start, root = _start(base, layout)
    monkeypatch.chdir(start)

    assert resolve_log_dir(SID) == _launcher_session_folder(start, base) == _session_folder(root)


def test_the_launcher_hands_its_server_the_root_under_one_name(tmp_path):
    """The server receives the detected root as ``IVY_WORKSPACE_ROOT`` and under no other name.

    The value is compared, not only its presence: the launch already hands the launcher an
    ``IVY_WORKSPACE_ROOT``, so only the value shows that the launcher's own export reached the
    server. ``IVY_LSP_WORKSPACE`` is a retired name that no engine reads.
    """
    workspace = tmp_path.resolve() / "ws"
    workspace.mkdir()
    environment, _ = ivy_server_launch(tmp_path, "mcp", {}, workspace=workspace)

    assert env_value(environment, "IVY_WORKSPACE_ROOT") == str(workspace)
    assert env_value(environment, "IVY_LSP_WORKSPACE") is None
