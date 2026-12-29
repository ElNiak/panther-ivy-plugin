"""Tests for the tree check — hook-review map #11 ticket 10, the safety gate.

Written RED on 2026-09-21 before ``lib/hook_utils/tree_check.py``, the PostToolUse script and
the SessionStart extension existed. Ticket 09's rulings are the contract:

* findings are import failures and ``pyflakes`` undefined names ONLY (style is not "broken");
* the user AND the model are told; every script always exits 0 (a crashed gate fails open);
* ``pyflakes`` is hard-required — its absence is itself a ``BROKEN`` finding;
* the SessionStart checker imports ``lib.hook_utils`` lazily and still reports when lib is broken;
* the PostToolUse check fires on Write/Edit/NotebookEdit under ``hooks/`` and on a Bash command
  naming ``hooks/``, and is a noop otherwise.

Fixture trees are built under ``tmp_path`` with a stub ``lib.hook_utils`` so a registered script
can import; the real ``lib`` is what the in-process check resolves when it is already loaded, and
that is fine — the missing-name case is an ``ImportError`` from either.
"""

from __future__ import annotations

import importlib.util
import io
import json
import re
import shutil
import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

from tests._module_table import drop_modules

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
HOOK_SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
SESSION_START_SCRIPT = HOOK_SCRIPTS / "session" / "start" / "check-hook-paths.py"
POSTTOOLUSE_SCRIPT = HOOK_SCRIPTS / "posttooluse" / "lint" / "tree-check.py"

# The runtime always sends one; a payload without it draws the outcome record's
# "not written" WARN ahead of the line these cases pin (hook-review ticket 44).
SESSION_ID = "tree-check-test"

_TOKEN = "${CLAUDE_PLUGIN_ROOT}/"
_START = f'bash -p "{_TOKEN}scripts/start-python.sh"'

_STUB_LIB = textwrap.dedent(
    '''
    """Stub of lib.hook_utils for a fixture plugin tree: just enough for a script to import."""
    import json
    import sys


    def has_emitted():
        return False


    def push_warning(message):
        return None


    def read_stdin():
        return {}


    def emit_hook_output(event_name, system_message=None, additional_context=None):
        payload = {"hookSpecificOutput": {"hookEventName": event_name}}
        if additional_context:
            payload["hookSpecificOutput"]["additionalContext"] = additional_context
        if system_message:
            payload["systemMessage"] = system_message
        sys.stdout.write(json.dumps(payload))


    def emit_noop(event_name, reason):
        emit_hook_output(event_name, system_message=f"[ivy-noop] {reason}")


    def run_hook_main(event, main):
        rc = main()
        sys.exit(rc if isinstance(rc, int) else 0)
    '''
)

_SCRIPT_HEAD = textwrap.dedent(
    '''
    #!/usr/bin/env python3
    """Fixture hook."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    '''
).lstrip()

_SCRIPT_CLEAN = _SCRIPT_HEAD + textwrap.dedent(
    '''
    from lib.hook_utils import emit_noop, run_hook_main  # noqa: E402


    def main() -> None:
        emit_noop("SessionStart", "fixture ok")


    if __name__ == "__main__":
        run_hook_main("SessionStart", main)
    '''
)

_SCRIPT_UNDEFINED_NAME = _SCRIPT_HEAD + textwrap.dedent(
    '''
    from lib.hook_utils import emit_noop, run_hook_main  # noqa: E402


    def main() -> None:
        emit_noop("SessionStart", ghost_reason)


    if __name__ == "__main__":
        run_hook_main("SessionStart", main)
    '''
)

_SCRIPT_MISSING_LIB_NAME = _SCRIPT_HEAD + textwrap.dedent(
    '''
    from lib.hook_utils import emit_noop, ghost_symbol, run_hook_main  # noqa: E402


    def main() -> None:
        emit_noop("SessionStart", ghost_symbol())


    if __name__ == "__main__":
        run_hook_main("SessionStart", main)
    '''
)

_SCRIPT_SYNTAX_ERROR = _SCRIPT_HEAD + "def main(:\n    return 1\n"

_SCRIPT_UNUSED_IMPORT = _SCRIPT_HEAD + textwrap.dedent(
    '''
    import os  # noqa: F401 - deliberately unused: style is not "broken"
    from lib.hook_utils import emit_noop, run_hook_main  # noqa: E402


    def main() -> None:
        emit_noop("SessionStart", "fixture ok")


    if __name__ == "__main__":
        run_hook_main("SessionStart", main)
    '''
)


@pytest.fixture(autouse=True)
def _patch_sys_path():
    """Import the real ``lib`` from hooks/scripts, and forget it between tests.

    The ``lib`` loaded before the test is put back, because other test files hold
    names they took from it when they were collected. ``posttooluse`` and ``render``
    go with it both times: the check of the live tree imports them, and they hold
    names of the ``lib`` they were loaded with.
    """
    packages = ("lib", "posttooluse", "render")
    sys.path.insert(0, str(HOOK_SCRIPTS))
    loaded = drop_modules(*packages)
    yield
    sys.path.remove(str(HOOK_SCRIPTS))
    drop_modules(*packages)
    sys.modules.update(loaded)


