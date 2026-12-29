"""Closed vocabularies and free-text caps on the journal's write paths.

Journal map ticket 07 (2026-09-19): a value a hook or the engine COMPUTES is a
closed vocabulary; text a model or person authors is free, sits beside a closed
field, and is never the verdict. Before this, both registries validated key
PRESENCE only -- an upper-cased verdict or a renamed status was never noticed.

Three things are pinned here:

1. ``_EVENT_VALUE_ENUMS`` and ``_FREE_TEXT_LIMITS`` agree between the plugin's
   ``context.py`` and ivy-lsp's ``workflow_state.py`` (AST-parsed, like the
   event-type parity test: importing the engine module would drag in its
   dependency chain).
2. The ``verify_result`` sets are the outcome contract's own constants, pinned
   at runtime rather than imported -- the registries must stay literals for
   the parity parser.
3. ``append_journal_event`` warns AND writes on an out-of-vocabulary value
   (the missing-required-key policy), and truncates capped free text with a
   visible marker on a copy of the payload.
4. ``_FIELD_SHAPES`` (journal map ticket 15, from 04): a path-shaped field --
   ``gate_dispatched.artifact`` -- that holds a newline or exceeds its cap is
   moved into a warning and written as ``None``; the table agrees across the
   two surfaces like the other two.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

from tests import _parity

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.hook_utils.io import drain_warnings  # noqa: E402
from lib.outcome_contract import REASONS_BY_STATUS, STATUSES  # noqa: E402
from lib.workflow_state.context import (  # noqa: E402
    _EVENT_PAYLOAD_SCHEMA,
    _EVENT_VALUE_ENUMS,
    _FIELD_SHAPES,
    _FREE_TEXT_LIMITS,
    _TRUNCATION_MARKER,
    _VALID_EVENT_TYPES,
)
from lib.workflow_state.journal import append_journal_event, get_journal_entries  # noqa: E402

PLUGIN_HOOK = PLUGIN_ROOT / "hooks" / "scripts" / "lib" / "workflow_state" / "context.py"
IVY_LSP_TOOL = "ivy_lsp/mcp/tools/workflow_state.py"


# ----------------------------------------------------------------- parity


def _literal_value(node: ast.AST):
    """Evaluate the small literal grammar the two tables are written in."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Dict):
        return {
            _literal_value(k): _literal_value(v)
            for k, v in zip(node.keys, node.values)
        }
    if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "frozenset":
        assert len(node.args) == 1 and isinstance(node.args[0], ast.Set), ast.dump(node)
        return frozenset(_literal_value(e) for e in node.args[0].elts)
    raise AssertionError(f"not a table literal: {ast.dump(node)[:80]}")


def _parse_table(py_file: Path, var_name: str):
    tree = ast.parse(py_file.read_text())
    for node in ast.walk(tree):
        target = None
        if isinstance(node, ast.AnnAssign):
            target, value = node.target, node.value
        elif isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        if isinstance(target, ast.Name) and target.id == var_name and value is not None:
            return _literal_value(value)
    raise AssertionError(f"{var_name} not found as a literal in {py_file}")


@pytest.fixture(scope="module")
def ivy_lsp_present() -> Path:
    return _parity.require_engine(IVY_LSP_TOOL)


def test_value_enum_tables_agree_across_surfaces(ivy_lsp_present: Path) -> None:
    """A vocabulary enforced on one write path and not the other is a drift
    signal that fires only where it happens to be checked.
    """
    assert _parse_table(PLUGIN_HOOK, "_EVENT_VALUE_ENUMS") == _parse_table(
        ivy_lsp_present, "_EVENT_VALUE_ENUMS"
    )


def test_free_text_limits_agree_across_surfaces(ivy_lsp_present: Path) -> None:
    assert _parse_table(PLUGIN_HOOK, "_FREE_TEXT_LIMITS") == _parse_table(
        ivy_lsp_present, "_FREE_TEXT_LIMITS"
    )


