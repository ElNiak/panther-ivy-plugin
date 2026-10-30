"""One written session-id order, two mirrors that agree (journal map ticket 11, ruling 1).

Landed by ticket 19. The order lives in the plugin resolver's docstring
(``lib.hook_utils.session.resolve_session_id_with_source``, kept as
``SESSION_ID_ORDER``) and is mirrored by the engine's
``get_session_id_with_source``; the two bash launchers delegate to the plugin
resolver and carry no list of their own. This pins (a) the two docstrings
equal line for line, (b) the two resolvers giving the same answer and the
same source for every source in the order, and (c) no bash copy.

The engine is imported here, in a test, only to pin the parity -- hooks never
import it (ADR-0002). It is imported rather than loaded by path because its
file step reads ``ServerConfig.workspace_root`` through ``ivy_lsp.infra.config``,
which a by-path load would import anyway.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.hook_utils import session as plugin_session  # noqa: E402

from tests import _parity  # noqa: E402

_NUMBERED = re.compile(r"^\s*([1-7])\.\s+(.*\S)\s*$")
_ID_SOURCES = ("IVY_SESSION_ID", "CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID")


def _order_lines(text: str) -> list[str]:
    """The seven numbered lines of an order, whitespace-normalised."""
    lines = []
    for raw in text.splitlines():
        match = _NUMBERED.match(raw)
        if match:
            lines.append(f"{match.group(1)}. " + " ".join(match.group(2).split()))
    return lines


#: The parent PID both resolvers are told they have, and its live start time (61's record step).
_CLAUDE_PID = 4242
_STARTED = "Mon Oct  5 10:12:49 2026"


@pytest.fixture(autouse=True)
def _no_real_claude_config(tmp_path, monkeypatch):
    """Step 5 reads Claude Code's records; point both resolvers at an empty config dir of the
    test's own, so no case ever reads the machine's ``~/.claude/sessions``.
    """
    config = tmp_path / "claude-config"
    (config / "sessions").mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    return config


def _claude_record(config: Path, session_id: str) -> None:
    """A record of ``_CLAUDE_PID`` as Claude Code writes one, and both resolvers' view of it."""
    (config / "sessions" / f"{_CLAUDE_PID}.json").write_text(
        f'{{"pid": {_CLAUDE_PID}, "sessionId": "{session_id}", "procStart": "{_STARTED}"}}'
    )


def _parent_is_claude(monkeypatch, *modules) -> None:
    """Make ``_CLAUDE_PID`` the parent, alive since ``_STARTED``, for each resolver module."""
    for mod in modules:
        monkeypatch.setattr(mod.os, "getppid", lambda: _CLAUDE_PID)
        monkeypatch.setattr(
            mod, "process_start_utc", lambda pid: _STARTED if pid == _CLAUDE_PID else None
        )


@pytest.fixture
def engine():
    mod = _parity.import_engine("ivy_lsp.infra.observability.session")
    from ivy_lsp.infra.config import reset_config

    reset_config()
    mod.reset_session_pin()
    yield mod
    reset_config()
    mod.reset_session_pin()


# --- (a) the written order ---


def test_the_plugin_docstring_carries_the_written_order():
    written = _order_lines(plugin_session.SESSION_ID_ORDER)
    assert len(written) == 7, written
    assert _order_lines(plugin_session.resolve_session_id_with_source.__doc__ or "") == written


def test_the_engine_docstring_mirrors_the_plugin_order(engine):
    written = _order_lines(plugin_session.SESSION_ID_ORDER)
    assert _order_lines(engine.get_session_id_with_source.__doc__ or "") == written


def test_the_order_is_the_ruled_one():
    written = _order_lines(plugin_session.SESSION_ID_ORDER)
    heads = [line.split()[1] for line in written]
    assert heads == [
        "the",  # 1. the hook payload's session_id
        "IVY_SESSION_ID",
        "CLAUDE_SESSION_ID",
        "CLAUDE_CODE_SESSION_ID",
        "<Claude",  # 5. Claude Code's record of this process's parent (Statusline Repair 61)
        "/tmp/ivy-session-<hash",
        "unresolved",
    ]
    assert 'never the string "unknown" as an id' in written[6]


def test_the_launchers_carry_no_bash_copy_of_the_order():
    """A third copy in bash is what ruling 1 forbids; the delegation is the only path."""
    for name in ("workspace-common.sh", "start-ivy-server.sh", "start-serena.sh"):
        text = (PLUGIN_ROOT / "scripts" / name).read_text()
        assert "${CLAUDE_SESSION_ID" not in text, name
        assert "${CLAUDE_CODE_SESSION_ID" not in text, name
        assert 'echo "unknown"' not in text, name
    common = (PLUGIN_ROOT / "scripts" / "workspace-common.sh").read_text()
    assert "resolve_session_id_with_source" in common


# --- (b) the behaviour ---


