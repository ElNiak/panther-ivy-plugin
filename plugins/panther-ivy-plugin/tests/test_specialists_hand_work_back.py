"""A specialist hands work and questions back to the loop; it dispatches and asks nothing itself.

No specialist's ``tools:`` list holds ``Agent``, so a step that tells one to dispatch another cannot
run. The work goes back in ``next_dispatch_hint``, and the loop makes the dispatch. Claude Code gives no
subagent ``AskUserQuestion`` either, so a step that waits for an answer never gets one: a question
goes back the same way, as ``ask the user: <question>``. These tests read the shipped procedures: no
step dispatches an agent, starts one in the background or asks the user, and each hand-over and
question that a step names as a hint is one its Terminal state lists. An order is found by its wording,
so these tests know the wordings below and not every one there is.
"""

from __future__ import annotations

import re

import pytest

from tests._agent_files import AGENTS, SKILLS, specialists

pytestmark = pytest.mark.unit

_DISPATCHES = {
    "a call of the Agent tool on a specialist": r'Agent\(\s*subagent_type="panther-ivy-plugin:',
    "an order to dispatch a specialist": r"\bdispatch(?:ing)? (?:the )?`?(?:ivy-)?"
    r"(?:builder|refiner|reviewer|experimenter|triage|meta)[- ]agent",
    "an exploration of its own": r"\b[Dd]ispatch\w*\b[^\n]*\bExplore\b",
    "a dispatch in the background": r"run_in_background|[Bb]ackground (?:agent|[Vv]erif|[Cc]ompil)",
    "a call of the Agent tool": r"`Agent`[^\n]{0,30}\bcalls?\b",
    "an order to start an agent": r"\b(?:[Dd]ispatch|[Ss]tart|[Ss]pawn|[Ll]aunch|[Ss]end)(?:ing)? (?!no )"
    r"(?:\S+ ){0,3}`?[\w-]*(?:specialist|agent|critic)s?\b",
}
#: A question put to the user, or a wait for the answer, once the hints are taken out of the line.
_ASKS = (
    r"(?<!holds no `)AskUserQuestion",
    r"[Ww]ait for (?:explicit|the user|user)",
    r"(?:^|[.;:,*] |- |\band |\bthen |\bor )(?:[Aa]sk|[Pp]rompt)(?::| the user\b| which\b| whether\b)",
    r"\b(?:after|once|until|when) (?:they|the user) (?:answers?|agrees?|confirms?)\b",
)
#: The hints a text names: `<intent>: <what to do>`, or the question for the user.
_HINT = re.compile(
    r'`"?((?:build|refine|review|experiment|triage|ask the user): [^`"]+)"?`'
)
_PROBE_FAILED = "- `triage: <what the probe said>`"
_HINTS = {
    "scaffold-ops": (
        "- `refine: diagnose the compile error in <file>`",
        "- `review: audit the quality and RFC coverage of <protocol>`",
    ),
    "refine-ops": (_PROBE_FAILED, "- `review: audit the structure of <file>`"),
    "review-ops": (_PROBE_FAILED,),
    "experiment-ops": (_PROBE_FAILED,),
}
#: Every specialist's own procedure.
ASKING = sorted(record.procedure for record in specialists().values())


def _procedure(skill: str) -> str:
    """Every shipped text of ``skill``: its body and its references."""
    files = sorted((SKILLS / skill).rglob("*.md"))
    assert files, skill
    return "\n".join(path.read_text(encoding="utf-8") for path in files)