def test_field_shape_tables_agree_across_surfaces(ivy_lsp_present: Path) -> None:
    """Journal map ticket 15: a path-shape rule enforced on one write path and
    not the other would let a heredoc in by whichever door forgot it.
    """
    assert _parse_table(PLUGIN_HOOK, "_FIELD_SHAPES") == _parse_table(
        ivy_lsp_present, "_FIELD_SHAPES"
    )


def test_plugin_table_literal_matches_the_imported_module() -> None:
    """The parser reads what the module actually exports (no drift between
    the literal the parity test sees and the object the write path uses).
    """
    assert _parse_table(PLUGIN_HOOK, "_EVENT_VALUE_ENUMS") == _EVENT_VALUE_ENUMS
    assert _parse_table(PLUGIN_HOOK, "_FREE_TEXT_LIMITS") == _FREE_TEXT_LIMITS
    assert _parse_table(PLUGIN_HOOK, "_FIELD_SHAPES") == _FIELD_SHAPES


def test_every_enum_field_is_a_documented_field_of_a_registered_type() -> None:
    for event_type, fields in _EVENT_VALUE_ENUMS.items():
        assert event_type in _VALID_EVENT_TYPES, event_type
        schema = _EVENT_PAYLOAD_SCHEMA[event_type]
        documented = set(schema["required"]) | set(schema["optional"])
        assert set(fields) <= documented, (event_type, set(fields) - documented)


def test_every_capped_or_shaped_field_is_a_documented_field_of_a_registered_type() -> None:
    """A cap or a shape on a field the schema does not document would never
    fire: the extra-key check warns and the value loop never sees the key.
    """
    for table in (_FREE_TEXT_LIMITS, _FIELD_SHAPES):
        for event_type, fields in table.items():
            assert event_type in _VALID_EVENT_TYPES, event_type
            schema = _EVENT_PAYLOAD_SCHEMA[event_type]
            documented = set(schema["required"]) | set(schema["optional"])
            assert set(fields) <= documented, (event_type, set(fields) - documented)


def test_gate_dispatched_methodology_is_closed_to_the_three_methodologies() -> None:
    """04's ruling 4: `methodology` stays, closed; a writer with no value
    omits the key rather than writing null.
    """
    assert _EVENT_VALUE_ENUMS["gate_dispatched"]["methodology"] == {"nct", "nact", "nsct"}
    assert _FIELD_SHAPES["gate_dispatched"] == {"artifact": 1024}
    assert _FREE_TEXT_LIMITS["gate_dispatched"] == {"observed_action": 500}


def test_verify_result_vocabularies_are_the_outcome_contracts() -> None:
    """Pinned rather than imported: the registry stays a literal so the
    cross-repo parity parser can read it.
    """
    assert _EVENT_VALUE_ENUMS["verify_result"]["status"] == STATUSES
    expected_reasons = frozenset().union(*REASONS_BY_STATUS.values())
    assert _EVENT_VALUE_ENUMS["verify_result"]["reason"] == expected_reasons


def test_turn_end_reason_is_exactly_the_two_members_the_hook_can_know() -> None:
    """Ticket 07 ruling 1: the Stop hook computes one of two values.

    Keyed `turn_end` since ticket 13 (2026-09-21) renamed the row.
    """
    assert _EVENT_VALUE_ENUMS["turn_end"]["reason"] == {"clean_stop", "stale_workflow"}
    assert "session_end" not in _EVENT_VALUE_ENUMS


def test_workflow_ended_outcomes_are_the_four_plus_the_fallback() -> None:
    """Ticket 01 ruling 3 + 4: one outcome per actor that clears, and
    ``unspecified`` as the warn-and-write fallback, never a choice.
    """
    assert _EVENT_VALUE_ENUMS["workflow_ended"]["outcome"] == {
        "completed", "abandoned", "expired", "superseded", "unspecified",
    }


# -------------------------------------------------------------- behaviour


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


