"""The loop's per-turn surface says only what exists.

`skills/ivy/SKILL.md` tells a model which lines to write in a turn: the line
that announces a pause, the block that closes the turn, the line that follows
a specialist's return. Each check below compares that text with the thing it
names: a prefix's row in the marker table, a workflow, a specialist, a phase
value an ops-skill writes, a field of the return contract. None of them pins
wording for its own sake.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT / "hooks" / "scripts") not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

ORCHESTRATOR = PLUGIN_ROOT / "skills" / "ivy" / "SKILL.md"
OUTPUT_STYLE = PLUGIN_ROOT / ".claude" / "rules" / "output-style.md"
CONTRACT = PLUGIN_ROOT / ".claude" / "rules" / "journaling-contract.md"
THE_SKILL = "skills/ivy/SKILL.md"
ENTRY = "## Entry — typed forms and the typed twin"
BLOCK = "## The block — where the work stands, what next"
RETURN = "## When a specialist returns"

# A state row as a session writes it. A row holding `<` is the form, not an example.
_STATE_ROW = re.compile(r"^\[ivy\] (?P<rest>[^<\n]+)$", re.M)
_ACTIVE = re.compile(r"^\S+\* · (?P<workflow>[a-z]+)/(?P<specialist>[a-z]+) · phase (?P<phase>[0-7])$")
_IDLE = re.compile(r"^(?:\S+\*|no workspace) · idle$")
_SET_CALL = re.compile(r"ivy_workflow_state\(([^)]*)\)", re.S)

# A sentence that tells the loop to write a line: one of these verbs, then the
# line itself in backticks, beginning with its prefix.
_TOLD_TO_WRITE = re.compile(
    r"(?i)\b(?:emit|write|say why|say so once)\b[^`]{0,80}`(\[ivy(?:-[a-z0-9]+)?\])"
)


def _skill() -> str:
    return ORCHESTRATOR.read_text(encoding="utf-8")


def _section(heading: str) -> str:
    """The text from `heading` up to the next heading of the same level."""
    text = _skill()
    start = text.find(f"\n{heading}\n") + 1
    assert start, f"the skill has no section {heading!r}"
    level = heading.split(" ", 1)[0]
    end = text.find(f"\n{level} ", start + len(heading))
    return text[start:] if end == -1 else text[start:end]


def _marker_rows(prefix: str) -> list[str]:
    """The rows of the marker table whose first cell is `prefix`."""
    return [
        line
        for line in OUTPUT_STYLE.read_text(encoding="utf-8").splitlines()
        if line.startswith(f"| `{prefix}`")
    ]


def _emitters(prefix: str) -> list[str]:
    """The hook and script sources that hold `prefix`."""
    return [
        str(path.relative_to(PLUGIN_ROOT))
        for root in ("hooks", "scripts")
        for path in (PLUGIN_ROOT / root).rglob("*")
        if path.suffix in {".py", ".sh"}
        and prefix in path.read_text(encoding="utf-8", errors="replace")
    ]


def _specialists() -> dict[str, str]:
    """`workflow -> specialist`: the entry table's rows, and `meta` under its own name."""
    rows = {"meta": "meta"}
    for line in _section(ENTRY).splitlines():
        cells = [c.strip().strip("`") for c in line.strip().strip("|").split("|")]
        if len(cells) == 2 and cells[0] != "Intent" and not set(cells[0]) <= set("-: "):
            rows[cells[0]] = cells[1]
    return rows


def _next_step_cells() -> set[tuple[str, str]]:
    """`(workflow, phase)` for every cell of the block's next-step table."""
    cells = set()
    for line in _section(BLOCK).splitlines():
        parts = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(parts) != 2 or not re.fullmatch(r"[a-z]+", parts[0]):
            continue
        for phase in re.findall(r"`([0-9])`", parts[1]):
            cells.add((parts[0], phase))
    return cells


def _phases_the_ops_skills_write() -> set[tuple[str, str]]:
    """`(workflow, phase)` for every `set` call an ops-skill tree documents."""
    written = set()
    for tree in sorted((PLUGIN_ROOT / "skills").glob("*-ops")):
        for path in sorted(tree.rglob("*.md")):
            for call in _SET_CALL.findall(path.read_text(encoding="utf-8")):
                workflow = re.search(r'workflow="([a-z]+)"', call)
                phase = re.search(r'phase="([0-9])"', call)
                if 'action="set"' in call and workflow and phase:
                    written.add((workflow.group(1), phase.group(1)))
    return written


