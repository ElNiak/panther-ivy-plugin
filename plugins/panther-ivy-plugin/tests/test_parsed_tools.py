"""The parsed ivy-tools are one list, and every hook that parses them reads it.

``render/tool-result.py`` and ``record/workflow-error.py`` ride the same
PostToolUse matcher and parse the same results. Each used to keep its own copy
of the tool names, and nothing compared them, so a tool added to one would
have been rendered and never journalled, or the reverse.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

HOOK_SCRIPTS = Path(__file__).resolve().parent.parent / "hooks" / "scripts"


def _load_hook(monkeypatch: pytest.MonkeyPatch, relative: str, name: str):
    """Import a hook script (its file name has a hyphen) as a module."""
    monkeypatch.syspath_prepend(str(HOOK_SCRIPTS))
    spec = importlib.util.spec_from_file_location(name, HOOK_SCRIPTS / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def parsed_tools(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.syspath_prepend(str(HOOK_SCRIPTS))
    from lib.hook_utils import parsed_tools

    return parsed_tools


def test_the_list_is_the_eight_tools_split_as_the_renderer_treats_them(parsed_tools):
    assert parsed_tools.VERDICT_TOOLS == {"ivy_verify", "ivy_compile", "ivy_iut_test"}
    assert parsed_tools.KV_SUMMARY_TOOLS == {
        "ivy_coverage",
        "ivy_diagnostics",
        "ivy_quality",
        "ivy_assumptions",
        "ivy_manifest",
    }
    assert not parsed_tools.VERDICT_TOOLS & parsed_tools.KV_SUMMARY_TOOLS
    assert parsed_tools.PARSED_TOOLS == (
        parsed_tools.VERDICT_TOOLS | parsed_tools.KV_SUMMARY_TOOLS
    )
    assert set(parsed_tools.FAILURE_PHRASES) == parsed_tools.VERDICT_TOOLS


def test_the_renderer_reads_its_tools_and_failure_phrases_from_the_list(
    monkeypatch, parsed_tools
):
    renderer = _load_hook(monkeypatch, "render/tool-result.py", "render_tool_result_list")
    assert renderer.KV_SUMMARY_TOOLS is parsed_tools.KV_SUMMARY_TOOLS
    assert renderer.PARSED_TOOLS is parsed_tools.PARSED_TOOLS
    assert renderer.FAILURE_PHRASES is parsed_tools.FAILURE_PHRASES


def test_the_renderer_has_a_verdict_line_for_every_verdict_tool(monkeypatch, parsed_tools):
    renderer = _load_hook(monkeypatch, "render/tool-result.py", "render_tool_result_subjects")
    from lib.hook_utils.rendered_result import RenderedResult

    for tool in sorted(parsed_tools.VERDICT_TOOLS):
        line = renderer.verdict_line(tool, RenderedResult(status="PASS"))
        assert line.startswith("PASS: "), (tool, line)


@pytest.mark.parametrize("tool", ["ivy_verify", "ivy_compile", "ivy_iut_test"])
def test_a_failure_with_no_description_reads_the_tools_phrase(
    monkeypatch, parsed_tools, tool
):
    renderer = _load_hook(monkeypatch, "render/tool-result.py", "render_tool_result_phrase")
    from lib.hook_utils.rendered_result import RenderedResult

    line = renderer.verdict_line(tool, RenderedResult(status="FAIL"))
    assert line.endswith(f"-- {parsed_tools.FAILURE_PHRASES[tool]}")


def test_the_journal_writer_watches_the_list_and_keeps_no_copy(monkeypatch, parsed_tools):
    writer = _load_hook(monkeypatch, "record/workflow-error.py", "record_workflow_error_list")
    assert writer.PARSED_TOOLS is parsed_tools.PARSED_TOOLS
    assert not hasattr(writer, "_WATCHED_TOOLS")


@pytest.mark.parametrize(
    "tool",
    [
        "ivy_verify",
        "ivy_compile",
        "ivy_iut_test",
        "ivy_coverage",
        "ivy_diagnostics",
        "ivy_quality",
        "ivy_assumptions",
        "ivy_manifest",
    ],
)
def test_each_parsed_tool_is_watched_by_the_journal_writer(monkeypatch, parsed_tools, tool):
    from lib.hook_utils import is_ivy_tool

    writer = _load_hook(monkeypatch, "record/workflow-error.py", "record_workflow_error_watch")
    assert is_ivy_tool(f"mcp__plugin_panther-ivy-plugin_ivy-tools__{tool}", writer.PARSED_TOOLS)
