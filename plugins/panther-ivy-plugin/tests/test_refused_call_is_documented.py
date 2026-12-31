"""The texts a model reads after a refused call name the reasons it can carry.

A refused call reads ERROR ``invalid_argument``, ``file_not_found`` or
``unknown_action``. Both the
tool catalog and the reliability rule say so, and say not to repeat the call.
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

import pytest

from tests._parity import PLUGIN_ROOT, assert_quotes_the_engine, engine_messages, import_engine, require_engine

pytestmark = pytest.mark.unit

HOOK_SCRIPTS = PLUGIN_ROOT / "hooks" / "scripts"
if str(HOOK_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(HOOK_SCRIPTS))

from lib.hook_utils.rendered_result import REFUSED_CALL_REASONS  # noqa: E402

CATALOG = PLUGIN_ROOT / "skills" / "ivy-toolkit" / "references" / "tool-catalog.md"
ERRORS = CATALOG.with_name("error-reference.md")
USER_GUIDE = PLUGIN_ROOT / "docs" / "user-guide.md"
REFINE = PLUGIN_ROOT / "skills" / "refine-ops" / "SKILL.md"
RULE = PLUGIN_ROOT / ".claude" / "rules" / "mcp-tool-reliability.md"


def _paragraph(text: str, start: str, end: str) -> str:
    return " ".join(text.split(start, 1)[1].split(end, 1)[0].split())


@pytest.mark.parametrize("reason", sorted(REFUSED_CALL_REASONS))
def test_the_catalog_and_the_rule_name_each_refused_reason(reason: str) -> None:
    catalog = _paragraph(CATALOG.read_text(encoding="utf-8"), "**A refused call.**", "\n\n")
    assert f"ERROR `{reason}`" in catalog
    assert "the same call is refused again" in catalog
    rule = _paragraph(RULE.read_text(encoding="utf-8"), "- **Refused argument**", "\n- **")
    assert f"`{reason}`" in rule
    assert "never retry it unchanged" in rule


@pytest.mark.parametrize("reason", sorted(REFUSED_CALL_REASONS))
def test_the_refine_procedure_corrects_each_refused_verify(reason: str) -> None:
    after_a_verify = REFINE.read_text(encoding="utf-8").split("#### On a verify that gives no verdict", 1)[1]
    (line,) = [row for row in after_a_verify.splitlines() if row.startswith("- ") and f"`{reason}`" in row]
    assert "correct the argument the detail names" in line
    assert "verify once more" in line


def test_the_catalog_says_internal_error_is_no_callers_mistake() -> None:
    catalog = _paragraph(CATALOG.read_text(encoding="utf-8"), "**A refused call.**", "\n\n")
    assert "ERROR `internal_error` is the server's own fault" in catalog
    assert "never a value of the caller's" in catalog


def test_the_catalog_says_a_crash_is_ivys_own_fault_and_no_refusal() -> None:
    catalog = _paragraph(CATALOG.read_text(encoding="utf-8"), "**A refused call.**", "\n\n")
    assert "ERROR `ivy_crashed` is no refusal: Ivy's own process died" in catalog


def test_the_catalog_points_to_the_detail_that_every_refusal_fills() -> None:
    """The key that repeats the text differs, and a name Ivy itself refuses has none."""
    catalog = _paragraph(CATALOG.read_text(encoding="utf-8"), "**A refused call.**", "\n\n")
    assert "in the outcome's `detail`, the header's `**Detail**`: every refusal fills it" in catalog


def test_the_catalog_names_the_two_unknown_values_that_are_taken() -> None:
    catalog = _paragraph(CATALOG.read_text(encoding="utf-8"), "**A refused call.**", "\n\n")
    taken = catalog.split("Two unknown values are taken", 1)[1]
    assert "both in `ivy_workflow_state`" in taken
    assert "a `workflow` name in `set`, written as given" in taken
    assert "an `outcome` in `clear`, recorded as `unspecified`" in taken


def _tool_section(tool: str) -> str:
    return _paragraph(CATALOG.read_text(encoding="utf-8"), f"\n### {tool}\n", "\n---\n")


def test_the_catalog_says_what_a_cancelled_verify_leaves() -> None:
    cancelled = _tool_section("ivy_verify").split("- A call the client cancels is stopped", 1)[1]
    for part in ("`cancel_grace`", "`iut_cancel_grace`", "Nothing is cached", "INCOMPLETE `cancelled`"):
        assert part in cancelled, part


def test_the_catalog_refuses_a_file_that_is_no_ivy_file() -> None:
    catalog = _paragraph(CATALOG.read_text(encoding="utf-8"), "**A refused call.**", "\n\n")
    assert "so is a file that is no `.ivy` file, for `ivy_verify`, `ivy_compile`" in catalog
    assert "a file that is no `.ivy` file" in ERRORS.read_text(encoding="utf-8")
    for writer in ("verification.py", "assumptions.py"):
        messages = engine_messages(f"ivy_lsp/mcp/tools/{writer}")
        assert any("{} is not an .ivy file." in message for message in messages), writer


def test_the_catalog_says_how_a_probe_that_ivys_error_ended_reads() -> None:
    verify = _tool_section("ivy_verify")
    stopped = "the public-action probe stopped on Ivy's error"
    assert f"the detail reads `fan-out: {stopped}: <Ivy's message>`" in verify
    assert f"is FAIL `diagnostic_error` too, with that detail and the why `{stopped}`" in verify
    assert "or an error of Ivy's own that ended the probe after the load" in verify
    assert "the public-action probe stopped on {} error" in engine_messages(
        "ivy_lsp/mcp/tools/verification.py"
    )


def test_the_catalog_says_that_a_cancelled_compile_is_ended() -> None:
    row = _tool_section("ivy_assumptions").split("| Concurrency |", 1)[1]
    assert "a call that is cancelled, or whose budget runs out, while waiting its turn" in row
    assert "one whose compile runs ends that compile, with every process it started" in row
    assert "so a repeat compiles from the start" in row


def test_the_timing_reference_gives_each_event_loop_its_own_slots() -> None:
    timing = CATALOG.with_name("timing-and-concurrency.md").read_text(encoding="utf-8")
    slots = _paragraph(timing, "\n### Tool-call semaphore\n", "\n### ")
    assert "Each event loop of a server process has one `asyncio.Semaphore`" in slots
    assert "after a change of the limit the next call makes a new one" in slots
    assert "_tool_semaphore" not in timing


def test_the_catalog_says_that_a_mistyped_include_fails_the_file() -> None:
    includes = _tool_section("ivy_diagnostics").split("**Include resolution.**", 1)[1].split("**Outcome.**")[0]
    assert "among the workspace's files, the active workspace's alone when one is set" in includes
    assert "at most two edits away and fewer than half as many as the name has letters" in includes
    assert "a module of the library folder that includes are read from is suggested the same way" in includes
    assert "`include ordr` reads `Did you mean 'order'?`" in includes
    assert "reads FAIL `diagnostic_error`" in includes


def _error_line(tool: str, opening: str) -> str:
    """The one line of a tool's error list that quotes a message with this opening."""
    section = CATALOG.read_text(encoding="utf-8").split(f"\n### {tool}\n", 1)[1].split("\n---\n", 1)[0]
    (line,) = [line for line in section.splitlines() if line.startswith(f'- `"{opening}')]
    return line


