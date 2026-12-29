"""Tests for stamping the setting session onto the active-workflow file.

The file is shared across sessions so warm-resume works, which makes it the
wrong basis for "what is THIS session doing". The stamp is how a consumer that
needs the latter tells the two apart; ``prompt/style.py`` is the first such
consumer, and ``tests/test_compose_style.py`` covers the reading side.
"""

import importlib.util
import json
import sys
from pathlib import Path

import pytest
import yaml

from tests._active_workflow import seed_active_workflow
from tests._hook_run import run_hook_script
from tests._module_table import drop_modules

pytestmark = pytest.mark.unit

_PLUGIN_ROOT = Path(__file__).resolve().parent.parent
_HOOK_SCRIPTS_DIR = str(_PLUGIN_ROOT / "hooks" / "scripts")
_HOOK = str(_PLUGIN_ROOT / "hooks" / "scripts" / "record" / "workflow-session.py")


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


def _read_state(protocol_dir):
    return yaml.safe_load(
        (Path(protocol_dir) / ".panther-ivy" / "active-workflow").read_text()
    )


class TestStampWorkflowSession:
    def test_adds_session_id_without_disturbing_other_fields(self, tmp_path):
        mod = _import_module()
        seed_active_workflow(str(tmp_path), "refine", "compile")
        before = _read_state(tmp_path)

        assert mod.stamp_workflow_session(str(tmp_path), "sess-abc") is True

        after = _read_state(tmp_path)
        assert after["session_id"] == "sess-abc"
        for key in ("workflow", "phase", "started", "last_activity"):
            assert after[key] == before[key], f"{key} must survive the stamp"

    def test_context_exposes_the_stamp(self, tmp_path):
        """A field the dataclass drops would be invisible to every consumer."""
        mod = _import_module()
        seed_active_workflow(str(tmp_path), "refine", "compile")
        mod.stamp_workflow_session(str(tmp_path), "sess-abc")

        state = mod.get_active_workflow(str(tmp_path))
        assert state["session_id"] == "sess-abc"
        assert "session_id" in mod.WorkflowContext.__dataclass_fields__

    def test_no_active_workflow_is_a_noop(self, tmp_path):
        mod = _import_module()
        assert mod.stamp_workflow_session(str(tmp_path), "sess-abc") is False

    def test_write_replaces_the_file_rather_than_truncating_it(self, tmp_path):
        """The stamp must never expose an empty file to a concurrent reader.

        ``record/workflow-session.py`` fires in the same parallel PostToolUse
        batch as ``render/project-md.py``, which reads this file to derive
        PROJECT.md's mode/phase (contract §10.2). ``open(path, "w")`` truncates
        before the bytes land, so a read inside that window returns None, and
        PROJECT.md then renders ``mode: idle`` while a workflow is actually
        active -- which makes the next session's Phase 1 scan cold-start instead
        of warm-resuming. A changed inode proves the write went through
        ``os.replace`` and no truncated state was ever visible at this path.
        """
        mod = _import_module()
        seed_active_workflow(str(tmp_path), "refine", "compile")
        path = Path(tmp_path) / ".panther-ivy" / "active-workflow"
        before = path.stat().st_ino

        mod.stamp_workflow_session(str(tmp_path), "sess-abc")

        assert path.stat().st_ino != before, (
            "in-place write detected: a concurrent reader can see an empty file"
        )
        assert _read_state(tmp_path)["session_id"] == "sess-abc"

    @pytest.mark.parametrize("bad", ["", "unknown"])
    def test_unusable_session_id_is_a_noop(self, tmp_path, bad):
        """Fail closed, mirroring the session-activity flag (contract §11.1).

        Stamping "unknown" would make every session with an unresolvable id
        match every other one -- the leak this stamp exists to close.
        """
        mod = _import_module()
        seed_active_workflow(str(tmp_path), "refine", "compile")
        assert mod.stamp_workflow_session(str(tmp_path), bad) is False
        assert "session_id" not in _read_state(tmp_path)

    def test_a_flag_too_deep_to_write_back_is_a_warning(self, tmp_path, monkeypatch):
        """The parser reads nesting that the dumper cannot write, so each step is tried."""
        mod = _import_module()
        warnings: list[str] = []
        active = importlib.import_module("lib.workflow_state.active")
        monkeypatch.setattr(active, "push_warning", warnings.append)
        folder = tmp_path / ".panther-ivy"
        folder.mkdir()
        flag = folder / "active-workflow"
        stamped, refused = [], []
        for levels in range(100, 421, 10):
            text = f"workflow: refine\nphase: compile\ndeep: {'[' * levels}{']' * levels}\n"
            flag.write_text(text)
            warnings.clear()
            if mod.stamp_workflow_session(str(tmp_path), "sess-abc"):
                stamped.append(levels)
                assert warnings == [], levels
                continue
            assert flag.read_text() == text, levels
            if warnings:
                refused.append(levels)
                (warning,) = warnings
                assert warning.startswith("active-workflow flag not stamped (RecursionError: ")
            assert [p.name for p in folder.iterdir()] == ["active-workflow"], levels
        assert stamped and refused and max(stamped) < min(refused), (stamped, refused)


