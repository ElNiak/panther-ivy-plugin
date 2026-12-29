"""lib/side_state: the interface is the test surface.

Every assertion here goes through side_state(...) and a catalogue slot. Nothing
reaches into _store's internals except _maybe_rotate, which is an internal
seam tested with small numbers because HOOK_EVENTS declares 5 MiB.
"""

import importlib
import json
import os
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_HOOK_SCRIPTS_DIR = str(Path(__file__).resolve().parents[1] / "hooks" / "scripts")
if _HOOK_SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _HOOK_SCRIPTS_DIR)

from lib.side_state import (  # noqa: E402
    ALL_SLOTS,
    CRASH_NOTICED,
    DELETE,
    DISPATCH_REGISTRY,
    GATE_TALLY,
    HOOK_DEDUP,
    HOOK_EVENTS,
    HOOK_OUTCOMES,
    INDEXING_DENY,
    INJECTIONS,
    MCP_HEALTH,
    PLAN_APPROVED,
    SESSION_ACTIVITY,
    SESSION_SUMMARY,
    Kind,
    Slot,
    sessions_root,
    side_state,
    side_state_from_stdin,
)
from lib.side_state import _store  # noqa: E402

PAYLOAD = {"session_id": "sess-A"}


def _io():
    """The live ``lib.hook_utils.io``, resolved on every call.

    Other test files, ``test_hook_utils.py`` among them, drop ``lib.hook_utils``
    (and ``lib.hook_utils.io`` with it) in a fixture teardown for good, and xdist
    can put them in this worker ahead of this file. ``_store._warn`` imports
    ``push_warning`` lazily, so it always pushes into whatever module object
    ``sys.modules`` holds *now*; a module-level
    ``from lib.hook_utils.io import drain_warnings`` here would keep draining
    the object that was current at collection, which after such a drop is a
    buffer ``_store`` does not write to. Every warning assertion in this file
    then read ``[]``. Resolve it per call and both sides meet on the same object.

    Same reasoning for ``_last_stdin``: ``side_state_from_stdin`` reads it off
    the module it resolves at call time, so a test must patch that one.
    """
    return importlib.import_module("lib.hook_utils.io")


def _drain():
    """Drain the warning buffer ``_store`` is writing to right now."""
    return _io().drain_warnings()


