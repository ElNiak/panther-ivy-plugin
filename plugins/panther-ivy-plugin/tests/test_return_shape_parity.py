"""Parity: contract §6, the ten agent bodies, and ``lib/return_shape.py``.

Three surfaces state the same return contract, and until 2026-09-10 nothing held
them together. §6.1's fenced core is repeated in six specialist bodies and
enforced by a seventh copy — the constants in ``lib/return_shape.py``. A drift
between any two of those is silent in both directions, which is the same
argument ``test_iron_law_card_parity.py`` makes for the iron-law card:

- a key in the **validator** but not the bodies silently rejects replies that
  followed the only spec the agent was given;
- a key in the **bodies** but not the validator is unenforced, so the read-back
  reports conformance it never checked.

Three files already tell maintainers to edit these together. Instructions to a
maintainer are precisely what this plugin has learned not to rely on
(``agent-dispatch.md``: a caller-side instruction "fired 6 times across a ~2.5 GB
session corpus"). This test is the enforcement.

``lib/return_shape.py`` is read with ``ast`` rather than imported, per the
precedent in ``test_iron_law_card_parity.py`` and
``test_observability_write_discipline.py``: importing a hook module at collection
time runs its side effects.

**The measured normalisation, and why it is one line and not a general cleanup:**
a body's block and rule §6.1's fenced core are byte-identical apart from a single
blank line after ``JSON shape:`` (the body has one, the rule does not). So blank
lines are dropped before comparison and nothing else is — normalising whitespace
generally would let a real indentation or spacing drift pass unnoticed, and the
point of a byte-level check is to catch exactly that.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
CONTRACT_MD = PLUGIN_ROOT / ".claude" / "rules" / "journaling-contract.md"
RETURN_SHAPE_PY = PLUGIN_ROOT / "hooks" / "scripts" / "lib" / "return_shape.py"
AGENTS_DIR = PLUGIN_ROOT / "agents"


def _load_return_shape():
    """Import `lib/return_shape.py` by path.

    The rest of this module reads the file as text or AST, which is the right
    tool for a parity check between prose and source. One test below needs the
    validator to actually RUN -- a behaviour claim about what it rejects is not
    settled by reading the regex that is supposed to reject it.
    """
    import importlib.util

    spec = importlib.util.spec_from_file_location("_rs_parity", RETURN_SHAPE_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

# The five specialists whose block must match the rule byte-for-byte.
_PLAIN_SPECIALISTS = (
    "ivy-refiner-agent",
    "ivy-builder-agent",
    "ivy-reviewer-agent",
    "ivy-triage-agent",
    "ivy-meta-agent",
)
# The sixth. Its `evidence_paths` line differs, sanctioned by §6.1 under D6.
_VARIANT_SPECIALIST = "ivy-experimenter-agent"

_BLOCK_START = "Return ≤ 800 words total. JSON shape:"


def _normalise(block: str) -> list[str]:
    """Drop blank lines; change nothing else. See the module docstring."""
    return [line for line in block.splitlines() if line.strip()]


def _rule_core() -> list[str]:
    """The fenced §6.1 core from the contract."""
    text = CONTRACT_MD.read_text()
    start = text.index("### 6.1 Specialist agents")
    fence_open = text.index("```", start)
    fence_close = text.index("```", fence_open + 3)
    return _normalise(text[fence_open + 3 : fence_close])


def _body_core(agent: str) -> list[str]:
    """The return block from an agent body, from the header to the closing brace."""
    text = (AGENTS_DIR / f"{agent}.md").read_text()
    start = text.index(_BLOCK_START)
    lines = text[start:].splitlines()
    out = []
    for line in lines:
        out.append(line)
        if line.rstrip() == "}":
            break
    else:  # pragma: no cover - a body with no closing brace is a broken file
        raise AssertionError(f"{agent}: return block has no closing '}}'")
    return _normalise("\n".join(out))


def _literal(name: str):
    """Read a module-level literal out of ``return_shape.py`` without importing."""
    tree = ast.parse(RETURN_SHAPE_PY.read_text())
    for node in tree.body:
        if isinstance(node, ast.AnnAssign):
            target = node.target
        elif isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
        else:
            continue
        if isinstance(target, ast.Name) and target.id == name and node.value:
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} not found in {RETURN_SHAPE_PY}")


# --- Assertion 1: the five plain specialists agree with the rule ------------


class TestBodiesMatchTheRule:
    @pytest.mark.parametrize("agent", _PLAIN_SPECIALISTS)
    def test_each_plain_specialist_matches_the_rule_core(self, agent):
        assert _body_core(agent) == _rule_core(), (
            f"{agent}'s return block has drifted from journaling-contract.md "
            f"§6.1. Edit both, or sanction the divergence in §6.1 the way the "
            f"experimenter's evidence_paths line is sanctioned."
        )

    def test_the_plain_specialists_all_match_each_other(self):
        """Stated separately from the rule check so a failure says which axis broke.

        Five bodies agreeing with each other but not with the rule is a
        different repair from one body drifting alone.
        """
        cores = {agent: _body_core(agent) for agent in _PLAIN_SPECIALISTS}
        first, expected = next(iter(cores.items()))
        for agent, core in cores.items():
            assert core == expected, f"{agent} differs from {first}"


# --- Assertion 2: the experimenter varies on exactly ONE line ---------------


class TestTheSanctionedVariance:
    def test_experimenter_differs_only_on_the_evidence_paths_line(self):
        """The D6-sanctioned variance, asserted explicitly so a SECOND one fails.

        `ivy-experimenter-agent` cites run artifacts (`outputs/<exp_id>/…`, the
        IUT log, the pcap) because for a trace verdict the run output *is* the
        evidence; a spec path would cite something the run never produced. That
        is one sanctioned line. Asserting "differs somewhere" would let a second,
        unsanctioned divergence ride along inside the exemption.
        """
        rule = _rule_core()
        body = _body_core(_VARIANT_SPECIALIST)
        assert len(body) == len(rule), (
            "the experimenter's block gained or lost a line; only a modified "
            "evidence_paths line is sanctioned"
        )
        differing = [i for i, (a, b) in enumerate(zip(body, rule)) if a != b]
        assert len(differing) == 1, (
            f"expected exactly 1 differing line (evidence_paths), got "
            f"{len(differing)}: {[body[i] for i in differing]}"
        )
        assert "evidence_paths" in body[differing[0]], (
            f"the one differing line is not evidence_paths: {body[differing[0]]!r}"
        )

    def test_the_experimenters_variance_is_still_a_path_list(self):
        """The sanction is "different paths", not "a different field shape"."""
        line = next(
            line for line in _body_core(_VARIANT_SPECIALIST) if "evidence_paths" in line
        )
        assert "outputs/" in line, line
        assert "≤ 6 entries" in line, line


# --- Assertion 3: the rule and the validator agree -------------------------


class TestValidatorMatchesTheRule:
    def test_the_json_keys_match_SPECIALIST_KEYS(self):
        core = "\n".join(_rule_core())
        keys = set(re.findall(r'^\s*"([a-z_]+)":', core, re.MULTILINE))
        assert keys == _literal("_SPECIALIST_KEYS"), (
            "the five keys in §6.1's JSON shape and _SPECIALIST_KEYS disagree; "
            "a key in only one of them is either silently rejected or unenforced"
        )

    def test_the_evidence_path_cap_matches_MAX_EVIDENCE_PATHS(self):
        core = "\n".join(_rule_core())
        documented = int(re.search(r"≤ (\d+) entries", core).group(1))
        assert documented == _literal("_MAX_EVIDENCE_PATHS")

    def test_the_word_cap_matches_MAX_WORDS(self):
        core = "\n".join(_rule_core())
        documented = int(re.search(r"≤ (\d+) words total", core).group(1))
        assert documented == _literal("_MAX_WORDS"), (
            "§6.1's documented word cap and _MAX_WORDS disagree — agents are "
            "told one budget and measured against another"
        )

    def test_the_gate_status_values_match_GATE_STATUS(self):
        core = "\n".join(_rule_core())
        line = next(line for line in core.splitlines() if '"gate_status"' in line)
        documented = {v.strip() for v in line.split('"')[3].split("|")}
        assert documented == _literal("_GATE_STATUS")


class TestTheCriticTemplateUsesTheRubricsLabel:
    """The reader keeps the text under the label the rubrics print.

    A template that shows another label makes a critic write a reason that no
    record can keep.
    """

    @pytest.mark.parametrize(
        "path",
        [
            CONTRACT_MD,
            AGENTS_DIR / "g-plan-critic.md",
            AGENTS_DIR / "g-fidelity-critic.md",
        ],
        ids=lambda path: path.stem,
    )
    def test_the_label_under_the_verdict(self, path):
        lines = path.read_text().splitlines()
        (start,) = [
            n for n, line in enumerate(lines) if line.startswith("VERDICT_<value>(")
        ]
        label = next(line for line in lines[start + 1 :] if line.strip())
        assert label == "JUSTIFICATION:"
        rubrics = (PLUGIN_ROOT / "skills/ivy/references/critic_prompts").glob("g*.md")
        for rubric in rubrics:
            assert label in rubric.read_text(), rubric.name


# --- The §6.3 widening: the auditor is NOT one of these --------------------


def _contract_section_63() -> str:
    text = CONTRACT_MD.read_text()
    return text[text.index("### 6.3") : text.index("## 7.", text.index("### 6.3"))]


class TestAuditorIsOutsideTheSpecialistShape:
    """§6.3 exists because the auditor fits neither §6.1 nor §6.2.

    The parity checks above must never grow to include it: it returns prose, has
    no JSON core, no word cap, and forbids the very `gate_status` key §6.1
    requires. Pinning that here keeps a future "make all ten agents consistent"
    pass from quietly making it a fourth critic.
    """

    def test_the_auditor_has_no_specialist_return_block(self):
        body = (AGENTS_DIR / "ivy-readback-auditor.md").read_text()
        assert _BLOCK_START not in body
        assert '"gate_status"' not in body

    @pytest.mark.parametrize(
        "reply",
        [
            'VERDICT_UNSOUND(#01, "x", "f.ivy:1")',
            "VERDICT: UNSOUND",
            "VERDICT:SOUND",
            "VERDICT: ABSTAIN",
            # An emphasis underscore is a word character, so these hid the token.
            '_VERDICT_SOUND(#01, "x", "f.ivy:1")_',
            "_VERDICT: UNSOUND_",
            "**VERDICT:** SOUND",
            # Quoting a verdict is no excuse: an auditor has none to quote.
            '"VERDICT_SOUND"',
            "\n> VERDICT_SOUND",
            "\n| Verdict | VERDICT_SOUND |",
            # Whatever counts as a critic's vote is forbidden here.
            "\n**Final verdict:** Sound.",
        ],
    )
    def test_a_verdict_in_an_auditor_reply_is_caught_in_either_form(self, reply):
        """Widening `VERDICT_RE` had to widen this check too, not just the tally.

        `validate_auditor_return` uses the same pattern to assert the ABSENCE of
        a verdict, so the two effects are opposite in sign and both wanted: the
        tally becomes harder to stall, and the auditor becomes harder to smuggle
        a verdict through. Before 2026-09-11 the colon form slipped past here --
        a rendering carrying `VERDICT: UNSOUND` would have been reported as
        conforming, and §6.3 exists precisely because a token from an auditor can
        be counted into a fan-out it takes no part in.

        Asserted rather than left to the source comment that claims it: this map
        exists because mechanisms were believed on the strength of their own
        prose.
        """
        violations = _load_return_shape().validate_auditor_return(
            f"The predicate asserts that every peer is established. {reply}"
        )
        assert any("VERDICT" in v for v in violations), (
            f"{reply!r} passed validate_auditor_return; §6.3 forbids a verdict "
            f"token in a read-back reply"
        )

    @pytest.mark.parametrize(
        "reply",
        [
            "The verdict: sound only while the peer is established.",
            "It leaves the relation MY_VERDICT_SOUND unread.",
            "The count VERDICT_SOUND_TOTAL never falls.",
        ],
    )
    def test_prose_about_a_verdict_is_still_a_rendering(self, reply):
        """The ordinary-letters form is a verdict only when it is the whole line."""
        assert _load_return_shape().validate_auditor_return(reply) == []

    def test_the_auditor_is_not_named_in_section_61(self):
        text = CONTRACT_MD.read_text()
        start = text.index("### 6.1 Specialist agents")
        section = text[start : text.index("### 6.2", start)]
        assert "readback" not in section.lower()

    def test_section_63_forbids_the_three_fields(self):
        section = _contract_section_63()
        assert "no verdict" in section.lower()
        assert "confidence" in section.lower()
        assert "gate_status" in section

    def test_section_63_imposes_no_word_cap(self):
        """The deliberate asymmetry with §6.1's 800."""
        assert "no word cap" in _contract_section_63().lower()

    def test_section_63_states_the_auditor_takes_no_part_in_a_vote(self):
        """The load-bearing half of the ruling, and the easiest to lose.

        Without it §6.3 reads as a fourth verdict shape whose fields merely
        happen to be omitted, rather than a rendering that is categorically not
        a judgement — and the distinction is what keeps a stray VERDICT_* from
        being tallied into a gate the auditor takes no part in.
        """
        section = _contract_section_63().lower()
        assert "2-of-3" in section
        assert "no part" in section

    def test_the_agent_body_still_forbids_them(self):
        """The auditor's own body is the third copy, and the one it actually reads.

        Matched on text, not on a line number: the plan cited `:42` and the rule
        had moved to `:44` by the time it was executed.
        """
        body = (AGENTS_DIR / "ivy-readback-auditor.md").read_text().lower()
        assert "no verdict" in body
        assert "no confidence score" in body
        assert "not a gate critic" in body

    def test_the_validator_checks_each_forbidden_field(self):
        """A field §6.3 forbids but nothing checks is documentation, not contract."""
        tree = ast.parse(RETURN_SHAPE_PY.read_text())
        fn = next(
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "validate_auditor_return"
        )
        searched = {
            node.func.value.id
            for node in ast.walk(fn)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "search"
            and isinstance(node.func.value, ast.Name)
        }
        # `VERDICT_RE` is public because `lib/gate_tally.py` builds its parser on
        # it rather than keeping a second copy; the duplicate is what let the
        # producer and consumer halves of the verdict contract drift apart
        # (wave 3, row 13). The others stay module-private.
        assert searched == {
            "VERDICT_RE",
            "_PLAIN_VERDICT_RE",
            "_CONFIDENCE_RE",
            "_GATE_STATUS_RE",
        }, (
            f"validate_auditor_return searches {sorted(searched)}; §6.3 forbids "
            f"a verdict token, a confidence score and gate_status"
        )
