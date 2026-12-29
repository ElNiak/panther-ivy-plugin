"""The skip of a test that needs the real process table.

A cleanup hook decides which process to stop and which PID file to remove from
what ``ps`` says. A test that shows it doing so on the machine's real process
table has nothing to show where ``ps`` cannot be read: the hook stands down
there. :func:`require_ps` tries ``ps`` and skips such a test.
"""

from __future__ import annotations

import os
import subprocess

import pytest

#: How long ``ps`` may take to answer. An idle machine needs milliseconds.
PS_ANSWER_S = 10


def _ps_sees_own_process() -> bool:
    """Say whether ``ps`` runs here and finds the process that asks.

    A ``ps`` that starts and does not answer raises ``TimeoutExpired`` and so
    fails the test: a slow machine is not one without a process table.
    """
    try:
        asked = subprocess.run(
            ["ps", "-p", str(os.getpid())],
            capture_output=True,
            timeout=PS_ANSWER_S,
            env=os.environ.copy(),
        )
    except OSError:
        return False
    return asked.returncode == 0


def require_ps() -> None:
    """Skip the test where ``ps`` cannot be read.

    Raises:
        pytest.skip.Exception: ``ps`` does not run here, or it runs and does not
            find this very process.
        subprocess.TimeoutExpired: ``ps`` started and did not answer.
    """
    if not _ps_sees_own_process():
        pytest.skip(
            "ps cannot be read here: it does not run, or does not find its own caller"
        )
