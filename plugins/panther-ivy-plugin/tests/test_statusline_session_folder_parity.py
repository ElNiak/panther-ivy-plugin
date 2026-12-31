"""The renderer finds what the hooks file: the Session folder, and each section in its file.

**The folder.** The statusline's session files are at the top level of the
session's Session folder. The writers take the folder from
``resolve_log_dir_with_source`` (the records' own resolver) under the
launcher's root; the bash renderer cannot afford a Python call per render, so
``scripts/statusline/workspace.sh`` carries the same order:
``$IVY_OBSERVABILITY_DIR/sessions/<id>``, else
``<launcher root>/.observability/sessions/<id>``, the launcher's root found by
a bash copy of ``launcher_workspace_root``. Both take the temp folder only when a
link that the repository holds leads that folder out of the workspace, which
``tests/test_log_dir_parity.py`` asks them.

This pins the bash copy against the resolver from the start layouts the
launcher's rule decides, with the override set and unset. The launcher's root
is not the Workspace root everywhere: from four levels below a protocol
directory, or in a ``panther_ivy`` checkout outside PANTHER, it is the protocol
directory, while the group cache stays keyed on ``panther_ivy``.

**The sections.** Which file a section is in is declared in the library's catalogue, and
the renderer keeps a copy of its own: ``cache.sh`` reads each section from the file it
expects it in, and ``workspace.sh::resolve_active_group`` takes the group from
``selection``. Here every section of the catalogue is written through the handle a hook
uses and read back by those functions, so a section that is added, renamed or filed
elsewhere on one side alone turns this file red.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib.hook_utils import workspace  # noqa: E402
from lib.hook_utils.workspace import (  # noqa: E402
    LOG_DIR_FROM_TEMPDIR,
    resolve_log_dir_with_source,
)
from lib.statusline_cache import Statusline, workspace_root_for  # noqa: E402
from lib.statusline_cache.catalogue import SECTIONS  # noqa: E402
from lib.workspace_root import launcher_workspace_root  # noqa: E402

SID = "folder-parity"
RENDERER = PLUGIN_ROOT / "scripts" / "statusline"
WORKSPACE_SH = RENDERER / "workspace.sh"
_PANTHER_IVY = Path("panther/plugins/services/testers/panther_ivy")


@pytest.fixture(autouse=True)
def _walk_from_the_start(monkeypatch: pytest.MonkeyPatch) -> None:
    """No override and no declared start: the walk alone decides the root."""
    monkeypatch.delenv("IVY_WORKSPACE_ROOT", raising=False)
    monkeypatch.delenv("IVY_OBSERVABILITY_DIR", raising=False)
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.setattr(workspace, "_declared_start", None, raising=False)


def _protocol(protocol_testing: Path, name: str = "bgp") -> Path:
    """A protocol directory with a marker shaped like the real ones."""
    directory = protocol_testing / name
    directory.mkdir(parents=True)
    marker = {"version": 3, "protocol_id": name, "workspace_root_offset": "../.."}
    (directory / ".ivyworkspace").write_text(json.dumps(marker))
    return directory


def _start(base: Path, layout: str) -> tuple[Path, dict[str, str]]:
    """``(start directory, extra environment)`` for each layout."""
    panther_ivy = base / _PANTHER_IVY
    if layout == "panther-root":
        _protocol(panther_ivy / "protocol-testing")
        return base, {}
    if layout == "panther-ivy":
        _protocol(panther_ivy / "protocol-testing")
        return panther_ivy, {}
    if layout == "protocol-directory":
        return _protocol(panther_ivy / "protocol-testing"), {}
    if layout == "two-levels-below":
        start = _protocol(panther_ivy / "protocol-testing") / "bgp_stack" / "deep"
        start.mkdir(parents=True)
        return start, {}
    if layout == "checkout-outside-panther":
        return _protocol(base / "panther_ivy" / "protocol-testing"), {}
    if layout in ("four-levels-below", "five-levels-below"):
        bgp = _protocol(panther_ivy / "protocol-testing")
        start = bgp / "test" / "nordsec" / "quinn-vuln"
        if layout == "five-levels-below":
            start = start / "build"
        start.mkdir(parents=True)
        return start, {}
    if layout == "marker-standalone":
        project = base / "project"
        (project / "models" / "deep").mkdir(parents=True)
        (project / ".ivyworkspace").write_text("{}")
        return project / "models" / "deep", {}
    if layout == "override":
        override = base / "override"
        override.mkdir()
        elsewhere = base / "elsewhere"
        elsewhere.mkdir()
        return elsewhere, {"IVY_WORKSPACE_ROOT": f"{override}/"}
    raise AssertionError(layout)


_LAYOUTS = (
    "panther-root",
    "panther-ivy",
    "protocol-directory",
    "two-levels-below",
    "checkout-outside-panther",
    "four-levels-below",
    "five-levels-below",
    "marker-standalone",
    "override",
)


def _bash_folder(start: Path, env: dict[str, str]) -> str:
    """The folder ``statusline_session_folder`` finds from ``start``, or ``""``."""
    script = (
        'source "$0"; '
        'statusline_session_folder "$PWD" "$1" && printf %s "$STATUSLINE_SESSION_FOLDER"'
    )
    result = subprocess.run(
        ["bash", "-c", script, str(WORKSPACE_SH), SID],
        capture_output=True,
        text=True,
        timeout=20,
        cwd=str(start),
        env={"PATH": "/usr/bin:/bin", **env},
    )
    return result.stdout


@pytest.mark.parametrize("layout", _LAYOUTS)
@pytest.mark.parametrize("observability", ["unset", "set"])
def test_the_renderer_finds_the_records_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, layout: str, observability: str
) -> None:
    base = tmp_path.resolve() / "base"
    base.mkdir()
    start, env = _start(base, layout)
    if observability == "set":
        env["IVY_OBSERVABILITY_DIR"] = str(tmp_path / "obs")
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(start)

    folder, source = resolve_log_dir_with_source(SID)

    assert source != LOG_DIR_FROM_TEMPDIR, f"{layout} resolved no root"
    assert _bash_folder(start, env) == folder


@pytest.mark.parametrize("layout", ("four-levels-below", "checkout-outside-panther"))
def test_the_launchers_root_is_not_the_workspace_root_here(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, layout: str
) -> None:
    """Where the two roots part, the folder follows the launcher's, not the cache key's."""
    base = tmp_path.resolve() / "base"
    base.mkdir()
    start, _env = _start(base, layout)
    monkeypatch.chdir(start)
    launcher = launcher_workspace_root()

    assert launcher is not None and launcher.name == "bgp"
    assert workspace_root_for(str(start)) != launcher
    assert _bash_folder(start, {}) == str(
        launcher / ".observability" / "sessions" / SID
    )


@pytest.mark.parametrize(
    "layout", ("protocol-directory", "four-levels-below", "override")
)
def test_the_writers_files_are_in_the_folder_the_renderer_finds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, layout: str
) -> None:
    """The handle files under the launcher's root; the renderer finds the same files."""
    base = tmp_path.resolve() / "base"
    base.mkdir()
    start, env = _start(base, layout)
    if layout == "override":
        override = Path(env["IVY_WORKSPACE_ROOT"])
        (override / "protocol-testing").mkdir()
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(start)

    folder = Path(_bash_folder(start, env))

    statusline = Statusline(SID)
    session = statusline.write({"claim": {"tickets": []}})
    current_test = statusline.write({"test_file": {"basename": "a.ivy"}})
    assert session.path == folder / "statusline-session.json"
    assert current_test.path == folder / "statusline-current-test.json"


