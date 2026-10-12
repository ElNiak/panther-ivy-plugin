#!/usr/bin/env python3
"""PreToolUse hook: warn (do not block) on direct Ivy CLI calls in Bash.

Goes through ``emit_hook_output`` so the envelope shape is correct by
construction.

The script is **advisory** — it never sets ``permissionDecision: "deny"``.
``iron-laws.md`` describes this hook as an "advisory hint" rather than an
enforcement site, so the documentation matches the script's actual behavior.

**A tool counts only in COMMAND position** (hook-review ticket 30, site 11).
The hook used to search the whole command string, so any text that merely
named a tool fired it: ticket 14 measured
``echo "the word ivy_check appears here only as quoted text"`` ending
``context`` on the outcome record, with the suggestion table telling the model
it had run a CLI it had not, and a Python heredoc that only wrote the word into
a Markdown file did the same. ``_command_words`` now reads the command the way
the shell would: quoted text, heredoc bodies, ``#`` comments and arguments are
not commands; the first word of each simple command is — after ``;``, ``&&``,
``||``, ``|``, ``&``, ``(``, ``$(``, a backtick or a newline, past leading
``NAME=value`` assignments, shell keywords such as ``then``, and the wrappers in
``_PREFIX_COMMANDS``. A path-prefixed name (``/usr/local/bin/ivyc``) matches by
basename.

It is a reader, not a shell parser, and it misses on purpose where the command
it would have to find is itself a string: ``bash -c "ivy_check x"`` and
``docker exec c ivy_check x`` draw nothing. A miss costs one advisory table; a
false fire costs a claim that a CLI ran when it did not.

It names only the programs an MCP tool replaces, the keys of
``_SUGGESTION_TABLE``. Ivy declares six more (``ivy``, ``ivy_ev_viewer``,
``ivy_to_md``, ``ivy_libs``, ``ivy_shell`` and ``ivy_launch``), left out
because no MCP tool replaces any of them.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator

from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.hook_utils import (  # noqa: E402
    emit_hook_output,
    emit_noop,
    read_stdin,
    run_hook_main,
    set_outcome_detail,
)

#: ``<<EOF``, ``<<-EOF``, ``<<'EOF'``, ``<<"EOF"``; never the ``<<<`` here-string.
_HEREDOC_RE = re.compile(r"(?<!<)<<(?!<)(-?)\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\2")
_ASSIGNMENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
#: Reserved words after which the next word is still a command name.
_KEYWORDS = frozenset({"if", "then", "else", "elif", "do", "while", "until", "!", "{", "time"})
#: Commands that run their operand as a command. Their options, durations and (for
#: ``env``) assignments are skipped; the first other word is the command they run.
_PREFIX_COMMANDS = frozenset(
    {"sudo", "env", "exec", "command", "nohup", "nice", "timeout", "xargs", "time"}
)
_PREFIX_ARG_RE = re.compile(r"-.*|[0-9][0-9.]*[smhd]?")

# The "Alt. Command" column used to name three slash commands built from the
# `nct-` prefix plus `check`, `compile` and `model-info`. None has ever existed
# -- `commands/` holds `nct-health` and `nct-iut-test` and nothing else -- and
# this table is emitted straight into the model's context, so it was three
# standing invitations to invoke a command that does not resolve. Dropped rather
# than corrected: there is no slash command for any of these four CLI tools, and
# a column that has to be filled with em-dashes invites refilling.
#
# The names are spelled without their leading slash above on purpose:
# `tests/test_name_parity.py` scans this file, comments included, and a comment
# explaining a removed name would otherwise re-trip the guard that caught it.
_SUGGESTION_TABLE = {
    "ivy_check": "ivy_verify",
    "ivyc": "ivy_compile",
    "ivy_show": "ivy_model_info",
    "ivy_to_cpp": "ivy_compile",
}

#: The programs the hook detects are the table's keys, so each is named once.
_IVY_CLI_TOOLS = frozenset(_SUGGESTION_TABLE)

#: The old whole-string match, kept only to tell the outcome record that a tool
#: was NAMED somewhere without being run -- the false-fire class site 11 removed.
_NAMED_RE = re.compile(
    r"\b(?:" + "|".join(map(re.escape, _SUGGESTION_TABLE)) + r")\b"
)

_SUGGESTION_TEXT = (
    "**Detected direct Ivy CLI invocation.** Consider using ivy-tools MCP tools instead:\n\n"
    "| CLI Tool     | Recommended MCP Tool |\n"
    "|--------------|----------------------|\n"
    + "".join(
        f"| {f'`{program}`'.ljust(12)} | {f'`{tool}`'.ljust(20)} |\n"
        for program, tool in _SUGGESTION_TABLE.items()
    )
    + "\n**Benefits of MCP tools:**\n"
    "- Structured JSON output\n"
    "- Semantic model integration\n"
    "- Workflow state tracking\n"
    "- Better error handling and recovery"
)


def _strip_heredoc_bodies(command: str) -> str:
    """Drop every heredoc body: it is data the command reads, never a command."""
    kept: list[str] = []
    pending: list[tuple[str, bool]] = []
    for line in command.split("\n"):
        if pending:
            delimiter, strip_tabs = pending[0]
            if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                pending.pop(0)
            continue
        kept.append(line)
        pending.extend(
            (m.group(3), m.group(1) == "-") for m in _HEREDOC_RE.finditer(line)
        )
    return "\n".join(kept)


class _Frame:
    """One command context: the top level, a ``$( )`` or a backtick substitution.

    A double-quoted string is a frame too (``kind == "dq"``), because a ``$( )``
    inside one is a command context again; its characters belong to the word of
    the command frame that opened it.
    """

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.word: list[str] = []
        self.quoted = False
        self.command_position = True
        self.after_prefix = False

    def end_word(self) -> Iterator[str]:
        """Close the current word; yield it when the shell would run it."""
        if not self.word and not self.quoted:
            return
        word, quoted = "".join(self.word), self.quoted
        self.word, self.quoted = [], False
        if not self.command_position:
            return
        if not quoted and _ASSIGNMENT_RE.match(word):
            return  # FOO=1 ivy_check: the command is still to come
        if self.after_prefix and _PREFIX_ARG_RE.fullmatch(word):
            return  # timeout 60 ivy_check, nice -n 10 ivyc
        if word in _KEYWORDS and not quoted:
            return
        yield word
        self.after_prefix = word in _PREFIX_COMMANDS
        self.command_position = self.after_prefix

    def separate(self, starts_command: bool) -> Iterator[str]:
        """A control operator: close the word; the next word may be a command."""
        yield from self.end_word()
        self.command_position = starts_command
        self.after_prefix = False


def _command_words(command: str) -> Iterator[str]:
    """Yield each word of ``command`` that the shell would run as a command name.

    Args:
        command: The Bash tool's ``command`` string.

    Yields:
        Command names in order of appearance, quotes removed; the words of
        quoted text, of heredoc bodies, of comments and of arguments are never
        yielded.
    """
    text = _strip_heredoc_bodies(command)
    stack = [_Frame("cmd")]
    i, n = 0, len(text)
    while i < n:
        frame, ch = stack[-1], text[i]
        if frame.kind == "dq":
            owner = stack[-2]
            if ch == "\\":
                owner.word.append(text[i + 1 : i + 2])
                i += 2
            elif ch == '"':
                stack.pop()
                i += 1
            elif text.startswith("$(", i):
                stack.append(_Frame("sub"))
                i += 2
            elif ch == "`":
                stack.append(_Frame("bq"))
                i += 1
            else:
                owner.word.append(ch)
                i += 1
            continue
        if ch == "\\":
            frame.word.append(text[i + 1 : i + 2])
            i += 2
        elif ch == "'":
            end = text.find("'", i + 1)
            end = n if end < 0 else end
            frame.word.append(text[i + 1 : end])
            frame.quoted = True
            i = end + 1
        elif ch == '"':
            frame.quoted = True
            stack.append(_Frame("dq"))
            i += 1
        elif ch == "#" and not frame.word and not frame.quoted:
            end = text.find("\n", i)
            i = n if end < 0 else end
        elif text.startswith("$(", i):
            yield from frame.end_word()
            stack.append(_Frame("sub"))
            i += 2
        elif ch == "`" and frame.kind == "bq":
            yield from frame.end_word()
            stack.pop()
            i += 1
        elif ch == "`":
            yield from frame.end_word()
            stack.append(_Frame("bq"))
            i += 1
        elif ch == ")" and frame.kind == "sub":
            yield from frame.end_word()
            stack.pop()
            i += 1
        elif ch == "&" and frame.word and frame.word[-1] in "<>":
            frame.word.append(ch)  # 2>&1 is a redirection, not a control operator
            i += 1
        elif ch in " \t":
            yield from frame.end_word()
            i += 1
        elif ch in "\n;&|(":
            yield from frame.separate(starts_command=True)
            i += 1
        elif ch == ")":
            yield from frame.separate(starts_command=False)
            i += 1
        else:
            frame.word.append(ch)
            i += 1
    for frame in stack:
        if frame.kind != "dq":
            yield from frame.end_word()


def direct_ivy_call(command: str) -> str | None:
    """The Ivy CLI tool ``command`` runs as a command, or None.

    Args:
        command: The Bash tool's ``command`` string.

    Returns:
        The first program of ``_SUGGESTION_TABLE`` found in command position,
        matched by basename; None when every mention is an argument, quoted
        text, a comment or a heredoc body.
    """
    for word in _command_words(command):
        name = word.rsplit("/", 1)[-1]
        if name in _IVY_CLI_TOOLS:
            return name
    return None


def main() -> None:
    data = read_stdin()
    tool_input = data.get("tool_input", {}) or {}
    command = str(tool_input.get("command", ""))

    if not command:
        emit_noop("PreToolUse", "no Bash command in tool input")
        return

    tool = direct_ivy_call(command)
    if tool is None:
        named = _NAMED_RE.search(command)
        if named:
            # The false-fire class site 11 removed, kept visible on the record.
            set_outcome_detail(f"{named.group(0)} named but not in command position")
        emit_noop("PreToolUse", "no direct Ivy CLI call detected")
        return

    set_outcome_detail(f"{tool} in command position")
    emit_hook_output(
        "PreToolUse",
        system_message=f"[ivy-block] direct CLI call detected: {tool}",
        additional_context=_SUGGESTION_TEXT,
    )


if __name__ == "__main__":
    run_hook_main("PreToolUse", main)
