"""The SessionStart hook publishes the BARE session id (journal map ticket 11, rulings 5-7).

Landed by ticket 19. ``workspace/detect.py`` used to publish a
``%Y-%m-%dT%H%M-<id>`` form to ``CLAUDE_ENV_FILE`` and to two session files
(one keyed on the detected root, one on ``resolve_workspace_root()``), so the
LSP launcher, which read the file, registered a name no hook payload, flag
stamp or journal envelope ever equalled. Now the id goes out unprefixed,
one session file is written under the one key every reader hashes, the
session directory is created at SessionStart, and chronological listing is
the ``by-start/<stamp>-<id>`` -> ``../<id>`` symlink beside it.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest

from tests._selection import write_selection

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
DETECT = SCRIPTS / "workspace" / "detect.py"
sys.path.insert(0, str(SCRIPTS))

_SID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
_STAMPED = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{4}-(.+)$")
_ENV_LINE = re.compile(r"^(?:export )?IVY_SESSION_ID=(.*)$", re.MULTILINE)

# Close the whole chain except the payload, so the id under test is the
# payload's and nothing ambient (a suite run inside Claude Code carries
# CLAUDE_CODE_SESSION_ID and, through the env file, IVY_WORKSPACE_ROOT).
_ANONYMOUS = {
    "IVY_SESSION_ID": "",
    "CLAUDE_SESSION_ID": "",
    "CLAUDE_CODE_SESSION_ID": "",
    "IVY_WORKSPACE_ROOT": "",
}


def _load_detect():
    spec = importlib.util.spec_from_file_location("workspace_detect_publication", DETECT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def env(tmp_path):
    """The redirected environment: env file, observability root, statusline cache."""
    obs = tmp_path / "obs"
    return {
        **_ANONYMOUS,
        "CLAUDE_ENV_FILE": str(tmp_path / "claude_env"),
        "IVY_OBSERVABILITY_DIR": str(obs),
        "PANTHER_IVY_STATUSLINE_CACHE_ROOT": str(tmp_path / "cache"),
    }


def _start(run_hook, tmp_path, env, session_id: str | None = _SID) -> dict:
    payload = {"hook_event_name": "SessionStart", "source": "startup"}
    if session_id is not None:
        payload["session_id"] = session_id
    workspace = tmp_path / "ws"
    workspace.mkdir(exist_ok=True)
    return run_hook(DETECT, payload, env=env, cwd=workspace)


def _links(obs: Path) -> list[Path]:
    index = obs / "sessions" / "by-start"
    return sorted(index.iterdir()) if index.is_dir() else []


# --- the env file (ruling 5) ---


def test_the_env_file_carries_the_bare_id(run_hook, tmp_path, env):
    _start(run_hook, tmp_path, env)

    content = Path(env["CLAUDE_ENV_FILE"]).read_text()
    match = _ENV_LINE.search(content)
    assert match, content
    assert match.group(1).strip().strip('"') == _SID, (
        "the id must be published bare -- no %Y-%m-%dT%H%M- prefix"
    )


_README = PLUGIN_ROOT / "README.md"
_EXPORTED_KEY = re.compile(r"^(?:export )?([A-Z_][A-Z0-9_]*)=", re.MULTILINE)


def _documented_exports() -> set[str]:
    """The variable names in the README's ``$CLAUDE_ENV_FILE`` table."""
    text = _README.read_text()
    start = text.index("These are written to `$CLAUDE_ENV_FILE` by `workspace/detect.py`")
    end = text.index("### Optional overrides", start)
    return set(re.findall(r"^\| `([A-Z_][A-Z0-9_]*)` \|", text[start:end], re.MULTILINE))


