"""A builder an owed gate stops records phase 3 and says so (Workflow Navigation Landing 50).

47 read round four's turn 2: an owed G3 stopped the builder's dispatch before its compile, and the
skill gave that exit no record, so the builder released its ticket, cleared at the loop's ``"0"``
and printed an improvised ``Phase 3 HELD`` (47's F2); another builder obeyed the bare "END THE
TURN" and made no clear at all (F6). 47's rulings R1 to R11 and the user's plan-time rulings P-a to
P-e say what lands, and these tests read it:

* the G2 and G3 directives, for a builder caller under ``build`` alone, name the gate-stopped exit
  step by step with the protocol, the file and the effort id filled (R6, P-a); every other caller
  keeps ``RECORD_AND_DEFER``'s words (R4);
* scaffold-ops' Phase 3 states the same exit, Phase 4 ends a dispatch only once no work ticket of
  the effort is open, read from ``action="standing"`` (R1, R7, P-c), its terminal state lists the
  exit's hint, its flow and its Red Flags table carry it (R3);
* the line is ``[ivy-build] Phase 3 INCOMPLETE (G<n> owed on <file>).`` (R2, P-b), and the
  journaling contract's §5 and §8 follow (R5, R2);
* the next-step table's build ``3`` cell and an example of the exit (R9);
* the definition of a phase keeps "finished" and names this exit as its one exception, at every
  general restatement (R11, P-e and its reach).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from tests._hook_run import run_hook_script

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = PLUGIN_ROOT.parents[1]
RUN_GATE = PLUGIN_ROOT / "hooks" / "scripts" / "posttooluse" / "gates" / "run-gate.py"
SCAFFOLD = PLUGIN_ROOT / "skills" / "scaffold-ops" / "SKILL.md"
ORCHESTRATOR = PLUGIN_ROOT / "skills" / "ivy" / "SKILL.md"
CONTRACT = PLUGIN_ROOT / ".claude" / "rules" / "journaling-contract.md"
INTERNALS = PLUGIN_ROOT / ".claude" / "rules" / "journaling-internals.md"
OUTPUT_STYLE = PLUGIN_ROOT / ".claude" / "rules" / "output-style.md"
USER_GUIDE = PLUGIN_ROOT / "docs" / "user-guide.md"
STATUSLINE_README = PLUGIN_ROOT / "scripts" / "statusline" / "README.md"
GLOSSARY = REPO_ROOT / "CONTEXT.md"

SESSION = "50505050-5050-4050-8050-505050505050"
EFFORT = "e-0123456789ab"
BUILDER = "panther-ivy-plugin:ivy-builder-agent"
REFINER = "panther-ivy-plugin:ivy-refiner-agent"
BARE_DEFERRAL = "finish the action in progress and END THE TURN"
SET_3 = 'ivy_workflow_state(action="set", workflow="build", phase="3", protocol="minip")'
CLEAR = 'ivy_workflow_state(action="clear", protocol="minip", outcome="completed")'
STANDING = f'ivy_workflow_state(action="standing", protocol="minip", effort_id="{EFFORT}")'
#: How the line to end on names a change of several files, in the hook's text and the skill's.
SEVERAL = "`(G2 owed on <file>, <file>; G3 owed on <file>)`"
#: The one exception, in P-e's words, at the general restatements of the definition.
EXCEPTION = "a builder an owed gate stopped in Phase 3"


# ---------------------------------------------------------------------------
# The directive: a minip home whose build flag this session owns
# ---------------------------------------------------------------------------


def _workspace(tmp_path: Path, *, workflow: str = "build", effort: str | None = EFFORT) -> dict:
    home = tmp_path / "protocol-testing" / "minip"
    state = home / ".panther-ivy"
    state.mkdir(parents=True)
    (state / "active-workflow").write_text(
        yaml.safe_dump(
            {
                "workflow": workflow,
                "phase": "0",
                "started": "2026-11-07T13:35:07+00:00",
                "session_id": SESSION,
            }
        ),
        encoding="utf-8",
    )
    build_state = {
        "workflow": "build",
        "protocol": "minip",
        "methodology": "nct",
        "started": "2026-11-07T13:00:00+00:00",
    }
    if effort is not None:
        build_state["effort"] = effort
    (state / "build-state.yaml").write_text(yaml.safe_dump(build_state), encoding="utf-8")
    layer = home / "minip_stack" / "ping_packet.ivy"
    test = home / "minip_tests" / "ping_server_test.ivy"
    for path in (layer, test):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#lang ivy1.7\n", encoding="utf-8")
    return {"g2": str(layer), "g3": str(test)}


def _directive(
    tmp_path: Path,
    gate: str,
    files: dict,
    *,
    agent_type: str | None = BUILDER,
) -> str:
    payload: dict = {
        "hook_event_name": "PostToolUse",
        "tool_name": "Edit",
        "tool_input": {"file_path": files[gate]},
        "session_id": SESSION,
    }
    if agent_type is not None:
        payload["agent_type"] = agent_type
        payload["agent_id"] = "a50c0ffee50c0ffee"
    envelope = run_hook_script(
        RUN_GATE,
        payload,
        argv=["--id", gate],
        env={
            "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT),
            "IVY_WORKSPACE_ROOT": str(tmp_path),
            "TMPDIR": str(tmp_path),
        },
        unset=["IVY_SESSION_ID"],
        timeout=30,
    )
    context = (envelope.get("hookSpecificOutput") or {}).get("additionalContext", "")
    assert f"[{gate.upper()} " in context, envelope.get("systemMessage")
    return context


def test_a_builders_g2_directive_names_the_gate_stopped_exit_with_its_values(tmp_path):
    context = _directive(tmp_path, "g2", _workspace(tmp_path))
    assert BARE_DEFERRAL not in context
    assert "Compile `ping_packet.ivy`" in context
    assert STANDING in context
    assert SET_3 in context
    assert CLEAR in context
    assert "`[ivy-build] Phase 3 INCOMPLETE (G2 owed on ping_packet.ivy).`" in context
    assert f"`build: after G2 votes, resume Phase 3 of effort {EFFORT}`" in context
    assert context.index(SET_3) < context.index(CLEAR) < context.index("Phase 3 INCOMPLETE")


def test_a_builders_g3_directive_releases_the_ticket_and_leaves_the_compile_to_g3(tmp_path):
    context = _directive(tmp_path, "g3", _workspace(tmp_path))
    assert BARE_DEFERRAL not in context
    assert "Do not compile `ping_server_test.ivy`" in context
    assert SET_3 in context
    assert CLEAR in context
    assert "`[ivy-build] Phase 3 INCOMPLETE (G3 owed on ping_server_test.ivy).`" in context
    assert (
        "`build: after G3 votes, compile ping_server_test.ivy and close its ticket`" in context
    )


@pytest.mark.parametrize("gate", ["g2", "g3"])
def test_the_builder_clause_keeps_the_deferral_around_it(gate, tmp_path):
    # Only the "turn owes" sentence changes: the fan-out stays the loop's (Phase 1.4).
    context = _directive(tmp_path, gate, _workspace(tmp_path))
    assert "This gate is now OWED" in context
    assert "Phase 1.4" in context
    assert "Do not spawn critics from here" in context
    assert "When the change spans files" in context and "finish them first" in context
    assert f"names them all, as in {SEVERAL}" in context


def test_with_no_effort_in_build_state_the_clause_says_where_to_read_it(tmp_path):
    context = _directive(tmp_path, "g2", _workspace(tmp_path, effort=None))
    assert 'effort_id="<the effort id in build-state.yaml>"' in context
    assert "Phase 3 INCOMPLETE (G2 owed on ping_packet.ivy)." in context


@pytest.mark.parametrize("gate", ["g2", "g3"])
@pytest.mark.parametrize(
    ("agent_type", "workflow"),
    [
        pytest.param(None, "build", id="the-main-thread"),
        pytest.param(REFINER, "build", id="a-refiner"),
        pytest.param(BUILDER, "refine", id="a-builder-outside-build"),
    ],
)
def test_every_other_caller_keeps_the_bare_deferral(gate, agent_type, workflow, tmp_path):
    context = _directive(
        tmp_path, gate, _workspace(tmp_path, workflow=workflow), agent_type=agent_type
    )
    assert BARE_DEFERRAL in context
    assert "Phase 3 INCOMPLETE" not in context


def test_record_and_defer_itself_is_unchanged_for_g4_and_every_other_caller():
    from hooks.scripts.posttooluse.gates import gate_handlers as gh

    assert BARE_DEFERRAL in gh.RECORD_AND_DEFER
    assert "INCOMPLETE" not in gh.RECORD_AND_DEFER


# ---------------------------------------------------------------------------
# The skill: scaffold-ops
# ---------------------------------------------------------------------------


def _section(text: str, heading: str, level: int = 3) -> str:
    """The body from a heading that starts with ``heading`` to the next one of its level."""
    hashes = "#" * level
    match = re.search(
        rf"^{hashes} {re.escape(heading)}.*?$(.*?)(?=^#{{1,{level}}} |\Z)", text, re.M | re.S
    )
    assert match, f"no {hashes} heading starting {heading!r}"
    return match.group(1)


def _scaffold() -> str:
    return SCAFFOLD.read_text(encoding="utf-8")


def test_phase_3_states_the_gate_stopped_exit():
    exit_ = _section(_scaffold(), "When an owed gate stops this dispatch", level=4)
    assert 'ivy_workflow_state(action="set", workflow="build", phase="3", protocol="<protocol>")' in exit_
    assert 'ivy_workflow_state(action="clear", protocol="<protocol>", outcome="completed")' in exit_
    assert "`[ivy-build] Phase 3 INCOMPLETE (G<n> owed on <file>).`" in exit_
    assert "build: after G<n> votes" in exit_
    assert 'action="standing"' in exit_
    assert "release" in exit_


def test_each_change_ends_the_dispatch_and_owes_a_gate_per_file():
    """A change that spans files is one change, so it is never cut inside a propagation."""
    exit_ = _section(_scaffold(), "When an owed gate stops this dispatch", level=4)
    assert "**One change ends one dispatch.**" in exit_
    assert "one G2 or G3 for each file it writes" in exit_
    assert "never stop inside a propagation" in exit_
    assert "no file outside its change" in exit_
    assert '`gate_status` to `"OWED"`' in exit_


def test_the_skill_names_several_files_as_the_hooks_do():
    exit_ = _section(_scaffold(), "When an owed gate stops this dispatch", level=4)
    assert f"naming every file the change wrote, each after its gate, as in {SEVERAL}" in exit_


def test_phase_4_says_when_its_reply_is_owed():
    assert '`gate_status` to `"OWED"`' in _section(_scaffold(), "Phase 4")


def test_the_exit_sits_inside_phase_3():
    text = _scaffold()
    assert (
        text.index("### Phase 3")
        < text.index("#### When an owed gate stops this dispatch")
        < text.index("### Phase 4")
    )


def test_phase_4_ends_a_dispatch_only_once_no_work_ticket_of_the_effort_is_open():
    section = _section(_scaffold(), "Phase 4")
    assert "edited a layer" in section
    assert "edited and compiled" not in section
    assert 'action="standing"' in section
    assert "When an owed gate stops this dispatch" in section


def test_the_terminal_state_lists_the_exits_hint():
    section = _section(_scaffold(), "Terminal state", level=2)
    assert "build: after G<n> votes" in section


def test_the_process_flow_has_the_gate_stopped_exit():
    section = _section(_scaffold(), "Process Flow", level=2)
    assert "INCOMPLETE" in section


def test_red_flags_answers_the_turn_that_ends_with_no_clear():
    section = _section(_scaffold(), "Red Flags", level=2)
    row = next(
        (line for line in section.splitlines() if "END THE TURN" in line), None
    )
    assert row is not None, "no Red Flags row for the bare END THE TURN"
    assert "Phase 3 INCOMPLETE" in row


# ---------------------------------------------------------------------------
# The contract, the orchestrator's block, and the hook's row
# ---------------------------------------------------------------------------


def _contract_section(number: int) -> str:
    text = CONTRACT.read_text(encoding="utf-8")
    match = re.search(rf"^## {number}\. .*?$(.*?)(?=^## \d+\. |\Z)", text, re.M | re.S)
    assert match, f"no contract section {number}"
    return match.group(1)


def test_contract_5_names_the_gate_stopped_arm_of_the_refusal():
    assert "or claimed one and wrote a file a G2 or G3 gate now owes" in _contract_section(5)


def test_contract_8_gives_the_incomplete_line_as_an_example():
    assert "- `[ivy-build] Phase 3 INCOMPLETE (G3 owed on <file>).`" in _contract_section(8)


def test_the_block_reads_build_3_after_an_incomplete_line():
    text = ORCHESTRATOR.read_text(encoding="utf-8")
    row = next(line for line in text.splitlines() if line.startswith("| build |"))
    assert (
        "`3` verify what was written; after `Phase 3 INCOMPLETE`, the gate the line names, "
        "then the builder resumes" in row
    )


def test_the_block_shows_an_example_of_the_exit():
    block = ORCHESTRATOR.read_text(encoding="utf-8").split("## The block", 1)[1]
    examples = block.split("<examples>", 1)[1].split("</examples>", 1)[0]
    assert "an owed G3 stopped the builder in Phase 3" in examples


def test_the_phase_row_names_both_arms():
    row = next(
        line
        for line in OUTPUT_STYLE.read_text(encoding="utf-8").splitlines()
        if line.startswith("| `[ivy-phase]` |")
    )
    assert "gate_dispatched" in row
    assert "ticket_claimed" in row


# ---------------------------------------------------------------------------
# The definition of a phase (R11, P-e and its reach)
# ---------------------------------------------------------------------------


def test_the_glossary_names_the_one_exception():
    raw = GLOSSARY.read_text(encoding="utf-8").split("**Phase**:", 1)[1].split("_Avoid_", 1)[0]
    entry = " ".join(raw.split())  # the entry is wrapped; compare its words
    assert "the last phase the specialist finished" in entry
    assert "One exception: a builder that an owed gate stops in Phase 3 records 3" in entry
    assert "`INCOMPLETE`" in entry


@pytest.mark.parametrize(
    ("path", "count"),
    [
        pytest.param(ORCHESTRATOR, 1, id="skills/ivy/SKILL.md"),
        pytest.param(INTERNALS, 2, id="journaling-internals.md"),
        pytest.param(USER_GUIDE, 1, id="docs/user-guide.md"),
        pytest.param(STATUSLINE_README, 1, id="scripts/statusline/README.md"),
    ],
)
def test_each_general_restatement_names_the_exception(path, count):
    assert path.read_text(encoding="utf-8").count(EXCEPTION) == count


def test_the_project_md_schema_comment_names_the_exception():
    line = next(
        line for line in INTERNALS.read_text(encoding="utf-8").splitlines()
        if line.startswith("phase: <str>")
    )
    assert f'or "3" for {EXCEPTION}' in line
