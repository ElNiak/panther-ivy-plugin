"""Every hand-kept list in the hooks that has a source of truth is held to it.

A list typed out by hand drifts from the thing it names: a gate added without
its rubric, a status the outcome contract never had, a tool the retry matcher
names and the engine does not serve. Each test below compares one list with
the source it is meant to follow and fails with one message shape, written by
``tests/_parity.py``: the list, the members missing and extra, and the file to
edit.

Lists with no mechanical source (built-in tool names, the runtime's event
names, the agent type names the runtime gives) are not here: a note at their
site says what each is meant to cover.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import re
import shlex
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path
from types import ModuleType

import pytest
import yaml

from tests import _parity
from tests.test_documented_tool_params import _TOOL_PARAMS as DOCUMENTED_PARAMS
from tests.test_event_types_parity import _parse_event_set
from tests.test_hooks_json_contract import (
    _iter_hook_entries,
    _load_hooks_json,
    _registered_events_by_script,
    _script_path_from_command,
)

pytestmark = pytest.mark.unit

HOOK_SCRIPTS = _parity.PLUGIN_ROOT / "hooks" / "scripts"
if str(HOOK_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(HOOK_SCRIPTS))

from lib.hook_utils.parsed_tools import PARSED_TOOLS  # noqa: E402
from lib.hook_utils.tool_params import TOOL_PARAMS  # noqa: E402

PARSED_TOOLS_FILE = "hooks/scripts/lib/hook_utils/parsed_tools.py"
TOOL_PARAMS_FILE = "hooks/scripts/lib/hook_utils/tool_params.py"
DOCUMENTED_FILE = "tests/test_documented_tool_params.py"
ENGINE_TOOLS = "ivy_lsp/mcp/tools"


def _tool_parameters(table: Mapping[str, object]) -> set[str]:
    """Each tool by name, and each of its parameters as ``tool.parameter``."""
    members = set(table)
    for tool, params in table.items():
        members.update(f"{tool}.{param}" for param in params)  # type: ignore[union-attr]
    return members


# ------------------------------------------------------------ the message


def test_a_subset_failure_names_the_list_the_extra_members_and_the_file_to_edit():
    with pytest.raises(AssertionError) as caught:
        _parity.assert_members(
            "GATES",
            "hooks/scripts/posttooluse/gates/registry.py",
            {"g2", "g9"},
            {"g1", "g2"},
            source="the rubric files in skills/ivy/references/critic_prompts/",
            relation="subset",
            edit="hooks/scripts/posttooluse/gates/registry.py",
        )
    message = str(caught.value)
    assert "GATES (hooks/scripts/posttooluse/gates/registry.py)" in message
    assert "the rubric files in skills/ivy/references/critic_prompts/" in message
    assert "['g9']" in message
    assert "g1" not in message.split("Edit")[0].split("not in")[-1]
    assert "Edit hooks/scripts/posttooluse/gates/registry.py" in message


def test_an_equality_failure_names_the_members_missing_and_extra():
    with pytest.raises(AssertionError) as caught:
        _parity.assert_members(
            "SESSION_FIELDS",
            "hooks/scripts/render/summary/helpers.py",
            {"agents", "claims", "gone"},
            {"agents", "claims", "new"},
            source="the keys session_fields() returns",
            relation="equal",
            edit="hooks/scripts/render/summary/helpers.py",
        )
    message = str(caught.value)
    assert "Missing" in message and "['new']" in message
    assert "Extra" in message and "['gone']" in message


def test_a_file_in_the_engine_is_named_with_its_repository():
    with pytest.raises(AssertionError) as caught:
        _parity.assert_members(
            "TOOL_PARAMS",
            "hooks/scripts/lib/hook_utils/tool_params.py",
            {"ivy_verify"},
            {"ivy_verify", "ivy_search"},
            source="the engine's @mcp.tool() handlers",
            relation="equal",
            edit="ivy_lsp/mcp/tools/",
            edit_in_engine=True,
        )
    assert "Edit ivy_lsp/mcp/tools/ in the sibling repository ivy-lsp" in str(
        caught.value
    )


def test_lists_that_agree_pass_both_relations():
    _parity.assert_members(
        "A", "a.py", {"x"}, {"x", "y"}, source="S", relation="subset", edit="a.py"
    )
    _parity.assert_members(
        "A", "a.py", {"x", "y"}, {"y", "x"}, source="S", relation="equal", edit="a.py"
    )


# ------------------------------------------------- the stated-absence rule


def _outcome(call) -> tuple[str, str]:
    """Run ``call`` and say whether it failed, skipped or returned.

    ``pytest.raises`` cannot tell these apart safely: a skip escaping it makes
    the test itself skipped, which is a pass, and that is the very failure these
    tests exist to catch.
    """
    try:
        call()
    except pytest.fail.Exception as exc:
        return "fail", str(exc)
    except pytest.skip.Exception as exc:
        return "skip", str(exc)
    return "returned", ""


@pytest.fixture
def no_engine(monkeypatch, tmp_path):
    """Point both places the finder looks at directories with no engine in them."""
    monkeypatch.setenv("IVY_LSP_DEV_ROOT", str(tmp_path / "no-dev-root"))
    monkeypatch.setattr(_parity, "SIBLING_ENGINE", tmp_path / "no-sibling")
    monkeypatch.delenv(_parity.ABSENCE_VARIABLE, raising=False)
    return monkeypatch


def test_a_missing_engine_fails_unless_the_absence_is_stated(no_engine):
    kind, message = _outcome(lambda: _parity.require_engine("ivy_lsp/mcp/tools"))
    assert kind == "fail", kind
    assert _parity.ABSENCE_VARIABLE in message


def test_a_stated_absence_skips_and_names_the_variable(no_engine):
    no_engine.setenv(_parity.ABSENCE_VARIABLE, "1")
    kind, message = _outcome(lambda: _parity.require_engine("ivy_lsp/mcp/tools"))
    assert kind == "skip", kind
    assert f"{_parity.ABSENCE_VARIABLE}=1" in message


def test_only_the_value_1_states_the_absence(no_engine):
    no_engine.setenv(_parity.ABSENCE_VARIABLE, "0")
    kind, _ = _outcome(_parity.require_engine)
    assert kind == "fail", kind


def test_the_dev_root_comes_before_the_sibling(monkeypatch, tmp_path):
    dev, sibling = tmp_path / "dev", tmp_path / "sibling"
    for root in (dev, sibling):
        (root / "ivy_lsp").mkdir(parents=True)
    monkeypatch.setenv("IVY_LSP_DEV_ROOT", str(dev))
    monkeypatch.setattr(_parity, "SIBLING_ENGINE", sibling)
    assert _parity.require_engine() == dev
    monkeypatch.delenv("IVY_LSP_DEV_ROOT")
    assert _parity.require_engine() == sibling


def test_a_file_missing_from_a_found_engine_fails_even_when_absence_is_stated(
    monkeypatch, tmp_path
):
    """A found checkout without the file is drift (a moved or renamed file), not
    an absent engine, so the stated absence does not cover it."""
    (tmp_path / "ivy_lsp").mkdir()
    monkeypatch.setenv("IVY_LSP_DEV_ROOT", str(tmp_path))
    monkeypatch.setenv(_parity.ABSENCE_VARIABLE, "1")
    kind, message = _outcome(
        lambda: _parity.require_engine("ivy_lsp/mcp/tools/workflow_state.py")
    )
    assert kind == "fail", kind
    assert "workflow_state.py" in message


def test_an_engine_module_that_does_not_import_fails_unless_stated(monkeypatch):
    monkeypatch.delenv(_parity.ABSENCE_VARIABLE, raising=False)
    missing = "ivy_lsp.no_such_module_here"
    assert _outcome(lambda: _parity.import_engine(missing))[0] == "fail"
    monkeypatch.setenv(_parity.ABSENCE_VARIABLE, "1")
    assert _outcome(lambda: _parity.import_engine(missing))[0] == "skip"


def test_the_engine_is_found_in_this_checkout():
    """Where the suite runs beside the engine, the finder reaches it. A copy of
    the plugin alone states the absence instead, and this test is skipped."""
    root = _parity.require_engine()
    assert (root / "ivy_lsp" / "mcp" / "tools").is_dir()


# ------------------------------------------------------ the tool parameters


def test_the_documented_calls_snapshot_is_the_hooks_parameter_table():
    """The snapshot the documentation scan checks calls against, and the table
    the unknown-parameter hook warns from, name the same tools and parameters."""
    _parity.assert_members(
        "_TOOL_PARAMS",
        DOCUMENTED_FILE,
        _tool_parameters(DOCUMENTED_PARAMS),
        _tool_parameters(TOOL_PARAMS),
        source=f"TOOL_PARAMS ({TOOL_PARAMS_FILE})",
        relation="equal",
        edit=DOCUMENTED_FILE,
    )


def test_the_documented_calls_snapshot_is_what_the_engine_declares():
    """Read from the engine's source, never imported: every ``@mcp.tool()``
    handler's parameters."""
    engine = _parity.declared_in_engine(_parity.require_engine(ENGINE_TOOLS))
    assert engine, f"no @mcp.tool() handlers found under {ENGINE_TOOLS}"
    _parity.assert_members(
        "_TOOL_PARAMS",
        DOCUMENTED_FILE,
        _tool_parameters(DOCUMENTED_PARAMS),
        _tool_parameters(engine),
        source=f"the @mcp.tool() handlers in {ENGINE_TOOLS}",
        relation="equal",
        edit=DOCUMENTED_FILE,
    )


