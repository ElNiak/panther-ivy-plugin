"""What more than one test file needs, and no other helper module holds.

A test file never imports another one
(``tests/test_shared_helper_discipline.py``), so a helper, a constant or a table
that a second file needs lives here: the gate and verdict-line hooks run on a
payload, the reader of a hook's own line, the readers of ``hooks.json`` and of a
hand-kept event set, the launchers under test, a throwaway engine repository, and
the tool parameters the documentation is checked against.

Helpers with a subject of their own have their own modules beside this one, each
named ``_*.py``. This one uses ``_hook_run.py`` (one run of a hook script),
``_launchers.py`` (one launcher run to its ``exec``), ``_listed_files.py`` (git
without the caller's variables), ``_parity.py`` (the plugin's root) and
``_reply.py`` (an ivy-tools reply, and ``hooks/scripts`` on ``sys.path``).
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

from tests._hook_run import run_hook_script
from tests._launchers import ivy_server_launch, serena_launch
from tests._listed_files import GIT_ENV
from tests._parity import PLUGIN_ROOT
from tests._reply import reply_blocks  # puts hooks/scripts on sys.path

HOOK_SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"

from lib.hook_command import registered_script  # noqa: E402
from lib.statusline_cache import UNREAD_WRITE_MARK  # noqa: E402


# ----------------------------------------------- the gate hooks, run on a payload

IVY_VERIFY = "mcp__plugin_panther-ivy-plugin_ivy-tools__ivy_verify"
RECORD_WORKFLOW_ERROR = str(HOOK_SCRIPTS / "record/workflow-error.py")
#: The session every fixture flag is stamped with and every payload carries.
GATE_SESSION_ID = "gate-test-1"


def run_gate_hook(
    script: str,
    payload: dict,
    *,
    extra_argv: list[str] | None = None,
    env_overrides: dict[str, str] | None = None,
) -> dict | None:
    """Run a hook script on a payload and return what it printed.

    Args:
        script: The hook script's path.
        payload: The hook input. It gets ``GATE_SESSION_ID`` as its session
            when it names none.
        extra_argv: Arguments after the script's path.
        env_overrides: Variables set over the current environment, which the
            hook inherits without ``IVY_WORKSPACE_ROOT``.

    Returns:
        The parsed JSON output, or None when the hook printed nothing.
    """
    # Every payload is this session's: a writer files by the flag its session
    # owns, and `make_workspace` stamps that flag.
    body = dict(payload)
    body.setdefault("session_id", GATE_SESSION_ID)
    proc = run_hook_script(
        script,
        body,
        argv=extra_argv or [],
        env={"CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT), **(env_overrides or {})},
        unset=["IVY_WORKSPACE_ROOT"],
        timeout=5,
        raw=True,
    )
    assert proc.returncode == 0, f"{script} exited {proc.returncode}: {proc.stderr}"
    return json.loads(proc.stdout) if proc.stdout.strip() else None


def make_workspace(
    tmpdir: str,
    *,
    workflow: str,
    phase: str,
    methodology: str = "nct",
    scaffold_state: bool = True,
) -> dict[str, str]:
    """Create an Ivy-workspace skeleton inside tmpdir.

    Layout:
      tmpdir/
        protocol-testing/
          bgp/
            .panther-ivy/
              active-workflow      (yaml)
              build-state.yaml     (yaml, if scaffold_state=True)
            bgp_stack/
              bgp_open.ivy         (placeholder layer file)
            bgp_tests/
              bgp_server_test_session.ivy  (placeholder test spec)

    Args:
        tmpdir: An existing directory that holds no ``protocol-testing/``.
        workflow: The active workflow's name.
        phase: The active workflow's phase.
        methodology: The build state's methodology.
        scaffold_state: Whether ``build-state.yaml`` is written.

    Returns:
        The paths of ``tmpdir``, ``protocol_dir``, ``layer_file``, ``test_file``
        and ``journal``, by those names. The journal is not created.
    """
    proto = Path(tmpdir) / "protocol-testing" / "bgp"
    state_dir = proto / ".panther-ivy"
    state_dir.mkdir(parents=True)
    with open(state_dir / "active-workflow", "w") as f:
        yaml.safe_dump(
            {
                "workflow": workflow,
                "phase": phase,
                "started": "2026-01-01T00:00:00+00:00",
                "session_id": GATE_SESSION_ID,
            },
            f,
        )
    if scaffold_state:
        with open(state_dir / "build-state.yaml", "w") as f:
            yaml.safe_dump(
                {
                    "workflow": workflow,
                    "protocol": "bgp",
                    "methodology": methodology,
                    "started": "2026-01-01T00:00:00+00:00",
                    "layers": {
                        "bgp_open": {
                            "file": "bgp_stack/bgp_open.ivy",
                            "status": "pending",
                        }
                    },
                },
                f,
            )
    layer_dir = proto / "bgp_stack"
    layer_dir.mkdir()
    layer_file = layer_dir / "bgp_open.ivy"
    layer_file.write_text("#lang ivy1.7\n")
    test_dir = proto / "bgp_tests"
    test_dir.mkdir()
    test_file = test_dir / "bgp_server_test_session.ivy"
    test_file.write_text("#lang ivy1.7\n")
    return {
        "tmpdir": tmpdir,
        "protocol_dir": str(proto),
        "layer_file": str(layer_file),
        "test_file": str(test_file),
        "journal": str(state_dir / "workflow-journal.yaml"),
    }


def read_journal(path: str) -> list[dict[str, Any]]:
    """Return a workflow journal's events.

    Args:
        path: The journal's path.

    Returns:
        The events in file order, empty when the file is absent or empty.
    """
    if not os.path.exists(path):
        return []
    with open(path) as f:
        data = yaml.safe_load(f)
    return data or []


#: A step marker at the start of a line: its number, and its letter if it has one.
_STEP = re.compile(r"(?m)^(\d+)([a-z]?)\. ")


def assert_numbered_without_a_gap(directive: str) -> None:
    """Assert that a directive's steps read 1, 2, 3 and so on, none lettered.

    Args:
        directive: The text a gate hook gives the model.
    """
    steps = _STEP.findall(directive)
    assert steps, "the directive lost its numbered steps"
    assert [f"{n}{letter}" for n, letter in steps if letter] == [], steps
    numbers = [int(n) for n, _ in steps]
    assert numbers == list(range(1, len(numbers) + 1)), numbers


# ------------------------------------------------------------- the verdict line


def run_verdict_line_hook(
    tool_name: str,
    tool_response: object,
    workflow: str | None = None,
    phase: str | None = None,
    tmp_path: Path | None = None,
    tool_input: dict | None = None,
) -> dict | None:
    """Run ``render/tool-result.py`` on one tool result.

    Args:
        tool_name: The full MCP tool name the hook is handed.
        tool_response: The result. A dict is sent as the reply the engine
            writes for it, its reply header as a text block
            (``tests/_reply.py``). Anything else is sent as given.
        workflow: The active workflow, written only when ``tmp_path`` is given.
        phase: That workflow's phase.
        tmp_path: A directory that becomes the hook's workspace.
        tool_input: The call's arguments, sent only when given: a per-action
            line takes its isolate from it when the detail prefix cannot be
            read.

    Returns:
        The parsed JSON output, or None when the hook printed nothing.
    """
    if isinstance(tool_response, dict):
        tool_response = reply_blocks(tool_response, tool=tool_name.rsplit("__", 1)[-1])
    # session_id as the runtime always sends it: without one the outcome
    # record's "not written" WARN leads the line.
    body = {
        "session_id": "render-tool-result-test",
        "tool_name": tool_name,
        "tool_response": tool_response,
    }
    if tool_input is not None:
        body["tool_input"] = tool_input
    env = {"CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT)}

    if workflow and tmp_path:
        proto_dir = tmp_path / "protocol-testing"
        proto_dir.mkdir(parents=True, exist_ok=True)
        state_dir = proto_dir / ".panther-ivy"
        state_dir.mkdir(exist_ok=True)
        state = {"workflow": workflow}
        if phase:
            state["phase"] = phase
        (state_dir / "active-workflow").write_text(yaml.safe_dump(state))
        env["IVY_WORKSPACE_ROOT"] = str(tmp_path)
    elif tmp_path:
        proto_dir = tmp_path / "protocol-testing"
        proto_dir.mkdir(parents=True, exist_ok=True)
        env["IVY_WORKSPACE_ROOT"] = str(tmp_path)

    proc = run_hook_script(
        HOOK_SCRIPTS / "render/tool-result.py", body, env=env, timeout=5, raw=True
    )
    assert proc.returncode == 0, f"Hook exited {proc.returncode}: {proc.stderr}"
    return json.loads(proc.stdout) if proc.stdout.strip() else None


# ------------------------------------------------------------ a hook's own line


def hook_line(message: str) -> str:
    """Take off a hook's line what ``emit_hook_output`` wraps around it.

    A drained warning leads as ``WARN: <cause> | ``: a hook run in-process, or
    on a payload that names no session, draws the ledger's. A line whose envelope
    also carries model context ends in `` -> model <size>``. Neither is the
    hook's wording.

    Args:
        message: The envelope's ``systemMessage``.

    Returns:
        The line as the hook worded it.

    Raises:
        AssertionError: The warning says that the hook left a statusline write
            result unread. That one is never taken off: it is the hook's fault,
            so the test that reads the line fails, whatever it compares.
    """
    if message.startswith("WARN:") and " | " in message:
        block, message = message.split(" | ", 1)
        assert UNREAD_WRITE_MARK not in block, block
    return re.sub(r" -> model .*$", "", message)


# ---------------------------------------- the readers of hooks.json and event sets


def load_hooks_json() -> dict:
    """Return ``hooks/hooks.json`` as it is on disk."""
    path = PLUGIN_ROOT / "hooks" / "hooks.json"
    return json.loads(path.read_text(encoding="utf-8"))


def iter_hook_entries(config: dict, event_name: str) -> Iterator[tuple[str, str]]:
    """Yield every ``(matcher, command)`` pair registered under one event.

    Args:
        config: The parsed ``hooks.json``.
        event_name: The event's key.

    Yields:
        One pair per hook command, an absent matcher as an empty string.
    """
    for entry in config["hooks"].get(event_name, []):
        matcher = entry.get("matcher", "")
        for hook in entry.get("hooks", []):
            yield matcher, hook.get("command", "")


def script_path_from_command(command: str) -> str | None:
    """Extract the hook script's path from a command string, as the hooks read it.

    Args:
        command: A hook command as ``hooks.json`` spells it.

    Returns:
        The path relative to the plugin root, or None when the command names no script.
    """
    registered = registered_script(command)
    return registered[0] if registered else None


def registered_events_by_script(config: dict) -> dict[str, set[str]]:
    """Map each ``hooks/scripts/...`` relative path to its registered events.

    Args:
        config: The parsed ``hooks.json``.

    Returns:
        The events by script path; a command that names no script is left out.
    """
    registered: dict[str, set[str]] = {}
    for event_name, entries in config["hooks"].items():
        for entry in entries:
            for hook in entry.get("hooks", []):
                rel = script_path_from_command(hook.get("command", ""))
                if rel is None:
                    continue
                registered.setdefault(rel, set()).add(event_name)
    return registered


def parse_event_set(py_file: Path, var_name: str = "_VALID_EVENT_TYPES") -> set[str]:
    """Extract the literal frozenset assigned to ``var_name``.

    Defaults to ``_VALID_EVENT_TYPES``; also used for other sets, such as
    ``_OPEN_PAYLOAD_TYPES``, rather than duplicating this walk for each.

    Uses ast so we don't have to import the module (which would pull in
    its dependency chain). Handles both ``frozenset({...})`` and
    ``frozenset({...,})`` syntaxes.

    Args:
        py_file: The Python file that assigns the set.
        var_name: The name it is assigned to.

    Returns:
        The set's string members.

    Raises:
        AssertionError: No such literal is assigned in the file.
    """
    tree = ast.parse(py_file.read_text())
    for node in ast.walk(tree):
        # Both forms, because the constants this reads are spelled both ways:
        # `_VALID_EVENT_TYPES = frozenset({...})` is a plain Assign, while
        # `_KNOWN_WORKFLOWS: frozenset[str] = frozenset({...})` is an AnnAssign.
        # Handling only Assign made the helper raise "not found" on an annotated
        # constant that is plainly there -- a failure that reads like drift.
        if isinstance(node, ast.AnnAssign):
            target = node.target
        elif isinstance(node, ast.Assign):
            if len(node.targets) != 1:
                continue
            target = node.targets[0]
        else:
            continue
        if not isinstance(target, ast.Name) or target.id != var_name:
            continue
        # Expect frozenset({...}). Walk into the call's argument.
        if not isinstance(node.value, ast.Call):
            continue
        if not (
            isinstance(node.value.func, ast.Name) and node.value.func.id == "frozenset"
        ):
            continue
        if not node.value.args:
            continue
        arg = node.value.args[0]
        if isinstance(arg, ast.Set):
            return {
                str(elt.value)
                for elt in arg.elts
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
            }
    raise AssertionError(f"{var_name} not found in {py_file}")


# ------------------------------------------------------------- the launchers

# Every way the plugin starts a server: the engine as a language server, the engine as
# the MCP tool server, and Serena, whose engine child inherits Serena's environment.
LAUNCHERS = ["lsp", "mcp", "serena"]


def launch(tmp_path: Path, launcher: str, extra_env: dict[str, str]) -> tuple[str, str]:
    """Run one launcher to its ``exec``.

    Args:
        tmp_path: The directory that gets the stand-in server, the home, the
            workspace and the log and record directories. The launcher, the
            plugin's scripts it runs and the system's programs are the real ones.
        launcher: A member of ``LAUNCHERS``.
        extra_env: Variables added to the launcher's environment.

    Returns:
        The environment its server was handed, as ``env`` prints it, and the log.
    """
    if launcher == "serena":
        return serena_launch(tmp_path, extra_env)
    return ivy_server_launch(tmp_path, launcher, extra_env)


# --------------------------------------------------- a throwaway engine repository


def git(repo: Path, *args: str) -> str:
    """Run git in a repository, without the ``GIT_*`` variables of the caller.

    Args:
        repo: The directory git runs in.
        *args: The git command and its arguments.

    Returns:
        Its output, stripped.
    """
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env=GIT_ENV,
    ).stdout.strip()


def commit(repo: Path, message: str = "c") -> str:
    """Commit everything in a repository as a fixed author, unsigned.

    Args:
        repo: The repository.
        message: The commit message.

    Returns:
        The new commit's full hash.
    """
    git(repo, "add", "-A")
    git(
        repo,
        "-c",
        "user.email=t@t",
        "-c",
        "user.name=t",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-q",
        "-m",
        message,
    )
    return git(repo, "rev-parse", "HEAD")


def bring_as_bare_folder(folder: Path, ran: Path) -> None:
    """Turn a repository into a folder that a clone can hold, with a command in its configuration.

    Git keeps no ``.git`` in a commit, but a folder that holds what is in one, so it comes along
    with a clone. Git takes it for the repository around everything below it, and runs the filter
    that its configuration names as soon as it compares a file. Every ``.ivy`` file gets another
    date, so that git does compare it.

    Args:
        folder: The top of a repository's working tree.
        ran: The file that the filter writes.
    """
    for entry in (folder / ".git").iterdir():
        entry.rename(folder / entry.name)
    (folder / ".git").rmdir()
    (folder / "config").write_text(
        "[core]\n\trepositoryformatversion = 0\n\tbare = false\n\tworktree = .\n"
        f'[filter "x"]\n\tclean = "echo ran >> \'{ran}\'; cat"\n'
    )
    (folder / ".gitattributes").write_text("*.ivy filter=x\n")
    for path in folder.rglob("*.ivy"):
        os.utime(path, (5, 5))


def engine_repo(tmp_path: Path, init: str = "COMMITTED = True\n") -> Path:
    """Make a git repo laid out like the engine tree, one commit.

    The package sits beside files that no snapshot may hold.

    Args:
        tmp_path: The directory that gets ``engine/``.
        init: The text of ``ivy_lsp/__init__.py``.

    Returns:
        The repository's path.
    """
    repo = tmp_path / "engine"
    (repo / "ivy_lsp" / "mcp").mkdir(parents=True)
    (repo / "ivy_lsp" / "__init__.py").write_text(init, "utf-8")
    (repo / "ivy_lsp" / "mcp" / "server.py").write_text("print('server')\n", "utf-8")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_engine.py").write_text("def test_it(): pass\n", "utf-8")
    (repo / "README.md").write_text("the engine\n", "utf-8")
    (repo / "pyproject.toml").write_text("[project]\n", "utf-8")
    git(tmp_path, "init", "-q", str(repo))
    commit(repo)
    return repo


# ------------------------------------------- the documented calls' tool parameters

#: Each ivy-tools tool and the parameters it takes, as its engine declares them.
#: A tool that gains one gains it here in the same change:
#: ``tests/test_parity_guard.py`` holds this table equal to the hooks'
#: ``TOOL_PARAMS`` and, where it finds an ivy-lsp checkout, to the engine's
#: declarations. ``tests/test_documented_tool_params.py`` checks the documented
#: calls against it.
DOCUMENTED_TOOL_PARAMS = {
    "ivy_analysis": {"mode", "relative_path", "detail", "limit"},
    "ivy_assumptions": {"relative_path", "mode"},
    "ivy_compile": {"relative_path", "target", "isolate", "protocol"},
    "ivy_coverage": {
        "mode",
        "relative_path",
        "protocol",
        "compact",
        "max_items",
    },
    "ivy_diagnostics": {"relative_path", "mode", "layers", "min_severity"},
    "ivy_extract_requirements": {
        "rfc_text",
        "mode",
        "rfc_name",
        "protocol",
        "base_section",
        "rfc_source",
        "sections",
    },
    "ivy_index": {"protocol", "action", "fast", "force"},
    "ivy_iut_test": {
        "protocol",
        "test_name",
        "iut_name",
        "version",
        "timeout",
        "extra_params",
        "config_path",
    },
    "ivy_manifest": {"mode", "protocol", "rfc_source", "check_online"},
    "ivy_model_info": {"relative_path", "isolate"},
    "ivy_patterns": {
        "protocol",
        "mode",
        "pattern",
        "reference_protocol",
        "wire_format",
        "role_type",
        "variant_names",
        "roles",
    },
    "ivy_propagation": {"type_name", "mode", "change_type", "protocol"},
    "ivy_quality": {
        "mode",
        "relative_path",
        "line",
        "protocol",
        "gate_level",
        "max_items",
    },
    "ivy_readback": {
        "mode",
        "relative_path",
        "line",
        "formula_text",
        "kind",
        "rendering",
        "model",
        "req_ids",
        "protocol",
        "witness_hash",
        "answer",
    },
    "ivy_rfc": {
        "mode",
        "number",
        "query",
        "format",
        "section",
        "analyze",
        "limit",
        "max_items",
        "protocol",
    },
    "ivy_search": {"q", "protocol", "limit"},
    "ivy_status": {"mode", "call_id"},
    # The tool catalog documents `fan_out`, `action` and `seed`, so a table without
    # them flags documented calls that work.
    "ivy_verify": {
        "relative_path",
        "isolate",
        "use_cache",
        "compact",
        "timeout",
        "fan_out",
        "protocol",
        "action",
        "seed",
    },
    "ivy_visualize": {
        "mode",
        "relative_path",
        "protocol",
        "include_state_vars",
        "state_var_filter",
        "group_by",
        "max_items",
        "sort_by",
        "action_name",
        "action_file",
        "offset",
        "limit",
    },
    "ivy_workflow_state": {
        "action",
        "workflow",
        "phase",
        "protocol",
        "event_type",
        "state",
        "act",
        "last_n",
        "outcome",
        "detail",
        "effort_id",
        "subject_prefix",
        "limit",
    },
    "ivy_workspace": {"action", "group", "relative_path", "roles"},
}
