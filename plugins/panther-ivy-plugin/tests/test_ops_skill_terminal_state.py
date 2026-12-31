"""An ops-skill ends by returning to the loop; it never queues the next workflow.

The loop dispatches the next specialist in the same turn. It reads the
specialist's reply (``next_dispatch_hint``, journaling contract section 6.1) and
the active overlay's hand-off table. A skill that also tells its specialist to
append a ``pending_dispatch`` and wait for the next turn gives the same work two
routes: the specialist follows the skill, the loop follows the reply, and the
next step runs twice or a turn late.

The same holds for knowledge capture. The gate is owed from the journal at a
turn end and its vote is the loop's, so a skill that pauses for that vote
charges it once per phase. A skill records a candidate learning and moves on.

These are checks of what the documents say, because a documented call is a
call: a specialist does what its skill and that skill's references tell it.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SKILLS = PLUGIN_ROOT / "skills"

# The five specialists' operating procedures. The maintainer procedure
# (`meta-self-mod-ops`) proposes no next workflow and is read separately.
OPS_SKILLS = ("scaffold-ops", "refine-ops", "review-ops", "experiment-ops", "triage-ops")
# The loop's own skill, whose Knowledge Gate follows the specialists' rule.
THE_LOOP = SKILLS / "ivy" / "SKILL.md"


def _ops_skill_files():
    """Yield every Markdown file a specialist is given: the body and its references."""
    for name in OPS_SKILLS:
        yield from sorted((SKILLS / name).rglob("*.md"))


def _offenders(patterns, files):
    """List ``path:line  matched text`` for each pattern hit in ``files``.

    Args:
        patterns: Compiled regular expressions, each one shape of the text
            that must not appear.
        files: Paths to read.

    Returns:
        One string per hit, sorted, so a failure names every site at once.
    """
    found = []
    for path in files:
        text = path.read_text(encoding="utf-8")
        for pattern in patterns:
            for match in pattern.finditer(text):
                line = text[: match.start()].count("\n") + 1
                snippet = " ".join(match.group(0).split())
                found.append(f"{path.relative_to(PLUGIN_ROOT)}:{line}  {snippet}")
    return sorted(found)


# An instruction to queue the next workflow, in the shapes a skill gives one:
# the helper call, the event written as a call, and the three prose forms.
# A sentence that says a skill writes none matches no shape here.
_QUEUES_THE_NEXT_WORKFLOW = (
    re.compile(r"append_pending_dispatch\s*\("),
    re.compile(r"(?<![A-Za-z_])pending_dispatch\s*\("),
    re.compile(r"\b(?:[Ee]mit|[Aa]ppend|via)\s+(?:a\s+|the\s+)?`pending_dispatch`"),
    re.compile(r"\b(?:optional|consumed)\s+`pending_dispatch`"),
    re.compile(r"Hand-off rides on"),
    re.compile(r"\bphase_hint\b"),
)


def test_no_ops_skill_queues_the_next_workflow():
    offenders = _offenders(_QUEUES_THE_NEXT_WORKFLOW, _ops_skill_files())
    assert not offenders, (
        "an ops-skill tells its specialist to queue the next workflow in the "
        "journal; the loop dispatches from the reply's next_dispatch_hint:\n  "
        + "\n  ".join(offenders)
    )


def test_every_ops_skill_names_where_the_next_step_goes():
    """The positive half: removing the queue must leave the carrier named."""
    silent = [
        name
        for name in OPS_SKILLS
        if "next_dispatch_hint" not in (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")
    ]
    assert not silent, (
        f"{silent} never name next_dispatch_hint, so a specialist following "
        "them has nowhere to say what should run next"
    )


# A next-action sentence on a terminal-state line. The line states the phase
# and the verdict; what runs next is the loop's to say.
_NEXT_ACTION_ON_THE_TERMINAL_LINE = (
    re.compile(r"next_action_phrase"),
    re.compile(r"\[ivy-[a-z]+\][^\n`]*\b(?:Handing off|Dispatching|Resuming)\b[^\n`]*"),
)


def test_an_ops_skill_ends_on_its_terminal_state_line():
    offenders = _offenders(_NEXT_ACTION_ON_THE_TERMINAL_LINE, _ops_skill_files())
    assert not offenders, (
        "a terminal-state line carries a sentence about what happens next:\n  "
        + "\n  ".join(offenders)
    )


_PAUSES_FOR_THE_KNOWLEDGE_VOTE = (
    re.compile(r"[Pp]ause for (?:the )?(?:G6|knowledge)[^\n.]*"),
)
_KNOWLEDGE_GATE = re.compile(r"\*\*(?:Knowledge Gate\.|KNOWLEDGE GATE \(KG\))\*\*")
_CANDIDATE_LEARNING_CALL = re.compile(
    r'event_type="progress",\s*state=\'\{"kind":\s*"candidate_learning"'
)


def test_no_ops_skill_pauses_for_the_knowledge_vote():
    offenders = _offenders(_PAUSES_FOR_THE_KNOWLEDGE_VOTE, _ops_skill_files())
    assert not offenders, (
        "an ops-skill pauses for the knowledge-capture vote; the vote is the "
        "loop's and a pause charges it once per phase:\n  " + "\n  ".join(offenders)
    )


def test_every_knowledge_gate_records_a_candidate_learning():
    """A gate that does not pause must still leave something to judge.

    Knowledge capture reads `candidate_learning` progress rows from the
    journal. A Knowledge Gate paragraph that names no such append leaves the
    gate with nothing from that phase, and one that appends a `decision` row
    writes a pointer with no determination behind it. The loop's own skill
    holds one such gate and is read with the specialists'.
    """
    gates = 0
    in_the_loop = 0
    silent = []
    for path in [*_ops_skill_files(), THE_LOOP]:
        text = path.read_text(encoding="utf-8")
        for match in _KNOWLEDGE_GATE.finditer(text):
            gates += 1
            in_the_loop += path == THE_LOOP
            paragraph = text[match.start():].split("\n\n", 1)[0]
            if (
                not _CANDIDATE_LEARNING_CALL.search(paragraph)
                or 'event_type="decision"' in paragraph
            ):
                line = text[: match.start()].count("\n") + 1
                silent.append(f"{path.relative_to(PLUGIN_ROOT)}:{line}")
    assert gates, "no Knowledge Gate found in any ops-skill; the marker moved"
    assert in_the_loop, "no Knowledge Gate found in the loop's skill; the marker moved"
    assert not silent, (
        "these Knowledge Gates append no `candidate_learning` progress row:\n  "
        + "\n  ".join(silent)
    )


# `verify` standing where a workflow name stands. The verb, the tool
# `ivy_verify`, "re-verify" and a phase titled Verify match none of these.
_VERIFY_AS_A_WORKFLOW = (
    re.compile(r"`verify`"),
    re.compile(r"\bverify workflows?\b"),
    re.compile(r"\(\s*verify\s*,"),
    re.compile(r"target_workflow\s*=\s*\"?verify\b"),
    re.compile(
        r"\b(?:Handing off to|hands off to|Resuming|Dispatch|from) verify\b(?! the| that| it)"
    ),
    re.compile(r"\bverify post-(?:PASS|IUT)\b"),
    re.compile(
        r"\b(?:build|refine|review|triage|experiment), verify\b"
        r"|\bverify, (?:build|refine|review|triage|experiment)\b"
    ),
)


def test_no_ops_skill_names_a_verify_workflow():
    offenders = _offenders(_VERIFY_AS_A_WORKFLOW, _ops_skill_files())
    assert not offenders, (
        "`verify` is not a workflow; the value set holds `refine`:\n  "
        + "\n  ".join(offenders)
    )


def test_a_passing_verify_writes_phase_four():
    """A phase value is the number of the last phase finished.

    On a pass Phase 4 is finished, so the flag reads "4" as it does on a fail.
    A label there is a value no reader of the flag can order.
    """
    text = (SKILLS / "refine-ops" / "SKILL.md").read_text(encoding="utf-8")
    on_pass = text.split("#### On PASS", 1)[1].split("\n#### ", 1)[0]
    assert 'workflow="refine", phase="4"' in on_pass, on_pass[:400]
    assert '"pass"' not in on_pass, "the pass branch still names a label as its phase"


# ---------------------------------------------- the documents that restate the gate
#
# The ops-skills point at the journaling contract for their terminal gate, each
# agent file says which events its skill writes, and two more documents quote
# the terminal-state line's format. A copy that still describes the queue sends
# a specialist back to it, so the copies are held to the skills.

RULES = PLUGIN_ROOT / ".claude" / "rules"
AGENTS = PLUGIN_ROOT / "agents"
CONTRACT = RULES / "journaling-contract.md"


def test_the_terminal_gate_queues_nothing_and_names_the_carrier():
    """Contract section 5 is the gate every ops-skill's terminal section cites."""
    contract = CONTRACT.read_text(encoding="utf-8")
    gate = contract.split("## 5. Terminal-state HARD-GATE", 1)[1].split("\n## 6.", 1)[0]
    queued = [p.pattern for p in _QUEUES_THE_NEXT_WORKFLOW if p.search(gate)]
    assert not queued, f"contract section 5 still queues the next workflow: {queued}"
    # The sentence about what runs next must itself name the carrier: the
    # section's closing paragraph mentions the field too, and would satisfy a
    # check that only looked for the word.
    assert re.search(r"\brun next\b[^.\n]*`next_dispatch_hint`", gate), (
        "contract section 5 no longer says where the next step goes"
    )


