"""append_journal_event validates payload shape against the schema registry.

Contract §3 declares required fields per event type, but enforcement was
review-only: the validator checked the event *name* and never the payload
*shape*. Five producer drifts reached production behind that gap.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from tests._hook_run import plugin_python

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.hook_utils.io import drain_warnings  # noqa: E402
from lib.workflow_state.context import (  # noqa: E402
    _EVENT_PAYLOAD_SCHEMA,
    _OPEN_PAYLOAD_TYPES,
    _VALID_EVENT_TYPES,
)
from lib.workflow_state.journal import append_journal_event, get_journal_entries  # noqa: E402


@pytest.fixture
def proto(tmp_path) -> str:
    p = tmp_path / "protocol-testing" / "bgp"
    (p / ".panther-ivy").mkdir(parents=True)
    return str(p)


@pytest.fixture(autouse=True)
def _clear_warnings():
    drain_warnings()
    yield
    drain_warnings()


def test_registry_covers_exactly_the_valid_event_types():
    assert set(_EVENT_PAYLOAD_SCHEMA) == set(_VALID_EVENT_TYPES), (
        "every valid event type needs a payload schema and vice versa"
    )


def test_conforming_payload_writes_without_warning(proto):
    ok = append_journal_event(
        proto,
        event_type="turn_end",
        payload={"reason": "clean_stop", "clean": True, "phase_at_exit": "compile"},
        workflow="refine",
        phase="compile",
    )
    assert ok is True
    assert drain_warnings() == []
    assert len(get_journal_entries(proto)) == 1


def test_a_run_that_did_not_test_the_iut_is_written_without_a_warning(proto):
    """INCONCLUSIVE is a member of the IUT verdict's closed vocabulary."""
    payload = {"iut": "frr_bgp", "verdict": "INCONCLUSIVE"}
    ok = append_journal_event(
        proto,
        event_type="iut_result",
        payload=payload,
        workflow="experiment",
        phase="5",
    )
    assert ok is True
    assert drain_warnings() == []
    assert get_journal_entries(proto)[-1]["payload"] == payload


def test_missing_required_field_warns_but_still_writes(proto):
    ok = append_journal_event(
        proto,
        event_type="turn_end",
        payload={"clean": True, "phase_at_exit": "compile"},  # no `reason`
        workflow="refine",
        phase="compile",
    )
    assert ok is True, "a known event type is written even when shape-invalid"
    warnings = drain_warnings()
    assert any("turn_end" in w and "reason" in w for w in warnings), warnings
    assert len(get_journal_entries(proto)) == 1, "the entry must not be dropped"


def test_session_end_is_no_longer_a_registered_type(proto):
    """Journal map ticket 13: the Stop hook's row is `turn_end` now.

    The old name leaves `_VALID_EVENT_TYPES`, so a stale writer is refused
    with a warning (the closed-set policy). Rows already on disk under the
    old name are read back as written -- see test_journal_integrity.py.
    """
    ok = append_journal_event(
        proto,
        event_type="session_end",
        payload={"reason": "clean_stop"},
        workflow="refine",
        phase="compile",
    )
    assert ok is False
    assert any("unknown event_type 'session_end'" in w for w in drain_warnings())
    assert get_journal_entries(proto) == []


def test_stale_cleared_is_an_extra_key_now(proto):
    """Retired with ticket 13: nothing has written it since the stale-clear
    started recording `workflow_ended {expired}` (ticket 12). A writer that
    still sends it is drift, flagged the closed-type way -- warned, written.
    """
    ok = append_journal_event(
        proto,
        event_type="session_start",
        payload={"resumed_from": "compile", "stale_cleared": True},
        workflow="refine",
        phase="compile",
    )
    assert ok is True
    assert any("stale_cleared" in w for w in drain_warnings())


def test_gate_dispatched_layer_is_an_extra_key_now(proto):
    """A build's blueprint is work tickets, so no gate row names a layer.

    The G2 writer resolved `layer` from `build-state.yaml: layers`, which a
    build no longer writes. A writer that still sends it is drift, flagged the
    closed-type way: warned, and the row is written.
    """
    ok = append_journal_event(
        proto,
        event_type="gate_dispatched",
        payload={"gate": "g2", "trigger": "t", "artifact": "a.ivy", "layer": "bgp_fsm"},
        workflow="build",
        phase="2",
    )
    assert ok is True
    assert any("layer" in w for w in drain_warnings())
    assert len(get_journal_entries(proto)) == 1


