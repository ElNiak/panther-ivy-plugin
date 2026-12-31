"""Plugin options and their environment-variable twins: one spelling set, either wins.

Statusline Repair ticket 15, landing ticket 16's rulings (ADR 0005). A boolean
plugin option reaches a hook as ``CLAUDE_PLUGIN_OPTION_<KEY>``; each one also has
an older environment variable. Three surfaces read both names under one rule --
the hooks' ``lib.plugin_option``, the launcher's ``plugin_flag`` shell function in
``scripts/workspace-common.sh``, and the engine's ``_Key`` ``bool`` kind (ivy-lsp,
landed by ticket 24): a value that moves the behaviour away from its default
wins, from either name; empty or unrecognised text is no opinion.

ADR 0002 forbids a shared import, so the engine's spelling sets are read from its
source with ``ast``, and the shell function is run through ``bash``.
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "scripts"))

from lib import plugin_option  # noqa: E402

from tests import _parity  # noqa: E402
from tests._launchers import uv_naming  # noqa: E402
from tests._shared_helpers import LAUNCHERS, launch as _launch  # noqa: E402

WORKSPACE_COMMON =PLUGIN_ROOT / "scripts" / "workspace-common.sh"

#: Every spelling the rule must agree on, including the ones it must ignore.
SPELLINGS = sorted(plugin_option.ON | plugin_option.OFF) + [
    "",
    "maybe",
    " TRUE ",
    "\tOff\n",
    "o n",
    "2",
]


def _engine_bool_sets() -> dict[str, frozenset[str]]:
    """The engine's ``_BOOL_ON`` / ``_BOOL_OFF`` literals, read from its source."""
    found: dict[str, frozenset[str]] = {}
    source = _parity.require_engine("ivy_lsp/infra/config.py").read_text()
    for node in ast.parse(source).body:
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1):
            continue
        target = node.targets[0]
        if not (isinstance(target, ast.Name) and target.id in ("_BOOL_ON", "_BOOL_OFF")):
            continue
        call = node.value
        assert isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
        assert call.func.id == "frozenset", f"{target.id} is no longer a frozenset literal"
        found[target.id] = frozenset(ast.literal_eval(call.args[0]))
    return found


def _shell_flag(key: str, env_name: str, default: int, env: dict[str, str]) -> bool:
    """Run ``plugin_flag`` from ``workspace-common.sh`` and report on/off."""
    result = subprocess.run(
        [
            "bash",
            "-c",
            'source "$1"; if plugin_flag "$2" "$3" "$4"; then echo on; else echo off; fi',
            "_",
            str(WORKSPACE_COMMON),
            key,
            env_name,
            str(default),
        ],
        capture_output=True,
        text=True,
        timeout=10,
        env={"PATH": "/usr/bin:/bin", **env},
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() in ("on", "off"), result.stdout + result.stderr
    return result.stdout.strip() == "on"


# --- the spelling set --------------------------------------------------------


def test_the_hooks_spelling_set_is_the_engines():
    engine = _engine_bool_sets()
    assert engine == {"_BOOL_ON": plugin_option.ON, "_BOOL_OFF": plugin_option.OFF}


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1", True),
        ("true", True),
        ("yes", True),
        ("on", True),
        (" TRUE ", True),
        ("0", False),
        ("false", False),
        ("no", False),
        ("off", False),
        ("\tOff\n", False),
        ("", None),
        ("maybe", None),
        ("o n", None),
        ("2", None),
        (None, None),
    ],
)
def test_parse_bool(raw, expected):
    assert plugin_option.parse_bool(raw) is expected


# --- a number -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("10", 10.0),
        ("0.5", 0.5),
        (" 7.25\n", 7.25),
        ("1e3", 1000.0),
        ("0", 0.0),
        ("-2", -2.0),
    ],
)
def test_parse_number_reads_a_finite_number(raw, expected):
    """A range is the caller's: zero and a negative are numbers here."""
    value = plugin_option.parse_number(raw)
    assert isinstance(value, float)
    assert value == expected


@pytest.mark.parametrize(
    "raw", [None, "", "   ", "abc", "ten", "1,5", "true", "nan", "inf", "-Infinity"]
)
def test_parse_number_has_no_opinion_on_anything_else(raw):
    assert plugin_option.parse_number(raw) is None