# No test file leaves a second copy of `lib.side_state` or `lib.side_state._store`
# behind: `test_tree_check.py` drops all of `lib` and puts it back, and the other
# files drop other modules. So the module-level `_store` binding above is stable and
# `_WARNED`/`_maybe_rotate`/`_replace_atomic` need no call-time lookup. If a test
# file starts dropping lib.side_state for good, `_store` must become a resolver like
# `_io` above.


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch):
    for var in ("IVY_SESSION_ID", "CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "IVY_WORKSPACE_ROOT"):
        monkeypatch.delenv(var, raising=False)
    _drain()
    # Warn-once is process-scoped by contract, and one pytest process runs
    # every case here: without this, the second test to provoke a given
    # warning sees it already spent and its assertion fails for the wrong
    # reason. The store's own dedup is asserted directly in TestKey.
    _store._WARNED.clear()


def _root(tmp_path: Path) -> Path:
    """The Session folder of ``PAYLOAD``'s session, where conftest redirects it."""
    return tmp_path / "observability" / "sessions" / "sess-A"


def _nothing_kept() -> bool:
    """No file under the redirected observability root, for any session."""
    obs = Path(os.environ["IVY_OBSERVABILITY_DIR"])
    return not obs.exists() or not any(obs.rglob("*"))


class TestKey:
    def test_payload_key_lands_under_its_own_directory(self, tmp_path):
        st = side_state(PAYLOAD)
        assert st.session_key == "sess-A"
        assert st.key_from_payload is True
        assert st.touch(SESSION_ACTIVITY).applied
        assert (_root(tmp_path) / "session-activity").exists()

    def test_unknown_key_writes_nothing_and_reads_absent(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        st = side_state({})
        assert st.session_key is None
        assert st.touch(SESSION_ACTIVITY).applied is False
        assert st.increment(INDEXING_DENY).applied is False
        assert st.update(HOOK_DEDUP, lambda d: {"k": "v"}).applied is False
        assert st.append(GATE_TALLY, "g0", "SOUND").applied is False
        assert st.update(DISPATCH_REGISTRY, lambda _: "t", key="n").applied is False
        assert st.append_record(INJECTIONS, {"a": 1}) is False
        assert st.read(SESSION_ACTIVITY) is None
        assert st.read(GATE_TALLY) == {}
        assert _nothing_kept()
        warnings = _drain()
        assert any("[ivy-side-state]" in w and "session unknown" in w for w in warnings)

    def test_a_key_the_payload_did_not_name_writes_nothing_and_reads_absent(
        self, tmp_path, monkeypatch
    ):
        """The environment names a peer and the payload names nobody.

        The peer's slots are the peer's: this handle reads none of them and
        writes into none of them, transient or record, through every verb.
        """
        peer = side_state({"session_id": "sess-PEER"})
        assert peer.touch(SESSION_ACTIVITY).applied
        assert peer.append_record(INJECTIONS, {"peer": 1})
        assert peer.update(SESSION_SUMMARY, lambda _: "the peer's summary").applied
        assert peer.append(GATE_TALLY, "g0", "SOUND").applied
        _drain()
        before = {str(p): p.read_bytes() for p in sorted(tmp_path.rglob("*")) if p.is_file()}

        monkeypatch.setenv("IVY_SESSION_ID", "sess-PEER")
        st = side_state({})
        assert st.session_key == "sess-PEER" and st.key_from_payload is False

        assert st.read(SESSION_ACTIVITY) is None
        assert st.read(SESSION_SUMMARY) is None
        assert st.read(GATE_TALLY) == {}
        assert st.path(INJECTIONS) is None
        assert st.path(SESSION_SUMMARY) is None
        assert st.touch(SESSION_ACTIVITY).applied is False
        assert st.increment(INDEXING_DENY).applied is False
        assert st.update(HOOK_DEDUP, lambda d: {"k": "v"}).applied is False
        assert st.append(GATE_TALLY, "g0", "SOUND").applied is False
        assert st.update(DISPATCH_REGISTRY, lambda _: "t", key="n").applied is False
        assert st.update(SESSION_SUMMARY, lambda _: "mine").applied is False
        assert st.append_record(INJECTIONS, {"a": 1}) is False

        after = {str(p): p.read_bytes() for p in sorted(tmp_path.rglob("*")) if p.is_file()}
        assert after == before
        lines = [w for w in _drain() if "[ivy-side-state]" in w]
        assert lines and all("names no session" in w for w in lines), lines
        assert len([w for w in lines if "session-activity:" in w]) == 1, lines

    @pytest.mark.parametrize("value", ["", "None", "null", "unknown"])
    def test_an_absent_payload_value_does_not_open_the_ambient_session(
        self, tmp_path, monkeypatch, value
    ):
        """``payload_session_id``'s absent values name no session, so they open none."""
        monkeypatch.setenv("IVY_SESSION_ID", "sess-PEER")
        st = side_state({"session_id": value})
        assert st.key_from_payload is False
        assert st.touch(SESSION_ACTIVITY).applied is False
        assert st.append_record(INJECTIONS, {"a": 1}) is False
        assert st.read(SESSION_ACTIVITY) is None
        assert st.path(INJECTIONS) is None
        assert _nothing_kept()
        assert any("names no session" in w for w in _drain())

    def test_a_json_null_session_id_is_not_a_payload_key(self, tmp_path, monkeypatch):
        """Ruling 15: the store's key predicate is the resolver's, not a second one.

        ``key_from_payload`` used to be ``bool(str(payload.get("session_id", "")).strip())``,
        and ``str(None)`` is ``"None"`` -- truthy. A JSON-null therefore looked like a
        trusted payload key, and every such session shared one directory.
        """
        session_mod = importlib.import_module("lib.hook_utils.session")
        for var in ("IVY_SESSION_ID", "CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID"):
            monkeypatch.delenv(var, raising=False)
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            session_mod,
            "read_workspace_session_file",
            lambda root, session_dir="/tmp": None,
        )

        st = side_state({"session_id": None})

        assert st.key_from_payload is False
        assert st.session_key is None

    def test_unsafe_characters_in_the_key_are_replaced(self, tmp_path):
        st = side_state({"session_id": "a/b c"})
        assert st.session_key == "a_b_c"

    def test_one_warning_per_slot_per_process_not_per_handle(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        side_state({}).touch(SESSION_ACTIVITY)
        side_state({}).touch(SESSION_ACTIVITY)
        lines = [w for w in _drain() if "[ivy-side-state]" in w]
        assert len(lines) == 1, lines


class TestWhereATransientIsKept:
    """A transient is kept in the session's Session folder, beside the records.

    One folder, whichever of the resolver's three branches gives it: the
    ``IVY_OBSERVABILITY_DIR`` override, the workspace root, or the temp
    directory when there is neither. One corner is refused, and only for a
    transient: with no override and no workspace root, a temp directory that
    is the working directory would put session scratch into whatever tree the
    hook was started in.
    """

    @staticmethod
    def _no_override_no_root(monkeypatch, cwd: Path, temp: Path) -> None:
        """Leave the resolver its last branch: the temp directory ``temp``, from ``cwd``."""
        from lib.workspace_root import resolve_workspace_root

        monkeypatch.delenv("IVY_OBSERVABILITY_DIR", raising=False)
        monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
        cwd.mkdir(parents=True, exist_ok=True)
        temp.mkdir(parents=True, exist_ok=True)
        monkeypatch.chdir(cwd)
        monkeypatch.setattr(tempfile, "tempdir", str(temp))
        assert resolve_workspace_root() is None, "precondition: no marker above tmp_path"

    def test_it_is_in_the_session_folder_beside_the_records(self, tmp_path):
        st = side_state(PAYLOAD)
        assert st.touch(SESSION_ACTIVITY).applied
        assert st.append_record(INJECTIONS, {"a": 1})

        assert (_root(tmp_path) / "session-activity").exists()
        assert st.path(INJECTIONS) == _root(tmp_path) / "injections.jsonl"

    def test_the_keyed_kinds_are_directories_at_its_top_level(self, tmp_path):
        st = side_state(PAYLOAD)
        st.append(GATE_TALLY, "g0", "SOUND")
        st.update(DISPATCH_REGISTRY, lambda _: "ivy-refiner-agent", key="worker")

        assert (_root(tmp_path) / "gate-tally" / "g0.json").is_file()
        assert (_root(tmp_path) / "agent-dispatch" / "worker").is_file()

    def test_it_follows_the_observability_override(self, tmp_path, monkeypatch):
        monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path / "elsewhere"))

        assert side_state(PAYLOAD).touch(SESSION_ACTIVITY).applied

        assert (tmp_path / "elsewhere" / "sessions" / "sess-A" / "session-activity").exists()
        assert not (tmp_path / "observability").exists()

    def test_it_follows_the_workspace_root(self, tmp_path, monkeypatch):
        monkeypatch.delenv("IVY_OBSERVABILITY_DIR")
        monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(tmp_path / "ws"))

        assert side_state(PAYLOAD).touch(SESSION_ACTIVITY).applied

        folder = tmp_path / "ws" / ".observability" / "sessions" / "sess-A"
        assert (folder / "session-activity").exists()

    def test_with_no_workspace_root_it_is_in_the_temp_fallback(self, tmp_path, monkeypatch):
        self._no_override_no_root(monkeypatch, tmp_path / "somewhere", tmp_path / "tmp")

        assert side_state(PAYLOAD).touch(SESSION_ACTIVITY).applied

        folder = tmp_path / "tmp" / f"ivy-observability-{os.getuid()}" / "sessions" / "sess-A"
        assert (folder / "session-activity").exists()
        assert not (tmp_path / "tmp" / "claude-ivy").exists()

    def test_a_temp_directory_that_is_the_working_directory_is_refused(self, tmp_path, monkeypatch):
        """The corner: nothing is written, one warning says so, and a record still is."""
        here = tmp_path / "here"
        self._no_override_no_root(monkeypatch, here, here)
        st = side_state(PAYLOAD)

        assert st.touch(SESSION_ACTIVITY).applied is False
        assert st.increment(INDEXING_DENY).applied is False
        assert st.read(SESSION_ACTIVITY) is None
        assert st.start_launch() == []
        assert not any(here.iterdir()), "session scratch reached the working directory"
        lines = [w for w in _drain() if "[ivy-side-state]" in w and "session-activity" in w]
        assert len(lines) == 1 and "working directory" in lines[0], lines

        assert st.append_record(INJECTIONS, {"a": 1}) is True
        assert (here / f"ivy-observability-{os.getuid()}" / "sessions" / "sess-A" / "injections.jsonl").is_file()

    @pytest.mark.parametrize("branch", ["override", "workspace root"])
    def test_the_corner_is_the_temp_fallback_alone(self, tmp_path, monkeypatch, branch):
        """A folder the override or a workspace root gives is never refused."""
        here = tmp_path / "here"
        self._no_override_no_root(monkeypatch, here, here)
        if branch == "override":
            monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(here / "obs"))
            folder = here / "obs" / "sessions" / "sess-A"
        else:
            monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(here))
            folder = here / ".observability" / "sessions" / "sess-A"

        assert side_state(PAYLOAD).touch(SESSION_ACTIVITY).applied
        assert (folder / "session-activity").exists()

    def test_the_old_root_variable_is_not_read(self, tmp_path, monkeypatch):
        monkeypatch.setenv("IVY_SIDE_STATE_ROOT", str(tmp_path / "old-root"))

        assert side_state(PAYLOAD).touch(SESSION_ACTIVITY).applied

        assert (_root(tmp_path) / "session-activity").exists()
        assert not (tmp_path / "old-root").exists()
        assert not hasattr(_store, "transient_root")


