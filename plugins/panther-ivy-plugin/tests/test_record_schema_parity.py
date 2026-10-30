"""The record schemas and the record lock agree across the hooks and the engine.

Determinations, tickets and efforts are written by hooks and by the engine, and
hooks never import the engine, so each repository keeps its own copy of the
schemas and of the lock: ``hooks/scripts/lib/workflow_state/record_schema.py``
and ``locking.py`` here, ``ivy_lsp/mcp/tools/record_schema.py`` and
``journal_locking.py`` there. A field, a closed value or the lock's file name
that differs between the two lets one writer produce a record the other refuses,
or take a lock the other never sees.

The engine copy is loaded from its file, under the stated-absence rule of
``tests/_parity.py``. The lock-order tests here mirror the engine's own in
``tests/test_journal_cross_process_locking.py``.
"""

from __future__ import annotations

import importlib
import runpy
import sys
from pathlib import Path
from types import ModuleType

import pytest

from tests import _parity

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

ENGINE_SCHEMA = "ivy_lsp/mcp/tools/record_schema.py"

_SHARED = (
    "RECORD_KINDS",
    "RECORD_LOCK_NAME",
    "RECORD_SCHEMA",
    "RECORD_VALUE_ENUMS",
    "PRESERVED_DIR",
    "PRESERVED_SUB_KINDS",
    "CERTIFICATION_RUNNERS",
    "NOT_VERIFIED",
    "NOT_RUN_AT_SETTLING",
    "FORBIDDEN_RUNNER",
)


def _hook_schema() -> ModuleType:
    return importlib.import_module("lib.workflow_state.record_schema")


def _locking() -> ModuleType:
    # Imported per test: other test files reload ``lib.*``, and a class taken
    # at module level could be a stale copy of the one the code raises.
    return importlib.import_module("lib.workflow_state.locking")


@pytest.fixture(scope="module")
def engine_schema() -> dict:
    return runpy.run_path(str(_parity.require_engine(ENGINE_SCHEMA)))


@pytest.mark.parametrize("name", _SHARED)
def test_the_hook_and_engine_copies_are_equal(name: str, engine_schema: dict) -> None:
    """Equality of the whole value, so a field or a closed value added on one side fails."""
    assert getattr(_hook_schema(), name) == engine_schema[name]


def test_the_id_form_is_the_same_on_both_sides(engine_schema: dict) -> None:
    assert _hook_schema().RECORD_ID_RE.pattern == engine_schema["RECORD_ID_RE"].pattern


def test_the_package_exports_the_record_lock_and_its_error() -> None:
    package = importlib.import_module("lib.workflow_state")
    locking = _locking()
    assert package.record_lock is locking.record_lock
    assert package.LockOrderError is locking.LockOrderError


def test_the_hook_record_lock_takes_the_fixed_sidecar(tmp_path: Path) -> None:
    state = tmp_path / ".panther-ivy"
    with _locking().record_lock(state):
        pass
    assert {p.name for p in state.iterdir()} == {_hook_schema().RECORD_LOCK_NAME}


def test_a_journal_append_inside_a_record_lock_hold_is_written(tmp_path: Path) -> None:
    """The order the writers use: the record lock, then the journal's inside it."""
    import yaml

    from lib.workflow_state.journal import append_journal_event

    proto = tmp_path / "protocol-testing" / "bgp"
    state = proto / ".panther-ivy"
    state.mkdir(parents=True)

    with _locking().record_lock(state):
        appended = append_journal_event(
            str(proto), "progress", {"detail": "inside"}, "refine", "1"
        )

    assert appended is not False
    entries = yaml.safe_load((state / "workflow-journal.yaml").read_text())
    assert [e["payload"]["detail"] for e in entries] == ["inside"]


def test_the_record_lock_inside_the_journal_lock_is_refused(tmp_path: Path) -> None:
    locking = _locking()
    state = tmp_path / ".panther-ivy"
    with locking.journal_lock(state / "workflow-journal.yaml"):
        with pytest.raises(locking.LockOrderError, match="journal"):
            with locking.record_lock(state):
                pass


def test_a_side_state_lock_held_around_a_record_write_is_legal(tmp_path: Path) -> None:
    """A side-state slot's lock may be held around a record write.

    ``journal_lock`` is also the side-state store's sidecar lock; only the
    journal's own sidecar orders before the record lock.
    """
    locking = _locking()
    with locking.journal_lock(tmp_path / "session" / "gate-tally.json"):
        with locking.record_lock(tmp_path / ".panther-ivy"):
            pass


def test_a_nested_record_lock_is_refused(tmp_path: Path) -> None:
    locking = _locking()
    state = tmp_path / ".panther-ivy"
    with locking.record_lock(state):
        with pytest.raises(locking.LockOrderError, match="re-entr"):
            with locking.record_lock(state):
                pass


def test_a_nested_journal_lock_is_refused(tmp_path: Path) -> None:
    locking = _locking()
    journal = tmp_path / ".panther-ivy" / "workflow-journal.yaml"
    with locking.journal_lock(journal):
        with pytest.raises(locking.LockOrderError, match="re-entr"):
            with locking.journal_lock(journal):
                pass


def test_two_journal_locks_on_different_files_may_nest(tmp_path: Path) -> None:
    locking = _locking()
    with locking.journal_lock(tmp_path / "a" / "one.yaml"):
        with locking.journal_lock(tmp_path / "b" / "two.yaml"):
            pass


def test_a_lock_left_by_an_exception_can_be_taken_again(tmp_path: Path) -> None:
    locking = _locking()
    state = tmp_path / ".panther-ivy"
    journal = state / "workflow-journal.yaml"
    for take in (lambda: locking.record_lock(state), lambda: locking.journal_lock(journal)):
        with pytest.raises(ValueError):
            with take():
                raise ValueError("boom")
        with take():
            pass
    with locking.record_lock(state):
        with locking.journal_lock(journal):
            pass