def _plugin_resolve(monkeypatch, root: str, session_dir: Path) -> tuple[str | None, str]:
    monkeypatch.setattr(plugin_session, "launcher_workspace_root", lambda environ=None: Path(root))
    real_read = plugin_session.read_workspace_session_file
    redirected = str(session_dir)
    monkeypatch.setattr(
        plugin_session,
        "read_workspace_session_file",
        lambda r, session_dir="/tmp": real_read(r, session_dir=redirected),
    )
    sid, source = plugin_session.resolve_session_id_with_source(None)
    return (None if sid == "unknown" else sid), source


def _engine_resolve(engine, root: str, session_dir: Path) -> tuple[str | None, str]:
    from ivy_lsp.infra.config import reset_config

    reset_config()
    engine.reset_session_pin()
    return engine.get_session_id_with_source(session_dir=str(session_dir))


@pytest.mark.parametrize(
    "case",
    ["IVY_SESSION_ID", "CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "record", "file", "nothing"],
)
def test_both_resolvers_agree_on_id_and_source(
    case, tmp_path, monkeypatch, engine, _no_real_claude_config
):
    for var in _ID_SOURCES:
        monkeypatch.delenv(var, raising=False)
    root = str(tmp_path / "ws")
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", root)
    _parent_is_claude(monkeypatch, plugin_session, engine)

    if case in _ID_SOURCES:
        monkeypatch.setenv(case, f"id-from-{case}")
        expected = (f"id-from-{case}", case)
    elif case == "record":
        _claude_record(_no_real_claude_config, "id-from-record")
        expected = ("id-from-record", plugin_session.CLAUDE_SESSION_RECORD)
    elif case == "file":
        digest = plugin_session.workspace_hash(root)
        (tmp_path / f"ivy-session-{digest}.id").write_text("id-from-file\n")
        expected = ("id-from-file", "session file")
    else:
        expected = (None, "unresolved")

    assert _plugin_resolve(monkeypatch, root, tmp_path) == expected
    assert _engine_resolve(engine, root, tmp_path) == expected


def test_both_resolvers_rank_every_source_the_same(
    tmp_path, monkeypatch, engine, _no_real_claude_config
):
    """All six present at once: each resolver takes the first line of the order."""
    root = str(tmp_path / "ws")
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", root)
    digest = plugin_session.workspace_hash(root)
    (tmp_path / f"ivy-session-{digest}.id").write_text("id-from-file\n")
    for var in _ID_SOURCES:
        monkeypatch.setenv(var, f"id-from-{var}")
    _parent_is_claude(monkeypatch, plugin_session, engine)
    record = _no_real_claude_config / "sessions" / f"{_CLAUDE_PID}.json"
    _claude_record(_no_real_claude_config, "id-from-record")

    winners = []
    for var in _ID_SOURCES:
        plugin_answer = _plugin_resolve(monkeypatch, root, tmp_path)
        engine_answer = _engine_resolve(engine, root, tmp_path)
        assert plugin_answer == engine_answer == (f"id-from-{var}", var)
        winners.append(var)
        monkeypatch.delenv(var)
    assert winners == list(_ID_SOURCES)
    by_record = ("id-from-record", plugin_session.CLAUDE_SESSION_RECORD)
    assert _plugin_resolve(monkeypatch, root, tmp_path) == by_record
    assert _engine_resolve(engine, root, tmp_path) == by_record
    record.unlink()
    assert _plugin_resolve(monkeypatch, root, tmp_path) == ("id-from-file", "session file")
    assert _engine_resolve(engine, root, tmp_path) == ("id-from-file", "session file")


def test_both_resolvers_refuse_the_literal_unknown(tmp_path, monkeypatch, engine):
    for var in _ID_SOURCES:
        monkeypatch.delenv(var, raising=False)
    root = str(tmp_path / "ws")
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", root)
    monkeypatch.setenv("IVY_SESSION_ID", "unknown")
    digest = plugin_session.workspace_hash(root)
    (tmp_path / f"ivy-session-{digest}.id").write_text("unknown\n")

    assert _plugin_resolve(monkeypatch, root, tmp_path) == (None, "unresolved")
    assert _engine_resolve(engine, root, tmp_path) == (None, "unresolved")


def test_the_file_is_keyed_on_the_same_string_on_both_sides(tmp_path, monkeypatch, engine):
    """Ruling 6: the resolved workspace root, hashed alike; never the cwd."""
    for var in _ID_SOURCES:
        monkeypatch.delenv(var, raising=False)
    root = str(tmp_path / "ws")
    other = str(tmp_path / "cwd")
    Path(other).mkdir()
    monkeypatch.chdir(other)
    monkeypatch.setenv("IVY_WORKSPACE_ROOT", root)
    (tmp_path / f"ivy-session-{plugin_session.workspace_hash(other)}.id").write_text("cwd-id\n")

    assert _plugin_resolve(monkeypatch, root, tmp_path) == (None, "unresolved")
    assert _engine_resolve(engine, root, tmp_path) == (None, "unresolved")
    assert plugin_session.workspace_hash(root) == engine.workspace_hash(root)