# ------------------------------------------------------------ helpers

RUBRICS = _parity.PLUGIN_ROOT / "skills" / "ivy" / "references" / "critic_prompts"
_RUBRIC_ID = re.compile(r"^(g\d+b?)_")
_IVY_TOOLS_PREFIX = "mcp__plugin_panther-ivy-plugin_ivy-tools__"
_TOOL_ALTERNATION = re.compile(r"^ivy_\(([a-z_|]+)\)\$?$")


def _literal_set(relative: str, name: str) -> set[str]:
    """A module-level ``frozenset({...})`` constant of a hook script, read by
    ``ast`` so the script never runs."""
    return _parse_event_set(HOOK_SCRIPTS / relative, name)


def _load(relative: str, module_name: str) -> ModuleType:
    """Load a hook module by path, under a name of its own: ``mcp/`` would
    otherwise resolve to the installed MCP SDK."""
    spec = importlib.util.spec_from_file_location(module_name, HOOK_SCRIPTS / relative)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # A dataclass looks its module up in sys.modules while the class is built.
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def _rubric_gates() -> set[str]:
    return {
        match.group(1)
        for path in RUBRICS.glob("*.md")
        if (match := _RUBRIC_ID.match(path.name))
    }


def _matchers_for(script: str, event: str) -> list[str]:
    """The matchers ``hooks.json`` registers ``hooks/scripts/<script>`` on."""
    return [
        matcher
        for matcher, command in _iter_hook_entries(_load_hooks_json(), event)
        if _script_path_from_command(command) == f"hooks/scripts/{script}"
    ]


