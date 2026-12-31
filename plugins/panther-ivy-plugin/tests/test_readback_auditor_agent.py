"""The read-back auditor must be blind, and must not look like a gate."""

import importlib
import re
import sys
from pathlib import Path

import pytest
import yaml

from tests._module_table import drop_modules
from tests._parity import assert_quotes_the_engine

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
AGENT = PLUGIN_ROOT / "agents" / "ivy-readback-auditor.md"
PROMPT = PLUGIN_ROOT / "skills" / "ivy" / "references" / "critic_prompts" / "readback_auditor.md"
CONTRACT = PLUGIN_ROOT / ".claude" / "rules" / "journaling-contract.md"
HOOK_SCRIPTS_DIR = str(PLUGIN_ROOT / "hooks" / "scripts")

# Mirrors _GATE_RE in hooks/scripts/lib/gate_tally.py:22 -- character for
# character, re.IGNORECASE included. The flag is not decoration: without it a
# description like "read-back g4:118" registers gate g4 at runtime while
# sailing past the guard below. test_the_mirror_matches_the_live_gate_regex
# fails if the two ever drift apart.
GATE_RE = re.compile(r"\bG(\d[a-z]?)\b", re.IGNORECASE)


@pytest.mark.unit
def test_agent_and_prompt_exist():
    assert AGENT.is_file()
    assert PROMPT.is_file()


class ToolGrantError(AssertionError):
    """An agent file's `tools:` key could not be read as a restriction.

    Subclasses AssertionError so an unreadable grant fails the guard below
    rather than erroring out of it -- the direction that keeps this
    fail-safe -- while still carrying a message that names the real cause.
    """


def _frontmatter(text: str) -> str:
    """Return the YAML frontmatter block, raising on missing fences.

    Mirrors `_split_frontmatter` in `hooks/scripts/lib/project_md_state.py`.
    Copied rather than imported: that one raises a PROJECT.md-specific error
    and is scoped to that file's schema. Requiring the opening fence is the
    point -- a bare ``text.split("---")`` splits on any ``---`` anywhere, so
    a horizontal rule in the body, or one inside the quoted `description`,
    would silently hand back the wrong block to parse.
    """
    if not text.startswith("---\n"):
        raise ToolGrantError("agent file must start with YAML frontmatter")
    parts = text.split("---\n", 2)
    if len(parts) < 3:
        raise ToolGrantError("agent frontmatter is missing its closing '---'")
    return parts[1]


def _declared_tools(text: str) -> set[str]:
    """The set of tools an agent file grants, in any legal `tools:` form.

    Claude Code accepts a YAML block list, an inline list, or a bare scalar,
    and treats an omitted key as a grant of every tool. Each form gets its
    own branch because the failure message is what a reader diagnoses from:
    ``set()`` over the scalar form would iterate characters and report a
    grant of {'R','e','a','d'}, and a missing key would surface as a bare
    KeyError rather than as the unrestricted grant it actually is.
    """
    front = yaml.safe_load(_frontmatter(text)) or {}
    if "tools" not in front:
        raise ToolGrantError("no `tools:` key -- this agent is granted every tool")
    granted = front["tools"]
    if granted is None:
        raise ToolGrantError("`tools:` is present but empty -- an undocumented form")
    if isinstance(granted, str):
        return {granted}
    return set(granted)


@pytest.mark.unit
def test_the_auditor_cannot_read_the_rfc():
    """The grant is an allowlist of exactly Read, not a denylist of three names.

    A denylist admits `Grep` and `Glob` -- the grant all three existing
    critics carry, and the likeliest copy-paste -- which is precisely the
    filesystem route the blindness control assumes is shut. It also admits
    ivy_coverage, ivy_extract_requirements and ivy_manifest, each of which
    returns requirement text.
    """
    granted = _declared_tools(AGENT.read_text(encoding="utf-8"))
    assert granted == {"Read"}, f"tool grant widened: {sorted(granted)}"