@pytest.mark.parametrize(
    "event_type,payload,field",
    [
        ("turn_end", {"reason": "banana"}, "reason"),
        ("gate_verdict", {"gate": "g2", "verdict": "SOUND", "vote": "2-of-3"}, "verdict"),
        ("verify_result", {"status": "SUCCESS", "isolate": "i"}, "status"),
        # PROJECT.md's word for "no verification recorded", never a run's status.
        ("verify_result", {"status": "NOT_RUN", "isolate": "i"}, "status"),
        # A retired reason: the outcome contract no longer lists it, so a new
        # row carrying it is flagged, while archived rows are never re-checked.
        ("verify_result", {"status": "ERROR", "reason": "compile_error", "isolate": "i"}, "reason"),
        (
            "workflow_ended",
            {"outcome": "wedged", "workflow": "refine", "last_phase": "compile"},
            "outcome",
        ),
        (
            "gate_dispatched",
            {"gate": "g2", "trigger": "t", "artifact": "a.ivy", "methodology": "banana"},
            "methodology",
        ),
    ],
)
def test_out_of_vocabulary_value_warns_and_still_writes(proto, event_type, payload, field):
    """The missing-required-key policy, applied to values: a drifted value is
    flagged, never dropped. The upper-case ``SOUND`` is the real historical
    case -- eight archived rows carry it from the orchestrator's fallback
    path, while the hook writer lower-cases.
    """
    ok = append_journal_event(proto, event_type=event_type, payload=payload,
                              workflow="refine", phase="compile")
    assert ok is True
    warnings = drain_warnings()
    assert any(f"{event_type}.{field}=" in w and "closed vocabulary" in w for w in warnings), warnings
    written = get_journal_entries(proto)
    assert written[-1]["payload"][field] == payload[field], "the value is written as given"


def test_a_member_value_does_not_warn(proto):
    append_journal_event(proto, event_type="gate_verdict",
                         payload={"gate": "g2", "verdict": "sound", "vote": "2-of-3"},
                         workflow="refine", phase="compile")
    assert drain_warnings() == []


def test_detail_over_the_cap_is_truncated_with_a_marker(proto):
    """Ticket 07 ruling 3: truncate, never drop -- the observability ledger's
    hard 1 KB row drop has already lost 42 rows.
    """
    limit = _FREE_TEXT_LIMITS["workflow_ended"]["detail"]
    long_detail = "x" * (limit + 250)
    payload = {"outcome": "abandoned", "workflow": "refine", "last_phase": "compile",
               "detail": long_detail}
    append_journal_event(proto, event_type="workflow_ended", payload=payload,
                         workflow="refine", phase="compile")
    written = get_journal_entries(proto)[-1]["payload"]["detail"]
    assert len(written) == limit
    assert written.endswith(_TRUNCATION_MARKER)
    assert payload["detail"] == long_detail, "the caller's dict is not rewritten"


def test_detail_within_the_cap_is_kept_verbatim(proto):
    payload = {"outcome": "abandoned", "workflow": "refine", "last_phase": "compile",
               "detail": "the user chose to stop"}
    append_journal_event(proto, event_type="workflow_ended", payload=payload,
                         workflow="refine", phase="compile")
    assert get_journal_entries(proto)[-1]["payload"]["detail"] == "the user chose to stop"


def test_a_heredoc_artifact_is_nulled_with_a_warning(proto):
    """Ticket 15 (from 04's rulings 1-2): `gate_dispatched.artifact` is a path
    to the one thing the gate judged, never free text. A heredoc -- the shape
    five archived G0b rows carry -- is moved into a warning and the row is
    written with `artifact: None`, so the gate is still recorded.
    """
    payload = {"gate": "g0b", "trigger": "t", "artifact": "cat <<'EOF' > x.py\nprint(1)\nEOF"}
    ok = append_journal_event(proto, event_type="gate_dispatched", payload=payload,
                              workflow="refine", phase="compile")
    assert ok is True
    warnings = drain_warnings()
    assert any("gate_dispatched.artifact is not path-shaped" in w and "null" in w
               for w in warnings), warnings
    written = get_journal_entries(proto)[-1]["payload"]
    assert written["artifact"] is None
    assert written["gate"] == "g0b"
    assert "\n" in payload["artifact"], "the caller's dict is not rewritten"