@pytest.mark.parametrize(
    ("prefix", "section"),
    [("[ivy-loop]", "## Dispatch decision"), ("[ivy]", BLOCK)],
)
def test_a_prefix_of_the_loop_has_one_row_and_no_other_writer(prefix: str, section: str):
    """A prefix a hook also emitted would make a missing hook line unreadable."""
    assert prefix in _section(section)
    rows = _marker_rows(prefix)
    assert len(rows) == 1, rows
    assert THE_SKILL in rows[0], rows[0]
    assert _emitters(prefix) == []


def test_the_pause_rule_shows_its_line_on_the_loops_prefix():
    """An announcement under a hook's prefix would pass for that hook's own line."""
    rule = next(
        paragraph
        for paragraph in _section("## Dispatch decision").split("\n\n")
        if paragraph.startswith("**Announce before you block.**")
    )
    assert "`[ivy-loop] " in rule, rule


def test_every_line_the_loop_is_told_to_write_begins_with_a_prefix_of_its_own():
    """The loop writing a hook's prefix would pass for that hook having run."""
    told = sorted(set(_TOLD_TO_WRITE.findall(_skill())))
    assert told, "no instruction to write a prefixed line was found; the wording moved"
    borrowed = [
        prefix
        for prefix in told
        if not any(THE_SKILL in row for row in _marker_rows(prefix))
    ]
    assert not borrowed, f"the skill tells the loop to write a prefix it does not own: {borrowed}"


def test_the_block_shows_its_three_lines_in_the_order_a_session_writes_them():
    """The form is what a session copies, so a line missing from it is a line never written."""
    form = _section(BLOCK).split("```", 2)[1]
    lines = [line for line in form.splitlines() if line.strip()]
    assert [line.split(" ", 1)[0] for line in lines] == ["[ivy]", "Was", "Next:"], lines


def test_every_state_row_shown_names_a_workflow_and_a_specialist_that_exist():
    """An example is copied as readily as a rule, so each one must be a row a session could write."""
    from lib.workflow_state.context import _KNOWN_WORKFLOWS

    specialists = _specialists()
    rows = [m.group("rest").strip("`. ") for m in _STATE_ROW.finditer(_skill())]
    assert rows, "the skill shows no example of a state row"
    for row in rows:
        if _IDLE.match(row):
            continue
        shown = _ACTIVE.match(row)
        assert shown, f"not a state row a session could write: {row!r}"
        workflow, specialist = shown["workflow"], shown["specialist"]
        assert workflow in _KNOWN_WORKFLOWS, row
        assert specialists.get(workflow) == specialist, row
        assert (PLUGIN_ROOT / "agents" / f"ivy-{specialist}-agent.md").is_file(), row
        assert (workflow, shown["phase"]) in _phases_the_ops_skills_write(), row


def test_the_next_step_table_covers_the_phases_the_ops_skills_write():
    """A documented call is a call: a phase a specialist can record needs its next step, and no other does."""
    written = _phases_the_ops_skills_write()
    assert written, "no `set` call was found in the ops-skill trees; the call shape moved"
    assert _next_step_cells() == written


def test_the_resume_question_carries_a_typed_form_on_each_arm():
    """Where no menu can be shown, the typed form is the only way to answer."""
    skill = _skill()
    arms = {
        name: next(
            (line for line in skill.splitlines() if line.startswith(f"> - **{name}**")), ""
        )
        for name in ("Resume", "Switch", "Idle")
    }
    assert "`/ivy resume`" in arms["Resume"], arms["Resume"]
    assert "`/ivy <intent> <protocol>`" in arms["Switch"], arms["Switch"]
    assert "`/ivy stop`" in arms["Idle"], arms["Idle"]


def test_switching_workflow_is_a_set_and_never_a_clear():
    """The engine records the replaced workflow as superseded; a clear before the set records another outcome."""
    arm = next(line for line in _skill().splitlines() if line.startswith("> - **Switch**"))
    assert "superseded" in arm, arm
    assert 'action="clear"' not in arm, arm