def _fake_plugin(root: Path, scripts: dict[str, str], *, lib_body: str = _STUB_LIB,
                 manifest: str | None = None) -> Path:
    """Build a minimal plugin tree: hooks.json, a stub lib, and the given scripts under probe/."""
    scripts_dir = root / "hooks" / "scripts"
    (scripts_dir / "lib" / "hook_utils").mkdir(parents=True)
    (scripts_dir / "lib" / "__init__.py").write_text("")
    (scripts_dir / "lib" / "hook_utils" / "__init__.py").write_text(lib_body)
    (scripts_dir / "probe").mkdir()
    entries = []
    for name, body in scripts.items():
        (scripts_dir / "probe" / name).write_text(body)
        entries.append({"hooks": [{
            "type": "command",
            "command": f"python3 {_TOKEN}hooks/scripts/probe/{name}",
            "timeout": 5,
        }]})
    text = manifest if manifest is not None else json.dumps({"hooks": {"SessionStart": entries}})
    (root / "hooks" / "hooks.json").write_text(text)
    return root


def _kinds(report) -> list[str]:
    return sorted(f.kind for f in report.findings)


# --------------------------------------------------------------------------- check_tree


def test_clean_fixture_is_ok(tmp_path: Path):
    from lib.hook_utils.tree_check import check_tree

    root = _fake_plugin(tmp_path / "plugin", {"clean.py": _SCRIPT_CLEAN})
    report = check_tree(root)
    assert report.ok, report.findings
    assert report.findings == []
    assert report.scripts_checked == 1
    assert report.files_flaked >= 3  # clean.py + lib/__init__.py + lib/hook_utils/__init__.py
    assert report.skipped_reason is None
    assert report.elapsed_s >= 0.0


def test_undefined_name_in_function_body_is_a_finding_with_the_line(tmp_path: Path):
    from lib.hook_utils.tree_check import check_tree

    root = _fake_plugin(tmp_path / "plugin", {"ghost.py": _SCRIPT_UNDEFINED_NAME})
    report = check_tree(root)
    assert not report.ok
    assert _kinds(report) == ["undefined_name"]
    finding = report.findings[0]
    assert finding.script_rel == "hooks/scripts/probe/ghost.py"
    assert "ghost_reason" in finding.detail
    assert isinstance(finding.line, int) and finding.line > 0


def test_missing_library_name_is_an_import_error(tmp_path: Path):
    from lib.hook_utils.tree_check import check_tree

    root = _fake_plugin(tmp_path / "plugin", {"needs.py": _SCRIPT_MISSING_LIB_NAME})
    report = check_tree(root)
    assert not report.ok
    assert "import_error" in _kinds(report)
    finding = next(f for f in report.findings if f.kind == "import_error")
    assert finding.script_rel == "hooks/scripts/probe/needs.py"
    assert "ghost_symbol" in finding.detail


def test_syntax_error_is_a_finding(tmp_path: Path):
    from lib.hook_utils.tree_check import check_tree

    root = _fake_plugin(tmp_path / "plugin", {"broken.py": _SCRIPT_SYNTAX_ERROR})
    report = check_tree(root)
    assert not report.ok
    assert "syntax_error" in _kinds(report)
    assert all(f.script_rel == "hooks/scripts/probe/broken.py" for f in report.findings)


def test_unparseable_manifest_is_a_manifest_error(tmp_path: Path):
    from lib.hook_utils.tree_check import check_tree

    root = _fake_plugin(tmp_path / "plugin", {"clean.py": _SCRIPT_CLEAN},
                        manifest="{ this is not json")
    report = check_tree(root)
    assert not report.ok
    assert _kinds(report) == ["manifest_error"]


def test_missing_registered_script_is_a_missing_path(tmp_path: Path):
    from lib.hook_utils.tree_check import check_tree

    root = _fake_plugin(tmp_path / "plugin", {"clean.py": _SCRIPT_CLEAN})
    (root / "hooks" / "scripts" / "probe" / "clean.py").unlink()
    report = check_tree(root)
    assert not report.ok
    assert "missing_path" in _kinds(report)


def test_pyflakes_absent_is_broken_not_silent(tmp_path: Path, monkeypatch):
    from lib.hook_utils.tree_check import check_tree

    root = _fake_plugin(tmp_path / "plugin", {"clean.py": _SCRIPT_CLEAN})
    for name in ("pyflakes", "pyflakes.checker", "pyflakes.messages"):
        monkeypatch.setitem(sys.modules, name, None)
    report = check_tree(root)
    assert not report.ok
    assert "pyflakes_missing" in _kinds(report)


def test_zero_budget_skips_and_says_so(tmp_path: Path):
    from lib.hook_utils.tree_check import check_tree, one_line

    root = _fake_plugin(tmp_path / "plugin", {"clean.py": _SCRIPT_CLEAN})
    report = check_tree(root, budget_s=0.0)
    assert report.skipped_reason
    assert "skipped" in one_line(report)


def test_unused_import_alone_is_not_broken(tmp_path: Path):
    from lib.hook_utils.tree_check import check_tree

    root = _fake_plugin(tmp_path / "plugin", {"tidy.py": _SCRIPT_UNUSED_IMPORT})
    report = check_tree(root)
    assert report.ok, report.findings