# --- either wins --------------------------------------------------------------

_OPT = "CLAUDE_PLUGIN_OPTION_SOME_KEY"
_OLD = "SOME_OLD_VAR"


@pytest.mark.parametrize(
    ("env", "default", "expected"),
    [
        # Default off: an ON from either name wins; nothing vetoes it.
        ({}, False, False),
        ({_OPT: "true"}, False, True),
        ({_OLD: "1"}, False, True),
        ({_OPT: "false", _OLD: "1"}, False, True),
        ({_OPT: "true", _OLD: "0"}, False, True),
        ({_OPT: "false", _OLD: "0"}, False, False),
        ({_OPT: "maybe", _OLD: ""}, False, False),
        # Default on: an OFF from either name wins; nothing vetoes it.
        ({}, True, True),
        ({_OPT: "false"}, True, False),
        ({_OLD: "0"}, True, False),
        ({_OPT: "true", _OLD: "0"}, True, False),
        ({_OPT: "false", _OLD: "1"}, True, False),
        ({_OPT: "true", _OLD: "yes"}, True, True),
        ({_OPT: "", _OLD: "maybe"}, True, True),
    ],
)
def test_a_value_off_the_default_wins_from_either_name(env, default, expected):
    assert plugin_option.plugin_flag("some_key", _OLD, default, environ=env) is expected


def test_plugin_flag_reads_the_process_environment_by_default(monkeypatch):
    monkeypatch.setenv(_OPT, "on")
    monkeypatch.delenv(_OLD, raising=False)
    assert plugin_option.plugin_flag("some_key", _OLD, False) is True


def test_the_option_name_is_the_key_upper_cased():
    assert plugin_option.option_env("injection_mirror") == "CLAUDE_PLUGIN_OPTION_INJECTION_MIRROR"


# --- which name moved it --------------------------------------------------------


@pytest.mark.parametrize(
    ("env", "default", "expected"),
    [
        # Default on: the names that say off, the option's first.
        ({}, True, ()),
        ({_OPT: "false"}, True, (_OPT,)),
        ({_OLD: "0"}, True, (_OLD,)),
        ({_OPT: "false", _OLD: "off"}, True, (_OPT, _OLD)),
        ({_OPT: "true", _OLD: "0"}, True, (_OLD,)),
        ({_OPT: "false", _OLD: "1"}, True, (_OPT,)),
        ({_OPT: "maybe", _OLD: ""}, True, ()),
        # Default off: the names that say on.
        ({}, False, ()),
        ({_OPT: "true"}, False, (_OPT,)),
        ({_OLD: "1"}, False, (_OLD,)),
        ({_OPT: "on", _OLD: "yes"}, False, (_OPT, _OLD)),
        ({_OPT: "false", _OLD: "0"}, False, ()),
    ],
)
def test_the_names_that_move_a_flag_are_reported_the_options_first(env, default, expected):
    """A line that tells the user a default was overridden names the source to change."""
    assert plugin_option.flag_movers("some_key", _OLD, default, environ=env) == expected


@pytest.mark.parametrize("default", [False, True])
@pytest.mark.parametrize("name", [_OPT, _OLD])
@pytest.mark.parametrize("raw", SPELLINGS)
def test_a_flag_is_off_its_default_exactly_when_a_name_moves_it(raw, name, default):
    """One rule answers both questions, so the two answers cannot disagree."""
    env = {name: raw}
    moved = bool(plugin_option.flag_movers("some_key", _OLD, default, environ=env))
    expected = (not default) if moved else default
    assert plugin_option.plugin_flag("some_key", _OLD, default, environ=env) is expected


def test_the_movers_are_read_from_the_process_environment_by_default(monkeypatch):
    monkeypatch.setenv(_OLD, "off")
    monkeypatch.delenv(_OPT, raising=False)
    assert plugin_option.flag_movers("some_key", _OLD, True) == (_OLD,)


# --- the shell function agrees with the hooks helper ---------------------------


@pytest.mark.parametrize("default", [0, 1])
@pytest.mark.parametrize("name", [_OPT, _OLD])
@pytest.mark.parametrize("raw", SPELLINGS)
def test_the_shell_function_agrees_with_the_hooks_helper(raw, name, default):
    env = {name: raw}
    expected = plugin_option.plugin_flag("some_key", _OLD, bool(default), environ=env)
    assert _shell_flag("some_key", _OLD, default, env) is expected