class TestSessionFolder:
    """``session_folder()``: the folder for a per-session file that is not a slot.

    The Question record is such a file: its writer owns the file's name, rows
    and rotation, and asks the handle for the folder alone.
    """

    def test_it_is_the_folder_a_record_is_filed_in(self, tmp_path):
        st = side_state(PAYLOAD)

        assert st.session_folder() == _root(tmp_path)
        assert st.session_folder() == st.path(INJECTIONS).parent

    def test_it_is_filed_under_the_stores_own_key(self, tmp_path):
        folder = side_state({"session_id": "a/b c"}).session_folder()

        assert folder == tmp_path / "observability" / "sessions" / "a_b_c"

    @pytest.mark.parametrize("payload", [{}, {"session_id": "unknown"}, None])
    def test_a_payload_that_names_no_session_gets_none(self, tmp_path, monkeypatch, payload):
        """Whatever the environment names: an ambient id can be another session's."""
        monkeypatch.setenv("IVY_SESSION_ID", "sess-PEER")

        assert side_state(payload).session_folder() is None

    def test_it_creates_nothing_and_pushes_no_warning(self, tmp_path, monkeypatch):
        """The caller says what happened; the store's own warnings each name a slot."""
        monkeypatch.setenv("IVY_SESSION_ID", "sess-PEER")

        assert side_state({}).session_folder() is None
        assert side_state(PAYLOAD).session_folder() is not None

        assert [w for w in _drain() if "[ivy-side-state]" in w] == []
        assert _nothing_kept()

    def test_it_is_given_where_a_transient_is_refused(self, tmp_path, monkeypatch):
        """The temp directory that is the working directory: a record is still filed."""
        here = tmp_path / "here"
        TestWhereATransientIsKept._no_override_no_root(monkeypatch, here, here)

        folder = side_state(PAYLOAD).session_folder()

        assert folder == here / f"ivy-observability-{os.getuid()}" / "sessions" / "sess-A"