def test_unknown_event_type_is_rejected_and_warns(proto):
    ok = append_journal_event(
        proto,
        event_type="not_a_real_event",
        payload={},
        workflow=None,
        phase=None,
    )
    assert ok is False, "unknown event types stay rejected (closed set)"
    warnings = drain_warnings()
    assert any("not_a_real_event" in w for w in warnings), (
        f"rejection must no longer be silent; got {warnings!r}"
    )
    assert get_journal_entries(proto) == []


# Every _VALID_EVENT_TYPES member except the four open-payload evidence
# carriers (progress, gate_verdict, decision, error). Hard-coded rather than
# imported from the registry under test: importing it here would make the
# assertion tautological -- it would pass no matter what the registry says.
_CLOSED_TYPE_PAYLOADS = [
    ("session_start", {"resumed_from": None}, "bogus_extra"),
    ("turn_end", {"reason": "clean_stop"}, "bogus_extra"),
    ("phase_transition", {"from": "a", "to": "b"}, "bogus_extra"),
    ("gate_dispatched", {"gate": "g2", "trigger": "t", "artifact": "a"}, "bogus_extra"),
    (
        "workflow_ended",
        {"outcome": "completed", "workflow": "refine", "last_phase": "compile"},
        "bogus_extra",
    ),
    (
        "plan_approved",
        {"workflow": "w", "phase_before_plan": "p", "plan_file": "f"},
        "dispatch_shape",
    ),
    ("knowledge_captured", {"rule_file": "r", "summary": "s"}, "bogus_extra"),
    ("verify_result", {"status": "PASS", "isolate": "i"}, "bogus_extra"),
    ("iut_result", {"iut": "i", "verdict": "NO_VIOLATION_FOUND"}, "bogus_extra"),
    (
        "ticket_opened",
        {"ticket_id": "t-0123456789ab", "home": "bgp", "kind": "question",
         "effort_id": None, "by": "session"},
        "bogus_extra",
    ),
    ("ticket_claimed", {"ticket_id": "t-0123456789ab", "home": "bgp"}, "bogus_extra"),
    (
        "ticket_released",
        {"ticket_id": "t-0123456789ab", "home": "bgp", "by": "holder",
         "holder_session_id": "s"},
        "note",
    ),
    (
        "ticket_closed",
        {"ticket_id": "t-0123456789ab", "home": "bgp", "word": "done", "by": "holder",
         "cites": []},
        "detail",
    ),
]


@pytest.mark.parametrize("event_type,payload,extra_key", _CLOSED_TYPE_PAYLOADS)
def test_closed_type_extra_key_warns_and_still_writes(
    proto, event_type, payload, extra_key
):
    """Every closed-payload event type enforces its key set.

    An extra key on any of these is a drift signal -- same warn-and-write
    treatment as a missing required field, never a dropped entry.
    """
    ok = append_journal_event(
        proto,
        event_type=event_type,
        payload={**payload, extra_key: "unexpected"},
        workflow="refine",
        phase="compile",
    )
    assert ok is True
    warnings = drain_warnings()
    assert any(extra_key in w for w in warnings), (
        f"{event_type} did not warn on extra key {extra_key!r}; got {warnings!r}"
    )


# The four open-payload evidence carriers: ad-hoc keys are the point, not
# drift. Hard-coded for the same anti-tautology reason as the closed list.
_OPEN_TYPE_PAYLOADS = [
    ("progress", {"detail": "did a thing"}, "kind_specific_evidence"),
    ("gate_verdict", {"gate": "g2", "verdict": "sound", "vote": "2-of-3"}, "tally"),
    ("decision", {"summary": "s", "determination_id": "d-0123456789ab"}, "rationale"),
    ("error", {"pattern": "p"}, "tools_denied"),
]


@pytest.mark.parametrize("event_type,payload,extra_key", _OPEN_TYPE_PAYLOADS)
def test_open_payload_type_extra_key_is_not_flagged(
    proto, event_type, payload, extra_key
):
    """progress/gate_verdict/decision/error are open-payload evidence carriers.

    The live corpus holds ~230 undocumented-key occurrences across ~96
    distinct keys concentrated on these four event types, almost all
    legitimate one-off evidence. Warning on them would fire on most future
    writes to exactly the events people care about, training everyone to
    ignore the warning.
    """
    append_journal_event(
        proto,
        event_type=event_type,
        payload={**payload, extra_key: "unexpected"},
        workflow="refine",
        phase="compile",
    )
    assert drain_warnings() == [], (
        f"{event_type} must not warn on ad-hoc evidence key {extra_key!r}"
    )