@pytest.mark.parametrize(
    ("env", "default"),
    [
        ({_OPT: "false", _OLD: "1"}, 0),
        ({_OPT: "true", _OLD: "0"}, 0),
        ({_OPT: "true", _OLD: "0"}, 1),
        ({_OPT: "false", _OLD: "1"}, 1),
        ({}, 0),
        ({}, 1),
    ],
)
def test_the_shell_function_applies_either_wins(env, default):
    expected = plugin_option.plugin_flag("some_key", _OLD, bool(default), environ=env)
    assert _shell_flag("some_key", _OLD, default, env) is expected


# --- a string option: its variable decides first --------------------------------

_BY_OPTION = "the plugin option some_key"

#: One table for every reader of a string option: the variable's value and the option's
#: stored value (``None`` for a name that is not set), then the value a reader returns and
#: the name that supplied it. A reader added on another surface reads the same rows.
_STRING_ROWS = [
    # Neither name is set.
    (None, None, ("", "")),
    # One name is set.
    (None, "alpha", ("alpha", _BY_OPTION)),
    ("alpha", None, ("alpha", _OLD)),
    # Both are set: the variable decides.
    ("alpha", "beta", ("alpha", _OLD)),
    # An empty or blank variable is not a value, so the option decides.
    ("", "beta", ("beta", _BY_OPTION)),
    (" \t\n", "beta", ("beta", _BY_OPTION)),
    # An empty or blank option is none.
    (None, "", ("", "")),
    (None, " \r\f\v ", ("", "")),
    ("", "", ("", "")),
    (" ", "\n", ("", "")),
    # Outer whitespace goes; case and inner whitespace stay.
    ("  alpha \n", None, ("alpha", _OLD)),
    (None, "\tAlpha Beta ", ("Alpha Beta", _BY_OPTION)),
    ("ALPHA", "alpha", ("ALPHA", _OLD)),
    # Six ASCII characters are outer whitespace and no others: an em space and a no-break
    # space stay, under every locale.
    (" alpha ", None, (" alpha ", _OLD)),
    (None, " alpha ", (" alpha ", _BY_OPTION)),
]


def _string_env(variable: str | None, option: str | None) -> dict[str, str]:
    env = {}
    if variable is not None:
        env[_OLD] = variable
    if option is not None:
        env[_OPT] = option
    return env


def _shell_string(key: str, env_name: str, env: dict[str, str], locale: str) -> tuple[str, str]:
    """Run ``plugin_string`` from ``workspace-common.sh``; return the two names it sets.

    The shell runs under ``set -euo pipefail``, as ``start-serena.sh`` does, so a variable
    the function left unassigned, or a non-zero return, fails the run.
    """
    result = subprocess.run(
        [
            "bash",
            "-c",
            'set -euo pipefail; source "$1"; plugin_string "$2" "$3"; '
            'printf "%s\\0%s\\0" "$PLUGIN_STRING" "$PLUGIN_STRING_SOURCE"',
            "_",
            str(WORKSPACE_COMMON),
            key,
            env_name,
        ],
        capture_output=True,
        encoding="utf-8",
        timeout=10,
        env={"PATH": "/usr/bin:/bin", "LC_ALL": locale, **env},
    )
    assert result.returncode == 0, result.stderr
    value, source, rest = result.stdout.split("\0")
    assert rest == ""
    return value, source


@pytest.mark.parametrize(("variable", "option", "expected"), _STRING_ROWS)
def test_a_string_option_reads_its_variable_first(variable, option, expected):
    """The hooks' reader returns every row of the table: the value and its source."""
    env = _string_env(variable, option)
    assert plugin_option.plugin_string("some_key", _OLD, environ=env) == expected


def test_plugin_string_reads_the_process_environment_by_default(monkeypatch):
    """With no environment passed, a hook reads the one it was started with."""
    monkeypatch.setenv(_OPT, "alpha")
    monkeypatch.delenv(_OLD, raising=False)
    assert plugin_option.plugin_string("some_key", _OLD) == ("alpha", _BY_OPTION)


