"""A result dict as the ivy-tools reply a PostToolUse hook receives.

The ivy-lsp server sends no ``structuredContent`` on stdio: a hook receives the
reply's markdown as a list of text blocks, opening with the reply header
(observed on Claude Code 2.1.312). These helpers build
that reply from a result dict with the vendored writer,
``lib/outcome_contract.py::format_reply_header``, which is byte-identical to the
engine's, so a test's header is the one the engine writes for the same dict.
The body is the caller's: a test that needs the engine's real body runs its
formatters (``tests/test_rendered_result_roundtrip.py``).
"""

from __future__ import annotations

import sys
from pathlib import Path

HOOK_SCRIPTS = Path(__file__).resolve().parent.parent / "hooks" / "scripts"
if str(HOOK_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(HOOK_SCRIPTS))

from lib.outcome_contract import format_reply_header  # noqa: E402


def reply_text(
    result: dict,
    body: str = "",
    *,
    banner: str = "",
    preserved_path: str | None = None,
    tool: str = "",
) -> str:
    """The reply's text: the header the engine writes for *result*, then *body*.

    Args:
        result: The result dict; an ``outcome`` is derived when it has none.
        body: The markdown below the header.
        banner: The context banner's ``> `` line, or "" for none.
        preserved_path: The preserved copy's path for the preserved-output line.
        tool: The bare tool name, for a derived outcome.

    Returns:
        The reply's text.
    """
    header = format_reply_header(
        result, banner=banner, preserved_path=preserved_path, tool=tool
    )
    return header + body


def reply_blocks(result: dict, body: str = "", **kwargs: object) -> list[dict]:
    """The reply as a hook's ``tool_response``: one text block (see :func:`reply_text`)."""
    return [{"type": "text", "text": reply_text(result, body, **kwargs)}]  # type: ignore[arg-type]
