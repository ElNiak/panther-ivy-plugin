"""Unit tests for the shared SubagentStart agent-identity resolver.

``lib.hook_utils.agent_identity.classify`` is the single resolver behind
both ``record/agent-dispatch.py`` and ``journaling/contract-inject.py``
(the subprocess-driven behaviour of each is covered by
``tests/test_agent_dispatch_hook.py`` and
``tests/test_contract_inject_hook.py`` respectively). This file tests
``classify`` directly, in-process, covering every ``kind`` it can return.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

from tests._module_table import drop_modules

pytestmark = pytest.mark.unit

_HOOK_SCRIPTS_DIR = str(Path(__file__).resolve().parent.parent / "hooks" / "scripts")


@pytest.fixture(autouse=True)
def _patch_sys_path():
    """Temporarily add hooks/scripts/ to sys.path for imports.

    Mirrors ``tests/test_hook_utils.py``'s fixture: each test loads its own copy
    of ``lib``, so a prior test's import does not shadow (or get shadowed by)
    this file's fresh import.
    """
    sys.path.insert(0, _HOOK_SCRIPTS_DIR)
    # The whole library goes and comes back. Dropped alone, `lib.hook_utils` would come back as a
    # second copy, and a module loaded before would push its warnings into the first one.
    loaded = drop_modules("lib")
    yield
    sys.path.remove(_HOOK_SCRIPTS_DIR)
    drop_modules("lib")
    sys.modules.update(loaded)


def _agent_identity():
    if "lib.hook_utils.agent_identity" in sys.modules:
        return importlib.reload(sys.modules["lib.hook_utils.agent_identity"])
    return importlib.import_module("lib.hook_utils.agent_identity")


class TestClassifyEveryKind:
    def test_bare_specialist(self):
        mod = _agent_identity()
        identity = mod.classify({"agent_type": "ivy-builder-agent", "agent_id": "a-1"})
        assert identity.kind == "specialist"
        assert identity.short == "ivy-builder-agent"
        assert identity.raw == "ivy-builder-agent"
        assert identity.field == "agent_type"

    def test_prefixed_specialist(self):
        mod = _agent_identity()
        identity = mod.classify(
            {"agent_type": "panther-ivy-plugin:ivy-refiner-agent", "agent_id": "a-1"}
        )
        assert identity.kind == "specialist"
        assert identity.short == "ivy-refiner-agent"
        assert identity.raw == "panther-ivy-plugin:ivy-refiner-agent"

    def test_critic(self):
        mod = _agent_identity()
        identity = mod.classify({"agent_type": "g-plan-critic", "agent_id": "a-1"})
        assert identity.kind == "critic"
        assert identity.short == "g-plan-critic"

    def test_bare_auditor(self):
        """The blind read-back auditor is its own bucket, not a critic."""
        mod = _agent_identity()
        identity = mod.classify(
            {"agent_type": "ivy-readback-auditor", "agent_id": "a-1"}
        )
        assert identity.kind == "auditor"
        assert identity.short == "ivy-readback-auditor"
        assert identity.raw == "ivy-readback-auditor"

    def test_prefixed_auditor(self):
        """The prefixed spelling must not fall through to "unknown".

        Before ``AUDITORS`` existed this landed in the prefixed-unknown
        bucket, so ``contract-inject.py``'s fail-safe handed the one agent
        forbidden to judge a stub reading "Return verdicts only".
        """
        mod = _agent_identity()
        identity = mod.classify(
            {
                "agent_type": "panther-ivy-plugin:ivy-readback-auditor",
                "agent_id": "a-1",
            }
        )
        assert identity.kind == "auditor"
        assert identity.short == "ivy-readback-auditor"
        assert identity.raw == "panther-ivy-plugin:ivy-readback-auditor"

    @pytest.mark.parametrize("agent_type", ["Explore", "general-purpose", "Plan"])
    def test_a_type_claude_code_ships_is_not_known_by_its_name(self, agent_type):
        """No list names the types a session offers.

        A bare value read by its shape alone may be a label, whichever type
        it happens to spell, so it is ``unrecorded`` until the dispatch registry
        says what was dispatched under it.
        """
        mod = _agent_identity()
        identity = mod.classify(
            {"agent_type": agent_type, "agent_id": "a0123456789abcdef"}
        )
        assert identity.kind == "unrecorded"
        assert identity.short == agent_type

    def test_a_workflow_tool_agent_is_known_by_its_runtime_type(self):
        """An agent the Workflow tool starts is nobody's label.

        Its start and its stop carry one type name and an agent id, the shape
        the session event log records for it. It never passes the ``Agent``
        tool, so the dispatch registry cannot hold an entry for it, and
        reading it as a label would report a missing entry on every one.
        """
        mod = _agent_identity()
        identity = mod.classify(
            {"agent_type": "workflow-subagent", "agent_id": "a0123456789abcdef"}
        )
        assert identity.kind == "non-plugin"
        assert identity.raw == "workflow-subagent"

    def test_a_value_with_a_colon_and_no_plugin_prefix_is_another_plugins_type(self):
        """A label cannot hold a colon, so such a value is a type.

        The start is the shape the session event log records for a dispatch
        of another plugin's agent made without a name: the type itself and an
        agent id. The colon alone says it is no label, so no registry entry
        is asked for.
        """
        mod = _agent_identity()
        identity = mod.classify(
            {"agent_type": "feature-dev:code-explorer", "agent_id": "a0123456789abcdef"}
        )
        assert identity.kind == "non-plugin"
        assert identity.raw == "feature-dev:code-explorer"

    def test_unrecorded_when_agent_id_present_and_unmatched(self):
        """F3: an Agent(name=...) label lands in agent_type; agent_id is present."""
        mod = _agent_identity()
        identity = mod.classify({"agent_type": "p4-impl-t2", "agent_id": "task-xyz"})
        assert identity.kind == "unrecorded"
        assert identity.short == "p4-impl-t2"
        assert identity.field == "agent_type"

    def test_prefix_outranks_unrecorded_even_with_agent_id_present(self):
        """R13 (fix round 2): a prefixed unmatched value is always "unknown".

        Same shape as the ``unrecorded`` case above (unmatched value, agent_id
        present) but ``panther-ivy-plugin:``-prefixed. The prefix is proof
        this names a plugin agent, not an ``Agent(name=...)`` label, so it
        must classify "unknown" regardless of agent_id -- without this, a
        future unregistered plugin agent would misclassify as "unrecorded" on
        every real dispatch (which always carries agent_id) and never
        reach contract-inject.py's fail-safe stub.
        """
        mod = _agent_identity()
        identity = mod.classify(
            {"agent_type": "panther-ivy-plugin:future-agent", "agent_id": "task-xyz"}
        )
        assert identity.kind == "unknown"
        assert identity.short == "future-agent"
        assert identity.raw == "panther-ivy-plugin:future-agent"

    def test_unknown_when_agent_id_absent_and_unmatched(self):
        """Same unmatched value, but no agent_id -- no name-label evidence."""
        mod = _agent_identity()
        identity = mod.classify({"agent_type": "mystery-agent"})
        assert identity.kind == "unknown"
        assert identity.short == "mystery-agent"

    def test_unknown_when_agent_id_is_blank_string(self):
        """A blank agent_id must not count as 'present' for the named heuristic."""
        mod = _agent_identity()
        identity = mod.classify({"agent_type": "mystery-agent", "agent_id": "   "})
        assert identity.kind == "unknown"

    def test_absent_when_neither_field_populated(self):
        mod = _agent_identity()
        identity = mod.classify({"hook_event_name": "SubagentStart", "agent_id": "a-1"})
        assert identity.kind == "absent"
        assert identity.raw == ""
        assert identity.short == ""

    def test_absent_when_payload_is_empty(self):
        mod = _agent_identity()
        identity = mod.classify({})
        assert identity.kind == "absent"


class TestExistingBucketsUnmovedByAuditors:
    """Adding a third registry must not reclassify anything already known.

    The nine names are written out literally rather than iterated off
    ``SPECIALISTS``/``CRITICS``: reading the registry under test and then
    asserting membership in that same registry would pass whatever the
    registry happened to contain, including an empty one.
    """

    @pytest.mark.parametrize(
        "agent_type",
        [
            "ivy-refiner-agent",
            "ivy-experimenter-agent",
            "ivy-builder-agent",
            "ivy-reviewer-agent",
            "ivy-triage-agent",
            "ivy-meta-agent",
        ],
    )
    def test_the_specialists_and_the_meta_agent_classify_specialist(self, agent_type):
        """Every specialist, and the meta agent given their kind, keeps that kind."""
        mod = _agent_identity()
        identity = mod.classify({"agent_type": agent_type, "agent_id": "a-1"})
        assert identity.kind == "specialist"

    @pytest.mark.parametrize(
        "agent_type",
        ["g-plan-critic", "g-fidelity-critic", "g-knowledge-critic"],
    )
    def test_three_critics_still_classify_critic(self, agent_type):
        """Every registered critic keeps its bucket."""
        mod = _agent_identity()
        identity = mod.classify({"agent_type": agent_type, "agent_id": "a-1"})
        assert identity.kind == "critic"


class TestClassifyTypeIsHandedATypeNeverALabel:
    """``classify_type`` takes a value known to be a type.

    The ``Agent`` tool's ``subagent_type`` and a type the dispatch registry
    gave back cannot be labels, so no agent id is consulted and nothing is
    read as ``unrecorded``.
    """

    @pytest.mark.parametrize(
        "agent_type", ["fork", "claude-code-guide", "feature-dev:code-explorer"]
    )
    def test_a_type_off_the_roster_without_the_plugins_prefix_is_not_the_plugins(
        self, agent_type
    ):
        mod = _agent_identity()
        identity = mod.classify_type(agent_type)
        assert identity.kind == "non-plugin"
        assert identity.raw == agent_type
        assert identity.field == "agent_type"

    def test_a_prefixed_type_off_the_roster_is_unknown(self):
        mod = _agent_identity()
        identity = mod.classify_type("panther-ivy-plugin:future-agent")
        assert identity.kind == "unknown"
        assert identity.short == "future-agent"

    @pytest.mark.parametrize(
        ("agent_type", "kind"),
        [
            ("ivy-refiner-agent", "specialist"),
            ("panther-ivy-plugin:ivy-refiner-agent", "specialist"),
            ("g-plan-critic", "critic"),
            ("panther-ivy-plugin:g-plan-critic", "critic"),
            ("ivy-readback-auditor", "auditor"),
            ("panther-ivy-plugin:ivy-readback-auditor", "auditor"),
        ],
    )
    def test_a_roster_name_keeps_its_kind_in_either_spelling(self, agent_type, kind):
        mod = _agent_identity()
        assert mod.classify_type(agent_type).kind == kind

    @pytest.mark.parametrize("agent_type", ["", "   "])
    def test_an_empty_type_is_absent(self, agent_type):
        mod = _agent_identity()
        identity = mod.classify_type(agent_type)
        assert identity.kind == "absent"
        assert identity.raw == ""


class TestCalledAgentTypeNamesTheDefaultAgent:
    """An ``Agent`` call that names no type starts the default agent.

    ``called_agent_type`` reads the type off a call's input, or off a recorded
    row of one, and gives the default agent's name when the call named none,
    so a line about that call names the agent it started. ``classify_type``
    keeps ``absent`` for an empty value: a start or a stop that names no
    agent is not a call, and its readers need that kind.
    """

    @pytest.mark.parametrize(
        "call",
        [{}, {"subagent_type": ""}, {"subagent_type": "   "}, {"subagent_type": None}],
    )
    def test_a_call_naming_no_type_starts_the_default_agent(self, call):
        mod = _agent_identity()
        assert mod.called_agent_type(call) == "general-purpose"
        assert mod.called_agent_type(call) == mod.DEFAULT_AGENT_TYPE

    @pytest.mark.parametrize(
        ("agent_type", "expected"),
        [
            ("Explore", "Explore"),
            ("  ivy-refiner-agent ", "ivy-refiner-agent"),
            ("panther-ivy-plugin:g-plan-critic", "panther-ivy-plugin:g-plan-critic"),
        ],
    )
    def test_a_named_type_is_kept_stripped_and_unshortened(self, agent_type, expected):
        mod = _agent_identity()
        assert mod.called_agent_type({"subagent_type": agent_type}) == expected

    def test_the_default_agent_is_a_non_plugin_agent(self):
        mod = _agent_identity()
        assert mod.classify_type(mod.called_agent_type({})).kind == "non-plugin"

    def test_it_is_exported_beside_the_default(self):
        import lib.hook_utils as hook_utils

        assert hook_utils.called_agent_type({}) == hook_utils.DEFAULT_AGENT_TYPE
        assert "called_agent_type" in hook_utils.__all__


class TestResolveAgentTypeHedge:
    def test_agent_type_preferred_over_subagent_type(self):
        mod = _agent_identity()
        value, field = mod.resolve_agent_type(
            {"agent_type": "ivy-builder-agent", "subagent_type": "ivy-refiner-agent"}
        )
        assert (value, field) == ("ivy-builder-agent", "agent_type")

    def test_falls_back_to_subagent_type_when_agent_type_absent(self):
        mod = _agent_identity()
        value, field = mod.resolve_agent_type({"subagent_type": "ivy-builder-agent"})
        assert (value, field) == ("ivy-builder-agent", "subagent_type")

    def test_neither_field_returns_empty(self):
        mod = _agent_identity()
        value, field = mod.resolve_agent_type({})
        assert value == ""
        assert field == "agent_type"


class TestShortName:
    def test_strips_plugin_prefix(self):
        mod = _agent_identity()
        prefixed = "panther-ivy-plugin:ivy-builder-agent"
        assert mod.short_name(prefixed) == "ivy-builder-agent"

    def test_passthrough_when_no_prefix(self):
        mod = _agent_identity()
        assert mod.short_name("ivy-builder-agent") == "ivy-builder-agent"


class TestGatedSpecialists:
    """The specialists whose dispatch waits on an owed or held gate.

    Named directly rather than derived from ``SPECIALISTS``: which names that
    set holds may change, and a subtraction is right in only one order.
    """

    def test_it_names_the_four_that_do_protocol_work(self):
        mod = _agent_identity()
        assert mod.GATED_SPECIALISTS == {
            "ivy-refiner-agent",
            "ivy-builder-agent",
            "ivy-reviewer-agent",
            "ivy-experimenter-agent",
        }

    def test_every_gated_specialist_is_a_specialist(self):
        mod = _agent_identity()
        assert mod.GATED_SPECIALISTS <= mod.SPECIALISTS

    @pytest.mark.parametrize("name", ["ivy-triage-agent", "ivy-meta-agent"])
    def test_triage_and_meta_are_never_gated(self, name):
        """Triage repairs the tool stack and meta edits the plugin: neither is
        the protocol work a gate audits, and a held gate must not block the
        repair of the tools that would answer it."""
        mod = _agent_identity()
        assert name not in mod.GATED_SPECIALISTS

    def test_it_is_exported_beside_specialists(self):
        import lib.hook_utils as hook_utils

        assert hook_utils.GATED_SPECIALISTS == _agent_identity().GATED_SPECIALISTS
        assert "GATED_SPECIALISTS" in hook_utils.__all__


class TestSpecialistsAreTheGlossarysFive:
    """``SPECIALISTS`` holds the glossary's five specialists and nothing else.

    The meta agent edits the plugin itself: ``meta`` is a reserved value that
    is never routed, so it is not a specialist and sits in a set of its own.
    The classifier still gives it the specialist's kind, so every hook that
    branches on that kind treats it as before.
    """

    def test_specialists_are_the_five(self):
        mod = _agent_identity()
        assert mod.SPECIALISTS == {
            "ivy-builder-agent",
            "ivy-refiner-agent",
            "ivy-reviewer-agent",
            "ivy-experimenter-agent",
            "ivy-triage-agent",
        }

    def test_the_meta_agent_has_a_set_of_its_own(self):
        mod = _agent_identity()
        assert mod.META_AGENTS == {"ivy-meta-agent"}

    @pytest.mark.parametrize(
        "agent_type", ["ivy-meta-agent", "panther-ivy-plugin:ivy-meta-agent"]
    )
    def test_the_meta_agent_is_given_the_specialist_kind(self, agent_type):
        mod = _agent_identity()
        assert mod.classify_type(agent_type).kind == "specialist"

    def test_its_set_is_exported_beside_specialists(self):
        import lib.hook_utils as hook_utils

        assert hook_utils.META_AGENTS == _agent_identity().META_AGENTS
        assert "META_AGENTS" in hook_utils.__all__
