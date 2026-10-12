"""Every statusline write reports what it did: :class:`WriteOutcome`.

Statusline Repair map, ticket 12 (sites 1 and 5), from ticket 06's rulings Q2
and Q7. Until then every write function returned ``None`` and swallowed every
exception, so a hook invented the path it cited and said ``recorded … to
<path>`` whether or not the write landed; and ``_read_cache`` rebuilt an
unparseable, non-dict or wrong-version file from ``{"version": 1}`` without
telling anyone, dropping its other sections. The self-heal stays; what changed
is that the write says so, and the calling hook's line carries it.

These cases drive the library directly. The hook lines built from the outcome
are pinned in ``test_statusline_write_outcome_hooks.py``.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

import lib.statusline_cache as sc  # noqa: E402
import lib.statusline_cache.current_test as current_test_mod  # noqa: E402
import lib.statusline_cache.shared as shared_mod  # noqa: E402

SESSION = "00893aaf-19fa-41d2-8238-13269b9b3ca0"


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A workspace the ``*_from_hook`` wrappers resolve through the env override."""
    root = tmp_path / "panther_ivy"
    (root / "protocol-testing").mkdir(parents=True)
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", str(root))
    return root


@pytest.fixture
def read_only() -> Iterator[Callable[[Path], None]]:
    """Make a directory unwritable for the test, and writable again after it.

    The restore matters: pytest cannot remove a ``tmp_path`` it cannot write.
    """
    locked: list[Path] = []

    def _lock(directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        os.chmod(directory, 0o500)
        locked.append(directory)

    yield _lock
    for directory in locked:
        os.chmod(directory, 0o700)


def _default_file(ws: Path) -> Path:
    return sc.cache_path_for(str(ws), "default")


def _current_test_file(ws: Path) -> Path:
    return sc.current_test_path_for(str(ws), SESSION)


# Every write function, called so that it writes into the ``default``
# partition of ``ws`` (or into the session's current-test file).
_WRITERS: dict[str, Callable[[Path], object]] = {
    "update_section": lambda ws: sc.update_section(
        str(ws), "workflow", {"status": "up"}
    ),
    "update_sections": lambda ws: sc.update_sections(
        str(ws), {"workflow": {"status": "up"}, "workspace": {"status": "ready"}}
    ),
    "update_from_hook": lambda ws: sc.update_from_hook("workflow", {"status": "up"}),
    "update_sections_from_hook": lambda ws: sc.update_sections_from_hook(
        {"workflow": {"status": "up"}, "workspace": {"protocol": "bgp"}}
    ),
    "update_current_test": lambda ws: sc.update_current_test(
        str(ws), SESSION, {"test_file": {"basename": "a.ivy"}}
    ),
    "update_current_test_from_hook": lambda ws: sc.update_current_test_from_hook(
        SESSION, {"test_file": {"basename": "a.ivy"}}, None
    ),
}
_CURRENT_TEST_WRITERS = frozenset(
    {"update_current_test", "update_current_test_from_hook"}
)


def _target(name: str, ws: Path) -> Path:
    return (
        _current_test_file(ws) if name in _CURRENT_TEST_WRITERS else _default_file(ws)
    )


class TestEveryWriterReturnsAnOutcome:
    @pytest.mark.parametrize("name", sorted(_WRITERS))
    def test_a_landed_write_names_its_file(self, ws: Path, name: str):
        outcome = _WRITERS[name](ws)

        assert isinstance(outcome, sc.WriteOutcome), outcome
        assert outcome.written is True
        assert outcome.reason is None
        assert outcome.path == _target(name, ws)
        assert outcome.path.is_file()
        assert outcome.rebuilt is False
        assert outcome.sections_lost == 0

    def test_clear_section_names_its_file_and_what_it_removed(self, ws: Path):
        sc.update_section(str(ws), "workflow", {"name": "build"}, active_group="bgp")

        outcome = sc.clear_section(str(ws), "workflow", active_group="bgp")

        assert isinstance(outcome, sc.WriteOutcome)
        assert outcome.written is True
        assert outcome.path == sc.cache_path_for(str(ws), "bgp")
        assert outcome.previous == {"name": "build"}
        assert "workflow" not in json.loads(outcome.path.read_text())

    def test_clearing_an_absent_section_writes_nothing_and_says_why(self, ws: Path):
        sc.update_section(str(ws), "workflow", {"name": "build"}, active_group="bgp")
        sc.clear_section(str(ws), "workflow", active_group="bgp")

        outcome = sc.clear_section(str(ws), "workflow", active_group="bgp")

        assert outcome.written is False
        assert outcome.reason == "nothing to clear"
        assert outcome.previous is None

    def test_clearing_a_missing_file_writes_nothing_and_says_why(self, ws: Path):
        outcome = sc.clear_section(str(ws), "workflow", active_group="bgp")

        assert outcome.written is False
        assert outcome.reason == "nothing to clear"
        assert outcome.path == sc.cache_path_for(str(ws), "bgp")
        assert not outcome.path.exists()


class TestPreviousIsReadUnderTheLock:
    def test_a_single_section_write_returns_the_section_it_replaced(self, ws: Path):
        first = sc.update_section(str(ws), "workspace", {"protocol": "bgp"})
        second = sc.update_section(str(ws), "workspace", {"protocol": "quic"})

        assert first.previous is None
        assert second.previous == {"protocol": "bgp"}

    def test_a_multi_section_write_maps_each_section_to_its_prior_value(self, ws: Path):
        sc.update_section(str(ws), "workspace", {"protocol": "bgp"})

        outcome = sc.update_sections(
            str(ws), {"workspace": {"protocol": "quic"}, "workflow": {"status": "up"}}
        )

        assert outcome.previous == {"workspace": {"protocol": "bgp"}, "workflow": None}

    def test_the_current_test_file_maps_each_section_to_its_prior_value(self, ws: Path):
        sc.update_current_test(str(ws), SESSION, {"test_file": {"basename": "a.ivy"}})

        outcome = sc.update_current_test(
            str(ws), SESSION, {"test_file": {"basename": "b.ivy"}}
        )

        assert outcome.previous == {"test_file": {"basename": "a.ivy"}}


class TestAFailedWriteIsReportedNotRaised:
    @pytest.mark.parametrize("name", sorted(_WRITERS))
    def test_an_unwritable_partition_is_a_permission_error(
        self, ws: Path, read_only, name: str
    ):
        read_only(_target(name, ws).parent)

        outcome = _WRITERS[name](ws)

        assert outcome.written is False
        assert outcome.reason == "write failed: PermissionError", outcome.reason
        assert outcome.path == _target(name, ws)
        assert outcome.rebuilt is False

    def test_clear_section_in_an_unwritable_partition(self, ws: Path, read_only):
        sc.update_section(str(ws), "workflow", {"name": "build"}, active_group="bgp")
        read_only(sc.cache_path_for(str(ws), "bgp").parent)

        outcome = sc.clear_section(str(ws), "workflow", active_group="bgp")

        assert outcome.written is False
        assert outcome.reason == "write failed: PermissionError"

    @pytest.mark.parametrize("name", ["update_section", "update_current_test"])
    def test_an_unserialisable_value_leaves_no_temp_file(self, ws: Path, name: str):
        """``_atomic_write`` caught ``OSError`` only, so a ``TypeError`` from
        ``json.dump`` left a ``.statusline-*.json.tmp`` beside the cache.
        """
        if name == "update_section":
            outcome = sc.update_section(str(ws), "workflow", {"status": object()})
        else:
            outcome = sc.update_current_test(
                str(ws), SESSION, {"test_file": {"basename": object()}}
            )

        assert outcome.written is False
        assert outcome.reason == "write failed: TypeError"
        leftovers = list(_target(name, ws).parent.glob("*.tmp"))
        assert leftovers == [], leftovers

    @pytest.mark.parametrize(
        "call",
        [
            lambda: sc.update_from_hook("workflow", {"status": "up"}),
            lambda: sc.update_sections_from_hook({"workflow": {"status": "up"}}),
        ],
        ids=["update_from_hook", "update_sections_from_hook"],
    )
    def test_a_raising_root_resolver_is_an_outcome(
        self, ws: Path, monkeypatch: pytest.MonkeyPatch, call
    ):
        def _boom():
            raise RuntimeError("resolver broke")

        monkeypatch.setattr(shared_mod, "launcher_workspace_root", _boom)

        outcome = call()

        assert outcome.written is False
        assert outcome.reason == "write failed: RuntimeError"
        assert outcome.path is None

    def test_the_current_test_wrapper_catches_its_resolver(
        self, ws: Path, monkeypatch: pytest.MonkeyPatch
    ):
        def _boom(*_a, **_k):
            raise RuntimeError("resolver broke")

        monkeypatch.setattr(current_test_mod, "launcher_workspace_root", _boom)

        outcome = sc.update_current_test_from_hook(
            SESSION, {"test_file": {"basename": "a"}}, None
        )

        assert outcome.written is False
        assert outcome.reason == "write failed: RuntimeError"
        assert outcome.path is None


class TestNoWorkspace:

    @pytest.mark.parametrize(
        "call",
        [
            lambda: sc.update_from_hook("workflow", {"status": "up"}),
            lambda: sc.update_sections_from_hook({"workflow": {"status": "up"}}),
            lambda: sc.update_current_test_from_hook(
                SESSION, {"test_file": {"basename": "a"}}, None
            ),
        ],
        ids=[
            "update_from_hook",
            "update_sections_from_hook",
            "update_current_test_from_hook",
        ],
    )
    def test_no_root_is_no_workspace_and_no_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, call
    ):
        monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
        empty = tmp_path / "empty"
        empty.mkdir()
        monkeypatch.chdir(empty)

        outcome = call()

        assert outcome.written is False
        assert outcome.reason == "no workspace root"
        assert outcome.path is None

    def test_an_unsafe_session_id_is_named(self, ws: Path):
        outcome = sc.update_current_test_from_hook(
            "../escape", {"test_file": {"basename": "a"}}, None
        )

        assert outcome.written is False
        assert outcome.reason == "unsafe session id"
        assert outcome.path is None


