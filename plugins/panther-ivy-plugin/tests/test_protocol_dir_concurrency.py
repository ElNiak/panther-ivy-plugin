"""The destination rule: a row is filed in the home of the workflow it belongs to.

Journal map ticket 06 (rulings 1, 2, 5, 7 and 8), landed by 16 on 2026-09-22.
``journal_destination`` -- the WRITERS' resolver -- takes two inputs, an explicit
protocol or else the flag this session owns, and nothing else. ``find_active_flags``
-- the READERS' -- sweeps every home, the plugin home included.

Every test below has each of its sessions select the WRONG protocol on purpose, and several put an artifact under another protocol: neither may move a
row. Before this landing ``find_protocol_dir`` went on to the artifact's path (a
minip workflow's G3 on a bgp test file was filed in bgp, where minip's
``owed_gates`` never read it), then ``active_group`` (six plugin-maintenance G0b
rows sit in bgp's journal because the workspace said bgp), then a scan of every
flag, then the ``protocol-testing/`` root.
"""

from __future__ import annotations

import ast
import importlib
import sys
from pathlib import Path

import pytest

from tests._selection import write_selection
import yaml

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))


def _mod():
    """Import ``lib.workflow_state.context`` afresh.

    A reload needs the parent package in the module table, and nothing
    guarantees it is there: any test in the same worker may have removed
    ``lib.workflow_state`` and left its submodules loaded. Dropping the package
    with every submodule first makes the import independent of what ran earlier.
    """
    for name in list(sys.modules):
        if name == "lib.workflow_state" or name.startswith("lib.workflow_state."):
            del sys.modules[name]
    return importlib.import_module("lib.workflow_state.context")


def _workspace(
    tmp_path: Path,
    *,
    active_group: str,
    flags: dict[str, str | None],
    dirs: tuple[str, ...] = (),
) -> Path:
    """Build ``protocol-testing/`` with flags (``"plugin"`` is the root's own)."""
    root = tmp_path / "protocol-testing"
    root.mkdir(exist_ok=True)
    for name in dirs:
        (root / name).mkdir(exist_ok=True)
    for name, session_id in flags.items():
        home = root if name == "plugin" else root / name
        state = home / ".panther-ivy"
        state.mkdir(parents=True, exist_ok=True)
        flag: dict = {"workflow": "refine", "phase": "compile"}
        if session_id:
            flag["session_id"] = session_id
        (state / "active-workflow").write_text(yaml.safe_dump(flag))
    for session_id in ("session-A", "session-B", "session-Z"):
        write_selection(tmp_path, session_id, active_group)
    return root


def test_the_module_loads_afresh_after_its_package_was_removed():
    """Any test that ran earlier in the same worker may have removed
    ``lib.workflow_state`` from the module table and left its submodules loaded.
    Every test below has to load the module in that state too.
    """
    _mod()
    del sys.modules["lib.workflow_state"]

    module = _mod()

    assert "lib.workflow_state" in sys.modules
    assert module is sys.modules["lib.workflow_state.context"]


class TestJournalDestination:
    def test_an_explicit_protocol_wins(self, monkeypatch, tmp_path):
        root = _workspace(tmp_path, active_group="quic", flags={}, dirs=("bgp", "quic"))
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        assert _mod().journal_destination("bgp") == str(root / "bgp")

    def test_an_unknown_protocol_is_none_not_a_guess(self, monkeypatch, tmp_path):
        _workspace(tmp_path, active_group="bgp", flags={"bgp": None}, dirs=("bgp",))
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        assert _mod().journal_destination("nonexistent") is None

    def test_plugin_names_the_protocol_testing_root(self, monkeypatch, tmp_path):
        """06 ruling 5: the plugin home is the root's own ``.panther-ivy/``."""
        root = _workspace(tmp_path, active_group="bgp", flags={}, dirs=("bgp",))
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        mod = _mod()
        assert mod.journal_destination(mod.PLUGIN_HOME) == str(root)

    def test_this_sessions_own_flag_beats_a_wrong_active_group(
        self, monkeypatch, tmp_path
    ):
        root = _workspace(
            tmp_path,
            active_group="quic",
            flags={"bgp": "session-A", "quic": "session-B"},
        )
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        mod = _mod()
        assert mod.journal_destination(session_id="session-A") == str(root / "bgp")
        assert mod.journal_destination(session_id="session-B") == str(root / "quic")

    def test_no_input_resolves_nothing_even_with_one_flag(self, monkeypatch, tmp_path):
        """The scan and the root tail are gone: a writer that names nothing
        and owns nothing is not filed by what someone last selected.
        """
        _workspace(tmp_path, active_group="bgp", flags={"bgp": None})
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        assert _mod().journal_destination() is None

    def test_active_group_is_never_a_destination(self, monkeypatch, tmp_path):
        """A session that owns no flag gets nothing, however the workspace is set."""
        _workspace(tmp_path, active_group="bgp", flags={"bgp": "session-B"})
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        assert _mod().journal_destination(session_id="session-Z") is None

    def test_an_artifact_path_is_never_consulted(self, monkeypatch, tmp_path):
        """A minip workflow judging a bgp file files in minip (06's scenario S1).

        There is no artifact parameter any more; this pins that the session's
        flag decides even when the workspace and the file both say bgp.
        """
        root = _workspace(
            tmp_path, active_group="bgp", flags={"minip": "session-A"}, dirs=("bgp",)
        )
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        mod = _mod()
        assert mod.journal_destination(session_id="session-A") == str(root / "minip")
        assert "artifact" not in mod.journal_destination.__code__.co_varnames

    def test_a_session_with_flags_in_two_homes_resolves_nothing(
        self, monkeypatch, tmp_path
    ):
        """06 ruling 7 -- one session, one flag -- is applied by the stamp hook;
        a resolver that meets two matches refuses rather than guesses.
        """
        _workspace(
            tmp_path, active_group="bgp", flags={"bgp": "session-A", "quic": "session-A"}
        )
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        assert _mod().journal_destination(session_id="session-A") is None

    def test_this_sessions_flag_in_the_plugin_home(self, monkeypatch, tmp_path):
        root = _workspace(
            tmp_path, active_group="bgp", flags={"plugin": "session-A"}, dirs=("bgp",)
        )
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        assert _mod().journal_destination(session_id="session-A") == str(root)

    def test_no_protocol_testing_dir_is_none(self, monkeypatch, tmp_path):
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        monkeypatch.chdir(tmp_path)
        assert _mod().journal_destination("bgp") is None


