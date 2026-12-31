"""Gating properties for the journaling-contract SubagentStart injection hook.

``hooks/scripts/journaling/contract-inject.py`` used to read
``hook_input["subagent_type"]`` — a field the SubagentStart payload never
carries (live payloads captured 2026-09-04 carry ``agent_type`` and
``agent_id``, per the module docstring of ``record/agent-dispatch.py``).
It also matched only plugin-prefixed names (``panther-ivy-plugin:ivy-...``)
while real ``agent_type`` values are bare (``ivy-...``). Both mismatches
meant the hook silently ``return 0``'d on every real dispatch since the file
was written on 2026-04-30. This file pins the fix: the hook now resolves
identity through ``lib.hook_utils.agent_identity.classify`` — the same
resolver ``record/agent-dispatch.py`` uses — and matches on the short
(unprefixed) name.

Subprocess isolation: every invocation passes an explicit ``env=`` per this
plugin's subprocess-test convention (see
``tests/test_agent_dispatch_hook.py``'s module docstring). The hook itself
does not consult ``WorkflowContext`` — it has no journal or active-workflow
dependency — but the explicit ``env=``/``cwd=`` pin is copied anyway so this
file does not silently depend on whatever the test runner's ambient
environment happens to be.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tests._hook_run import run_hook_script

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
HOOK = PLUGIN_ROOT / "hooks" / "scripts" / "journaling" / "contract-inject.py"


# ---------------------------------------------------------------------------
# Isolation helpers
# ---------------------------------------------------------------------------


def _run(payload: dict, *, tmp_path: Path) -> subprocess.CompletedProcess:
    """Subprocess-invoke the hook with stdin JSON, pinned to an isolated cwd/env.

    Mirrors ``tests/test_agent_dispatch_hook.py``'s ``_run`` recipe (explicit
    ``env=``, ``cwd=`` pinned at ``tmp_path``) even though this hook has no
    ``WorkflowContext``/journal dependency, so isolation stays uniform across
    every SubagentStart-hook subprocess test in this plugin.
    """
    env = os.environ.copy()
    env["IVY_WORKSPACE_ROOT"] = str(tmp_path)
    # The dispatch registry is the side-state slot DISPATCH_REGISTRY, kept in
    # the session's folder under IVY_OBSERVABILITY_DIR (conftest's autouse
    # `_isolate_observability_dir`, which this env copy inherits). TMPDIR is
    # pinned anyway so nothing this subprocess writes for any other reason
    # escapes the sandbox.
    env["TMPDIR"] = str(tmp_path)
    return run_hook_script(
        HOOK, payload, env=env, inherit=False, cwd=tmp_path, timeout=None, raw=True
    )


def _payload(
    agent_type: str | None = None,
    *,
    subagent_type: str | None = None,
    agent_id: str | None = "a-1",
) -> dict:
    # A session id, as the runtime always sends: without one the outcome
    # record's "not written" WARN leads the line (hook-review ticket 44).
    payload: dict = {"hook_event_name": "SubagentStart", "session_id": "inject-test"}
    if agent_id is not None:
        payload["agent_id"] = agent_id
    if agent_type is not None:
        payload["agent_type"] = agent_type
    if subagent_type is not None:
        payload["subagent_type"] = subagent_type
    return payload


def _hook_output(result: subprocess.CompletedProcess) -> dict:
    assert (
        result.stdout.strip()
    ), f"expected stdout JSON, got none. stderr={result.stderr!r}"
    return json.loads(result.stdout)


# ---------------------------------------------------------------------------
# 1. Specialists -> directive injected
# ---------------------------------------------------------------------------


class TestSpecialistDirectiveInjected:
    @pytest.mark.parametrize(
        "agent_type",
        [
            "ivy-builder-agent",
            "ivy-refiner-agent",
            "ivy-experimenter-agent",
            "ivy-reviewer-agent",
            "ivy-triage-agent",
            "ivy-meta-agent",
        ],
    )
    def test_bare_specialist_injects_directive(self, tmp_path, agent_type):
        result = _run(_payload(agent_type), tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        data = _hook_output(result)
        assert data["hookSpecificOutput"]["hookEventName"] == "SubagentStart"
        assert "You are a panther-ivy-plugin specialist" in (
            data["hookSpecificOutput"]["additionalContext"]
        )
        assert data["systemMessage"].startswith("[ivy-journal]")

    @pytest.mark.parametrize(
        "agent_type",
        [
            "panther-ivy-plugin:ivy-builder-agent",
            "panther-ivy-plugin:ivy-refiner-agent",
        ],
    )
    def test_prefixed_specialist_injects_directive(self, tmp_path, agent_type):
        result = _run(_payload(agent_type), tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        data = _hook_output(result)
        assert data["hookSpecificOutput"]["hookEventName"] == "SubagentStart"
        assert "You are a panther-ivy-plugin specialist" in (
            data["hookSpecificOutput"]["additionalContext"]
        )
        assert data["systemMessage"].startswith("[ivy-journal]")


    @pytest.mark.parametrize("told", [True, False], ids=["root-told", "root-not-told"])
    def test_every_file_it_orders_read_is_there(self, tmp_path, told):
        """Nobody fills in a variable in what a hook prints, so each path is whole.

        An agent works in the user's folder, where the plugin's relative paths name nothing.
        """
        env = {**os.environ, "IVY_WORKSPACE_ROOT": str(tmp_path), "TMPDIR": str(tmp_path)}
        env.pop("CLAUDE_PLUGIN_ROOT", None)
        if told:
            env["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)

        result = run_hook_script(
            HOOK, _payload("ivy-builder-agent"), env=env, inherit=False, cwd=tmp_path, raw=True
        )

        context = _hook_output(result)["hookSpecificOutput"]["additionalContext"]
        assert "$" not in context
        named = re.findall(r"(\S*journaling-\w+\.md)", context)
        assert [Path(p).name for p in named] == ["journaling-contract.md", "journaling-writers.md"]
        assert all(Path(p).is_absolute() and Path(p).is_file() for p in named), named


# ---------------------------------------------------------------------------
# 2. Critics -> read-only stub injected
# ---------------------------------------------------------------------------


class TestCriticStubInjected:
    @pytest.mark.parametrize(
        "agent_type",
        [
            "g-plan-critic",
            "g-fidelity-critic",
            "g-knowledge-critic",
            "panther-ivy-plugin:g-plan-critic",
        ],
    )
    def test_critic_injects_stub(self, tmp_path, agent_type):
        result = _run(_payload(agent_type), tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        data = _hook_output(result)
        assert "You are a panther-ivy-plugin critic" in (
            data["hookSpecificOutput"]["additionalContext"]
        )
        assert data["systemMessage"].startswith("[ivy-journal]")


# ---------------------------------------------------------------------------
# 3. Generic agents -> nothing injected, but say so
# ---------------------------------------------------------------------------


class TestATypeClaudeCodeShipsInjectsNothing:
    """One of Claude Code's own agents gets no contract, through its entry.

    The start carries the bare type and an agent id. No list names these
    types, so what tells the hook such a value is not a specialist's label is
    the registry entry its dispatch left, filed under the type itself.
    """

    @pytest.mark.parametrize("agent_type", ["general-purpose", "Explore", "Plan"])
    def test_with_its_entry_the_start_is_a_noop(self, tmp_path, agent_type):
        """No contract reaches it, and the hook says so with an [ivy-noop] line.

        A hook that produced nothing would be indistinguishable from one that
        never ran or crashed. What must stay true is that no *contract*
        reaches such an agent, which is what the additionalContext check pins.
        """
        _seed_registry(tmp_path, "inject-test", agent_type, agent_type)

        result = _run(
            _payload(agent_type, agent_id="a0123456789abcdef"), tmp_path=tmp_path
        )

        assert result.returncode == 0, result.stderr
        payload = json.loads(result.stdout)
        assert "additionalContext" not in payload.get("hookSpecificOutput", {})
        assert payload["systemMessage"] == (
            f"[ivy-noop] no contract to inject for non-plugin agent ({agent_type})"
        )

    @pytest.mark.parametrize("agent_type", ["general-purpose", "Explore", "Plan"])
    def test_with_no_entry_the_start_draws_the_loud_line(self, tmp_path, agent_type):
        """A start whose dispatch filed nothing is reported, whatever it spells.

        With no entry the value may be a specialist's label, so the line stays
        loud. For one of these types it is a true report that no dispatch of
        the session filed the value.
        """
        result = _run(
            _payload(agent_type, agent_id="a0123456789abcdef"), tmp_path=tmp_path
        )

        assert result.returncode == 0, result.stderr
        payload = json.loads(result.stdout)
        assert "additionalContext" not in payload.get("hookSpecificOutput", {})
        assert payload["systemMessage"] == (
            "[ivy-journal] ERROR no dispatch-registry entry for "
            f"agent_type={agent_type!r}; if it is a specialist dispatched by name, "
            "it started without its contract"
        )


class TestAWorkflowToolAgentInjectsNothing:
    def test_its_start_is_a_noop_and_no_error(self, tmp_path):
        """An agent the Workflow tool starts is not a specialist missing its contract.

        The start is the shape the session event log records for one: the
        runtime's type name and an agent id. No ``Agent`` call precedes it, so
        the dispatch registry holds nothing for it, and that absence says
        nothing about a contract.
        """
        payload = {
            "hook_event_name": "SubagentStart",
            "session_id": "inject-test",
            "agent_id": "a0123456789abcdef",
            "agent_type": "workflow-subagent",
        }
        result = _run(payload, tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        out = _hook_output(result)
        assert "additionalContext" not in out.get("hookSpecificOutput", {})
        assert (
            out["systemMessage"]
            == "[ivy-noop] no contract to inject for non-plugin agent (workflow-subagent)"
        )
        assert result.stderr == ""


class TestAnotherPluginsAgentInjectsNothing:
    def test_its_start_is_a_noop_with_no_registry_entry(self, tmp_path):
        """A value that holds a colon is a type, whatever the registry holds.

        The start is the shape the session event log records for a dispatch of
        another plugin's agent made without a name: the type and an agent id.
        Such a dispatch files no entry, and none is needed: a label cannot
        hold a colon, so the value is not a specialist's label with its entry
        missing.
        """
        payload = {
            "hook_event_name": "SubagentStart",
            "session_id": "inject-test",
            "agent_id": "a0123456789abcdef",
            "agent_type": "feature-dev:code-explorer",
        }
        result = _run(payload, tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        out = _hook_output(result)
        assert "additionalContext" not in out.get("hookSpecificOutput", {})
        assert out["systemMessage"] == (
            "[ivy-noop] no contract to inject for non-plugin agent "
            "(feature-dev:code-explorer)"
        )
        assert result.stderr == ""


# ---------------------------------------------------------------------------
# 4. subagent_type-only fallback (the hedge) -> injection still happens
# ---------------------------------------------------------------------------


class TestSubagentTypeOnlyFallback:
    def test_bare_subagent_type_only_still_injects(self, tmp_path):
        """Pins that the ``subagent_type`` fallback exists in the resolver.

        Uses the BARE spelling deliberately: the pre-fix hook already
        happened to match a *prefixed* ``subagent_type`` value (its
        ``SPECIALISTS`` set held prefixed names and it read exactly this
        field), so a prefixed-only case would pass even against the
        unfixed hook and prove nothing. The bare spelling exercises both
        mismatches (field name AND prefix) at once. This does not claim
        the runtime ever sends ``subagent_type`` -- see the module
        docstring -- only that the resolver's fallback, once populated,
        still routes to injection.
        """
        payload = _payload(subagent_type="ivy-builder-agent")
        result = _run(payload, tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        data = _hook_output(result)
        assert "You are a panther-ivy-plugin specialist" in (
            data["hookSpecificOutput"]["additionalContext"]
        )


# ---------------------------------------------------------------------------
# 5. agent_type carrying an Agent(name=...) label -> "unrecorded" diagnostic
# ---------------------------------------------------------------------------


class TestNamedAgentLabel:
    def test_name_label_with_agent_id_no_stdout_names_the_field(self, tmp_path):
        """A value with an agent id and no registry entry draws the loud line.

        An unprefixed ``agent_type`` off the roster and off the known names,
        with an ``agent_id``, may be the label of an ``Agent(name=...)``
        dispatch whose registry entry is missing. Nothing is injected, and the
        line and stderr both name the field and the value and say that no
        entry exists. A ``panther-ivy-plugin:``-prefixed value does not take
        this branch even with ``agent_id`` present -- see
        ``TestUnknownPluginPrefixIsAnError``.
        """
        payload = _payload("p4-impl-t2", agent_id="task-xyz")
        result = _run(payload, tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        # No contract is injected, and the hook says what it knows: no entry
        # exists for the value. It carries ERROR wording, not [ivy-noop],
        # because a specialist dispatched by name would be running without
        # its contract; the line states that as a condition, not as a fact.
        out = json.loads(result.stdout)
        assert "additionalContext" not in out.get("hookSpecificOutput", {})
        assert out["systemMessage"] == (
            "[ivy-journal] ERROR no dispatch-registry entry for "
            "agent_type='p4-impl-t2'; if it is a specialist dispatched by name, "
            "it started without its contract"
        )
        assert result.stderr == (
            "inject-journaling-contract: no dispatch-registry entry for "
            "agent_type='p4-impl-t2'\n"
        )

    def test_a_type_with_no_entry_is_not_called_a_label(self, tmp_path):
        """A start can carry a value nothing was recorded for.

        A start under ``fork`` with an agent id, the shape the session event
        log records for a fork, in a session whose registry holds nothing for
        that value: no dispatch filed it. The hook cannot tell a type from a
        label whose entry is missing, so the line names the value and does not
        call it either.
        """
        payload = {
            "hook_event_name": "SubagentStart",
            "session_id": "inject-test",
            "agent_id": "a0123456789abcdef",
            "agent_type": "fork",
        }
        result = _run(payload, tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        out = json.loads(result.stdout)
        assert "additionalContext" not in out.get("hookSpecificOutput", {})
        assert out["systemMessage"] == (
            "[ivy-journal] ERROR no dispatch-registry entry for "
            "agent_type='fork'; if it is a specialist dispatched by name, "
            "it started without its contract"
        )
        assert "label" not in out["systemMessage"]
        assert "label" not in result.stderr


# ---------------------------------------------------------------------------
# 6. Neither field populated -> "absent" diagnostic naming the payload keys
# ---------------------------------------------------------------------------


class TestAbsentIdentity:
    def test_neither_field_no_stdout_lists_payload_keys(self, tmp_path):
        result = _run(_payload(), tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        # No contract injected, and since 2026-09-09 that is stated rather than
        # left to an empty stdout: an absent identity is a payload-shape anomaly
        # the hook exists to surface, so it uses ERROR wording, not [ivy-noop].
        out = json.loads(result.stdout)
        assert "additionalContext" not in out.get("hookSpecificOutput", {})
        assert "[ivy-journal] ERROR" in out["systemMessage"]
        assert "hook_event_name" in result.stderr
        assert "agent_id" in result.stderr


# ---------------------------------------------------------------------------
# 7. Unknown value WITH a panther-ivy-plugin: prefix -> ERROR, nothing injected
# ---------------------------------------------------------------------------


class TestUnknownPluginPrefixIsAnError:
    """Hook-review ticket 27, R3: an unknown plugin agent gets an ERROR, not a stub.

    This branch used to inject the CRITIC stub as a "fail-safe": a mis-named
    specialist would be told "Return verdicts only" and its reply never
    validated against anything. It now mirrors the ``Agent(name=...)`` branch:
    an ``[ivy-journal] ERROR ... contract NOT injected`` line and no context.

    R13 (fix round 2) still holds: a ``panther-ivy-plugin:``-prefixed unmatched
    value is ``"unknown"`` whether or not ``agent_id`` is present, so both
    shapes take this branch. The roster test below keeps it unreachable for
    every real agent file.
    """

    @pytest.mark.parametrize("agent_id", [None, "task-xyz"])
    def test_unknown_prefixed_agent_gets_an_error_and_no_stub(self, tmp_path, agent_id):
        payload = _payload("panther-ivy-plugin:future-agent", agent_id=agent_id)
        result = _run(payload, tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        data = _hook_output(result)
        assert "additionalContext" not in data.get(
            "hookSpecificOutput", {}
        ), "nothing may be injected"
        assert data["systemMessage"].startswith(
            "[ivy-journal] ERROR: unknown panther-ivy-plugin agent "
            "panther-ivy-plugin:future-agent; contract NOT injected"
        )
        assert "critic" not in data["systemMessage"]
        assert "panther-ivy-plugin:future-agent" in result.stderr
        assert "unknown" in result.stderr
        assert "critic stub" not in result.stderr


class TestAgentRosterMatchesTheRegistry:
    """R3's other half: every ``agents/*.md`` is classified, and nothing else is.

    Asserted in BOTH directions, because a subset check misses one of them: an
    agent file absent from the registry reaches the ERROR branch above on its
    first dispatch, and a registry name with no file is a routing target that
    does not exist.
    """

    def _registry(self):
        sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))
        try:
            import importlib

            return importlib.import_module("lib.hook_utils.agent_identity")
        finally:
            sys.path.remove(str(PLUGIN_ROOT / "hooks" / "scripts"))

    def test_every_agent_file_is_registered(self):
        mod = self._registry()
        stems = {p.stem for p in (PLUGIN_ROOT / "agents").glob("*.md")}
        registered = set(mod.SPECIALISTS | mod.CRITICS | mod.AUDITORS | mod.META_AGENTS)
        assert stems, "no agent files found -- wrong root?"
        assert stems - registered == set(), "agent files with no registry bucket"
        assert registered - stems == set(), "registry names with no agent file"

    def test_the_buckets_are_pairwise_disjoint(self):
        mod = self._registry()
        buckets = {
            "SPECIALISTS": mod.SPECIALISTS,
            "CRITICS": mod.CRITICS,
            "AUDITORS": mod.AUDITORS,
            "META_AGENTS": mod.META_AGENTS,
        }
        names = list(buckets)
        for i, a in enumerate(names):
            for b in names[i + 1 :]:
                assert buckets[a] & buckets[b] == frozenset(), f"{a} and {b} overlap"


# ---------------------------------------------------------------------------
# 7. Agent(name=...) label -> specialist type recovered from the registry
# ---------------------------------------------------------------------------


def _seed_registry(
    tmp_path: Path, session_id: str, name: str, subagent_type: str
) -> None:
    """Write the name -> subagent_type entry the PreToolUse:Agent hook records.

    Written directly rather than by invoking the other hook, so this file stays
    a unit test of the injection fallback alone.
    """
    directory = tmp_path / "observability" / "sessions" / session_id / "agent-dispatch"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text(subagent_type)


class TestNamedDispatchRecoversContract:
    """A named specialist must get the contract, not the fail-safe critic stub.

    SubagentStart carries the ``Agent(name=...)`` label in ``agent_type``, so
    ``classify()`` reports ``"unrecorded"`` and this hook used to fall through to the
    read-only critic stub -- silently denying a real specialist the journaling
    contract it is required to follow. The PreToolUse:Agent hook records the
    mapping; this hook looks it up.
    """

    def test_named_specialist_gets_full_directive(self, tmp_path):
        _seed_registry(
            tmp_path, "s-7", "bgp-verify-sweep", "panther-ivy-plugin:ivy-refiner-agent"
        )

        payload = {
            "hook_event_name": "SubagentStart",
            "session_id": "s-7",
            "agent_id": "a-1",
            "agent_type": "bgp-verify-sweep",
        }
        result = _run(payload, tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        out = _hook_output(result)
        blob = json.dumps(out)
        assert "ivy-refiner-agent" in blob
        assert "contract directive injected" in blob
        assert "critic stub" not in blob

    def test_named_without_registry_entry_still_falls_back(self, tmp_path):
        """Unchanged behaviour when nothing was recorded -- degrade, do not crash."""
        payload = {
            "hook_event_name": "SubagentStart",
            "session_id": "s-8",
            "agent_id": "a-1",
            "agent_type": "never-registered",
        }
        result = _run(payload, tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        assert "contract directive injected" not in result.stdout

    @pytest.mark.parametrize(
        "agent_type", ["fork", "claude-code-guide", "feature-dev:code-explorer"]
    )
    def test_a_label_resolved_to_a_type_outside_the_roster_injects_nothing(
        self, tmp_path, agent_type
    ):
        """The registry gave back a type that is not the plugin's: no contract.

        The start is the shape the session event log records for a dispatch
        under a name: the label in ``agent_type`` and an agent id built on it.
        The line names the type the label resolved to, as a kind the hooks
        owe nothing.
        """
        _seed_registry(tmp_path, "s-9", "row-probe", agent_type)

        payload = {
            "hook_event_name": "SubagentStart",
            "session_id": "s-9",
            "agent_id": "arow-probe-0123456789abcdef",
            "agent_type": "row-probe",
        }
        result = _run(payload, tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        out = _hook_output(result)
        assert "additionalContext" not in out.get("hookSpecificOutput", {})
        assert (
            out["systemMessage"]
            == f"[ivy-noop] no contract to inject for non-plugin agent ({agent_type})"
        )


# ---------------------------------------------------------------------------
# 8. The blind read-back auditor -> its own stub, with no verdict and no path
# ---------------------------------------------------------------------------


# `Read` as a whole word, capital R. A case-insensitive substring check would
# fire on "read-back" -- the auditor's own name -- so it could never tell an
# order to use the Read tool apart from ordinary prose about a read-back.
_READ_TOOL_RE = re.compile(r"\bRead\b")

_AUDITOR_SPELLINGS = [
    "ivy-readback-auditor",
    "panther-ivy-plugin:ivy-readback-auditor",
]


class TestAuditorStubInjected:
    """The one agent forbidden to judge must not be told to return verdicts.

    Before ``AUDITORS`` existed, neither spelling reached a well-founded
    branch. The ``panther-ivy-plugin:``-prefixed form classified "unknown"
    and took the fail-safe branch, so every dispatch of the blind read-back
    auditor opened with "You are a panther-ivy-plugin critic. Return
    verdicts only." The bare form classified "unrecorded", missed the dispatch
    registry and took the ERROR branch, which injects no context at all.
    Both spellings are pinned.
    """

    @pytest.mark.parametrize("agent_type", _AUDITOR_SPELLINGS)
    def test_auditor_gets_its_own_stub(self, tmp_path, agent_type):
        """Neither sibling stub, and no fail-safe diagnostic on stderr."""
        result = _run(_payload(agent_type), tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        data = _hook_output(result)
        context = data["hookSpecificOutput"]["additionalContext"]

        assert "auditor" in context
        assert "You are a panther-ivy-plugin critic" not in context
        assert "You are a panther-ivy-plugin specialist" not in context
        assert data["systemMessage"].startswith("[ivy-journal]")
        assert "critic stub" not in data["systemMessage"]
        # The auditor is a registered agent now, so the fail-safe diagnostic
        # that used to accompany its stub must be gone.
        assert "fail-safe" not in result.stderr
        assert "unknown" not in result.stderr

    @pytest.mark.parametrize("agent_type", _AUDITOR_SPELLINGS)
    def test_auditor_stub_carries_no_verdict_and_no_path(self, tmp_path, agent_type):
        """The two clauses the auditor's blindness actually rests on.

        A verdict instruction contradicts its agent contract outright: it
        returns a literal rendering and a human does the comparison. A file
        path -- or an order to ``Read`` one -- dismantles the compensating
        control for its ``["Read"]`` tool grant, which is safe only because
        the dispatch hands it nothing to open. That is why
        ``specialist_directive()``, which names the path of
        ``.claude/rules/journaling-contract.md`` and orders a Read of it, is the wrong stub here even though the auditor
        is a plugin agent.
        """
        result = _run(_payload(agent_type), tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        context = _hook_output(result)["hookSpecificOutput"]["additionalContext"]

        assert "verdict" not in context.lower()
        assert "/" not in context
        assert "${" not in context
        assert _READ_TOOL_RE.search(context) is None

    @pytest.mark.parametrize("agent_type", _AUDITOR_SPELLINGS)
    def test_auditor_stub_says_it_writes_no_journal(self, tmp_path, agent_type):
        """Matches the agent's own contract: the orchestrator records it.

        ``.claude/rules/journaling-contract.md`` §1 lists no read-back
        auditor, so this stub must not become a second writer for anything.
        """
        result = _run(_payload(agent_type), tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        context = _hook_output(result)["hookSpecificOutput"]["additionalContext"]

        assert "journal" in context.lower()
        assert "orchestrator" in context.lower()