def test_an_artifact_at_the_cap_is_kept_and_one_over_is_nulled(proto):
    limit = _FIELD_SHAPES["gate_dispatched"]["artifact"]
    append_journal_event(proto, event_type="gate_dispatched",
                         payload={"gate": "g2", "trigger": "t", "artifact": "p" * limit},
                         workflow="refine", phase="compile")
    assert drain_warnings() == []
    assert get_journal_entries(proto)[-1]["payload"]["artifact"] == "p" * limit

    append_journal_event(proto, event_type="gate_dispatched",
                         payload={"gate": "g2", "trigger": "t", "artifact": "p" * (limit + 1)},
                         workflow="refine", phase="compile")
    assert any("over the" in w for w in drain_warnings())
    assert get_journal_entries(proto)[-1]["payload"]["artifact"] is None


def test_a_null_or_non_string_artifact_passes_the_shape_check_untouched(proto):
    """`None` is the ruled value for a gate with no single file (g5 without an
    output_dir, g7/g8 without a component, g0b without a plan file); the
    shape rule is about strings that are not paths, not about absence.
    """
    append_journal_event(proto, event_type="gate_dispatched",
                         payload={"gate": "g5", "trigger": "t", "artifact": None},
                         workflow="experiment", phase="iut")
    assert drain_warnings() == []
    assert get_journal_entries(proto)[-1]["payload"]["artifact"] is None


def test_observed_action_over_the_cap_is_truncated(proto):
    """04's ruling 3: a G0b action rides beside the artifact as free text,
    capped at 500 with the marker, and is a documented key.
    """
    limit = _FREE_TEXT_LIMITS["gate_dispatched"]["observed_action"]
    payload = {"gate": "g0b", "trigger": "t", "artifact": "/plans/p.md",
               "observed_action": "echo " + "x" * (limit + 100)}
    append_journal_event(proto, event_type="gate_dispatched", payload=payload,
                         workflow="refine", phase="compile")
    assert drain_warnings() == []
    written = get_journal_entries(proto)[-1]["payload"]
    assert written["artifact"] == "/plans/p.md"
    assert len(written["observed_action"]) == limit
    assert written["observed_action"].endswith(_TRUNCATION_MARKER)


def test_context_switch_is_no_longer_a_registered_type(proto):
    """Ticket 07 ruling 6: retired -- no writer since 2026-04-28. Its archived
    rows stay readable; the registry is consulted only on the write path.
    """
    assert "context_switch" not in _VALID_EVENT_TYPES
    ok = append_journal_event(proto, event_type="context_switch",
                              payload={"detection": "d", "mode": "m"},
                              workflow=None, phase=None)
    assert ok is False
    assert any("unknown event_type 'context_switch'" in w for w in drain_warnings())


@pytest.mark.parametrize("retired,payload", [
    ("pending_dispatch", {"target_workflow": "refine", "detail": "d"}),
    ("workflow_resumed", {"workflow": "refine", "phase_after_resume": "0",
                          "source_pending_dispatch_event_id": "0123456789ab"}),
])
def test_the_retired_hand_off_pair_is_refused(proto, retired, payload):
    """Nothing is instructed to write the pair, so the write is refused.

    After a SOUND plan gate the orchestrator dispatches in the same turn, so
    no hand-off waits for a later turn and no consume-marker pairs with one.
    """
    ok = append_journal_event(proto, event_type=retired, payload=payload,
                              workflow="build", phase="0")
    assert ok is False
    assert any(f"unknown event_type '{retired}'" in w for w in drain_warnings())
    assert get_journal_entries(proto) == []
