"""A session's id counts as its own only when this process's environment names it.

The plugin's one resolver walks a written order whose last sources another session can
answer for: Claude Code's record of the parent process, and the workspace's session
file, which names whichever session started last. A reader that must tell this
session's records from a peer's takes the id through
``session_id_from_own_environment``, which keeps the resolver's answer only when one of
the three session variables of this process supplied it, and otherwise names the source
it refused.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.hook_utils import session as s  # noqa: E402

VARIABLES = ("IVY_SESSION_ID", "CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID")
OWN = "0b1f6a3e-5c1d-4a52-9d4e-2f7c8a9b0c11"
PEER = "7e2d9c44-1a3b-4f60-8b7a-6d5e4c3b2a10"


@pytest.fixture(autouse=True)
def no_source_names_a_session(monkeypatch):
    """Start every test from a process that no source of the order answers for."""
    for name in VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(s, "read_claude_session_record", lambda pid: None)
    monkeypatch.setattr(s, "launcher_workspace_root", lambda environ=None: Path("/ws"))
    monkeypatch.setattr(s, "read_workspace_session_file", lambda root, session_dir="/tmp": None)


def _session_file_names(monkeypatch, value: str) -> None:
    monkeypatch.setattr(s, "read_workspace_session_file", lambda root, session_dir="/tmp": value)


@pytest.mark.parametrize("variable", VARIABLES)
def test_an_id_in_one_of_the_three_variables_is_this_sessions(monkeypatch, variable):
    monkeypatch.setenv(variable, OWN)
    assert s.session_id_from_own_environment() == (OWN, variable)


def test_the_variables_are_read_in_the_written_order(monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", PEER)
    monkeypatch.setenv("IVY_SESSION_ID", OWN)
    assert s.session_id_from_own_environment() == (OWN, "IVY_SESSION_ID")


def test_the_parents_record_is_refused_and_named(monkeypatch):
    monkeypatch.setattr(s, "read_claude_session_record", lambda pid: PEER)
    assert s.resolve_session_id_with_source() == (PEER, s.CLAUDE_SESSION_RECORD)
    assert s.session_id_from_own_environment() == (None, s.CLAUDE_SESSION_RECORD)


def test_the_session_file_is_refused_and_named(monkeypatch):
    """The file names whichever session started last in the workspace."""
    _session_file_names(monkeypatch, PEER)
    assert s.resolve_session_id_with_source() == (PEER, "session file")
    assert s.session_id_from_own_environment() == (None, "session file")


def test_no_source_at_all_gives_no_id():
    """The resolver's own word for no session never leaves as an id."""
    assert s.resolve_session_id_with_source() == ("unknown", s.UNRESOLVED)
    assert s.session_id_from_own_environment() == (None, s.UNRESOLVED)


@pytest.mark.parametrize("value", ["", "   ", "unknown"])
def test_a_variable_that_holds_no_id_does_not_make_the_file_this_sessions(monkeypatch, value):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", value)
    _session_file_names(monkeypatch, PEER)
    assert s.session_id_from_own_environment() == (None, "session file")


def test_a_source_the_list_does_not_hold_is_refused(monkeypatch):
    """A step the written order gains later is not trusted until it is listed."""
    monkeypatch.setattr(s, "resolve_session_id_with_source", lambda: (OWN, "a later step"))
    assert s.session_id_from_own_environment() == (None, "a later step")


def test_the_accepted_sources_are_the_three_variables_and_no_other():
    assert s.OWN_ENVIRONMENT_SOURCES == frozenset(VARIABLES)