def test_the_contract_lists_no_queue_event_among_what_an_ops_skill_writes():
    contract = CONTRACT.read_text(encoding="utf-8")
    rows = [line for line in contract.splitlines() if line.startswith("| `skills/{scaffold")]
    assert len(rows) == 1, "the ops-skill row of the surface table moved"
    assert "`pending_dispatch`" not in rows[0], rows[0][:300]


def test_the_documents_that_quote_the_terminal_line_agree():
    quoting = [
        CONTRACT,
        RULES / "output-style.md",
        SKILLS / "meta-self-mod-ops" / "SKILL.md",
    ]
    offenders = _offenders(_NEXT_ACTION_ON_THE_TERMINAL_LINE, quoting)
    assert not offenders, (
        "a document quotes the terminal-state line with a next-action sentence:\n  "
        + "\n  ".join(offenders)
    )


_SKILL_WRITES_THE_QUEUE = re.compile(r"\bwrites\b[^.\n]*`pending_dispatch`")


def test_no_specialist_is_told_its_skill_writes_the_queue_event():
    agents = sorted(AGENTS.glob("ivy-*-agent.md"))
    assert len(agents) >= 6, f"expected the six specialists, found {len(agents)}"
    told = [
        path.name
        for path in agents
        if _SKILL_WRITES_THE_QUEUE.search(path.read_text(encoding="utf-8"))
    ]
    assert not told, f"these agent files say the preloaded skill writes pending_dispatch: {told}"