def _terminal_state(skill: str) -> str:
    text = (SKILLS / skill / "SKILL.md").read_text(encoding="utf-8")
    match = re.search(r"^#{2,3} (?:Phase \d — )?Terminal state$(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert match, f"{skill} has no Terminal state"
    return match.group(1)


@pytest.mark.parametrize("skill", ASKING)
def test_no_step_dispatches_an_agent(skill):
    text = _procedure(skill)
    found = {
        what: match.group(0)
        for what, pattern in _DISPATCHES.items()
        if (match := re.search(pattern, text))
    }
    assert found == {}


@pytest.mark.parametrize("skill", sorted(_HINTS))
def test_the_hand_over_is_a_hint_the_terminal_state_lists(skill):
    terminal = _terminal_state(skill)
    for hint in _HINTS[skill]:
        assert hint in terminal, hint
        assert _procedure(skill).count(hint[2:]) >= 2, f"no step names {hint}"


def _lists(entry: str, hint: str) -> bool:
    """Whether ``entry`` of a Terminal state is ``hint``, or the form that ``hint`` fills in.

    An entry that is one placeholder and no word of its own, such as ``ask the user: <the question>``,
    is listed for the step that names it alone: it would cover every other hint.
    """
    if entry == hint:
        return True
    if re.fullmatch(r"[^<]*: <[^<>]*>", entry):
        return False
    return bool(re.fullmatch(".+".join(map(re.escape, re.split(r"<[^<>]*>|…", entry))), hint))


@pytest.mark.parametrize("skill", ASKING)
def test_each_hint_a_step_names_is_one_the_terminal_state_lists(skill):
    """The Terminal state says "one of", so a hint it leaves out is one the step may not return."""
    terminal = _terminal_state(skill)
    listed = _HINT.findall(terminal)
    named = _HINT.findall(_procedure(skill).replace(terminal, ""))
    assert listed and named
    assert sorted({hint for hint in named if not any(_lists(entry, hint) for entry in listed)}) == []


@pytest.mark.parametrize("skill", ASKING)
def test_no_step_puts_a_question_to_the_user_itself(skill):
    """A line may still say that the specialist holds no such tool."""
    asks = [
        line
        for line in _procedure(skill).splitlines()
        if any(re.search(pattern, _HINT.sub("", line)) for pattern in _ASKS)
    ]
    assert asks == []


@pytest.mark.parametrize("skill", ASKING)
def test_no_step_moves_the_workspace(skill):
    """Every session on the machine shares the active workspace, so the loop alone sets or clears it."""
    text = _procedure(skill)
    assert re.findall(r'ivy_workspace\([^)]*action="(?!get")[^)]*\)', text) == []


def test_a_meta_dispatch_carries_the_plugins_own_journal():
    """Without it the loop would file the edit of a plugin source in the active protocol's home."""
    loop = (SKILLS / "ivy" / "SKILL.md").read_text(encoding="utf-8")
    assert 'For a meta dispatch, pass `protocol="plugin"`, whatever the workspace is.' in loop
    homes = re.findall(r'protocol="([^"]*)"', _procedure("meta-self-mod-ops"))
    assert homes and set(homes) == {"plugin"}


def test_the_reviewer_is_told_that_it_changes_no_file():
    assert "You audit and change no file" in _procedure("review-ops")


@pytest.mark.parametrize("skill", ["meta-self-mod-ops", "scaffold-ops"])
def test_a_specialist_with_a_shell_takes_its_own_edit_back_by_hand(skill):
    """A git command restores the file as committed, and other work in it is lost."""
    text = _procedure(skill)
    assert re.search(r"with `Edit`,[^.;]*\bnever with a git command", text)
    assert re.findall(r"git (?:checkout|restore|reset|stash|clean|revert)\b", text) == []


def test_a_specialist_without_a_shell_is_given_no_shell_command():
    """The message counts of a finished run need one, so the experimenter makes them."""
    without = [s.procedure for s in specialists().values() if "Bash" not in s.tools]
    assert sorted(without) == ["refine-ops", "review-ops"]
    fenced = {skill: re.findall(r"^\s*```(?:bash|sh|shell|zsh)\b", _procedure(skill), re.M) for skill in without}
    assert not any(fenced.values()), fenced
    analysis = (SKILLS / "experiment-ops" / "references" / "iut-output-analysis.md").read_text(encoding="utf-8")
    assert analysis.count("\n## Wire validation\n") == 1
    for skill in ("refine-ops", "verification-failures"):
        assert '`skills/experiment-ops/references/iut-output-analysis.md` § "Wire validation"' in _procedure(skill)


def test_no_triage_step_kills_a_server_or_removes_its_files():
    """The Phase 3 gate forbids both, whatever the user says: they belong to every session."""
    text = _procedure("triage-ops")
    assert "or kill a server, from a shell" in text
    assert re.findall(r"\bpkill\b[^\n]{0,40}|[Aa]ggressive cleanup[^\n]{0,40}|cleaned \d+ stale", text) == []
    (row,) = [line for line in text.splitlines() if line.startswith('| "kill -9 the process')]
    assert "Never kill a server" in row


@pytest.mark.parametrize("skill", ASKING)
def test_a_step_that_needs_an_answer_returns_the_question(skill):
    """The loop finds the question in the hint, so the Terminal state lists the hint."""
    assert "`ask the user: " in _terminal_state(skill)


def test_the_loop_runs_an_exploration_only_when_the_user_picks_it():
    """The offer, the loop's line that recognises it and the roles it then dispatches agree."""
    offering = {"scaffold-ops", "refine-ops", "review-ops"}
    offer = re.compile(r"`ask the user: explore [^`]* with three agents\?`")
    assert {skill for skill in ASKING if offer.search(_terminal_state(skill))} == offering
    loop = (SKILLS / "ivy" / "SKILL.md").read_text(encoding="utf-8")
    (line,) = [row for row in loop.splitlines() if "`explore <question> with three agents?`" in row]
    assert "on a yes run it" in line
    section = '§ "An exploration the user picked"'
    assert section in line
    shape = (SKILLS / "ivy" / "references" / "parallel-dispatch.md").read_text(encoding="utf-8")
    picked = shape.split("\n## An exploration the user picked\n", 1)[1].split("\n## ", 1)[0]
    assert "Only on a yes, dispatch three `Explore` agents in one message" in picked
    for role in ("Conservative Architect", "Pragmatic Engineer", "Adversarial Auditor"):
        assert f"| {role} |" in picked


def test_a_health_check_is_reviewed_once_by_a_fresh_agent_the_command_dispatches():
    """The run hands its raw outputs to the loop, and the reviewer starts from them alone."""
    runbook = (SKILLS / "triage-ops" / "references" / "full-health-check.md").read_text(encoding="utf-8")
    hint = "`triage: review the health check in <evidence file>`"
    raw = runbook.split("\n## Raw outputs\n", 1)[1].split("\n## ", 1)[0]
    assert f"end with the hint {hint}" in raw
    assert "Write no PASS, FAIL or WARN of yours in it" in raw
    assert runbook.count("\n## Independent review\n") == 1
    review = runbook.split("\n## Independent review\n", 1)[1].split("\n## ", 1)[0]
    assert re.findall(r"^- \*\*Step (\d):\*\*", review, re.M) == [str(step) for step in range(1, 10)]
    assert hint in _terminal_state("triage-ops")
    command = (AGENTS.parent / "commands" / "nct-health.md").read_text(encoding="utf-8")
    first, second = command.split(hint)
    call = 'Agent(subagent_type="panther-ivy-plugin:ivy-triage-agent",'
    assert first.count(call) == second.count(call) == 1
    assert "§ Independent review" in second


def test_each_run_of_a_health_check_ends_on_a_line_and_a_phase_of_its_own():
    """Both record Phase 1: the runbook's own phases 2 and 3 would make a triage gate owed."""
    runbook = (SKILLS / "triage-ops" / "references" / "full-health-check.md").read_text(encoding="utf-8")
    follows = runbook.split("\n## What follows\n", 1)[1].split("\n## ", 1)[0]
    skill = (SKILLS / "triage-ops" / "SKILL.md").read_text(encoding="utf-8")
    completion = skill.split("\n## On Completion\n", 1)[1].split("\n## ", 1)[0]
    for ending in ("health check run, review pending", "health check reviewed"):
        line = f"`[ivy-triage] Phase 1 PASS ({ending}).`"
        assert line in follows, line
        assert line in completion, line
    assert "`[ivy-triage] Phase 0 INCOMPLETE (server unreachable).` No phase can be recorded" in runbook
    assert 'ivy_workflow_state(action="set", workflow="triage", phase="1", ' in follows
    assert "When Step 0 found another workflow's flag, make neither call" in follows
    assert re.findall(r'action="set"[^)]*phase="[23]"', runbook) == []


def test_the_command_waits_for_the_first_return_before_it_dispatches_the_review():
    """Triage runs in the background, so its return can arrive in a later turn."""
    assert specialists()["ivy-triage-agent"].background
    command = (AGENTS.parent / "commands" / "nct-health.md").read_text(encoding="utf-8")
    assert "When its return arrives with\nthe hint `triage: review the health check in" in command


def test_the_loop_acts_itself_on_the_answer_to_a_routing_question():
    """A choice of what runs next is no determination, and the specialist that asked has ended."""
    loop = (SKILLS / "ivy" / "SKILL.md").read_text(encoding="utf-8")
    (handed_back,) = [
        line
        for line in loop.splitlines()
        if line.startswith("A reply whose `next_dispatch_hint` reads `ask the user: <question>`")
    ]
    assert handed_back.endswith(
        "When the question is routing, such as what follows a run that did not test the "
        "implementation, ask it without a framing and act on the answer yourself: dispatch the "
        "specialist the choice needs, or stop."
    )


def test_a_run_that_did_not_test_the_implementation_leaves_the_user_a_choice():
    """The next-step table, the class and the question returned say the same thing."""
    loop = (SKILLS / "ivy" / "SKILL.md").read_text(encoding="utf-8")
    (row,) = [line for line in loop.splitlines() if line.startswith("| experiment | `0`")]
    assert "or it did not test the implementation, and then the user picks what follows" in row
    (spec_bug,) = [
        line for line in _procedure("experiment-ops").splitlines() if line.startswith("- **SPEC_BUG**")
    ]
    assert "A run that did not test the IUT is INCONCLUSIVE, even when the spec is the cause." in spec_bug
