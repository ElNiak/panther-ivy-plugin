"""The skills take this session's id from the one resolver, through the one call.

The loop reads its owed gates and its knowledge-capture batch by session id, and the
triage skill opens this session's logs by it. Each of those reads has to refuse an id
another session could have supplied, so each makes the same call,
``lib.hook_utils.session.session_id_from_own_environment``, and says which source it
refused. The owed-gate read is a script that makes the call itself
(``tests/test_owed_gates_script.py`` runs it). The checks below compare the skills' text
with that function: the call is named where the read is described, the sources the text
lists are the ones the function accepts, and no passage sends a reader to a variable a
child of the Bash tool does not have.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT / "hooks" / "scripts") not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.hook_utils import session  # noqa: E402

LOOP = PLUGIN_ROOT / "skills" / "ivy" / "SKILL.md"
OWED_GATES = "## Phase 1.4 — Owed gates (the deferred fan-out)"
THE_CALL = "session_id_from_own_environment"
THE_IMPORT = f"from lib.hook_utils.session import {THE_CALL} as own; sid, source = own();"
SCRIPTS_AS_ARGUMENT = '"${CLAUDE_PLUGIN_ROOT}/hooks/scripts"'

_SESSION_VARIABLE = re.compile(r"`([A-Z_]*SESSION_ID)`")


def _section(path: Path, heading: str) -> str:
    """The text from `heading` to the next heading of its level or above, fences skipped."""
    lines = path.read_text(encoding="utf-8").splitlines()
    assert heading in lines, f"{path.name} has no section {heading!r}"
    level = len(heading.split(" ", 1)[0])
    kept: list[str] = []
    fenced = False
    for line in lines[lines.index(heading) :]:
        if line.startswith("```"):
            fenced = not fenced
        elif kept and not fenced and re.match(rf"#{{1,{level}}} ", line):
            break
        kept.append(line)
    return "\n".join(kept)


def _paragraphs(text: str) -> list[str]:
    return [" ".join(block.split()) for block in text.split("\n\n")]


def _where_the_id_comes_from() -> str:
    """The passage that tells the loop how to read its id, up to its last sentence."""
    section = _section(LOOP, OWED_GATES)
    start = section.index("**Where this session's id comes from.**")
    end = section.index("names whichever session started last.", start)
    return section[start:end]


def _skip_lines() -> dict[str, str]:
    """Each line the loop is told to write when its id is refused, by its opening words."""
    flat = " ".join(LOOP.read_text(encoding="utf-8").split())
    found = {}
    for opening in ("[ivy-loop] owed-gate drain skipped:", "[ivy-loop] G6 skipped:"):
        match = re.search(r"`(" + re.escape(opening) + r"[^`]*)`", flat)
        assert match, f"the skill tells the loop to write no line opening {opening!r}"
        found[opening] = match.group(1)
    return found


def _command(text: str) -> str:
    """The one line of a passage that starts Python: what a session runs, whatever the prose says."""
    lines = [line for line in text.splitlines() if "start-python.sh" in line]
    assert len(lines) == 1, f"expected one line that starts Python, found {len(lines)}"
    return lines[0]


def test_the_call_the_skills_name_exists():
    assert callable(getattr(session, THE_CALL))


def test_the_loop_takes_the_id_from_the_one_call():
    passage = _where_the_id_comes_from()
    assert THE_IMPORT in _command(passage)
    assert "os.environ" not in passage


def test_the_sources_the_text_lists_are_the_ones_the_call_accepts():
    listed = set(_SESSION_VARIABLE.findall(_where_the_id_comes_from()))
    assert listed == set(session.OWN_ENVIRONMENT_SOURCES)


def test_the_command_hands_the_scripts_directory_over_as_an_argument():
    """A path inside the Python source would break on an apostrophe in it."""
    passage = _where_the_id_comes_from()
    assert "sys.argv[1]" in passage
    assert SCRIPTS_AS_ARGUMENT in passage


def test_what_the_command_prints_is_what_the_text_says_it_prints():
    passage = _where_the_id_comes_from()
    for printed in ("'id ' + sid", "'refused source: ' + source"):
        assert printed in passage
    assert "`id <session id>`" in passage
    assert "`refused source: <source>`" in passage


@pytest.mark.parametrize("opening", ["[ivy-loop] owed-gate drain skipped:", "[ivy-loop] G6 skipped:"])
def test_a_skip_line_names_the_source_that_was_refused(opening):
    line = _skip_lines()[opening]
    assert "(source: <source>)" in line


def test_no_passage_says_the_variable_is_unset():
    """It is unset in every child of the Bash tool, so the sentence explains nothing."""
    assert "IVY_SESSION_ID is unset" not in LOOP.read_text(encoding="utf-8")


def test_the_knowledge_capture_read_points_at_the_same_passage():
    lines = LOOP.read_text(encoding="utf-8").splitlines()
    step = next(line for line in lines if line.startswith("2. Find the newest `gate_dispatched{gate=g6}`"))
    assert '§ "Where this session\'s id comes from"' in step
    assert "[ivy-loop] G6 skipped:" in step
    assert not _SESSION_VARIABLE.search(step)


def test_a_typed_status_turn_lists_owed_gates_and_fans_out_none():
    about_status = [p for p in _paragraphs(_section(LOOP, OWED_GATES)) if "`/ivy status`" in p]
    assert len(about_status) == 1
    assert "lists the gates" in about_status[0]
    assert "fans out none" in about_status[0]


# --- the triage skill ---

TRIAGE = PLUGIN_ROOT / "skills" / "triage-ops" / "SKILL.md"
RUNBOOK = PLUGIN_ROOT / "skills" / "triage-ops" / "references" / "full-health-check.md"
LOG_CHECK = "#### Check 3: LSP server"
LOG_STEP = "### Step 4: LSP log health"


@pytest.mark.parametrize("path", [TRIAGE, RUNBOOK], ids=["skill", "runbook"])
def test_no_triage_text_spells_an_order_of_its_own_in_shell(path):
    """The order is written once, in the resolver; a shell expansion is a second copy."""
    text = path.read_text(encoding="utf-8")
    assert "${CLAUDE_CODE_SESSION_ID:-" not in text
    assert "$IVY_SESSION_ID" not in text


def test_the_triage_log_check_makes_the_same_call():
    """One command, written twice: the triage check captures what the loop's prints."""
    loops = _command(_where_the_id_comes_from())
    triages = _command(_section(TRIAGE, LOG_CHECK))
    assert THE_IMPORT in triages
    assert triages == f"own=$({loops} 2>/dev/null)"


def test_a_refused_source_reads_no_log():
    check = " ".join(_section(TRIAGE, LOG_CHECK).split())
    assert "could not name this session's log directory" in check
    assert "read no log at all" in check


def test_an_empty_folder_is_not_read_as_a_dead_server():
    check = " ".join(_section(TRIAGE, LOG_CHECK).split())
    assert "does not show that none is running" in check
    bullets = [line for line in _section(RUNBOOK, LOG_STEP).splitlines() if "`log=none`" in line]
    assert len(bullets) == 1
    assert "**FAIL**" not in bullets[0]
    assert "does not show that none is running" in bullets[0]


def test_the_runbook_uses_the_directory_the_check_printed_and_repeats_no_call():
    """A reference file is opened as a plain file: nothing writes the plugin's path into it."""
    step = _section(RUNBOOK, LOG_STEP)
    assert "`log directory: <path>`" in step
    assert 'echo "log directory: $log_dir"' in _section(TRIAGE, LOG_CHECK)
    for absent in (THE_CALL, "CLAUDE_PLUGIN_ROOT", "start-python.sh"):
        assert absent not in step
