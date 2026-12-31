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
import tomllib
from collections.abc import Mapping
from pathlib import Path
from types import ModuleType
from typing import Literal

import pytest
import yaml
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from tests import _parity
from tests._reply import reply_text
from tests._shared_helpers import (
    DOCUMENTED_TOOL_PARAMS,
    iter_hook_entries as _iter_hook_entries,
    load_hooks_json as _load_hooks_json,
    parse_event_set as _parse_event_set,
    registered_events_by_script as _registered_events_by_script,
    script_path_from_command as _script_path_from_command,
)

pytestmark = pytest.mark.unit

HOOK_SCRIPTS = _parity.PLUGIN_ROOT / "hooks" / "scripts"
if str(HOOK_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(HOOK_SCRIPTS))

from lib.hook_utils.parsed_tools import PARSED_TOOLS  # noqa: E402
from lib.hook_utils.tool_params import TOOL_PARAMS  # noqa: E402

PARSED_TOOLS_FILE = "hooks/scripts/lib/hook_utils/parsed_tools.py"
TOOL_PARAMS_FILE = "hooks/scripts/lib/hook_utils/tool_params.py"
DOCUMENTED_FILE = "tests/_shared_helpers.py"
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
        "DOCUMENTED_TOOL_PARAMS",
        DOCUMENTED_FILE,
        _tool_parameters(DOCUMENTED_TOOL_PARAMS),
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
        "DOCUMENTED_TOOL_PARAMS",
        DOCUMENTED_FILE,
        _tool_parameters(DOCUMENTED_TOOL_PARAMS),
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


