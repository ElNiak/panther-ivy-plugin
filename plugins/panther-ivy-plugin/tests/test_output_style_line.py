"""The SessionStart card's output-style line (style-composition map, ticket 12).

Ivy Guided stays user-selectable (ticket 05), so the card says once, at session
start, when it is not the resolved style. ``_output_style_line`` is pure over
the environment and three directories, so these tests build settings files in
``tmp_path`` and never read the machine's own.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
DETECT = SCRIPTS / "workspace" / "detect.py"
sys.path.insert(0, str(SCRIPTS))

SELECTED = "panther-ivy-plugin:Ivy Guided"


def _load_detect():
    spec = importlib.util.spec_from_file_location(
        "workspace_detect_output_style_line", DETECT
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _settings(path: Path, body: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = body if isinstance(body, str) else json.dumps(body)
    path.write_text(text, "utf-8")


@pytest.fixture()
def dirs(tmp_path: Path) -> dict[str, Path]:
    home = tmp_path / "home"
    project = tmp_path / "project"
    home.mkdir()
    project.mkdir()
    return {
        "home": home,
        "project": project,
        "managed": tmp_path / "managed" / "managed-settings.json",
    }


def _line(dirs: dict[str, Path], env: dict[str, str] | None = None) -> str:
    detect = _load_detect()
    return detect._output_style_line(
        env if env is not None else {"CLAUDE_PROJECT_DIR": str(dirs["project"])},
        dirs["home"],
        dirs["project"],
        dirs["managed"],
    )


def test_selected_at_user_scope_says_nothing(dirs):
    _settings(dirs["home"] / ".claude" / "settings.json", {"outputStyle": SELECTED})
    assert _line(dirs) == ""


def test_bare_style_name_counts_as_selected(dirs):
    _settings(dirs["home"] / ".claude" / "settings.json", {"outputStyle": "Ivy Guided"})
    assert _line(dirs) == ""


def test_nothing_set_names_the_default(dirs):
    line = _line(dirs)
    assert line.startswith("Output style: Ivy Guided is not active (default, from ")
    assert "no settings file" in line
    assert "teaching floor and citation rules are not in force" in line
    assert "/output-style selects it" in line
    assert "a switch made during this session is not seen here" in line


def test_project_local_overrides_user(dirs):
    _settings(dirs["home"] / ".claude" / "settings.json", {"outputStyle": SELECTED})
    _settings(
        dirs["project"] / ".claude" / "settings.local.json", {"outputStyle": "default"}
    )
    assert "(default, from project local)" in _line(dirs)


def test_project_overrides_user(dirs):
    _settings(dirs["home"] / ".claude" / "settings.json", {"outputStyle": SELECTED})
    _settings(
        dirs["project"] / ".claude" / "settings.json", {"outputStyle": "Explanatory"}
    )
    assert "(Explanatory, from project)" in _line(dirs)


def test_project_local_selected_silences_a_user_style(dirs):
    _settings(dirs["home"] / ".claude" / "settings.json", {"outputStyle": "Learning"})
    _settings(
        dirs["project"] / ".claude" / "settings.local.json", {"outputStyle": SELECTED}
    )
    assert _line(dirs) == ""


def test_managed_beats_every_other_scope(dirs):
    _settings(dirs["managed"], {"outputStyle": "Concise"})
    _settings(
        dirs["project"] / ".claude" / "settings.local.json", {"outputStyle": SELECTED}
    )
    assert "(Concise, from managed)" in _line(dirs)


def test_unparseable_file_is_skipped_and_the_next_scope_decides(dirs):
    _settings(dirs["project"] / ".claude" / "settings.local.json", "{not json")
    _settings(dirs["home"] / ".claude" / "settings.json", {"outputStyle": SELECTED})
    assert _line(dirs) == ""


def test_unreadable_file_does_not_crash(dirs):
    # A directory where the file should be raises IsADirectoryError (an OSError).
    (dirs["project"] / ".claude" / "settings.local.json").mkdir(parents=True)
    _settings(dirs["home"] / ".claude" / "settings.json", {"outputStyle": "Learning"})
    assert "(Learning, from user)" in _line(dirs)


def test_non_object_settings_and_empty_value_are_skipped(dirs):
    _settings(dirs["project"] / ".claude" / "settings.local.json", ["outputStyle"])
    _settings(dirs["project"] / ".claude" / "settings.json", {"outputStyle": ""})
    _settings(dirs["home"] / ".claude" / "settings.json", {"outputStyle": SELECTED})
    assert _line(dirs) == ""


def test_project_dir_env_beats_cwd(dirs, tmp_path):
    other = tmp_path / "other"
    _settings(other / ".claude" / "settings.local.json", {"outputStyle": "default"})
    _settings(dirs["home"] / ".claude" / "settings.json", {"outputStyle": SELECTED})
    # cwd (dirs["project"]) has nothing; the env names `other`, which has a style.
    assert "(default, from project local)" in _line(
        dirs, {"CLAUDE_PROJECT_DIR": str(other)}
    )


def test_cwd_is_the_project_when_env_is_unset(dirs):
    _settings(dirs["project"] / ".claude" / "settings.json", {"outputStyle": "default"})
    assert "(default, from project)" in _line(dirs, {})
