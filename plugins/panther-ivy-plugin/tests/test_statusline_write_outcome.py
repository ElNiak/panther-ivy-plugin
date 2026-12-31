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

from tests._statusline_files import (
    current_test_file,
    door,
    group_file,
    session_file,
)

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

import lib.statusline_cache as sc  # noqa: E402
import lib.statusline_cache.handle as handle_mod  # noqa: E402

SESSION = "00893aaf-19fa-41d2-8238-13269b9b3ca0"


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A workspace the handle resolves through the env override."""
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
    return group_file(ws)


def _current_test_file(ws: Path) -> Path:
    return current_test_file(ws, SESSION)


def _session_file(ws: Path) -> Path:
    return session_file(ws, SESSION)


# One write into each file the library keeps, and the file it must name.
_WRITES: dict[str, tuple[dict[str, dict], Callable[[Path], Path]]] = {
    "the group's cache": ({"workflow": {"status": "up"}}, _default_file),
    "the session's file": ({"mcp": {"status": "up"}}, _session_file),
    "two sections": (
        {"mcp": {"status": "up"}, "lsp": {"status": "ready"}},
        _session_file,
    ),
    "the current-test file": (
        {"test_file": {"basename": "a.ivy"}},
        _current_test_file,
    ),
}


class TestEveryWriterReturnsAnOutcome:

    @pytest.mark.parametrize("name", sorted(_WRITES))
    def test_a_landed_write_names_its_file(self, ws: Path, name: str):
        sections, target = _WRITES[name]

        outcome = sc.Statusline(SESSION).write(sections)

        assert isinstance(outcome, sc.WriteOutcome), outcome
        assert outcome.written is True
        assert outcome.reason is None
        assert outcome.path == target(ws)
        assert outcome.path.is_file()
        assert outcome.rebuilt is False
        assert outcome.sections_lost == 0

    def test_a_clear_names_its_file_and_what_it_removed(self, ws: Path):
        door(ws, group="bgp").write({"workflow": {"name": "build"}})

        outcome = door(ws, group="bgp").clear("workflow")

        assert isinstance(outcome, sc.WriteOutcome)
        assert outcome.written is True
        assert outcome.path == group_file(ws, "bgp")
        assert outcome.previous == {"workflow": {"name": "build"}}
        assert outcome.prior("workflow") == {"name": "build"}
        assert "workflow" not in json.loads(outcome.path.read_text())

    def test_clearing_an_absent_section_writes_nothing_and_says_why(self, ws: Path):
        door(ws, group="bgp").write({"workflow": {"name": "build"}})
        door(ws, group="bgp").clear("workflow")

        outcome = door(ws, group="bgp").clear("workflow")

        assert outcome.written is False
        assert outcome.reason == "nothing to clear"
        assert outcome.previous is None

    def test_clearing_a_missing_file_writes_nothing_and_says_why(self, ws: Path):
        outcome = door(ws, group="bgp").clear("workflow")

        assert outcome.written is False
        assert outcome.reason == "nothing to clear"
        assert outcome.path == group_file(ws, "bgp")
        assert not outcome.path.exists()


class TestPreviousIsReadUnderTheLock:

    def test_a_write_gives_the_value_it_replaced(self, ws: Path):
        first = door(ws).write({"workflow": {"name": "build"}})
        second = door(ws).write({"workflow": {"name": "review"}})

        assert first.previous == {"workflow": None}
        assert first.prior("workflow") is None
        assert second.previous == {"workflow": {"name": "build"}}
        assert second.prior("workflow") == {"name": "build"}

    def test_a_multi_section_write_maps_each_section_to_its_prior_value(self, ws: Path):
        door(ws, SESSION).write({"claim": {"tickets": ["12"]}})

        outcome = door(ws, SESSION).write(
            {"claim": {"tickets": []}, "selection": {"group": "bgp"}}
        )

        assert outcome.previous == {"claim": {"tickets": ["12"]}, "selection": None}

    def test_the_current_test_file_maps_its_section_to_its_prior_value(self, ws: Path):
        door(ws, SESSION).write({"test_file": {"basename": "a.ivy"}})

        outcome = door(ws, SESSION).write({"test_file": {"basename": "b.ivy"}})

        assert outcome.previous == {"test_file": {"basename": "a.ivy"}}

    def test_a_refused_write_has_no_prior_value(self, ws: Path):
        """No file was looked at, and asking for the prior value must not raise."""
        outcome = door(ws, "../escape").write({"mcp": {"status": "up"}})

        assert outcome.previous is None
        assert outcome.prior("mcp") is None


class TestAFailedWriteIsReportedNotRaised:

    @pytest.mark.parametrize("name", sorted(_WRITES))
    def test_an_unwritable_folder_is_a_permission_error(
        self, ws: Path, read_only, name: str
    ):
        sections, target = _WRITES[name]
        read_only(target(ws).parent)

        outcome = sc.Statusline(SESSION).write(sections)

        assert outcome.written is False
        assert outcome.reason == "write failed: PermissionError", outcome.reason
        assert outcome.path == target(ws)
        assert outcome.rebuilt is False

    def test_a_clear_in_an_unwritable_partition(self, ws: Path, read_only):
        door(ws, group="bgp").write({"workflow": {"name": "build"}})
        read_only(group_file(ws, "bgp").parent)

        outcome = door(ws, group="bgp").clear("workflow")

        assert outcome.written is False
        assert outcome.reason == "write failed: PermissionError"

    @pytest.mark.parametrize("name", ["the group's cache", "the current-test file"])
    def test_an_unserialisable_value_leaves_no_temp_file(self, ws: Path, name: str):
        """``json.dump`` raises ``TypeError`` midway; the temp file goes with it."""
        sections, target = _WRITES[name]
        unserialisable = {section: {"value": object()} for section in sections}

        outcome = door(ws, SESSION).write(unserialisable)

        assert outcome.written is False
        assert outcome.reason == "write failed: TypeError"
        leftovers = list(target(ws).parent.glob("*.tmp"))
        assert leftovers == [], leftovers

    @pytest.mark.parametrize("name", sorted(_WRITES))
    def test_a_raising_root_resolver_is_an_outcome(
        self, ws: Path, monkeypatch: pytest.MonkeyPatch, name: str
    ):
        """The constructor keeps what the resolver raised, for each verb to say."""

        def _boom():
            raise RuntimeError("resolver broke")

        monkeypatch.setattr(handle_mod, "launcher_workspace_root", _boom)
        sections, _target = _WRITES[name]

        statusline = sc.Statusline(SESSION)

        for outcome in (
            statusline.write(sections),
            statusline.clear(next(iter(sections))),
            statusline.start_launch(),
        ):
            assert outcome.written is False
            assert outcome.reason == "write failed: RuntimeError"
            assert outcome.path is None
        assert statusline.read(next(iter(sections))) is None

    @pytest.mark.parametrize("section", ["workflow", "test_file"])
    def test_a_group_that_is_no_text_is_an_outcome_and_raises_nothing(
        self, ws: Path, section: str
    ):
        statusline = sc.Statusline(SESSION, ["bgp"])

        outcome = statusline.write({section: {"name": "x"}})

        assert outcome.written is False
        assert outcome.reason == "write failed: TypeError"
        assert statusline.read(section) is None


class TestNoWorkspace:

    @pytest.mark.parametrize("name", sorted(_WRITES))
    def test_no_root_is_no_workspace_and_no_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
    ):
        monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
        empty = tmp_path / "empty"
        empty.mkdir()
        monkeypatch.chdir(empty)

        outcome = sc.Statusline(SESSION).write(_WRITES[name][0])

        assert outcome.written is False
        assert outcome.reason == "no workspace root"
        assert outcome.path is None

    def test_an_unsafe_session_id_is_named(self, ws: Path):
        outcome = sc.Statusline("../escape").write({"test_file": {"basename": "a"}})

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

        outcome = door(ws).write({"workflow": {"status": "down"}})

        assert outcome.written is True
        assert outcome.rebuilt is True
        assert outcome.sections_lost == lost
        healed = json.loads(outcome.path.read_text())
        assert healed["version"] == 1
        assert healed["workflow"]["status"] == "down"

    @pytest.mark.parametrize("case", sorted(_CORRUPT_CURRENT_TEST_BODIES))
    def test_the_current_test_file(self, ws: Path, case: str):
        """06 Q7: the current-test file reports its rebuild the same way."""
        body, lost = _CORRUPT_CURRENT_TEST_BODIES[case]
        _seed(_current_test_file(ws), body)

        outcome = door(ws, SESSION).write({"test_file": {"basename": "a"}})

        assert outcome.written is True
        assert outcome.rebuilt is True
        assert outcome.sections_lost == lost

    def test_a_multi_section_write(self, ws: Path):
        _seed(_session_file(ws), _CORRUPT_BODIES["wrong version"][0])

        outcome = sc.Statusline(SESSION).write(
            {"mcp": {"status": "up"}, "lsp": {"status": "ready"}}
        )

        assert (outcome.written, outcome.rebuilt, outcome.sections_lost) == (True, True, 2)

    def test_a_clear_heals_the_file_it_was_asked_to_clear(self, ws: Path):
        """A clear on a rebuilt read writes the skeleton: the caller decided to
        clear from what it read in that very file, and leaving it corrupt keeps
        both its claim and the renderer's cache-error token false. The skeleton
        carries the Workspace root stamp every write adds (Statusline Repair
        ticket 18, 09 Q3).
        """
        path = group_file(ws, "bgp")
        _seed(path, json.dumps({"version": 2, "workflow": {"name": "x"}}))

        outcome = door(ws, group="bgp").clear("workflow")

        assert (outcome.written, outcome.rebuilt, outcome.sections_lost) == (True, True, 1)
        assert json.loads(path.read_text()) == {
            "version": 1,
            "root": str(sc.workspace_root_for(str(ws))),
        }

    def test_a_missing_file_is_not_a_rebuild(self, ws: Path):
        outcome = door(ws).write({"workflow": {"status": "up"}})

        assert (outcome.rebuilt, outcome.sections_lost) == (False, 0)

    def test_a_healthy_file_is_not_a_rebuild(self, ws: Path):
        door(ws, SESSION).write({"claim": {"tickets": []}})

        outcome = door(ws, SESSION).write({"mcp": {"status": "up"}})

        assert (outcome.rebuilt, outcome.sections_lost) == (False, 0)
        assert "claim" in json.loads(outcome.path.read_text())

    def test_a_rebuild_whose_write_failed_replaced_nothing(self, ws: Path, read_only):
        _seed(_default_file(ws), "not json")
        read_only(_default_file(ws).parent)

        outcome = door(ws).write({"workflow": {"status": "up"}})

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
            outcome = door(ws).write({"workflow": {"status": "up"}})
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
        first = door(ws, SESSION).write({"selection": {"group": "bgp"}})
        before = first.path.read_bytes()
        seen: list[dict | None] = []

        outcome = door(ws, SESSION).write(
            {"selection": {"group": "bgp"}},
            skip_if=lambda current: seen.append(current) or True,
        )

        assert seen == [{"group": "bgp"}]
        assert outcome.written is False
        assert outcome.reason == sc.UNCHANGED == "unchanged"
        assert outcome.prior("selection") == {"group": "bgp"}
        assert outcome.path == first.path
        assert first.path.read_bytes() == before

    def test_a_false_predicate_writes(self, ws: Path):
        door(ws).write({"workflow": {"name": "build"}})

        outcome = sc.Statusline("").write(
            {"workflow": {"name": "review"}}, skip_if=lambda current: False
        )

        assert outcome.written is True
        assert outcome.prior("workflow") == {"name": "build"}
        assert json.loads(outcome.path.read_text())["workflow"]["name"] == "review"

    def test_each_section_is_asked_for_itself(self, ws: Path):
        """The predicate sees one section's value, and holds that section back alone."""
        door(ws, SESSION).write({"claim": {"n": 1}, "selection": {"n": 2}})

        outcome = door(ws, SESSION).write(
            {"claim": {"n": 8}, "selection": {"n": 9}},
            skip_if=lambda current: current == {"n": 1},
        )

        assert outcome.written is True
        assert outcome.previous == {"claim": {"n": 1}, "selection": {"n": 2}}
        body = json.loads(outcome.path.read_text())
        assert (body["claim"], body["selection"]) == ({"n": 1}, {"n": 9})

    def test_a_held_predicate_leaves_an_unreadable_file_alone(self, ws: Path):
        _seed(_default_file(ws), "not json")

        outcome = sc.Statusline("").write(
            {"workflow": {"name": "build"}}, skip_if=lambda current: current is None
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