@pytest.mark.parametrize("locale", ["C", "en_US.UTF-8"])
@pytest.mark.parametrize(("variable", "option", "expected"), _STRING_ROWS)
def test_the_shell_string_reader_agrees_with_the_hooks_helper(variable, option, expected, locale):
    """Both readers return every row of the table, whatever locale the launcher runs under."""
    env = _string_env(variable, option)
    assert plugin_option.plugin_string("some_key", _OLD, environ=env) == expected
    assert _shell_string("some_key", _OLD, env, locale) == expected


_ENGINE_SOURCE = {
    "": "",
    _OLD: "IVY_STARTING_WORKSPACE",
    _BY_OPTION: "the plugin option starting_workspace",
}


@pytest.mark.parametrize(("variable", "option", "expected"), _STRING_ROWS)
def test_the_engines_starting_workspace_reader_returns_every_row(variable, option, expected):
    """The engine's reader of the starting workspace returns every row, as the hooks' does.

    The engine reads one option under its own two names, so each row's names are
    renamed to them; the value is the row's, and the source is the row's under
    those names. The hooks' reader, asked for the same option, returns the same.
    """
    config = _parity.import_engine("ivy_lsp.infra.config")
    env = {}
    if variable is not None:
        env["IVY_STARTING_WORKSPACE"] = variable
    if option is not None:
        env["CLAUDE_PLUGIN_OPTION_STARTING_WORKSPACE"] = option
    value, source = expected
    assert config.starting_workspace(env) == (value, _ENGINE_SOURCE[source])
    assert config.starting_workspace(env) == plugin_option.plugin_string(
        "starting_workspace", "IVY_STARTING_WORKSPACE", environ=env
    )


def test_the_hooks_single_import_site_carries_the_string_reader():
    """A hook imports the reader from ``lib.hook_utils``, as it does ``plugin_flag``."""
    from lib import hook_utils

    assert hook_utils.plugin_string is plugin_option.plugin_string
    assert "plugin_string" in hook_utils.__all__


# --- no hook reads an option's twin around the helper ---------------------------

_TWINS = {
    "IVY_OBSERVABILITY_ENABLED",
    "IVY_INJECTION_MIRROR",
    "IVY_DISPATCH_G6",
    "PANTHER_IVY_TICKET_CLAIM",
    "IVY_STARTING_WORKSPACE",
}


def _direct_environment_reads(path: Path) -> list[str]:
    """``os.environ.get(<twin>)``, ``os.getenv(<twin>)`` and ``os.environ[<twin>]``."""
    found = []
    for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
        key = None
        if isinstance(node, ast.Call) and node.args:
            func = ast.unparse(node.func)
            if func in ("os.environ.get", "os.getenv"):
                key = node.args[0]
        elif isinstance(node, ast.Subscript) and ast.unparse(node.value) == "os.environ":
            key = node.slice
        if isinstance(key, ast.Constant) and key.value in _TWINS:
            found.append(f"{path.name}:{getattr(node, 'lineno', '?')} reads {key.value}")
    return found


def test_no_hook_reads_an_options_twin_directly():
    """Every hook reads both names through ``plugin_flag`` (ticket 15 sites 2c and 3).

    A direct read of the old variable is how six sites came to honour
    ``"0"`` alone and ignore the option; this keeps a seventh from appearing.
    """
    scripts = PLUGIN_ROOT / "hooks" / "scripts"
    reads = [hit for path in sorted(scripts.rglob("*.py")) for hit in _direct_environment_reads(path)]
    assert reads == []


def test_only_the_session_start_hook_names_the_folder_caps_variable():
    """The folder cap has two names and one reader, which applies their order.

    A second hook that read the variable for itself would honour one name and
    ignore the stored option.
    """
    scripts = PLUGIN_ROOT / "hooks" / "scripts"
    readers = sorted(
        str(path.relative_to(scripts))
        for path in scripts.rglob("*.py")
        if any(
            isinstance(node, ast.Constant) and node.value == "IVY_SESSION_FOLDERS_CAP_GB"
            for node in ast.walk(ast.parse(path.read_text(), filename=str(path)))
        )
    )
    assert readers == ["workspace/detect.py"]


# --- knowledge capture: the hook's default is the manifest's --------------------