class TestChange:
    def test_previous_none_means_absent_and_empty_list_does_not(self, tmp_path):
        st = side_state(PAYLOAD)
        first = st.update(GATE_TALLY, lambda v: [] if v is None else v, key="g0")
        assert first == (True, None, [])
        second = st.update(GATE_TALLY, lambda v: [] if v is None else v, key="g0")
        assert second.applied and second.previous == [] and second.current == []

    def test_delete_sentinel_removes_and_none_is_refused(self, tmp_path):
        st = side_state(PAYLOAD)
        st.update(HOOK_DEDUP, lambda d: {"a": 1})
        refused = st.update(HOOK_DEDUP, lambda d: None)
        assert refused.applied is False and refused.current == {"a": 1}
        assert any("returned None" in w for w in _drain())
        gone = st.update(HOOK_DEDUP, lambda d: DELETE)
        assert gone == (True, {"a": 1}, None)
        assert st.read(HOOK_DEDUP) is None
        assert st.update(HOOK_DEDUP, lambda d: DELETE) == (True, None, None)

    def test_wrong_type_for_the_kind_is_refused(self, tmp_path):
        st = side_state(PAYLOAD)
        assert st.update(HOOK_DEDUP, lambda d: ["not", "a", "dict"]).applied is False
        assert st.update(INDEXING_DENY, lambda n: "3").applied is False
        assert st.read(HOOK_DEDUP) is None

    def test_fn_exceptions_propagate(self, tmp_path):
        st = side_state(PAYLOAD)
        with pytest.raises(RuntimeError):
            st.update(HOOK_DEDUP, lambda d: (_ for _ in ()).throw(RuntimeError("boom")))

    def test_an_oserror_from_fn_propagates_and_is_not_blamed_on_the_slot(self, tmp_path):
        """The caller's own file error must not be reported as this slot's."""
        st = side_state(PAYLOAD)
        st.update(HOOK_DEDUP, lambda d: {"a": 1})

        def reads_something_else(previous):
            raise PermissionError(1, "Operation not permitted", "the caller's own file")

        with pytest.raises(PermissionError):
            st.update(HOOK_DEDUP, reads_something_else)
        assert st.read(HOOK_DEDUP) == {"a": 1}
        assert not any("[ivy-side-state]" in w for w in _drain())

    def test_a_failed_write_reports_the_value_it_read(self, tmp_path, monkeypatch):
        st = side_state(PAYLOAD)
        st.update(HOOK_DEDUP, lambda d: {"a": 1})

        def no_space(path, payload):
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(_store, "_replace_atomic", no_space)
        assert st.update(HOOK_DEDUP, lambda d: {"a": 2}) == (False, {"a": 1}, {"a": 1})

    def test_an_interrupted_write_leaves_no_file(self, tmp_path, monkeypatch):
        """A ``KeyboardInterrupt`` is no ``Exception``, and the file is there by then."""
        st = side_state(PAYLOAD)
        assert st.update(HOOK_DEDUP, lambda d: {"a": 1}).applied
        folder = _store.transient_folder(st.session_key)
        before = sorted(folder.iterdir())

        def interrupted(fd):
            assert len(list(folder.iterdir())) == len(before) + 1
            raise KeyboardInterrupt

        monkeypatch.setattr(os, "fsync", interrupted)
        with pytest.raises(KeyboardInterrupt):
            st.update(HOOK_DEDUP, lambda d: {"a": 2})
        assert sorted(folder.iterdir()) == before
        assert st.read(HOOK_DEDUP) == {"a": 1}

    def test_a_value_is_written_for_its_owner_alone(self, tmp_path):
        st = side_state(PAYLOAD)
        umask = os.umask(0)
        try:
            assert st.update(HOOK_DEDUP, lambda d: {"a": 1}).applied
        finally:
            os.umask(umask)
        path = _store.transient_folder(st.session_key) / HOOK_DEDUP.name
        assert path.stat().st_mode & 0o777 == 0o600

    def test_reentrancy_inside_fn_is_declined(self, tmp_path):
        st = side_state(PAYLOAD)
        seen = {}

        def nested(d):
            # A FRESH handle, because the guard is per-process: with per-handle
            # state this call sailed through and blocked forever on the second
            # LOCK_EX of the same slot in the same process.
            # An assert in here would raise out of update (fn exceptions
            # propagate by design); capture and assert afterwards instead.
            seen["inner"] = side_state(PAYLOAD).increment(INDEXING_DENY)
            return {"ok": True}

        assert st.update(HOOK_DEDUP, nested).applied
        assert seen["inner"].applied is False
        assert st.read(INDEXING_DENY) is None
        assert any("re-entrant" in w for w in _drain())