# (body written into the existing file, expected sections_lost)
_CORRUPT_BODIES = {
    "unparseable": ("not json", None),
    "undecodable": (b"\xff\xfe\x00garbage", None),
    "non-dict": ("[]", 0),
    "wrong version": (
        json.dumps(
            {
                "version": 2,
                "workflow": {"status": "up"},
                "workspace": {"status": "ready"},
            }
        ),
        2,
    ),
    "absent version": (json.dumps({"workflow": {"name": "build"}}), 1),
}


# The current-test file counts the groups a rebuild drops, not sections; a body
# whose groups it cannot count reports ``None``.
_CORRUPT_CURRENT_TEST_BODIES = {
    "unparseable": ("not json", None),
    "undecodable": (b"\xff\xfe\x00garbage", None),
    "non-dict": ("[]", 0),
    "wrong version": (json.dumps({"version": 2, "groups": {"bgp": {}, "quic": {}}}), 2),
    "absent version": (json.dumps({"groups": {"bgp": {}}}), 1),
    "groups not an object": (json.dumps({"version": 1, "groups": []}), None),
}


def _seed(path: Path, body: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(body, bytes):
        path.write_bytes(body)
    else:
        path.write_text(body)


class TestARebuildIsReported:
    """06 Q2: keep the self-heal, and say what it cost."""

    @pytest.mark.parametrize("case", sorted(_CORRUPT_BODIES))
    def test_the_shared_cache(self, ws: Path, case: str):
        body, lost = _CORRUPT_BODIES[case]
        _seed(_default_file(ws), body)

        outcome = sc.update_section(str(ws), "workflow", {"status": "down"})

        assert outcome.written is True
        assert outcome.rebuilt is True
        assert outcome.sections_lost == lost
        healed = json.loads(outcome.path.read_text())
        assert healed["version"] == sc.CACHE_VERSION
        assert healed["workflow"]["status"] == "down"

    @pytest.mark.parametrize("case", sorted(_CORRUPT_CURRENT_TEST_BODIES))
    def test_the_current_test_file(self, ws: Path, case: str):
        """06 Q7: the current-test file reports its rebuild the same way."""
        body, lost = _CORRUPT_CURRENT_TEST_BODIES[case]
        _seed(_current_test_file(ws), body)

        outcome = sc.update_current_test(
            str(ws), SESSION, {"test_file": {"basename": "a"}}
        )

        assert outcome.written is True
        assert outcome.rebuilt is True
        assert outcome.sections_lost == lost

    def test_a_multi_section_write(self, ws: Path):
        _seed(_default_file(ws), _CORRUPT_BODIES["wrong version"][0])

        outcome = sc.update_sections_from_hook(
            {"workflow": {"status": "up"}, "workspace": {"status": "ready"}}
        )

        assert (outcome.written, outcome.rebuilt, outcome.sections_lost) == (True, True, 2)

    def test_a_clear_heals_the_file_it_was_asked_to_clear(self, ws: Path):
        """A clear on a rebuilt read writes the skeleton: the caller decided to
        clear from what it read in that very file, and leaving it corrupt keeps
        both its claim and the renderer's cache-error token false. The skeleton
        carries the Workspace root stamp every write adds (Statusline Repair
        ticket 18, 09 Q3).
        """
        path = sc.cache_path_for(str(ws), "bgp")
        _seed(path, json.dumps({"version": 2, "workflow": {"name": "x"}}))

        outcome = sc.clear_section(str(ws), "workflow", active_group="bgp")

        assert (outcome.written, outcome.rebuilt, outcome.sections_lost) == (True, True, 1)
        assert json.loads(path.read_text()) == {
            "version": sc.CACHE_VERSION,
            "root": str(sc.workspace_root_for(str(ws))),
        }

    def test_a_missing_file_is_not_a_rebuild(self, ws: Path):
        outcome = sc.update_section(str(ws), "workflow", {"status": "up"})

        assert (outcome.rebuilt, outcome.sections_lost) == (False, 0)

    def test_a_healthy_file_is_not_a_rebuild(self, ws: Path):
        sc.update_section(str(ws), "workspace", {"status": "ready"})

        outcome = sc.update_section(str(ws), "workflow", {"status": "up"})

        assert (outcome.rebuilt, outcome.sections_lost) == (False, 0)
        assert "workspace" in json.loads(outcome.path.read_text())

    def test_a_rebuild_whose_write_failed_replaced_nothing(self, ws: Path, read_only):
        _seed(_default_file(ws), "not json")
        read_only(_default_file(ws).parent)

        outcome = sc.update_section(str(ws), "workflow", {"status": "up"})

        assert (outcome.written, outcome.rebuilt) == (False, False)
        assert _default_file(ws).read_text() == "not json"

    def test_an_unreadable_file_is_not_rebuilt_over(self, ws: Path):
        """A file the writer cannot read is not one it may overwrite: rebuilding
        over it would destroy what it could not see. It is a failed write.
        """
        path = _default_file(ws)
        _seed(path, json.dumps({"version": 1, "workspace": {"status": "ready"}}))
        os.chmod(path, 0o200)
        try:
            outcome = sc.update_section(str(ws), "workflow", {"status": "up"})
        finally:
            os.chmod(path, 0o600)

        assert outcome.written is False
        assert outcome.reason == "write failed: PermissionError"
        assert json.loads(path.read_text()) == {
            "version": 1,
            "workspace": {"status": "ready"},
        }


class TestSkipIfDecidesUnderTheLock:
    """``skip_if`` (site 2): a writer that decides from the section checks and
    writes in one critical section, as ``append_journal_event(skip_if=…)`` does
    for the journal. A held predicate writes nothing and says so.
    """

    def test_a_held_predicate_writes_nothing(self, ws: Path):
        first = sc.update_section(str(ws), "workspace", {"protocol": "bgp"})
        before = first.path.read_bytes()
        seen: list[dict | None] = []

        outcome = sc.update_section(
            str(ws),
            "workspace",
            {"protocol": "bgp"},
            skip_if=lambda current: seen.append(current) or True,
        )

        assert seen == [{"protocol": "bgp"}]
        assert outcome.written is False
        assert outcome.reason == sc.UNCHANGED == "unchanged"
        assert outcome.previous == {"protocol": "bgp"}
        assert outcome.path == first.path
        assert first.path.read_bytes() == before

    def test_a_false_predicate_writes(self, ws: Path):
        sc.update_section(str(ws), "workspace", {"protocol": "bgp"})

        outcome = sc.update_from_hook(
            "workspace", {"protocol": "quic"}, skip_if=lambda current: False
        )

        assert outcome.written is True
        assert outcome.previous == {"protocol": "bgp"}
        assert json.loads(outcome.path.read_text())["workspace"]["protocol"] == "quic"

    def test_a_held_predicate_leaves_an_unreadable_file_alone(self, ws: Path):
        _seed(_default_file(ws), "not json")

        outcome = sc.update_from_hook(
            "workspace", {"protocol": ""}, skip_if=lambda current: current is None
        )

        assert outcome.reason == "unchanged"
        assert outcome.rebuilt is False
        assert _default_file(ws).read_text() == "not json"


class TestTheRebuildClause:
    """One wording for every hook's line (ticket 06 Q2/Q7)."""

    def test_nothing_rebuilt_adds_nothing(self, tmp_path: Path):
        outcome = sc.WriteOutcome(path=tmp_path / "s.json", written=True)

        assert outcome.rebuild_clause == ""

    def test_counted_sections(self, tmp_path: Path):
        path = tmp_path / "s.json"
        outcome = sc.WriteOutcome(
            path=path, written=True, rebuilt=True, sections_lost=2
        )

        assert outcome.rebuild_clause == (
            f"; replaced unreadable cache at {path}, 2 section(s) lost"
        )

    def test_uncountable_contents(self, tmp_path: Path):
        path = tmp_path / "s.json"
        outcome = sc.WriteOutcome(
            path=path, written=True, rebuilt=True, sections_lost=None
        )

        assert outcome.rebuild_clause == (
            f"; replaced unreadable cache at {path}, its contents lost"
        )
