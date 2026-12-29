"""Gating properties for the agent-dispatch journal hook.

``hooks/scripts/record/agent-dispatch.py`` replaces the per-skill
``agent_dispatch_start`` append instruction (fired 6 times across a
~2.5 GB session corpus) with a SubagentStart/SubagentStop hook that fires
every time. Only the six plugin specialists are journalled; critics are
already covered by ``gate_dispatched`` (posttooluse/gates/run-gate.py) and
generic agents (Explore, general-purpose, Plan) number in the thousands
and would drown the journal.

Isolation: every subprocess invocation pins ``IVY_WORKSPACE_ROOT`` at an
empty ``<tmp_path>/protocol-testing/`` directory (created even for tests
that never seed an active workflow). Without this, ``WorkflowContext``'s
``_find_protocol_testing_root`` walks up from the test runner's real cwd
and can resolve into this repository's actual
``panther_ivy/protocol-testing/`` tree -- at best a flaky test (whether
some protocol happens to have a live ``active-workflow`` file at test-run
time), at worst a write into a real, live workflow journal. Per
``tests/test_workflow_context.py``, setting ``IVY_WORKSPACE_ROOT`` alone
is not sufficient: ``resolve_workspace_root()`` returns the env override
verbatim without checking anything under it, but
``_find_protocol_testing_root`` still requires ``<root>/protocol-testing``
**to exist as a directory** before it resolves anything -- when it
doesn't, the lookup returns ``(None, None)`` rather than falling back to
an ancestor walk from cwd (the resolver never does that once the env
override is set). Pre-creating the directory (even empty) is what makes
resolution succeed at all.

Two production hooks already registered on SubagentStart disagree about
the stdin field name: ``observability/observe.py`` reads ``agent_type``;
``journaling/contract-inject.py`` reads ``subagent_type``. This hook
accepts either (preferring ``agent_type``, matching ``observe.py``'s
empirically-populated field per session-corpus analysis), so several
cases below exercise the ``subagent_type``-only fallback explicitly.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

from tests._gate_votes import dispatch_gate, vote_unsound
from tests._hook_run import run_hook_script

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
HOOK = PLUGIN_ROOT / "hooks" / "scripts" / "record" / "agent-dispatch.py"


# ---------------------------------------------------------------------------
# Isolation helpers
# ---------------------------------------------------------------------------


def _seed_active_workflow(
    protocol_dir: Path, workflow: str, phase: str, session_id: str = "s-1"
) -> None:
    """Write a valid active-workflow YAML directly (no in-process import).

    Mirrors the on-disk shape the engine's ``ivy_workflow_state(action="set")``
    writes, including reusing one ``now()`` for both ``started`` and
    ``last_activity``, plus the ``session_id`` stamp the PostToolUse hook
    adds: a writer files by the flag its session owns (journal map ticket
    16), so the flag must name the session the payload carries. Written
    directly (not via importing ``lib.workflow_state``) to avoid the
    module-level state leakage ``test_workflow_context.py`` had to work around
    with an autouse ``sys.modules``-purge fixture. The library is imported in
    this process only where ``tests/_gate_votes.py`` writes a vote's records.
    """
    state_dir = protocol_dir / ".panther-ivy"
    state_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).isoformat()
    (state_dir / "active-workflow").write_text(
        yaml.safe_dump(
            {
                "workflow": workflow,
                "phase": phase,
                "started": now,
                "last_activity": now,
                "session_id": session_id,
            }
        )
    )


def _journal_entries(protocol_dir: Path) -> list[dict]:
    journal_file = protocol_dir / ".panther-ivy" / "workflow-journal.yaml"
    if not journal_file.exists():
        return []
    data = yaml.safe_load(journal_file.read_text())
    return data if isinstance(data, list) else []


def _session_file(tmp_path: Path, session_id: str = "s-rec") -> Path:
    """The session's statusline file, in its Session folder under conftest's observability root."""
    return (
        tmp_path / "observability" / "sessions" / session_id / "statusline-session.json"
    )


def _specialist_entry(tmp_path: Path, session_id: str = "s-rec") -> dict | None:
    """The ``specialist`` Session section the hook wrote, or ``None`` when there is none."""
    path = _session_file(tmp_path, session_id)
    if not path.exists():
        return None
    return json.loads(path.read_text()).get("specialist")


def _run(
    payload: dict,
    *,
    event: str,
    tmp_path: Path,
) -> subprocess.CompletedProcess:
    """Subprocess-invoke the hook with stdin JSON, pinned to an isolated workspace.

    Always creates ``<tmp_path>/protocol-testing/`` (possibly empty) and
    pins ``IVY_WORKSPACE_ROOT`` at ``tmp_path`` so ``WorkflowContext``
    resolution never escapes the test sandbox -- see module docstring.
    """
    (tmp_path / "protocol-testing").mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["IVY_WORKSPACE_ROOT"] = str(tmp_path)
    # The dispatch registry lives under tempfile.gettempdir(); pin it into
    # the sandbox so entries cannot leak between tests or into the real
    # temp dir.
    env["TMPDIR"] = str(tmp_path)
    return run_hook_script(
        HOOK,
        payload,
        argv=["--event", event],
        env=env,
        inherit=False,
        cwd=tmp_path,
        timeout=None,
        raw=True,
    )


def _dispatch_payload(
    agent_type: str | None = None,
    *,
    subagent_type: str | None = None,
    agent_id: str | None = "a-1",
) -> dict:
    """Build a SubagentStart-shaped payload.

    ``agent_id`` defaults to ``"a-1"`` (matching real dispatches, which
    always carry one) -- pass ``agent_id=None`` to omit it, which is what
    distinguishes the ``unknown`` classification from ``unrecorded`` (fix
    round 1: ``classify()`` reads ``unrecorded`` when ``agent_id`` is present
    for an otherwise-unmatched value; without it, ``unknown``).
    """
    # The session the seeded flag is stamped with (`_seed_active_workflow`'s
    # default): a writer files by the flag its session owns.
    payload: dict = {"hook_event_name": "SubagentStart", "session_id": "s-1"}
    if agent_id is not None:
        payload["agent_id"] = agent_id
    if agent_type is not None:
        payload["agent_type"] = agent_type
    if subagent_type is not None:
        payload["subagent_type"] = subagent_type
    return payload


# ---------------------------------------------------------------------------
# 1. A specialist's stop is recognised and writes no row
# ---------------------------------------------------------------------------

#: The line a specialist's stop draws, inside a workflow or outside one: the
#: journal records a specialist at its dispatch, never at its stop.
_STOP_LINE = (
    "[ivy-noop] {agent} returned{note}; the journal records a specialist at its "
    "dispatch only"
)


def _stop_line(agent: str, note: str = "") -> str:
    return _STOP_LINE.format(agent=agent, note=note)


class TestASpecialistStopIsNamedAndWritesNoRow:
    """The stop names the specialist that returned, and appends nothing.

    A completion row was written only while a workflow was still active at the
    stop, which an ops-skill's own terminal clear usually prevents, and nothing
    read it. The stop still recognises a specialist under either field, so its
    line names the agent.
    """

    @pytest.mark.parametrize(
        "agent_type",
        [
            "panther-ivy-plugin:ivy-refiner-agent",
            "panther-ivy-plugin:ivy-builder-agent",
        ],
    )
    def test_prefixed_form_is_named(self, tmp_path, agent_type):
        protocol_dir = tmp_path / "protocol-testing" / "bgp"
        protocol_dir.mkdir(parents=True)
        _seed_active_workflow(protocol_dir, "refine", "diagnose")

        result = _run(
            _dispatch_payload(agent_type), event="SubagentStop", tmp_path=tmp_path
        )

        assert result.returncode == 0, result.stderr
        assert _system_message(result) == _stop_line(agent_type.split(":", 1)[1])
        assert _journal_entries(protocol_dir) == []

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
    def test_bare_form_is_named(self, tmp_path, agent_type):
        """The real stop payload may carry the bare (unprefixed) agent name.

        Session-corpus analysis found only bare spellings (general-purpose,
        team-lead, Plan) in real ``agent_type`` occurrences, never a
        prefixed plugin agent. All six specialists are covered.
        """
        protocol_dir = tmp_path / "protocol-testing" / "bgp"
        protocol_dir.mkdir(parents=True)
        _seed_active_workflow(protocol_dir, "build", "modeling")

        result = _run(
            _dispatch_payload(agent_type), event="SubagentStop", tmp_path=tmp_path
        )

        assert result.returncode == 0, result.stderr
        assert _system_message(result) == _stop_line(agent_type)
        assert _journal_entries(protocol_dir) == []

    def test_subagent_type_only_fallback_is_named(self, tmp_path):
        """Field-name hedge: a payload with ONLY ``subagent_type`` is still recognised.

        ``journaling/contract-inject.py`` -- registered on SubagentStart --
        reads ``subagent_type``, not ``agent_type``; until the real runtime
        field name is settled (see module docstring), this hook must not
        miss a specialist just because it arrived under the other spelling.
        """
        protocol_dir = tmp_path / "protocol-testing" / "bgp"
        protocol_dir.mkdir(parents=True)
        _seed_active_workflow(protocol_dir, "refine", "diagnose")

        payload = _dispatch_payload(
            subagent_type="panther-ivy-plugin:ivy-refiner-agent"
        )
        result = _run(payload, event="SubagentStop", tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        assert _system_message(result) == _stop_line("ivy-refiner-agent")
        assert _journal_entries(protocol_dir) == []

    def test_agent_type_preferred_over_subagent_type_when_both_present(self, tmp_path):
        """When both fields are present, ``agent_type`` wins.

        Matches ``observe.py``'s empirically-populated field.
        """
        payload = _dispatch_payload(
            "panther-ivy-plugin:ivy-builder-agent",
            subagent_type="panther-ivy-plugin:ivy-refiner-agent",
        )
        result = _run(payload, event="SubagentStop", tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        assert _system_message(result) == _stop_line("ivy-builder-agent")

    def test_a_stop_inside_a_workflow_appends_no_row(self, tmp_path):
        """The stop of a specialist dispatched inside this session's workflow.

        The payload is the recorded SubagentStop shape (``_recorded_stop``:
        the keys and order the session event log records for a stop), and the
        flag is stamped with its session, so the workflow is this session's
        own: the case in which the completion row used to be written.
        """
        protocol_dir = tmp_path / "protocol-testing" / "bgp"
        protocol_dir.mkdir(parents=True)
        _seed_active_workflow(protocol_dir, "refine", "4", session_id="s-rec")

        result = _run(
            _recorded_stop("ivy-refiner-agent"), event="SubagentStop", tmp_path=tmp_path
        )

        assert result.returncode == 0, result.stderr
        assert _journal_entries(protocol_dir) == []
        assert _system_message(result) == _stop_line("ivy-refiner-agent")
        assert "additionalContext" not in result.stdout


# ---------------------------------------------------------------------------
# 2. Specialists outside any active workflow -> noop, no journal file
# ---------------------------------------------------------------------------


class TestSpecialistWithoutActiveWorkflow:
    def test_a_stop_with_no_workflow_draws_the_same_line(self, tmp_path):
        # protocol-testing/ exists (via _run) but no protocol subdir, so no
        # active-workflow file anywhere -- WorkflowContext.current() is None.
        result = _run(
            _recorded_stop("ivy-refiner-agent"),
            event="SubagentStop",
            tmp_path=tmp_path,
        )
        assert result.returncode == 0, result.stderr
        assert _system_message(result) == _stop_line("ivy-refiner-agent")

    def test_a_dispatch_with_no_workflow_names_the_agent(self, tmp_path):
        """The transcript says at dispatch which specialist went out unjournalled.

        The payload is the recorded PreToolUse ``Agent`` shape
        (``_recorded_agent_call``). The recovery card still rides the exit, so
        the line carries the injection suffix after it.
        """
        result = _run(
            _recorded_agent_call("panther-ivy-plugin:ivy-refiner-agent"),
            event="PreToolUse",
            tmp_path=tmp_path,
        )

        assert result.returncode == 0, result.stderr
        assert _system_message(result).startswith(
            "[ivy-dispatch] ivy-refiner-agent dispatched outside a workflow; "
            "nothing journalled; specialist: ivy-refiner-agent (was: <none>) "
            f"recorded to {_session_file(tmp_path)} -> model "
        ), _system_message(result)
        card = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
        assert card.startswith("[ivy-dispatch] Specialist dispatch"), card


# ---------------------------------------------------------------------------
# 3. Critics and generic agents write nothing, even inside an active workflow
# ---------------------------------------------------------------------------


class TestCriticsAndGenericAgentsWriteNothing:
    @pytest.mark.parametrize(
        "agent_type",
        [
            "panther-ivy-plugin:g-plan-critic",
            "panther-ivy-plugin:g-fidelity-critic",
            "panther-ivy-plugin:g-knowledge-critic",
            "Explore",
            "general-purpose",
            "Plan",
        ],
    )
    def test_critics_and_generic_agents_write_nothing(self, tmp_path, agent_type):
        """Critics are covered by gate_dispatched; generic agents are 2000+ per corpus.

        Run WITH an active workflow present (not without) so this test
        actually exercises the agent-type gate -- without an active
        workflow, a specialist would ALSO no-op for an unrelated reason
        ("no active workflow"), and the test would pass for the wrong
        reason.
        """
        protocol_dir = tmp_path / "protocol-testing" / "bgp"
        protocol_dir.mkdir(parents=True)
        _seed_active_workflow(protocol_dir, "refine", "diagnose")

        result = _run(
            _dispatch_payload(agent_type), event="SubagentStop", tmp_path=tmp_path
        )

        assert result.returncode == 0, result.stderr
        assert "agent_dispatch_complete" not in result.stdout
        journal_file = protocol_dir / ".panther-ivy" / "workflow-journal.yaml"
        assert not journal_file.exists(), (
            f"critic/generic dispatch ({agent_type}) must not create a journal file"
        )

    def test_no_stderr_diagnostic_for_known_critic(self, tmp_path):
        """Known-excluded categories (critics, generic agents) are silent -- no stderr diagnostic.

        Flagging every one of the thousands of Explore/general-purpose
        dispatches would itself be noise. Only a genuinely unrecognized
        agent_type value should print to stderr (see
        TestUnrecognizedAgentType below).
        """
        protocol_dir = tmp_path / "protocol-testing" / "bgp"
        protocol_dir.mkdir(parents=True)
        _seed_active_workflow(protocol_dir, "refine", "diagnose")

        result = _run(
            _dispatch_payload("Explore"), event="SubagentStop", tmp_path=tmp_path
        )

        assert result.returncode == 0
        assert result.stderr == ""


# ---------------------------------------------------------------------------
# 4. Unrecognized agent_type -> envelope diagnostic, still a safe no-op
# ---------------------------------------------------------------------------


def _system_message(result: subprocess.CompletedProcess) -> str:
    """The envelope's ``systemMessage``, or ``""`` when the hook printed none.

    Since hook-review ticket 28 (site 5) the three identity diagnostics ride
    the envelope through ``push_warning`` instead of going to stderr. Stderr
    was the wrong channel by construction: the runtime shows it only on a
    non-zero exit, and this hook always exits 0 -- so every one of those
    diagnostics was written to nobody.
    """
    out = result.stdout.strip()
    if not out:
        return ""
    return json.loads(out.splitlines()[-1]).get("systemMessage", "")


class TestUnrecognizedAgentType:
    def test_unrecorded_value_with_agent_id_warns_through_the_envelope(
        self, tmp_path
    ):
        """A format mismatch must be visible, not silently absorbed.

        Fix round 1: renamed from
        ``test_unrecognized_value_prints_stderr_diagnostic``. This payload
        goes through ``_dispatch_payload()``, whose default sets
        ``agent_id: "a-1"`` -- an unmatched ``agent_type`` with ``agent_id``
        present classifies as ``unrecorded`` (``agent-dispatch.py``'s
        ``identity.kind == "unrecorded"`` branch), not ``unknown``. Both
        branches share the value and field name in their message text, so
        the original assertions (present before this rename) still hold;
        see ``test_unknown_value_without_agent_id_prints_exact_diagnostic``
        below for a test that actually pins the ``unknown`` branch.

        Silent absorption is exactly the failure mode
        (agent_dispatch_start firing 6 times in a 2.5 GB corpus) this hook
        exists to fix. The diagnostic must name both the value and which
        field it came from, so a future field-name change (see module
        docstring) is easy to spot from the transcript alone.
        """
        protocol_dir = tmp_path / "protocol-testing" / "bgp"
        protocol_dir.mkdir(parents=True)
        _seed_active_workflow(protocol_dir, "refine", "diagnose")

        result = _run(
            _dispatch_payload("mystery-agent"), event="SubagentStop", tmp_path=tmp_path
        )

        assert result.returncode == 0, result.stderr
        assert "agent_dispatch_complete" not in result.stdout
        message = _system_message(result)
        assert message.startswith("WARN: "), message
        assert "mystery-agent" in message
        assert "agent_type" in message
        journal_file = protocol_dir / ".panther-ivy" / "workflow-journal.yaml"
        assert not journal_file.exists()

    def test_unrecorded_value_via_subagent_type_names_that_field(self, tmp_path):
        """Fix round 1: renamed from a test that used to say "unrecognized".

        Same reclassification as the test above: ``agent_id`` defaults to
        present, so this exercises the ``unrecorded`` branch, not ``unknown``.
        """
        protocol_dir = tmp_path / "protocol-testing" / "bgp"
        protocol_dir.mkdir(parents=True)
        _seed_active_workflow(protocol_dir, "refine", "diagnose")

        payload = _dispatch_payload(subagent_type="mystery-agent")
        result = _run(payload, event="SubagentStop", tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        message = _system_message(result)
        assert "mystery-agent" in message
        assert "subagent_type" in message

    def test_unknown_value_without_agent_id_prints_exact_diagnostic(self, tmp_path):
        """Pins the ``unknown`` branch's exact wording (fix round 1).

        Both tests above pass ``agent_id`` implicitly via
        ``_dispatch_payload()``'s default, so they exercise ``unrecorded``
        (``agent-dispatch.py``'s ``unrecorded`` branch), not ``unknown``, even
        though their assertions are loose enough to pass either way. This
        test passes ``agent_id=None`` so ``classify()`` has no name-label
        evidence and falls through to ``unknown``, and asserts the FULL
        diagnostic line rather than a substring, so a future edit to either
        branch's wording cannot silently collapse the distinction again.
        """
        protocol_dir = tmp_path / "protocol-testing" / "bgp"
        protocol_dir.mkdir(parents=True)
        _seed_active_workflow(protocol_dir, "refine", "diagnose")

        payload = _dispatch_payload("mystery-agent", agent_id=None)
        result = _run(payload, event="SubagentStop", tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        assert "agent_dispatch_complete" not in result.stdout
        assert (
            "[ivy-dispatch] unrecognized agent_type='mystery-agent' "
            "(not on the plugin's roster)"
        ) in _system_message(result)
        journal_file = protocol_dir / ".panther-ivy" / "workflow-journal.yaml"
        assert not journal_file.exists()

    def test_a_stop_with_no_type_is_a_noop_line_not_a_warning(self, tmp_path):
        """A stop that carries an agent id and no type is an ordinary shape.

        The payload is the shape the session event log records for such a
        stop: an empty ``agent_type``, an agent id, the stop flag and an empty
        message. Warning on a shape this common would train the reader to skip
        the warning, so it gets a plain ``[ivy-noop]`` line, and only a real
        anomaly (no identity AND no ``agent_id`` to hint at one) rides as
        ``WARN``. The line says what the payload shows and nothing about what
        kind of agent stopped, because nothing in the payload says that.
        """
        result = _run(
            {
                "hook_event_name": "SubagentStop",
                "session_id": "s-1",
                "agent_id": "a0123456789abcdef",
                "agent_type": "",
                "stop_hook_active": False,
                "last_assistant_message": "",
            },
            event="SubagentStop",
            tmp_path=tmp_path,
        )

        assert result.returncode == 0, result.stderr
        assert "agent_dispatch_complete" not in result.stdout
        assert (
            _system_message(result)
            == "[ivy-noop] SubagentStop of a0123456…: no agent type carried"
        )

    def test_no_identity_and_no_agent_id_names_the_payload_keys(self, tmp_path):
        """A stop carrying nothing at all is the anomaly, and it warns.

        Fix-round-1 finding: silence here was indistinguishable from "the
        identity arrived nested or under a third spelling neither hedged
        field catches" -- exactly the failure mode this hook exists to
        avoid reproducing. Values are never logged (a payload may carry
        prompt text) -- only the keys, which is why this test asserts key
        names, not a `does not contain` check on anything sensitive.
        """
        payload = _dispatch_payload(agent_id=None)
        result = _run(payload, event="SubagentStop", tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        assert "agent_dispatch_complete" not in result.stdout
        message = _system_message(result)
        assert message.startswith("WARN: "), message
        assert "no agent identity" in message
        assert "hook_event_name" in message

    def test_nested_identity_is_no_longer_silently_invisible(self, tmp_path):
        """Regression test for the reviewer's exact repro (fix round 1).

        A payload carrying the identity nested under
        ``tool_input.subagent_type`` rather than top-level -- as the real
        Task-tool PostToolUse payload shape does for a DIFFERENT event
        (``render/workflow-aware-annotation.py`` reads exactly this shape,
        but on PostToolUse, not SubagentStart) -- is NOT fixed here
        (consulting nested fields is explicitly deferred to the final
        whole-branch review). What changed is observability: this must no
        longer produce silence indistinguishable from "no identity at all
        on this event". The payload-keys diagnostic makes `tool_input`
        visible, which is what turns an unresolvable-from-logs question
        into a self-answering one on the very first real dispatch of this
        shape. It carries no ``agent_id``, so it is the anomaly arm rather
        than the built-in one.
        """
        payload = {
            "hook_event_name": "SubagentStart",
            "tool_input": {"subagent_type": "panther-ivy-plugin:ivy-refiner-agent"},
        }
        result = _run(payload, event="SubagentStop", tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        # Still not fixed: the nested field is not consulted (deferred).
        assert "agent_dispatch_complete" not in result.stdout
        # But no longer silent: the diagnostic names the top-level keys,
        # and `tool_input` -- the key that actually held the identity -- is
        # now visible to the user.
        message = _system_message(result)
        assert "no agent identity" in message
        assert "tool_input" in message


# ---------------------------------------------------------------------------
# 6. PreToolUse start path, and Agent(name=...) type recovery
# ---------------------------------------------------------------------------


def _pretooluse_payload(
    subagent_type: str | None,
    *,
    name: str | None = None,
    session_id: str = "s-1",
    tool_name: str = "Agent",
) -> dict:
    """Build a PreToolUse-shaped payload for an ``Agent`` tool call.

    Unlike SubagentStart, PreToolUse carries the Agent tool's own arguments
    under ``tool_input``. That is precisely why the start event lives here: it
    is the only event on which ``subagent_type`` survives an
    ``Agent(name=..., subagent_type=...)`` dispatch.
    """
    tool_input: dict = {}
    if subagent_type is not None:
        tool_input["subagent_type"] = subagent_type
    if name is not None:
        tool_input["name"] = name
    return {
        "hook_event_name": "PreToolUse",
        "session_id": session_id,
        "tool_name": tool_name,
        "tool_input": tool_input,
    }


class TestPreToolUseStartPath:
    """The start event reads tool_input, where subagent_type actually exists."""

    def test_specialist_journalled_from_tool_input(self, tmp_path):
        protocol_dir = tmp_path / "protocol-testing" / "bgp"
        protocol_dir.mkdir(parents=True)
        _seed_active_workflow(protocol_dir, "refine", "diagnose")

        result = _run(
            _pretooluse_payload("panther-ivy-plugin:ivy-refiner-agent"),
            event="PreToolUse",
            tmp_path=tmp_path,
        )

        assert result.returncode == 0, result.stderr
        assert "agent_dispatch_start" in result.stdout

        entries = _journal_entries(protocol_dir)
        assert len(entries) == 1
        assert entries[0]["payload"]["kind"] == "agent_dispatch_start"
        assert entries[0]["payload"]["agent"] == "ivy-refiner-agent"

    def test_the_recovery_card_records_a_skip_or_an_abandon_as_an_escalation(self, tmp_path):
        """Skipping an agent or abandoning a phase is an operational choice, not a determination.

        The card tells the model to journal it as an `escalation` progress row,
        never as a `decision` row, which points at a determination.
        """
        protocol_dir = tmp_path / "protocol-testing" / "bgp"
        protocol_dir.mkdir(parents=True)
        _seed_active_workflow(protocol_dir, "refine", "diagnose")

        result = _run(
            _pretooluse_payload("panther-ivy-plugin:ivy-refiner-agent"),
            event="PreToolUse",
            tmp_path=tmp_path,
        )

        assert result.returncode == 0, result.stderr
        card = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
        menu = card.split("retry-manually | skip-this-agent | abandon-workflow-phase.", 1)[1]
        skip, abandon = menu.split("- abandon", 1)
        assert 'progress{kind: "escalation"' in skip, skip
        assert '"escalation"' in abandon.split("\n\n", 1)[0], abandon
        assert "decision" not in card, card

    def test_the_card_states_the_start_row_the_hook_appends(self, tmp_path):
        """The card's line on the start row says what the hook saw and does, then the act.

        It is a line of text for the model, so it opens with what the hook
        records and carries no word in capitals for emphasis.
        """
        result = _run(
            _recorded_agent_call("panther-ivy-plugin:ivy-refiner-agent"),
            event="PreToolUse",
            tmp_path=tmp_path,
        )

        assert result.returncode == 0, result.stderr
        card = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
        (line,) = [ln for ln in card.splitlines() if "agent_dispatch_start" in ln]
        assert line == (
            "1. This hook appends agent_dispatch_start at a specialist's dispatch; "
            "append none yourself."
        ), line
        assert not re.search(r"\b[A-Z]{2,}\b", line), line

    def test_non_agent_tool_is_noop(self, tmp_path):
        """A broader matcher must not route a Write through the dispatch recorder."""
        protocol_dir = tmp_path / "protocol-testing" / "bgp"
        protocol_dir.mkdir(parents=True)
        _seed_active_workflow(protocol_dir, "refine", "diagnose")

        result = _run(
            _pretooluse_payload(None, tool_name="Write"),
            event="PreToolUse",
            tmp_path=tmp_path,
        )

        assert result.returncode == 0, result.stderr
        assert "agent_dispatch_start" not in result.stdout
        assert _journal_entries(protocol_dir) == []


class TestNamedDispatchTypeRecovery:
    """The regression this hook's event move exists to fix.

    A real ``ivy-refiner-agent`` dispatched as ``Agent(name="bgp-verify-sweep",
    subagent_type=...)`` used to be logged as "not a plugin specialist", because
    SubagentStart/Stop carry the NAME in ``agent_type`` and the specialist type
    is not recoverable from those events. PreToolUse records the mapping; the
    stop event looks it up.
    """

    def test_stop_recovers_specialist_type_recorded_at_pretooluse(self, tmp_path):
        protocol_dir = tmp_path / "protocol-testing" / "bgp"
        protocol_dir.mkdir(parents=True)
        _seed_active_workflow(protocol_dir, "refine", "diagnose", session_id="s-42")

        start = _run(
            _pretooluse_payload(
                "panther-ivy-plugin:ivy-refiner-agent",
                name="bgp-verify-sweep",
                session_id="s-42",
            ),
            event="PreToolUse",
            tmp_path=tmp_path,
        )
        assert start.returncode == 0, start.stderr
        assert "agent_dispatch_start" in start.stdout

        # SubagentStop sees only the label -- exactly the payload shape that
        # produced "not a plugin specialist" before the registry existed.
        stop = _run(
            {
                "hook_event_name": "SubagentStop",
                "session_id": "s-42",
                "agent_id": "a-1",
                "agent_type": "bgp-verify-sweep",
            },
            event="SubagentStop",
            tmp_path=tmp_path,
        )

        assert stop.returncode == 0, stop.stderr
        assert _system_message(stop) == _stop_line(
            "ivy-refiner-agent", " (type recovered from name 'bgp-verify-sweep')"
        )

        kinds = [e["payload"]["kind"] for e in _journal_entries(protocol_dir)]
        assert kinds == ["agent_dispatch_start"]
        agents = {e["payload"]["agent"] for e in _journal_entries(protocol_dir)}
        assert agents == {"ivy-refiner-agent"}

    def test_named_stop_without_registry_entry_says_so(self, tmp_path):
        """No PreToolUse ran, so there is nothing to recover -- and it says which."""
        protocol_dir = tmp_path / "protocol-testing" / "bgp"
        protocol_dir.mkdir(parents=True)
        _seed_active_workflow(protocol_dir, "refine", "diagnose", session_id="s-99")

        result = _run(
            {
                "hook_event_name": "SubagentStop",
                "session_id": "s-99",
                "agent_id": "a-1",
                "agent_type": "never-registered",
            },
            event="SubagentStop",
            tmp_path=tmp_path,
        )

        assert result.returncode == 0, result.stderr
        assert "agent_dispatch_complete" not in result.stdout
        # The diagnostic rides the envelope, and says only what the stop
        # shows: no entry for the value. Whether a specialist ran without its
        # contract is stated as a condition.
        assert _system_message(result) == (
            "WARN: [ivy-dispatch] no dispatch-registry entry for "
            "agent_type='never-registered'; if it was a specialist dispatched "
            "by name, it ran without its contract | "
            "[ivy-noop] not a plugin specialist (never-registered)"
        )
        assert _journal_entries(protocol_dir) == []


def _recorded_agent_call(
    subagent_type: str | None,
    *,
    name: str | None = None,
    session_id: str = "s-rec",
) -> dict:
    """A PreToolUse payload for an ``Agent`` call, in the shape a session sends.

    The top-level keys are the ones the hook's own "payload keys" line lists
    for such a call, and ``tool_input`` holds the keys the session event log
    records for it: ``description``, ``prompt``, ``subagent_type``, and
    ``name`` when the call was made under one. A call that names no type has
    no ``subagent_type`` key at all, which ``None`` stands for here. Every
    value is neutral except the type, which is what the hook classifies.
    """
    tool_input = {
        "description": "a neutral task",
        "prompt": "neutral prompt text",
    }
    if subagent_type is not None:
        tool_input["subagent_type"] = subagent_type
    if name is not None:
        tool_input["name"] = name
    return {
        "cwd": "/neutral/cwd",
        "effort": "medium",
        "hook_event_name": "PreToolUse",
        "permission_mode": "default",
        "prompt_id": "prompt-0",
        "scratchpad_dir": "/neutral/scratchpad",
        "session_id": session_id,
        "tool_input": tool_input,
        "tool_name": "Agent",
        "tool_use_id": "toolu_neutral",
        "transcript_path": "/neutral/transcript.jsonl",
    }


# Types a session offers that are not the plugin's: the fork keyword, one of
# Claude Code's own agents, and another plugin's agent (which carries its own
# prefix, hence a colon).
_TYPES_OUTSIDE_THE_ROSTER = ["fork", "claude-code-guide", "feature-dev:code-explorer"]


class TestATypeOutsideTheRosterIsAnOrdinaryDispatch:
    """A type that is not the plugin's is known by rule, and draws no warning.

    Which such types exist depends on the plugins a session has installed, so
    no list can name them. A type without the plugin's prefix that is off the
    roster belongs to someone else; only a prefixed type off the roster is a
    name the plugin should have known.
    """

    @pytest.mark.parametrize("agent_type", _TYPES_OUTSIDE_THE_ROSTER)
    def test_its_dispatch_draws_the_plain_noop(self, tmp_path, agent_type):
        result = _run(
            _recorded_agent_call(agent_type), event="PreToolUse", tmp_path=tmp_path
        )

        assert result.returncode == 0, result.stderr
        assert (
            _system_message(result)
            == f"[ivy-noop] not a plugin specialist ({agent_type})"
        )

    @pytest.mark.parametrize("agent_type", _TYPES_OUTSIDE_THE_ROSTER)
    def test_a_label_the_registry_resolves_to_one_draws_no_warning_at_stop(
        self, tmp_path, agent_type
    ):
        """The stop carries the label; the registry gives back the type.

        A dispatch under a name starts and stops under that name, with an
        agent id built on it. The type the registry returns is a type, so the
        rule for a dispatched type applies to it too.
        """
        dispatch = _run(
            _recorded_agent_call(agent_type, name="row-probe"),
            event="PreToolUse",
            tmp_path=tmp_path,
        )
        assert dispatch.returncode == 0, dispatch.stderr

        stop = _run(
            {
                "hook_event_name": "SubagentStop",
                "session_id": "s-rec",
                "agent_id": "arow-probe-0123456789abcdef",
                "agent_type": "row-probe",
                "stop_hook_active": False,
                "last_assistant_message": "ok",
            },
            event="SubagentStop",
            tmp_path=tmp_path,
        )

        assert stop.returncode == 0, stop.stderr
        assert (
            _system_message(stop) == f"[ivy-noop] not a plugin specialist ({agent_type})"
        )

    def test_another_plugins_type_stops_quietly_with_no_entry(self, tmp_path):
        """A value that holds a colon is a type, so no entry is asked for.

        Another plugin's agent dispatched without a name stops under its
        type, and its dispatch files nothing. No dispatch runs here at all:
        the stop alone must read as an ordinary one.
        """
        stop = _run(
            _recorded_stop("feature-dev:code-explorer"),
            event="SubagentStop",
            tmp_path=tmp_path,
        )

        assert stop.returncode == 0, stop.stderr
        assert (
            _system_message(stop)
            == "[ivy-noop] not a plugin specialist (feature-dev:code-explorer)"
        )

    def test_a_prefixed_type_off_the_roster_still_warns_at_dispatch(self, tmp_path):
        """The plugin's own prefix on an unknown name is the anomaly that stays."""
        result = _run(
            _recorded_agent_call("panther-ivy-plugin:future-agent"),
            event="PreToolUse",
            tmp_path=tmp_path,
        )

        assert result.returncode == 0, result.stderr
        assert _system_message(result).startswith(
            "WARN: [ivy-dispatch] unrecognized "
            "agent_type='panther-ivy-plugin:future-agent'"
        )


def _registry(tmp_path: Path, session_id: str = "s-rec") -> dict[str, str]:
    """One session's dispatch registry as it lies on disk: file name to type."""
    slot = tmp_path / "observability" / "sessions" / session_id / "agent-dispatch"
    if not slot.is_dir():
        return {}
    return {
        entry.name: entry.read_text()
        for entry in slot.iterdir()
        if not entry.name.startswith(".") and not entry.name.endswith(".lock")
    }


def _recorded_stop(agent_type: str, agent_id: str = "a0123456789abcdef") -> dict:
    """A SubagentStop payload in the shape the session event log records.

    The default agent id is the shape of a dispatch made without a name; a
    dispatch under a name that starts as its label carries an id built on
    that label.
    """
    return {
        "hook_event_name": "SubagentStop",
        "session_id": "s-rec",
        "agent_id": agent_id,
        "agent_type": agent_type,
        "stop_hook_active": False,
        "last_assistant_message": "ok",
    }


class TestEveryCallIsFiledUnderTheValuesItsStartMayCarry:
    """The dispatch hook files the type it dispatched, named or not.

    A start and a stop carry one value. For a call made under a name that
    value is the label in an interactive session and the type in a headless
    one, and a fork starts under ``fork`` whatever its name. So the type is
    filed under the label, when there is one, and under the type itself.

    A type that holds a colon is the exception: it files nothing. A label
    cannot hold a colon, so such a value is known to be a type by its shape,
    and the store would file it under the name a label spelled with an
    underscore in the colon's place gets.
    """

    def test_an_unnamed_call_is_filed_under_its_type(self, tmp_path):
        result = _run(
            _recorded_agent_call("Explore"), event="PreToolUse", tmp_path=tmp_path
        )

        assert result.returncode == 0, result.stderr
        assert _registry(tmp_path) == {"Explore": "Explore"}

    def test_a_named_call_is_filed_under_its_label_and_its_type(self, tmp_path):
        result = _run(
            _recorded_agent_call("claude-code-guide", name="row-builtin"),
            event="PreToolUse",
            tmp_path=tmp_path,
        )

        assert result.returncode == 0, result.stderr
        assert _registry(tmp_path) == {
            "row-builtin": "claude-code-guide",
            "claude-code-guide": "claude-code-guide",
        }

    @pytest.mark.parametrize("agent_type", ["claude", "claude-code-guide", "fork"])
    def test_an_unnamed_type_off_the_roster_stops_quietly(self, tmp_path, agent_type):
        """One of Claude Code's own agents, or a fork, dispatched by type alone.

        Its stop carries the type and an agent id of the unnamed shape. The
        entry its dispatch left says what the value is, so the stop is an
        ordinary one and not a value nothing recorded.
        """
        dispatch = _run(
            _recorded_agent_call(agent_type), event="PreToolUse", tmp_path=tmp_path
        )
        assert dispatch.returncode == 0, dispatch.stderr

        stop = _run(_recorded_stop(agent_type), event="SubagentStop", tmp_path=tmp_path)

        assert stop.returncode == 0, stop.stderr
        assert (
            _system_message(stop) == f"[ivy-noop] not a plugin specialist ({agent_type})"
        )

    @pytest.mark.parametrize("agent_type", ["Explore", "general-purpose", "Plan"])
    def test_a_type_claude_code_ships_stops_quietly_through_its_entry(
        self, tmp_path, agent_type
    ):
        """No list names these three: their entry is what makes the stop ordinary."""
        dispatch = _run(
            _recorded_agent_call(agent_type), event="PreToolUse", tmp_path=tmp_path
        )
        assert dispatch.returncode == 0, dispatch.stderr

        stop = _run(_recorded_stop(agent_type), event="SubagentStop", tmp_path=tmp_path)

        assert stop.returncode == 0, stop.stderr
        assert (
            _system_message(stop) == f"[ivy-noop] not a plugin specialist ({agent_type})"
        )

    @pytest.mark.parametrize("agent_type", ["Explore", "general-purpose", "Plan"])
    def test_a_type_claude_code_ships_with_no_entry_draws_the_loud_line(
        self, tmp_path, agent_type
    ):
        """A stop whose dispatch filed nothing is reported, whatever it spells.

        No dispatch runs here. The stop carries a bare value the registry
        holds nothing for, which is the one anomaly that stays loud: for one
        of these types it reports that no dispatch of the session filed it.
        """
        stop = _run(_recorded_stop(agent_type), event="SubagentStop", tmp_path=tmp_path)

        assert stop.returncode == 0, stop.stderr
        assert _system_message(stop) == (
            "WARN: [ivy-dispatch] no dispatch-registry entry for "
            f"agent_type={agent_type!r}; if it was a specialist dispatched "
            "by name, it ran without its contract | "
            f"[ivy-noop] not a plugin specialist ({agent_type})"
        )

    def test_a_fork_under_a_name_stops_quietly_under_fork(self, tmp_path):
        """A fork starts and stops as ``fork``, with or without a name."""
        dispatch = _run(
            _recorded_agent_call("fork", name="row-fork"),
            event="PreToolUse",
            tmp_path=tmp_path,
        )
        assert dispatch.returncode == 0, dispatch.stderr

        stop = _run(_recorded_stop("fork"), event="SubagentStop", tmp_path=tmp_path)

        assert stop.returncode == 0, stop.stderr
        assert _system_message(stop) == "[ivy-noop] not a plugin specialist (fork)"

    def test_a_type_that_holds_a_colon_files_nothing(self, tmp_path):
        result = _run(
            _recorded_agent_call("feature-dev:code-explorer"),
            event="PreToolUse",
            tmp_path=tmp_path,
        )

        assert result.returncode == 0, result.stderr
        assert _registry(tmp_path) == {}

    def test_a_label_keeps_its_entry_when_a_type_spelled_like_it_is_dispatched(
        self, tmp_path
    ):
        """A colon and an underscore make the same file name, and must not meet.

        A specialist runs under a label that differs from another plugin's
        type only by ``_`` where the type has ``:``. Dispatching that type
        afterwards must leave the label's entry alone, or the specialist's
        stop would be read as the other plugin's agent and go unchecked.
        """
        specialist = "panther-ivy-plugin:ivy-refiner-agent"
        _run(
            _recorded_agent_call(specialist, name="feature-dev_code-explorer"),
            event="PreToolUse",
            tmp_path=tmp_path,
        )
        _run(
            _recorded_agent_call("feature-dev:code-explorer"),
            event="PreToolUse",
            tmp_path=tmp_path,
        )

        assert _registry(tmp_path) == {"feature-dev_code-explorer": specialist}


class TestACallWithNoTypeIsTheDefaultAgent:
    """An ``Agent`` call may name no type, and then starts the default agent.

    The session event log records what such a call starts under: the default
    agent's type, ``general-purpose``, when the call has no name, and the
    label when it has one. The dispatch itself carries no type to read, so
    the hook spells the default one, files the call under it, and treats the
    dispatch as it treats any agent the plugin owes nothing.
    """

    def test_its_dispatch_is_the_plain_noop_and_not_a_warning(self, tmp_path):
        result = _run(_recorded_agent_call(None), event="PreToolUse", tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        assert (
            _system_message(result)
            == "[ivy-noop] not a plugin specialist (general-purpose)"
        )

    def test_it_is_filed_under_the_default_type(self, tmp_path):
        result = _run(_recorded_agent_call(None), event="PreToolUse", tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        assert _registry(tmp_path) == {"general-purpose": "general-purpose"}

    def test_under_a_name_it_is_filed_under_the_label_too_and_stops_quietly(
        self, tmp_path
    ):
        """Under a name the start and the stop carry the label, not the type."""
        dispatch = _run(
            _recorded_agent_call(None, name="row-default"),
            event="PreToolUse",
            tmp_path=tmp_path,
        )
        assert dispatch.returncode == 0, dispatch.stderr
        assert _registry(tmp_path) == {
            "row-default": "general-purpose",
            "general-purpose": "general-purpose",
        }

        stop = _run(
            _recorded_stop("row-default", agent_id="arow-default-0123456789abcdef"),
            event="SubagentStop",
            tmp_path=tmp_path,
        )

        assert stop.returncode == 0, stop.stderr
        assert (
            _system_message(stop)
            == "[ivy-noop] not a plugin specialist (general-purpose)"
        )


class TestAWorkflowToolAgentStopsQuietly:
    def test_its_stop_draws_the_plain_noop(self, tmp_path):
        """An agent the Workflow tool starts has no registry entry to miss.

        The stop is the shape the session event log records for one: the
        runtime's type name, an agent id, the stop flag and a message. No
        ``Agent`` call ran for it, so a missing entry is its ordinary state.
        """
        result = _run(
            {
                "hook_event_name": "SubagentStop",
                "session_id": "s-rec",
                "agent_id": "a0123456789abcdef",
                "agent_type": "workflow-subagent",
                "stop_hook_active": False,
                "last_assistant_message": "ok",
            },
            event="SubagentStop",
            tmp_path=tmp_path,
        )

        assert result.returncode == 0, result.stderr
        assert (
            _system_message(result)
            == "[ivy-noop] not a plugin specialist (workflow-subagent)"
        )


def _critic_payload(description: str, prompt: str = "") -> dict:
    """A PreToolUse payload for a gate-critic ``Agent`` dispatch."""
    return {
        "hook_event_name": "PreToolUse",
        "session_id": "s-gate",
        "tool_name": "Agent",
        "tool_input": {
            "subagent_type": "panther-ivy-plugin:g-fidelity-critic",
            "description": description,
            "prompt": prompt,
        },
    }


def _gate_dispatched(protocol_dir: Path) -> list[dict]:
    return [
        e for e in _journal_entries(protocol_dir) if e.get("type") == "gate_dispatched"
    ]


def test_the_only_gate_journalled_at_its_fan_out_is_g0():
    """`_JOURNALLED_GATES` records FAN-OUTS, and the others are recorded at their trigger.

    Ticket 15's ruling 2 (landed by hook-review ticket 33): one writer per gate.
    `record/phase-gates.py` writes g1, g7 and g8 when a `set` ends the phase each judges and
    `record/turn-end.py` writes g6 at a turn end with a fresh batch, so adding
    either here would give that gate a second writer at its fan-out. Read off
    the AST so this file stays subprocess-only.
    """
    import ast

    tree = ast.parse(HOOK.read_text())
    values = [
        node.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(getattr(t, "id", None) == "_JOURNALLED_GATES" for t in node.targets)
    ]
    assert len(values) == 1, "_JOURNALLED_GATES is no longer one module-level assignment"
    call = values[0]
    assert isinstance(call, ast.Call) and getattr(call.func, "id", None) == "frozenset"
    assert ast.literal_eval(call.args[0]) == {"g0"}


class TestAGateRecordedAtItsTriggerIsNotRecordedAgain:
    @pytest.mark.parametrize("gate", ["g7", "g8"])
    def test_a_triage_gates_critic_binds_the_row_and_writes_none(self, tmp_path, gate):
        """The phase write recorded the gate; the fan-out answers that row."""
        protocol_dir = _minip(tmp_path, [_owed(gate)], workflow=False)

        result = _run(_critic(f"{gate.upper()} critic 1"), event="PreToolUse", tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        assert len(_gate_dispatched(protocol_dir)) == 1
        assert "recorded 1 tally binding" in _envelope(result)["systemMessage"]

    @pytest.mark.parametrize("gate", ["g7", "g8"])
    def test_a_triage_gate_no_row_owes_votes_unrecorded_and_says_so(self, tmp_path, gate):
        protocol_dir = _minip(tmp_path, [])

        result = _run(_critic(f"{gate.upper()} critic 1"), event="PreToolUse", tmp_path=tmp_path)

        assert _gate_dispatched(protocol_dir) == []
        assert f"recorded 1 unbound {gate.upper()} tally" in _envelope(result)["systemMessage"]

    def test_a_gate_with_its_own_writer_is_still_not_double_recorded(self, tmp_path):
        """g2 is written by posttooluse/gates; this hook must stay out of it."""
        protocol_dir = tmp_path / "protocol-testing" / "bgp"
        protocol_dir.mkdir(parents=True)
        _seed_active_workflow(protocol_dir, "refine", "diagnose", session_id="s-gate")

        result = _run(
            _critic_payload("G2 critic"), event="PreToolUse", tmp_path=tmp_path
        )

        assert result.returncode == 0, result.stderr
        assert _gate_dispatched(protocol_dir) == []


class TestAMissingCParser:
    """The G0 branch's plan-file read lets the missing-parser error through.

    Any other failure there still writes the dispatch row with no plan file,
    and pushes one warning naming the function and the exception, so a failed
    read no longer looks like a plan that names none. A PyYAML with no C
    parser is an install every journal read shares, so it reaches the crash
    guard, which names it.
    """

    _WARNING = (
        "[ivy-dispatch] _journal_gate_dispatched: the last plan_approved row was "
        "not read (ValueError: torn yaml); gate_dispatched g0 written with no plan file"
    )

    @classmethod
    def _g0(cls, monkeypatch, tmp_path, entries):
        """Load the hook with a G0 context and a journal read that runs ``entries``.

        Returns the module and the list the patched ``append_journal_event``
        fills with each payload it was given.
        """
        import types

        dispatch = cls._dispatch(monkeypatch)
        ctx = types.SimpleNamespace(
            protocol_dir=str(tmp_path), workflow="build", phase="1"
        )
        monkeypatch.setattr(
            dispatch,
            "WorkflowContext",
            types.SimpleNamespace(current=lambda session_id=None: ctx),
        )
        appended: list[dict] = []
        monkeypatch.setattr(
            dispatch,
            "append_journal_event",
            lambda _dir, _type, payload, *_a, **_k: appended.append(payload) or True,
        )
        monkeypatch.setattr(dispatch, "load_entries", entries)
        return dispatch, appended

    @staticmethod
    def _dispatch(monkeypatch):
        import importlib.util

        monkeypatch.syspath_prepend(str(HOOK.parents[1]))
        spec = importlib.util.spec_from_file_location("agent_dispatch_under_test", HOOK)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_the_missing_parser_error_passes_and_another_is_still_caught(
        self, monkeypatch, tmp_path
    ):
        import types

        dispatch = self._dispatch(monkeypatch)
        missing = dispatch.JournalParserMissingError
        ctx = types.SimpleNamespace(protocol_dir=str(tmp_path), workflow="build", phase="1")
        monkeypatch.setattr(
            dispatch,
            "WorkflowContext",
            types.SimpleNamespace(current=lambda session_id=None: ctx),
        )
        appended: list[dict] = []
        monkeypatch.setattr(
            dispatch,
            "append_journal_event",
            lambda _dir, _type, payload, *_a, **_k: appended.append(payload) or True,
        )
        monkeypatch.setattr(dispatch, "emit_hook_output", lambda *_a, **_k: None)
        failure: list[Exception] = [ValueError("torn yaml")]

        def entries(_path):
            raise failure[0]

        monkeypatch.setattr(dispatch, "load_entries", entries)
        dispatch._journal_gate_dispatched("g0", "sess-c-parser")
        assert [p["artifact"] for p in appended] == [None]

        failure[0] = missing("no C parser")
        with pytest.raises(missing):
            dispatch._journal_gate_dispatched("g0", "sess-c-parser")
        assert len(appended) == 1, "nothing is written when the journal cannot be read"

    def test_a_failed_read_pushes_one_warning_and_still_writes_the_row(
        self, monkeypatch, tmp_path
    ):
        """The warning names the function and the exception, word for word."""

        def entries(_path):
            raise ValueError("torn yaml")

        dispatch, appended = self._g0(monkeypatch, tmp_path, entries)
        warned: list[str] = []
        monkeypatch.setattr(dispatch, "push_warning", warned.append)
        monkeypatch.setattr(dispatch, "emit_hook_output", lambda *_a, **_k: None)

        dispatch._journal_gate_dispatched("g0", "sess-g0-read")

        assert warned == [self._WARNING]
        assert [p["artifact"] for p in appended] == [None]

    def test_the_failed_read_warning_reaches_the_runs_emitted_line(
        self, monkeypatch, tmp_path, capsys
    ):
        """The branch emits after the read, so the warning rides that user line."""

        def entries(_path):
            raise ValueError("torn yaml")

        dispatch, appended = self._g0(monkeypatch, tmp_path, entries)

        dispatch._journal_gate_dispatched("g0", "sess-g0-read")

        line = json.loads(capsys.readouterr().out)["systemMessage"]
        assert self._WARNING in line
        assert "[ivy-gate] gate_dispatched appended to journal" in line
        assert len(appended) == 1

    @pytest.mark.parametrize(
        ("rows", "artifact"),
        [
            ([], None),
            (
                [{"type": "plan_approved", "payload": {"plan_file": "/plans/p.md"}}],
                "/plans/p.md",
            ),
        ],
        ids=["no-plan-approved-row", "a-plan-file"],
    )
    def test_a_read_that_succeeds_pushes_no_warning(
        self, monkeypatch, tmp_path, rows, artifact
    ):
        """A journal with no plan file is not a failure, and says nothing."""
        dispatch, appended = self._g0(monkeypatch, tmp_path, lambda _path: rows)
        warned: list[str] = []
        monkeypatch.setattr(dispatch, "push_warning", warned.append)
        monkeypatch.setattr(dispatch, "emit_hook_output", lambda *_a, **_k: None)

        dispatch._journal_gate_dispatched("g0", "sess-g0-read")

        assert warned == []
        assert [p["artifact"] for p in appended] == [artifact]


# ---------------------------------------------------------------------------
# A gate owed or held on the workflow's protocol refuses a gated specialist
# ---------------------------------------------------------------------------
#
# The orchestrator drains an owed gate before it dispatches a specialist on that
# protocol, and asks the user accept or fix when a gate did not vote SOUND. This
# hook is the backstop for a turn that skips either: it refuses the dispatch,
# and the refused call writes no start row. It reads the home of this session's
# own active-workflow flag, so with no workflow it has nothing to read.


def _minutes_ago(minutes: int) -> str:
    from datetime import timedelta

    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()


def _gate_row(
    kind: str, gate: str, minutes: int, *, session_id: str | None = "s-1", **payload
) -> dict:
    row = {
        "ts": _minutes_ago(minutes),
        "type": kind,
        "workflow": "refine",
        "phase": "3",
        "payload": {"gate": gate, **payload},
        "event_id": f"{kind[:6]}-{gate}-{minutes}",
    }
    if session_id is not None:
        row["session_id"] = session_id
    return row


def _owed(gate: str = "g2", minutes: int = 10, **kw) -> dict:
    return _gate_row(
        "gate_dispatched", gate, minutes, trigger="test", artifact="minip_stack/x.ivy", **kw
    )


def _verdict_row(gate: str, minutes: int, verdict: str, **payload) -> dict:
    payload.setdefault("vote", "2-of-3")
    return _gate_row("gate_verdict", gate, minutes, session_id=None, verdict=verdict, **payload)


def _seed_journal(protocol_dir: Path, rows: list[dict]) -> None:
    state_dir = protocol_dir / ".panther-ivy"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "workflow-journal.yaml").write_text(yaml.safe_dump(rows))


def _minip(tmp_path: Path, rows: list[dict], *, workflow: bool = True) -> Path:
    protocol_dir = tmp_path / "protocol-testing" / "minip"
    protocol_dir.mkdir(parents=True)
    if workflow:
        _seed_active_workflow(protocol_dir, "review", "0")
    _seed_journal(protocol_dir, rows)
    return protocol_dir


def _envelope(result: subprocess.CompletedProcess) -> dict:
    return json.loads(result.stdout.strip().splitlines()[-1])


def _denied(result: subprocess.CompletedProcess) -> bool:
    hso = _envelope(result).get("hookSpecificOutput") or {}
    return hso.get("permissionDecision") == "deny"


def _starts(protocol_dir: Path) -> list[dict]:
    return [
        e
        for e in _journal_entries(protocol_dir)
        if (e.get("payload") or {}).get("kind") == "agent_dispatch_start"
    ]


class TestAGateRefusesAGatedSpecialist:
    @pytest.mark.parametrize(
        "agent",
        ["ivy-refiner-agent", "ivy-builder-agent", "ivy-reviewer-agent", "ivy-experimenter-agent"],
    )
    def test_an_owed_gate_refuses_the_dispatch(self, tmp_path, agent):
        protocol_dir = _minip(tmp_path, [_owed("g2")])

        result = _run(
            _pretooluse_payload(f"panther-ivy-plugin:{agent}"), event="PreToolUse", tmp_path=tmp_path
        )

        assert result.returncode == 0, result.stderr
        assert _denied(result)
        reason = _envelope(result)["hookSpecificOutput"]["permissionDecisionReason"]
        assert "g2" in reason and "minip_stack/x.ivy" in reason
        assert "fan it out" in reason
        assert _starts(protocol_dir) == [], "a refused dispatch wrote a start row"
        bar_file = _session_file(tmp_path, "s-1")
        assert not bar_file.exists(), "a refused dispatch named a specialist"

    def test_a_held_gate_refuses_the_dispatch_and_names_the_question(self, tmp_path):
        protocol_dir = _minip(
            tmp_path,
            [_owed("g2", 30), _verdict_row("g2", 20, "abstain", tally="SOUND/SOUND/UNSOUND")],
        )

        result = _run(
            _pretooluse_payload("ivy-reviewer-agent"), event="PreToolUse", tmp_path=tmp_path
        )

        assert _denied(result)
        reason = _envelope(result)["hookSpecificOutput"]["permissionDecisionReason"]
        assert "g2" in reason and "abstain" in reason.lower()
        assert "SOUND/SOUND/UNSOUND" in reason
        assert "accept or fix" in reason
        assert _starts(protocol_dir) == []

    def test_the_users_line_names_the_refusal(self, tmp_path):
        _minip(tmp_path, [_owed("g2")])

        result = _run(
            _pretooluse_payload("ivy-reviewer-agent"), event="PreToolUse", tmp_path=tmp_path
        )

        message = _envelope(result)["systemMessage"]
        assert message.startswith("[ivy-dispatch] refused ivy-reviewer-agent on minip")
        assert "g2 owed" in message

    def test_a_vote_on_one_file_leaves_the_other_to_refuse(self, tmp_path):
        first, second = _owed("g2", 30), _owed("g2", 20)
        first["payload"]["artifact"] = "minip_stack/a.ivy"
        vote = _verdict_row("g2", 10, "sound", dispatch_event_id=second["event_id"])
        _minip(tmp_path, [first, second, vote])

        result = _run(
            _pretooluse_payload("ivy-builder-agent"), event="PreToolUse", tmp_path=tmp_path
        )

        assert _denied(result)
        assert "minip_stack/a.ivy" in _reason(result) and "x.ivy" not in _reason(result)
        assert _envelope(result)["systemMessage"].endswith("on minip: g2 owed on a.ivy")

    @pytest.mark.parametrize("ticket, refused", [(True, False), (False, True)])
    def test_a_trace_review_its_ticket_refuses_does_not_refuse_the_repairer(
        self, tmp_path, ticket, refused
    ):
        """Its critics cannot run before the repair, so it cannot come first."""
        protocol_dir = _minip(tmp_path, [_owed("g5")])
        if ticket:
            _gap_ticket(protocol_dir, 1, "g5")

        result = _run(
            _pretooluse_payload("ivy-refiner-agent"), event="PreToolUse", tmp_path=tmp_path
        )

        assert _denied(result) is refused

    @pytest.mark.parametrize(
        "rows",
        [
            pytest.param([_owed("g2", 30), _verdict_row("g2", 20, "sound")], id="sound"),
            pytest.param(
                [
                    _owed("g2", 30),
                    _verdict_row("g2", 20, "abstain"),
                    _verdict_row("g2", 10, "unsound", vote="user", tier="user", answer="fix"),
                ],
                id="answered-fix",
            ),
            pytest.param([_owed("g2", 60 * 3)], id="owed-gone-stale"),
            pytest.param([_owed("g2", 10, session_id="s-peer")], id="a-peers-gate"),
            pytest.param([_owed("g7"), _owed("g8")], id="triages-gates-owed"),
            pytest.param(
                [
                    _owed("g7", 30),
                    _verdict_row("g7", 20, "unsound"),
                    _owed("g8", 30),
                    _verdict_row("g8", 20, "abstain"),
                ],
                id="triages-gates-not-sound",
            ),
            pytest.param([], id="nothing"),
        ],
    )
    def test_a_cleared_protocol_lets_the_dispatch_through(self, tmp_path, rows):
        protocol_dir = _minip(tmp_path, rows)

        result = _run(
            _pretooluse_payload("ivy-reviewer-agent"), event="PreToolUse", tmp_path=tmp_path
        )

        assert not _denied(result)
        assert len(_starts(protocol_dir)) == 1

    @pytest.mark.parametrize(
        "agent",
        [
            "ivy-triage-agent",
            "ivy-meta-agent",
            "g-fidelity-critic",
            "Explore",
        ],
    )
    def test_an_agent_outside_the_gated_set_is_never_refused(self, tmp_path, agent):
        """The critics are what drains the gate; triage repairs the tools."""
        _minip(tmp_path, [_owed("g2"), _owed("g3", 20)])

        result = _run(
            _pretooluse_payload(agent), event="PreToolUse", tmp_path=tmp_path
        )

        assert result.returncode == 0, result.stderr
        assert not _denied(result)

    def test_with_no_active_workflow_nothing_is_read_and_nothing_refused(self, tmp_path):
        _minip(tmp_path, [_owed("g2")], workflow=False)

        result = _run(
            _pretooluse_payload("ivy-reviewer-agent"), event="PreToolUse", tmp_path=tmp_path
        )

        assert not _denied(result)

    def test_a_payload_naming_no_session_is_not_refused(self, tmp_path, monkeypatch):
        """Without the payload's own id the hook cannot tell its gates from a peer's.

        The environment names the flag's session, so the workflow still resolves: only the
        payload's own id may decide whose gates these are, never an ambient one.
        """
        monkeypatch.setenv("IVY_SESSION_ID", "s-1")
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s-1")
        _minip(tmp_path, [_owed("g2")])
        payload = _pretooluse_payload("ivy-reviewer-agent")
        payload.pop("session_id")

        result = _run(payload, event="PreToolUse", tmp_path=tmp_path)

        assert not _denied(result)

    @pytest.mark.parametrize("text", [b"{not: [a list", b"- caf\xe9\n"], ids=["yaml", "utf-8"])
    def test_an_unreadable_journal_lets_the_dispatch_through_and_says_so(self, tmp_path, text):
        protocol_dir = _minip(tmp_path, [])
        (protocol_dir / ".panther-ivy" / "workflow-journal.yaml").write_bytes(text)

        result = _run(
            _pretooluse_payload("ivy-reviewer-agent"), event="PreToolUse", tmp_path=tmp_path
        )

        assert result.returncode == 0, result.stderr
        assert not _denied(result)
        assert "gate read failed" in _envelope(result)["systemMessage"]

    def test_a_journal_link_that_leads_nowhere_lets_the_dispatch_through_and_says_so(self, tmp_path):
        journal = _minip(tmp_path, []) / ".panther-ivy" / "workflow-journal.yaml"
        journal.unlink()
        journal.symlink_to(tmp_path / "gone.yaml")

        result = _run(
            _pretooluse_payload("ivy-reviewer-agent"), event="PreToolUse", tmp_path=tmp_path
        )

        assert result.returncode == 0, result.stderr
        assert not _denied(result)
        assert "gate read failed (JournalUnreadableError: " in _envelope(result)["systemMessage"]

    def test_the_stop_event_is_never_refused(self, tmp_path):
        _minip(tmp_path, [_owed("g2")])

        result = _run(
            _dispatch_payload("ivy-reviewer-agent"), event="SubagentStop", tmp_path=tmp_path
        )

        assert not _denied(result)


# ---------------------------------------------------------------------------
# A gate's GAP tickets refuse its next run
# ---------------------------------------------------------------------------
#
# An UNSOUND vote of G1-G5 opens a GAP work ticket per finding. While any of a
# gate's tickets in the home is open and not deferred, a critic dispatched for
# that gate on the file the vote judged is refused before its tally opens, so a
# refused fan-out leaves no half-open tally behind. A ticket whose judged file is
# not known, as with those `_gap_ticket` writes, refuses its gate on every file. The
# four specialists are not refused by the tickets: the user's "fix" answer still
# sends the repairer.


def _gap_ticket(protocol_dir: Path, n: int, gate: str = "g2", **fields) -> str:
    """Write a GAP ticket shaped as the gate tally writer writes it; return its id."""
    tid = f"t-{n:012x}"
    folder = protocol_dir / ".panther-ivy" / "tickets"
    folder.mkdir(parents=True, exist_ok=True)
    row = {"home": protocol_dir.name, "event_id": "v-unsound"}
    ticket = {
        "id": tid,
        "kind": "work",
        "text": f"[GAP: #201] a missing guard at minip_stack/x.ivy:3 ({gate.upper()} UNSOUND)",
        "opened_at": "2026-10-12T07:00:00+00:00",
        "opened_by": "gate_tally_writer",
        "blockers": [],
        "notes": [],
        "history": [],
        "opener": {"kind": "journal_row", **row},
        "opened_citations": [
            {
                "kind": "journal_row",
                "pointer": row,
                "attached_at": "2026-10-12T07:00:00+00:00",
                "attached_by": "s-1",
                "at_settling": True,
                "note": f"the {gate.upper()} gate_verdict",
                "payload_copy": {"gate": gate, "verdict": "unsound", "vote": "2-of-3"},
            }
        ],
    }
    ticket.update(fields)
    (folder / f"{tid}.yaml").write_text(yaml.safe_dump(ticket))
    return tid


def _critic(description: str, session_id: str | None = "s-1") -> dict:
    payload = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Agent",
        "tool_input": {
            "subagent_type": "panther-ivy-plugin:g-fidelity-critic",
            "description": description,
            "prompt": "gate_rubric=references/critic_prompts/g2_modeling.md",
        },
    }
    if session_id is not None:
        payload["session_id"] = session_id
    return payload


def _tallies(tmp_path: Path) -> list[Path]:
    """Every gate's tally the run left anywhere in the sandbox: ``gate-tally/<gate>.json``."""
    return sorted(p for p in tmp_path.rglob("gate-tally/*.json") if p.is_file())


def _reason(result: subprocess.CompletedProcess) -> str:
    return _envelope(result)["hookSpecificOutput"]["permissionDecisionReason"]


class TestAGapTicketRefusesTheGatesReRun:
    def test_an_open_gap_ticket_refuses_its_gates_critic(self, tmp_path):
        protocol_dir = _minip(tmp_path, [])
        tid = _gap_ticket(protocol_dir, 1)

        result = _run(_critic("G2 critic 1"), event="PreToolUse", tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        assert _denied(result)
        assert tid in _reason(result)
        assert _tallies(tmp_path) == [], "a refused critic opened a tally"

    def test_the_users_line_names_the_gate_the_home_and_the_tickets(self, tmp_path):
        protocol_dir = _minip(tmp_path, [])
        tid = _gap_ticket(protocol_dir, 1)

        result = _run(_critic("G2 critic 1"), event="PreToolUse", tmp_path=tmp_path)

        message = _envelope(result)["systemMessage"]
        assert message.startswith("[ivy-dispatch] refused g2 re-run on minip: 1 open GAP ticket")
        assert tid in message

    def test_the_reason_names_every_ticket_and_both_ways_out(self, tmp_path):
        protocol_dir = _minip(tmp_path, [])
        first = _gap_ticket(protocol_dir, 1)
        second = _gap_ticket(protocol_dir, 2)

        reason = _reason(_run(_critic("G2 critic 1"), event="PreToolUse", tmp_path=tmp_path))

        assert first in reason and second in reason
        assert 'act="claim"' in reason
        assert 'act="close"' in reason and '"word": "done"' in reason
        assert 'act="defer"' in reason and '"by": "user"' in reason and '"record_id"' in reason
        assert "Only the user defers" in reason
        assert 'protocol="minip"' in reason

    def test_every_critic_of_the_fan_out_is_refused_and_no_tally_opens(self, tmp_path):
        protocol_dir = _minip(tmp_path, [])
        _gap_ticket(protocol_dir, 1)

        results = [
            _run(_critic(f"G2 critic {n}"), event="PreToolUse", tmp_path=tmp_path)
            for n in (1, 2, 3)
        ]

        assert all(_denied(r) for r in results)
        assert _tallies(tmp_path) == []

    def test_a_critic_of_another_gate_runs_and_opens_its_tally(self, tmp_path):
        """The control for the tally check: an allowed critic does leave a tally file."""
        protocol_dir = _minip(tmp_path, [])
        _gap_ticket(protocol_dir, 1, "g2")

        result = _run(_critic("G3 critic 1"), event="PreToolUse", tmp_path=tmp_path)

        assert result.returncode == 0, result.stderr
        assert not _denied(result)
        assert _tallies(tmp_path) != []

    @pytest.mark.parametrize(
        "fields",
        [
            pytest.param(
                {"close": {"by": "holder", "at": "2026-10-12T08:00:00+00:00", "word": "done"}},
                id="closed",
            ),
            pytest.param({"deferral": {"on": "2026-10-12", "citations": []}}, id="deferred"),
        ],
    )
    def test_a_cleared_ticket_lets_the_re_run_through(self, tmp_path, fields):
        protocol_dir = _minip(tmp_path, [])
        _gap_ticket(protocol_dir, 1, **fields)

        result = _run(_critic("G2 critic 1"), event="PreToolUse", tmp_path=tmp_path)

        assert not _denied(result)

    def test_a_gap_ticket_never_refuses_the_specialist_a_fix_sends(self, tmp_path):
        protocol_dir = _minip(
            tmp_path,
            [
                _owed("g2", 30),
                _verdict_row("g2", 20, "unsound", tally="UNSOUND/UNSOUND/SOUND"),
                _verdict_row("g2", 10, "unsound", vote="user", tier="user", answer="fix"),
            ],
        )
        _gap_ticket(protocol_dir, 1)

        result = _run(
            _pretooluse_payload("ivy-refiner-agent"), event="PreToolUse", tmp_path=tmp_path
        )

        assert not _denied(result)
        assert len(_starts(protocol_dir)) == 1

    @pytest.mark.parametrize("gate", ["g0", "g6", "g7"])
    def test_a_gate_that_opens_no_gap_ticket_is_never_refused(self, tmp_path, gate):
        protocol_dir = _minip(tmp_path, [])
        _gap_ticket(protocol_dir, 1, gate)

        result = _run(_critic(f"{gate.upper()} critic 1"), event="PreToolUse", tmp_path=tmp_path)

        assert not _denied(result)

    def test_with_no_active_workflow_and_no_dispatch_row_no_critic_is_refused(self, tmp_path):
        protocol_dir = _minip(tmp_path, [], workflow=False)
        _gap_ticket(protocol_dir, 1)

        result = _run(_critic("G2 critic 1"), event="PreToolUse", tmp_path=tmp_path)

        assert not _denied(result)

    def test_a_critic_payload_naming_no_session_is_not_refused(self, tmp_path, monkeypatch):
        monkeypatch.setenv("IVY_SESSION_ID", "s-1")
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s-1")
        protocol_dir = _minip(tmp_path, [])
        _gap_ticket(protocol_dir, 1)

        result = _run(_critic("G2 critic 1", session_id=None), event="PreToolUse", tmp_path=tmp_path)

        assert not _denied(result)

    @pytest.mark.parametrize("text", [b"{not: [", b"text: caf\xe9\n"], ids=["yaml", "utf-8"])
    def test_an_unreadable_ticket_file_is_named_on_the_line(self, tmp_path, text):
        protocol_dir = _minip(tmp_path, [])
        tid = _gap_ticket(protocol_dir, 1)
        (protocol_dir / ".panther-ivy" / "tickets" / "t-00000000000f.yaml").write_bytes(text)

        result = _run(_critic("G2 critic 1"), event="PreToolUse", tmp_path=tmp_path)

        assert _denied(result)
        message = _envelope(result)["systemMessage"]
        assert "t-00000000000f.yaml" in message and tid in message

    @pytest.mark.parametrize(
        "citations",
        [7, [{"kind": "journal_row", "payload_copy": 7}]],
        ids=["citations", "copy"],
    )
    def test_a_ticket_of_the_wrong_shape_is_named_and_hides_no_other_ticket(
        self, tmp_path, citations
    ):
        protocol_dir = _minip(tmp_path, [])
        broken = _gap_ticket(protocol_dir, 1, opened_citations=citations)

        alone = _run(_critic("G2 critic 1"), event="PreToolUse", tmp_path=tmp_path)
        whole = _gap_ticket(protocol_dir, 2)
        beside = _run(_critic("G2 critic 2"), event="PreToolUse", tmp_path=tmp_path)

        assert alone.returncode == beside.returncode == 0, alone.stderr + beside.stderr
        assert not _denied(alone)
        assert _denied(beside)
        assert whole in _reason(beside) and broken not in _reason(beside)
        for result in (alone, beside):
            assert (
                f"1 ticket file(s) unreadable, read as blocking no gate: {broken}.yaml"
                in _envelope(result)["systemMessage"]
            )

    @pytest.mark.parametrize(
        "error",
        [
            "NotADirectoryError",
            "FileNotFoundError",
            pytest.param(
                "PermissionError",
                marks=pytest.mark.skipif(os.geteuid() == 0, reason="root lists a mode-000 folder"),
            ),
        ],
    )
    def test_a_tickets_folder_it_cannot_list_lets_the_critic_through_and_says_so(
        self, tmp_path, error
    ):
        folder = _minip(tmp_path, []) / ".panther-ivy" / "tickets"
        if error == "PermissionError":
            folder.mkdir(mode=0)
        elif error == "FileNotFoundError":
            folder.symlink_to(tmp_path / "gone")
        else:
            folder.write_text("a file, where the folder should be")

        try:
            result = _run(_critic("G2 critic 1"), event="PreToolUse", tmp_path=tmp_path)
        finally:
            if error == "PermissionError":
                folder.chmod(0o755)

        assert result.returncode == 0, result.stderr
        assert not _denied(result)
        message = _envelope(result)["systemMessage"]
        assert f"GAP tickets of minip not read ({error}: " in message
        assert "g2 critic allowed, though a ticket may still block it" in message

    def test_a_home_with_no_tickets_folder_is_not_a_failed_read(self, tmp_path):
        folder = _minip(tmp_path, []) / ".panther-ivy" / "tickets"

        result = _run(_critic("G2 critic 1"), event="PreToolUse", tmp_path=tmp_path)

        assert not folder.exists()
        assert not _denied(result)
        assert "GAP tickets" not in _envelope(result)["systemMessage"]


class TestAGapTicketRefusesTheFileItsVoteJudged:
    """The file and the home are those of the row the critic's description names."""

    @pytest.fixture
    def minip(self, tmp_path) -> Path:
        protocol_dir = _minip(tmp_path, [])
        for name in ("one.ivy", "two.ivy"):
            (protocol_dir / name).write_text("#lang ivy1.7\n")
        return protocol_dir

    def _critic_on(self, home: Path, gate: str, artifact: str | None, *, named: bool = True):
        """Dispatch the gate on a file, then run its first critic's PreToolUse."""
        event_id = dispatch_gate(home, gate, artifact, "s-1")
        tail = f" (dispatch {event_id})" if named else ""
        return _run(
            _critic(f"{gate.upper()} critic 1{tail}"),
            event="PreToolUse",
            tmp_path=home.parents[1],
        )

    @pytest.mark.parametrize("named", [True, False], ids=["by-id", "by-search"])
    def test_a_re_run_on_the_judged_file_is_refused_and_the_line_names_it(self, minip, named):
        tid = vote_unsound(minip, "g2", str(minip / "one.ivy"), "s-1")

        result = self._critic_on(minip, "g2", str(minip / "one.ivy"), named=named)

        assert _denied(result)
        file = "protocol-testing/minip/one.ivy"
        assert _envelope(result)["systemMessage"].endswith(
            f"refused g2 re-run on minip: 1 open GAP ticket(s) ({tid}) on {file}"
        )
        assert f"an UNSOUND g2 vote on {file} opened" in _reason(result)
        assert f"The gate does not run again on {file} until each is cleared" in _reason(result)

    @pytest.mark.parametrize("named", [True, False], ids=["by-id", "by-search"])
    def test_a_run_on_another_file_is_allowed_and_binds_its_tally(self, minip, named):
        vote_unsound(minip, "g2", str(minip / "one.ivy"), "s-1")

        result = self._critic_on(minip, "g2", str(minip / "two.ivy"), named=named)

        assert result.returncode == 0, result.stderr
        assert not _denied(result)
        assert "recorded 1 tally binding" in _envelope(result)["systemMessage"]

    def test_only_the_tickets_that_refuse_this_file_are_named(self, minip):
        one = vote_unsound(minip, "g2", str(minip / "one.ivy"), "s-1")
        two = vote_unsound(minip, "g2", str(minip / "two.ivy"), "s-peer")
        placeless = _gap_ticket(minip, 1)

        reason = _reason(self._critic_on(minip, "g2", str(minip / "two.ivy")))

        assert two in reason and placeless in reason and one not in reason
        assert "The gate does not run again until each is cleared" in reason

    def test_a_trace_review_of_another_run_is_still_refused(self, minip):
        tid = vote_unsound(minip, "g5", str(minip / "run-1"), "s-1")

        result = self._critic_on(minip, "g5", str(minip / "run-2"))

        assert _denied(result) and tid in _reason(result)

    def test_a_row_that_names_no_file_is_refused_by_every_ticket_and_says_why(self, minip):
        tid = vote_unsound(minip, "g4", str(minip / "one.ivy"), "s-1")

        result = self._critic_on(minip, "g4", None)

        assert _denied(result) and tid in _reason(result)
        assert (
            "The file this critic would judge is not known (its dispatch row names none), "
            "so every g4 ticket counts. " in _reason(result)
        )

    def test_an_unknown_file_is_said_when_one_of_two_tickets_waits_on_a_file(self, minip):
        """The other ticket blocks every file, so only the first makes the file matter."""
        one = vote_unsound(minip, "g2", str(minip / "one.ivy"), "s-1")
        placeless = _gap_ticket(minip, 1)

        reason = _reason(self._critic_on(minip, "g2", None))

        assert one in reason and placeless in reason
        assert "is not known (its dispatch row names none), so every g2 ticket counts. " in reason

    def test_a_critic_bound_to_no_row_is_refused_by_every_ticket_and_says_why(self, minip):
        tid = vote_unsound(minip, "g2", str(minip / "one.ivy"), "s-1")

        result = _run(
            _critic("G2 critic 1 (dispatch 0123456789ab)"),
            event="PreToolUse",
            tmp_path=minip.parents[1],
        )

        assert _denied(result) and tid in _reason(result)
        assert "not known (no home holds dispatch 0123456789ab)" in _reason(result)

    def test_an_unknown_file_goes_unsaid_when_every_ticket_blocks_every_file(self, minip):
        """The file would change nothing here, so the reason does not speak of it."""
        tid = vote_unsound(minip, "g5", str(minip / "run-1"), "s-1")

        result = self._critic_on(minip, "g5", None)

        assert _denied(result) and tid in _reason(result)
        assert "not known" not in _reason(result)

    def test_the_tickets_read_are_those_of_the_dispatch_rows_home(self, minip):
        """The live flag names minip; the row, its file and its tickets are bgp's."""
        bgp = minip.parent / "bgp"
        bgp.mkdir()
        (bgp / "one.ivy").write_text("#lang ivy1.7\n")
        _gap_ticket(minip, 1)
        tid = vote_unsound(bgp, "g2", str(bgp / "one.ivy"), "s-1")

        refused = self._critic_on(bgp, "g2", str(bgp / "one.ivy"))
        allowed = self._critic_on(bgp, "g2", str(bgp / "two.ivy"))

        assert _denied(refused) and tid in _reason(refused)
        assert 'protocol="bgp"' in _reason(refused)
        assert not _denied(allowed)

    def test_the_refusal_outlasts_the_specialists_flag(self, minip):
        """A gate is drained once its specialist has returned and cleared the flag."""
        tid = vote_unsound(minip, "g2", str(minip / "one.ivy"), "s-1")
        (minip / ".panther-ivy" / "active-workflow").unlink()

        result = self._critic_on(minip, "g2", str(minip / "one.ivy"))

        assert _denied(result) and tid in _reason(result)


# ---------------------------------------------------------------------------
# The status bar's specialist entry
# ---------------------------------------------------------------------------


def _recorded_start(
    agent_type: str, agent_id: str = "a0123456789abcdef", session_id: str = "s-rec"
) -> dict:
    """A SubagentStart payload in the shape the session event log records.

    A specialist's start carries its ``agent_id`` and an ``agent_type``, the
    prefixed type of an unnamed dispatch; its stop carries the same two, beside
    ``stop_hook_active``.
    """
    return {
        "hook_event_name": "SubagentStart",
        "session_id": session_id,
        "agent_id": agent_id,
        "agent_type": agent_type,
    }


_META = "panther-ivy-plugin:ivy-meta-agent"
_TRIAGE = "panther-ivy-plugin:ivy-triage-agent"


class TestTheBarsSpecialistEntry:
    """The hook keeps the specialist the status bar names.

    The bar names the specialist dispatched last in this window and marks it
    while it runs: the name is written at the dispatch, the agent's id joins the
    running list at its start and leaves it at its stop, the name is replaced
    only by the next dispatch, and the others still running are counted. Each
    write is a line naming what was recorded, from the library's outcome.
    """

    def _line(self, result: subprocess.CompletedProcess) -> str:
        assert result.returncode == 0, result.stderr
        return _system_message(result).split(" -> model ", 1)[0]

    def test_a_dispatch_names_the_specialist(self, tmp_path):
        result = _run(
            _recorded_agent_call(_META), event="PreToolUse", tmp_path=tmp_path
        )

        assert self._line(result) == (
            "[ivy-dispatch] ivy-meta-agent dispatched outside a workflow; nothing "
            "journalled; specialist: ivy-meta-agent (was: <none>) recorded to "
            f"{_session_file(tmp_path)}"
        )
        assert _specialist_entry(tmp_path) == {"agent": "ivy-meta-agent", "running": []}

    def test_a_dispatch_inside_a_workflow_names_it_too(self, tmp_path):
        protocol_dir = tmp_path / "protocol-testing" / "bgp"
        protocol_dir.mkdir(parents=True)
        _seed_active_workflow(protocol_dir, "refine", "4", session_id="s-rec")

        result = _run(
            _recorded_agent_call("panther-ivy-plugin:ivy-refiner-agent"),
            event="PreToolUse",
            tmp_path=tmp_path,
        )

        assert self._line(result).endswith(
            "; specialist: ivy-refiner-agent (was: <none>) recorded to "
            f"{_session_file(tmp_path)}"
        ), self._line(result)
        assert len(_journal_entries(protocol_dir)) == 1
        assert _specialist_entry(tmp_path)["agent"] == "ivy-refiner-agent"

    def test_a_start_marks_it_running(self, tmp_path):
        _run(_recorded_agent_call(_META), event="PreToolUse", tmp_path=tmp_path)

        result = _run(_recorded_start(_META), event="SubagentStart", tmp_path=tmp_path)

        assert self._line(result) == (
            "[ivy-dispatch] ivy-meta-agent started; specialist: ivy-meta-agent "
            f"running (was: ivy-meta-agent) recorded to {_session_file(tmp_path)}"
        )
        assert _specialist_entry(tmp_path) == {
            "agent": "ivy-meta-agent",
            "running": [{"id": "a0123456789abcdef", "agent": "ivy-meta-agent"}],
        }

    def test_its_stop_clears_the_mark_and_keeps_the_name(self, tmp_path):
        _run(_recorded_agent_call(_META), event="PreToolUse", tmp_path=tmp_path)
        _run(_recorded_start(_META), event="SubagentStart", tmp_path=tmp_path)

        result = _run(_recorded_stop(_META), event="SubagentStop", tmp_path=tmp_path)

        assert self._line(result) == (
            "[ivy-dispatch] ivy-meta-agent returned; the journal records a specialist "
            "at its dispatch only; specialist: ivy-meta-agent (was: ivy-meta-agent "
            f"running) recorded to {_session_file(tmp_path)}"
        )
        assert _specialist_entry(tmp_path) == {"agent": "ivy-meta-agent", "running": []}

    def test_a_second_stop_for_the_same_agent_changes_nothing(self, tmp_path):
        """Claude Code's hand-back reminder can stop one agent twice."""
        _run(_recorded_agent_call(_META), event="PreToolUse", tmp_path=tmp_path)
        _run(_recorded_start(_META), event="SubagentStart", tmp_path=tmp_path)
        _run(_recorded_stop(_META), event="SubagentStop", tmp_path=tmp_path)
        second = dict(_recorded_stop(_META), stop_hook_active=True)

        result = _run(second, event="SubagentStop", tmp_path=tmp_path)

        assert self._line(result) == _stop_line("ivy-meta-agent")
        assert _specialist_entry(tmp_path) == {"agent": "ivy-meta-agent", "running": []}

    def test_a_second_start_of_one_agent_changes_nothing(self, tmp_path):
        _run(_recorded_agent_call(_META), event="PreToolUse", tmp_path=tmp_path)
        _run(_recorded_start(_META), event="SubagentStart", tmp_path=tmp_path)

        result = _run(_recorded_start(_META), event="SubagentStart", tmp_path=tmp_path)

        assert self._line(result) == (
            "[ivy-noop] ivy-meta-agent started; specialist unchanged (ivy-meta-agent running)"
        )
        assert len(_specialist_entry(tmp_path)["running"]) == 1

    def test_a_stop_of_an_agent_not_running_leaves_the_file_alone(self, tmp_path):
        """Every agent's stop reaches the hook; one not on the bar neither writes nor locks."""
        result = _run(_recorded_stop(""), event="SubagentStop", tmp_path=tmp_path)

        assert self._line(result) == (
            "[ivy-noop] SubagentStop of a0123456…: no agent type carried"
        )
        folder = _session_file(tmp_path).parent
        assert not list(folder.glob("statusline-session.json*")), sorted(
            folder.iterdir()
        )

    def test_a_stop_is_matched_by_its_id_whatever_type_it_carries(self, tmp_path):
        _run(_recorded_agent_call(_META), event="PreToolUse", tmp_path=tmp_path)
        _run(_recorded_start(_META), event="SubagentStart", tmp_path=tmp_path)

        result = _run(_recorded_stop(""), event="SubagentStop", tmp_path=tmp_path)

        assert self._line(result) == (
            "[ivy-dispatch] SubagentStop of a0123456…: no agent type carried; "
            "specialist: ivy-meta-agent (was: ivy-meta-agent running) recorded to "
            f"{_session_file(tmp_path)}"
        )
        assert _specialist_entry(tmp_path)["running"] == []

    def test_the_others_still_running_are_counted(self, tmp_path):
        _run(_recorded_agent_call(_META), event="PreToolUse", tmp_path=tmp_path)
        _run(_recorded_start(_META, "a-meta"), event="SubagentStart", tmp_path=tmp_path)
        _run(_recorded_agent_call(_TRIAGE), event="PreToolUse", tmp_path=tmp_path)

        started = _run(
            _recorded_start(_TRIAGE, "a-triage"),
            event="SubagentStart",
            tmp_path=tmp_path,
        )
        stopped = _run(
            _recorded_stop(_TRIAGE, "a-triage"), event="SubagentStop", tmp_path=tmp_path
        )

        assert self._line(started).endswith(
            "specialist: ivy-triage-agent running +1 (was: ivy-triage-agent +1) "
            f"recorded to {_session_file(tmp_path)}"
        ), self._line(started)
        assert self._line(stopped).endswith(
            "specialist: ivy-triage-agent +1 (was: ivy-triage-agent running +1) "
            f"recorded to {_session_file(tmp_path)}"
        ), self._line(stopped)
        assert _specialist_entry(tmp_path) == {
            "agent": "ivy-triage-agent",
            "running": [{"id": "a-meta", "agent": "ivy-meta-agent"}],
        }

    @pytest.mark.parametrize(
        "agent_type",
        ["Explore", "panther-ivy-plugin:g-plan-critic", "workflow-subagent"],
    )
    def test_any_other_start_records_nothing(self, tmp_path, agent_type):
        result = _run(
            _recorded_start(agent_type), event="SubagentStart", tmp_path=tmp_path
        )

        assert (
            self._line(result)
            == f"[ivy-noop] {agent_type} started: not a plugin specialist"
        )
        assert not _session_file(tmp_path).exists()

    def test_another_agents_dispatch_records_nothing(self, tmp_path):
        result = _run(
            _recorded_agent_call("Explore"), event="PreToolUse", tmp_path=tmp_path
        )

        assert result.returncode == 0, result.stderr
        assert not _session_file(tmp_path).exists()

    def test_a_payload_naming_no_session_records_nothing(self, tmp_path):
        result = _run(
            _recorded_agent_call(_META, session_id=""),
            event="PreToolUse",
            tmp_path=tmp_path,
        )

        # The run's own record warnings lead the line; the hook's part is last.
        assert self._line(result).split(" | ")[-1] == (
            "[ivy-noop] ivy-meta-agent dispatched outside a workflow; nothing "
            "journalled; specialist not recorded (the hook input names no session)"
        )
        assert not list(tmp_path.rglob("statusline-session.json"))
