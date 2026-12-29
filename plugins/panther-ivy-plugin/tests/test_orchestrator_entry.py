"""Orchestrator entry: a session loads the orchestrator before its first move on Ivy.

Workflow Navigation Landing 34 (from 33's rulings R2-R6 and 34's plan-time rulings P1-P5).
Three surfaces keep the entry promise:

  * the **prompt line**: ``prompt/orchestrator-entry.py`` (UserPromptSubmit) puts one line in
    front of the model at each prompt while this session has not loaded the orchestrator;
  * the **backstop**: ``pretooluse/orchestrator-entry.py`` (PreToolUse) denies a main-thread
    ivy-tools call or ``.ivy`` write until it has;
  * the **text**: the SessionStart primer and the orchestrator's ``description:`` name the
    trigger.

The marker is the side-state slot ``ORCHESTRATOR_ENTERED``, written by
``record/skill-invocation.py`` when the main thread loads ``panther-ivy-plugin:ivy`` (a
``Skill`` call, or the user typing it) and cleared by ``cleanup/orchestrator-entry.py`` at
SessionStart ``compact``, the moment the primer re-fires.
A typed ``set-workspace`` or ``clear-workspace`` lifts the backstop for its own turn (R6),
decided at UserPromptSubmit from the typed text, since UserPromptExpansion and
UserPromptSubmit fire in no fixed order (476 of 500 logged prompts Submit first, 22 the other
way round). Every hook is driven as a subprocess, JSON on stdin and JSON on stdout.

Workflow Navigation Landing 36 (35's rulings R1-R8) adds the **load line**: a main-thread load of
``panther-ivy-plugin:ivy`` puts the ruled ``[ivy-entry]`` line in front of the model in place of
the completion-gate preload, which a subagent's load keeps. The line is silent in plan mode and
in a turn the user opened by typing one of the plugin's commands, recorded at UserPromptSubmit in
the slot ``PLUGIN_COMMAND_TURN`` (its own slot: it lifts no backstop, 34's P5).
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest
import yaml

from tests._hook_run import plugin_python

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
PROMPT_HOOK = SCRIPTS / "prompt" / "orchestrator-entry.py"
BACKSTOP = SCRIPTS / "pretooluse" / "orchestrator-entry.py"
SKILL_HOOK = SCRIPTS / "record" / "skill-invocation.py"
PRIMER = SCRIPTS / "prompt" / "using-plugin.py"
REFIRE = SCRIPTS / "cleanup" / "orchestrator-entry.py"
SOURCES = ("startup", "resume", "clear", "compact", "fork")

IVY_TOOL = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_extract_requirements"

# The ruled strings (34's P3), held here verbatim so a rewording is a visible change.
ENTRY_LINE = (
    "[ivy-entry] This session has not loaded the Ivy orchestrator yet. Before searching for or"
    " calling any `mcp__plugin_panther-ivy-plugin_ivy-tools__*` tool, or editing a `.ivy` file,"
    ' call `Skill(skill="panther-ivy-plugin:ivy")` first: it routes the request to its'
    " specialist, and until it has loaded the plugin denies those calls."
)
DENY_REASON = (
    "[ivy-entry] Denied: this session has not loaded the Ivy orchestrator. Call"
    ' `Skill(skill="panther-ivy-plugin:ivy")` first; it decides whether this call is still the'
    " next step."
)
# 34's P1, the primer's paragraph under "## 1% rule".
PRIMER_PARAGRAPH = (
    '## 1% rule\nCall `Skill(skill="panther-ivy-plugin:ivy")` before the first ivy-tools call or'
    " `.ivy` edit of a session, even when the request names a tool's own task (\"extract"
    ' requirements", "check coverage"): the orchestrator routes it to the right specialist or'
    " answers from its own references. For any other panther-ivy-plugin skill the 1% rule holds:"
    " if it might apply (even at 1% probability), invoke it via the `Skill` tool.\n\n"
)
# 34's P2.
DESCRIPTION = (
    "You MUST use this before the first ivy-tools call or .ivy edit of a panther-ivy-plugin"
    " session, whenever the user wants to work with .ivy specs, extract RFC requirements, review"
    " coverage, run formal verification, build/extend protocol models, run IUT experiments, or"
    " triage MCP/LSP health. Routes to the matching specialist agent (refiner / experimenter /"
    " builder / reviewer / triage / meta) or reads its own references for knowledge questions."
    " This orchestrator runs first; the matching workflow specialist agent is invoked through"
    " this orchestrator's routing table, never directly."
)
SCOPE_SENTENCE = "A scope command the user typed is not an entry"
# The line a main-thread load of the orchestrator puts in front of the model: 35's R6 placed it
# (36); 39's P2 is its text since 37's R1 and R3 moved the twin to a hook's line.
LOADED_LINE = (
    "[ivy-entry] You loaded the orchestrator yourself, so this is a prose turn. After the one"
    " ToolSearch the ivy-tools schemas need, your first ivy-tools call is this turn's"
    " classification row (§ Entry, step 2 of the body below); a hook shows the user the typed"
    " twin it carries, so write none yourself. Until the row exists, every other ivy-tools call,"
    " .ivy write and plugin agent dispatch is denied."
)


def _slot(sid: str, name: str) -> Path:
    """Where a transient slot of session ``sid`` lives under this test's observability root."""
    return Path(os.environ["IVY_OBSERVABILITY_DIR"]) / "sessions" / sid / name


