"""Behaviour of ``pretooluse/block-direct-ivy.py``: a tool name counts only in COMMAND position.

Hook-review ticket 30, site 11. The hook matched ``\\b(?:ivy_check|ivyc|ivy_show|ivy_to_cpp)\\b``
anywhere in the Bash command string, so any text that merely NAMED a tool fired it. Ticket 14
measured it on the outcome record: ``echo "the word ivy_check appears here only as quoted text"``
ended ``context`` and put the ~0.7 KB suggestion table in front of the model, telling it that it
had run a CLI it had not run; a Python heredoc that only wrote the word into a Markdown file did
the same. The suggestion is now reserved for a word the shell would actually execute.

The never-denies claim is asserted on every path, because until this file nothing did: the hook
is advisory by design (``iron-laws.md``), and a deny from it would block a legitimate command.
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "hooks" / "scripts" / "pretooluse" / "block-direct-ivy.py"

# The runtime always sends one; a payload without it draws the outcome record's
# "not written" WARN in front of the line these cases pin (hook-review ticket 44).
SESSION_ID = "block-direct-ivy-test"

_HEREDOC = (
    "python3 - <<'EOF'\n"
    "from pathlib import Path\n"
    "Path('notes.md').write_text('ivy_check is the CLI; prefer ivy_verify')\n"
    "ivy_check appears at the start of this body line too\n"
    "EOF"
)

POSITIVES = [
    ("ivy_check x.ivy", "ivy_check"),
    ("cd a && ivyc x.ivy", "ivyc"),
    ("FOO=1 ivy_show x.ivy", "ivy_show"),
    ("/usr/local/bin/ivy_to_cpp x", "ivy_to_cpp"),
    ("true; ivy_check x.ivy", "ivy_check"),
    ("false || ivy_check x.ivy", "ivy_check"),
    ("cat x.ivy | ivy_check", "ivy_check"),
    ("out=$(ivy_check x.ivy)", "ivy_check"),
    ('echo "result: $(ivy_check x.ivy)"', "ivy_check"),
    ("sudo ivyc target=test x.ivy", "ivyc"),
    ("timeout 60 ivy_check x.ivy", "ivy_check"),
    ("if true; then ivy_show x.ivy; fi", "ivy_show"),
]

NEGATIVES = [
    'echo "the word ivy_check appears here only as quoted text, nothing is invoked"',
    "grep ivy_check file.py",
    "cat notes/ivy_check.md",
    _HEREDOC,
    "my_ivy_checker foo.ivy",
    "ls -la  # ivy_check is not run by a comment",
    "git commit -m 'drop the ivyc wrapper'",
]


def _context(envelope: dict) -> str:
    return (envelope.get("hookSpecificOutput") or {}).get("additionalContext", "") or ""


def _assert_never_denies(envelope: dict) -> None:
    hook_output = envelope.get("hookSpecificOutput") or {}
    assert "permissionDecision" not in hook_output, envelope
    assert "permissionDecisionReason" not in hook_output, envelope


@pytest.mark.parametrize("command,tool", POSITIVES)
def test_a_tool_in_command_position_draws_the_suggestion(run_hook, command, tool):
    envelope = run_hook(
        SCRIPT,
        {
            "session_id": SESSION_ID,
            "tool_name": "Bash",
            "tool_input": {"command": command},
        },
    )
    assert envelope["systemMessage"].startswith(f"[ivy-block] direct CLI call detected: {tool}")
    assert "ivy_verify" in _context(envelope)
    _assert_never_denies(envelope)


@pytest.mark.parametrize("command", NEGATIVES)
def test_a_tool_merely_named_draws_nothing(run_hook, command):
    envelope = run_hook(
        SCRIPT,
        {
            "session_id": SESSION_ID,
            "tool_name": "Bash",
            "tool_input": {"command": command},
        },
    )
    assert envelope["systemMessage"].startswith("[ivy-noop]"), envelope
    assert _context(envelope) == ""
    _assert_never_denies(envelope)


@pytest.mark.parametrize(
    "payload",
    [
        {"session_id": SESSION_ID, "tool_name": "Bash"},
        {"session_id": SESSION_ID, "tool_input": {"command": ""}},
    ],
)
def test_no_command_never_denies_either(run_hook, payload):
    envelope = run_hook(SCRIPT, payload)
    assert envelope["systemMessage"].startswith("[ivy-noop]")
    _assert_never_denies(envelope)


# Ivy's ten programs, as its ``pyproject.toml`` declares them (``[project.scripts]``).
_IVY_PROGRAMS = (
    "ivy",
    "ivy_check",
    "ivy_to_cpp",
    "ivy_show",
    "ivy_ev_viewer",
    "ivyc",
    "ivy_to_md",
    "ivy_libs",
    "ivy_shell",
    "ivy_launch",
)

# The suggestion the hook shows the model, byte for byte as it read before the table
# became the one list of programs. Rendering it from the table must not change it.
_SUGGESTION_TEXT = (
    "**Detected direct Ivy CLI invocation.** Consider using ivy-tools MCP tools instead:\n\n"
    "| CLI Tool     | Recommended MCP Tool |\n"
    "|--------------|----------------------|\n"
    "| `ivy_check`  | `ivy_verify`         |\n"
    "| `ivyc`       | `ivy_compile`        |\n"
    "| `ivy_show`   | `ivy_model_info`     |\n"
    "| `ivy_to_cpp` | `ivy_compile`        |\n\n"
    "**Benefits of MCP tools:**\n"
    "- Structured JSON output\n"
    "- Semantic model integration\n"
    "- Workflow state tracking\n"
    "- Better error handling and recovery"
)


def _load_hook(source: str | None = None):
    """Load the hook as a module, from its file or from ``source`` in its place."""
    spec = importlib.util.spec_from_file_location("block_direct_ivy_under_test", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    if source is None:
        spec.loader.exec_module(module)
    else:
        exec(compile(source, str(SCRIPT), "exec"), module.__dict__)
    return module


def _run_main(hook, monkeypatch, capsys, command: str) -> tuple[dict, list[str]]:
    """Run a loaded hook's ``main`` on one Bash command.

    Returns:
        The envelope it printed, and the details it gave the outcome record.
    """
    details: list[str] = []
    payload = {
        "session_id": SESSION_ID,
        "tool_name": "Bash",
        "tool_input": {"command": command},
    }
    monkeypatch.setattr(hook, "read_stdin", lambda: payload)
    monkeypatch.setattr(hook, "set_outcome_detail", details.append)
    hook.main()
    return json.loads(capsys.readouterr().out), details


@pytest.mark.parametrize("program", _IVY_PROGRAMS)
def test_the_programs_it_names_are_the_suggestions_rows(monkeypatch, capsys, program):
    """A program, run or merely named, counts only when the suggestion has its row."""
    hook = _load_hook()
    replaced = program in re.findall(r"^\| `(\w+)`", _SUGGESTION_TEXT, re.MULTILINE)

    assert hook.direct_ivy_call(f"{program} x.ivy") == (program if replaced else None)

    envelope, details = _run_main(hook, monkeypatch, capsys, f'echo "{program}"')
    assert "no direct Ivy CLI call detected" in envelope["systemMessage"]
    assert details == (
        [f"{program} named but not in command position"] if replaced else []
    )

    # One longer name for each side, so that each end of the name is checked alone.
    for longer in (f"my_{program}", f"{program}_wrapper"):
        envelope, details = _run_main(hook, monkeypatch, capsys, f'echo "{longer}"')
        assert "no direct Ivy CLI call detected" in envelope["systemMessage"]
        assert details == [], longer


def test_a_program_added_to_the_table_is_detected_and_named(monkeypatch, capsys):
    source = SCRIPT.read_text(encoding="utf-8")
    row = '    "ivy_to_cpp": "ivy_compile",\n'
    assert source.count(row) == 1, "the table's last row is not where this test inserts"
    hook = _load_hook(source.replace(row, row + '    "ivy_to_md": "ivy_model_info",\n'))

    envelope, details = _run_main(hook, monkeypatch, capsys, "cd a && ivy_to_md x.ivy")
    assert details == ["ivy_to_md in command position"]
    assert "| `ivy_to_md`  | `ivy_model_info`     |" in _context(envelope)

    _envelope, details = _run_main(hook, monkeypatch, capsys, 'echo "ivy_to_md"')
    assert details == ["ivy_to_md named but not in command position"]


# A PreToolUse payload in its recorded shape: the hook-payload recordings carry
# tool_name and tool_input at the top level, and every Bash call in this
# repository's session transcripts carries a description beside its command.
# Values are neutral.
@pytest.mark.parametrize("program", ["ivy_check", "ivyc", "ivy_show", "ivy_to_cpp"])
def test_the_suggestion_the_model_sees_is_unchanged(run_hook, program):
    envelope = run_hook(
        SCRIPT,
        {
            "session_id": SESSION_ID,
            "tool_name": "Bash",
            "tool_input": {
                "command": f"{program} x.ivy",
                "description": "Run a program",
            },
        },
    )
    assert envelope["systemMessage"].startswith(
        f"[ivy-block] direct CLI call detected: {program}"
    )
    assert _context(envelope) == _SUGGESTION_TEXT
    _assert_never_denies(envelope)
