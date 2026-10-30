"""Tests for the skill hook ``record/skill-invocation.py``.

The hook sees a ``Skill`` tool call (PostToolUse) and a name of the plugin's
the user typed (UserPromptExpansion):

  * Plugin skill → emits an ``[ivy-skill] <name> loaded (...)`` system message
    and, when a ``references/`` directory exists, surfaces ``references/*.md``
    as ``additionalContext`` under an 8000-char budget.
  * Plugin command → ``[ivy-skill] command <name> loaded``, nothing else.
  * A typed name of the plugin's → ``[ivy-skill] [command ]<name> typed by
    the user``; another plugin's typed name → an ``[ivy-noop]`` line.
  * Non-plugin skill (e.g. ``superpowers:brainstorming``) → emits a minimal
    ``[ivy-skill] non-plugin skill: <name>`` line; nothing else.

These tests subprocess-invoke the hook so they exercise the end-to-end
JSON-on-stdin → JSON-on-stdout contract, not just the helper internals.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "hooks" / "scripts" / "record/skill-invocation.py"

_SCRIPT_DEPS = (
    "record/skill-invocation.py",
)


def _materialise_scripts(plugin_root: Path) -> Path:
    """Copy the hook + the lib/ package into ``<plugin_root>/hooks/scripts/``.

    The references-loading tests need a controlled
    ``skills/<name>/references/*.md`` directory layout, so they construct a
    plugin tree under ``tmp_path`` and point ``CLAUDE_PLUGIN_ROOT`` at it.
    The hook script imports its sibling modules via
    ``sys.path.insert(0, os.path.dirname(...))``, so the lib/ package has
    to be co-located with the script in the constructed tree.
    """
    import shutil
    scripts_src = PLUGIN_ROOT / "hooks" / "scripts"
    scripts_dst = plugin_root / "hooks" / "scripts"
    scripts_dst.mkdir(parents=True)
    for name in _SCRIPT_DEPS:
        target = scripts_dst / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((scripts_src / name).read_bytes())
    shutil.copytree(scripts_src / "lib", scripts_dst / "lib")
    return scripts_dst / "record/skill-invocation.py"


# ---------------------------------------------------------------------------
# 1. Non-Skill tool → noop
# ---------------------------------------------------------------------------


class TestTheOrphanStatuslineWriteIsGone:
    """R6 (hook-review ticket 39): nothing read ``active_skill``, so nothing writes it.

    The hook wrote an ``active_skill`` section into the workspace-shared
    statusline cache on every plugin-skill invocation, and no reader existed —
    ``scripts/statusline/cache.sh`` reads the section only out of the
    *per-session overlay*, which this hook never wrote. What the hook still
    touches is the session-activity flag, so its line now cites that slot
    instead, in the shape ``mcp/activity.py`` established.
    """

    def test_no_active_skill_section_is_written(self, run_hook, tmp_path: Path):
        plugin_root = tmp_path / "plugin"
        (plugin_root / "skills" / "ivy-syntax").mkdir(parents=True)
        script = _materialise_scripts(plugin_root)
        workspace = tmp_path / "panther_ivy"
        (workspace / "protocol-testing").mkdir(parents=True)

        run_hook(
            script,
            {
                "tool_name": "Skill",
                "tool_input": {"skill": "panther-ivy-plugin:ivy-syntax"},
                "session_id": "sess-skill-1",
            },
            env={
                "CLAUDE_PLUGIN_ROOT": str(plugin_root),
                "IVY_WORKSPACE_ROOT": str(workspace),
            },
            cwd=tmp_path,
        )

        cache_root = Path(os.environ["PANTHER_IVY_STATUSLINE_CACHE_ROOT"])
        written = [
            section
            for cache in cache_root.rglob("statusline.json")
            for section in json.loads(cache.read_text())
        ]
        assert "active_skill" not in written, written

    def test_the_line_cites_the_activity_slot(self, run_hook, tmp_path: Path):
        plugin_root = tmp_path / "plugin"
        (plugin_root / "skills" / "ivy-syntax").mkdir(parents=True)
        script = _materialise_scripts(plugin_root)

        out = run_hook(
            script,
            {
                "tool_name": "Skill",
                "tool_input": {"skill": "panther-ivy-plugin:ivy-syntax"},
                "session_id": "sess-skill-2",
            },
            env={"CLAUDE_PLUGIN_ROOT": str(plugin_root)},
            cwd=tmp_path,
        )

        assert (
            "recorded 1 activity signal (skill:panther-ivy-plugin:ivy-syntax) "
            "to side-state slot SESSION_ACTIVITY"
        ) in out["systemMessage"], out["systemMessage"]

    def test_an_unnameable_session_says_so(self, run_hook, tmp_path: Path):
        """No session anywhere: the flag is not touched, and the line says so.

        Every source of :func:`resolve_session_id` is closed off — no payload
        id, the three environment variables absent or the ``unknown``
        sentinel, and a workspace root whose ``/tmp/ivy-session-<hash>.id``
        cannot exist because the root is this test's own fresh directory.
        """
        plugin_root = tmp_path / "plugin"
        (plugin_root / "skills" / "ivy-syntax").mkdir(parents=True)
        script = _materialise_scripts(plugin_root)
        workspace = tmp_path / "ws-with-no-session-file"
        (workspace / "protocol-testing").mkdir(parents=True)

        out = run_hook(
            script,
            {
                "tool_name": "Skill",
                "tool_input": {"skill": "panther-ivy-plugin:ivy-syntax"},
            },
            env={
                "CLAUDE_PLUGIN_ROOT": str(plugin_root),
                "IVY_WORKSPACE_ROOT": str(workspace),
                "IVY_SESSION_ID": "unknown",
                "CLAUDE_SESSION_ID": "",
                "CLAUDE_CODE_SESSION_ID": "",
            },
            cwd=tmp_path,
        )

        line = out["systemMessage"]
        assert "[ivy-skill] ivy-syntax loaded" in line, line
        # "(session unknown)" until hook-review ticket 46: the line now names
        # the payload, whose session is the only one the flag is keyed by.
        assert "activity not recorded (the hook input names no session)" in line, line

    def test_an_ambient_session_is_not_this_runs(self, run_hook, tmp_path: Path):
        """Hook-review ticket 46: the flag is the payload's session's, and the line says so.

        With no session in the input and ``IVY_SESSION_ID`` naming one, the
        hook touched THAT session's flag and said ``recorded`` -- the key the
        line tested came through the ambient fallback, so it was always there.
        """
        plugin_root = tmp_path / "plugin"
        (plugin_root / "skills" / "ivy-syntax").mkdir(parents=True)
        script = _materialise_scripts(plugin_root)

        out = run_hook(
            script,
            {
                "tool_name": "Skill",
                "tool_input": {"skill": "panther-ivy-plugin:ivy-syntax"},
            },
            env={"CLAUDE_PLUGIN_ROOT": str(plugin_root), "IVY_SESSION_ID": "peer"},
            cwd=tmp_path,
        )

        line = out["systemMessage"]
        flag = Path(os.environ["IVY_OBSERVABILITY_DIR"]) / "sessions" / "peer" / "session-activity"
        assert not flag.exists(), line
        assert "[ivy-skill] ivy-syntax loaded" in line, line
        assert "activity not recorded (the hook input names no session)" in line, line
        assert "recorded 1 activity signal" not in line, line


class TestNonSkillTool:
    def test_non_skill_tool_emits_noop(self, run_hook):
        # With a session, as the runtime sends it: without one the outcome
        # record's "not written" WARN leads the line (hook-review ticket 44).
        out = run_hook(
            SCRIPT,
            {
                "session_id": "skill-invocation-test",
                "tool_name": "Read",
                "tool_input": {"file_path": "/tmp/x"},
            },
        )
        assert out.get("systemMessage", "").startswith("[ivy-noop]")
        assert "non-Skill" in out["systemMessage"]
        assert "additionalContext" not in out.get("hookSpecificOutput", {})


# ---------------------------------------------------------------------------
# 2. Non-plugin Skill → status line only
# ---------------------------------------------------------------------------


class TestNonPluginSkill:
    def test_emits_status_line_only(self, run_hook):
        out = run_hook(
            SCRIPT,
            {
                "tool_name": "Skill",
                "tool_input": {"skill": "superpowers:brainstorming"},
            },
        )
        assert "[ivy-skill] non-plugin skill" in out["systemMessage"]
        assert "superpowers:brainstorming" in out["systemMessage"]
        assert "additionalContext" not in out.get("hookSpecificOutput", {})

    def test_missing_skill_field_emits_noop(self, run_hook):
        out = run_hook(
            SCRIPT,
            {
                "session_id": "skill-invocation-test",
                "tool_name": "Skill",
                "tool_input": {},
            },
        )
        assert out.get("systemMessage", "").startswith("[ivy-noop]")


# ---------------------------------------------------------------------------
# 3. Plugin Skill with references/ directory
# ---------------------------------------------------------------------------


class TestPluginSkill:
    @pytest.fixture
    def fake_plugin_root(self, tmp_path: Path) -> tuple[Path, Path]:
        """Build a minimal plugin tree with one plugin skill that has refs.

        Returns ``(plugin_root, script_path)``; the script lives inside the
        constructed tree so ``sys.path``-relative imports resolve correctly.
        """
        plugin_root = tmp_path / "plugin"
        skill_dir = plugin_root / "skills" / "refine-ops" / "references"
        skill_dir.mkdir(parents=True)
        (skill_dir / "first.md").write_text("# First reference\n\nbody one\n")
        (skill_dir / "second.md").write_text("# Second reference\n\nbody two\n")
        script_path = _materialise_scripts(plugin_root)
        return plugin_root, script_path

    def test_loads_references_into_additional_context(
        self, run_hook, fake_plugin_root: tuple[Path, Path], tmp_path: Path
    ):
        plugin_root, script = fake_plugin_root
        out = run_hook(
            script,
            {
                "tool_name": "Skill",
                "tool_input": {"skill": "panther-ivy-plugin:refine-ops"},
            },
            env={"CLAUDE_PLUGIN_ROOT": str(plugin_root)},
            cwd=tmp_path,
        )
        assert "[ivy-skill] refine-ops loaded" in out["systemMessage"]
        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert "references/first.md" in ctx
        assert "references/second.md" in ctx
        assert "body one" in ctx
        assert "body two" in ctx

    def test_no_references_dir_emits_status_line_only(
        self, run_hook, tmp_path: Path
    ):
        # Build a plugin tree where the requested skill has NO references dir.
        plugin_root = tmp_path / "plugin"
        (plugin_root / "skills" / "ivy-syntax").mkdir(parents=True)
        script = _materialise_scripts(plugin_root)
        out = run_hook(
            script,
            {
                "tool_name": "Skill",
                "tool_input": {"skill": "panther-ivy-plugin:ivy-syntax"},
            },
            env={"CLAUDE_PLUGIN_ROOT": str(plugin_root)},
            cwd=tmp_path,
        )
        assert "[ivy-skill] ivy-syntax loaded" in out["systemMessage"]
        assert "(no references/)" in out["systemMessage"]
        assert "additionalContext" not in out.get("hookSpecificOutput", {})

    def test_oversized_file_does_not_suppress_its_small_siblings(
        self, run_hook, tmp_path: Path
    ):
        """One over-budget file must not make the whole directory list-only.

        Regression test for the all-or-nothing loader replaced on 2026-09-09.
        Previously a single file larger than ``_REFERENCES_BUDGET`` switched the
        envelope to a name-only listing for EVERY sibling, which is why 10 of
        the plugin's 12 ``references/`` directories delivered filenames instead
        of content -- including ``skills/ivy/``, so the orchestrator never
        received its own 2-of-3 critic-vote reference. Loading is now
        size-ascending: what fits is inlined, the rest is listed.
        """
        plugin_root = tmp_path / "plugin"
        refs = plugin_root / "skills" / "refine-ops" / "references"
        refs.mkdir(parents=True)
        # Alphabetically first AND over the whole 8000-char budget on its own,
        # so the old loader aborted before reaching either small sibling.
        (refs / "aaa-huge-catalog.md").write_text("# Huge\n\n" + ("x" * 9000))
        (refs / "small-one.md").write_text("# Small one\n\nkeeper alpha\n")
        (refs / "small-two.md").write_text("# Small two\n\nkeeper beta\n")

        script = _materialise_scripts(plugin_root)
        out = run_hook(
            script,
            {
                "tool_name": "Skill",
                "tool_input": {"skill": "panther-ivy-plugin:refine-ops"},
            },
            env={"CLAUDE_PLUGIN_ROOT": str(plugin_root)},
            cwd=tmp_path,
        )
        ctx = out["hookSpecificOutput"]["additionalContext"]

        # The small siblings are delivered in full ...
        assert "keeper alpha" in ctx
        assert "keeper beta" in ctx
        # ... the oversized catalog is named but not inlined ...
        assert "references/aaa-huge-catalog.md" in ctx
        assert "x" * 9000 not in ctx
        # ... and the payload stays inside the runtime budget.
        assert len(ctx) <= 10000


    def test_the_listing_names_the_file_count_cap_when_that_is_what_stopped_it(
        self, run_hook, tmp_path: Path
    ):
        """Six small files stop the loader on the COUNT cap, and must say so.

        ``_load_references`` breaks on two different conditions and the
        listing blamed the char budget for both, so a directory of six tiny
        files was reported as having "exceeded the 8000-char auto-load
        budget" while using a few hundred characters. A reader chasing
        reference rot would have gone looking for an oversized file that does
        not exist (hook-review ticket 29 site 4).
        """
        plugin_root = tmp_path / "plugin"
        refs = plugin_root / "skills" / "refine-ops" / "references"
        refs.mkdir(parents=True)
        for i in range(6):
            (refs / f"note-{i}.md").write_text(f"# Note {i}\n\nbody {i}\n")

        script = _materialise_scripts(plugin_root)
        out = run_hook(
            script,
            {
                "tool_name": "Skill",
                "tool_input": {"skill": "panther-ivy-plugin:refine-ops"},
            },
            env={"CLAUDE_PLUGIN_ROOT": str(plugin_root)},
            cwd=tmp_path,
        )
        ctx = out["hookSpecificOutput"]["additionalContext"]

        assert "1 further reference file(s) exceeded the 5-file auto-load cap" in ctx
        assert "auto-load budget" not in ctx, (
            "nothing here came near the budget; naming it sends the reader hunting"
        )
        assert len(ctx) < 8000

    def test_the_listing_names_the_char_budget_when_that_is_what_stopped_it(
        self, run_hook, tmp_path: Path
    ):
        """The other branch, pinned beside it: one oversize file, five slots free.

        Green before ticket 29 as well — the budget wording was always what
        the listing said. It is pinned here so the two wordings cannot drift
        back into one.
        """
        plugin_root = tmp_path / "plugin"
        refs = plugin_root / "skills" / "refine-ops" / "references"
        refs.mkdir(parents=True)
        (refs / "aaa-huge-catalog.md").write_text("# Huge\n\n" + ("x" * 9000))
        (refs / "small-one.md").write_text("# Small one\n\nkeeper alpha\n")

        script = _materialise_scripts(plugin_root)
        out = run_hook(
            script,
            {
                "tool_name": "Skill",
                "tool_input": {"skill": "panther-ivy-plugin:refine-ops"},
            },
            env={"CLAUDE_PLUGIN_ROOT": str(plugin_root)},
            cwd=tmp_path,
        )
        ctx = out["hookSpecificOutput"]["additionalContext"]

        assert "1 further reference file(s) exceeded the 8000-char auto-load budget" in ctx
        assert "auto-load cap" not in ctx
        assert "keeper alpha" in ctx


# ---------------------------------------------------------------------------
# 3b. A plugin command called through the Skill tool is named as a command
# ---------------------------------------------------------------------------


def _plugin_tree(tmp_path: Path, *, skills=(), commands=()) -> tuple[Path, Path]:
    """Build a plugin tree holding the named skill directories and command files.

    Returns ``(plugin_root, script_path)``, the script copied into the tree.
    """
    plugin_root = tmp_path / "plugin"
    for name in skills:
        (plugin_root / "skills" / name).mkdir(parents=True)
    (plugin_root / "commands").mkdir(parents=True, exist_ok=True)
    for name in commands:
        (plugin_root / "commands" / f"{name}.md").write_text(f"# {name}\n")
    return plugin_root, _materialise_scripts(plugin_root)


def _skill_post_tool_use(skill: str, command_name: str | None = None) -> dict:
    """A PostToolUse ``Skill`` payload in the shape recorded on the wire.

    ``tool_response`` is ``{"success": true, "commandName": <resolved name>}``,
    the shape a headless Claude Code 2.1.294 session handed a hook for a
    ``Skill`` call (the typed-command measurement's ``Skill`` case).
    """
    return {
        "session_id": "skill-invocation-test",
        "hook_event_name": "PostToolUse",
        "tool_name": "Skill",
        "tool_input": {"skill": skill},
        "tool_response": {"success": True, "commandName": command_name or skill},
    }


class TestPluginCommand:
    def test_a_command_is_called_a_command(self, run_hook, tmp_path: Path):
        plugin_root, script = _plugin_tree(tmp_path, commands=("hook-outcomes",))
        out = run_hook(
            script,
            _skill_post_tool_use("panther-ivy-plugin:hook-outcomes"),
            env={"CLAUDE_PLUGIN_ROOT": str(plugin_root), "TMPDIR": str(tmp_path)},
            cwd=tmp_path,
        )
        line = out["systemMessage"]
        assert line.startswith("[ivy-skill] command hook-outcomes loaded"), line
        assert "references" not in line
        assert "additionalContext" not in out.get("hookSpecificOutput", {})

    def test_a_skill_beside_a_command_of_the_same_name_stays_a_skill(
        self, run_hook, tmp_path: Path
    ):
        plugin_root, script = _plugin_tree(
            tmp_path, skills=("ivy-syntax",), commands=("ivy-syntax",)
        )
        out = run_hook(
            script,
            _skill_post_tool_use("panther-ivy-plugin:ivy-syntax"),
            env={"CLAUDE_PLUGIN_ROOT": str(plugin_root), "TMPDIR": str(tmp_path)},
            cwd=tmp_path,
        )
        assert out["systemMessage"].startswith("[ivy-skill] ivy-syntax loaded")


# ---------------------------------------------------------------------------
# 3c. A bare name is the plugin's when the plugin's own tree holds it
# ---------------------------------------------------------------------------


class TestBareName:
    # A bare call's commandName is the name as sent, no prefix: measured on
    # a headless Claude Code session, {"skill": "reference-drift"} came back
    # with {"success": true, "commandName": "reference-drift"}. So the
    # plugin's own skills/ and commands/ decide.

    def _run(self, run_hook, tmp_path: Path, name: str, **tree) -> dict:
        plugin_root, script = _plugin_tree(tmp_path, **tree)
        session_id = "skill-bare-name"
        out = run_hook(
            script,
            {**_skill_post_tool_use(name), "session_id": session_id},
            env={
                "CLAUDE_PLUGIN_ROOT": str(plugin_root),
                "IVY_OBSERVABILITY_DIR": str(tmp_path / "obs"),
                "IVY_SESSION_ACTIVITY_LOG": "1",
                "TMPDIR": str(tmp_path),
            },
            cwd=tmp_path,
        )
        out["_signals"] = tmp_path / "obs" / "sessions" / session_id / "signals.log"
        return out

    def test_a_bare_skill_of_ours_takes_the_plugin_branch(
        self, run_hook, tmp_path: Path
    ):
        out = self._run(
            run_hook, tmp_path, "reference-drift", skills=("reference-drift",)
        )
        line = out["systemMessage"]
        assert line.startswith("[ivy-skill] reference-drift loaded"), line
        assert "(skill:panther-ivy-plugin:reference-drift)" in line
        signals = out["_signals"].read_text()
        assert "skill:panther-ivy-plugin:reference-drift" in signals

    def test_a_bare_command_of_ours_is_called_a_command(
        self, run_hook, tmp_path: Path
    ):
        out = self._run(
            run_hook, tmp_path, "hook-outcomes", commands=("hook-outcomes",)
        )
        line = out["systemMessage"]
        assert line.startswith("[ivy-skill] command hook-outcomes loaded"), line

    def test_a_bare_name_the_plugin_lacks_stays_non_plugin(
        self, run_hook, tmp_path: Path
    ):
        out = self._run(
            run_hook, tmp_path, "brainstorming", skills=("reference-drift",)
        )
        assert out["systemMessage"] == "[ivy-skill] non-plugin skill: brainstorming"
        assert not out["_signals"].exists()

    def test_a_name_with_a_path_separator_is_never_ours(
        self, run_hook, tmp_path: Path
    ):
        # skills/reference-drift/. is a directory: only the separator rule refuses it.
        out = self._run(
            run_hook, tmp_path, "reference-drift/.", skills=("reference-drift",)
        )
        line = out["systemMessage"]
        assert line == "[ivy-skill] non-plugin skill: reference-drift/."

    def test_a_dot_name_is_never_ours(self, run_hook, tmp_path: Path):
        # skills/.. is a directory, so only the leading-dot rule refuses it.
        out = self._run(run_hook, tmp_path, "..", skills=("reference-drift",))
        assert out["systemMessage"] == "[ivy-skill] non-plugin skill: .."


# ---------------------------------------------------------------------------
# 3d. A name the user typed reaches the hook on UserPromptExpansion
# ---------------------------------------------------------------------------


def _typed_payload(command_name: str, session_id: str) -> dict:
    """A UserPromptExpansion payload in the shape recorded on the wire.

    A typed ``/<plugin>:<name>`` reached a hook with ``command_name``
    namespaced, ``command_source: "plugin"`` and ``expansion_type:
    "slash_command"`` (headless Claude Code 2.1.294); the shape is the same
    for a skill, a command and a ``context: fork`` skill.
    """
    return {
        "session_id": session_id,
        "hook_event_name": "UserPromptExpansion",
        "command_name": command_name,
        "command_args": "",
        "command_source": "plugin",
        "expansion_type": "slash_command",
        "prompt": f"/{command_name}",
        "prompt_id": "typed-name-test",
        "permission_mode": "default",
    }


class TestTypedName:
    def _run(self, tmp_path: Path, command_name: str, **tree) -> dict:
        plugin_root, script = _plugin_tree(tmp_path, **tree)
        fork = plugin_root / "skills" / "ivy-syntax"
        if fork.is_dir():
            fork.joinpath("SKILL.md").write_text(
                "---\nname: ivy-syntax\ncontext: fork\n---\n"
            )
        session_id = "skill-typed-name"
        env = {k: v for k, v in os.environ.items() if k != "IVY_SESSION_ID"}
        env.update(
            {
                "CLAUDE_PLUGIN_ROOT": str(plugin_root),
                "IVY_OBSERVABILITY_DIR": str(tmp_path / "obs"),
                "IVY_SESSION_ACTIVITY_LOG": "1",
                "TMPDIR": str(tmp_path),
            }
        )
        proc = subprocess.run(
            [sys.executable, str(script), "--event", "UserPromptExpansion"],
            input=json.dumps(_typed_payload(command_name, session_id)),
            capture_output=True,
            text=True,
            timeout=20,
            cwd=str(tmp_path),
            env=env,
        )
        assert proc.returncode == 0, proc.stderr
        out = json.loads(proc.stdout) if proc.stdout.strip() else {}
        folder = tmp_path / "obs" / "sessions" / session_id
        out["_signals"] = folder / "signals.log"
        out["_flag"] = folder / "session-activity"
        return out

    def test_a_typed_skill_gives_the_line_and_sets_the_flag(self, tmp_path: Path):
        out = self._run(
            tmp_path,
            "panther-ivy-plugin:reference-drift",
            skills=("reference-drift",),
        )
        assert out["systemMessage"] == (
            "[ivy-skill] reference-drift typed by the user; recorded 1 activity"
            " signal (skill:panther-ivy-plugin:reference-drift) to side-state slot"
            " SESSION_ACTIVITY"
        )
        assert out["_flag"].exists()
        signals = out["_signals"].read_text()
        assert "skill:panther-ivy-plugin:reference-drift" in signals
        assert "additionalContext" not in out.get("hookSpecificOutput", {})

    def test_a_typed_command_is_called_a_command(self, tmp_path: Path):
        out = self._run(
            tmp_path, "panther-ivy-plugin:hook-outcomes", commands=("hook-outcomes",)
        )
        line = out["systemMessage"]
        assert line.startswith("[ivy-skill] command hook-outcomes typed by the user;")
        assert out["_flag"].exists()

    def test_a_typed_fork_skill_is_treated_as_any_skill(self, tmp_path: Path):
        out = self._run(
            tmp_path, "panther-ivy-plugin:ivy-syntax", skills=("ivy-syntax",)
        )
        line = out["systemMessage"]
        assert line.startswith("[ivy-skill] ivy-syntax typed by the user;"), line
        assert out["_flag"].exists()

    def test_another_plugins_typed_name_sets_nothing(self, tmp_path: Path):
        out = self._run(
            tmp_path, "superpowers:brainstorming", skills=("reference-drift",)
        )
        assert out["systemMessage"].startswith("[ivy-noop]")
        assert "superpowers:brainstorming" in out["systemMessage"]
        assert not out["_flag"].exists()
        assert not out["_signals"].exists()


class TestTypedNameRegistration:
    def _entries(self) -> list[tuple[str, str]]:
        data = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text())
        return [
            (group.get("matcher", ""), hook["command"])
            for group in data["hooks"].get("UserPromptExpansion", [])
            for hook in group["hooks"]
            if "record/skill-invocation.py" in hook["command"]
        ]

    def test_the_hook_is_registered_on_user_prompt_expansion(self):
        entries = self._entries()
        assert len(entries) == 1, entries
        _matcher, command = entries[0]
        assert command.endswith("--event UserPromptExpansion")

    @pytest.mark.parametrize(
        "argv, event",
        [
            (["--event", "UserPromptExpansion"], "UserPromptExpansion"),
            (["--event=UserPromptExpansion"], "UserPromptExpansion"),
            ([], "PostToolUse"),
            (["--event", "Bogus"], "PostToolUse"),
        ],
    )
    def test_the_outcome_record_names_the_registered_event(
        self, tmp_path: Path, argv: list[str], event: str
    ):
        # The crash guard and the outcome record take the event from argv
        # before argparse runs; the record's rows show which one it took.
        session_id = "skill-event-argv"
        env = {k: v for k, v in os.environ.items() if k != "IVY_SESSION_ID"}
        env.update(
            {
                "IVY_OBSERVABILITY_DIR": str(tmp_path / "obs"),
                "TMPDIR": str(tmp_path),
            }
        )
        subprocess.run(
            [sys.executable, str(SCRIPT), *argv],
            input=json.dumps(_typed_payload("superpowers:brainstorming", session_id)),
            capture_output=True,
            text=True,
            timeout=20,
            cwd=str(tmp_path),
            env=env,
        )
        record = tmp_path / "obs" / "sessions" / session_id / "hook-outcomes.jsonl"
        rows = [json.loads(line) for line in record.read_text().splitlines()]
        assert rows and {row["event"] for row in rows} == {event}, rows

    def test_its_matcher_takes_this_plugins_names_only(self):
        (matcher, _command), = self._entries()
        assert re.search(matcher, "panther-ivy-plugin:reference-drift")
        assert not re.search(matcher, "superpowers:brainstorming")
        assert not re.search(matcher, "other:panther-ivy-plugin:x")


# ---------------------------------------------------------------------------
# 4. Activity flag is set for any plugin skill, not set for non-plugin skills
# ---------------------------------------------------------------------------


class TestActivityFlagOnSkillInvocation:
    # Each payload names the session, as the runtime's always does: the flag
    # is keyed by the payload's session alone, so an id from `IVY_SESSION_ID`
    # alone would touch nothing (hook-review ticket 46).

    def test_flag_set_for_plugin_skill(self, run_hook, tmp_path):
        """Any panther-ivy-plugin:* skill flips the session-activity flag."""
        import os
        session_id = "test-skill-flag-99"
        flag_path = tmp_path / "observability" / "sessions" / session_id / "session-activity"
        env = {
            "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT),
            "IVY_SESSION_ID": session_id,
            "TMPDIR": str(tmp_path),
        }
        run_hook(
            SCRIPT,
            {
                "session_id": session_id,
                "tool_name": "Skill",
                "tool_input": {"skill": "panther-ivy-plugin:ivy-syntax"},
            },
            env=env,
            cwd=tmp_path,
        )
        assert flag_path.exists(), "Activity flag should be set for any panther-ivy-plugin skill"

    def test_flag_not_set_for_non_plugin_skill(self, run_hook, tmp_path):
        """Non-plugin skills must NOT flip the session-activity flag."""
        session_id = "test-skill-flag-98"
        flag_path = tmp_path / "observability" / "sessions" / session_id / "session-activity"
        env = {
            "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT),
            "IVY_SESSION_ID": session_id,
            "TMPDIR": str(tmp_path),
        }
        run_hook(
            SCRIPT,
            {
                "session_id": session_id,
                "tool_name": "Skill",
                "tool_input": {"skill": "superpowers:brainstorming"},
            },
            env=env,
            cwd=tmp_path,
        )
        assert not flag_path.exists(), "Activity flag must NOT be set for non-plugin skill"

    def test_flag_set_for_knowledge_skill(self, run_hook, tmp_path):
        """Knowledge-only skills (ivy-syntax, methodology, etc.) also flip the flag."""
        session_id = "test-skill-flag-97"
        flag_path = tmp_path / "observability" / "sessions" / session_id / "session-activity"
        env = {
            "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT),
            "IVY_SESSION_ID": session_id,
            "TMPDIR": str(tmp_path),
        }
        run_hook(
            SCRIPT,
            {
                "session_id": session_id,
                "tool_name": "Skill",
                "tool_input": {"skill": "panther-ivy-plugin:methodology"},
            },
            env=env,
            cwd=tmp_path,
        )
        assert flag_path.exists(), "Activity flag should be set even for knowledge-only plugin skills"