def _matcher_tools(matcher: str) -> set[str]:
    """The ivy-tools a matcher of the shape ``<prefix>ivy_(a|b)$`` names."""
    assert matcher.startswith(_IVY_TOOLS_PREFIX), matcher
    match = _TOOL_ALTERNATION.match(matcher[len(_IVY_TOOLS_PREFIX) :])
    assert match, f"matcher {matcher!r} is no longer an alternation of ivy_ tools"
    return {f"ivy_{name}" for name in match.group(1).split("|")}


# -------------------------------------------------------------- the gates


@pytest.mark.parametrize(
    ("name", "relative", "read"),
    [
        (
            "GATES",
            "posttooluse/gates/registry.py",
            lambda: set(
                _load("posttooluse/gates/registry.py", "parity_registry").GATES
            ),
        ),
        (
            "_JOURNALLED_GATES",
            "record/agent-dispatch.py",
            lambda: _literal_set("record/agent-dispatch.py", "_JOURNALLED_GATES"),
        ),
        (
            "DEFERRED_GATES",
            "lib/workflow_state/owed_gates.py",
            lambda: _literal_set("lib/workflow_state/owed_gates.py", "DEFERRED_GATES"),
        ),
    ],
)
def test_every_gate_a_hook_names_has_a_rubric(name, relative, read):
    """A gate dispatches three critics with its rubric; a gate with none sends
    them nothing to judge by. Each list names only the gates its own hook
    handles, so it is a subset."""
    where = f"hooks/scripts/{relative}"
    _parity.assert_members(
        name,
        where,
        read(),
        _rubric_gates(),
        source="the rubric files in skills/ivy/references/critic_prompts/",
        relation="subset",
        edit=where,
    )