def test_no_root_and_no_override_is_no_folder(tmp_path: Path) -> None:
    """The resolver falls back to the temp folder; the renderer finds nothing there."""
    lonely = tmp_path.resolve() / "lonely" / "dir"
    lonely.mkdir(parents=True)

    assert _bash_folder(lonely, {}) == ""


def test_no_session_id_is_no_folder(tmp_path: Path) -> None:
    base = tmp_path.resolve()
    start, _env = _start(base, "protocol-directory")
    result = subprocess.run(
        [
            "bash",
            "-c",
            'source "$0"; statusline_session_folder "$PWD" ""; echo "rc=$?"',
            str(WORKSPACE_SH),
        ],
        capture_output=True,
        text=True,
        timeout=20,
        cwd=str(start),
        env={"PATH": "/usr/bin:/bin"},
    )
    assert result.stdout.strip() == "rc=1"


# What each section holds and the variables ``cache.sh`` reads from it. ``selection`` has
# none: it is read for the group, so it is told by the file the bar then reads.
_READ_AS: dict[str, tuple[dict, dict[str, str]]] = {
    "workflow": (
        {"name": "build", "phase": "init"},
        {"STC_WF_NAME": "build", "STC_WF_PHASE": "init"},
    ),
    "test_file": (
        {"basename": "a.ivy", "path": "/models/a.ivy"},
        {
            "STC_SESSION_TEST_FILE": "a.ivy",
            "STC_SESSION_TEST_FILE_PATH": "/models/a.ivy",
        },
    ),
    "mcp": (
        {"status": "up", "latency_ms": 7},
        {"STC_MCP_STATUS": "up", "STC_MCP_LATENCY": "7"},
    ),
    "lsp": (
        {"status": "indexing", "indexing": {"phase": "scan", "done": 3, "total": 9}},
        {
            "STC_LSP_STATUS": "indexing",
            "STC_LSP_IDX_PHASE": "scan",
            "STC_LSP_IDX_DONE": "3",
            "STC_LSP_IDX_TOTAL": "9",
        },
    ),
    "model": (
        {"status": "building", "late": True},
        {"STC_MODEL_STATUS": "building", "STC_MODEL_LATE": "1"},
    ),
    "claim": (
        {
            "tickets": [
                {"source": "wayfinder", "where": "bar-map", "id": "04"},
                {"source": "record", "where": "bgp", "id": "7"},
            ]
        },
        {
            "STC_CLAIM_WHERE": "bar-map",
            "STC_CLAIM_ID": "04",
            "STC_CLAIM_MORE": "1",
        },
    ),
    "specialist": (
        {
            "agent": "ivy-refiner-agent",
            "running": [
                {"id": "a1", "agent": "ivy-refiner-agent"},
                {"id": "a2", "agent": "ivy-reviewer-agent"},
            ],
        },
        {
            "STC_SPECIALIST_AGENT": "ivy-refiner-agent",
            "STC_SPECIALIST_RUNNING": "1",
            "STC_SPECIALIST_MORE": "1",
        },
    ),
}