class TestKinds:
    def test_flag(self, tmp_path):
        st = side_state(PAYLOAD)
        assert st.read(SESSION_ACTIVITY) is None
        assert st.touch(SESSION_ACTIVITY) == (True, None, True)
        assert st.touch(SESSION_ACTIVITY) == (True, True, True)
        assert st.update(SESSION_ACTIVITY, lambda _: False) == (True, True, None)

    def test_counter(self, tmp_path):
        st = side_state(PAYLOAD)
        assert st.increment(INDEXING_DENY) == (True, None, 1)
        assert st.increment(INDEXING_DENY, by=4).current == 5
        assert st.read(INDEXING_DENY) == 5
        assert (_root(tmp_path) / "indexing-deny-count").read_text() == "5"

    def test_document_ttl_by_mtime(self, tmp_path):
        st = side_state(PAYLOAD)
        st.update(MCP_HEALTH, lambda d: {"consecutive_failures": 2})
        assert st.read(MCP_HEALTH) == {"consecutive_failures": 2}
        path = _root(tmp_path) / "mcp-health-state.json"
        old = time.time() - 301
        os.utime(path, (old, old))
        assert st.read(MCP_HEALTH) is None
        bumped = st.update(MCP_HEALTH, lambda d: {"consecutive_failures": (d or {}).get("consecutive_failures", 0) + 1})
        assert bumped == (True, None, {"consecutive_failures": 1})

    def test_document_value_json_cannot_serialise_is_stringified(self, tmp_path):
        st = side_state(PAYLOAD)
        stamp = datetime(2026, 9, 16, 12, 0, 0)
        assert st.update(HOOK_DEDUP, lambda d: {"seen_at": stamp}).applied is True
        assert st.read(HOOK_DEDUP) == {"seen_at": str(stamp)}

    def test_text_is_stored_as_written_and_named_by_path(self, tmp_path):
        """``Kind.TEXT`` (style-composition ticket 10): a document a person reads.

        Stored verbatim -- not JSON, which is the one thing ``DOCUMENT`` cannot
        avoid -- and ``path()`` names it, since its writer tells the reader
        where it is. A record, so it lives with the session's observability.
        """
        st = side_state(PAYLOAD)
        text = "# Session summary\n\n- a line with {braces} and \"quotes\"\n"
        assert st.update(SESSION_SUMMARY, lambda _: text).applied is True
        path = st.path(SESSION_SUMMARY)
        assert path is not None and path.read_text() == text
        assert path.parent.parent == sessions_root()
        assert st.read(SESSION_SUMMARY) == text

    def test_text_refuses_a_non_string(self, tmp_path):
        st = side_state(PAYLOAD)
        assert st.update(SESSION_SUMMARY, lambda _: {"not": "text"}).applied is False
        assert st.read(SESSION_SUMMARY) is None

    def test_corrupt_document_reads_as_absent(self, tmp_path):
        st = side_state(PAYLOAD)
        st.update(HOOK_DEDUP, lambda d: {"a": 1})
        (_root(tmp_path) / "hook-dedup.json").write_text("{not json")
        assert st.read(HOOK_DEDUP) is None
        assert any("corrupt" in w for w in _drain())

    @pytest.mark.parametrize(
        ("slot", "key", "name"),
        [
            (INDEXING_DENY, None, "indexing-deny-count"),
            (HOOK_DEDUP, None, "hook-dedup.json"),
            (SESSION_SUMMARY, None, "session-summary.md"),
            (DISPATCH_REGISTRY, "rf", "agent-dispatch/rf"),
            (GATE_TALLY, "g1", "gate-tally/g1.json"),
        ],
        ids=["counter", "document", "text", "keyed-set", "tally"],
    )
    def test_bytes_that_are_no_text_read_as_absent_in_every_kind(
        self, tmp_path, slot, key, name
    ):
        """The read says so and never raises, so a damaged file crashes no hook."""
        path = _root(tmp_path) / name
        path.parent.mkdir(parents=True)
        path.write_bytes(b"\xff\xfe\x00")
        st = side_state(PAYLOAD)
        assert st.read(slot, key=key) is None
        assert any(f"{path} is corrupt" in warning for warning in _drain())
        if key is not None:
            assert st.read(slot) == {}

    def test_keyed_set(self, tmp_path):
        st = side_state(PAYLOAD)
        assert st.update(DISPATCH_REGISTRY, lambda _: "ivy-refiner-agent", key="rf").applied
        assert st.read(DISPATCH_REGISTRY, key="rf") == "ivy-refiner-agent"
        assert st.read(DISPATCH_REGISTRY, key="missing") is None
        assert st.read(DISPATCH_REGISTRY) == {"rf": "ivy-refiner-agent"}
        assert st.update(DISPATCH_REGISTRY, lambda _: "x").applied is False  # key required

    def test_tally(self, tmp_path):
        st = side_state(PAYLOAD)
        assert st.append(GATE_TALLY, "g0", "SOUND") == (True, None, ["SOUND"])
        assert st.append(GATE_TALLY, "g0", "UNSOUND").current == ["SOUND", "UNSOUND"]
        st.append(GATE_TALLY, "g6", "ABSTAIN")
        assert st.read(GATE_TALLY) == {"g0": ["SOUND", "UNSOUND"], "g6": ["ABSTAIN"]}
        assert st.update(GATE_TALLY, lambda _: DELETE, key="g0").applied
        assert st.read(GATE_TALLY) == {"g6": ["ABSTAIN"]}
        # Brief wrote `p.suffix == ".lock"`; read() keys are str (the line
        # above compares them to str literals), so that raised AttributeError.
        # Same intent, str spelling: no .lock sidecar leaks into a tally read.
        assert not any(p.endswith(".lock") for p in st.read(GATE_TALLY).keys())

    def test_append_log_is_write_only_and_records_go_to_the_record_root(self, tmp_path):
        st = side_state(PAYLOAD)
        assert st.append_record(INJECTIONS, {"event": "x", "bytes": 3}) is True
        path = st.path(INJECTIONS)
        assert path == Path(os.environ["IVY_OBSERVABILITY_DIR"]) / "sessions" / "sess-A" / "injections.jsonl"
        assert [json.loads(line) for line in path.read_text().splitlines()] == [{"event": "x", "bytes": 3}]
        assert st.read(INJECTIONS) is None
        assert st.update(INJECTIONS, lambda _: {}).applied is False
        assert st.append_record(HOOK_DEDUP, {"a": 1}) is False
        assert st.path(HOOK_DEDUP) is None
        assert sessions_root() == Path(os.environ["IVY_OBSERVABILITY_DIR"]) / "sessions"

    def test_a_row_of_any_size_is_written_whole_without_a_warning(self, tmp_path):
        """No row size is checked: a large row is appended whole, and nothing is said.

        One row of several KB, and one whose UTF-8 bytes pass 1 KB while its
        characters do not; each is read back whole.
        """
        st = side_state(PAYLOAD)
        rows = [{"blob": "x" * 6000}, {"blob": "é" * 700}]
        for row in rows:
            assert st.append_record(HOOK_EVENTS, row) is True
        lines = st.path(HOOK_EVENTS).read_text(encoding="utf-8").splitlines()
        assert [json.loads(line) for line in lines] == rows
        assert len(lines[1].encode("utf-8")) > 1024 > len(lines[1])
        assert _drain() == []


