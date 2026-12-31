#!/usr/bin/env python3
"""PostToolUse hook: fast structural check after a subagent's .ivy file writes.

Runs three quick checks (`#lang` header, balanced braces, non-empty file).
On findings, emits ``additionalContext`` with the bullet list and a one-line
``systemMessage`` summary. On no findings, emits ``[ivy-noop]``.

The checks run for a subagent alone: its input carries an ``agent_id``. The
main session receives the Language Server's push diagnostics for its own
edits, so a main-session write gets one ``[ivy-noop]`` line and the checks do
not run; a subagent receives none for its edits, so there this hook is the only
structural feedback. A main session whose Language Server is not running gets
no structural line at all. The session is marked active either way, and a file
the hook cannot read is reported in both, since no diagnostics say so.

The header rule, the native-block rule and the quoted-symbol rule follow the
engine's structural lint: a ``#lang`` line after any leading whitespace, of any
version, and no brace counted inside a ``<<< ... >>>`` native block or an Ivy
quoted symbol. One reading still differs: the hook compares the counts of
opening and closing braces, where the engine tracks their depth. No hook imports
the engine, so ``tests/fixtures/ivy_structure_cases.json`` holds the two readings
together, case by case, the difference included. The session summary's
``render/summary/helpers.py::check_lint`` imports the header rule and the
non-code pattern from here, so a change to either changes the summary too; it
is held to the same table, and must give this hook's header and brace verdicts.

Always exits 0 — non-blocking.

Hook-review ticket 30 (sites 4-6): string literals and comments are removed in
ONE left-to-right pass, so a ``#`` inside ``"#"`` is text rather than the start
of a comment that eats the line's closing brace; an empty file is still checked
for its header rather than returning early; and the session is marked active
only for a file the hook could actually read.

Registered on PostToolUse for ``Write`` and ``Edit`` only. NotebookEdit is
left out because it edits only a notebook's cells, never an ``.ivy`` file.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from lib.hook_utils import (  # noqa: E402
    emit_hook_output,
    emit_noop,
    mark_session_activity,
    payload_agent,
    read_stdin,
    run_hook_main,
)
from lib.ivy_path import resolve_ivy_path  # noqa: E402

#: A ``<<< ... >>>`` native block, a string literal or a ``#`` comment, whichever
#: starts first. One alternation, so a quote opened before a ``#`` swallows it,
#: and a ``#`` before a quote comments the quote out -- the order the Ivy reader
#: itself sees them in. A string literal ends on its own line, as the Ivy lexer
#: reads a quoted symbol. A native block holds C++, whose braces, ``//`` comments
#: and string literals are not Ivy: it ends at the first ``>>>`` outside a C++
#: string (a backslash escapes the next character there, or ends the text), and
#: an unterminated block or C++ string runs to the end of the text, as the
#: engine's structural lint masks it.
_NON_CODE = re.compile(
    r'<<<(?:"(?:\\(?:.|\Z)|[^"\\])*(?:"|\Z)|(?!>>>).)*(?:>>>|\Z)|"[^"\n]*"|#[^\n]*',
    re.DOTALL,
)


def has_lang_header(content: str) -> bool:
    """Whether the text opens with a ``#lang`` line, read as the engine reads it.

    Leading whitespace, blank lines included, is skipped, and any ``#lang``
    version passes.

    Args:
        content: The ``.ivy`` file's text.

    Returns:
        True when the first non-whitespace text is ``#lang``.
    """
    return content.lstrip().startswith("#lang")


def _check(content: str) -> list[str]:
    """Return a list of finding strings (empty if the text is structurally OK)."""
    findings: list[str] = []

    if not content.strip():
        findings.append("File is empty")

    if not has_lang_header(content):
        findings.append("Missing #lang ivy1.7 header")

    stripped = _NON_CODE.sub("", content)
    opens = stripped.count("{")
    closes = stripped.count("}")
    if opens != closes:
        findings.append(f"Unbalanced braces: {opens} open vs {closes} close")

    return findings


def main() -> None:
    data = read_stdin()
    tool_input = data.get("tool_input", {})

    file_path = resolve_ivy_path(tool_input, event="PostToolUse")
    if file_path is None:
        return

    subagent = bool(payload_agent(data)["agent_id"])
    try:
        content = file_path.read_text()
    except (OSError, UnicodeDecodeError) as exc:
        findings = [f"Could not read file: {exc}"]
    else:
        mark_session_activity(f"file:{file_path}")
        if not subagent:
            emit_noop(
                "PostToolUse",
                f"{file_path.name}: main session; its structure is left to the Language Server's diagnostics",
            )
            return
        findings = _check(content)

    if not findings:
        emit_noop("PostToolUse", f"{file_path.name} structurally clean")
        return

    bullets = "\n".join(f"- {item}" for item in findings)
    reach = (
        "\nThese structural checks run for a subagent only; the main session reads the Language Server's diagnostics."
        if subagent
        else ""
    )
    emit_hook_output(
        "PostToolUse",
        system_message=f"[ivy-lint] {len(findings)} warning(s) in {file_path.name}",
        additional_context=(
            f"[IVY-LINT] Structural issues in {file_path.name}:\n"
            f"{bullets}\n"
            'Run ivy_diagnostics(mode="structural") MCP tool for full diagnostics.'
            f"{reach}"
        ),
    )


if __name__ == "__main__":
    run_hook_main("PostToolUse", main)