def _errors_section(heading: str) -> str:
    return _paragraph(ERRORS.read_text(encoding="utf-8"), f"\n## {heading}\n", "\n---\n")


@pytest.mark.parametrize(
    ("document", "quoted"),
    [
        (CATALOG, "Unknown workspace group '<g>'. Available groups: "),
        (CATALOG, "Unknown workspace group '<g>': this workspace has no groups."),
        (ERRORS, "Unknown workspace group '<target>'. Available groups: <list>."),
    ],
)
def test_an_unknown_groups_refusal_is_quoted_as_the_engine_writes_it(document: Path, quoted: str) -> None:
    assert_quotes_the_engine(document, quoted, "ivy_lsp/mcp/tools/workspace.py")


def test_a_workspace_with_no_groups_is_told_apart_from_a_wrong_name() -> None:
    wrong_name = _error_line("ivy_workspace", "Unknown workspace group '<g>'. Available groups:")
    assert "(ERROR `invalid_argument`)" in wrong_name
    no_groups = _error_line("ivy_workspace", "Unknown workspace group '<g>': this workspace has no groups.")
    section = _errors_section("2. Workspace Not Set")
    assert "(ERROR `environment_missing`)" in no_groups
    assert "In a workspace that has no groups, any group name reads ERROR `environment_missing`" in section
    for text in (no_groups, section):
        assert "`workspace_groups` in `.ivyworkspace`" in text
        assert "when it starts" in text