def test_the_registry_has_no_queue_event_row():
    """The queue event is retired, so the registry names no writer for it."""
    registry = (RULES / "journaling-writers.md").read_text(encoding="utf-8")
    rows = [line for line in registry.splitlines() if line.startswith("| `pending_dispatch` |")]
    assert rows == [], rows[0][:300]


def test_the_narratives_describe_the_reply_and_not_the_queue():
    """A diagram or a walkthrough is read as what the plugin does."""
    narratives = [
        SKILLS / "README.md",
        SKILLS / "methodology" / "references" / "walkthrough-nct-quic-server.md",
    ]
    offenders = _offenders(_QUEUES_THE_NEXT_WORKFLOW, narratives)
    assert not offenders, (
        "a narrative still shows a specialist queueing the next workflow:\n  "
        + "\n  ".join(offenders)
    )


#: A terminal-state line's verdict word, in a skill's text or in a hook's message.
_LINE_VERDICT = re.compile(r"\[ivy-(?:refine|build|review|experiment|triage)\] Phase (?:<n>|\d+) ([A-Z]+)")


def test_the_contract_names_every_word_a_terminal_state_line_ends_on():
    contract = (PLUGIN_ROOT / ".claude" / "rules" / "journaling-contract.md").read_text(encoding="utf-8")
    section = contract.split("\n## 8. ", 1)[1].split("\n## 9. ", 1)[0]
    verdicts = section[section.index("\nVerdicts use ") :]
    written = {
        word
        for path in (*_ops_skill_files(), *(PLUGIN_ROOT / "hooks" / "scripts").rglob("*.py"))
        for word in _LINE_VERDICT.findall(path.read_text(encoding="utf-8"))
    } | set(_LINE_VERDICT.findall(section))
    assert {"PASS", "FAIL", "INCOMPLETE", "ERROR", "VACUOUS"} <= written
    assert not [word for word in sorted(written) if not re.search(rf"\b{word}\b", verdicts)]
