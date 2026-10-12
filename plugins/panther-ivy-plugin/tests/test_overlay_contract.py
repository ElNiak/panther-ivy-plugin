"""Every workflow overlay keeps the composition contract.

Ruled by the style-composition map (tickets 03 and 04, 2026-09-23) and landed
by its ticket 08. An overlay is composed on every prompt while a workflow is
active, on top of the Ivy Guided output style, and the two must agree on who
owns what. The Claude Code docs define no precedence between an output style
and a per-turn hook reminder (ticket 02), so the contract is stated in the text
on both sides: the style lists what it yields, and each overlay opens by naming
exactly that. This test holds the two lists identical, and holds each overlay to
the shape the contract fixes: a hand-off table the loop reads, a Gate verdict
section, no "Next Steps" (the per-turn block owns the next step), no per-phase
modifiers (phases are free labels), no ``pending_dispatch`` (the loop
dispatches), and specialist sections that name real agents.

The composer looks an overlay up by the workflow value, so each file is named
after its workflow and no alias exists.
"""

from __future__ import annotations

import pathlib
import re

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = pathlib.Path(__file__).parents[1]
OVERLAYS = PLUGIN_ROOT / "styles" / "overlays"
STYLE_MD = PLUGIN_ROOT / "output-styles" / "ivy-guided.md"
AGENTS = PLUGIN_ROOT / "agents"

# The dimensions an overlay may override, as the output style states them.
YIELD_PHRASE = (
    "verbosity, tone, structure, the sections a reply must contain, how tool "
    "results are presented, and procedure reminders with the workflow's hand-off "
    "table"
)

_SPECIALIST_HEADING = re.compile(r"^### When (\S+) returns\s*$", re.MULTILINE)


def _overlays() -> list[pathlib.Path]:
    return sorted(OVERLAYS.glob("*.md"))


def _title(overlay: pathlib.Path) -> str:
    return overlay.stem.capitalize()


def _flat(text: str) -> str:
    """Collapse line wrapping so a phrase is found across a line break."""
    return " ".join(text.split())


def test_the_overlay_set_is_the_six_contracted_workflows():
    assert {p.stem for p in _overlays()} == {
        "build",
        "refine",
        "review",
        "triage",
        "experiment",
        "meta",
    }


def test_the_output_style_states_the_yield_list():
    assert YIELD_PHRASE in _flat(STYLE_MD.read_text())


@pytest.mark.parametrize("overlay", _overlays(), ids=lambda p: p.stem)
def test_each_overlay_opens_by_naming_what_it_overrides(overlay):
    text = overlay.read_text()
    assert text.startswith(f"# {_title(overlay)} -- Workflow Overlay\n")
    header = _flat(text.split("\n## ", 1)[0])
    assert f"**Overrides Ivy Guided on:** {YIELD_PHRASE}." in header
    assert (
        "The teaching floor and the citation and formatting rules still hold." in header
    )


@pytest.mark.parametrize("overlay", _overlays(), ids=lambda p: p.stem)
def test_each_overlay_has_the_contracted_sections(overlay):
    text = overlay.read_text()
    for section in (
        "## Voice",
        "## Mandatory sections",
        "## Tool-result presentation",
        "## Procedure reminders",
        "## Hand-off table",
        "## Specialist sections",
    ):
        assert f"\n{section}\n" in text, f"{overlay.name} lacks {section}"
    assert "**Gate verdict**" in text
    assert "The loop decides; this table informs." in text


@pytest.mark.parametrize("overlay", _overlays(), ids=lambda p: p.stem)
def test_no_overlay_carries_what_the_contract_moved_elsewhere(overlay):
    text = overlay.read_text()
    assert "Next Steps" not in text, "the per-turn block owns the next step"
    assert "Phase Modifiers" not in text, "phase modifiers were dropped"
    assert "pending_dispatch" not in text, "the loop dispatches"
    for retired in ("navigate", "verify workflow", "scaffold"):
        assert retired not in text.lower(), f"{overlay.name} names {retired!r}"


@pytest.mark.parametrize("overlay", _overlays(), ids=lambda p: p.stem)
def test_every_specialist_section_names_a_real_agent(overlay):
    agents = _SPECIALIST_HEADING.findall(overlay.read_text())
    assert agents, f"{overlay.name} has no specialist section"
    for agent in agents:
        assert (AGENTS / f"{agent}.md").is_file(), f"{overlay.name}: no agent {agent}"