def test_the_edit_path_workflows_are_known_workflows():
    where = "hooks/scripts/posttooluse/gates/registry.py"
    _parity.assert_members(
        "EDIT_PATH_WORKFLOWS",
        where,
        _literal_set("posttooluse/gates/registry.py", "EDIT_PATH_WORKFLOWS"),
        _literal_set("lib/workflow_state/context.py", "_KNOWN_WORKFLOWS"),
        source="_KNOWN_WORKFLOWS (hooks/scripts/lib/workflow_state/context.py)",
        relation="subset",
        edit=where,
    )


# ------------------------------------------------------------- the statuses


def _statuses() -> set[str]:
    return set(_load("lib/outcome_contract.py", "parity_outcome_contract").STATUSES)


def test_the_verify_statuses_project_md_accepts_are_the_contracts():
    """``NOT_RUN`` is what PROJECT.md says when no verification is recorded."""
    where = "hooks/scripts/lib/project_md_state.py"
    _parity.assert_members(
        "VALID_VERIFY_STATUS",
        where,
        _literal_set("lib/project_md_state.py", "VALID_VERIFY_STATUS"),
        _statuses() | {"NOT_RUN"},
        source="the outcome contract's STATUSES and NOT_RUN",
        relation="subset",
        edit=where,
    )


def test_the_error_bearing_statuses_are_the_contracts():
    where = "hooks/scripts/lib/hook_utils/rendered_result.py"
    _parity.assert_members(
        "_ERROR_BEARING_STATUSES",
        where,
        _literal_set("lib/hook_utils/rendered_result.py", "_ERROR_BEARING_STATUSES"),
        _statuses(),
        source="the outcome contract's STATUSES (hooks/scripts/lib/outcome_contract.py)",
        relation="subset",
        edit=where,
    )


def test_every_status_word_the_heading_reads_has_an_outcome():
    """The rendered-result heading pattern is built from these keys, so a status
    missing here is a heading the parser no longer recognises. ``SUCCESS`` and
    ``NOT_RUN`` are older words a result can still carry."""
    where = "hooks/scripts/lib/hook_utils/rendered_result.py"
    module = _load("lib/hook_utils/rendered_result.py", "parity_rendered_result")
    _parity.assert_members(
        "_STATUS_OUTCOMES",
        where,
        module._STATUS_OUTCOMES,
        _statuses() | {"SUCCESS", "NOT_RUN"},
        source="the outcome contract's STATUSES, SUCCESS and NOT_RUN",
        relation="equal",
        edit=where,
    )


# --------------------------------------------- the tools the hooks name


def test_the_drift_advisory_matcher_names_real_tools():
    (matcher,) = _matchers_for("pretooluse/drift-advisory.py", "PreToolUse")
    _parity.assert_members(
        "the drift advisory's PreToolUse matcher",
        "hooks/hooks.json",
        _matcher_tools(matcher),
        TOOL_PARAMS,
        source=f"TOOL_PARAMS ({TOOL_PARAMS_FILE})",
        relation="subset",
        edit="hooks/hooks.json",
    )