def test_one_line_and_for_model_name_the_script_and_the_consequence(tmp_path: Path):
    from lib.hook_utils.tree_check import check_tree, for_model, one_line

    root = _fake_plugin(tmp_path / "plugin", {"ghost.py": _SCRIPT_UNDEFINED_NAME})
    report = check_tree(root)
    line = one_line(report)
    assert line.startswith("[ivy-tree] BROKEN (1)")
    assert "hooks/scripts/probe/ghost.py" in line and "ghost_reason" in line
    context = for_model(report)
    assert "hooks/scripts/probe/ghost.py" in context
    assert "fail open" in context
    edited = for_model(report, edited="hooks/scripts/lib/hook_utils/session.py")
    assert "repair" in edited.lower()


def test_extract_script_paths_moved_into_the_library():
    from lib.hook_utils.tree_check import extract_script_paths

    manifest = {"hooks": {"SessionStart": [{"hooks": [
        {"type": "command", "command": f"python3 {_TOKEN}hooks/scripts/a.py", "timeout": 5},
        {"type": "command", "command": "bash /elsewhere/b.sh", "timeout": 5},
    ]}]}}
    assert extract_script_paths(manifest) == ["hooks/scripts/a.py"]


#: A budget no machine reaches. The live tree is checked for what it contains, never for how
#: fast the check runs: on a loaded machine the real check takes longer than the hooks' budget,
#: and a test that timed it would fail for what else the machine was doing. The budget
#: itself is pinned on fixture trees (``test_zero_budget_skips_and_says_so``).
_UNBOUNDED_BUDGET_S = 600.0


def test_the_live_tree_is_clean():
    """The real plugin passes its own check: every registered script imports, nothing undefined."""
    from lib.hook_utils.tree_check import check_tree

    report = check_tree(PLUGIN_ROOT, budget_s=_UNBOUNDED_BUDGET_S)
    # A run cut short with nothing found yet is still ``ok``; only a finished run proves clean.
    assert report.skipped_reason is None, report.skipped_reason
    assert report.ok, [(f.script_rel, f.kind, f.detail) for f in report.findings]
    assert report.scripts_checked >= 30


# --------------------------------------------------------------- SessionStart script (site 2)


def test_session_start_clean_tree_reports_counts_in_the_noop_line(run_hook, tmp_path: Path):
    root = _fake_plugin(tmp_path / "plugin", {"clean.py": _SCRIPT_CLEAN})
    out = run_hook(
        SESSION_START_SCRIPT,
        {"session_id": SESSION_ID},
        env={"CLAUDE_PLUGIN_ROOT": str(root)},
    )
    message = out.get("systemMessage", "")
    assert message.startswith("[ivy-noop]")
    assert "verified" in message
    assert "scripts import" in message
    assert "0 undefined names" in message
    assert message.endswith(
        "all 1 hooks.json command paths verified; 1 scripts import; 0 undefined names"
    ), message


def test_session_start_broken_tree_tells_user_and_model(run_hook, tmp_path: Path):
    root = _fake_plugin(tmp_path / "plugin", {"ghost.py": _SCRIPT_UNDEFINED_NAME})
    out = run_hook(
        SESSION_START_SCRIPT,
        {"session_id": SESSION_ID},
        env={"CLAUDE_PLUGIN_ROOT": str(root)},
    )
    assert out["systemMessage"].startswith("[ivy-tree] BROKEN")
    assert "ghost.py" in out["systemMessage"]
    context = out["hookSpecificOutput"]["additionalContext"]
    assert "hooks/scripts/probe/ghost.py" in context
    assert "fail open" in context


