"""The parser reads a reply's closing line, whichever place it names for the whole.

A reply that left part of its result out ends with one closing line
(``ivy_lsp/mcp/tools/whole_result.py::closing_line``): ``Cut at N of M
characters. `` when the body cut fired, then exactly one of the three places
the whole result is. These tests pin that ``parse_rendered_result`` strips
every variant before reading the body's sections, and reads ``truncated`` from
the ``Cut at`` clause alone. ``tests/test_rendered_result_roundtrip.py`` drives
the engine's own cut; these build the line by hand so every variant is covered,
including the two a real cut cannot produce without a Session folder or a
preserved store.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
HOOK_SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"

_SESSION_FILE = (
    "/Users/u/.claude/projects/p/s/ivy_compile-result-0123456789ab.json"
)

#: Each place the whole result can be, as the closing line words it.
_WHERE = {
    "session_file": f"The whole result: `{_SESSION_FILE}` (2048 bytes, JSON).",
    "preserved": "The whole result is the preserved output named above.",
    "not_kept": (
        "The whole result was not kept: writing it to /x/y failed: "
        "[Errno 28] No space left on device: '/x/y/z.json'."
    ),
}


@pytest.fixture
def parse(monkeypatch: pytest.MonkeyPatch):
    """``unwrap_tool_response`` then ``parse_rendered_result``, as the hooks do."""
    monkeypatch.syspath_prepend(str(HOOK_SCRIPTS))
    from lib.hook_utils import unwrap_tool_response
    from lib.hook_utils.rendered_result import parse_rendered_result

    def _parse(text: str, tool: str | None = None):
        return parse_rendered_result(
            unwrap_tool_response([{"type": "text", "text": text}]), tool=tool
        )

    return _parse


def _closing(where: str, *, cut: bool) -> str:
    head = "Cut at 8000 of 12345 characters. " if cut else ""
    return f"\n\n---\n*{head}{_WHERE[where]}*"


@pytest.mark.parametrize("where", sorted(_WHERE))
@pytest.mark.parametrize("cut", [True, False])
def test_every_closing_line_is_stripped_from_the_last_section(
    parse, posttooluse_seeds, where, cut
):
    """The reply ends in ``### Error Summary``: the closing line never joins it."""
    text = posttooluse_seeds.text("ivy_compile_fail")
    expected = "bgp_open_message.ivy: line 42: error: unresolved symbol: hold_time"

    result = parse(text + _closing(where, cut=cut), tool="ivy_compile")

    assert result.error_summary == expected
    assert result.status == "FAIL"
    assert result.truncated is cut


def test_a_reply_with_no_closing_line_is_not_truncated(parse, posttooluse_seeds):
    result = parse(posttooluse_seeds.text("ivy_compile_fail"), tool="ivy_compile")

    assert result.truncated is False
    assert result.error_summary == (
        "bgp_open_message.ivy: line 42: error: unresolved symbol: hold_time"
    )


def test_a_closing_line_quoted_mid_body_is_left_alone(parse, posttooluse_seeds):
    """Only the reply's last line is its closing line; one inside the body is text."""
    text = posttooluse_seeds.text("ivy_compile_fail")
    quoted = _closing("not_kept", cut=True)

    result = parse(text + quoted + "\n\nmore text", tool="ivy_compile")

    assert result.truncated is False
    assert "Cut at 8000 of 12345 characters." in (result.error_summary or "")
