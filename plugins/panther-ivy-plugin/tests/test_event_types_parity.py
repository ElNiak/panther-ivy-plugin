"""Cross-source parity test for journal event types.

The plugin's `journaling-contract.md` §3 declares the closed list of valid
``event_type`` values for the workflow journal. Three places must agree:

  1. ``hooks/scripts/lib/workflow_state/context.py::_VALID_EVENT_TYPES`` (the
     hook-side validator that rejects unknown types in
     ``append_journal_event``).
  2. ``ivy-lsp/ivy_lsp/mcp/tools/workflow_state.py::_VALID_EVENT_TYPES``
     (the MCP-tool-side validator that rejects unknown types in
     ``ivy_workflow_state(action="append_journal", ...)``).
  3. The §3 markdown table in
     ``.claude/rules/journaling-contract.md`` (the canonical doc).

If they drift, the validator silently rejects (returns False) without
surfacing a contract gap. Drift was caught only by audit review until
this test landed.

This is the spot-check verification mandated by the harness audit
(finding H15) and the L9 fix in PR2.

The ivy-lsp surface is read as source from the checkout ``tests/_parity.py``
finds. Without one the engine-side tests fail, unless ``IVY_LSP_ABSENT=1``
states the absence.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from tests import _parity

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_HOOK = PLUGIN_ROOT / "hooks" / "scripts" / "lib" / "workflow_state" / "context.py"
# The §3 event registry moved to journaling-writers.md in the 2026-09-09 audience
# split; journaling-contract.md keeps only the four orchestrator-owned types.
CONTRACT_MD = PLUGIN_ROOT / ".claude" / "rules" / "journaling-writers.md"
IVY_LSP_TOOL = "ivy_lsp/mcp/tools/workflow_state.py"


def _parse_event_set(py_file: Path, var_name: str = "_VALID_EVENT_TYPES") -> set[str]:
    """Extract the literal frozenset assigned to ``var_name``.

    Defaults to ``_VALID_EVENT_TYPES``; also used for ``_OPEN_PAYLOAD_TYPES``
    parity below, rather than duplicating this walk for a second literal.

    Uses ast so we don't have to import the module (which would pull in
    its dependency chain). Handles both ``frozenset({...})`` and
    ``frozenset({...,})`` syntaxes.
    """
    tree = ast.parse(py_file.read_text())
    for node in ast.walk(tree):
        # Both forms, because the constants this reads are spelled both ways:
        # `_VALID_EVENT_TYPES = frozenset({...})` is a plain Assign, while
        # `_KNOWN_WORKFLOWS: frozenset[str] = frozenset({...})` is an AnnAssign.
        # Handling only Assign made the helper raise "not found" on an annotated
        # constant that is plainly there -- a failure that reads like drift.
        if isinstance(node, ast.AnnAssign):
            target = node.target
        elif isinstance(node, ast.Assign):
            if len(node.targets) != 1:
                continue
            target = node.targets[0]
        else:
            continue
        if not isinstance(target, ast.Name) or target.id != var_name:
            continue
        # Expect frozenset({...}). Walk into the call's argument.
        if not isinstance(node.value, ast.Call):
            continue
        if not (isinstance(node.value.func, ast.Name) and node.value.func.id == "frozenset"):
            continue
        if not node.value.args:
            continue
        arg = node.value.args[0]
        if isinstance(arg, ast.Set):
            return {
                str(elt.value)
                for elt in arg.elts
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
            }
    raise AssertionError(f"{var_name} not found in {py_file}")


# Matches the §3 table rows. The first column is wrapped in backticks
# (`event_type` or `event_type{kind: foo}`); we extract the bare type.
_TABLE_ROW_RE = re.compile(
    r"^\|\s*`(?P<event>[a-z_]+)(?:\{[^}]*\})?`\s*\|", re.MULTILINE
)


def _parse_contract_event_set(md_file: Path) -> set[str]:
    """Extract event types from the §3 markdown table.

    Handles parameterized rows like ``progress{kind: fix_attempt}`` by
    keeping only the bare ``event_type`` part.
    """
    text = md_file.read_text()
    return {m.group("event") for m in _TABLE_ROW_RE.finditer(text)}


@pytest.fixture(scope="module")
def plugin_set() -> set[str]:
    return _parse_event_set(PLUGIN_HOOK)


@pytest.fixture(scope="module")
def contract_set() -> set[str]:
    return _parse_contract_event_set(CONTRACT_MD)


@pytest.fixture(scope="module")
def ivy_lsp_set() -> set[str]:
    return _parse_event_set(_parity.require_engine(IVY_LSP_TOOL))


def test_plugin_and_ivy_lsp_event_sets_agree(
    plugin_set: set[str], ivy_lsp_set: set[str]
) -> None:
    """Both validators must accept the same closed list of event types.

    A divergence means appends valid on one side will be silently
    rejected on the other (per ``journaling-contract.md §9``).
    """
    only_plugin = plugin_set - ivy_lsp_set
    only_ivy_lsp = ivy_lsp_set - plugin_set
    assert not only_plugin and not only_ivy_lsp, (
        f"Drift between plugin and ivy-lsp _VALID_EVENT_TYPES.\n"
        f"  Only in plugin: {sorted(only_plugin)}\n"
        f"  Only in ivy-lsp: {sorted(only_ivy_lsp)}"
    )


def test_validators_match_contract_table(
    plugin_set: set[str], contract_set: set[str]
) -> None:
    """Both validators must accept exactly the event types the contract documents."""
    only_validator = plugin_set - contract_set
    only_contract = contract_set - plugin_set
    assert not only_validator and not only_contract, (
        f"Drift between plugin _VALID_EVENT_TYPES and journaling-contract.md §3.\n"
        f"  Only in validator: {sorted(only_validator)}\n"
        f"  Only in contract:  {sorted(only_contract)}"
    )


@pytest.mark.parametrize("retired", ["pending_dispatch", "workflow_resumed"])
def test_the_retired_hand_off_pair_is_on_no_surface(
    retired: str, plugin_set: set[str], ivy_lsp_set: set[str], contract_set: set[str]
) -> None:
    """The pair retires from both validators and the contract table together.

    Nothing is instructed to write either type: after a SOUND plan gate the
    orchestrator dispatches in the same turn. A surface that kept one would
    accept a write no reader consumes.
    """
    assert retired not in plugin_set
    assert retired not in ivy_lsp_set
    assert retired not in contract_set


# --- Open-payload-types parity (extra-key guard exemption set) ---


@pytest.fixture(scope="module")
def plugin_open_payload_types() -> set[str]:
    return _parse_event_set(PLUGIN_HOOK, "_OPEN_PAYLOAD_TYPES")


@pytest.fixture(scope="module")
def ivy_lsp_open_payload_types() -> set[str]:
    return _parse_event_set(
        _parity.require_engine(IVY_LSP_TOOL), "_OPEN_PAYLOAD_TYPES"
    )


def test_plugin_and_ivy_lsp_open_payload_types_agree(
    plugin_open_payload_types: set[str], ivy_lsp_open_payload_types: set[str]
) -> None:
    """Both surfaces must exempt the same open-payload event types.

    A divergence means an extra key on progress/gate_verdict/decision/error
    would be silently accepted on one surface but flagged as drift on the
    other, defeating the exemption's purpose wherever it is still enforced.
    """
    only_plugin = plugin_open_payload_types - ivy_lsp_open_payload_types
    only_ivy_lsp = ivy_lsp_open_payload_types - plugin_open_payload_types
    assert not only_plugin and not only_ivy_lsp, (
        f"Drift between plugin and ivy-lsp _OPEN_PAYLOAD_TYPES.\n"
        f"  Only in plugin: {sorted(only_plugin)}\n"
        f"  Only in ivy-lsp: {sorted(only_ivy_lsp)}"
    )


def test_open_payload_types_are_subset_of_valid_event_types(
    plugin_set: set[str], plugin_open_payload_types: set[str]
) -> None:
    """_OPEN_PAYLOAD_TYPES must only ever name real, registered event types."""
    assert plugin_open_payload_types <= plugin_set


def test_open_payload_types_are_exactly_the_four_evidence_carriers(
    plugin_open_payload_types: set[str],
) -> None:
    """Pins the specific 4-type decision so a future edit is deliberate.

    Regression guard for the Task 4 plan amendment (2026-09-01):
    warn-on-every-extra-key was measured against the live 826-entry journal
    and found to fire on ~230 occurrences across ~96 distinct keys, almost
    all legitimate ad-hoc evidence concentrated on these four event types.
    """
    assert plugin_open_payload_types == {
        "progress",
        "gate_verdict",
        "decision",
        "error",
    }


# --- Payload-shape parity (contract §3 required-fields column) ---

_ROW_RE = re.compile(
    r"^\|\s*`(?P<event>[a-z_]+)(?:\{[^}]*\})?`\s*\|(?P<required>[^|]*)\|",
    re.MULTILINE,
)
_FIELD_RE = re.compile(r"`(?P<field>[a-z_]+)`")


def _parse_contract_required_fields(md_file: Path) -> dict[str, set[str]]:
    """Map event type -> required field names from the §3 table's 2nd column.

    Only the FIRST backticked token of each comma-separated clause is taken:
    the field name leads its clause, and later backticks are type or enum
    annotation (`verdict` (str: `sound`/`unsound`/`abstain`)). Harvesting every
    backtick would let an enum value masquerade as a documented field and mask
    a genuinely undocumented required field.

    Parameterized rows (`progress{kind: fix_attempt}`) collapse onto the bare
    event type, so their kind-specific fields are unioned in.
    """
    out: dict[str, set[str]] = {}
    for m in _ROW_RE.finditer(md_file.read_text()):
        fields = set()
        for clause in m.group("required").split(","):
            first = _FIELD_RE.search(clause)
            if first:
                fields.add(first.group("field"))
        out.setdefault(m.group("event"), set()).update(fields)
    return out


def _parse_schema_required(py_file: Path) -> dict[str, set[str]]:
    """Extract required-field tuples from the _EVENT_PAYLOAD_SCHEMA literal."""
    tree = ast.parse(py_file.read_text())
    for node in ast.walk(tree):
        if not isinstance(node, ast.AnnAssign) and not isinstance(node, ast.Assign):
            continue
        target = node.target if isinstance(node, ast.AnnAssign) else node.targets[0]
        if not (isinstance(target, ast.Name) and target.id == "_EVENT_PAYLOAD_SCHEMA"):
            continue
        assert isinstance(node.value, ast.Dict)
        out: dict[str, set[str]] = {}
        for k, v in zip(node.value.keys, node.value.values):
            assert isinstance(k, ast.Constant) and isinstance(v, ast.Dict)
            for sk, sv in zip(v.keys, v.values):
                if isinstance(sk, ast.Constant) and sk.value == "required":
                    assert isinstance(sv, ast.Tuple)
                    out[str(k.value)] = {
                        str(e.value) for e in sv.elts if isinstance(e, ast.Constant)
                    }
        return out
    raise AssertionError(f"_EVENT_PAYLOAD_SCHEMA not found in {py_file}")


def test_schema_required_fields_match_contract_table() -> None:
    """Registry required-fields and §3's required column must match EXACTLY.

    Subset-only checking cannot catch a field §3 marks required that the
    registry leaves optional — the exact drift that occurred during this
    plan's own execution (`pending_dispatch.reason`).

    `progress` is exempt: §3 declares it as `detail` OR `kind`, a disjunction
    the registry deliberately does not machine-check.
    """
    schema = _parse_schema_required(PLUGIN_HOOK)
    contract = _parse_contract_required_fields(CONTRACT_MD)
    mismatches = []
    for event, required in sorted(schema.items()):
        if event == "progress":
            continue
        documented = contract.get(event, set())
        if required != documented:
            mismatches.append(
                f"  {event}: registry requires {sorted(required)}, "
                f"§3 documents {sorted(documented)} "
                f"(registry-only: {sorted(required - documented)}, "
                f"§3-only: {sorted(documented - required)})"
            )
    assert not mismatches, "Registry/contract §3 drift:\n" + "\n".join(mismatches)


def test_contract_parser_ignores_enum_values_in_required_cells() -> None:
    """`gate_verdict`'s required cell embeds enum values in backticks.

    Its real required fields are gate/verdict/vote; sound/unsound/abstain are
    values of `verdict`, not fields. A parser that harvests every backtick
    would over-accept and mask an undocumented required field.
    """
    contract = _parse_contract_required_fields(CONTRACT_MD)
    assert contract["gate_verdict"] == {"gate", "verdict", "vote"}, contract["gate_verdict"]
    assert contract["gate_dispatched"] == {"gate", "trigger", "artifact"}, contract["gate_dispatched"]


# --- Full payload-schema parity (required AND optional, both repos) ---


def _parse_full_event_schema(py_file: Path) -> dict[str, dict[str, frozenset[str]]]:
    """Extract the full ``_EVENT_PAYLOAD_SCHEMA`` literal: required AND optional.

    Companion to ``_parse_schema_required``, which only harvests the
    required-field tuples for the contract-table cross-check. This variant
    captures both dimensions of the registry, for the repo-to-repo parity
    check below, where both must agree exactly.
    """
    tree = ast.parse(py_file.read_text())
    for node in ast.walk(tree):
        if not isinstance(node, ast.AnnAssign) and not isinstance(node, ast.Assign):
            continue
        target = node.target if isinstance(node, ast.AnnAssign) else node.targets[0]
        if not (isinstance(target, ast.Name) and target.id == "_EVENT_PAYLOAD_SCHEMA"):
            continue
        assert isinstance(node.value, ast.Dict)
        out: dict[str, dict[str, frozenset[str]]] = {}
        for k, v in zip(node.value.keys, node.value.values):
            assert isinstance(k, ast.Constant) and isinstance(v, ast.Dict)
            event_schema: dict[str, frozenset[str]] = {}
            for sk, sv in zip(v.keys, v.values):
                assert isinstance(sk, ast.Constant) and isinstance(sv, ast.Tuple)
                event_schema[str(sk.value)] = frozenset(
                    str(e.value) for e in sv.elts if isinstance(e, ast.Constant)
                )
            out[str(k.value)] = event_schema
        return out
    raise AssertionError(f"_EVENT_PAYLOAD_SCHEMA not found in {py_file}")


@pytest.fixture(scope="module")
def plugin_full_schema() -> dict[str, dict[str, frozenset[str]]]:
    return _parse_full_event_schema(PLUGIN_HOOK)


@pytest.fixture(scope="module")
def ivy_lsp_full_schema() -> dict[str, dict[str, frozenset[str]]]:
    return _parse_full_event_schema(_parity.require_engine(IVY_LSP_TOOL))


def test_full_payload_schema_matches_across_repos(
    plugin_full_schema: dict[str, dict[str, frozenset[str]]],
    ivy_lsp_full_schema: dict[str, dict[str, frozenset[str]]],
) -> None:
    """``_EVENT_PAYLOAD_SCHEMA`` must be IDENTICAL between plugin and ivy-lsp.

    Equality of the whole parsed structure, not a per-event subset check:
    a subset assertion is structurally blind to one direction, which is
    exactly how ``pending_dispatch.reason`` drifted during Phase 1 -- it
    existed in one registry and a subset-only comparison never noticed the
    other lacked it. Comparing the two dicts in one ``==`` catches a
    missing/extra event key AND a missing/extra required-or-optional field
    on either side.
    """
    assert plugin_full_schema == ivy_lsp_full_schema, (
        "Drift between plugin and ivy-lsp _EVENT_PAYLOAD_SCHEMA.\n"
        f"  Only in plugin:  {sorted(set(plugin_full_schema) - set(ivy_lsp_full_schema))}\n"
        f"  Only in ivy-lsp: {sorted(set(ivy_lsp_full_schema) - set(plugin_full_schema))}\n"
        f"  Plugin:  {plugin_full_schema}\n"
        f"  ivy-lsp: {ivy_lsp_full_schema}"
    )


# --- Journal entry envelope parity (event_id introduction) ---

_EXPECTED_ENVELOPE = {
    "ts",
    "type",
    "workflow",
    "phase",
    "payload",
    "event_id",
    "session_id",  # journal map ticket 02 -> 14 (2026-09-21): the sixth key
}


def _entry_keys_from_source(py_file: Path, marker: str) -> set[str]:
    """Extract the dict-literal keys of the journal entry built in a source file."""
    tree = ast.parse(py_file.read_text())
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        keys = {k.value for k in node.keys if isinstance(k, ast.Constant)}
        if marker in keys:
            return keys
    raise AssertionError(f"no journal entry dict literal found in {py_file}")


def test_entry_envelope_matches_across_repos():
    """Both writers must emit the same entry keys, event_id included.

    Equality, not subset: a subset assertion is blind in one direction,
    which is exactly how ``pending_dispatch.reason`` drifted during Phase 1.
    """
    engine_tool = _parity.require_engine(IVY_LSP_TOOL)
    plugin_schema = PLUGIN_HOOK.parent / "schema.py"
    assert _entry_keys_from_source(plugin_schema, "event_id") == _EXPECTED_ENVELOPE
    assert _entry_keys_from_source(engine_tool, "event_id") == _EXPECTED_ENVELOPE
    # The engine has a second envelope writer, ivy_verify's verify_result rows
    # (verify_journal.py); it must carry the same six keys.
    assert (
        _entry_keys_from_source(engine_tool.parent / "verify_journal.py", "event_id")
        == _EXPECTED_ENVELOPE
    )


_ENVELOPE_MARKERS = {"ts", "type", "payload", "event_id"}


def _all_entry_literals(py_file: Path, marker: str) -> list[set[str]]:
    """Every journal-envelope dict literal in ``py_file``.

    An envelope is recognised by carrying ALL of ``_ENVELOPE_MARKERS``: the
    tool *responses* also carry an ``event_id`` key since ticket 14 (so a
    reader can find the row), and matching on ``marker`` alone would mistake
    a response dict for an envelope.
    """
    del marker  # kept for call-site symmetry with _entry_keys_from_source
    tree = ast.parse(py_file.read_text())
    found: list[set[str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        keys = {k.value for k in node.keys if isinstance(k, ast.Constant)}
        if _ENVELOPE_MARKERS <= keys:
            found.append(keys)
    return found


def test_every_engine_envelope_literal_carries_session_id():
    """The engine builds its envelope in FOUR places (append, set's
    phase_transition, the shared workflow_ended builder, verify_result); a
    key added to one and not the others is exactly the drift 02 ruled against.
    """
    engine_tool = _parity.require_engine(IVY_LSP_TOOL)
    literals = _all_entry_literals(engine_tool, "event_id") + _all_entry_literals(
        engine_tool.parent / "verify_journal.py", "event_id"
    )
    assert len(literals) >= 4, "expected the four engine envelope literals"
    assert all(keys == _EXPECTED_ENVELOPE for keys in literals), literals


# --- verify_result / iut_result event types (Task 3) ---


def test_new_result_types_present_in_both_registries():
    """``verify_result`` and ``iut_result`` must exist in both registries.

    PROJECT.md's ``last_verify``/``last_iut_run`` fields need a real event
    source -- ``gate_verdict`` only ever carries adversarial-gate outcomes
    (``sound``/``unsound``/``abstain``), never a PASS/FAIL verify result or
    an IUT verdict. This is the registry half of that fix; the renderer
    half is covered by ``tests/test_render_project_md.py``.
    """
    for path in (PLUGIN_HOOK, _parity.require_engine(IVY_LSP_TOOL)):
        assert {"verify_result", "iut_result"} <= _parse_event_set(path)


# --- Known-workflows parity (the active-workflow `set` validator) -----------


@pytest.fixture(scope="module")
def plugin_known_workflows() -> set[str]:
    return _parse_event_set(PLUGIN_HOOK, "_KNOWN_WORKFLOWS")


@pytest.fixture(scope="module")
def ivy_lsp_known_workflows() -> set[str]:
    return _parse_event_set(_parity.require_engine(IVY_LSP_TOOL), "_KNOWN_WORKFLOWS")


def test_known_workflows_agree_across_repos(
    plugin_known_workflows: set[str], ivy_lsp_known_workflows: set[str]
) -> None:
    """Both surfaces must recognise the same workflow names.

    The two halves are not symmetric in reach, which is the point. The
    plugin's ``set_active_workflow`` has **no production caller** -- grepped
    2026-09-10: only this test suite and the package's own ``__init__``. The
    production writer of ``.panther-ivy/active-workflow`` is the MCP tool
    ``ivy_workflow_state(action="set")`` in ivy-lsp, a separate process that
    cannot import the plugin's copy. So a validation added only to the plugin
    side runs nowhere, and this test exists to keep the copy that *does* run
    from drifting away from the one that documents the intent.

    An unrecognised name is warned about, never rejected: it may belong to a
    workflow being added, and refusing the write would leave the caller with no
    active workflow at all. The cost of the drift is real but quiet --
    ``render-project-md.py`` checks the name against ``VALID_MODES`` and rolls
    PROJECT.md to ``mode: idle``, so warm-resume stops offering to resume a
    workflow that is genuinely outstanding.
    """
    only_plugin = plugin_known_workflows - ivy_lsp_known_workflows
    only_ivy_lsp = ivy_lsp_known_workflows - plugin_known_workflows
    assert not only_plugin and not only_ivy_lsp, (
        f"Drift between plugin and ivy-lsp _KNOWN_WORKFLOWS.\n"
        f"  Only in plugin: {sorted(only_plugin)}\n"
        f"  Only in ivy-lsp: {sorted(only_ivy_lsp)}"
    )


def test_known_workflows_are_the_six_canonical_names(
    plugin_known_workflows: set[str],
) -> None:
    """Pins the set so adding a seventh workflow is a deliberate edit.

    Five are the workflows a user's intent can reach (``build``, ``refine``,
    ``experiment``, ``review``, ``triage``). ``meta`` is reserved for plugin
    maintenance and is not routed. ``project_md_state.VALID_MODES`` is this
    set plus ``idle``, which ``tests/test_warm_resume.py`` pins.
    """
    assert plugin_known_workflows == {
        "build",
        "refine",
        "experiment",
        "review",
        "triage",
        "meta",
    }
