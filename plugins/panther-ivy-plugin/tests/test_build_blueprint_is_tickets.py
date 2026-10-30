"""A build's blueprint is the build effort's work tickets, not `layers`.

Each planned file of a build is a work ticket in the build effort, opened
through the record action; build order is blockers, and a file compiled closes
its ticket done, citing the compile. `build-state.yaml` names the effort and
keeps no `layers` going forward; a block written before stays exactly as it is.
The procedure lives in prose that reaches the model, so this test reads the
prose: no skill, overlay or agent tells a build to write or read the `layers`
block, scaffold-ops prescribes the ticket acts, the orchestrator opens the
effort with the user's answer before it dispatches a build, and every example
call a model is told to copy is well formed.
"""

from __future__ import annotations

import json
import pathlib
import re

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = pathlib.Path(__file__).parents[1]
SKILLS = PLUGIN_ROOT / "skills"
SCAFFOLD = SKILLS / "scaffold-ops"
SCAFFOLD_SKILL = SCAFFOLD / "SKILL.md"
LAYER_SCAFFOLDING = SCAFFOLD / "references" / "layer-scaffolding.md"
ORCHESTRATOR = SKILLS / "ivy" / "SKILL.md"
CRITIC_PROMPTS = SKILLS / "ivy" / "references" / "critic_prompts"

# What told a build to keep its blueprint in `layers`: a dotted or colon
# address into the block, a layer status kept in the file, and the block in a
# build-state example.
_LAYERS_WORDING = (
    re.compile(r"build-state\.yaml`?[.:]\s*`?layers"),
    re.compile(r"build-state\.yaml`?\s+(?:layer\s+)?status"),
    re.compile(r"status in `?build-state\.yaml"),
)

# Files whose example calls a model copies while it builds.
_EXAMPLE_FILES = (
    SCAFFOLD_SKILL,
    LAYER_SCAFFOLDING,
    SCAFFOLD / "references" / "blueprint-methodology-choices.md",
    SCAFFOLD / "references" / "background-compilation.md",
    ORCHESTRATOR,
    CRITIC_PROMPTS / "g0_plan.md",
    CRITIC_PROMPTS / "g1_exploration.md",
    CRITIC_PROMPTS / "g2_modeling.md",
)

_CALL_START = re.compile(r"\b(ivy_workflow_state|ivy_compile)\(")
_OPENERS = {"(": ")", "[": "]", "{": "}"}


def _flat(text: str) -> str:
    return " ".join(text.split())


def _prose_files() -> list[pathlib.Path]:
    roots = (SKILLS, PLUGIN_ROOT / "styles", PLUGIN_ROOT / "agents")
    return sorted(p for root in roots for p in root.rglob("*.md"))


def _call_at(text: str, start: int) -> tuple[str | None, str]:
    """The call text from ``start`` to its closing parenthesis, or why not.

    Brackets are counted outside string literals only; a quote opened is
    closed by the same quote.
    """
    stack: list[str] = []
    quote: str | None = None
    for i in range(start, min(len(text), start + 2000)):
        ch = text[i]
        if quote:
            if ch == quote:
                quote = None
            continue
        if ch in "\"'":
            quote = ch
        elif ch in _OPENERS:
            stack.append(_OPENERS[ch])
        elif ch in ")]}":
            if not stack or stack.pop() != ch:
                return None, f"unbalanced {ch!r} at offset {i - start}"
            if not stack:
                return text[start : i + 1], ""
    return None, "no closing parenthesis"


def test_no_prose_keeps_a_build_blueprint_in_the_layers_block():
    offenders = []
    for path in _prose_files():
        text = _flat(path.read_text(encoding="utf-8"))
        for pattern in _LAYERS_WORDING:
            for match in pattern.finditer(text):
                offenders.append(f"{path.relative_to(PLUGIN_ROOT)}: {match.group(0)!r}")
    assert not offenders, "a build's blueprint is the effort's tickets:\n" + "\n".join(
        offenders
    )


def test_the_build_state_example_carries_no_layers_block():
    text = SCAFFOLD_SKILL.read_text(encoding="utf-8")
    assert not re.search(r"^\s*layers:", text, re.MULTILINE)
    assert re.search(r"^\s*effort:", text, re.MULTILINE)


