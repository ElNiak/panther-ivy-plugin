"""Tests for render/workflow-aware-annotation.py PostToolUse hook.

Activity-flag assertions per plan Task 5:
  - Specialist agent dispatch flips the flag.
  - Critic agent dispatch does NOT flip the flag.
  - Non-plugin agent dispatch does NOT flip the flag.

A roster name counts with or without the ``panther-ivy-plugin:`` prefix. The
read-back auditor, a prefixed name off the roster and a call that names no
type do NOT flip the flag.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "hooks" / "scripts" / "render/workflow-aware-annotation.py"

_SPECIALIST_AGENTS = [
    "panther-ivy-plugin:ivy-refiner-agent",
    "panther-ivy-plugin:ivy-experimenter-agent",
    "panther-ivy-plugin:ivy-builder-agent",
    "panther-ivy-plugin:ivy-reviewer-agent",
    "panther-ivy-plugin:ivy-triage-agent",
    "panther-ivy-plugin:ivy-meta-agent",
]

_CRITIC_AGENTS = [
    "panther-ivy-plugin:g-plan-critic",
    "panther-ivy-plugin:g-fidelity-critic",
    "panther-ivy-plugin:g-knowledge-critic",
]


#: ``_run_hook``'s default for the payload's session: the environment's id.
_SAME = object()


def _run_hook(
    tmp_path: Path,
    tool_name: str,
    tool_input: dict,
    *,
    session_id: str = "test-workflow-aware-42",
    workspace: Path | None = None,
    payload_session: object = _SAME,
    extra: dict | None = None,
    plugin_root: Path = PLUGIN_ROOT,
) -> dict:
    env = os.environ.copy()
    env["CLAUDE_PLUGIN_ROOT"] = str(plugin_root)
    env["IVY_SESSION_ID"] = session_id
    env["TMPDIR"] = str(tmp_path)
    # No IVY_WORKSPACE_ROOT → WorkflowContext.current() returns None, and the
    # `.ivy` branch records nothing ("no workspace") -- unless a case names one.
    env.pop("IVY_WORKSPACE_ROOT", None)
    if workspace is not None:
        env["IVY_WORKSPACE_ROOT"] = str(workspace)

    # The payload names the session too, as the runtime's always does: an id
    # from the environment alone is ambient, and the outcome record then writes
    # no row and says so ahead of the line these cases pin (hook-review ticket 44).
    payload: dict = {**(extra or {}), "tool_name": tool_name, "tool_input": tool_input}
    named = session_id if payload_session is _SAME else payload_session
    if named is not None:
        payload["session_id"] = named
    proc = subprocess.run(
        [sys.executable, str(SCRIPT)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=10,
        env=env,
        cwd=str(tmp_path),
    )
    assert proc.returncode == 0, f"Hook exited {proc.returncode}: {proc.stderr}"
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


def _flag_path(tmp_path: Path, session_id: str = "test-workflow-aware-42") -> Path:
    return tmp_path / "observability" / "sessions" / session_id / "session-activity"


class TestSpecialistAgentFlipsFlag:
    @pytest.mark.parametrize("subagent_type", _SPECIALIST_AGENTS)
    def test_specialist_agent_flips_flag(self, tmp_path, subagent_type):
        _run_hook(tmp_path, "Agent", {"subagent_type": subagent_type, "prompt": "fix bgp_connection.ivy"})
        assert _flag_path(tmp_path).exists(), (
            f"Activity flag should be set for specialist agent: {subagent_type}"
        )


class TestCriticAgentDoesNotFlipFlag:
    @pytest.mark.parametrize("subagent_type", _CRITIC_AGENTS)
    def test_critic_agent_does_not_flip_flag(self, tmp_path, subagent_type):
        _run_hook(tmp_path, "Agent", {"subagent_type": subagent_type, "prompt": "review this"})
        assert not _flag_path(tmp_path).exists(), (
            f"Activity flag must NOT be set for critic agent: {subagent_type}"
        )


class TestNonPluginAgentDoesNotFlipFlag:
    def test_explore_agent_no_flag(self, tmp_path):
        _run_hook(tmp_path, "Agent", {"subagent_type": "Explore", "prompt": "search for X"})
        assert not _flag_path(tmp_path).exists(), "Explore agent must NOT flip the activity flag"

    def test_non_plugin_agent_emits_noop(self, tmp_path):
        out = _run_hook(tmp_path, "Agent", {"subagent_type": "Explore", "prompt": "explore"})
        msg = out.get("systemMessage", "")
        assert msg.startswith("[ivy-noop]"), f"Non-plugin agent should emit noop, got: {msg!r}"


# Recorded shape. An ``Agent`` tool event's payload carries ``tool_name``,
# ``tool_input`` and ``session_id`` among its keys; the key list a recorded
# call with no type left is ``cwd``, ``effort``, ``hook_event_name``,
# ``permission_mode``, ``prompt_id``, ``scratchpad_dir``, ``session_id``,
# ``tool_input``, ``tool_name``, ``tool_use_id``, ``transcript_path``.
# ``_run_hook`` sends those three. The cases below differ only in the type
# value, which is a roster name, a made-up prefixed name, or absent.
_BARE_SPECIALIST_AGENTS = [t.split(":", 1)[1] for t in _SPECIALIST_AGENTS]
_BARE_CRITIC_AGENTS = [t.split(":", 1)[1] for t in _CRITIC_AGENTS]
_AUDITOR_AGENTS = [
    "panther-ivy-plugin:ivy-readback-auditor",
    "ivy-readback-auditor",
]

_OUTSIDE_WORKFLOW = "[ivy-state] agent returned outside workflow: "


def _agent_line(tmp_path: Path, tool_input: dict) -> str:
    return _run_hook(tmp_path, "Agent", tool_input).get("systemMessage", "")


class TestBareSpecialistAgent:
    """A specialist named without the plugin's prefix is still a specialist."""

    @pytest.mark.parametrize("subagent_type", _BARE_SPECIALIST_AGENTS)
    def test_bare_specialist_flips_flag(self, tmp_path, subagent_type):
        _run_hook(
            tmp_path,
            "Agent",
            {"subagent_type": subagent_type, "prompt": "fix bgp_connection.ivy"},
        )
        assert _flag_path(tmp_path).exists(), (
            f"Activity flag should be set for bare specialist type: {subagent_type}"
        )

    def test_bare_specialist_gets_the_state_line(self, tmp_path):
        msg = _agent_line(
            tmp_path,
            {"subagent_type": "ivy-refiner-agent", "prompt": "fix bgp_connection.ivy"},
        )
        assert msg.startswith(_OUTSIDE_WORKFLOW + "ivy-refiner-agent"), f"got: {msg!r}"


