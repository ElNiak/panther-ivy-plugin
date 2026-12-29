"""An UNSOUND gate vote with the records the gate tally writer leaves for it.

The refusal of a gate's next run reads two records of one writer call: the GAP
ticket of a finding, and the determination that names the file the vote judged. A
test that needs both gets them here from the writer itself, so a change of either
shape is seen by every test that reads them.
"""

from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path
from unittest.mock import patch

from tests._parity import PLUGIN_ROOT

_HOOK_SCRIPTS = str(PLUGIN_ROOT / "hooks" / "scripts")
if _HOOK_SCRIPTS not in sys.path:
    sys.path.insert(0, _HOOK_SCRIPTS)

#: The place each vote cites. It is not the judged file, and it need not be: a
#: ticket's subject is where the finding sits.
CITED = "protocol-testing/elsewhere/cited.ivy:7"


def dispatch_gate(home: Path, gate: str, artifact: str | None, session_id: str) -> str:
    """Append the ``gate_dispatched`` row a gate hook writes.

    Args:
        home: The home's directory, ``<workspace>/protocol-testing/<protocol>``.
        gate: The gate, such as ``"g2"``.
        artifact: The judged file as a hook writes it, an absolute path, or None.
        session_id: The dispatching session.

    Returns:
        The row's ``event_id``.
    """
    return _append(
        home,
        "gate_dispatched",
        {"gate": gate, "trigger": "test", "artifact": artifact},
        session_id,
    )


def vote_unsound(home: Path, gate: str, artifact: str | None, session_id: str) -> str:
    """Dispatch a gate, vote it UNSOUND and write the vote's records.

    Args:
        home: The home's directory, ``<workspace>/protocol-testing/<protocol>``.
        gate: The gate, such as ``"g2"``.
        artifact: The judged file as a hook writes it, an absolute path, or None.
        session_id: The session whose fan-out it is.

    Returns:
        The id of the one GAP ticket the vote opened.
    """
    tickets = home / ".panther-ivy" / "tickets"
    before = set(tickets.glob("t-*.yaml"))
    dispatched = dispatch_gate(home, gate, artifact, session_id)
    line = f'VERDICT_UNSOUND(#201, "a missing guard", "{CITED}")'
    payload = {
        "gate": gate,
        "verdict": "unsound",
        "vote": "3-of-3",
        "dispatch_event_id": dispatched,
    }
    with patch.dict(os.environ, IVY_WORKSPACE_ROOT=str(home.parents[1])):
        owed_gates = importlib.import_module("lib.workflow_state.owed_gates")
        gate_records = importlib.import_module("lib.workflow_state.gate_records")
        bound = owed_gates.bind_dispatch(gate, session_id, dispatched)
        assert isinstance(bound, dict), bound
        said = gate_records.write_gate_records(
            {"session_id": session_id},
            gate,
            [{"verdict": "UNSOUND", "line": line}] * 3,
            "UNSOUND",
            verdict_event_id=_append(home, "gate_verdict", payload, session_id),
            verdict_payload=payload,
            dispatch=bound,
        )
    assert "recorded determination" in said, said
    (opened,) = set(tickets.glob("t-*.yaml")) - before
    return opened.stem


def _append(home: Path, event_type: str, payload: dict, session_id: str) -> str:
    """Append one row to the home's journal and return its id."""
    journal = importlib.import_module("lib.workflow_state.journal")
    schema = importlib.import_module("lib.workflow_state.schema")
    event_id = schema.new_event_id()
    assert journal.append_journal_event(
        str(home),
        event_type,
        payload,
        "refine",
        "4",
        session_id=session_id,
        event_id=event_id,
    )
    return event_id
