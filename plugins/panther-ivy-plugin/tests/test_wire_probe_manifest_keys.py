"""The wire-probe harness's ``setup.manifest_keys`` check, made before anything is launched.

A case that asks a session to work on a requirement can only mean something if the requirement
is there to be found. ``setup.manifest_keys`` names requirements manifests in the run's scratch
tree and the requirement each must hold; the harness reads the YAML before it launches anything.

A requirement that is not there is a defect of the fixture the plugin ships, so the probe verdict
is **FAIL**, not VOID: launching again would not change it. Nothing is launched, and the run
directory still records the verdict, so the failure can be cited and re-scored.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN_ROOT / "scripts" / "probe" / "wire-probe.py"

MANIFEST_PATH = "protocol-testing/demo/demo1_requirements.yaml"
MANIFEST = """\
rfc: DEMO-1
requirements:
  'demo1:2.1':
    text: >-
      A peer that sent a `ping` and got none back MUST stop sending. See demo1:9.9.
    section: '2.1'
    level: MUST
    testable: true
# demo1:3.3 is planned and not written yet.
planned:
  'demo1:4.4': {}
"""
IN_SCRATCH = "{scratch}/" + MANIFEST_PATH
NOT_LAUNCHED = "FAIL (a pre-launch check failed; nothing was launched)"


def _load():
    spec = importlib.util.spec_from_file_location("wire_probe", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def wp(tmp_path, monkeypatch):
    mod = _load()
    # Transcripts are located under ~/.claude/projects; keep the test's under tmp_path.
    monkeypatch.setattr(mod, "PROJECTS_DIR", tmp_path / "projects")
    return mod


class _ScriptedSession:
    """Stands in for the ``claude`` process: records each launch and leaves a loaded-plugin stream."""

    def __init__(self, plugin: str) -> None:
        self.launches: list[list[str]] = []
        self._plugin = plugin

    def open(self, argv, *, cwd, env, stream, stderr, driven):
        self.launches.append(list(argv))
        events = [
            {"type": "system", "subtype": "init", "plugins": [{"name": self._plugin}], "tools": []},
            {"type": "result", "subtype": "success", "num_turns": 1, "result": "done"},
        ]
        stream.write_text("".join(json.dumps(e) + "\n" for e in events))
        stderr.write_text("")
        return self

    def say(self, message, *, within=480):
        return True

    def close(self, *, timeout):
        return 0

    def abort(self):
        pass


@pytest.fixture
def launches(wp, monkeypatch):
    """Every recording, from ``run_case`` or the command line, launches the scripted session."""
    session = _ScriptedSession(wp.plugin_name(PLUGIN_ROOT))
    monkeypatch.setattr(wp, "ClaudeCLI", lambda: session)
    return session.launches


def _spec(tmp_path: Path, keys: list[dict], manifest: str | None = MANIFEST) -> dict:
    # run_case removes scratch's PARENT when it is done, as it does under the temp root.
    scratch = tmp_path / "probe-tmp" / "scratch"
    target = scratch / MANIFEST_PATH
    target.parent.mkdir(parents=True)
    if manifest is not None:
        target.write_text(manifest)
    return {
        "prompt": "go",
        "tokens": ["a token no hook emits"],
        "expect": {"delivery": "none"},
        "plugin_dir": str(PLUGIN_ROOT),
        "cwd": str(tmp_path),
        "max_turns": 1,
        "scratch_dir": str(scratch),
        "setup": {"manifest_keys": keys},
    }


def _run(wp, tmp_path: Path, keys: list[dict], manifest: str | None = MANIFEST) -> Path:
    out = tmp_path / "run"
    wp.run_case(_spec(tmp_path, keys, manifest), out, timeout=5, dry_run=False)
    return out


def _pre_launch(out: Path) -> list:
    return json.loads((out / "run.json").read_text())["pre_launch"]


class TestARequirementTheManifestHolds:
    def test_the_session_is_launched(self, wp, tmp_path, launches):
        _run(wp, tmp_path, [{"path": IN_SCRATCH, "key": "demo1:2.1"}])
        assert len(launches) == 1

    def test_the_run_record_keeps_the_passing_check(self, wp, tmp_path, launches):
        out = _run(wp, tmp_path, [{"path": IN_SCRATCH, "key": "demo1:2.1"}])
        [[ok, label]] = _pre_launch(out)
        assert ok
        assert IN_SCRATCH in label and "'demo1:2.1'" in label

    def test_the_score_lists_it_beside_the_other_checks(self, wp, tmp_path, launches, capsys):
        out = _run(wp, tmp_path, [{"path": IN_SCRATCH, "key": "demo1:2.1"}])
        assert wp.score_run(out) == wp.EXIT_PASS
        assert "check   manifest" in capsys.readouterr().out
        assert any("manifest" in label for _, label in json.loads((out / "verdict.json").read_text())["checks"])


class TestARequirementTheManifestLacks:
    def test_nothing_is_launched(self, wp, tmp_path, launches):
        _run(wp, tmp_path, [{"path": IN_SCRATCH, "key": "demo1:7.7"}])
        assert launches == []

    def test_the_probe_verdict_is_fail_and_not_void(self, wp, tmp_path, launches, capsys):
        out = _run(wp, tmp_path, [{"path": IN_SCRATCH, "key": "demo1:7.7"}])
        assert wp.score_run(out) == wp.EXIT_FAIL
        assert "FAILED  manifest" in capsys.readouterr().out
        assert json.loads((out / "verdict.json").read_text())["verdict"] == NOT_LAUNCHED

    def test_scoring_the_saved_run_again_says_the_same(self, wp, tmp_path, launches):
        out = _run(wp, tmp_path, [{"path": IN_SCRATCH, "key": "demo1:7.7"}])
        assert [wp.score_run(out), wp.score_run(out)] == [wp.EXIT_FAIL, wp.EXIT_FAIL]

    def test_the_run_directory_keeps_the_manifest_that_was_read(self, wp, tmp_path, launches):
        out = _run(wp, tmp_path, [{"path": IN_SCRATCH, "key": "demo1:7.7"}])
        assert (out / "scratch" / MANIFEST_PATH).read_text() == MANIFEST
        assert not (tmp_path / "probe-tmp").exists(), "the scratch tree under the temp root is removed"

    def test_one_missing_requirement_among_several_is_enough(self, wp, tmp_path, launches):
        keys = [{"path": IN_SCRATCH, "key": "demo1:2.1"}, {"path": IN_SCRATCH, "key": "demo1:7.7"}]
        out = _run(wp, tmp_path, keys)
        assert [ok for ok, _ in _pre_launch(out)] == [True, False]
        assert launches == []


class TestOnlyTheRequirementsMappingIsRead:
    @pytest.mark.parametrize(
        "key",
        ["demo1:9.9", "demo1:3.3", "demo1:4.4", "rfc"],
        ids=["an id in a requirement's text", "an id in a comment", "an id under another mapping", "a top-level key"],
    )
    def test_a_key_that_is_elsewhere_in_the_file_is_not_a_requirement(self, wp, tmp_path, launches, key):
        out = _run(wp, tmp_path, [{"path": IN_SCRATCH, "key": key}])
        assert [ok for ok, _ in _pre_launch(out)] == [False]
        assert launches == []


class TestAManifestThatCannotBeRead:
    def test_a_missing_manifest_fails_and_says_so(self, wp, tmp_path, launches):
        out = _run(wp, tmp_path, [{"path": IN_SCRATCH, "key": "demo1:2.1"}], manifest=None)
        [[ok, label]] = _pre_launch(out)
        assert not ok and "missing" in label
        assert wp.score_run(out) == wp.EXIT_FAIL

    def test_malformed_yaml_fails_and_says_so(self, wp, tmp_path, launches):
        out = _run(wp, tmp_path, [{"path": IN_SCRATCH, "key": "demo1:2.1"}], manifest="requirements: [unclosed\n")
        [[ok, label]] = _pre_launch(out)
        assert not ok and "malformed YAML" in label
        assert launches == []

    def test_a_manifest_with_no_requirements_mapping_fails(self, wp, tmp_path, launches):
        out = _run(wp, tmp_path, [{"path": IN_SCRATCH, "key": "demo1:2.1"}], manifest="- demo1:2.1\n")
        [[ok, label]] = _pre_launch(out)
        assert not ok and "no requirements mapping" in label

    def test_without_a_yaml_reader_the_harness_cannot_judge_and_says_void(self, wp, tmp_path, launches, monkeypatch):
        monkeypatch.setitem(sys.modules, "yaml", None)
        with pytest.raises(SystemExit, match="VOID.*PyYAML"):
            _run(wp, tmp_path, [{"path": IN_SCRATCH, "key": "demo1:2.1"}])
        assert launches == []


class TestACaseWithNoSuchCheck:
    def test_it_is_launched_and_records_an_empty_list(self, wp, tmp_path, launches):
        out = _run(wp, tmp_path, [])
        assert _pre_launch(out) == []
        assert len(launches) == 1

    def test_a_dry_run_reads_the_manifest_and_launches_nothing(self, wp, tmp_path, launches):
        out = tmp_path / "run"
        wp.run_case(_spec(tmp_path, [{"path": IN_SCRATCH, "key": "demo1:7.7"}]), out, timeout=5, dry_run=True)
        assert [ok for ok, _ in _pre_launch(out)] == [False]
        assert launches == []


# ----------------------------------------------------------------- from the command line down

_CASE = {
    "description": "a requirement the session is asked to work on",
    "prompt": "go",
    "tokens": ["a token no hook emits"],
    "expect": {"delivery": "none"},
    "cwd": "{scratch}",
    "setup": {"scratch_files": {MANIFEST_PATH: MANIFEST}},
}


def _main(wp, tmp_path: Path, monkeypatch, key: str) -> tuple[int, Path]:
    cases = tmp_path / "cases"
    cases.mkdir()
    case = {**_CASE, "setup": {**_CASE["setup"], "manifest_keys": [{"path": IN_SCRATCH, "key": key}]}}
    (cases / "probe.json").write_text(json.dumps(case))
    monkeypatch.setattr(wp, "CASES_DIR", cases)
    # The harness builds scratch under the temp root in a directory named after the run, so the
    # name is unique to this test: two tests may run at once.
    out = tmp_path / f"run-{uuid.uuid4().hex}"
    code = wp.main(["run", "--case", "probe", "--plugin-dir", str(PLUGIN_ROOT), "--out-dir", str(out)])
    return code, out


class TestTheManifestIsReadAfterTheScratchTreeIsBuilt:
    def test_a_manifest_the_case_itself_seeds_is_found(self, wp, tmp_path, monkeypatch, launches):
        code, _ = _main(wp, tmp_path, monkeypatch, "demo1:2.1")
        assert code == wp.EXIT_PASS
        assert len(launches) == 1

    def test_a_missing_requirement_ends_the_command_with_fail_and_no_launch(self, wp, tmp_path, monkeypatch, launches):
        code, out = _main(wp, tmp_path, monkeypatch, "demo1:7.7")
        assert code == wp.EXIT_FAIL
        assert launches == []
        assert json.loads((out / "verdict.json").read_text())["verdict"] == NOT_LAUNCHED


_RUN_OPTIONS = (
    "prompt",
    "prompt_file",
    "messages",
    "token",
    "expect_event",
    "expect_hook",
    "expect_delivery",
    "allowed_tools",
    "max_turns",
    "plugin_dir",
    "env",
)


class TestAMalformedEntryIsRefused:
    @pytest.mark.parametrize(
        "entry",
        [{"path": IN_SCRATCH}, {"key": "demo1:2.1"}, {"path": IN_SCRATCH, "key": 21}, "demo1:2.1"],
        ids=["no key", "no path", "a key that is no string", "a bare string"],
    )
    def test_before_anything_is_launched(self, wp, tmp_path, monkeypatch, entry):
        cases = tmp_path / "cases"
        cases.mkdir()
        case = {"prompt": "go", "tokens": ["t"], "setup": {"manifest_keys": [entry]}}
        (cases / "probe.json").write_text(json.dumps(case))
        monkeypatch.setattr(wp, "CASES_DIR", cases)
        namespace = {**dict.fromkeys(_RUN_OPTIONS), "case": "probe", "cwd": str(tmp_path)}
        with pytest.raises(SystemExit, match="VOID.*manifest_keys"):
            wp._resolve_spec(argparse.Namespace(**namespace))
