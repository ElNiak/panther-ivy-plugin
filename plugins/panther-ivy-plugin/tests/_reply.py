"""A result dict as the ivy-tools reply a PostToolUse hook receives.

The ivy-lsp server sends no ``structuredContent`` on stdio: a hook receives the
reply's markdown as a list of text blocks, opening with the reply header
(observed on Claude Code 2.1.312). These helpers build
that reply from a result dict with the vendored writer,
``lib/outcome_contract.py::format_reply_header``, which is byte-identical to the
engine's, so a test's header is the one the engine writes for the same dict.
The body is the caller's: a test that needs the engine's real body runs its
formatters (``tests/test_rendered_result_roundtrip.py``).

A reply lost in flight is the exception: :func:`lost_reply_text` builds it whole
with the engine's own functions, imported through ``tests/_parity.py``, so its
message and its retry clause are the engine's.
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


def engine_retention_default() -> float:
    """The engine's ``progress_retention`` default, read through its config module."""
    from tests import _parity

    return _parity.import_engine("ivy_lsp.infra.config").ServerConfig().progress_retention


def lost_message(
    tool: str, *, recoverable: bool, retention: float, elapsed_s: int | str = 30
) -> str:
    """The message of a reply lost in flight, composed by the engine's own ``lost_message``.

    The opening sentence is the one the delegating process passes it
    (``ivy_lsp/mcp/tools/__init__.py``, ``_try_sidecar_delegation``).

    Args:
        tool: The bare tool name.
        recoverable: Whether a retry recovers: a covered tool, with a
            retention above 0.
        retention: ``progress_retention``, in seconds.
        elapsed_s: The whole seconds the call had run when the reply was lost,
            or a placeholder such as ``"<N>"`` for a document's quotation.

    Returns:
        The message, with the retry clause when *recoverable*.
    """
    from tests import _parity

    recovery = _parity.import_engine("ivy_lsp.mcp.tools.recovery")
    return recovery.lost_message(
        f"Connection to the Ivy engine was lost {elapsed_s} s into {tool}; the call "
        "may still complete on the engine.",
        recoverable=recoverable,
        retention=retention,
    )


def lost_reply_text(tool: str, *, recoverable: bool, elapsed_s: int = 30) -> str:
    """A reply lost in flight, as the delegating process writes it.

    The engine's own pieces build it: its ``lost_message``, its outcome
    (INCOMPLETE ``still_computing``), and its ``format_reply`` over
    ``format_error``, as ``_error_result`` does for the lost dict.

    Args:
        tool: The bare tool name.
        recoverable: The reply's ``recoverable`` value.
        elapsed_s: The whole seconds the call had run when the reply was lost.

    Returns:
        The reply's text: its header, then its error line.
    """
    from tests import _parity

    outcome = _parity.import_engine("ivy_lsp.mcp.outcome")
    formatters = _parity.import_engine("ivy_lsp.mcp.tools.formatters")
    message = lost_message(
        tool,
        recoverable=recoverable,
        retention=engine_retention_default(),
        elapsed_s=elapsed_s,
    )
    data = {
        "success": False,
        "tool": tool,
        "elapsed_s": float(elapsed_s),
        "message": message,
        "recoverable": recoverable,
        "outcome": outcome.make(
            tool,
            outcome.INCOMPLETE,
            reason="still_computing",
            detail=message,
            partial=outcome.is_partial("still_computing"),
        ),
    }
    return formatters.format_reply(tool, data, formatters.format_error(data))


def refused_call_text(tool: str, reason: str, message: str) -> str:
    """The reply to a call the engine refused, in the engine's own words and render.

    Args:
        tool: The bare tool name.
        reason: ``invalid_argument`` or ``file_not_found``, which name the
            engine's two builders of a refusal.
        message: What the refusal says: the argument or the path it names.

    Returns:
        The reply's text: its header, then its error line.
    """
    from tests import _parity

    tools = _parity.import_engine("ivy_lsp.mcp.tools")
    formatters = _parity.import_engine("ivy_lsp.mcp.tools.formatters")
    data = {**getattr(tools, reason)(tool, message), "tool": tool}
    return formatters.format_reply(tool, data, formatters.format_error(data))