def test_the_env_file_exports_exactly_what_the_readme_documents(run_hook, tmp_path, env):
    """Every exported variable is documented, and every documented one is exported.

    Statusline Repair ticket 32, site 2. ``IVY_MCP_PID_FILE`` was exported
    as ``/tmp/ivy-mcp-<the hook's own pid>.pid``, a path nothing writes and
    nothing read, and the README documented it as the MCP server's PID
    file; the variable that does name it is ``IVY_PID_FILE``, set by the
    launcher. The session's own explicit selection is seeded so the
    conditional ``IVY_ACTIVE_WORKSPACE`` export is on the wire too.

    The workspace root is pinned (``IVY_WORKSPACE_ROOT`` on a directory
    holding ``protocol-testing/``), as ``test_mcp_indexing.py``'s
    ``pinned_workspace_root`` pins it: unpinned, the hook detects from the
    test's temp directory, which holds no marker, and never finds the
    session's folder. Until Statusline Repair ticket 41 it did worse: its standalone walk
    climbed from there and adopted any ancestor holding three ``.ivy`` files
    -- under the Bash sandbox, ``/private/tmp/claude-501`` and other sessions'
    leaked fixtures.
    """
    workspace = tmp_path / "ws"
    (workspace / "protocol-testing").mkdir(parents=True)
    env["IVY_WORKSPACE_ROOT"] = str(workspace)
    obs = env.get("IVY_OBSERVABILITY_DIR")
    write_selection(workspace, _SID, "bgp", observability_dir=Path(obs) if obs else None)
    _start(run_hook, tmp_path, env)

    exported = set(_EXPORTED_KEY.findall(Path(env["CLAUDE_ENV_FILE"]).read_text()))
    assert exported == _documented_exports(), (
        f"exported only: {sorted(exported - _documented_exports())}; "
        f"documented only: {sorted(_documented_exports() - exported)}"
    )


# --- the session directory and its listing link (ruling 7) ---


def test_the_session_directory_and_one_by_start_link_exist(run_hook, tmp_path, env):
    _start(run_hook, tmp_path, env)

    obs = Path(env["IVY_OBSERVABILITY_DIR"])
    session_dir = obs / "sessions" / _SID
    assert session_dir.is_dir(), "the directory is named by the BARE id"
    links = _links(obs)
    assert len(links) == 1, links
    link = links[0]
    match = _STAMPED.match(link.name)
    assert match and match.group(1) == _SID, link.name
    assert link.is_symlink()
    assert link.resolve() == session_dir.resolve()
    assert (link / "hook-outcomes.jsonl").exists(), (
        "the link resolves into the directory the hooks write"
    )


def test_no_stamped_directory_is_created_beside_the_bare_one(run_hook, tmp_path, env):
    _start(run_hook, tmp_path, env)

    sessions = Path(env["IVY_OBSERVABILITY_DIR"]) / "sessions"
    stamped = [p for p in sessions.iterdir() if _STAMPED.match(p.name)]
    assert stamped == [], stamped


def test_a_resume_adds_no_second_link(run_hook, tmp_path, env):
    _start(run_hook, tmp_path, env)
    first = _links(Path(env["IVY_OBSERVABILITY_DIR"]))
    _start(run_hook, tmp_path, env)
    second = _links(Path(env["IVY_OBSERVABILITY_DIR"]))
    assert first == second and len(second) == 1


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("IVY_OBSERVABILITY_ENABLED", "0"),
        ("CLAUDE_PLUGIN_OPTION_OBSERVABILITY_ENABLED", "false"),
    ],
)
def test_the_index_lists_the_folder_whatever_the_observability_switch_says(
    run_hook, tmp_path, env, name, value
):
    """The sweep removes only a folder the index lists, so the index lists every folder.

    The launcher opens a server's log in the session's folder without reading
    the switch, and a folder with no link counts toward the folder cap and is
    never removed. Either name of the switch still turns the hooks' own writers
    off: the folder the index makes is empty.
    """
    _start(run_hook, tmp_path, {**env, name: value})

    obs = Path(env["IVY_OBSERVABILITY_DIR"])
    session_dir = obs / "sessions" / _SID
    links = _links(obs)
    assert len(links) == 1, links
    assert links[0].is_symlink()
    assert links[0].resolve() == session_dir.resolve()
    assert list(session_dir.iterdir()) == []
    content = Path(env["CLAUDE_ENV_FILE"]).read_text()
    assert _ENV_LINE.search(content)


def test_no_index_where_the_hooks_do_not_write(run_hook, tmp_path, env):
    """A bare directory, no observability root: the hooks write to the tempdir.

    The index goes beside the hooks' own stream and nowhere else, so a
    SessionStart in an unrelated directory leaves no ``.observability/``
    there (the level-3 split ticket 18 recorded: with neither
    ``IVY_OBSERVABILITY_DIR`` nor a PANTHER root, the hooks' ``resolve_log_dir``
    names the tempdir while the launcher names the detected root).
    """
    _start(run_hook, tmp_path, {**env, "IVY_OBSERVABILITY_DIR": ""})

    assert not (tmp_path / "ws" / ".observability").exists()