def test_no_branch_asks_which_mode_to_start():
    """A request is classified, so a menu of modes asks for what the loop already decides."""
    skill = _skill()
    assert "Which mode?" not in skill
    assert "mode pick" not in skill


def test_the_status_view_names_the_rows_it_reads():
    """Each line of the view has a source; a source the journal does not hold leaves the line empty."""
    from lib.workflow_state.context import _VALID_EVENT_TYPES

    view = _section(BLOCK).split("### The status view", 1)[1]
    for event_type in ("workflow_ended", "gate_verdict", "phase_transition"):
        assert f"`{event_type}`" in view, event_type
        assert event_type in _VALID_EVENT_TYPES, event_type
    assert "`last_verify`" in view
    assert "`ts`" in view
    assert "`Was`" in view


def test_the_return_rule_reads_the_field_the_contract_gives_a_specialists_reply():
    """The loop can act only on what a reply carries, so the field it reads must be one the contract defines."""
    field = "next_dispatch_hint"
    assert f"`{field}`" in _section(RETURN)
    specialists_shape = CONTRACT.read_text(encoding="utf-8").split("### 6.1 Specialist agents", 1)[1]
    assert f'"{field}"' in specialists_shape.split("### 6.2", 1)[0]


def test_the_proposal_line_is_a_typed_form_of_the_entry_grammar():
    """A proposal the user can type back must be a form the entry section accepts."""
    proposal = re.search(r"`(→ /ivy [^`]+)`", _section(RETURN))
    assert proposal, "the return section shows no proposal line"
    # The twin is the hook's line since Workflow Navigation Landing 39, shown under its prefix.
    twin = re.search(r"`\[ivy-twin\] (→ /ivy [^`]+)`", _section(ENTRY))
    assert twin, "the entry section shows no typed twin"
    form = re.compile(r"→ /ivy <intent> <protocol>(?=\s)")
    assert form.match(proposal.group(1)), proposal.group(1)
    assert form.match(twin.group(1)), twin.group(1)


def test_a_typed_intent_over_a_live_workflow_is_a_set_and_never_a_clear():
    """The same rule as the Switch arm, at the other door a user can come through."""
    bullet = next(
        line for line in _section(ENTRY).splitlines() if line.startswith("- **`<intent> [protocol]`**")
    )
    assert "superseded" in bullet, bullet
    assert 'action="clear"' not in bullet, bullet


def test_the_loops_knowledge_gate_records_a_candidate_and_asks_no_critic():
    """The vote is taken once, on rows the turn-end hook counted; a second vote here would charge it twice."""
    from lib.workflow_state import knowledge_capture
    from lib.workflow_state.context import _EVENT_PAYLOAD_SCHEMA

    gate = _section("## Knowledge Gate")
    assert "critic" not in gate.replace("knowledge-capture vote", ""), gate
    call = re.search(r'event_type="progress",\s*state=\'(\{.*?\})\'\)', gate, re.S)
    assert call, "the knowledge gate documents no progress append with a state= payload"
    payload = json.loads(call.group(1))
    assert payload.get("kind") == "candidate_learning", payload
    assert set(_EVENT_PAYLOAD_SCHEMA["progress"]["required"]) <= set(payload), payload
    assert 'event_type="decision"' not in gate, gate
    row = {"ts": "2026-01-01T00:00:00+00:00", "type": "progress", "payload": payload}
    candidates = knowledge_capture.extract_candidates(
        [row], since_ts="", until_ts="2026-01-02T00:00:00+00:00"
    )
    assert len(candidates) == 1, candidates


def test_the_status_view_copies_the_rows_of_hand_run_maps_the_hook_hands_it():
    """Only a hook reads the plugin option, so `statusline/sync.py` reads the maps and the view copies them.

    The view names the hook's marker and its row in the marker table, and the hook writes that marker.
    """
    view = _section(BLOCK).split("### The status view", 1)[1]
    assert "`[ivy-maps]`" in view
    assert "verbatim" in view
    assert "`enable_ticket_claim`" in view
    hook = (PLUGIN_ROOT / "hooks" / "scripts" / "statusline" / "sync.py").read_text(encoding="utf-8")
    assert '"[ivy-maps] ' in hook
    table = OUTPUT_STYLE.read_text(encoding="utf-8")
    assert re.search(r"^\| `\[ivy-maps\]` \| UserPromptSubmit \| `statusline/sync\.py` \|", table, re.M)