def test_session_start_reports_a_broken_lib_with_the_stdlib(run_hook, tmp_path: Path):
    """A copy of the real script runs against a lib that raises on import: no lib, still a report."""
    root = _fake_plugin(
        tmp_path / "plugin", {"clean.py": _SCRIPT_CLEAN},
        lib_body='raise RuntimeError("stub lib is broken on purpose")\n',
    )
    target = root / "hooks" / "scripts" / "session" / "start" / "check-hook-paths.py"
    target.parent.mkdir(parents=True)
    shutil.copy(SESSION_START_SCRIPT, target)
    out = run_hook(target, {}, env={"CLAUDE_PLUGIN_ROOT": str(root)})
    assert "[ivy-tree] BROKEN" in out["systemMessage"]
    assert "lib/hook_utils" in out["systemMessage"]
    assert out["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    assert "stub lib is broken" in out["hookSpecificOutput"]["additionalContext"]


# ---------------------------------------------------------------- PostToolUse script (site 3)


def _ran_check(out: dict) -> bool:
    message = out.get("systemMessage", "")
    return message.startswith("[ivy-tree]") or "tree check" in message


@pytest.mark.parametrize(
    "payload_for",
    [
        lambda root: {
            "session_id": SESSION_ID,
            "tool_name": "Write",
            "tool_input": {"file_path": str(root / "hooks/scripts/probe/clean.py")},
        },
        lambda root: {
            "session_id": SESSION_ID,
            "tool_name": "Edit",
            "tool_input": {"file_path": str(root / "hooks/hooks.json")},
        },
        lambda root: {
            "session_id": SESSION_ID,
            "tool_name": "NotebookEdit",
            "tool_input": {"notebook_path": str(root / "hooks/scripts/probe/x.ipynb")},
        },
        lambda root: {
            "session_id": SESSION_ID,
            "tool_name": "Bash",
            "tool_input": {
                "command": "sed -i '' 's/a/b/' hooks/scripts/probe/clean.py"
            },
        },
    ],
    ids=[
        "write-under-hooks",
        "edit-manifest",
        "notebook-under-hooks",
        "bash-naming-hooks",
    ],
)
def test_posttooluse_runs_the_check_for_hook_edits(run_hook, tmp_path: Path, payload_for):
    root = _fake_plugin(tmp_path / "plugin", {"clean.py": _SCRIPT_CLEAN})
    out = run_hook(POSTTOOLUSE_SCRIPT, payload_for(root), env={"CLAUDE_PLUGIN_ROOT": str(root)})
    assert _ran_check(out), out


def test_posttooluse_is_a_noop_outside_the_hooks_tree(run_hook, tmp_path: Path):
    root = _fake_plugin(tmp_path / "plugin", {"clean.py": _SCRIPT_CLEAN})
    elsewhere = tmp_path / "elsewhere.py"
    elsewhere.write_text("x = 1\n")
    out = run_hook(
        POSTTOOLUSE_SCRIPT,
        {
            "session_id": SESSION_ID,
            "tool_name": "Write",
            "tool_input": {"file_path": str(elsewhere)},
        },
        env={"CLAUDE_PLUGIN_ROOT": str(root)},
    )
    assert out["systemMessage"].startswith("[ivy-noop]")
    assert "no hook file" in out["systemMessage"]
    assert not _ran_check(out)


# ------------------------------------------ ticket 44 §1: the edit is the trigger, not the cause
#
# The check re-examines the WHOLE tree and keeps no pre-edit baseline, so it cannot know that the
# call it ran after broke anything. Measured by hook-review ticket 24: a session's read-only
# ``grep -n`` naming ``hooks/`` was told "Your edit to ... left the hooks tree broken. Repair it"
# about a peer's in-flight break. Only a broken script that IS the edited file is said to be it;
# any other may predate the call, follow from it, or be another session's edit.

_NOT_PROVEN = "may predate this call"


def test_for_model_says_so_when_the_broken_script_is_the_edited_file(tmp_path: Path):
    from lib.hook_utils.tree_check import check_tree, for_model

    root = _fake_plugin(tmp_path / "plugin", {"ghost.py": _SCRIPT_UNDEFINED_NAME})
    context = for_model(check_tree(root), edited="hooks/scripts/probe/ghost.py")
    assert "after your edit to hooks/scripts/probe/ghost.py" in context
    assert "The file this call edited is broken; repair it before continuing:" in context
    assert "- hooks/scripts/probe/ghost.py: undefined name 'ghost_reason'" in context
    assert _NOT_PROVEN not in context
    assert "fail open" in context


def test_for_model_never_blames_the_edit_for_a_script_it_did_not_touch(tmp_path: Path):
    from lib.hook_utils.tree_check import check_tree, for_model

    root = _fake_plugin(tmp_path / "plugin",
                        {"ghost.py": _SCRIPT_UNDEFINED_NAME, "clean.py": _SCRIPT_CLEAN})
    context = for_model(check_tree(root), edited="hooks/scripts/probe/clean.py")
    assert "Your edit to" not in context and "left the hooks tree broken" not in context
    assert "after your edit to hooks/scripts/probe/clean.py" in context
    assert "the trigger, not a proven cause" in context
    assert "The file this call edited is broken" not in context
    assert _NOT_PROVEN in context
    assert "another session's in-flight edit" in context
    assert "Repair only a file this session changed" in context
    assert "tell the user and do not edit it" in context
    assert "fail open" in context


def test_for_model_names_a_bash_command_as_the_trigger_only(tmp_path: Path):
    from lib.hook_utils.tree_check import check_tree, for_model

    root = _fake_plugin(tmp_path / "plugin", {"ghost.py": _SCRIPT_UNDEFINED_NAME})
    command = "`grep -c \"def \" hooks/scripts/probe/ghost.py`"
    context = for_model(check_tree(root), edited=command)
    assert f"after {command}" in context
    assert "your edit to" not in context.lower()
    assert "The file this call edited" not in context
    assert _NOT_PROVEN in context


def test_for_model_without_an_edit_keeps_the_session_start_wording(tmp_path: Path):
    from lib.hook_utils.tree_check import check_tree, for_model

    root = _fake_plugin(tmp_path / "plugin", {"ghost.py": _SCRIPT_UNDEFINED_NAME})
    context = for_model(check_tree(root))
    assert context.startswith("These hook scripts do not load:\n- hooks/scripts/probe/ghost.py")
    assert _NOT_PROVEN not in context and "trigger" not in context


def test_posttooluse_says_so_when_the_edited_file_is_the_broken_one(run_hook, tmp_path: Path):
    root = _fake_plugin(tmp_path / "plugin", {"ghost.py": _SCRIPT_UNDEFINED_NAME})
    edited = root / "hooks/scripts/probe/ghost.py"
    out = run_hook(
        POSTTOOLUSE_SCRIPT,
        {
            "session_id": SESSION_ID,
            "tool_name": "Edit",
            "tool_input": {"file_path": str(edited)},
        },
        env={"CLAUDE_PLUGIN_ROOT": str(root)},
    )
    message = out["systemMessage"]
    assert message.startswith(
        "[ivy-tree] 1 script(s) broken after your edit to hooks/scripts/probe/ghost.py: "
    )
    assert "-- hooks/scripts/probe/ghost.py is the file this call edited" in message
    assert _NOT_PROVEN not in message
    context = out["hookSpecificOutput"]["additionalContext"]
    assert "The file this call edited is broken; repair it" in context
    assert "hooks/scripts/probe/ghost.py" in context


def test_posttooluse_does_not_blame_the_edit_for_another_file(run_hook, tmp_path: Path):
    root = _fake_plugin(tmp_path / "plugin",
                        {"ghost.py": _SCRIPT_UNDEFINED_NAME, "clean.py": _SCRIPT_CLEAN})
    edited = root / "hooks/scripts/probe/clean.py"
    out = run_hook(
        POSTTOOLUSE_SCRIPT,
        {
            "session_id": SESSION_ID,
            "tool_name": "Edit",
            "tool_input": {"file_path": str(edited)},
        },
        env={"CLAUDE_PLUGIN_ROOT": str(root)},
    )
    message = out["systemMessage"]
    assert "your edit to hooks/scripts/probe/clean.py leaves" not in message
    assert message.startswith(
        "[ivy-tree] 1 script(s) broken after your edit to hooks/scripts/probe/clean.py: "
        "hooks/scripts/probe/ghost.py"
    )
    assert "none is the file this call edited" in message
    assert _NOT_PROVEN in message
    context = out["hookSpecificOutput"]["additionalContext"]
    assert _NOT_PROVEN in context
    assert "do not edit it" in context


def test_posttooluse_on_a_read_only_bash_command_claims_no_edit(run_hook, tmp_path: Path):
    """Ticket 24's measured case: a read-only command naming ``hooks/`` over a peer's break."""
    root = _fake_plugin(tmp_path / "plugin", {"ghost.py": _SCRIPT_UNDEFINED_NAME})
    out = run_hook(
        POSTTOOLUSE_SCRIPT,
        {
            "session_id": SESSION_ID,
            "tool_name": "Bash",
            "tool_input": {"command": "grep -n main hooks/scripts/probe/ghost.py"},
        },
        env={"CLAUDE_PLUGIN_ROOT": str(root)},
    )
    message = out["systemMessage"]
    assert message.startswith(
        "[ivy-tree] 1 script(s) broken after `grep -n main hooks/scripts/probe/ghost.py`: "
    )
    assert "your edit" not in message
    assert _NOT_PROVEN in message
    context = out["hookSpecificOutput"]["additionalContext"]
    assert "your edit to" not in context.lower()
    assert "The file this call edited" not in context
    assert _NOT_PROVEN in context


# ------------------------------------------------------------------- registration and docs


def test_manifest_registers_the_posttooluse_check_on_edits_and_bash():
    manifest = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text())
    groups = [
        g for g in manifest["hooks"]["PostToolUse"]
        if any("posttooluse/lint/tree-check.py" in h.get("command", "") for h in g.get("hooks", []))
    ]
    assert len(groups) == 1, "tree-check.py must be registered exactly once under PostToolUse"
    matcher = groups[0]["matcher"]
    for tool in ("Write", "Edit", "Bash", "NotebookEdit"):
        assert tool in matcher, matcher