def test_every_status_the_header_states_has_an_outcome():
    """A reply whose header states a status is shown to a reader under that word.

    ``outcome()`` reads a status that the rendered-result reader does not know as
    ``unknown``, so a status the contract gains without a row there is caught here."""
    module = _load("lib/hook_utils/rendered_result.py", "parity_rendered_result")
    shown = {}
    for status in _statuses():
        reply = reply_text({"outcome": {"status": status, "evidence": {"evaluated": 1}}})
        parsed = module.parse_rendered_result(reply, tool="ivy_verify")
        shown[status] = module.OUTCOME_LABELS[parsed.outcome()]
    assert shown == {status: status for status in _statuses()}, (
        "hooks/scripts/lib/hook_utils/rendered_result.py: a status is shown to a "
        "reader under another label"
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


def test_the_engine_marks_rendering_hook_on_exactly_the_parsed_tools():
    """The engine's metadata marks the tools in PARSED_TOOLS, and the tool
    references point readers to it; no code reads the field, so only this
    comparison keeps it true. Another hook may still read an unmarked reply."""
    where = f"{ENGINE_TOOLS}/__init__.py"
    metadata = _parity.engine_literal(where, "_TOOL_METADATA")
    assert isinstance(metadata, dict)
    _parity.assert_members(
        "the set of tools _TOOL_METADATA marks rendering: hook",
        where,
        {name for name, meta in metadata.items() if meta["rendering"] == "hook"},
        PARSED_TOOLS,
        source=f"PARSED_TOOLS ({PARSED_TOOLS_FILE})",
        relation="equal",
        edit=where,
        edit_in_engine=True,
    )


def test_the_timing_reference_gives_the_engines_time_budgets():
    """One row per tool: its budget, at the default for one the engine derives, and its variable.

    The text around the table gives three more numbers of the engine: what a derived budget adds,
    the budget of a tool with no row, and the longest budget, as the end of the slowest tier and
    as the longest hold of a slot. A derived budget is that addition to the default it names.
    """
    where = "skills/ivy-toolkit/references/timing-and-concurrency.md"
    text = (_parity.PLUGIN_ROOT / where).read_text(encoding="utf-8")
    rows = re.findall(
        r"^\| `(\w+)` \| (?:.*\()?(\d+)(?: at the default \d+\))? \| `IVY_LSP_TOOL_TIMEOUT_(\w+)` \|$",
        text,
        re.M,
    )
    budgets_file = "ivy_lsp/mcp/tool_budgets.py"
    budgets = _parity.engine_literal(budgets_file, "TOOL_TIMEOUTS")
    assert isinstance(budgets, dict)
    _parity.assert_members(
        "the timeout table",
        where,
        [f"{tool} {int(seconds)} s {variable}" for tool, seconds, variable in rows],
        [f"{tool} {seconds:.0f} s {tool.upper()}" for tool, seconds in budgets.items()],
        source="TOOL_TIMEOUTS (ivy_lsp/mcp/tool_budgets.py)",
        relation="equal",
        edit=where,
    )
    config = "ivy_lsp/infra/config.py"
    derived = re.findall(
        r"\| `compile_timeout` \+ (\d+) \((\d+) at the default (\d+)\)", text
    )
    headroom = _parity.engine_literal(config, "_COMPILE_HEADROOM_S")
    assert {float(added) for added, _, _ in derived} == {headroom}, where
    assert {int(total) - int(base) for _, total, base in derived} == {headroom}, where
    default = _parity.engine_literal(budgets_file, "DEFAULT_TIMEOUT")
    assert f"fall back to the module default of {default:.0f} s." in text, where
    longest = f"{max(budgets.values()) / 60:.0f}"
    assert f"| **blocking** | 2 – {longest} min |" in text, where
    assert re.search(rf"slot for 2–{longest}\s+minutes", text), where


def test_the_two_references_give_each_tool_the_engines_tier():
    """The engine gives a tool one tier; a reference may give another mode another one.

    What a reference says of the tool as a whole is the engine's tier. Where it speaks of the
    tool by its modes alone, the engine's tier is one of those it gives. A mode that one
    reference gives a tier of its own has the same one in the other.
    """
    metadata = _parity.engine_literal("ivy_lsp/mcp/tools/__init__.py", "_TOOL_METADATA")
    assert isinstance(metadata, dict)
    references = _parity.PLUGIN_ROOT / "skills" / "ivy-toolkit" / "references"
    timing = (references / "timing-and-concurrency.md").read_text(encoding="utf-8")
    table = re.findall(r"^\| \*\*(\w+)\*\* \| [^|]* \| (.*) \|$", timing, re.M)
    catalog = (references / "tool-catalog.md").read_text(encoding="utf-8")
    wrong = []
    for tool, meta in metadata.items():
        whole, by_mode, tiers_of = set(), set(), {}
        for tier, tools in table:
            for mode in re.findall(rf"`{tool}(\([^`]*\))?`", tools):
                (by_mode if mode else whole).add(tier)
                for name in re.findall(r'mode="(\w+)"', mode):
                    tiers_of.setdefault(name, set()).add(tier)
        if (whole or by_mode) != {meta["tier"]} and (whole or meta["tier"] not in by_mode):
            wrong.append(f"timing-and-concurrency.md: {tool} {sorted(whole | by_mode)}, not {meta['tier']}")
        section = catalog.split(f"\n### {tool}\n", 1)[1].split("\n### ", 1)[0]
        (row,) = re.findall(r"^\| Tier \| (.*) \|$", section, re.M)
        given = re.findall(r"\b(instant|fast|slow|blocking)\b", row)
        if meta["tier"] not in given or ("(" not in row and len(given) != 1):
            wrong.append(f"tool-catalog.md: {tool} {row!r}, not {meta['tier']}")
        in_catalog = set()
        for tier, modes in re.findall(r"\b(instant|fast|slow|blocking) \(([^)]*)\)", row):
            for name in set(re.findall(r"\w+", modes)) - {"mode", "modes"}:
                in_catalog.add(name)
                in_timing = tiers_of.get(name, whole)
                if in_timing != {tier}:
                    wrong.append(
                        f"timing-and-concurrency.md: {tool}(mode={name}) {sorted(in_timing)}, "
                        f"not {tier} as tool-catalog.md says"
                    )
        for name in tiers_of.keys() - in_catalog:
            if tiers_of[name] != {meta["tier"]}:
                wrong.append(
                    f"tool-catalog.md: {tool} {row!r} gives mode={name} no tier of its own; "
                    f"timing-and-concurrency.md gives it {sorted(tiers_of[name])}"
                )
    assert not wrong, "correct the reference, or the engine's tier:\n" + "\n".join(wrong)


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


# -------------------------------------------------------- the claim kinds


CLAIM_DOC = "skills/verification-failures/references/verification-claim.md"
CLAIM_KINDS_FILE = "hooks/scripts/render/summary/helpers.py"
_PREFIX_HEADER = "| Prefix | Meaning |"
# One value for each placeholder of the prefix column, as an author fills it in.
_PLACEHOLDER_SAMPLES = {"{date}": "2026-01-01", "{ticket id}": "0123456789ab"}
_PLACEHOLDER = re.compile(r"\{[^}]*\}")


def _claim_kinds() -> Mapping[str, tuple[re.Pattern[str], str]]:
    """The session summary's one table of claim kinds: kind to (pattern, label)."""
    return importlib.import_module("render.summary.helpers").CLAIM_KINDS


def _documented_prefixes(doc: Path) -> list[str]:
    """The prefixes the claim document's table lists.

    The first cell of each row of the one table whose header line is
    ``| Prefix | Meaning |``, without its backticks.
    """
    lines = doc.read_text().splitlines()
    headers = [i for i, line in enumerate(lines) if line.strip() == _PREFIX_HEADER]
    assert len(headers) == 1, (
        f"{len(headers)} tables in {CLAIM_DOC} have the header line "
        f"{_PREFIX_HEADER!r}; the guard reads the one table that has it. Edit "
        f"{CLAIM_DOC} so that one table has it."
    )
    prefixes = []
    for line in lines[headers[0] + 1 :]:
        if not line.startswith("|"):
            break
        cell = line.strip().strip("|").split("|")[0].strip()
        if not set(cell) <= set("-: "):
            prefixes.append(cell.strip("`"))
    return prefixes


def _as_written(prefix: str) -> str:
    """The prefix as an author writes it in a ``.ivy`` file.

    Those are the files the summary counts claims in: each placeholder is
    filled in, after the ``#`` comment marker.
    """
    unknown = sorted(set(_PLACEHOLDER.findall(prefix)) - set(_PLACEHOLDER_SAMPLES))
    assert not unknown, (
        f"The documented prefix {prefix!r} ({CLAIM_DOC}) has a placeholder the "
        f"guard has no sample value for: {unknown}. Add one to "
        "_PLACEHOLDER_SAMPLES in tests/test_parity_guard.py."
    )
    for placeholder, value in _PLACEHOLDER_SAMPLES.items():
        prefix = prefix.replace(placeholder, value)
    return f"# {prefix}"


def _check_claim_kinds(
    doc: Path, kinds: Mapping[str, tuple[re.Pattern[str], str]]
) -> None:
    """Hold the claim kinds to the prefixes the claim document lists.

    Each documented prefix, as an author writes it, is counted by exactly one
    kind, and every kind counts a documented prefix.
    """
    documented = _documented_prefixes(doc)
    counted: set[str] = set()
    counting: set[str] = set()
    for prefix in documented:
        sample = _as_written(prefix)
        matched = sorted(
            kind for kind, (pattern, _label) in kinds.items() if pattern.search(sample)
        )
        assert len(matched) <= 1, (
            f"The documented prefix {prefix!r} ({CLAIM_DOC}) is counted by "
            f"{len(matched)} kinds of CLAIM_KINDS ({CLAIM_KINDS_FILE}): {matched}. "
            f"Edit {CLAIM_KINDS_FILE} so that one kind counts it, or {CLAIM_DOC}."
        )
        if matched:
            counted.add(prefix)
        counting.update(matched)
    # A kind that counts none of the documented prefixes is named on the table's
    # side, so the document dropping a kind reads as Extra.
    uncounting = {
        f"{kind} (counts no documented prefix)"
        for kind in kinds
        if kind not in counting
    }
    _parity.assert_members(
        "CLAIM_KINDS",
        CLAIM_KINDS_FILE,
        counted | uncounting,
        documented,
        source=f"the prefixes {CLAIM_DOC} lists, each as an author writes it",
        relation="equal",
        edit=f"{CLAIM_KINDS_FILE} or {CLAIM_DOC}",
    )


def _claim_doc_copy(tmp_path: Path) -> Path:
    copy = tmp_path / "verification-claim.md"
    shutil.copyfile(_parity.PLUGIN_ROOT / CLAIM_DOC, copy)
    return copy


def _replace_row(doc: Path, starts: str, new_row: str) -> None:
    """Replace the one line of ``doc`` that starts with ``starts``."""
    lines = doc.read_text().splitlines(keepends=True)
    (index,) = [i for i, line in enumerate(lines) if line.startswith(starts)]
    lines[index] = new_row
    doc.write_text("".join(lines))


def test_the_claim_kinds_count_the_prefixes_the_claim_document_lists():
    """The summary counts each marker the claim document tells an author to write."""
    _check_claim_kinds(_parity.PLUGIN_ROOT / CLAIM_DOC, _claim_kinds())


def test_a_kind_the_document_no_longer_lists_fails(tmp_path):
    """A kind the document no longer lists is named as Extra."""
    doc = _claim_doc_copy(tmp_path)
    _replace_row(doc, "| `KNOWN_DEVIATION(", "")
    with pytest.raises(
        AssertionError, match=r"Extra .*known_deviation \(counts no documented prefix\)"
    ):
        _check_claim_kinds(doc, _claim_kinds())


def test_a_documented_form_no_kind_counts_fails(tmp_path):
    """A documented form no pattern counts is Missing, though its kind word stands."""
    doc = _claim_doc_copy(tmp_path)
    _replace_row(doc, "| `DEFERRED t-", "| `DEFERRED {ticket id}` | Deferred |\n")
    with pytest.raises(AssertionError, match=r"Missing .*'DEFERRED \{ticket id\}'"):
        _check_claim_kinds(doc, _claim_kinds())


def test_the_prefixes_are_read_from_the_one_table_with_their_header(tmp_path):
    """A second table with the prefix header fails rather than being read past."""
    doc = _claim_doc_copy(tmp_path)
    doc.write_text(doc.read_text() + f"\n{_PREFIX_HEADER}\n|---|---|\n| `X` | x |\n")
    with pytest.raises(AssertionError, match="2 tables in"):
        _check_claim_kinds(doc, _claim_kinds())


def test_a_prefix_two_kinds_count_fails():
    """A documented prefix that two kinds count fails."""
    kinds = {**_claim_kinds(), "confirmed_again": (re.compile(r"RESOLVED\("), "again")}
    with pytest.raises(AssertionError, match="counted by 2 kinds"):
        _check_claim_kinds(_parity.PLUGIN_ROOT / CLAIM_DOC, kinds)


def test_a_placeholder_with_no_sample_value_fails(tmp_path):
    """A placeholder with no sample value fails, and the message names it."""
    doc = _claim_doc_copy(tmp_path)
    _replace_row(doc, "| `N/A(", "| `N/A({author})` | Not applicable |\n")
    with pytest.raises(AssertionError, match=r"no sample value for: \['\{author\}'\]"):
        _check_claim_kinds(doc, _claim_kinds())


# ------------------------------------------------------ the finding kinds


TREE_CHECK_FILE = "hooks/scripts/lib/hook_utils/tree_check.py"
TREE_CHECK = _parity.PLUGIN_ROOT / TREE_CHECK_FILE


def _finding_kinds() -> tuple[str, ...]:
    """Return ``FINDING_KINDS`` as the tree check defines it."""
    return _load("lib/hook_utils/tree_check.py", "parity_tree_check").FINDING_KINDS


def _kinds_built(tree_check: Path) -> set[str]:
    """Read the kind each ``Finding(...)`` call in ``tree_check`` passes.

    A kind is the call's second positional argument, or its ``kind`` keyword. It
    is read as written, so each must be a string literal: a kind computed at run
    time fails here rather than being left out.
    """
    import ast

    built: set[str] = set()
    for node in ast.walk(ast.parse(tree_check.read_text())):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "Finding"
        ):
            continue
        if len(node.args) > 1:
            kind = node.args[1]
        else:
            kind = next((k.value for k in node.keywords if k.arg == "kind"), None)
        assert isinstance(kind, ast.Constant) and isinstance(kind.value, str), (
            f"{TREE_CHECK_FILE}:{node.lineno} passes Finding(...) a kind that is not "
            "a string literal, so the guard cannot read it. Write the kind as a "
            f"literal in {TREE_CHECK_FILE}."
        )
        built.add(kind.value)
    return built