@pytest.mark.parametrize(
    ("tool", "opening", "writer", "caller", "lack"),
    [
        (
            "ivy_extract_requirements",
            "Failed to fetch RFC: <exc>",
            "ivy_lsp/mcp/tools/traceability_extraction.py",
            "ERROR `invalid_argument`, only another source can help",
            "ERROR `environment_missing`, any other failed fetch",
        ),
        (
            "ivy_manifest",
            "Failed to fetch/parse: <exc>",
            "ivy_lsp/mcp/tools/traceability_extraction.py",
            "`invalid_argument` when only another `rfc_source` can help",
            "ERROR `environment_missing` for any other failed fetch",
        ),
        (
            "ivy_rfc",
            "Failed to fetch RFC <N>: <exc>",
            "ivy_lsp/mcp/tools/rfc_tools.py",
            "ERROR `invalid_argument`, the source holds no such document (HTTP 404) or sends the request on to an address",
            "ERROR `environment_missing`, any other failed fetch",
        ),
    ],
)
def test_a_failed_rfc_fetch_says_who_can_put_it_right(
    tool: str, opening: str, writer: str, caller: str, lack: str
) -> None:
    assert_quotes_the_engine(CATALOG, opening, writer)
    line = _error_line(tool, opening)
    for part in (caller, lack, "no network", "ERROR `internal_error`"):
        assert part in line, part


def test_the_refusal_of_an_rfc_text_is_quoted_from_the_call_that_types_it() -> None:
    """The same words stand in the metadata lookup too, so the file alone does not tell them apart."""
    tree = ast.parse(require_engine("ivy_lsp/mcp/tools/rfc_tools.py").read_text(encoding="utf-8"))
    (refusal,) = [
        ast.unparse(node)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and ast.unparse(node.func) == "rfc_fetch_refusal"
    ]
    assert "Failed to fetch RFC {number}: {exc}" in refusal
    quoted = "Failed to fetch RFC <number>: <exception detail>"
    assert_quotes_the_engine(ERRORS, quoted, "ivy_lsp/mcp/tools/rfc_tools.py")


def test_the_error_reference_types_a_failed_fetch_and_a_failed_search() -> None:
    section = _errors_section("4. Network Failure (RFC Fetch)")
    assert "A fetch or a search that fails for one of these causes reads ERROR `environment_missing`" in section
    assert "a failed search is never told as one that found nothing" in section
    assert "the document is over the size limit, or the host sends the request on" in section
    assert "to an address that cannot be asked, the reply reads ERROR `invalid_argument`" in section


