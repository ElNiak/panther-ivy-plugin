"""Every summary template names only fields the SessionEnd hook computes.

Style-composition map, ticket 06: the templates under ``styles/summaries/``
became the summary's actual source, and "a template may name only fields the
hook computes". Until 2026-09-23 no code read these files, and they asked for
fields nothing ever produced (isolates attempted, claim resolutions by type,
layer progress). This test is what keeps that from coming back: a placeholder
the hook does not compute renders as nothing, silently.
"""

from __future__ import annotations

import pathlib
import re
import sys

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = pathlib.Path(__file__).parents[1]
SUMMARIES = PLUGIN_ROOT / "styles" / "summaries"

_PLACEHOLDER = re.compile(r"\{(\w+)\}")


def _fields() -> tuple[frozenset[str], frozenset[str]]:
    sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))
    from render.summary.helpers import RUN_FIELDS, SESSION_FIELDS

    return RUN_FIELDS, SESSION_FIELDS


def _templates() -> list[pathlib.Path]:
    return sorted(SUMMARIES.glob("*.md"))


def test_there_is_a_template_per_workflow_and_a_general_one():
    names = {p.stem for p in _templates()}
    assert names == {"refine", "review", "triage", "experiment", "meta", "build", "none"}


@pytest.mark.parametrize("template", _templates(), ids=lambda p: p.stem)
def test_every_placeholder_is_a_computed_field(template):
    run_fields, session_fields = _fields()
    allowed = session_fields if template.stem == "none" else run_fields
    names = set(_PLACEHOLDER.findall(template.read_text()))
    assert names, f"{template.name} names no field at all"
    assert names <= allowed, f"{template.name} names uncomputed {sorted(names - allowed)}"


@pytest.mark.parametrize(
    "template", [p for p in _templates() if p.stem != "none"], ids=lambda p: p.stem
)
def test_every_workflow_section_opens_with_its_heading_and_home(template):
    first = template.read_text().splitlines()[0]
    assert first.startswith("## ") and first.endswith("({home})")


@pytest.mark.parametrize(
    "template", [p for p in _templates() if p.stem != "none"], ids=lambda p: p.stem
)
def test_every_workflow_section_names_the_specialists_dispatched_in_it(template):
    """A workflow template with no such line hides dispatches the journal holds.

    The dispatch hook journals a specialist's start in whichever workflow is
    active, so every workflow's section can have specialists to name.
    """
    assert "dispatches" in set(_PLACEHOLDER.findall(template.read_text()))
