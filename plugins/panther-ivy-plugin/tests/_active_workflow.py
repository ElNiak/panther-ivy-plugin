"""Seed a protocol's active-workflow flag the way the engine's ``set`` writes it.

The flag is ``<protocol_dir>/.panther-ivy/active-workflow``. Its writer in
production is the engine's ``ivy_workflow_state(action="set")``, which runs in
the MCP server's own process; the hooks only read the flag, stamp it and clear
it. A test that needs a protocol to have an active workflow writes the same
four fields here, with ``started`` and ``last_activity`` equal, as one ``set``
leaves them.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

import yaml


def seed_active_workflow(
    protocol_dir: str | os.PathLike[str], workflow: str, phase: str
) -> None:
    """Write the active-workflow flag of one protocol, replacing any flag there.

    Args:
        protocol_dir: The protocol directory; its ``.panther-ivy/`` is created
            when missing.
        workflow: The workflow the flag names.
        phase: The phase the flag names.
    """
    state_dir = Path(protocol_dir) / ".panther-ivy"
    state_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).isoformat()
    data = {"workflow": workflow, "phase": phase, "started": now, "last_activity": now}
    (state_dir / "active-workflow").write_text(
        yaml.safe_dump(data, default_flow_style=False)
    )