class TestBareCriticAgent:
    """A critic named without the prefix is still a critic: a line, no flag."""

    @pytest.mark.parametrize("subagent_type", _BARE_CRITIC_AGENTS)
    def test_bare_critic_does_not_flip_flag(self, tmp_path, subagent_type):
        _run_hook(
            tmp_path, "Agent", {"subagent_type": subagent_type, "prompt": "review this"}
        )
        assert not _flag_path(tmp_path).exists(), (
            f"Activity flag must NOT be set for bare critic type: {subagent_type}"
        )

    def test_bare_critic_gets_the_state_line(self, tmp_path):
        msg = _agent_line(
            tmp_path, {"subagent_type": "g-plan-critic", "prompt": "review this"}
        )
        assert msg.startswith(_OUTSIDE_WORKFLOW + "g-plan-critic"), f"got: {msg!r}"


class TestAuditorAgent:
    """The read-back auditor is the plugin's and no specialist: a line, no flag."""

    @pytest.mark.parametrize("subagent_type", _AUDITOR_AGENTS)
    def test_auditor_does_not_flip_flag(self, tmp_path, subagent_type):
        _run_hook(
            tmp_path, "Agent", {"subagent_type": subagent_type, "prompt": "render this"}
        )
        assert not _flag_path(tmp_path).exists(), (
            f"Activity flag must NOT be set for the auditor: {subagent_type}"
        )

    def test_bare_auditor_gets_the_state_line(self, tmp_path):
        msg = _agent_line(
            tmp_path, {"subagent_type": "ivy-readback-auditor", "prompt": "render this"}
        )
        assert msg.startswith(_OUTSIDE_WORKFLOW + "ivy-readback-auditor"), f"got: {msg!r}"


