"""A wire-probe case can hand the session a settings file (Statusline Repair ticket 15 site 2d).

Ticket 16 ruling 6: the hook half of the either-wins rule rests on Claude Code exporting a plugin
option to hook processes as ``CLAUDE_PLUGIN_OPTION_<KEY>`` -- documented, never measured. A case
measures it by setting the option, and only the option, through ``--settings`` carrying
``pluginConfigs``. ``{plugin}`` in the settings text expands to the plugin's manifest name plus
``@inline``, the key a ``--plugin-dir`` plugin's options are stored under.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PROBE = Path(__file__).resolve().parent.parent / "scripts" / "probe"
SCRIPT = PROBE / "wire-probe.py"
CASE = PROBE / "cases" / "plugin-option-reaches-hook.json"
if str(PROBE) not in sys.path:
    sys.path.insert(0, str(PROBE))

from wire_probe import judge  # noqa: E402


@pytest.fixture
def wp():
    spec = importlib.util.spec_from_file_location("wire_probe_settings", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def plugin_dir(tmp_path: Path) -> Path:
    manifest = tmp_path / "plugin" / ".claude-plugin" / "plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"name": "demo-plugin"}))
    return manifest.parent.parent


def _spec(plugin_dir: Path, settings: dict | None) -> dict:
    spec = {"plugin_dir": str(plugin_dir), "max_turns": 3, "prompt": "hi"}
    if settings is not None:
        spec["settings"] = settings
    return spec


def test_a_case_without_settings_passes_none(wp, plugin_dir, tmp_path):
    spec = _spec(plugin_dir, None)
    assert wp._write_settings(spec, tmp_path / "run") is None
    assert "--settings" not in wp._build_command(spec, "sid-1", tmp_path / "run")


def test_settings_are_written_with_the_plugin_key_expanded(wp, plugin_dir, tmp_path):
    out = tmp_path / "run"
    spec = _spec(
        plugin_dir,
        {"pluginConfigs": {"{plugin}": {"options": {"injection_mirror": True}}}},
    )
    path = wp._write_settings(spec, out)
    assert path == out / "settings.json"
    assert json.loads(path.read_text()) == {
        "pluginConfigs": {"demo-plugin@inline": {"options": {"injection_mirror": True}}}
    }
    cmd = wp._build_command(spec, "sid-1", out)
    assert cmd[cmd.index("--settings") + 1] == str(path)


def test_run_expands_to_the_run_directory(tmp_path):
    """``{run}/debug.txt`` is where a hook's ``systemMessage`` is on disk."""
    out = tmp_path / "run"
    out.mkdir()
    (out / "run.json").write_text(
        json.dumps(
            {
                "session_id": "sid-1",
                "cwd": str(tmp_path / "probe-cwd"),
                "plugin_name": "demo-plugin",
                "tokens": [],
                "expect": {"delivery": "none", "files": [{"path": "{run}/debug.txt", "absent": True}]},
            }
        )
    )
    init = {"type": "system", "subtype": "init", "plugins": [{"name": "demo-plugin"}], "tools": []}
    result = {"type": "result", "subtype": "success", "num_turns": 1, "result": "done"}
    (out / "stream.jsonl").write_text(json.dumps(init) + "\n" + json.dumps(result) + "\n")
    judge(out, projects=tmp_path / "projects")
    [(ok, label)] = json.loads((out / "verdict.json").read_text())["checks"]
    assert (ok, label) == (True, f"file {out}/debug.txt: absent as expected")


def test_the_committed_case_sets_the_option_and_nothing_else():
    """The case measures the export alone: no ``env`` switch could stand in for it."""
    case = json.loads(CASE.read_text())
    assert "env" not in case
    assert case["settings"] == {
        "pluginConfigs": {"{plugin}": {"options": {"injection_mirror": True}}}
    }