def test_the_catalog_says_what_structural_mode_does_with_its_filters() -> None:
    outcome = _tool_section("ivy_diagnostics").split("**Outcome.**", 1)[1]
    assert "Structural and full leave out findings below `min_severity`." in outcome
    structural = outcome.split("Structural mode runs the structural layer alone:", 1)[1].split(". ", 1)[0]
    assert "a `layers` list without `structural` is refused there with ERROR `invalid_argument`" in structural
    assert "other layers that the list names are listed under `evidence.unevaluated`" in structural
    assert "except" not in structural
    skipped = outcome.split("With no include resolver, ", 1)[1].split("When no requested layer ran", 1)[0]
    assert "the structural layer counts as evaluated and never as discharged" in skipped
    assert "followed by `; not run: <layers>` when a layer did not run" in skipped


def test_the_catalog_tells_a_failed_rfc_search_from_one_that_finds_nothing() -> None:
    assert_quotes_the_engine(CATALOG, "Search failed: <exc>", "ivy_lsp/mcp/tools/rfc_tools.py")
    line = _error_line("ivy_rfc", "Search failed: <exc>")
    for part in ("ERROR `environment_missing`", "which reads `count: 0`", "ERROR `internal_error`"):
        assert part in line, part


def test_the_catalog_says_which_form_of_a_type_each_mode_reads() -> None:
    quoted = "is declared in <dir>, but as no struct or variant that is read here: "
    assert_quotes_the_engine(CATALOG, quoted, "ivy_lsp/mcp/tools/propagation.py")
    line = _error_line("ivy_propagation", "type '<n>' is declared in <dir>")
    assert "a struct from an object with a line `type this = struct`" in line
    assert "Ask for a dotted name whole." in line
    absent = _error_line("ivy_propagation", "type '<n>' not found in <dir>")
    assert "nor an object, isolate, module or class that declares `type this`" in absent


def test_the_catalog_says_which_types_the_serdes_query_knows() -> None:
    propagation = "ivy_lsp/mcp/tools/propagation.py"
    assert_quotes_the_engine(CATALOG, "type '<n>' not found in <dir>", propagation)
    unknown = _error_line("ivy_propagation", "type '<n>' not found in <dir>")
    assert "ERROR `invalid_argument`" in unknown
    assert "in `serdes` mode, no serializer instance names it" in unknown
    assert "The word `this` is refused too, unless a serializer instance names it." in unknown
    opening = "- Empty `correlations` (serdes) → "
    (empty,) = [line for line in CATALOG.read_text(encoding="utf-8").splitlines() if line.startswith(opening)]
    assert "a type of any kind (struct, variant, enum, alias, plain type," in empty
    assert "that no SERDES instance names" in empty
    assert "correlations" in engine_messages(propagation)


def test_the_catalog_names_the_folders_that_the_manifest_search_leaves_out() -> None:
    text = CATALOG.read_text(encoding="utf-8")
    (row,) = [line for line in text.splitlines() if line.startswith("| Folders searched |")]
    named = row.split("those named ", 1)[1].split(". ", 1)[0].replace(" and ", ", ")
    skipped = import_engine("ivy_lsp.infra.utils.folder_exclusion").DEFAULT_EXCLUDE_DIRS
    assert sorted(name.strip("`") for name in named.split(", ")) == sorted(skipped)
    tools = "ivy_lsp/mcp/tools/_helpers.py"
    assert_quotes_the_engine(CATALOG, "Folder not searched for manifests: ", tools)
    assert_quotes_the_engine(CATALOG, "No requirements manifest is read: ", tools)


READBACK = "ivy_lsp/mcp/tools/readback.py"
COVERAGE = "ivy_lsp/mcp/tools/traceability.py"
WORKSPACE = "ivy_lsp/mcp/tools/workspace.py"
HELPERS = "ivy_lsp/mcp/tools/_helpers.py"