def test_an_unresolved_session_publishes_nothing_and_creates_no_directory(
    run_hook, tmp_path, env
):
    _start(run_hook, tmp_path, env, session_id=None)

    content = Path(env["CLAUDE_ENV_FILE"]).read_text()
    assert not _ENV_LINE.search(content), content
    obs = Path(env["IVY_OBSERVABILITY_DIR"])
    assert _links(obs) == []
    assert not (obs / "sessions" / "unknown").exists()


# --- one session file, one key (ruling 6) ---


def test_one_session_file_keyed_on_the_resolved_root(tmp_path, monkeypatch):
    detect = _load_detect()
    session_dir = tmp_path / "session-files"
    session_dir.mkdir()
    monkeypatch.setenv("IVY_LSP_RUNTIME_DIR", str(session_dir))
    resolved = tmp_path / "panther_ivy"
    detected = str(tmp_path / "elsewhere")
    monkeypatch.setattr(detect, "launcher_workspace_root", lambda environ=None: resolved)
    stale = session_dir / f"ivy-session-{detect.workspace_hash(detected)}.id"
    stale.write_text("2026-01-01T0000-old\n")

    detect._write_session_id_file(detected, _SID)

    files = sorted(session_dir.iterdir())
    assert files == [session_dir / f"ivy-session-{detect.workspace_hash(str(resolved))}.id"]
    assert files[0].read_text() == f"{_SID}\n"
    assert not stale.exists(), "the retired detected-root key is unlinked"


def test_the_detected_root_is_the_key_only_when_nothing_resolves(tmp_path, monkeypatch):
    detect = _load_detect()
    session_dir = tmp_path / "session-files"
    session_dir.mkdir()
    monkeypatch.setenv("IVY_LSP_RUNTIME_DIR", str(session_dir))
    monkeypatch.setattr(detect, "launcher_workspace_root", lambda environ=None: None)
    detected = str(tmp_path / "standalone")

    detect._write_session_id_file(detected, _SID)

    assert sorted(session_dir.iterdir()) == [
        session_dir / f"ivy-session-{detect.workspace_hash(detected)}.id"
    ]


def test_no_id_writes_no_session_file(tmp_path, monkeypatch):
    detect = _load_detect()
    session_dir = tmp_path / "session-files"
    session_dir.mkdir()
    monkeypatch.setenv("IVY_LSP_RUNTIME_DIR", str(session_dir))

    detect._write_session_id_file(str(tmp_path), "")

    assert list(session_dir.iterdir()) == []


def test_the_hint_is_written_and_read_in_the_runtime_directory(tmp_path, monkeypatch):
    """The writer and the hooks' reader both follow ``IVY_LSP_RUNTIME_DIR``, as the engine's does.

    ``/tmp`` is only the default: with the variable set, nothing is written there and the reader
    finds the file the writer left.
    """
    detect = _load_detect()
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    monkeypatch.setenv("IVY_LSP_RUNTIME_DIR", str(runtime))
    resolved = tmp_path / "panther_ivy"
    monkeypatch.setattr(detect, "launcher_workspace_root", lambda environ=None: resolved)

    detect._write_session_id_file(str(resolved), _SID)

    from lib.hook_utils.session import read_workspace_session_file

    assert read_workspace_session_file(str(resolved)) == _SID
    assert [f.name for f in runtime.iterdir()] == [
        f"ivy-session-{detect.workspace_hash(str(resolved))}.id"
    ]


def test_the_published_id_is_the_resolvers_and_never_stamped(monkeypatch):
    """What the resolver answers goes out verbatim; its sentinel goes out as nothing.

    The resolver is faked: run inside a live Claude Code session the real one
    would fall through an absent payload to the ambient
    ``CLAUDE_CODE_SESSION_ID`` and the machine's own session file.
    """
    detect = _load_detect()
    monkeypatch.setattr(
        detect,
        "resolve_session_id",
        lambda hook_input=None: (hook_input or {}).get("session_id") or "unknown",
    )
    assert detect._bare_session_id({"session_id": _SID}) == _SID
    assert not _STAMPED.match(detect._bare_session_id({"session_id": _SID}))
    assert detect._bare_session_id({"session_id": "unknown"}) == ""
    assert detect._bare_session_id({}) == ""