@pytest.mark.unit
def test_the_tool_guard_sees_through_a_block_list():
    """Negative check: the parser must not go vacuous on the majority form.

    Six of the nine existing agents write `tools:` as a YAML block list. A
    substring check on the literal `tools:` line reports the file below
    clean -- that line is empty -- while it grants WebFetch and ivy_rfc.
    Parsing the frontmatter is what closes the hole, so pin it.
    """
    block_form = (
        "---\n"
        "name: synthetic-widened-grant\n"
        "tools:\n"
        "  - Read\n"
        "  - WebFetch\n"
        "  - mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_rfc\n"
        "---\n\nbody\n"
    )
    assert "WebFetch" in _declared_tools(block_form), "block-list form parsed vacuously"


@pytest.mark.unit
def test_the_tool_guard_names_the_absent_and_scalar_forms():
    """Both are legal agent files; the guard must say what each one means.

    An omitted `tools:` is the documented "every tool" case and used to
    raise a bare KeyError. The scalar `tools: Read` is the brief's own
    spelling and used to fail as `tool grant widened: Read`, because
    set() over a string iterates its characters. A guard whose message
    misdescribes the file is one people misdiagnose.
    """
    absent = "---\nname: synthetic-no-tools\n---\n\nbody\n"
    with pytest.raises(AssertionError, match="granted every tool"):
        _declared_tools(absent)

    scalar = "---\nname: synthetic-scalar\ntools: Read\n---\n\nbody\n"
    assert _declared_tools(scalar) == {"Read"}

    unfenced = "preamble\n---\nname: synthetic\ntools: Read\n---\n"
    with pytest.raises(AssertionError, match="must start with YAML frontmatter"):
        _declared_tools(unfenced)


@pytest.mark.unit
def test_no_gate_shaped_token_anywhere_in_the_agent():
    """Whole-file scan: a gate-shaped token opens a gate that never tallies.

    Scanning only lines containing `description=` was too narrow. The
    frontmatter `description:` carries an <example> block of dispatch prose
    that the dispatching model reads, and a markdown reflow can move a token
    off whichever line was being scanned.
    """
    offenders = [
        line
        for line in AGENT.read_text(encoding="utf-8").splitlines()
        if GATE_RE.search(line)
    ]
    assert not offenders, f"gate-shaped token(s): {offenders}"


@pytest.mark.unit
def test_the_mirrored_pattern_is_case_insensitive_like_production():
    """Pins re.IGNORECASE, so the guard above cannot silently weaken.

    A lowercase gate-shaped description is the live trap: any protocol or
    identifier spelled g<digit> opens a gate that a prose-returning auditor
    can never close.
    """
    assert GATE_RE.search("read-back g4:118"), (
        "GATE_RE lost re.IGNORECASE -- a lowercase gate-shaped description "
        "would register a gate at runtime and still pass the guard above"
    )
    assert not GATE_RE.search("read-back bgp:118")


@pytest.mark.unit
def test_the_mirror_matches_the_live_gate_regex():
    """The copy above must equal the regex the tally actually uses."""
    sys.path.insert(0, HOOK_SCRIPTS_DIR)
    try:
        gate_tally = importlib.import_module("lib.gate_tally")
        live = gate_tally._GATE_RE
    finally:
        sys.path.remove(HOOK_SCRIPTS_DIR)
        drop_modules("lib.gate_tally")

    assert GATE_RE.pattern == live.pattern, "mirrored pattern drifted"
    assert GATE_RE.flags == live.flags, "mirrored flags drifted"


@pytest.mark.unit
def test_the_prompt_forbids_intent_and_protocol_paraphrase():
    body = PROMPT.read_text(encoding="utf-8")
    assert "literally" in body.lower()
    assert "do not assess whether" in body.lower()
    assert "vacuous" in body.lower()


@pytest.mark.unit
@pytest.mark.parametrize("document", [PROMPT, AGENT, CONTRACT], ids=lambda path: path.stem)
def test_the_event_line_is_the_one_the_engine_writes(document):
    """An auditor that is told another line takes the engine's for source."""
    assert_quotes_the_engine(
        document, "Event of the predicate: <event>", "ivy_lsp/mcp/tools/readback.py"
    )