TURN_END = PLUGIN_ROOT / "hooks" / "scripts" / "record" / "turn-end.py"
MANIFEST = PLUGIN_ROOT / ".claude-plugin" / "plugin.json"


def _literal_constants(path: Path) -> dict[str, object]:
    """The module-level names a script assigns from literals, read from its source."""
    found: dict[str, object] = {}
    for node in ast.parse(path.read_text(), filename=str(path)).body:
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1):
            continue
        target = node.targets[0]
        if not isinstance(target, ast.Name):
            continue
        try:
            found[target.id] = ast.literal_eval(node.value)
        except ValueError:
            continue
    return found


def test_the_knowledge_capture_default_is_the_one_the_manifest_declares():
    """A hook is handed an option only when the user stored a value.

    With nothing stored the hook's own default decides, so it has to be the
    default the manifest shows the user. The hook's script name is not an
    importable module name, so its constants are read from its source.
    """
    declared = json.loads(MANIFEST.read_text())["userConfig"]["enable_knowledge_capture"]
    constants = _literal_constants(TURN_END)
    assert declared["type"] == "boolean"
    assert constants["_CAPTURE_OPTION"] == "enable_knowledge_capture"
    assert constants["_CAPTURE_VARIABLE"] == "IVY_DISPATCH_G6"
    assert constants["_CAPTURE_DEFAULT"] is True
    assert declared["default"] is constants["_CAPTURE_DEFAULT"]


# --- the folder cap: the hook's numbers are the manifest's ----------------------

DETECT = PLUGIN_ROOT / "hooks" / "scripts" / "workspace" / "detect.py"


def test_the_folder_caps_default_range_and_unit_are_the_ones_the_manifest_declares():
    """With nothing stored the hook's own default decides, and it clamps to its own range.

    Claude Code's setters refuse a number outside the declared range, and the
    hook moves one that reaches it anyway to the nearest bound, so the two
    ranges have to be one. The description states the unit the hook multiplies
    by.
    """
    declared = json.loads(MANIFEST.read_text())["userConfig"]["session_folders_cap_gb"]
    constants = _literal_constants(DETECT)
    assert declared["type"] == "number"
    assert constants["_CAP_OPTION"] == "session_folders_cap_gb"
    assert constants["_CAP_VARIABLE"] == "IVY_SESSION_FOLDERS_CAP_GB"
    assert declared["default"] == constants["_CAP_DEFAULT_GB"]
    assert declared["min"] == constants["_CAP_MIN_GB"]
    assert declared["max"] == constants["_CAP_MAX_GB"]
    assert f"1 GB = {constants['_GB']:,} bytes" in declared["description"]


# --- the startup wait: the hook's numbers are the manifest's --------------------

INDEXING_WAIT = PLUGIN_ROOT / "hooks" / "scripts" / "mcp" / "indexing-wait.py"


def test_the_startup_waits_default_and_range_are_the_ones_the_manifest_declares():
    """With nothing stored the hook's own default decides, and it clamps the option to its own
    range, so the two ranges have to be one. The description names the variable's longer limit.
    """
    declared = json.loads(MANIFEST.read_text())["userConfig"]["startup_wait_seconds"]
    constants = _literal_constants(INDEXING_WAIT)
    assert declared["type"] == "number"
    assert constants["_WAIT_OPTION"] == "startup_wait_seconds"
    assert constants["_WAIT_VARIABLE"] == "IVY_LSP_INDEX_TIMEOUT"
    assert declared["default"] == constants["_DEFAULT_WAIT_S"]
    assert declared["min"] == constants["_MIN_WAIT_S"]
    assert declared["max"] == constants["_OPTION_MAX_WAIT_S"]
    assert f"up to {constants['_VARIABLE_MAX_WAIT_S']} seconds" in declared["description"]


# --- the ticket claim: the rule's default is the manifest's ---------------------

TICKET_CLAIM = PLUGIN_ROOT / "hooks" / "scripts" / "lib" / "ticket_claim.py"