def _check_finding_kinds(tree_check: Path, finding_kinds: tuple[str, ...]) -> None:
    """Hold ``finding_kinds`` equal to the kinds ``tree_check`` builds findings with."""
    _parity.assert_members(
        "FINDING_KINDS",
        TREE_CHECK_FILE,
        finding_kinds,
        _kinds_built(tree_check),
        source=f"the kinds {TREE_CHECK_FILE} passes to Finding(...)",
        relation="equal",
        edit=TREE_CHECK_FILE,
    )


def _tree_check_copy(tmp_path: Path, line: str) -> Path:
    """Copy the tree check into ``tmp_path`` with ``line`` added at its end."""
    copy = tmp_path / "tree_check.py"
    copy.write_text(f"{TREE_CHECK.read_text()}\n{line}\n")
    return copy


def test_finding_kinds_are_the_kinds_the_tree_check_builds():
    """FINDING_KINDS holds every kind a finding is built with, and only those.

    The ``kind`` field's docstring says it is one of ``FINDING_KINDS``; this holds
    it to that. It is a test and not a check at run time, because a raise inside
    the tree check would be a hook crash.
    """
    _check_finding_kinds(TREE_CHECK, _finding_kinds())


def test_a_kind_no_finding_is_built_with_fails():
    """A member of FINDING_KINDS that no Finding(...) passes is named as Extra."""
    with pytest.raises(AssertionError, match=r"Extra .*'never_built'"):
        _check_finding_kinds(TREE_CHECK, (*_finding_kinds(), "never_built"))