def test_scaffold_ops_prescribes_the_ticket_acts():
    text = SCAFFOLD_SKILL.read_text(encoding="utf-8") + LAYER_SCAFFOLDING.read_text(
        encoding="utf-8"
    )
    for act in ("open_ticket", "claim", "close"):
        assert f'act="{act}"' in text, act
    assert ".panther-ivy/preserved/" in text


def test_every_build_compile_keeps_its_output():
    """Without `protocol` a compile keeps no output, so its ticket's close cites nothing."""
    for path in (SCAFFOLD_SKILL, LAYER_SCAFFOLDING):
        calls = re.findall(r"ivy_compile\([^)]*\)", path.read_text(encoding="utf-8"))
        assert calls, path.name
        for call in calls:
            assert 'protocol="<protocol>"' in call, f"{path.name}: {call}"


def test_the_attempt_key_is_the_files_stem():
    text = _flat(LAYER_SCAFFOLDING.read_text(encoding="utf-8"))
    assert "stem" in text
    assert "canonical name" not in text


def test_the_orchestrator_opens_the_build_effort_with_the_users_answer():
    text = ORCHESTRATOR.read_text(encoding="utf-8")
    assert 'act="open_effort"' in text
    assert '"by": "user"' in text and '"record_id"' in text
    # A shell read that expands a variable asks the user's permission first.
    assert re.search(
        r"with the `Read` tool, not a shell command.{0,200}`questions\.jsonl`", _flat(text)
    )


def test_a_build_state_write_leaves_the_hand_kept_blocks_out():
    # `set_build` keeps a hand-kept block the state leaves out and refuses a
    # change to one, so both writers leave the four out and carry the rest.
    for path in (SCAFFOLD_SKILL, ORCHESTRATOR):
        text = _flat(path.read_text(encoding="utf-8"))
        assert (
            "leave `layers`, `decisions`, `tracks` and `open_items` out" in text
        ), path.name
        assert "every other key" in text, path.name
        # A write told to carry every key would re-send the four blocks.
        assert "every key" not in text, path.name
        assert "replaces the whole file" not in text, path.name


def test_the_build_overlay_and_the_build_critics_read_the_effort():
    overlay = _flat((PLUGIN_ROOT / "styles" / "overlays" / "build.md").read_text("utf-8"))
    assert "one row per layer" not in overlay
    assert "work ticket" in overlay
    for name in ("g0_plan.md", "g1_exploration.md", "g2_modeling.md"):
        rubric = _flat((CRITIC_PROMPTS / name).read_text(encoding="utf-8"))
        assert "build effort" in rubric, name
        assert "tickets/" in rubric, name


def test_the_g1_critic_reads_prior_blockers_from_the_effort_alone():
    # A home's pending `tracks` and `open_items` entries are migrated into
    # tickets, and the blocks are kept only as history no writer changes, so
    # the exploration critic's check procedure reads neither block.
    rubric = _flat((CRITIC_PROMPTS / "g1_exploration.md").read_text(encoding="utf-8"))
    procedure = rubric[
        rubric.index("<check_procedure>") : rubric.index("</check_procedure>")
    ]
    assert "Prior-session blockers" in procedure
    assert "build effort's tickets opened in an earlier session" in procedure
    assert "`open_items`" not in procedure
    assert "`tracks`" not in procedure
    assert "Track status honesty" not in procedure


def test_every_example_call_is_well_formed():
    problems = []
    for path in _EXAMPLE_FILES:
        text = path.read_text(encoding="utf-8")
        for match in _CALL_START.finditer(text):
            call, why = _call_at(text, match.end() - 1)
            where = f"{path.relative_to(PLUGIN_ROOT)}:{text.count(chr(10), 0, match.start()) + 1}"
            if call is None:
                problems.append(f"{where}: {why}")
                continue
            state = re.search(r"state='([^']*)'", call)
            if state:
                try:
                    json.loads(state.group(1))
                except json.JSONDecodeError as exc:
                    problems.append(f"{where}: state is not JSON ({exc})")
    assert not problems, "\n".join(problems)