def test_the_ticket_claim_default_is_the_one_the_manifest_declares():
    """With nothing stored the rule's own default decides, so it is the one the user is shown."""
    declared = json.loads(MANIFEST.read_text())["userConfig"]["enable_ticket_claim"]
    constants = _literal_constants(TICKET_CLAIM)
    assert declared["type"] == "boolean"
    assert constants["OPTION_KEY"] == "enable_ticket_claim"
    assert constants["OPTION_ENV"] == "PANTHER_IVY_TICKET_CLAIM"
    assert constants["OPTION_DEFAULT"] is False
    assert declared["default"] is constants["OPTION_DEFAULT"]


# --- force_reinstall: the launcher's uvx branch (site 2b) ----------------------

LAUNCHER = PLUGIN_ROOT / "scripts" / "start-ivy-server.sh"


def _launch_through_a_recording_uvx(tmp_path: Path, extra_env: dict[str, str]) -> list[str]:
    """Run the launcher on its local-source ``uvx`` branch; return uvx's argv.

    ``IVY_LSP_DEV_ROOT`` names a tree holding ``ivy_lsp/`` and no ``.venv``, which
    is the one branch ``$REINSTALL_FLAG`` reaches. The stand-in ``uvx`` records
    its arguments and exits. Every machine-shared path is redirected into
    ``tmp_path``, as ``tests/test_start_ivy_server.py`` does.
    """
    source = tmp_path / "src"
    (source / "ivy_lsp").mkdir(parents=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    record = tmp_path / "uvx-argv"
    uvx = bin_dir / "uvx"
    uvx.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{record}"\n')
    uvx.chmod(0o755)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    for sub in ("logs", "home", "obs"):
        (tmp_path / sub).mkdir()
    env = {
        "PATH": f"{bin_dir}:/usr/bin:/bin:{uv_naming(tmp_path / 'uv')}",
        "HOME": str(tmp_path / "home"),
        "IVY_WORKSPACE_ROOT": str(workspace),
        "IVY_LSP_DEV_ROOT": str(source),
        "IVY_LSP_LOG_DIR": str(tmp_path / "logs"),
        "IVY_OBSERVABILITY_DIR": str(tmp_path / "obs"),
        "IVY_SESSION_ID": "option-test-1",
        **extra_env,
    }
    subprocess.run(
        ["bash", str(LAUNCHER), "--mode", "mcp"],
        capture_output=True,
        text=True,
        timeout=30,
        cwd=str(workspace),
        env=env,
    )
    assert record.is_file(), "the launcher never reached its uvx branch"
    return record.read_text().splitlines()


@pytest.mark.parametrize(
    ("env", "reinstall"),
    [
        ({}, False),
        ({"CLAUDE_PLUGIN_OPTION_FORCE_REINSTALL": "true"}, True),
        ({"IVY_LSP_FORCE_REINSTALL": "1"}, True),
        ({"IVY_LSP_FORCE_REINSTALL": "true"}, True),
        ({"CLAUDE_PLUGIN_OPTION_FORCE_REINSTALL": "false", "IVY_LSP_FORCE_REINSTALL": "1"}, True),
        ({"CLAUDE_PLUGIN_OPTION_FORCE_REINSTALL": "true", "IVY_LSP_FORCE_REINSTALL": "0"}, True),
        ({"CLAUDE_PLUGIN_OPTION_FORCE_REINSTALL": "false", "IVY_LSP_FORCE_REINSTALL": "0"}, False),
    ],
)
def test_force_reinstall_reaches_the_launcher_from_either_name(tmp_path, env, reinstall):
    argv = _launch_through_a_recording_uvx(tmp_path, env)
    assert ("--reinstall" in argv) is reinstall, argv


# --- enable_serena: the Serena gate (site 4) ------------------------------------

START_SERENA = PLUGIN_ROOT / "scripts" / "start-serena.sh"


def _serena_gate(tmp_path: Path, extra_env: dict[str, str]) -> subprocess.CompletedProcess:
    """Run ``start-serena.sh`` with a bare environment, as ``TestSerenaOptIn`` does.

    The gate held when the script says ``Disabled`` and exits 0; past the gate it
    goes looking for ``panther-serena``, which a temp directory does not hold. The
    log that launch leaves goes to directories inside ``tmp_path``.
    """
    (tmp_path / "tmp").mkdir(exist_ok=True)
    return subprocess.run(
        ["bash", str(START_SERENA)],
        capture_output=True,
        text=True,
        timeout=10,
        cwd=str(tmp_path),
        env={
            "PATH": "/usr/bin:/bin",
            "HOME": str(tmp_path),
            "IVY_LSP_LOG_DIR": str(tmp_path),
            "TMPDIR": str(tmp_path / "tmp"),
            **extra_env,
        },
    )


@pytest.mark.parametrize(
    ("env", "enabled"),
    [
        ({}, False),
        ({"PANTHER_IVY_ENABLE_SERENA": ""}, False),
        ({"PANTHER_IVY_ENABLE_SERENA": "false"}, False),
        ({"CLAUDE_PLUGIN_OPTION_ENABLE_SERENA": "false"}, False),
        ({"CLAUDE_PLUGIN_OPTION_ENABLE_SERENA": "false", "PANTHER_IVY_ENABLE_SERENA": "off"}, False),
        ({"CLAUDE_PLUGIN_OPTION_ENABLE_SERENA": "true"}, True),
        ({"PANTHER_IVY_ENABLE_SERENA": "1"}, True),
        ({"CLAUDE_PLUGIN_OPTION_ENABLE_SERENA": "true", "PANTHER_IVY_ENABLE_SERENA": "false"}, True),
        ({"CLAUDE_PLUGIN_OPTION_ENABLE_SERENA": "false", "PANTHER_IVY_ENABLE_SERENA": "yes"}, True),
    ],
)
def test_the_serena_gate_reads_both_names(tmp_path, env, enabled):
    """Ticket 14 measured ``false`` launching Serena (the gate honoured ``"0"`` alone);
    ticket 16 ruling 7: either name turns it on, and every off spelling keeps it off.
    """
    result = _serena_gate(tmp_path, env)
    if enabled:
        assert "Disabled" not in result.stderr, result.stderr
    else:
        assert result.returncode == 0, result.stderr
        assert "Disabled" in result.stderr


def test_the_serena_server_gets_the_option_under_its_own_name():
    """``.mcp.json`` no longer writes the option into ``PANTHER_IVY_ENABLE_SERENA``,
    which overrode the user's own variable on the server (ticket 16 ruling 7).
    """
    env = _server_env(".mcp.json", "mcpServers", "serena")
    assert env.get("CLAUDE_PLUGIN_OPTION_ENABLE_SERENA") == "${user_config.enable_serena}"
    assert "PANTHER_IVY_ENABLE_SERENA" not in env


# --- the servers' delivery: placeholders into the option's own name ------------


def _server_env(manifest: str, *path: str) -> dict[str, str]:
    data = json.loads((PLUGIN_ROOT / manifest).read_text())
    for key in path:
        data = data[key]
    return data["env"]


_SERVERS = [
    (".mcp.json", ("mcpServers", "ivy-tools")),
    (".lsp.json", ("ivy",)),
]


@pytest.mark.parametrize(
    ("key", "old_name"),
    [
        ("force_reinstall", "IVY_LSP_FORCE_REINSTALL"),
        ("observability_enabled", "IVY_OBSERVABILITY_ENABLED"),
    ],
)
@pytest.mark.parametrize(("manifest", "path"), _SERVERS)
def test_the_servers_get_each_option_under_its_own_name(manifest, path, key, old_name):
    """Ticket 16 ruling 3: the placeholder feeds ``CLAUDE_PLUGIN_OPTION_<KEY>``,
    never the old name, so the option cannot override a developer's own old
    variable; ``.lsp.json``'s ``${IVY_LSP_FORCE_REINSTALL:-0}`` (which clobbered
    an inherited ``=1`` if passed literally) is gone. The engine reads the
    observability option itself since ivy-lsp ticket 24.
    """
    env = _server_env(manifest, *path)
    assert env.get(plugin_option.option_env(key)) == f"${{user_config.{key}}}"
    assert old_name not in env


#: Every server block the plugin starts: the two engine servers and Serena, whose
#: engine child inherits Serena's environment.
_EVERY_SERVER = [*_SERVERS, (".mcp.json", ("mcpServers", "serena"))]

#: The options every block gets, each with the variable that sets it for one launch.
_OPTIONS_FOR_EVERY_SERVER = [
    ("starting_workspace", "IVY_STARTING_WORKSPACE"),
    ("tool_timeout_scale", "IVY_LSP_TOOL_TIMEOUT_SCALE"),
    ("enable_rfc_offline", "IVY_LSP_RFC_OFFLINE"),
    ("enable_prewarm_model", "IVY_LSP_PREWARM_MODEL"),
    ("enable_prewarm_graph", "IVY_LSP_PREWARM_GRAPH"),
]


@pytest.mark.parametrize(("key", "variable"), _OPTIONS_FOR_EVERY_SERVER)
@pytest.mark.parametrize(("manifest", "path"), _EVERY_SERVER)
def test_every_server_block_gets_the_option_under_its_own_name(manifest, path, key, variable):
    """The placeholder feeds ``CLAUDE_PLUGIN_OPTION_<KEY>`` and no block sets the variable.

    A block that wrote the stored option into the variable would hand it to the server
    under the name a launch uses to override it, and a launcher would then log the wrong
    source. The key must be one the manifest declares: Claude Code drops a server whose
    block names an option that has no value at all.
    """
    env = _server_env(manifest, *path)
    assert env.get(plugin_option.option_env(key)) == f"${{user_config.{key}}}"
    assert variable not in env
    assert key in json.loads(MANIFEST.read_text())["userConfig"]


#: The ``.lsp.json`` variables the ``serena`` block leaves out, each with the reason.
_SERENA_LEAVES_OUT = {
    "CLAUDE_PLUGIN_OPTION_FORCE_REINSTALL": (
        "only start-ivy-server.sh's uvx branch reads it, and Serena starts its Language "
        "Server as the bare ivy_lsp found on PATH, never through uvx"
    ),
}


def test_the_serena_block_passes_every_variable_the_lsp_json_block_does():
    """The Language Server Serena starts runs with what ``.lsp.json`` gives Claude Code's.

    Serena starts the bare ``ivy_lsp`` with its own environment, adding only the include
    and exclude paths and the workspace root, so a variable ``.lsp.json`` sets reaches
    that server only through the ``serena`` block. Each one must be there with the same
    value, or be named in the map above with the reason it is left out. The check runs
    one way: the block's own variables, such as the Serena switch, are not checked
    against ``.lsp.json``.
    """
    lsp = _server_env(".lsp.json", "ivy")
    serena = _server_env(".mcp.json", "mcpServers", "serena")
    differing = {
        key: (value, serena.get(key))
        for key, value in lsp.items()
        if key not in _SERENA_LEAVES_OUT and serena.get(key) != value
    }
    assert differing == {}


def test_every_variable_the_serena_block_leaves_out_is_one_lsp_json_sets():
    """An exemption for a variable ``.lsp.json`` no longer sets is stale, so it fails."""
    stale = set(_SERENA_LEAVES_OUT) - set(_server_env(".lsp.json", "ivy"))
    assert stale == set()


# --- the starting workspace: each launcher says what it was handed --------------

_STARTING_OPTION = "CLAUDE_PLUGIN_OPTION_STARTING_WORKSPACE"
_STARTING_VARIABLE = "IVY_STARTING_WORKSPACE"


@pytest.mark.parametrize(
    ("env", "line"),
    [
        (
            {_STARTING_OPTION: "alpha"},
            "Starting workspace: alpha (source: the plugin option starting_workspace)",
        ),
        (
            {_STARTING_OPTION: "alpha", _STARTING_VARIABLE: " beta "},
            "Starting workspace: beta (source: IVY_STARTING_WORKSPACE)",
        ),
        ({_STARTING_OPTION: ""}, "Starting workspace: none set"),
        ({}, "Starting workspace: none set"),
    ],
    ids=["option", "variable-over-option", "empty-option", "unset"],
)
@pytest.mark.parametrize("launcher", LAUNCHERS)
def test_every_launcher_logs_the_starting_workspace_it_was_handed(tmp_path, launcher, env, line):
    """One line per launch, and both names reach the server as they were given."""
    environment, log = _launch(tmp_path, launcher, env)
    prefix = "[serena]" if launcher == "serena" else f"[ivy-{launcher}]"
    assert log.count("Starting workspace:") == 1
    assert f"{prefix} {line}\n" in log
    handed = dict(pair.partition("=")[::2] for pair in environment.splitlines())
    for name, value in env.items():
        assert handed.get(name) == value