class TestPrefixedTypeOffTheRoster:
    """The prefix says the plugin's, whatever follows it: a line, no flag."""

    def test_keeps_the_state_line_and_flips_no_flag(self, tmp_path):
        made_up = "panther-ivy-plugin:future-agent"
        msg = _agent_line(tmp_path, {"subagent_type": made_up, "prompt": "do this"})
        assert msg.startswith(_OUTSIDE_WORKFLOW + made_up), f"got: {msg!r}"
        assert not _flag_path(tmp_path).exists(), (
            "Activity flag must NOT be set for a prefixed type off the roster"
        )


class TestAgentCallWithNoType:
    """A call that names no type starts the default agent: a no-op, no flag."""

    def test_emits_noop_and_flips_no_flag(self, tmp_path):
        msg = _agent_line(tmp_path, {"prompt": "search for X"})
        assert msg.startswith("[ivy-noop]"), f"got: {msg!r}"
        assert "non-plugin agent dispatch (general-purpose)" in msg, f"got: {msg!r}"
        assert not _flag_path(tmp_path).exists(), (
            "Activity flag must NOT be set for a call with no type"
        )

    def test_a_blank_type_names_the_default_agent(self, tmp_path):
        msg = _agent_line(tmp_path, {"subagent_type": "   ", "prompt": "search for X"})
        assert msg.startswith("[ivy-noop]"), f"got: {msg!r}"
        assert "non-plugin agent dispatch (general-purpose)" in msg, f"got: {msg!r}"