def test_kinds_finding_kinds_lacks_fail(tmp_path):
    """Kinds passed to Finding(...) that FINDING_KINDS lacks are named as Missing.

    The two added calls pass their kinds in the forms no call in the file uses:
    second of only two positional arguments, and by keyword.
    """
    copy = _tree_check_copy(
        tmp_path,
        'Finding("x", "new_kind", detail="d")\n'
        'Finding("y", kind="other_kind", detail="d")',
    )
    with pytest.raises(AssertionError, match=r"Missing .*'new_kind', 'other_kind'"):
        _check_finding_kinds(copy, _finding_kinds())


def test_a_kind_that_is_not_a_literal_fails(tmp_path):
    """A kind the guard cannot read as written fails rather than being left out."""
    copy = _tree_check_copy(tmp_path, 'Finding("x", kind_name, "d")')
    with pytest.raises(AssertionError, match="not a string literal"):
        _check_finding_kinds(copy, _finding_kinds())


# --------------------------------------------------------- the z3-solver pin


LAUNCHER_FILE = "scripts/start-ivy-server.sh"
LAUNCHER = _parity.PLUGIN_ROOT / LAUNCHER_FILE
ENGINE_PYPROJECT = "pyproject.toml"
Z3_SOLVER = "z3-solver"


def _names_z3_solver(requirement: str) -> bool:
    return canonicalize_name(Requirement(requirement).name) == Z3_SOLVER


