"""How the orchestrator asks the user a determination question, as its body states it.

A user's answer becomes a determination only when the question call carries a
framing in ``metadata.source``. The body holds what the asking step cannot do
without (which questions are determinations, the skeleton, the home, the mark)
and points at ``references/framing.md`` for the rest, read when the question
needs it. A specialist that hands a choice back is answered the same way. These
tests pin the sentences a model acts on; ``test_framing_reference.py`` holds the
skeleton and the reference to the reader.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SKILL = (PLUGIN_ROOT / "skills" / "ivy" / "SKILL.md").read_text()
HEADING = "## Asking the user a determination question"


def _flat(text: str) -> str:
    return " ".join(text.split())


def _section(heading: str) -> str:
    assert heading in SKILL, f"the orchestrator body has no '{heading}' section"
    return _flat(SKILL.split(heading, 1)[1].split("\n## ", 1)[0])


class TestTheSection:
    def test_it_says_which_questions_are_determinations(self):
        section = _section(HEADING)
        assert "is a **determination question**" in section
        assert "the confirmation of a ruling the user gave in prose" in section
        assert "a re-ask of an earlier ruling" in section

    def test_it_says_what_carries_no_framing(self):
        section = _section(HEADING)
        assert "A routing or navigation question" in section
        assert "carries no framing" in section

    def test_it_says_where_the_framing_travels(self):
        section = _section(HEADING)
        assert "as a **string** in the call's `metadata.source`" in section

    def test_it_says_to_name_the_home_and_why(self):
        section = _section(HEADING)
        assert "Always name `home`" in section
        assert "when no workflow is active there is none" in section

    def test_it_says_to_name_the_file_beside_a_tag_or_a_symbol(self):
        section = _section(HEADING)
        assert "Name `file` beside a requirement tag or a symbol" in section
        assert "the source version is not stamped" in section
        assert "Grep the tag under `protocol-testing/<protocol>/` first" in section

    def test_it_says_how_to_mark_the_recommendation(self):
        assert "with the `(Recommended)` suffix" in _section(HEADING)

    def test_it_points_at_the_reference_for_the_rest(self):
        section = _section(HEADING)
        assert "Read `references/framing.md` when the question" in section
        for case in ("supersedes", "withdraws", "corrects", "re-asks", "Leave open",
                     "open discrepancy", "citations"):
            assert case in section.split("Read `references/framing.md` when the question", 1)[1]

    def test_the_key_table_stays_in_the_reference(self):
        assert "| `" not in _section(HEADING)


class TestAHandedBackChoice:
    def test_the_loop_asks_it_as_a_determination_question(self):
        returns = _section("## When a specialist returns")
        assert "`ask the user: <question>`" in returns
        assert "ask it in this turn as a determination question" in returns
        assert "taken from the reply's `claim`" in returns


class TestTheReferencesList:
    def test_it_names_the_framing_reference_and_when_to_read_it(self):
        listed = _section("## References")
        assert "`references/framing.md`" in listed
        assert "Read when a determination question" in listed
