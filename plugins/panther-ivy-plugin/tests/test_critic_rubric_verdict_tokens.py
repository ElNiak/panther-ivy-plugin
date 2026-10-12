"""The ten critic rubrics must emit the verdict token the tally can read.

Why this file exists, and why it is not part of ``test_gate_tally.py``:

``test_gate_tally.py`` feeds ``_tally_critic_verdict`` the token the *parser*
wants and asserts the parser accepts it. That is a consumer-side pin, and a
consumer-side pin is not a pin at all -- it passes no matter what the documents
a live critic actually reads happen to say. The suite was green while the
mechanism failed in production.

Measured 2026-09-11 by the ticket-09 live matrix
(``.scratch/what-actually-fires/issues/09-the-live-gate-probe.md``, finding 4):
six deferred gates fanned out three critics each, and ``record/return-shape.py``
was able to write only **three** of the six ``gate_verdict`` rows. On the other
three it journalled ``return_shape_violation`` -- "reply carries no
VERDICT_SOUND / VERDICT_UNSOUND / VERDICT_ABSTAIN token; contract section 6.2
requires one" -- because the critics had followed the ``VERDICT: <value>``
exemplar printed in their own rubric. The orchestrator noticed and hand-wrote
the verdict each time, so no gate was lost, but the mechanism was doing nothing.

The severity is not proportional to how many critics diverge. ``g3b`` had two
of three critics recorded normally and one refused; ``is_complete()`` never saw
a third verdict, so **no verdict was ever written**. One dissenting critic in
three is enough, and the failure is silent: the tally does not mis-count, it
never finishes.

So this file pins the PRODUCER side -- the exemplar text a critic is handed --
against a canonical token defined here, deliberately independent of
``return-shape.py``'s ``_VERDICT_RE``. Widening that parser (which this wave also
does, so a future drift degrades instead of stalling) must NOT be able to make
this test vacuous. If you are tempted to import ``_VERDICT_RE`` here, re-read
this paragraph: doing so reintroduces exactly the blind spot that let the
divergence ship.

The canonical form is the underscore token, because three places already pin it
and the rubrics were the lone outlier: ``agents/g-fidelity-critic.md:43``,
journaling-contract section 6.2 (quoted at ``g-fidelity-critic.md:15``), and
``tests/test_gate_tally.py``.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
RUBRIC_DIR = PLUGIN_ROOT / "skills" / "ivy" / "references" / "critic_prompts"

#: The canonical verdict token. Defined here on purpose -- see the module
#: docstring. This is the producer-side contract, not the parser's tolerance.
CANONICAL_VERDICT_RE = re.compile(r"\bVERDICT_(SOUND|UNSOUND|ABSTAIN)\b")

#: Any ``VERDICT`` token that is NOT the canonical one. The colon form carries a
#: space in every rubric (``VERDICT: UNSOUND``), but the character class stays
#: loose so a new separator is caught rather than quietly allowed.
NONCANONICAL_VERDICT_RE = re.compile(r"\bVERDICT(?!_(?:SOUND|UNSOUND|ABSTAIN)\b)\s*[:=-]\s*\w+")


#: The blind read-back auditor is NOT a gate critic. It returns a rendering of
#: what a predicate literally asserts and takes no part in any 2-of-3 vote, so
#: its rubric must teach NO verdict token of either form. `return-shape.py`
#: guards this by agent identity (`identity.kind == "auditor"` gets its own
#: branch, and `_tally_critic_verdict` must never see it), but the rubric is the
#: other half: an exemplar that teaches the auditor to emit `VERDICT_*` invites
#: exactly the miscount section 6.3 exists to prevent. Widening the parser makes
#: a stray token easier to match, so this pin matters more after this wave, not
#: less.
NON_CRITIC_RUBRICS = {"readback_auditor.md"}


def rubric_files() -> list[Path]:
    return sorted(RUBRIC_DIR.glob("*.md"))


def critic_rubric_files() -> list[Path]:
    return [p for p in rubric_files() if p.name not in NON_CRITIC_RUBRICS]


def test_the_rubric_directory_is_where_this_test_thinks_it_is():
    """A moved rubric directory must fail loudly, not silently pass zero files.

    Every assertion below is a loop over a glob, so an empty glob makes this
    whole file vacuously green -- the same failure mode the file exists to
    prevent, one level up.
    """
    files = rubric_files()
    assert files, f"no critic rubrics found under {RUBRIC_DIR}"
    assert len(files) >= 10, (
        f"expected at least the ten gate rubrics, found {len(files)}: "
        f"{[f.name for f in files]}"
    )


@pytest.mark.parametrize("rubric", rubric_files(), ids=lambda p: p.name)
def test_every_rubric_exemplar_uses_the_canonical_verdict_token(rubric: Path):
    """Each rubric's output-schema exemplars must carry ``VERDICT_<value>``.

    A rubric arrives WITH the dispatch and is the document that defines the
    critic's question, so its exemplar is what a critic copies. An exemplar the
    tally cannot parse stalls the gate.
    """
    offenders = [
        (n, line.strip())
        for n, line in enumerate(rubric.read_text().splitlines(), start=1)
        if NONCANONICAL_VERDICT_RE.search(line)
    ]
    assert not offenders, (
        f"{rubric.name} prints a non-canonical verdict exemplar; a critic that "
        f"copies it emits a reply record/return-shape.py cannot tally, and one "
        f"such critic in three stalls the gate silently:\n"
        + "\n".join(f"  {rubric.name}:{n}: {text}" for n, text in offenders)
    )


@pytest.mark.parametrize("rubric", critic_rubric_files(), ids=lambda p: p.name)
def test_every_critic_rubric_actually_shows_a_verdict_exemplar(rubric: Path):
    """A rubric with no exemplar at all would pass the check above vacuously."""
    assert CANONICAL_VERDICT_RE.search(rubric.read_text()), (
        f"{rubric.name} shows no VERDICT_<value> exemplar; the previous test "
        f"would pass it trivially"
    )


@pytest.mark.parametrize("rubric", sorted(NON_CRITIC_RUBRICS))
def test_the_readback_auditor_rubric_teaches_no_verdict_token(rubric: str):
    """The auditor renders; it never votes, so its rubric must show no verdict.

    Pinned in the opposite direction from every other rubric on purpose. If a
    future edit gives the auditor a `VERDICT_*` exemplar, the token becomes
    eligible to be counted into a gate fan-out the auditor takes no part in --
    `record/return-shape.py`'s `identity.kind == "auditor"` branch is the guard,
    and this is the pin that keeps the guard from being the only thing standing
    between a rendering and a vote.
    """
    text = (RUBRIC_DIR / rubric).read_text()
    assert not CANONICAL_VERDICT_RE.search(text), (
        f"{rubric} now shows a VERDICT_<value> exemplar; the read-back auditor "
        f"returns a rendering, never a verdict, and must take no part in a vote"
    )
    assert not NONCANONICAL_VERDICT_RE.search(text), (
        f"{rubric} now shows a verdict-shaped exemplar; see above"
    )