def test_marker_table_documents_ivy_tree():
    text = (PLUGIN_ROOT / ".claude" / "rules" / "output-style.md").read_text()
    assert "[ivy-tree]" in text


# ------------------------------------------------- ticket 32 site 9: argv, not whitespace


class TestScriptPathsAreParsedAsArgv:
    """A registered path with a space in it was silently truncated.

    ``extract_script_paths`` split the remainder of the command on whitespace
    and took the first word, so ``"${CLAUDE_PLUGIN_ROOT}/hooks/scripts/a b.py"``
    yielded ``hooks/scripts/a`` — a path that does not exist, reported as a
    missing script, while the real file was never imported or flaked. The
    shell that runs these commands parses them as argv; so does this now.

    What is NOT changed here is what the function counts. The review also read
    it as "counts commands rather than registrations", and that is declined:
    ``CONTEXT.md`` defines a registration as one command entry inside a
    ``hooks[]`` array, which is exactly what this yields, duplicates included.
    """

    def _paths(self, command: str):
        from lib.hook_utils.tree_check import extract_script_paths

        manifest = {
            "hooks": {
                "SessionStart": [
                    {"hooks": [{"type": "command", "command": command, "timeout": 5}]}
                ]
            }
        }
        return extract_script_paths(manifest)

    def test_a_quoted_path_with_a_space_survives(self):
        assert self._paths(f'{_START} "{_TOKEN}hooks/scripts/a b.py" --x') == [
            "hooks/scripts/a b.py"
        ]

    def test_an_ordinary_command_is_unchanged(self):
        assert self._paths(f'{_START} "{_TOKEN}hooks/scripts/a.py" --id g2') == [
            "hooks/scripts/a.py"
        ]

    def test_an_option_of_the_start_script_is_passed_over(self):
        command = f'{_START} --answer-session-start "{_TOKEN}hooks/scripts/a.py"'
        assert self._paths(command) == ["hooks/scripts/a.py"]

    def test_a_command_that_starts_its_script_itself_is_read_too(self):
        assert self._paths(f"bash {_TOKEN}hooks/scripts/a.sh") == ["hooks/scripts/a.sh"]

    def test_an_unparsable_command_falls_back_to_whitespace(self):
        """``shlex`` raises on an unbalanced quote; the old behaviour is the net."""
        start = f"{_TOKEN}scripts/start-python.sh"
        assert self._paths(f'{start} {_TOKEN}hooks/scripts/a.py "unclosed') == [
            "hooks/scripts/a.py"
        ]

    def test_a_command_not_referencing_the_plugin_root_is_skipped(self):
        assert self._paths("bash /elsewhere/b.sh") == []

    def test_the_live_manifest_extracts_the_script_of_every_command(self):
        """Each shipped command names one ``.py`` file, and that is its script."""
        from lib.hook_utils.tree_check import extract_script_paths

        manifest = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text())
        named = [
            script
            for entries in manifest["hooks"].values()
            for entry in entries
            for hook in entry["hooks"]
            for script in re.findall(r"hooks/scripts/[\w/-]+\.py", hook["command"])
        ]
        assert extract_script_paths(manifest) == named
        # 53 at the tree check's landing (hook-review 10); +2 on 2026-09-21 for
        # record/journal-stamp.py, registered on both engine-writer matchers
        # (journal map ticket 14); +1 on 2026-09-22 for record/phase-gates.py
        # on the ivy_workflow_state matcher (hook-review ticket 33); +2 on
        # 2026-09-23 for record/return-shape.py on PostToolUse:Agent and
        # PostToolUseFailure:Agent (hook-review ticket 42, the critic tally);
        # +1 on 2026-09-30 for statusline/sync.py on the ivy_workspace matcher
        # (statusline-renderer ticket 17, from 08 Q2); +2 on 2026-10-05 for
        # statusline/sync.py on UserPromptSubmit and Stop (statusline-renderer
        # ticket 53, the turn-boundary refresh of model).
        # statusline/claim.py holds two more: SessionStart, and PostToolUse on
        # the Write|Edit matcher. +1 for record/caller-check.py on PreToolUse
        # for the ivy_workflow_state matcher, the record action's caller check.
        # +1 for record/clear-held-claims.py on the ivy_workflow_state matcher
        # (the clear names held ticket claims). +2 for record/prompt-capture.py
        # on UserPromptSubmit and on PreToolUse:Agent (the prompt a model was
        # given, kept as a preserved output). +2 for record/askuserquestion.py on
        # UserPromptSubmit and SessionEnd (a dismissed question is reconstructed
        # from the transcript). +1 for record/agent-dispatch.py on SubagentStart
        # (the status bar's running specialists). +1 for record/skill-invocation.py
        # on UserPromptExpansion (a name of the plugin's the user typed). +1 for
        # record/askuserquestion.py on PreToolUse:AskUserQuestion (each question
        # call's input kept as issued). +4 for the entry promise (Workflow
        # Navigation Landing 34): prompt/orchestrator-entry.py on UserPromptSubmit,
        # pretooluse/orchestrator-entry.py on the ivy-tools and Write|Edit matchers,
        # and cleanup/orchestrator-entry.py on SessionStart. +1 for record/typed-twin.py
        # on the ivy_workflow_state matcher (Workflow Navigation Landing 39, the
        # typed twin a prose turn's classification row carries). +1 for
        # pretooluse/builder-clear-phase.py on PreToolUse for the ivy_workflow_state
        # matcher (Workflow Navigation Landing 42, a builder's completed clear held
        # until it records phase 3). +1 for pretooluse/builder-claim-g1.py on the same
        # matcher (Workflow Navigation Landing 46, a builder's work-ticket claim held
        # until the effort's G1 has voted). +1 for record/return-shape.py on
        # PostToolUse:SendMessage (the late reply of a resumed gate critic). +1 for
        # pretooluse/report-object.py on PreToolUse:SubagentHandback (a specialist's
        # report with no JSON object, refused once). +1 for record/phase-gates.py on
        # PostToolUseFailure for the ivy_workflow_state matcher (a diagnosis whose
        # write failed still owes its review).
        assert len(named) == 83


