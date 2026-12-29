"""A read of a protocol that has no folder yet is refused, and the two skills say what to do.

The first build of a protocol starts with such a read: the builder's own
opening step, and the loop's look for the build effort. A refusal with no way
on would end the build before it began.
"""

from __future__ import annotations

import pytest

from tests._agent_files import SKILLS

pytestmark = pytest.mark.unit


def _passage(skill: str, start: str, end: str) -> str:
    text = (SKILLS / skill / "SKILL.md").read_text(encoding="utf-8")
    assert text.count(start) == 1, (skill, start)
    return " ".join(text.split(start, 1)[1].split(end, 1)[0].split())


def test_the_builder_makes_the_folder_and_reads_again():
    step = _passage("scaffold-ops", "\n### Step 0 ", "\n### Phase 1 ")
    refused = "refused with ERROR `invalid_argument` because `<protocol>` names no directory under `protocol-testing/`"
    assert step.index('action="get"') < step.index(refused)
    assert "make its folder first, then read again" in step


def test_the_loop_makes_the_folder_before_it_looks_for_the_effort():
    passage = _passage("ivy", "**A build is dispatched into its build effort.**", "Otherwise open one first:")
    refused = "A refusal that says `<protocol>` names no directory under `protocol-testing/` means the protocol is new"
    assert passage.index('action="get_build"') < passage.index(refused)
    assert passage.index("make its folder first.") < passage.index("names a file")