def test_closed_and_open_types_cover_the_full_registry():
    """Every _VALID_EVENT_TYPES member is either closed-tested or open-exempt.

    Guards journaling-contract.md §3's "adding a new event type" checklist: a
    type added to the registry without being routed to either
    `_CLOSED_TYPE_PAYLOADS` (closed, key-set enforced above) or the real
    `_OPEN_PAYLOAD_TYPES` registry constant (deliberately open) would
    otherwise carry zero test coverage from this file, with nothing failing
    to say so. `_CLOSED_TYPE_PAYLOADS` stays hard-coded rather than derived
    from the registry -- deriving it would make this assertion vacuous.
    """
    closed_types = {event_type for event_type, _, _ in _CLOSED_TYPE_PAYLOADS}
    uncovered = _VALID_EVENT_TYPES - closed_types - _OPEN_PAYLOAD_TYPES
    assert not uncovered, (
        f"event type(s) {sorted(uncovered)} are neither in "
        "_CLOSED_TYPE_PAYLOADS above nor in the registry's _OPEN_PAYLOAD_TYPES "
        "-- add a case to one of them"
    )


# A ticket's open, claim, release and close each get a closed-payload row that
# names the ticket and the act's closed facts; the prose stays in the ticket file.
_TICKET_ROWS = [
    ("ticket_opened", {"ticket_id": "t-0123456789ab", "home": "bgp", "kind": "work",
                       "effort_id": "e-0123456789ab", "by": "gate_tally_writer"}),
    ("ticket_opened", {"ticket_id": "t-0123456789ab", "home": "plugin", "kind": "question",
                       "effort_id": None, "by": "withdrawal_writer", "reopened": True}),
    ("ticket_claimed", {"ticket_id": "t-0123456789ab", "home": "bgp"}),
    ("ticket_released", {"ticket_id": "t-0123456789ab", "home": "bgp", "by": "user",
                         "holder_session_id": "s", "record_id": "0123456789ab"}),
    ("ticket_closed", {"ticket_id": "t-0123456789ab", "home": "bgp", "word": "out_of_scope",
                       "by": "holder", "cites": ["d-0123456789ab", "research/findings.md"]}),
]


@pytest.mark.parametrize("event_type,payload", _TICKET_ROWS)
def test_a_ticket_row_with_its_documented_fields_writes_without_warning(
    proto, event_type, payload
):
    ok = append_journal_event(proto, event_type=event_type, payload=payload,
                              workflow=None, phase=None)
    assert ok is True
    assert drain_warnings() == []
    assert get_journal_entries(proto)[-1]["payload"] == payload


@pytest.mark.parametrize(
    "event_type,payload,field,value",
    [
        ("ticket_opened", _TICKET_ROWS[0][1], "kind", "chore"),
        ("ticket_opened", _TICKET_ROWS[0][1], "by", "model"),
        ("ticket_released", _TICKET_ROWS[3][1], "by", "session"),
        ("ticket_closed", _TICKET_ROWS[4][1], "word", "unspecified"),
        ("ticket_closed", _TICKET_ROWS[4][1], "by", "session"),
    ],
)
def test_a_ticket_row_value_outside_its_fixed_list_warns_and_is_written(
    proto, event_type, payload, field, value
):
    """A value drawn from a fixed list is closed, whoever picks it: a close word
    has no `unspecified` fallback, and a stray `by` is drift.
    """
    ok = append_journal_event(proto, event_type=event_type,
                              payload={**payload, field: value},
                              workflow=None, phase=None)
    assert ok is True
    warnings = drain_warnings()
    assert any(f"{event_type}.{field}={value!r}" in w and "closed" in w
               for w in warnings), warnings
    assert get_journal_entries(proto)[-1]["payload"][field] == value


def test_each_malformed_cites_element_is_nulled_and_the_list_is_kept(proto):
    """A heredoc, an over-cap string and a non-string are each written as null
    with a warning naming the element; the other elements, and the list's
    length, are kept as given.
    """
    good = ["d-0123456789ab", "research/findings.md"]
    cites = [good[0], "cat <<EOF\nx\nEOF", "p" * 1025, good[1], 7]
    ok = append_journal_event(
        proto, event_type="ticket_closed",
        payload={**_TICKET_ROWS[4][1], "cites": cites},
        workflow=None, phase=None,
    )
    assert ok is True
    warnings = drain_warnings()
    for index in (1, 2, 4):
        assert any(f"ticket_closed.cites[{index}]" in w and "null" in w
                   for w in warnings), (index, warnings)
    assert not any("cites[0]" in w or "cites[3]" in w for w in warnings), warnings
    assert get_journal_entries(proto)[-1]["payload"]["cites"] == [
        good[0], None, None, good[1], None,
    ]
    assert cites[1].startswith("cat"), "the caller's list is not rewritten"