class TestRotation:
    def test_maybe_rotate_shifts_backups_and_renames_current(self, tmp_path):
        target = tmp_path / "events.jsonl"
        target.write_text("a" * 100)
        (tmp_path / "events.jsonl.1").write_text("old1")
        (tmp_path / "events.jsonl.2").write_text("old2")
        _store._maybe_rotate(target, max_bytes=50, backups=2)
        assert not target.exists()
        assert (tmp_path / "events.jsonl.1").read_text() == "a" * 100
        assert (tmp_path / "events.jsonl.2").read_text() == "old1"
        assert not (tmp_path / "events.jsonl.3").exists()

    def test_below_threshold_is_untouched(self, tmp_path):
        target = tmp_path / "events.jsonl"
        target.write_text("tiny")
        _store._maybe_rotate(target, max_bytes=50, backups=2)
        assert target.read_text() == "tiny"


class TestPerLaunchSlots:
    """A slot that describes a launch's servers starts afresh at each new launch.

    The indexing gate's denial counter and the MCP health strikes are the two.
    Everything else a session keeps is the conversation's, and a new launch
    reads it back as the previous one left it.
    """

    def test_the_two_server_slots_are_declared_per_launch(self):
        assert [slot.name for slot in ALL_SLOTS if slot.per_launch] == [
            "indexing-deny-count",
            "mcp-health-state.json",
        ]

    def test_a_new_launch_clears_them_and_names_what_was_there(self, tmp_path):
        st = side_state(PAYLOAD)
        st.increment(INDEXING_DENY)
        st.update(MCP_HEALTH, lambda _: {"strikes": 2})

        cleared = side_state(PAYLOAD).start_launch()

        assert cleared == ["indexing-deny-count", "mcp-health-state.json"]
        assert st.read(INDEXING_DENY) is None
        assert st.read(MCP_HEALTH) is None

    def test_only_what_was_there_is_named(self, tmp_path):
        st = side_state(PAYLOAD)
        st.increment(INDEXING_DENY)

        assert st.start_launch() == ["indexing-deny-count"]
        assert st.start_launch() == []

    def test_the_other_slots_are_read_back_as_left(self, tmp_path):
        st = side_state(PAYLOAD)
        st.touch(SESSION_ACTIVITY)
        st.update(HOOK_DEDUP, lambda _: {"k": "v"})
        st.append(GATE_TALLY, "g0", "SOUND")
        st.update(DISPATCH_REGISTRY, lambda _: "ivy-refiner-agent", key="worker")
        st.update(PLAN_APPROVED, lambda _: {"ts": "t"})
        st.increment(INDEXING_DENY)

        st.start_launch()

        assert st.read(SESSION_ACTIVITY) is True
        assert st.read(HOOK_DEDUP) == {"k": "v"}
        assert st.read(GATE_TALLY) == {"g0": ["SOUND"]}
        assert st.read(DISPATCH_REGISTRY) == {"worker": "ivy-refiner-agent"}
        assert st.read(PLAN_APPROVED) == {"ts": "t"}

    def test_a_health_document_past_its_ttl_is_still_cleared_and_named(self, tmp_path):
        """It reads as absent, and it is still what the previous launch left."""
        st = side_state(PAYLOAD)
        st.update(MCP_HEALTH, lambda _: {"strikes": 3})
        document = _root(tmp_path) / "mcp-health-state.json"
        long_ago = time.time() - 600
        os.utime(document, (long_ago, long_ago))
        assert st.read(MCP_HEALTH) is None

        assert st.start_launch() == ["mcp-health-state.json"]
        assert not document.exists()

    def test_a_launch_with_nothing_to_clear_creates_nothing(self, tmp_path):
        assert side_state(PAYLOAD).start_launch() == []
        assert not _root(tmp_path).exists()

    def test_a_handle_the_payload_did_not_name_clears_nothing(self, tmp_path, monkeypatch):
        peer = side_state({"session_id": "sess-PEER"})
        peer.increment(INDEXING_DENY)
        monkeypatch.setenv("IVY_SESSION_ID", "sess-PEER")

        assert side_state({}).start_launch() == []
        assert peer.read(INDEXING_DENY) == 1

    def test_only_an_unkeyed_transient_can_be_per_launch(self):
        with pytest.raises(ValueError):
            Slot("x-launch-record", Kind.APPEND_LOG, durability="record", per_launch=True)
        with pytest.raises(ValueError):
            Slot("x-launch-keyed", Kind.TALLY, per_launch=True)


