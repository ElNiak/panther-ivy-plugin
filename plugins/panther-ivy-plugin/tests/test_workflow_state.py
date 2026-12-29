"""Tests for workflow state utilities."""

import importlib
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from tests._active_workflow import seed_active_workflow
from tests._module_table import drop_modules

pytestmark = pytest.mark.unit

_HOOK_SCRIPTS_DIR = str(Path(__file__).resolve().parent.parent / "hooks" / "scripts")


@pytest.fixture(autouse=True)
def _patch_sys_path():
    sys.path.insert(0, _HOOK_SCRIPTS_DIR)
    yield
    sys.path.remove(_HOOK_SCRIPTS_DIR)
    # The package goes with every submodule: a submodule left loaded without
    # its parent package cannot be reloaded by the next test that tries.
    drop_modules("lib.workflow_state")


def _import_module():
    if "lib.workflow_state" in sys.modules:
        return importlib.reload(sys.modules["lib.workflow_state"])
    return importlib.import_module("lib.workflow_state")


class TestSetAndGetActiveWorkflow:
    def test_roundtrip(self, tmp_path):
        mod = _import_module()
        seed_active_workflow(str(tmp_path), "refine", "init")
        result = mod.get_active_workflow(str(tmp_path))
        assert result is not None
        assert result["workflow"] == "refine"
        assert result["phase"] == "init"
        assert "started" in result
        # active-workflow schema is 4 fields: last_activity was added so
        # staleness can be measured from progress, not from workflow start.
        assert set(result.keys()) == {"workflow", "phase", "started", "last_activity"}


class TestClearActiveWorkflow:
    def test_clear_removes_file(self, tmp_path):
        mod = _import_module()
        seed_active_workflow(str(tmp_path), "refine", "init")
        assert mod.get_active_workflow(str(tmp_path)) is not None

        mod.clear_active_workflow(str(tmp_path))
        assert mod.get_active_workflow(str(tmp_path)) is None

    def test_clear_nonexistent_is_noop(self, tmp_path):
        mod = _import_module()
        mod.clear_active_workflow(str(tmp_path))


class TestIsWorkflowStale:
    def test_stale_detection(self, tmp_path):
        mod = _import_module()
        seed_active_workflow(str(tmp_path), "refine", "init")

        state_file = tmp_path / ".panther-ivy" / "active-workflow"
        data = yaml.safe_load(state_file.read_text())
        # Staleness is measured from last_activity, not started (see
        # is_workflow_stale) -- backdate the field that actually drives it.
        data["last_activity"] = (
            datetime.now(timezone.utc) - timedelta(hours=3)
        ).isoformat()
        state_file.write_text(yaml.safe_dump(data))

        assert mod.is_workflow_stale(str(tmp_path), max_age_hours=2) is True

    def test_fresh_workflow_is_not_stale(self, tmp_path):
        mod = _import_module()
        seed_active_workflow(str(tmp_path), "refine", "init")
        assert mod.is_workflow_stale(str(tmp_path), max_age_hours=2) is False

    def test_no_workflow_is_not_stale(self, tmp_path):
        mod = _import_module()
        assert mod.is_workflow_stale(str(tmp_path)) is False


