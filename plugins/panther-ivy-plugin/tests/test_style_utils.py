"""Tests for style_utils module."""

import importlib
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_HOOK_SCRIPTS_DIR = str(Path(__file__).resolve().parent.parent / "hooks" / "scripts")


@pytest.fixture(autouse=True)
def _patch_sys_path():
    sys.path.insert(0, _HOOK_SCRIPTS_DIR)
    yield
    sys.path.remove(_HOOK_SCRIPTS_DIR)
    if "lib.style_utils" in sys.modules:
        del sys.modules["lib.style_utils"]


def _import():
    if "lib.style_utils" in sys.modules:
        return importlib.reload(sys.modules["lib.style_utils"])
    return importlib.import_module("lib.style_utils")


class TestFindSection:
    def test_finds_h2_section(self):
        mod = _import()
        content = "# Title\n\n## Foo\nfoo content\n\n## Bar\nbar content\n"
        assert mod.find_section(content, "Foo") == "foo content"

    def test_finds_h3_section(self):
        mod = _import()
        content = "## Parent\n\n### Child\nchild content\n\n### Other\nother\n"
        assert mod.find_section(content, "Child", level=3) == "child content"

    def test_returns_none_for_missing(self):
        mod = _import()
        assert mod.find_section("# Title\n## Foo\ncontent\n", "Missing") is None

    def test_includes_nested_headings(self):
        mod = _import()
        content = "## Outer\nouter text\n### Inner\ninner text\n\n## Next\n"
        result = mod.find_section(content, "Outer")
        assert "outer text" in result
        assert "### Inner" in result
        assert "inner text" in result


class TestLoadStyleFile:
    def test_loads_existing_file(self, tmp_path):
        mod = _import()
        styles_dir = tmp_path / "styles"
        styles_dir.mkdir()
        (styles_dir / "base.md").write_text("# Base\ncontent here\n")
        result = mod.load_style_file(str(tmp_path), "base.md")
        assert "content here" in result

    def test_returns_none_for_missing(self, tmp_path):
        mod = _import()
        assert mod.load_style_file(str(tmp_path), "nonexistent.md") is None


class TestComposeStyle:
    def test_empty_when_no_workflow(self, tmp_path):
        mod = _import()
        styles_dir = tmp_path / "styles"
        styles_dir.mkdir()
        (styles_dir / "base.md").write_text("# Base\nbase rules\n")
        result = mod.compose_style(str(tmp_path), workflow=None)
        assert result == ""

    @staticmethod
    def _overlay(tmp_path) -> None:
        styles_dir = tmp_path / "styles"
        (styles_dir / "overlays").mkdir(parents=True)
        (styles_dir / "base.md").write_text("# Base\nbase rules\n")
        (styles_dir / "overlays" / "refine.md").write_text(
            "# Refine\nrefine rules\n\n"
            "## When ivy-refiner-agent returns\n\nrefiner stuff\n\n"
            "### When ivy-refiner-agent returns\nrefiner stuff\n\n"
            "### When ivy-builder-agent returns\nbuilder stuff\n"
        )

    def test_marks_only_the_named_specialists_section(self, tmp_path):
        mod = _import()
        self._overlay(tmp_path)
        result = mod.compose_style(
            str(tmp_path), workflow="refine", active_agent="ivy-builder-agent"
        )
        assert "base rules" not in result
        assert "refine rules" in result
        assert "### When ivy-builder-agent returns [ACTIVE SPECIALIST]" in result
        assert result.count("[ACTIVE SPECIALIST]") == 1

    @pytest.mark.parametrize("agent", [None, "ivy-experimenter-agent", "ivy-builder"])
    def test_an_absent_or_unmatched_agent_marks_nothing(self, tmp_path, agent):
        """Exact match only: a prefix of a name is not the name."""
        mod = _import()
        self._overlay(tmp_path)
        result = mod.compose_style(str(tmp_path), workflow="refine", active_agent=agent)
        assert "refine rules" in result
        assert "[ACTIVE SPECIALIST]" not in result

    def test_missing_overlay_returns_empty(self, tmp_path):
        mod = _import()
        styles_dir = tmp_path / "styles"
        styles_dir.mkdir()
        (styles_dir / "base.md").write_text("# Base\nbase rules\n")
        result = mod.compose_style(str(tmp_path), workflow="nonexistent")
        assert result == ""