class TestNothingRemovesASlot:
    """A session's side-state lasts as long as the folder it is kept in.

    The store has no reaper, of its own session or of another's, and a slot
    cannot be declared to outlive an end that removes nothing. The two cleanup
    hooks' own tests show what a session's end and another session's start
    leave on disk.
    """

    def test_the_store_has_no_reaper(self):
        assert not hasattr(_store.SideState, "reap_own")
        assert not hasattr(_store.SideState, "reap_foreign")
        assert not hasattr(_store, "_DEFAULT_SWEEP_AGE_S")

    def test_a_slot_declares_no_survivor(self):
        assert "survives_session_end" not in Slot.__dataclass_fields__
        with pytest.raises(TypeError):
            Slot("x-surv", Kind.DOCUMENT, survives_session_end=True)

    def test_the_watermark_is_an_ordinary_transient(self):
        assert PLAN_APPROVED.durability == "transient"
        assert PLAN_APPROVED.per_launch is False


class TestFromStdin:
    def test_key_comes_from_the_payload_read_stdin_stashed(self, tmp_path, monkeypatch):
        monkeypatch.setattr(_io(), "_last_stdin", {"session_id": "sess-S"})
        st = side_state_from_stdin()
        assert st.session_key == "sess-S"
        assert st.key_from_payload is True
        assert st.touch(SESSION_ACTIVITY).applied
        folder = tmp_path / "observability" / "sessions" / "sess-S"
        assert (folder / "session-activity").exists()

    def test_without_a_stashed_payload_it_warns_once_and_touches_nothing(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(_io(), "_last_stdin", None)
        st = side_state_from_stdin()
        assert st.session_key is None
        assert st.key_from_payload is False
        lines = [w for w in _drain() if "[ivy-side-state]" in w]
        assert len(lines) == 1 and "read_stdin" in lines[0], lines
        assert "environment" not in lines[0], lines

    def test_without_a_stashed_payload_an_ambient_session_is_not_written_to(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setenv("IVY_SESSION_ID", "sess-PEER")
        monkeypatch.setattr(_io(), "_last_stdin", None)
        st = side_state_from_stdin()
        assert st.key_from_payload is False
        assert st.touch(SESSION_ACTIVITY).applied is False
        assert _nothing_kept()


class TestSlotDeclaration:
    def test_duplicate_name_raises_at_declaration(self):
        with pytest.raises(ValueError):
            Slot("session-activity", Kind.FLAG)

    def test_invalid_combinations_raise(self):
        with pytest.raises(ValueError):
            Slot("x-ttl", Kind.FLAG, read_ttl_s=1)
        with pytest.raises(ValueError):
            Slot("x-rot", Kind.DOCUMENT, rotate=(1, 1))
        with pytest.raises(ValueError):
            Slot("bad name", Kind.FLAG)


class TestOutcomeSlots:
    """The two slots hook-review ticket 37 added, declared where every slot is.

    The outcome record outlives its session (it is the evidence a timeout
    leaves); the crash-notice dedupe does not (it only has to stop one
    session repeating one notice).
    """

    def test_hook_outcomes_is_a_rotating_record_log(self):
        assert HOOK_OUTCOMES.name == "hook-outcomes.jsonl"
        assert HOOK_OUTCOMES.kind is Kind.APPEND_LOG
        assert HOOK_OUTCOMES.durability == "record"
        assert HOOK_OUTCOMES.rotate == (5 * 1024 * 1024, 5)

    def test_crash_noticed_is_a_transient_document(self):
        assert CRASH_NOTICED.name == "crash-noticed.json"
        assert CRASH_NOTICED.kind is Kind.DOCUMENT
        assert CRASH_NOTICED.durability == "transient"
        assert CRASH_NOTICED.rotate is None

    def test_both_are_in_the_catalogue(self):
        assert HOOK_OUTCOMES in ALL_SLOTS
        assert CRASH_NOTICED in ALL_SLOTS


class TestActivitySignalsSlot:
    """The activity signals log is kept to be read later, so it is a record.

    No hook reads it back: a person opens it when a session's activity is in
    doubt. An append-log with no bound grows for as long as its folder lasts,
    so it rotates as the other record logs do.

    The import is inside each method for the reason ``TestReconcileAnchorSlot``
    gives below.
    """

    def test_it_is_a_rotating_record_log(self):
        from lib.side_state import ACTIVITY_SIGNALS

        assert ACTIVITY_SIGNALS.name == "signals.log"
        assert ACTIVITY_SIGNALS.kind is Kind.APPEND_LOG
        assert ACTIVITY_SIGNALS.durability == "record"
        assert ACTIVITY_SIGNALS.rotate == (5 * 1024 * 1024, 5)

    def test_a_row_lands_beside_the_other_records(self, tmp_path):
        from lib.side_state import ACTIVITY_SIGNALS

        st = side_state(PAYLOAD)
        assert st.append_record(ACTIVITY_SIGNALS, {"signal": "s"}) is True
        folder = Path(os.environ["IVY_OBSERVABILITY_DIR"]) / "sessions" / "sess-A"
        assert st.path(ACTIVITY_SIGNALS) == folder / "signals.log"
        assert st.path(ACTIVITY_SIGNALS).parent == st.path(HOOK_EVENTS).parent

    def test_a_full_log_rotates_at_the_next_row(self, tmp_path):
        from lib.side_state import ACTIVITY_SIGNALS

        bound = 5 * 1024 * 1024
        st = side_state(PAYLOAD)
        log = st.path(ACTIVITY_SIGNALS)
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("wb") as handle:
            # Sparse: the size reaches the bound and no byte is written.
            handle.truncate(bound)

        assert st.append_record(ACTIVITY_SIGNALS, {"signal": "after"}) is True

        assert log.with_name("signals.log.1").stat().st_size == bound
        assert [json.loads(line) for line in log.read_text().splitlines()] == [{"signal": "after"}]

    def test_the_catalogue_declares_nineteen_transients_and_five_records(self):
        # Fifteen since Workflow Navigation Landing 34 added ORCHESTRATOR_ENTERED and
        # SCOPE_COMMAND_TURN, two transient flags; sixteen since 36 added PLUGIN_COMMAND_TURN;
        # seventeen since 39 added CLASSIFICATION_OWED; eighteen with
        # CLOSED_ROUNDS, the fan-outs a resumed critic can still answer; nineteen with
        # REPORT_ASKED, the specialists asked once for their report's JSON object.
        kinds = [slot.durability for slot in ALL_SLOTS]
        assert kinds.count("transient") == 19
        assert kinds.count("record") == 5

    def test_the_issued_question_calls_are_a_keyed_transient(self):
        (slot,) = [slot for slot in ALL_SLOTS if slot.name == "issued-questions"]
        assert slot.kind.value == "keyed_set"
        assert slot.durability == "transient"
        assert not slot.per_launch


class TestReconcileAnchorSlot:
    """The slot hook-review ticket 38 added: where the last scan stopped.

    The reconciler in ``lib/hook_utils/unfinished.py`` stores the instant of
    its own last pass here, so the next pass reads a window back from it
    instead of the whole record. Transient like the crash-notice dedupe and
    for the same reason: it says something about one session's scanning, and
    a session that has ended has nothing left to scan.

    The import is inside each method on purpose. At module top a missing
    ``RECONCILE_ANCHOR`` fails *collection* of this whole file, so the RED
    run would report every side-state test as broken rather than the three
    cases that are genuinely unwritten.
    """

    def test_reconcile_anchor_is_a_transient_document(self):
        from lib.side_state import RECONCILE_ANCHOR

        assert RECONCILE_ANCHOR.name == "reconcile-anchor.json"
        assert RECONCILE_ANCHOR.kind is Kind.DOCUMENT
        assert RECONCILE_ANCHOR.durability == "transient"
        assert RECONCILE_ANCHOR.read_ttl_s is None
        assert RECONCILE_ANCHOR.rotate is None

    def test_it_is_in_the_catalogue(self):
        from lib.side_state import RECONCILE_ANCHOR

        assert RECONCILE_ANCHOR in ALL_SLOTS

    def test_it_round_trips_a_stored_instant(self, tmp_path):
        from lib.side_state import RECONCILE_ANCHOR

        store = side_state({"session_id": "anchor-sess"})
        change = store.update(RECONCILE_ANCHOR, lambda _prev: {"ts": "2026-09-22T08:00:00.000Z"})
        assert change.applied is True
        assert store.read(RECONCILE_ANCHOR) == {"ts": "2026-09-22T08:00:00.000Z"}