def test_the_retry_matcher_and_the_retry_allowlist_are_one_set_of_real_tools():
    (matcher,) = _matchers_for("mcp/retry.py", "PostToolUseFailure")
    allowlist = {
        name.removeprefix(_IVY_TOOLS_PREFIX)
        for name in _load("mcp/retry.py", "parity_retry")._ALLOWLIST
    }
    _parity.assert_members(
        "the retry hook's PostToolUseFailure matcher",
        "hooks/hooks.json",
        _matcher_tools(matcher),
        allowlist,
        source="_ALLOWLIST (hooks/scripts/mcp/retry.py)",
        relation="equal",
        edit="hooks/hooks.json or hooks/scripts/mcp/retry.py",
    )
    _parity.assert_members(
        "_ALLOWLIST",
        "hooks/scripts/mcp/retry.py",
        allowlist,
        TOOL_PARAMS,
        source=f"TOOL_PARAMS ({TOOL_PARAMS_FILE})",
        relation="subset",
        edit="hooks/scripts/mcp/retry.py",
    )


@pytest.mark.parametrize(
    "script", ["render/tool-result.py", "record/workflow-error.py"]
)
def test_the_parsed_tools_matcher_is_the_shared_list_of_real_tools(script):
    """Both hooks act only on a tool in PARSED_TOOLS, and run only on a tool
    their matcher names: a tool the matcher names and the list lacks runs the
    hook for nothing, and a tool the list names and the matcher lacks is never
    parsed at all."""
    (matcher,) = _matchers_for(script, "PostToolUse")
    _parity.assert_members(
        f"{script}'s PostToolUse matcher",
        "hooks/hooks.json",
        _matcher_tools(matcher),
        PARSED_TOOLS,
        source=f"PARSED_TOOLS ({PARSED_TOOLS_FILE})",
        relation="equal",
        edit=f"hooks/hooks.json or {PARSED_TOOLS_FILE}",
    )
    _parity.assert_members(
        "PARSED_TOOLS",
        PARSED_TOOLS_FILE,
        PARSED_TOOLS,
        TOOL_PARAMS,
        source=f"TOOL_PARAMS ({TOOL_PARAMS_FILE})",
        relation="subset",
        edit=PARSED_TOOLS_FILE,
    )


# ------------------------------------------------------------- the events


def test_the_events_given_hook_specific_output_are_runtime_events():
    where = "hooks/scripts/lib/hook_utils/io.py"
    _parity.assert_members(
        "_EVENTS_WITH_HOOK_SPECIFIC_OUTPUT",
        where,
        _literal_set("lib/hook_utils/io.py", "_EVENTS_WITH_HOOK_SPECIFIC_OUTPUT"),
        _literal_set("lib/hook_utils/io.py", "VALID_EVENT_NAMES"),
        source=f"VALID_EVENT_NAMES ({where})",
        relation="subset",
        edit=where,
    )


def test_the_turn_boundary_events_are_events_sync_is_registered_for():
    where = "hooks/scripts/statusline/sync.py"
    _parity.assert_members(
        "_TURN_BOUNDARY_EVENTS",
        where,
        _literal_set("statusline/sync.py", "_TURN_BOUNDARY_EVENTS"),
        _registered_events_by_script(_load_hooks_json())[
            "hooks/scripts/statusline/sync.py"
        ],
        source="the events hooks/hooks.json registers statusline/sync.py for",
        relation="subset",
        edit=f"{where} or hooks/hooks.json",
    )


# ------------------------------------------- names read from other files


def test_the_ivy_guided_names_are_the_plugin_and_style_names():
    plugin_json = _parity.PLUGIN_ROOT / ".claude-plugin" / "plugin.json"
    style_file = _parity.PLUGIN_ROOT / "output-styles" / "ivy-guided.md"
    plugin = json.loads(plugin_json.read_text())["name"]
    style = yaml.safe_load(style_file.read_text().split("---")[1])["name"]
    where = "hooks/scripts/workspace/detect.py"
    _parity.assert_members(
        "_IVY_GUIDED",
        where,
        _literal_set("workspace/detect.py", "_IVY_GUIDED"),
        {f"{plugin}:{style}", style},
        source="the plugin's name and the Ivy Guided style's frontmatter name",
        relation="equal",
        edit=where,
    )