@pytest.fixture
def ivy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A workspace both sides are started in, with nothing recorded yet."""
    start, _env = _start(tmp_path.resolve() / "base", "panther-ivy")
    monkeypatch.chdir(start)
    return start


def _renderer_env() -> dict[str, str]:
    return {
        "PATH": os.environ["PATH"],
        "HOME": os.environ["HOME"],
        "PANTHER_IVY_STATUSLINE_CACHE_ROOT": os.environ[
            "PANTHER_IVY_STATUSLINE_CACHE_ROOT"
        ],
    }


def _shell_reads(start: Path) -> dict[str, str]:
    """Every variable the two loaders of ``cache.sh`` set for this session.

    The files are found as ``main.sh`` finds them: the Session folder, the group in the
    session file, then the group's cache file.
    """
    script = """
        source "$0/workspace.sh"; source "$0/cache.sh"
        detect_statusline_workspace "$PWD" && statusline_session_folder "$PWD" "$1" || exit 1
        session_file="$STATUSLINE_SESSION_FOLDER/$STATUSLINE_SESSION_FILE_NAME"
        group="$(resolve_active_group "$session_file")"
        statusline_cache_load "$session_file" \
            "$(statusline_cache_path "$STATUSLINE_WORKSPACE_ROOT" "$group")"
        statusline_current_test_load \
            "$STATUSLINE_SESSION_FOLDER/$STATUSLINE_CURRENT_TEST_FILE_NAME" "$group"
        for name in "${!STC_@}"; do printf '%s=%s\n' "$name" "${!name}"; done
    """
    result = subprocess.run(
        ["bash", "-c", script, str(RENDERER), SID],
        capture_output=True,
        text=True,
        timeout=20,
        cwd=str(start),
        env=_renderer_env(),
    )
    assert result.returncode == 0, result.stderr
    return dict(line.split("=", 1) for line in result.stdout.splitlines())


def _bar(start: Path) -> str:
    """The bar as ``main.sh`` draws it for this session, without the global one."""
    result = subprocess.run(
        ["bash", str(RENDERER / "main.sh")],
        input=json.dumps({"workspace": {"current_dir": str(start)}, "session_id": SID}),
        capture_output=True,
        text=True,
        timeout=20,
        cwd=str(start),
        env={
            **_renderer_env(),
            "NO_COLOR": "1",
            "PANTHER_IVY_STATUSLINE_MODE": "ivy-only",
        },
    )
    return re.sub(r"\x1b\[[0-9;]*m", "", result.stdout)


def test_every_section_and_every_variable_is_read_here(ivy: Path) -> None:
    """A section or a variable added on one side needs its row above."""
    assert {*_READ_AS, "selection"} == set(SECTIONS)
    Statusline(SID).write({"claim": {"tickets": []}})

    read = set(_shell_reads(ivy)) - {"STC_SESSION_ERROR", "STC_GROUP_ERROR"}

    assert read == {name for _value, shown in _READ_AS.values() for name in shown}


@pytest.mark.parametrize("group", [None, "bgp"])
@pytest.mark.parametrize("section", sorted(_READ_AS))
def test_the_renderer_reads_a_section_where_the_handle_files_it(
    ivy: Path, section: str, group: str | None
) -> None:
    value, shown = _READ_AS[section]
    statusline = Statusline(SID, group)
    assert statusline.write({"selection": {"group": group or ""}}).written
    assert statusline.write({section: value}).written

    read = {name: text for name, text in _shell_reads(ivy).items() if text}

    assert read == {**shown, "STC_SESSION_ERROR": "0", "STC_GROUP_ERROR": "0"}


@pytest.mark.parametrize(
    ("selected", "shown", "hidden"),
    [("bgp", "wf:review", "wf:build"), ("", "wf:build", "wf:review")],
)
def test_the_bar_reads_the_group_the_selection_names(
    ivy: Path, selected: str, shown: str, hidden: str
) -> None:
    """``selection`` is told by the group file the bar reads after it."""
    assert Statusline(SID).write({"workflow": {"name": "build"}}).written
    assert Statusline(SID, "bgp").write({"workflow": {"name": "review"}}).written
    written = Statusline(SID).write(
        {"selection": {"group": selected, "set_by": "explicit"}}
    )
    assert written.written

    bar = _bar(ivy)

    assert shown in bar and hidden not in bar, bar