class TestWorkflowSessionHook:
    def _run(self, tmp_path, payload, env_extra=None):
        env = {
            "CLAUDE_PLUGIN_ROOT": str(_PLUGIN_ROOT),
            "IVY_WORKSPACE_ROOT": str(tmp_path),
            **(env_extra or {}),
        }
        proc = run_hook_script(_HOOK, payload, env=env, timeout=10, raw=True)
        assert proc.returncode == 0, proc.stderr
        return proc

    def _seed(self, tmp_path):
        protocol_dir = tmp_path / "protocol-testing"
        protocol_dir.mkdir(exist_ok=True)
        seed_active_workflow(str(protocol_dir), "refine", "compile")
        return protocol_dir

    def test_set_stamps_the_calling_session(self, tmp_path):
        """The seeded flag sits at protocol-testing/ itself -- the plugin home,
        addressed as ``protocol="plugin"`` (journal map ticket 06, ruling 5).
        """
        protocol_dir = self._seed(tmp_path)
        self._run(
            tmp_path,
            {
                "session_id": "sess-hook",
                "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
                "tool_input": {
                    "action": "set",
                    "workflow": "refine",
                    "phase": "compile",
                    "protocol": "plugin",
                },
            },
        )
        assert _read_state(protocol_dir)["session_id"] == "sess-hook"

    def test_a_set_that_names_no_protocol_stamps_nothing(self, tmp_path):
        """The engine refuses such a set, so there is no flag it just wrote;
        the old fallback stamped whatever the workspace or a scan found.
        """
        protocol_dir = self._seed(tmp_path)
        result = self._run(
            tmp_path,
            {
                "session_id": "sess-hook",
                "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
                "tool_input": {"action": "set", "workflow": "refine", "phase": "compile"},
            },
        )
        assert "session_id" not in _read_state(protocol_dir)
        assert "named no protocol" in result.stdout

    def test_a_set_in_another_home_supersedes_this_sessions_flag(self, tmp_path):
        """06 ruling 7: one session, one flag across all homes.

        The session owns bgp's flag; it then sets a workflow in quic. The hook
        stamps quic and ends bgp with ``workflow_ended {superseded}`` -- stamped
        with this session's id, since the flag it ended was this session's --
        so "the flag this session owns" stays unique.
        """
        root = tmp_path / "protocol-testing"
        mod = _import_module()
        for name in ("bgp", "quic"):
            (root / name).mkdir(parents=True, exist_ok=True)
            seed_active_workflow(str(root / name), "refine", "compile")
        assert mod.stamp_workflow_session(str(root / "bgp"), "sess-hook")

        result = self._run(
            tmp_path,
            {
                "session_id": "sess-hook",
                "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
                "tool_input": {
                    "action": "set",
                    "workflow": "build",
                    "phase": "init",
                    "protocol": "quic",
                },
            },
        )

        assert _read_state(root / "quic")["session_id"] == "sess-hook"
        assert not (root / "bgp" / ".panther-ivy" / "active-workflow").exists()
        rows = yaml.safe_load(
            (root / "bgp" / ".panther-ivy" / "workflow-journal.yaml").read_text()
        )
        ended = [r for r in rows if r["type"] == "workflow_ended"]
        assert len(ended) == 1
        assert ended[0]["payload"]["outcome"] == "superseded"
        assert ended[0]["session_id"] == "sess-hook"
        assert "superseded refine in bgp" in result.stdout

    @pytest.mark.parametrize(
        "payload_session", [None, "unknown"], ids=["absent", "literal-unknown"]
    )
    def test_a_sessionless_set_stamps_nothing_and_supersedes_nothing(
        self, tmp_path, payload_session
    ):
        """Hook-review ticket 47, site 3: a ``set`` is the PAYLOAD's session's.

        The hook took its session from the ambient chain, so a payload naming
        none got ``IVY_SESSION_ID`` -- here a peer that owns bgp's flag. A
        ``set`` in quic then ended the PEER's bgp flag with
        ``workflow_ended {superseded}`` and handed the peer the quic flag. Now
        the quic flag stays unstamped ("not mine", journaling-internals §4.3),
        nothing is superseded, and the line says why.
        """
        root = tmp_path / "protocol-testing"
        mod = _import_module()
        (root / "bgp").mkdir(parents=True, exist_ok=True)
        (root / "quic").mkdir(parents=True, exist_ok=True)
        seed_active_workflow(str(root / "bgp"), "refine", "compile")
        seed_active_workflow(str(root / "quic"), "build", "init")
        assert mod.stamp_workflow_session(str(root / "bgp"), "peer")
        payload = {
            "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
            "tool_input": {
                "action": "set",
                "workflow": "build",
                "phase": "init",
                "protocol": "quic",
            },
        }
        if payload_session is not None:
            payload["session_id"] = payload_session

        result = self._run(tmp_path, payload, env_extra={"IVY_SESSION_ID": "peer"})

        bgp_flag = root / "bgp" / ".panther-ivy" / "active-workflow"
        assert bgp_flag.exists(), "the peer's bgp flag was superseded"
        assert _read_state(root / "bgp")["session_id"] == "peer"
        journal = root / "bgp" / ".panther-ivy" / "workflow-journal.yaml"
        rows = (yaml.safe_load(journal.read_text()) if journal.exists() else None) or []
        assert [r for r in rows if r["type"] == "workflow_ended"] == []
        assert "session_id" not in _read_state(root / "quic"), "quic was stamped"
        # `in`, not `startswith`: a sessionless run's outcome-record warning
        # is drained ahead of the hook's own text (hook-review ticket 44).
        message = json.loads(result.stdout)["systemMessage"]
        assert (
            "[ivy-noop] the hook input names no session — build in quic left "
            "unstamped; nothing superseded"
        ) in message, message

    @pytest.mark.parametrize("action", ["get", "list", "clear", "append_journal"])
    def test_only_set_stamps(self, tmp_path, action):
        """`clear` deletes the file; the others do not change ownership."""
        protocol_dir = self._seed(tmp_path)
        self._run(
            tmp_path,
            {
                "session_id": "sess-hook",
                "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
                "tool_input": {"action": action, "protocol": "plugin"},
            },
        )
        assert "session_id" not in _read_state(protocol_dir)

    def test_no_active_workflow_does_not_fail_the_tool_call(self, tmp_path):
        (tmp_path / "protocol-testing").mkdir()
        result = self._run(
            tmp_path,
            {
                "session_id": "sess-hook",
                "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
                "tool_input": {"action": "set"},
            },
        )
        assert result.returncode == 0

    def test_a_flag_it_cannot_remove_is_not_called_superseded(self, tmp_path):
        root = tmp_path / "protocol-testing"
        mod = _import_module()
        for name in ("bgp", "minip", "quic"):
            (root / name).mkdir(parents=True)
            seed_active_workflow(str(root / name), "refine", "compile")
        assert mod.stamp_workflow_session(str(root / "bgp"), "sess-hook")
        assert mod.stamp_workflow_session(str(root / "minip"), "sess-hook")
        folder = root / "bgp" / ".panther-ivy"
        folder.chmod(0o555)
        try:
            result = self._run(
                tmp_path,
                {
                    "session_id": "sess-hook",
                    "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
                    "tool_input": {
                        "action": "set", "workflow": "build", "phase": "init", "protocol": "quic",
                    },
                },
            )
        finally:
            folder.chmod(0o755)

        assert _read_state(root / "bgp")["session_id"] == "sess-hook"
        assert _read_state(root / "quic")["session_id"] == "sess-hook"
        message = json.loads(result.stdout)["systemMessage"]
        assert (
            "stamped to this session (sess-hoo); superseded refine in minip -- workflow_ended "
            "appended to journal at each of those homes; refine in bgp not superseded: its flag "
            "could not be removed (see warning); journal append REJECTED"
        ) in message, message

    def test_a_flag_removed_with_no_row_written_says_so(self, tmp_path):
        root = tmp_path / "protocol-testing"
        mod = _import_module()
        for name in ("bgp", "quic"):
            (root / name).mkdir(parents=True)
            seed_active_workflow(str(root / name), "refine", "compile")
        assert mod.stamp_workflow_session(str(root / "bgp"), "sess-hook")
        folder = root / "bgp" / ".panther-ivy"
        (folder / "workflow-journal.yaml.lock").touch(mode=0o444)
        result = self._run(
            tmp_path,
            {
                "session_id": "sess-hook",
                "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
                "tool_input": {
                    "action": "set", "workflow": "build", "phase": "init", "protocol": "quic",
                },
            },
        )

        assert [p.name for p in folder.iterdir()] == ["workflow-journal.yaml.lock"]
        message = json.loads(result.stdout)["systemMessage"]
        assert (
            "stamped to this session (sess-hoo); superseded refine in bgp; journal append REJECTED "
            "(see warning)"
        ) in message, message
        assert "appended to journal" not in message

    def test_a_flag_another_session_set_meanwhile_is_not_the_superseded_one(
        self, tmp_path, monkeypatch, capsys
    ):
        root = tmp_path / "protocol-testing"
        for name in ("bgp", "quic"):
            (root / name).mkdir(parents=True)
            seed_active_workflow(str(root / name), "refine", "compile")
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        spec = importlib.util.spec_from_file_location("workflow_session_hook", _HOOK)
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        assert hook.stamp_workflow_session(str(root / "bgp"), "sess-hook")
        call = {"action": "set", "workflow": "build", "phase": "init", "protocol": "quic"}
        monkeypatch.setattr(
            hook, "read_stdin", lambda: {"session_id": "sess-hook", "tool_input": call}
        )
        clear = hook.clear_active_workflow

        def cleared_then_set_again(home, **kwargs):
            recorded = clear(home, **kwargs)
            assert not (root / "bgp" / ".panther-ivy" / "active-workflow").exists()
            seed_active_workflow(home, "build", "init")
            return recorded

        monkeypatch.setattr(hook, "clear_active_workflow", cleared_then_set_again)
        hook.main()

        message = json.loads(capsys.readouterr().out)["systemMessage"]
        assert "; superseded refine in bgp -- workflow_ended appended to journal" in message, message
        assert "not superseded" not in message, message

    @pytest.mark.parametrize("bgp_may_be_written", [True, False])
    def test_a_stamp_it_cannot_write_still_says_what_became_of_the_other_flags(
        self, tmp_path, bgp_may_be_written
    ):
        root = tmp_path / "protocol-testing"
        mod = _import_module()
        for name in ("bgp", "quic"):
            (root / name).mkdir(parents=True)
            seed_active_workflow(str(root / name), "refine", "compile")
        assert mod.stamp_workflow_session(str(root / "bgp"), "sess-hook")
        folders = [root / "quic" / ".panther-ivy"]
        if not bgp_may_be_written:
            folders.append(root / "bgp" / ".panther-ivy")
        for folder in folders:
            folder.chmod(0o555)
        try:
            result = self._run(
                tmp_path,
                {
                    "session_id": "sess-hook",
                    "tool_name": "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_workflow_state",
                    "tool_input": {
                        "action": "set", "workflow": "build", "phase": "init", "protocol": "quic",
                    },
                },
            )
        finally:
            for folder in folders:
                folder.chmod(0o755)

        assert "session_id" not in _read_state(root / "quic")
        message = json.loads(result.stdout)["systemMessage"]
        skipped = "[ivy-session] session stamp skipped (session_id='sess-hook'); "
        if bgp_may_be_written:
            assert not (root / "bgp" / ".panther-ivy" / "active-workflow").exists()
            became = "superseded refine in bgp -- workflow_ended appended to journal"
        else:
            became = "refine in bgp not superseded: its flag could not be removed (see warning)"
        assert skipped + became in message, message

    def test_a_refused_stamp_with_no_other_flag_is_a_noop(self, tmp_path):
        home = tmp_path / "protocol-testing" / "quic"
        home.mkdir(parents=True)
        seed_active_workflow(str(home), "build", "init")
        call = {"action": "set", "workflow": "build", "phase": "init", "protocol": "quic"}
        folder = home / ".panther-ivy"
        folder.chmod(0o555)
        try:
            result = self._run(tmp_path, {"session_id": "sess-hook", "tool_input": call})
        finally:
            folder.chmod(0o755)

        message = json.loads(result.stdout)["systemMessage"]
        assert "[ivy-noop] session stamp skipped (session_id='sess-hook')" in message, message
        assert "[ivy-session]" not in message, message