@pytest.mark.parametrize(
    ("quoted", "writer"),
    [
        ("prepare requires a non-empty formula_text: ", READBACK),
        ("Invalid 'kind' <k>: it takes a statement keyword: ", READBACK),
        ("'line', 'formula_text' and 'kind' name no one tagged statement of <file>: ", READBACK),
        ("line <N> holds ", READBACK),
        ("record requires the witness_hash of mode=prepare and a non-empty rendering.", READBACK),
        ("No tagged statement of '<p>' has the witness_hash <hash>: its words", READBACK),
        ("answer requires the witness_hash of a pair of mode=report, its req_id in req_ids, and answer: ", READBACK),
        ("No pair of '<p>' has the witness_hash <hash> beside <ids>: ", READBACK),
        ("Cannot write the answer: <error>", READBACK),
        ("Folder not searched for Ivy sources: ", READBACK),
        ("Ivy source not read: ", READBACK),
        ("Read-backs were not consulted: ", COVERAGE),
        ("Requirement entry not read: <manifest>: <id> is not a mapping", HELPERS),
        ("this port belongs to a Language Server", WORKSPACE),
        ("Nothing was changed.", WORKSPACE),
    ],
)
def test_the_catalog_quotes_what_a_call_says_that_did_not_get_its_way(quoted: str, writer: str) -> None:
    assert_quotes_the_engine(CATALOG, quoted, writer)


def test_the_catalog_counts_what_the_user_said_of_the_read_backs() -> None:
    coverage, readback = _tool_section("ivy_coverage"), _tool_section("ivy_readback")
    for section in (coverage, readback):
        assert "`judged`" not in section
        assert "`unjudged`" not in section
        for count in ("confirmed", "disputed", "unconfirmed", "`does_not_match`"):
            assert count in section, count
    assert "every current read-back was answered `matches` for it" in coverage
    assert "no such warning" in coverage
    assert "by keyword, predicate, the event it watches and the if/else/while tests around it" in readback
    assert "twice at different events or under different tests" in readback
    prepared = readback.split("| Returns (prepare) |", 1)[1].split("| Returns (record) |", 1)[0]
    assert "it opens with the event that the predicate watches" in prepared


def test_each_readback_mode_that_reads_the_store_waits_for_it() -> None:
    line = [
        row
        for row in CATALOG.read_text(encoding="utf-8").splitlines()
        if row.startswith("- INCOMPLETE `still_computing` (record, answer and report)")
    ]
    assert len(line) == 1
    assert "record, answer and report first wait up to 5 s for the load" in line[0]


def test_a_view_without_a_graph_is_told_from_an_empty_model() -> None:
    shapes = _tool_section("ivy_visualize").split("**Not-ready and failure shapes.**", 1)[1]
    assert "every mode answers with `success: false`" in shapes
    assert "INCOMPLETE `still_computing`" in shapes
    assert "ERROR `model_not_ready`" in shapes
    assert_quotes_the_engine(
        CATALOG, "No view was made -- this is not an empty model.", "ivy_lsp/mcp/tools/visualization.py"
    )
    section = _errors_section("1. Model Not Ready")
    assert "no marker at all" not in section.split("- `ivy_visualize`", 1)[1].split("- `ivy_quality", 1)[0]


def test_the_catalog_says_which_files_the_gate_lets_an_include_reach() -> None:
    gate = _tool_section("ivy_quality").split("**The gate's includes.**", 1)[1].split("**Outcome.**", 1)[0]
    assert "as `ivy_analysis(mode=\"includes\")` resolves it" in gate
    assert "outside every workspace layer reaches only its own folder and the library" in gate
    assert "a new protocol needs its layer in `.ivyworkspace`" in gate
    assert "In a workspace with layers, " in gate
    without = "In a workspace that declares no layers, any protocol's file of that name resolves the include"
    assert f"{without}, so a lost file is not noticed while another protocol has one of its name." in gate


def test_the_catalog_says_what_a_faulty_marker_does_to_a_build() -> None:
    index = _tool_section("ivy_index")
    quoted = "The marker <path> is faulty: <fault>. The layers of <p> are read from it."
    assert quoted in index
    assert "repair the marker" in index
    assert "or is started again" not in index.split("**What a build changes.**", 1)[1]