def _launcher_z3_solver_arguments(launcher: Path) -> list[str]:
    """Read the z3-solver requirement each ``exec uvx`` line of the launcher passes.

    A requirement is the word after a ``--with``, split as the shell splits the
    line, and parsed, so a bare name reads as a requirement with no version.
    """
    found = []
    for line in launcher.read_text().splitlines():
        if not line.strip().startswith("exec uvx "):
            continue
        words = shlex.split(line)
        for flag, value in zip(words, words[1:]):
            if flag == "--with" and _names_z3_solver(value):
                found.append(str(Requirement(value)))
    return found


def _engine_z3_solver_requirement(pyproject: Path) -> str:
    """Return the one z3-solver requirement among the engine's dependencies."""
    project = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]
    found = [
        str(Requirement(d)) for d in project["dependencies"] if _names_z3_solver(d)
    ]
    assert len(found) == 1, (
        f"The engine's {ENGINE_PYPROJECT} declares {len(found)} z3-solver "
        "requirements among its dependencies; the guard reads the one it declares. "
        f"Edit {ENGINE_PYPROJECT} in the sibling repository ivy-lsp so that one "
        "dependency names z3-solver."
    )
    return found[0]


def _check_z3_solver_pin(launcher: Path, pyproject: Path) -> None:
    """Hold the launcher's z3-solver arguments equal to the engine's requirement."""
    _parity.assert_members(
        "--with z3-solver",
        LAUNCHER_FILE,
        _launcher_z3_solver_arguments(launcher),
        {_engine_z3_solver_requirement(pyproject)},
        source=f"the z3-solver requirement of the engine's {ENGINE_PYPROJECT}",
        relation="equal",
        edit=LAUNCHER_FILE,
    )


def _engine_pin() -> str:
    return _engine_z3_solver_requirement(_parity.require_engine(ENGINE_PYPROJECT))


