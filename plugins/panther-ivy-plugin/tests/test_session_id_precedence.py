"""Explicit session-id overrides must outrank ambient-derived resolution.

`_canonical_resolve` derives a session id from ambient env/cwd. When it runs
first, a deliberate `IVY_SESSION_ID` override is silently ignored, so the
per-session activity flag is written under one id and looked up under
another -- Stop hooks then no-op and write nothing to the journal.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"

_PROBE = """
import os, sys
sys.path.insert(0, {scripts!r})
os.environ["IVY_SESSION_ID"] = "explicit-override"
os.environ["CLAUDE_CODE_SESSION_ID"] = "AMBIENT-OUTER"
from lib.hook_utils.session import resolve_session_id
print(resolve_session_id())
"""


def test_explicit_override_outranks_ambient_session_id():
    result = subprocess.run(
        [sys.executable, "-c", _PROBE.format(scripts=str(SCRIPTS))],
        capture_output=True,
        text=True,
        timeout=30,
        env=os.environ.copy(),
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "explicit-override", (
        f"IVY_SESSION_ID must outrank ambient CLAUDE_CODE_SESSION_ID; "
        f"got {result.stdout.strip()!r}"
    )


def test_hook_payload_session_id_outranks_env():
    probe = _PROBE.replace(
        "print(resolve_session_id())",
        'print(resolve_session_id({{"session_id": "from-payload"}}))',
    )
    result = subprocess.run(
        [sys.executable, "-c", probe.format(scripts=str(SCRIPTS))],
        capture_output=True,
        text=True,
        timeout=30,
        env=os.environ.copy(),
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "from-payload", (
        f"hook payload session_id is the most authoritative source; "
        f"got {result.stdout.strip()!r}"
    )