def test_the_catalog_says_when_a_closed_folder_gives_the_status_a_reason() -> None:
    status = _tool_section("ivy_index").split("| Returns (status) |", 1)[1].split("| Returns (a refused index) |", 1)[0]
    assert "When a closed folder keeps every file of the protocol from being found and no index is stored" in status
    assert "or the folder is the protocol's own and hides the index too" in status
    assert "With a stored index that can still be read, those files count as changed and no `reason` is given" in status


def test_the_catalog_says_when_a_new_index_does_not_reach_the_server() -> None:
    changes = _tool_section("ivy_index").split("**What a build changes.**", 1)[1].split("**When to use:**", 1)[0]
    assert "An index that the engine refuses, such as one of another format, takes the copy in use away" in changes
    assert "a tenth or more of the files it was built from, the included ones of other protocols and of the library" in changes
    assert "changed or are gone, it reads `stale_major`, and the model is made from the sources" in changes
    assert "With fewer it reads `stale_minor` and gives the model without those changes" in changes
    assert "A new `.ivy` file is no change of them" in changes
    assert "While none of the protocol's files in the index can be looked at, and a closed folder is why" in changes
    assert "for at least one, the index in use goes on answering, also when it reads `stale_major`" in changes
    assert "it is compared once the folder can be entered" in changes
    assert "an edited source alone brings none" in changes
    failed_load = "first load of the stored indexes failed"
    guide = " ".join(USER_GUIDE.read_text(encoding="utf-8").split())
    for text in (changes, guide.split("| Answers look stale", 1)[1].split(" | |", 1)[0]):
        assert failed_load in text
        assert "`/mcp`" in text
        assert '`ivy_status(mode="health")`' in text


def test_the_catalog_names_the_view_that_states_its_warnings_last() -> None:
    (line,) = [row for row in CATALOG.read_text(encoding="utf-8").splitlines() if "The warnings stand above" in row]
    claim = line.split("The warnings stand above", 1)[1].split(". ", 1)[0]
    assert 'except in `ivy_status(mode="progress")`, which states them last' in claim


@pytest.mark.parametrize("action", ["set", "get", "list", "clear"])
def test_the_catalog_gives_the_fields_that_ivy_workspace_says_it_returns(action: str) -> None:
    """The tool's own description lists the fields of each action."""
    tree = ast.parse(require_engine(WORKSPACE).read_text(encoding="utf-8"))
    (described,) = [
        ast.get_docstring(node)
        for node in ast.walk(tree)
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "ivy_workspace"
    ]
    (fields,) = [line for line in described.splitlines() if line.startswith(f"- {action}: {{")]
    (row,) = [
        line
        for line in CATALOG.read_text(encoding="utf-8").split("\n### ivy_workspace\n", 1)[1].splitlines()[:20]
        if line.startswith(f"| Returns ({action}) |")
    ]
    assert _top_level_names(row.split("|")[2]) == _top_level_names(fields)


def _top_level_names(shape: str) -> set[str]:
    """The names of a shape such as ``{ a, b?: { c }, d }``, without those of an inner one."""
    inner = shape.split("{", 1)[1].rsplit("}", 1)[0]
    while "{" in inner:
        inner = re.sub(r"\{[^{}]*\}", "", inner)
    return {part.split(":")[0].strip().rstrip("?") for part in inner.split(",")}


def test_a_workspace_without_groups_gets_those_of_its_protocols_folders() -> None:
    text = "each protocol's folder under `protocol-testing/` is the group of the layers that lie in it"
    assert text in _error_line("ivy_workspace", "Unknown workspace group '<g>': this workspace has no groups.")
    assert text in _errors_section("2. Workspace Not Set")


def test_the_timing_reference_says_how_often_an_instant_tool_is_instant() -> None:
    timing = " ".join(CATALOG.with_name("timing-and-concurrency.md").read_text(encoding="utf-8").split())
    assert "An instant tool answers within a second in about 19 of 20 calls." in timing