class TestFindActiveFlags:
    def test_sees_every_home_including_the_plugin_home(self, monkeypatch, tmp_path):
        """06 ruling 8: readers sweep every home. The plugin home is a dot-name
        every directory scan skips, so the finder checks the root itself.
        """
        root = _workspace(
            tmp_path,
            active_group="quic",
            flags={"bgp": None, "apt": "session-A", "plugin": "session-B"},
            dirs=("quic",),
        )
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        assert _mod().find_active_flags() == [
            str(root / "apt"),
            str(root / "bgp"),
            str(root),
        ]

    def test_ignores_homes_without_a_flag(self, monkeypatch, tmp_path):
        root = _workspace(tmp_path, active_group="bgp", flags={"bgp": None}, dirs=("quic",))
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        assert _mod().find_active_flags() == [str(root / "bgp")]

    def test_empty_without_protocol_testing(self, monkeypatch, tmp_path):
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        monkeypatch.chdir(tmp_path)
        assert _mod().find_active_flags() == []


class TestWorkflowContextCurrent:
    def test_resolves_by_the_sessions_flag(self, monkeypatch, tmp_path):
        root = _workspace(tmp_path, active_group="quic", flags={"bgp": "session-A"})
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        ctx = _mod().WorkflowContext.current(session_id="session-A")
        assert ctx is not None
        assert ctx.protocol_dir == str(root / "bgp")
        assert ctx.session_id == "session-A"

    def test_bare_resolution_is_none(self, monkeypatch, tmp_path):
        _workspace(tmp_path, active_group="bgp", flags={"bgp": None})
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path))
        assert _mod().WorkflowContext.current() is None


def test_home_label_names_the_plugin_home(tmp_path):
    mod = _mod()
    root = tmp_path / "protocol-testing"
    assert mod.home_label(str(root)) == mod.PLUGIN_HOME
    assert mod.home_label(str(root / "bgp")) == "bgp"


class TestProtocolFromPath:
    """``protocol_from_path`` outlives the resolver it used to feed.

    It is no longer a destination input (no writer files by an artifact's
    path), but the drift hooks still use it to name the protocol a call is
    *about*, so its lexical contract is pinned here rather than left to the
    drift suite alone.
    """

    @pytest.mark.parametrize(
        "path,expected",
        [
            ("protocol-testing/bgp/bgp_stack/x.ivy", "bgp"),
            ("/abs/protocol-testing/quic/quic_tests/t.ivy", "quic"),
            ("protocol-testing/bgp", "bgp"),
            ("protocol-testing", None),
            ("protocol-testing/", None),
            ("some/other/path.ivy", None),
            ("", None),
            ("git commit -m 'protocol-testing'", None),
            # A dotfile directly under protocol-testing/ is not a protocol.
            ("protocol-testing/.hidden/x.ivy", None),
        ],
    )
    def test_lexical_extraction(self, path, expected):
        assert _mod().protocol_from_path(path) == expected


# --- The guard: no journal writer may resolve its home bare ------------------
#
# A writer resolves by explicit protocol or by the flag its session owns, and
# a bare `WorkflowContext.current()` / `journal_destination()` now yields None
# -- so a writer calling it bare can never file anything, silently. The way
# the pre-16 defect was under-fixed is instructive: the first pass corrected
# the two writers it knew about and called it closed while five more still
# resolved through the workspace setting. So this scans rather than trusting:
# every module that writes the journal or the flag must hand the resolver at
# least one argument.

_WRITE_CALLS = frozenset(
    {"append_journal_event", "stamp_workflow_session", "clear_active_workflow"}
)
_RESOLVERS = frozenset({"current", "journal_destination"})


def _calls(tree: ast.Module, name: str) -> list[ast.Call]:
    found: list[ast.Call] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name) and func.id == name:
            found.append(node)
        elif isinstance(func, ast.Attribute) and func.attr == name:
            found.append(node)
    return found


def test_every_journal_writer_hands_the_resolver_an_input():
    scripts = PLUGIN_ROOT / "hooks" / "scripts"
    bare: list[str] = []
    for path in sorted(scripts.rglob("*.py")):
        if "/lib/" in str(path):
            continue
        tree = ast.parse(path.read_text())
        if not any(_calls(tree, w) for w in _WRITE_CALLS):
            continue
        for resolver in _RESOLVERS:
            for call in _calls(tree, resolver):
                if not call.args and not call.keywords:
                    bare.append(f"{path.relative_to(scripts)}:{call.lineno}")
    assert not bare, (
        "journal writers resolving their home bare (they can never file a row): "
        + ", ".join(bare)
    )
