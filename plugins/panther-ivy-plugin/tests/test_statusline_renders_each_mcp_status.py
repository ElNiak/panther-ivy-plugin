"""The status bar renders every status the ``mcp`` Session section's rule can record.

``lib/server_evidence.py::mcp_section`` owns the statuses ``mcp`` takes, whichever hook writes it;
``scripts/statusline/segments/mcp.sh::render_mcp`` draws them, and re-judges liveness itself on
every render by ``kill -0`` on this session's PID files. This pins the two together: a status the
rule gains that the renderer does not draw fails here, and so does one the renderer stops drawing.
``unknown`` renders ``?`` on purpose, with a live server or without one: no evidence either way.

The renderer is sourced alone, its colours blank and its segment writer stubbed to print the
prefix, the body and the suffix, so the body is compared as it would show.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib import server_evidence  # noqa: E402

MCP_SH = PLUGIN_ROOT / "scripts" / "statusline" / "segments" / "mcp.sh"
SID = "mcp-render-parity"

#: What the bar shows for each status, with this session's server alive and with no PID file.
_SHOWN = {
    "up": {"alive": "mcp:up", "none": "mcp:?"},
    "starting": {"alive": "mcp:starting", "none": "mcp:?"},
    "down": {"alive": "mcp:?", "none": "mcp:down ⚠ "},
    "unknown": {"alive": "mcp:?", "none": "mcp:?"},
}

_SCRIPT = (
    'C_RESET=""; C_RED=""; C_GREEN=""; C_YELLOW=""; C_DIM=""; EMO_WARN="⚠ "; '
    'statusline_render_segment() { printf "%s:%s%s" "$1" "$3" "$4"; }; '
    'source "$0"; render_mcp'
)


def _render(status: str, folder: Path) -> str:
    """What ``render_mcp`` prints for a cached ``status`` in this session's ``folder``."""
    result = subprocess.run(
        ["bash", "-c", _SCRIPT, str(MCP_SH)],
        capture_output=True,
        text=True,
        timeout=20,
        env={
            "PATH": "/usr/bin:/bin",
            "STC_MCP_STATUS": status,
            "STATUSLINE_SESSION_ID": SID,
            "STATUSLINE_SESSION_FOLDER": str(folder),
        },
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_the_rules_statuses_are_the_four_the_bar_draws() -> None:
    assert set(server_evidence.MCP_STATUSES) == set(_SHOWN)


@pytest.mark.parametrize("status", server_evidence.MCP_STATUSES)
def test_each_status_renders_as_the_bar_shows_it_with_a_live_server(
    tmp_path: Path, status: str
) -> None:
    folder = tmp_path / "session"
    folder.mkdir()
    (folder / f"mcp-468dbde5ba31-{SID}-{os.getpid()}.pid").write_text(str(os.getpid()))
    assert _render(status, folder) == _SHOWN[status]["alive"]


@pytest.mark.parametrize("status", server_evidence.MCP_STATUSES)
def test_each_status_renders_as_the_bar_shows_it_with_no_pid_file(
    tmp_path: Path, status: str
) -> None:
    folder = tmp_path / "session"
    folder.mkdir()
    assert _render(status, folder) == _SHOWN[status]["none"]