# ------------------------------------------------- one budget, and a skip the model is told

#: A session id the outcome record accepts, for the cases that read an end row back.
_RECORD_SID = "22222222-2222-4222-8222-222222222222"

_SKIP_REASON = "budget 0 s exceeded after start"


def _load_caller(script: Path):
    """Import a hook script in this process under a throwaway name, ``main`` uncalled."""
    spec = importlib.util.spec_from_file_location(
        f"_tree_caller_{script.stem.replace('-', '_')}", script
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _caller_payload(script: Path, root: Path) -> dict:
    """The stdin a caller gets: the PostToolUse one names an edit under ``hooks/``."""
    if script == POSTTOOLUSE_SCRIPT:
        return {
            "session_id": SESSION_ID,
            "tool_name": "Edit",
            "tool_input": {"file_path": str(root / "hooks/scripts/probe/clean.py")},
        }
    return {"session_id": SESSION_ID}


def _run_in_process(monkeypatch, capsys, script: Path, root: Path) -> dict:
    """Run a caller's ``main`` in this process against ``root`` and return its envelope."""
    from lib.hook_utils import io as hook_io

    hook_io._reset_emit_state()
    monkeypatch.setattr(sys, "path", sys.path[:])
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(root))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(_caller_payload(script, root))))
    module = _load_caller(script)
    assert module.main() == 0
    return json.loads(capsys.readouterr().out)