def _seed_active_workflow(
    protocol_dir: Path, workflow: str, phase: str, session_id: str
) -> None:
    """Write a valid active-workflow flag directly, stamped with ``session_id``.

    The on-disk shape the engine's ``ivy_workflow_state(action="set")`` writes,
    plus the ``session_id`` stamp the PostToolUse hook adds, written directly so
    this file stays subprocess-driven (the same helper as
    ``tests/test_agent_dispatch_hook.py``'s).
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


class TestAgentLineInsideAWorkflow:
    """At PostToolUse the dispatched agent has already returned, and the line says so.

    Recorded shape: the payload keys of the comment above
    ``_BARE_SPECIALIST_AGENTS``, with a type of the kind a PreToolUse ``Agent``
    row of ``hook-events.jsonl`` carries in ``tool_summary.subagent_type``;
    the values are neutral.
    """

    def test_the_line_names_the_agent_that_returned(self, tmp_path):
        workspace = tmp_path / "ws"
        _seed_active_workflow(
            workspace / "protocol-testing" / "bgp",
            "refine",
            "0",
            session_id="test-workflow-aware-42",
        )
        out = _run_hook(
            tmp_path,
            "Agent",
            {
                "subagent_type": "panther-ivy-plugin:ivy-refiner-agent",
                "prompt": "fix bgp_connection.ivy",
            },
            workspace=workspace,
        )
        msg = out.get("systemMessage", "")
        assert msg.startswith(
            "[ivy-state] agent returned: panther-ivy-plugin:ivy-refiner-agent, "
            "target_file=bgp_connection.ivy"
        ), f"got: {msg!r}"
        assert "active-agent=" not in msg, f"got: {msg!r}"


class TestIvyEditStateLine:
    """The .ivy branch reports where it recorded ``test_file`` -- or that it did not."""

    def test_no_workspace_says_nothing_was_recorded(self, tmp_path):
        """With no workspace root, both writers return without writing.

        ``update_overlay_from_hook`` and ``update_from_hook`` each write
        nothing when :func:`launcher_workspace_root` returns ``None``, and say
        so in their outcome (``reason="no workspace root"``, Statusline
        Repair ticket 18's P1), so claiming a recorded path here would name a
        file that does not exist.
        """
        ivy_file = tmp_path / "loose.ivy"
        ivy_file.write_text("# minimal\n")
        out = _run_hook(tmp_path, "Write", {"file_path": str(ivy_file)})
        # The orientation hint rides along outside a workflow, so
        # emit_hook_output appends its "-> model <size>" note to the line.
        assert out.get("systemMessage", "").startswith(
            "[ivy-state] test_file loose.ivy not recorded (no workspace root)"
        ), f"got: {out.get('systemMessage', '')!r}"

    def test_a_literal_unknown_session_takes_the_shared_cache(self, tmp_path):
        """Hook-review ticket 46, item 7: ``"unknown"`` names no session.

        The branch read ``str(hook_input.get("session_id", "")).strip()``, which
        keeps the resolver's own sentinel as an id -- so every payload saying
        ``"unknown"`` wrote one overlay directory named ``unknown``, shared by
        every such session. ``payload_session_id`` treats it as absent, and the
        write takes the shared-cache path an omitted id already took.
        """
        workspace = tmp_path / "ws"
        (workspace / "protocol-testing").mkdir(parents=True)
        ivy_file = workspace / "protocol-testing" / "model.ivy"
        ivy_file.write_text("# minimal\n")

        out = _run_hook(
            tmp_path,
            "Write",
            {"file_path": str(ivy_file)},
            workspace=workspace,
            payload_session="unknown",
        )

        msg = out.get("systemMessage", "")
        cache_root = Path(os.environ["PANTHER_IVY_STATUSLINE_CACHE_ROOT"])
        overlays = [str(p) for p in cache_root.rglob("unknown")]
        assert (
            overlays == []
        ), f"an overlay keyed 'unknown' was created: {overlays}; {msg!r}"
        assert "[ivy-state] recorded test_file model.ivy to " in msg, msg
        assert "statusline.json" in msg, msg


# Recorded shape of a PostToolUse ``Agent`` payload once the dispatched agent
# has completed, from a headless run: beside ``tool_name``, ``tool_input``
# (``description``, ``prompt``, ``subagent_type``) and ``session_id`` it carries
# ``duration_ms``, ``effort``, ``permission_mode``, ``prompt_id``,
# ``tool_response`` and ``tool_use_id``, and ``tool_response`` carries the
# agent's ``agentId``, ``agentType`` and ``status``. No event names the skills
# an agent file preloads; the agent file is the only place they are written.
# The values below are neutral.
def _completed_agent_payload(subagent_type: str) -> dict:
    return {
        "duration_ms": 1200,
        "effort": "medium",
        "permission_mode": "default",
        "prompt_id": "prompt-0001",
        "tool_use_id": "toolu_0001",
        "tool_response": {
            "agentId": "agent-0001",
            "agentType": subagent_type,
            "status": "completed",
        },
    }


def _frontmatter(path: Path) -> dict:
    """The YAML mapping between a Markdown file's two leading ``---`` lines."""
    lines = path.read_text(encoding="utf-8").splitlines()
    end = lines.index("---", 1)
    return yaml.safe_load("\n".join(lines[1:end])) or {}


def _preload_line(short: str, root: Path = PLUGIN_ROOT) -> str:
    skills = _frontmatter(root / "agents" / f"{short}.md")["skills"]
    return f"[ivy-state] {short}'s agent file preloads: " + ", ".join(skills)


def _dispatch(tmp_path: Path, subagent_type: str, **kwargs) -> str:
    out = _run_hook(
        tmp_path,
        "Agent",
        {
            "subagent_type": subagent_type,
            "description": "neutral dispatch",
            "prompt": "fix bgp_connection.ivy",
        },
        extra=_completed_agent_payload(subagent_type),
        **kwargs,
    )
    # Outside a workflow the orientation hint rides along, so emit_hook_output
    # ends the message with its "-> model <size>" note: drop it before comparing.
    return out.get("systemMessage", "").split(" -> model ", 1)[0]


def _plugin_root_with(tmp_path: Path, short: str, agent_file: str | None) -> Path:
    """A plugin root holding one agent file (or none, for ``None``)."""
    root = tmp_path / "plugin"
    (root / "agents").mkdir(parents=True)
    if agent_file is not None:
        (root / "agents" / f"{short}.md").write_text(agent_file, encoding="utf-8")
    return root


class TestPreloadedSkillsLine:
    """A returning specialist's line names the skills its own agent file preloads.

    A preloaded skill reaches the specialist inside its own transcript, with no
    ``Skill`` call and no hook event naming it, so the list is read from the
    agent file's ``skills:`` frontmatter when the hook runs.
    """

    @pytest.mark.parametrize("subagent_type", _SPECIALIST_AGENTS)
    def test_each_specialist_gets_its_files_list_on_a_second_line(
        self, tmp_path, subagent_type
    ):
        short = subagent_type.split(":", 1)[1]
        lines = _dispatch(tmp_path, subagent_type).split("\n")
        assert lines[0].startswith(_OUTSIDE_WORKFLOW + subagent_type), lines
        assert lines[1:] == [_preload_line(short)], lines

    def test_inside_a_workflow_the_line_follows_the_agent_line(self, tmp_path):
        workspace = tmp_path / "ws"
        _seed_active_workflow(
            workspace / "protocol-testing" / "bgp",
            "refine",
            "0",
            session_id="test-workflow-aware-42",
        )
        msg = _dispatch(
            tmp_path, "panther-ivy-plugin:ivy-refiner-agent", workspace=workspace
        )
        assert msg.split("\n") == [
            "[ivy-state] agent returned: panther-ivy-plugin:ivy-refiner-agent, "
            "target_file=bgp_connection.ivy",
            _preload_line("ivy-refiner-agent"),
        ], msg

    def test_a_preloaded_fork_skill_is_named_like_any_other(self, tmp_path):
        """``ivy-syntax`` runs in a forked context and is still in the list."""
        fork = _frontmatter(PLUGIN_ROOT / "skills" / "ivy-syntax" / "SKILL.md")
        assert fork.get("context") == "fork", fork
        msg = _dispatch(tmp_path, "ivy-refiner-agent")
        assert "ivy-syntax" in msg.split("\n")[1].split(": ", 1)[1].split(", "), msg

    @pytest.mark.parametrize(
        "subagent_type",
        ["Explore", "panther-ivy-plugin:g-plan-critic", "ivy-readback-auditor"],
    )
    def test_no_line_for_an_agent_that_is_no_specialist(self, tmp_path, subagent_type):
        """Even when that agent's file lists skills, only a specialist gets a line."""
        short = subagent_type.rsplit(":", 1)[-1]
        root = _plugin_root_with(
            tmp_path, short, f"---\nname: {short}\nskills:\n  - ivy-toolkit\n---\n"
        )
        msg = _dispatch(tmp_path, subagent_type, plugin_root=root)
        assert "preloads" not in msg, msg
        assert "\n" not in msg, msg

    def test_no_line_when_the_agent_file_lists_no_skills(self, tmp_path):
        root = _plugin_root_with(
            tmp_path,
            "ivy-triage-agent",
            "---\nname: ivy-triage-agent\nmodel: opus\n---\n\nbody\n",
        )
        msg = _dispatch(tmp_path, "ivy-triage-agent", plugin_root=root)
        assert msg.startswith(_OUTSIDE_WORKFLOW + "ivy-triage-agent"), msg
        assert "preloads" not in msg and "WARN" not in msg, msg

    @pytest.mark.parametrize(
        "agent_file",
        [
            None,
            "# a title first\n---\nskills: [triage-ops]\n---\n",
            "---\nname: ivy-triage-agent\nskills: [triage-ops\n---\n",
            "---\nname: ivy-triage-agent\nskills: triage-ops\n---\n",
            "---\n- triage-ops\n- ivy-toolkit\n---\n",
        ],
        ids=[
            "missing",
            "no-frontmatter",
            "not-yaml",
            "skills-a-string",
            "not-a-mapping",
        ],
    )
    def test_an_agent_file_that_cannot_be_read_is_said_and_names_nothing(
        self, tmp_path, agent_file
    ):
        root = _plugin_root_with(tmp_path, "ivy-triage-agent", agent_file)
        msg = _dispatch(tmp_path, "ivy-triage-agent", plugin_root=root)
        assert msg.startswith("WARN: [ivy-state] ivy-triage-agent's agent file "), msg
        assert "preloaded skills are not named" in msg, msg
        assert "preloads:" not in msg and "[ivy-hook] ERROR" not in msg, msg
        assert (_OUTSIDE_WORKFLOW + "ivy-triage-agent") in msg, msg
