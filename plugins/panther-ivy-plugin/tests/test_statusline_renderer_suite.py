"""Run the statusline renderer's shell suite, ``tests/statusline/run-tests.sh``.

The renderer (``scripts/statusline/``) is bash, and its tests are a plain-bash
runner that exits with its FAIL count. Until statusline-renderer map ticket 04
nothing ran that runner but a person, so its failures sat unnoticed: one case
called a CLI deleted weeks earlier, and another only passed from the plugin
root. This wrapper puts it in every pytest run.

The runner is started from a temp directory on purpose: a case that depends on
the process cwd is a defect, and running from the plugin root is what hid one.

Render cost is checked by count, not by clock: the runner's spawn ratchet pins
what one render execs, per command and per mode (statusline-renderer map, ticket
11 Q4/Q5, landed by 23). Until 23 a wall-clock budget case stood there, switched
off here with ``STATUSLINE_SKIP_BUDGET=1`` because under xdist workers the clock
measured machine load, not the renderer; 11 Q6 deleted it and the switch.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
RUNNER = PLUGIN_ROOT / "tests" / "statusline" / "run-tests.sh"


@pytest.mark.unit
@pytest.mark.skipif(shutil.which("jq") is None, reason="the renderer needs jq")
def test_renderer_suite_passes_from_outside_the_plugin_root(tmp_path: Path) -> None:
    env = os.environ.copy()
    for leaked in (
        "IVY_WORKSPACE_ROOT",
        "PANTHER_IVY_STATUSLINE_CACHE_PATH",
        "PANTHER_IVY_STATUSLINE_CACHE_ROOT",
        "IVY_OBSERVABILITY_DIR",
        "PANTHER_IVY_STATUSLINE_MODE",
    ):
        env.pop(leaked, None)

    proc = subprocess.run(
        ["bash", str(RUNNER)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )

    failures = [line for line in proc.stdout.splitlines() if "FAIL" in line]
    assert proc.returncode == 0, (
        f"run-tests.sh exited {proc.returncode}; failing cases:\n"
        + "\n".join(failures)
        + f"\n--- stdout tail ---\n{proc.stdout[-2000:]}\n--- stderr ---\n{proc.stderr[-1000:]}"
    )
    assert "spawns what its pin allows" in proc.stdout, "the spawn ratchet did not run"