def _copy_with(
    tmp_path: Path,
    source: Path,
    old: str,
    new: str,
    which: Literal["first", "last", "every"],
) -> Path:
    """Copy ``source`` into ``tmp_path``, replacing ``which`` occurrence of ``old``."""
    text = source.read_text()
    assert old in text, f"precondition: {old!r} is written in {source.name}"
    if which == "first":
        text = text.replace(old, new, 1)
    elif which == "last":
        head, _, tail = text.rpartition(old)
        text = f"{head}{new}{tail}"
    else:
        text = text.replace(old, new)
    copy = tmp_path / source.name
    copy.write_text(text)
    return copy


def test_the_launchers_z3_solver_pin_is_the_engines():
    """A ``uvx`` launch installs the z3-solver the engine pins.

    A z3 release can change what Ivy proves, so every line that names the solver
    names it as the engine does.
    """
    _check_z3_solver_pin(LAUNCHER, _parity.require_engine(ENGINE_PYPROJECT))


def test_a_launcher_line_naming_another_version_fails(tmp_path):
    """Another version on the last line that names z3-solver is named as Extra."""
    pin = _engine_pin()
    other = f"{pin}.1"
    copy = _copy_with(tmp_path, LAUNCHER, pin, other, "last")
    with pytest.raises(AssertionError, match=rf"Extra .*{re.escape(repr(other))}"):
        _check_z3_solver_pin(copy, _parity.require_engine(ENGINE_PYPROJECT))


def test_an_unpinned_launcher_line_fails(tmp_path):
    """A bare ``--with z3-solver`` on the first line that names it is Extra."""
    pin = _engine_pin()
    copy = _copy_with(
        tmp_path, LAUNCHER, f"--with {pin}", f"--with {Z3_SOLVER}", "first"
    )
    with pytest.raises(AssertionError, match=rf"Extra .*\['{Z3_SOLVER}'\]"):
        _check_z3_solver_pin(copy, _parity.require_engine(ENGINE_PYPROJECT))


def test_a_launcher_that_names_no_z3_solver_fails(tmp_path):
    """A launcher with no z3-solver argument does not pass by having none."""
    pin = _engine_pin()
    copy = _copy_with(tmp_path, LAUNCHER, f" --with {pin}", "", "every")
    with pytest.raises(AssertionError, match=rf"Missing .*{re.escape(repr(pin))}"):
        _check_z3_solver_pin(copy, _parity.require_engine(ENGINE_PYPROJECT))


def test_an_engine_pin_the_launcher_does_not_name_fails(tmp_path):
    """When the engine moves its pin, the new one is Missing and the old one Extra."""
    pin = _engine_pin()
    moved = f"{pin}.1"
    engine = _parity.require_engine(ENGINE_PYPROJECT)
    copy = _copy_with(tmp_path, engine, f'"{pin}"', f'"{moved}"', "every")
    both = rf"(?s)Missing .*{re.escape(repr(moved))}.*Extra .*{re.escape(repr(pin))}"
    with pytest.raises(AssertionError, match=both):
        _check_z3_solver_pin(LAUNCHER, copy)


def test_an_engine_that_declares_two_z3_solver_requirements_fails(tmp_path):
    """A second engine requirement fails rather than one of the two being read."""
    pin = _engine_pin()
    engine = _parity.require_engine(ENGINE_PYPROJECT)
    copy = _copy_with(
        tmp_path, engine, f'"{pin}",', f'"{pin}",\n    "{Z3_SOLVER}",', "every"
    )
    with pytest.raises(AssertionError, match="declares 2 z3-solver requirements"):
        _check_z3_solver_pin(LAUNCHER, copy)


# ------------------------------------------------- the type checker's Python


def test_the_type_checker_reads_the_least_python():
    """Pyright judges the code by the lowest Python the repository requires.

    A lower version there reports names that every supported Python has; a higher
    one says nothing of names that the lowest does not have.
    """
    settings = "pyrightconfig.json"
    pyright = json.loads((_parity.PLUGIN_ROOT / settings).read_text(encoding="utf-8"))
    pyproject = _parity.PLUGIN_ROOT.parents[1] / "pyproject.toml"
    project = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]
    _parity.assert_members(
        "pythonVersion",
        settings,
        {f">={pyright['pythonVersion']}"},
        set(re.findall(r">=\d+\.\d+", project["requires-python"])),
        source="requires-python in the repository's pyproject.toml",
        relation="equal",
        edit=settings,
    )