def _marker(sid: str) -> Path:
    return _slot(sid, "orchestrator-entered")


def _lift(sid: str) -> Path:
    return _slot(sid, "scope-command-turn")


def _command_turn(sid: str) -> Path:
    return _slot(sid, "plugin-command-turn")


def _set(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()


def _prompt(sid: str | None, text: str) -> dict:
    payload = {"hook_event_name": "UserPromptSubmit", "prompt": text, "permission_mode": "default"}
    if sid is not None:
        payload["session_id"] = sid
    return payload


def _context(out: dict) -> str:
    return out.get("hookSpecificOutput", {}).get("additionalContext", "")


def _decision(out: dict) -> str | None:
    return out.get("hookSpecificOutput", {}).get("permissionDecision")


# ---------------------------------------------------------------------------
# The prompt line (UserPromptSubmit)
# ---------------------------------------------------------------------------


class TestPromptLine:
    def test_an_unloaded_session_gets_the_line(self, run_hook, tmp_path):
        out = run_hook(PROMPT_HOOK, _prompt("pl-1", "extract requirements from RFC 4271"), cwd=tmp_path)
        assert _context(out) == ENTRY_LINE
        assert out["systemMessage"].startswith("[ivy-entry] orchestrator not loaded: entry line sent")

    def test_a_loaded_session_gets_no_line(self, run_hook, tmp_path):
        _set(_marker("pl-2"))
        out = run_hook(PROMPT_HOOK, _prompt("pl-2", "extract requirements"), cwd=tmp_path)
        assert _context(out) == ""
        # 39: a prose prompt records its classification-owed turn, so the line is the hook's
        # own rather than a no-op (tests/test_classification_first.py holds the slot).
        assert out["systemMessage"].startswith("[ivy-entry] orchestrator loaded this session; no entry line")

    @pytest.mark.parametrize(
        "typed",
        [
            "/panther-ivy-plugin:set-workspace minip",
            "/set-workspace bgp",
            "/panther-ivy-plugin:clear-workspace",
            "  /clear-workspace  ",
        ],
    )
    def test_a_typed_scope_command_lifts_and_gets_no_line(self, run_hook, tmp_path, typed):
        out = run_hook(PROMPT_HOOK, _prompt("pl-3", typed), cwd=tmp_path)
        assert _context(out) == ""
        assert _lift("pl-3").exists()
        assert "not an entry" in out["systemMessage"]
        assert "recorded 1 scope-command turn to side-state slot SCOPE_COMMAND_TURN" in out["systemMessage"]

    def test_the_next_prompt_ends_the_lift(self, run_hook, tmp_path):
        _set(_lift("pl-4"))
        out = run_hook(PROMPT_HOOK, _prompt("pl-4", "now verify bgp"), cwd=tmp_path)
        assert not _lift("pl-4").exists()
        assert _context(out) == ENTRY_LINE
        assert "cleared the scope-command turn" in out["systemMessage"]

    @pytest.mark.parametrize("typed", ["/ivy review bgp", "/panther-ivy-plugin:ivy", "/ivy"])
    def test_a_typed_ivy_is_itself_the_entry(self, run_hook, tmp_path, typed):
        out = run_hook(PROMPT_HOOK, _prompt("pl-5", typed), cwd=tmp_path)
        assert _context(out) == ""
        assert "[ivy-noop]" in out["systemMessage"]
        assert "typed /ivy" in out["systemMessage"]

    @pytest.mark.parametrize(
        "text",
        [
            "/ivy-syntax",  # another skill: a hyphen ends no word here
            "/set-workspaces",  # not the command
            "please run /set-workspace bgp",  # not typed at the head
            "/nct-iut-test bgp bgp_speaker_test_join frr_bgp",  # P5: no lift
        ],
    )
    def test_other_prompts_get_the_line_and_no_lift(self, run_hook, tmp_path, text):
        out = run_hook(PROMPT_HOOK, _prompt("pl-6", text), cwd=tmp_path)
        assert _context(out) == ENTRY_LINE
        assert not _lift("pl-6").exists()

    @pytest.mark.parametrize(
        ("typed", "shown"),
        [
            ("/nct-iut-test bgp bgp_speaker_test_join frr_bgp", "/nct-iut-test"),
            ("/panther-ivy-plugin:nct-iut-test", "/nct-iut-test"),
            ("  /nct-health  ", "/nct-health"),
        ],
    )
    def test_a_typed_plugin_command_records_its_turn_and_still_asks_for_the_load(
        self, run_hook, tmp_path, typed, shown
    ):
        # R8 (36): the turn is recorded for the load line to read; 34's P5: it is still an entry.
        out = run_hook(PROMPT_HOOK, _prompt("pl-8", typed), cwd=tmp_path)
        assert _command_turn("pl-8").exists()
        assert not _lift("pl-8").exists()
        assert _context(out) == ENTRY_LINE
        assert out["systemMessage"].startswith("[ivy-entry] orchestrator not loaded: entry line sent")
        assert (
            f"; recorded 1 plugin-command turn ({shown}) to side-state slot PLUGIN_COMMAND_TURN"
            in out["systemMessage"]
        )

    def test_a_loaded_sessions_typed_command_says_what_it_recorded(self, run_hook, tmp_path):
        _set(_marker("pl-9"))
        out = run_hook(PROMPT_HOOK, _prompt("pl-9", "/nct-iut-test bgp"), cwd=tmp_path)
        assert _command_turn("pl-9").exists()
        assert _context(out) == ""
        # A write happened, so the line is the hook's own, never a no-op.
        assert out["systemMessage"].startswith("[ivy-entry] orchestrator loaded this session; no entry line")
        assert "recorded 1 plugin-command turn (/nct-iut-test) to side-state slot PLUGIN_COMMAND_TURN" in (
            out["systemMessage"]
        )

    def test_the_next_prompt_ends_the_plugin_command_turn(self, run_hook, tmp_path):
        _set(_command_turn("pl-10"))
        out = run_hook(PROMPT_HOOK, _prompt("pl-10", "now verify bgp"), cwd=tmp_path)
        assert not _command_turn("pl-10").exists()
        assert _context(out) == ENTRY_LINE
        assert (
            "; cleared the plugin-command turn (was: set) from side-state slot PLUGIN_COMMAND_TURN"
            in out["systemMessage"]
        )

    @pytest.mark.parametrize(
        "text",
        [
            "/ivy-syntax",  # a skill, not a command
            "/nct-iut-tests",  # no such command
            "please run /nct-iut-test bgp",  # not typed at the head
            "/set-workspace bgp",  # a scope command keeps its own slot
            "/ivy review bgp",  # the orchestrator itself
            "/commit",  # another plugin's command
        ],
    )
    def test_no_plugin_command_turn_for_any_other_prompt(self, run_hook, tmp_path, text):
        run_hook(PROMPT_HOOK, _prompt("pl-11", text), cwd=tmp_path)
        assert not _command_turn("pl-11").exists()

    def test_a_sessionless_prompt_is_not_judged(self, run_hook, tmp_path):
        out = run_hook(PROMPT_HOOK, _prompt(None, "extract requirements"), cwd=tmp_path)
        assert _context(out) == ""
        assert "[ivy-noop] the hook input names no session — no entry line judged" in out["systemMessage"]


# ---------------------------------------------------------------------------
# The backstop (PreToolUse)
# ---------------------------------------------------------------------------


def _tool(sid: str | None, tool: str = IVY_TOOL, tool_input: dict | None = None, **extra) -> dict:
    payload = {
        "hook_event_name": "PreToolUse",
        "tool_name": tool,
        "tool_input": tool_input if tool_input is not None else {"rfc": "4271", "section": "4.2"},
        "tool_use_id": "toolu_entry",
    }
    if sid is not None:
        payload["session_id"] = sid
    payload.update(extra)
    return payload


class TestBackstop:
    def test_an_unloaded_main_thread_ivy_tools_call_is_denied(self, run_hook, tmp_path):
        out = run_hook(BACKSTOP, _tool("bs-1"), cwd=tmp_path)
        assert _decision(out) == "deny"
        assert out["hookSpecificOutput"]["permissionDecisionReason"] == DENY_REASON
        assert "[ivy-entry] denied ivy_extract_requirements: orchestrator not loaded" in out["systemMessage"]

    def test_an_unloaded_main_thread_ivy_edit_is_denied(self, run_hook, tmp_path):
        out = run_hook(
            BACKSTOP,
            _tool("bs-2", "Edit", {"file_path": "/x/protocol-testing/bgp/bgp_stack/bgp_open.ivy"}),
            cwd=tmp_path,
        )
        assert _decision(out) == "deny"
        assert "[ivy-entry] denied bgp_open.ivy: orchestrator not loaded" in out["systemMessage"]

    def test_a_loaded_session_passes(self, run_hook, tmp_path):
        _set(_marker("bs-3"))
        out = run_hook(BACKSTOP, _tool("bs-3"), cwd=tmp_path)
        assert _decision(out) is None
        assert "orchestrator loaded this session" in out["systemMessage"]

    def test_a_subagents_call_passes(self, run_hook, tmp_path):
        out = run_hook(BACKSTOP, _tool("bs-4", agent_id="a1b2c3", agent_type="ivy-reviewer-agent"), cwd=tmp_path)
        assert _decision(out) is None
        assert "[ivy-noop]" in out["systemMessage"]
        assert "subagent" in out["systemMessage"]

    def test_a_non_ivy_write_passes(self, run_hook, tmp_path):
        out = run_hook(BACKSTOP, _tool("bs-5", "Write", {"file_path": "/x/notes.md", "content": ""}), cwd=tmp_path)
        assert _decision(out) is None
        assert "not a .ivy edit" in out["systemMessage"]

    def test_a_typed_scope_commands_turn_passes(self, run_hook, tmp_path):
        _set(_lift("bs-6"))
        out = run_hook(
            BACKSTOP,
            _tool("bs-6", "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workspace", {"action": "get"}),
            cwd=tmp_path,
        )
        assert _decision(out) is None
        assert "typed scope command" in out["systemMessage"]

    def test_a_typed_plugin_commands_turn_lifts_nothing(self, run_hook, tmp_path):
        # 34's P5: a typed /nct-iut-test is an entry; 36's slot silences the load line alone.
        _set(_command_turn("bs-7"))
        out = run_hook(BACKSTOP, _tool("bs-7"), cwd=tmp_path)
        assert _decision(out) == "deny"

    def test_a_sessionless_call_is_not_judged(self, run_hook, tmp_path):
        out = run_hook(BACKSTOP, _tool(None), cwd=tmp_path)
        assert _decision(out) is None
        assert "[ivy-entry] entry not judged (the hook input names no session)" in out["systemMessage"]


# ---------------------------------------------------------------------------
# The marker's writer (record/skill-invocation.py)
# ---------------------------------------------------------------------------


class TestMarkerWriter:
    def _skill(self, run_hook, tmp_path, sid, skill, **extra):
        payload = {"session_id": sid, "tool_name": "Skill", "tool_input": {"skill": skill}}
        payload.update(extra)
        return run_hook(SKILL_HOOK, payload, cwd=tmp_path)

    def test_loading_the_orchestrator_records_the_entry(self, run_hook, tmp_path):
        out = self._skill(run_hook, tmp_path, "mw-1", "panther-ivy-plugin:ivy")
        assert _marker("mw-1").exists()
        assert "recorded 1 orchestrator entry to side-state slot ORCHESTRATOR_ENTERED" in out["systemMessage"]

    def test_a_bare_ivy_records_the_entry(self, run_hook, tmp_path):
        self._skill(run_hook, tmp_path, "mw-2", "ivy")
        assert _marker("mw-2").exists()

    def test_another_plugin_skill_records_no_entry(self, run_hook, tmp_path):
        out = self._skill(run_hook, tmp_path, "mw-3", "panther-ivy-plugin:ivy-syntax")
        assert not _marker("mw-3").exists()
        assert "ORCHESTRATOR_ENTERED" not in out["systemMessage"]

    def test_a_subagents_load_records_no_entry(self, run_hook, tmp_path):
        out = self._skill(run_hook, tmp_path, "mw-4", "panther-ivy-plugin:ivy", agent_id="a9", agent_type="Explore")
        assert not _marker("mw-4").exists()
        assert "orchestrator entry not recorded (a subagent's load)" in out["systemMessage"]

    def test_typing_the_orchestrator_records_the_entry(self, tmp_path):
        import subprocess

        env = dict(os.environ, CLAUDE_PLUGIN_ROOT=str(PLUGIN_ROOT))
        payload = {
            "session_id": "mw-5",
            "hook_event_name": "UserPromptExpansion",
            "command_name": "panther-ivy-plugin:ivy",
            "command_args": "review bgp",
            "command_source": "plugin",
            "expansion_type": "slash_command",
            "prompt": "/ivy review bgp",
        }
        proc = subprocess.run(
            [plugin_python(), str(SKILL_HOOK), "--event", "UserPromptExpansion"],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=20,
            cwd=str(tmp_path),
            env=env,
        )
        assert proc.returncode == 0, proc.stderr
        out = json.loads(proc.stdout)
        assert _marker("mw-5").exists()
        assert "recorded 1 orchestrator entry to side-state slot ORCHESTRATOR_ENTERED" in out["systemMessage"]


# ---------------------------------------------------------------------------
# The load line (record/skill-invocation.py, Workflow Navigation Landing 36)
# ---------------------------------------------------------------------------


def _load(sid: str | None, skill: str = "panther-ivy-plugin:ivy", **extra) -> dict:
    payload = {
        "hook_event_name": "PostToolUse",
        "tool_name": "Skill",
        "tool_input": {"skill": skill},
        "permission_mode": "default",
    }
    if sid is not None:
        payload["session_id"] = sid
    payload.update(extra)
    return payload


_MAIN_THREAD = "[ivy-skill] ivy loaded in the main thread (no references preloaded; "


class TestLoadLine:
    def test_a_main_thread_load_gets_the_line_in_place_of_the_preload(self, run_hook, tmp_path):
        out = run_hook(SKILL_HOOK, _load("ll-1"), cwd=tmp_path)
        assert _context(out) == LOADED_LINE
        assert out["systemMessage"].startswith(_MAIN_THREAD + "entry line sent)")
        assert "1 ref" not in out["systemMessage"]
        assert "recorded 1 orchestrator entry to side-state slot ORCHESTRATOR_ENTERED" in out["systemMessage"]

    def test_a_bare_name_load_gets_the_line(self, run_hook, tmp_path):
        out = run_hook(SKILL_HOOK, _load("ll-2", "ivy"), cwd=tmp_path)
        assert _context(out) == LOADED_LINE

    def test_a_subagents_load_keeps_the_preload_and_gets_no_line(self, run_hook, tmp_path):
        # R5: the six ops-skills' completion gate rides this preload (skills/README.md).
        out = run_hook(SKILL_HOOK, _load("ll-3", agent_id="a7", agent_type="ivy-refiner-agent"), cwd=tmp_path)
        assert "## references/completion-gate.md" in _context(out)
        assert "[ivy-entry]" not in _context(out)
        assert "[ivy-skill] ivy loaded (1 ref, " in out["systemMessage"]

    def test_plan_mode_gets_no_line(self, run_hook, tmp_path):
        out = run_hook(SKILL_HOOK, _load("ll-4", permission_mode="plan"), cwd=tmp_path)
        assert _context(out) == ""
        assert out["systemMessage"].startswith(_MAIN_THREAD + "entry line not sent: plan mode)")
        assert _marker("ll-4").exists()

    def test_a_typed_plugin_commands_turn_gets_no_line(self, run_hook, tmp_path):
        _set(_command_turn("ll-5"))
        out = run_hook(SKILL_HOOK, _load("ll-5"), cwd=tmp_path)
        assert _context(out) == ""
        assert out["systemMessage"].startswith(_MAIN_THREAD + "entry line not sent: a typed plugin command's turn)")

    def test_another_plugin_skill_gets_no_line_and_keeps_its_preload(self, run_hook, tmp_path):
        out = run_hook(SKILL_HOOK, _load("ll-6", "panther-ivy-plugin:refine-ops"), cwd=tmp_path)
        assert "[ivy-entry]" not in _context(out)
        assert "## references/" in _context(out)
        assert out["systemMessage"].startswith("[ivy-skill] refine-ops loaded (")

    def test_a_typed_ivy_gets_no_line(self, tmp_path):
        import subprocess

        payload = {
            "session_id": "ll-7",
            "hook_event_name": "UserPromptExpansion",
            "command_name": "panther-ivy-plugin:ivy",
            "command_args": "review bgp",
            "prompt": "/ivy review bgp",
        }
        proc = subprocess.run(
            [plugin_python(), str(SKILL_HOOK), "--event", "UserPromptExpansion"],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=20,
            cwd=str(tmp_path),
            env=dict(os.environ, CLAUDE_PLUGIN_ROOT=str(PLUGIN_ROOT)),
        )
        assert proc.returncode == 0, proc.stderr
        out = json.loads(proc.stdout)
        assert _context(out) == ""
        assert "[ivy-skill] ivy typed by the user" in out["systemMessage"]

    def test_a_sessionless_load_still_gets_the_line_and_says_what_it_could_not_judge(self, run_hook, tmp_path):
        out = run_hook(SKILL_HOOK, _load(None), cwd=tmp_path)
        assert _context(out) == LOADED_LINE
        # The emitter leads a sessionless run's line with its own outcome-record WARN.
        assert (
            _MAIN_THREAD + "entry line sent; typed-command turn not judged (the hook input names no session))"
            in out["systemMessage"]
        )

    def test_the_library_holds_the_ruled_line(self):
        import sys

        sys.path.insert(0, str(SCRIPTS))
        from lib.orchestrator_entry import LOADED_LINE as held

        assert held == LOADED_LINE


# ---------------------------------------------------------------------------
# The re-fire clause: a compaction clears the marker
# ---------------------------------------------------------------------------


def _start(run_hook, tmp_path, script, sid, source):
    payload = {"hook_event_name": "SessionStart", "source": source}
    if sid is not None:
        payload["session_id"] = sid
    return run_hook(script, payload, cwd=tmp_path)


class TestRefire:
    def test_compact_clears_the_entry(self, run_hook, tmp_path):
        _set(_marker("pr-1"))
        out = _start(run_hook, tmp_path, REFIRE, "pr-1", "compact")
        assert not _marker("pr-1").exists()
        assert out["systemMessage"].startswith(
            "[ivy-entry] compaction: cleared the orchestrator entry (was: recorded) from side-state"
            " slot ORCHESTRATOR_ENTERED"
        )

    @pytest.mark.parametrize("source", ["startup", "resume", "clear", "fork", "a-future-source"])
    def test_every_other_source_keeps_it_and_says_so(self, run_hook, tmp_path, source):
        _set(_marker("pr-2"))
        out = _start(run_hook, tmp_path, REFIRE, "pr-2", source)
        assert _marker("pr-2").exists()
        assert out["systemMessage"].startswith(f"[ivy-noop] source {source}: the orchestrator's entry stands")

    def test_compact_with_nothing_to_clear_says_so(self, run_hook, tmp_path):
        out = _start(run_hook, tmp_path, REFIRE, "pr-3", "compact")
        assert "[ivy-noop] compaction: no orchestrator entry to clear" in out["systemMessage"]

    def test_a_sessionless_compact_clears_nothing(self, run_hook, tmp_path):
        out = _start(run_hook, tmp_path, REFIRE, None, "compact")
        assert "[ivy-noop] the hook input names no session — orchestrator entry not cleared" in (
            out["systemMessage"]
        )


class TestPrimer:
    @pytest.mark.parametrize("source", SOURCES)
    def test_the_primer_names_the_trigger_on_every_source(self, run_hook, tmp_path, source):
        out = _start(run_hook, tmp_path, PRIMER, "pr-4", source)
        assert PRIMER_PARAGRAPH in _context(out)
        assert out["systemMessage"].startswith("[panther-ivy] orchestrator preamble injected")


# ---------------------------------------------------------------------------
# The text: the description and both copies of the promise
# ---------------------------------------------------------------------------


def _frontmatter(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    block = text.split("---", 2)[1]
    return yaml.safe_load(block)


class TestText:
    def test_the_description_names_the_trigger(self):
        assert _frontmatter(PLUGIN_ROOT / "skills" / "ivy" / "SKILL.md")["description"] == DESCRIPTION

    def test_both_promise_copies_name_what_keeps_it(self):
        rules = (PLUGIN_ROOT / ".claude" / "rules" / "orchestrator-entry.md").read_text(encoding="utf-8")
        skill = (PLUGIN_ROOT / "skills" / "ivy" / "SKILL.md").read_text(encoding="utf-8")
        promise = skill[skill.index("**The entry promise.**") :]
        promise = promise[: promise.index("\n\n")]
        for copy in (rules, promise):
            assert SCOPE_SENTENCE in copy
            assert "prompt/orchestrator-entry.py" in copy
            assert "pretooluse/orchestrator-entry.py" in copy

    def test_the_description_is_no_longer_frozen(self):
        rules = (PLUGIN_ROOT / ".claude" / "rules" / "orchestrator-entry.md").read_text(encoding="utf-8")
        assert "33's R2 lifted that freeze" in rules
        assert "deliberately **left unedited**" not in rules


# ---------------------------------------------------------------------------
# The slots and the registrations
# ---------------------------------------------------------------------------


_NUMBER_WORDS = {
    18: "eighteen",
    19: "nineteen",
    20: "twenty",
    21: "twenty-one",
    22: "twenty-two",
    23: "twenty-three",
    24: "twenty-four",
}


class TestSurface:
    def test_the_three_slots_are_transient_flags_kept_across_a_launch(self):
        import sys

        sys.path.insert(0, str(SCRIPTS))
        from lib.side_state import ALL_SLOTS, Kind
        from lib.side_state import ORCHESTRATOR_ENTERED, PLUGIN_COMMAND_TURN, SCOPE_COMMAND_TURN

        for slot in (ORCHESTRATOR_ENTERED, SCOPE_COMMAND_TURN, PLUGIN_COMMAND_TURN):
            assert slot in ALL_SLOTS
            assert slot.kind is Kind.FLAG
            assert slot.durability == "transient"
            assert slot.per_launch is False
        assert (ORCHESTRATOR_ENTERED.name, SCOPE_COMMAND_TURN.name, PLUGIN_COMMAND_TURN.name) == (
            "orchestrator-entered",
            "scope-command-turn",
            "plugin-command-turn",
        )

    def test_the_documents_count_the_slots_there_are(self):
        import sys

        sys.path.insert(0, str(SCRIPTS))
        from lib.side_state import ALL_SLOTS

        word = _NUMBER_WORDS[len(ALL_SLOTS)]
        internals = (PLUGIN_ROOT / ".claude" / "rules" / "journaling-internals.md").read_text(encoding="utf-8")
        readme = (SCRIPTS / "lib" / "README.md").read_text(encoding="utf-8")
        assert f"one of {word} side-state slots" in internals
        assert f"{word} slots declared in `slots.py`" in readme

    def test_the_hooks_are_registered_once_each_on_their_event(self):
        hooks = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]

        def matchers(event: str, script: str) -> list[str]:
            return [
                group.get("matcher", "")
                for group in hooks.get(event, [])
                for hook in group["hooks"]
                if hook.get("command", "").endswith(f'{script}"')
            ]

        assert matchers("UserPromptSubmit", "prompt/orchestrator-entry.py") == [""]
        assert sorted(matchers("PreToolUse", "pretooluse/orchestrator-entry.py")) == [
            "Write|Edit",
            "mcp__plugin_panther-ivy-plugin_ivy-tools__.*",
        ]
        # No matcher: the script reads the source itself and announces the ones it skips.
        assert matchers("SessionStart", "cleanup/orchestrator-entry.py") == [""]
        home = {
            "prompt": "UserPromptSubmit",
            "pretooluse": "PreToolUse",
            "cleanup": "SessionStart",
        }
        strays = [
            (event, hook["command"])
            for event, groups in hooks.items()
            for group in groups
            for hook in group["hooks"]
            for found in [re.search(r'(prompt|pretooluse|cleanup)/orchestrator-entry\.py"$', hook.get("command", ""))]
            if found and home[found.group(1)] != event
        ]
        assert strays == []

    @pytest.mark.parametrize("event", ["UserPromptSubmit", "PreToolUse", "SessionStart", "PostToolUse"])
    def test_the_marker_table_has_a_row_for_each_line(self, event):
        table = (PLUGIN_ROOT / ".claude" / "rules" / "output-style.md").read_text(encoding="utf-8")
        rows = [line for line in table.splitlines() if line.startswith("| `[ivy-entry]` |")]
        assert any(f"| {event} |" in row for row in rows), rows