def test_the_session_fields_are_the_keys_session_fields_returns(monkeypatch, tmp_path):
    """With no ``.ivy`` file the builder reads only the session's event log,
    which an empty observability directory leaves empty."""
    monkeypatch.setenv("IVY_OBSERVABILITY_DIR", str(tmp_path))
    build = importlib.import_module("render.summary.build")
    fields = build.session_fields(
        [], {"session_id": "parity-guard", "cwd": str(tmp_path)}
    )
    where = "hooks/scripts/render/summary/helpers.py"
    _parity.assert_members(
        "SESSION_FIELDS",
        where,
        _literal_set("render/summary/helpers.py", "SESSION_FIELDS"),
        fields,
        source="the keys session_fields() returns (hooks/scripts/render/summary/build.py)",
        relation="equal",
        edit=where,
    )


# --------------------------------------------------------- the statusline


STATUSLINE = _parity.PLUGIN_ROOT / "scripts" / "statusline"
SEGMENT_LIST = "STATUSLINE_SEGMENTS"
MAIN_SH = "scripts/statusline/main.sh"


def _segment_list(main_sh: Path) -> list[str]:
    """The members of the one line that assigns the segment list, split into
    words as the shell splits them."""
    assignments = [
        line
        for line in main_sh.read_text().splitlines()
        if line.startswith(f"{SEGMENT_LIST}=(")
    ]
    assert len(assignments) == 1, (
        f"{SEGMENT_LIST} is assigned on {len(assignments)} lines of {MAIN_SH}; "
        "the guard reads the one line that assigns it. Edit "
        f"{MAIN_SH} so that one line assigns it."
    )
    _, _, words = assignments[0].partition("=(")
    return shlex.split(words.replace(")", " "))


def _check_segment_list(statusline: Path) -> None:
    _parity.assert_members(
        SEGMENT_LIST,
        MAIN_SH,
        _segment_list(statusline / "main.sh"),
        {path.stem for path in (statusline / "segments").glob("*.sh")},
        source="the segment files in scripts/statusline/segments/",
        relation="equal",
        edit=f"{MAIN_SH} or scripts/statusline/segments/",
    )


def test_the_segment_list_is_the_segment_files():
    """Both loops of ``main.sh`` read the list, so a segment file it lacks is
    never shown. The list's order is the bar's and is kept by hand."""
    _check_segment_list(STATUSLINE)


def test_a_segment_file_the_list_lacks_fails(tmp_path):
    copy = tmp_path / "statusline"
    shutil.copytree(STATUSLINE, copy)
    (copy / "segments" / "stub.sh").write_text('render_stub() { printf "STUB"; }\n')
    with pytest.raises(AssertionError, match=r"Missing .*\['stub'\]"):
        _check_segment_list(copy)


def test_the_list_is_read_from_its_one_assignment(tmp_path):
    copy = tmp_path / "statusline"
    shutil.copytree(STATUSLINE, copy)
    main_sh = copy / "main.sh"
    lines = main_sh.read_text().splitlines(keepends=True)
    (assignment,) = [line for line in lines if line.startswith(f"{SEGMENT_LIST}=(")]
    main_sh.write_text("".join([assignment, *lines]))
    with pytest.raises(AssertionError, match="assigned on 2 lines"):
        _check_segment_list(copy)


# ----------------------------------------------------- two registrations


@pytest.mark.parametrize(
    ("script", "event", "matcher"),
    [
        ("record/agent-dispatch.py", "PreToolUse", "Agent"),
        ("record/askuserquestion.py", "PostToolUse", "AskUserQuestion"),
    ],
)
def test_the_tool_hooks_are_registered_on_their_tool(script, event, matcher):
    """The runtime names the tool, and no file lists the runtime's tool names,
    so the registration itself is what is held."""
    assert matcher in _matchers_for(
        script, event
    ), f"{script} is not registered on {event} for {matcher!r}. Edit hooks/hooks.json."