class TestOpsSkills:
    """The ops skills are the ``skills/*-ops`` directories of a plugin root."""

    SKILLS = Path(__file__).resolve().parent.parent / "skills"
    SHIPPED = {path.name for path in SKILLS.glob("*-ops") if path.is_dir()}

    @staticmethod
    def _ops_skills(root):
        return importlib.import_module("lib.workflow_state.context").ops_skills(root)

    def test_an_added_ops_directory_is_found(self, tmp_path):
        for name in self.SHIPPED | {"extra-ops", "methodology", "devops"}:
            (tmp_path / "skills" / name).mkdir(parents=True)
        (tmp_path / "skills" / "notes-ops").write_text("a file, not a skill")

        assert self._ops_skills(tmp_path) == self.SHIPPED | {"extra-ops"}

    def test_a_missing_skills_folder_yields_none(self, tmp_path):
        assert self._ops_skills(tmp_path) == frozenset()

    def test_an_unreadable_skills_folder_yields_none(self, tmp_path):
        skills = tmp_path / "skills"
        skills.mkdir(mode=0o000)
        try:
            assert self._ops_skills(tmp_path) == frozenset()
        finally:
            skills.chmod(0o755)

    @pytest.mark.parametrize("plugin_root", [None, "elsewhere"])
    def test_the_import_reads_its_own_plugin(self, tmp_path, plugin_root):
        """No plugin environment, or one naming another root, changes nothing."""
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PLUGIN_ROOT"}
        if plugin_root:
            (tmp_path / plugin_root / "skills" / "other-ops").mkdir(parents=True)
            env["CLAUDE_PLUGIN_ROOT"] = str(tmp_path / plugin_root)
        code = (
            f"import sys; sys.path.insert(0, {_HOOK_SCRIPTS_DIR!r}); "
            "from lib.workflow_state import OPS_SKILLS; print(*OPS_SKILLS)"
        )
        done = subprocess.run(
            [sys.executable, "-c", code],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert self.SHIPPED, f"no ops skill under {self.SKILLS}"
        assert set(done.stdout.split()) == self.SHIPPED


class TestMissingDirReturnsNone:
    def test_get_returns_none(self, tmp_path):
        mod = _import_module()
        assert mod.get_active_workflow(str(tmp_path / "nonexistent")) is None

    def test_scaffold_state_returns_none(self, tmp_path):
        mod = _import_module()
        assert mod.get_scaffold_state(str(tmp_path / "nonexistent")) is None


class TestScaffoldStateRoundtrip:
    def test_write_and_read(self, tmp_path):
        mod = _import_module()
        state = {
            "phase": "compile",
            "targets": ["quic_server_test"],
            "completed": ["quic_types"],
        }
        state_dir = tmp_path / ".panther-ivy"
        state_dir.mkdir()
        (state_dir / "build-state.yaml").write_text(yaml.safe_dump(state))
        result = mod.get_scaffold_state(str(tmp_path))
        assert result == state


class TestGetScaffoldStateParseFailure:
    """Tests for get_scaffold_state() raising on parse failure (cluster-12 S8)."""

    def test_missing_file_returns_none(self, tmp_path):
        mod = _import_module()
        assert mod.get_scaffold_state(str(tmp_path)) is None

    def test_valid_file_returns_dict(self, tmp_path):
        mod = _import_module()
        state = {"phase": "compile", "layers": {"quic_types": "complete"}}
        state_dir = tmp_path / ".panther-ivy"
        state_dir.mkdir()
        (state_dir / "build-state.yaml").write_text(yaml.safe_dump(state))
        assert mod.get_scaffold_state(str(tmp_path)) == state

    def test_malformed_yaml_raises(self, tmp_path):
        mod = _import_module()
        state_dir = tmp_path / ".panther-ivy"
        state_dir.mkdir()
        (state_dir / "build-state.yaml").write_text(
            "phase: compile\n" "  : bad-yaml\n" "layers: [unclosed\n"
        )
        with pytest.raises(mod.ScaffoldStateParseError):
            mod.get_scaffold_state(str(tmp_path))

    def test_non_dict_root_raises(self, tmp_path):
        """A parseable-but-non-dict root (e.g., a YAML list) is a parse failure."""
        mod = _import_module()
        state_dir = tmp_path / ".panther-ivy"
        state_dir.mkdir()
        (state_dir / "build-state.yaml").write_text("- phase: compile\n- layers: []\n")
        with pytest.raises(mod.ScaffoldStateParseError):
            mod.get_scaffold_state(str(tmp_path))


class TestGetScaffoldStateSafeWarning:
    """Tests for get_scaffold_state_safe() once-per-process push_warning gate.

    Regression guard for the post-PR1-split state where the original
    disjunctive gate ``"workflow_state" not in sys.modules`` was permanently
    True (the module is now ``lib.workflow_state.scaffold``), so every parse
    failure flooded stderr instead of warning once. The 2026-05-04 audit
    follow-up migrated the warning to ``push_warning`` and tightened the gate
    to the local ``_SCAFFOLD_STATE_WARNED`` flag only.
    """

    def test_warns_once_via_push_warning(self, tmp_path, monkeypatch, capsys):
        # A process that has not warned yet: the note that it did lives in the module.
        drop_modules("lib.workflow_state")
        mod = _import_module()
        # Force get_scaffold_state to raise by writing malformed YAML.
        state_dir = tmp_path / ".panther-ivy"
        state_dir.mkdir()
        (state_dir / "build-state.yaml").write_text(
            "phase: compile\n  : bad-yaml\nlayers: [unclosed\n"
        )

        calls: list[str] = []
        scaffold_mod = sys.modules["lib.workflow_state.scaffold"]
        monkeypatch.setattr(scaffold_mod, "push_warning", lambda msg: calls.append(msg))

        # Both calls swallow the parse error and return None.
        assert mod.get_scaffold_state_safe(str(tmp_path)) is None
        assert mod.get_scaffold_state_safe(str(tmp_path)) is None

        # Only the first call emits a warning (once-per-process gate).
        assert len(calls) == 1, f"expected 1 push_warning call, got {len(calls)}: {calls}"
        assert "swallowed parse failure" in calls[0]
        assert str(tmp_path) in calls[0]

        # And nothing leaks to stderr — the warning travels through the
        # push_warning buffer, not raw print().
        captured = capsys.readouterr()
        assert "WARN:" not in captured.err
        assert "swallowed parse failure" not in captured.err


class TestValidateActiveWorkflow:
    """Tests for validate_active_workflow() (cluster-12 S8)."""

    _KNOWN = {"build", "refine", "review", "triage"}

    def test_missing_file_is_valid(self, tmp_path):
        mod = _import_module()
        ok, reason = mod.validate_active_workflow(str(tmp_path), known_workflows=self._KNOWN)
        assert (ok, reason) == (True, None)

    def test_valid_3_field_schema_passes(self, tmp_path):
        mod = _import_module()
        seed_active_workflow(str(tmp_path), "build", "modeling")
        ok, reason = mod.validate_active_workflow(str(tmp_path), known_workflows=self._KNOWN)
        assert (ok, reason) == (True, None)

    def test_corrupt_yaml_is_invalid(self, tmp_path):
        mod = _import_module()
        state_dir = tmp_path / ".panther-ivy"
        state_dir.mkdir()
        (state_dir / "active-workflow").write_text("workflow: build\n  : bad-yaml\n")
        ok, reason = mod.validate_active_workflow(str(tmp_path), known_workflows=self._KNOWN)
        assert ok is False
        assert reason is not None
        assert "YAML parse error" in reason

    def test_unknown_workflow_is_invalid(self, tmp_path):
        mod = _import_module()
        state_dir = tmp_path / ".panther-ivy"
        state_dir.mkdir()
        (state_dir / "active-workflow").write_text(
            "workflow: imaginary\nphase: modeling\nstarted: '2026-04-23T09:00:00+00:00'\n"
        )
        ok, reason = mod.validate_active_workflow(str(tmp_path), known_workflows=self._KNOWN)
        assert ok is False
        assert reason is not None
        assert "imaginary" in reason

    def test_empty_phase_is_invalid(self, tmp_path):
        mod = _import_module()
        state_dir = tmp_path / ".panther-ivy"
        state_dir.mkdir()
        (state_dir / "active-workflow").write_text(
            "workflow: build\nphase: ''\nstarted: '2026-04-23T09:00:00+00:00'\n"
        )
        ok, reason = mod.validate_active_workflow(str(tmp_path), known_workflows=self._KNOWN)
        assert ok is False
        assert reason is not None
        assert "phase" in reason

    def test_bad_iso_timestamp_is_invalid(self, tmp_path):
        mod = _import_module()
        state_dir = tmp_path / ".panther-ivy"
        state_dir.mkdir()
        (state_dir / "active-workflow").write_text(
            "workflow: build\nphase: modeling\nstarted: 'yesterday'\n"
        )
        ok, reason = mod.validate_active_workflow(str(tmp_path), known_workflows=self._KNOWN)
        assert ok is False
        assert reason is not None
        assert "started" in reason

    def test_empty_known_workflows_skips_name_check(self, tmp_path):
        """If known_workflows resolves empty (e.g., plugin root unavailable),
        the workflow-name check is skipped but structural checks still run.
        """
        mod = _import_module()
        state_dir = tmp_path / ".panther-ivy"
        state_dir.mkdir()
        (state_dir / "active-workflow").write_text(
            "workflow: anything\nphase: modeling\nstarted: '2026-04-23T09:00:00+00:00'\n"
        )
        ok, reason = mod.validate_active_workflow(str(tmp_path), known_workflows=set())
        assert (ok, reason) == (True, None)


class TestJournalDestination:
    """The root is discovered as before; only the two ruled inputs resolve a home.

    Journal map ticket 06 (landed by 16): a bare call used to return the
    ``protocol-testing/`` root itself, the dormant workspace-level journal that
    nothing ever created. It now returns ``None`` -- the root is a home only
    when addressed as ``plugin``.
    """

    def test_from_env_var(self, monkeypatch, tmp_path):
        proto_dir = tmp_path / "protocol-testing"
        (proto_dir / "bgp").mkdir(parents=True)
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        mod = _import_module()
        assert mod.journal_destination("bgp") == str(proto_dir / "bgp")
        assert mod.journal_destination() is None

    def test_missing_env_and_no_dir(self, monkeypatch, tmp_path):
        monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
        monkeypatch.chdir(tmp_path)
        mod = _import_module()
        assert mod.journal_destination("bgp") is None

    def test_walk_up_from_cwd(self, monkeypatch, tmp_path):
        monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
        proto_dir = tmp_path / "protocol-testing"
        (proto_dir / "bgp").mkdir(parents=True)
        nested = tmp_path / "a" / "b" / "c"
        nested.mkdir(parents=True)
        monkeypatch.chdir(nested)
        mod = _import_module()
        assert mod.journal_destination("bgp") == str(proto_dir / "bgp")

    def test_protocol_narrows_to_subdir(self, monkeypatch, tmp_path):
        proto_dir = tmp_path / "protocol-testing"
        bgp_dir = proto_dir / "bgp"
        bgp_dir.mkdir(parents=True)
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        mod = _import_module()
        assert mod.journal_destination("bgp") == str(bgp_dir)

    def test_protocol_missing_subdir_returns_none(self, monkeypatch, tmp_path):
        proto_dir = tmp_path / "protocol-testing"
        proto_dir.mkdir()
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        mod = _import_module()
        assert mod.journal_destination("nonexistent") is None

    def test_plugin_is_the_root_itself(self, monkeypatch, tmp_path):
        proto_dir = tmp_path / "protocol-testing"
        proto_dir.mkdir()
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        mod = _import_module()
        assert mod.journal_destination("plugin") == str(proto_dir)

    def test_panther_layout_resolves_from_a_cwd_above_the_workspace(
        self, monkeypatch, tmp_path
    ):
        """Hot path of every hook journal write, with no env var to lean on.

        Reproduces the real topology: Claude Code's cwd is the PANTHER
        project root and ``protocol-testing/`` exists *only* inside the
        panther_ivy submodule far below it, so the cwd-parents walk in
        ``_find_protocol_testing_root`` cannot reach it -- only the
        resolver's ``<ancestor>/panther/plugins/services/testers/panther_ivy``
        probe can. The pre-existing cases above all set IVY_WORKSPACE_ROOT
        and so never exercise this path.
        """
        monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
        project = tmp_path / "project"
        workspace = project / "panther/plugins/services/testers/panther_ivy"
        bgp = workspace / "protocol-testing" / "bgp"
        (bgp / ".panther-ivy").mkdir(parents=True)
        (bgp / ".panther-ivy" / "active-workflow").write_text(
            "workflow: refine\nsession_id: sess-1\n"
        )
        monkeypatch.chdir(project)
        mod = _import_module()
        assert mod.journal_destination(session_id="sess-1") == str(bgp)

    def test_protocol_with_cwd_fallback(self, monkeypatch, tmp_path):
        monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
        proto_dir = tmp_path / "protocol-testing"
        quic_dir = proto_dir / "quic"
        quic_dir.mkdir(parents=True)
        monkeypatch.chdir(tmp_path)
        mod = _import_module()
        assert mod.journal_destination("quic") == str(quic_dir)


class TestAppendJournalEvent:
    """Tests for append_journal_event()."""

    def test_creates_journal_file_on_first_append(self, tmp_path):
        mod = _import_module()
        mod.append_journal_event(
            str(tmp_path),
            event_type="session_start",
            payload={"resumed_from": None},
            workflow="build",
            phase="init",
        )
        journal_path = tmp_path / ".panther-ivy" / "workflow-journal.yaml"
        assert journal_path.exists()
        entries = yaml.safe_load(journal_path.read_text())
        assert len(entries) == 1
        assert entries[0]["type"] == "session_start"
        assert entries[0]["workflow"] == "build"
        assert entries[0]["phase"] == "init"
        assert entries[0]["payload"] == {"resumed_from": None}
        assert "ts" in entries[0]

    def test_appends_to_existing_journal(self, tmp_path):
        mod = _import_module()
        mod.append_journal_event(str(tmp_path), "session_start", {"resumed_from": None}, "build", "init")
        mod.append_journal_event(str(tmp_path), "decision", {"summary": "defer group D", "context": "needs 3-speaker"}, "build", "scoped")

        journal_path = tmp_path / ".panther-ivy" / "workflow-journal.yaml"
        entries = yaml.safe_load(journal_path.read_text())
        assert len(entries) == 2
        assert entries[1]["type"] == "decision"
        assert entries[1]["payload"]["summary"] == "defer group D"

    def test_rejects_invalid_event_type(self, tmp_path):
        mod = _import_module()
        result = mod.append_journal_event(str(tmp_path), "invalid_type", {}, "build", "init")
        assert result is False

    def test_allows_append_without_active_workflow(self, tmp_path):
        mod = _import_module()
        result = mod.append_journal_event(str(tmp_path), "session_start", {"resumed_from": None}, None, None)
        assert result is True
        journal_path = tmp_path / ".panther-ivy" / "workflow-journal.yaml"
        entries = yaml.safe_load(journal_path.read_text())
        assert entries[0]["workflow"] is None


class TestGetJournalEntries:
    """Tests for get_journal_entries()."""

    def test_returns_empty_list_when_no_journal(self, tmp_path):
        mod = _import_module()
        entries = mod.get_journal_entries(str(tmp_path))
        assert entries == []

    def test_returns_last_n_entries(self, tmp_path):
        mod = _import_module()
        for i in range(10):
            mod.append_journal_event(str(tmp_path), "progress", {"detail": f"step {i}"}, "build", "init")

        entries = mod.get_journal_entries(str(tmp_path), last_n=3)
        assert len(entries) == 3
        assert entries[0]["payload"]["detail"] == "step 7"
        assert entries[2]["payload"]["detail"] == "step 9"

    def test_returns_all_when_fewer_than_last_n(self, tmp_path):
        mod = _import_module()
        mod.append_journal_event(str(tmp_path), "session_start", {"resumed_from": None}, "build", "init")
        entries = mod.get_journal_entries(str(tmp_path), last_n=20)
        assert len(entries) == 1


class TestRotateJournal:
    """Tests for rotate_journal()."""

    def test_rotates_when_exceeding_max_entries(self, tmp_path):
        mod = _import_module()
        for i in range(210):
            mod.append_journal_event(str(tmp_path), "progress", {"detail": f"step {i}"}, "build", "init")

        mod.rotate_journal(str(tmp_path), max_entries=200)

        entries = mod.get_journal_entries(str(tmp_path), last_n=999)
        assert len(entries) == 105  # kept the newest half (210 // 2 = 105)

        archive_dir = tmp_path / ".panther-ivy" / "journal-archive"
        assert archive_dir.is_dir()
        archive_files = list(archive_dir.iterdir())
        assert len(archive_files) == 1

    def test_no_rotation_when_under_max(self, tmp_path):
        mod = _import_module()
        for i in range(50):
            mod.append_journal_event(str(tmp_path), "progress", {"detail": f"step {i}"}, "build", "init")

        mod.rotate_journal(str(tmp_path), max_entries=200)

        archive_dir = tmp_path / ".panther-ivy" / "journal-archive"
        assert not archive_dir.exists()


class TestAWorkflowFileThatCannotBeRead:
    """A flag the hooks cannot read is no active workflow, whatever is wrong with it."""

    @pytest.fixture(params=[b"workflow: caf\xe9\n", b"started: 2026-99-99\n"], ids=["not_utf8", "no_such_date"])
    def flag(self, tmp_path, request):
        path = tmp_path / ".panther-ivy" / "active-workflow"
        path.parent.mkdir()
        path.write_bytes(request.param)
        return path

    def test_a_damaged_file_is_no_active_workflow_and_its_card_says_why(self, tmp_path, flag):
        mod = _import_module()
        assert mod.get_active_workflow(str(tmp_path)) is None
        assert mod.stamp_workflow_session(str(tmp_path), "s-1") is False
        ok, reason = mod.validate_active_workflow(str(tmp_path))
        assert ok is False
        assert reason.startswith("could not read active-workflow file: ")

    def test_a_clear_removes_a_damaged_file_and_records_no_end(self, tmp_path, flag):
        assert _import_module().clear_active_workflow(str(tmp_path), "completed") is False
        assert list(flag.parent.iterdir()) == []

    def test_a_folder_that_may_not_be_searched_raises_in_no_reader(self, tmp_path):
        mod = _import_module()
        from lib.hook_utils.io import drain_warnings

        seed_active_workflow(str(tmp_path), "refine", "init")
        folder = tmp_path / ".panther-ivy"
        folder.chmod(0)
        try:
            read = mod.get_active_workflow(str(tmp_path))
            stamped = mod.stamp_workflow_session(str(tmp_path), "s-1")
            ok, reason = mod.validate_active_workflow(str(tmp_path))
            cleared = mod.clear_active_workflow(str(tmp_path), "completed")
        finally:
            folder.chmod(0o755)
        assert (read, stamped, ok, cleared) == (None, False, False, False)
        assert reason.startswith("could not read active-workflow file: ")
        # The flag is still there, so a clear that could not remove it says so.
        assert (folder / "active-workflow").exists()
        (warning,) = drain_warnings()
        assert "active-workflow flag not removed" in warning and "PermissionError" in warning

    def test_a_plain_file_in_place_of_the_state_folder_is_still_no_flag(self, tmp_path):
        (tmp_path / ".panther-ivy").write_text("")
        assert _import_module().validate_active_workflow(str(tmp_path)) == (True, None)


class TestAStateFolderOrATimeTheReadersDidNotExpect:
    """A start time YAML builds itself, and a folder that may be read but not written."""

    @pytest.mark.parametrize("hours, stale", [(5, True), (1, False)])
    def test_a_start_time_without_an_offset_is_read_as_utc(self, tmp_path, hours, stale):
        started = datetime.now(timezone.utc) - timedelta(hours=hours)
        flag = tmp_path / ".panther-ivy" / "active-workflow"
        flag.parent.mkdir()
        flag.write_text(f"workflow: refine\nphase: init\nstarted: {started:%Y-%m-%d %H:%M:%S}\n")
        mod = _import_module()
        assert isinstance(mod.get_active_workflow(str(tmp_path))["started"], datetime)
        assert mod.is_workflow_stale(str(tmp_path)) is stale

    def test_a_clear_in_a_folder_it_may_not_write_warns_and_raises_nothing(self, tmp_path):
        mod = _import_module()
        from lib.hook_utils.io import drain_warnings

        seed_active_workflow(str(tmp_path), "refine", "init")
        folder = tmp_path / ".panther-ivy"
        drain_warnings()
        folder.chmod(0o555)
        try:
            cleared = mod.clear_active_workflow(str(tmp_path), "completed")
        finally:
            folder.chmod(0o755)
        assert cleared is False
        assert [p.name for p in folder.iterdir()] == ["active-workflow"]
        not_recorded, not_removed = drain_warnings()
        journal = folder / "workflow-journal.yaml"
        assert f"workflow_ended not written to {journal}: PermissionError: " in not_recorded
        assert "active-workflow flag not removed (PermissionError: " in not_removed

    def test_a_clear_warns_whatever_error_the_journal_gives(self, tmp_path):
        """A folder in the lock file's place is no permission error."""
        mod = _import_module()
        from lib.hook_utils.io import drain_warnings

        seed_active_workflow(str(tmp_path), "refine", "init")
        (tmp_path / ".panther-ivy" / "workflow-journal.yaml.lock").mkdir()
        drain_warnings()
        assert mod.clear_active_workflow(str(tmp_path), "completed") is False
        assert mod.get_active_workflow(str(tmp_path)) is None
        (warning,) = drain_warnings()
        assert "workflow_ended not written to " in warning and ": IsADirectoryError: " in warning