def test_a_close_citing_nothing_writes_an_empty_list_without_warning(proto):
    ok = append_journal_event(
        proto, event_type="ticket_closed",
        payload={**_TICKET_ROWS[4][1], "word": "abandoned", "cites": []},
        workflow=None, phase=None,
    )
    assert ok is True
    assert drain_warnings() == []
    assert get_journal_entries(proto)[-1]["payload"]["cites"] == []


@pytest.mark.parametrize(
    "payload",
    [
        {"summary": "s", "determination_id": "d-0123456789ab"},
        {"summary": "s", "determination_id": "d-0123456789ab", "context": "c"},
    ],
)
def test_a_decision_row_is_a_summary_and_a_determination_id(proto, payload):
    """The pointer row: a one-line gist and the determination's id, `context`
    optional; with both required keys present it draws no warning.
    """
    ok = append_journal_event(proto, event_type="decision", payload=payload,
                              workflow="refine", phase="compile")
    assert ok is True
    assert drain_warnings() == []


@pytest.mark.parametrize(
    "payload",
    [
        {"summary": "s"},
        {"summary": "s", "context": "a free note, not a pointer"},
    ],
)
def test_a_decision_row_without_a_determination_id_is_warned_about(proto, payload):
    """Only a determination's writer writes `decision`, and it always names the id.

    A row without one is still written and the warning names the missing key.
    """
    ok = append_journal_event(proto, event_type="decision", payload=payload,
                              workflow="refine", phase="compile")
    assert ok is True
    assert any("determination_id" in w for w in drain_warnings())
    assert get_journal_entries(proto)[-1]["payload"]["summary"] == "s"


def test_nullable_required_field_does_not_warn(proto):
    """Contract §3 allows `resumed_from` to be null: presence, not truthiness."""
    append_journal_event(
        proto,
        event_type="session_start",
        payload={"resumed_from": None},
        workflow=None,
        phase=None,
    )
    assert drain_warnings() == [], "presence-satisfied required fields must not warn"


SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
RECORD_WORKFLOW_ERROR = str(SCRIPTS / "record/workflow-error.py")


def _run_workflow_error(tmp_path: Path, hook_payload: dict) -> list[dict]:
    """Drive record/workflow-error.py and return the journal entries it wrote."""
    proto = tmp_path / "protocol-testing" / "bgp"
    (proto / ".panther-ivy").mkdir(parents=True)
    # The flag is the payload session's own: a writer files by the flag its
    # session owns (journal map ticket 16), never by the workspace setting.
    session_id = "schema-test-1"
    (proto / ".panther-ivy" / "active-workflow").write_text(
        yaml.safe_dump(
            {
                "workflow": "refine",
                "phase": "compile",
                "started": "2026-01-01T00:00:00+00:00",
                "session_id": session_id,
            }
        )
    )
    env = os.environ.copy()
    env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
    env["IVY_WORKSPACE_ROOT"] = str(tmp_path)
    result = subprocess.run(
        [plugin_python(), RECORD_WORKFLOW_ERROR],
        input=json.dumps({"session_id": session_id, **hook_payload}),
        capture_output=True,
        text=True,
        timeout=10,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    journal = proto / ".panther-ivy" / "workflow-journal.yaml"
    return yaml.safe_load(journal.read_text()) if journal.exists() else []


def test_error_producer_keys_classification_as_pattern(tmp_path, posttooluse_seeds):
    """`error` entries key their classification as `pattern` per contract §3."""
    payload = posttooluse_seeds.payload("ivy_compile_fail")
    entries = _run_workflow_error(
        tmp_path,
        {"tool_name": payload["tool_name"],
         "tool_response": payload["tool_response"]},
    )
    errors = [e for e in entries if e["type"] == "error"]
    assert errors, "workflow-error.py wrote no error entry"
    payload = errors[0]["payload"]
    assert isinstance(payload.get("pattern"), str) and payload["pattern"], (
        f"error payload must key its classification as `pattern`; got {payload!r}"
    )
    assert "summary" not in payload, (
        "legacy `summary` key must not shadow the canonical `pattern`"
    )