def _user_line(out: dict) -> str:
    """The user's line without the ``-> model <N> B`` marker the envelope helper appends."""
    return out["systemMessage"].split(" -> model ")[0]


def _partial_report():
    """A report the budget cut short after the check had already found a broken script."""
    from lib.hook_utils.tree_check import Finding, TreeReport

    return TreeReport(
        ok=False,
        findings=[
            Finding(
                "hooks/scripts/probe/ghost.py", "undefined_name", "undefined name 'ghost_reason'", 9
            )
        ],
        scripts_checked=1,
        skipped_reason="budget 6 s exceeded after running pyflakes",
    )


_UNFINISHED = "; check did not finish (budget 6 s exceeded after running pyflakes)"
_UNFINISHED_FOR_MODEL = (
    "The hooks tree check did not finish: budget 6 s exceeded after running pyflakes."
)


def test_the_library_holds_one_six_second_budget():
    from lib.hook_utils import tree_check

    assert tree_check.BUDGET_S == 6.0


@pytest.mark.parametrize(
    "script", [SESSION_START_SCRIPT, POSTTOOLUSE_SCRIPT], ids=["session-start", "posttooluse"]
)
def test_no_caller_keeps_a_budget_of_its_own(script: Path, monkeypatch):
    monkeypatch.setattr(sys, "path", sys.path[:])
    module = _load_caller(script)
    assert [name for name in vars(module) if "BUDGET" in name.upper()] == []


def test_check_tree_reads_the_shared_budget_when_it_runs(tmp_path: Path, monkeypatch):
    from lib.hook_utils import tree_check

    root = _fake_plugin(tmp_path / "plugin", {"clean.py": _SCRIPT_CLEAN})
    monkeypatch.setattr(tree_check, "BUDGET_S", 0.0)
    assert tree_check.check_tree(root).skipped_reason == _SKIP_REASON


def test_each_registration_leaves_four_seconds_above_the_budget():
    from lib.hook_utils.tree_check import BUDGET_S

    manifest = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text())
    timeouts: dict[str, list[int]] = {}
    for groups in manifest["hooks"].values():
        for group in groups:
            for hook in group.get("hooks", []):
                for script in ("session/start/check-hook-paths.py", "posttooluse/lint/tree-check.py"):
                    if script in hook.get("command", ""):
                        timeouts.setdefault(script, []).append(hook["timeout"])
    assert timeouts == {
        "session/start/check-hook-paths.py": [10],
        "posttooluse/lint/tree-check.py": [10],
    }
    assert BUDGET_S + 4 <= 10


@pytest.mark.parametrize(
    "script", [SESSION_START_SCRIPT, POSTTOOLUSE_SCRIPT], ids=["session-start", "posttooluse"]
)
def test_a_skipped_check_reaches_the_model(script: Path, tmp_path: Path, monkeypatch, capsys):
    from lib.hook_utils import io as hook_io
    from lib.hook_utils import tree_check

    root = _fake_plugin(tmp_path / "plugin", {"clean.py": _SCRIPT_CLEAN})
    monkeypatch.setattr(tree_check, "BUDGET_S", 0.0)
    out = _run_in_process(monkeypatch, capsys, script, root)
    assert _user_line(out).endswith(f"[ivy-tree] check skipped ({_SKIP_REASON})"), out
    assert out["hookSpecificOutput"]["additionalContext"] == (
        f"The hooks tree check did not finish: {_SKIP_REASON}."
    )
    assert hook_io._outcome_detail == f"skipped: {_SKIP_REASON}"


