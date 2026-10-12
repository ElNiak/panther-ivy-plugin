"""The findings of the dead-code scan that stay, each under the reason it stays.

``plugins/panther-ivy-plugin/tests/test_vulture_findings_are_whitelisted.py``
holds vulture's findings equal to these entries. An entry is (path relative to
the repository root, vulture's kind, name). A name that vulture reports more
than once in one file is listed as many times. Delete an entry in the commit
that deletes or starts using its code.

The module sits at the repository root, outside the scanned paths, so its own
names are never findings.
"""

from __future__ import annotations

_PLUGIN = "plugins/panther-ivy-plugin"
_CONTRACT = f"{_PLUGIN}/hooks/scripts/lib/outcome_contract.py"
_CLAIM_TESTS = f"{_PLUGIN}/tests/test_statusline_claim_hook.py"

WHITELISTED: dict[str, tuple[tuple[str, str, str], ...]] = {
    "Removal ruled: the landing that deletes the code deletes the entry": (
        (f"{_PLUGIN}/evals/optimize/runner.py", "variable", "EXIT_UNCAUGHT"),
        (_CONTRACT, "function", "next_action"),
        (f"{_PLUGIN}/hooks/scripts/render/tool-result.py", "variable", "NON_VERDICT_OUTCOMES"),
    ),
    "Built and not yet read: the landing that reads it deletes the entry": (
        (f"{_PLUGIN}/hooks/scripts/lib/hook_utils/tree_check.py", "variable", "FINDING_KINDS"),
        (f"{_PLUGIN}/hooks/scripts/lib/workflow_state/record_schema.py", "variable", "PRESERVED_DIR"),
        (
            f"{_PLUGIN}/hooks/scripts/lib/workflow_state/record_schema.py",
            "variable",
            "PRESERVED_SUB_KINDS",
        ),
    ),
    "The engine's outcome contract, copied byte for byte: it changes only with the engine's file": (
        (_CONTRACT, "function", "compute_coverage_outcome"),
        (_CONTRACT, "function", "compute_index_outcome"),
        (_CONTRACT, "function", "default_outcome"),
        (_CONTRACT, "function", "is_cacheable"),
        (_CONTRACT, "function", "is_trivial_assertion"),
    ),
    "A fixture a test requests for its effect, not its value": (
        *((_CLAIM_TESTS, "variable", "on"),) * 18,
        (f"{_PLUGIN}/tests/test_indexing_ready_records_its_own_session.py", "variable", "starting_server"),
        (f"{_PLUGIN}/tests/test_indexing_ready_records_its_own_session.py", "variable", "starting_server"),
    ),
    "Set for Python's import machinery to read": (
        (f"{_PLUGIN}/tests/test_unfinished_runs.py", "attribute", "__spec__"),
        (f"{_PLUGIN}/tests/test_unfinished_runs.py", "attribute", "__spec__"),
    ),
    "Reported dead, not yet ruled on": (
        (f"{_PLUGIN}/evals/gepa_routing/claude_lm.py", "variable", "num_turns"),
        (f"{_PLUGIN}/evals/optimize/claude_cli.py", "variable", "num_turns"),
        (f"{_PLUGIN}/evals/optimize/schema.py", "variable", "seed_chars"),
        (f"{_PLUGIN}/hooks/scripts/lib/server_evidence.py", "variable", "GRAPH_SKIPPED_TOKEN"),
        (f"{_PLUGIN}/hooks/scripts/lib/side_state/_store.py", "attribute", "_hook_input"),
        (f"{_PLUGIN}/tests/_silent_handlers.py", "function", "find_silent_broad_handlers"),
        (f"{_PLUGIN}/tests/test_post_write_ivy_lint.py", "variable", "mtime1"),
    ),
}
