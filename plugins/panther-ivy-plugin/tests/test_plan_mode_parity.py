"""Parity: plan-mode detection signals in the maintainer rule and the runtime copy.

``.claude/rules/plan-mode.md:10`` declares the split in its own words -- *"This is a
maintainer reference. The runtime copy is ``skills/ivy/SKILL.md`` § 'Plan-mode
skip'."* -- and the rule's own header explains why the split had to exist: its
``paths:`` globs fire on a **Read**, and plan mode has to be detected at the
**start of a turn**, which no Read precedes. So the detection signals were inlined
into the orchestrator body, and ``plan-mode.md`` kept a second copy for whoever
checks the pair against each other.

A declared maintainer-copy/runtime-copy split with no guard is exactly how two
copies drift, and the rule closes with an instruction to a maintainer -- *"Change
both together."* Instructions to a maintainer are precisely what this plugin has
learned not to rely on (``agent-dispatch.md``: a caller-side instruction "fired 6
times across a ~2.5 GB session corpus"). ``test_iron_law_card_parity.py`` and
``test_return_shape_parity.py`` both make that argument for their own pairs. This
test is the enforcement for this one.

**The two directions fail differently, which is why the message names the side.**
``SKILL.md`` is the copy that actually runs -- it loads on ``Skill()``, and on the
``/panther-ivy-plugin:ivy`` slash form, which injects the whole orchestrator body.
So a signal in the rule but **not** in ``SKILL.md`` means that detection path is
unenforced in production. A signal in ``SKILL.md`` but **not** in the rule means the
maintainer reference lies to the next person who does the job it exists for.

**Scope: three detection literals, not four.** The ticket that commissioned this
guard also asked it to compare the ``state``-not-``payload`` keyword the two copies
carry (``plan-mode.md:55``, ``SKILL.md:71``). It is deliberately **excluded**:
``test_documented_tool_params.py`` already asserts every documented MCP call's
parameter names against a committed snapshot of the live tool schemas, and it scans
``_PLUGIN_ROOT.rglob(...)``, so it already covers both files -- with that exact
defect as its stated motivating case. A pairwise string comparison here would be
strictly weaker than a schema-backed plugin-wide one, and forking a mechanism the
repo already maintains is what commit ``b18e60b`` deleted a guard for.

**Two extraction choices, both deliberate:**

- **Anchored on the phrase ``Detection signals``, not on a heading.** The two
  headings differ in form (``## Detection signals`` versus ``**Detection signals**
  -- any one is sufficient.``), so matching heading syntax would be brittle; both
  contain the phrase. Anchoring on "the first numbered list in the file" would be
  worse -- both files also carry a 5-step authoring list whose items 1-3 contain
  backticks, and it would silently start reading that one the moment the sections
  are reordered.
- **The first backticked span per item, not the whole line.** ``plan-mode.md:28``
  carries two backticked spans, the path shape and an ``e.g.`` example. Comparing
  whole lines would fail on prose that legitimately differs between a maintainer
  reference and a runtime directive, which is not drift.

The count assertion is its own test rather than a bare precondition: without it a
heading rename makes both sides extract ``[]``, and ``[] == []`` passes green while
guarding nothing. A vacuous pass is a construction error in this plugin.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
RULE_MD = PLUGIN_ROOT / ".claude" / "rules" / "plan-mode.md"
RUNTIME_MD = PLUGIN_ROOT / "skills" / "ivy" / "SKILL.md"

# Present in both files regardless of how the heading around it is formatted.
_ANCHOR = "Detection signals"

# A markdown ordered-list item: `1. `, `2. `, ... with optional leading indent.
_NUMBERED_ITEM_RE = re.compile(r"^\s*\d+\.\s")

_BACKTICKED_RE = re.compile(r"`([^`]+)`")

# "Any single indicator is sufficient" -- the list is three long in both copies.
_EXPECTED_SIGNALS = 3


def _detection_signals(path: Path) -> list[str]:
    """Return the backticked literal from each detection-signal list item, in order."""
    lines = path.read_text(encoding="utf-8").splitlines()

    anchored = [i for i, line in enumerate(lines) if _ANCHOR in line]
    assert anchored, (
        f"the phrase {_ANCHOR!r} was not found in {path}. This test anchors on that "
        "phrase to locate the detection-signal list; if the section was renamed, "
        "rename it in both copies and update _ANCHOR here in the same change."
    )

    signals: list[str] = []
    for line in lines[anchored[0] + 1 :]:
        if not _NUMBERED_ITEM_RE.match(line):
            if signals:
                break  # the list ended
            continue  # prose between the anchor and the list
        match = _BACKTICKED_RE.search(line)
        assert match, (
            f"detection-signal item {len(signals) + 1} in {path.name} carries no "
            f"backticked literal: {line.strip()!r}. Each signal is a literal phrase "
            "the model matches against, so it must be quoted as one."
        )
        signals.append(match.group(1))

    return signals


def test_each_copy_declares_exactly_three_detection_signals():
    """Neither copy may extract to an empty list, which would pass parity vacuously.

    The three exist because plan-mode activation surfaces in different places
    depending on whether it came from a CLI flag, a keybinding, or ``EnterPlanMode``
    mid-session, so losing one loses a whole activation path. This test also fails
    loudly, and by name, if a heading rename breaks the anchor -- rather than
    letting the parity check below compare two empty lists and report success.
    """
    for path in (RULE_MD, RUNTIME_MD):
        signals = _detection_signals(path)
        assert len(signals) == _EXPECTED_SIGNALS, (
            f"{path.name} declares {len(signals)} plan-mode detection signals "
            f"({signals}), expected {_EXPECTED_SIGNALS}. If a signal was genuinely "
            "added or removed, change both copies and _EXPECTED_SIGNALS together."
        )


def test_the_plan_mode_detection_signals_are_identical_in_both_copies():
    """The runtime copy is what detects plan mode; the rule is only a reference.

    Equality covers both directions, but they are not equally bad, so the message
    names the stale side: a signal missing from ``SKILL.md`` is a production
    defect, while one missing from ``plan-mode.md`` is a maintainer reference that
    has stopped telling the truth.
    """
    rule = _detection_signals(RULE_MD)
    runtime = _detection_signals(RUNTIME_MD)

    if rule != runtime:
        missing_from_runtime = [s for s in rule if s not in runtime]
        missing_from_rule = [s for s in runtime if s not in rule]
        detail = []
        if missing_from_runtime:
            detail.append(
                f"{missing_from_runtime} is in {RULE_MD.name} but NOT in "
                f"{RUNTIME_MD.name} -- that detection path is unenforced in "
                "production, since the orchestrator body is the copy that runs"
            )
        if missing_from_rule:
            detail.append(
                f"{missing_from_rule} is in {RUNTIME_MD.name} but NOT in "
                f"{RULE_MD.name} -- the maintainer reference is stale"
            )
        if not detail:
            detail.append(
                f"the same signals appear in a different order: "
                f"{RULE_MD.name}={rule} vs {RUNTIME_MD.name}={runtime}"
            )
        raise AssertionError(
            "plan-mode detection signals have drifted. "
            + "; ".join(detail)
            + f". Change {RULE_MD.name} and {RUNTIME_MD.name} together."
        )