@pytest.mark.parametrize(
    "script", [SESSION_START_SCRIPT, POSTTOOLUSE_SCRIPT], ids=["session-start", "posttooluse"]
)
def test_a_partial_skip_tells_both_sides_the_findings_and_the_skip(
    script: Path, tmp_path: Path, monkeypatch, capsys
):
    from lib.hook_utils import io as hook_io
    from lib.hook_utils import tree_check

    root = _fake_plugin(tmp_path / "plugin", {"clean.py": _SCRIPT_CLEAN})
    monkeypatch.setattr(tree_check, "check_tree", lambda *args, **kwargs: _partial_report())
    out = _run_in_process(monkeypatch, capsys, script, root)
    assert "hooks/scripts/probe/ghost.py" in _user_line(out)
    assert _user_line(out).endswith(_UNFINISHED), out
    context = out["hookSpecificOutput"]["additionalContext"]
    assert "hooks/scripts/probe/ghost.py: undefined name 'ghost_reason' (line 9)" in context
    assert _UNFINISHED_FOR_MODEL in context
    assert hook_io._outcome_detail == (
        "BROKEN 1: ghost.py; skipped: budget 6 s exceeded after running pyflakes"
    )


def test_a_partial_skip_renders_the_findings_then_the_skip():
    from lib.hook_utils.tree_check import for_model, for_user, one_line

    report = _partial_report()
    line = one_line(report)
    assert line.startswith("[ivy-tree] BROKEN (1): hooks/scripts/probe/ghost.py")
    assert line.endswith(_UNFINISHED)
    assert for_user(report, edited="hooks/scripts/probe/ghost.py").endswith(_UNFINISHED)
    for context in (for_model(report), for_model(report, edited="hooks/scripts/probe/ghost.py")):
        assert "- hooks/scripts/probe/ghost.py: undefined name 'ghost_reason' (line 9)" in context
        assert context.index(_UNFINISHED_FOR_MODEL) < context.index("These hooks will crash")


def test_the_end_row_summary_is_shared_by_both_callers():
    from lib.hook_utils.tree_check import TreeReport, end_row_summary

    assert end_row_summary(TreeReport(ok=True, scripts_checked=3), path_count=4) == (
        "4 paths; 3 import; 0 undefined"
    )
    assert end_row_summary(TreeReport(ok=True, scripts_checked=3)) == "3 import; 0 undefined"
    assert end_row_summary(TreeReport(ok=True, skipped_reason=_SKIP_REASON)) == (
        f"skipped: {_SKIP_REASON}"
    )
    assert end_row_summary(_partial_report()) == (
        "BROKEN 1: ghost.py; skipped: budget 6 s exceeded after running pyflakes"
    )


def _posttooluse_end_row(tmp_path: Path) -> dict:
    """The one end row the PostToolUse check wrote to the outcome record."""
    path = tmp_path / "observability" / "sessions" / _RECORD_SID / "hook-outcomes.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    ends = [r for r in rows if r.get("phase") == "end"]
    assert len(ends) == 1, rows
    return ends[0]


@pytest.mark.parametrize(
    ("scripts", "edited", "detail"),
    [
        ({"ghost.py": _SCRIPT_UNDEFINED_NAME}, "ghost.py", "BROKEN 1: ghost.py"),
        ({"clean.py": _SCRIPT_CLEAN}, "clean.py", "1 import; 0 undefined"),
    ],
    ids=["broken", "clean"],
)
def test_posttooluse_records_the_check_on_its_end_row(
    run_hook, tmp_path: Path, scripts: dict, edited: str, detail: str
):
    root = _fake_plugin(tmp_path / "plugin", scripts)
    run_hook(
        POSTTOOLUSE_SCRIPT,
        {
            "session_id": _RECORD_SID,
            "tool_name": "Edit",
            "tool_input": {"file_path": str(root / "hooks/scripts/probe" / edited)},
        },
        env={"CLAUDE_PLUGIN_ROOT": str(root)},
    )
    assert _posttooluse_end_row(tmp_path).get("detail") == detail


# ------------------------------------------------ the library these tests found is put back

#: Written out again, so that a package lost from ``_patch_sys_path`` fails a test.
_LIBRARY = ("lib", "posttooluse", "render")


def _library_modules() -> dict[str, ModuleType]:
    """The loaded modules of the packages in ``_LIBRARY``, by name."""
    return {
        name: module
        for name, module in list(sys.modules.items())
        if name.split(".")[0] in _LIBRARY
    }


@pytest.fixture(scope="module")
def library_left_loaded() -> Iterator[dict[str, ModuleType]]:
    """The packages as another test file leaves them loaded.

    Module-scoped, so it is set up before ``_patch_sys_path`` drops the modules and
    torn down after that fixture put them back, which is where it checks them. It
    loads copies of its own and then puts back what it found, so it leaves nothing
    behind either. The modules it loads add to ``sys.path``, so that goes back too.
    """
    path = list(sys.path)
    found = drop_modules(*_LIBRARY)
    sys.path.insert(0, str(HOOK_SCRIPTS))
    importlib.import_module("render.summary.build")
    loaded = _library_modules()
    assert set(_LIBRARY) <= set(loaded)
    yield loaded
    after = _library_modules()
    drop_modules(*_LIBRARY)
    sys.modules.update(found)
    sys.path[:] = path
    assert after == loaded


def test_the_library_is_dropped_for_a_test_and_put_back(library_left_loaded):
    """A test meets none of the packages, and what it imports does not outlive it."""
    assert _library_modules() == {}

    importlib.import_module("render.summary.build")
    importlib.import_module("lib.gate_tally")

    fresh = _library_modules()
    for name in _LIBRARY:
        assert fresh[name] is not library_left_loaded[name]
